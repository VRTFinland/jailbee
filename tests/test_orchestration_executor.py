from __future__ import annotations

import os
import queue
import select
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from typing import TYPE_CHECKING, Any

import pytest

from jailbee.orchestration import broker_state, executor, outbox, socket_ops, wire
from jailbee.orchestration.actions import Outcome
from jailbee.orchestration.listener import DisconnectEvent, Listener, RequestEvent
from jailbee.orchestration.store import BrokerStore
from tests.load_env import scaled
from tests.test_orchestration_broker import Rig, _child, _orch

if TYPE_CHECKING:
    from pathlib import Path


class FakeListener:
    def __init__(self) -> None:
        self.responses: list[tuple[int, wire.Response]] = []
        self.dropped: set[int] = set()
        self.released: list[int] = []

    def respond(self, conn_id: int, response: wire.Response) -> None:
        self.responses.append((conn_id, response))

    def stream(self, conn_id: int, response: wire.Response) -> None:
        self.responses.append((conn_id, response))

    def is_connected(self, conn_id: int) -> bool:
        return conn_id not in self.dropped

    def keepalive(self, conn_id: int) -> None:
        self.respond(conn_id, wire.ok({"kind": "keepalive"}))

    def release(self, conn_id: int) -> None:
        self.released.append(conn_id)

    def close_container(self, uuid: str) -> None:
        pass


class Env:
    def __init__(self, rig: Rig) -> None:
        self.rig = rig
        rig.incus.list_containers.return_value = [_orch(), _child()]
        rig.dispatch.return_value = Outcome("done", "delivered")
        self.memory = broker_state.BrokerMemory()
        rig.tick(self.memory)
        self.store = BrokerStore(rig.root / "broker.db")
        self.memory.store = self.store
        self.listener = FakeListener()
        self.memory.listener = self.listener  # type: ignore[assignment]
        self.orch = self._key("proj-orch")
        self.kid = self._key("proj-kid")
        for full, uuid in (("proj-orch", self.orch), ("proj-kid", self.kid)):
            self.store.set_recipient(full, uuid, now=1.0)
        self.store.set_recipient("proj-unknown", "unknown-uuid", now=1.0)

    def _key(self, full: str) -> str:
        return next(k for k, c in self.memory.contexts.items() if c.sender.full == full)

    def ask(self, uuid: str, op: str, conn: int = 1, **args: Any) -> None:
        req = wire.Request(op, args)
        executor.handle_event(self.memory, RequestEvent(uuid, conn, req))

    def put(self, mid: str, at: float = 100.0) -> None:
        item: dict[str, object] = {"type": "message", "id": mid, "kind": "note"}
        self.store.insert_item(self.orch, "proj-orch", item, now=at)

    def last(self) -> wire.Response:
        return self.listener.responses[-1][1]


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    return Env(Rig(tmp_path, monkeypatch))


def _manifest() -> dict[str, object]:
    return {"version": 1, "id": "m1", "type": "message", "kind": "note", "body": "hi"}


def test_list_is_answered(env: Env) -> None:
    env.put("a")
    env.ask(env.orch, "list", conn=7, after=0)
    conn, resp = env.listener.responses[-1]
    assert conn == 7 and resp.ok
    assert [i["id"] for i in resp.result["items"]] == ["a"]


def test_send_without_context(env: Env) -> None:
    env.ask("unknown-uuid", "send", manifest=_manifest())
    assert env.last().error_code == wire.NOT_ORCHESTRATED


def test_send_with_context_answers_status(env: Env) -> None:
    env.ask(env.kid, "send", manifest=_manifest(), body=None, wait=True)
    resp = env.last()
    assert resp.ok and resp.result["type"] == "status" and resp.result["ref"] == "m1"
    env.rig.dispatch.assert_called_once()


