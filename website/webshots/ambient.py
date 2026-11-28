"""Pure seeded resource snapshots for the web recording harness."""

import math
import random
from dataclasses import dataclass, replace
from datetime import timedelta

from jailbee.state_service.history import MIN_GATHER_SECONDS, WINDOW_SECONDS
from jailbee.state_service.protocol import Snapshot


def jitter_snapshot(
    snapshot: Snapshot,
    *,
    seed: int,
    tick: int,
    cpu_band: float = 5.0,
    memory_band: int = 100 * 1024 * 1024,
) -> Snapshot:
    """Return a copy with bounded resource jitter around the supplied levels."""
    if cpu_band < 0 or memory_band < 0:
        raise ValueError("jitter bands must be non-negative")
    rng = random.Random(f"{seed}:{tick}")
    groups = []
    for group in snapshot.groups:
        containers = []
        for container in group.containers:
            cpu = container.cpu_percent
            memory = container.memory_usage
            if cpu is not None:
                cpu = max(0.0, cpu + rng.uniform(-cpu_band, cpu_band))
            if memory is not None:
                memory = max(0, memory + rng.randint(-memory_band, memory_band))
            containers.append(replace(container, cpu_percent=cpu, memory_usage=memory))
        groups.append(replace(group, containers=containers))
    return replace(snapshot, groups=groups)


@dataclass(frozen=True)
class HistorySpike:
    """Triangular CPU spike centred at seconds_ago, with half-width in seconds."""

    seconds_ago: float
    width: float
    cpu_increase: float

    def __post_init__(self) -> None:
        if not all(math.isfinite(v) for v in (self.seconds_ago, self.width, self.cpu_increase)):
            raise ValueError("spike values must be finite")
        if self.seconds_ago < 0 or self.width <= 0 or self.cpu_increase < 0:
            raise ValueError("invalid spike values")


def history_snapshots(
    snapshot: Snapshot,
    *,
    seed: int,
    interval: float = 30,
    cpu_band: float = 5.0,
    memory_band: int = 100 * 1024 * 1024,
    spikes: dict[str, HistorySpike] | None = None,
) -> list[Snapshot]:
    """Generate chronological snapshots spanning the resource history window.

    Pass each snapshot to ResourceHistory.record, in order, before recording
    the supplied snapshot at now. Spike keys are container names.
    """
    if not math.isfinite(interval) or not MIN_GATHER_SECONDS <= interval <= WINDOW_SECONDS:
        raise ValueError("interval must be within the history resolution and window")
    hints = spikes or {}
    offsets: list[float] = [WINDOW_SECONDS]
    offset = WINDOW_SECONDS - interval
    while offset > 0:
        offsets.append(offset)
        offset -= interval
    result = []
    for tick, age in enumerate(offsets):
        sample = jitter_snapshot(
            snapshot, seed=seed, tick=tick, cpu_band=cpu_band, memory_band=memory_band
        )
        groups = []
        for group in sample.groups:
            containers = []
            for container in group.containers:
                spike = hints.get(container.name)
                cpu = container.cpu_percent
                if spike is not None and cpu is not None:
                    cpu += spike.cpu_increase * max(
                        0.0, 1 - abs(age - spike.seconds_ago) / spike.width
                    )
                containers.append(replace(container, cpu_percent=cpu))
            groups.append(replace(group, containers=containers))
        result.append(
            replace(
                sample, gathered_at=snapshot.gathered_at - timedelta(seconds=age), groups=groups
            )
        )
    return result
