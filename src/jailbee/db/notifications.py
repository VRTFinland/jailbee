"""Durable state for the state service's user notification producer."""

import logging

from pydantic import TypeAdapter
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from jailbee.db.models import UserNotificationRow
from jailbee.state_service.protocol import UserNotification

log = logging.getLogger(__name__)
_ADAPTER = TypeAdapter(UserNotification)


def load(engine: Engine) -> list[UserNotification]:
    entries = []
    with Session(engine) as session:
        for row in session.exec(select(UserNotificationRow)).all():
            try:
                entry = _ADAPTER.validate_json(row.payload)
                if entry.key != row.key or entry.created_at.utcoffset() is None:
                    raise ValueError("invalid notification identity or timestamp")
                entries.append(entry)
            except ValueError:
                log.warning("Skipping invalid persisted user notification %s", row.key)
    return entries


def save(engine: Engine, entries: list[UserNotification]) -> None:
    """Replace the producer's state atomically, including retention deletions."""
    keys = {entry.key for entry in entries}
    with Session(engine) as session:
        for row in session.exec(select(UserNotificationRow)).all():
            if row.key not in keys:
                session.delete(row)
        for entry in entries:
            session.merge(
                UserNotificationRow(
                    key=entry.key,
                    payload=_ADAPTER.dump_json(entry).decode(),
                )
            )
        session.commit()
