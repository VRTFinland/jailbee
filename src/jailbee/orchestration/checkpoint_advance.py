"""Carry an accepted checkpoint on: wait for the end of its turn, act once, and report."""

from __future__ import annotations

import logging
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from jailbee import agent_input
from jailbee.orchestration import checkpoint_held, checkpoint_report, watch
from jailbee.orchestration.actions import drop_watch
from jailbee.orchestration.checkpoint_actions import (
    apply_fresh,
    apply_fresh_self,
    intend,
    not_offered,
    offered_turn,
)
from jailbee.orchestration.checkpoint_compact import (
    FAILED,
    FOREIGN,
    UNCONFIRMED,
    WENT_ON,
    Completed,
    compact_step,
    let_go,
)
from jailbee.orchestration.checkpoint_messages import not_applied
from jailbee.orchestration.checkpoint_policy import child_refusal
from jailbee.orchestration.checkpoint_replacement import agent_now
from jailbee.orchestration.checkpoint_series import Party, attempt_over
from jailbee.orchestration.checkpoint_state import (
    EXEC_TIMEOUT,
    INTERRUPTED,
    NO_AGENT,
    CheckpointWaiting,
    FreshResult,
    PendingAction,
    Reason,
    Submitted,
    reason_of,
)

if TYPE_CHECKING:
    from jailbee.orchestration.actions import ActionContext
    from jailbee.orchestration.checkpoint_cycle import Cycle
    from jailbee.orchestration.child_context import Sample


log = logging.getLogger(__name__)


def compacted_since(ctx: ActionContext, cycle: Cycle, since: float, wall: float) -> bool:
    """Whether anyone compacted the cycle's session after `since`; host-side evidence only."""
    from jailbee.accounts.adapters.base import wired_adapters

    if cycle.session_id is None:
        return False
    at = datetime.fromtimestamp(since, UTC)
    try:
        return any(
            adapter.compacted_since(ctx.cfg, cycle.session_id, at, now=wall) is not None
            for adapter in wired_adapters(ctx.cfg)
        )
    except Exception:
        return False


def advance_action(party: Party, cycle: Cycle, sample: Sample) -> bool:
    """Take the accepted checkpoint one step further; True once the agent was restarted."""
    ctx = replace(party.ctx, incus=party.ctx.incus.with_exec_timeout(EXEC_TIMEOUT))
    party = replace(party, ctx=ctx)
    child, clock, wall = party.node, party.clock, party.wall
    if (held := cycle.held) is not None:
        if compacted_since(ctx, cycle, held.offer.accepted_at.timestamp(), wall()):
            cycle.compacted(wall())
        elif checkpoint_held.is_due(ctx, child, held, cycle.session_id, mono=clock(), wall=wall()):
            _not_started(
                party,
                cycle,
                sample,
                held.detail,
                held.reason,
                in_doubt=held.in_doubt,
                counts=held.counts,
            )
        return False
    pending = cycle.pending
    assert pending is not None
    if pending.submitted is None and pending.interrupted is None:
        turn = offered_turn(ctx, child, pending.offer, cycle.session_id, wall())
        if turn.state == "compacted":
            cycle.compacted(wall())
            return False
        if turn.state == "superseded":
            reason = f"newer work took over: {turn.detail}"
            cycle.hold(checkpoint_held.shortly(pending.offer, reason, mono=clock()))
            return False
        if turn.state != "ended":
            pending.wait_for(turn.detail or "the turn that sent the checkpoint has not ended")
        if clock() >= pending.deadline:
            _start_expired(party, cycle, sample, pending)
            return False
        if turn.state != "ended":
            return False
    if cycle.action == "fresh":
        if pending.interrupted is not None:
            return _recover_fresh(party, cycle, sample, pending)
        return _advance_fresh(party, cycle, sample, pending)
    _advance_compact(party, cycle, sample, pending)
    return False


def _not_started(
    party: Party,
    cycle: Cycle,
    sample: Sample,
    detail: str,
    reason: str,
    *,
    in_doubt: bool,
    refused: str | None = None,
    counts: bool = True,
) -> None:
    """The permission is void and nothing was typed or closed: that costs one attempt.

    With `in_doubt` it is open who would receive a new request now.
    `refused` is the outcome of a restart that was refused, which has an event of its own.
    """

    def report() -> None:
        if refused is not None:
            kind, how = "checkpoint-applied", {"outcome": refused}
        else:
            kind, how = "checkpoint-failed", {"stage": "start"}
        party.notify(kind, quiet=True, action=cycle.action, **how, detail=detail)

    attempt_over(
        party,
        cycle,
        sample,
        not_applied(reason),
        detail,
        report,
        same_session=not in_doubt,
        counts=counts,
    )


