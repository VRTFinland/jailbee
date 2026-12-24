"""The two inputs of a `compact` checkpoint: the command, and later the continuation.

The command is typed once and alone. The continuation follows only when the agent's own
records confirm that very command, and only while nothing newer has taken over.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from jailbee import agent_input
from jailbee.agents import primary_agent
from jailbee.context_levels import context_level
from jailbee.orchestration import agent_watch, labels
from jailbee.orchestration.checkpoint_actions import (
    ACTION_CHANGED,
    DEGRADED,
    IDLE_TIMEOUT,
    MAY_PASS,
    UNKNOWN_SESSION,
    UNREADABLE,
    PendingAction,
    Submitted,
    child_action,
    child_refusal,
    compact_command,
    intend,
    new_inbox_item,
    not_offered,
    read_restart_context,
    self_action,
)
from jailbee.orchestration.checkpoint_messages import continuation, release

if TYPE_CHECKING:
    from collections.abc import Callable

    from jailbee.accounts.models import Compaction, SubmittedCompaction
    from jailbee.orchestration.actions import ActionContext, Node


log = logging.getLogger(__name__)

COMPLETION_TIMEOUT = "timed out waiting for compaction to finish"
AGENT_REPLACED = "agent session changed during compaction"


@dataclass(frozen=True)
class Completed(agent_input.Outcome):
    """The compaction is confirmed and the agent works on: `delivered` or `superseded`."""

    still_high: bool = field(default=False, kw_only=True)


UNCONFIRMED = "unconfirmed"
"""Outcome code: no evidence of the compaction came in time."""
FAILED = "compaction_failed"
"""Outcome code: the agent carried out the command, and no compaction came of it."""
UNDELIVERED = "undelivered"
"""Outcome code: the compaction is confirmed, but the continuation was never typed."""
FOREIGN = "foreign"
"""Outcome code: the user or the agent compacted the session instead."""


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
    """Type `/compact`, or the continuation once it is complete; waiting means typed nothing new."""
    if not labels.valid_session_id(session_id):
        return agent_input.Outcome("failed", UNKNOWN_SESSION)
    assert session_id is not None
    step = _Step(ctx, child, pending, clock, wall, self_target, session_id)
    return _submit(step) if pending.submitted is None else _resume(step, pending.submitted)


def _on_record(
    ctx: ActionContext, pending: PendingAction, session_id: str | None, wall: float
) -> SubmittedCompaction:
    """What the agent's own records say about the submitted command; host-side evidence only."""
    from jailbee.accounts.adapters.base import get_adapter

    submitted = pending.submitted
    assert submitted is not None
    return get_adapter(pending.offer.agent).submitted_compaction(
        ctx.cfg, session_id or "", submitted.command, at=submitted.at, now=wall
    )


def progress(
    ctx: ActionContext, node: Node, pending: PendingAction, session_id: str, wall: float
) -> SubmittedCompaction:
    """What became of the submitted command, and whether newer work has come since."""
    found = _on_record(ctx, pending, session_id, wall)
    if found.newer_work is None and new_inbox_item(ctx, node, pending.offer):
        return replace(found, newer_work="a new inbox message arrived")
    return found


def answered(
    ctx: ActionContext, pending: PendingAction, session_id: str | None, wall: float
) -> bool:
    """Whether the agent's records say what became of the command."""
    try:
        return _on_record(ctx, pending, session_id, wall).state != "pending"
    except Exception:
        return False


def went_on(
    ctx: ActionContext, pending: PendingAction, session_id: str | None, wall: float
) -> bool:
    """Whether the agent's own records show that it needed no continuation; unreadable is no."""
    if pending.submitted is None:
        return False
    try:
        found = _on_record(ctx, pending, session_id, wall)
    except Exception:
        return False
    return found.newer_work is not None or found.state == "foreign"


def let_go(
    ctx: ActionContext,
    node: Node,
    pending: PendingAction,
    session_id: str | None,
    reason: str,
    *,
    wall: float,
) -> bool:
    """No continuation will be typed after a `/compact`: hand over the note instead.

    Nothing is said to an agent that has newer work, or whose user compacted the session;
    then the result is False.
    """
    compacted = pending.confirmed
    failed = False
    if pending.submitted is None:
        release(ctx, node, reason, uncertain=True, note=pending.note)
        return True
    try:
        found = progress(ctx, node, pending, session_id or "", wall)
        if found.newer_work is not None or found.state == "foreign":
            return False
        compacted = compacted or found.state == "completed"
        failed = found.state == "failed"
        reason = found.failure or reason
    except Exception:
        log.warning("Could not read what became of %s", node.full, exc_info=True)
    release(
        ctx, node, reason, uncertain=True, note=pending.note, compacted=compacted, failed=failed
    )
    return True


