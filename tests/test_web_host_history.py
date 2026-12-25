"""Host load history through the browser WebSocket and the real state service (#271)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from jailbee.db import get_engine
from jailbee.db.host_history import record
from jailbee.state_service import StateServiceUnavailable
from jailbee.state_service.client import StateClient
from jailbee.state_service.host_history import HostHistorySampler, store
from jailbee.sysstat import LoadStatus, MemoryStatus
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.test_state_server import Running, reap_servers  # noqa: F401
from tests.test_web_container_details import Ticks
from tests.web_fakes import FakeSnapshotSource, FakeSourceFactory, snapshot, wait_until


def _reply(ws, request_id: str) -> dict:
    while True:
        frame = ws.receive_json()
        if frame.get("request_id") == request_id:
            return frame


def test_host_history_request_returns_the_stored_window(tmp_path, monkeypatch):
    from jailbee.state_service import paths

    path = tmp_path / "state.sock"
    monkeypatch.setattr(paths, "socket_path", lambda: path)
    monkeypatch.setattr("jailbee.state_service.client.socket_path", lambda: path)
    engine = get_engine()
    now = datetime.now(UTC).replace(microsecond=0)
    record(engine, now - timedelta(hours=26), {"load1": 9.0, "cpus": 4})
    record(engine, now - timedelta(hours=13), {"load1": 7.0, "cpus": 8})
    record(engine, now - timedelta(hours=2), {"load1": 3.25, "cpus": 8})
    record(engine, now - timedelta(minutes=1), {"load1": 1.5, "cpus": 16})
    Running(Ticks(), path, engine=engine, host_load=lambda: None)
    sources: list[StateClient] = []

    def source(on_update):
        result = StateClient(None, on_update=on_update, version="v1", spawn=lambda: None)
        sources.append(result)
        return result

    deps = WebDeps(
        snapshot_source=source,
        engine=engine,
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
    )
    with TestClient(create_app(deps)) as client:
        with client.websocket_connect("/api/ws") as ws:
            ws.send_json({"type": "auth", "v": PROTOCOL_VERSION, "token": ""})
            assert ws.receive_json()["type"] == "hello"
            wait_until(lambda: sources and sources[0]._sock is not None)

            ws.send_json(
                {
                    "type": "host_history",
                    "v": PROTOCOL_VERSION,
                    "request_id": "h1",
                    "metric": "load1",
                }
            )
            before = datetime.now(UTC)
            reply = _reply(ws, "h1")
            # The host's clock, for the browser to end the chart at whatever its own reads.
            host_now = datetime.fromisoformat(reply["now"].replace("Z", "+00:00"))
            assert before - timedelta(seconds=1) <= host_now <= datetime.now(UTC)
            assert reply["type"] == "host_history"
            assert reply["metric"] == "load1"
            assert [s["value"] for s in reply["samples"]] == [3.25, 1.5]
            assert [s["value"] for s in reply["cpus"]] == [8, 16]
            stamp = datetime.fromisoformat(reply["samples"][-1]["at"].replace("Z", "+00:00"))
            assert stamp == now - timedelta(minutes=1)

            ws.send_json(
                {
                    "type": "host_history",
                    "v": PROTOCOL_VERSION,
                    "request_id": "h2",
                    "metric": "load1",
                    "window_seconds": 30 * 3600,
                }
            )
            # 30 h asked, 24 h (the retention) served: the 26 h old sample stays out.
            capped = _reply(ws, "h2")
            assert [s["value"] for s in capped["samples"]] == [7.0, 3.25, 1.5]
            assert [s["value"] for s in capped["cpus"]] == [8, 16]  # changes only

            ws.send_json(
                {
                    "type": "host_history",
                    "v": PROTOCOL_VERSION,
                    "request_id": "h3",
                    "metric": "unknown",
                }
            )
            refused = _reply(ws, "h3")
            assert refused["type"] == "host_history_error"
            assert "unknown" in refused["message"]


def test_memory_samples_reach_the_browser_from_persistent_storage(tmp_path, monkeypatch):
    from jailbee.state_service import paths

    path = tmp_path / "state.sock"
    monkeypatch.setattr(paths, "socket_path", lambda: path)
    monkeypatch.setattr("jailbee.state_service.client.socket_path", lambda: path)
    engine = get_engine()
    now = datetime(2026, 12, 16, 14, 5, tzinfo=UTC)

    class QueryClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr("jailbee.state_service.server.datetime", QueryClock)
    at = now - timedelta(hours=25)
    clock = 0.0
    gib = 2**30
    load = LoadStatus(1.25, 4)
    memory = MemoryStatus(16 * gib, 10 * gib, 3 * gib)

    def read_load():
        if load is None:
            raise OSError("load unavailable")
        return load

    def read_memory():
        if memory is None:
            raise OSError("memory unavailable")
        return memory

    sampler = HostHistorySampler(
        clock=lambda: clock, wall=lambda: at, load=read_load, memory=read_memory
    )

    def sample(stamp):
        nonlocal at, clock
        clock += (stamp - at).total_seconds()
        at = stamp
        plan = sampler.due()
        assert plan is not None
        store(engine, plan)

    sample(at)
    sample(now - timedelta(hours=12, seconds=15))
    sample(now - timedelta(seconds=300))
    memory = MemoryStatus(16 * gib, 9 * gib, 4 * gib)
    sample(now - timedelta(seconds=270))
    memory = MemoryStatus(0, 0, 0)  # invalid, but load still succeeds
    sample(now - timedelta(seconds=240))
    memory = None  # an exception must also leave load sampling intact
    sample(now - timedelta(seconds=210))
    memory = MemoryStatus(32 * gib, 24 * gib, 4 * gib)
    load = None  # a load read failure cannot suppress memory
    sample(now - timedelta(seconds=30))
    engine.dispose()  # reconnect to the same persistent database

    # Keep the live sampler from pruning seeded history against the real clock.
    monkeypatch.setattr(
        "jailbee.dashboard.system.SystemReader.read_history_disks", lambda *args: ((), None)
    )
    Running(Ticks(), path, engine=engine, host_load=lambda: None, host_memory=lambda: None)
    sources: list[StateClient] = []

    def source(on_update):
        result = StateClient(None, on_update=on_update, version="v1", spawn=lambda: None)
        sources.append(result)
        return result

    from tests.test_web_light_messages import send, until

    deps = WebDeps(
        snapshot_source=source,
        engine=engine,
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        until(ws, "hello")
        wait_until(lambda: sources and sources[0]._sock is not None)
        send(ws, "host_history", request_id="mem", metric="memory", window_seconds=7 * 86400)
        reply = _reply(ws, "mem")
        assert reply["type"] == "host_history"
        assert reply["metric"] == "memory"
        assert reply["cpus"] == []
        assert datetime.fromisoformat(reply["now"]) == now

        def series(key):
            return [(datetime.fromisoformat(s["at"]), s["value"]) for s in reply[key]]

        predecessor = now - timedelta(hours=12, seconds=15)
        first, second, last = (now - timedelta(seconds=s) for s in (300, 270, 30))
        in_window = [(first, 6 * gib), (second, 7 * gib), (last, 8 * gib)]
        assert series("samples") == [(predecessor, 6 * gib), *in_window]
        assert series("capacity_bytes") == [(predecessor, 16 * gib), (last, 32 * gib)]

        send(ws, "host_history", request_id="edge", metric="memory")
        reply = _reply(ws, "edge")
        assert series("samples") == in_window  # do not extend the used series back to the edge
        assert series("capacity_bytes") == [(predecessor, 16 * gib), (last, 32 * gib)]

        send(ws, "host_history", request_id="exact", metric="memory", window_seconds=30)
        reply = _reply(ws, "exact")
        assert series("samples") == [(last, 8 * gib)]
        assert series("capacity_bytes") == [(last, 32 * gib)]  # already known at the edge
        send(ws, "host_history", request_id="load", metric="load1")
        reply = _reply(ws, "load")
        assert [s["value"] for s in reply["samples"]] == [1.25, 1.25, 1.25, 1.25]
        assert [s["value"] for s in reply["cpus"]] == [4]
        assert "capacity_bytes" not in reply
        record(
            engine,
            now - timedelta(seconds=20),
            {"swap_used_bytes": 3 * gib, "swap_total_bytes": 4 * gib},
        )
        send(ws, "host_history", request_id="swap", metric="swap")
        reply = _reply(ws, "swap")
        assert reply["type"] == "host_history"
        assert [s["value"] for s in reply["samples"]] == [3 * gib]
        assert [s["value"] for s in reply["capacity_bytes"]] == [4 * gib]
        send(ws, "host_history", request_id="private", metric="memory_total_bytes")
        assert _reply(ws, "private")["type"] == "host_history_error"


def test_pool_history_requires_a_visible_pool(mocker):
    from dataclasses import replace

    from jailbee.dashboard.system import PoolStatus, SystemStatus
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope
    from jailbee.state_service.protocol import HostHistoryReply
    from jailbee.sysstat import DiskStatus
    from tests.test_web_light_messages import deps, send, until
    from tests.web_fakes import container, repo_group, snapshot_of

    snap = replace(
        snapshot_of(
            repo_group("alpha", container("alpha-1", root_pool="fast")),
            repo_group("secret", container("secret-1", repo="secret", root_pool="vault")),
        ),
        system=SystemStatus(
            None,
            (PoolStatus("fast", DiskStatus(100, 50)), PoolStatus("vault", DiskStatus(200, 30))),
            None,
        ),
    )
    factory = FakeSourceFactory(initial=snap)
    asked = mocker.patch.object(
        FakeSnapshotSource,
        "host_history",
        autospec=True,
        return_value=HostHistoryReply("x", "pool", datetime.now(UTC)),
    )
    config = replace(deps(factory), repo_scope=RemoteRepoScope(frozenset({"secret"})))
    with TestClient(create_app(config)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        until(ws, "hello")
        wait_until(lambda: factory.made and factory.made[0].started)
        import time

        def history_reply():
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                send(ws, "get_card_settings")
                while (frame := ws.receive_json())["type"] != "card_settings":
                    if frame["type"] in {"host_history", "host_history_error"}:
                        return frame
            pytest.fail("No history reply")

        for name in ("vault", "missing", None):
            send(ws, "host_history", request_id=f"denied-{name}", metric="pool", pool=name)
            reply = history_reply()
            assert reply["type"] == "host_history_error"
            assert reply["request_id"] == f"denied-{name}"
        asked.assert_not_called()
        send(ws, "host_history", request_id="allowed", metric="pool", pool="fast")
        assert until(ws, "host_history")["request_id"] == "allowed"
        assert asked.call_args.kwargs["pool"] == "fast"


# The web layer's own failure path: an unreachable state service is a refusal, not silence.


@pytest.mark.parametrize(
    "error", [StateServiceUnavailable("state service disconnected"), OSError("broken pipe")]
)
def test_an_unreachable_state_service_answers_history_unavailable(mocker, error):
    from tests.test_web_light_messages import deps, send, until

    asked = mocker.patch.object(FakeSnapshotSource, "host_history", side_effect=error)
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with TestClient(create_app(deps(factory))) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        until(ws, "hello")
        wait_until(lambda: factory.made and factory.made[0].started)
        send(ws, "host_history", request_id="h1", metric="load1")
        reply = until(ws, "host_history_error")
    assert reply["request_id"] == "h1"
    assert reply["message"] == "History unavailable"
    asked.assert_called_once()


def test_the_reply_ends_at_the_state_service_clock_not_the_web_servers(mocker):
    """`now` is the clock that chose the window, forwarded as the state service sent it."""
    from jailbee.state_service.protocol import HostHistoryReply, HostSample
    from tests.test_web_light_messages import deps, send, until

    host_now = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)  # far from the web server's clock
    sample = HostSample(host_now - timedelta(minutes=1), 1.5)
    mocker.patch.object(
        FakeSnapshotSource,
        "host_history",
        return_value=HostHistoryReply("fake", "load1", host_now, [sample], [sample]),
    )
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    with TestClient(create_app(deps(factory))) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        until(ws, "hello")
        wait_until(lambda: factory.made and factory.made[0].started)
        send(ws, "host_history", request_id="h1", metric="load1")
        reply = until(ws, "host_history")
    assert datetime.fromisoformat(reply["now"].replace("Z", "+00:00")) == host_now