def _start_expired(party: Party, cycle: Cycle, sample: Sample, pending: PendingAction) -> None:
    """The start limit has passed."""
    late, why = Reason.IDLE_TIMEOUT.text, pending.waiting_reason
    detail = f"{late}: {pending.waiting}" if pending.waiting else late
    reason = f"{late} ({why})" if why else late
    if checkpoint_held.may_be_compacting(
        party.ctx, party.node, pending.offer, cycle.session_id, party.wall()
    ):
        held = checkpoint_held.while_busy(
            pending.offer, detail, reason, mono=party.clock(), in_doubt=pending.in_doubt
        )
        cycle.hold(held)
        return
    _not_started(party, cycle, sample, detail, reason, in_doubt=pending.in_doubt)


def _advance_compact(party: Party, cycle: Cycle, sample: Sample, pending: PendingAction) -> None:
    child = party.node
    try:
        outcome = compact_step(
            party.ctx,
            child,
            pending,
            party.clock,
            party.wall,
            self_target=party.self_target,
            session_id=cycle.session_id,
        )
    except Exception:
        log.exception("Checkpoint input for %s failed", child.full)
        outcome = agent_input.Outcome("failed", "checkpoint input could not be submitted")
    if outcome.code == "waiting":
        return
    if isinstance(outcome, Completed):
        cycle.pending = None
        fields = {"detail": outcome.message} if outcome.code == "superseded" else {}
        party.notify("checkpoint-applied", quiet=True, action="compact", outcome="done", **fields)
        checkpoint_report.succeeded(party, "compact", fields.get("detail", ""))
        cycle.finish_action(party.wall())
        if outcome.still_high:
            party.notify("checkpoint-ineffective", quiet=True, action="compact")
        return
    if outcome.code == FOREIGN:
        # Silently: whoever compacted the session decides how it goes on.
        cycle.compacted(party.wall())
        return
    if outcome.code == WENT_ON:
        # Silently too: the agent does not wait for anything.
        cycle.pending = None
        cycle.action_uncertain(party.wall())
        return
    if pending.submitted is not None:
        _not_continued(party, cycle, pending, outcome)
        return
    reason = reason_of(outcome)
    if reason is Reason.IDLE_TIMEOUT and not pending.begun:
        _start_expired(party, cycle, sample, pending)
        return
    begun = pending.begun
    if not begun and not (reason and reason.ends_series):
        why, in_doubt = outcome.message, bool(reason and reason.session_in_doubt)
        _not_started(party, cycle, sample, why, why, in_doubt=in_doubt)
        return
    cycle.pending = None
    _report_failure(party, outcome, stage="start", uncertain=begun)
    if begun:
        cycle.action_uncertain(party.wall())
    else:
        _wait_for_growth(party, cycle, sample)
    if begun and (reason in (Reason.OWNER_CHANGED, Reason.AGENT_REPLACED) or not_ours(party)):
        return
    if reason is not Reason.FINISHED:
        party.release(outcome.message, uncertain=begun, note=pending.note)


def _wait_for_growth(party: Party, cycle: Cycle, sample: Sample) -> None:
    """The series ended before its action began, for a reason that asking again does not change."""
    known = sample.session_id == cycle.session_id
    cycle.exhaust(sample.usage["tokens"] if known else None, party.wall())


def _report_failure(
    party: Party, outcome: agent_input.Outcome, *, stage: str, uncertain: bool
) -> None:
    """Name the step that failed, and whether its input may have reached the agent."""
    degraded = outcome.code == "degraded"
    checkpoint_report.action_failed(
        party,
        "none" if degraded else "compact",
        outcome.message,
        stage=stage,
        uncertain=uncertain,
        outcome="degraded" if degraded else None,
        reason=reason_of(outcome),
    )


def _not_continued(
    party: Party, cycle: Cycle, pending: PendingAction, outcome: agent_input.Outcome
) -> None:
    """The command was submitted, but no continuation is known to have arrived."""
    cycle.pending = None
    unconfirmed = outcome.code == UNCONFIRMED
    _report_failure(
        party,
        outcome,
        stage="completion" if unconfirmed or outcome.code == FAILED else "continuation",
        uncertain=unconfirmed or outcome.typed,
    )
    if pending.confirmed:
        cycle.finish_action(party.wall())
    else:
        cycle.action_uncertain(party.wall())
    # Text that may have arrived is not sent a second time by another way.
    gone = (Reason.FINISHED, Reason.OWNER_CHANGED, Reason.AGENT_REPLACED)
    if outcome.typed or reason_of(outcome) in gone:
        return
    # The look that ended it like this did not ask whose child it is now.
    if (unconfirmed or outcome.code == FAILED) and not_ours(party):
        return
    let_go(party.ctx, party.node, pending, cycle.session_id, outcome.message, wall=party.wall())


def not_ours(party: Party) -> bool:
    """Whether the child is known to be finished, or somebody else's."""
    try:
        return not party.self_target and child_refusal(party.ctx, party.node) is not None
    except Exception:
        return False


