"""Broker state files: the request queue and per-recipient pending directories."""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import tempfile
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any, Literal, cast

from jailbee.db import state_dir
from jailbee.orchestration.store import import_json_document

if TYPE_CHECKING:
    from collections.abc import Collection
    from pathlib import Path

log = logging.getLogger(__name__)

RESERVATIONS_FILE = "reservations.json"
QUEUE_FILE = "queue.json"
WATCH_FILE = "watch.json"
_QUEUE_VERSION = 1


@dataclass(frozen=True)
class QueuedRequest:
    """A spawn request waiting for a free slot; `rights` is `ChildRights` as JSON."""

    manifest_id: str
    child_full: str
    kind: Literal["fork", "new", "pr", "restart"]
    commit: str | None
    queued_at: str
    branch: str
    base: str | None
    prompt: str
    rights: dict[str, object]
    # `Runner` as JSON; defaults keep queue files written before runners loadable.
    runner: dict[str, object] | None = None
    runner_set: bool = False
    on_done: str | None = None
    checkpoint: str | None = None
    autostart_profile: str | None = None
    ref: str | None = None
    pr: int | None = None
    pr_base: str | None = None
    fork_base: str | None = None
    fork_base_pinned: bool = False
    fork_base_explicit: str | None = None
    resume: str | None = None
    services: list[str] | None = None
    warm_paths: list[str] | None = None


@dataclass(frozen=True)
class Reservation:
    """A broker-started create, independent of its best-effort job row."""

    child_full: str
    pid: int
    started_at: str


def load_reservations(root: Path) -> dict[str, list[Reservation]]:
    """Load create reservations; missing/corrupt files yield an empty store.

    Raises PendingImportError while the legacy import cannot finish: an empty
    answer would undercount slots and let spawns exceed the cap.
    """
    raw = import_json_document(root, RESERVATIONS_FILE, _validate_reservations, strict=True).kv_get(
        RESERVATIONS_FILE
    )
    if raw is None:
        return {}
    groups = cast(dict[str, Any], raw)["reservations"]
    result: dict[str, list[Reservation]] = {}
    for recipient, items in groups.items():
        if not isinstance(items, list):
            continue
        entries = []
        for item in items:
            try:
                entry = Reservation(**item)
            except TypeError:
                continue
            if (
                isinstance(entry.child_full, str)
                and type(entry.pid) is int
                and isinstance(entry.started_at, str)
            ):
                entries.append(entry)
        if entries:
            result[recipient] = entries
    return result


def save_reservations(root: Path, reservations: dict[str, list[Reservation]]) -> None:
    """Atomically persist reservations, omitting empty lists."""
    payload = {
        "version": 1,
        "reservations": {k: [asdict(r) for r in v] for k, v in reservations.items() if v},
    }
    import_json_document(root, RESERVATIONS_FILE, _validate_reservations, for_write=True).kv_put(
        RESERVATIONS_FILE, payload
    )


def reservation_alive(pid: int) -> bool:
    """Probe a create worker, reaping exited workers parented by this broker."""
    from jailbee import background

    if pid <= 0:
        return False
    try:
        waited, _status = os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        return background.worker_alive(pid)
    except OverflowError:
        return False  # Corrupt state cannot name a process outside pid_t's range.
    return waited == 0


def state_root() -> Path:
    """Return the orchestration state directory, creating it on demand."""
    root = state_dir() / "orchestration"
    root.mkdir(parents=True, exist_ok=True)
    return root


def pending_dir(root: Path, recipient_full: str) -> Path:
    """Return the directory holding messages not yet delivered to `recipient_full`."""
    # Permanent host-only spool: retries and deferred finish work precede store delivery.
    return root / "pending" / recipient_full


def purge_pending(root: Path, recipient_full: str) -> None:
    """Drop everything parked for `recipient_full` (it is gone)."""
    shutil.rmtree(pending_dir(root, recipient_full), ignore_errors=True)


def purge_vanished_pending(root: Path, present: Collection[str]) -> list[str]:
    """Drop the pending directories of containers not in `present`; return their names."""
    base = root / "pending"
    if not base.is_dir():
        return []
    gone = sorted(p.name for p in base.iterdir() if p.is_dir() and p.name not in present)
    for name in gone:
        purge_pending(root, name)
    return gone