@dataclass(frozen=True)
class _Step:
    """One look at one agent, and what both inputs check in the same way."""

    ctx: ActionContext
    node: Node
    pending: PendingAction
    clock: Callable[[], float]
    wall: Callable[[], float]
    self_target: bool
    session_id: str

    def now(self) -> datetime:
        return datetime.fromtimestamp(self.wall(), UTC)

    def probe(self) -> agent_watch.AgentStatus | None:
        ctx, node = self.ctx, self.node
        if self.self_target:
            if node != ctx.sender or ctx.role() != "orchestrator":
                return None
            return agent_watch.probe_live_session(ctx.cfg, ctx.incus, node.full, self.session_id)
        status = agent_watch.probe(
            ctx.incus, node.full, uid=ctx.cfg.container_user.uid, background=True
        )
        if status is None:
            return None
        sessions = agent_input.live_sessions(ctx.cfg, ctx.incus, node.full)
        only = len(sessions) == 1 and sessions[0].session_id == self.session_id
        return status if only else None

    def at_prompt(
        self, status: agent_watch.AgentStatus | None
    ) -> agent_watch.RestartIdleEvidence | None:
        """The evidence of a safe prompt; without it, the reason is kept for a timeout."""
        found = agent_watch.compact_idle_evidence(
            self.ctx.cfg, self.node.full, status, now=self.now()
        )
        if isinstance(found, str):
            self.blocked_by(found)
        elif found.session.waiting_for:
            self.blocked_by(f"waiting for {found.session.waiting_for}")
        else:
            return found
        return None

    def blocked_by(self, reason: str) -> None:
        self.pending.wait_for(reason, f"child `{self.node.short}` is working ({reason})")

    def unreadable(self, exc: Exception) -> agent_input.Outcome:
        log.warning("Checkpoint of %s will be tried again", self.node.full, exc_info=True)
        self.pending.wait_for(UNREADABLE, f"{UNREADABLE}: {exc}")
        return self.wait_or_expire()

    def wait_or_expire(self) -> agent_input.Outcome:
        pending = self.pending
        if self.clock() < pending.deadline:
            return agent_input.Outcome("waiting", "waiting for idle agent or compaction")
        if pending.submitted is None:
            return agent_input.Outcome("failed", IDLE_TIMEOUT)
        why = f": {pending.waiting}" if pending.waiting else ""
        if pending.confirmed:
            return agent_input.Outcome(
                UNDELIVERED, f"timed out before the continuation could be sent{why}"
            )
        return agent_input.Outcome(UNCONFIRMED, f"{COMPLETION_TIMEOUT}{why}")

    def not_allowed(self) -> agent_input.Outcome | None:
        """Why the live grant or labels no longer call for a compaction, if so."""
        live = read_restart_context(self.ctx, self_target=self.self_target)
        if live is None:
            return agent_input.Outcome("degraded", DEGRADED)
        if self.self_target:
            action = self_action(live)
        else:
            override = self.ctx.incus.config_get_checked(self.node.full, labels.CHECKPOINT) or ""
            action = child_action(live, {labels.CHECKPOINT: override})
        return None if action == "compact" else agent_input.Outcome("failed", ACTION_CHANGED)

    def refused(self) -> agent_input.Outcome | None:
        if self.self_target or (reason := child_refusal(self.ctx, self.node)) is None:
            return None
        return agent_input.Outcome("failed", reason)

    def type(
        self,
        text: str,
        process: tuple[int, int],
        last_check: Callable[[], agent_input.Outcome | None],
    ) -> agent_input.Outcome:
        """Paste one input after `last_check`, which runs with the pane locked."""
        typing = False

        def before_submit() -> agent_input.Outcome | None:
            nonlocal typing
            try:
                refusal = last_check()
            except Exception as exc:
                return self.unreadable(exc)
            typing = refusal is None
            return refusal

        try:
            outcome = agent_input.send(
                self.ctx.cfg,
                self.ctx.incus.with_exec_timeout(15),
                self.node.full,
                self.session_id,
                text,
                before_submit=before_submit,
                expected_process=process,
            )
        except Exception as exc:
            if not typing:
                return self.unreadable(exc)
            log.exception("Checkpoint input for %s failed", self.node.full)
            return agent_input.Outcome(
                "delivery_error", "checkpoint input could not be submitted", typed=True
            )
        if outcome.code in MAY_PASS - {"waiting"} and not outcome.typed:
            self.pending.wait_for(outcome.message, in_doubt=outcome.code == "no_live_session")
            return self.wait_or_expire()
        return outcome


