from datetime import UTC, datetime

import pytest

from jailbee.dashboard.model import RepoGroup
from jailbee.lifecycle import ContainerInfo
from jailbee.state_service.history import ResourceHistory
from jailbee.state_service.protocol import Snapshot
from website.webshots.ambient import HistorySpike, history_snapshots, jitter_snapshot


def test_seeded_jitter_is_repeatable_and_bounded():
    base = Snapshot(
        1,
        datetime(2026, 1, 1, tzinfo=UTC),
        True,
        [
            RepoGroup(
                "demo",
                None,
                None,
                [
                    ContainerInfo(
                        "one", "Running", None, None, None, cpu_percent=50, memory_usage=1000
                    )
                ],
            )
        ],
    )
    first = [jitter_snapshot(base, seed=7, tick=i, cpu_band=5, memory_band=100) for i in range(10)]
    assert first == [
        jitter_snapshot(base, seed=7, tick=i, cpu_band=5, memory_band=100) for i in range(10)
    ]
    values = [s.groups[0].containers[0] for s in first]
    assert len({c.cpu_percent for c in values}) > 1
    assert all(45 <= c.cpu_percent <= 55 and 900 <= c.memory_usage <= 1100 for c in values)
    assert base.groups[0].containers[0].cpu_percent == 50


def test_backfill_records_ordered_history_with_a_container_spike():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    containers = [
        ContainerInfo(name, "Running", None, None, None, cpu_percent=20, memory_usage=1000)
        for name in ("one", "two")
    ]
    base = Snapshot(1, now, True, [RepoGroup("demo", None, None, containers)])
    snapshots = history_snapshots(
        base,
        seed=4,
        interval=30,
        cpu_band=0,
        memory_band=0,
        spikes={"one": HistorySpike(seconds_ago=300, width=60, cpu_increase=50)},
    )
    assert snapshots == history_snapshots(
        base,
        seed=4,
        interval=30,
        cpu_band=0,
        memory_band=0,
        spikes={"one": HistorySpike(seconds_ago=300, width=60, cpu_increase=50)},
    )
    history = ResourceHistory()
    for snapshot in snapshots:
        history.record(snapshot)
    one = history.samples("one", None)
    two = history.samples("two", None)
    assert len(one) == 20
    assert (now - one[0].at).total_seconds() == 600
    assert one[-1].at < now
    history.record(base)
    assert len(history.samples("one", None)) == 21
    assert one[10].cpu_percent == 70
    assert one[0].cpu_percent == one[-1].cpu_percent == 20
    assert all(sample.cpu_percent == 20 for sample in two)
    assert len(history.card_samples("one", None)) > 1


def test_history_rejects_intervals_below_history_resolution():
    base = Snapshot(1, datetime(2026, 1, 1, tzinfo=UTC), True, [])
    with pytest.raises(ValueError):
        history_snapshots(base, seed=1, interval=0.1)
