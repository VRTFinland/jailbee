"""Child checkpoint cycles, driven by the broker's children refresh."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from jailbee import agent_input
from jailbee.agents import primary_agent
from jailbee.context_levels import context_level, usage_text
from jailbee.orchestration import agent_watch, labels, outbox
from jailbee.orchestration.protocol import InboxMessage, new_host_id

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping

    from jailbee.config import Config
    from jailbee.orchestration.actions import ActionContext, CheckpointWaiting, Node
    from jailbee.orchestration.child_context import ChildRun, ContextUsage


log = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Submitted:
    process: tuple[int, int]
    session_id: str
    at: datetime


@dataclass
class _PendingAction:
    note: str
    deadline: float
    submitted: _Submitted | None = None
    # Why the last attempt had to wait, reported if the action times out: the
    # orchestrator's detail and the bare reason told to the agent itself.
    waiting: str | None = None
    waiting_reason: str | None = None


@dataclass
class _Cycle:
    # None once the checkpoint reply is no longer awaited.
    deadline: float | None
    action: str
    armed: bool = False
    pending: _PendingAction | None = None
    rearm_after: float = 0.0
    session_id: str | None = None
    fallback_from: str | None = None
    overdue: bool = False
    # A timed-out idle wait reopens the reply window once per request.
    reopened: bool = False
    closed_reason: str = "no checkpoint window is open"


@dataclass
class _Owner:
    cycles: dict[ChildRun, _Cycle] = field(default_factory=dict)
    # Keep one pending event of each kind per run across follower reconnects.
    events: dict[tuple[ChildRun, str], dict[str, object]] = field(default_factory=dict)

    def prune(self, runs: Collection[ChildRun]) -> None:
        for run in self.cycles.keys() - runs:
            del self.cycles[run]
        active_instances = {run[0] for run in runs}
        for key in list(self.events):
            if key[0][0] not in active_instances:
                del self.events[key]

    def notify(self, run: ChildRun, kind: str, child: str, **fields: object) -> None:
        # A newer event replaces an unread one of its kind and moves to the end, so it
        # is read after any event notified in between (e.g. a reopen after its failure).
        self.events.pop((run, kind), None)
        self.events[run, kind] = {"kind": kind, "child": child, **fields}


def child_action(ctx: ActionContext, config: Mapping[str, str]) -> str:
    value = config.get(labels.CHECKPOINT)
    if value in ("fresh", "compact", "none", "off"):
        return value
    grant = ctx.raw_grant()
    if grant is not None and grant.checkpoint_action is not None:
        return grant.checkpoint_action
    return ctx.cfg.orchestration_view().repo.checkpoint.action


def _self_action(ctx: ActionContext) -> str:
    grant = ctx.raw_grant()
    if grant is not None and grant.checkpoint_self_action is not None:
        return grant.checkpoint_self_action
    return ctx.cfg.orchestration_view().repo.checkpoint.self_action


class ChildCheckpoints:
    """One request per run and high crossing, without depending on a follower."""

    def __init__(self) -> None:
        self._owners: dict[str, _Owner] = {}
        self._self: dict[str, _Owner] = {}

    def prune(self, owners: Collection[str], children: Collection[str]) -> None:
        for cache in (self._owners, self._self):
            for key in cache.keys() - owners:
                del cache[key]
        for owner in self._owners.values():
            runs = {*owner.cycles, *(run for run, _ in owner.events)}
            owner.prune({run for run in runs if run[0] in children})

    def observe(
        self,
        ctx: ActionContext,
        nodes: Mapping[str, Node],
        identities: Mapping[str, ChildRun],
        readings: Mapping[str, ContextUsage],
        sample_times: Mapping[str, float | None],
        sessions: Mapping[str, str | None],
        finished: Collection[str],
        *,
        clock: Callable[[], float],
        wall: Callable[[], float],
        shared_uuids: Collection[str],
    ) -> list[str]:
        restarted: list[str] = []
        owner = self._owners.setdefault(ctx.sender.key, _Owner())
        owner.prune(set(identities.values()))
        mono = clock()
        for name, run in identities.items():
            child = nodes[name]
            action = child_action(ctx, child.config)
            if action == "off":
                if (cycle := owner.cycles.pop(run, None)) is not None and (
                    cycle.deadline is not None or cycle.pending is not None
                ):
                    owner.notify(
                        run,
                        "checkpoint-applied",
                        child.short,
                        action="off",
                        outcome="cancelled",
                        detail="action changed",
                    )
                continue
            uuid = child.config.get("volatile.uuid")
            if not child.running or not uuid or uuid in shared_uuids:
                owner.cycles.pop(run, None)
                continue
            if name in finished:
                if (cycle := owner.cycles.get(run)) is not None:
                    cycle.deadline = None
                    cycle.pending = None
                continue
            if _observe_run(
                ctx,
                child,
                owner,
                run,
                readings[name],
                sample_times[name],
                action,
                mono=mono,
                clock=clock,
                wall=wall,
                session_id=sessions[name],
            ):
                restarted.append(child.key)
        return restarted

    def observe_self(
        self,
        ctx: ActionContext,
        run: ChildRun,
        reading: ContextUsage,
        sampled_at: float | None,
        session_id: str | None,
        *,
        clock: Callable[[], float],
        wall: Callable[[], float],
        shared_uuids: Collection[str],
    ) -> bool:
        action = _self_action(ctx)
        node = ctx.sender
        if action == "off":
            owner = self._self.get(node.key)
            if (
                owner is not None
                and (cycle := owner.cycles.pop(run, None)) is not None
                and (cycle.deadline is not None or cycle.pending is not None)
            ):
                owner.notify(
                    run,
                    "checkpoint-applied",
                    node.short,
                    action="off",
                    outcome="cancelled",
                    detail="action changed",
                )
            return False
        if (
            ctx.role() != "orchestrator"
            or not node.running
            or not node.config.get("volatile.uuid")
            or node.key in shared_uuids
        ):
            if (owner := self._self.get(node.key)) is not None:
                owner.cycles.clear()
            return False
        owner = self._self.setdefault(node.key, _Owner())
        owner.prune({run})
        return _observe_run(
            ctx,
            node,
            owner,
            run,
            reading,
            sampled_at,
            action,
            mono=clock(),
            clock=clock,
            wall=wall,
            self_target=True,
            session_id=session_id,
        )

    def received(
        self,
        ctx: ActionContext,
        child: Node,
        run: ChildRun,
        text: str,
        *,
        mono: float,
        self_target: bool = False,
    ) -> str | None:
        action = _self_action(ctx) if self_target else child_action(ctx, child.config)
        owner = (self._self if self_target else self._owners).setdefault(ctx.sender.key, _Owner())

        def unused(reason: str) -> str:
            owner.notify(run, "checkpoint-not-used", child.short, detail=reason)
            return reason

        cycle = owner.cycles.get(run)
        if cycle is None:
            return unused("no checkpoint window is open")
        if cycle.deadline is not None and cycle.action in ("compact", "fresh"):
            if not labels.valid_session_id(cycle.session_id):
                self.cancel(ctx.sender.key, run, self_target=self_target, child=child.short)
                return unused("session is ambiguous")
            from jailbee.agent_input import ContainerNotRunningError, live_sessions
            from jailbee.incus import IncusError

            try:
                sessions = live_sessions(ctx.cfg, ctx.incus, child.full)
            except (IncusError, ContainerNotRunningError):
                sessions = []
            if len(sessions) != 1 or sessions[0].session_id != cycle.session_id:
                self.cancel(ctx.sender.key, run, self_target=self_target, child=child.short)
                return unused("session is ambiguous")
        if cycle.deadline is None:
            if cycle.overdue:
                cycle.overdue = False
                owner.notify(
                    run,
                    "checkpoint-late",
                    child.short,
                    action=cycle.action,
                    detail="checkpoint deadline expired",
                )
                return "late: checkpoint deadline expired"
            return unused(cycle.closed_reason)
        if mono >= cycle.deadline:
            cycle.deadline = None
            owner.notify(run, "checkpoint-overdue", child.short, action=cycle.action)
            owner.notify(
                run,
                "checkpoint-late",
                child.short,
                action=cycle.action,
                detail="checkpoint deadline expired",
            )
            return "late: checkpoint deadline expired"
        cycle.deadline = None
        cycle.closed_reason = "already used"
        if action != (cycle.fallback_from or cycle.action):
            owner.notify(
                run,
                "checkpoint-applied",
                child.short,
                action=action,
                outcome="cancelled",
                detail="action changed",
            )
            return unused("action changed")
        if cycle.action in ("compact", "fresh"):
            timeout = ctx.cfg.orchestration_view().repo.checkpoint.timeout_seconds
            cycle.armed = False
            cycle.pending = _PendingAction(text, mono + timeout)
        return None

    def unavailable(
        self, owner_key: str, run: ChildRun, child: str, reason: str, *, self_target: bool = False
    ) -> None:
        owner = (self._self if self_target else self._owners).setdefault(owner_key, _Owner())
        owner.notify(run, "checkpoint-not-used", child, detail=reason)

    def cancel(
        self,
        owner_key: str,
        run: ChildRun,
        *,
        self_target: bool = False,
        child: str | None = None,
    ) -> None:
        owner = (self._self if self_target else self._owners).get(owner_key)
        if owner is not None and (cycle := owner.cycles.get(run)) is not None:
            if child is not None and (cycle.deadline is not None or cycle.pending is not None):
                owner.notify(
                    run,
                    "checkpoint-applied",
                    child,
                    action=cycle.action,
                    outcome="cancelled",
                    detail="session is ambiguous",
                )
            cycle.deadline = None
            cycle.pending = None
            cycle.armed = False

    def take_events(self, owner_key: str) -> list[dict[str, object]]:
        events: list[dict[str, object]] = []
        for cache in (self._owners, self._self):
            if (owner := cache.get(owner_key)) is not None:
                events.extend(owner.events.values())
                owner.events.clear()
        return events


def _observe_run(
    ctx: ActionContext,
    node: Node,
    owner: _Owner,
    run: ChildRun,
    reading: ContextUsage,
    sampled_at: float | None,
    action: str,
    *,
    mono: float,
    clock: Callable[[], float],
    wall: Callable[[], float],
    self_target: bool = False,
    session_id: str | None = None,
) -> bool:
    cycle = owner.cycles.get(run)
    if cycle is not None:
        if session_id is not None and session_id != cycle.session_id:
            if cycle.deadline is not None or cycle.pending is not None:
                owner.notify(
                    run,
                    "checkpoint-applied",
                    node.short,
                    action=cycle.action,
                    outcome="cancelled",
                    detail="session changed",
                )
            owner.cycles.pop(run)
            return False
        if action != (cycle.fallback_from or cycle.action):
            if cycle.deadline is not None or cycle.pending is not None:
                owner.notify(
                    run,
                    "checkpoint-applied",
                    node.short,
                    action=action,
                    outcome="cancelled",
                    detail="action changed",
                )
            cycle.deadline = None
            cycle.pending = None
            cycle.overdue = False
        if cycle.pending is not None:
            # Ignore crossings during an in-flight action, including stale samples.
            return _advance_action(
                ctx,
                node,
                owner,
                run,
                cycle,
                clock,
                wall,
                reading,
                sampled_at,
                self_target=self_target,
            )
        if cycle.deadline is not None and mono >= cycle.deadline:
            cycle.deadline = None
            cycle.overdue = True
            owner.notify(run, "checkpoint-overdue", node.short, action=cycle.action)
        _rearm_on_drop(cycle, reading, sampled_at)
        if cycle.reopened and cycle.deadline is not None and cycle.armed:
            cycle.deadline = None
            cycle.closed_reason = "context dropped"
            owner.events.pop((run, "checkpoint-requested"), None)
    if reading["level"] != "high" or (cycle is not None and not cycle.armed):
        return False
    uuid = node.config["volatile.uuid"]
    effective = action
    if action in ("fresh", "compact"):
        if _live_restart_context(ctx, self_target=self_target) is None:
            effective = "none"
        else:
            status = (
                agent_watch.probe_live_session(ctx.cfg, ctx.incus, node.full, session_id)
                if self_target
                else agent_watch.probe(
                    ctx.incus, node.full, uid=ctx.cfg.container_user.uid, background=True
                )
            )
            if status is not None and status.agent not in ("", "agent"):
                if action == "compact" and compact_command(ctx.cfg, status.agent) is None:
                    effective = "none" if self_target else "fresh"
                elif action == "fresh" and self_target and status.agent != "claude":
                    effective = "none"
    # A second crossing can repeat the reminder, but it does not extend an open request.
    if cycle is not None and cycle.deadline is not None:
        cycle.armed = False
        deadline = cycle.deadline
    else:
        deadline = mono + ctx.cfg.orchestration_view().repo.checkpoint.timeout_seconds
        owner.cycles[run] = _Cycle(deadline, action, session_id=session_id)
    body = request_body(reading, effective, until=wall() + deadline - mono, self_target=self_target)
    _deliver_note(ctx, node, uuid, body)
    owner.notify(run, "checkpoint-requested", node.short, action=action, context=reading)
    return False


def _rearm_on_drop(cycle: _Cycle, reading: ContextUsage, sampled_at: float | None) -> None:
    """A fresh sample below high lets the next high crossing request a checkpoint."""
    if (
        reading["level"] in ("ok", "warn")
        and sampled_at is not None
        and sampled_at > cycle.rearm_after
    ):
        cycle.armed = True


_DEGRADED = "restart is not in the current grant"
_IDLE_TIMEOUT = "timed out waiting for the agent to become idle"


def compact_command(cfg: Config, agent: str) -> str | None:
    """Only a supported agent definition may supply the pane command."""
    definition = cfg.claude if agent == "claude" else cfg.agents.get(agent)
    return definition.compact_command if definition is not None else None


def _live_restart_context(ctx: ActionContext, *, self_target: bool = False) -> ActionContext | None:
    """Use the current label, clamped to the repo's cap, not the inventory grant."""
    try:
        if ctx.incus.config_get_checked(ctx.sender.full, "volatile.uuid") != ctx.sender.key:
            return None
        if self_target and ctx.incus.config_get_checked(ctx.sender.full, labels.SPAWNED_BY):
            return None
        raw = ctx.incus.config_get_checked(ctx.sender.full, labels.GRANT)
    except Exception:
        return None
    sender = replace(ctx.sender, config={**ctx.sender.config, labels.GRANT: raw or ""})
    live = replace(ctx, sender=sender)
    grant = live.grant()
    return live if grant is not None and "restart" in grant.operations else None


