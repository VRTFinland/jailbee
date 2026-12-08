"""Durable state for the state service's recent use (`state_service.recent_use`)."""

import logging
from collections.abc import Iterable
from datetime import datetime

from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from jailbee.db.models import RecentUseRow
from jailbee.state_service.recent_use import Use, UseKey

log = logging.getLogger(__name__)


def load(engine: Engine) -> list[Use]:
    uses = []
    with Session(engine) as session:
        for row in session.exec(select(RecentUseRow)).all():
            try:
                used_at = datetime.fromisoformat(row.used_at)
                if used_at.utcoffset() is None:
                    raise ValueError("naive timestamp")
            except ValueError:
                log.warning("Skipping invalid recent use of %s/%s", row.prefix, row.container)
                continue
            uses.append(Use(row.prefix, row.container, used_at))
    return uses


def save(engine: Engine, changed: Iterable[Use], removed: Iterable[UseKey] = ()) -> None:
    """Write ``changed`` and delete ``removed`` in one transaction."""
    with Session(engine) as session:
        for key in removed:
            row = session.get(RecentUseRow, key)
            if row is not None:
                session.delete(row)
        for use in changed:
            session.merge(
                RecentUseRow(
                    prefix=use.prefix, container=use.container, used_at=use.used_at.isoformat()
                )
            )
        session.commit()
