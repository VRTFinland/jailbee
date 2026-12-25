"""Host load sampling: at most one stored sample per 30 s, pruned hourly,
whether or not any dashboard is active (#271)."""

from __future__ import annotations

import socket
import threading
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine

from jailbee.dashboard.system import SystemReader
from jailbee.db import _ensure_schema
from jailbee.db.host_history import read_since, record
from jailbee.state_service.host_history import HostHistorySampler, store
from jailbee.sysstat import LoadStatus, MemoryStatus

_REAL_HISTORY_DISKS = SystemReader.read_history_disks

T0 = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


LOAD = LoadStatus(2.5, 8)


def sampler_on(
    clock: Clock, load: LoadStatus | None = LOAD, memory: MemoryStatus | None = None
) -> HostHistorySampler:
    """A sampler with fixed host readings and a wall clock following ``clock``."""
    return HostHistorySampler(
        clock=clock,
        load=lambda: load,
        wall=lambda: T0 + timedelta(seconds=clock.now - 1000.0),
        memory=lambda: memory,
    )


@pytest.fixture
def engine(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)
    return engine


def gather(sampler: HostHistorySampler, engine, clock: Clock, seconds: float) -> None:
    clock.now += seconds
    plan = sampler.due()
    if plan is not None:
        store(engine, plan)


def loads(engine) -> list[float]:
    return [s.value for s in read_since(engine, "load1", T0 - timedelta(days=2))]


def test_ticks_within_30_seconds_store_one_sample(engine):
    clock = Clock()
    sampler = sampler_on(clock, memory=MemoryStatus(8192, 4096, 1024))
    gather(sampler, engine, clock, 0)
    for _ in range(9):
        gather(sampler, engine, clock, 3)  # 27 s later: still within the interval
    assert loads(engine) == [2.5]
    assert [s.value for s in read_since(engine, "cpus", T0 - timedelta(days=1))] == [8]
    assert [s.value for s in read_since(engine, "memory_used_bytes", T0)] == [4096]
    assert [s.value for s in read_since(engine, "memory_total_bytes", T0)] == [8192]

    gather(sampler, engine, clock, 3)  # 30 s after the first
    assert loads(engine) == [2.5, 2.5]
    stamps = [T0, T0 + timedelta(seconds=30)]
    assert [s.at for s in read_since(engine, "load1", T0)] == stamps
    assert read_since(engine, "memory_used_bytes", T0) == [(at, 4096) for at in stamps]
    assert read_since(engine, "memory_total_bytes", T0) == [(at, 8192) for at in stamps]


def test_an_unreadable_load_stores_nothing():
    assert sampler_on(Clock(), load=None).due() is None


def test_memory_only_sampling_prunes_both_series_on_schedule(engine):
    stale_at = T0 - timedelta(hours=30)
    stale = {"memory_used_bytes": 2048, "memory_total_bytes": 16384}
    record(engine, stale_at, stale)
    clock = Clock()
    sampler = sampler_on(clock, load=None, memory=MemoryStatus(8192, 4096, 1024))

    def series(metric):
        # Read deliberately beyond the public query's 24-hour limit: that limit
        # must not hide a failure to physically prune the old rows.
        return [s.value for s in read_since(engine, metric, stale_at)]

    gather(sampler, engine, clock, 0)
    assert series("memory_used_bytes") == [4096]
    assert series("memory_total_bytes") == [8192]

    record(engine, stale_at, stale)
    gather(sampler, engine, clock, 1800)
    assert series("memory_used_bytes") == [2048, 4096, 4096]
    assert series("memory_total_bytes") == [16384, 8192, 8192]
    gather(sampler, engine, clock, 1800)
    assert series("memory_used_bytes") == [4096, 4096, 4096]
    assert series("memory_total_bytes") == [8192, 8192, 8192]


# The server samples the host on its own schedule and never lets storage stop it.

from tests.test_state_recent_use import Gathered, connect  # noqa: E402
from tests.test_state_server import Running, reap_servers, wait_until  # noqa: E402, F401
from tests.test_state_server import sock_path as _socket_fixture  # noqa: E402

history_socket = _socket_fixture


class Idle(Gathered):
    """A gatherer that gathers nothing: no client is active (a hidden TUI, or
    only the broker's subscription)."""

    def tick(self, **kwargs):
        return None


def test_the_server_samples_the_host_with_no_active_client(history_socket):
    from jailbee.db import get_engine

    engine = get_engine()
    clock = Clock()
    # No client at all; the idle exit is pushed past the clock jumps below.
    Running(
        Idle(),
        history_socket,
        engine=engine,
        clock=clock,
        idle_timeout=3600,
        host_load=lambda: LOAD,
        host_memory=lambda: MemoryStatus(8192, 4096, 1024),
    )

    def series(metric):
        return [s.value for s in read_since(engine, metric, datetime.now(UTC) - timedelta(days=1))]

    wait_until(lambda: loads(engine) == [2.5], "the first idle sample")
    assert series("memory_used_bytes") == [4096]
    assert series("memory_total_bytes") == [8192]
    clock.now += 30
    wait_until(lambda: loads(engine) == [2.5, 2.5], "the idle sample 30 s later")
    assert series("memory_used_bytes") == [4096, 4096]
    assert series("memory_total_bytes") == [8192, 8192]


