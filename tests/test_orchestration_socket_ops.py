from __future__ import annotations

import json
import logging
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from jailbee.orchestration import broker_state, idle_cleanup, labels, socket_ops, wire
from jailbee.orchestration.actions import Outcome
from jailbee.orchestration.grant import Grant, RepoCap
from jailbee.orchestration.socket_ops import NextArgs, Waiter, Waiters
from jailbee.orchestration.store import BrokerStore, StoreError
from tests.test_orchestration_broker import Rig, _child, _orch

if TYPE_CHECKING:
    from pathlib import Path


class Env:
    def __init__(self, rig: Rig) -> None:
        rig.incus.list_containers.return_value = [_orch(), _child()]
        rig.dispatch.return_value = Outcome("done", "delivered")
        self.memory = broker_state.BrokerMemory()
        rig.tick(self.memory)
        self.store = BrokerStore(rig.root / "broker.db")
        self.memory.children["proj-orch"].children[0]["started_at"] = 500.0
        self.orch = self._key("proj-orch")
        self.kid = self._key("proj-kid")

    def _key(self, full: str) -> str:
        return next(k for k, c in self.memory.contexts.items() if c.sender.full == full)

    def put(
        self, mid: str, *, kind: str = "note", frm: str | None = None, at: float = 100.0
    ) -> None:
        item: dict[str, object] = {"type": "message", "id": mid, "kind": kind}
        if frm:
            item["from"] = frm
        self.store.insert_item(self.orch, "proj-orch", item, now=at)

    def waiter(self, **kw: object) -> Waiter:
        base: dict[str, object] = {
            "uuid": self.orch,
            "conn_id": 1,
            "wake": None,
            "quiet": 0,
            "digest": 0,
            "deadline": None,
        }
        return Waiter(**{**base, **kw})  # type: ignore[arg-type]

    def evaluate(self, ws: Waiters, now: float = 1000.0, mono: float = 0.0):  # type: ignore[no-untyped-def]
        view = self.memory.children.get("proj-orch")
        if view is not None:  # the broker republishes the list every round
            self.memory.children["proj-orch"] = replace(view, observed_at=now)
        return ws.evaluate(self.memory, self.store, now=now, mono=mono)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    return Env(Rig(tmp_path, monkeypatch))


def test_follower_quiet_and_digest_are_per_subscription_and_rearm(env: Env) -> None:
    ws = Waiters()
    ws.add(env.waiter(conn_id=1, follow=True, quiet=3600, digest=3600))
    ws.add(env.waiter(conn_id=2, follow=True, quiet=3600, digest=3600))
    assert env.evaluate(ws, now=1000) == []
    events = env.evaluate(ws, now=4600)
    assert [(w.conn_id, result["kind"]) for w, result in events] == [
        (1, "quiet-child"),
        (1, "digest"),
        (2, "quiet-child"),
        (2, "digest"),
    ]
    assert env.evaluate(ws, now=4601) == []
    env.memory.children["proj-orch"].children[0]["status"] = {"activity_at": 4602.0}
    assert env.evaluate(ws, now=4602) == []
    events = env.evaluate(ws, now=8202)
    assert [(w.conn_id, result["kind"]) for w, result in events] == [
        (1, "quiet-child"),
        (1, "digest"),
        (2, "quiet-child"),
        (2, "digest"),
    ]


