"""Host-side account quota snapshots collected from Claude statusline records."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from typing import TYPE_CHECKING

from jailbee import quota_records

if TYPE_CHECKING:
    from jailbee.config import Config
    from jailbee.global_config import GlobalConfig
    from jailbee.incus import Incus


@dataclass(frozen=True)
class AccountQuota:
    """The latest Claude quota snapshot associated with one live account."""

    agent: str
    account: str
    group: str | None
    repos: tuple[str, ...]
    containers: tuple[str, ...]
    observed_at: datetime
    windows: tuple[quota_records.QuotaWindow, ...]


def collect(
    cfg: Config,
    gcfg: GlobalConfig,
    incus: Incus,
    *,
    now: datetime | None = None,
) -> list[AccountQuota]:
    """Return current live Claude accounts' newest unexpired quota windows.

    Records are found in repo config homes, where Claude runs its statusline,
    then attributed to the live account by its hashed refresh-token fingerprint.
    """
    from jailbee.accounts import engine, overview
    from jailbee.accounts.adapters.claude import CLAUDE
    from jailbee.config import load_repo_config

    instant = (now or datetime.now(UTC)).astimezone(UTC)
    rows = overview.build(CLAUDE, cfg, gcfg, incus).rows

    configs = {cfg.container_prefix: cfg}
    homes: dict[str, Path] = {cfg.container_prefix: CLAUDE.config_home(cfg)}
    for prefix, root in engine.registered_repos():
        if prefix == cfg.container_prefix or not root.is_dir():
            continue
        try:
            configs[prefix] = load_repo_config(root)
            homes[prefix] = CLAUDE.config_home(configs[prefix])
        except Exception:
            continue

    by_fingerprint: dict[str, list[quota_records.QuotaRecord]] = {}
    for home in set(homes.values()):
        directory = home.joinpath(*quota_records.QUOTA_DIR)
        try:
            paths = list(directory.glob("*.json"))
        except OSError:
            continue
        for path in paths:
            record = quota_records.read_record(path)
            if record is None or record.grant_fingerprint is None or record.observed_at > instant:
                continue
            previous = by_fingerprint.setdefault(record.grant_fingerprint, [])
            previous.append(record)

    membership = _membership(configs, incus)
    grouped: dict[str, AccountQuota] = {}
    for row in rows:
        if row.holder is None or row.slot is None or not row.slot.live:
            continue
        credential = engine.login_of(CLAUDE, engine.credential_in(CLAUDE, row.holder))
        fingerprint = engine.grant_fingerprint(CLAUDE, credential)
        if fingerprint is None:
            continue
        records = by_fingerprint.get(fingerprint, [])
        if not records:
            continue
        newest = max(records, key=lambda record: record.observed_at)
        # Select first, then expire windows: an empty newest sample must not
        # resurrect an older sample that carried a window.
        windows = tuple(window for window in newest.windows if window.resets_at > instant)
        if not windows:
            continue
        account = row.slot.name
        key = f"{row.agent}:{fingerprint}"
        containers = tuple(sorted(c for c in row.containers if membership.get(c, (None, None))[1] == "claude"))
        existing = grouped.get(key)
        repos = tuple(sorted(set(row.repos) | {membership[c][0] for c in containers}))
        current = AccountQuota(row.agent, account, row.group, repos, containers, newest.observed_at, windows)
        if existing is None:
            grouped[key] = current
        else:
            best = current if current.observed_at > existing.observed_at else existing
            grouped[key] = replace(best, repos=tuple(sorted(set(existing.repos) | set(current.repos))), containers=tuple(sorted(set(existing.containers) | set(current.containers))))

    native = list(grouped.values())
    counts = {row.account: sum(other.account == row.account for other in native) for row in native}
    for index, row in enumerate(native):
        if counts[row.account] > 1:
            native[index] = replace(row, account=f"{row.account} ({row.group or 'local'} {index + 1})")
    return sorted([*native, *_codex(configs, membership, incus, instant)], key=lambda row: (row.account, row.group or ""))


def _membership(configs: dict[str, Config], incus: Incus) -> dict[str, tuple[str, str]]:
    from jailbee.autostart import effective_runner, litellm_autostart_on
    from jailbee.orchestration.labels import RUNNER
    from jailbee.orchestration.runner import parse_runner_label

    result: dict[str, tuple[str, str]] = {}
    try:
        instances = incus.list_containers(fast=True)
        for raw in instances:
            prefix = next((p[:-5] for p in (raw.get("profiles") or []) if p.endswith("-base") and p[:-5] in configs), None)
            if prefix is None or not isinstance(raw.get("name"), str):
                continue
            cfg = configs[prefix]
            runner = parse_runner_label((raw.get("config") or {}).get(RUNNER))
            runner = effective_runner(cfg, runner, cfg.orchestration_view().default_runner, warn=False)
            if runner is not None:
                profile = (runner.profile or cfg.litellm_view().config.default_profile) if runner.agent == "claude-jb" else "claude"
            else:
                profile = cfg.litellm_view().config.default_profile if litellm_autostart_on(cfg) else "claude"
            result[raw["name"]] = (prefix, profile)
    except Exception:
        pass
    return result


def _codex(configs: dict[str, Config], membership: dict[str, tuple[str, str]], incus: Incus, instant: datetime) -> list[AccountQuota]:
    from jailbee import litellm_quota, litellm_state
    from jailbee.litellm_render import tier_alias
    from jailbee.loose_bridge import loose_bridge_host_ip

    candidates: dict[str, set[tuple[int, str]]] = {}
    users: dict[str, set[str]] = {}
    repos: dict[str, set[str]] = {}
    for prefix, cfg in configs.items():
        try:
            view = cfg.litellm_view()
            config = view.config
            if not config.enabled:
                continue
            routes = config.effective_routes()
            for profile in config.effective_profiles().values():
                for rank, tier in enumerate(litellm_quota.TIER_ORDER):
                    route = routes.get(profile.tiers.get(tier, ""))
                    if route is None or not route.chatgpt or route.account is None:
                        continue
                    account = route.account
                    candidate = (rank, tier_alias(view.scope, profile.name, tier))
                    candidates.setdefault(account, set()).add(candidate)
                    repos.setdefault(account, set()).add(prefix)
                    users.setdefault(account, set()).update(name for name, value in membership.items() if value == (prefix, profile.name))
        except Exception:
            continue
    if not candidates:
        return []
    try:
        ip = loose_bridge_host_ip(incus, 1)
    except Exception:
        return []
    if not ip:
        return []
    results = []
    for account, models in candidates.items():
        try:
            port = litellm_state.known_port(account)
            key = litellm_state.master_key_path(account).read_text().strip()
            if port is None or not key:
                continue
            parsed = None
            for _, model in sorted(models):
                try:
                    headers = litellm_quota.http_fetch(f"http://{ip}:{port}", key, model)
                except HTTPError as error:
                    with error:
                        headers = {name.lower(): value for name, value in error.headers.items()}
                parsed = litellm_quota.parse_headers(headers) if headers else None
                if parsed:
                    break
            if not parsed:
                continue
            windows = []
            for name in ("primary", "secondary"):
                window = parsed[name]
                if not window or window["used_percent"] is None:
                    continue
                minutes = window["window_minutes"]
                window_name = {300: "five_hour", 10080: "seven_day"}.get(minutes)
                reset = window["reset_at"]
                if reset is not None:
                    resets_at = datetime.fromtimestamp(reset, UTC)
                elif window["reset_after_seconds"] is not None:
                    resets_at = instant + timedelta(seconds=window["reset_after_seconds"])
                else:
                    continue
                percent = window["used_percent"]
                if window_name and 0 <= percent <= 100 and resets_at > instant:
                    windows.append(quota_records.QuotaWindow(window_name, float(percent), resets_at))
            if windows:
                results.append(AccountQuota("codex", account, None, tuple(sorted(repos[account])), tuple(sorted(users[account])), instant, tuple(windows)))
        except Exception:
            continue
    return results
