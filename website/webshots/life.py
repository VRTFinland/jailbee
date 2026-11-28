"""Seeded snapshot source and wait-time ambient updates for web shots."""

from __future__ import annotations

import math
import threading
from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from typing import TYPE_CHECKING

from jailbee.state_service.history import ResourceHistory
from jailbee.state_service.protocol import Snapshot
from tests.web_fakes import FakeClock, FakeSnapshotSource, FakeSourceFactory
from website.webshots.ambient import HistorySpike, history_snapshots, jitter_snapshot

if TYPE_CHECKING:
    from playwright.sync_api import Page


class SeededSourceFactory(FakeSourceFactory):
    """A fake source whose complete history survives disconnected clients."""

    def __init__(
        self, initial: Snapshot, *, seed: int, spikes: dict[str, HistorySpike] | None = None
    ) -> None:
        super().__init__()
        self._lock = threading.RLock()
        self._history = ResourceHistory()
        for snapshot in history_snapshots(initial, seed=seed, spikes=spikes):
            self._history.record(snapshot)
        self._history.record(initial)
        self.initial = initial
        self._recorded_at = initial.gathered_at

    def __call__(self, on_update: Callable[[], None]) -> FakeSnapshotSource:
        with self._lock:
            source = FakeSnapshotSource(on_update, history=deepcopy(self._history))
            assert self.initial is not None
            source._latest = source._with_history(self.initial)
            self.made.append(source)
            return source

    def push(self, snapshot: Snapshot) -> None:
        with self._lock:
            if snapshot.gathered_at <= self._recorded_at:
                snapshot = replace(
                    snapshot, gathered_at=self._recorded_at + timedelta(microseconds=1)
                )
            assert self.initial is not None
            snapshot = replace(snapshot, seq=self.initial.seq + 1)
            self._history.record(snapshot)
            self._recorded_at = snapshot.gathered_at
            self.initial = snapshot
            for source in list(self.made):
                if not source.closed:
                    source.push(snapshot)


class AmbientLife:
    """Advance the fixture clock and publish deterministic snapshots during waits."""

    def __init__(
        self,
        initial: Snapshot,
        *,
        clock: FakeClock,
        enabled: bool = True,
        interval: float = 2.0,
        seed: int = 0,
        cpu_band: float = 5.0,
        memory_band: int = 100 * 1024 * 1024,
        spikes: dict[str, HistorySpike] | None = None,
    ) -> None:
        if not math.isfinite(interval) or interval <= 0:
            raise ValueError("ambient interval must be positive and finite")
        self.source = SeededSourceFactory(initial, seed=seed, spikes=spikes)
        self.clock = clock
        self.enabled = enabled
        self.interval = interval
        self.seed = seed
        self.cpu_band = cpu_band
        self.memory_band = memory_band
        self.base = initial
        self._until_tick = interval
        self._tick = 0

    def push(self, snapshot: Snapshot) -> None:
        """Apply a scripted state change and use it as the new jitter baseline."""
        self.base = replace(snapshot, gathered_at=self.clock.now)
        self.source.push(self.base)

    def wait(
        self, page: Page, seconds: float, *, sleep: bool = True, browser_clock: bool = True
    ) -> None:
        """Wait in real time, updating the browser clock and source at each tick."""
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("wait duration must be non-negative and finite")
        remaining = seconds
        while remaining > 0:
            step = min(remaining, self._until_tick) if self.enabled else remaining
            if sleep:
                page.wait_for_timeout(step * 1000)
            self.clock.advance(timedelta(seconds=step))
            if browser_clock:
                page.clock.set_fixed_time(self.clock.now)
            remaining -= step
            if self.enabled:
                self._until_tick -= step
                if self._until_tick <= 1e-9:
                    self._tick += 1
                    snapshot = jitter_snapshot(
                        self.base,
                        seed=self.seed,
                        tick=self._tick,
                        cpu_band=self.cpu_band,
                        memory_band=self.memory_band,
                    )
                    self.source.push(
                        replace(
                            snapshot, seq=self.base.seq + self._tick, gathered_at=self.clock.now
                        )
                    )
                    self._until_tick = self.interval
