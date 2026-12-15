"""Durable host metric history for the state service (#271).

Rows are (metric, time, value), so another metric needs no schema change.
"""

import logging
import math
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from jailbee.db.models import HostHistoryRow
from jailbee.state_service.protocol import HostSample

log = logging.getLogger(__name__)

RETENTION = timedelta(hours=24)


def record(engine: Engine, at: datetime, values: Mapping[str, float]) -> None:
    """Store one sample per metric in ``values``, all at ``at``, in one transaction."""
    ts = at.timestamp()
    with Session(engine) as session:
        for metric, value in values.items():
            session.add(HostHistoryRow(metric=metric, ts=ts, value=float(value)))
        session.commit()


def read_since(engine: Engine, metric: str, since: datetime) -> list[HostSample]:
    """``metric``'s samples at or after ``since``, oldest first."""
    statement = (
        select(HostHistoryRow)
        .where(HostHistoryRow.metric == metric, HostHistoryRow.ts >= since.timestamp())
        .order_by(col(HostHistoryRow.ts))
    )
    samples = []
    with Session(engine) as session:
        for row in session.exec(statement).all():
            value: object = row.value
            if (
                not isinstance(value, int | float)
                or isinstance(value, bool)
                or not math.isfinite(value)
                or not math.isfinite(row.ts)
            ):
                log.warning("Skipping invalid host history sample of %s", metric)
                continue
            samples.append(HostSample(at=datetime.fromtimestamp(row.ts, UTC), value=value))
    return samples


def prune(engine: Engine, now: datetime) -> None:
    """Delete every sample older than `RETENTION` before ``now``."""
    cutoff = (now - RETENTION).timestamp()
    with Session(engine) as session:
        session.exec(delete(HostHistoryRow).where(col(HostHistoryRow.ts) < cutoff))
        session.commit()
