"""JailBee's managed Claude statusline: record the live window, then run the user's own line.

Claude Code tells only its statusline how large the session's context window
is (`context_window.context_window_size`): the transcript records the model id
without the `[1m]` choice, hooks carry no model, and an alias such as
`--model opus` may resolve to a 1M window server-side. JailBee's managed
settings therefore name this command as the statusline. It writes the size to
`<config home>/jailbee/context-window/<session id>.json`, where the host's
activity reader finds it next to the transcripts, and then replaces itself with
the statusline the user configured (local, project, then user settings), fed
the same input. Claude merges the managed `statusLine` object over the user's,
so their `padding` and `refreshInterval` still apply.

Container-side and standard library only. Any failure records nothing and
still runs the user's line: a statusline must never break the session.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
import tempfile
from pathlib import Path
from typing import Any

from jailbee.quota_records import fingerprint_token, proxy_fingerprint, write_record

MAX_INPUT = 256 * 1024
MAX_SETTINGS = 1024 * 1024
MAX_WINDOW = 100_000_000
WINDOW_DIR = ("jailbee", "context-window")
WRAPPED_ENV = "JAILBEE_STATUSLINE_WRAPPED"
MANAGED_DIR = Path("/etc/claude-code")
OWN_DROP_IN = "50-jailbee.json"
"""JailBee's own file in `managed-settings.d`; Claude merges `managed-settings.json`
first, then the drop-ins in name order, each over the last."""
SESSION_ID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


def window_path(config_home: Path, session_id: str) -> Path | None:
    """Where a session's recorded window lives; None for anything but a UUID."""
    if SESSION_ID.fullmatch(session_id) is None:
        return None
    return config_home.joinpath(*WINDOW_DIR, f"{session_id}.json")


def parse_window(value: object) -> int | None:
    """A plausible window size, or None (bools and strings are not sizes)."""
    if type(value) is not int or not 0 < value <= MAX_WINDOW:
        return None
    return value


def config_home() -> Path:
    """Claude's own resolution: `CLAUDE_CONFIG_DIR`, else `~/.claude`."""
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(configured) if configured else Path.home() / ".claude"


def _grant_fingerprint(secure_home: Path) -> str | None:
    """The active OAuth grant identity, hashed without exposing its token."""
    try:
        data = json.loads((secure_home / ".credentials.json").read_text(encoding="utf-8"))
        oauth = data.get("claudeAiOauth") if isinstance(data, dict) else None
        token = oauth.get("refreshToken") if isinstance(oauth, dict) else None
        if isinstance(token, str):
            return fingerprint_token(token)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        pass
    return None


def launch_quota_grant(runner: str, profile: str, home: Path) -> str | None:
    """Record only an identity fingerprint, not the process's credential."""
    endpoint = os.environ.get("ANTHROPIC_BASE_URL")
    token = os.environ.get("ANTHROPIC_AUTH_TOKEN")
    if runner == "claude-jb" and os.environ.get("JAILBEE_LITELLM_PROFILE") == profile:
        return proxy_fingerprint(endpoint, token)
    if runner == "claude" and not (endpoint or token or os.environ.get("ANTHROPIC_API_KEY")):
        config = Path(os.environ.get("CLAUDE_CONFIG_DIR", home / ".claude"))
        return _grant_fingerprint(Path(os.environ.get("CLAUDE_SECURESTORAGE_CONFIG_DIR", config)))
    return None


def record(data: dict[str, Any], home: Path) -> None:
    """Write the payload's window for its session, unless it is already there."""
    session_id = data.get("session_id")
    window_info = data.get("context_window")
    if not isinstance(session_id, str) or not isinstance(window_info, dict):
        return
    window = parse_window(window_info.get("context_window_size"))
    target = window_path(home, session_id)
    if window is None or target is None:
        return
    secure_home = Path(os.environ.get("CLAUDE_SECURESTORAGE_CONFIG_DIR", home))
    write_record(home, data, grant_fingerprint=_grant_fingerprint(secure_home))
    content = json.dumps({"context_window_size": window}) + "\n"
    try:
        if target.read_bytes() == content.encode():
            return
    except OSError:
        pass
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=target.parent, prefix=".window-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _settings_line(path: Path) -> str | None:
    """The statusline command a settings file names, or None."""
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_SETTINGS + 1)
        if len(raw) > MAX_SETTINGS:
            return None
        settings = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return None
    line = settings.get("statusLine") if isinstance(settings, dict) else None
    if not isinstance(line, dict) or line.get("type") != "command":
        return None
    command = line.get("command")
    return command if isinstance(command, str) and command.strip() else None