def atomic_write_text(path: Path, text: str) -> None:
    """Write `text` to `path` via a temp file in the same directory and `os.replace`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def load_queue(root: Path) -> dict[str, list[QueuedRequest]]:
    """Load the queue; a missing or corrupt file yields an empty queue."""
    raw = import_json_document(root, QUEUE_FILE, _validate_queue).kv_get(QUEUE_FILE)
    if raw is None:
        return {}
    try:
        return {
            recipient: [QueuedRequest(**item) for item in items]
            for recipient, items in cast(dict[str, Any], raw)["queues"].items()
            if items
        }
    except (KeyError, TypeError, AttributeError) as exc:
        log.warning("ignoring corrupt orchestration queue: %s", exc)
        return {}


@dataclass(frozen=True)
class CancelledRequest:
    request: QueuedRequest
    cancel_id: str
    recipient_key: str
    status_id: str


CANCELLATIONS = "queue-cancellations"


def cancel_queued(root: Path, sender: str, entry: CancelledRequest) -> None:
    """Remove from the queue and persist the owed reply/cleanup in one transaction."""
    store = import_json_document(root, QUEUE_FILE, _validate_queue, for_write=True)

    def mutate(docs: dict[str, dict[str, Any]]) -> bool:
        queues = docs[QUEUE_FILE].get("queues", {})
        remaining = [
            q for q in queues.get(sender, []) if q["manifest_id"] != entry.request.manifest_id
        ]
        if remaining:
            queues[sender] = remaining
        else:
            queues.pop(sender, None)
        docs[QUEUE_FILE] = {"version": _QUEUE_VERSION, "queues": queues}
        docs[CANCELLATIONS].setdefault(sender, []).append(asdict(entry))
        return True

    store.update_documents([QUEUE_FILE, CANCELLATIONS], mutate)


def load_cancellations(root: Path, sender: str | None = None) -> list[CancelledRequest]:
    from jailbee.orchestration.store import open_state_store

    raw = open_state_store(root).kv_get(CANCELLATIONS)
    if not isinstance(raw, dict):
        return []
    groups = [raw.get(sender, [])] if sender is not None else raw.values()
    return [
        CancelledRequest(
            QueuedRequest(**v["request"]), v["cancel_id"], v["recipient_key"], v["status_id"]
        )
        for entries in groups
        for v in entries
    ]


def cancellation_senders(root: Path) -> set[str]:
    from jailbee.orchestration.store import open_state_store

    raw = open_state_store(root).kv_get(CANCELLATIONS)
    return (
        {sender for sender, entries in raw.items() if entries} if isinstance(raw, dict) else set()
    )


def purge_cancellations(root: Path, sender: str) -> None:
    """Forget replies/cleanup owed by a destroyed orchestrator."""
    from jailbee.orchestration.store import open_state_store

    def mutate(docs: dict[str, dict[str, Any]]) -> bool:
        return docs[CANCELLATIONS].pop(sender, None) is not None

    open_state_store(root).update_documents([CANCELLATIONS], mutate)


def finish_cancellation(root: Path, sender: str, cancel_id: str) -> None:
    from jailbee.orchestration.store import open_state_store

    def mutate(docs: dict[str, dict[str, Any]]) -> bool:
        entries = docs[CANCELLATIONS].get(sender, [])
        remaining = [v for v in entries if v["cancel_id"] != cancel_id]
        if remaining:
            docs[CANCELLATIONS][sender] = remaining
        else:
            docs[CANCELLATIONS].pop(sender, None)
        return True

    open_state_store(root).update_documents([CANCELLATIONS], mutate)


def _validate_reservations(raw: object) -> None:
    if not isinstance(raw, dict) or not isinstance(raw.get("reservations"), dict):
        raise ValueError("invalid reservations document")


def _validate_queue(raw: object) -> None:
    if not isinstance(raw, dict) or not isinstance(raw.get("queues"), dict):
        raise ValueError("invalid queue document")
    try:
        for items in raw["queues"].values():
            if not isinstance(items, list):
                raise ValueError("invalid queue entries")
            for item in items:
                QueuedRequest(**item)
    except TypeError as exc:
        raise ValueError("invalid queue entry") from exc


def save_queue(root: Path, queues: dict[str, list[QueuedRequest]]) -> None:
    """Atomically persist the queue, omitting empty lists."""
    payload = {
        "version": _QUEUE_VERSION,
        "queues": {k: [asdict(r) for r in v] for k, v in queues.items() if v},
    }
    import_json_document(root, QUEUE_FILE, _validate_queue, for_write=True).kv_put(
        QUEUE_FILE, payload
    )
