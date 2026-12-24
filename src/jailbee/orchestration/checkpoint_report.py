"""Who hears how a checkpoint ended.

The final report about a child is one unread message to its orchestrator, so every way to
wait for the inbox delivers it, and it survives a broker restart. The matching event stays
in the follower's stream for the record, `quiet`: nobody is told twice. The user is alerted
through the dashboard when nobody else can act: for the orchestrator's own checkpoint, and
for an action on a child that had begun and may have left it stranded. Every other ended
attempt and action stays in the orchestrator's inbox history, already read.
"""

from __future__ import annotations

import logging
import textwrap
from typing import TYPE_CHECKING

from jailbee.inbox.follow_render import checkpoint_step
from jailbee.notify import BODY_LIMIT
from jailbee.orchestration.checkpoint_messages import keep_in_history, notify_user, report
from jailbee.orchestration.checkpoint_state import Reason

if TYPE_CHECKING:
    from collections.abc import Sequence

    from jailbee.orchestration.actions import ActionContext, Node
    from jailbee.orchestration.checkpoint_series import Party


log = logging.getLogger(__name__)

_CUT_SHORT = "no continuation follows the submitted command"


def attempt_failed(party: Party, request: str, failures: Sequence[str]) -> None:
    """An attempt is over; the series goes on or ends without a report of its own."""
    text = f"Attempt {len(failures)} of {party.policy.max_attempts}"
    _record(party.ctx, party.node, f"{text}, request {request}: {failures[-1]}")


def attempt_cancelled(party: Party, request: str, reason: str) -> None:
    """An attempt ended for a reason that is not charged to the series."""
    _record(party.ctx, party.node, f"request {request} was cancelled: {reason}")


def exhausted(party: Party, action: str, failures: Sequence[str]) -> None:
    """The one report of a series that used up its attempts."""
    count = len(failures)
    intro = f"no action after {count} attempt{'' if count == 1 else 's'}"
    detail = f"{intro}: {_numbered(failures)}"
    party.notify(
        "checkpoint-failed",
        quiet=_tell(party, f"{action}: {detail}"),
        action=action,
        stage="start",
        uncertain=False,
        exhausted=True,
        reasons=list(failures),
        detail=detail,
    )
    if party.self_target:
        # Every reason gets its share of the notification.
        share = max(24, (BODY_LIMIT - len(action) - len(intro) - 4) // count - 6)
        short = [textwrap.shorten(reason, share, placeholder="…") for reason in failures]
        _alert_user(party.ctx, party.node, action, f"{intro}: {_numbered(short)}", self_target=True)


def action_failed(
    party: Party,
    action: str,
    detail: str,
    *,
    stage: str,
    uncertain: bool,
    outcome: str | None = None,
    reason: Reason | None = None,
    stranded: bool = True,
    addition: str = "",
) -> None:
    """An accepted checkpoint ended for good without its action, or without its continuation.

    `outcome` is the result of a restart, or `degraded`, which have an event of their own.
    `reason` is the typed one behind `detail`, if there is one.
    `stranded` is False if no agent can be waiting for what follows an action that had begun.
    `addition` is for the orchestrator's message alone.
    """
    # A child that is done needs neither the action nor anybody's attention.
    finished = reason is Reason.FINISHED
    fields: dict[str, object] = {"action": action}
    if outcome is not None:
        fields["outcome"] = outcome
    fields.update(stage=stage, uncertain=uncertain, detail=detail)
    kind = "checkpoint-failed" if outcome is None else "checkpoint-applied"
    text = f"{checkpoint_step(stage, uncertain)}: {detail}"
    told = not finished and _tell(party, f"{action}: {text}{addition}")
    if not told:
        _record(party.ctx, party.node, f"{action}: {text}")
    party.notify(kind, quiet=finished or told, **fields)
    begun = uncertain or stage != "start"
    if not finished and (party.self_target or (begun and stranded)):
        _alert_user(party.ctx, party.node, action, text, self_target=party.self_target)


def cancelled(
    party: Party,
    action: str,
    reason: str,
    *,
    configured: str,
    waited: bool,
    begun: bool,
    stranded: bool,
) -> None:
    """A change outside the checkpoint ended the negotiation.

    That concerns somebody only if an agent `waited` for its action or the action had `begun`;
    `stranded` says that the agent may still wait for what follows it.
    """
    told = False
    if waited or begun:
        step = _CUT_SHORT if begun else "cancelled before it started"
        text = f"{action}: {step}: {reason}"
        told = _tell(party, text)
        if not told:
            _record(party.ctx, party.node, text)
    party.notify(
        "checkpoint-applied",
        quiet=told or not (waited or begun),
        action=configured,
        outcome="cancelled",
        detail=reason,
    )
    if begun and stranded:
        text = f"{_CUT_SHORT}: {reason}"
        _alert_user(party.ctx, party.node, action, text, self_target=party.self_target)


def cut_short(ctx: ActionContext, node: Node, reason: str, *, self_target: bool) -> None:
    """A submitted compact lost its continuation, and there is no orchestrator to tell."""
    text = f"{_CUT_SHORT}: {reason}"
    _record(ctx, node, f"compact: {text}")
    _alert_user(ctx, node, "compact", text, self_target=self_target)


def succeeded(party: Party, action: str, detail: str = "") -> None:
    _record(party.ctx, party.node, f"{action}: done" + (f"; {detail}" if detail else ""))


def _numbered(reasons: Sequence[str]) -> str:
    return "; ".join(f"({number}) {reason}" for number, reason in enumerate(reasons, 1))


def _tell(party: Party, text: str) -> bool:
    """Send a child's orchestrator its one report; if that fails, the event must announce it."""
    if party.self_target:
        return False
    try:
        report(party.ctx, party.ctx.sender, f"Context checkpoint of {party.node.short}: {text}")
    except Exception:
        log.warning("Could not report the checkpoint of %s", party.node.full, exc_info=True)
        return False
    return True


def _record(ctx: ActionContext, node: Node, text: str) -> None:
    """Best effort: the history never holds up the checkpoint itself."""
    try:
        keep_in_history(ctx, ctx.sender, "broker", f"Context checkpoint of {node.short}: {text}")
    except Exception:
        log.warning("Could not record the checkpoint of %s", node.full, exc_info=True)


def _alert_user(
    ctx: ActionContext, node: Node, action: str, detail: str, *, self_target: bool
) -> None:
    title = "Self-checkpoint failed" if self_target else "Child checkpoint needs a look"
    body = "".join(char if char.isprintable() else " " for char in f"{action}: {detail}")
    notify_user(ctx, node, title, body[:BODY_LIMIT])
