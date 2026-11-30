"""State-service-owned message drafts shared by every web dashboard of the user.

A draft is opaque text keyed by repository prefix, agent, session and an
optional message id. Writes are last-write-wins in the order the service
receives them; each gets the next ``revision``, the write's time in
microseconds raised past the previous one: increasing across restarts, even
once the newest draft is gone, and telling a viewer nothing about writes to
other repositories. A write names the revision it is based on and is refused
as stale when it would overwrite another writer's newer draft (see
`DraftStore.stale`): a device back from offline takes the stored copy instead.
A clear is kept as an empty draft for a while so a client that follows the
session hears of it.

Each repository's drafts are bounded by count and by encoded size; a write
evicts the oldest of its own repository only, never another's.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from jailbee.state_service.protocol import Draft, DraftKey, Drafts, DraftUpdate, Snapshot, encode

MAX_DRAFT_CHARS = 256 * 1024
"""Longest draft content accepted; a longer write is refused, not truncated."""
MAX_KEY_CHARS = 512
MAX_ORIGIN_CHARS = 128
MAX_PREFIX_DRAFTS = 200
"""Stored drafts per repository at most; its least recently written go first."""
MAX_PREFIX_BYTES = 8 * 1024 * 1024
"""A repository's drafts encode to at most this many wire bytes (non-ASCII
escapes included); its least recently written go first. One draft encodes to
well under it (``MAX_DRAFT_CHARS`` of 12-byte escapes is 3 MiB)."""
MAX_REPLAY_LINE_BYTES = 4 * 1024 * 1024
"""A connect replay is split into lines of about this many bytes at most (one
draft alone may come close), far below the wire's line limit."""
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
    """What became of a writer's newest write to a draft: stored (at
    ``revision``), or refused (``stale``: another writer's draft is newer)."""

    client_revision: int
    refused: bool = False
    revision: int = 0
    stale: bool = False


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
        and 0 <= update.base_revision < 2**63
        and len(update.content) <= MAX_DRAFT_CHARS
        and 0 < len(update.origin) <= MAX_ORIGIN_CHARS
        and len(update.writer) <= MAX_ORIGIN_CHARS
        and all(0 < len(part) <= MAX_KEY_CHARS for part in (key.prefix, key.agent, key.session_id))
        and (key.message_id is None or 0 < len(key.message_id) <= MAX_KEY_CHARS)
    )


def replay_lines(drafts: list[Draft]) -> list[Drafts]:
    """``drafts`` as a connect replay: `Drafts` lines, the first ``full``,
    every one but the last with ``more``."""
    chunks: list[list[Draft]] = [[]]
    size = 0
    for draft in drafts:
        draft_size = encoded_size(draft)
        if chunks[-1] and size + draft_size > MAX_REPLAY_LINE_BYTES:
            chunks.append([])
            size = 0
        chunks[-1].append(draft)
        size += draft_size
    return [
        Drafts(chunk, full=True, more=index < len(chunks) - 1) for index, chunk in enumerate(chunks)
    ]


def encoded_size(draft: Draft) -> int:
    """Wire bytes ``draft`` adds to a `Drafts` line, about."""
    return len(encode(Drafts([draft])))


def _microseconds(now: datetime) -> int:
    return int(now.timestamp() * 1_000_000)


class DraftStore:
    def __init__(self, entries: Iterable[Draft] = ()) -> None:
        self.entries: dict[DraftKey, Draft] = {}
        self._sizes: dict[DraftKey, int] = {}
        self.revision = 0
        for entry in sorted(entries, key=lambda entry: entry.revision):
            self._put(entry)
            self.revision = max(self.revision, entry.revision)
        for prefix in {key.prefix for key in self.entries}:
            self._cap(prefix)
        # Repository prefixes the last gathers did not list: since when, how many gathers.
        self._absent: dict[str, tuple[datetime, int]] = {}

    def stale(self, update: DraftUpdate, now: datetime) -> bool:
        """Whether ``update`` is based on an older draft than the stored one:
        another writer's draft newer than its base is stored, or the draft it
        saw is gone and may have been a clear since pruned (its base older
        than a clear is kept; a draft gone sooner was dropped, not cleared,
        and the writer keeps its text). A writer's own newer write, by its
        connection or its tab, never makes its next one stale."""
        current = self.entries.get(update.key)
        if current is None:
            horizon = _microseconds(now - MAX_CLEARED_AGE)
            return 0 < update.base_revision <= horizon
        own = current.origin == update.origin or (
            update.writer != "" and current.writer == update.writer
        )
        return not own and current.revision > update.base_revision

    def update(self, update: DraftUpdate, now: datetime) -> tuple[Draft | None, list[DraftKey]]:
        """Store ``update`` as the newest write: the stored draft (None when the
        update is refused) and the keys of its repository dropped to stay
        within its bounds. Staleness is the caller's to check first."""
        if not valid_update(update):
            return None, []
        self.revision = max(self.revision + 1, _microseconds(now))
        draft = Draft(
            update.key,
            update.content,
            self.revision,
            update.origin,
            update.client_revision,
            now,
            update.writer,
        )
        self._put(draft)
        return draft, self._cap(update.key.prefix, keep=update.key)

    def _put(self, draft: Draft) -> None:
        self.entries[draft.key] = draft
        self._sizes[draft.key] = encoded_size(draft)

    def _drop(self, key: DraftKey) -> None:
        del self.entries[key]
        del self._sizes[key]

    def _cap(self, prefix: str, keep: DraftKey | None = None) -> list[DraftKey]:
        own = sorted(
            (entry for entry in self.entries.values() if entry.key.prefix == prefix),
            key=lambda entry: entry.revision,
        )
        count = len(own)
        size = sum(self._sizes[entry.key] for entry in own)
        evicted: list[DraftKey] = []
        for entry in own:
            if count <= MAX_PREFIX_DRAFTS and size <= MAX_PREFIX_BYTES:
                break
            if entry.key == keep:
                continue
            evicted.append(entry.key)
            count -= 1
            size -= self._sizes[entry.key]
            self._drop(entry.key)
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
                self._drop(key)
                removed.append(key)
        for prefix in gone:
            self._absent.pop(prefix, None)
        return removed