def test_followers_receive_unread_and_new_messages_without_ack_or_exclusion(env: Env) -> None:
    env.put("first")
    env.ask(env.orch, "follow", conn=1)
    env.ask(env.orch, "follow", conn=2)
    env.ask(env.orch, "next", conn=3)
    executor.evaluate_waiters(env.memory)
    for conn in (1, 2):
        assert (
            conn,
            wire.ok(
                {
                    "kind": "message",
                    "item": {"type": "message", "id": "first", "kind": "note"},
                    "created_at": "1970-01-01T00:01:40Z",
                }
            ),
        ) in env.listener.responses
    env.put("second")
    executor.evaluate_waiters(env.memory)
    for conn in (1, 2):
        assert (
            conn,
            wire.ok(
                {
                    "kind": "message",
                    "item": {"type": "message", "id": "second", "kind": "note"},
                    "created_at": "1970-01-01T00:01:40Z",
                }
            ),
        ) in env.listener.responses
    assert [item.id for item in env.store.unacked(env.orch)] == ["first", "second"]


def test_orchestrator_follow_skips_success_acks_but_keeps_messages_and_failures(env: Env) -> None:
    items = [
        {"id": "delivered", "type": "status", "state": "done", "detail": "delivered to kid"},
        {"id": "queued", "type": "status", "state": "queued", "detail": "queued at position 1"},
        {"id": "started", "type": "status", "state": "started", "detail": "creation started"},
        {
            "id": "ready",
            "type": "status",
            "state": "done",
            "detail": "child is ready; agent is alive",
        },
        *(
            {"id": kind, "type": "message", "kind": kind, "from": "kid"}
            for kind in ("note", "question", "blocked", "done", "idle")
        ),
        {"id": "failed", "type": "status", "state": "failed"},
        {"id": "refused", "type": "status", "state": "refused"},
    ]
    for item in items:
        env.store.insert_item(env.orch, "proj-orch", item, now=100)
    env.ask(env.orch, "follow")
    executor.evaluate_waiters(env.memory)
    announced = [
        response.result["item"]["id"]
        for _, response in env.listener.responses
        if response.result.get("kind") == "message"
    ]
    assert announced == ["note", "question", "blocked", "done", "idle", "failed", "refused"]
    assert [row.id for row in env.store.unacked(env.orch)] == [item["id"] for item in items]
    env.ask(env.orch, "ack", ok_statuses=True)
    assert env.last().result == {"acked": 4}


@pytest.mark.parametrize(
    "tokens, expected",
    [
        (["status:done"], ["ack"]),
        (["done"], ["ack", "report"]),
        (None, ["ack", "report", "note"]),
        ([], []),
    ],
)
def test_follow_honors_repo_wake_filter(env: Env, tokens, expected) -> None:
    from dataclasses import replace

    from jailbee.config.models_orchestration import OrchestrationView, RepoOrchestration

    ctx = env.memory.contexts[env.orch]
    cfg = ctx.cfg.model_copy()
    cfg._orchestration_view = OrchestrationView(
        repo=RepoOrchestration.model_validate({"follow": {"wake_on": tokens}})
    )
    env.memory.contexts[env.orch] = replace(ctx, cfg=cfg)
    env.ask(env.orch, "follow")
    # New arrivals use the same filter as the initial unread backlog.
    for item in [
        {"id": "ack", "type": "status", "state": "done"},
        {"id": "report", "type": "message", "kind": "done", "from": "kid"},
        {"id": "note", "type": "message", "kind": "note", "from": "kid"},
    ]:
        env.store.insert_item(env.orch, "proj-orch", item, now=100)
    executor.evaluate_waiters(env.memory)
    executor.evaluate_waiters(env.memory)
    assert [
        response.result["item"]["id"]
        for _, response in env.listener.responses
        if response.result.get("kind") == "message"
    ] == expected
    assert len(env.store.unacked(env.orch)) == 3


@pytest.mark.parametrize(
    "policy, elapsed, expected",
    [
        ({}, 7200, ["quiet-child"]),
        ({"quiet_after": "1m", "digest": "off"}, 60, ["quiet-child"]),
        ({"quiet_after": "off", "digest": "2m"}, 120, ["digest"]),
        ({"quiet_after": "off", "digest": "off"}, 10000, []),
    ],
)
def test_follow_uses_configured_intervals_and_off(env: Env, monkeypatch, policy, elapsed, expected):
    from dataclasses import replace

    from jailbee.config.models_orchestration import OrchestrationView, RepoOrchestration

    ctx = env.memory.contexts[env.orch]
    cfg = ctx.cfg.model_copy()
    cfg._orchestration_view = OrchestrationView(
        repo=RepoOrchestration.model_validate({"follow": policy})
    )
    env.memory.contexts[env.orch] = replace(ctx, cfg=cfg)
    view = env.memory.children["proj-orch"]
    view.children[0]["started_at"] = 1000.0
    view.children[0]["status"] = {"activity_at": 1000.0}
    ticks = [1000.0]
    monkeypatch.setattr(executor.time, "time", lambda: ticks[0])
    env.ask(env.orch, "follow")
    for delta in (0, elapsed - 1, elapsed):
        ticks[0] = 1000.0 + delta
        env.memory.children["proj-orch"] = broker_state.ChildrenView(ticks[0], view.children)
        executor.evaluate_waiters(env.memory)
        events = [
            response.result["kind"]
            for _, response in env.listener.responses
            if response.result.get("kind") != "keepalive"
        ]
        assert events == (expected if delta == elapsed else [])


