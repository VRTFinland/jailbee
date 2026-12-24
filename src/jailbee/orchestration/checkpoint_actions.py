"""Carry out a checkpoint's follow-up: a guarded `fresh` restart or `compact`."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from jailbee import agent_input
from jailbee.accounts.models import OfferedTurn
from jailbee.orchestration import actions, agent_watch, labels
from jailbee.orchestration.checkpoint_messages import continuation
from jailbee.orchestration.checkpoint_policy import (
    child_action,
    child_refusal,
    read_restart_context,
    self_action,
)
from jailbee.orchestration.checkpoint_state import (
    EXEC_TIMEOUT,
    MAY_PASS,
    TOO_SLOW,
    UNREADABLE,
    CheckpointWaiting,
    FreshResult,
    Reason,
    fresh_refusal,
    refusal,
)
from jailbee.orchestration.outbox import has_unread_pending
from jailbee.orchestration.protocol import MAX_PROMPT_BYTES, RestartManifest, new_host_id
from jailbee.orchestration.store import BrokerStore, store_path

if TYPE_CHECKING:
    from collections.abc import Callable

    from jailbee.orchestration.actions import ActionContext, Node
    from jailbee.orchestration.checkpoint_state import Offer, PendingAction


log = logging.getLogger(__name__)


def intend(ctx: ActionContext) -> None:
    """Record what is about to be typed or closed. If this raises, it must not happen."""
    if ctx.ledger is not None:
        ctx.ledger.intend()


def new_inbox_item(ctx: ActionContext, node: Node, offer: Offer) -> bool:
    """Whether anything reached the agent's inbox after it sent the checkpoint."""
    uuid = node.config["volatile.uuid"]
    store = BrokerStore(store_path(ctx.root))
    return store.newer_than(uuid, offer.inbox_seq, except_ref=offer.message) or has_unread_pending(
        ctx.root, node.full, recipient_uuid=uuid
    )


def offered_turn(
    ctx: ActionContext, node: Node, offer: Offer, session_id: str | None, wall: float
) -> OfferedTurn:
    """What became of the turn that sent the checkpoint, from host-side evidence only."""
    from jailbee.accounts.adapters.base import get_adapter

    try:
        turn = get_adapter(offer.agent).offered_turn(
            ctx.cfg, session_id or "", offer.request, accepted_at=offer.accepted_at, now=wall
        )
        if turn.state not in ("superseded", "compacted") and new_inbox_item(ctx, node, offer):
            return OfferedTurn("superseded", "a new inbox message arrived")
        return turn
    except Exception:
        return OfferedTurn("unproven", "the session's records could not be read")


def not_offered(
    ctx: ActionContext,
    node: Node,
    pending: PendingAction,
    session_id: str | None,
    clock: Callable[[], float],
    wall: Callable[[], float],
) -> str | None:
    """Why the action must not start at this very moment, if so. Always the last check."""
    turn = offered_turn(ctx, node, pending.offer, session_id, wall())
    if turn.state == "ended":
        # Read last: every check before it may have taken long on a loaded host.
        return TOO_SLOW if clock() >= pending.deadline else None
    return turn.detail or "the turn that sent the checkpoint has not ended"


def apply_fresh(
    ctx: ActionContext,
    child: Node,
    text: str,
    *,
    configured: str,
    still_offered: Callable[[tuple[int, int]], str | None],
    session_id: str | None = None,
) -> FreshResult | CheckpointWaiting:
    """Restart a child's agent; waiting means that nothing was closed and it may be tried again.

    `still_offered` is the last check before the agent, given by its process, is closed.
    """
    try:
        return _restart_child(
            ctx, child, text, configured=configured, still_offered=still_offered, session=session_id
        )
    except Exception as exc:
        # A failure after the old agent was closed is an outcome, never an exception.
        log.warning("Checkpoint restart of %s will be tried again", child.full, exc_info=True)
        return CheckpointWaiting(f"child `{child.short}`: {UNREADABLE}: {exc}", UNREADABLE)