class GathersWhileActive(Gathered):
    """Gathers only while a client is active, as the real gatherer does."""

    def tick(self, *, active, **kwargs):
        return super().tick(**kwargs) if active else None


def test_an_inactive_client_does_not_stop_the_sampling(history_socket):
    from jailbee.db import get_engine

    engine = get_engine()
    clock = Clock()
    # A failing host read holds the first sample back until the client has gone
    # inactive and the interval has passed.
    readable = threading.Event()
    attempts: list[int] = []

    def host_load():
        value = LOAD if readable.is_set() else None
        attempts.append(1)  # after the decision: a recorded attempt had its answer
        return value

    gathered = GathersWhileActive()
    running = Running(
        gathered,
        history_socket,
        engine=engine,
        clock=clock,
        host_load=host_load,
    )
    client = connect()
    try:
        client.wait_first_snapshot(5)  # active: the gatherer gathers
        client.set_active(False)
        clients = running.server._clients
        wait_until(lambda: clients and not any(c.active for c in clients), "inactive")
        gathered.push()  # stays ungathered while the client is inactive
        # The first (failed) read has happened and is throttled, so no tick can
        # sample before the clock moves: exactly one sample follows.
        wait_until(lambda: attempts, "the first failed read")
        readable.set()
        clock.now += 30  # a failed read is retried only after the interval
        wait_until(lambda: loads(engine) == [2.5], "the first sample")
        clock.now += 30
        wait_until(lambda: loads(engine) == [2.5, 2.5], "the sample 30 s later")
        assert not gathered.pending.empty(), "the inactive client was gathered for"
    finally:
        client.close()


class Stalled(Gathered):
    """A gather that does not return until the test lets it."""

    def __init__(self) -> None:
        super().__init__()
        self.release = threading.Event()

    def tick(self, **kwargs):
        self.release.wait(30)
        return None


def test_a_stalled_gather_does_not_stop_the_sampling(history_socket):
    from jailbee.db import get_engine

    engine = get_engine()
    clock = Clock()
    stalled = Stalled()
    Running(
        stalled,
        history_socket,
        engine=engine,
        clock=clock,
        idle_timeout=3600,
        host_load=lambda: LOAD,
    )
    try:
        wait_until(lambda: loads(engine) == [2.5], "the first sample")
        clock.now += 30
        wait_until(lambda: loads(engine) == [2.5, 2.5], "the sample 30 s later")
    finally:
        stalled.release.set()


def test_tests_never_sample_the_real_host():
    """The suite's fixtures stand in "no load" for the host's /proc."""
    assert HostHistorySampler().due() is None


def test_a_storage_error_does_not_stop_the_gather_loop(history_socket, monkeypatch, caplog):
    from sqlalchemy.exc import OperationalError

    import jailbee.db.host_history as db_history
    from jailbee.db import get_engine

    def broken(*args, **kwargs):
        raise OperationalError("INSERT", {}, Exception("disk I/O error"))

    monkeypatch.setattr(db_history, "record", broken)
    gathered = Gathered()
    clock = Clock()
    Running(gathered, history_socket, engine=get_engine(), clock=clock, host_load=lambda: LOAD)
    client = connect()
    try:
        client.wait_first_snapshot(5)
        wait_until(lambda: "Could not sample host history" in caplog.text, "the logged error")
        clock.now += 60
        gathered.push()
        wait_until(lambda: client.latest().seq == 2, "the next snapshot")
    finally:
        client.close()


def test_the_server_samples_both_default_host_readers(history_socket, monkeypatch):
    from jailbee.db import get_engine

    monkeypatch.setattr("jailbee.state_service.host_history.read_load", lambda: LOAD)
    monkeypatch.setattr(
        "jailbee.state_service.host_history.read_memory", lambda: MemoryStatus(8192, 4096, 1024)
    )
    engine = get_engine()
    running = Running(Gathered(), history_socket, engine=engine, clock=Clock(), idle_timeout=3600)
    wait_until(lambda: loads(engine) == [2.5], "the first sample")
    running.server._stopping = True
    running.thread.join(timeout=5)
    assert not running.thread.is_alive()
    engine.dispose()
    monkeypatch.setattr("jailbee.state_service.host_history.read_load", lambda: None)
    monkeypatch.setattr("jailbee.state_service.host_history.read_memory", lambda: None)
    Running(Gathered(), history_socket, engine=engine)
    client = connect()
    try:
        client.wait_first_snapshot(5)
        memory = client.host_history("memory", timeout=5)
        assert memory.error is None
        assert [point.value for point in memory.samples] == [4096]
        assert [point.value for point in memory.capacity_bytes] == [8192]
        assert memory.samples[0].at == memory.capacity_bytes[0].at
    finally:
        client.close()