def test_child_follow_still_announces_success_statuses(env: Env) -> None:
    env.store.insert_item(
        env.kid, "proj-kid", {"id": "ack", "type": "status", "state": "done"}, now=100
    )
    env.ask(env.kid, "follow")
    executor.evaluate_waiters(env.memory)
    assert env.last().result["item"]["id"] == "ack"


def test_next_with_unread_item_answers_at_once(env: Env) -> None:
    env.put("a")
    env.ask(env.orch, "next")
    assert env.listener.responses == []  # parked until evaluated
    executor.evaluate_waiters(env.memory)
    assert env.last().result == {"kind": "message", "id": "a"}


def test_next_sends_initial_and_periodic_keepalives_without_answering_waiter(env: Env) -> None:
    ticks = [0.0]
    executor.handle_event(
        env.memory,
        RequestEvent(env.orch, 3, wire.Request("next", {"keepalive": True})),
        clock=lambda: ticks[0],
    )
    assert env.listener.responses == [(3, wire.ok({"kind": "keepalive"}))]
    assert len(env.memory.waiters) == 1
    ticks[0] = wire.KEEPALIVE_INTERVAL - 0.1
    executor.evaluate_waiters(env.memory, clock=lambda: ticks[0])
    assert len(env.listener.responses) == 1
    ticks[0] = wire.KEEPALIVE_INTERVAL
    executor.evaluate_waiters(env.memory, clock=lambda: ticks[0])
    assert env.listener.responses[-1] == (3, wire.ok({"kind": "keepalive"}))
    assert len(env.memory.waiters) == 1
    env.put("real-message")
    ticks[0] += 1
    executor.evaluate_waiters(env.memory, clock=lambda: ticks[0])
    ticks[0] += 2
    executor.evaluate_waiters(env.memory, clock=lambda: ticks[0])
    assert env.listener.responses[-1] == (3, wire.ok({"kind": "message", "id": "real-message"}))
    assert len(env.memory.waiters) == 0
    env.ask(env.orch, "list", conn=8, after=0)
    assert [item["id"] for item in env.last().result["items"]] == ["real-message"]


def test_old_next_client_has_no_keepalive(env: Env) -> None:
    env.ask(env.orch, "next", conn=4)
    assert env.listener.responses == []
    assert len(env.memory.waiters) == 1


def test_next_parks_then_wakes_on_insert(env: Env) -> None:
    env.ask(env.orch, "next", conn=3)
    executor.evaluate_waiters(env.memory)
    assert env.listener.responses == []
    assert len(env.memory.waiters) == 1
    env.put("late")
    t = [0.0]
    executor.evaluate_waiters(env.memory, clock=lambda: t[0])  # starts the settle
    t[0] = 5.0
    executor.evaluate_waiters(env.memory, clock=lambda: t[0])
    conn, resp = env.listener.responses[-1]
    assert conn == 3 and resp.result == {"kind": "message", "id": "late"}
    assert len(env.memory.waiters) == 0


def test_second_next_is_busy(env: Env) -> None:
    env.ask(env.orch, "next", conn=1)
    env.ask(env.orch, "next", conn=2)
    conn, resp = env.listener.responses[-1]
    assert conn == 2 and resp.error_code == wire.BUSY


