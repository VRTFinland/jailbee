"""One agent's checkpoint negotiation: the open request, its answer, and when to ask again."""

from __future__ import annotations

import math
import secrets
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from jailbee.context_levels import grown_by_step

if TYPE_CHECKING:
    from jailbee.orchestration.checkpoint_actions import PendingAction
    from jailbee.orchestration.child_context import Sample

type Decision = Literal["decline", "defer"]
type Reminder = Literal["growth", "cooling"]


def new_request_id() -> str:
    """Name one checkpoint request; a reply authorizes only the request it names."""
    return "ck-" + secrets.token_hex(6)


@dataclass
class Cycle:
    # When the reply is due: None once no reply is awaited, infinite once deferred.
    deadline: float | None
    # What the current request offered, after grant and capability limits.
    action: str
    # The configured action behind it; a change cancels the request.
    configured: str
    request: str = field(default_factory=new_request_id)
    # Earlier requests of this session and why each can no longer be answered.
    retired: dict[str, str] = field(default_factory=dict)
    armed: bool = False
    pending: PendingAction | None = None
    rearm_after: float = 0.0
    session_id: str | None = None
    overdue: bool = False
    # A timed-out idle wait reopens the reply window once per request.
    reopened: bool = False
    closed_reason: str = "no checkpoint window is open"
    # What the agent chose instead of a checkpoint, and the measured tokens then.
    decision: Decision | None = None
    tokens: int | None = None
    baseline: int | None = None
    # One cooling reminder per growth step, however often the agent defers.
    cooling_used: bool = False

    def retire(self) -> dict[str, str]:
        """The retired requests once a newer one replaces the current request."""
        retired = {**self.retired, self.request: "it was replaced by a newer request"}
        return dict(list(retired.items())[-20:])

    def unusable(self, request: str | None) -> str | None:
        """Why this reply does not answer the current request, if it does not."""
        if request == self.request:
            return None
        if request is None:
            reason = "the reply names no request; add `--request ID` from the broker's message"
        else:
            why = self.retired.get(request, "it is not a request of this session")
            reason = f"request {request} cannot be used: {why}"
        if self.deadline is not None:
            reason += f"; the current request is {self.request}"
        return reason

    def decide(self, decision: Decision, at: float) -> None:
        """Answer without a checkpoint: a decline closes the request, a defer only its timer."""
        self.decision = decision
        self.armed = False
        self.baseline = self.tokens
        # A sample from before the decision neither rearms nor calls for a reminder.
        self.rearm_after = at
        if decision == "defer":
            self.deadline = math.inf
        else:
            self.deadline = None
            self.closed_reason = "it was declined"

    def reminder(self, sample: Sample) -> Reminder | None:
        """Say why the agent that declined or deferred is asked again."""
        tokens = sample.usage["tokens"]
        if tokens is None or self.decision is None or sample.at is None:
            return None
        if sample.at <= self.rearm_after:
            return None
        if self.baseline is None or tokens < self.baseline:
            self.baseline = tokens
        if grown_by_step(self.baseline, tokens, sample.usage["window"]):
            return "growth"
        # Only a deferred agent wants to be woken while its cache is still useful, and only
        # activity after the decision proves which cache that is.
        if (
            self.decision == "defer"
            and not self.cooling_used
            and sample.cache is not None
            and sample.cache.state == "cooling"
            and sample.cache.last_event_at.timestamp() >= self.rearm_after
        ):
            return "cooling"
        return None

    def rearm_on_drop(self, sample: Sample) -> None:
        """A fresh sample below high lets the next high crossing request a checkpoint."""
        if (
            sample.usage["level"] in ("ok", "warn")
            and sample.at is not None
            and sample.at > self.rearm_after
        ):
            self.armed = True
