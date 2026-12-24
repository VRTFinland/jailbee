"""Who hears how a checkpoint ended.

The orchestrator's follower gets every event, but announces only those that are not
`quiet`: what somebody may have to act on. The user is alerted through the dashboard when
nobody else can act: for the orchestrator's own checkpoint, and for an action on a child
that had begun and may have left it stranded. Every ended attempt and action also stays in
the orchestrator's inbox history, already read.
"""

from __future__ import annotations

import logging
import textwrap
from typing import TYPE_CHECKING

from jailbee.inbox.follow_render import checkpoint_step
from jailbee.notify import BODY_LIMIT, queue_notify
from jailbee.orchestration.checkpoint_actions import FINISHED
from jailbee.orchestration.checkpoint_messages import keep_in_history

if TYPE_CHECKING:
    from collections.abc import Sequence

    from jailbee.orchestration.actions import ActionContext, Node
    from jailbee.orchestration.checkpoint_series import Party


log = logging.getLogger(__name__)


def attempt_failed(party: Party, request: str, failures: Sequence[str]) -> None:
    """An attempt is over; the series goes on or ends without a report of its own."""
    text = f"Attempt {len(failures)} of {party.policy.max_attempts}"
    _record(party.ctx, party.node, f"{text}, request {request}: {failures[-1]}")


def exhausted(party: Party, action: str, failures: Sequence[str]) -> None:
    """The one report of a series that used up its attempts."""
    count = len(failures)
    intro = f"no action after {count} attempt{'' if count == 1 else 's'}"
    party.notify(
        "checkpoint-failed",
        action=action,
        stage="start",
        uncertain=False,
        exhausted=True,
        reasons=list(failures),
        detail=f"{intro}: {_numbered(failures)}",
    )
    if party.self_target:
        # Every reason gets its share of the notification.
        share = max(24, (BODY_LIMIT - len(action) - len(intro) - 4) // count - 6)
        short = [textwrap.shorten(reason, share, placeholder="…") for reason in failures]
        _alert_user(party.node, action, f"{intro}: {_numbered(short)}", self_target=True)


def action_failed(
    party: Party,
    action: str,
    detail: str,
    *,
    stage: str,
    uncertain: bool,
    outcome: str | None = None,
) -> None:
    """An accepted checkpoint ended for good without its action, or without its continuation.

    `outcome` is the result of a restart, or `degraded`, which have an event of their own.
    """
    # A child that is done needs neither the action nor anybody's attention.
    finished = detail == FINISHED
    fields: dict[str, object] = {"action": action}
    if outcome is not None:
        fields["outcome"] = outcome
    fields.update(stage=stage, uncertain=uncertain, detail=detail)
    kind = "checkpoint-failed" if outcome is None else "checkpoint-applied"
    party.notify(kind, quiet=finished, **fields)
    text = f"{checkpoint_step(stage, uncertain)}: {detail}"
    _record(party.ctx, party.node, f"{action}: {text}")
    if not finished and (party.self_target or uncertain or stage != "start"):
        _alert_user(party.node, action, text, self_target=party.self_target)


def cut_short(ctx: ActionContext, node: Node, reason: str, *, self_target: bool) -> None:
    """A submitted compact lost its continuation to a change outside the checkpoint."""
    text = f"no continuation follows the submitted command: {reason}"
    _record(ctx, node, f"compact: {text}")
    _alert_user(node, "compact", text, self_target=self_target)


def succeeded(party: Party, action: str, detail: str = "") -> None:
    _record(party.ctx, party.node, f"{action}: done" + (f"; {detail}" if detail else ""))


def _numbered(reasons: Sequence[str]) -> str:
    return "; ".join(f"({number}) {reason}" for number, reason in enumerate(reasons, 1))


def _record(ctx: ActionContext, node: Node, text: str) -> None:
    """Best effort: the history never holds up the checkpoint itself."""
    try:
        keep_in_history(ctx, ctx.sender, "broker", f"Context checkpoint of {node.short}: {text}")
    except Exception:
        log.warning("Could not record the checkpoint of %s", node.full, exc_info=True)


def _alert_user(node: Node, action: str, detail: str, *, self_target: bool) -> None:
    from jailbee.notification_spool import instance_directory, spool_root

    title = "Self-checkpoint failed" if self_target else "Child checkpoint needs a look"
    body = "".join(char if char.isprintable() else " " for char in f"{action}: {detail}")
    try:
        queue_notify(title, body[:BODY_LIMIT], spool=instance_directory(spool_root(), node.key))
    except (OSError, ValueError):
        log.warning("Could not queue the checkpoint notification for %s", node.full)
