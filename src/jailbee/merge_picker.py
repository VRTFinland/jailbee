"""Fast merge candidates; actual merge preflights remain authoritative."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from jailbee.config import Config
    from jailbee.incus import Incus
    from jailbee.lifecycle import ContainerInfo

MAX_GATHER_AGE_SECONDS = 30.0


def candidates(cfg: Config, incus: Incus, *, interactive: bool) -> list[ContainerInfo]:
    """Use a fresh gathered view, otherwise list without per-container git probes."""
    from jailbee.lifecycle import list_containers
    from jailbee.state_service.cached import read_snapshot

    rows = None
    if interactive:
        snapshot = read_snapshot(cfg.repo_root)
        if snapshot is not None:
            age = (datetime.now(UTC) - snapshot.gathered_at).total_seconds()
            if 0 <= age <= MAX_GATHER_AGE_SECONDS:
                rows = next(
                    (
                        group.containers
                        for group in snapshot.groups
                        if group.prefix == cfg.container_prefix
                        and group.repo_root == str(cfg.repo_root)
                    ),
                    None,
                )
    if rows is None:
        rows = list_containers(cfg, incus, with_git_status=not interactive)
    return [row for row in rows if row.mode != "mount" and row.state == "Running"]