def test_follower_reports_each_crossing_into_high_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.config.models_orchestration import OrchestrationView, RepoOrchestration

    rig = Rig(tmp_path, monkeypatch)
    rig.cfg._orchestration_view = OrchestrationView(
        repo=RepoOrchestration.model_validate({"checkpoint": {"action": "off"}})
    )
    env = Env(rig)
    ws = Waiters()
    ws.add(env.waiter(follow=True))
    ws.add(env.waiter(uuid=env.kid, conn_id=2, follow=True))
    child = env.memory.children["proj-orch"].children[0]

    child["context"] = {"tokens": 70_000, "window": 100_000, "level": "warn"}
    assert env.evaluate(ws, now=1000) == []

    high = {"tokens": 90_000, "window": 100_000, "level": "high"}
    child["context"] = high
    expected = {"kind": "high-context", "child": "kid", "context": high}
    assert [(w.conn_id, event) for w, event in env.evaluate(ws, now=1001)] == [(1, expected)]
    assert env.evaluate(ws, now=1002) == []

    child["context"] = {"tokens": None, "window": None, "level": None}
    assert env.evaluate(ws, now=1003) == []
    child["context"] = high
    assert env.evaluate(ws, now=1004) == []

    ws.drop(env.orch, 1)
    ws.add(env.waiter(follow=True))
    assert env.evaluate(ws, now=1004) == []  # reconnect is not another crossing

    child["context"] = {"tokens": 10_000, "window": 100_000, "level": "ok"}
    assert env.evaluate(ws, now=1005) == []
    child["context"] = high
    assert [(w.conn_id, event) for w, event in env.evaluate(ws, now=1006)] == [(1, expected)]

    view = env.memory.children["proj-orch"]
    env.memory.children["proj-orch"] = replace(
        view, identities={"kid": ("new-instance", None, None)}
    )
    assert [(w.conn_id, event) for w, event in env.evaluate(ws, now=1007)] == [(1, expected)]

    child["done"] = True
    env.memory.children["proj-orch"] = replace(
        view, identities={"kid": ("finished-instance", None, None)}
    )
    assert env.evaluate(ws, now=1008) == []


def test_child_follower_never_gets_orchestrator_events(env: Env) -> None:
    ws = Waiters()
    ws.add(env.waiter(uuid=env.kid, follow=True))
    assert env.evaluate(ws, now=1000) == []
    assert env.evaluate(ws, now=10000) == []


def test_follower_losing_role_stops_before_delivering(env: Env) -> None:
    ws = Waiters()
    ws.add(env.waiter(follow=True))
    del env.memory.contexts[env.orch]
    env.put("secret")
    result = env.evaluate(ws)
    assert len(result) == 1 and isinstance(result[0][1], wire.WireError)
    assert result[0][1].code == wire.NOT_ORCHESTRATED
    assert len(ws) == 0


def test_list_in_seq_order_and_unacked_only(env: Env) -> None:
    env.put("b")
    env.put("a")
    env.put("c")
    env.store.ack(env.orch, "a", now=1.0)
    assert [i["id"] for i in socket_ops.handle_list(env.store, env.orch, after=0)["items"]] == [
        "b",
        "c",
    ]


def test_read_acks_keep_does_not_and_unknown(env: Env) -> None:
    env.put("m1")
    env.put("m2")
    item = socket_ops.handle_read(env.store, env.orch, id="m1", keep=True, now=5.0)
    assert item["id"] == "m1"
    assert len(socket_ops.handle_list(env.store, env.orch, after=0)["items"]) == 2
    socket_ops.handle_read(env.store, env.orch, id="m1", keep=False, now=5.0)
    assert [i["id"] for i in socket_ops.handle_list(env.store, env.orch, after=0)["items"]] == [
        "m2"
    ]
    for bad in ("m1", "nope"):
        with pytest.raises(wire.WireError) as e:
            socket_ops.handle_read(env.store, env.orch, id=bad, keep=False, now=6.0)
        assert e.value.code == wire.NOT_FOUND
    with pytest.raises(wire.WireError) as e2:
        socket_ops.handle_read(env.store, env.orch, id=3, keep=False, now=6.0)
    assert e2.value.code == wire.BAD_REQUEST
    with pytest.raises(wire.WireError) as e3:
        socket_ops.handle_read(env.store, env.orch, id="m2", keep="no", now=6.0)
    assert e3.value.code == wire.BAD_REQUEST


def test_children_status_grant_for_orchestrator(env: Env) -> None:
    env.put("m1", frm="kid", at=123.0)
    res = socket_ops.handle_children(env.memory, env.store, env.orch)
    assert [c["name"] for c in res["children"]] == ["kid"]  # type: ignore[attr-defined]
    assert res["last_from_child"] == {"kid": 123.0}
    assert isinstance(res["observed_at"], float)
    one = socket_ops.handle_status(env.memory, env.store, env.orch, child="kid")
    assert len(one["children"]) == 1  # type: ignore[arg-type]
    with pytest.raises(wire.WireError) as e:
        socket_ops.handle_status(env.memory, env.store, env.orch, child="ghost")
    assert (e.value.code, e.value.detail) == (wire.NOT_FOUND, "unknown child 'ghost'")
    assert isinstance(socket_ops.handle_grant(env.memory, env.orch), dict)


