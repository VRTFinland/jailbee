"""Child checkpoint cycles, driven by the broker's children refresh."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from jailbee import agent_input
from jailbee.orchestration import agent_watch, checkpoint_held, labels
from jailbee.orchestration.checkpoint_actions import (
    FINISHED,
    IDLE_TIMEOUT,
    START_LIMIT,
    Offer,
    PendingAction,
    apply_fresh,
    apply_fresh_self,
    child_action,
    compact_command,
    compact_step,
    live_restart_context,
    not_offered,
    offered_turn,
    read_restart_context,
    self_action,
)
from jailbee.orchestration.checkpoint_cycle import Cycle, new_request_id
from jailbee.orchestration.checkpoint_messages import (
    deliver_note,
    notify_self_failure,
    release,
    request_body,
    send_not_applied,
)
from jailbee.orchestration.store import BrokerStore, store_path

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping

    from jailbee.orchestration.actions import ActionContext, Node
    from jailbee.orchestration.checkpoint_cycle import Decision
    from jailbee.orchestration.child_context import ChildContexts, ChildRun, Sample


log = logging.getLogger(__name__)

ACTION_CHANGED = "the checkpoint action changed"
NO_ORCHESTRATOR = "this orchestration has ended"
EXEC_TIMEOUT = 15
"""Seconds one look into a container may take on the thread that serves every request."""


@dataclass
class _Owner:
    cycles: dict[ChildRun, Cycle] = field(default_factory=dict)
    # Keep one pending event of each kind per run across follower reconnects.
    events: dict[tuple[ChildRun, str], dict[str, object]] = field(default_factory=dict)

    def prune(self, runs: Collection[ChildRun]) -> None:
        for run in self.cycles.keys() - runs:
            del self.cycles[run]
        active_instances = {run[0] for run in runs}
        for key in list(self.events):
            if key[0][0] not in active_instances:
                del self.events[key]

    def notify(self, run: ChildRun, kind: str, child: str, **fields: object) -> None:
        # A newer event replaces an unread one of its kind and moves to the end, so it
        # is read after any event notified in between (e.g. a reopen after its failure).
        self.events.pop((run, kind), None)
        self.events[run, kind] = {"kind": kind, "child": child, **fields}


class ChildCheckpoints:
    """One request per run and high crossing, without depending on a follower."""

    def __init__(self) -> None:
        self._owners: dict[str, _Owner] = {}
        self._self: dict[str, _Owner] = {}
        # The cycle that `advance` served last: the next call goes on after it.
        self._advanced: tuple[bool, str, ChildRun] | None = None

    def prune(self, owners: Collection[str], children: Collection[str]) -> None:
        for cache in (self._owners, self._self):
            for key in cache.keys() - owners:
                del cache[key]
        for owner in self._owners.values():
            runs = {*owner.cycles, *(run for run, _ in owner.events)}
            owner.prune({run for run in runs if run[0] in children})

    def owners(self) -> set[str]:
        """Everyone with a negotiation of its own or of a child."""
        caches = (self._owners, self._self)
        return {key for cache in caches for key, owner in cache.items() if owner.cycles}

    def disown(self, ctx: ActionContext) -> None:
        """The sender is no orchestrator any more: tell each waiting agent once, then forget."""
        for cache in (self._owners, self._self):
            if (owner := cache.get(ctx.sender.key)) is None:
                continue
            for run, cycle in list(owner.cycles.items()):
                node = next((n for n in ctx.nodes.values() if n.key == run[0]), None)
                if cycle.owes_note() and node is not None and node.running:
                    # Like the orchestrator itself, a child has nobody to restart it now.
                    send_not_applied(ctx, node, NO_ORCHESTRATOR, until=None, self_target=True)
                del owner.cycles[run]
            del cache[ctx.sender.key]

    def observe(
        self,
        ctx: ActionContext,
        nodes: Mapping[str, Node],
        identities: Mapping[str, ChildRun],
        samples: Mapping[str, Sample],
        finished: Collection[str],
        *,
        clock: Callable[[], float],
        wall: Callable[[], float],
        shared_uuids: Collection[str],
    ) -> list[str]:
        restarted: list[str] = []
        owner = self._owners.setdefault(ctx.sender.key, _Owner())
        owner.prune(set(identities.values()))
        mono = clock()
        for name, run in identities.items():
            child = nodes[name]
            action = child_action(ctx, child.config)
            if action == "off":
                if (cycle := owner.cycles.pop(run, None)) is not None and cycle.active():
                    if cycle.owes_note():
                        release(ctx, child, ACTION_CHANGED)
                    owner.notify(
                        run,
                        "checkpoint-applied",
                        child.short,
                        action="off",
                        outcome="cancelled",
                        detail="action changed",
                    )
                continue
            uuid = child.config.get("volatile.uuid")
            if not child.running or not uuid or uuid in shared_uuids:
                owner.cycles.pop(run, None)
                continue
            if name in finished:
                if (cycle := owner.cycles.get(run)) is not None:
                    cycle.close()
                continue
            if _observe_run(
                ctx,
                child,
                owner,
                run,
                samples[name],
                action,
                mono=mono,
                clock=clock,
                wall=wall,
            ):
                restarted.append(child.key)
        return restarted

    def observe_self(
        self,
        ctx: ActionContext,
        run: ChildRun,
        sample: Sample,
        *,
        clock: Callable[[], float],
        wall: Callable[[], float],
        shared_uuids: Collection[str],
    ) -> bool:
        action = self_action(ctx)
        node = ctx.sender
        if action == "off":
            owner = self._self.get(node.key)
            if (
                owner is not None
                and (cycle := owner.cycles.pop(run, None)) is not None
                and (cycle.active())
            ):
                if cycle.owes_note():
                    release(ctx, node, ACTION_CHANGED, self_target=True)
                owner.notify(
                    run,
                    "checkpoint-applied",
                    node.short,
                    action="off",
                    outcome="cancelled",
                    detail="action changed",
                )
            return False
        if (
            ctx.role() != "orchestrator"
            or not node.running
            or not node.config.get("volatile.uuid")
            or node.key in shared_uuids
        ):
            if (owner := self._self.get(node.key)) is not None:
                owner.cycles.clear()
            return False
        owner = self._self.setdefault(node.key, _Owner())
        owner.prune({run})
        return _observe_run(
            ctx,
            node,
            owner,
            run,
            sample,
            action,
            mono=clock(),
            clock=clock,
            wall=wall,
            self_target=True,
        )

    def received(
        self,
        ctx: ActionContext,
        child: Node,
        run: ChildRun,
        text: str,
        *,
        request: str | None,
        message: str,
        mono: float,
        wall: float,
        self_target: bool = False,
    ) -> str | None:
        action = self_action(ctx) if self_target else child_action(ctx, child.config)
        allowed = True
        owner = (self._self if self_target else self._owners).setdefault(ctx.sender.key, _Owner())

        def unused(reason: str) -> str:
            owner.notify(run, "checkpoint-not-used", child.short, detail=reason)
            return reason

        cycle = owner.cycles.get(run)
        if cycle is None:
            return unused("no checkpoint window is open")
        # Before anything else: a reply to another request must not touch this one.
        if (reason := cycle.unusable(request)) is not None:
            return unused(reason)
        agent = ""
        if cycle.deadline is not None and cycle.action in ("compact", "fresh"):
            if _compacted_since(ctx, cycle, cycle.asked_at, wall):
                cycle.compacted(wall)
                return unused(cycle.closed_reason)
            if not labels.valid_session_id(cycle.session_id):
                self.cancel(ctx.sender.key, run, self_target=self_target, child=child.short)
                return unused("session is ambiguous")
            from jailbee.agent_input import ContainerNotRunningError, live_sessions
            from jailbee.incus import IncusError

            try:
                sessions = live_sessions(ctx.cfg, ctx.incus, child.full)
                allowed = read_restart_context(ctx, self_target=self_target) is not None
            except (IncusError, ContainerNotRunningError):
                # Nothing was learned about the agent or the grant: keep the request open.
                return unused("the session and grant could not be checked; send it again")
            if len(sessions) != 1 or sessions[0].session_id != cycle.session_id:
                self.cancel(ctx.sender.key, run, self_target=self_target, child=child.short)
                return unused("session is ambiguous")
            agent = sessions[0].agent
        if cycle.deadline is None:
            if cycle.overdue:
                cycle.overdue = False
                owner.notify(
                    run,
                    "checkpoint-late",
                    child.short,
                    action=cycle.action,
                    detail="checkpoint deadline expired",
                )
                return "late: checkpoint deadline expired"
            return unused(cycle.closed_reason)
        if mono >= cycle.deadline:
            cycle.deadline = None
            owner.notify(run, "checkpoint-overdue", child.short, action=cycle.action)
            owner.notify(
                run,
                "checkpoint-late",
                child.short,
                action=cycle.action,
                detail="checkpoint deadline expired",
            )
            return "late: checkpoint deadline expired"
        cycle.deadline = None
        cycle.waiting = None
        cycle.closed_reason = "already used"
        if action != cycle.configured or not allowed:
            owner.notify(
                run,
                "checkpoint-applied",
                child.short,
                action=action,
                outcome="cancelled",
                detail="action changed",
            )
            return unused("action changed")
        if cycle.action in ("compact", "fresh"):
            timeout = ctx.cfg.orchestration_view().repo.checkpoint.timeout_seconds
            cycle.armed = False
            cycle.pending = PendingAction(
                note=text,
                offer=Offer(
                    request=cycle.request,
                    agent=agent,
                    accepted_at=datetime.fromtimestamp(wall, UTC),
                    message=message,
                    inbox_seq=BrokerStore(store_path(ctx.root)).last_seq(run[0]),
                ),
                deadline=mono + START_LIMIT,
                completion_seconds=timeout,
            )
        return None

    def decided(
        self,
        owner_key: str,
        run: ChildRun,
        decision: Decision,
        *,
        request: str | None,
        mono: float,
        wall: float,
        self_target: bool = False,
    ) -> str | None:
        """Take a decline or defer of the named request; else say why it is refused."""
        owner = (self._self if self_target else self._owners).get(owner_key)
        cycle = owner.cycles.get(run) if owner is not None else None
        if cycle is None:
            return "no checkpoint window is open"
        if (reason := cycle.unusable(request)) is not None:
            return reason
        if cycle.overdue or (cycle.deadline is not None and mono >= cycle.deadline):
            return "late: checkpoint deadline expired"
        if cycle.deadline is None:
            return cycle.closed_reason
        if cycle.waiting == decision:
            return "it is already deferred; send a checkpoint for it when you are ready"
        cycle.decide(decision, wall)
        return None

    def acting(self, owner_key: str, run: ChildRun, *, self_target: bool = False) -> bool:
        """Whether an accepted checkpoint still has an action to carry out."""
        owner = (self._self if self_target else self._owners).get(owner_key)
        cycle = owner.cycles.get(run) if owner is not None else None
        return cycle is not None and cycle.pending is not None

    def unavailable(
        self, owner_key: str, run: ChildRun, child: str, reason: str, *, self_target: bool = False
    ) -> None:
        owner = (self._self if self_target else self._owners).setdefault(owner_key, _Owner())
        owner.notify(run, "checkpoint-not-used", child, detail=reason)

    def cancel(
        self,
        owner_key: str,
        run: ChildRun,
        *,
        self_target: bool = False,
        child: str | None = None,
        waiting: tuple[ActionContext, Node] | None = None,
    ) -> None:
        """Drop the negotiation; `waiting` names an agent to tell if it waits for its action."""
        owner = (self._self if self_target else self._owners).get(owner_key)
        if owner is not None and (cycle := owner.cycles.get(run)) is not None:
            if waiting is not None and cycle.owes_note():
                release(*waiting, "the session is ambiguous", self_target=self_target)
            if child is not None and (cycle.active()):
                owner.notify(
                    run,
                    "checkpoint-applied",
                    child,
                    action=cycle.action,
                    outcome="cancelled",
                    detail="session is ambiguous",
                )
            cycle.close()
            cycle.armed = False

    def advance(
        self,
        contexts: Mapping[str, ActionContext],
        child_contexts: ChildContexts,
        *,
        clock: Callable[[], float],
        wall: Callable[[], float],
        shared_uuids: Collection[str],
    ) -> None:
        """Carry one accepted checkpoint on between rounds, each in its turn.

        The transcript is read first; the container is asked only when it says that the
        turn has ended or the compaction is complete.
        """
        turns = [
            (self_target, owner_key, run)
            for cache, self_target in ((self._owners, False), (self._self, True))
            for owner_key, owner in cache.items()
            for run, cycle in owner.cycles.items()
            if cycle.pending is not None or cycle.held is not None
        ]
        if self._advanced in turns:
            last = turns.index(self._advanced) + 1
            turns = turns[last:] + turns[:last]
        for turn in turns:
            self_target, owner_key, run = turn
            owner = (self._self if self_target else self._owners)[owner_key]
            cycle = owner.cycles[run]
            if (base := contexts.get(owner_key)) is None:
                continue
            submitted = cycle.pending.submitted if cycle.pending is not None else None
            nodes = [base.sender] if self_target else base.children()
            node = next((n for n in nodes if n.key == run[0]), None)
            # Every other change is for the next round, which knows how to report it.
            if (
                node is None
                or not node.running
                or node.key in shared_uuids
                or child_contexts.identity(node) != run
                or (
                    submitted is not None
                    and not _compacted_since(base, cycle, submitted.at.timestamp(), wall())
                )
            ):
                continue
            self._advanced = turn
            now = datetime.fromtimestamp(wall(), UTC)
            try:
                if _advance_action(
                    replace(base, now=now),
                    node,
                    owner,
                    run,
                    cycle,
                    clock,
                    wall,
                    child_contexts.sample(node, now=now.timestamp(), done=False),
                    self_target=self_target,
                ):
                    child_contexts.restarted(node.key, wall())
            except Exception:
                log.exception("Checkpoint of %s could not be advanced", node.full)
            return

    def take_events(self, owner_key: str) -> list[dict[str, object]]:
        events: list[dict[str, object]] = []
        for cache in (self._owners, self._self):
            if (owner := cache.get(owner_key)) is not None:
                events.extend(owner.events.values())
                owner.events.clear()
        return events


def _compacted_since(ctx: ActionContext, cycle: Cycle, since: float, wall: float) -> bool:
    """Whether anyone compacted the cycle's session after `since`; host-side evidence only."""
    from jailbee.accounts.adapters.base import wired_adapters

    if cycle.session_id is None:
        return False
    at = datetime.fromtimestamp(since, UTC)
    try:
        return any(
            adapter.compacted_since(ctx.cfg, cycle.session_id, at, now=wall) is not None
            for adapter in wired_adapters(ctx.cfg)
        )
    except Exception:
        return False


