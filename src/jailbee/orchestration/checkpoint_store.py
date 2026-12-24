"""Checkpoint negotiations in the broker's database, and the messages they owe.

`Ledger` keeps one document per negotiation in `broker.db`, which only the host user can
read, and rewrites those that changed. What a step has to say is stored in the same
transaction as the state that says it, under a fixed id, and only then delivered: a crash in
between delivers it at the next start, and a repeated delivery changes nothing.

Deadlines count on the monotonic clock, which a wall-clock step does not touch and which
goes on while the broker is down. It starts again when the host boots; then the wall clock
says how much time has passed. If that clock was set back past the last change, no time is
left. Never is there more left than when the document was written.
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
from dataclasses import dataclass, fields, is_dataclass
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from jailbee.orchestration.checkpoint_cycle import Cycle
from jailbee.orchestration.checkpoint_messages import Outgoing, hand_over
from jailbee.orchestration.checkpoint_state import Offer, PendingAction
from jailbee.orchestration.child_context import ChildRun
from jailbee.orchestration.store import BrokerStore, StoreError, store_path, write_state

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Callable, Iterator, Mapping

    from jailbee.incus import Incus
    from jailbee.orchestration.checkpoint_series import Owner

log = logging.getLogger(__name__)

PREFIX = "checkpoint:"
OUTGOING = PREFIX + "outgoing"
"""Messages stored with the state behind them that are not known to be delivered yet."""

type Document = dict[str, Any]

# What reading a document of an unexpected shape can raise.
_DAMAGED = (KeyError, TypeError, ValueError, AttributeError, OverflowError, RecursionError)


def log_unreadable(key: str, exc: Exception) -> None:
    """Without a traceback or the error's text: the document may quote an agent's note."""
    kind = type(exc).__name__
    log.warning("dropped an unreadable checkpoint negotiation: %s (%s)", key, kind)


def boot_id() -> str:
    """Which boot of the host the monotonic clock belongs to; empty if that is unknown."""
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
    except OSError:
        return ""


class Moment(NamedTuple):
    """The same instant on both clocks."""

    mono: float
    wall: float


@dataclass(frozen=True)
class Stored:
    """One negotiation as it was found: whose it is, and its state on the present clock."""

    key: str
    own: bool
    owner: str
    run: ChildRun
    cycle: Cycle


class Ledger:
    """What the database holds of the negotiations, and what is still to be delivered."""

    def __init__(self, children: Mapping[str, Owner], own: Mapping[str, Owner]) -> None:
        # The coordinator's negotiations, by the orchestrator's key.
        self._children, self._own = children, own
        self.outgoing: list[Outgoing] = []
        # An input or a restart was announced in this step: it cannot be undone any more.
        self.acted = False
        self._store: BrokerStore | None = None
        self._now = Moment(0.0, 0.0)
        # Each document as last written, without the clock readings beside it.
        self._saved: dict[str, Document] = {}
        self._delivered = False
        # Set while a former broker's documents are there but could not be read.
        self._unread = False

    def begin(self, root: Path, now: Moment) -> None:
        """Start a step. Refused before the stored state is read, which it would overwrite."""
        if self._unread:
            raise StoreError("the stored checkpoint negotiations are not read yet")
        self._open(root, now)

    def ready(self) -> bool:
        return not self._unread

    def _open(self, root: Path, now: Moment) -> None:
        if self._store is None:
            self._store = BrokerStore(store_path(root))
        self._now = now
        self.acted = self._delivered = False

    def undoable(self) -> bool:
        """Whether nobody outside the broker has seen anything of this step."""
        return not (self.acted or self._delivered)

    # -- writing -------------------------------------------------------

    def _entries(self) -> Iterator[Stored]:
        for owners, own in ((self._children, False), (self._own, True)):
            for key, owner in owners.items():
                for run, cycle in owner.cycles.items():
                    yield Stored(_key(own, key, run), own, key, run, cycle)

    def changes(self) -> dict[str, Document | None]:
        """What `write` must store, None for a document to delete."""
        found = {entry.key: _document(entry) for entry in self._entries()}
        if self.outgoing:
            found[OUTGOING] = {"messages": [_plain(message) for message in self.outgoing]}
        changed: dict[str, Document | None] = {
            key: document for key, document in found.items() if self._saved.get(key) != document
        }
        return {**changed, **dict.fromkeys(self._saved.keys() - found.keys())}

    def write(self, con: sqlite3.Connection, changes: dict[str, Document | None]) -> None:
        """Write inside the caller's transaction; report its success with `written`."""
        clock = {"boot": boot_id(), "mono": self._now.mono, "wall": self._now.wall}
        for key, document in changes.items():
            write_state(con, key, None if document is None else {"clock": clock, **document})

    def written(self, changes: dict[str, Document | None]) -> None:
        for key, document in changes.items():
            if document is None:
                del self._saved[key]
            else:
                self._saved[key] = document

    def save(self) -> None:
        """Bring the database up to date; raises `StoreError`."""
        changes = self.changes()
        if not changes or self._store is None:
            return
        with self._store.transaction() as con:
            self.write(con, changes)
        self.written(changes)

    def intend(self) -> None:
        """Store that an input or a restart comes next. If that raises, it must not."""
        self.save()
        self.acted = True

    def deliver(self, incus: Incus, root: Path, *, now: datetime, seq: Iterator[int]) -> None:
        """Hand over what is stored. Raises for the first that fails, and keeps the rest.

        One that nobody could ever deliver is dropped, or it would hold up all the others.
        """
        while self.outgoing:
            try:
                hand_over(incus, root, self.outgoing[0], now=now, seq=next(seq))
            except _DAMAGED as exc:
                message, kind = self.outgoing[0].id, type(exc).__name__
                log.warning("dropped an undeliverable checkpoint message: %s (%s)", message, kind)
            del self.outgoing[0]
            self._delivered = True

    # -- reading -------------------------------------------------------

    def load(self, root: Path, now: Moment) -> list[Stored]:
        """Everything a former broker left. An unreadable document is dropped.

        If its agent waits for an action, and can still be identified, the rest of the
        document stays until that agent is told: see `_waiting`.
        """
        self._unread = True
        self._open(root, now)
        assert self._store is not None
        documents: dict[str, object] = {}
        for raw_key, raw in self._store.kv_raw(PREFIX):
            try:
                key = raw_key.decode()
            except UnicodeDecodeError as exc:
                log_unreadable(ascii(raw_key), exc)  # It cannot be named, so it stays.
                continue
            try:
                documents[key] = json.loads(raw.decode())
            except (ValueError, RecursionError):
                documents[key] = None  # Not even JSON.
        self._unread = False
        boot = boot_id()
        found = []
        for key, document in documents.items():
            try:
                if not isinstance(document, dict):
                    raise ValueError("not an object")
                clock = document.pop("clock", None)
                self._saved[key] = document
                if key == OUTGOING:
                    self.outgoing = _messages(document["messages"])
                    continue
                try:
                    found.append(_stored(key, document, _translation(clock, boot, now)))
                except _DAMAGED as exc:
                    log_unreadable(key, exc)
                    if (waiting := _waiting(key, document, now)) is not None:
                        found.append(waiting)
            except _DAMAGED as exc:
                if key not in self._saved or key == OUTGOING:
                    log_unreadable(key, exc)
                self._saved.setdefault(key, {})
        return found


