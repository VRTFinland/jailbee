"""Container details through the browser WebSocket and real state-service transport."""

from __future__ import annotations

import json
import threading
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jailbee.db import get_engine
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.state_service.client import StateClient
from jailbee.state_service.protocol import Snapshot
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.test_state_server import Running, reap_servers, track_server  # noqa: F401
from tests.web_fakes import START, container, repo_group, snapshot_of, wait_until


def test_mount_action_pushes_settled_state_without_a_periodic_web_refresh(
    runtime_dir, tmp_path, mocker
):
    from queue import Empty, Queue

    from jailbee.outbox.sent import SentCounts
    from jailbee.state_service import paths
    from jailbee.state_service.gatherer import Cadence, Gatherer
    from jailbee.state_service.protocol import RunAction
    from tests.load_env import scaled
    from tests.web_fakes import FakeClock

    clock = FakeClock()
    attached = threading.Event()
    command_exited = threading.Event()
    frames = Queue()

    def gather(*args, **kwargs):
        active = attached.is_set()
        group = repo_group(
            "alpha",
            container(
                "alpha-one",
                configured_mounts=("data",),
                optional_mounts=("data",) if active else (),
            ),
        )
        group.repo_root = str(tmp_path)
        group.optional_mounts = ("data",)
        return [group]

    class Child:
        stdout = None

        def wait(self):
            command_exited.set()
            return 0

    def spawn(argv, **kwargs):
        assert argv[-4:] == ["mount", "--", "data", "alpha-one"]
        kwargs["prompt_sock"].close()
        return Child()

    paths.ensure_runtime_dir()
    gatherer = Gatherer(
        mocker.Mock(),
        Cadence(60, 60, git=False, activity=False),
        gather=gather,
        clock=clock.monotonic,
        wall_clock=clock,
        sleep=lambda _: None,
        update=lambda: None,
        system=mocker.Mock(read=lambda *a, **k: None),
        sent_counts=SentCounts,
        quota_read=lambda _: [],
        spool=mocker.Mock(read=lambda _: []),
    )
    Running(gatherer, paths.socket_path(), action_spawn=spawn, clock=clock.monotonic)
    terminal = StateClient(None, dashboard_id="terminal", version="v1", spawn=lambda: None)
    app = create_app(
        WebDeps(
            snapshot_source=lambda update: StateClient(
                None,
                transport="web",
                on_update=update,
                version="v1",
                spawn=lambda: None,
            ),
            engine=get_engine(),
            pin=PinHolder(),
            auth_enabled=False,
            allow_unauthenticated_remote=True,
            clock=clock,
            front_page_refresh_seconds=None,
        )
    )

    async def record_wire(scope, receive, send):
        async def record(message):
            await send(message)
            if message["type"] == "websocket.send" and "text" in message:
                payload = json.loads(message["text"])
                if payload["type"] == "front_page":
                    frames.put(payload)

        await app(scope, receive, record)

    def mount_page(seq):
        try:
            while (view := frames.get(timeout=scaled(3))["view"])["seq"] < seq:
                pass
        except Empty:
            pytest.fail(f"No front_page WebSocket frame for gather {seq}")
        return view["repos"][0]["containers"][0]["card"]["exceptions"]["mounts"][0]

    terminal.start()
    try:
        with TestClient(record_wire) as client, client.websocket_connect("/api/ws") as ws:
            ws.send_json({"type": "auth", "v": PROTOCOL_VERSION, "token": ""})
            assert ws.receive_json()["type"] == "hello"
            assert mount_page(1)["attached"] is False
            terminal.run_action(
                RunAction(
                    17,
                    ["mount", "--", "data", "alpha-one"],
                    str(tmp_path),
                    "alpha-one",
                    "terminal",
                    "none",
                    str(tmp_path),
                    "alpha",
                )
            )
            assert command_exited.wait(scaled(3)), "mount action did not run"
            assert mount_page(2)["attached"] is False
            # The mount becomes observable after the first gather, within the
            # fast settle window but far before the normal 60-second cadence.
            attached.set()
            clock.advance(timedelta(seconds=2))
            assert mount_page(3)["attached"] is True
    finally:
        terminal.close()


class Ticks:
    def __init__(self):
        self.pending: Snapshot | None = None

    def take_notifications(self):  # no notification spool
        return []

    def tick(self, **kwargs):
        result, self.pending = self.pending, None
        return result


