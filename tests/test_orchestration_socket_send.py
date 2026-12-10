from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING

import pytest

from jailbee.orchestration import (
    broker_replies,
    broker_state,
    finishing,
    outbox,
    socket_ops,
    wire,
)
from jailbee.orchestration.actions import Outcome
from jailbee.orchestration.store import BrokerStore
from tests.test_orchestration_broker import NOW, Rig, _child, _orch

if TYPE_CHECKING:
    from pathlib import Path

    from jailbee.orchestration.actions import ActionContext


def _message(mid: str = "m1", kind: str = "note") -> dict[str, object]:
    return {"version": 1, "id": mid, "type": "message", "kind": kind, "body": "hello"}


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    return Rig(tmp_path, monkeypatch)


class Env:
    def __init__(self, rig: Rig) -> None:
        self.rig = rig
        rig.incus.list_containers.return_value = [_orch(), _child()]
        rig.dispatch.return_value = Outcome("done", "delivered")
        self.memory = broker_state.BrokerMemory()
        rig.tick(self.memory)
        rig.deliver.reset_mock()
        rig.dispatch.reset_mock()
        self.store = BrokerStore(rig.root / "broker.db")

    @property
    def ctx(self) -> ActionContext:
        return next(c for c in self.memory.contexts.values() if c.sender.full == "proj-kid")

    def send(self, manifest: object, body: object = None, wait: bool = False) -> dict[str, object]:
        return socket_ops.handle_send(
            self.ctx,
            self.memory,
            self.store,
            manifest=manifest,
            body=body,
            wait=wait,
            is_connected=lambda: True,
        )


@pytest.fixture
def env(rig: Rig) -> Env:
    return Env(rig)