def _continuation(child: Node, note: str) -> str:
    branch = child.config.get("user.jailbee.branch", child.short)
    return (
        f"Continuing on branch {branch} after a context checkpoint. "
        f"Your checkpoint note: «{note}». Resume from there."
    )


def _notify_self_failure(child: Node, action: str, detail: str) -> None:
    from jailbee.notification_spool import instance_directory, spool_root
    from jailbee.notify import BODY_LIMIT, queue_notify

    body = "".join(char if char.isprintable() else " " for char in f"{action}: {detail}")
    try:
        queue_notify(
            "Self-checkpoint failed",
            body[:BODY_LIMIT],
            spool=instance_directory(spool_root(), child.key),
        )
    except (OSError, ValueError):
        log.warning("Could not queue self-checkpoint notification for %s", child.full)


def _fresh(
    ctx: ActionContext,
    child: Node,
    owner: _Owner,
    run: ChildRun,
    text: str,
    *,
    self_session: str | None = None,
    self_target: bool = False,
) -> bool | CheckpointWaiting:
    """True once restarted, False once settled otherwise, else why it must wait."""
    from jailbee.orchestration.actions import CheckpointWaiting

    try:
        if self_target:
            result = _fresh_self(ctx, child, self_session, text)
        else:
            result = apply_fresh(ctx, child, text, session_id=self_session)
    except Exception:
        result = ("fresh", "failed", "checkpoint restart could not be applied")
    if isinstance(result, CheckpointWaiting):
        return result
    action, outcome, detail = result
    if outcome == "waiting":
        return CheckpointWaiting(detail)
    owner.notify(
        run, "checkpoint-applied", child.short, action=action, outcome=outcome, detail=detail
    )
    if self_target and outcome in ("failed", "refused"):
        _notify_self_failure(child, action, detail)
    return outcome == "started"


