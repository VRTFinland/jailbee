"""Host-side account quota snapshots collected from Claude statusline records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.error import HTTPError

from jailbee import quota_records

if TYPE_CHECKING:
    from jailbee.config import Config
    from jailbee.dashboard.model import RepoGroup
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


def scoped_rows(rows: list[AccountQuota], groups: list[RepoGroup]) -> list[AccountQuota]:
    """Keep visible memberships and one stable account set for snapshots and refreshes."""
    from dataclasses import replace

    prefixes = {group.prefix for group in groups}
    containers = {c.name: group.prefix for group in groups for c in group.containers}
    result = []
    for row in rows:
        repos = tuple(sorted(set(row.repos) & prefixes))
        names = tuple(sorted(name for name in row.containers if containers.get(name) in repos))
        if repos or names:
            result.append(replace(row, repos=repos, containers=names))
    return result


def collect(
    cfg: Config,
    gcfg: GlobalConfig,
    incus: Incus,
    *,
    now: datetime | None = None,
    probe_codex: bool = True,
    prefixes: set[str] | None = None,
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
        if (
            prefix == cfg.container_prefix
            or (prefixes is not None and prefix not in prefixes)
            or not root.is_dir()
        ):
            continue
        try:
            configs[prefix] = load_repo_config(root)
            homes[prefix] = CLAUDE.config_home(configs[prefix])
        except Exception:
            continue

    by_fingerprint: dict[str, list[quota_records.QuotaRecord]] = {}
    for home in set(homes.values()):
        for record in quota_records.read_records(home):
            if record.grant_fingerprint is None or record.observed_at > instant:
                continue
            previous = by_fingerprint.setdefault(record.grant_fingerprint, [])
            previous.append(record)

    membership = _membership(configs, incus)
    from jailbee.accounts.models import Identity, slug_for

    grouped: dict[
        tuple[str, Identity | str],
        tuple[str, str | None, set[str], set[str], list[quota_records.QuotaRecord]],
    ] = {}
    for row in rows:
        if row.holder is None or row.slot is None or not row.slot.live:
            continue
        credential = engine.login_of(CLAUDE, engine.credential_in(CLAUDE, row.holder))
        fingerprint = engine.grant_fingerprint(CLAUDE, credential)
        if fingerprint is None:
            continue
        identity = getattr(row, "identity", None)
        key = (row.agent, identity if identity is not None else fingerprint)
        containers = {c for c in row.containers if membership.get(c, (None, None))[1] == "claude"}
        repos = set(row.repos) | {membership[c][0] for c in containers}
        if key not in grouped:
            account = slug_for(identity) if identity is not None else row.slot.name
            grouped[key] = (account, row.group, set(), set(), [])
        account, group, all_repos, all_containers, records = grouped[key]
        all_repos.update(repos)
        all_containers.update(containers)
        observations = by_fingerprint.get(fingerprint, [])
        latest = max(
            (record for record in observations if record.windows),
            key=lambda record: record.observed_at,
            default=None,
        )
        if latest is None:
            latest = max(observations, key=lambda record: record.observed_at, default=None)
        if latest is not None:
            records.append(latest)

    native = []
    for (agent, identity), (account, group, repos, containers, records) in grouped.items():
        if not records:
            continue
        newest = max(records, key=lambda record: record.observed_at)
        windows = tuple(window for window in newest.windows if window.resets_at > instant)
        if not windows:
            continue
        # Full organization IDs disambiguate even identical truncated slot slugs.
        if sum(other[0] == account for other in grouped.values()) > 1:
            if isinstance(identity, Identity):
                account = f"{identity.email}#{identity.org_uuid or 'no-org'}"
            else:
                account = f"{account} ({identity})"
        native.append(
            AccountQuota(
                agent,
                account,
                group,
                tuple(sorted(repos)),
                tuple(sorted(containers)),
                newest.observed_at,
                windows,
            )
        )
    return sorted(
        [*native, *_codex(configs, membership, incus, instant, probe_codex)],
        key=lambda row: (row.account, row.group or ""),
    )


def _membership(configs: dict[str, Config], incus: Incus) -> dict[str, tuple[str, str]]:
    from jailbee.autostart import effective_runner, litellm_autostart_on
    from jailbee.orchestration.labels import RUNNER
    from jailbee.orchestration.runner import parse_runner_label

    result: dict[str, tuple[str, str]] = {}
    try:
        instances = incus.list_containers(fast=True)
        for raw in instances:
            prefix = next(
                (
                    p[:-5]
                    for p in (raw.get("profiles") or [])
                    if p.endswith("-base") and p[:-5] in configs
                ),
                None,
            )
            if prefix is None or not isinstance(raw.get("name"), str):
                continue
            cfg = configs[prefix]
            runner = parse_runner_label((raw.get("config") or {}).get(RUNNER))
            runner = effective_runner(
                cfg, runner, cfg.orchestration_view().default_runner, warn=False
            )
            if runner is not None:
                profile = (
                    (runner.profile or cfg.litellm_view().config.default_profile)
                    if runner.agent == "claude-jb"
                    else "claude"
                )
            else:
                profile = (
                    cfg.litellm_view().config.default_profile
                    if litellm_autostart_on(cfg)
                    else "claude"
                )
            result[raw["name"]] = (prefix, profile)
    except Exception:
        pass
    return result


def _codex(
    configs: dict[str, Config],
    membership: dict[str, tuple[str, str]],
    incus: Incus,
    instant: datetime,
    probe_codex: bool,
) -> list[AccountQuota]:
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
                    users.setdefault(account, set()).update(
                        name
                        for name, value in membership.items()
                        if value == (prefix, profile.name)
                    )
        except Exception:
            continue
    if not candidates:
        return []
    ip = None
    if probe_codex:
        try:
            ip = loose_bridge_host_ip(incus, 1)
        except Exception:
            pass
    results = []
    for account, models in candidates.items():
        try:
            cache = litellm_state.state_dir() / litellm_state.check_account(account) / "quota.json"
            cached = litellm_quota.read_cache(cache, instant.timestamp(), fresh=probe_codex)
            observed = datetime.fromtimestamp(cached[0], UTC) if cached else instant
            parsed = cached[1] if cached else None
            if parsed is None and probe_codex and ip:
                with litellm_quota.cache_lock(cache):
                    cached = litellm_quota.read_cache(cache, instant.timestamp(), concurrent=True)
                    if cached:
                        observed = datetime.fromtimestamp(cached[0], UTC)
                        parsed = cached[1]
                    else:
                        port = litellm_state.known_port(account)
                        key = litellm_state.master_key_path(account).read_text().strip()
                        if port is None or not key:
                            continue
                        for _, model in sorted(models):
                            try:
                                headers = litellm_quota.http_fetch(
                                    f"http://{ip}:{port}", key, model
                                )
                            except HTTPError as error:
                                with error:
                                    headers = {
                                        name.lower(): value for name, value in error.headers.items()
                                    }
                            parsed = litellm_quota.parse_headers(headers) if headers else None
                            if parsed:
                                litellm_quota.write_cache(cache, instant.timestamp(), parsed)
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
                    resets_at = observed + timedelta(seconds=window["reset_after_seconds"])
                else:
                    continue
                percent = window["used_percent"]
                if window_name and 0 <= percent <= 100 and resets_at > instant:
                    windows.append(
                        quota_records.QuotaWindow(window_name, float(percent), resets_at)
                    )
            if windows:
                results.append(
                    AccountQuota(
                        "codex",
                        account,
                        None,
                        tuple(sorted(repos[account])),
                        tuple(sorted(users[account])),
                        observed,
                        tuple(windows),
                    )
                )
        except Exception:
            continue
    return results
