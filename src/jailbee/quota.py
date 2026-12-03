"""Host-side account quota snapshots collected from Claude statusline records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast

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
    if not rows:
        return []

    homes: dict[str, Path] = {cfg.container_prefix: CLAUDE.config_home(cfg)}
    for prefix, root in engine.registered_repos():
        if prefix == cfg.container_prefix or not root.is_dir():
            continue
        try:
            homes[prefix] = CLAUDE.config_home(load_repo_config(root))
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

    grouped: dict[str, dict[str, object]] = {}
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
        account = row.slot.email or row.slot.name
        key = f"{row.agent}:{account}"
        existing = grouped.get(key)
        if existing is None:
            grouped[key] = {
                "agent": row.agent,
                "account": account,
                "group": row.group,
                "repos": set(row.repos),
                "containers": set(row.containers),
                "observed_at": newest.observed_at,
                "windows": windows,
            }
        else:
            existing["repos"].update(row.repos)  # type: ignore[union-attr]
            existing["containers"].update(row.containers)  # type: ignore[union-attr]
            if newest.observed_at > existing["observed_at"]:  # type: ignore[operator]
                existing["observed_at"] = newest.observed_at
                existing["windows"] = windows

    return [
        AccountQuota(
            agent=item["agent"],  # type: ignore[arg-type]
            account=item["account"],  # type: ignore[arg-type]
            group=item["group"],  # type: ignore[arg-type]
            repos=tuple(sorted(item["repos"])),  # type: ignore[arg-type]
            containers=tuple(sorted(item["containers"])),  # type: ignore[arg-type]
            observed_at=item["observed_at"],  # type: ignore[arg-type]
            windows=item["windows"],  # type: ignore[arg-type]
        )
        for item in sorted(grouped.values(), key=lambda value: (str(value["account"]), str(value["group"])))
    ]
