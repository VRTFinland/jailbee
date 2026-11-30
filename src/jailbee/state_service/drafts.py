"""State-service-owned message drafts shared by every web dashboard of the user.

A draft is opaque text keyed by repository prefix, agent, session and an
optional message id. Writes are last-write-wins in the order the service
receives them; each gets the next ``revision``. A clear is kept as an empty
draft for a while so a client that follows the session hears of it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from jailbee.state_service.protocol import Draft, DraftKey, DraftUpdate, Snapshot

MAX_DRAFT_CHARS = 256 * 1024
"""Longest draft content accepted; a longer write is refused, not truncated."""
MAX_KEY_CHARS = 512
MAX_ORIGIN_CHARS = 128
MAX_DRAFTS = 1000
"""Stored drafts at most; the least recently written are dropped first."""
MAX_DRAFT_AGE = timedelta(days=30)
"""A draft nobody wrote to for this long is dropped."""
MAX_CLEARED_AGE = timedelta(days=1)
"""How long a cleared draft is kept so late clients still hear of the clear."""
ORPHAN_DRAFTS_AFTER = timedelta(minutes=5)
ORPHAN_DRAFTS_SNAPSHOTS = 3
"""How long, and over how many gathers in a row, a draft's repository must be
missing from the gathered snapshot before its drafts are dropped."""


@dataclass(frozen=True)
class DraftOutcome:
    """What became of a writer's newest write to a draft: stored, or refused."""

    client_revision: int
    refused: bool = False


@dataclass(frozen=True)
class DraftView:
    """One consistent read of a state-service connection's drafts.

    ``outcomes`` are one writer's (by origin), taken together with ``drafts``
    so a write never shows as stored before, or after, the drafts it changed.
    ``connection`` numbers the service connection the replay came on: a write
    sent on an earlier one, and not in ``outcomes``, may have been lost.
    """

    drafts: dict[DraftKey, Draft]
    outcomes: dict[DraftKey, DraftOutcome]
    connection: int


def valid_update(update: DraftUpdate) -> bool:
    key = update.key
    return (
        0 <= update.client_revision < 2**63
        and len(update.content) <= MAX_DRAFT_CHARS
        and 0 < len(update.origin) <= MAX_ORIGIN_CHARS
        and all(0 < len(part) <= MAX_KEY_CHARS for part in (key.prefix, key.agent, key.session_id))
        and (key.message_id is None or 0 < len(key.message_id) <= MAX_KEY_CHARS)
    )


class DraftStore:
    def __init__(self, entries: Iterable[Draft] = ()) -> None:
        self.entries: dict[DraftKey, Draft] = {entry.key: entry for entry in entries}
        self.revision = max((entry.revision for entry in self.entries.values()), default=0)
        # Repository prefixes the last gathers did not list: since when, how many gathers.
        self._absent: dict[str, tuple[datetime, int]] = {}

    def update(self, update: DraftUpdate, now: datetime) -> tuple[Draft | None, list[DraftKey]]:
        """Store ``update`` as the newest write: the stored draft (None when the
        update is refused) and the keys dropped to stay within ``MAX_DRAFTS``."""
        if not valid_update(update):
            return None, []
        self.revision += 1
        draft = Draft(
            update.key,
            update.content,
            self.revision,
            update.origin,
            update.client_revision,
            now,
        )
        self.entries[update.key] = draft
        return draft, self._cap()

    def _cap(self) -> list[DraftKey]:
        oldest = sorted(self.entries.values(), key=lambda entry: entry.revision)
        evicted = [entry.key for entry in oldest[: max(0, len(self.entries) - MAX_DRAFTS)]]
        for key in evicted:
            del self.entries[key]
        return evicted

    def observe(self, snapshot: Snapshot) -> list[DraftKey]:
        """Prune by ``snapshot``: aged drafts, and drafts of a repository gone
        for good. Returns the removed keys."""
        present = {group.prefix for group in snapshot.groups}
        removed: list[DraftKey] = []
        for prefix in {key.prefix for key in self.entries} - present:
            since, seen = self._absent.get(prefix, (snapshot.gathered_at, 0))
            self._absent[prefix] = (since, seen + 1)
        for prefix in list(self._absent):
            if prefix in present or all(key.prefix != prefix for key in self.entries):
                del self._absent[prefix]
        gone = {
            prefix
            for prefix, (since, seen) in self._absent.items()
            if seen >= ORPHAN_DRAFTS_SNAPSHOTS
            and snapshot.gathered_at - since >= ORPHAN_DRAFTS_AFTER
        }
        for key, entry in list(self.entries.items()):
            age = snapshot.gathered_at - entry.updated_at
            if (
                key.prefix in gone
                or age >= MAX_DRAFT_AGE
                or (not entry.content and age >= MAX_CLEARED_AGE)
            ):
                del self.entries[key]
                removed.append(key)
        for prefix in gone:
            self._absent.pop(prefix, None)
        return removed