def test_sampling_continues_after_a_failed_write(history_socket, monkeypatch, caplog):
    import jailbee.state_service.host_history as history
    from jailbee.db import get_engine

    real_store = history.store
    failures = [RuntimeError("disk I/O error")]

    def flaky(*args, **kwargs):
        if failures:
            raise failures.pop()
        return real_store(*args, **kwargs)

    monkeypatch.setattr(history, "store", flaky)
    engine = get_engine()
    clock = Clock()
    Running(
        Idle(),
        history_socket,
        engine=engine,
        clock=clock,
        idle_timeout=3600,
        host_load=lambda: LOAD,
    )
    wait_until(lambda: "Could not sample host history" in caplog.text, "the logged error")
    assert loads(engine) == []
    clock.now += 30
    wait_until(lambda: loads(engine) == [2.5], "a sample after the failure")


def test_a_raising_load_reader_neither_stops_sampling_nor_the_shutdown(history_socket, caplog):
    import asyncio

    from jailbee.db import get_engine
    from jailbee.state_service.server import StateServer

    calls: list[int] = []

    def broken():
        calls.append(1)
        raise OSError("no /proc")

    clock = Clock()
    server = StateServer(
        Idle(), version="v1", engine=get_engine(), clock=clock, idle_timeout=3600, host_load=broken
    )
    outcome: list[BaseException | None] = []

    def run() -> None:
        try:
            asyncio.run(server.serve(history_socket))
            outcome.append(None)
        except BaseException as exc:
            outcome.append(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        wait_until(lambda: len(calls) >= 1, "the first read")
        assert "Could not sample host history" in caplog.text
        first = len(calls)
        clock.now += 30
        wait_until(lambda: len(calls) > first, "a read after the failure")
    finally:
        server._stopping = True
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert outcome == [None]
    with pytest.raises(OSError):  # the listener is closed after the shutdown
        socket.socket(socket.AF_UNIX).connect(str(history_socket))


def test_a_failed_read_is_throttled_like_a_successful_one():
    clock = Clock()
    calls: list[int] = []

    def unreadable():
        calls.append(1)
        return None

    sampler = HostHistorySampler(clock=clock, load=unreadable)
    for _ in range(10):
        assert sampler.due() is None
        clock.now += 2
    assert len(calls) == 1
    clock.now += 30
    sampler.due()
    assert len(calls) == 2


# The query: a window of one metric's samples plus the CPU count samples.


def test_the_query_returns_the_window_capped_at_retention(history_socket):
    from jailbee.db import get_engine

    engine = get_engine()
    now = datetime.now(UTC).replace(microsecond=0)
    for hours, load, cpus in ((30, 9.0, 4), (20, 4.0, 6), (1, 1.0, 8)):
        record(engine, now - timedelta(hours=hours), {"load1": load, "cpus": cpus, "mem": 5.0})
    Running(Gathered(), history_socket, engine=engine, host_load=lambda: None)
    client = connect()
    try:
        client.wait_first_snapshot(5)
        before = datetime.now(UTC)
        default = client.host_history("load1", timeout=5)
        assert default.error is None
        # The clock the window was chosen by, for the chart to end at.
        assert default.now is not None and before <= default.now <= datetime.now(UTC)
        assert [(s.at, s.value) for s in default.samples] == [(now - timedelta(hours=1), 1.0)]
        assert [s.value for s in default.cpus] == [8]

        capped = client.host_history("load1", window_seconds=7 * 24 * 3600, timeout=5)
        assert [s.value for s in capped.samples] == [4.0, 1.0]
        assert [s.value for s in capped.cpus] == [6, 8]
    finally:
        client.close()


def test_default_server_does_not_sample_real_disk(monkeypatch):
    from jailbee.state_service.server import StateServer
    from jailbee.sysstat import DiskStatus

    monkeypatch.setattr("jailbee.dashboard.system.read_disk", lambda path: DiskStatus(300, 200))
    server = StateServer(
        Gathered(), clock=Clock(), host_load=lambda: None, host_memory=lambda: None
    )
    assert server._host_history.due() is None


def test_server_history_bounds_incus_calls_and_continues_after_timeout(monkeypatch):
    import json
    import subprocess

    from jailbee.incus import Incus
    from jailbee.state_service.server import StateServer
    from jailbee.sysstat import DiskStatus

    calls = []
    now = [1000.0]

    def run(cmd, **kwargs):
        calls.append((cmd, kwargs["timeout"]))
        if cmd[1:3] == ["storage", "list"]:
            output = json.dumps(
                [{"name": n, "config": {"source": "/unrelated"}} for n in ("alpha", "beta")]
            )
        elif "alpha" in cmd[-1]:
            now[0] += kwargs["timeout"]
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        else:
            output = json.dumps({"space": {"total": 100, "used": 60}})
        return subprocess.CompletedProcess(cmd, 0, stdout=output, stderr="")

    monkeypatch.setattr(SystemReader, "read_history_disks", _REAL_HISTORY_DISKS)
    monkeypatch.setattr("jailbee.dashboard.system.time.monotonic", lambda: now[0])
    monkeypatch.setattr("jailbee.incus.subprocess.run", run)
    monkeypatch.setattr("jailbee.dashboard.system.read_disk", lambda path: DiskStatus(300, 200))
    monkeypatch.setattr(
        "jailbee.dashboard.system.pool_names", lambda groups: ("alpha", "beta", "stale")
    )
    incus = Incus()
    server = StateServer(Gathered(), clock=Clock(), view_incus=incus, host_load=lambda: LOAD)
    server._latest = type("Snapshot", (), {"groups": ()})()
    values = server._host_history.due().values
    assert values["load1"] == 2.5
    assert values["pool:beta:used"] == 60
    assert values["root:used"] == 100
    assert "pool:alpha:used" not in values
    assert not any("stale" in cmd[-1] for cmd, _ in calls)
    assert incus._deadline is None
    assert all(timeout is not None and 0 < timeout <= 1 for _, timeout in calls)


def test_server_persists_healthy_history_after_pool_timeout(history_socket, monkeypatch):
    import json
    import subprocess

    from jailbee.db import get_engine
    from jailbee.incus import Incus
    from jailbee.sysstat import DiskStatus

    calls = []

    def run(cmd, **kwargs):
        calls.append((cmd, kwargs["timeout"]))
        if cmd[1:3] == ["storage", "list"]:
            output = json.dumps([{"name": "alpha"}, {"name": "beta"}])
        elif "alpha" in cmd[-1]:
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        else:
            output = json.dumps({"space": {"total": 100, "used": 60}})
        return subprocess.CompletedProcess(cmd, 0, stdout=output, stderr="")

    monkeypatch.setattr(SystemReader, "read_history_disks", _REAL_HISTORY_DISKS)
    monkeypatch.setattr("jailbee.incus.subprocess.run", run)
    monkeypatch.setattr("jailbee.dashboard.system.read_disk", lambda path: DiskStatus(300, 200))
    monkeypatch.setattr("jailbee.dashboard.system.pool_names", lambda groups: ("alpha", "beta"))
    engine = get_engine()
    clock = Clock()
    Running(Gathered(), history_socket, engine=engine, clock=clock, view_incus=Incus())
    client = connect()
    try:
        client.wait_first_snapshot(5)
        wait_until(lambda: bool(client.host_history("root", timeout=5).samples), "initial sample")
        initial_root_time = client.host_history("root", timeout=5).samples[-1].at
        clock.now += 30
        wait_until(
            lambda: client.host_history("root", timeout=5).samples[-1].at > initial_root_time,
            "disk sample after timeout",
        )
        beta = client.host_history("pool", pool="beta", timeout=5)
        latest_root = client.host_history("root", timeout=5).samples[-1]
        assert latest_root.at > initial_root_time
        assert any(s.value == 60 and s.at == latest_root.at for s in beta.samples)
        assert not client.host_history("pool", pool="alpha", timeout=5).samples
        assert any("alpha" in cmd[-1] for cmd, _ in calls)
        assert all(timeout is not None and 0 < timeout <= 1 for _, timeout in calls)
    finally:
        client.close()


def test_history_total_budget_stops_many_hung_pools(monkeypatch):
    import json
    import subprocess

    from jailbee.incus import Incus
    from jailbee.state_service.server import StateServer

    now = [1000.0]
    calls = []
    names = tuple(f"pool{i:02}" for i in range(30))

    def run(cmd, **kwargs):
        calls.append((cmd, kwargs["timeout"]))
        timeout = kwargs["timeout"]
        if cmd[1:3] == ["storage", "list"]:
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps([{"name": n} for n in names]), stderr=""
            )
        now[0] += timeout
        raise subprocess.TimeoutExpired(cmd, timeout)

    monkeypatch.setattr(SystemReader, "read_history_disks", _REAL_HISTORY_DISKS)
    monkeypatch.setattr("jailbee.dashboard.system.time.monotonic", lambda: now[0])
    monkeypatch.setattr("jailbee.incus.subprocess.run", run)
    monkeypatch.setattr("jailbee.dashboard.system.pool_names", lambda groups: names)
    server = StateServer(Gathered(), clock=Clock(), view_incus=Incus(), host_load=lambda: LOAD)
    server._latest = type("Snapshot", (), {"groups": ()})()
    assert server._host_history.due().values["load1"] == 2.5
    assert now[0] <= 1010
    assert len(calls) == 11
    assert [cmd[-1].split("/")[-2] for cmd, _ in calls[1:]] == list(names[:10])
    assert all(timeout is not None and 0 < timeout <= 1 for _, timeout in calls)


