"""The user's recent use of repositories and containers (#239).

A frontend reports use with a `Visit`; the state service also records one for
each dashboard action it hosts. The order, most recent first, rides on every
snapshot so the web menus can list what the user just worked in on top, the
same on every device. Stdlib only: persistence lives in `jailbee.db.recent_use`.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from jailbee.state_service.protocol import Snapshot

# A target is pruned once it has been missing from this many gathers in a row,
# spanning at least this long: a briefly unloadable repository keeps its place.
PRUNE_AFTER_SNAPSHOTS = 3
PRUNE_AFTER = timedelta(minutes=5)

UseKey = tuple[str, str]
"""(repository prefix, container name); the name is "" for the repository itself."""


@dataclass(frozen=True)
class Use:
    prefix: str
    container: str
    used_at: datetime

    @property
    def key(self) -> UseKey:
        return (self.prefix, self.container)


class RecentUse:
    """Last use per repository and container; ``used_at`` strictly increases,
    so two visits in the same instant keep their order."""

    def __init__(self, entries: Iterable[Use] = ()) -> None:
        self.entries: dict[UseKey, Use] = {use.key: use for use in entries}
        self._absent: dict[UseKey, tuple[datetime, int]] = {}

    def visit(self, prefix: str, container: str | None, now: datetime) -> list[Use]:
        """Record use of ``prefix`` (and its ``container``); the changed entries."""
        newest = max((use.used_at for use in self.entries.values()), default=None)
        at = now if newest is None or now > newest else newest + timedelta(microseconds=1)
        changed = [Use(prefix, "", at)]
        if container:
            changed.append(Use(prefix, container, at))
        for use in changed:
            self.entries[use.key] = use
            self._absent.pop(use.key, None)
        return changed

    def observe(self, snapshot: Snapshot) -> list[UseKey]:
        """Prune targets gone for good by ``snapshot``; the removed keys."""
        present: set[UseKey] = set()
        for group in snapshot.groups:
            present.add((group.prefix, ""))
            present.update((group.prefix, info.name) for info in group.containers)
        for key in self.entries.keys() - present:
            since, seen = self._absent.get(key, (snapshot.gathered_at, 0))
            self._absent[key] = (since, seen + 1)
        for key in self._absent.keys() & present:
            del self._absent[key]
        gone = [
            key
            for key, (since, seen) in self._absent.items()
            if seen >= PRUNE_AFTER_SNAPSHOTS and snapshot.gathered_at - since >= PRUNE_AFTER
        ]
        for key in gone:
            del self._absent[key]
            self.entries.pop(key, None)
        return gone

    def repositories(self) -> list[str]:
        """Used repository prefixes, most recent first."""
        return [use.prefix for use in self._ordered() if not use.container]

    def containers(self) -> dict[str, list[str]]:
        """Per repository, its used container names, most recent first."""
        order: dict[str, list[str]] = {}
        for use in self._ordered():
            if use.container:
                order.setdefault(use.prefix, []).append(use.container)
        return order

    def _ordered(self) -> list[Use]:
        return sorted(self.entries.values(), key=lambda use: use.used_at, reverse=True)
