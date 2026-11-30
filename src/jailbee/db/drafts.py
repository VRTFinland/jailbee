"""Durable state for the state service's shared message drafts."""

import json
import logging
from collections.abc import Iterable
from dataclasses import astuple

from pydantic import TypeAdapter
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from jailbee.db.models import MessageDraftRow
from jailbee.state_service.protocol import Draft, DraftKey

log = logging.getLogger(__name__)
_ADAPTER = TypeAdapter(Draft)


def row_key(key: DraftKey) -> str:
    return json.dumps(astuple(key), separators=(",", ":"))


def load(engine: Engine) -> list[Draft]:
    drafts = []
    with Session(engine) as session:
        for row in session.exec(select(MessageDraftRow)).all():
            try:
                draft = _ADAPTER.validate_json(row.payload)
                if row_key(draft.key) != row.key or draft.updated_at.utcoffset() is None:
                    raise ValueError("invalid draft identity or timestamp")
                drafts.append(draft)
            except ValueError:
                log.warning("Skipping invalid persisted draft %s", row.key)
    return drafts


def save(engine: Engine, changed: Iterable[Draft], removed: Iterable[DraftKey] = ()) -> None:
    """Write ``changed`` and delete ``removed`` in one transaction."""
    with Session(engine) as session:
        for key in removed:
            row = session.get(MessageDraftRow, row_key(key))
            if row is not None:
                session.delete(row)
        for draft in changed:
            session.merge(
                MessageDraftRow(key=row_key(draft.key), payload=_ADAPTER.dump_json(draft).decode())
            )
        session.commit()
