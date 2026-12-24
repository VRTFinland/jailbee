from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest

from jailbee.accounts.models import AgentActivity, AgentSession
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
from tests.claude_screens import EMPTY, captured
from tests.test_orchestration_broker import NOW, Rig, _child, _orch
from tests.transcript_turns import Turn, append

if TYPE_CHECKING:
    from jailbee.config.models_orchestration import CheckpointConfig
    from jailbee.context_levels import ContextLevelRule
    from jailbee.orchestration.actions import ActionContext


def _message(mid: str = "m1", kind: str = "note") -> dict[str, object]:
    return {"version": 1, "id": mid, "type": "message", "kind": kind, "body": "hello"}


def _requests(rig: Rig, uuid: str) -> list[str]:
    """Every checkpoint request id the broker's messages told this agent, oldest first."""
    bodies = [str(row.item.get("body")) for row in rig.store.history(uuid)]
    named = [found for body in bodies for found in re.findall(r"--request (ck-[0-9a-f]+)", body)]
    return list(dict.fromkeys(named))


def _checkpoint_message(rig: Rig, uuid: str, mid: str, body: str = "hello") -> dict[str, object]:
    """The reply an agent would send: it names the last request it was told."""
    named = _requests(rig, uuid)
    request = {"request": named[-1]} if named else {}
    return {**_message(mid, kind="checkpoint"), "body": body, **request}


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

    high = {
        "tokens": 180_000,
        "window": 200_000,
        "level": "high",
        "urgency": "pressure",
        "threshold": "90%",
    }
    unknown = dict.fromkeys(("tokens", "window", "level", "urgency", "threshold"))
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
        "context": {
            "tokens": threshold,
            "window": 200_000,
            "level": "high",
            "urgency": "optimize" if configured else "pressure",
            "threshold": "100k tokens" if configured else "90%",
        },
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