def test_busy_names_container_waiter(env: Env) -> None:
    env.ask(
        env.orch,
        "next",
        conn=1,
        waiter={
            "pid": 123,
            "started_at": "2026-11-07T12:00:00+00:00",
            "command": "jailbee inbox wait",
        },
    )
    env.ask(env.orch, "next", conn=2)
    response = env.last()
    assert response.error_code == wire.BUSY
    assert "PID 123" in response.error_detail
    assert "2026-11-07T12:00:00+00:00" in response.error_detail
    assert "jailbee inbox wait" in response.error_detail
    assert "--replace" in response.error_detail


def test_replace_answers_old_waiter_and_preserves_new_slot(env: Env) -> None:
    env.ask(env.orch, "next", conn=1)
    env.ask(env.kid, "next", conn=3)
    env.ask(env.orch, "next", conn=2, replace=True)
    assert env.listener.responses == [(1, wire.ok({"kind": "replaced"}))]
    executor.handle_event(env.memory, DisconnectEvent(env.orch, 1))
    assert len(env.memory.waiters) == 2
    env.put("a")
    executor.evaluate_waiters(env.memory)
    assert env.listener.responses[-1] == (2, wire.ok({"kind": "message", "id": "a"}))
    assert len(env.memory.waiters) == 1  # the other container is untouched
    assert env.store.get(env.orch, "a").acked_at is None


def test_malformed_replace_does_not_displace_waiter(env: Env) -> None:
    env.ask(env.orch, "next", conn=1)
    env.ask(env.orch, "next", conn=2, replace="yes")
    assert env.listener.responses == [(2, wire.fail(wire.BAD_REQUEST, "replace must be a boolean"))]
    env.put("a")
    executor.evaluate_waiters(env.memory)
    assert env.listener.responses[-1][0] == 1


@pytest.mark.parametrize("option", ["quiet_after", "digest"])
def test_invalid_child_wait_does_not_replace_existing(env: Env, option: str) -> None:
    env.ask(env.kid, "next", conn=1)
    env.ask(env.kid, "next", conn=2, replace=True, **{option: 60})
    assert env.listener.responses[-1][0] == 2
    assert env.last().error_code == wire.NOT_ORCHESTRATED
    assert len(env.memory.waiters) == 1
    executor.handle_event(env.memory, DisconnectEvent(env.kid, 1))
    assert len(env.memory.waiters) == 0


@pytest.mark.parametrize("option", ["quiet_after", "digest"])
@pytest.mark.parametrize("view_state", ["missing", "stale"])
def test_unusable_watchdog_does_not_replace_existing(
    env: Env, option: str, view_state: str
) -> None:
    env.ask(env.orch, "next", conn=1)
    if view_state == "missing":
        env.memory.children.pop("proj-orch", None)
    else:
        env.memory.children["proj-orch"] = broker_state.ChildrenView(0.0, ())
    env.ask(env.orch, "next", conn=2, replace=True, **{option: 60})
    assert env.listener.responses[-1][0] == 2
    assert env.last().error_code == wire.BAD_REQUEST
    assert "fresh broker children list" in env.last().error_detail
    assert len(env.memory.waiters) == 1
    env.put("a")
    executor.evaluate_waiters(env.memory)
    assert env.listener.responses[-1][0] == 1


def test_replace_with_no_existing_waiter(env: Env) -> None:
    env.ask(env.orch, "next", conn=2, replace=True)
    assert env.listener.responses == []
    assert len(env.memory.waiters) == 1


def test_real_socket_replace_replies_to_both_connections(env: Env, short_tmp_path: Path) -> None:
    env.memory.requests = queue.Queue()
    listener = Listener(env.memory.requests)
    env.memory.listener = listener
    listener.start()
    listener.open_container(env.orch, short_tmp_path / "wait-sock")
    clients = [socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) for _ in range(2)]
    try:
        for client, replace in zip(clients, (False, True), strict=True):
            client.settimeout(scaled(2))
            client.connect(str(short_tmp_path / "wait-sock" / "broker.sock"))
            client.sendall(wire.encode_request(wire.Request("next", {"replace": replace})))
            event = env.memory.requests.get(timeout=scaled(2))
            assert isinstance(event, RequestEvent)
            executor.handle_event(env.memory, event)
        with clients[0].makefile("rb") as reader:
            response = wire.decode_response(wire.read_line(reader))
        assert response.ok and response.result == {"kind": "replaced"}
        env.put("a")
        executor.evaluate_waiters(env.memory)
        with clients[1].makefile("rb") as reader:
            response = wire.decode_response(wire.read_line(reader))
        assert response.ok and response.result == {"kind": "message", "id": "a"}
        assert env.store.get(env.orch, "a").acked_at is None
    finally:
        for client in clients:
            client.close()
        listener.stop()