def _observe_run(
    ctx: ActionContext,
    node: Node,
    owner: _Owner,
    run: ChildRun,
    sample: Sample,
    action: str,
    *,
    mono: float,
    clock: Callable[[], float],
    wall: Callable[[], float],
    self_target: bool = False,
) -> bool:
    reading, session_id = sample.usage, sample.session_id
    cycle = owner.cycles.get(run)
    reminder = None
    if cycle is not None:
        if session_id is not None and session_id != cycle.session_id:
            if cycle.active():
                owner.notify(
                    run,
                    "checkpoint-applied",
                    node.short,
                    action=cycle.action,
                    outcome="cancelled",
                    detail="session changed",
                )
            owner.cycles.pop(run)
            return False
        if action != cycle.configured:
            if cycle.owes_note():
                release(ctx, node, ACTION_CHANGED, self_target=self_target)
            if cycle.active():
                owner.notify(
                    run,
                    "checkpoint-applied",
                    node.short,
                    action=action,
                    outcome="cancelled",
                    detail="action changed",
                )
            cycle.close()
            cycle.overdue = False
        cycle.measure(sample)
        if cycle.pending is not None or cycle.held is not None:
            # Ignore crossings during an in-flight action, including stale samples.
            return _advance_action(
                ctx,
                node,
                owner,
                run,
                cycle,
                clock,
                wall,
                sample,
                self_target=self_target,
            )
        if cycle.deadline is not None and _compacted_since(ctx, cycle, cycle.asked_at, wall()):
            # Silently: the agent has less context now and nothing to wait for.
            cycle.compacted(wall())
            owner.events.pop((run, "checkpoint-requested"), None)
            return False
        if cycle.deadline is not None and mono >= cycle.deadline:
            cycle.deadline = None
            cycle.overdue = True
            owner.notify(run, "checkpoint-overdue", node.short, action=cycle.action)
        cycle.rearm_on_drop(sample)
        reminder = cycle.reminder(sample)
        if cycle.reopened and cycle.deadline is not None and cycle.waiting is None and cycle.armed:
            cycle.deadline = None
            cycle.closed_reason = "context dropped"
            owner.events.pop((run, "checkpoint-requested"), None)
    if reading["level"] != "high" or (cycle is not None and not cycle.armed and reminder is None):
        return False
    uuid = node.config["volatile.uuid"]
    effective, limit = action, None
    if action in ("fresh", "compact"):
        if live_restart_context(ctx, self_target=self_target) is None:
            effective = "none"
        else:
            status = (
                agent_watch.probe_live_session(ctx.cfg, ctx.incus, node.full, session_id)
                if self_target
                else agent_watch.probe(
                    ctx.incus, node.full, uid=ctx.cfg.container_user.uid, background=True
                )
            )
            if status is not None and status.agent not in ("", "agent"):
                if action == "compact" and compact_command(ctx.cfg, status.agent) is None:
                    effective = "none" if self_target else "fresh"
                    limit = f"{status.agent} does not support compaction"
                elif action == "fresh" and self_target and status.agent != "claude":
                    effective, limit = "none", f"{status.agent} cannot restart"
    # A second crossing repeats the request under a new id, but does not extend its deadline.
    # One that says something new gets the full time.
    repeated = cycle is not None and cycle.waiting is None and reminder is None
    deadline = cycle.deadline if cycle is not None and repeated else None
    if deadline is None:
        deadline = mono + ctx.cfg.orchestration_view().repo.checkpoint.timeout_seconds
    renewed = Cycle(deadline, effective, action, session_id=session_id, asked_at=wall())
    renewed.measure(sample)
    if cycle is not None:
        renewed.retired = cycle.retire()
        renewed.cooling_used = cycle.cooling_used or reminder == "cooling"
        renewed.pressure_seen = cycle.pressure_seen
        renewed.window_known |= cycle.window_known
    if reading["urgency"] == "pressure":
        renewed.pressure_seen = True
    body = request_body(
        reading,
        effective,
        request=renewed.request,
        until=wall() + deadline - mono,
        reminder=reminder,
        self_target=self_target,
    )
    # Deliver first: a failed delivery leaves the cycle as it was, so the next round retries.
    deliver_note(ctx, node, uuid, body)
    owner.cycles[run] = renewed
    if limit is not None:
        owner.notify(
            run,
            "checkpoint-fallback",
            node.short,
            action=effective,
            detail=f"{limit}; using {effective}",
        )
    owner.notify(
        run,
        "checkpoint-requested",
        node.short,
        action=effective,
        request=renewed.request,
        context=reading,
    )
    return False


