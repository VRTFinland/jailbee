"""Durable view-only dismissal for a specific lifecycle job incarnation."""

import json
from typing import TYPE_CHECKING

from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from jailbee.db.models import DismissedJobRow

if TYPE_CHECKING:
    from jailbee.lifecycle import ContainerInfo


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


def save(engine: Engine, fingerprints: set[str]) -> None:
    with Session(engine) as session:
        for value in fingerprints:
            session.merge(DismissedJobRow(fingerprint=value))
        session.commit()
