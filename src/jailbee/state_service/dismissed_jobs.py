"""Durable view-only dismissal for a specific lifecycle job incarnation."""

import json
from typing import TYPE_CHECKING

from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from jailbee.db.models import DismissedJobRow

if TYPE_CHECKING:
    from jailbee.lifecycle import ContainerInfo
    from jailbee.state_service.protocol import UserNotification


def fingerprint(info: "ContainerInfo") -> str | None:
    if info.job_started_at is None or info.job_phase is None:
        return None
    return json.dumps(
        [
            info.repo,
            info.name,
            info.uuid,
            info.job_kind,
            info.job_pid,
            info.job_started_at.isoformat(),
        ],
        separators=(",", ":"),
    )


def load(engine: Engine) -> set[str]:
    with Session(engine) as session:
        return set(session.exec(select(DismissedJobRow.fingerprint)).all())


def save_batch(
    engine: Engine, fingerprints: set[str], entry_ids: list[int], entries: list["UserNotification"]
) -> None:
    """Commit all changes of a dismissal together."""
    from pydantic import TypeAdapter

    from jailbee.db.models import ActionEntryRow, UserNotificationRow
    from jailbee.state_service.protocol import UserNotification

    adapter = TypeAdapter(UserNotification)
    with Session(engine) as session:
        for value in fingerprints:
            session.merge(DismissedJobRow(fingerprint=value))
        for entry_id in entry_ids:
            row = session.get(ActionEntryRow, entry_id)
            if row is not None:
                session.delete(row)
        for entry in entries:
            session.merge(
                UserNotificationRow(key=entry.key, payload=adapter.dump_json(entry).decode())
            )
        session.commit()


def save(engine: Engine, fingerprints: set[str]) -> None:
    with Session(engine) as session:
        for value in fingerprints:
            session.merge(DismissedJobRow(fingerprint=value))
        session.commit()