def apply_fresh(
    ctx: ActionContext, child: Node, text: str, *, session_id: str | None = None
) -> tuple[str, str, str] | CheckpointWaiting:
    from jailbee.orchestration import actions
    from jailbee.orchestration.protocol import RestartManifest

    live = _live_restart_context(ctx)
    if live is None:
        return "none", "degraded", _DEGRADED
    from jailbee.orchestration.protocol import MAX_PROMPT_BYTES

    if len(_continuation(child, text).encode("utf-8")) > MAX_PROMPT_BYTES:
        return "fresh", "refused", "checkpoint continuation exceeds the prompt size limit"
    manifest = RestartManifest(
        version=1,
        id=new_host_id(),
        type="restart",
        child=child.short,
        prompt=_continuation(child, text),
        agent_only=True,
    )
    from jailbee.agent_input import ContainerNotRunningError, live_sessions
    from jailbee.incus import IncusError

    try:
        sessions = live_sessions(ctx.cfg, ctx.incus, child.full)
        if session_id is None or len(sessions) != 1 or sessions[0].session_id != session_id:
            return "fresh", "refused", "child session could not be identified unambiguously"
    except (IncusError, ContainerNotRunningError):
        return "fresh", "refused", "child session could not be identified unambiguously"
    outcome = actions.checkpoint_restart(live, manifest, session_id)
    if isinstance(outcome, actions.CheckpointWaiting):
        return outcome
    return "fresh", outcome.state, outcome.detail