def _recover_fresh(party: Party, cycle: Cycle, sample: Sample, pending: PendingAction) -> bool:
    """A crash left open whether the agent was restarted: look first, repeat at most once."""
    ctx, child, now = party.ctx, party.node, party.clock()
    assert pending.interrupted is not None
    found = agent_now(party, pending)
    if found == "replaced":
        cycle.pending = None
        detail = "the new agent was found running after a broker restart"
        party.notify(
            "checkpoint-applied", quiet=True, action="fresh", outcome="started", detail=detail
        )
        checkpoint_report.succeeded(party, "fresh", detail)
        return True
    if found == "old" and not party.self_target:
        # The new watch was registered before the crash, in place of this agent's own.
        watch.confirm(ctx.root, ctx.sender.full, child.full)
    if now < pending.interrupted:
        return False
    if found == "old":
        if pending.resent or now >= pending.deadline:
            # It was never closed: the permission is void like any other unused one.
            cycle.hold(checkpoint_held.not_begun(pending.offer, mono=now))
            return False
        return _advance_fresh(party, cycle, sample, pending)
    if found == "unknown" and pending.complete_by is not None and now < pending.complete_by:
        return False
    detail, addition = INTERRUPTED, ""
    if found == "none":
        # A start without an agent to check could make two of them: that is for a person.
        drop_watch(ctx, child.full)
        detail, addition = NO_AGENT, f"; its checkpoint text: «{pending.note}»"
    cycle.pending = None
    checkpoint_report.action_failed(
        party,
        "fresh",
        detail,
        stage="start",
        uncertain=True,
        outcome="uncertain",
        addition=addition,
    )
    cycle.action_uncertain(party.wall())
    if not not_ours(party):
        # In its inbox, where the next agent finds it too.
        party.release(detail, uncertain=True, note=pending.note)
    return False


def _advance_fresh(party: Party, cycle: Cycle, sample: Sample, pending: PendingAction) -> bool:
    ctx, child = party.ctx, party.node

    # A former broker was about to do the same: this is its one repetition.
    again = pending.interrupted is not None
    closing = False
    # Named once: a changed state is written to the disk at every look.
    pending.replacement = pending.replacement or str(uuid.uuid4())

    def unfit() -> str | None:
        return not_offered(ctx, child, pending, cycle.session_id, party.clock, party.wall)

    def still_offered(process: tuple[int, int]) -> str | None:
        nonlocal closing
        if (reason := unfit()) is not None:
            return reason
        # The old agent is closed right after this check, so the record of it comes first.
        at = datetime.fromtimestamp(party.wall(), UTC)
        pending.intent = Submitted(process, cycle.session_id or "", at, "")
        pending.complete_by = party.clock() + agent_input.REPLACE_LIMIT
        pending.resent, pending.begun = again, True
        intend(ctx)
        reason = unfit()
        closing = reason is None
        return reason

    try:
        if party.self_target:
            result = apply_fresh_self(
                ctx,
                child,
                cycle.session_id,
                pending.note,
                configured=cycle.configured,
                still_offered=still_offered,
                new_session=pending.replacement,
            )
        else:
            result = apply_fresh(
                ctx,
                child,
                pending.note,
                session_id=cycle.session_id,
                configured=cycle.configured,
                still_offered=still_offered,
            )
    except Exception:
        log.exception("Checkpoint restart of %s failed", child.full)
        result = FreshResult("fresh", "failed", "checkpoint restart could not be applied")
    if not closing:
        pending.begun = False
    if isinstance(result, CheckpointWaiting):
        if again:
            # The old agent still runs, and there is no second repetition to wait for.
            cycle.hold(checkpoint_held.not_begun(pending.offer, mono=party.clock()))
            return False
        pending.wait_for(result.reason or result.detail, result.detail, in_doubt=result.in_doubt)
        return False
    action, outcome, detail, reason = result.action, result.outcome, result.detail, result.reason
    failed = outcome in ("failed", "refused")
    if failed and not pending.begun and not (reason and reason.ends_series):
        _not_started(
            party,
            cycle,
            sample,
            detail,
            detail,
            in_doubt=bool(reason and reason.session_in_doubt),
            refused=outcome,
            counts=not again,
        )
        return False
    cycle.pending = None
    if failed and pending.begun:
        # The old agent may be closed, with or without a new one: not a mere refusal.
        outcome = "uncertain"
    if outcome == "started":
        party.notify(
            "checkpoint-applied", quiet=True, action=action, outcome=outcome, detail=detail
        )
        checkpoint_report.succeeded(party, action, detail)
        return True
    uncertain = outcome == "uncertain"
    checkpoint_report.action_failed(
        party,
        action,
        detail,
        stage="start",
        uncertain=uncertain,
        outcome=outcome,
        reason=reason,
    )
    if uncertain:
        cycle.action_uncertain(party.wall())
    else:
        _wait_for_growth(party, cycle, sample)
    if reason is not Reason.FINISHED:
        party.release(detail, uncertain=pending.begun, note=pending.note)
    return False