def test_missing_view_gives_empty_children(env: Env) -> None:
    env.memory.children.clear()
    res = socket_ops.handle_children(env.memory, env.store, env.orch)
    assert res["children"] == [] and res["observed_at"] is None


def test_child_and_unknown_uuid_are_not_orchestrated(env: Env) -> None:
    calls = [
        lambda u: socket_ops.handle_children(env.memory, env.store, u),
        lambda u: socket_ops.handle_status(env.memory, env.store, u, child=None),
        lambda u: socket_ops.handle_grant(env.memory, u),
    ]
    for call in calls:
        for u in (env.kid, "missing"):
            with pytest.raises(wire.WireError) as e:
                call(u)
            assert e.value.code == wire.NOT_ORCHESTRATED


def test_next_args_validation() -> None:
    ok = socket_ops.handle_next_args(
        {"wake_on": ["done"], "quiet_after": 5, "digest": 7, "timeout": 2.5}
    )
    assert ok == NextArgs(frozenset({"done"}), 5, 7, 2.5)
    assert socket_ops.handle_next_args({}) == NextArgs(None, 0, 0, None)
    assert socket_ops.handle_next_args({"keepalive": True}).keepalive is True
    assert socket_ops.handle_next_args({}).keepalive is False
    for bad in (
        {"keepalive": "yes"},
        {"keepalive": 1},
        {"keepalive": None},
        {"wake_on": "done"},
        {"wake_on": ["bogus-token"]},
        {"wake_on": [1]},
        {"quiet_after": 0},
        {"quiet_after": True},
        {"digest": -1},
        {"digest": 1.5},
        {"timeout": -1},
        {"timeout": "x"},
        {"timeout": True},
        {"replace": 1},
        {"replace": None},
        {"waiter": "123"},
        {"waiter": {}},
        {"waiter": {"pid": True, "started_at": "now", "command": "wait"}},
        {"waiter": {"pid": -1, "started_at": "now", "command": "wait"}},
        {"waiter": {"pid": 123, "started_at": 1, "command": "wait"}},
        {"waiter": {"pid": 123, "started_at": "now", "command": ""}},
        {"waiter": {"pid": 123, "started_at": "now", "command": "x" * 1025}},
    ):
        with pytest.raises(wire.WireError) as e:
            socket_ops.handle_next_args(bad)
        assert e.value.code == wire.BAD_REQUEST, bad


def test_waiter_identity_strips_terminal_controls() -> None:
    parsed = socket_ops.handle_next_args(
        {"replace": True, "waiter": {"pid": 123, "started_at": "now\n", "command": "wait\x1b\x9b"}}
    )
    assert parsed.replace is True
    assert parsed.info is not None
    assert parsed.info.describe() == "PID 123, wait started now, command: wait"


def test_busy_and_drop(env: Env) -> None:
    ws = Waiters()
    ws.add(env.waiter())
    with pytest.raises(wire.WireError) as e:
        ws.add(env.waiter(conn_id=2))
    assert e.value.code == wire.BUSY
    ws.drop(env.orch, 99)
    assert len(ws) == 1
    ws.drop(env.orch, 1)
    ws.add(env.waiter(conn_id=2))


def test_replace_displaces_only_the_waiter_on_the_same_key(env: Env) -> None:
    ws = Waiters()
    ordinary = env.waiter()
    publish = env.waiter(conn_id=2, ref="publish-1")
    ws.add(ordinary)
    assert ws.add(publish) is None  # a request-specific wait coexists with the ordinary one
    assert ws.add(env.waiter(conn_id=3), replace=True) is ordinary
    assert len(ws) == 2
    with pytest.raises(wire.WireError) as e:
        ws.add(env.waiter(conn_id=4, ref="publish-1"))
    assert e.value.code == wire.BUSY


def test_immediate_message_answer(env: Env) -> None:
    env.put("m1")
    ws = Waiters()
    ws.add(env.waiter())
    [(w, res)] = env.evaluate(ws)
    assert res == {"kind": "message", "id": "m1"} and w.conn_id == 1
    assert len(ws) == 0


def test_filter_skips_non_matching(env: Env) -> None:
    env.put("m1", kind="note")
    ws = Waiters()
    ws.add(env.waiter(wake=frozenset({"question"})))
    assert env.evaluate(ws) == []
    env.put("m2", kind="question")
    assert env.evaluate(ws, mono=1.0) == []  # match found after waiting: settles
    [(_, res)] = env.evaluate(ws, mono=2.0)
    assert res == {"kind": "message", "id": "m2"}