def test_details_history_retains_ten_minutes_at_half_second_gather_cadence(tmp_path, monkeypatch):
    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.state_service import paths

    path = tmp_path / "state.sock"
    monkeypatch.setattr(paths, "socket_path", lambda: path)
    monkeypatch.setattr("jailbee.state_service.client.socket_path", lambda: path)
    # Accelerate wall time only; snapshots retain the supported 0.5-second cadence.
    monkeypatch.setattr("jailbee.state_service.server.TICK_SECONDS", 0.001)
    ticks = Ticks()
    running = Running(ticks, path, engine=get_engine())
    from jailbee.state_service.history import ResourceHistory

    worker_threads = set()
    original = ResourceHistory.card_samples

    def observed(self, name, uuid):
        worker_threads.add(threading.get_ident())
        return original(self, name, uuid)

    monkeypatch.setattr(ResourceHistory, "card_samples", observed)
    deps = WebDeps(
        snapshot_source=lambda on_update: StateClient(
            None, on_update=on_update, version="v1", spawn=lambda: None
        ),
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
    )
    with TestClient(create_app(deps)) as client:
        with client.websocket_connect("/api/ws") as ws:
            ws.send_json({"type": "auth", "v": PROTOCOL_VERSION, "token": ""})
            assert ws.receive_json()["type"] == "hello"

            def gather(seq, second):
                ticks.pending = replace(
                    snapshot_of(
                        repo_group(
                            "alpha",
                            container(
                                "alpha-one",
                                uuid="one",
                                cpu_percent=9000 if seq == 2 else seq,
                                agent_status=(
                                    AgentSummary(
                                        "claude",
                                        "busy",
                                        None,
                                        None,
                                        1,
                                        sessions=(
                                            SessionMark(
                                                "error"
                                                if seq in (3, 31)
                                                else "waiting"
                                                if seq in (7, 32, 100)
                                                else "idle"
                                                if seq == 8
                                                else "busy",
                                                fresh_tokens=seq * 10,
                                            ),
                                        ),
                                    ),
                                ),
                            ),
                        ),
                        seq=seq,
                    ),
                    gathered_at=START + timedelta(seconds=second),
                )
                while (page := ws.receive_json())["type"] != "front_page":
                    pass
                return page["view"]["repos"][0]["containers"][0]["card"]["history"]

            def history():
                ws.send_json(
                    {
                        "type": "container_details",
                        "v": PROTOCOL_VERSION,
                        "request_id": "window",
                        "name": "alpha-one",
                    }
                )
                reply = ws.receive_json()
                assert reply["type"] == "container_details"
                return reply["details"]["history"]

            for index in range(64):
                card_history = gather(index + 1, index / 2)
            assert len(card_history) == 32
            assert card_history[0]["at"] == "2026-11-21T12:00:00.500000Z"
            assert card_history[-1]["at"] == "2026-11-21T12:00:31.500000Z"
            assert card_history[-1]["cpu_percent"] == 64
            assert card_history[-1]["fresh_tokens"] == 640
            assert card_history[15]["agent_state"] == "error"
            assert any(sample["agent_state"] == "error" for sample in card_history)
            assert any(sample["agent_state"] == "waiting" for sample in card_history)
            assert any(sample["cpu_percent"] == 9000 for sample in card_history)
            for index in range(64, 1201):
                card_history = gather(index + 1, index / 2)
            assert len(card_history) == 32
            assert worker_threads and running.thread.ident not in worker_threads
            assert card_history[-1]["cpu_percent"] == 1201
            assert any(sample["cpu_percent"] == 9000 for sample in card_history)
            assert any(sample["agent_state"] == "waiting" for sample in card_history)
            assert card_history[-1]["agent_state"] == "busy"
            samples = history()
            assert len(samples) == 1201
            assert samples[0]["cpu_percent"] == 1
            assert samples[-1]["cpu_percent"] == 1201
            # Extra refreshes inside the window still obey the hard memory bound.
            gather(1202, 600.001)
            gather(1203, 600.002)
            samples = history()
            assert len(samples) == 1201
            assert samples[0]["cpu_percent"] == 3
            assert samples[-1]["cpu_percent"] == 1203
            # Wall-clock expiration applies even without enough samples to fill the ring.
            gather(1204, 1201)
            assert [sample["cpu_percent"] for sample in history()] == [1204]
            # A discontinuity inside a downsample bucket is carried as a null,
            # rather than drawing a line across a period with no observations.
            for index in range(70):
                second = 1202 + index + (70 if index >= 35 else 0)
                card_history = gather(1205 + index, second)
            assert len(card_history) == 32
            assert any(sample["cpu_percent"] is None for sample in card_history)
            assert any(sample["agent_state"] is None for sample in card_history)
            assert all(sample["cpu_percent"] is not None for sample in history())


