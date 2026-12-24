"""Carry out a checkpoint's follow-up: a guarded `fresh` restart or `compact`."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from jailbee import agent_input
from jailbee.accounts.models import OfferedTurn
from jailbee.agents import primary_agent
from jailbee.context_levels import context_level
from jailbee.orchestration import agent_watch, labels
from jailbee.orchestration.checkpoint_messages import continuation
from jailbee.orchestration.protocol import new_host_id
from jailbee.orchestration.store import BrokerStore, store_path

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from jailbee.config import Config
    from jailbee.orchestration.actions import ActionContext, CheckpointWaiting, Node


@dataclass(frozen=True)
class Submitted:
    process: tuple[int, int]
    session_id: str
    at: datetime


@dataclass
class PendingAction:
    """An accepted checkpoint: permission for one action at the end of its turn."""

    note: str
    request: str
    # The agent and time that name the turn, and the newest inbox item it knew of.
    agent: str
    accepted_at: datetime
    inbox_seq: int
    # When the action must have started; once submitted, when it must be complete.
    deadline: float
    completion_seconds: float
    submitted: Submitted | None = None
    # Why the last attempt had to wait, reported if the action times out: the
    # orchestrator's detail and the bare reason told to the agent itself.
    waiting: str | None = None
    waiting_reason: str | None = None


def child_action(ctx: ActionContext, config: Mapping[str, str]) -> str:
    value = config.get(labels.CHECKPOINT)
    if value in ("fresh", "compact", "none", "off"):
        return value
    grant = ctx.raw_grant()
    if grant is not None and grant.checkpoint_action is not None:
        return grant.checkpoint_action
    return ctx.cfg.orchestration_view().repo.checkpoint.action


def self_action(ctx: ActionContext) -> str:
    grant = ctx.raw_grant()
    if grant is not None and grant.checkpoint_self_action is not None:
        return grant.checkpoint_self_action
    return ctx.cfg.orchestration_view().repo.checkpoint.self_action


START_LIMIT = 60.0
"""Seconds from acceptance within which the action must start."""

DEGRADED = "restart is not in the current grant"
FINISHED = "child is already finished or pending destroy"
IDLE_TIMEOUT = "timed out waiting for the agent to become idle"


def offered_turn(
    ctx: ActionContext, node: Node, pending: PendingAction, session_id: str | None, wall: float
) -> OfferedTurn:
    """What became of the turn that sent the checkpoint, from host-side evidence only."""
    from jailbee.accounts.adapters.base import get_adapter

    try:
        turn = get_adapter(pending.agent).offered_turn(
            ctx.cfg, session_id or "", pending.request, accepted_at=pending.accepted_at, now=wall
        )
        if turn.state not in ("superseded", "compacted") and BrokerStore(
            store_path(ctx.root)
        ).unacked(node.config["volatile.uuid"], after=pending.inbox_seq, limit=1):
            return OfferedTurn("superseded", "a new inbox message arrived")
        return turn
    except Exception:
        return OfferedTurn("unproven", "the session's records could not be read")


def not_offered(
    ctx: ActionContext, node: Node, pending: PendingAction, session_id: str | None, wall: float
) -> str | None:
    """Why the action must not run at this very moment, if so."""
    turn = offered_turn(ctx, node, pending, session_id, wall)
    if turn.state == "ended":
        return None
    return turn.detail or "the turn that sent the checkpoint has not ended"


def compact_command(cfg: Config, agent: str) -> str | None:
    """Only a supported agent definition may supply the pane command."""
    definition = cfg.claude if agent == "claude" else cfg.agents.get(agent)
    return definition.compact_command if definition is not None else None


def live_restart_context(ctx: ActionContext, *, self_target: bool = False) -> ActionContext | None:
    """The live grant if it allows a restart; an unreadable grant allows nothing."""
    try:
        return read_restart_context(ctx, self_target=self_target)
    except Exception:
        return None


def read_restart_context(ctx: ActionContext, *, self_target: bool = False) -> ActionContext | None:
    """Use the current label, clamped to the repo's cap, not the inventory grant."""
    if ctx.incus.config_get_checked(ctx.sender.full, "volatile.uuid") != ctx.sender.key:
        return None
    if self_target and ctx.incus.config_get_checked(ctx.sender.full, labels.SPAWNED_BY):
        return None
    raw = ctx.incus.config_get_checked(ctx.sender.full, labels.GRANT)
    sender = replace(ctx.sender, config={**ctx.sender.config, labels.GRANT: raw or ""})
    live = replace(ctx, sender=sender)
    grant = live.grant()
    return live if grant is not None and "restart" in grant.operations else None


