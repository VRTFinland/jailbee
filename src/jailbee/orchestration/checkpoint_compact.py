"""The two inputs of a `compact` checkpoint: the command, and later the continuation.

The command is typed once and alone. The continuation follows only when the agent's own
records confirm that very command, and only while nothing newer has taken over.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from jailbee import agent_input
from jailbee.agents import primary_agent
from jailbee.context_levels import context_level
from jailbee.orchestration import agent_watch, labels
from jailbee.orchestration.checkpoint_actions import intend, new_inbox_item, not_offered
from jailbee.orchestration.checkpoint_messages import continuation, release
from jailbee.orchestration.checkpoint_policy import (
    child_action,
    child_refusal,
    compact_command,
    read_restart_context,
    self_action,
)
from jailbee.orchestration.checkpoint_state import (
    EXEC_TIMEOUT,
    INTERRUPTED,
    MAY_PASS,
    UNREADABLE,
    PendingAction,
    Reason,
    Submitted,
    reason_of,
    refusal,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from jailbee.accounts.models import Compaction, SubmittedCompaction
    from jailbee.orchestration.actions import ActionContext, Node


log = logging.getLogger(__name__)

COMPLETION_TIMEOUT = "timed out waiting for compaction to finish"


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
INPUT_LIMIT = timedelta(seconds=60)
"""How long after its intent a command can still have been typed, and have left its echo."""
WENT_ON = "went_on"
"""Outcome code: whether a crash cut the command off is open, but the agent has newer work."""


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
        return refusal(Reason.UNKNOWN_SESSION)
    assert session_id is not None
    step = _Step(ctx, child, pending, clock, wall, self_target, session_id)
    step.clean_up()
    if pending.interrupted is not None and pending.submitted is None:
        return _recover_command(step)
    return _submit(step) if pending.submitted is None else _resume(step, pending.submitted)


def _on_record(
    ctx: ActionContext, pending: PendingAction, session_id: str | None, wall: float
) -> SubmittedCompaction:
    """What the agent's own records say about the submitted command; host-side evidence only."""
    from jailbee.accounts.adapters.base import get_adapter

    submitted = pending.submitted or pending.intent
    assert submitted is not None
    return get_adapter(pending.offer.agent).submitted_compaction(
        ctx.cfg,
        session_id or "",
        submitted.command,
        at=submitted.at,
        now=wall,
        sends=pending.sends,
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
    """Whether the agent is known to have needed no continuation; unreadable records are no."""
    if pending.continued:
        return True
    if not _may_be_typed(pending):
        return False
    try:
        found = _on_record(ctx, pending, session_id, wall)
    except Exception:
        return False
    return found.newer_work is not None or found.state == "foreign"


def _may_be_typed(pending: PendingAction) -> bool:
    """Whether the records can tell what became of a `/compact`."""
    typed = pending.submitted or pending.intent
    return typed is not None and bool(typed.command)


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

    Nothing is said to an agent that has the continuation or newer work, or whose user
    compacted the session; then the result is False.
    """
    if pending.continued:
        return False
    compacted = pending.confirmed
    failed = False
    if not _may_be_typed(pending):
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
            return refusal(Reason.IDLE_TIMEOUT)
        why = f": {pending.waiting}" if pending.waiting else ""
        if pending.confirmed:
            return agent_input.Outcome(
                UNDELIVERED, f"timed out before the continuation could be sent{why}"
            )
        return agent_input.Outcome(UNCONFIRMED, f"{COMPLETION_TIMEOUT}{why}")

    def clean_up(self) -> None:
        """Remove the last input buffer, which may hold the checkpoint note.

        That of an input which a crash cut off first tells whether it was submitted; this is
        stored before the buffer goes. If tmux does not say, the next look asks again.
        """
        pending, incus, full = self.pending, self.ctx.incus, self.node.full
        try:
            if (buffer := pending.buffer) is not None:
                typed = agent_input.was_typed(incus, full, buffer)
                if pending.submitted is not None:
                    pending.continued = typed
                elif typed:
                    _submitted(pending)
                else:
                    pending.sends -= 1
                pending.used_buffer, pending.buffer = buffer, None
            if pending.used_buffer is not None:
                intend(self.ctx)
                agent_input.drop_buffer(incus, full, pending.used_buffer)
                pending.used_buffer = None
        except Exception:
            log.warning("Could not settle the input buffer in %s", full, exc_info=True)

    def was_typed(self, buffer: str) -> bool:
        """Whether the input is known to be submitted."""
        try:
            return agent_input.was_typed(self.ctx.incus, self.node.full, buffer)
        except Exception:
            log.warning("Could not read the input buffer in %s", self.node.full, exc_info=True)
            return False

    def discard(self, buffer: str | None) -> None:
        """Remove a buffer that decides nothing any more."""
        if buffer is None:
            return
        try:
            agent_input.drop_buffer(self.ctx.incus, self.node.full, buffer)
        except Exception:
            log.warning("Could not remove an input buffer in %s", self.node.full, exc_info=True)

    def await_evidence(self) -> agent_input.Outcome:
        """The agent may be compacting, which leaves no record until it ends."""
        limit = self.pending.complete_by
        if limit is not None and self.clock() < limit:
            return agent_input.Outcome("waiting", "waiting for evidence of the compaction")
        return agent_input.Outcome("failed", INTERRUPTED)

    def not_allowed(self) -> agent_input.Outcome | None:
        """Why the live grant or labels no longer call for a compaction, if so."""
        live = read_restart_context(self.ctx, self_target=self.self_target)
        if live is None:
            return refusal(Reason.DEGRADED)
        if self.self_target:
            action = self_action(live)
        else:
            override = self.ctx.incus.config_get_checked(self.node.full, labels.CHECKPOINT) or ""
            action = child_action(live, {labels.CHECKPOINT: override})
        return None if action == "compact" else refusal(Reason.ACTION_CHANGED)

    def refused(self) -> agent_input.Outcome | None:
        if self.self_target or (reason := child_refusal(self.ctx, self.node)) is None:
            return None
        return refusal(reason)

    def type(
        self,
        text: str,
        process: tuple[int, int],
        last_check: Callable[[], agent_input.Outcome | None],
    ) -> agent_input.Outcome:
        """Paste one input after `last_check`, which runs with the pane locked."""
        typing = False
        # That of an earlier input, if tmux has not said yet whether it was submitted.
        unread, self.pending.buffer = self.pending.buffer, agent_input.new_buffer()

        def before_submit() -> agent_input.Outcome | None:
            nonlocal typing
            try:
                refused = last_check()
            except Exception as exc:
                return self.unreadable(exc)
            typing = refused is None
            return refused

        try:
            outcome = agent_input.send(
                self.ctx.cfg,
                self.ctx.incus.with_exec_timeout(EXEC_TIMEOUT),
                self.node.full,
                self.session_id,
                text,
                before_submit=before_submit,
                expected_process=process,
                buffer=self.pending.buffer,
            )
        except Exception as exc:
            if not typing:
                self.pending.buffer = unread
                return self.unreadable(exc)
            log.exception("Checkpoint input for %s failed", self.node.full)
            outcome = agent_input.Outcome(
                "delivery_error", "checkpoint input could not be submitted", typed=True
            )
        if outcome.typed and self.was_typed(self.pending.buffer):
            # Only the answer was lost: tmux had carried it out.
            outcome = agent_input.Outcome("delivered", "Delivered")
        if outcome.typed or outcome.code == "delivered":
            self.pending.used_buffer, self.pending.buffer = self.pending.buffer, None
            self.discard(unread)
        else:
            self.pending.buffer = unread
        if outcome.code in MAY_PASS - {"waiting"} and not outcome.typed:
            self.pending.wait_for(outcome.message, in_doubt=outcome.code == "no_live_session")
            return self.wait_or_expire()
        return outcome


def _recover_command(step: _Step) -> agent_input.Outcome:
    """A crash left open whether the command was submitted: find out, else type it once more.

    tmux says so, unless it could not be asked: see `_Step.clean_up`.
    Only silence at a prompt that could take the command counts as open, and the repetition
    must start within the original limit. `failed` from here is an uncertain start.
    """
    pending, intent = step.pending, step.pending.intent
    if intent is None or pending.interrupted is None:
        return agent_input.Outcome("failed", INTERRUPTED)
    try:
        found = progress(step.ctx, step.node, pending, step.session_id, step.wall())
    except Exception:
        log.warning("Could not read what became of %s", step.node.full, exc_info=True)
        return step.await_evidence()
    if found.state == "foreign":
        return agent_input.Outcome(FOREIGN, "someone else compacted the context")
    if found.state != "pending":
        # Whether ours was typed is not known: this can be the user's own command.
        late = found.typed_at is not None and found.typed_at > intent.at + INPUT_LIMIT
        if late and not pending.resent and found.state == "completed":
            return agent_input.Outcome(FOREIGN, "someone else compacted the context")
        return step.await_evidence()
    if found.newer_work is not None:
        return agent_input.Outcome(WENT_ON, found.newer_work)
    if step.clock() < pending.interrupted:
        return agent_input.Outcome("waiting", "waiting for evidence of the command")
    try:
        status = step.probe()
    except Exception:
        log.warning("Could not look at %s", step.node.full, exc_info=True)
        return step.await_evidence()
    if status is None:
        return step.await_evidence()
    if (status.pid, status.proc_start) != intent.process:
        return refusal(Reason.AGENT_REPLACED)
    if step.at_prompt(status) is None:
        return step.await_evidence()
    if pending.resent or step.clock() >= pending.deadline:
        return agent_input.Outcome("failed", INTERRUPTED)
    outcome = _submit(step)
    if reason_of(outcome) is Reason.IDLE_TIMEOUT:
        return step.await_evidence()
    return outcome


def _submitted(pending: PendingAction) -> None:
    """The command is known to be submitted; from here on only its completion counts."""
    assert pending.complete_by is not None
    pending.submitted = pending.intent
    pending.deadline = pending.complete_by
    pending.interrupted = None
    pending.waiting = pending.waiting_reason = None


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
    # What a former broker may have typed: this is its one repetition, to the same agent.
    former = pending.intent if pending.interrupted is not None else None
    process = former.process if former is not None else (session.pid, session.proc_start)
    sends = pending.sends

    def unfit() -> agent_input.Outcome | None:
        """The transcript shows work, or a trace of the command, that a process probe cannot."""
        reason = not_offered(ctx, child, pending, step.session_id, step.clock, step.wall)
        if reason is None:
            return None
        pending.wait_for(reason)
        return step.wait_or_expire()

    def last_check() -> agent_input.Outcome | None:
        if (refused := step.refused()) is not None:
            return refused
        current = step.at_prompt(step.probe())
        if current is None or not _same(current, process, step.session_id):
            return step.wait_or_expire()
        if (refused := step.not_allowed()) is not None:
            return refused
        if (refused := unfit()) is not None:
            return refused
        # Recorded first, so that a crash never makes a typed command look like none.
        if former is not None:
            pending.resent = True
        else:
            pending.intent = Submitted(process, step.session_id, step.now(), command)
            pending.complete_by = step.clock() + pending.completion_seconds
        pending.begun = True
        pending.sends = sends + 1
        intend(ctx)
        # Once more, as the very last check: storing it may have taken a while.
        return unfit()

    outcome = step.type(command, process, last_check)
    if outcome.code != "delivered":
        if not outcome.typed:
            pending.sends = sends
        # Only text that may have reached the agent can have started a compaction.
        if former is not None:
            pending.resent = outcome.typed
        elif not outcome.typed:
            pending.begun = False
            pending.intent = pending.complete_by = None
        step.clean_up()
        return outcome
    _submitted(pending)
    step.clean_up()
    return agent_input.Outcome("waiting", "waiting for idle agent or compaction")


def _resume(step: _Step, submitted: Submitted) -> agent_input.Outcome:
    if step.pending.continued:
        return _finished(step)
    outcome = _continue(step, submitted)
    if step.pending.interrupted is None or isinstance(outcome, Completed):
        return outcome
    # Whatever ends it now, the continuation of the former broker may have arrived.
    return outcome if outcome.code == "waiting" else replace(outcome, typed=True)


def _finished(step: _Step) -> Completed:
    """The continuation is known to be submitted. How much context is left is a bonus."""
    ctx, high = step.ctx, False
    try:
        found = progress(ctx, step.node, step.pending, step.session_id, step.wall())
        if found.compaction is not None:
            high = _still_high(ctx, found.compaction, _model(step, step.probe()))
    except Exception:
        log.warning("Could not read the context of %s", step.node.full, exc_info=True)
    return Completed("delivered", "Delivered", still_high=high)


def _model(step: _Step, status: agent_watch.AgentStatus | None) -> str | None:
    if status is None:
        return None
    return agent_watch.current_model(step.ctx.cfg, step.node.full, status, now=step.now())


def _still_high(ctx: ActionContext, compaction: Compaction, model: str | None) -> bool:
    level = context_level(compaction.post_tokens, compaction.window, model, ctx.gcfg.context_levels)
    return level == "high"


def _look(step: _Step) -> SubmittedCompaction:
    """What the records say now; that the compaction is complete is remembered."""
    pending = step.pending
    found = progress(step.ctx, step.node, pending, step.session_id, step.wall())
    pending.confirmed = pending.confirmed or found.state == "completed"
    return found


@dataclass(frozen=True)
class _Confirmed:
    """A complete compaction, and what must hold for its continuation."""

    step: _Step
    submitted: Submitted
    compaction: Compaction
    model: str | None
    # A former broker may have typed the continuation: this is the one repetition.
    again: bool

    def still_high(self) -> bool:
        return _still_high(self.step.ctx, self.compaction, self.model)

    def superseded(self, found: SubmittedCompaction) -> Completed:
        if self.again:
            # Most likely the continuation itself: either way the agent works on.
            detail = f"the agent went on after the compaction: {found.newer_work}"
        else:
            detail = f"no continuation was sent: {found.newer_work}"
        return Completed("superseded", detail, still_high=self.still_high())

    def at_rest(self, status: agent_watch.AgentStatus | None) -> bool:
        """Whether the agent is at rest right behind this compaction."""
        from jailbee.accounts.adapters.base import get_adapter

        step = self.step
        current = step.at_prompt(status)
        if current is None or not _same(current, self.submitted.process, step.session_id):
            return False
        latest = get_adapter(current.session.agent).latest_compaction(
            step.ctx.cfg, current.session, now=step.wall()
        )
        if latest is None or latest.at != self.compaction.at:
            step.blocked_by("something followed the compaction")
            return False
        return True

    def last_check(self) -> agent_input.Outcome | None:
        """Why the continuation must not be typed at this very moment, if so."""
        step, pending = self.step, self.step.pending
        if (refused := step.refused()) is not None:
            return refused
        if (refused := step.not_allowed()) is not None:
            return refused
        at_rest = self.at_rest(step.probe())
        if at_rest:
            if self.again:
                pending.continuation_resent = True
            pending.continuing = True
            intend(step.ctx)
        # The very last look: whatever is on record now takes precedence.
        last = _look(step)
        if last.newer_work is not None:
            return self.superseded(last)
        if last.unclear is not None:
            step.blocked_by(last.unclear)
            return step.wait_or_expire()
        # A repetition keeps to the original limit; a first one may use its last moment.
        expired = self.again and step.clock() >= pending.deadline
        return None if at_rest and not expired else step.wait_or_expire()


def _continue(step: _Step, submitted: Submitted) -> agent_input.Outcome:
    pending = step.pending
    try:
        found = _look(step)
    except Exception as exc:
        return step.unreadable(exc)
    if found.state == "foreign":
        return agent_input.Outcome(FOREIGN, "someone else compacted the context")
    if found.state == "failed":
        return agent_input.Outcome(FAILED, found.failure or "no reason was given")
    if found.compaction is None:
        return step.wait_or_expire()
    model: str | None = None
    try:
        status = step.probe()
        model = _model(step, status)
    except Exception as exc:
        status = None
        waited = step.unreadable(exc)
    else:
        if status is None:
            pending.wait_for("the agent or its session could not be identified", in_doubt=True)
        waited = step.wait_or_expire()
    again = pending.interrupted is not None
    confirmed = _Confirmed(step, submitted, found.compaction, model, again)
    if status is None or status.pid is None or status.proc_start is None:
        # Its own records suffice at the deadline: an agent at work needs no continuation.
        if waited.code != "waiting" and found.newer_work is not None:
            return confirmed.superseded(found)
        return waited
    if (status.pid, status.proc_start) != submitted.process:
        return refusal(Reason.AGENT_REPLACED)
    if found.newer_work is not None:
        return confirmed.superseded(found)
    if pending.interrupted is not None and step.clock() < pending.interrupted:
        return step.wait_or_expire()
    if not confirmed.at_rest(status):
        return step.wait_or_expire()
    if again and pending.continuation_resent:
        return agent_input.Outcome(UNDELIVERED, INTERRUPTED)
    outcome = step.type(
        continuation(step.node, pending.note), submitted.process, confirmed.last_check
    )
    pending.continued = outcome.code == "delivered"
    step.clean_up()
    if outcome.code == "delivered":
        return Completed("delivered", outcome.message, still_high=confirmed.still_high())
    if again:
        pending.continuation_resent = outcome.typed
    else:
        pending.continuing = outcome.typed
    return outcome


def _same(
    evidence: agent_watch.RestartIdleEvidence, process: tuple[int, int], session_id: str
) -> bool:
    session = evidence.session
    return (session.pid, session.proc_start, session.session_id) == (*process, session_id)