def test_details_history_is_query_only_windowed_and_scoped(tmp_path, monkeypatch):
    from jailbee.state_service import paths

    path = tmp_path / "state.sock"
    monkeypatch.setattr(paths, "socket_path", lambda: path)
    monkeypatch.setattr("jailbee.state_service.client.socket_path", lambda: path)
    from jailbee.agent_status import AgentSummary, SessionMark

    ticks = Ticks()
    running = Running(ticks, path, engine=get_engine())
    sources = []

    def source(on_update):
        result = StateClient(None, on_update=on_update, version="v1", spawn=lambda: None)
        sources.append(result)
        return result

    deps = WebDeps(
        snapshot_source=source,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        repo_scope=RemoteRepoScope(frozenset({"secret"})),
    )
    with TestClient(create_app(deps)) as client:
        with client.websocket_connect("/api/ws") as ws:
            ws.send_json({"type": "auth", "v": PROTOCOL_VERSION, "token": ""})
            assert ws.receive_json()["type"] == "hello"
            for seq, second in enumerate((0, 300, 601), 1):
                current = replace(
                    snapshot_of(
                        repo_group(
                            "alpha",
                            container(
                                "alpha-one",
                                uuid="one",
                                cpu_percent=seq * 100,
                                memory_usage=seq * 1024,
                                base_image="test image",
                                start_identity=START.isoformat(),
                                agent_status=(
                                    AgentSummary(
                                        "claude",
                                        "waiting",
                                        START,
                                        None,
                                        2,
                                        sessions=(
                                            SessionMark(
                                                "waiting",
                                                START,
                                                "one",
                                                "Review schema",
                                                context_tokens=140000,
                                                context_window=200000,
                                                fresh_tokens=100,
                                                cache_read_tokens=500,
                                            ),
                                            *(
                                                [
                                                    SessionMark(
                                                        "error:quota",
                                                        START,
                                                        "two",
                                                        "Run tests",
                                                        context_tokens=300000,
                                                        context_window=1000000,
                                                        fresh_tokens=200,
                                                        cache_read_tokens=700,
                                                    )
                                                ]
                                                if seq == 1
                                                else []
                                            ),
                                            *(
                                                SessionMark(
                                                    "busy",
                                                    context_tokens=tokens,
                                                    context_window=window,
                                                    fresh_tokens=None if seq == 1 else 0,
                                                    cache_read_tokens=None if seq == 1 else 0,
                                                )
                                                for tokens, window in [
                                                    (149999, None),
                                                    (150000, None),
                                                    (299999, None),
                                                    (300000, None),
                                                    (139999, 200000),
                                                    (140000, 200000),
                                                    (179999, 200000),
                                                    (180000, 200000),
                                                ]
                                            ),
                                        ),
                                    ),
                                ),
                            ),
                        ),
                        repo_group("secret", container("secret-one", repo="secret")),
                        seq=seq,
                    ),
                    gathered_at=START + timedelta(seconds=second),
                )
                ticks.pending = current
                while (message := ws.receive_json())["type"] != "front_page":
                    pass
                card = message["view"]["repos"][0]["containers"][0]["card"]
                assert [s["cpu_percent"] for s in card["history"]] == (
                    [100] if seq == 1 else [100, 200] if seq == 2 else [200, 300]
                )
                assert card["history"][-1]["agent_state"] == "waiting"
                assert card["history"][-1]["fresh_tokens"] == (None if seq == 1 else 100)
                assert card["fresh_tokens"] == (None if seq == 1 else 100)
                assert card["cache_read_tokens"] == (None if seq == 1 else 500)
                assert card["context"]["context_tokens"] == 300000
                assert card["context"]["context_urgency"] == "optimize"
                assert card["sessions"][0]["context"]["context_urgency"] == "warning"
                listed = card["sessions"][2 if seq == 1 else 1 :]
                assert [s["context"]["context_urgency"] for s in listed] == [
                    "normal",
                    "warning",
                    "warning",
                    "optimize",
                    "normal",
                    "warning",
                    "warning",
                    "pressure",
                ]
                assert "secret-one" not in json.dumps(message)
            ws.send_json(
                {
                    "type": "container_details",
                    "v": PROTOCOL_VERSION,
                    "request_id": "details-1",
                    "name": "alpha-one",
                }
            )
            reply = ws.receive_json()
            assert reply["type"] == "container_details"
            assert reply["request_id"] == "details-1"
            assert reply["details"]["card"]["cpu"]["percent"] == 300
            assert reply["details"]["card"]["sessions"][0]["latest_task"] == "Review schema"
            assert reply["details"]["card"]["fresh_tokens"] == 100
            assert reply["details"]["base_image"] == "test image"
            assert reply["details"]["uptime_seconds"] is not None
            assert [s["cpu_percent"] for s in reply["details"]["history"]] == [200, 300]
            assert [s["memory_bytes"] for s in reply["details"]["history"]] == [2048, 3072]
            assert [s["agent_state"] for s in reply["details"]["history"]] == ["waiting", "waiting"]
            assert [s["fresh_tokens"] for s in reply["details"]["history"]] == [100, 100]
            for name in ("missing", "secret-one"):
                ws.send_json(
                    {
                        "type": "container_details",
                        "v": PROTOCOL_VERSION,
                        "request_id": name,
                        "name": name,
                    }
                )
                error = ws.receive_json()
                assert error["type"] == "container_details_error"
                assert error["message"] == "Container not found"
            assert sources[0].latest() is not None
            wait_until(lambda: sources[0].latest().seq == 3)
            # Same name, new instance: no samples from the old UUID survive.
            ticks.pending = replace(
                snapshot_of(
                    repo_group(
                        "alpha",
                        container(
                            "alpha-one",
                            uuid="new",
                            cpu_percent=None,
                            agent_status=(
                                AgentSummary(
                                    "other",
                                    "idle",
                                    None,
                                    None,
                                    1,
                                    sessions=(
                                        SessionMark(
                                            "idle", fresh_tokens=999, cache_read_tokens=999
                                        ),
                                    ),
                                ),
                            ),
                        ),
                    ),
                    seq=4,
                ),
                gathered_at=START + timedelta(seconds=602),
            )
            while (page := ws.receive_json())["type"] != "front_page":
                pass
            assert page["view"]["repos"][0]["containers"][0]["card"]["fresh_tokens"] is None
            assert [
                s["cpu_percent"]
                for s in page["view"]["repos"][0]["containers"][0]["card"]["history"]
            ] == [None]
            ws.send_json(
                {
                    "type": "container_details",
                    "v": PROTOCOL_VERSION,
                    "request_id": "new",
                    "name": "alpha-one",
                }
            )
            fresh = ws.receive_json()["details"]["history"]
            assert len(fresh) == 1 and fresh[0]["cpu_percent"] is None
            assert fresh[0]["agent_state"] == "idle"
            # Removal also discards a window, even if the same UUID reappears.
            ticks.pending = replace(
                snapshot_of(repo_group("alpha"), seq=5), gathered_at=START + timedelta(seconds=603)
            )
            while ws.receive_json()["type"] != "front_page":
                pass
            ticks.pending = replace(
                snapshot_of(
                    repo_group("alpha", container("alpha-one", uuid="new", cpu_percent=17)), seq=6
                ),
                gathered_at=START + timedelta(seconds=604),
            )
            while ws.receive_json()["type"] != "front_page":
                pass
            ws.send_json(
                {
                    "type": "container_details",
                    "v": PROTOCOL_VERSION,
                    "request_id": "returned",
                    "name": "alpha-one",
                }
            )
            assert [s["cpu_percent"] for s in ws.receive_json()["details"]["history"]] == [17]
            # Restart over the same database: only the newly gathered sample exists.
            running.server._stopping = True
            running.thread.join(timeout=5)
            assert not running.thread.is_alive()
            next_path = tmp_path / "next.sock"
            monkeypatch.setattr("jailbee.state_service.client.socket_path", lambda: next_path)
            restarted = Ticks()
            restarted.pending = replace(
                snapshot_of(
                    repo_group("alpha", container("alpha-one", uuid="new", cpu_percent=42)), seq=5
                ),
                gathered_at=START + timedelta(seconds=603),
            )
            Running(restarted, next_path, engine=get_engine())

            def current(page: dict[str, Any]) -> bool:
                """The restarted service's page, not the old one marked stale meanwhile."""
                if page["type"] != "front_page" or page["view"]["stale"]:
                    return False
                (row,) = page["view"]["repos"][0]["containers"]
                return bool(row["card"]["cpu"]["percent"] == 42)

            while not current(ws.receive_json()):
                pass
            ws.send_json(
                {
                    "type": "container_details",
                    "v": PROTOCOL_VERSION,
                    "request_id": "restart",
                    "name": "alpha-one",
                }
            )
            while (response := ws.receive_json())["type"] != "container_details":
                assert response["type"] != "container_details_error", response["message"]
            assert [s["cpu_percent"] for s in response["details"]["history"]] == [42]