def apply_fresh(
    ctx: ActionContext,
    child: Node,
    text: str,
    *,
    configured: str,
    still_offered: Callable[[], str | None],
    session_id: str | None = None,
) -> tuple[str, str, str] | CheckpointWaiting:
    from jailbee.orchestration import actions
    from jailbee.orchestration.protocol import RestartManifest

    live = live_restart_context(ctx)
    if live is None:
        return "none", "degraded", DEGRADED
    from jailbee.orchestration.protocol import MAX_PROMPT_BYTES

    if len(continuation(child, text).encode("utf-8")) > MAX_PROMPT_BYTES:
        return "fresh", "refused", "checkpoint continuation exceeds the prompt size limit"
    manifest = RestartManifest(
        version=1,
        id=new_host_id(),
        type="restart",
        child=child.short,
        prompt=continuation(child, text),
        agent_only=True,
    )
    from jailbee.agent_input import ContainerNotRunningError, live_sessions
    from jailbee.incus import IncusError

    try:
        sessions = live_sessions(ctx.cfg, ctx.incus, child.full)
        if session_id is None or len(sessions) != 1 or sessions[0].session_id != session_id:
            return "fresh", "refused", "child session could not be identified unambiguously"
    except (IncusError, ContainerNotRunningError):
        reason = "its session could not be checked"
        return actions.CheckpointWaiting(f"child `{child.short}`: {reason}", reason)

    def recheck() -> str | None:
        current = live_restart_context(ctx)
        if current is None:
            return DEGRADED
        try:
            override = ctx.incus.config_get_checked(child.full, labels.CHECKPOINT) or ""
        except IncusError:
            return "the checkpoint action could not be checked"
        if child_action(current, {labels.CHECKPOINT: override}) != configured:
            return "checkpoint action changed"
        return still_offered()

    outcome = actions.checkpoint_restart(live, manifest, session_id, still_offered=recheck)
    if isinstance(outcome, actions.CheckpointWaiting):
        return outcome
    return "fresh", outcome.state, outcome.detail