def test_history_deduplicates_root_for_pool_source(monkeypatch):
    import json
    import subprocess

    from jailbee.incus import Incus
    from jailbee.state_service.server import StateServer
    from jailbee.sysstat import DiskStatus

    def run(cmd, **kwargs):
        if cmd[1:3] == ["storage", "list"]:
            output = json.dumps([{"name": "alpha", "config": {"source": "/"}}])
        else:
            output = json.dumps({"space": {"total": 100, "used": 40}})
        return subprocess.CompletedProcess(cmd, 0, stdout=output, stderr="")

    monkeypatch.setattr(SystemReader, "read_history_disks", _REAL_HISTORY_DISKS)
    monkeypatch.setattr("jailbee.incus.subprocess.run", run)
    monkeypatch.setattr("jailbee.dashboard.system.read_disk", lambda path: DiskStatus(300, 200))
    monkeypatch.setattr("jailbee.dashboard.system.pool_names", lambda groups: ("alpha",))
    server = StateServer(Gathered(), clock=Clock(), view_incus=Incus())
    server._latest = type("Snapshot", (), {"groups": ()})()
    values = server._host_history.due().values
    assert values["pool:alpha:used"] == 40
    assert "root:used" not in values


def test_history_rotates_past_hung_pools(monkeypatch):
    import json
    import subprocess

    from jailbee.incus import Incus
    from jailbee.state_service.server import StateServer

    now = [1000.0]
    names = tuple(f"pool{i:02}" for i in range(12))
    calls = []

    def run(cmd, **kwargs):
        calls.append((cmd, kwargs["timeout"]))
        if cmd[1:3] == ["storage", "list"]:
            output = json.dumps([{"name": name} for name in names])
        elif "pool11" in cmd[-1]:
            output = json.dumps({"space": {"total": 100, "used": 42}})
        else:
            now[0] += kwargs["timeout"]
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        return subprocess.CompletedProcess(cmd, 0, stdout=output, stderr="")

    monkeypatch.setattr(SystemReader, "read_history_disks", _REAL_HISTORY_DISKS)
    monkeypatch.setattr("jailbee.dashboard.system.time.monotonic", lambda: now[0])
    monkeypatch.setattr("jailbee.incus.subprocess.run", run)
    monkeypatch.setattr("jailbee.dashboard.system.pool_names", lambda groups: names)
    clock = Clock()
    server = StateServer(Gathered(), clock=clock, view_incus=Incus(), host_load=lambda: LOAD)
    server._latest = type("Snapshot", (), {"groups": ()})()
    first = server._host_history.due().values
    clock.now += 30
    second = server._host_history.due().values
    assert "pool:pool11:used" not in first
    assert second["pool:pool11:used"] == 42
    assert all(timeout is not None and 0 < timeout <= 1 for _, timeout in calls)


