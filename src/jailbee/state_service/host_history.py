"""Durable host load and memory sampling while the state service runs.

The sampler reads the host independently of the gatherer and subscribers.
`store` writes its plan off the event loop, through `jailbee.db.host_history`.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from jailbee.dashboard.system import PoolStatus
from jailbee.sysstat import DiskStatus, LoadStatus, MemoryStatus, read_load, read_memory

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

    from jailbee.state_service.protocol import HostSample

SAMPLE_SECONDS = 30.0
PRUNE_SECONDS = 3600.0
# Map public metrics to the private stored sample and reference series.
_QUERY_SERIES = {
    "load1": ("load1", "cpus"),
    "memory": ("memory_used_bytes", "memory_total_bytes"),
    "swap": ("swap_used_bytes", "swap_total_bytes"),
}
DEFAULT_WINDOW_SECONDS: float = 12 * 3600
log = logging.getLogger(__name__)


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


def host_memory() -> MemoryStatus | None:
    """The host's memory, from the same reader as the live host bar."""
    return read_memory()


class HostHistorySampler:
    """At most one read of each metric per `SAMPLE_SECONDS`, even on failure.

    Load and memory are read independently. The first successful sample and
    then one per `PRUNE_SECONDS` prune. Each sample is stamped with ``wall``.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        load: Callable[[], LoadStatus | None] = host_load,
        memory: Callable[[], MemoryStatus | None] = host_memory,
        disks: Callable[[], tuple[tuple[PoolStatus, ...], DiskStatus | None]] = lambda: ((), None),
        wall: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._clock = clock
        self._load = load
        self._memory = memory
        self._disks = disks
        self._wall = wall
        self._last_attempt: float | None = None
        self._last_prune: float | None = None

    def due(self) -> SamplePlan | None:
        now = self._clock()
        if self._last_attempt is not None and now - self._last_attempt < SAMPLE_SECONDS:
            return None
        self._last_attempt = now  # a failed read is throttled like a sample
        values: dict[str, float] = {}
        try:
            load = self._load()
            if load is not None:
                values.update(load1=float(load.load1), cpus=float(load.cpus))
        except Exception:
            log.exception("Could not sample host history (load)")
        try:
            memory = self._memory()
            if memory is not None and memory.total > 0 and 0 <= memory.available <= memory.total:
                values.update(
                    memory_used_bytes=float(memory.used), memory_total_bytes=float(memory.total)
                )
            if (
                memory is not None
                and memory.swap_total > 0
                and 0 <= memory.swap_free <= memory.swap_total
            ):
                values.update(
                    swap_used_bytes=float(memory.swap_used),
                    swap_total_bytes=float(memory.swap_total),
                )
        except Exception:
            log.exception("Could not sample host history (memory)")
        try:
            pools, root = self._disks()
            for pool in pools:
                _add_disk(values, f"pool:{pool.name}", pool.disk)
            if root is not None:
                _add_disk(values, "root", root)
        except Exception:
            log.exception("Could not sample host history (disks)")
        if not values:
            return None
        prune = self._last_prune is None or now - self._last_prune >= PRUNE_SECONDS
        if prune:
            self._last_prune = now
        return SamplePlan(at=self._wall(), values=values, prune=prune)


def _add_disk(values: dict[str, float], name: str, disk: DiskStatus) -> None:
    if disk.total > 0 and 0 <= disk.available <= disk.total:
        values[f"{name}:used"] = float(disk.used)
        values[f"{name}:total"] = float(disk.total)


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
    pool: str | None = None,
) -> tuple[list[HostSample], list[HostSample]]:
    """Samples over the requested window (capped at retention) and reference changes.

    The reference is CPU count for load and total bytes for memory (whose
    samples are used bytes). Memory can include the last retained reference
    before the window, unless a reading at the edge already establishes it.
    Raises ValueError for an unknown metric.
    """
    from jailbee.db.host_history import RETENTION, read_since
    from jailbee.state_service.protocol import HostSample

    if metric == "pool" and pool:
        series = (f"pool:{pool}:used", f"pool:{pool}:total")
    elif metric == "root":
        series = ("root:used", "root:total")
    elif metric in _QUERY_SERIES:
        series = _QUERY_SERIES[metric]
    else:
        raise ValueError(f"unknown or incomplete host history metric: {metric!r}")
    if engine is None:
        return [], []
    if not math.isfinite(window_seconds) or window_seconds <= 0:
        window_seconds = DEFAULT_WINDOW_SECONDS
    window = timedelta(seconds=min(window_seconds, RETENTION.total_seconds()))
    end = now or datetime.now(UTC)
    since = end - window

    def read(name: str) -> list[HostSample]:
        return [HostSample(at, value) for at, value in read_since(engine, name, since)]

    name, reference = series
    samples = read(name)
    if metric == "load1":
        return samples, _changes(read(reference))

    samples = [s for s in samples if s.at <= end]
    retained = [
        HostSample(at, value)
        for at, value in read_since(engine, reference, end - RETENTION)
        if at <= end and value > 0
    ]
    start = next((i for i, sample in enumerate(retained) if sample.at >= since), len(retained))
    if start > 0 and (start == len(retained) or retained[start].at > since):
        start -= 1
    return samples, _changes(retained[start:])


def _changes(samples: list[HostSample]) -> list[HostSample]:
    """The first sample and each one whose value differs from its predecessor."""
    return [s for i, s in enumerate(samples) if i == 0 or s.value != samples[i - 1].value]
