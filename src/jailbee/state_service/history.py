"""Bounded, volatile gather history owned exclusively by the state service."""

from __future__ import annotations

from collections import deque
from datetime import timedelta

from jailbee.state_service.protocol import ResourceSample, Snapshot

WINDOW_SECONDS = 600
# Cadence.from_refresh floors scheduled gathers at 0.5 seconds. Include both
# window endpoints; the hard bound also limits extra user-triggered refreshes.
MIN_GATHER_SECONDS = 0.5
MAX_SAMPLES = int(WINDOW_SECONDS / MIN_GATHER_SECONDS) + 1


class ResourceHistory:
    def __init__(self) -> None:
        self._samples: dict[tuple[str, str | None], deque[ResourceSample]] = {}

    def record(self, snapshot: Snapshot) -> None:
        present = {(c.name, c.uuid) for g in snapshot.groups for c in g.containers}
        self._samples = {key: samples for key, samples in self._samples.items() if key in present}
        cutoff = snapshot.gathered_at - timedelta(seconds=WINDOW_SECONDS)
        for group in snapshot.groups:
            for info in group.containers:
                samples = self._samples.setdefault(
                    (info.name, info.uuid), deque(maxlen=MAX_SAMPLES)
                )
                # A clock reset starts a fresh window; never connect time backwards.
                if samples and samples[-1].at >= snapshot.gathered_at:
                    samples.clear()
                samples.append(
                    ResourceSample(snapshot.gathered_at, info.cpu_percent, info.memory_usage)
                )
                while samples and samples[0].at < cutoff:
                    samples.popleft()

    def samples(self, name: str, uuid: str | None) -> list[ResourceSample]:
        return list(self._samples.get((name, uuid), ()))