def _fresh_self(
    ctx: ActionContext, node: Node, session_id: str | None, text: str
) -> tuple[str, str, str] | CheckpointWaiting:
    from jailbee.orchestration.actions import CheckpointWaiting

    if node != ctx.sender or ctx.role() != "orchestrator":
        return "fresh", "refused", "not the orchestrator's own session"
    if _live_restart_context(ctx, self_target=True) is None:
        return "none", "degraded", _DEGRADED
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
        live = _live_restart_context(ctx, self_target=True)
        if live is None:
            return agent_input.Outcome("degraded", _DEGRADED)
        if _self_action(live) not in ("fresh", "compact"):
            return agent_input.Outcome("failed", "checkpoint action is disabled")
        return None

    outcome = agent_input.restart_session(
        ctx.cfg,
        ctx.incus.with_exec_timeout(15),
        node.full,
        session_id,
        prompt=_continuation(node, text),
        before_restart=before_restart,
        expected_process=(evidence.session.pid, evidence.session.proc_start),
    )
    if outcome.code == "degraded":
        return "none", "degraded", outcome.message
    return (
        "fresh",
        {"restarted": "started", "waiting": "waiting"}.get(outcome.code, "refused"),
        outcome.message,
    )


def _is_live_child(ctx: ActionContext, child: Node) -> bool:
    return (
        ctx.incus.config_get_checked(child.full, "volatile.uuid") == child.key
        and ctx.incus.config_get_checked(child.full, labels.SPAWNED_BY) == ctx.sender.full
    )