def _messages(stored: list[object]) -> list[Outgoing]:
    readable = []
    for message in stored:
        try:
            readable.append(_checked(Outgoing, message))
        except _DAMAGED as exc:
            log.warning("dropped an unreadable checkpoint message (%s)", type(exc).__name__)
    return readable


def _key(own: bool, owner: str, run: ChildRun) -> str:
    return f"{PREFIX}{'own' if own else 'child'}:{owner}:{json.dumps(run)}"


def _document(entry: Stored) -> Document:
    return {
        "own": entry.own,
        "owner": entry.owner,
        "run": list(entry.run),
        "cycle": _plain(entry.cycle),
    }


_NEVER = "never"


def _plain(value: Any) -> Any:
    """`value` in the types of JSON."""
    if is_dataclass(value):
        return {item.name: _plain(getattr(value, item.name)) for item in fields(value)}
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    return _NEVER if value == math.inf else value


def _translation(clock: Document, boot: str, now: Moment) -> Callable[[Any], float | None]:
    """How to read a stored deadline on the present monotonic clock."""
    then = Moment(float(clock["mono"]), float(clock["wall"]))
    same_boot = bool(boot) and clock["boot"] == boot
    passed = now.wall - then.wall

    def present(value: Any) -> float | None:
        if value is None:
            return None
        if value == _NEVER:
            return math.inf
        if math.isnan(at := float(value)):
            raise ValueError("not a time")
        if same_boot:
            return at
        # The wall clock was set back: how much time has passed is unknown, so none is left.
        left = at - then.mono - passed if passed >= 0 else 0.0
        return now.mono + left

    return present


_MONOTONIC = {
    "cycle": ("deadline",),
    "held": ("due", "settles_by"),
    "pending": ("deadline", "interrupted", "complete_by"),
}
"""The times on the monotonic clock; every other one is wall time."""


def _checked[T](kind: type[T], data: object) -> T:
    """Build `kind` from JSON types; raises `ValueError` unless every field has its type.

    A field that this version does not know is ignored; one that is missing takes its
    default, if it has one.
    """
    from pydantic import TypeAdapter

    return TypeAdapter(kind).validate_json(json.dumps(data), strict=True)


def _stored(key: str, document: Document, present: Callable[[Any], float | None]) -> Stored:
    def timed(name: str, data: Document) -> Document:
        return {**data, **{at: present(data[at]) for at in _MONOTONIC[name] if at in data}}

    cycle = timed("cycle", document["cycle"])
    for part in ("held", "pending"):
        if cycle.get(part) is not None:
            cycle[part] = timed(part, cycle[part])
    return _checked(Stored, {**document, "cycle": cycle, "key": key})


def _waiting(key: str, document: Document, now: Moment) -> Stored | None:
    """What is left of a damaged document whose agent waits for its action, if it does.

    Its accepted checkpoint is kept if that can be read. Otherwise only so much that the agent
    hears that nothing is coming, or, unless the action has certainly not begun, that this is
    not known. Without the agent's session nobody is spoken to.
    """
    cycle = document["cycle"]
    pending = cycle.get("pending")
    if not cycle["session_id"] or (pending is None and cycle.get("held") is None):
        return None
    base = {name: cycle[name] for name in ("action", "configured", "session_id")}
    base["deadline"] = None

    def none_left(value: Any) -> float | None:
        return None if value is None else now.mono

    with contextlib.suppress(*_DAMAGED):
        if pending is not None:
            return _stored(key, {**document, "cycle": {**base, "pending": pending}}, none_left)
    known = pending if isinstance(pending, dict) else {}
    unused = pending is None or (known.get("begun") is False and known.get("submitted", 0) is None)
    note = known.get("note")
    reduced = PendingAction(
        note=note if isinstance(note, str) else "(it could not be read)",
        offer=Offer("", "", datetime.fromtimestamp(now.wall, UTC), "", 0),
        deadline=now.mono,
        completion_seconds=0.0,
        begun=not unused,
    )
    return _stored(key, {**document, "cycle": {**base, "pending": _plain(reduced)}}, none_left)
