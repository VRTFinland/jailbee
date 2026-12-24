"""The texts a checkpoint cycle sends to an agent, and how they are delivered."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from jailbee.context_levels import usage_text
from jailbee.orchestration import outbox
from jailbee.orchestration.protocol import InboxMessage, new_host_id

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from jailbee.incus import Incus
    from jailbee.orchestration.actions import ActionContext, Node
    from jailbee.orchestration.checkpoint_cycle import Reminder
    from jailbee.orchestration.child_context import ContextUsage


log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Outgoing:
    """A message or a notice for the user; repeated under the same `id`, it counts once."""

    uuid: str
    full: str
    id: str
    # An inbox item; None for a notice.
    item: Mapping[str, object] | None = None
    read: bool = False
    title: str = ""
    body: str = ""


def send(ctx: ActionContext, message: Outgoing) -> None:
    """Deliver it, or during a negotiation step leave it to the ledger."""
    if ctx.ledger is not None:
        ctx.ledger.outgoing.append(message)
    else:
        hand_over(ctx.incus, ctx.root, message, now=ctx.now, seq=next(ctx.seq))


def hand_over(incus: Incus, root: Path, message: Outgoing, *, now: datetime, seq: int) -> None:
    """Deliver by its id: a second time nothing is added."""
    if message.item is None:
        from jailbee.notification_spool import queue_host_notice

        try:
            queue_host_notice(message.uuid, message.title, message.body, message.id)
        except (OSError, ValueError):
            log.warning("Could not queue the checkpoint notification for %s", message.full)
        return
    outbox.deliver(
        incus,
        root,
        message.full,
        dict(message.item),
        running=True,
        uid=None,
        now=now,
        seq=seq,
        recipient_uuid=message.uuid,
        acked=message.read,
    )


def notify_user(ctx: ActionContext, node: Node, title: str, body: str) -> None:
    send(ctx, Outgoing(node.key, node.full, new_host_id(), title=title, body=body))


def stamp(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


def reply_command(request: str, kind: str = "checkpoint") -> str:
    text = "..." if kind == "checkpoint" else "<reason>"
    return f'`jailbee inbox send message --kind {kind} --request {request} --wait --text "{text}"`'


def request_body(
    reading: ContextUsage,
    action: str,
    *,
    request: str,
    until: float,
    reminder: Reminder | None = None,
    self_target: bool = False,
) -> str:
    """The short message that asks for a checkpoint, says why, and names the choices."""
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
    if reminder == "growth":
        why = f"Your context has grown since the last request. {why}"
    elif reminder == "cooling":
        why = (
            "You deferred a checkpoint and your prompt cache is about to expire; "
            f"checkpointing now is cheaper than after that. {why}"
        )
    elif reminder == "pressure":
        why = f"This request replaces any earlier one because your context has grown. {why}"
    skill = "jailbee-orchestration" if self_target else "jailbee-orchestration-child"
    return (
        f"{why} Effective follow-up action: {action}.\n\n"
        f"Answer request {request} by {stamp(until)}:\n"
        "- checkpoint: at your next clean boundary, commit your work and send enough text "
        f"to resume: {reply_command(request)}. Run it as its own command, with the request "
        "id written out, and end your turn right after it: the action starts at the end of "
        "that turn, within 60 seconds of acceptance, and any newer work cancels it. "
        "A checkpoint is not a done report.\n"
        "- defer: finish a critical step first, then send that checkpoint with the same "
        f"request id; the deadline no longer applies: {reply_command(request, 'defer')}.\n"
        "- decline: keep this context and continue working, for example to finish a nearly "
        f"complete task: {reply_command(request, 'decline')}. "
        "You are asked again only after your context has grown.\n"
        f"Details: the `{skill}` skill."
    )


def not_applied(reason: str) -> str:
    """How an accepted checkpoint ended, for the agent that waits for its action."""
    return f"Your checkpoint was not applied ({reason}). Continue the work in this session."


def unanswered(request: str) -> str:
    return f"Checkpoint request {request} was not answered in time and is closed."


def send_final_note(
    ctx: ActionContext,
    child: Node,
    ending: str,
    *,
    self_target: bool = False,
    may_follow: bool = False,
) -> None:
    """Tell an agent how its request ended, and that no action follows.

    `may_follow` is for a series that goes on: a new request can come at any time.
    """
    if may_follow:
        body = (
            f"{ending} No restart or compaction is coming for it: continue working. "
            "A new request may follow soon."
        )
    else:
        body = (
            f"{ending} No restart or compaction is coming for it, and no further request "
            "follows now: continue working. You may be asked again later if your context changes."
        )
    if not self_target:
        body += (
            " If you would rather be restarted now, commit, then exit with `/exit`; "
            "your orchestrator can restart you."
        )
    deliver_note(ctx, child, child.config["volatile.uuid"], body)


def release(
    ctx: ActionContext,
    child: Node,
    reason: str,
    *,
    self_target: bool = False,
    uncertain: bool = False,
    note: str = "",
    compacted: bool = False,
    failed: bool = False,
) -> None:
    """Best effort: tell an agent that waits for its checkpoint that nothing will come.

    `uncertain` is for an action that may have begun, or, with `compacted`, is known to have
    ended in a compacted context. The agent may then remember nothing, so its own `note` is
    quoted, in words that also hold if its context is intact. `failed` says that it is: the
    agent carried out the compact command, and nothing was compacted.
    """
    try:
        if uncertain:
            branch = child.config.get("user.jailbee.branch", child.short)
            quoted = f"your checkpoint note on branch {branch}: «{note}»"
            if compacted:
                body = (
                    "Your context was compacted after your checkpoint, but the continuation was "
                    f"not sent ({reason}). Resume from {quoted}."
                )
            elif failed:
                body = (
                    f"The compaction for your checkpoint failed ({reason}). Your context was not "
                    f"compacted, and it is not tried again. Continue from {quoted}."
                )
            else:
                body = (
                    "It is not known whether the action for your checkpoint was carried out "
                    f"({reason}). It is not tried again. If your context was compacted or you "
                    f"were restarted, resume from {quoted}. "
                    "Otherwise continue the work in this session."
                )
            deliver_note(ctx, child, child.config["volatile.uuid"], body)
        else:
            send_final_note(ctx, child, not_applied(reason), self_target=self_target)
    except Exception:
        log.exception("Could not tell %s that its checkpoint was cancelled", child.full)


def record_decision(
    ctx: ActionContext, owner: Node, sender: Node, kind: str, request: str, reason: str
) -> None:
    """Keep an agent's decision in its orchestrator's history: no alert."""
    verb = {"decline": "Declined", "defer": "Deferred"}[kind]
    text = f"{verb} context checkpoint request {request}: {reason}"
    keep_in_history(ctx, owner, sender.short, text)


def keep_in_history(ctx: ActionContext, owner: Node, sender: str, text: str) -> None:
    """Store a note for the orchestrator as already read: it wakes and interrupts nobody."""
    _to_orchestrator(ctx, owner, sender, "note", text, read=True)


def report(ctx: ActionContext, owner: Node, text: str) -> None:
    """Send the orchestrator an unread message: it wakes whoever waits for its inbox."""
    _to_orchestrator(ctx, owner, "broker", "checkpoint", text, read=False)


def _to_orchestrator(
    ctx: ActionContext, owner: Node, sender: str, kind: str, text: str, *, read: bool
) -> None:
    _send_message(ctx, owner, owner.config["volatile.uuid"], sender, kind, text, read=read)


def deliver_note(ctx: ActionContext, child: Node, uuid: str, body: str) -> None:
    _send_message(ctx, child, uuid, "broker", "note", body)


def _send_message(
    ctx: ActionContext,
    to: Node,
    uuid: str,
    sender: str,
    kind: str,
    body: str,
    *,
    read: bool = False,
) -> None:
    message = InboxMessage.model_validate(
        {
            "version": 1,
            "id": new_host_id(),
            "type": "message",
            "from": sender,
            "kind": kind,
            "body": body,
        }
    )
    item = message.model_dump(mode="json", by_alias=True)
    send(ctx, Outgoing(uuid, to.full, message.id, item, read))


def continuation(child: Node, note: str) -> str:
    branch = child.config.get("user.jailbee.branch", child.short)
    return (
        f"Continuing on branch {branch} after a context checkpoint. "
        f"Your checkpoint note: «{note}». Resume from there."
    )