def test_settle_delays_and_reselects(env: Env) -> None:
    ws = Waiters()
    ws.add(env.waiter())
    assert env.evaluate(ws, mono=0.0) == []
    env.put("m2")
    assert env.evaluate(ws, mono=1.0) == []  # m2 found: settle until 2.0
    env.store.ack(env.orch, "m2", now=1.2)  # the first pick is taken meanwhile
    env.store.insert_item(
        env.orch, "proj-orch", {"type": "message", "id": "m1", "kind": "n"}, now=50.0
    )
    assert env.evaluate(ws, mono=1.5) == []
    [(_, res)] = env.evaluate(ws, mono=2.0)
    assert res == {"kind": "message", "id": "m1"}  # re-selected, not cached


def test_keepalive_due_only_for_still_parked_waiters(env: Env) -> None:
    ws = Waiters()
    first = env.waiter(conn_id=1, keepalive=True, next_keepalive=30.0)
    second = env.waiter(conn_id=2, ref="other", keepalive=False)
    ws.add(first)
    ws.add(second)
    assert ws.due_keepalives(29.9) == []
    assert ws.due_keepalives(30.0) == [1]
    assert ws.due_keepalives(59.9) == []
    assert ws.due_keepalives(60.0) == [1]
    env.put("wake")
    env.evaluate(ws, mono=61.0)
    env.evaluate(ws, mono=63.0)
    assert ws.due_keepalives(90.0) == []


def test_timeout(env: Env) -> None:
    ws = Waiters()
    ws.add(env.waiter(deadline=5.0))
    assert env.evaluate(ws, mono=4.0) == []
    [(_, res)] = env.evaluate(ws, mono=5.0)
    assert res == {"kind": "timeout"}
    ws.add(env.waiter(deadline=0.0))
    [(_, res)] = env.evaluate(ws, mono=0.0)
    assert res == {"kind": "timeout"}


def test_quiet_child(env: Env) -> None:
    started = 500.0
    ws = Waiters()
    ws.add(env.waiter(quiet=10))
    assert env.evaluate(ws, now=started + 1) == []
    assert env.evaluate(ws, now=started + 11, mono=1.0) == []  # settling
    [(_, res)] = env.evaluate(ws, now=started + 12, mono=2.5)
    assert res == {"kind": "quiet-child", "child": "kid"}


def test_digest_first_stamps_then_fires(env: Env) -> None:
    ws = Waiters()
    ws.add(env.waiter(digest=10))
    assert env.evaluate(ws, now=1000.0) == []
    assert env.store.get_digest_at(env.orch) == 1000.0
    assert env.evaluate(ws, now=1005.0, mono=1.0) == []
    assert env.evaluate(ws, now=1011.0, mono=2.0) == []  # settling
    assert env.store.get_digest_at(env.orch) == 1000.0
    [(_, res)] = env.evaluate(ws, now=1013.0, mono=3.5)
    assert res["kind"] == "digest"
    assert [c["name"] for c in res["children"]] == ["kid"]  # type: ignore[attr-defined]
    assert res["last_from_child"] == {}
    assert env.store.get_digest_at(env.orch) == 1013.0


def test_settle_reselect_replacing_digest_keeps_the_stamp(env: Env) -> None:
    ws = Waiters()
    ws.add(env.waiter(digest=10))
    assert env.evaluate(ws, now=1000.0) == []
    assert env.store.get_digest_at(env.orch) == 1000.0
    assert env.evaluate(ws, now=1011.0, mono=1.0) == []  # digest found: settling
    env.put("m1", at=1011.5)
    [(_, res)] = env.evaluate(ws, now=1012.5, mono=2.5)
    assert res == {"kind": "message", "id": "m1"}
    assert env.store.get_digest_at(env.orch) == 1000.0


