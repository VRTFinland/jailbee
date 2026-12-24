"""One series of checkpoint requests: how a request is made, and what a failed attempt costs.

A series begins when the context crosses a threshold or has grown since the last answer.
A reply that never came, a permission that became stale and an action that could not
start each cost one attempt; the next request goes out as soon as the attempt is over,
in one message with the reason. After the last one there is a single report, and the next
series waits for growth. An action that began, or may have begun, is never
repeated and costs nothing. A request whose action is `none` is no attempt: it is not
repeated, and its end is not reported.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from jailbee.orchestration import agent_watch, checkpoint_report
from jailbee.orchestration.checkpoint_cycle import Cycle
from jailbee.orchestration.checkpoint_messages import (
    deliver_note,
    release,
    request_body,
    send_final_note,
    unanswered,
)
from jailbee.orchestration.checkpoint_policy import (
    action_now,
    compact_command,
    live_restart_context,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

    from jailbee.config import Config
    from jailbee.config.models_orchestration import CheckpointConfig
    from jailbee.orchestration.actions import ActionContext, Node
    from jailbee.orchestration.checkpoint_cycle import Reminder
    from jailbee.orchestration.child_context import ChildRun, Sample


@dataclass
class Owner:
    cycles: dict[ChildRun, Cycle] = field(default_factory=dict)
    # The orchestrator's own checkpoints: its agent and the user hear of them in other ways.
    own: bool = False
    # Keep one pending event of each kind per run across follower reconnects. A quiet one
    # is kept apart, so that it never replaces one that must be announced.
    events: dict[tuple[ChildRun, str, bool], dict[str, object]] = field(default_factory=dict)

    def prune(self, runs: Collection[ChildRun]) -> None:
        for run in self.cycles.keys() - runs:
            del self.cycles[run]
        active_instances = {run[0] for run in runs}
        for key in list(self.events):
            if key[0][0] not in active_instances:
                del self.events[key]

    def notify(
        self, run: ChildRun, kind: str, child: str, *, quiet: bool = False, **fields: object
    ) -> None:
        """Publish an event; the follower does not announce a `quiet` one, so nobody wakes up."""
        quiet = quiet or self.own
        # A newer event replaces an unread one of its kind and moves to the end, so it is read
        # after any event notified in between (e.g. a new request after the failure before it).
        self.events.pop((run, kind, quiet), None)
        event: dict[str, object] = {"kind": kind, "child": child, **fields}
        self.events[run, kind, quiet] = {**event, "quiet": True} if quiet else event

    def withdraw(self, run: ChildRun, kind: str) -> None:
        """Drop an unread quiet event that no longer holds."""
        self.events.pop((run, kind, True), None)


@dataclass(frozen=True)
class Party:
    """The agent that is asked, and what it takes to ask it."""

    ctx: ActionContext
    node: Node
    owner: Owner
    run: ChildRun
    clock: Callable[[], float]
    wall: Callable[[], float]
    self_target: bool = False
    # Between rounds: loads the configuration again, since `ctx` is as old as the last round.
    reload: Callable[[ActionContext], Config | None] | None = None

    @property
    def policy(self) -> CheckpointConfig:
        return self.ctx.cfg.orchestration_view().repo.checkpoint

    def notify(self, kind: str, *, quiet: bool = False, **fields: object) -> None:
        self.owner.notify(self.run, kind, self.node.short, quiet=quiet, **fields)

    def release(self, reason: str, *, uncertain: bool = False, note: str = "") -> None:
        release(
            self.ctx,
            self.node,
            reason,
            self_target=self.self_target,
            uncertain=uncertain,
            note=note,
        )


def open_request(
    party: Party,
    cycle: Cycle | None,
    sample: Sample,
    action: str,
    *,
    reminder: Reminder | None = None,
    after: str | None = None,
    failures: tuple[str, ...] | None = None,
    report: Callable[[], None] | None = None,
) -> None:
    """Send a request under a new id, in place of `cycle`.

    `after` says how the previous attempt of the series ended, and `failures` how each one
    did by now; `report` publishes that end once the message is on its way.
    """
    ctx, node, reading = party.ctx, party.node, sample.usage
    effective, limit = _effective_action(party, action, sample.session_id)
    # A second crossing repeats the request under a new id, but does not extend its deadline.
    # One that says something new gets the full time.
    repeated = cycle is not None and cycle.waiting is None and reminder is None and after is None
    deadline = cycle.deadline if cycle is not None and repeated else None
    now = party.clock()
    if deadline is None:
        deadline = now + party.policy.response_timeout_seconds
    renewed = Cycle(
        deadline, effective, action, session_id=sample.session_id, watched_from=party.wall()
    )
    renewed.measure(sample)
    if cycle is not None:
        renewed.retired = cycle.retire(now)
        renewed.cooling_used = cycle.cooling_used or reminder == "cooling"
        renewed.pressure_seen = cycle.pressure_seen
        renewed.window_known |= cycle.window_known
        if failures is not None:
            renewed.failures = failures
        elif cycle.unsettled():
            # Replacing an open or deferred request neither uses an attempt nor returns one.
            renewed.failures = cycle.failures
        if failures is not None or cycle.unsettled():
            renewed.fallback = cycle.fallback
    if reading["urgency"] == "pressure":
        renewed.pressure_seen = True
    body = request_body(
        reading,
        effective,
        request=renewed.request,
        until=party.wall() + deadline - now,
        reminder=reminder,
        self_target=party.self_target,
    )
    if after is not None:
        body = f"{after}\n\n{body}"
    # Deliver first: a failed delivery leaves the cycle as it was, so the next round retries.
    deliver_note(ctx, node, node.config["volatile.uuid"], body)
    party.owner.cycles[party.run] = renewed
    if report is not None:
        report()
    # Said once in a series, however often it asks.
    if limit is not None and renewed.fallback != effective:
        renewed.fallback = effective
        party.notify("checkpoint-fallback", action=effective, detail=f"{limit}; using {effective}")
    party.notify(
        "checkpoint-requested",
        quiet=True,
        action=effective,
        request=renewed.request,
        context=reading,
    )


def _effective_action(party: Party, action: str, session_id: str | None) -> tuple[str, str | None]:
    """The action after grant and capability limits, and the capability that is missing."""
    if action not in ("fresh", "compact"):
        return action, None
    ctx, self_target = party.ctx, party.self_target
    if live_restart_context(ctx, self_target=self_target) is None:
        return "none", None
    status = (
        agent_watch.probe_live_session(ctx.cfg, ctx.incus, party.node.full, session_id)
        if self_target
        else agent_watch.probe(
            ctx.incus, party.node.full, uid=ctx.cfg.container_user.uid, background=True
        )
    )
    if status is not None and status.agent not in ("", "agent"):
        if action == "compact" and compact_command(ctx.cfg, status.agent) is None:
            return (
                "none" if self_target else "fresh",
                f"{status.agent} does not support compaction",
            )
        if action == "fresh" and self_target and status.agent != "claude":
            return "none", f"{status.agent} cannot restart"
    return action, None


def missed_reply(party: Party, cycle: Cycle, sample: Sample) -> None:
    """The reply deadline has passed. A late reply may have been refused for it already."""

    def report() -> None:
        if not cycle.overdue:
            party.notify("checkpoint-overdue", quiet=True, action=cycle.action)
        cycle.expire()

    if cycle.action == "none":
        # Nothing depends on the reply: one request and one event are all there is.
        report()
        return
    ending = unanswered(cycle.known_as())
    attempt_over(party, cycle, sample, ending, "no reply in time", report, waits=False)


def attempt_over(
    party: Party,
    cycle: Cycle,
    sample: Sample,
    ending: str,
    reason: str,
    report: Callable[[], None],
    *,
    waits: bool = True,
    same_session: bool = True,
    counts: bool = True,
) -> None:
    """Nothing was started: ask again while attempts are left and the context is still high.

    `ending` tells the agent how the attempt ended, `reason` the final report, and `report`
    publishes the attempt itself. With `waits` the
    agent has ended its turn for the action, so it must hear something in any case. Without
    `counts` the attempt is not charged to the series. Whatever
    is delivered goes first: if that fails, the cycle stays as it was for the next try.
    """
    failures = (*cycle.failures, reason) if counts else cycle.failures
    exhausted = counts and len(failures) >= party.policy.max_attempts
    # A drop ends the series: the next crossing is an ordinary one.
    cycle.rearm_on_drop(sample)
    over = cycle.armed
    same_session = same_session and sample.session_id == cycle.session_id
    known = sample.usage["level"] == "high" and same_session

    def publish() -> None:
        report()
        if counts:
            checkpoint_report.attempt_failed(party, cycle.known_as(), failures)
        else:
            checkpoint_report.attempt_cancelled(party, cycle.known_as(), reason)

    if known and not exhausted and not over and party.reload is not None:
        action = action_now(
            party.ctx, party.node, party.reload(party.ctx), self_target=party.self_target
        )
        # The next round reports a change; the old action must not be offered until then.
        over = action is not None and action != cycle.configured
        known = action is not None
    if known and not exhausted and not over:
        open_request(
            party, cycle, sample, cycle.configured, after=ending, failures=failures, report=publish
        )
        return
    # Without a usable reading of this very session there is nothing to ask about yet.
    later = None if exhausted or over else ending
    gives_up = exhausted and not over
    if gives_up or waits:
        send_final_note(
            party.ctx,
            party.node,
            ending,
            self_target=party.self_target,
            may_follow=later is not None,
        )
    publish()
    cycle.end_attempt(failures, ask_later=later, at=party.wall())
    if gives_up:
        checkpoint_report.exhausted(party, cycle.action, failures)
        cycle.exhaust(sample.usage["tokens"] if same_session else None, party.wall())
