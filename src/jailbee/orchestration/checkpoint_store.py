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

import json
import logging
import math
from dataclasses import dataclass, fields, is_dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from jailbee.orchestration.checkpoint_actions import Offer, PendingAction, Submitted
from jailbee.orchestration.checkpoint_cycle import Cycle
from jailbee.orchestration.checkpoint_held import Held
from jailbee.orchestration.checkpoint_messages import Outgoing, hand_over
from jailbee.orchestration.store import BrokerStore, StoreError, store_path, write_state

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Callable, Iterator, Mapping

    from jailbee.incus import Incus
    from jailbee.orchestration.checkpoint_series import Owner
    from jailbee.orchestration.child_context import ChildRun


log = logging.getLogger(__name__)

PREFIX = "checkpoint:"
OUTGOING = PREFIX + "outgoing"
"""Messages stored with the state behind them that are not known to be delivered yet."""

type Document = dict[str, Any]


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
                    yield Stored(own, key, run, cycle)

    def changes(self) -> dict[str, Document | None]:
        """What `write` must store, None for a document to delete."""
        found = {_key(entry): _document(entry) for entry in self._entries()}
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
        """Hand over what is stored. Raises for the first that fails, and keeps the rest."""
        while self.outgoing:
            hand_over(incus, root, self.outgoing[0], now=now, seq=next(seq))
            del self.outgoing[0]
            self._delivered = True

    # -- reading -------------------------------------------------------

    def load(self, root: Path, now: Moment) -> list[Stored]:
        """Everything a former broker left. An unreadable document is dropped."""
        self._unread = True
        self._open(root, now)
        assert self._store is not None
        documents: dict[str, object] = {}
        for key in self._store.kv_keys(PREFIX):
            try:
                documents[key] = self._store.kv_get(key)
            except ValueError:
                documents[key] = None  # Not even JSON.
        self._unread = False
        boot = boot_id()
        found = []
        for key, document in documents.items():
            try:
                if not isinstance(document, dict):
                    raise ValueError("not an object")
                clock = document.pop("clock")
                self._saved[key] = document
                if key == OUTGOING:
                    self.outgoing = [
                        Outgoing(**_known(Outgoing, message)) for message in document["messages"]
                    ]
                    continue
                present = _translation(clock, boot, now)
                found.append(_stored(document, present))
            except (KeyError, TypeError, ValueError, AttributeError):
                # The document may quote an agent's note: name nothing but its key.
                log.warning("dropped an unreadable checkpoint negotiation: %s", key)
                self._saved.setdefault(key, {})
        return found


def _key(entry: Stored) -> str:
    role = "own" if entry.own else "child"
    return f"{PREFIX}{role}:{entry.owner}:{json.dumps(entry.run)}"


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
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    return _NEVER if value == math.inf else value


def _known(cls: type, data: Document) -> Document:
    """Only the fields this version knows; one that is missing takes its default."""
    return {item.name: data[item.name] for item in fields(cls) if item.name in data}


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
        if same_boot:
            return float(value)
        # The wall clock was set back: how much time has passed is unknown, so none is left.
        left = float(value) - then.mono - passed if passed >= 0 else 0.0
        return now.mono + left

    return present


def _stored(document: Document, present: Callable[[Any], float | None]) -> Stored:
    data = _known(Cycle, document["cycle"])
    data["deadline"] = present(data["deadline"])
    data["failures"] = tuple(data.get("failures", ()))
    if (pending := data.get("pending")) is not None:
        data["pending"] = _pending(pending, present)
    if (held := data.get("held")) is not None:
        held = _known(Held, held)
        held["offer"] = _offer(held["offer"])
        held["due"] = present(held["due"])
        held["settles_by"] = present(held.get("settles_by"))
        data["held"] = Held(**held)
    uuid, boot, restarted = document["run"]
    return Stored(document["own"], document["owner"], (uuid, boot, restarted), Cycle(**data))


def _offer(data: Document) -> Offer:
    data = _known(Offer, data)
    return Offer(**{**data, "accepted_at": datetime.fromisoformat(data["accepted_at"])})


def _pending(data: Document, present: Callable[[Any], float | None]) -> PendingAction:
    data = _known(PendingAction, data)
    data["offer"] = _offer(data["offer"])
    data["deadline"] = present(data["deadline"])
    for name in ("interrupted", "complete_by"):
        data[name] = present(data.get(name))
    for name in ("submitted", "intent"):
        if (entry := data.get(name)) is not None:
            data[name] = _submitted(entry)
    return PendingAction(**data)


def _submitted(data: Document) -> Submitted:
    data = _known(Submitted, data)
    pid, start = data["process"]
    at = datetime.fromisoformat(data["at"])
    return Submitted(**{**data, "process": (pid, start), "at": at})