def test_history_list_timeout_uses_known_names_and_scoped_sources(monkeypatch):
    import json
    import subprocess

    from jailbee.incus import Incus
    from jailbee.state_service.server import StateServer
    from jailbee.sysstat import DiskStatus

    listed = [True]
    wanted = [("alpha",)]
    calls = []

    def run(cmd, **kwargs):
        calls.append((cmd, kwargs["timeout"]))
        if cmd[1:3] == ["storage", "list"]:
            if not listed[0]:
                raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
            output = json.dumps([{"name": "alpha", "config": {"source": "/"}}])
        elif "stale" in cmd[-1]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="pool unavailable")
        else:
            output = json.dumps({"space": {"total": 100, "used": 40}})
        return subprocess.CompletedProcess(cmd, 0, stdout=output, stderr="")

    monkeypatch.setattr(SystemReader, "read_history_disks", _REAL_HISTORY_DISKS)
    monkeypatch.setattr("jailbee.incus.subprocess.run", run)
    monkeypatch.setattr("jailbee.dashboard.system.read_disk", lambda path: DiskStatus(300, 200))
    monkeypatch.setattr("jailbee.dashboard.system.pool_names", lambda groups: wanted[0])
    clock = Clock()
    server = StateServer(Gathered(), clock=clock, view_incus=Incus())
    server._latest = type("Snapshot", (), {"groups": ()})()
    assert "root:used" not in server._host_history.due().values
    listed[0] = False
    wanted[0] = ("beta", "stale")
    clock.now += 30
    values = server._host_history.due().values
    assert values["pool:beta:used"] == 40
    assert values["root:used"] == 100
    assert "pool:stale:used" not in values
    assert any("stale" in cmd[-1] for cmd, _ in calls)
    assert all(timeout is not None and 0 < timeout <= 1 for _, timeout in calls)