def apply_fresh_self(
    ctx: ActionContext,
    node: Node,
    session_id: str | None,
    text: str,
    *,
    configured: str,
    still_offered: Callable[[], str | None],
) -> tuple[str, str, str] | CheckpointWaiting:
    from jailbee.orchestration.actions import CheckpointWaiting

    if node != ctx.sender or ctx.role() != "orchestrator":
        return "fresh", "refused", "not the orchestrator's own session"
    if live_restart_context(ctx, self_target=True) is None:
        return "none", "degraded", DEGRADED
    if not labels.valid_session_id(session_id):
        return "fresh", "refused", "orchestrator session could not be identified"
    assert session_id is not None

    def idle() -> agent_watch.RestartIdleEvidence | str:
        status = agent_watch.probe_live_session(ctx.cfg, ctx.incus, node.full, session_id)
        return agent_watch.restart_idle_evidence(ctx.cfg, node.full, status, now=ctx.now)

    evidence = idle()
    if isinstance(evidence, str):
        return CheckpointWaiting(
            f"waiting for the orchestrator to become idle ({evidence})", evidence
        )
    if evidence.session.waiting_for:
        return "fresh", "waiting", "waiting for the orchestrator to become idle"
    if evidence.session.agent != "claude":
        return "none", "degraded", f"{evidence.session.agent} cannot restart; using none"

    def before_restart() -> agent_input.Outcome | None:
        if idle() != evidence:
            return agent_input.Outcome("waiting", "agent idle evidence changed before relaunch")
        live = live_restart_context(ctx, self_target=True)
        if live is None:
            return agent_input.Outcome("degraded", DEGRADED)
        if self_action(live) != configured:
            return agent_input.Outcome("failed", "checkpoint action changed")
        if (reason := still_offered()) is not None:
            return agent_input.Outcome("waiting", reason)
        return None

    outcome = agent_input.restart_session(
        ctx.cfg,
        ctx.incus.with_exec_timeout(15),
        node.full,
        session_id,
        prompt=continuation(node, text),
        before_restart=before_restart,
        expected_process=(evidence.session.pid, evidence.session.proc_start),
    )
    if outcome.code == "degraded":
        return "none", "degraded", outcome.message
    return (
        "fresh",
        {"restarted": "started", "waiting": "waiting", "pane_busy": "waiting"}.get(
            outcome.code, "refused"
        ),
        outcome.message,
    )


def is_live_child(ctx: ActionContext, child: Node) -> bool:
    return (
        ctx.incus.config_get_checked(child.full, "volatile.uuid") == child.key
        and ctx.incus.config_get_checked(child.full, labels.SPAWNED_BY) == ctx.sender.full
    )