def _attempt_over(
    ctx: ActionContext,
    child: Node,
    owner: _Owner,
    run: ChildRun,
    cycle: Cycle,
    clock: Callable[[], float],
    wall: Callable[[], float],
    sample: Sample,
    *,
    detail: str,
    reason: str,
    self_target: bool,
) -> None:
    """Nothing was started: tell the agent why, and ask again once while context is high."""

    def failed() -> None:
        cycle.pending = cycle.held = None
        owner.notify(run, "checkpoint-failed", child.short, action=cycle.action, detail=detail)
        if self_target:
            notify_self_failure(child, cycle.action, detail)

    # Tell the agent first in both cases: a failed delivery leaves the cycle as it
    # was, so the next round retries.
    if cycle.reopened or sample.usage["level"] != "high":
        # Bound: one reopened window per request, then the cycle stays disarmed.
        # A drop since the request needs no new checkpoint: it re-arms as usual.
        send_not_applied(ctx, child, reason, until=None, self_target=self_target)
        failed()
        cycle.rearm_on_drop(sample)
        return
    # No new high-context request: the agent already checkpointed and is told when
    # to send another. Leave the cycle disarmed so it cannot loop on busy work.
    timeout = ctx.cfg.orchestration_view().repo.checkpoint.timeout_seconds
    request = new_request_id()
    send_not_applied(
        ctx,
        child,
        reason,
        request=request,
        until=wall() + timeout,
        self_target=self_target,
    )
    failed()
    cycle.reopened = True
    cycle.armed = False
    cycle.overdue = False
    cycle.deadline = clock() + timeout
    cycle.asked_at = wall()
    cycle.retired, cycle.request = cycle.retire(), request
    owner.notify(
        run,
        "checkpoint-requested",
        child.short,
        action=cycle.action,
        request=cycle.request,
        context=sample.usage,
    )