def test_history_list_timeout_without_inventory_queries_known_pool(monkeypatch):
    import json
    import subprocess

    from jailbee.incus import Incus
    from jailbee.state_service.server import StateServer

    calls = []

    def run(cmd, **kwargs):
        calls.append((cmd, kwargs["timeout"]))
        if cmd[1:3] == ["storage", "list"]:
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        return subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps({"space": {"total": 100, "used": 40}}), stderr=""
        )

    monkeypatch.setattr(SystemReader, "read_history_disks", _REAL_HISTORY_DISKS)
    monkeypatch.setattr("jailbee.incus.subprocess.run", run)
    monkeypatch.setattr("jailbee.dashboard.system.pool_names", lambda groups: ("beta",))
    server = StateServer(Gathered(), clock=Clock(), view_incus=Incus())
    server._latest = type("Snapshot", (), {"groups": ()})()
    assert server._host_history.due().values["pool:beta:used"] == 40
    assert len(calls) == 2
    assert all(timeout is not None and 0 < timeout <= 1 for _, timeout in calls)


def test_history_profile_timeout_is_bounded_and_preserves_root(monkeypatch):
    import subprocess

    from jailbee.incus import Incus
    from jailbee.state_service.server import StateServer
    from jailbee.sysstat import DiskStatus

    calls = []

    def run(cmd, **kwargs):
        calls.append((cmd, kwargs["timeout"]))
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(SystemReader, "read_history_disks", _REAL_HISTORY_DISKS)
    monkeypatch.setattr("jailbee.incus.subprocess.run", run)
    monkeypatch.setattr("jailbee.dashboard.system.read_disk", lambda path: DiskStatus(300, 200))
    server = StateServer(Gathered(), clock=Clock(), view_incus=Incus(), host_load=lambda: LOAD)
    values = server._host_history.due().values
    assert values["load1"] == 2.5
    assert values["root:used"] == 100
    assert len(calls) == 1
    assert calls[0][0][1:3] == ["profile", "show"]
    assert calls[0][1] is not None and 0 < calls[0][1] <= 1


def test_history_reuses_default_identity_but_not_usage_after_profile_failure(
    monkeypatch, tmp_path, engine
):
    import json
    import subprocess

    from jailbee.incus import Incus
    from jailbee.state_service.host_history import read_window
    from jailbee.sysstat import DiskStatus

    phase = [0]
    calls = []

    def run(cmd, **kwargs):
        calls.append((cmd, kwargs["timeout"]))
        if cmd[1:3] == ["profile", "show"]:
            if phase[0] in (1, 2, 4):
                raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
            output = "devices: {}" if phase[0] == 3 else "devices:\n  root:\n    pool: alpha\n"
        elif cmd[1:3] == ["storage", "list"]:
            output = json.dumps([{"name": "alpha", "config": {"source": str(tmp_path)}}])
        else:
            if phase[0] == 2:
                raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
            output = json.dumps({"space": {"total": 100, "used": 40 if phase[0] == 0 else 70}})
        return subprocess.CompletedProcess(cmd, 0, stdout=output, stderr="")

    monkeypatch.setattr(SystemReader, "read_history_disks", _REAL_HISTORY_DISKS)
    monkeypatch.setattr("jailbee.incus.subprocess.run", run)
    monkeypatch.setattr("jailbee.dashboard.system.read_disk", lambda path: DiskStatus(300, 200))
    reader = SystemReader(interval=10, root=tmp_path)
    clock = Clock()
    sampler = HostHistorySampler(
        clock=clock,
        wall=lambda: T0 + timedelta(seconds=clock.now - 1000),
        load=lambda: LOAD,
        memory=lambda: None,
        disks=lambda: reader.read_history_disks(Incus(), []),
    )
    for step in range(5):
        phase[0] = step
        plan = sampler.due()
        assert plan is not None
        store(engine, plan)
        clock.now += 30
    samples, _ = read_window(engine, "pool", 3600, now=T0 + timedelta(seconds=150), pool="alpha")
    assert [(s.at, s.value) for s in samples] == [(T0, 40), (T0 + timedelta(seconds=30), 70)]
    roots, _ = read_window(engine, "root", 3600, now=T0 + timedelta(seconds=150))
    assert [(s.at, s.value) for s in roots] == [
        (T0 + timedelta(seconds=90), 100),
        (T0 + timedelta(seconds=120), 100),
    ]
    assert all(timeout is not None and 0 < timeout <= 1 for _, timeout in calls)