def _advance_action(
    ctx: ActionContext,
    child: Node,
    owner: _Owner,
    run: ChildRun,
    cycle: _Cycle,
    clock: Callable[[], float],
    wall: Callable[[], float],
    reading: ContextUsage,
    sampled_at: float | None,
    *,
    self_target: bool = False,
) -> bool:
    pending = cycle.pending
    assert pending is not None
    timed_out = clock() >= pending.deadline
    if cycle.action == "fresh" or (pending.submitted is None and timed_out):
        if timed_out:
            cycle.pending = None
            detail = _IDLE_TIMEOUT
            if pending.waiting:
                detail += f": {pending.waiting}"
            reason = _IDLE_TIMEOUT
            if pending.waiting_reason or pending.waiting:
                reason += f" ({pending.waiting_reason or pending.waiting})"
            owner.notify(run, "checkpoint-failed", child.short, action=cycle.action, detail=detail)
            if self_target:
                _notify_self_failure(child, cycle.action, detail)
            if cycle.reopened or reading["level"] != "high":
                # Bound: one reopened window per request, then the cycle stays disarmed.
                # A drop since the request needs no new checkpoint: it re-arms as usual.
                _not_applied(ctx, child, reason, until=None, self_target=self_target)
                _rearm_on_drop(cycle, reading, sampled_at)
                return False
            # No new high-context request: the agent already checkpointed and is told when
            # to send another. Leave the cycle disarmed so it cannot loop on busy work.
            timeout = ctx.cfg.orchestration_view().repo.checkpoint.timeout_seconds
            cycle.reopened = True
            cycle.armed = False
            cycle.overdue = False
            cycle.deadline = clock() + timeout
            _not_applied(ctx, child, reason, until=wall() + timeout, self_target=self_target)
            owner.notify(
                run,
                "checkpoint-requested",
                child.short,
                action=cycle.fallback_from or cycle.action,
                context=reading,
            )
            return False
        result = _fresh(
            ctx,
            child,
            owner,
            run,
            pending.note,
            self_session=cycle.session_id,
            self_target=self_target,
        )
        if not isinstance(result, bool):
            pending.waiting, pending.waiting_reason = result.detail, result.reason
            return False
        cycle.pending = None
        return result
    try:
        outcome = _compact_step(
            ctx, child, pending, clock, wall, self_target=self_target, session_id=cycle.session_id
        )
    except Exception:
        outcome = agent_input.Outcome("failed", "checkpoint input could not be submitted")
    if outcome.code == "waiting":
        return False
    if (
        outcome.code == "failed"
        and outcome.message == _IDLE_TIMEOUT
        and pending.submitted is None
        and clock() >= pending.deadline
    ):
        return _advance_action(
            ctx, child, owner, run, cycle, clock, wall, reading, sampled_at, self_target=self_target
        )
    cycle.pending = None
    name = child.short
    if outcome.code == "fallback":
        if self_target:
            owner.notify(run, "checkpoint-fallback", name, action="none", detail=outcome.message)
            return False
        owner.notify(run, "checkpoint-fallback", name, action="fresh", detail=outcome.message)
        cycle.fallback_from = cycle.action
        cycle.action = "fresh"
        cycle.pending = pending
        return _advance_action(
            ctx, child, owner, run, cycle, clock, wall, reading, sampled_at, self_target=self_target
        )
    if outcome.code == "degraded":
        owner.notify(
            run,
            "checkpoint-applied",
            name,
            action="none",
            outcome="degraded",
            detail=outcome.message,
        )
    elif outcome.code in ("delivered", "ineffective"):
        owner.notify(run, "checkpoint-applied", name, action="compact", outcome="done")
        if outcome.code == "ineffective":
            # A stale pre-compact drop cannot rearm a failed reduction.
            cycle.rearm_after = wall()
            owner.notify(run, "checkpoint-ineffective", name, action="compact")
    else:
        owner.notify(run, "checkpoint-failed", name, action="compact", detail=outcome.message)
        if self_target:
            _notify_self_failure(child, "compact", outcome.message)
    return False


