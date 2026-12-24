"""Store-only broker delivery and the permanent host pending spool."""

from __future__ import annotations

import contextlib
import json
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from pydantic import ValidationError

from jailbee.incus import IncusError
from jailbee.orchestration.protocol import (
    FINISH_SUFFIX,
    PendingFinish,
    inbox_file_name_for,
    is_broker_blocked,
)
from jailbee.orchestration.state import atomic_write_text, pending_dir

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from jailbee.incus import Incus
    from jailbee.orchestration.grant import Grant
    from jailbee.orchestration.protocol import InboxItem, InboxMessage
    from jailbee.orchestration.runner_model import DefaultRunnerSource, Runner

CONTAINER_JAILBEE = "/usr/local/bin/jailbee"
MISSING_JAILBEE_MESSAGE = (
    "container image has no in-container jailbee (needed for `jailbee inbox`) — "
    "run `jb base build` on the host, then recreate the container"
)


class ContainerJailbeeMissing(IncusError):  # noqa: N818 - public task interface
    """The container image lacks the inbox-capable launcher."""


def has_container_jailbee(incus: Incus, full: str) -> bool:
    """Check whether the in-container launcher is executable."""
    try:
        incus.exec(full, ["test", "-x", CONTAINER_JAILBEE])
    except IncusError:
        return False
    return True


def ensure_orchestration_env(incus: Incus, full: str, *, uid: int | None) -> None:
    """Require the inbox-capable launcher; container transport needs no directories."""
    if not has_container_jailbee(incus, full):
        raise ContainerJailbeeMissing(MISSING_JAILBEE_MESSAGE)


@dataclass(frozen=True)
class PendingDelivery:
    """Host-only envelope binding both deferred work and its result to an instance."""

    recipient_uuid: str | None
    item: dict[str, object]
    completed: dict[str, object] | None = None
    acked: bool = False


def save_pending(
    path: Path,
    item: InboxItem | PendingFinish | dict[str, object],
    *,
    recipient_uuid: str | None,
    completed: InboxMessage | dict[str, object] | None = None,
    acked: bool = False,
) -> None:
    """Atomically retain identity and a stable completed result at the same causal gate."""
    data = item if isinstance(item, dict) else json.loads(item.model_dump_json(by_alias=True))
    result = (
        completed
        if isinstance(completed, dict) or completed is None
        else json.loads(completed.model_dump_json(by_alias=True))
    )
    atomic_write_text(
        path,
        json.dumps(
            {
                "version": 1,
                "recipient_uuid": recipient_uuid,
                "item": data,
                "completed": result,
                "acked": acked,
            }
        )
        + "\n",
    )