def test_history_refreshes_stale_default_pool(monkeypatch):
    import json
    import subprocess

    from jailbee.incus import Incus
    from jailbee.state_service.server import StateServer

    default = ["alpha"]

    def run(cmd, **kwargs):
        if cmd[1:3] == ["profile", "show"]:
            output = f"devices:\n  root:\n    pool: {default[0]}\n"
        elif cmd[1:3] == ["storage", "list"]:
            output = json.dumps([{"name": name, "config": {}} for name in ("alpha", "beta")])
        else:
            output = json.dumps({"space": {"total": 100, "used": 40}})
        return subprocess.CompletedProcess(cmd, 0, stdout=output, stderr="")

    monkeypatch.setattr(SystemReader, "read_history_disks", _REAL_HISTORY_DISKS)
    monkeypatch.setattr("jailbee.incus.subprocess.run", run)
    server = StateServer(Gathered(), clock=Clock(), view_incus=Incus())
    assert "pool:alpha:used" in server._host_history.due().values
    default[0] = "beta"
    server._host_history._clock.now += 30
    assert "pool:beta:used" in server._host_history.due().values


def test_server_disk_history_skips_failed_pool_and_keeps_root(history_socket, monkeypatch):
    from jailbee.db import get_engine
    from jailbee.state_service.server import StateServer
    from jailbee.sysstat import DiskStatus

    class Incus:
        failed = False

        def with_deadline(self, deadline):
            return self

        def profile_show(self, name):
            return "devices:\n  root:\n    pool: alpha\n"

        def list_storage_pools(self):
            return [{"name": name, "config": {"source": "/other"}} for name in ("alpha", "beta")]

        def storage_pool_resources(self, name):
            if self.failed and name == "alpha":
                raise OSError("unavailable")
            return {"space": {"total": 100, "used": 40 if name == "alpha" else 60}}

    monkeypatch.setattr(SystemReader, "read_history_disks", _REAL_HISTORY_DISKS)
    monkeypatch.setattr("jailbee.dashboard.system.read_disk", lambda path: DiskStatus(300, 200))
    incus = Incus()
    clock = Clock()
    engine = get_engine()
    server = StateServer(Gathered(), engine=engine, clock=clock, view_incus=incus)
    server._latest = type("Snapshot", (), {"groups": ()})()
    monkeypatch.setattr("jailbee.dashboard.system.pool_names", lambda groups: ("alpha", "beta"))
    store(engine, server._host_history.due())
    incus.failed = True
    clock.now += 30
    store(engine, server._host_history.due())
    monkeypatch.setattr("jailbee.dashboard.system.read_disk", lambda path: None)
    Running(Gathered(), history_socket, engine=engine, host_load=lambda: None)
    client = connect()
    try:
        client.wait_first_snapshot(5)
        assert [s.value for s in client.host_history("pool", pool="alpha", timeout=5).samples] == [
            40
        ]
        assert [s.value for s in client.host_history("pool", pool="beta", timeout=5).samples] == [
            60,
            60,
        ]
        assert [s.value for s in client.host_history("root", timeout=5).samples] == [100, 100]
    finally:
        client.close()


def test_disk_sampling_and_query_keeps_pools_separate(history_socket, monkeypatch):
    monkeypatch.setattr("jailbee.dashboard.system.read_disk", lambda path: None)
    from jailbee.dashboard.system import PoolStatus
    from jailbee.db import get_engine
    from jailbee.sysstat import DiskStatus

    engine = get_engine()
    now = datetime.now(UTC) - timedelta(minutes=1)
    sampler = HostHistorySampler(
        load=lambda: None,
        memory=lambda: None,
        disks=lambda: (
            (
                PoolStatus("alpha", DiskStatus(total=100, available=60)),
                PoolStatus("beta", DiskStatus(total=200, available=120)),
            ),
            DiskStatus(total=300, available=200),
        ),
        wall=lambda: now,
    )
    plan = sampler.due()
    assert plan is not None
    store(engine, plan)
    Running(Gathered(), history_socket, engine=engine, host_load=lambda: None)
    client = connect()
    try:
        client.wait_first_snapshot(5)
        alpha = client.host_history("pool", pool="alpha", timeout=5)
        beta = client.host_history("pool", pool="beta", timeout=5)
        root = client.host_history("root", timeout=5)
        assert [s.value for s in alpha.samples] == [40]
        assert [s.value for s in alpha.capacity_bytes] == [100]
        assert [s.value for s in beta.samples] == [80]
        assert [s.value for s in beta.capacity_bytes] == [200]
        assert [s.value for s in root.samples] == [100]
        assert [s.value for s in root.capacity_bytes] == [300]
        assert client.host_history("pool", timeout=5).error is not None
    finally:
        client.close()