def test_agent_state_history_across_real_transport(tmp_path, monkeypatch):
    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.state_service import paths

    path = tmp_path / "timeline.sock"
    monkeypatch.setattr(paths, "socket_path", lambda: path)
    monkeypatch.setattr("jailbee.state_service.client.socket_path", lambda: path)
    ticks = Ticks()
    Running(ticks, path, engine=get_engine())
    deps = WebDeps(
        snapshot_source=lambda on_update: StateClient(
            None, on_update=on_update, version="v1", spawn=lambda: None
        ),
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
    )
    states = [("idle", "busy"), ("error:quota", "waiting"), ("error:quota",), (), ("shell",)]
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        ws.send_json({"type": "auth", "v": PROTOCOL_VERSION, "token": ""})
        assert ws.receive_json()["type"] == "hello"
        for seq, live in enumerate(states, 1):
            summaries = (
                (
                    AgentSummary(
                        "agent",
                        live[0],
                        None,
                        None,
                        len(live),
                        sessions=tuple(SessionMark(state) for state in live),
                    ),
                )
                if live
                else ()
            )
            ticks.pending = replace(
                snapshot_of(
                    repo_group("alpha", container("alpha-one", uuid="one", agent_status=summaries)),
                    seq=seq,
                ),
                gathered_at=START + timedelta(seconds=seq * 10),
            )
            while (message := ws.receive_json())["type"] != "front_page":
                pass
        card = message["view"]["repos"][0]["containers"][0]["card"]
        expected = ["busy", "waiting", "error", None, "shell"]
        assert [sample["agent_state"] for sample in card["history"]] == expected
        ws.send_json(
            {
                "type": "container_details",
                "v": PROTOCOL_VERSION,
                "request_id": "timeline",
                "name": "alpha-one",
            }
        )
        assert [
            sample["agent_state"] for sample in ws.receive_json()["details"]["history"]
        ] == expected