def test_high_context_uses_own_child_when_short_names_overlap(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.dashboard.model import RepoGroup
    from jailbee.lifecycle import ContainerInfo
    from jailbee.orchestration import labels
    from jailbee.state_service.protocol import Snapshot

    _checkpoint_policy(rig, action="off")
    other_cfg = rig.configs.return_value["proj"].model_copy(update={"container_prefix": "other"})
    rig.configs.return_value = {**rig.configs.return_value, "other": other_cfg}
    other = _child("other-kid", of="other-orch")
    other["config"][labels.CHECKPOINT] = "compact"
    child = _child()
    child["config"]["volatile.uuid"] = "kid-uuid"
    rig.incus.list_containers.return_value = [other, _orch(), child]
    row = ContainerInfo("proj-kid", "Running", None, None, None, uuid="kid-uuid")
    row.agent_status = (
        AgentSummary(
            "claude",
            "busy",
            None,
            None,
            1,
            sessions=(SessionMark("busy", context_tokens=180_000, context_window=200_000),),
        ),
    )
    groups = [RepoGroup("proj", str(rig.root), None, [row])]
    rig.memory.child_contexts.snapshot = lambda: Snapshot(1, NOW, True, groups)
    rig.tick(now=NOW)
    ctx = next(c for c in rig.memory.contexts.values() if c.sender.full == "proj-orch")
    rig.memory.waiters.add(socket_ops.Waiter(ctx.sender.key, 1, None, 0, 0, None, follow=True))
    events = [
        event
        for _, event in rig.memory.waiters.evaluate(rig.memory, rig.store, now=time.time(), mono=0)
    ]
    assert any(
        event.get("kind") == "high-context" and event.get("child") == "kid" for event in events
    )


SESSION = "00000001-0000-4000-8000-000000000001"


def recorded_session(agent: str = "claude") -> AgentSession:
    return AgentSession(agent, 42, 123, "idle", None, NOW, None, SESSION)


def idle_evidence(agent: str = "claude"):
    from jailbee.orchestration import agent_watch

    status = agent_watch.AgentStatus(True, agent, pid=42, proc_start=123)
    return agent_watch.RestartIdleEvidence(
        status, recorded_session(agent), AgentActivity(None, None, background_clear=True)
    )


class ContextWatch:
    def __init__(self, rig: Rig, *, self_target: bool = False) -> None:
        from jailbee.dashboard.model import RepoGroup
        from jailbee.lifecycle import ContainerInfo

        self.rig = rig
        self.target = "proj-orch" if self_target else "proj-kid"
        self.target_uuid = "orch-uuid" if self_target else "kid-uuid"
        self.orch = _orch()
        self.orch["config"]["volatile.uuid"] = "orch-uuid"
        self.child = _child()
        self.child["config"]["volatile.uuid"] = "kid-uuid"
        rig.incus.list_containers.return_value = [self.orch, self.child]
        rig.incus.with_exec_timeout.return_value = rig.incus
        rig.incus.with_deadline.return_value = rig.incus
        self.row = ContainerInfo(self.target, "Running", None, None, None, uuid=self.target_uuid)
        self.groups = [RepoGroup("proj", str(rig.root), None, [self.row])]
        self.mono = 100.0
        rig.memory.clock = lambda: self.mono
        rig.memory.wall = lambda: self.now.timestamp()

    def observe(
        self,
        tokens: int | None,
        *,
        session_id: str | None = SESSION,
        window: int | None = 200_000,
        model: str | None = None,
        rules: tuple[ContextLevelRule, ...] = (),
        age: float = 2,
        state: str = "busy",
        event_at: float | None = None,
        ttl: float | None = None,
    ) -> None:
        from jailbee.agent_status import AgentSummary, SessionMark
        from jailbee.state_service.protocol import Snapshot

        mark = SessionMark(
            state,
            None,
            session_id,
            context_tokens=tokens,
            context_window=window,
            model=model,
            last_event_at=None if event_at is None else NOW + timedelta(seconds=event_at - 100),
            cache_ttl_seconds=ttl,
        )
        self.row.agent_status = (
            (AgentSummary("claude", state, None, None, 1, sessions=(mark,)),)
            if tokens is not None
            else ()
        )
        self.rig.memory.child_contexts.snapshot = lambda: Snapshot(
            1, self.now - timedelta(seconds=age), True, self.groups, context_levels=rules
        )
        self.rig.tick(now=self.now)

    @property
    def now(self) -> datetime:
        return NOW + timedelta(seconds=self.mono - 100)

    def send_checkpoint(self, mid: str, body: str, **fields: object) -> dict[str, object]:
        return socket_ops.handle_send(
            self.rig.memory.contexts[self.target_uuid],
            self.rig.memory,
            self.rig.store,
            manifest={**_checkpoint_message(self.rig, self.target_uuid, mid, body), **fields},
            body=None,
            wait=True,
            is_connected=lambda: True,
        )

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
        return [
            row.item
            for row in self.rig.store.history(self.target_uuid)
            # An item stored as already read is history: nobody is told.
            if row.from_name == "broker" and row.acked_at != row.created_at
        ]


@pytest.mark.parametrize("action", ["none", "compact"])
def test_new_session_rearms_checkpoint(rig: Rig, action: str) -> None:
    _checkpoint_policy(rig, action=action)
    watch = ContextWatch(rig)
    watch.follow()
    watch.observe(180_000)
    assert len(watch.alerts()) == 1
    watch.observe(10_000, session_id="00000002-0000-4000-8000-000000000002")
    watch.observe(180_000, session_id="00000002-0000-4000-8000-000000000002")
    assert len(watch.alerts()) == 2


def _checkpoint_policy(rig: Rig, **values: object) -> None:
    from jailbee.config.models_orchestration import OrchestrationView, RepoOrchestration

    cfg = rig.configs.return_value["proj"].model_copy()
    cfg._orchestration_view = OrchestrationView(
        repo=RepoOrchestration.model_validate({"checkpoint": values})
    )
    rig.configs.return_value = {"proj": cfg}


def _checkpoint_of(rig: Rig) -> CheckpointConfig:
    return rig.configs.return_value["proj"].orchestration_view().repo.checkpoint


@pytest.mark.parametrize("kind", ["spawn", "restart"])
def test_explicit_compact_is_refused_for_unsupported_agent(rig: Rig, kind: str) -> None:
    from jailbee.orchestration import actions, labels
    from jailbee.orchestration.grant import Grant

    rig.dispatch.side_effect = actions.dispatch
    watch = ContextWatch(rig)
    watch.orch["config"][labels.GRANT] = Grant.model_validate(
        {"max_running_children": 2, "operations": ["message", "spawn", "restart"]}
    ).to_label()
    watch.observe(140_000)
    ctx = rig.memory.contexts["orch-uuid"]
    manifest = {
        "version": 1,
        "id": "compact-" + kind,
        "type": kind,
        "checkpoint": "compact",
        "prompt": "continue",
    }
    if kind == "spawn":
        manifest.update(kind="new", branch="feature", rights={"version": 1})
    else:
        watch.child["status"] = "Stopped"
        watch.observe(140_000)
        ctx = rig.memory.contexts["orch-uuid"]
        manifest["child"] = "kid"
    result = socket_ops.handle_send(
        ctx,
        rig.memory,
        rig.store,
        manifest=manifest,
        body=None,
        wait=True,
        is_connected=lambda: True,
    )
    assert result["state"] == "refused"
    assert "compact" in str(result["detail"])
    assert "support" in str(result["detail"])


def test_child_checkpoint_label_overrides_repo_default(rig: Rig) -> None:
    _checkpoint_policy(rig, action="fresh")
    watch = ContextWatch(rig)
    watch.child["config"]["user.jailbee.orchestration.checkpoint"] = "none"
    watch.follow()
    watch.observe(180_000)
    assert "none" in str(watch.alerts()[0]["body"])
    assert watch.events()[0]["action"] == "none"


@pytest.mark.parametrize(
    ("default", "override", "expected"),
    [("fresh", "off", "high-context"), ("off", "none", "checkpoint-requested")],
)
def test_child_checkpoint_off_override_controls_event(
    rig: Rig, default: str, override: str, expected: str
) -> None:
    _checkpoint_policy(rig, action=default)
    watch = ContextWatch(rig)
    watch.child["config"]["user.jailbee.orchestration.checkpoint"] = override
    watch.follow()
    watch.observe(180_000)
    assert [event["kind"] for event in watch.events()] == [expected]
    assert len(watch.alerts()) == (0 if override == "off" else 1)


@pytest.mark.parametrize(
    ("self_target", "override", "child_label", "expected"),
    [
        (False, "none", None, "none"),
        (False, "off", None, None),
        (False, "off", "compact", "compact"),
        (False, None, None, "compact"),
        (True, "none", "off", "none"),
        (True, None, None, "fresh"),
    ],
)
def test_checkpoint_action_uses_live_grant_precedence(
    rig: Rig, self_target: bool, override: str | None, child_label: str | None, expected: str | None
) -> None:
    import json

    from jailbee.orchestration import labels

    _checkpoint_policy(rig, action="compact", self_action="fresh")
    watch = ContextWatch(rig, self_target=self_target)
    watch.observe(140_000)
    grant = json.loads(watch.orch["config"][labels.GRANT])
    grant["checkpoint_self_action" if self_target else "checkpoint_action"] = override
    grant["checkpoint_action" if self_target else "checkpoint_self_action"] = "off"
    grant["operations"] = [*grant["operations"], "restart"]
    watch.orch["config"][labels.GRANT] = json.dumps(grant)
    if child_label is not None:
        watch.child["config"][labels.CHECKPOINT] = child_label
    watch.follow()
    watch.observe(180_000)
    if expected is None:
        assert [event["kind"] for event in watch.events()] == ["high-context"]
        assert watch.alerts() == []
    else:
        assert [
            event.get("action")
            for event in watch.events()
            if event.get("kind") == "checkpoint-requested"
        ] == [expected]
        assert f"Effective follow-up action: {expected}." in str(watch.alerts()[0]["body"])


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
        for part in ("90%", "180,000", "200,000", "clean boundary", "--kind checkpoint"):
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
    assert watch.events() == [
        {"kind": "checkpoint-overdue", "child": "kid", "action": "none", "quiet": True}
    ]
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
            manifest=_checkpoint_message(rig, "kid-uuid", mid, body),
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

    _turn_ended(monkeypatch)
    _checkpoint_policy(rig, action="fresh")
    monkeypatch.setattr("jailbee.agent_input.live_sessions", lambda *args: [recorded_session()])
    rig.dispatch.side_effect = actions.dispatch
    watch = ContextWatch(rig)
    watch.orch["config"][labels.GRANT] = Grant.model_validate(
        {"max_running_children": 2, "operations": ["message", "spawn", "restart"]}
    ).to_label()
    watch.child["config"]["user.jailbee.branch"] = "feature/test"
    calls: list[object] = []
    monkeypatch.setattr(
        actions,
        "checkpoint_restart",
        lambda ctx, manifest, session_id, **kwargs: (
            calls.append(manifest) or Outcome("started", "restarted")
        ),
    )
    watch.follow()
    watch.observe(180_000)
    watch.events()
    body = "First line.\nResume «exactly» here."
    socket_ops.handle_send(
        rig.memory.contexts["kid-uuid"],
        rig.memory,
        rig.store,
        manifest=_checkpoint_message(rig, "kid-uuid", "checkpoint-1", body),
        body=None,
        wait=True,
        is_connected=lambda: True,
    )
    assert calls == []  # The acknowledgement must reach the still-running child first.
    watch.observe(180_000)
    assert len(calls) == 1
    manifest = calls[0]
    assert isinstance(manifest, actions.RestartManifest)
    assert manifest.agent_only and manifest.resume is None
    assert (
        manifest.prompt == "Continuing on branch feature/test after a context checkpoint. "
        f"Your checkpoint text: «{body}». Resume from there."
    )
    assert any(
        e.get("kind") == "checkpoint-applied" and e.get("action") == "fresh" for e in watch.events()
    )


def test_checkpoint_uses_live_grant_and_reports_refusal(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.orchestration import actions, labels
    from jailbee.orchestration.grant import Grant

    _turn_ended(monkeypatch)
    _checkpoint_policy(rig, action="fresh")
    monkeypatch.setattr("jailbee.agent_input.live_sessions", lambda *args: [recorded_session()])
    rig.dispatch.side_effect = actions.dispatch
    watch = ContextWatch(rig)
    watch.orch["config"][labels.GRANT] = Grant.model_validate(
        {"max_running_children": 2, "operations": ["message", "spawn", "restart"]}
    ).to_label()
    calls: list[object] = []
    monkeypatch.setattr(
        actions,
        "checkpoint_restart",
        lambda ctx, manifest, session_id, **kwargs: (
            calls.append(manifest) or Outcome("refused", "agent busy")
        ),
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
    reply = socket_ops.handle_send(
        rig.memory.contexts["kid-uuid"],
        rig.memory,
        rig.store,
        manifest=_checkpoint_message(rig, "kid-uuid", "cp1"),
        body=None,
        wait=True,
        is_connected=lambda: True,
    )
    reason = "restart is not in the current grant"
    assert reply["state"] == "refused" and reason in str(reply["detail"])
    watch.observe(180_000)
    assert calls == []
    (event,) = [e for e in watch.events() if e.get("kind") == "checkpoint-applied"]
    assert (event["outcome"], event["detail"]) == ("degraded", reason)

    rig.incus.config_get_checked.side_effect = original
    watch.mono += 5  # Only a reading from after the refusal shows a drop.
    watch.observe(140_000)
    watch.observe(180_000)
    watch.events()
    socket_ops.handle_send(
        rig.memory.contexts["kid-uuid"],
        rig.memory,
        rig.store,
        manifest=_checkpoint_message(rig, "kid-uuid", "cp2"),
        body=None,
        wait=True,
        is_connected=lambda: True,
    )
    watch.observe(180_000)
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
    _turn_ended(monkeypatch)
    _checkpoint_policy(rig, action="fresh")
    monkeypatch.setattr("jailbee.agent_input.live_sessions", lambda *args: [recorded_session()])
    rig.dispatch.side_effect = actions.dispatch
    watch = ContextWatch(rig)
    watch.orch["config"][labels.GRANT] = Grant.model_validate(
        {"max_running_children": 2, "operations": ["message", "spawn", "restart"]}
    ).to_label()
    watch.child["config"]["user.jailbee.branch"] = "feature/test"
    monkeypatch.setattr(actions, "live_job_kind", lambda name: None)
    monkeypatch.setattr(agent_watch, "probe", lambda *a, **k: idle_evidence().status)
    monkeypatch.setattr(agent_watch, "restart_idle_evidence", lambda *a, **k: idle_evidence())
    launches: list[tuple[tuple[object, ...], dict[str, object]]] = []
    monkeypatch.setattr(agent_session, "relaunch", lambda *a, **k: launches.append((a, k)))
    watch.observe(180_000)
    socket_ops.handle_send(
        rig.memory.contexts["kid-uuid"],
        rig.memory,
        rig.store,
        manifest=_checkpoint_message(rig, "kid-uuid", "cp", "progress"),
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
        "Your checkpoint text: «progress». Resume from there." in args[3]
    )
    assert kwargs["resume"] is None


@pytest.mark.parametrize("action,self_action", [("off", "none"), ("none", "off")])
def test_self_and_child_checkpoint_actions_are_independent(
    rig: Rig, action: str, self_action: str
) -> None:
    from jailbee.orchestration import actions

    _checkpoint_policy(rig, action=action, self_action=self_action)
    watch = ContextWatch(rig)
    rig.dispatch.side_effect = actions.dispatch
    watch.groups[0].containers.append(
        type(watch.row)("proj-orch", "Running", None, None, None, uuid="orch-uuid")
    )
    orch_row = watch.groups[0].containers[-1]
    watch.observe(140_000)
    orch_row.agent_status = watch.row.agent_status
    watch.observe(180_000)
    orch_row.agent_status = watch.row.agent_status
    watch.observe(180_000)
    watch.observe(180_000)
    self_alerts = [row for row in rig.store.history("orch-uuid") if row.from_name == "broker"]
    assert len(self_alerts) == (self_action != "off")
    assert len(watch.alerts()) == (action != "off")
    if self_alerts:
        assert "Effective follow-up action: none." in self_alerts[0].item["body"]
    watch.follow()
    assert {(e["kind"], e["child"]) for e in watch.events() if "child" in e} == (
        {("high-context", "kid"), ("checkpoint-requested", "orch")}
        if self_action == "none"
        else {("checkpoint-requested", "kid")}
    )
    status = socket_ops.handle_send(
        rig.memory.contexts["orch-uuid"],
        rig.memory,
        rig.store,
        manifest=_checkpoint_message(rig, "orch-uuid", "self-note"),
        body=None,
        wait=True,
        is_connected=lambda: True,
    )
    if self_action == "none":
        assert status["state"] == "done" and "checkpoint accepted" in str(status["detail"])
    else:
        assert status["state"] == "refused" and "checkpoint not used" in str(status["detail"])
        watch.events()
    watch.mono += 1801
    watch.observe(180_000)
    assert not any(e.get("child") == "orch" for e in watch.events())
    rig.incus.exec_with_input.assert_not_called()


def test_shared_self_checkpoint_not_used_survives_next_observation(rig: Rig) -> None:
    from jailbee.orchestration import actions

    _checkpoint_policy(rig, self_action="none")
    watch = ContextWatch(rig, self_target=True)
    rig.dispatch.side_effect = actions.dispatch
    watch.observe(180_000)
    rig.memory.shared_uuids.add("orch-uuid")
    result = watch.send_checkpoint("shared-self", "continue")
    assert result["state"] == "refused"
    watch.observe(180_000)
    watch.follow()
    assert any(
        e.get("kind") == "checkpoint-not-used" and e.get("child") == "orch" for e in watch.events()
    )


def _turn_ended(monkeypatch: pytest.MonkeyPatch) -> None:
    """For watches without a transcript; `CompactWatch` writes a real one."""
    from jailbee.accounts.adapters.claude import ClaudeAdapter
    from jailbee.accounts.models import OfferedTurn

    monkeypatch.setattr(ClaudeAdapter, "offered_turn", lambda *a, **k: OfferedTurn("ended"))


COMPACT_FIXTURES = Path(__file__).parent / "fixtures" / "transcripts" / "claude-compact"


class CompactWatch(ContextWatch):
    session_id = "00000001-0000-4000-8000-000000000001"

    def __init__(
        self,
        rig: Rig,
        monkeypatch: pytest.MonkeyPatch,
        *,
        agent: str = "claude",
        self_target: bool = False,
    ):
        from jailbee.accounts.adapters.base import get_adapter
        from jailbee.claude_statusline import window_path
        from jailbee.orchestration import actions, labels
        from jailbee.orchestration.grant import Grant
        from tests.conftest import make_config

        cfg = make_config(rig.root, shared_dir=rig.root / "shared", claude={"enabled": True})
        cfg = cfg.model_copy(update={"container_prefix": "proj"})
        rig.configs.return_value = {"proj": cfg}
        _checkpoint_policy(rig, action="off" if self_target else "compact", timeout="45s")
        super().__init__(rig, self_target=self_target)
        rig.dispatch.side_effect = actions.dispatch
        self.orch["config"][labels.GRANT] = Grant.model_validate(
            {"max_running_children": 2, "operations": ["message", "spawn", "restart"]}
        ).to_label()
        target = self.orch if self_target else self.child
        target["config"]["user.jailbee.branch"] = "feature/test"
        # What the agent's input box shows, by the name of a captured screen.
        self.box = EMPTY
        self.rig.incus.exec.side_effect = self.execute
        self.rig.incus.exec_with_input.side_effect = self.load_buffer
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(rig.root))
        adapter = get_adapter("claude")
        session_dir = adapter.session_home(cfg, self.target) / "sessions"
        session_dir.mkdir(parents=True)
        self.record = session_dir / "42.json"
        project = adapter.config_home(cfg) / "projects" / "-work-test"
        project.mkdir(parents=True)
        self.transcript = project / f"{self.session_id}.jsonl"
        # The real /compact tail follows a finished turn, with subagent history on disk.
        fixture = (COMPACT_FIXTURES / "manual.jsonl").read_text().splitlines()
        self.compact_records = [json.loads(line) for line in fixture]
        self.transcript.write_text(fixture[0] + "\n")
        subagents = project / self.session_id / "subagents"
        subagents.mkdir(parents=True)
        for source in (COMPACT_FIXTURES / "subagents").glob("agent-*.jsonl"):
            (subagents / source.name).write_bytes(source.read_bytes())
        window = window_path(adapter.config_home(cfg), self.session_id)
        assert window is not None
        window.parent.mkdir(parents=True)
        window.write_text('{"context_window_size":200000}')
        self.calls: list[str] = []
        self.turns: list[str] = []
        self.compacting_since: datetime | None = None
        self.turn = Turn(self.session_id)
        self.in_turn = False
        self.agent = agent
        self.state("busy")
        self.follow()

    def state(self, name: str, *, start: int = 123) -> None:
        self.start = start
        self.phase = name
        if name == "idle":
            self.end_turn()
        self.record.write_text(
            json.dumps(
                {
                    "pid": 42,
                    "procStart": start,
                    "status": name,
                    "sessionId": self.session_id,
                    "statusUpdatedAt": int(self.now.timestamp() * 1000),
                }
            )
        )

    def end_turn(self) -> None:
        if self.in_turn:
            self.in_turn = False
            append(self.transcript, self.turn.end(self.now))

    def send_checkpoint(self, mid: str, body: str, **fields: object) -> dict[str, object]:
        """Send it as the agent does: one command in a turn that ends when it goes idle."""
        message = _checkpoint_message(self.rig, self.target_uuid, mid, body)
        request = str({**message, **fields}.get("request"))
        call = f"toolu_{mid}"
        append(self.transcript, self.turn.offering(self.now, request, call))
        self.in_turn = True
        try:
            return super().send_checkpoint(mid, body, **fields)
        finally:
            append(self.transcript, self.turn.answered(self.now, call))
            if self.phase == "idle":
                self.end_turn()

    def complete(
        self,
        *,
        post_tokens: int = 4_292,
        after: int = 1,
        trigger: str = "manual",
        boundary_only: bool = False,
    ) -> None:
        self.mono += 2
        stamp = self.now - timedelta(seconds=2 - after)
        records = [record.copy() for record in self.compact_records]
        boundary = next(record for record in records if record.get("subtype") == "compact_boundary")
        fixture_stamp = datetime.fromisoformat(boundary["timestamp"])
        boundary["compactMetadata"] = {
            **boundary["compactMetadata"],
            "trigger": trigger,
            "postTokens": post_tokens,
        }
        for record in records:
            if "timestamp" in record:
                offset = datetime.fromisoformat(record["timestamp"]) - fixture_stamp
                record["timestamp"] = (stamp + offset).isoformat()
            if "sessionId" in record:
                record["sessionId"] = self.session_id
        # The caveat and the command keep the time at which the command began to run.
        began = min(self.compacting_since or stamp, stamp)
        echo = records.index(boundary) + 2
        for record in records[echo : echo + 2]:
            record["timestamp"] = began.isoformat()
        ended = datetime.fromisoformat(records[0]["timestamp"])  # The turn before the command.
        records[0]["timestamp"] = min(ended, began).isoformat()
        if boundary_only:
            records = records[: records.index(boundary) + 1]
        self.transcript.write_text("".join(json.dumps(record) + "\n" for record in records))

    def execute(self, container: str, cmd: list[str], **kwargs: object) -> str:
        if container != self.target:
            return ""
        if cmd[-1] == "--background" or cmd[-1] == str(self.start):
            self.calls.append(f"probe:{self.phase}")
            return json.dumps(
                {
                    "alive": True,
                    "agent": self.agent,
                    "pid": 42,
                    "proc_start": self.start,
                    "recorded": True,
                    "processes_clear": True,
                    "process_snapshot": "[]",
                }
            )
        if cmd[0] == "python3" and cmd[-1].startswith("import os"):
            return f"42 10 {self.start} S 42 42 34816\n10 1 22 S 10 42 34816\n"
        if "tmux list-panes" in cmd[-1]:
            return "%1 10\n"
        if "capture-pane" in cmd[-1]:
            return captured(self.box)
        if "send-keys -t %1 Enter" in cmd[-1]:
            self.calls.append("submit")
            if self.turns[-1:] == ["/compact"]:
                self.compacting_since = self.now
        return ""

    def load_buffer(self, container: str, cmd: list[str], text: str, **kwargs: object) -> str:
        assert container == self.target and "tmux load-buffer" in cmd[-1]
        self.turns.append(text)
        return ""

    def sample(self, tokens: int | None = 180_000) -> None:
        self.observe(tokens, session_id=self.session_id)

    def checkpoint(self, body: str = "Continue the tests.") -> None:
        self.sample()
        assert any(e["kind"] == "checkpoint-requested" for e in self.events())
        assert self.send_checkpoint("compact-1", body)["state"] == "done"
        self.events()  # The checkpoint message itself is delivered independently.


@pytest.mark.parametrize("self_target", [False, True])
@pytest.mark.parametrize("cycle", ["missing", "used", "late"])
def test_checkpoint_unused_reports_status_and_event(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, cycle: str
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.sample(10_000 if cycle == "missing" else 180_000)
    watch.events()
    if cycle == "used":
        assert watch.send_checkpoint("first", "first")["state"] == "done"
        watch.events()
    if cycle == "late":
        watch.mono += 46
    reply = watch.send_checkpoint("unused", "checkpoint text")
    reason = {"missing": "no checkpoint window is open", "used": "already used", "late": "late"}[
        cycle
    ]
    assert reply["state"] == "refused"
    assert f"checkpoint not used: {reason}" in str(reply["detail"])
    events = watch.events()
    kind = "checkpoint-late" if cycle == "late" else "checkpoint-not-used"
    event_reason = "checkpoint deadline expired" if cycle == "late" else reason
    assert any(e["kind"] == kind and event_reason in str(e["detail"]) for e in events)
    if cycle == "late":
        assert not any(e["kind"] == "checkpoint-not-used" for e in events)
    if not self_target:
        assert any(
            row.item.get("body") == "checkpoint text" for row in rig.store.history("orch-uuid")
        )


@pytest.mark.parametrize("self_target", [False, True])
@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        ({"request": None}, "names no request"),
        ({"request": "ck-000000000000"}, "not a request of this session"),
        ({}, "it was replaced by a newer request"),
    ],
)
def test_reply_to_another_request_leaves_the_current_one_open(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    self_target: bool,
    reply: dict[str, object],
    reason: str,
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.sample()
    (first,) = _requests(rig, watch.target_uuid)
    watch.sample(10_000)
    watch.sample()  # A second crossing replaces the open request.
    current = _requests(rig, watch.target_uuid)[-1]
    assert current != first
    watch.events()

    refused = watch.send_checkpoint("stale", "Old note.", **(reply or {"request": first}))
    assert refused["state"] == "refused"
    assert reason in str(refused["detail"])
    assert f"the current request is {current}" in str(refused["detail"])
    assert [e["kind"] for e in watch.events() if e["kind"] != "message"] == ["checkpoint-not-used"]
    watch.state("idle")
    watch.sample()
    assert watch.turns == []

    accepted = watch.send_checkpoint("current", "Fresh note.")
    assert accepted["state"] == "done"
    assert f"accepted for request {current}; not applied yet" in str(accepted["detail"])
    watch.sample()
    watch.sample()
    assert watch.turns == ["/compact"]
    watch.complete()
    watch.state("idle")
    watch.sample()
    watch.sample()
    assert len(watch.turns) == 2
    assert "«Fresh note.»" in watch.turns[1]
    duplicate = watch.send_checkpoint("duplicate", "Second note.")
    assert "already used" in str(duplicate["detail"])
    watch.sample()
    assert len(watch.turns) == 2


@pytest.mark.parametrize("self_target", [False, True])
def test_late_reply_does_not_consume_the_replacement_request(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint("First note.")
    first = _requests(rig, watch.target_uuid)[-1]
    watch.mono += 61
    watch.sample()  # Never idle: the attempt expires and a new request opens.
    assert _requests(rig, watch.target_uuid)[-1] != first
    late = watch.send_checkpoint("late", "First note.", request=first)
    assert late["state"] == "refused"
    watch.state("idle")
    watch.sample()
    assert watch.turns == []
    assert watch.send_checkpoint("second", "Second note.")["state"] == "done"
    watch.sample()
    assert watch.turns == ["/compact"]


@pytest.mark.parametrize("self_target", [False, True])
@pytest.mark.parametrize("change", ["revoked", "added"])
def test_reply_authorizes_only_the_action_it_was_offered(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, change: str
) -> None:
    from jailbee.orchestration import labels

    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    with_restart = watch.orch["config"][labels.GRANT]
    without = _orch()["config"][labels.GRANT]
    before, after = (with_restart, without) if change == "revoked" else (without, with_restart)
    watch.orch["config"][labels.GRANT] = before
    watch.sample()
    watch.events()
    watch.orch["config"][labels.GRANT] = after
    reply = watch.send_checkpoint("regrant", "Continue.")
    if change == "revoked":
        assert reply["state"] == "refused"
        assert "restart is not in the current grant" in str(reply["detail"])
    else:
        assert reply["state"] == "done"  # Accepted for `none`: nothing may follow it.
        assert "no action follows" in str(reply["detail"])
    watch.orch["config"][labels.GRANT] = with_restart
    watch.state("idle")
    watch.sample()
    watch.sample()
    assert watch.turns == []


@pytest.mark.parametrize("self_target", [False, True])
def test_replayed_checkpoint_returns_its_receipt_without_a_second_effect(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.sample()
    request = _requests(rig, watch.target_uuid)[-1]
    first = watch.send_checkpoint("once", "Continue.", request=request)
    watch.state("idle")
    watch.sample()
    assert watch.turns == ["/compact"]
    notes = len(rig.store.history("orch-uuid"))
    assert watch.send_checkpoint("once", "Continue.", request=request) == first
    watch.sample()
    assert watch.turns == ["/compact"]
    assert len(rig.store.history("orch-uuid")) == notes


@pytest.mark.parametrize("self_target", [False, True])
def test_checkpoint_non_wait_refusal_replays_same_status(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.sample(10_000)
    watch.events()
    ctx = rig.memory.contexts[watch.target_uuid]
    request = _message("unused-replay", kind="checkpoint")
    first = socket_ops.handle_send(
        ctx,
        rig.memory,
        rig.store,
        manifest=request,
        body=None,
        wait=False,
        is_connected=lambda: True,
    )
    assert first["state"] == "refused"
    assert "checkpoint not used" in str(first["detail"])
    first_events = watch.events()
    assert any(e["kind"] == "checkpoint-not-used" for e in first_events)
    second = socket_ops.handle_send(
        ctx,
        rig.memory,
        rig.store,
        manifest=request,
        body=None,
        wait=False,
        is_connected=lambda: True,
    )
    assert second == first
    assert not any(e["kind"] == "checkpoint-not-used" for e in watch.events())


@pytest.mark.parametrize("self_target", [False, True])
def test_checkpoint_journal_failure_does_not_consume_window(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.sample()
    watch.events()
    original = rig.store.record_request

    def fail(*args: object, **kwargs: object) -> None:
        raise OSError("journal unavailable")

    monkeypatch.setattr(rig.store, "record_request", fail)
    with pytest.raises(OSError, match="journal unavailable"):
        watch.send_checkpoint("journal-retry", "continue")
    watch.state("idle")
    watch.sample()
    assert watch.turns == []
    monkeypatch.setattr(rig.store, "record_request", original)
    assert watch.send_checkpoint("journal-retry", "continue")["state"] == "done"
    watch.sample()
    assert watch.turns == ["/compact"]


def test_unused_child_checkpoint_publishes_parent_context(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.orchestration import query

    watch = CompactWatch(rig, monkeypatch)
    watch.sample(10_000)
    published: list[str] = []
    monkeypatch.setattr(
        query, "publish_context", lambda memory, ctx: published.append(ctx.sender.key)
    )
    assert watch.send_checkpoint("unrequested", "continue")["state"] == "refused"
    assert published == ["orch-uuid"]


def test_child_checkpoint_without_cached_parent_emits_event(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    watch.sample(10_000)
    ctx = rig.memory.contexts["kid-uuid"]
    del rig.memory.contexts["orch-uuid"]
    reply = socket_ops.handle_send(
        ctx,
        rig.memory,
        rig.store,
        manifest=_message("no-parent", kind="checkpoint"),
        body=None,
        wait=True,
        is_connected=lambda: True,
    )
    assert reply["state"] == "refused"
    assert "delivered" in str(reply["detail"])
    events = rig.memory.checkpoints.take_events("orch-uuid")
    assert any(e["kind"] == "checkpoint-not-used" for e in events)


def test_checkpoint_compact_waits_for_each_idle_and_a_new_completion(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    watch.complete()  # An earlier manual compact is not completion of this command.
    body = "/another-command\nKeep «this» note intact."
    watch.checkpoint(body)
    watch.sample()
    assert watch.calls == ["probe:busy"]  # Only for the request: the turn is still open.
    assert watch.turns == []
    watch.state("idle")
    watch.sample()
    assert watch.turns == ["/compact"], (watch.calls, watch.events())
    watch.sample()  # Same idle record, same old compaction record.
    assert watch.turns == ["/compact"]

    watch.complete()
    watch.state("busy")
    watch.sample()
    assert watch.turns == ["/compact"]
    watch.state("idle")
    watch.sample()  # The dashboard still reports the pre-compact high level.
    assert watch.turns == [
        "/compact",
        "Continuing on branch feature/test after a context checkpoint. "
        f"Your checkpoint text: «{body}». Resume from there.",
    ]
    first, second = [i for i, stage in enumerate(watch.calls) if stage == "submit"]
    assert watch.calls[0] == "probe:busy"
    assert watch.calls[first - 1] == watch.calls[second - 1] == "probe:idle"
    assert "probe:busy" in watch.calls[first + 1 : second]
    assert any(
        e["kind"] == "checkpoint-applied" and e["action"] == "compact" for e in watch.events()
    )
    watch.sample()
    assert len(watch.turns) == 2


@pytest.mark.parametrize("self_target", [False, True])
def test_ambiguous_sessions_do_not_trigger_checkpoint(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.state_service.protocol import Snapshot

    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.row.agent_status = (
        AgentSummary(
            "claude",
            "busy",
            None,
            None,
            2,
            sessions=(
                SessionMark(
                    "busy",
                    session_id=watch.session_id,
                    context_tokens=10_000,
                    context_window=200_000,
                ),
                SessionMark(
                    "busy", session_id="other", context_tokens=180_000, context_window=200_000
                ),
            ),
        ),
    )
    rig.memory.child_contexts.snapshot = lambda: Snapshot(1, watch.now, True, watch.groups)
    rig.tick(now=watch.now)
    assert watch.events() == []
    assert watch.turns == []


@pytest.mark.parametrize("self_target", [False, True])
def test_new_ambiguous_session_cancels_pending_checkpoint(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.state_service.protocol import Snapshot

    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    watch.state("idle")
    marks = (
        SessionMark(
            "idle", session_id=watch.session_id, context_tokens=180_000, context_window=200_000
        ),
        SessionMark("busy", session_id="other", context_tokens=10_000, context_window=200_000),
    )
    watch.row.agent_status = (AgentSummary("claude", "busy", None, None, 2, sessions=marks),)
    rig.memory.child_contexts.snapshot = lambda: Snapshot(1, watch.now, True, watch.groups)
    rig.tick(now=watch.now)
    assert watch.turns == []
    watch.events()
    watch.mono += 5
    watch.sample()
    assert watch.turns == []
    assert any(
        event["kind"] == "checkpoint-failed" and "ambiguous" in str(event["detail"])
        for event in watch.events()
    )


def test_child_replacement_session_does_not_receive_pending_compact(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    watch.session_id = "00000002-0000-4000-8000-000000000002"
    watch.transcript = watch.transcript.with_name(f"{watch.session_id}.jsonl")
    watch.transcript.touch()
    watch.state("idle")
    watch.sample()
    assert watch.turns == []


def test_completed_checkpoint_rearms_for_replacement_session(rig: Rig) -> None:
    from jailbee.orchestration import actions

    rig.dispatch.side_effect = actions.dispatch
    _checkpoint_policy(rig, action="none")
    watch = ContextWatch(rig)
    watch.follow()
    watch.observe(180_000)
    watch.events()
    assert watch.send_checkpoint("completed", "Continue.")["state"] == "done"
    watch.events()
    watch.observe(None)
    watch.observe(10_000, session_id="00000002-0000-4000-8000-000000000002")
    watch.observe(180_000, session_id="00000002-0000-4000-8000-000000000002")
    assert len(watch.alerts()) == 2


@pytest.mark.parametrize("self_target", [False, True])
def test_replaced_session_before_checkpoint_receipt_is_cancelled(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.sample()
    assert any(e["kind"] == "checkpoint-requested" for e in watch.events())
    watch.session_id = "00000002-0000-4000-8000-000000000002"
    watch.transcript = watch.transcript.with_name(f"{watch.session_id}.jsonl")
    watch.transcript.touch()
    watch.state("idle")
    assert watch.send_checkpoint("replacement", "Old note")["state"] == "refused"
    assert any(e["kind"] == "checkpoint-not-used" for e in watch.events())
    watch.sample()
    assert any(e.get("outcome") == "cancelled" for e in watch.events())
    assert watch.turns == []


@pytest.mark.parametrize("action", ["compact", "fresh"])
def test_checkpoint_without_sampled_session_cancels_before_receipt(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    _checkpoint_policy(rig, action=action)
    watch.observe(180_000, session_id=None)
    assert any(e["kind"] == "checkpoint-requested" for e in watch.events())
    assert watch.send_checkpoint("missing-id", "Old note")["state"] == "refused"
    assert any(e["kind"] == "checkpoint-not-used" for e in watch.events())
    watch.state("idle")
    watch.sample()
    assert watch.turns == []


def test_self_checkpoint_compacts_default_and_continues_in_own_pane(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=True)
    watch.checkpoint("Continue from the saved plan.")
    watch.sample()
    assert watch.turns == []
    watch.state("idle")
    watch.sample()
    assert watch.turns == ["/compact"]
    watch.sample()
    assert watch.turns == ["/compact"]
    watch.complete()
    watch.sample()
    assert watch.turns == [
        "/compact",
        "Continuing on branch feature/test after a context checkpoint. "
        "Your checkpoint text: «Continue from the saved plan.». Resume from there.",
    ]
    assert watch.calls.count("submit") == 2
    events = watch.events()
    assert any(e["kind"] == "checkpoint-applied" and e["child"] == "orch" for e in events), events
    watch.sample(None)
    watch.sample()
    assert len(watch.alerts()) == 1
    assert len(watch.turns) == 2


def test_self_checkpoint_fresh_replays_runner_in_same_pane(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shlex

    from jailbee.orchestration import labels

    watch = CompactWatch(rig, monkeypatch, self_target=True)
    _checkpoint_policy(rig, action="off", self_action="fresh")
    config_get = rig.incus.config_get_checked.side_effect
    rig.incus.config_get.side_effect = lambda name, key: (
        "/work/test" if key == "user.jailbee.repo_dir" else config_get(name, key)
    )
    rig.incus.exec_capped.return_value = json.dumps(
        {
            "version": 1,
            "source": "capture",
            "sessions": [
                {
                    "agent": "claude",
                    "session_id": watch.session_id,
                    "cwd": "/work/test/.local/superpowers",
                    "launcher": [
                        "claude-jb",
                        "-P",
                        "active",
                        "--model",
                        "jb.capable",
                        "--resume",
                        watch.session_id,
                        "old prompt",
                    ],
                }
            ],
        }
    )
    watch.checkpoint("Continue from the saved plan.\nKeep 'this' text.")
    watch.sample()
    assert not any(
        "tmux respawn-pane" in call.args[1][-1] for call in rig.incus.exec.call_args_list
    )
    watch.state("idle")
    watch.sample()
    events = watch.events()
    assert any(e["kind"] == "checkpoint-applied" and e["outcome"] == "started" for e in events), (
        events
    )
    ((target, command),) = [
        call.args
        for call in rig.incus.exec.call_args_list
        if "tmux respawn-pane" in call.args[1][-1]
    ]
    assert target == "proj-orch"
    shell = command[-1]
    tmux_argv = shlex.split(shell)
    assert tmux_argv[tmux_argv.index("-c") + 1] == "/work/test"
    assert "REPO_DIR=/work/test" in tmux_argv
    assert ".local/superpowers" not in shell
    assert "JAILBEE_DEFAULT_AGENT=" in shell
    assert "JAILBEE_ROLE=child" not in shell and "JAILBEE_ORCHESTRATOR=" not in shell
    run = shlex.split(shlex.split(shell)[-1])[-1]
    argv = shlex.split(run)
    assert argv[0] == "claude-jb"
    profile = argv.index("-P")
    assert argv[profile : profile + 4] == ["-P", "active", "--model", "jb.capable"]
    assert "--resume" not in argv and watch.session_id not in argv
    assert argv[-1] == (
        "Continuing on branch feature/test after a context checkpoint. "
        "Your checkpoint text: «Continue from the saved plan.\n"
        "Keep 'this' text.». Resume from there."
    )
    assert watch.turns == []
    assert not any(c.args[1] == labels.SPAWNED_BY for c in rig.incus.config_set.call_args_list)
    watch.sample()
    assert len(watch.alerts()) == 1


def test_self_compact_timeout_accepts_second_checkpoint_while_context_stays_high(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=True)
    watch.checkpoint("Continue.")
    watch.sample()
    watch.events()
    watch.mono += 60
    watch.sample()
    events = watch.events()
    failed = [event for event in events if event["kind"] == "checkpoint-failed"]
    assert len(failed) == 1
    assert failed[0]["action"] == "compact"
    assert "timed out" in str(failed[0]["detail"])
    assert watch.turns == []

    reply = watch.send_checkpoint("compact-2", "Continue again.")
    assert reply["state"] == "done"
    watch.events()
    watch.state("idle")
    watch.sample()
    assert watch.turns == ["/compact"]


def test_self_checkpoint_fresh_timeout_reports_reason_without_child_advice(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=True)
    _checkpoint_policy(rig, action="off", self_action="fresh", timeout="45s")
    rig.incus.config_get.side_effect = rig.incus.config_get_checked.side_effect
    watch.checkpoint("Continue.")
    watch.end_turn()
    watch.sample()
    watch.events()
    watch.mono += 60
    watch.state("idle", start=456)  # Another process: nothing to wait for, nor to restart.
    watch.sample()
    (failed,) = [e for e in watch.events() if e["kind"] == "checkpoint-failed"]
    assert "timed out" in str(failed["detail"])
    assert "waiting for the orchestrator to become idle (" in str(failed["detail"])
    notice = watch.alerts()[-1]
    assert notice["kind"] == "note" and "not applied" in str(notice["body"])
    assert "/exit" not in str(notice["body"])


def test_self_fresh_that_never_starts_is_asked_for_a_bounded_number_of_times(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#257: the orchestrator's own busy restart is asked for again, then ends with a note."""
    watch = CompactWatch(rig, monkeypatch, self_target=True)
    _checkpoint_policy(rig, action="off", self_action="fresh", timeout="45s", max_attempts=2)
    rig.incus.config_get.side_effect = rig.incus.config_get_checked.side_effect
    watch.checkpoint("Continue.")
    watch.sample()
    watch.events()
    watch.mono += 60
    watch.sample()
    events = {e["kind"]: e for e in watch.events()}
    assert events["checkpoint-requested"]["action"] == "fresh"
    assert len(watch.alerts()) == 2
    again = str(watch.alerts()[-1]["body"])
    assert "not applied" in again and "Answer request" in again
    assert "/exit" not in again

    assert watch.send_checkpoint("compact-2", "Continue again.")["state"] == "done"
    watch.events()
    watch.mono += 60
    watch.sample()
    # The orchestrator follows itself, so its own notes also arrive as messages.
    assert [e["kind"] for e in watch.events() if e["kind"] != "message"] == ["checkpoint-failed"]
    assert len(watch.alerts()) == 3
    final = str(watch.alerts()[-1]["body"])
    assert "Answer request" not in final and "/exit" not in final
    assert "no further request follows now: continue working" in final
    watch.mono += 60
    watch.sample()
    assert not any(e["kind"] != "message" for e in watch.events())
    assert len(watch.alerts()) == 3


def test_self_checkpoint_refuses_when_live_ownership_changes(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.orchestration import labels

    watch = CompactWatch(rig, monkeypatch, self_target=True)
    watch.checkpoint()
    watch.state("idle")
    lookup = rig.incus.config_get_checked.side_effect
    rig.incus.config_get_checked.side_effect = lambda name, key: (
        "other-orchestrator"
        if (name, key) == ("proj-orch", labels.SPAWNED_BY)
        else lookup(name, key)
    )
    watch.sample()
    assert watch.turns == []
    assert any(e.get("outcome") == "degraded" for e in watch.events())


@pytest.mark.parametrize("submitted", [False, True])
def test_self_checkpoint_checks_live_grant_before_each_pane_input(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    submitted: bool,
) -> None:
    from jailbee.orchestration import labels

    watch = CompactWatch(rig, monkeypatch, self_target=True)
    watch.checkpoint()
    watch.state("idle")
    if submitted:
        watch.sample()
        assert watch.turns == ["/compact"]
        watch.complete()
    lookup = rig.incus.config_get_checked.side_effect
    rig.incus.config_get_checked.side_effect = lambda name, key: (
        _orch()["config"][labels.GRANT]
        if (name, key) == ("proj-orch", labels.GRANT)
        else lookup(name, key)
    )
    watch.sample()
    assert watch.turns == (["/compact"] if submitted else [])
    (event,) = [e for e in watch.events() if e["kind"] != "message"]
    assert (event["kind"], event["action"], event["outcome"]) == (
        "checkpoint-applied",
        "none",
        "degraded",
    )
    rig.incus.config_get_checked.side_effect = lookup
    watch.sample()
    assert watch.turns == (["/compact"] if submitted else [])


@pytest.mark.parametrize("submitted", [False, True])
def test_checkpoint_compact_times_out_without_forcing_input(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, submitted: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    if submitted:
        watch.state("idle")
        watch.sample()
    expect = ["/compact"] if submitted else []
    # Accepted, it has 60 s to start; submitted, the configured 45 s to complete.
    watch.mono += 44 if submitted else 59
    watch.sample()
    assert watch.events() == []
    assert watch.turns == expect
    watch.mono += 1
    if submitted:
        watch.complete(after=-46)  # An older /compact cannot revive an expired action.
    watch.state("idle")
    watch.sample()
    assert watch.turns == expect
    events = watch.events()
    (event,) = [e for e in events if e["kind"] == "checkpoint-failed"]
    assert (event["kind"], event["action"]) == ("checkpoint-failed", "compact")
    assert any(e["kind"] == "checkpoint-requested" for e in events) != submitted
    assert "timed out" in str(event["detail"])
    if not submitted:
        assert "has not ended" in str(event["detail"])
    notices = [a for a in watch.alerts() if "not applied" in str(a["body"])]
    # Only a never-submitted /compact leaves the child waiting for nothing.
    assert len(notices) == (0 if submitted else 1)
    for notice in notices:
        text = str(notice["body"])
        assert f"Answer request {_requests(rig, 'kid-uuid')[-1]} by " in text
    watch.sample()
    assert watch.events() == []
    assert watch.turns == expect


@pytest.mark.parametrize("failure", ["timeout", "delivery"])
def test_failed_self_checkpoint_also_notifies_the_host(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    from jailbee.incus import IncusError
    from jailbee.notification_spool import host_spool_root, instance_directory, spool_root

    monkeypatch.setenv("XDG_STATE_HOME", str(rig.root / "state"))
    watch = CompactWatch(rig, monkeypatch, self_target=True)
    _checkpoint_policy(rig, action="off", self_action="compact", timeout="45s", max_attempts=1)
    directory = instance_directory(host_spool_root(spool_root()), watch.target_uuid)
    watch.checkpoint("Private continuation text.")
    watch.state("idle")
    if failure == "delivery":

        def fail(*args, **kwargs):
            raise IncusError("\x1b[31mtest delivery error\x1b[0m")

        rig.incus.exec_with_input.side_effect = fail
        watch.sample()
        assert watch.events() == []  # Nothing was typed: it is tried again within the limit.
        watch.mono += 60
        watch.sample()
        assert watch.turns == []
    else:
        watch.sample()
        watch.mono += 46  # /compact did not produce a boundary.
        watch.sample()
        assert watch.turns == ["/compact"]
    assert any(event["kind"] == "checkpoint-failed" for event in watch.events())
    notices = list(directory.glob("*.json"))
    assert len(notices) == 1
    (notice,) = notices
    entry = json.loads(notice.read_text())
    assert entry["title"] == "Self-checkpoint failed"
    assert ("timed out" if failure == "timeout" else "test delivery error") in entry["body"]
    assert "Private continuation text." not in notice.read_text()
    watch.sample()
    assert list(directory.glob("*.json")) == [notice]


def test_self_checkpoint_waits_for_more_than_a_boundary_without_subagents(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=True)
    subagents = watch.transcript.with_suffix("") / "subagents"
    for log in subagents.iterdir():
        log.unlink()
    subagents.rmdir()
    watch.checkpoint()
    watch.state("idle")
    watch.sample()
    watch.complete(boundary_only=True)
    watch.sample()
    assert watch.turns == ["/compact"]
    watch.complete()
    watch.sample()
    assert len(watch.turns) == 2


@pytest.mark.parametrize("idle", [True, False])
def test_self_checkpoint_checks_for_completed_idle_compaction_at_timeout(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, idle: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=True)
    watch.checkpoint("Continue once.")
    watch.state("idle")
    watch.sample()
    watch.complete()
    if not idle:
        watch.state("busy")
    watch.mono += 46  # Neither completion nor renewed idleness was sampled before the deadline.
    watch.sample()
    events = watch.events()
    watch.state("idle")
    watch.sample()
    assert watch.calls.count("submit") == (2 if idle else 1)
    assert len(watch.turns) == (2 if idle else 1)
    assert any("Continue once." in turn for turn in watch.turns) is idle
    assert any(e["kind"] == "checkpoint-failed" for e in events) is not idle
    assert any(e["kind"] == "checkpoint-applied" for e in events) is idle


def test_checkpoint_compact_failure_after_deadline_is_not_idle_timeout(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee import agent_input
    from jailbee.orchestration import checkpoint_advance

    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    watch.end_turn()

    def fail(*args, **kwargs):
        watch.mono += 46
        return agent_input.Outcome("failed", "session changed")

    monkeypatch.setattr(checkpoint_advance, "compact_step", fail)
    watch.sample()
    events = watch.events()
    assert any(
        e.get("kind") == "checkpoint-failed" and e.get("detail") == "session changed"
        for e in events
    )
    (note,) = _notes(watch)
    assert "not applied (session changed)" in note


def test_self_checkpoint_rechecks_compaction_under_pane_lock(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=True)
    watch.checkpoint()
    watch.state("idle")
    watch.sample()
    watch.complete()
    calls = 0

    def lose_completion(container: str, cmd: list[str], **kwargs: object) -> str:
        nonlocal calls
        if container == watch.target and cmd[-1] == str(watch.start):
            calls += 1
            if calls == 2:
                subagents = watch.transcript.with_suffix("") / "subagents"
                for log in subagents.iterdir():
                    log.unlink()
                watch.transcript.write_text(json.dumps(watch.compact_records[0]) + "\n")
        return watch.execute(container, cmd, **kwargs)

    rig.incus.exec.side_effect = lose_completion
    watch.sample()
    assert calls == 2
    assert watch.turns == ["/compact"]


def test_checkpoint_deadline_crosses_during_successful_compact_submission(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=True)
    watch.checkpoint()
    watch.state("idle")

    def cross_deadline(container: str, cmd: list[str], **kwargs: object) -> str:
        result = watch.execute(container, cmd, **kwargs)
        if watch.turns == ["/compact"] and "send-keys -t %1 Enter" in cmd[-1]:
            watch.mono += 46
        return result

    rig.incus.exec.side_effect = cross_deadline
    watch.sample()
    assert watch.turns == ["/compact"]
    assert watch.events() == []
    watch.complete()
    watch.sample()
    assert len(watch.turns) == 2
    assert any(e["kind"] == "checkpoint-applied" for e in watch.events())


def test_checkpoint_deadline_crosses_during_locked_probe(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    watch.state("idle")
    execute = watch.execute
    probes = 0

    def cross_deadline(container: str, cmd: list[str], **kwargs: object) -> str:
        nonlocal probes
        result = execute(container, cmd, **kwargs)
        if container == watch.target and cmd[-1] == "--background":
            probes += 1
            if probes == 2:
                watch.mono += 61
        return result

    rig.incus.exec.side_effect = cross_deadline
    watch.sample()
    assert probes == 3  # The third is for the new request.
    assert watch.turns == []
    events = watch.events()
    assert any(
        e.get("kind") == "checkpoint-failed" and "timed out" in str(e.get("detail")) for e in events
    )
    assert any(e.get("kind") == "checkpoint-requested" for e in events)
    (note,) = _notes(watch)
    assert "Answer request" in note
    assert watch.send_checkpoint("retry-after-probe", "continue")["state"] == "done"
    watch.sample()
    assert watch.turns == ["/compact"]


@pytest.mark.parametrize("submitted", [False, True])
def test_checkpoint_compact_checks_live_grant_for_each_pane_input(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    submitted: bool,
) -> None:
    from jailbee.orchestration import labels

    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    watch.state("idle")
    if submitted:
        watch.sample()
        assert watch.turns == ["/compact"]
        watch.complete()
    live_grant = rig.incus.config_get_checked.side_effect
    rig.incus.config_get_checked.side_effect = lambda name, key: (
        _orch()["config"][labels.GRANT]
        if (name, key) == ("proj-orch", labels.GRANT)
        else live_grant(name, key)
    )
    watch.sample()
    assert watch.turns == (["/compact"] if submitted else [])
    report, event = watch.events()
    item = report["item"]
    assert isinstance(item, dict) and item["from"] == "broker"
    assert event["quiet"] is True and str(event["detail"]) in str(item["body"])
    assert (event["kind"], event["action"], event["outcome"]) == (
        "checkpoint-applied",
        "none",
        "degraded",
    )
    assert "restart" in str(event["detail"])
    rig.incus.config_get_checked.side_effect = live_grant
    watch.sample()
    assert watch.events() == []
    assert watch.turns == (["/compact"] if submitted else [])


def test_checkpoint_compact_falls_back_to_guarded_fresh_for_unsupported_agent(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jailbee import initial_prompt
    from jailbee.orchestration import actions, agent_session, agent_watch

    watch = CompactWatch(rig, monkeypatch, agent="codex")
    monkeypatch.setattr(
        agent_watch, "restart_idle_evidence", lambda *a, **k: idle_evidence("claude")
    )
    monkeypatch.setattr(initial_prompt, "prompt_problem", lambda *a: None)
    monkeypatch.setattr(actions, "live_job_kind", lambda name: None)
    launches: list[tuple[tuple[object, ...], dict[str, object]]] = []
    monkeypatch.setattr(agent_session, "relaunch", lambda *a, **k: launches.append((a, k)))
    watch.sample()
    requested = watch.events()
    assert any(
        e["kind"] == "checkpoint-fallback"
        and e["action"] == "fresh"
        and "codex does not support compaction" in str(e["detail"])
        for e in requested
    )
    assert "Effective follow-up action: fresh." in str(watch.alerts()[0]["body"])
    reply = watch.send_checkpoint("fallback", "Continue with the remaining tests.")
    assert reply["state"] == "done"
    watch.end_turn()
    watch.sample()
    assert watch.turns == []
    events = watch.events()
    assert any(e["kind"] == "checkpoint-applied" and e["outcome"] == "started" for e in events)
    ((args, kwargs),) = launches
    assert "Your checkpoint text: «Continue with the remaining tests.»" in args[3]
    assert kwargs["resume"] is None


def test_compact_offer_never_becomes_a_restart_for_an_unsupported_agent(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The agent was not identified when it was asked, so it agreed to a compaction only."""
    from jailbee.orchestration import agent_session, agent_watch

    watch = CompactWatch(rig, monkeypatch, agent="codex")
    launches: list[object] = []
    monkeypatch.setattr(agent_session, "relaunch", lambda *a, **k: launches.append(a))
    monkeypatch.setattr(agent_watch, "restart_idle_evidence", lambda *a, **k: idle_evidence())
    with monkeypatch.context() as unidentified:
        unidentified.setattr(agent_watch, "probe", lambda *a, **k: None)
        watch.sample()
    assert "Effective follow-up action: compact." in str(watch.alerts()[0]["body"])
    assert watch.send_checkpoint("offered-compact", "Continue.")["state"] == "done"
    watch.end_turn()
    watch.events()
    watch.sample()
    watch.sample()
    assert (watch.turns, launches) == ([], [])
    failed = next(e for e in watch.events() if e["kind"] == "checkpoint-failed")
    assert failed["detail"] == "codex does not support compaction"


@pytest.mark.parametrize(
    ("self_target", "agent", "grant_restart", "expected"),
    [
        (False, "claude", False, "none"),
        (False, "codex", True, "fresh"),
        (True, "codex", True, "none"),
    ],
)
def test_review_alert_names_effective_action(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    self_target: bool,
    agent: str,
    grant_restart: bool,
    expected: str,
) -> None:
    from jailbee.orchestration import labels

    watch = CompactWatch(rig, monkeypatch, agent=agent, self_target=self_target)
    if not grant_restart:
        watch.orch["config"][labels.GRANT] = _orch()["config"][labels.GRANT]
    watch.sample()
    assert f"follow-up action: {expected}." in str(watch.alerts()[0]["body"])


@pytest.mark.parametrize("self_target", [False, True])
def test_request_tells_optimization_from_window_pressure(rig: Rig, self_target: bool) -> None:
    _checkpoint_policy(rig, action="none", self_action="none", timeout="10m")
    watch = ContextWatch(rig, self_target=self_target)
    watch.follow()
    watch.observe(300_000, window=1_000_000)
    watch.observe(100_000, window=1_000_000)
    watch.mono += 600
    watch.observe(900_000, window=1_000_000)

    optimize, pressure = (str(item["body"]) for item in watch.alerts())
    assert "300,000 of 1,000,000 tokens (30%)" in optimize
    assert "300k tokens threshold" in optimize
    assert "Context optimization opportunity" in optimize
    assert "nearly full" not in optimize
    assert "900,000 of 1,000,000 tokens (90%)" in pressure
    assert "90% threshold" in pressure
    assert "context window is nearly full" in pressure
    first = watch.now - timedelta(seconds=600)
    for body, asked in ((optimize, first), (pressure, watch.now)):
        assert "Effective follow-up action: none." in body
        assert "jailbee inbox send message --kind checkpoint" in body
        deadline = asked + timedelta(minutes=10)
        assert f" by {deadline:%Y-%m-%d %H:%M:%S} UTC:" in body
        skill = "jailbee-orchestration" if self_target else "jailbee-orchestration-child"
        assert f"`{skill}` skill" in body
    requested = [e for e in watch.events() if e["kind"] == "checkpoint-requested"]
    assert [e["context"]["urgency"] for e in requested] == ["pressure"]


def test_repeated_request_keeps_the_open_deadline(rig: Rig) -> None:
    _checkpoint_policy(rig, action="none", timeout="10m")
    watch = ContextWatch(rig)
    watch.observe(180_000)
    deadline = f" by {watch.now + timedelta(minutes=10):%Y-%m-%d %H:%M:%S} UTC"
    watch.observe(10_000)
    watch.mono += 60
    watch.observe(180_000)
    assert [deadline in str(item["body"]) for item in watch.alerts()] == [True, True]


@pytest.mark.parametrize("repeated", [False, True])
def test_failed_request_delivery_is_retried(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, repeated: bool
) -> None:
    _checkpoint_policy(rig, action="none")
    watch = ContextWatch(rig)
    rig.dispatch.return_value = Outcome("done", "delivered")
    if repeated:
        watch.observe(180_000)
    watch.observe(10_000)
    before = len(watch.alerts())
    watch.follow()
    watch.events()

    def fail(*args: object, **kwargs: object) -> str:
        raise OSError("disk full")

    with monkeypatch.context() as broken:
        broken.setattr(outbox, "deliver", fail)
        watch.observe(180_000)
    assert len(watch.alerts()) == before
    assert not any(e["kind"] == "checkpoint-requested" for e in watch.events())
    watch.observe(180_000)
    assert len(watch.alerts()) == before + 1
    assert any(e["kind"] == "checkpoint-requested" for e in watch.events())
    assert watch.send_checkpoint("after-retry", "Continue.")["state"] == "done"


def _negotiation(rig: Rig, *, self_target: bool = False) -> ContextWatch:
    """A plain watch whose replies go through the real message handlers."""
    from jailbee.orchestration import actions

    rig.dispatch.side_effect = actions.dispatch
    _checkpoint_policy(rig, action="none", self_action="none")
    return ContextWatch(rig, self_target=self_target)


def _decline(watch: ContextWatch, mid: str, reason: str, **fields: object) -> dict[str, object]:
    return watch.send_checkpoint(mid, reason, kind="decline", **fields)


@pytest.mark.parametrize("self_target", [False, True])
@pytest.mark.parametrize("action", ["compact", "fresh", "none"])
def test_decline_closes_the_request_quietly(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, action: str
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    _checkpoint_policy(
        rig, action="off" if self_target else action, self_action=action, timeout="45s"
    )
    alarms: list[object] = []
    monkeypatch.setattr(
        "jailbee.notification_spool.queue_host_notice", lambda *args: alarms.append(args)
    )
    watch.sample()
    (request,) = _requests(rig, watch.target_uuid)
    watch.events()
    unread = len(rig.store.unacked("orch-uuid"))

    first = _decline(watch, "no", "Only the last test run is missing.")
    assert first["state"] == "done"
    assert request in str(first["detail"])
    assert _decline(watch, "no", "Only the last test run is missing.", request=request) == first
    watch.state("idle")
    for _ in range(3):
        watch.mono += 24 * 3600
        watch.sample()
    assert _requests(rig, watch.target_uuid) == [request]
    assert watch.turns == [] and "submit" not in watch.calls
    assert watch.events() == [] and alarms == []
    rig.incus.start.assert_not_called()
    kept = [r for r in rig.store.history("orch-uuid") if "last test run" in str(r.item.get("body"))]
    (reason,) = kept
    assert reason.acked_at is not None and request in str(reason.item["body"])
    assert reason.from_name == ("orch" if self_target else "kid")
    assert len(rig.store.unacked("orch-uuid")) == unread


@pytest.mark.parametrize("self_target", [False, True])
@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"body": " \n"}, "a decline needs a reason"),
        ({"request": None}, "names no request"),
        ({"request": "ck-000000000000"}, "not a request of this session"),
        ({"request": "first"}, "it was replaced by a newer request"),
    ],
)
def test_unusable_decline_leaves_the_request_open(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    self_target: bool,
    fields: dict[str, object],
    reason: str,
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.sample()
    (first,) = _requests(rig, watch.target_uuid)
    watch.sample(10_000)
    watch.sample()
    fields = {**fields, **({"request": first} if fields.get("request") == "first" else {})}
    text = str(fields.pop("body", "Nearly done."))
    refused = _decline(watch, "unusable", text, **fields)
    assert refused["state"] == "refused"
    assert reason in str(refused["detail"])
    assert not any("Declined" in str(r.item.get("body")) for r in rig.store.history("orch-uuid"))
    assert watch.send_checkpoint("open", "Continue.")["state"] == "done"


@pytest.mark.parametrize("closed", ["late", "used", "declined"])
def test_decline_cannot_answer_a_closed_request(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, closed: str
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    watch.sample()
    if closed == "late":
        watch.mono += 46
    elif closed == "used":
        assert watch.send_checkpoint("first", "Continue.")["state"] == "done"
    else:
        assert _decline(watch, "first", "Nearly done.")["state"] == "done"
    refused = _decline(watch, "second", "Changed my mind.")
    assert refused["state"] == "refused"
    expected = {"late": "deadline expired", "used": "already used", "declined": "was declined"}
    assert expected[closed] in str(refused["detail"])
    watch.state("idle")
    watch.sample()
    # After an accepted checkpoint, a second command is newer work.
    assert watch.turns == []


@pytest.mark.parametrize("self_target", [False, True])
@pytest.mark.parametrize(
    ("window", "start", "step"),
    [
        (200_000, 180_000, 10_000),
        (1_000_000, 300_000, 50_000),
        (2_000_000, 300_000, 50_000),
        (None, 300_000, 50_000),
    ],
)
def test_declined_context_is_asked_again_after_one_growth_step(
    rig: Rig, self_target: bool, window: int | None, start: int, step: int
) -> None:
    watch = _negotiation(rig, self_target=self_target)
    watch.observe(start, window=window)
    assert _decline(watch, "no", "Nearly done.")["state"] == "done"
    watch.mono += 10
    watch.observe(start + step - 1, window=window)
    assert len(_requests(rig, watch.target_uuid)) == 1
    watch.observe(start + step, window=window)
    assert len(_requests(rig, watch.target_uuid)) == 2
    watch.observe(start + 3 * step, window=window)  # One request is open: no second one.
    assert len(_requests(rig, watch.target_uuid)) == 2


def test_growth_counts_from_the_lowest_fresh_sample_after_a_decline(rig: Rig) -> None:
    watch = _negotiation(rig)
    watch.observe(500_000, window=1_000_000)
    assert _decline(watch, "no", "Nearly done.")["state"] == "done"
    # Neither sample was taken after the decision.
    watch.observe(900_000, window=1_000_000)
    watch.observe(100_000, window=1_000_000)
    watch.mono += 10
    watch.observe(400_000, window=1_000_000)
    watch.observe(449_999, window=1_000_000)
    assert len(_requests(rig, "kid-uuid")) == 1
    watch.observe(450_000, window=1_000_000)
    assert len(_requests(rig, "kid-uuid")) == 2


def test_fresh_drop_after_a_decline_restores_the_ordinary_crossing(rig: Rig) -> None:
    watch = _negotiation(rig)
    watch.observe(300_000, window=1_000_000)
    assert _decline(watch, "no", "Nearly done.")["state"] == "done"
    watch.observe(299_999, window=1_000_000)  # Sampled before the decision.
    watch.observe(300_000, window=1_000_000)
    assert len(_requests(rig, "kid-uuid")) == 1
    watch.mono += 10
    watch.observe(299_999, window=1_000_000)
    watch.observe(300_000, window=1_000_000)
    assert len(_requests(rig, "kid-uuid")) == 2


def test_decline_after_a_failed_action_counts_growth_from_the_decision(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    watch.mono += 61
    watch.sample(190_000)  # Grown while the action waited, which now times out.
    asked = len(_requests(rig, "kid-uuid"))
    assert _decline(watch, "no", "Nearly done.")["state"] == "done"
    watch.mono += 10
    watch.sample(199_999)
    assert len(_requests(rig, "kid-uuid")) == asked
    watch.sample(200_000)
    assert len(_requests(rig, "kid-uuid")) == asked + 1


@pytest.mark.parametrize("kind", ["decline", "defer"])
def test_orchestrator_cannot_send_its_decision_to_a_child(rig: Rig, kind: str) -> None:
    watch = _negotiation(rig, self_target=True)
    watch.observe(180_000)
    reply = watch.send_checkpoint("misdirected", "Nearly done.", kind=kind, to="kid")
    assert reply["state"] == "refused"
    assert "leave out `to`" in str(reply["detail"])
    assert watch.send_checkpoint("own", "Continue.")["state"] == "done"


@pytest.mark.parametrize("kind", ["decline", "defer"])
def test_decision_does_not_replace_the_last_reported_message(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    from jailbee.orchestration import watch as watching

    watch = _negotiation(rig)
    watch.observe(180_000)
    recorded: list[object] = []
    monkeypatch.setattr(watching, "record_message", lambda *args: recorded.append(args[3]))
    assert watch.send_checkpoint("stuck", "Need access.", kind="blocked", request=None)
    assert watch.send_checkpoint("answer", "Nearly done.", kind=kind)["state"] == "done"
    assert recorded == ["blocked"]


def _defer(watch: ContextWatch, mid: str, reason: str = "Mid-migration.") -> dict[str, object]:
    return watch.send_checkpoint(mid, reason, kind="defer")


@pytest.mark.parametrize("self_target", [False, True])
def test_deferred_request_waits_for_a_later_checkpoint(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.sample()
    (request,) = _requests(rig, watch.target_uuid)
    watch.events()
    unread = len(rig.store.unacked("orch-uuid"))
    refused = _defer(watch, "no-reason", " \n")
    assert refused["state"] == "refused" and "needs a reason" in str(refused["detail"])

    deferred = _defer(watch, "later")
    assert deferred["state"] == "done" and request in str(deferred["detail"])
    assert "already deferred" in str(_defer(watch, "again")["detail"])
    watch.state("idle")
    for _ in range(3):
        watch.mono += 24 * 3600  # Far beyond the response timeout.
        watch.sample()
    assert watch.events() == [] and watch.turns == []
    assert _requests(rig, watch.target_uuid) == [request]
    (kept,) = [r for r in rig.store.history("orch-uuid") if "Mid-migration" in str(r.item)]
    assert kept.acked_at is not None and request in str(kept.item["body"])
    assert len(rig.store.unacked("orch-uuid")) == unread

    assert watch.send_checkpoint("ready", "Continue.", request=request)["state"] == "done"
    watch.sample()
    assert watch.turns == ["/compact"]


@pytest.mark.parametrize("self_target", [False, True])
def test_deferred_request_can_still_be_declined(rig: Rig, self_target: bool) -> None:
    watch = _negotiation(rig, self_target=self_target)
    watch.observe(180_000)
    assert _defer(watch, "later")["state"] == "done"
    assert _decline(watch, "no", "Finished after all.")["state"] == "done"
    assert "was declined" in str(watch.send_checkpoint("late", "Continue.")["detail"])


@pytest.mark.parametrize("self_target", [False, True])
def test_growth_reminder_replaces_the_deferred_request(rig: Rig, self_target: bool) -> None:
    watch = _negotiation(rig, self_target=self_target)
    watch.observe(300_000, window=1_000_000)
    (first,) = _requests(rig, watch.target_uuid)
    for step in (1, 2, 3):
        assert _defer(watch, f"defer-{step}")["state"] == "done"
        watch.mono += 3600
        tokens = 300_000 + step * 50_000
        watch.observe(tokens - 1, window=1_000_000)
        assert len(_requests(rig, watch.target_uuid)) == step
        watch.observe(tokens, window=1_000_000)
        assert len(_requests(rig, watch.target_uuid)) == step + 1
    reminder = str(watch.alerts()[-1]["body"])
    assert "has grown since the last request" in reminder
    timeout = (
        rig.configs.return_value["proj"]
        .orchestration_view()
        .repo.checkpoint.response_timeout_seconds
    )
    assert f" by {watch.now + timedelta(seconds=timeout):%Y-%m-%d %H:%M:%S} UTC:" in reminder
    stale = watch.send_checkpoint("stale", "Old note.", request=first)
    assert "it was replaced by a newer request" in str(stale["detail"])
    assert watch.send_checkpoint("current", "Continue.")["state"] == "done"


@pytest.mark.parametrize("self_target", [False, True])
@pytest.mark.parametrize(("ttl", "cooling"), [(None, 240), (300, 240), (3600, 2880)])
def test_cooling_cache_reminds_a_deferred_agent_once_per_growth_step(
    rig: Rig, self_target: bool, ttl: float | None, cooling: int
) -> None:
    watch = _negotiation(rig, self_target=self_target)

    def cool(tokens: int) -> int:
        """Defer, work briefly, then sit idle until the cache starts to cool."""
        assert _defer(watch, f"defer-{watch.mono:.0f}")["state"] == "done"
        event = watch.mono + 5
        before = len(_requests(rig, watch.target_uuid))
        watch.mono = event + cooling - 1
        watch.observe(tokens, window=1_000_000, state="idle", event_at=event, ttl=ttl)
        assert len(_requests(rig, watch.target_uuid)) == before
        watch.mono += 1
        watch.observe(tokens, window=1_000_000, state="idle", event_at=event, ttl=ttl)
        return len(_requests(rig, watch.target_uuid)) - before

    watch.observe(300_000, window=1_000_000)
    assert cool(310_000) == 1
    assert "prompt cache is about to expire" in str(watch.alerts()[-1]["body"])
    assert cool(320_000) == 0  # Deferring again does not rearm it.
    watch.observe(380_000, window=1_000_000)  # A growth step allows one more.
    assert len(_requests(rig, watch.target_uuid)) == 3
    assert [cool(381_000), cool(382_000)] == [1, 0]


@pytest.mark.parametrize(
    "case",
    ["cold", "busy", "waiting", "no event", "old event", "old sample", "declined", "dropped"],
)
def test_unusable_cache_evidence_does_not_wake_the_agent(rig: Rig, case: str) -> None:
    watch = _negotiation(rig)
    watch.observe(300_000, window=1_000_000)
    decided = watch.mono
    answer = _decline if case == "declined" else _defer
    assert answer(watch, "answer", "Mid-migration.")["state"] == "done"
    event: float | None = decided + 5
    watch.mono = decided + 5 + 250
    if case == "cold":
        watch.mono = decided + 5 + 300
    elif case == "no event":
        event = None
    elif case == "old event":
        event, watch.mono = decided - 1, decided + 250
    watch.observe(
        100_000 if case == "dropped" else 300_000,
        window=1_000_000,
        state=case if case in ("busy", "waiting") else "idle",
        event_at=event,
        age=91 if case == "old sample" else 2,
    )
    assert len(_requests(rig, "kid-uuid")) == 1


@pytest.mark.parametrize("end", ["checkpoint", "done"])
def test_answered_or_finished_deferral_gets_no_cooling_reminder(rig: Rig, end: str) -> None:
    from jailbee.orchestration import labels

    watch = _negotiation(rig)
    watch.observe(300_000, window=1_000_000)
    assert _defer(watch, "later")["state"] == "done"
    if end == "checkpoint":
        assert watch.send_checkpoint("ready", "Continue.")["state"] == "done"
    else:
        watch.child["config"].update({labels.STATE: labels.STATE_DONE, labels.DONE_SHA: "a" * 40})
        watch.observe(300_000, window=1_000_000)
        watch.child["config"].update({labels.STATE: "", labels.DONE_SHA: ""})
    event = watch.mono + 5
    watch.mono = event + 250
    watch.observe(300_000, window=1_000_000, state="idle", event_at=event)
    assert len(_requests(rig, "kid-uuid")) == 1


def test_answer_after_a_dip_below_high_waits_for_growth(rig: Rig) -> None:
    watch = _negotiation(rig)
    watch.observe(300_000, window=1_000_000)
    watch.observe(299_999, window=1_000_000)
    assert _decline(watch, "no", "Nearly done.")["state"] == "done"
    watch.mono += 10
    watch.observe(300_000, window=1_000_000)
    assert len(_requests(rig, "kid-uuid")) == 1


def test_deferral_after_a_failed_attempt_survives_a_drop(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    watch.mono += 61
    watch.sample()
    assert _defer(watch, "later")["state"] == "done"
    watch.mono += 10
    watch.sample(100_000)
    assert watch.send_checkpoint("ready", "Continue.")["state"] == "done"


def test_cooling_reminder_stays_used_when_the_context_dips_and_returns(rig: Rig) -> None:
    watch = _negotiation(rig)

    def cool(mid: str) -> None:
        assert _defer(watch, mid)["state"] == "done"
        event = watch.mono + 5
        watch.mono = event + 250
        watch.observe(300_000, window=1_000_000, state="idle", event_at=event)

    watch.observe(300_000, window=1_000_000)
    cool("first")
    assert len(_requests(rig, "kid-uuid")) == 2
    watch.observe(299_999, window=1_000_000)
    watch.observe(300_000, window=1_000_000)
    assert len(_requests(rig, "kid-uuid")) == 3  # The ordinary crossing.
    cool("second")
    assert len(_requests(rig, "kid-uuid")) == 3


@pytest.mark.parametrize("self_target", [False, True])
@pytest.mark.parametrize("answer", ["none", "decline", "defer", "overdue"])
def test_window_pressure_escalates_once(rig: Rig, self_target: bool, answer: str) -> None:
    watch = _negotiation(rig, self_target=self_target)
    watch.observe(880_000, window=1_000_000)
    (first,) = _requests(rig, watch.target_uuid)
    if answer in ("decline", "defer"):
        assert watch.send_checkpoint("answer", "Busy.", kind=answer)["state"] == "done"
    timeout = (
        rig.configs.return_value["proj"]
        .orchestration_view()
        .repo.checkpoint.response_timeout_seconds
    )
    watch.mono += timeout + 1 if answer == "overdue" else 10
    before = 1 + (answer == "overdue")  # The missed reply is asked for again on its own.
    watch.observe(899_999, window=1_000_000)
    assert len(_requests(rig, watch.target_uuid)) == before
    watch.observe(900_000, window=1_000_000)
    assert len(_requests(rig, watch.target_uuid)) == before + 1
    urgent = str(watch.alerts()[-1]["body"])
    assert "context window is nearly full" in urgent and "replaces any earlier one" in urgent
    assert f" by {watch.now + timedelta(seconds=timeout):%Y-%m-%d %H:%M:%S} UTC:" in urgent
    stale = watch.send_checkpoint("stale", "Old note.", request=first)
    why = "deadline expired" if answer == "overdue" else "it was replaced by a newer request"
    assert why in str(stale["detail"])

    assert _decline(watch, "still-no", "Nearly done.")["state"] == "done"
    watch.mono += 10
    for tokens in (900_000, 920_000, 899_000, 901_000, 948_999):  # 899k: the new baseline.
        watch.observe(tokens, window=1_000_000)
    watch.observe(910_000, window=None)
    watch.observe(910_000, window=1_000_000)
    assert len(_requests(rig, watch.target_uuid)) == before + 1
    watch.observe(949_000, window=1_000_000)
    assert len(_requests(rig, watch.target_uuid)) == before + 2


def test_growth_and_pressure_together_make_one_request(rig: Rig) -> None:
    watch = _negotiation(rig)
    watch.observe(850_000, window=1_000_000)
    assert _decline(watch, "no", "Nearly done.")["state"] == "done"
    watch.mono += 10
    watch.observe(900_000, window=1_000_000)
    watch.observe(900_000, window=1_000_000)
    assert len(_requests(rig, "kid-uuid")) == 2


def test_unknown_window_does_not_count_as_a_drop(rig: Rig) -> None:
    watch = _negotiation(rig)
    watch.observe(185_000)
    assert _decline(watch, "no", "Nearly done.")["state"] == "done"
    watch.mono += 10
    for _ in range(3):
        watch.observe(185_000, window=None)
        watch.observe(185_000)
    assert len(_requests(rig, "kid-uuid")) == 1


def test_old_reading_after_an_action_does_not_hide_later_pressure(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch)

    def sample(tokens: int) -> int:
        watch.observe(tokens, session_id=watch.session_id, window=1_000_000)
        return len(_requests(rig, "kid-uuid"))

    sample(980_000)
    assert watch.send_checkpoint("compact-1", "Continue.")["state"] == "done"
    watch.state("idle")
    sample(980_000)
    watch.complete(post_tokens=860_000)
    sample(980_000)
    watch.mono += 10
    # The transcript's last reply still predates the compaction.
    assert [sample(980_000), sample(860_000)] == [1, 1]
    assert sample(900_000) == 2


def test_unknown_window_never_escalates(rig: Rig) -> None:
    watch = _negotiation(rig)
    watch.observe(300_000, window=None)
    watch.mono += 10
    watch.observe(5_000_000, window=None)
    assert len(_requests(rig, "kid-uuid")) == 1
    assert "nearly full" not in str(watch.alerts()[-1]["body"])


def test_drop_below_high_lets_pressure_escalate_again(rig: Rig) -> None:
    watch = _negotiation(rig)
    watch.observe(900_000, window=1_000_000)
    watch.observe(100_000, window=1_000_000)
    watch.observe(880_000, window=1_000_000)
    watch.mono += 10
    assert _decline(watch, "no", "Nearly done.")["state"] == "done"
    watch.mono += 10
    watch.observe(899_999, window=1_000_000)
    assert len(_requests(rig, "kid-uuid")) == 2
    watch.observe(900_000, window=1_000_000)
    assert len(_requests(rig, "kid-uuid")) == 3


@pytest.mark.parametrize("self_target", [False, True])
@pytest.mark.parametrize("ended", ["declined", "exhausted"])
@pytest.mark.parametrize("stale", [False, True])
def test_compaction_from_outside_lets_pressure_escalate_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, ended: str, stale: bool
) -> None:
    """The context stays above the token threshold all the time, so nothing shows a drop."""
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    _checkpoint_policy(
        rig, action="none", self_action="none", response_timeout="45s", max_attempts=1
    )

    def sample(tokens: int) -> int:
        watch.mono += 10
        watch.observe(tokens, session_id=watch.session_id, window=1_000_000)
        return len(_requests(rig, watch.target_uuid))

    def end(mid: str) -> None:
        if ended == "declined":
            assert _decline(watch, mid, "Nearly done.")["state"] == "done"
        else:
            watch.mono += 45

    assert sample(950_000) == 1
    end("no-1")
    assert [sample(950_000), sample(960_000)] == [1, 1]
    for round_ in (1, 2):
        before = 1 + 2 * (round_ - 1)
        watch.mono += 10
        record = watch.turn.system(
            watch.now, "compact_boundary", compactMetadata={"trigger": "manual"}
        )
        append(watch.transcript, [record])
        if stale:  # The last reply before the compaction can still be the newest one.
            assert [sample(960_000), sample(960_000)] == [before, before]
        assert [sample(320_000), sample(320_000), sample(369_999)] == [before] * 3
        assert sample(880_000) == before + 1
        assert "nearly full" not in str(watch.alerts()[-1]["body"])
        end(f"no-{round_}-2")
        assert sample(899_999) == before + 1
        assert sample(900_000) == before + 2
        assert "context window is nearly full" in str(watch.alerts()[-1]["body"])
        end(f"no-{round_}-3")
        assert [sample(910_000), sample(899_000), sample(901_000)] == [before + 2] * 3


@pytest.mark.parametrize("self_target", [False, True])
def test_compaction_from_outside_to_just_below_high_lets_the_next_crossing_ask(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    """The drop itself arms the next request: it needs no growth step behind the compaction."""
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    _checkpoint_policy(rig, action="none", self_action="none")

    def sample(tokens: int) -> int:
        watch.mono += 10
        watch.observe(tokens, session_id=watch.session_id, window=1_000_000)
        return len(_requests(rig, watch.target_uuid))

    assert sample(950_000) == 1
    assert _decline(watch, "no-1", "Nearly done.")["state"] == "done"
    assert sample(960_000) == 1
    watch.mono += 10
    boundary = watch.turn.system(
        watch.now, "compact_boundary", compactMetadata={"trigger": "manual"}
    )
    append(watch.transcript, [boundary])
    assert [sample(299_000), sample(301_000)] == [1, 2]


@pytest.mark.parametrize("self_target", [False, True])
@pytest.mark.parametrize(
    ("before", "after", "step"),
    [
        (700_000, 320_000, 50_000),
        (980_000, 920_000, 50_000),
        (980_000, 860_000, 40_000),  # Out of pressure, so entering it again escalates.
    ],
)
def test_reduction_that_stays_high_rearms_after_growth(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    self_target: bool,
    before: int,
    after: int,
    step: int,
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)

    def sample(tokens: int) -> int:
        watch.observe(tokens, session_id=watch.session_id, window=1_000_000)
        return len(_requests(rig, watch.target_uuid))

    assert sample(before) == 1
    assert watch.send_checkpoint("compact-1", "Continue.")["state"] == "done"
    watch.state("idle")
    sample(before)
    watch.complete(post_tokens=after)
    sample(before)
    assert len(watch.turns) == 2
    # Gathered before the action ended: neither a baseline nor growth.
    assert sample(before + 60_000 if before < 900_000 else 990_000) == 1
    watch.mono += 10
    assert [sample(after), sample(after + step - 1)] == [1, 1]
    assert sample(after + step) == 2
    assert watch.send_checkpoint("compact-2", "Continue again.")["state"] == "done"


@pytest.mark.parametrize("self_target", [False, True])
def test_failed_delivery_of_the_next_request_is_retried(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    first = _requests(rig, watch.target_uuid)[-1]
    watch.mono += 61

    def fail(*args: object, **kwargs: object) -> str:
        raise OSError("disk full")

    with monkeypatch.context() as broken:
        broken.setattr(outbox, "deliver", fail)
        watch.sample()
    assert _requests(rig, watch.target_uuid)[-1] == first
    assert watch.events() == []
    watch.sample()
    assert _requests(rig, watch.target_uuid)[-1] != first
    kinds = [e["kind"] for e in watch.events() if e["kind"] != "message"]
    assert kinds == ["checkpoint-failed", "checkpoint-requested"]
    assert watch.send_checkpoint("after-retry", "Continue.")["state"] == "done"


@pytest.mark.parametrize("self_target", [False, True])
@pytest.mark.parametrize("unreadable", ["user.jailbee.orchestration.grant", "volatile.uuid"])
def test_unreadable_live_state_does_not_consume_the_request(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, unreadable: str
) -> None:
    from jailbee.incus import IncusError

    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.sample()
    readable = rig.incus.config_get_checked.side_effect

    def broken(full: str, key: str) -> object:
        if key == unreadable:
            raise IncusError("connection reset")
        return readable(full, key)

    rig.incus.config_get_checked.side_effect = broken
    refused = watch.send_checkpoint("transient", "Continue.")
    assert refused["state"] == "refused"
    assert "could not be checked; send it again" in str(refused["detail"])
    rig.incus.config_get_checked.side_effect = readable
    assert watch.send_checkpoint("again", "Continue.")["state"] == "done"
    watch.state("idle")
    watch.sample()
    assert watch.turns == ["/compact"]


def test_orchestrator_cannot_send_a_request_reply_to_a_child(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=True)
    watch.sample()
    reply = watch.send_checkpoint("misdirected", "Continue.", to="kid")
    assert reply["state"] == "refused"
    assert "leave out `to`" in str(reply["detail"])
    assert not any(row.from_name == "orch" for row in rig.store.history("kid-uuid"))
    assert watch.send_checkpoint("own", "Continue.")["state"] == "done"


def test_request_with_unknown_window_ignores_percentage_thresholds(rig: Rig) -> None:
    from jailbee.context_levels import ContextLevelRule

    _checkpoint_policy(rig, action="none")
    watch = ContextWatch(rig)
    rules = (
        ContextLevelRule(model="claude-opus-*", warn=["50k", "1%"], high=["100k", "1%"]),
        ContextLevelRule(model="*", warn="1k", high="2k"),
    )
    for window in (None, 0):
        watch.observe(99_999, window=window, model="claude-opus-5-5", rules=rules)
    watch.observe(None, window=None)
    assert watch.alerts() == []
    watch.observe(100_000, window=0, model="claude-opus-5-5", rules=rules)
    (alert,) = watch.alerts()
    assert "100,000 tokens (window size unknown)" in str(alert["body"])
    assert "Context optimization opportunity" in str(alert["body"])


def test_stale_high_reading_requests_nothing(rig: Rig) -> None:
    _checkpoint_policy(rig, action="none")
    watch = ContextWatch(rig)
    watch.observe(180_000, age=91)
    assert watch.alerts() == []
    watch.observe(180_000, age=90)
    assert len(watch.alerts()) == 1


@pytest.mark.parametrize("phase", ["awaiting", "pending"])
def test_review_policy_change_reports_cancelled(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    from jailbee.orchestration import labels

    watch = CompactWatch(rig, monkeypatch)
    watch.sample()
    watch.events()
    if phase == "pending":
        assert watch.send_checkpoint("change-policy", "Continue.")["state"] == "done"
        watch.events()
    watch.child["config"][labels.CHECKPOINT] = "none"
    watch.sample()
    events = watch.events()
    assert any(
        e.get("outcome") == "cancelled" and "action changed" in str(e.get("detail")) for e in events
    ), events
    assert watch.turns == []


def test_review_received_after_policy_change_does_not_restart(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.orchestration import labels

    watch = CompactWatch(rig, monkeypatch)
    watch.child["config"][labels.CHECKPOINT] = "none"
    watch.sample()
    watch.events()
    watch.child["config"][labels.CHECKPOINT] = "fresh"
    rig.memory.contexts["kid-uuid"].sender.config[labels.CHECKPOINT] = "fresh"
    assert watch.send_checkpoint("changed-at-receipt", "Continue.")["state"] == "refused"
    events = watch.events()
    assert any(e.get("outcome") == "cancelled" for e in events), events
    watch.sample()
    assert watch.turns == []


@pytest.mark.parametrize("change", ["finished", "destroy", "action"])
def test_review_compact_rechecks_state_under_lock(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    from jailbee import agent_input
    from jailbee.orchestration import labels

    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    watch.state("idle")
    send = agent_input.send
    original = rig.incus.config_get_checked.side_effect

    def mutate(*args, **kwargs):
        key, value = {
            "finished": (labels.STATE, "done"),
            "destroy": (labels.PENDING_DESTROY, "yes"),
            "action": (labels.CHECKPOINT, "none"),
        }[change]
        rig.incus.config_get_checked.side_effect = lambda name, field: (
            value if name == "proj-kid" and field == key else original(name, field)
        )
        return send(*args, **kwargs)

    monkeypatch.setattr(agent_input, "send", mutate)
    watch.sample()
    events = watch.events()
    assert watch.turns == []
    assert any(e.get("kind") == "checkpoint-failed" for e in events), events


def test_review_fresh_rejects_oversized_continuation(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.orchestration.protocol import MAX_PROMPT_BYTES

    watch = CompactWatch(rig, monkeypatch)
    _checkpoint_policy(rig, action="fresh")
    watch.sample()
    watch.events()
    assert watch.send_checkpoint("large-note", "x" * MAX_PROMPT_BYTES)["state"] == "done"
    watch.end_turn()
    watch.events()
    watch.sample()
    events = watch.events()
    assert any(
        e.get("outcome") == "refused" and "size limit" in str(e.get("detail")) for e in events
    ), events


def test_review_fallback_retries_busy_child(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    from jailbee import initial_prompt
    from jailbee.orchestration import actions, agent_session, agent_watch

    watch = CompactWatch(rig, monkeypatch, agent="codex")
    monkeypatch.setattr(initial_prompt, "prompt_problem", lambda *a: None)
    monkeypatch.setattr(actions, "live_job_kind", lambda name: None)
    launches: list[object] = []
    monkeypatch.setattr(agent_session, "relaunch", lambda *a, **k: launches.append(a))
    watch.checkpoint()
    watch.end_turn()
    watch.sample()
    watch.events()
    monkeypatch.setattr(agent_watch, "restart_idle_evidence", lambda *a, **k: idle_evidence())
    watch.sample()
    assert len(launches) == 1


def test_fallback_fresh_timeout_accepts_a_checkpoint_for_the_next_request(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An offered fallback stays the offered action in the next request."""
    from jailbee import initial_prompt
    from jailbee.orchestration import actions, agent_session, agent_watch

    watch = CompactWatch(rig, monkeypatch, agent="codex")
    monkeypatch.setattr(initial_prompt, "prompt_problem", lambda *a: None)
    monkeypatch.setattr(actions, "live_job_kind", lambda name: None)
    launches: list[object] = []
    monkeypatch.setattr(agent_session, "relaunch", lambda *a, **k: launches.append(a))
    monkeypatch.setattr(agent_watch, "restart_idle_evidence", lambda *a, **k: BUSY)
    watch.checkpoint()
    watch.sample()
    watch.events()
    watch.mono += 60
    watch.sample()
    events = {e["kind"]: e for e in watch.events()}
    assert events["checkpoint-requested"]["action"] == "fresh"
    assert "Effective follow-up action: fresh." in str(watch.alerts()[-1]["body"])
    assert watch.send_checkpoint("compact-2", "Resume.")["state"] == "done"
    watch.end_turn()
    assert not any(e["kind"] == "checkpoint-applied" for e in watch.events())
    monkeypatch.setattr(agent_watch, "restart_idle_evidence", lambda *a, **k: idle_evidence())
    watch.sample()
    assert len(launches) == 1


def test_review_non_claude_self_fallback_is_explicit(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch, agent="codex", self_target=True)
    watch.sample()
    events = watch.events()
    assert any(
        e["kind"] == "checkpoint-fallback" and e["action"] == "none" and "codex" in str(e["detail"])
        for e in events
    ), events
    assert "Effective follow-up action: none." in str(watch.alerts()[0]["body"])


def test_review_late_checkpoint_reports_outcome(rig: Rig) -> None:
    _checkpoint_policy(rig, action="compact", timeout="45s")
    watch = ContextWatch(rig)
    rig.dispatch.return_value = Outcome("done", "delivered")
    watch.follow()
    watch.observe(180_000)
    watch.events()
    request = _requests(rig, watch.target_uuid)[-1]
    watch.mono += 46
    watch.observe(180_000)
    watch.events()
    late = watch.send_checkpoint("late-review", "Continue.", request=request)
    assert late["state"] == "refused"
    watch.observe(180_000)
    events = watch.events()
    assert any(e["kind"] == "checkpoint-late" for e in events), events


def test_checkpoint_ineffective_compact_continues_once_but_does_not_loop(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    watch.state("idle")
    watch.sample()
    watch.complete(post_tokens=185_000)
    watch.sample()
    assert len(watch.turns) == 2
    assert watch.turns[0] == "/compact"
    assert "Your checkpoint text:" in watch.turns[1]
    assert [e["kind"] for e in watch.events()] == ["checkpoint-applied", "checkpoint-ineffective"]
    watch.sample(None)
    watch.sample(140_000)  # Its snapshot predates the completed compaction.
    watch.sample()
    assert len(watch.alerts()) == 1
    assert watch.send_checkpoint("unsolicited", "Do not repeat.")["state"] == "refused"
    watch.sample()
    assert len(watch.turns) == 2
    assert [e["kind"] for e in watch.events() if e["kind"] != "message"] == ["checkpoint-not-used"]
    watch.mono += 3
    watch.sample(140_000)
    watch.sample()
    assert len(watch.alerts()) == 2
    assert [e["kind"] for e in watch.events()] == ["checkpoint-requested"]
    assert watch.send_checkpoint("rearmed", "Continue again.")["state"] == "done"
    watch.sample()
    assert watch.turns[2:] == ["/compact"]


@pytest.mark.parametrize("change", ["process", "auto", "old-boundary", "busy"])
def test_checkpoint_compact_does_not_continue_on_unrelated_evidence(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    watch.state("idle")
    watch.sample()
    watch.complete(
        trigger="auto" if change == "auto" else "manual",
        after=-1 if change == "old-boundary" else 1,
    )
    if change == "process":
        watch.state("idle", start=456)
    elif change == "busy":
        watch.state("busy")
    watch.sample()
    assert watch.turns == ["/compact"]


@pytest.mark.parametrize("action", ["none", "off", "fresh"])
def test_pending_compaction_is_cancelled_when_policy_changes(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    from jailbee.orchestration import labels

    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    watch.child["config"][labels.CHECKPOINT] = action
    watch.state("idle")
    watch.sample()
    assert watch.turns == []


def test_fresh_checkpoint_cannot_restart_after_done(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.orchestration import actions, labels
    from jailbee.orchestration.grant import Grant

    _turn_ended(monkeypatch)
    _checkpoint_policy(rig, action="fresh")
    monkeypatch.setattr("jailbee.agent_input.live_sessions", lambda *args: [recorded_session()])
    rig.dispatch.side_effect = actions.dispatch
    watch = ContextWatch(rig)
    watch.orch["config"][labels.GRANT] = Grant.model_validate(
        {"max_running_children": 2, "operations": ["message", "spawn", "restart"]}
    ).to_label()
    launches: list[object] = []
    monkeypatch.setattr(actions, "handle_restart", lambda *a, **k: launches.append(a))
    watch.observe(180_000)
    assert watch.send_checkpoint("cp", "progress")["state"] == "done"
    ctx = rig.memory.contexts["kid-uuid"]
    rig.dispatch.side_effect = None
    rig.dispatch.return_value = Outcome("done", "accepted")
    result = socket_ops.handle_send(
        ctx,
        rig.memory,
        rig.store,
        manifest=_message("done", kind="done"),
        body=None,
        wait=True,
        is_connected=lambda: True,
    )
    assert result["state"] in ("done", "queued"), result
    watch.observe(180_000)
    assert launches == []


@pytest.mark.parametrize("change", ["grant", "destroy"])
def test_fresh_checkpoint_rechecks_safety_at_launch(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    from jailbee import initial_prompt
    from jailbee.orchestration import actions, agent_session, agent_watch, labels
    from jailbee.orchestration.grant import Grant

    _turn_ended(monkeypatch)
    _checkpoint_policy(rig, action="fresh")
    monkeypatch.setattr("jailbee.agent_input.live_sessions", lambda *args: [recorded_session()])
    rig.dispatch.side_effect = actions.dispatch
    watch = ContextWatch(rig)
    watch.orch["config"][labels.GRANT] = Grant.model_validate(
        {"max_running_children": 2, "operations": ["message", "spawn", "restart"]}
    ).to_label()
    monkeypatch.setattr(initial_prompt, "prompt_problem", lambda *a: None)
    monkeypatch.setattr(actions, "live_job_kind", lambda name: None)
    launches: list[object] = []
    monkeypatch.setattr(agent_session, "relaunch", lambda *a, **k: launches.append(a))

    probes: list[bool] = []
    armed = False

    def probe(*args: object, **kwargs: object) -> agent_watch.AgentStatus:
        if armed:
            probes.append(True)
            if change == "grant":
                watch.orch["config"][labels.GRANT] = _orch()["config"][labels.GRANT]
            else:
                watch.child["config"][labels.PENDING_DESTROY] = "1"
        return idle_evidence().status

    monkeypatch.setattr(agent_watch, "probe", probe)
    monkeypatch.setattr(agent_watch, "restart_idle_evidence", lambda *a, **k: idle_evidence())
    watch.observe(180_000)
    assert watch.send_checkpoint("cp", "progress")["state"] == "done"
    armed = True
    watch.observe(180_000)
    assert probes
    assert launches == []
    watch.follow()
    events = watch.events()
    assert any(
        e.get("kind") == "checkpoint-applied"
        and ("restart is not in the current grant" if change == "grant" else "pending destroy")
        in str(e.get("detail"))
        for e in events
    ), events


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


def _fresh_busy_watch(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> tuple[ContextWatch, list]:
    """A fresh-checkpoint child whose agent never becomes idle (e.g. a dev server)."""
    from jailbee.orchestration import actions, labels
    from jailbee.orchestration.grant import Grant

    _turn_ended(monkeypatch)
    _checkpoint_policy(rig, action="fresh", timeout="45s", max_attempts=2)
    monkeypatch.setattr("jailbee.agent_input.live_sessions", lambda *args: [recorded_session()])
    rig.dispatch.side_effect = actions.dispatch
    watch = ContextWatch(rig)
    watch.orch["config"][labels.GRANT] = Grant.model_validate(
        {"max_running_children": 2, "operations": ["message", "spawn", "restart"]}
    ).to_label()
    attempts: list[object] = []
    monkeypatch.setattr(
        actions,
        "checkpoint_restart",
        lambda ctx, manifest, session_id, **kwargs: (
            attempts.append(manifest)
            or actions.CheckpointWaiting(f"child `kid` is working ({BUSY})", BUSY)
        ),
    )
    watch.follow()
    return watch, attempts


BUSY = "busy: non-waiter process `gradle` (pid 77)"


def test_fresh_checkpoint_timeout_makes_a_new_request_with_the_reason(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#257: a fresh restart that never sees an idle agent must not strand the child."""
    watch, attempts = _fresh_busy_watch(rig, monkeypatch)
    watch.observe(180_000)
    assert [e["kind"] for e in watch.events()] == ["checkpoint-requested"]
    assert watch.send_checkpoint("cp-1", "Resume from the gradle results.")["state"] == "done"
    watch.events()
    watch.observe(180_000)
    assert attempts and watch.events() == []
    assert len(watch.alerts()) == 1

    watch.mono += 60
    watch.observe(180_000)
    events = {e["kind"]: e for e in watch.events()}
    assert set(events) == {"checkpoint-failed", "checkpoint-requested"}
    failed = events["checkpoint-failed"]
    assert failed["action"] == "fresh" and events["checkpoint-requested"]["action"] == "fresh"
    assert "timed out" in str(failed["detail"])
    assert f"child `kid` is working ({BUSY})" in str(failed["detail"])
    # The reason and the new request in one message.
    assert len(watch.alerts()) == 2
    notice = watch.alerts()[-1]
    assert notice["kind"] == "note"
    text = str(notice["body"])
    assert f"not applied (timed out waiting for the agent to become idle ({BUSY}))" in text
    assert "child `kid`" not in text and "wait for accepted done" not in text
    assert "Continue the work in this session" in text
    deadline = (watch.now + timedelta(seconds=45)).strftime("%Y-%m-%d %H:%M:%S UTC")
    assert f"Answer request {_requests(rig, 'kid-uuid')[-1]} by {deadline}" in text

    # Context is still high, but nothing re-requests a checkpoint while one is open.
    watch.mono += 1
    watch.observe(180_000)
    assert watch.events() == [] and len(watch.alerts()) == 2

    # The new request accepts a checkpoint; the last attempt's timeout is final.
    assert watch.send_checkpoint("cp-2", "Resume again.")["state"] == "done"
    watch.events()
    watch.mono += 60
    watch.observe(180_000)
    events = [(e["kind"], e.get("quiet", False)) for e in watch.events()]
    assert events == [("message", False), ("checkpoint-failed", True)]
    assert len(watch.alerts()) == 3
    final = str(watch.alerts()[-1]["body"])
    assert "not applied" in final and "Answer request" not in final
    assert "no further request follows now: continue working" in final


def test_fresh_checkpoint_never_idle_sends_a_bounded_number_of_messages(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Never-ending background work: the child is woken a fixed number of times, not per period."""
    watch, attempts = _fresh_busy_watch(rig, monkeypatch)
    sent = 0
    for _ in range(60):  # 20 timeout periods, sampled every 15 s.
        watch.observe(180_000)
        alerts = watch.alerts()
        # A child that obeys every message sends a checkpoint after each one.
        if len(alerts) > sent:
            sent = len(alerts)
            watch.send_checkpoint(f"cp-{sent}", "Resume.")
        watch.events()
        watch.mono += 15
    watch.observe(180_000)
    # Two requests and the final note.
    assert len(watch.alerts()) == 3
    assert len(attempts) >= 2

    # A context drop re-arms the cycle as usual.
    watch.observe(10_000)
    watch.mono += 1
    watch.observe(180_000)
    assert len(watch.alerts()) == 4


def test_fresh_checkpoint_timeout_after_a_context_drop_asks_for_nothing(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Context dropped (e.g. auto-compaction) while waiting: final note, normal re-arm."""
    watch, _ = _fresh_busy_watch(rig, monkeypatch)
    watch.observe(180_000)
    assert watch.send_checkpoint("cp-1", "Resume.")["state"] == "done"
    watch.events()
    watch.mono += 60
    watch.observe(10_000)
    assert [e["kind"] for e in watch.events()] == ["checkpoint-failed"]
    assert len(watch.alerts()) == 2
    final = str(watch.alerts()[-1]["body"])
    assert "Answer request" not in final
    assert "no further request follows now: continue working" in final

    # The drop itself re-armed the cycle: the next high crossing is a new request.
    watch.mono += 1
    watch.observe(180_000)
    assert [e["kind"] for e in watch.events()] == ["checkpoint-requested"]
    assert len(watch.alerts()) == 3


def test_next_request_follows_the_failure_before_it(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A follower that missed the original request reads the new one after the failure."""
    watch, _ = _fresh_busy_watch(rig, monkeypatch)
    watch.observe(180_000)
    assert watch.send_checkpoint("cp-1", "Resume.")["state"] == "done"
    watch.mono += 60
    watch.observe(180_000)
    kinds = [e["kind"] for e in watch.events()]
    relevant = [k for k in kinds if k in ("checkpoint-requested", "checkpoint-failed")]
    assert relevant == ["checkpoint-failed", "checkpoint-requested"]


def _advance(watch: ContextWatch, seconds: float = 1) -> None:
    """What the broker's request loop does between two rounds."""
    from jailbee.orchestration import executor

    watch.mono += seconds
    executor.advance_checkpoints(watch.rig.memory)


def _notes(watch: CompactWatch) -> list[str]:
    return [str(a["body"]) for a in watch.alerts() if "not applied" in str(a["body"])]


@pytest.mark.parametrize("self_target", [False, True])
def test_checkpoint_is_carried_out_between_rounds(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint("Continue here.")
    calls = len(rig.incus.exec.call_args_list)
    _advance(watch)
    assert watch.turns == []
    assert len(rig.incus.exec.call_args_list) == calls  # An open turn needs no look inside.
    watch.state("idle")
    _advance(watch)
    assert watch.turns == ["/compact"]
    calls = len(rig.incus.exec.call_args_list)
    _advance(watch)
    assert len(rig.incus.exec.call_args_list) == calls  # Nor does a running compaction.
    watch.complete()
    _advance(watch)
    assert len(watch.turns) == 2 and "«Continue here.»" in watch.turns[1]
    assert _notes(watch) == []


def _new_work(watch: CompactWatch, kind: str) -> None:
    now, turn = watch.now, watch.turn
    records = {
        "message": lambda: [turn.user(now, "Do this instead.")],
        "queued": lambda: [turn.queue(now, "enqueue", "Do this instead.")],
        "background": lambda: [turn.queue(now, "enqueue", "<task-notification>")],
        "tool": lambda: [turn.bash(now, "make test", "toolu_other")],
        "turn": lambda: turn.end(now),
        "inbox": lambda: [],
    }[kind]()
    append(watch.transcript, records)
    if kind == "inbox":
        item = {"version": 1, "id": "h-task", "type": "message", "kind": "note", "body": "Task."}
        watch.rig.store.insert_item(watch.target_uuid, watch.target, item, now=time.time())


@pytest.mark.parametrize("self_target", [False, True])
@pytest.mark.parametrize("action", ["compact", "fresh"])
@pytest.mark.parametrize("kind", ["message", "queued", "background", "tool", "turn", "inbox"])
def test_newer_work_ends_the_permission(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, action: str, kind: str
) -> None:
    from jailbee.orchestration import actions

    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    values = {"action": "off", "self_action": action} if self_target else {"action": action}
    _checkpoint_policy(rig, timeout="45s", **values)
    restarts: list[object] = []
    monkeypatch.setattr(actions, "checkpoint_restart", lambda *a, **k: restarts.append(a))
    monkeypatch.setattr("jailbee.agent_input.restart_session", lambda *a, **k: restarts.append(a))
    watch.checkpoint()
    watch.end_turn()
    _new_work(watch, kind)
    watch.state("idle")
    _advance(watch)
    watch.sample()
    assert _notes(watch) == []  # Held: a `done` or a compaction may still explain it.
    assert [e for e in watch.events() if e["kind"] == "checkpoint-failed"] == []
    _advance(watch, 4)
    assert _notes(watch) == []
    _advance(watch, 1)
    (note,) = _notes(watch)
    assert "newer work took over" in note
    assert "Continue the work in this session" in note
    (failed,) = [e for e in watch.events() if e["kind"] == "checkpoint-failed"]
    assert "newer work took over" in str(failed["detail"])
    append(watch.transcript, watch.turn.end(watch.now))
    for _ in range(3):  # Idle again later: the old note stays void.
        _advance(watch)
        watch.sample()
    assert (watch.turns, restarts) == ([], [])


@pytest.mark.parametrize("self_target", [False, True])
@pytest.mark.parametrize("kind", ["queued", "inbox"])
def test_newer_work_is_noticed_under_the_pane_lock(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, kind: str
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    watch.state("idle")
    probes = 0

    def arrive(container: str, cmd: list[str], **kwargs: object) -> str:
        nonlocal probes
        if container == watch.target and cmd[-1] in ("--background", str(watch.start)):
            probes += 1
            if probes == 2:
                _new_work(watch, kind)
        return watch.execute(container, cmd, **kwargs)

    rig.incus.exec.side_effect = arrive
    _advance(watch)
    assert probes == 2
    assert watch.turns == []
    _advance(watch)
    _advance(watch, 5)
    assert watch.turns == []
    assert len(_notes(watch)) == 1


def test_self_restart_notices_newer_work_under_the_pane_lock(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee import agent_input

    watch = CompactWatch(rig, monkeypatch, self_target=True)
    _checkpoint_policy(rig, action="off", self_action="fresh", timeout="45s")
    refusals: list[object] = []

    def restart(*args: object, before_restart: Callable[[], object], **kwargs: object) -> object:
        _new_work(watch, "inbox")  # Leaves the idle evidence as it was.
        refusals.append(refusal := before_restart())
        return refusal or agent_input.RestartOutcome("restarted", "restarted")

    monkeypatch.setattr(agent_input, "restart_session", restart)
    watch.checkpoint()
    watch.state("idle")
    _advance(watch)
    assert refusals == [agent_input.Outcome("waiting", "a new inbox message arrived")]
    _advance(watch)
    _advance(watch, 5)
    assert len(refusals) == 1
    assert len(_notes(watch)) == 1


def _fresh_child(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> tuple[CompactWatch, list[str], list[Callable[[], None]]]:
    """A child whose agent-only restart runs for real, down to the tmux calls."""
    from jailbee import initial_prompt, tmux
    from jailbee.orchestration import actions, agent_session, agent_watch

    watch = CompactWatch(rig, monkeypatch)
    _checkpoint_policy(rig, action="fresh", timeout="45s")
    monkeypatch.setattr(initial_prompt, "prompt_problem", lambda *a: None)
    monkeypatch.setattr(initial_prompt, "write_prompt", lambda *a, **k: None)
    monkeypatch.setattr(actions, "live_job_kind", lambda name: None)
    monkeypatch.setattr(agent_session.lifecycle, "container_repo_dir", lambda *a: "/work/test")
    monkeypatch.setattr(agent_session, "child_env", lambda *a: {})
    step = MagicMock(run="claude")
    step.name = "claude"
    monkeypatch.setattr(agent_session.autostart, "agent_autostart_steps", lambda *a, **k: [step])
    monkeypatch.setattr(
        agent_session.autostart, "_step_invocation", lambda *a: ({}, "/work/test", 60)
    )
    done: list[str] = []
    monkeypatch.setattr(tmux, "kill_window", lambda *a, **k: done.append("kill"))
    monkeypatch.setattr(tmux, "ensure_session", lambda *a, **k: None)
    monkeypatch.setattr(tmux, "launch_step", lambda *a, **k: done.append("launch"))
    # Run once each, right before the last idle check of the relaunch.
    late: list[Callable[[], None]] = []
    probe, probes = agent_watch.probe, 0

    def probing(*args: Any, **kwargs: Any) -> object:
        nonlocal probes
        probes += 1
        if probes % 2 == 0 and late:
            late.pop(0)()
        return probe(*args, **kwargs)

    watch.checkpoint("Resume the tests.")
    watch.state("idle")
    monkeypatch.setattr(agent_watch, "probe", probing)
    return watch, done, late


def test_restart_is_tried_again_after_the_idle_evidence_changed(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.orchestration.watch import WatchEntry, load_watch, register

    watch, done, late = _fresh_child(rig, monkeypatch)
    entry = WatchEntry("first", "proj-kid", "spawn", watch.now.isoformat(), supervise=True)
    register(rig.root, "proj-orch", entry)
    # The agent's session file is rewritten between the two looks, as after a turn end.
    late.append(lambda: append(watch.transcript, watch.turn.metadata()))
    late.append(lambda: setattr(watch, "mono", watch.mono + 1) or watch.state("idle"))
    _advance(watch)
    _advance(watch)
    assert late == [] and done == []
    assert load_watch(rig.root)["proj-orch"] == [entry]  # The running agent is still watched.
    assert _notes(watch) == []
    _advance(watch, 5)  # The pause grows with the time that the last look took.
    assert done == ["kill", "launch"]
    assert load_watch(rig.root)["proj-orch"][0].kind == "restart"
    _advance(watch)
    assert done == ["kill", "launch"]
    assert any(e.get("outcome") == "started" for e in watch.events())


def test_restart_that_never_settles_releases_the_agent(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch, done, late = _fresh_child(rig, monkeypatch)
    for _ in range(80):
        late.append(lambda: setattr(watch, "mono", watch.mono + 1) or watch.state("idle"))
    for _ in range(70):
        _advance(watch)
    assert done == []
    (note,) = _notes(watch)
    assert "idle evidence changed before relaunch" in note


def test_child_restart_notices_newer_work_at_the_last_check(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch, done, late = _fresh_child(rig, monkeypatch)
    late.append(lambda: _new_work(watch, "inbox"))
    _advance(watch)
    assert late == [] and done == []
    _advance(watch)
    _advance(watch, 5)
    assert done == []
    (note,) = _notes(watch)
    assert "a new inbox message arrived" in note


@pytest.mark.parametrize("self_target", [False, True])
def test_unproven_turn_authorizes_nothing_and_releases_the_agent(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    append(watch.transcript, [{"type": "brand-new-record", "sessionId": watch.session_id}])
    watch.state("idle")
    _advance(watch, 58)
    assert watch.turns == [] and _notes(watch) == []
    _advance(watch, 2)
    assert watch.turns == []
    (note,) = _notes(watch)
    assert "unrecognised record brand-new-record" in note


@pytest.mark.parametrize("self_target", [False, True])
@pytest.mark.parametrize("trigger", ["manual", "auto"])
@pytest.mark.parametrize("phase", ["asked", "deferred", "accepted"])
def test_compaction_by_someone_else_cancels_silently(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, trigger: str, phase: str
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.sample()
    request = _requests(rig, watch.target_uuid)[-1]
    if phase == "deferred":
        assert _defer(watch, "later")["state"] == "done"
    if phase == "accepted":
        assert watch.send_checkpoint("cp", "Old note.")["state"] == "done"
        watch.end_turn()
    watch.events()
    alerts = len(watch.alerts())
    watch.mono += 2
    boundary = watch.turn.system(
        watch.now, "compact_boundary", compactMetadata={"trigger": trigger}
    )
    append(watch.transcript, [boundary])
    watch.mono += 1
    watch.state("idle")
    if phase == "accepted":
        _advance(watch)
    watch.sample()  # Usage is still high.
    watch.mono += 70
    watch.sample()
    assert watch.turns == []
    assert len(watch.alerts()) == alerts
    assert [e for e in watch.events() if e["kind"] != "message"] == []
    refused = watch.send_checkpoint("late", "Old note.", request=request)
    assert refused["state"] == "refused"
    assert "compacted" in str(refused["detail"])


@pytest.mark.parametrize("kind", ["checkpoint", "decline", "defer"])
def test_receipt_of_an_answer_is_never_left_unread(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """Its notice would be new work and cancel the checkpoint it confirms."""
    watch = CompactWatch(rig, monkeypatch)
    watch.sample()
    message = _checkpoint_message(rig, watch.target_uuid, "quiet", "Because.")
    unread = [row.id for row in rig.store.unacked(watch.target_uuid)]
    reply = socket_ops.handle_send(
        rig.memory.contexts[watch.target_uuid],
        rig.memory,
        rig.store,
        manifest={**message, "kind": kind},
        body=None,
        wait=False,
        is_connected=lambda: True,
    )
    assert reply["state"] == "done"
    assert [row.id for row in rig.store.unacked(watch.target_uuid)] == unread


@pytest.mark.parametrize("self_target", [False, True])
@pytest.mark.parametrize("change", ["off", "none", "grant"])
def test_cancelled_action_releases_the_waiting_agent(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, change: str
) -> None:
    from jailbee.orchestration import labels

    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    watch.state("idle")
    if change == "grant":
        watch.orch["config"][labels.GRANT] = _orch()["config"][labels.GRANT]
    else:
        key = "self_action" if self_target else "action"
        _checkpoint_policy(rig, **{"action": "off", key: change})
    watch.sample()
    assert watch.turns == []
    (note,) = _notes(watch)
    assert "Continue the work in this session" in note


def test_done_cancels_an_accepted_checkpoint_silently(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    rig.dispatch.side_effect = None
    rig.dispatch.return_value = Outcome("done", "accepted")
    socket_ops.handle_send(
        rig.memory.contexts["kid-uuid"],
        rig.memory,
        rig.store,
        manifest=_message("finished", kind="done"),
        body=None,
        wait=True,
        is_connected=lambda: True,
    )
    watch.events()
    watch.state("idle")
    for _ in range(3):
        _advance(watch, 30)
    assert watch.turns == [] and _notes(watch) == []
    assert not any(e["kind"].startswith("checkpoint") for e in watch.events())