def _restart_child(
    ctx: ActionContext,
    child: Node,
    text: str,
    *,
    configured: str,
    still_offered: Callable[[tuple[int, int]], str | None],
    session: str | None,
) -> FreshResult | CheckpointWaiting:
    live = read_restart_context(ctx)
    if live is None:
        return fresh_refusal(Reason.DEGRADED)
    if len(continuation(child, text).encode("utf-8")) > MAX_PROMPT_BYTES:
        return FreshResult(
            "fresh", "refused", "checkpoint continuation exceeds the prompt size limit"
        )
    manifest = RestartManifest(
        version=1,
        id=new_host_id(),
        type="restart",
        child=child.short,
        prompt=continuation(child, text),
        agent_only=True,
    )
    sessions = agent_input.live_sessions(ctx.cfg, ctx.incus, child.full)
    if session is None or len(sessions) != 1 or sessions[0].session_id != session:
        return fresh_refusal(Reason.AMBIGUOUS_CHILD)

    def recheck() -> str | None:
        if (reason := child_refusal(ctx, child)) is not None:
            return reason.text
        current = read_restart_context(ctx)
        if current is None:
            return Reason.DEGRADED.text
        override = ctx.incus.config_get_checked(child.full, labels.CHECKPOINT) or ""
        if child_action(current, {labels.CHECKPOINT: override}) != configured:
            return Reason.ACTION_CHANGED.text
        return still_offered((sessions[0].pid, sessions[0].proc_start))

    outcome = actions.checkpoint_restart(live, manifest, session, still_offered=recheck)
    if isinstance(outcome, CheckpointWaiting):
        return outcome
    reason = outcome.reason if isinstance(outcome, actions.CheckpointRefused) else None
    return FreshResult("fresh", outcome.state, outcome.detail, reason)


def apply_fresh_self(
    ctx: ActionContext,
    node: Node,
    session_id: str | None,
    text: str,
    *,
    configured: str,
    still_offered: Callable[[tuple[int, int]], str | None],
    new_session: str | None = None,
) -> FreshResult | CheckpointWaiting:
    """Restart the orchestrator's own agent; waiting and the last check as for `apply_fresh`."""
    if node != ctx.sender or ctx.role() != "orchestrator":
        return fresh_refusal(Reason.NOT_OWN_SESSION)
    if not labels.valid_session_id(session_id):
        return fresh_refusal(Reason.UNKNOWN_SELF)
    assert session_id is not None
    closing = unseen = False
    refused: Reason | None = None

    def idle() -> agent_watch.RestartIdleEvidence | str:
        nonlocal unseen
        status = agent_watch.probe_live_session(ctx.cfg, ctx.incus, node.full, session_id)
        unseen = status is None
        return agent_watch.restart_idle_evidence(ctx.cfg, node.full, status, now=ctx.now)

    try:
        if read_restart_context(ctx, self_target=True) is None:
            return fresh_refusal(Reason.DEGRADED)
        evidence = idle()
    except Exception as exc:
        return CheckpointWaiting(f"{UNREADABLE}: {exc}", UNREADABLE)
    if isinstance(evidence, str):
        return CheckpointWaiting(
            f"waiting for the orchestrator to become idle ({evidence})", evidence, unseen
        )
    if evidence.session.waiting_for:
        reason = "waiting for the orchestrator to become idle"
        return CheckpointWaiting(reason, "a dialog is open")
    if evidence.session.agent != "claude":
        return FreshResult(
            "none", "degraded", f"{evidence.session.agent} cannot restart; using none"
        )

    def before_restart() -> agent_input.Outcome | None:
        nonlocal closing, refused
        if idle() != evidence:
            return agent_input.Outcome("waiting", "agent idle evidence changed before relaunch")
        live = read_restart_context(ctx, self_target=True)
        if live is None:
            refused = Reason.DEGRADED
        elif self_action(live) != configured:
            refused = Reason.ACTION_CHANGED
        if refused is not None:
            return refusal(refused)
        process = evidence.session.pid, evidence.session.proc_start
        if (reason := still_offered(process)) is not None:
            return agent_input.Outcome("waiting", reason)
        closing = True
        return None

    try:
        outcome = agent_input.restart_session(
            ctx.cfg,
            ctx.incus.with_exec_timeout(EXEC_TIMEOUT),
            node.full,
            session_id,
            prompt=continuation(node, text),
            before_restart=before_restart,
            expected_process=(evidence.session.pid, evidence.session.proc_start),
            new_session=new_session,
        )
    except Exception as exc:
        if closing:
            raise
        return CheckpointWaiting(f"{UNREADABLE}: {exc}", UNREADABLE)
    if not closing and outcome.code in MAY_PASS:
        in_doubt = unseen or outcome.code == "no_live_session"
        return CheckpointWaiting(outcome.message, outcome.message, in_doubt)
    if refused is not None:
        return fresh_refusal(refused)
    return FreshResult(
        "fresh", "started" if outcome.code == "restarted" else "refused", outcome.message
    )
