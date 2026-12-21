"""Read a ChatGPT subscription's usage limits through the LiteLLM proxy.

Runs inside a container (standard library only). The ChatGPT backend attaches
`x-codex-*` headers with the account's limit windows to every reply; LiteLLM
forwards them prefixed with `llm_provider-` on `/v1/chat/completions` (not on
the Anthropic-format `/v1/messages`). One 1-token request is sent per distinct
tier model of the profile, cheapest first, until a reply carries them: xAI and
API-key routes send none.
"""

import fcntl
import hashlib
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

DEFAULT_CONFIG = "/etc/jailbee/litellm.json"
TIER_ORDER = ("haiku", "sonnet", "opus", "fable")
_PREFIX = "llm_provider-x-codex-"

# (base_url, key, model) -> lowercase reply headers, or None when there are none.
# HTTP and connection failures raise HTTPError and URLError/OSError respectively.
Fetch = Callable[[str, str, str], Mapping[str, str] | None]


CACHE_SECONDS = 900


def read_cache(
    path: Path,
    now: float,
    *,
    fresh: bool = True,
    concurrent: bool = False,
    login: str | None = None,
) -> tuple[float, dict[str, Any]] | None:
    """Read an account-local snapshot, preserving its original observation time."""
    try:
        data = json.loads(path.read_text())
        observed, result = data["observed_at"], data["result"]
        if login is not None and data.get("login") != login:
            return None
        if not isinstance(observed, (int, float)) or isinstance(observed, bool):
            return None
        if (not concurrent and observed > now) or (fresh and now - observed >= CACHE_SECONDS):
            return None
        if not isinstance(result, dict) or not isinstance(result.get("credits"), dict):
            return None
        if not all(
            result.get(k) is None or isinstance(result.get(k), dict)
            for k in ("primary", "secondary")
        ):
            return None
        return float(observed), result
    except (OSError, ValueError, TypeError, KeyError):
        return None


def write_cache(
    path: Path, observed: float, result: dict[str, Any], *, login: str | None = None
) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, name = tempfile.mkstemp(dir=path.parent, prefix=".quota-")
        try:
            with os.fdopen(fd, "w") as stream:
                data = {"observed_at": observed, "result": result}
                if login is not None:
                    data["login"] = login
                json.dump(data, stream)
            os.replace(name, path)
        finally:
            Path(name).unlink(missing_ok=True)
    except OSError:
        pass


@contextmanager
def cache_lock(path: Path) -> Iterator[None]:
    """Serialize cache refreshes across processes without locking atomic replacements."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.with_suffix(path.suffix + ".lock").open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def countdown(result: dict[str, Any], observed: float, now: float) -> dict[str, Any]:
    result = result.copy()
    for name in ("primary", "secondary"):
        window = result.get(name)
        if isinstance(window, dict) and window.get("reset_after_seconds") is not None:
            result[name] = {
                **window,
                "reset_after_seconds": max(
                    0, int(window["reset_after_seconds"] - (now - observed))
                ),
            }
    return result


def local_cache_path(base_url: str, key: str) -> Path:
    # Container filesystems do not expose the host's private LiteLLM state.
    identity = hashlib.sha256((base_url + "\0" + key).encode()).hexdigest()
    root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return root / "jailbee" / "litellm-quota" / (identity + ".json")


def http_fetch(base_url: str, key: str, model: str) -> Mapping[str, str] | None:
    """POST one 1-token chat completion; return headers or raise on failure."""
    body = json.dumps(
        {"model": model, "max_tokens": 1, "messages": [{"role": "user", "content": "."}]}
    ).encode()
    request = urllib.request.Request(
        f"{base_url}/v1/chat/completions",
        data=body,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as reply:
        return {name.lower(): value for name, value in reply.headers.items()}


def parse_headers(headers: Mapping[str, str]) -> dict[str, Any] | None:
    """The quota carried by a reply's headers, or None when it carries none."""
    h = {k[len(_PREFIX) :]: v for k, v in headers.items() if k.startswith(_PREFIX)}
    if not h:
        return None

    def num(name: str) -> int | None:
        try:
            return int(float(h[name]))
        except (KeyError, ValueError, OverflowError):
            return None

    def window(name: str) -> dict[str, int | None] | None:
        if not num(f"{name}-window-minutes"):
            return None
        return {
            "used_percent": num(f"{name}-used-percent"),
            "window_minutes": num(f"{name}-window-minutes"),
            "reset_after_seconds": num(f"{name}-reset-after-seconds"),
            "reset_at": num(f"{name}-reset-at"),
        }

    def flag(name: str) -> bool | None:
        return None if name not in h else h[name].strip().lower() == "true"

    primary, secondary = window("primary"), window("secondary")
    if primary is None and secondary is None:
        return None
    return {
        "plan": h.get("plan-type"),
        "active_limit": h.get("active-limit"),
        "primary": primary,
        "secondary": secondary,
        "credits": {
            "has_credits": flag("credits-has-credits"),
            "unlimited": flag("credits-unlimited"),
        },
    }


def _span(minutes: int) -> str:
    if minutes >= 1440:
        return f"{minutes // 1440}d"
    if minutes >= 60:
        return f"{minutes // 60}h"
    return f"{minutes}m"