def _is_wrapper(command: str) -> bool:
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    return (
        len(words) >= 3
        and Path(words[0]).name in {"jailbee", "jb"}
        and words[1:3] == ["hook", "statusline"]
    )


def _managed_paths(managed: Path) -> list[Path]:
    """Managed files JailBee's drop-in is merged over, the last-merged first.

    A drop-in sorting after ours would override our statusline, so while this
    wrapper runs none of them sets one; they are not consulted.
    """
    try:
        names = sorted(
            entry.name
            for entry in (managed / "managed-settings.d").iterdir()
            if entry.name.endswith(".json") and entry.name < OWN_DROP_IN
        )
    except OSError:
        names = []
    paths = [managed / "managed-settings.d" / name for name in reversed(names)]
    return [*paths, managed / "managed-settings.json"]


def user_command(data: dict[str, Any], home: Path, managed: Path = MANAGED_DIR) -> str | None:
    """The statusline JailBee's managed one replaced, by Claude's precedence.

    Managed files merged under JailBee's drop-in come first, then local,
    project and user settings.
    """
    workspace = data.get("workspace")
    candidates = [workspace.get("project_dir") if isinstance(workspace, dict) else None]
    candidates.append(data.get("cwd"))
    project = next((c for c in candidates if isinstance(c, str) and c), os.getcwd())
    for path in (
        *_managed_paths(managed),
        Path(project) / ".claude" / "settings.local.json",
        Path(project) / ".claude" / "settings.json",
        home / "settings.json",
    ):
        command = _settings_line(path)
        if command is not None:
            return None if _is_wrapper(command) else command
    return None


def _exec_user_line(command: str, raw: bytes) -> None:
    """Replace this process with `command` reading `raw` on stdin.

    `/bin/sh -c`, as Claude Code runs a statusline (Node's `shell: true`;
    checked on 2.1.332), in Claude's working directory and environment.
    """
    stdin = tempfile.TemporaryFile()
    stdin.write(raw)
    stdin.flush()
    stdin.seek(0)
    os.dup2(stdin.fileno(), 0)
    sys.stdout.flush()
    os.execve("/bin/sh", ["/bin/sh", "-c", command], {**os.environ, WRAPPED_ENV: "1"})


def _compact(value: int) -> str:
    """`197k`, `4.3k`, `1M`: the web context bar's number format."""
    if value < 1000:
        return str(value)
    scale, unit = (1000, "k") if value < 1_000_000 else (1_000_000, "M")
    scaled = value / scale
    text = f"{scaled:.1f}" if scaled < 10 else f"{scaled:.0f}"
    return f"{text.removesuffix('.0')}{unit}"


def default_line(data: dict[str, Any]) -> str:
    """`Opus 5.5 · 197k/1M`, for a user without a statusline of their own.

    Without it Claude would draw an empty row, where it draws none when no
    statusline is configured at all.
    """
    parts = []
    model = data.get("model")
    name = model.get("display_name") if isinstance(model, dict) else None
    if isinstance(name, str):
        name = "".join(ch for ch in name if ch.isprintable())[:40].strip()
        if name:
            parts.append(name)
    window_info = data.get("context_window")
    if isinstance(window_info, dict):
        used = window_info.get("total_input_tokens")
        window = parse_window(window_info.get("context_window_size"))
        if window is not None and type(used) is int and used >= 0:
            parts.append(f"{_compact(used)}/{_compact(window)}")
    return " · ".join(parts)


def main() -> int:
    """Record, then hand over to the user's statusline; never fail the session.

    Anything wrong with the input or with files on disk only skips recording
    (or finding the user's line): the statusline must keep drawing.
    """
    if os.environ.get(WRAPPED_ENV):
        return 0
    try:
        raw = sys.stdin.buffer.read()
    except OSError:
        raw = b""
    data: object = None
    if len(raw) <= MAX_INPUT:
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            data = None
    payload = data if isinstance(data, dict) else {}
    try:
        home = config_home()
        record(payload, home)
        command = user_command(payload, home)
    except Exception:  # a statusline never fails over a file JailBee does not own
        command = None
    if command is None:
        line = default_line(payload)
        if line:
            print(line)
        return 0
    try:
        _exec_user_line(command, raw)
    except OSError:
        return 0
    return 0
