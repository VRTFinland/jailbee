"""When the state service stores a host load sample (#271).

`HostHistorySampler` reads the host's load itself, on the server's own loop,
so history is recorded whenever the state service runs, whether or not any
dashboard is active and the gatherer gathers; `store` writes its plan through
`jailbee.db.host_history` (off the event loop, by the server).
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from jailbee.sysstat import LoadStatus, read_load

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

    from jailbee.state_service.protocol import HostSample

SAMPLE_SECONDS = 30.0
PRUNE_SECONDS = 3600.0
# The metrics a host history query may ask for; ``cpus`` comes with each reply.
QUERY_METRICS = ("load1",)
DEFAULT_WINDOW_SECONDS: float = 12 * 3600


@dataclass(frozen=True)
class SamplePlan:
    at: datetime
    values: dict[str, float]
    prune: bool


def _utc_now() -> datetime:
    return datetime.now(UTC)


def host_load() -> LoadStatus | None:
    """The host's load, read from its /proc now; None if unreadable."""
    return read_load()


class HostHistorySampler:
    """At most one read (and sample) per `SAMPLE_SECONDS` of ``clock``, however
    often it is asked, whether or not the read succeeds; the first sample and
    then one per `PRUNE_SECONDS` prune. The load
    comes from ``load`` (by default the host's /proc), read only when a sample
    is due; None stores nothing. Each sample is stamped with ``wall``."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        load: Callable[[], LoadStatus | None] = host_load,
        wall: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._clock = clock
        self._load = load
        self._wall = wall
        self._last_attempt: float | None = None
        self._last_prune: float | None = None

    def due(self) -> SamplePlan | None:
        now = self._clock()
        if self._last_attempt is not None and now - self._last_attempt < SAMPLE_SECONDS:
            return None
        self._last_attempt = now  # a failed read is throttled like a sample
        load = self._load()
        if load is None:
            return None
        prune = self._last_prune is None or now - self._last_prune >= PRUNE_SECONDS
        if prune:
            self._last_prune = now
        values = {"load1": float(load.load1), "cpus": float(load.cpus)}
        return SamplePlan(at=self._wall(), values=values, prune=prune)


def store(engine: Engine, plan: SamplePlan) -> None:
    from jailbee.db.host_history import prune, record

    record(engine, plan.at, plan.values)
    if plan.prune:
        prune(engine, plan.at)


def read_window(
    engine: Engine | None,
    metric: str,
    window_seconds: float,
    now: datetime | None = None,
) -> tuple[list[HostSample], list[HostSample]]:
    """``metric``'s samples over the last ``window_seconds``, capped at the
    store's retention, and the CPU count where it changes: the window's first
    count, then each sample that differs from the one before. Raises ValueError
    for an unknown metric."""
    from jailbee.db.host_history import RETENTION, read_since
    from jailbee.state_service.protocol import HostSample

    if metric not in QUERY_METRICS:
        raise ValueError(f"unknown host history metric: {metric!r}")
    if engine is None:
        return [], []
    if not math.isfinite(window_seconds) or window_seconds <= 0:
        window_seconds = DEFAULT_WINDOW_SECONDS
    window = min(timedelta(seconds=window_seconds), RETENTION)
    since = (now or datetime.now(UTC)) - window

    def read(name: str) -> list[HostSample]:
        return [HostSample(at, value) for at, value in read_since(engine, name, since)]

    return read(metric), _changes(read("cpus"))


def _changes(samples: list[HostSample]) -> list[HostSample]:
    """The first sample and each one whose value differs from its predecessor."""
    return [s for i, s in enumerate(samples) if i == 0 or s.value != samples[i - 1].value]