def test_list_stays_under_wire_cap_and_keeps_ls_line(env: Env) -> None:
    from jailbee.inbox.render import ls_line

    big = "x" * (100 * 1024)
    for n in range(20):
        item: dict[str, object] = {
            "type": "message",
            "id": f"m{n:02d}",
            "kind": "note",
            "from": "kid",
            "body": big,
            "extra": big,
            "imported_sha": "a" * 40,
            "on_done_reason": big,
            "import_error": big,
        }
        env.store.insert_item(env.orch, "proj-orch", item, now=100.0 + n)
    full = [
        {**r.item, "created_at": socket_ops.created_iso(r.created_at)}
        for r in env.store.unacked(env.orch)
    ]
    got = socket_ops.handle_list(env.store, env.orch, after=0)["items"]
    resp = wire.encode_response(wire.Response(ok=True, result=got))
    assert len(resp) < wire.MAX_LINE_BYTES
    assert [ls_line(i, now=200.0) for i in got] == [ls_line(i, now=200.0) for i in full]


def test_quiet_without_children_view_is_bad_request(env: Env) -> None:
    env.memory.children.clear()
    ws = Waiters()
    ws.add(env.waiter(quiet=5))
    [(_, res)] = env.evaluate(ws)
    assert isinstance(res, wire.WireError) and res.code == wire.BAD_REQUEST


def test_a_store_error_answers_only_that_waiter(env: Env, monkeypatch) -> None:
    env.store.insert_item(
        env.kid, "proj-kid", {"type": "message", "id": "k1", "kind": "n"}, now=1.0
    )
    ws = Waiters()
    ws.add(env.waiter(uuid=env.orch, conn_id=1))
    ws.add(env.waiter(uuid=env.kid, conn_id=2))
    real = env.store.unacked

    def unacked(uuid: str):  # type: ignore[no-untyped-def]
        if uuid == env.orch:
            raise StoreError("locked")
        return real(uuid)

    monkeypatch.setattr(env.store, "unacked", unacked)
    answered = {w.conn_id: res for w, res in env.evaluate(ws)}
    assert answered[2] == {"kind": "message", "id": "k1"}
    err = answered[1]
    assert isinstance(err, wire.WireError) and err.code == wire.STORE
    assert len(ws) == 0


@pytest.mark.parametrize("kw", [{"quiet": 5}, {"digest": 5}])
def test_a_waiter_that_lost_its_context_is_not_orchestrated(env: Env, kw: dict[str, int]) -> None:
    ws = Waiters()
    ws.add(env.waiter(**kw))
    del env.memory.contexts[env.orch]
    [(_, res)] = env.evaluate(ws)
    assert isinstance(res, wire.WireError) and res.code == wire.NOT_ORCHESTRATED


def test_a_plain_waiter_without_context_keeps_waiting(env: Env) -> None:
    ws = Waiters()
    ws.add(env.waiter())
    del env.memory.contexts[env.orch]
    assert env.evaluate(ws) == []
    assert len(ws) == 1


def test_ack_marks_read_and_unknown_is_not_found(env: Env) -> None:
    env.put("m1")
    assert socket_ops.handle_ack(env.store, env.orch, id="m1", now=5.0) == {"acked": True}
    assert socket_ops.handle_list(env.store, env.orch, after=0)["items"] == []
    # acking twice is harmless
    assert socket_ops.handle_ack(env.store, env.orch, id="m1", now=6.0) == {"acked": True}
    with pytest.raises(wire.WireError) as e:
        socket_ops.handle_ack(env.store, env.orch, id="nope", now=6.0)
    assert e.value.code == wire.NOT_FOUND
    with pytest.raises(wire.WireError) as e2:
        socket_ops.handle_ack(env.store, env.orch, id=None, now=6.0)
    assert e2.value.code == wire.BAD_REQUEST


