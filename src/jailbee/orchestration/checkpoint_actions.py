"""Carry out a checkpoint's follow-up: a guarded `fresh` restart or `compact`."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING

from jailbee import agent_input
from jailbee.accounts.models import OfferedTurn
from jailbee.orchestration import agent_watch, labels
from jailbee.orchestration.checkpoint_messages import continuation
from jailbee.orchestration.outbox import has_unread_pending
from jailbee.orchestration.protocol import new_host_id
from jailbee.orchestration.store import BrokerStore, store_path

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from jailbee.config import Config
    from jailbee.orchestration.actions import ActionContext, CheckpointWaiting, Node


log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Submitted:
    process: tuple[int, int]
    session_id: str
    # The last check before the command was typed; a turn that ended before it is an old one.
    at: datetime
    command: str


@dataclass(frozen=True)
class Offer:
    """What identifies the turn that sent a checkpoint; by itself it permits nothing."""

    request: str
    agent: str
    accepted_at: datetime
    # The message that carried the checkpoint, and the newest inbox item before it.
    message: str
    inbox_seq: int


@dataclass
class PendingAction:
    """An accepted checkpoint: permission for one action at the end of its turn."""

    note: str
    offer: Offer
    # When the action must have started; once submitted, when it must be complete.
    deadline: float
    completion_seconds: float
    submitted: Submitted | None = None
    # The last check has passed and input or a restart followed: from here on the action
    # may have begun, so a failure is never one to start it.
    begun: bool = False
    # The agent's records confirmed the submitted compaction: only the continuation is left.
    confirmed: bool = False
    # Its last check has passed too: the continuation may have arrived.
    continuing: bool = False
    # The continuation was certainly submitted: nothing is left to do.
    continued: bool = False
    # What was about to be typed or closed, stored before that: the agent's identity, the
    # time and the command (empty for a restart). It outlives a broker crash.
    intent: Submitted | None = None
    # When the compaction or the replacement must be complete, counted from the intent.
    complete_by: float | None = None
    # The new session of the orchestrator's own restart, named in advance.
    replacement: str | None = None
    # The tmux buffer of the input that is being typed. Its mark tells whether it was submitted.
    buffer: str | None = None
    # One whose answer is recorded here: it only has to be removed.
    used_buffer: str | None = None
    # How many compact commands of ours may have been submitted.
    sends: int = 0
    # Set when a broker crash left open whether an input or a restart happened: `clock()`
    # until which evidence of it may still arrive. It ends with that evidence.
    interrupted: float | None = None
    # The one repetition that such a crash allows is used up: of the command or the restart,
    # and of the continuation.
    resent: bool = False
    continuation_resent: bool = False
    # Why the last attempt had to wait, reported if the action times out: the
    # orchestrator's detail and the bare reason told to the agent itself.
    waiting: str | None = None
    waiting_reason: str | None = None
    # At the last look it could not be told who would receive a new request.
    in_doubt: bool = False

    def underway(self) -> bool:
        """Whether the permission is used: the action has, or may have, begun."""
        return self.begun or self.submitted is not None

    def wait_for(self, reason: str, detail: str | None = None, *, in_doubt: bool = False) -> None:
        self.waiting, self.waiting_reason = detail or reason, reason
        self.in_doubt = in_doubt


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


def action_now(
    ctx: ActionContext, node: Node, cfg: Config | None, *, self_target: bool = False
) -> str | None:
    """The action configured at this moment, from the live labels; None if that is unknown."""
    if cfg is None:
        return None
    try:
        raw = ctx.incus.config_get_checked(ctx.sender.full, labels.GRANT) or ""
        sender = replace(ctx.sender, config={**ctx.sender.config, labels.GRANT: raw})
        live = replace(ctx, cfg=cfg, sender=sender)
        if self_target:
            return self_action(live)
        override = ctx.incus.config_get_checked(node.full, labels.CHECKPOINT) or ""
        return child_action(live, {labels.CHECKPOINT: override})
    except Exception:
        return None


START_LIMIT = 60.0
"""Seconds from acceptance within which the action must start."""

DEGRADED = "restart is not in the current grant"
FINISHED = "child is already finished or pending destroy"
INTERRUPTED = "the broker restarted while the action was under way"
NO_AGENT = (
    "the broker restarted while the action was under way; the old agent was closed and "
    "no new one runs, and none is started automatically"
)
IDLE_TIMEOUT = "timed out waiting for the agent to become idle"
UNREADABLE = "the container could not be checked"
TOO_SLOW = "the checks before it took longer than the start limit"
ACTION_CHANGED = "checkpoint action changed"
ACTION_DISABLED = "checkpoint action is disabled"
OWNER_CHANGED = "child identity or ownership changed"
NOT_OWN_SESSION = "not the orchestrator's own session"

SERIES_ENDS = frozenset(
    {FINISHED, DEGRADED, ACTION_CHANGED, ACTION_DISABLED, OWNER_CHANGED, NOT_OWN_SESSION}
)
"""Refusals after which the same action must not be asked for again."""

AMBIGUOUS_CHILD = "child session could not be identified unambiguously"
UNKNOWN_SELF = "orchestrator session could not be identified"
UNKNOWN_SESSION = "checkpoint session could not be identified"
SESSION_REPLACED = "checkpoint session changed"
CHILD_REPLACED = "child session changed"
CHILD_NOT_IDLE = "child session changed or is not idle"

SESSION_IN_DOUBT = frozenset(
    {
        AMBIGUOUS_CHILD,
        UNKNOWN_SELF,
        UNKNOWN_SESSION,
        SESSION_REPLACED,
        CHILD_REPLACED,
        CHILD_NOT_IDLE,
    }
)
"""Refusals that leave open who would receive a new request."""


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
    still_offered: Callable[[tuple[int, int]], str | None],
    session_id: str | None = None,
) -> tuple[str, str, str] | CheckpointWaiting:
    """Restart a child's agent; waiting means that nothing was closed and it may be tried again.

    `still_offered` is the last check before the agent, given by its process, is closed.
    """
    from jailbee.orchestration import actions

    try:
        return _restart_child(
            ctx, child, text, configured=configured, still_offered=still_offered, session=session_id
        )
    except Exception as exc:
        # A failure after the old agent was closed is an outcome, never an exception.
        log.warning("Checkpoint restart of %s will be tried again", child.full, exc_info=True)
        return actions.CheckpointWaiting(f"child `{child.short}`: {UNREADABLE}: {exc}", UNREADABLE)


def _restart_child(
    ctx: ActionContext,
    child: Node,
    text: str,
    *,
    configured: str,
    still_offered: Callable[[tuple[int, int]], str | None],
    session: str | None,
) -> tuple[str, str, str] | CheckpointWaiting:
    from jailbee.orchestration import actions
    from jailbee.orchestration.protocol import RestartManifest

    live = read_restart_context(ctx)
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
    sessions = agent_input.live_sessions(ctx.cfg, ctx.incus, child.full)
    if session is None or len(sessions) != 1 or sessions[0].session_id != session:
        return "fresh", "refused", AMBIGUOUS_CHILD

    def recheck() -> str | None:
        if (reason := child_refusal(ctx, child)) is not None:
            return reason
        current = read_restart_context(ctx)
        if current is None:
            return DEGRADED
        override = ctx.incus.config_get_checked(child.full, labels.CHECKPOINT) or ""
        if child_action(current, {labels.CHECKPOINT: override}) != configured:
            return ACTION_CHANGED
        return still_offered((sessions[0].pid, sessions[0].proc_start))

    outcome = actions.checkpoint_restart(live, manifest, session, still_offered=recheck)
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
    still_offered: Callable[[tuple[int, int]], str | None],
    new_session: str | None = None,
) -> tuple[str, str, str] | CheckpointWaiting:
    """Restart the orchestrator's own agent; waiting and the last check as for `apply_fresh`."""
    from jailbee.orchestration.actions import CheckpointWaiting

    if node != ctx.sender or ctx.role() != "orchestrator":
        return "fresh", "refused", NOT_OWN_SESSION
    if not labels.valid_session_id(session_id):
        return "fresh", "refused", UNKNOWN_SELF
    assert session_id is not None
    closing = unseen = False

    def idle() -> agent_watch.RestartIdleEvidence | str:
        nonlocal unseen
        status = agent_watch.probe_live_session(ctx.cfg, ctx.incus, node.full, session_id)
        unseen = status is None
        return agent_watch.restart_idle_evidence(ctx.cfg, node.full, status, now=ctx.now)

    try:
        if read_restart_context(ctx, self_target=True) is None:
            return "none", "degraded", DEGRADED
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
        return "none", "degraded", f"{evidence.session.agent} cannot restart; using none"

    def before_restart() -> agent_input.Outcome | None:
        nonlocal closing
        if idle() != evidence:
            return agent_input.Outcome("waiting", "agent idle evidence changed before relaunch")
        live = read_restart_context(ctx, self_target=True)
        if live is None:
            return agent_input.Outcome("degraded", DEGRADED)
        if self_action(live) != configured:
            return agent_input.Outcome("failed", ACTION_CHANGED)
        process = evidence.session.pid, evidence.session.proc_start
        if (reason := still_offered(process)) is not None:
            return agent_input.Outcome("waiting", reason)
        closing = True
        return None

    try:
        outcome = agent_input.restart_session(
            ctx.cfg,
            ctx.incus.with_exec_timeout(15),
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
    if outcome.code == "degraded":
        return "none", "degraded", outcome.message
    return (
        "fresh",
        "started" if outcome.code == "restarted" else "refused",
        outcome.message,
    )


MAY_PASS = frozenset(
    {
        "waiting",
        "pane_busy",
        "waiting_at_dialog",
        "container_not_running",
        "no_live_session",
        "no_pane",
        "delivery_error",
        "restart_error",
    }
)
"""Outcomes that a failed read or a passing state can cause. While nothing has been
typed or closed, they are checked again within the start limit."""


def child_refusal(ctx: ActionContext, child: Node) -> str | None:
    """Why this child must not be acted on: another owner, finished, or about to go."""

    def read(key: str) -> str:
        return ctx.incus.config_get_checked(child.full, key) or ""

    if read("volatile.uuid") != child.key or read(labels.SPAWNED_BY) != ctx.sender.full:
        return OWNER_CHANGED
    state = {key: read(key) for key in (labels.STATE, labels.DONE_SHA, labels.LAST_IMPORT)}
    if labels.is_finished(state) or read(labels.PENDING_DESTROY):
        return FINISHED
    return None