@pytest.mark.parametrize("resume", [False, True])
def test_children_reports_context_from_shared_state(
    rig: Rig, resume: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import timedelta

    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.dashboard.model import RepoGroup
    from jailbee.lifecycle import ContainerInfo
    from jailbee.orchestration import manifests
    from jailbee.state_service.protocol import Snapshot

    _checkpoint_policy(rig, action="off")
    monkeypatch.setattr(manifests, "time", type("Clock", (), {"time": NOW.timestamp}))
    child = _child()
    child["config"]["volatile.uuid"] = "kid-uuid"
    child["last_used_at"] = (NOW - timedelta(minutes=3)).isoformat()
    rig.incus.list_containers.return_value = [_orch(), child]
    row = ContainerInfo("proj-kid", "Running", None, None, None, uuid="kid-uuid")
    mark = SessionMark("busy", None, None, context_tokens=180_000, context_window=200_000)
    observed = (AgentSummary("claude", "busy", None, None, 1, sessions=(mark,)),)
    row.agent_status = observed
    groups = [RepoGroup("proj", str(rig.root), None, [row])]
    sample = Snapshot(1, NOW - timedelta(seconds=2), True, groups)
    memory = broker_state.BrokerMemory()
    memory.child_contexts.snapshot = lambda: sample

    def collect():
        rig.tick(memory)
        orch = next(key for key, ctx in memory.contexts.items() if ctx.sender.full == "proj-orch")
        return socket_ops.handle_children(memory, rig.store, orch)["children"][0].get("context")

    high = {"tokens": 180_000, "window": 200_000, "level": "high"}
    unknown = {"tokens": None, "window": None, "level": None}
    assert collect() == high

    row.agent_status = ()
    child["config"]["user.jailbee.orchestration.state"] = "done"
    assert collect() == high  # the previous sample survives the agent's exit after done

    row.uuid = "different-instance"
    child["config"].pop("user.jailbee.orchestration.state")
    assert collect() == unknown

    row.uuid = "kid-uuid"
    row.agent_status = observed
    sample = Snapshot(2, NOW - timedelta(minutes=4), True, groups)
    assert collect() == unknown

    sample = Snapshot(3, NOW - timedelta(seconds=2), True, groups)
    assert collect() == high
    orch = next(ctx for ctx in memory.contexts.values() if ctx.sender.full == "proj-orch")
    memory.waiters.add(socket_ops.Waiter(orch.sender.key, 1, None, 0, 0, None, follow=True))

    def alerts():
        return [
            event
            for _, event in memory.waiters.evaluate(memory, rig.store, now=time.time(), mono=0)
            if isinstance(event, dict) and event.get("kind") == "high-context"
        ]

    assert len(alerts()) == 1
    rig.dispatch.return_value = Outcome("started", "agent restarting")
    reply = socket_ops.handle_send(
        orch,
        memory,
        rig.store,
        manifest={
            "version": 1,
            "id": "restart-1",
            "type": "restart",
            "child": "kid",
            "agent_only": True,
            "prompt": "Continue from the ticket.",
            **({"resume": "last"} if resume else {}),
        },
        body=None,
        wait=False,
        is_connected=lambda: True,
    )
    assert reply["state"] == "started"
    assert collect() == unknown  # the old snapshot predates the agent-only restart
    sample = Snapshot(4, NOW, True, groups)
    assert collect() == high
    assert len(alerts()) == (0 if resume else 1)


@pytest.mark.parametrize("configured", [False, True])
def test_child_context_rearms_while_follower_is_disconnected(
    rig: Rig, configured: bool, tmp_path: Path
) -> None:
    from datetime import timedelta

    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.dashboard.model import RepoGroup
    from jailbee.global_config import load_global_config
    from jailbee.lifecycle import ContainerInfo
    from jailbee.state_service.protocol import Snapshot

    _checkpoint_policy(rig, action="off")
    child = _child()
    child["config"]["volatile.uuid"] = "kid-uuid"
    rig.incus.list_containers.return_value = [_orch(), child]
    row = ContainerInfo("proj-kid", "Running", None, None, None, uuid="kid-uuid")
    groups = [RepoGroup("proj", str(rig.root), None, [row])]
    path = tmp_path / "global.yaml"
    if configured:
        path.write_text("context_levels: [{model: 'claude-opus-*', warn: 50k, high: 100k}]\n")
    config, _ = load_global_config(path)
    memory = broker_state.BrokerMemory()
    memory.child_contexts.snapshot = lambda: Snapshot(
        1, NOW - timedelta(seconds=2), True, groups, context_levels=tuple(config.context_levels)
    )

    def observe(tokens: int) -> None:
        mark = SessionMark(
            "busy", context_tokens=tokens, context_window=200_000, model="claude-opus-5-5"
        )
        row.agent_status = (AgentSummary("claude", "busy", None, None, 1, sessions=(mark,)),)
        rig.tick(memory)

    def follow(conn_id: int) -> None:
        memory.waiters.add(socket_ops.Waiter("proj-orch", conn_id, None, 0, 0, None, follow=True))

    def events():
        return [
            event
            for _, event in memory.waiters.evaluate(memory, rig.store, now=time.time(), mono=0)
        ]

    threshold = 100_000 if configured else 180_000
    high = {
        "kind": "high-context",
        "child": "kid",
        "context": {"tokens": threshold, "window": 200_000, "level": "high"},
    }
    follow(1)
    observe(threshold - 1)
    assert events() == []
    observe(threshold)
    assert events() == [high]
    memory.waiters.drop("proj-orch", 1)
    observe(10_000)
    observe(threshold)
    follow(2)
    assert events() == [high]
    assert events() == []


class ContextWatch:
    def __init__(self, rig: Rig) -> None:
        from jailbee.dashboard.model import RepoGroup
        from jailbee.lifecycle import ContainerInfo

        self.rig = rig
        self.orch = _orch()
        self.orch["config"]["volatile.uuid"] = "orch-uuid"
        self.child = _child()
        self.child["config"]["volatile.uuid"] = "kid-uuid"
        rig.incus.list_containers.return_value = [self.orch, self.child]
        self.row = ContainerInfo("proj-kid", "Running", None, None, None, uuid="kid-uuid")
        self.groups = [RepoGroup("proj", str(rig.root), None, [self.row])]
        self.mono = 100.0
        rig.memory.clock = lambda: self.mono

    def observe(self, tokens: int | None) -> None:
        from datetime import timedelta

        from jailbee.agent_status import AgentSummary, SessionMark
        from jailbee.state_service.protocol import Snapshot

        mark = SessionMark("busy", None, None, context_tokens=tokens, context_window=200_000)
        self.row.agent_status = (
            (AgentSummary("claude", "busy", None, None, 1, sessions=(mark,)),)
            if tokens is not None
            else ()
        )
        self.rig.memory.child_contexts.snapshot = lambda: Snapshot(
            1, NOW - timedelta(seconds=2), True, self.groups
        )
        self.rig.tick()

    def follow(self) -> None:
        self.rig.memory.waiters.add(
            socket_ops.Waiter("orch-uuid", 1, None, 0, 0, None, follow=True)
        )

    def events(self) -> list[dict[str, object]]:
        return [
            event
            for _, event in self.rig.memory.waiters.evaluate(
                self.rig.memory, self.rig.store, now=time.time(), mono=self.mono
            )
            if isinstance(event, dict)
        ]

    def alerts(self) -> list[dict[str, object]]:
        return [row.item for row in self.rig.store.history("kid-uuid") if row.from_name == "broker"]


def _checkpoint_policy(rig: Rig, **values: object) -> None:
    from jailbee.config.models_orchestration import OrchestrationView, RepoOrchestration

    cfg = rig.cfg.model_copy()
    cfg._orchestration_view = OrchestrationView(
        repo=RepoOrchestration.model_validate({"checkpoint": values})
    )
    rig.configs.return_value = {"proj": cfg}


@pytest.mark.parametrize("action", ["none", "compact", "fresh", "off"])
def test_child_context_alert_is_independent_of_follower_and_rearms(rig: Rig, action: str) -> None:
    _checkpoint_policy(rig, action=action)
    watch = ContextWatch(rig)
    watch.observe(140_000)
    assert watch.alerts() == []
    watch.observe(180_000)
    expected_kind = "high-context" if action == "off" else "checkpoint-requested"
    expected_count = 0 if action == "off" else 1
    assert len(watch.alerts()) == expected_count  # Before the orchestrator connects.
    if action != "off":
        (alert,) = watch.alerts()
        for part in ("high", "180,000", "200,000", action, "clean boundary", "--kind checkpoint"):
            assert part in str(alert["body"])
    watch.follow()
    (event,) = watch.events()
    assert event["kind"] == expected_kind
    assert event["child"] == "kid"
    watch.observe(None)
    watch.observe(180_000)
    assert watch.events() == []
    assert len(watch.alerts()) == expected_count

    watch.observe(140_000)
    watch.observe(180_000)
    assert [event["kind"] for event in watch.events()] == [expected_kind]
    assert len(watch.alerts()) == 2 * expected_count


def test_checkpoint_overdue_only_after_timeout_and_never_acts(rig: Rig) -> None:
    from jailbee.orchestration import labels

    _checkpoint_policy(rig, action="compact", timeout="45s")
    watch = ContextWatch(rig)
    watch.child["config"][labels.ON_DONE] = labels.ON_DONE_DESTROY
    watch.follow()
    watch.observe(180_000)
    assert [event["kind"] for event in watch.events()] == ["checkpoint-requested"]
    watch.mono += 44
    watch.observe(None)  # A missing sample neither rearms nor pauses the timeout.
    assert watch.events() == []
    watch.mono += 1
    watch.observe(140_000)  # A measured drop rearms, but is not a checkpoint reply.
    assert watch.events() == [{"kind": "checkpoint-overdue", "child": "kid", "action": "compact"}]
    watch.mono += 45
    watch.observe(140_000)
    assert watch.events() == []
    assert len(watch.alerts()) == 1
    rig.dispatch.assert_not_called()
    rig.incus.start.assert_not_called()
    rig.incus.exec_with_input.assert_not_called()
    rig.incus.stop.assert_not_called()
    rig.incus.delete.assert_not_called()


def test_child_checkpoint_reaches_history_and_cancels_timeout_without_done(rig: Rig) -> None:
    from jailbee.orchestration import actions, labels

    _checkpoint_policy(rig, action="none", timeout="45s")
    rig.dispatch.side_effect = actions.dispatch
    watch = ContextWatch(rig)
    watch.child["config"][labels.ON_DONE] = labels.ON_DONE_DESTROY
    watch.follow()
    watch.observe(180_000)
    assert [event["kind"] for event in watch.events()] == ["checkpoint-requested"]

    def send_checkpoint(mid: str, body: str) -> dict[str, object]:
        return socket_ops.handle_send(
            rig.memory.contexts["kid-uuid"],
            rig.memory,
            rig.store,
            manifest={**_message(mid, kind="checkpoint"), "body": body},
            body=None,
            wait=True,
            is_connected=lambda: True,
        )

    refused = send_checkpoint("missing-text", "  \n")
    assert refused["state"] == "refused"
    assert "checkpoint text" in str(refused["detail"])
    assert watch.events() == []

    body = "Parser implemented.\nResume with its edge-case tests."
    assert send_checkpoint("checkpoint-1", body)["state"] == "done"  # Delivery status only.
    (event,) = watch.events()
    assert event["kind"] == "message"
    assert event["child_state"] == "running"
    item = event["item"]
    assert isinstance(item, dict)
    assert (item["from"], item["kind"], item["body"]) == ("kid", "checkpoint", body)
    (stored,) = rig.store.history("orch-uuid")
    assert stored.item == item

    watch.mono += 45
    watch.observe(180_000)
    assert watch.events() == []
    assert len(watch.alerts()) == 1
    assert "proj-kid" in {row["name"] for row in rig.incus.list_containers.return_value}
    assert not any(
        c.args[:2] == ("proj-kid", labels.STATE) for c in rig.incus.config_set.call_args_list
    )
    rig.incus.delete.assert_not_called()


def test_checkpoint_fresh_restarts_agent_with_verbatim_note(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.orchestration import actions, labels
    from jailbee.orchestration.grant import Grant

    _checkpoint_policy(rig, action="fresh")
    rig.dispatch.side_effect = actions.dispatch
    watch = ContextWatch(rig)
    watch.orch["config"][labels.GRANT] = Grant.model_validate(
        {"max_running_children": 2, "operations": ["message", "spawn", "restart"]}
    ).to_label()
    watch.child["config"]["user.jailbee.branch"] = "feature/test"
    calls: list[object] = []
    monkeypatch.setattr(
        actions,
        "handle_restart",
        lambda ctx, manifest: calls.append(manifest) or Outcome("started", "restarted"),
    )
    watch.follow()
    watch.observe(180_000)
    watch.events()
    body = "First line.\nResume «exactly» here."
    socket_ops.handle_send(
        rig.memory.contexts["kid-uuid"],
        rig.memory,
        rig.store,
        manifest={**_message("checkpoint-1", kind="checkpoint"), "body": body},
        body=None,
        wait=True,
        is_connected=lambda: True,
    )
    assert len(calls) == 1
    manifest = calls[0]
    assert isinstance(manifest, actions.RestartManifest)
    assert manifest.agent_only and manifest.resume is None
    assert (
        manifest.prompt == "Continuing on branch feature/test after a context checkpoint. "
        f"Your checkpoint note: «{body}». Resume from there."
    )
    assert any(
        e.get("kind") == "checkpoint-applied" and e.get("action") == "fresh" for e in watch.events()
    )


def test_checkpoint_uses_live_grant_and_reports_refusal(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.orchestration import actions, labels
    from jailbee.orchestration.grant import Grant

    _checkpoint_policy(rig, action="fresh")
    rig.dispatch.side_effect = actions.dispatch
    watch = ContextWatch(rig)
    watch.orch["config"][labels.GRANT] = Grant.model_validate(
        {"max_running_children": 2, "operations": ["message", "spawn", "restart"]}
    ).to_label()
    calls: list[object] = []
    monkeypatch.setattr(
        actions,
        "handle_restart",
        lambda ctx, manifest: calls.append(manifest) or Outcome("refused", "agent busy"),
    )
    watch.follow()
    watch.observe(180_000)
    watch.events()
    # The inventory still has restart; revoke it only in the live Incus read.
    original = rig.incus.config_get_checked.side_effect
    rig.incus.config_get_checked.side_effect = lambda full, key: (
        _orch()["config"][labels.GRANT]
        if full == "proj-orch" and key == labels.GRANT
        else original(full, key)
    )
    socket_ops.handle_send(
        rig.memory.contexts["kid-uuid"],
        rig.memory,
        rig.store,
        manifest=_message("cp1", kind="checkpoint"),
        body=None,
        wait=True,
        is_connected=lambda: True,
    )
    assert calls == []
    assert any(
        e.get("kind") == "checkpoint-applied"
        and e.get("action") == "none"
        and e.get("outcome") == "degraded"
        for e in watch.events()
    )

    rig.incus.config_get_checked.side_effect = original
    watch.observe(140_000)
    watch.observe(180_000)
    watch.events()
    socket_ops.handle_send(
        rig.memory.contexts["kid-uuid"],
        rig.memory,
        rig.store,
        manifest=_message("cp2", kind="checkpoint"),
        body=None,
        wait=True,
        is_connected=lambda: True,
    )
    assert len(calls) == 1
    assert any(
        e.get("kind") == "checkpoint-applied"
        and e.get("outcome") == "refused"
        and e.get("detail") == "agent busy"
        for e in watch.events()
    )


def test_checkpoint_runs_guarded_restart_path(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    from jailbee import initial_prompt
    from jailbee.orchestration import actions, agent_session, agent_watch, labels
    from jailbee.orchestration.grant import Grant

    monkeypatch.setattr(initial_prompt, "prompt_problem", lambda *a: None)
    _checkpoint_policy(rig, action="fresh")
    rig.dispatch.side_effect = actions.dispatch
    watch = ContextWatch(rig)
    watch.orch["config"][labels.GRANT] = Grant.model_validate(
        {"max_running_children": 2, "operations": ["message", "spawn", "restart"]}
    ).to_label()
    watch.child["config"]["user.jailbee.branch"] = "feature/test"
    monkeypatch.setattr(actions, "live_job_kind", lambda name: None)
    monkeypatch.setattr(
        agent_watch, "probe", lambda *a, **k: agent_watch.AgentStatus(False, "claude", rc=0)
    )
    launches: list[tuple[tuple[object, ...], dict[str, object]]] = []
    monkeypatch.setattr(agent_session, "relaunch", lambda *a, **k: launches.append((a, k)))
    watch.observe(180_000)
    socket_ops.handle_send(
        rig.memory.contexts["kid-uuid"],
        rig.memory,
        rig.store,
        manifest={**_message("cp", kind="checkpoint"), "body": "progress"},
        body=None,
        wait=True,
        is_connected=lambda: True,
    )
    watch.observe(180_000)  # The old sample must not rearm the restarted run.
    assert len(watch.alerts()) == 1
    watch.follow()
    events = watch.events()
    assert any(
        e.get("kind") == "checkpoint-applied" and e.get("outcome") == "started" for e in events
    )
    assert len(launches) == 1, str(events)
    args, kwargs = launches[0]
    assert "You are a child container" in args[3]
    assert (
        "Continuing on branch feature/test after a context checkpoint. "
        "Your checkpoint note: «progress». Resume from there." in args[3]
    )
    assert kwargs["resume"] is None


@pytest.mark.parametrize("running, done", [(False, False), (True, True)])
def test_checkpoint_ignores_stopped_and_done_children(rig: Rig, running: bool, done: bool) -> None:
    from jailbee.orchestration import labels

    watch = ContextWatch(rig)
    if not running:
        watch.child["status"] = "Stopped"
    if done:
        watch.child["config"][labels.STATE] = labels.STATE_DONE
    watch.follow()
    watch.observe(180_000)
    assert watch.alerts() == []
    assert watch.events() == []


def test_tick_fills_contexts_and_children(rig: Rig) -> None:
    rig.incus.list_containers.return_value = [_orch(), _child()]
    memory = broker_state.BrokerMemory()
    rig.tick(memory)
    assert {c.sender.full for c in memory.contexts.values()} == {"proj-orch", "proj-kid"}
    assert set(memory.contexts) == {c.sender.key for c in memory.contexts.values()}
    view = memory.children["proj-orch"]
    assert [c["name"] for c in view.children] == ["kid"]
    assert view.observed_at > 0
    rig.incus.list_containers.return_value = [_orch()]
    rig.tick(memory)
    assert {c.sender.full for c in memory.contexts.values()} == {"proj-orch"}
    rig.incus.list_containers.return_value = []
    rig.tick(memory)
    assert memory.contexts == {} and memory.children == {}


@pytest.mark.parametrize("listed", [False, True])
def test_message_during_spawn_returns_a_recorded_refusal(
    rig: Rig, listed: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.orchestration import actions, watch

    child = _child()
    child["config"]["volatile.uuid"] = "kid-uuid"
    rig.incus.list_containers.return_value = [_orch(), *([child] if listed else [])]
    memory = broker_state.BrokerMemory()
    rig.tick(memory)
    ctx = next(c for c in memory.contexts.values() if c.sender.full == "proj-orch")
    watch.register(
        rig.root,
        ctx.sender.full,
        watch.WatchEntry("spawn-1", "proj-kid", "spawn", ctx.now.isoformat(), supervise=True),
    )
    rig.dispatch.side_effect = actions.dispatch
    delivery = rig.deliver
    monkeypatch.setattr("jailbee.orchestration.messages.deliver", delivery)
    delivery.reset_mock()
    store = BrokerStore(rig.root / "broker.db")

    def send(context: ActionContext, mid: str) -> dict[str, object]:
        return socket_ops.handle_send(
            context,
            memory,
            store,
            manifest={**_message(mid), "to": "kid"},
            body=None,
            wait=True,
            is_connected=lambda: True,
        )

    item = send(ctx, "early-1")
    assert item["state"] == "refused"
    assert item["detail"] == (
        "child `kid` is still being created; message was not queued; retry after creation finishes"
    )
    assert store.lookup_request(ctx.sender.key, "early-1").item == item
    assert store.unacked(ctx.sender.key) == []
    delivery.assert_not_called()

    # The same ref is final even after readiness; retry with a fresh id.
    watch.register(
        rig.root,
        ctx.sender.full,
        watch.WatchEntry(
            "spawn-1",
            "proj-kid",
            "spawn",
            ctx.now.isoformat(),
            supervise=True,
            confirmed=True,
        ),
    )
    assert send(ctx, "early-1") == item
    rig.incus.list_containers.return_value = [_orch(), child]
    rig.tick(memory)
    ready = next(c for c in memory.contexts.values() if c.sender.full == "proj-orch")
    delivery.return_value = "delivered"
    assert send(ready, "ready-1")["state"] == "done"
    delivery.assert_called_once()


def test_valid_message_dispatches_once_and_returns_done(env: Env) -> None:
    item = env.send(_message())
    env.rig.dispatch.assert_called_once()
    assert item["type"] == "status" and item["ref"] == "m1" and item["state"] == "done"
    env.rig.deliver.assert_not_called()


def test_resend_returns_recorded_status_without_dispatching(env: Env) -> None:
    first = env.send(_message())
    again = env.send(_message())
    assert again == first
    env.rig.dispatch.assert_called_once()
    assert len(env.store.history(env.ctx.sender.key)) == 1


def test_invalid_manifest_is_refused_synchronously(env: Env) -> None:
    item = env.send({"version": 1, "id": "bad1", "type": "message"})
    assert item["state"] == "refused" and item["ref"] == "bad1"
    env.rig.dispatch.assert_not_called()
    assert env.send({"version": 1, "id": "bad1", "type": "message"}) == item


@pytest.mark.parametrize("wait", [True, False])
def test_wait_controls_acked(env: Env, wait: bool) -> None:
    item = env.send(_message(), wait=wait)
    unacked = [i.id for i in env.store.unacked(env.ctx.sender.key)]
    assert (item["id"] in unacked) is (not wait)
    assert env.store.get(env.ctx.sender.key, str(item["id"])) is not None


def test_recorded_item_is_the_returned_item(env: Env) -> None:
    item = env.send(_message())
    recorded = env.store.lookup_request(env.ctx.sender.key, "m1")
    assert recorded is not None and recorded.item == item


@pytest.mark.parametrize(
    ("manifest", "body"),
    [
        ("nope", None),
        ({"version": 1}, None),
        ({"id": 5}, None),
        ({"id": "a/b"}, None),
        ({"id": ""}, None),
        ({"id": "ok"}, 5),
    ],
)
def test_bad_request_raises(env: Env, manifest: object, body: object) -> None:
    with pytest.raises(wire.WireError) as exc:
        env.send(manifest, body)
    assert exc.value.code == wire.BAD_REQUEST


def test_body_is_supplied_to_the_manifest(env: Env) -> None:
    manifest = {"version": 1, "id": "m2", "type": "message", "body_file": "m2.md"}
    item = env.send(manifest, body="from file")
    assert item["state"] == "done"
    assert env.rig.dispatch.call_args.args[1].body == "from file"


def test_done_message_writes_reply_path_then_clears_it(env: Env) -> None:
    item = env.send(_message("d1", kind="done"))
    assert item["state"] == "done"
    # reply delivered, so the durable gate is gone again, like the file path.
    assert not finishing.reply_path(env.ctx, env.ctx.sender).exists()


def test_done_reply_path_is_written_before_the_reply(env: Env, monkeypatch) -> None:
    seen: list[dict[str, object]] = []
    real = socket_ops.deliver

    def deliver(*args, **kwargs):
        seen.append(json.loads(finishing.reply_path(env.ctx, env.ctx.sender).read_text()))
        return real(*args, **kwargs)

    monkeypatch.setattr(socket_ops, "deliver", deliver)
    env.send(_message("d2", kind="done"))
    assert seen == [{"ref": "d2", "state": "done", "detail": "delivered"}]


def test_accepted_publish_without_a_row_is_a_duplicate(env: Env, monkeypatch) -> None:
    monkeypatch.setattr("jailbee.orchestration.publishing.was_accepted", lambda ctx, ref: True)
    with pytest.raises(wire.WireError) as exc:
        env.send(_message("p1"))
    assert exc.value.code == wire.DUPLICATE
    assert "request p1 was already handled" in exc.value.detail
    env.rig.dispatch.assert_not_called()


def test_recorded_row_without_an_item_is_a_duplicate(env: Env) -> None:
    env.store.record_request(
        env.ctx.sender.key, "p2", digest=None, state="ignored", detail="", item=None, now=1.0
    )
    with pytest.raises(wire.WireError) as exc:
        env.send(_message("p2"))
    assert exc.value.code == wire.DUPLICATE
    env.rig.dispatch.assert_not_called()


@pytest.mark.parametrize("wait", [True, False])
def test_recorded_item_is_inserted_idempotently(env: Env, wait: bool) -> None:
    # A crash between the journal and the insert left the row without the item.
    item = {"version": 1, "id": "s-1", "type": "status", "ref": "r1", "state": "done"}
    key = env.ctx.sender.key
    env.store.record_request(key, "r1", digest=None, state="done", detail="", item=item, now=1.0)
    assert env.send(_message("r1"), wait=wait) == item
    row = env.store.get(key, "s-1")
    assert row is not None and (row.acked_at is not None) is wait
    assert env.send(_message("r1"), wait=wait) == item
    assert len(env.store.history(key)) == 1
    env.rig.dispatch.assert_not_called()


def test_a_failing_reply_path_cleanup_does_not_fail_the_send(env: Env, monkeypatch) -> None:
    def boom(ctx: object, ref: str) -> None:
        raise OSError("read-only")

    monkeypatch.setattr(broker_replies, "clear_reply_path", boom)
    item = env.send(_message("d3", kind="done"))
    assert item["state"] == "done"
    assert env.store.get(env.ctx.sender.key, str(item["id"])) is not None


def test_handlers_see_the_time_of_handling(env: Env) -> None:
    env.send(_message("t1"))
    seen = env.rig.dispatch.call_args.args[0].now
    assert seen != env.ctx.now
    assert abs(seen.timestamp() - time.time()) < 60


def test_a_waiting_resend_marks_the_earlier_unread_status_read(env: Env) -> None:
    """`send` without --wait, then the same id with --wait: printed, so not also unread."""
    item = env.send(_message())
    key = env.ctx.sender.key
    assert [i.id for i in env.store.unacked(key)] == [item["id"]]
    assert env.send(_message(), wait=True) == item
    assert env.store.unacked(key) == []


@pytest.mark.parametrize("wait", [False, True])
def test_synchronous_refusal_is_read_history(env: Env, wait: bool) -> None:
    item = env.send({"version": 1, "id": "bad1", "type": "message"}, wait=wait)
    row = env.store.get(env.ctx.sender.key, str(item["id"]))
    assert row is not None and row.acked_at is not None
    assert env.store.unacked(env.ctx.sender.key) == []


@pytest.mark.parametrize("wait", [False, True])
def test_status_stays_behind_older_pending_delivery(env: Env, wait: bool) -> None:
    from jailbee.orchestration.protocol import inbox_file_name_for
    from jailbee.orchestration.state import pending_dir

    ctx = env.ctx
    directory = pending_dir(ctx.root, ctx.sender.full)
    older = {"version": 1, "id": "older", "type": "message", "kind": "note", "body": "first"}
    outbox.save_pending(
        directory / inbox_file_name_for("older", ctx.now),
        older,
        recipient_uuid=ctx.sender.key,
    )
    item = env.send(_message(), wait=wait)
    assert env.store.history(ctx.sender.key) == []
    assert len(list(directory.iterdir())) == 2
    assert env.send(_message(), wait=True) == item
    assert len(list(directory.iterdir())) == 2
    assert (
        outbox.flush_pending(
            ctx.incus,
            ctx.root,
            ctx.sender.full,
            uid=None,
            recipient_uuid=ctx.sender.key,
        )
        == 2
    )
    history = env.store.history(ctx.sender.key)
    assert [r.id for r in history] == ["older", item["id"]]
    assert history[0].acked_at is None and history[1].acked_at is not None
    env.rig.dispatch.assert_called_once()


def test_waiting_retry_acks_stored_status_despite_later_pending_item(env: Env) -> None:
    from jailbee.orchestration.protocol import inbox_file_name_for
    from jailbee.orchestration.state import pending_dir

    item = env.send(_message())
    ctx = env.ctx
    directory = pending_dir(ctx.root, ctx.sender.full)
    outbox.save_pending(
        directory / inbox_file_name_for("later", ctx.now),
        {"id": "later", "type": "message", "kind": "note"},
        recipient_uuid=ctx.sender.key,
    )
    assert env.send(_message(), wait=True) == item
    assert env.store.unacked(ctx.sender.key) == []
    assert [outbox.load_pending(p).item["id"] for p in directory.iterdir()] == ["later"]
    env.rig.dispatch.assert_called_once()