def _advance_action(
    ctx: ActionContext,
    child: Node,
    owner: _Owner,
    run: ChildRun,
    cycle: Cycle,
    clock: Callable[[], float],
    wall: Callable[[], float],
    sample: Sample,
    *,
    self_target: bool = False,
) -> bool:
    """Take the accepted checkpoint one step further; True once the agent was restarted."""
    ctx = replace(ctx, incus=ctx.incus.with_exec_timeout(EXEC_TIMEOUT))

    def over(detail: str, reason: str) -> bool:
        _attempt_over(
            ctx,
            child,
            owner,
            run,
            cycle,
            clock,
            wall,
            sample,
            detail=detail,
            reason=reason,
            self_target=self_target,
        )
        return False

    if (held := cycle.held) is not None:
        if _compacted_since(ctx, cycle, held.offer.accepted_at.timestamp(), wall()):
            cycle.compacted(wall())
        elif checkpoint_held.is_due(ctx, child, held, cycle.session_id, mono=clock(), wall=wall()):
            return over(held.detail, held.reason)
        return False
    pending = cycle.pending
    assert pending is not None

    def expired() -> bool:
        detail = f"{IDLE_TIMEOUT}: {pending.waiting}" if pending.waiting else IDLE_TIMEOUT
        why = pending.waiting_reason
        reason = f"{IDLE_TIMEOUT} ({why})" if why else IDLE_TIMEOUT
        if checkpoint_held.may_be_compacting(ctx, child, pending.offer, cycle.session_id, wall()):
            cycle.hold(checkpoint_held.while_busy(pending.offer, detail, reason, mono=clock()))
            return False
        return over(detail, reason)

    if pending.submitted is None:
        turn = offered_turn(ctx, child, pending.offer, cycle.session_id, wall())
        if turn.state == "compacted":
            cycle.compacted(wall())
            return False
        if turn.state == "superseded":
            reason = f"newer work took over: {turn.detail}"
            cycle.hold(checkpoint_held.after_newer_work(pending.offer, reason, mono=clock()))
            return False
        if turn.state != "ended":
            pending.wait_for(turn.detail or "the turn that sent the checkpoint has not ended")
        if clock() >= pending.deadline:
            return expired()
        if turn.state != "ended":
            return False
    if cycle.action == "fresh":
        return _advance_fresh(
            ctx, child, owner, run, cycle, pending, clock, wall, self_target=self_target
        )
    try:
        outcome = compact_step(
            ctx, child, pending, clock, wall, self_target=self_target, session_id=cycle.session_id
        )
    except Exception:
        log.exception("Checkpoint input for %s failed", child.full)
        outcome = agent_input.Outcome("failed", "checkpoint input could not be submitted")
    if outcome.code == "waiting":
        return False
    if pending.submitted is None and outcome == agent_input.Outcome("failed", IDLE_TIMEOUT):
        return expired()
    cycle.pending = None
    name = child.short
    if outcome.code in ("delivered", "ineffective"):
        owner.notify(run, "checkpoint-applied", name, action="compact", outcome="done")
        cycle.finish_action(wall())
        if outcome.code == "ineffective":
            owner.notify(run, "checkpoint-ineffective", name, action="compact")
        return False
    if outcome.code == "degraded":
        owner.notify(
            run,
            "checkpoint-applied",
            name,
            action="none",
            outcome="degraded",
            detail=outcome.message,
        )
    else:
        owner.notify(run, "checkpoint-failed", name, action="compact", detail=outcome.message)
        if self_target:
            notify_self_failure(child, "compact", outcome.message)
    if pending.submitted is None and outcome.message != FINISHED:
        release(ctx, child, outcome.message, self_target=self_target)
    return False