def compact_step(
    ctx: ActionContext,
    child: Node,
    pending: PendingAction,
    clock: Callable[[], float],
    wall: Callable[[], float],
    *,
    self_target: bool = False,
    session_id: str | None = None,
) -> agent_input.Outcome:
    from jailbee.accounts.adapters.base import get_adapter

    expired = agent_input.Outcome(
        "failed",
        IDLE_TIMEOUT
        if pending.submitted is None
        else "timed out waiting for compaction to finish and the agent to become idle",
    )
    submitted = pending.submitted
    if submitted is None and clock() >= pending.deadline:
        return expired

    def wait_or_expire() -> agent_input.Outcome:
        if clock() >= pending.deadline:
            return expired
        return agent_input.Outcome("waiting", "waiting for idle agent or compaction")

    def now() -> datetime:
        return datetime.fromtimestamp(wall(), UTC)

    def probe() -> agent_watch.AgentStatus | None:
        if self_target:
            if child != ctx.sender or ctx.role() != "orchestrator":
                return None
            return agent_watch.probe_live_session(ctx.cfg, ctx.incus, child.full, session_id)
        status = agent_watch.probe(
            ctx.incus, child.full, uid=ctx.cfg.container_user.uid, background=True
        )
        if status is None:
            return None
        from jailbee.agent_input import ContainerNotRunningError, live_sessions
        from jailbee.incus import IncusError

        try:
            sessions = live_sessions(ctx.cfg, ctx.incus, child.full)
        except (IncusError, ContainerNotRunningError):
            return None
        return status if len(sessions) == 1 and sessions[0].session_id == session_id else None

    if not labels.valid_session_id(session_id):
        return agent_input.Outcome("failed", "checkpoint session could not be identified")
    status = probe()
    if status is None:
        return wait_or_expire()
    agent = status.agent
    if agent == "agent":
        agent = "claude" if child.config.get(labels.RUNNER) else primary_agent(ctx.cfg).name or ""
    command = compact_command(ctx.cfg, agent)
    if command is None and agent and pending.submitted is None:
        # The agent agreed to a compaction: never carry out another action on that reply.
        return agent_input.Outcome("failed", f"{agent} does not support compaction")
    evidence = agent_watch.restart_idle_evidence(ctx.cfg, child.full, status, now=now())
    if isinstance(evidence, str) or evidence.session.waiting_for:
        reason = (
            evidence if isinstance(evidence, str) else f"waiting for {evidence.session.waiting_for}"
        )
        pending.waiting_reason = reason
        pending.waiting = f"child `{child.short}` is working ({reason})"
        return wait_or_expire()
    session = evidence.session
    if session.session_id != session_id:
        return agent_input.Outcome("failed", "checkpoint session changed")
    assert session_id is not None
    process = (session.pid, session.proc_start)
    level = None
    if submitted is not None:
        if (process, session_id) != (submitted.process, submitted.session_id):
            return agent_input.Outcome("failed", "agent session changed during compaction")
        completion = get_adapter(session.agent).latest_compaction(
            ctx.cfg, session, now=now().timestamp()
        )
        # A local /compact can finish without a change to the session's idle timestamp.
        if completion is None or completion.at <= submitted.at:
            return wait_or_expire()
        level = context_level(
            completion.post_tokens,
            completion.window,
            evidence.activity.model,
            ctx.gcfg.context_levels,
        )
    elif command is None:
        return wait_or_expire()

    sent_at = now()

    def before_submit() -> agent_input.Outcome | None:
        nonlocal sent_at
        if not self_target:
            if not is_live_child(ctx, child):
                return agent_input.Outcome("failed", "child identity or ownership changed")
            live_state = {
                key: ctx.incus.config_get_checked(child.full, key) or ""
                for key in (
                    labels.STATE,
                    labels.DONE_SHA,
                    labels.LAST_IMPORT,
                    labels.PENDING_DESTROY,
                )
            }
            if labels.is_finished(live_state) or live_state[labels.PENDING_DESTROY]:
                return agent_input.Outcome("failed", FINISHED)
        current = agent_watch.restart_idle_evidence(ctx.cfg, child.full, probe(), now=now())
        if (
            isinstance(current, str)
            or current.session.waiting_for
            or (current.session.pid, current.session.proc_start, current.session.session_id)
            != (*process, session_id)
        ):
            return wait_or_expire()
        if (
            submitted is not None
            and get_adapter(current.session.agent).latest_compaction(
                ctx.cfg, current.session, now=now().timestamp()
            )
            != completion
        ):
            return wait_or_expire()
        live = live_restart_context(ctx, self_target=self_target)
        if live is None:
            return agent_input.Outcome("degraded", DEGRADED)
        if self_target:
            current_action = self_action(live)
        else:
            override = ctx.incus.config_get_checked(child.full, labels.CHECKPOINT) or ""
            current_action = child_action(live, {labels.CHECKPOINT: override})
        if current_action != "compact":
            return agent_input.Outcome("failed", "checkpoint action changed")
        # A submitted /compact gets one final guarded continuation attempt.
        if submitted is None:
            if clock() >= pending.deadline:
                return expired
            # The very last check: the transcript shows work that a process probe cannot.
            if (reason := not_offered(ctx, child, pending, session_id, wall())) is not None:
                pending.waiting = pending.waiting_reason = reason
                return wait_or_expire()
        sent_at = now()
        return None

    text = continuation(child, pending.note) if submitted is not None else command
    assert text is not None
    outcome = agent_input.send(
        ctx.cfg,
        ctx.incus.with_exec_timeout(15),
        child.full,
        session_id,
        text,
        before_submit=before_submit,
        expected_process=process,
    )
    if outcome.code in ("pane_busy", "waiting_at_dialog"):
        pending.waiting = pending.waiting_reason = outcome.message
        return wait_or_expire()
    if outcome.code != "delivered":
        return outcome
    if submitted is None:
        pending.submitted = Submitted(process, session_id, sent_at)
        pending.deadline = clock() + pending.completion_seconds
        return agent_input.Outcome("waiting", "waiting for idle agent or compaction")
    return (
        agent_input.Outcome("ineffective", "context is still high") if level == "high" else outcome
    )
