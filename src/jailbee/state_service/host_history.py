"""When the state service stores a host load sample (#271).

`HostHistorySampler` decides from gathered snapshots; `store` writes its plan
through `jailbee.db.host_history` (off the event loop, by the server).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

    from jailbee.state_service.protocol import Snapshot

SAMPLE_SECONDS = 30.0
PRUNE_SECONDS = 3600.0


@dataclass(frozen=True)
class SamplePlan:
    at: datetime
    values: dict[str, float]
    prune: bool


class HostHistorySampler:
    """At most one sample per `SAMPLE_SECONDS` of ``clock``, whatever the
    gather cadence; the first sample and then one per `PRUNE_SECONDS` prune."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._last_sample: float | None = None
        self._last_prune: float | None = None

    def due(self, snapshot: Snapshot) -> SamplePlan | None:
        load = snapshot.system.load if snapshot.system is not None else None
        if load is None:
            return None
        now = self._clock()
        if self._last_sample is not None and now - self._last_sample < SAMPLE_SECONDS:
            return None
        self._last_sample = now
        prune = self._last_prune is None or now - self._last_prune >= PRUNE_SECONDS
        if prune:
            self._last_prune = now
        values = {"load1": float(load.load1), "cpus": float(load.cpus)}
        return SamplePlan(at=snapshot.gathered_at, values=values, prune=prune)


def store(engine: Engine, plan: SamplePlan) -> None:
    from jailbee.db.host_history import prune, record

    record(engine, plan.at, plan.values)
    if plan.prune:
        prune(engine, plan.at)