def test_joining_historical_session_does_not_spike_token_delta(tmp_path, monkeypatch):
    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.state_service import paths

    path = tmp_path / "state.sock"
    monkeypatch.setattr(paths, "socket_path", lambda: path)
    monkeypatch.setattr("jailbee.state_service.client.socket_path", lambda: path)
    ticks = Ticks()
    running = Running(ticks, path, engine=get_engine())
    deps = WebDeps(
        snapshot_source=lambda on_update: StateClient(
            None, on_update=on_update, version="v1", spawn=lambda: None
        ),
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
    )
    with TestClient(create_app(deps)) as client:
        with client.websocket_connect("/api/ws") as ws:
            ws.send_json({"type": "auth", "v": PROTOCOL_VERSION, "token": ""})
            assert ws.receive_json()["type"] == "hello"
            for seq, marks in enumerate(
                (
                    (SessionMark("busy", session_id="a", fresh_tokens=100),),
                    (
                        SessionMark("busy", session_id="a", fresh_tokens=120),
                        SessionMark("busy", session_id="b", fresh_tokens=5_000_000),
                    ),
                    (
                        SessionMark("busy", session_id="a", fresh_tokens=130),
                        SessionMark("busy", session_id="b", fresh_tokens=5_000_030),
                    ),
                    (SessionMark("busy", session_id="a", fresh_tokens=None),),
                    (SessionMark("busy", session_id="a", fresh_tokens=150),),
                    (SessionMark("busy", session_id="a", fresh_tokens=160),),
                    (
                        SessionMark("busy", session_id="a", fresh_tokens=180),
                        SessionMark("busy", session_id="c", fresh_tokens=None),
                    ),
                    (SessionMark("busy", session_id="a", fresh_tokens=190),),
                ),
                1,
            ):
                ticks.pending = replace(
                    snapshot_of(
                        repo_group(
                            "alpha",
                            container(
                                "alpha-one",
                                uuid="one",
                                agent_status=(
                                    AgentSummary(
                                        "claude", "busy", None, None, len(marks), sessions=marks
                                    ),
                                ),
                            ),
                        ),
                        seq=seq,
                    ),
                    gathered_at=START + timedelta(seconds=seq * 10),
                )
                while ws.receive_json()["type"] != "front_page":
                    pass
            ws.send_json(
                {
                    "type": "container_details",
                    "v": PROTOCOL_VERSION,
                    "request_id": "rate",
                    "name": "alpha-one",
                }
            )
            history = ws.receive_json()["details"]["history"]
            assert [sample["fresh_token_delta"] for sample in history] == [
                None,
                20,
                40,
                None,
                None,
                10,
                20,
                10,
            ]
            assert history[-2]["fresh_tokens"] is None
            assert history[-1]["fresh_tokens"] == 190
    assert running