def test_follow_real_socket_coexists_with_replaced_waiter(env: Env, short_tmp_path: Path) -> None:
    env.memory.requests = queue.Queue()
    listener = Listener(env.memory.requests)
    env.memory.listener = listener
    listener.start()
    listener.open_container(env.orch, short_tmp_path / "follow-sock")
    clients = [socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) for _ in range(4)]
    readers = []
    try:
        for client, op, args in zip(
            clients,
            ("follow", "follow", "next", "next"),
            ({}, {}, {}, {"replace": True}),
            strict=True,
        ):
            client.settimeout(scaled(3))
            client.connect(str(short_tmp_path / "follow-sock" / "broker.sock"))
            client.sendall(wire.encode_request(wire.Request(op, args)))
            executor.handle_event(env.memory, env.memory.requests.get(timeout=scaled(3)))
            readers.append(client.makefile("rb"))
        for reader in readers[:2]:
            assert wire.decode_response(wire.read_line(reader)).result == {"kind": "keepalive"}
        assert wire.decode_response(wire.read_line(readers[2])).result == {"kind": "replaced"}
        env.put("a")
        env.put("b")
        executor.evaluate_waiters(env.memory)
        for reader in readers[:2]:
            assert [
                wire.decode_response(wire.read_line(reader)).result["item"]["id"] for _ in range(2)
            ] == ["a", "b"]
        assert wire.decode_response(wire.read_line(readers[3])).result == {
            "kind": "message",
            "id": "a",
        }
        assert [item.id for item in env.store.unacked(env.orch)] == ["a", "b"]
    finally:
        for reader in readers:
            reader.close()
        for client in clients:
            client.close()
        listener.stop()