def test_waiter_evaluation_and_children_do_not_load_item_json(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(uuid: str):  # type: ignore[no-untyped-def]
        raise AssertionError("history() loads every item_json")

    monkeypatch.setattr(env.store, "history", boom)
    env.put("a", frm="kid", at=900.0)
    ws = Waiters()
    ws.add(env.waiter(quiet=60))
    assert env.evaluate(ws, now=1000.0)  # answered without history()
    assert socket_ops.handle_children(env.memory, env.store, env.orch)["last_from_child"] == {
        "kid": 900.0
    }


def _fill_over_a_mebibyte(env: Env) -> list[str]:
    ids = [f"msg-{n:05d}-{'f' * 40}" for n in range(5000)]
    with env.store._tx() as con:  # one transaction: 5 000 inserts stay fast
        con.executemany(
            "INSERT INTO items(recipient_uuid, recipient_full, id, type, kind_or_state, "
            "created_at, item_json) VALUES(?,?,?,?,?,?,?)",
            [
                (
                    env.orch,
                    "proj-orch",
                    i,
                    "message",
                    "note",
                    100.0,
                    json.dumps({"type": "message", "id": i, "kind": "note", "body": "b" * 300}),
                )
                for i in ids
            ],
        )
    return ids


def test_paged_list_walks_more_than_a_line_of_unread(env: Env) -> None:
    ids = _fill_over_a_mebibyte(env)
    seen: list[str] = []
    after: object = 0
    pages = 0
    while after is not None:
        page = socket_ops.handle_list(env.store, env.orch, after=after)
        assert isinstance(page, dict)
        assert len(wire.encode_response(wire.ok(page))) < wire.MAX_LINE_BYTES
        seen += [str(i["id"]) for i in page["items"]]
        after = page["next"]
        pages += 1
    assert seen == ids
    assert pages > 1


def test_paged_list_rejects_a_bad_cursor(env: Env) -> None:
    for bad in (None, -1, "x", 1.5, True):
        with pytest.raises(wire.WireError) as exc:
            socket_ops.handle_list(env.store, env.orch, after=bad)
        assert exc.value.code == wire.BAD_REQUEST


def test_pulse_lead_sends_early_but_not_back_to_back(env: Env) -> None:
    """#123: a round's pulse sends once the last keepalive is `lead` short of due."""
    ws = Waiters()
    ws.add(env.waiter(conn_id=1, keepalive=True, next_keepalive=30.0))
    lead = wire.KEEPALIVE_INTERVAL - wire.KEEPALIVE_PULSE_SPACING
    assert ws.due_keepalives(4.9, lead=lead) == []
    assert ws.due_keepalives(5.0, lead=lead) == [1]
    assert ws.due_keepalives(9.9, lead=lead) == []  # next due at 35.0
    assert ws.due_keepalives(35.0) == [1]


def _set_grant(env: Env, grant: Grant | None) -> None:
    ctx = env.memory.contexts[env.orch]
    if grant is None:
        ctx.sender.config.pop(labels.GRANT, None)
    else:
        ctx.sender.config[labels.GRANT] = grant.to_label()


def test_follower_unchanged_grant_republish_emits_nothing(env: Env) -> None:
    ws = Waiters()
    ws.add(env.waiter(follow=True))
    assert env.evaluate(ws) == []
    assert env.evaluate(ws, now=1001) == []
    _set_grant(env, Grant.from_label(env.memory.contexts[env.orch].sender.config[labels.GRANT]))
    assert env.evaluate(ws, now=1002) == []


def test_follower_grant_field_change_emits_one_readable_event(env: Env) -> None:
    ws = Waiters()
    ws.add(env.waiter(follow=True))
    env.evaluate(ws)
    old = env.memory.contexts[env.orch].grant()
    assert old is not None
    new = old.model_copy(update={"max_running_children": old.max_running_children + 2})
    _set_grant(env, new)
    events = env.evaluate(ws, now=1001)
    assert len(events) == 1
    event = events[0][1]
    assert isinstance(event, dict) and event["kind"] == "grant-changed"
    assert event["changes"] == [
        f"max_running_children: {old.max_running_children} -> {new.max_running_children}"
    ]
    assert env.evaluate(ws, now=1002) == []


def _drop_context(env: Env) -> None:
    """What the broker's tick does when the GRANT label is gone: no context at all."""
    del env.memory.contexts[env.orch]


def test_follower_grant_revoked_is_announced_before_not_orchestrated(env: Env) -> None:
    ws = Waiters()
    waiter = env.waiter(follow=True)
    ws.add(waiter)
    env.evaluate(ws)
    _drop_context(env)
    answered = env.evaluate(ws, now=1001)
    assert [r[1] for r in answered[:1]] == [{"kind": "grant-changed", "changes": ["grant revoked"]}]
    assert isinstance(answered[1][1], wire.WireError)
    assert answered[1][1].code == wire.NOT_ORCHESTRATED
    assert len(answered) == 2
    assert len(ws) == 0


def test_follower_without_a_seen_grant_gets_only_not_orchestrated(env: Env) -> None:
    ws = Waiters()
    ws.add(env.waiter(follow=True))
    _drop_context(env)
    answered = env.evaluate(ws)
    assert len(answered) == 1 and isinstance(answered[0][1], wire.WireError)


def test_follower_grant_added_means_a_context_holder_gained_a_grant(env: Env) -> None:
    ws = Waiters()
    ws.add(env.waiter(follow=True))
    ctx = env.memory.contexts[env.orch]
    original = Grant.from_label(ctx.sender.config[labels.GRANT])
    ctx.sender.config[labels.SPAWNED_BY] = "proj-boss"  # a child: has a context, may lack a grant
    _set_grant(env, None)
    assert env.evaluate(ws) == []
    _set_grant(env, original)
    added = env.evaluate(ws, now=1001)
    assert [r[1] for r in added] == [{"kind": "grant-changed", "changes": ["grant added"]}]


def test_grant_change_during_a_reconnect_gap_is_announced(env: Env) -> None:
    ws = Waiters()
    ws.add(env.waiter(follow=True, conn_id=1))
    env.evaluate(ws)
    ws.drop(env.orch, 1)  # the connection is lost; nobody is following
    old = env.memory.contexts[env.orch].grant()
    assert old is not None
    _set_grant(env, old.model_copy(update={"max_running_children": old.max_running_children + 1}))
    ws.add(env.waiter(follow=True, conn_id=2))
    events = env.evaluate(ws, now=1001)
    assert [r[1]["kind"] for r in events] == ["grant-changed"]  # type: ignore[index]
    assert env.evaluate(ws, now=1002) == []


def test_grant_check_failure_is_logged_once_not_every_pass(
    env: Env, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    ws = Waiters()
    ws.add(env.waiter(follow=True))
    env.evaluate(ws)

    def boom() -> None:
        raise RuntimeError("bad config")

    monkeypatch.setattr(env.memory.contexts[env.orch], "grant", boom)
    with caplog.at_level(logging.WARNING):
        for n in range(4):
            assert env.evaluate(ws, now=1001 + n) == []
    assert len([r for r in caplog.records if "grant change" in r.getMessage()]) == 1


def test_grant_changes_beyond_the_cap_are_summarised(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = Waiters()
    ws.add(env.waiter(follow=True))
    env.evaluate(ws)
    lines = [f"f{n}: 1 -> 2" for n in range(socket_ops.MAX_GRANT_CHANGES + 3)]
    monkeypatch.setattr(socket_ops, "grant_diff", lambda before, after: lines)
    ((_, event),) = env.evaluate(ws, now=1001)
    assert isinstance(event, dict)
    assert event["changes"] == [*lines[: socket_ops.MAX_GRANT_CHANGES], "... and 3 more"]


def test_follower_announces_a_repo_cap_clamp_without_a_label_change(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = Waiters()
    ws.add(env.waiter(follow=True))
    env.evaluate(ws)
    before = env.memory.contexts[env.orch].grant()
    assert before is not None and before.max_running_children > 1
    monkeypatch.setattr(
        "jailbee.orchestration.actions.profiles.repo_cap",
        lambda cfg: RepoCap(allowed=True, max_running_children=1),
    )
    ((_, event),) = env.evaluate(ws, now=1001)
    assert isinstance(event, dict)
    assert event["changes"] == [f"max_running_children: {before.max_running_children} -> 1"]


# -- message age and sender state (#198) -----------------------------------------

# 2026-11-28T10:00:00Z, two days before the reader looks.
CREATED = 1795860000.0
CREATED_ISO = "2026-11-28T10:00:00Z"


def test_read_and_list_carry_the_creation_time(env: Env) -> None:
    env.put("m1", kind="blocked", frm="kid", at=CREATED)
    item = socket_ops.handle_read(env.store, env.orch, id="m1", keep=True, now=CREATED + 5)
    assert item["created_at"] == CREATED_ISO
    [listed] = socket_ops.handle_list(env.store, env.orch, after=0)["items"]
    assert listed["created_at"] == CREATED_ISO
    # The stored item itself is unchanged.
    assert "created_at" not in env.store.get(env.orch, "m1").item  # type: ignore[union-attr]


def test_follower_message_events_carry_age_and_sender_child_state(env: Env) -> None:
    env.put("from-live", kind="note", frm="kid", at=CREATED)
    env.put("from-gone", kind="blocked", frm="feat-192", at=CREATED)
    env.put("from-broker", kind="note", frm="broker", at=CREATED)
    # The broker destroyed feat-192 after its notice was stored.
    idle_cleanup.record_destroyed(env.store, env.orch, "feat-192", at=CREATED + 5)
    env.store.insert_item(
        env.orch,
        "proj-orch",
        {"type": "status", "id": "st", "ref": "r1", "state": "refused", "detail": "no"},
        now=CREATED,
    )
    ws = Waiters()
    ws.add(env.waiter(follow=True))
    events = {
        result["item"]["id"]: result
        for _, result in env.evaluate(ws, now=CREATED + 10)
        if result["kind"] == "message"
    }
    assert events["from-live"]["created_at"] == CREATED_ISO
    assert events["from-live"]["child_state"] == "running"
    assert events["from-gone"]["child_state"] == "destroyed"
    assert "child_state" not in events["from-broker"]
    assert "child_state" not in events["st"]
    assert events["st"]["created_at"] == CREATED_ISO


@pytest.mark.parametrize("running,done,state", [(False, False, "stopped"), (True, True, "done")])
def test_follower_reports_a_stopped_or_finished_sender(env: Env, running, done, state) -> None:
    child = env.memory.children["proj-orch"].children[0]
    child["running"], child["done"] = running, done
    env.put("m", kind="blocked", frm="kid", at=CREATED)
    ws = Waiters()
    ws.add(env.waiter(follow=True))
    [event] = [r for _, r in env.evaluate(ws, now=CREATED + 10) if r["kind"] == "message"]
    assert event["child_state"] == state


def test_child_follower_events_name_no_child_state(env: Env) -> None:
    env.store.insert_item(
        env.kid, "proj-kid", {"type": "message", "id": "m", "from": "orch"}, now=CREATED
    )
    ws = Waiters()
    ws.add(env.waiter(uuid=env.kid, follow=True))
    [(_, event)] = env.evaluate(ws, now=CREATED + 10)
    assert event["created_at"] == CREATED_ISO and "child_state" not in event


def test_follower_does_not_call_a_sender_newer_than_the_view_destroyed(env: Env) -> None:
    # A new child's message stored after the children view was last observed.
    env.put("from-new", kind="note", frm="fix-9", at=CREATED + 20)
    ws = Waiters()
    ws.add(env.waiter(follow=True))
    view = env.memory.children["proj-orch"]
    env.memory.children["proj-orch"] = broker_state.ChildrenView(CREATED + 10, view.children)
    events = ws.evaluate(env.memory, env.store, now=CREATED + 30, mono=0.0)
    [event] = [r for _, r in events if r["kind"] == "message"]
    assert "child_state" not in event


def _follow_events(env: Env, now: float) -> dict[str, dict[str, object]]:
    ws = Waiters()
    ws.add(env.waiter(follow=True))
    return {
        str(result["item"]["id"]): result  # type: ignore[index]
        for _, result in env.evaluate(ws, now=now)
        if result["kind"] == "message"
    }


def test_a_released_child_is_never_announced_as_destroyed(env: Env) -> None:
    # Adoption released `kid` (SPAWNED_BY unset): it left the children view but
    # still exists. Only a destroy the broker recorded may claim `destroyed`.
    env.put("from-released", kind="question", frm="kid", at=CREATED)
    env.memory.children["proj-orch"] = broker_state.ChildrenView(CREATED + 10, [])
    events = _follow_events(env, CREATED + 20)
    assert "child_state" not in events["from-released"]


def test_a_reused_name_does_not_make_the_destroyed_childs_notice_live(env: Env) -> None:
    # The old `kid` was destroyed at +5; a new `kid` (in the view, running) wrote later.
    env.put("old-kid", kind="blocked", frm="kid", at=CREATED)
    idle_cleanup.record_destroyed(env.store, env.orch, "kid", at=CREATED + 5)
    env.put("new-kid", kind="note", frm="kid", at=CREATED + 8)
    events = _follow_events(env, CREATED + 20)
    assert events["old-kid"]["child_state"] == "destroyed"
    assert events["new-kid"]["child_state"] == "running"


def test_destroyed_record_is_per_orchestrator(env: Env) -> None:
    env.put("m", kind="blocked", frm="feat-192", at=CREATED)
    idle_cleanup.record_destroyed(env.store, "another-orch", "feat-192", at=CREATED + 5)
    assert "child_state" not in _follow_events(env, CREATED + 20)["m"]