def _duration(seconds: int | None) -> str:
    if seconds is None:
        return "?"
    seconds = max(0, seconds)
    return f"{seconds // 86400}d {seconds % 86400 // 3600}h {seconds % 3600 // 60}m"


def render(result: Mapping[str, Any], now: float) -> list[str]:
    """Human-readable lines for one quota result."""
    credits = result["credits"]
    credit_text = (
        "unlimited" if credits["unlimited"] else "yes" if credits["has_credits"] else "none"
    )
    lines = [
        f"plan: {result['plan'] or '?'}  active limit: {result['active_limit'] or '?'}  "
        f"credits: {credit_text}"
    ]
    for name in ("primary", "secondary"):
        w = result[name]
        if w is None:
            continue
        left = w["reset_after_seconds"]
        if left is None and w["reset_at"] is not None:
            left = int(w["reset_at"] - now)
        used = w["used_percent"] if w["used_percent"] is not None else "?"
        lines.append(
            f"  {name}: {used}% used of {_span(w['window_minutes'])} window, "
            f"resets in {_duration(left)}"
        )
    return lines


def _fail(message: str, code: int = 2) -> int:
    print(f"jailbee litellm quota: {message}", file=sys.stderr)
    return code


def quota(
    *,
    profile: str | None = None,
    as_json: bool = False,
    config_path: Path | None = None,
    fetch: Fetch = http_fetch,
    now: float | None = None,
) -> int:
    """Print the subscription quota of a claude-jb profile; the exit code."""
    path = config_path or Path(os.environ.get("JAILBEE_LITELLM_CONFIG", DEFAULT_CONFIG))
    try:
        config = json.loads(path.read_text())
    except OSError:
        return _fail(
            f"no LiteLLM proxy configured for this container ({path} missing); "
            "on the host run `jailbee litellm up`, then `jailbee apply` in this repo"
        )
    except ValueError:
        return _fail(f"cannot read {path} (not valid JSON); re-run `jailbee apply` on the host")
    if not isinstance(config, dict):
        return _fail("invalid LiteLLM config: expected an object")
    profiles = config.get("profiles", {})
    if not isinstance(profiles, dict):
        return _fail("invalid LiteLLM config: profiles must be an object")
    name = profile or os.environ.get("JAILBEE_LITELLM_PROFILE") or config.get("default_profile")
    if not isinstance(name, str) or not name:
        return _fail("invalid LiteLLM config: profile name must be a non-empty string")
    if name not in profiles:
        return _fail(f"unknown profile {name!r}; profiles: {', '.join(profiles) or 'none'}")
    entry = profiles[name]
    if not isinstance(entry, dict):
        return _fail("invalid LiteLLM config: profile must be an object")
    base_url = entry.get("base_url")
    if not isinstance(base_url, str) or not base_url:
        return _fail("invalid LiteLLM config: base_url must be a non-empty string")
    key_file = entry.get("key_file")
    if not isinstance(key_file, str) or not key_file:
        return _fail("invalid LiteLLM config: key_file must be a non-empty string")
    tiers = entry.get("tiers", {})
    if not isinstance(tiers, dict):
        return _fail("invalid LiteLLM config: tiers must be an object")
    if any(not isinstance(model, str) or not model for model in tiers.values()):
        return _fail("invalid LiteLLM config: tier models must be non-empty strings")
    try:
        key = Path(key_file).read_text().strip()
    except (OSError, ValueError):
        return _fail("cannot read the proxy key; re-run `jailbee apply` on the host")
    if not key:
        return _fail("the proxy key is empty; re-run `jailbee apply` on the host")

    instant = time.time() if now is None else now
    cache = local_cache_path(base_url, key)
    with cache_lock(cache):
        cached = read_cache(cache, instant, concurrent=True)
        if cached is not None:
            result = {**countdown(cached[1], cached[0], instant), "profile": name}
            if as_json:
                print(json.dumps(result, indent=2))
            else:
                print("\n".join(render(result, instant)))
            return 0

        models = list(dict.fromkeys(tiers[t] for t in TIER_ORDER if tiers.get(t)))
        last_status: int | None = None
        for model in models:
            try:
                headers = fetch(base_url, key, model)
            except urllib.error.HTTPError as error:
                with error:
                    last_status = error.code
                    headers = {name.lower(): value for name, value in error.headers.items()}
            except (urllib.error.URLError, OSError):
                return _fail("proxy unreachable", 3)
            except ValueError:
                return _fail(
                    "invalid proxy request configuration; re-run `jailbee apply` on the host"
                )
            parsed = parse_headers(headers) if headers is not None else None
            if parsed is not None:
                result = {"profile": name, "model": model, **parsed}
                write_cache(cache, instant, result)
                if as_json:
                    print(json.dumps(result, indent=2))
                else:
                    print("\n".join(render(result, time.time() if now is None else now)))
                return 0
    if last_status is not None:
        return _fail(f"HTTP {last_status} from proxy", 4)
    print(
        f"jailbee litellm quota: no subscription quota in the replies of profile {name} "
        "(only ChatGPT-subscription routes report one)",
        file=sys.stderr,
    )
    return 1