def _submit(step: _Step) -> agent_input.Outcome:
    ctx, child, pending = step.ctx, step.node, step.pending
    try:
        status = step.probe()
    except Exception as exc:
        return step.unreadable(exc)
    if status is None:
        pending.wait_for("the agent or its session could not be identified", in_doubt=True)
        return step.wait_or_expire()
    agent = status.agent
    if agent == "agent":
        agent = "claude" if child.config.get(labels.RUNNER) else primary_agent(ctx.cfg).name or ""
    command = compact_command(ctx.cfg, agent)
    if command is None and agent:
        # The agent agreed to a compaction: never carry out another action on that reply.
        return agent_input.Outcome("failed", f"{agent} does not support compaction")
    if (evidence := step.at_prompt(status)) is None or command is None:
        return step.wait_or_expire()
    session = evidence.session
    process = (session.pid, session.proc_start)
    sent_at = step.now()

    def last_check() -> agent_input.Outcome | None:
        nonlocal sent_at
        if (refusal := step.refused()) is not None:
            return refusal
        current = step.at_prompt(step.probe())
        if current is None or not _same(current, process, step.session_id):
            return step.wait_or_expire()
        if (refusal := step.not_allowed()) is not None:
            return refusal
        # Recorded first, so that a crash never makes a typed command look like none.
        pending.begun = True
        intend(ctx)
        # The very last check: the transcript shows work that a process probe cannot.
        reason = not_offered(ctx, child, pending, step.session_id, step.clock, step.wall)
        if reason is not None:
            pending.wait_for(reason)
            return step.wait_or_expire()
        sent_at = step.now()
        return None

    outcome = step.type(command, process, last_check)
    if outcome.code != "delivered":
        # Only text that may have reached the agent can have started a compaction.
        pending.begun = outcome.typed
        return outcome
    pending.submitted = Submitted(process, step.session_id, sent_at, command)
    pending.deadline = step.clock() + pending.completion_seconds
    pending.waiting = pending.waiting_reason = None
    return agent_input.Outcome("waiting", "waiting for idle agent or compaction")


def _resume(step: _Step, submitted: Submitted) -> agent_input.Outcome:
    from jailbee.accounts.adapters.base import get_adapter

    ctx, child, pending = step.ctx, step.node, step.pending

    def look() -> SubmittedCompaction:
        found = progress(ctx, child, pending, step.session_id, step.wall())
        pending.confirmed = pending.confirmed or found.state == "completed"
        return found

    def superseded(found: SubmittedCompaction) -> Completed:
        detail = f"no continuation was sent: {found.newer_work}"
        return Completed("superseded", detail, still_high=high())

    try:
        found = look()
    except Exception as exc:
        return step.unreadable(exc)
    if found.state == "foreign":
        return agent_input.Outcome(FOREIGN, "someone else compacted the context")
    if found.state == "failed":
        return agent_input.Outcome(FAILED, found.failure or "no reason was given")
    if found.compaction is None:
        return step.wait_or_expire()
    compaction: Compaction = found.compaction
    model: str | None = None

    def high() -> bool:
        level = context_level(
            compaction.post_tokens, compaction.window, model, ctx.gcfg.context_levels
        )
        return level == "high"

    try:
        status = step.probe()
        if status is not None:
            model = agent_watch.current_model(ctx.cfg, child.full, status, now=step.now())
    except Exception as exc:
        status = None
        waited = step.unreadable(exc)
    else:
        if status is None:
            pending.wait_for("the agent or its session could not be identified", in_doubt=True)
        waited = step.wait_or_expire()
    if status is None or status.pid is None or status.proc_start is None:
        # Its own records suffice at the deadline: an agent at work needs no continuation.
        if waited.code != "waiting" and found.newer_work is not None:
            return superseded(found)
        return waited
    if (status.pid, status.proc_start) != submitted.process:
        return agent_input.Outcome("failed", AGENT_REPLACED)
    if found.newer_work is not None:
        return superseded(found)

    def ready(status: agent_watch.AgentStatus | None) -> bool:
        """Whether the agent is at rest right behind this compaction."""
        current = step.at_prompt(status)
        if current is None or not _same(current, submitted.process, step.session_id):
            return False
        latest = get_adapter(current.session.agent).latest_compaction(
            ctx.cfg, current.session, now=step.wall()
        )
        if latest is None or latest.at != compaction.at:
            step.blocked_by("something followed the compaction")
            return False
        return True

    def last_check() -> agent_input.Outcome | None:
        if (refusal := step.refused()) is not None:
            return refusal
        if (refusal := step.not_allowed()) is not None:
            return refusal
        at_rest = ready(step.probe())
        if at_rest:
            pending.continuing = True
            intend(ctx)
        # The very last look: whatever is on record now takes precedence.
        last = look()
        if last.newer_work is not None:
            return superseded(last)
        if last.unclear is not None:
            step.blocked_by(last.unclear)
            return step.wait_or_expire()
        return None if at_rest else step.wait_or_expire()

    if not ready(status):
        return step.wait_or_expire()
    outcome = step.type(continuation(child, pending.note), submitted.process, last_check)
    if outcome.code == "delivered":
        return Completed("delivered", outcome.message, still_high=high())
    pending.continuing = outcome.typed
    return outcome


def _same(
    evidence: agent_watch.RestartIdleEvidence, process: tuple[int, int], session_id: str
) -> bool:
    session = evidence.session
    return (session.pid, session.proc_start, session.session_id) == (*process, session_id)