def _compact_step(
    ctx: ActionContext,
    child: Node,
    pending: _PendingAction,
    clock: Callable[[], float],
    wall: Callable[[], float],
    *,
    self_target: bool = False,
    session_id: str | None = None,
) -> agent_input.Outcome:
    from jailbee.accounts.adapters.base import get_adapter

    expired = agent_input.Outcome(
        "failed",
        _IDLE_TIMEOUT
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
        if self_target:
            return agent_input.Outcome(
                "fallback", f"{agent} does not support compaction and cannot restart; using none"
            )
        return agent_input.Outcome("fallback", f"{agent} does not support compaction; using fresh")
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
            if not _is_live_child(ctx, child):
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
                return agent_input.Outcome("failed", "child is already finished")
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
        live = _live_restart_context(ctx, self_target=self_target)
        if live is None:
            return agent_input.Outcome("degraded", _DEGRADED)
        if self_target:
            current_action = _self_action(live)
        else:
            override = ctx.incus.config_get_checked(child.full, labels.CHECKPOINT) or ""
            current_action = child_action(live, {labels.CHECKPOINT: override})
        if current_action != "compact":
            return agent_input.Outcome("failed", "checkpoint action changed")
        # A submitted /compact gets one final guarded continuation attempt.
        if submitted is None and clock() >= pending.deadline:
            return expired
        sent_at = now()
        return None

    text = _continuation(child, pending.note) if submitted is not None else command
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
    if outcome.code == "pane_busy":
        return wait_or_expire()
    if outcome.code != "delivered":
        return outcome
    if submitted is None:
        pending.submitted = _Submitted(process, session_id, sent_at)
        return agent_input.Outcome("waiting", "waiting for idle agent or compaction")
    return (
        agent_input.Outcome("ineffective", "context is still high") if level == "high" else outcome
    )


def _stamp(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


def request_body(
    reading: ContextUsage, action: str, *, until: float, self_target: bool = False
) -> str:
    """The short message that asks for a checkpoint, and says why."""
    usage = usage_text(reading["tokens"], reading["window"])
    if reading["urgency"] == "pressure":
        why = (
            f"Your context window is nearly full: {usage}, at or above the "
            f"{reading['threshold']} threshold. Purpose: make room before the window runs out."
        )
    else:
        why = (
            f"Context optimization opportunity: {usage}, at or above the "
            f"{reading['threshold']} threshold. Purpose: a smaller context is faster and "
            "cheaper to work with. This threshold does not mean that the window is full."
        )
    skill = "jailbee-orchestration" if self_target else "jailbee-orchestration-child"
    return (
        f"{why} Effective follow-up action: {action}.\n\n"
        "At your next clean boundary, commit your work and send a checkpoint with enough "
        'text to resume: `jailbee inbox send message --kind checkpoint --wait --text "..."`. '
        "End your turn after sending it. A checkpoint is not a done report. "
        f"Reply by {_stamp(until)}. Details: the `{skill}` skill."
    )


def _not_applied(
    ctx: ActionContext,
    child: Node,
    reason: str,
    *,
    until: float | None,
    self_target: bool = False,
) -> None:
    """Tell an agent that already sent its checkpoint that no action is coming.

    With ``until`` a new checkpoint is accepted until that wall time; without it
    none is, and no new request comes until the context level drops and rises again.
    """
    body = f"Your checkpoint was not applied ({reason}). Continue the work in this session."
    if until is not None:
        body += (
            " Once your background commands have finished, send a new checkpoint "
            f"(accepted until {_stamp(until)}); no new checkpoint request will come for it."
        )
    else:
        body += (
            " No restart or compaction is coming, and no new checkpoint request comes "
            "until your context level drops and becomes high again."
        )
    if not self_target:
        body += (
            " If you would rather be restarted now, commit, then exit with `/exit`; "
            "your orchestrator can restart you."
        )
    _deliver_note(ctx, child, child.config["volatile.uuid"], body)


def _deliver_note(ctx: ActionContext, child: Node, uuid: str, body: str) -> None:
    outbox.deliver(
        ctx.incus,
        ctx.root,
        child.full,
        InboxMessage.model_validate(
            {
                "version": 1,
                "id": new_host_id(),
                "type": "message",
                "from": "broker",
                "kind": "note",
                "body": body,
            }
        ),
        running=child.running,
        uid=ctx.cfg.container_user.uid,
        now=ctx.now,
        seq=next(ctx.seq),
        recipient_uuid=uuid,
    )