def _advance_fresh(
    ctx: ActionContext,
    child: Node,
    owner: _Owner,
    run: ChildRun,
    cycle: Cycle,
    pending: PendingAction,
    clock: Callable[[], float],
    wall: Callable[[], float],
    *,
    self_target: bool,
) -> bool:
    from jailbee.orchestration.actions import CheckpointWaiting

    def still_offered() -> str | None:
        return not_offered(ctx, child, pending, cycle.session_id, clock, wall)

    try:
        if self_target:
            result = apply_fresh_self(
                ctx,
                child,
                cycle.session_id,
                pending.note,
                configured=cycle.configured,
                still_offered=still_offered,
            )
        else:
            result = apply_fresh(
                ctx,
                child,
                pending.note,
                session_id=cycle.session_id,
                configured=cycle.configured,
                still_offered=still_offered,
            )
    except Exception:
        log.exception("Checkpoint restart of %s failed", child.full)
        result = ("fresh", "failed", "checkpoint restart could not be applied")
    if isinstance(result, CheckpointWaiting):
        pending.wait_for(result.reason or result.detail, result.detail)
        return False
    action, outcome, detail = result
    cycle.pending = None
    owner.notify(
        run, "checkpoint-applied", child.short, action=action, outcome=outcome, detail=detail
    )
    if outcome == "started":
        return True
    if self_target and outcome in ("failed", "refused"):
        notify_self_failure(child, action, detail)
    if detail != FINISHED:
        release(ctx, child, detail, self_target=self_target)
    return False
