"""One agent's checkpoint negotiation: the open request, its answer, and when to ask again."""

from __future__ import annotations

import math
import secrets
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Literal

from jailbee.context_levels import grown_by_step
from jailbee.orchestration.checkpoint_held import Held

# `checkpoint_store` checks a stored `Cycle` against its annotations.
from jailbee.orchestration.checkpoint_state import PendingAction, Reason

if TYPE_CHECKING:
    from jailbee.orchestration.child_context import Sample

type Decision = Literal["decline", "defer"]
type Reminder = Literal["growth", "cooling", "pressure"]


LATE = "checkpoint deadline expired"


class Retired(Enum):
    """Why an earlier request can no longer be answered."""

    LATE = "late"
    REPLACED = "replaced"

    @property
    def text(self) -> str:
        return LATE if self is Retired.LATE else "it was replaced by a newer request"


REMEMBERED = 200
"""How many ids of earlier requests, and of the current one, still get the true reason."""
RESTARTED = "the broker restarted since; send your answer again with the current id"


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
    # The ids it had before each broker restart; the agent was asked under the first one.
    aliases: tuple[str, ...] = ()
    # Earlier requests of this session and why each can no longer be answered.
    retired: dict[str, Retired] = field(default_factory=dict)
    armed: bool = False
    pending: PendingAction | None = None
    # Set instead of `pending` once its permission is void, until the agent is told.
    held: Held | None = None
    rearm_after: float = 0.0
    session_id: str | None = None
    # When the agent was restarted, which ends this negotiation; see `ChildContexts.restarted`.
    replaced_at: float | None = None
    # Wall time of the request, or of the end of an action. A compaction after it makes the
    # request pointless and lets a nearly full window escalate again.
    watched_from: float = 0.0
    overdue: bool = False
    # How each attempt of this series ended that is over without an action or an answer.
    failures: tuple[str, ...] = ()
    # The series goes on once a reading allows it: how its last attempt ended, for the agent.
    ask_later: str | None = None
    closed_reason: str = "no checkpoint window is open"
    # Set by a reply that was refused for good: what ended the series, until it is reported.
    unreported: Reason | None = None
    # The fallback action this series has announced.
    fallback: str | None = None
    # What the next request waits after: the agent's decision, an action that is over or
    # may have run, a series without attempts left, or a request that something else voided.
    # `baseline` is the measured context at that point, which growth is counted from.
    waiting: Decision | Literal["action", "exhausted", "voided"] | None = None
    tokens: int | None = None
    # A reading without a window cannot show a drop below a percentage.
    window_known: bool = False
    baseline: int | None = None
    # One cooling reminder per growth step, however often the agent defers.
    cooling_used: bool = False
    # A nearly full window escalates once, until the context is reduced.
    pressure_seen: bool = False

    def unsettled(self) -> bool:
        """Whether the series of requests goes on: its next request belongs to the same budget."""
        return self.deadline is not None or self.ask_later is not None

    def known_as(self) -> str:
        """The request id that the agent was told."""
        return self.aliases[0] if self.aliases else self.request

    def reissue(self) -> None:
        """Give the open request a new id: everything else about it stays as it was."""
        told, *others = (*self.aliases, self.request)
        self.aliases = (told, *others[1 - REMEMBERED :])
        self.request = new_request_id()

    def is_open(self, now: float) -> bool:
        """Whether a reply to the current request is still in time."""
        return self.deadline is not None and now < self.deadline

    def awaits_repeat(self, request: str | None, now: float) -> bool:
        """Whether this reply is refused only because the open request has a new id."""
        return request in self.aliases and self.is_open(now)

    def retire(self, now: float) -> dict[str, Retired]:
        """The retired requests once a newer one replaces the current request."""
        late = self.overdue or (self.deadline is not None and now >= self.deadline)
        why = Retired.LATE if late else Retired.REPLACED
        retired = {**self.retired, **dict.fromkeys((*self.aliases, self.request), why)}
        # What the agent was told goes last, so that it is forgotten last.
        retired[self.known_as()] = retired.pop(self.known_as())
        return dict(list(retired.items())[-REMEMBERED:])

    def unusable(self, request: str | None, now: float) -> str | None:
        """Why this reply does not answer the current request, if it does not.

        A former id of a request that is closed or too late is taken for the current one:
        it gets the same refusal.
        """
        if request == self.request or (request in self.aliases and not self.is_open(now)):
            return None
        if request is None:
            reason = "the reply names no request; add `--request ID` from the broker's message"
        else:
            if request in self.aliases:
                why = RESTARTED
            elif (retired := self.retired.get(request)) is not None:
                why = retired.text
            else:
                why = "it is not a request of this session"
            reason = f"request {request} cannot be used: {why}"
        if self.is_open(now):
            reason += f"; the current request is {self.request}"
        return reason

    def is_late(self, request: str | None) -> bool:
        """Whether this reply names an earlier request that got no answer in time."""
        return request is not None and self.retired.get(request) is Retired.LATE

    def expire(self) -> None:
        """The reply did not come in time."""
        self.deadline = None
        self.overdue = True

    def end_attempt(self, failures: tuple[str, ...], *, ask_later: str | None, at: float) -> None:
        """Nothing was started and no new request is out; `ask_later` keeps the series open."""
        self.close()
        self.failures = failures
        self.ask_later = ask_later
        if ask_later is not None:
            # Only a reading from after the attempt shows what there is to ask about.
            self.rearm_after = at

    def decide(self, decision: Decision, at: float) -> None:
        """Answer without a checkpoint: a decline closes the request, a defer only its timer."""
        self.waiting = decision
        self.armed = False
        self.baseline = self.tokens
        # A sample from before the decision neither rearms nor calls for a reminder.
        self.rearm_after = at
        if decision == "defer":
            self.deadline = math.inf
        else:
            self.deadline = None
            self.closed_reason = "it was declined"

    def owes_note(self) -> bool:
        """Whether the agent waits for an action that has not begun and may never."""
        return self.held is not None or (self.pending is not None and not self.pending.underway())

    def restart_interrupted(self) -> bool:
        """Whether a broker crash left open what became of a `fresh` restart."""
        pending = self.pending
        return self.action == "fresh" and pending is not None and pending.interrupted is not None

    def active(self) -> bool:
        """Whether a request, an action or a note to the agent is outstanding."""
        return self.deadline is not None or self.pending is not None or self.held is not None

    def hold(self, held: Held) -> None:
        """Void the permission now; only the note about it waits."""
        self.pending = None
        self.held = held
        self.closed_reason = f"it was cancelled: {held.reason}"

    def close(self) -> None:
        """End the negotiation without an answer: nothing is awaited or carried out."""
        self.deadline = None
        self.pending = None
        self.held = None
        self.waiting = None
        self.ask_later = None

    def finish(self, at: float) -> None:
        """The child is done: end without a word. If it is resumed, growth counts from here."""
        exhausted = self.waiting == "exhausted"
        if self.waiting not in ("voided", "exhausted"):
            self.rearm_after = at
        self.close()
        # Being done gives back no attempts.
        self.waiting = "exhausted" if exhausted else "voided"
        self.baseline = self.tokens

    def measure(self, sample: Sample) -> None:
        if sample.usage["tokens"] is not None:
            self.tokens = sample.usage["tokens"]
        if sample.usage["window"] is not None:
            self.window_known = True

    def finish_action(self, at: float) -> None:
        """Wait for growth from the context that a completed action left behind."""
        self.waiting = "action"
        self.watched_from = at
        self.baseline = None
        # Samples from before the end of the action say nothing about its result.
        self.rearm_after = at

    def exhaust(self, tokens: int | None, at: float) -> None:
        """No attempt is left: only growth starts a new series, not a nearly full window alone."""
        self.void(tokens, at)
        self.waiting = "exhausted"

    def void(self, tokens: int | None, at: float) -> None:
        """The series is over: wait for growth from the context at this point, if it is known."""
        self.waiting = "voided"
        self.baseline = tokens
        self.rearm_after = at

    def reconfigure(self, configured: str, reason: str, at: float) -> None:
        """Another action is configured: void the request, but not the wait for growth."""
        waiting = self.waiting
        if self.active():
            self.closed_reason = reason
        self.close()
        self.overdue = False
        self.configured = configured
        if waiting is None:
            if not self.armed:
                self.void(self.tokens, at)
        else:
            # Only the request was deferred, and it is gone: nothing is left to remind of.
            self.waiting = "voided" if waiting == "defer" else waiting

    def action_uncertain(self, at: float) -> None:
        """The action may have run: wait for growth from the last reading before its end.

        A later reading that shows less context lowers that, as after a completed action.
        """
        self.finish_action(at)
        self.baseline = self.tokens

    def resumes_with(self, sample: Sample) -> str | None:
        """How the last attempt ended, once this reading allows the next request of the series."""
        fresh = sample.at is not None and sample.at > self.rearm_after
        return self.ask_later if fresh and sample.session_id == self.session_id else None

    def compacted(self, at: float) -> None:
        """Someone else compacted the session: drop the negotiation and wait for growth."""
        self.close()
        self.armed = False
        self.overdue = False
        self.closed_reason = "the context was compacted after the request"
        self.finish_action(at)

    def reminder(self, sample: Sample) -> Reminder | None:
        """Say why an agent that was already asked is asked again, if it is."""
        tokens, urgency = sample.usage["tokens"], sample.usage["urgency"]
        if tokens is None or sample.at is None or sample.at <= self.rearm_after:
            return None
        if self.waiting == "action" and self.baseline is None:
            # The first reading of the new context: growth and pressure count from here.
            self.baseline = tokens
            self.pressure_seen = urgency == "pressure"
            return None
        grown = False
        if self.waiting is not None:
            if self.baseline is None or tokens < self.baseline:
                self.baseline = tokens
                if self.waiting == "action":
                    # The first reading can still show the last reply before the action.
                    self.pressure_seen = urgency == "pressure"
            grown = grown_by_step(self.baseline, tokens, sample.usage["window"])
            if grown:
                self.cooling_used = False
        # After a drop, the next crossing is an ordinary one, however high it goes.
        escalates = not self.pressure_seen and not self.armed and self.waiting != "exhausted"
        if urgency == "pressure" and escalates:
            return "pressure"
        if grown:
            return "growth"
        # Only a deferred agent wants to be woken while its cache is still useful, and only
        # activity after the decision proves which cache that is.
        if (
            self.waiting == "defer"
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
            and (sample.usage["window"] is not None or not self.window_known)
        ):
            self.armed = True
            self.ask_later = None
            self.pressure_seen = False