def test_swap_sampling_and_query(history_socket):
    from jailbee.db import get_engine

    engine = get_engine()
    now = datetime.now(UTC) - timedelta(minutes=1)
    sampler = HostHistorySampler(
        load=lambda: None,
        memory=lambda: MemoryStatus(100, 40, 0, swap_total=80, swap_free=30, swap_cached=10),
        wall=lambda: now,
    )
    plan = sampler.due()
    assert plan is not None
    store(engine, plan)
    Running(Gathered(), history_socket, engine=engine, host_load=lambda: None)
    client = connect()
    try:
        client.wait_first_snapshot(5)
        reply = client.host_history("swap", timeout=5)
        assert reply.error is None
        assert [s.value for s in reply.samples] == [40]
        assert [s.value for s in reply.capacity_bytes] == [80]
    finally:
        client.close()


def test_swapless_and_unreadable_memory_do_not_block_load(history_socket):
    from jailbee.db import get_engine

    engine = get_engine()
    now = datetime.now(UTC) - timedelta(minutes=1)
    sampler = HostHistorySampler(
        load=lambda: LOAD, memory=lambda: MemoryStatus(100, 40, 0), wall=lambda: now
    )
    plan = sampler.due()
    assert plan is not None
    store(engine, plan)

    def unreadable():
        raise OSError("unreadable")

    sampler = HostHistorySampler(
        load=lambda: LOAD, memory=unreadable, wall=lambda: now + timedelta(seconds=30)
    )
    plan = sampler.due()
    assert plan is not None
    store(engine, plan)
    Running(Gathered(), history_socket, engine=engine, host_load=lambda: None)
    client = connect()
    try:
        client.wait_first_snapshot(5)
        assert client.host_history("swap", timeout=5).samples == []
        assert len(client.host_history("load1", timeout=5).samples) == 2
    finally:
        client.close()


def test_the_query_rejects_an_unknown_metric(history_socket):
    from jailbee.db import get_engine

    engine = get_engine()
    record(engine, datetime.now(UTC) - timedelta(minutes=5), {"mem": 5.0, "load1": 1.0})
    Running(Gathered(), history_socket, engine=engine, host_load=lambda: None)
    client = connect()
    try:
        client.wait_first_snapshot(5)
        reply = client.host_history("mem", timeout=5)
        assert reply.error is not None and "mem" in reply.error
        assert reply.samples == [] and reply.cpus == []
    finally:
        client.close()


def test_a_failed_read_answers_unavailable_and_keeps_serving(history_socket, monkeypatch, caplog):
    from sqlalchemy.exc import OperationalError

    import jailbee.db.host_history as db_history
    from jailbee.db import get_engine

    engine = get_engine()
    record(engine, datetime.now(UTC) - timedelta(minutes=5), {"load1": 1.0, "cpus": 8})
    original = db_history.read_since
    failures = [OperationalError("SELECT", {}, Exception("disk I/O error"))]

    def flaky(*args, **kwargs):
        if failures:
            raise failures.pop()
        return original(*args, **kwargs)

    monkeypatch.setattr(db_history, "read_since", flaky)
    Running(Gathered(), history_socket, engine=engine, host_load=lambda: None)
    client = connect()
    try:
        client.wait_first_snapshot(5)
        failed = client.host_history("load1", timeout=5)
        assert failed.error == "host history unavailable"
        assert failed.samples == [] and failed.cpus == []
        assert "Could not read host history" in caplog.text
        assert [s.value for s in client.host_history("load1", timeout=5).samples] == [1.0]
    finally:
        client.close()


@pytest.mark.parametrize("window", [float("nan"), float("inf"), 0.0, -3600.0])
def test_a_meaningless_window_reads_the_default_twelve_hours(engine, window):
    from jailbee.state_service.host_history import read_window

    for hours, load, count in ((13, 7.0, 4), (11, 3.0, 6), (1, 1.0, 8)):
        record(engine, T0 - timedelta(hours=hours), {"load1": load, "cpus": count})
    samples, cpus = read_window(engine, "load1", window, now=T0)
    assert [s.value for s in samples] == [3.0, 1.0]
    assert [s.value for s in cpus] == [6, 8]


def test_the_cpu_count_is_sent_only_where_it_changes(engine):
    from jailbee.state_service.host_history import read_window

    counts = (8, 8, 8, 16, 16, 8, 8)
    for minutes, count in zip(range(70, 0, -10), counts, strict=True):
        record(engine, T0 - timedelta(minutes=minutes), {"load1": 1.0, "cpus": count})
    samples, cpus = read_window(engine, "load1", 3600 * 2, now=T0)

    assert len(samples) == len(counts)  # load1 stays raw
    assert [(s.at, s.value) for s in cpus] == [
        (T0 - timedelta(minutes=70), 8),
        (T0 - timedelta(minutes=40), 16),
        (T0 - timedelta(minutes=20), 8),
    ]
