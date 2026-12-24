"""The held-back note of a checkpoint whose permission is already void.

A checkpoint ends without a word when the child is done or its context gets
compacted. Both can become known later than the event that voided the permission:
Claude Code records the command that sends `done` before the broker receives it, and
a compaction leaves no record until it ends. So the note, the failure event and the
replacement request wait a little, and are dropped if either arrives meanwhile.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from jailbee.orchestration.checkpoint_actions import offered_turn

if TYPE_CHECKING:
    from jailbee.orchestration.actions import ActionContext, Node
    from jailbee.orchestration.checkpoint_actions import Offer

NOTE_HOLD = 5.0
"""Seconds the note waits after the permission became void, or after a busy session has settled."""

BUSY_HOLD = 300.0
"""The longest wait for a session that stays busy without a record to explain it."""


@dataclass
class Held:
    """What to tell the agent later. It carries no permission: only the old offer's identity."""

    offer: Offer
    # For the orchestrator, and for the agent itself.
    detail: str
    reason: str
    # `clock()` at which the note is sent.
    due: float
    # While the session may be compacting, `due` is not reached before this.
    settles_by: float | None = None
    # Whether a new request must wait for a later reading of the same session.
    in_doubt: bool = False
    # False if only a broker restart ended the permission: that uses no attempt.
    counts: bool = True


def shortly(offer: Offer, reason: str, *, mono: float, in_doubt: bool = False) -> Held:
    return Held(offer, reason, reason, due=mono + NOTE_HOLD, in_doubt=in_doubt)


NOT_BEGUN = "the broker restarted before the action began"


def not_begun(offer: Offer, *, mono: float) -> Held:
    """The broker restarted before it acted: nothing happened, and no attempt is used."""
    return Held(offer, NOT_BEGUN, NOT_BEGUN, due=mono + NOTE_HOLD, counts=False)


def while_busy(
    offer: Offer, detail: str, reason: str, *, mono: float, in_doubt: bool = False
) -> Held:
    limit = mono + BUSY_HOLD
    return Held(offer, detail, reason, due=limit, settles_by=limit, in_doubt=in_doubt)


def is_due(
    ctx: ActionContext, node: Node, held: Held, session_id: str | None, *, mono: float, wall: float
) -> bool:
    """Whether the note must be sent now; a busy session that settled brings it forward."""
    if held.settles_by is not None and not may_be_compacting(
        ctx, node, held.offer, session_id, wall
    ):
        # The boundary may reach the disk a moment after the session looks idle.
        held.due = min(held.due, mono + NOTE_HOLD)
        held.settles_by = None
    return mono >= held.due


def may_be_compacting(
    ctx: ActionContext, node: Node, offer: Offer, session_id: str | None, wall: float
) -> bool:
    """Whether the session is busy after the offered turn and no record says why."""
    return offered_turn(ctx, node, offer, session_id, wall).may_compact and _busy(
        ctx, node, offer.agent, session_id
    )


def _busy(ctx: ActionContext, node: Node, agent: str, session_id: str | None) -> bool:
    """The session's own word, from its record on the host; unreadable is not busy."""
    from jailbee.accounts.adapters.base import get_adapter

    try:
        adapter = get_adapter(agent)
        records = [
            session
            for session in adapter.read_sessions(adapter.session_home(ctx.cfg, node.full))
            if session.session_id == session_id
        ]
    except Exception:
        return False
    if not records:
        return False
    newest = max(records, key=lambda s: s.updated_at if s.updated_at is not None else -1)
    return newest.state == "busy"
