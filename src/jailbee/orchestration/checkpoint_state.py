"""What a checkpoint's action is made of: the offer, the permission, its progress and its refusals.

A leaf: the modules that decide, act and store all build on it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Literal

from jailbee import agent_input

START_LIMIT = 60.0
"""Seconds from acceptance within which the action must start."""

INTERRUPTED = "the broker restarted while the action was under way"
NO_AGENT = (
    "the broker restarted while the action was under way; the old agent was closed and "
    "no new one runs, and none is started automatically"
)
UNREADABLE = "the container could not be checked"
TOO_SLOW = "the checks before it took longer than the start limit"


class Reason(Enum):
    """Why an action did not take place, where that decides how the negotiation goes on.

    Decisions compare the member; `text` is for people.
    """

    DEGRADED = "degraded"
    FINISHED = "finished"
    ACTION_CHANGED = "action_changed"
    ACTION_DISABLED = "action_disabled"
    OWNER_CHANGED = "owner_changed"
    NOT_OWN_SESSION = "not_own_session"
    AMBIGUOUS_CHILD = "ambiguous_child"
    UNKNOWN_SELF = "unknown_self"
    UNKNOWN_SESSION = "unknown_session"
    CHILD_REPLACED = "child_replaced"
    CHILD_NOT_IDLE = "child_not_idle"
    AGENT_REPLACED = "agent_replaced"
    IDLE_TIMEOUT = "idle_timeout"

    @property
    def text(self) -> str:
        return _TEXTS[self]

    @property
    def ends_series(self) -> bool:
        """Whether the same action must not be asked for again."""
        return self in _SERIES_ENDS

    @property
    def session_in_doubt(self) -> bool:
        """Whether it is open who would receive a new request."""
        return self in _SESSION_IN_DOUBT


_TEXTS = {
    Reason.DEGRADED: "restart is not in the current grant",
    Reason.FINISHED: "child is already finished or pending destroy",
    Reason.ACTION_CHANGED: "the checkpoint action changed",
    Reason.ACTION_DISABLED: "checkpoint action is disabled",
    Reason.OWNER_CHANGED: "child identity or ownership changed",
    Reason.NOT_OWN_SESSION: "not the orchestrator's own session",
    Reason.AMBIGUOUS_CHILD: "child session could not be identified unambiguously",
    Reason.UNKNOWN_SELF: "orchestrator session could not be identified",
    Reason.UNKNOWN_SESSION: "checkpoint session could not be identified",
    Reason.CHILD_REPLACED: "child session changed",
    Reason.CHILD_NOT_IDLE: "child session changed or is not idle",
    Reason.AGENT_REPLACED: "agent session changed during compaction",
    Reason.IDLE_TIMEOUT: "timed out waiting for the agent to become idle",
}

_SERIES_ENDS = frozenset(
    {
        Reason.DEGRADED,
        Reason.FINISHED,
        Reason.ACTION_CHANGED,
        Reason.ACTION_DISABLED,
        Reason.OWNER_CHANGED,
        Reason.NOT_OWN_SESSION,
    }
)

_SESSION_IN_DOUBT = frozenset(
    {
        Reason.AMBIGUOUS_CHILD,
        Reason.UNKNOWN_SELF,
        Reason.UNKNOWN_SESSION,
        Reason.CHILD_REPLACED,
        Reason.CHILD_NOT_IDLE,
    }
)

MAY_PASS = frozenset(
    {
        "waiting",
        "pane_busy",
        "waiting_at_dialog",
        agent_input.INPUT_BLOCKED,
        "container_not_running",
        "no_live_session",
        "no_pane",
        "delivery_error",
        "restart_error",
    }
)
"""Outcomes that a failed read or a passing state can cause. While nothing has been
typed or closed, they are checked again within the start limit."""

EXEC_TIMEOUT = 15
"""Seconds one look into a container may take on the thread that serves every request."""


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


@dataclass(frozen=True)
class CheckpointWaiting:
    """A restart that did not happen yet: nothing was closed, and it may be tried again."""

    detail: str
    # The bare reason, phrased for the agent itself rather than its orchestrator.
    reason: str | None = None
    # Whether it could not even be told whose session this is.
    in_doubt: bool = False
    state: Literal["waiting"] = field(default="waiting", init=False)


@dataclass(frozen=True)
class Refused(agent_input.Outcome):
    """An input that was not typed, for a reason that decides what follows."""

    reason: Reason = field(kw_only=True)


def refusal(reason: Reason) -> Refused:
    code = "degraded" if reason is Reason.DEGRADED else "failed"
    return Refused(code, reason.text, reason=reason)


def reason_of(outcome: agent_input.Outcome) -> Reason | None:
    return outcome.reason if isinstance(outcome, Refused) else None


@dataclass(frozen=True)
class FreshResult:
    """How a `fresh` ended: the action that remains, its outcome and the detail to report."""

    action: str
    outcome: str
    detail: str
    reason: Reason | None = None


def fresh_refusal(reason: Reason) -> FreshResult:
    if reason is Reason.DEGRADED:
        return FreshResult("none", "degraded", reason.text, reason)
    return FreshResult("fresh", "refused", reason.text, reason)