def test_follow_cli_against_broker_flushes_and_leaves_unread(
    env: Env, short_tmp_path: Path
) -> None:
    env.memory.requests = queue.Queue()
    listener = Listener(env.memory.requests)
    env.memory.listener = listener
    listener.start()
    listener.open_container(env.orch, short_tmp_path / "cli-sock")
    env.store.insert_item(
        env.orch,
        "proj-orch",
        {"id": "m1", "type": "message", "from": "kid", "kind": "note", "body": "hello\nworld"},
        now=time.time() - 3 * 86400 - 60,
    )
    proc = subprocess.Popen(
        [sys.executable, "-m", "jailbee.inbox", "follow"],
        env={
            **os.environ,
            "JAILBEE_ORCHESTRATION_SOCKET": str(short_tmp_path / "cli-sock" / "broker.sock"),
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        executor.handle_event(env.memory, env.memory.requests.get(timeout=5))
        executor.evaluate_waiters(env.memory)
        assert proc.stdout is not None
        assert select.select([proc.stdout], [], [], 5)[0]
        assert (
            proc.stdout.readline().decode() == "JailBee inbox: m1 from kid (note): hello?world "
            "(3d old; child running) — read it with: jailbee inbox read m1\n"
        )
        assert [item.id for item in env.store.unacked(env.orch)] == ["m1"]
    finally:
        proc.terminate()
        proc.communicate(timeout=5)
        listener.stop()


def test_follower_keepalive_and_disconnect(env: Env) -> None:
    ticks = [0.0]
    executor.handle_event(
        env.memory, RequestEvent(env.orch, 7, wire.Request("follow", {})), clock=lambda: ticks[0]
    )
    assert env.listener.responses == [(7, wire.ok({"kind": "keepalive"}))]
    ticks[0] = wire.KEEPALIVE_INTERVAL
    executor.evaluate_waiters(env.memory, clock=lambda: ticks[0])
    assert env.listener.responses[-1] == (7, wire.ok({"kind": "keepalive"}))
    executor.handle_event(env.memory, DisconnectEvent(env.orch, 7))
    assert len(env.memory.waiters) == 0


def test_disconnect_drops_waiter(env: Env) -> None:
    env.ask(env.orch, "next", conn=1)
    executor.handle_event(env.memory, DisconnectEvent(env.orch, 1))
    assert len(env.memory.waiters) == 0


def test_disconnect_releases_the_parked_request_s_budget(env: Env) -> None:
    env.ask(env.orch, "next", conn=1)
    env.listener.dropped.add(1)
    executor.handle_event(env.memory, DisconnectEvent(env.orch, 1))
    assert env.listener.released == [1]


def test_a_dropped_connection_s_request_is_skipped_and_released(env: Env) -> None:
    """Open, send, close: the request must not run, and its budget must come back."""
    env.listener.dropped.add(5)
    env.ask(env.kid, "send", conn=5, manifest=_manifest(), body=None, wait=False)
    env.ask(env.orch, "next", conn=5)
    env.rig.dispatch.assert_not_called()
    assert len(env.memory.waiters) == 0
    assert env.listener.responses == []
    assert env.listener.released == [5, 5]


def test_next_timeout(env: Env) -> None:
    t = [100.0]
    executor.handle_event(
        env.memory,
        RequestEvent(env.orch, 4, wire.Request("next", {"timeout": 10})),
        clock=lambda: t[0],
    )
    executor.evaluate_waiters(env.memory, clock=lambda: t[0])
    assert env.listener.responses == []
    t[0] = 111.0
    executor.evaluate_waiters(env.memory, clock=lambda: t[0])
    conn, resp = env.listener.responses[-1]
    assert conn == 4 and resp.result == {"kind": "timeout"}


def test_unknown_op(env: Env) -> None:
    env.ask(env.orch, "frobnicate")
    assert env.last().error_code == wire.BAD_REQUEST


def test_handler_exception_answers_error_and_loop_survives(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*a: object, **k: object) -> None:
        raise RuntimeError("kaput")

    monkeypatch.setattr(socket_ops, "handle_list", boom)
    env.memory.requests.put(RequestEvent(env.orch, 1, wire.Request("list")))
    env.memory.requests.put(RequestEvent(env.orch, 2, wire.Request("grant")))
    ticks = iter([0.0, 0.0, 0.0, 10.0])
    executor.serve_requests(
        env.memory, until=5.0, stop=broker_state.StopFlag(), clock=lambda: next(ticks, 10.0)
    )
    assert env.listener.responses[0][1].error_code == wire.REFUSED
    assert env.listener.responses[0][1].error_detail == "broker error"
    assert len(env.listener.responses) == 2


def test_serve_returns_when_until_passes(env: Env) -> None:
    env.memory.requests = queue.Queue()
    executor.serve_requests(env.memory, until=0.0, stop=broker_state.StopFlag(), clock=lambda: 1.0)


def test_serve_returns_on_stop(env: Env) -> None:
    stop = broker_state.StopFlag()
    stop.requested = True
    executor.serve_requests(env.memory, until=1e12, stop=stop)


def test_bulk_ack_op(env: Env) -> None:
    env.put("child-message")
    env.store.insert_item(
        env.orch, "proj-orch", {"id": "ok", "type": "status", "state": "done"}, now=1
    )
    env.ask(env.orch, "ack", ok_statuses=True)
    assert env.last().ok and env.last().result == {"acked": 1}
    assert [r.id for r in env.store.unacked(env.orch)] == ["child-message"]


def test_ack_op_acks_and_unknown_is_not_found(env: Env) -> None:
    env.put("a")
    env.ask(env.orch, "ack", id="a")
    assert env.last().ok and env.last().result == {"acked": True}
    assert [r.id for r in env.store.unacked(env.orch)] == []
    env.ask(env.orch, "ack", id="zz")
    assert env.last().error_code == wire.NOT_FOUND


@pytest.mark.parametrize(
    "op", ["list", "read", "ack", "next", "children", "status", "grant", "send"]
)
def test_every_op_requires_a_ready_store_recipient(env: Env, op: str) -> None:
    env.store.remove_recipient("proj-kid")
    env.ask(env.kid, op, id="a", manifest=_manifest(), body=None, wait=True)
    resp = env.last()
    assert resp.error_code == wire.STORE
    assert "recipient is not ready" in resp.error_detail
    assert len(env.memory.waiters) == 0
    env.rig.dispatch.assert_not_called()


@pytest.mark.parametrize("state", ["done", "refused"])
def test_send_disconnected_during_handler_leaves_unread_status(env: Env, state: str) -> None:
    def dispatch(*args: object, **kwargs: object) -> Outcome:
        env.listener.dropped.add(7)
        return Outcome(state, "late outcome")

    env.rig.dispatch.side_effect = dispatch
    env.ask(env.kid, "send", conn=7, manifest=_manifest(), body=None, wait=True)
    rows = env.store.unacked(env.kid)
    assert len(rows) == 1 and rows[0].item["state"] == state
    assert env.store.lookup_request(env.kid, "m1").item == rows[0].item


@pytest.mark.parametrize("boundary", ["insert", "spool", "spool-ack", "sqlite-lock"])
def test_real_send_disconnect_during_delivery_stays_unread(
    env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, boundary: str
) -> None:
    from jailbee.orchestration.protocol import inbox_file_name_for
    from jailbee.orchestration.state import pending_dir

    env.memory.requests = queue.Queue()
    listener = Listener(env.memory.requests)
    env.memory.listener = listener
    listener.start()
    listener.open_container(env.kid, tmp_path / "sock")
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.connect(str(tmp_path / "sock" / "broker.sock"))
    client.sendall(
        wire.encode_request(
            wire.Request(
                "send",
                {"manifest": _manifest(), "body": None, "wait": True},
            )
        )
    )
    event = env.memory.requests.get(timeout=scaled(2))
    assert isinstance(event, RequestEvent)

    def disconnect() -> None:
        client.close()
        dropped = env.memory.requests.get(timeout=scaled(2))
        assert isinstance(dropped, DisconnectEvent)
        assert not listener.is_connected(event.conn_id)

    ctx = env.memory.contexts[env.kid]
    if boundary.startswith("spool"):
        outbox.save_pending(
            pending_dir(ctx.root, ctx.sender.full) / inbox_file_name_for("older", ctx.now),
            {"id": "older", "type": "message", "kind": "note"},
            recipient_uuid=env.kid,
        )
        real_save = outbox.save_pending

        def save(*args: Any, **kwargs: Any) -> None:
            if (boundary == "spool") or kwargs.get("acked") is True:
                disconnect()
            real_save(*args, **kwargs)

        monkeypatch.setattr(outbox, "save_pending", save)
    elif boundary == "insert":
        real_insert = outbox.insert_into_store

        def insert(*args: Any, **kwargs: Any) -> bool:
            disconnect()
            return real_insert(*args, **kwargs)

        monkeypatch.setattr(outbox, "insert_into_store", insert)
    else:
        real_ack = BrokerStore.ack_if_connected
        waiting = threading.Event()
        release = threading.Event()
        errors: list[BaseException] = []

        def blocked_ack(self: BrokerStore, *args: Any, **kwargs: Any) -> bool:
            # An actual writer blocks BEGIN IMMEDIATE until the socket has closed.
            con = sqlite3.connect(self.path, isolation_level=None)
            con.execute("BEGIN IMMEDIATE")

            def close_while_locked() -> None:
                try:
                    assert waiting.wait(scaled(2))
                    disconnect()
                except BaseException as exc:
                    errors.append(exc)
                finally:
                    release.set()

            worker = threading.Thread(target=close_while_locked)
            worker.start()
            try:
                real_connect = sqlite3.connect

                def traced_connect(*a: Any, **kw: Any) -> sqlite3.Connection:
                    connection = real_connect(*a, **kw)
                    connection.set_trace_callback(
                        lambda sql: waiting.set() if sql == "BEGIN IMMEDIATE" else None
                    )
                    return connection

                monkeypatch.setattr(sqlite3, "connect", traced_connect)
                # The trace fires at BEGIN, while our writer still owns the lock.
                result: list[bool] = []
                ack_worker = threading.Thread(
                    target=lambda: result.append(real_ack(self, *args, **kwargs))
                )
                ack_worker.start()
                assert release.wait(scaled(2))
                con.execute("COMMIT")
                ack_worker.join(scaled(3))
                assert not ack_worker.is_alive()
                assert not errors
                return result[0]
            finally:
                worker.join(scaled(3))
                con.close()

        monkeypatch.setattr(BrokerStore, "ack_if_connected", blocked_ack)
    try:
        executor.handle_event(env.memory, event)
        rows = env.store.history(env.kid)
        if boundary.startswith("spool"):
            pending = [
                outbox.load_pending(p) for p in pending_dir(ctx.root, ctx.sender.full).iterdir()
            ]
            status = [p for p in pending if p.item.get("type") == "status"]
            assert len(status) == 1 and not status[0].acked
            outbox.flush_pending(
                ctx.incus, ctx.root, ctx.sender.full, uid=None, recipient_uuid=env.kid
            )
            rows = env.store.history(env.kid)
        status_rows = [r for r in rows if r.item.get("type") == "status"]
        assert len(status_rows) == 1 and status_rows[0].acked_at is None
        assert env.store.unacked(env.kid)
    finally:
        client.close()
        listener.stop()


def test_a_long_broker_round_keeps_parked_waiters_alive(env: Env) -> None:
    """#123: a round that blocks the loop thread must not starve a parked waiter.

    The client drops a connection that sees no keepalive for
    `transport._KEEPALIVE_TIMEOUT`; its reconnect is only served after the round,
    so a round longer than the outage bound ended `inbox wait` with exit 4.
    """
    from jailbee.inbox import transport

    now = [0.0]
    sent: list[float] = []
    env.memory.clock = lambda: now[0]
    real_keepalive = env.listener.keepalive

    def keepalive(conn_id: int) -> None:
        sent.append(now[0])
        real_keepalive(conn_id)

    # Record when each keepalive leaves; the fake has no hook for that.
    env.listener.keepalive = keepalive  # type: ignore[method-assign]  # wrap the fake to timestamp
    executor.handle_event(
        env.memory,
        RequestEvent(env.orch, 3, wire.Request("next", {"keepalive": True})),
        clock=lambda: now[0],
    )
    env.rig.incus.list_containers.return_value = [
        _orch(),
        *(_child(f"proj-kid{n}") for n in range(3)),
    ]

    def slow_node(ctx: object, memory: object) -> None:
        now[0] += 35.0  # one node's imports and incus calls

    env.rig.serve_requests.side_effect = slow_node
    env.rig.tick(env.memory)
    assert now[0] > transport._UNREACHABLE_LIMIT  # the round outlasts the client bound
    gaps = [b - a for a, b in zip(sent, [*sent[1:], now[0]], strict=True)]
    assert max(gaps) < transport._KEEPALIVE_TIMEOUT


def test_reconnected_next_parks_after_its_dropped_predecessor(env: Env) -> None:
    """#123 hypothesis B: a client reconnect (``replace`` forced off) is parked and
    answered with a keepalive at once, not refused by its own stale waiter."""
    for event in (
        RequestEvent(env.orch, 3, wire.Request("next", {"keepalive": True})),
        DisconnectEvent(env.orch, 3),
        RequestEvent(env.orch, 4, wire.Request("next", {"keepalive": True, "replace": False})),
    ):
        executor.handle_event(env.memory, event)
    assert env.listener.responses[-1] == (4, wire.ok({"kind": "keepalive"}))
    assert len(env.memory.waiters) == 1


def test_a_slow_handler_is_preceded_by_a_keepalive_pulse(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#123: a queued handler (a `done` import) may block for tens of seconds;
    a parked waiter gets its keepalive before it starts, not 30 s after the last."""
    now = [0.0]
    env.memory.clock = lambda: now[0]
    executor.handle_event(
        env.memory,
        RequestEvent(env.orch, 3, wire.Request("next", {"keepalive": True})),
        clock=lambda: now[0],
    )
    now[0] = 25.0
    seen: list[int] = []

    def slow_handler(memory: Any, event: Any, **kwargs: Any) -> None:
        seen.append(len(env.listener.responses))
        now[0] += 30.0

    monkeypatch.setattr(executor, "handle_event", slow_handler)
    env.memory.requests.put(RequestEvent(env.kid, 9, wire.Request("list")))
    stop = broker_state.StopFlag()
    executor.serve_requests(env.memory, until=26.0, stop=stop, clock=lambda: now[0])
    assert seen == [2]  # registration keepalive + the pulse at 25 s
    assert env.listener.responses[1] == (3, wire.ok({"kind": "keepalive"}))