def load_pending(path: Path) -> PendingDelivery:
    """Read only the instance-bound spool format; transport-era files are not migrated."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("not a host spool envelope")
    uuid, item, completed = data.get("recipient_uuid"), data.get("item"), data.get("completed")
    if uuid is not None and (not isinstance(uuid, str) or not uuid):
        raise ValueError("invalid recipient identity")
    if not isinstance(item, dict) or (completed is not None and not isinstance(completed, dict)):
        raise ValueError("invalid host spool payload")
    acked = data.get("acked", False)
    if not isinstance(acked, bool):
        raise ValueError("invalid acknowledgement state")
    return PendingDelivery(uuid, item, completed, acked)


def insert_into_store(
    root: Path,
    full: str,
    item: InboxItem | dict[str, object],
    *,
    recipient_uuid: str | None = None,
    acked: bool = False,
) -> bool:
    """Deliver to a verified instance, independently of its socket registration.

    The caller takes the uuid from its current inventory, never from a namesake's
    socket recipient row. No identity means keep the item in the host spool.
    """
    from jailbee.orchestration import store

    if not recipient_uuid:
        return False
    data = item if isinstance(item, dict) else json.loads(item.model_dump_json(by_alias=True))
    broker_store = store.BrokerStore(store.store_path(root))
    now = time.time()
    broker_store.insert_item(recipient_uuid, full, data, now=now, acked=acked)
    if acked:
        broker_store.ack(recipient_uuid, str(data["id"]), now=now)
    if data.get("type") == "message" and data.get("kind") == "done":
        # An accepted done makes the child's earlier agent-exit notices obsolete.
        sender = data.get("from")
        if isinstance(sender, str) and sender:
            broker_store.ack_broker_blocked(
                recipient_uuid, sender, before_id=str(data["id"]), now=now
            )
    return True  # An already-inserted id is delivered too (crash-safe retry).


def deliver(
    incus: Incus,
    root: Path,
    recipient_full: str,
    item: InboxItem | dict[str, object],
    *,
    running: bool,
    uid: int | None,
    now: datetime,
    seq: int = 0,
    recipient_uuid: str | None = None,
    acked: bool = False,
) -> Literal["delivered", "parked"]:
    """Insert into the store, or park behind older items on failure."""
    from jailbee.orchestration.store import StoreError

    if not recipient_uuid:
        raise ValueError("recipient identity is required for delivery")
    data = item if isinstance(item, dict) else json.loads(item.model_dump_json(by_alias=True))
    item_id = data.get("id")
    if not isinstance(item_id, str):
        raise ValueError("item id is required for delivery")
    directory = pending_dir(root, recipient_full)
    if directory.is_dir():
        for path in directory.iterdir():
            if not _deliverable(path):
                continue
            try:
                pending = load_pending(path)
            except (OSError, ValueError):
                continue
            if pending.recipient_uuid == recipient_uuid and pending.item.get("id") == item_id:
                if acked and not pending.acked:
                    save_pending(
                        path,
                        pending.item,
                        recipient_uuid=recipient_uuid,
                        completed=pending.completed,
                        acked=True,
                    )
                return "parked"
    try:
        if not has_pending(root, recipient_full) and insert_into_store(
            root, recipient_full, item, recipient_uuid=recipient_uuid, acked=acked
        ):
            return "delivered"
    except StoreError:
        logging.getLogger(__name__).exception("broker store unavailable; parking item")
    save_pending(
        directory / inbox_file_name_for(item_id, now, seq=seq),
        item,
        recipient_uuid=recipient_uuid,
        acked=acked,
    )
    return "parked"


def settle_child_idle(
    root: Path,
    recipient_full: str,
    child: str,
    *,
    recipient_uuid: str | None,
    now: datetime,
    pending_names: frozenset[str],
    ids: frozenset[str],
) -> None:
    """A destroyed child can no longer act on its idle or broker-written blocked notices."""
    from jailbee.orchestration.idle_cleanup import obsolete_notice
    from jailbee.orchestration.store import BrokerStore, store_path

    if not recipient_uuid:
        return
    BrokerStore(store_path(root)).ack_child_idle(
        recipient_uuid, child, ids=ids, now=now.timestamp()
    )
    for path in pending_dir(root, recipient_full).glob("*.json"):
        if path.name not in pending_names or not _deliverable(path):
            continue
        try:
            pending = load_pending(path)
        except ValueError:
            continue  # The normal spool flush quarantines malformed entries.
        item = pending.item
        if (
            pending.recipient_uuid == recipient_uuid
            and not pending.acked
            and obsolete_notice(item)
            and item.get("from") == child
        ):
            save_pending(
                path,
                item,
                recipient_uuid=recipient_uuid,
                completed=pending.completed,
                acked=True,
            )


def settle_broker_blocked(
    root: Path,
    recipient_full: str,
    child: str,
    *,
    recipient_uuid: str | None,
    now: datetime,
) -> None:
    """Acknowledge `child`'s broker-written `blocked` notices, stored or parked.

    Child-authored messages are left unread. Best effort: a store or spool
    failure is logged and leaves the notices unread, never fails the caller.
    """
    from jailbee.orchestration.store import BrokerStore, StoreError, store_path

    if not recipient_uuid:
        return
    log = logging.getLogger(__name__)
    try:
        BrokerStore(store_path(root)).ack_broker_blocked(recipient_uuid, child, now=now.timestamp())
    except StoreError:
        log.exception("broker: could not settle %s's blocked notices", child)
    directory = pending_dir(root, recipient_full)
    if not directory.is_dir():
        return
    for path in directory.glob("*.json"):
        if not _deliverable(path):
            continue
        try:
            pending = load_pending(path)
            if (
                pending.recipient_uuid == recipient_uuid
                and not pending.acked
                and is_broker_blocked(pending.item)
                and pending.item.get("from") == child
            ):
                save_pending(
                    path,
                    pending.item,
                    recipient_uuid=recipient_uuid,
                    completed=pending.completed,
                    acked=True,
                )
        except (OSError, ValueError):
            log.exception("broker: could not settle parked notice %s", path)


def acknowledge_delivery(
    root: Path,
    recipient_full: str,
    item_id: str,
    *,
    recipient_uuid: str,
    is_connected: Callable[[], bool],
) -> None:
    """Consume only this delivered status, after all initial delivery I/O finished.

    Runs on the executor thread, like delivery and flushing. A disconnect during
    a spool rewrite restores its original unread state; an already-read retry
    stays read. SQLite checks connection liveness only after taking its write lock.
    """
    from jailbee.orchestration.store import BrokerStore, store_path

    broker_store = BrokerStore(store_path(root))
    if broker_store.get(recipient_uuid, item_id) is not None:
        broker_store.ack_if_connected(
            recipient_uuid, item_id, now=time.time(), is_connected=is_connected
        )
        return
    directory = pending_dir(root, recipient_full)
    if not directory.is_dir():
        return
    for path in directory.iterdir():
        if not _deliverable(path):
            continue
        try:
            pending = load_pending(path)
        except (OSError, ValueError):
            continue
        if pending.recipient_uuid != recipient_uuid or pending.item.get("id") != item_id:
            continue
        if pending.acked or not is_connected():
            return
        save_pending(
            path,
            pending.item,
            recipient_uuid=recipient_uuid,
            completed=pending.completed,
            acked=True,
        )
        if not is_connected():
            save_pending(
                path,
                pending.item,
                recipient_uuid=recipient_uuid,
                completed=pending.completed,
                acked=False,
            )
        return


def _deliverable(path: Path) -> bool:
    """A parked file that still waits for delivery (not a temp or quarantined one)."""
    return path.is_file() and not path.name.startswith(".") and not path.name.endswith(".bad")


def has_pending(root: Path, recipient_full: str) -> bool:
    """Whether any parked file (not a dot or `.bad` one) waits for `recipient_full`."""
    directory = pending_dir(root, recipient_full)
    if not directory.is_dir():
        return False
    return any(_deliverable(p) for p in directory.iterdir())


def has_unread_pending(root: Path, recipient_full: str, *, recipient_uuid: str) -> bool:
    """Whether a parked item will reach this instance as unread."""
    directory = pending_dir(root, recipient_full)
    if not directory.is_dir():
        return False
    for path in directory.iterdir():
        if not _deliverable(path):
            continue
        try:
            pending = load_pending(path)
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            return True
        if pending.recipient_uuid == recipient_uuid and not pending.acked:
            return True
    return False


def _note_quarantined(
    incus: Incus, root: Path, recipient_full: str, bad_name: str, *, recipient_uuid: str | None
) -> None:
    """Tell the orchestrator a queued done report was set aside, not lost silently."""
    from jailbee.orchestration.protocol import InboxMessage, new_host_id

    note = InboxMessage.model_validate(
        {
            "version": 1,
            "id": new_host_id(),
            "type": "message",
            "from": "broker",
            "kind": "note",
            "body": (
                "a queued done report could not be read and was set aside as "
                f"{bad_name} in the broker state dir; the child's work was not reported"
            ),
        }
    )
    name = inbox_file_name_for(note.id, datetime.now(UTC))
    from jailbee.orchestration.store import StoreError

    try:
        if insert_into_store(root, recipient_full, note, recipient_uuid=recipient_uuid):
            return
    except StoreError:
        logging.getLogger(__name__).exception("broker store unavailable; parking quarantine note")
    save_pending(pending_dir(root, recipient_full) / name, note, recipient_uuid=recipient_uuid)


def flush_pending(
    incus: Incus,
    root: Path,
    recipient_full: str,
    *,
    uid: int | None,
    finish: Callable[[PendingFinish], InboxMessage] | None = None,
    recipient_uuid: str | None = None,
) -> int:
    """Deliver parked files in name order; stop at the first failure.

    Files live only on the host and are unlinked only after a successful store
    insert. Socket registration and container running state are irrelevant.
    """
    from jailbee.orchestration.store import StoreError

    directory = pending_dir(root, recipient_full)
    if not directory.is_dir():
        return 0
    if not recipient_uuid:
        return 0
    delivered = 0
    for path in sorted(p for p in directory.iterdir() if _deliverable(p)):
        try:
            pending = load_pending(path)
        except ValueError:
            logging.getLogger(__name__).warning(
                "quarantining unbound or invalid pending item %s", path
            )
            path.rename(path.with_name(path.name + ".bad"))
            continue
        if not pending.recipient_uuid or pending.recipient_uuid != recipient_uuid:
            # Never guess the owner of a legacy file or leak U1's data to its namesake U2.
            logging.getLogger(__name__).warning("quarantining obsolete pending identity %s", path)
            path.rename(path.with_name(path.name + ".bad"))
            continue
        loaded = pending.item if pending.completed is None else pending.completed
        if path.name.endswith(FINISH_SUFFIX) and pending.completed is None:
            try:
                item = PendingFinish.model_validate(pending.item)
            except ValidationError:
                logging.getLogger(__name__).exception("invalid pending finish %s", path)
                path.rename(path.with_name(path.name + ".bad"))
                _note_quarantined(
                    incus, root, recipient_full, path.name + ".bad", recipient_uuid=recipient_uuid
                )
                continue
            if finish is None:
                break
            message = finish(item)
            # Persist the generated id before insertion: retries must never rerun complete.
            save_pending(
                path,
                pending.item,
                recipient_uuid=recipient_uuid,
                completed=message,
                acked=pending.acked,
            )
            loaded = json.loads(message.model_dump_json(by_alias=True))
        if not isinstance(loaded.get("id"), str):
            logging.getLogger(__name__).error("invalid pending item %s", path)
            path.rename(path.with_name(path.name + ".bad"))
            _note_quarantined(
                incus, root, recipient_full, path.name + ".bad", recipient_uuid=recipient_uuid
            )
            continue
        try:
            inserted = insert_into_store(
                root, recipient_full, loaded, recipient_uuid=recipient_uuid, acked=pending.acked
            )
        except StoreError:
            logging.getLogger(__name__).exception("broker store insert failed; keeping files")
            break
        if not inserted:
            break
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
        delivered += 1
    return delivered


def grant_json_text(grant: Grant, runner: Runner | None, source: DefaultRunnerSource | None) -> str:
    data = json.loads(grant.to_label())
    data["default_runner"] = runner.model_dump(mode="json", exclude_none=True) if runner else None
    data["default_runner_source"] = source
    return json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n"
