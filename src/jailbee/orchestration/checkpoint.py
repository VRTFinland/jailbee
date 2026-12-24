"""Child checkpoint cycles, driven by the broker's children refresh."""

from __future__ import annotations

import contextlib
import copy
import logging
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, NamedTuple

from jailbee.orchestration import checkpoint_recovery, checkpoint_report, labels
from jailbee.orchestration.checkpoint_advance import advance_action, compacted_since
from jailbee.orchestration.checkpoint_compact import answered, let_go, went_on
from jailbee.orchestration.checkpoint_cycle import LATE
from jailbee.orchestration.checkpoint_held import shortly
from jailbee.orchestration.checkpoint_messages import not_applied, release, send_final_note
from jailbee.orchestration.checkpoint_policy import child_action, read_restart_context, self_action
from jailbee.orchestration.checkpoint_series import Owner, Party, missed_reply, open_request
from jailbee.orchestration.checkpoint_state import (
    EXEC_TIMEOUT,
    START_LIMIT,
    Offer,
    PendingAction,
    Reason,
)
from jailbee.orchestration.checkpoint_store import Ledger, Moment, log_unreadable
from jailbee.orchestration.store import BrokerStore, store_path

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Callable, Collection, Iterator, Mapping
    from pathlib import Path

    from jailbee.config import Config
    from jailbee.incus import Incus
    from jailbee.orchestration.actions import ActionContext, Node
    from jailbee.orchestration.checkpoint_cycle import Cycle, Decision
    from jailbee.orchestration.child_context import ChildContexts, ChildRun, Sample


log = logging.getLogger(__name__)

NO_ORCHESTRATOR = "this orchestration has ended"
AMBIGUOUS = "the session is ambiguous"
STOPPED = "the container was stopped"
RELEASED = "the child was released from its orchestrator"
SHARED = "another container has the same instance id"

# Whose agent (the orchestrator's own or a child's), which orchestrator, and which run.
type Turn = tuple[bool, str, ChildRun]


class ChildCheckpoints:
    """One request per run and high crossing, without depending on a follower."""

    def __init__(self) -> None:
        self._owners: dict[str, Owner] = {}
        self._self: dict[str, Owner] = {}
        # The cycles that `advance` has served since it last began with the most urgent one.
        self._served: set[Turn] = set()
        self._ledger = Ledger(self._owners, self._self)

    def restore(
        self, incus: Incus, root: Path, now: Moment, *, at: datetime, seq: Iterator[int]
    ) -> list[ChildRun]:
        """Go on with a former broker's negotiations; raises `OSError` if they cannot be read.

        The result is the present run of every agent found. What the broker had stored but
        perhaps not delivered goes out now.
        """
        found = []
        for entry in self._ledger.load(root, now):
            try:
                checkpoint_recovery.take_over(entry.cycle, now.mono)
            except Exception as exc:
                log_unreadable(entry.key, exc)
                continue
            self._owner(entry.owner, entry.own).cycles[entry.run] = entry.cycle
            found.append(entry)
        self._save()
        self._deliver(incus, root, at, seq)
        return [
            (uuid, boot, restarted if entry.cycle.replaced_at is None else entry.cycle.replaced_at)
            for entry in found
            for uuid, boot, restarted in [entry.run]
        ]

    def ready(self) -> bool:
        """Whether a former broker's state is taken over, if there is any."""
        return self._ledger.ready()

    def replaced(self, key: str, at: float) -> None:
        """This agent was restarted: a crash before the next round must not forget that."""
        cycles = [
            cycle
            for cache in (self._owners, self._self)
            for owner in cache.values()
            for run, cycle in owner.cycles.items()
            if run[0] == key
        ]
        for cycle in cycles:
            cycle.replaced_at = at
        if cycles:
            self._save()

    @contextlib.contextmanager
    def _step(self, ctx: ActionContext, now: Moment) -> Iterator[ActionContext]:
        """One step of the negotiations: its state and its messages are stored together.

        If neither can be done and nothing was typed, the step has not happened: the next
        round takes it again.
        """
        ledger = self._ledger
        before = copy.deepcopy((self._owners, self._self)), list(ledger.outgoing)
        ledger.begin(ctx.root, now)
        try:
            yield replace(ctx, ledger=ledger)
        finally:
            try:
                ledger.save()
                ledger.deliver(ctx.incus, ctx.root, now=ctx.now, seq=ctx.seq)
                ledger.save()
            except OSError:
                if not ledger.undoable():
                    log.exception("broker: a checkpoint step of %s is not stored", ctx.sender.full)
                else:
                    (owners, own), ledger.outgoing = before
                    for cache, former in ((self._owners, owners), (self._self, own)):
                        cache.clear()
                        cache.update(former)
                    with contextlib.suppress(OSError):
                        ledger.save()
                    raise

    def _save(self) -> None:
        """Store a change that nobody is told of; a failure is made good by the next step."""
        try:
            self._ledger.save()
        except OSError:
            log.exception("broker: the checkpoint negotiations could not be stored")

    def _deliver(self, incus: Incus, root: Path, now: datetime, seq: Iterator[int]) -> None:
        """Send what is stored; the next step tries again what fails."""
        try:
            self._ledger.deliver(incus, root, now=now, seq=seq)
            self._ledger.save()
        except OSError:
            log.exception("broker: a checkpoint message is delayed")

    # A reply is handled on a copy, which replaces this object once it is journalled.

    def staged(self, ctx: ActionContext) -> ActionContext:
        """`ctx` for what a reply has to say; it is stored with the reply."""
        return replace(ctx, ledger=self._ledger)

    def write(self, con: sqlite3.Connection) -> None:
        """Store this copy in the transaction that journals its reply."""
        self._ledger.write(con, self._ledger.changes())

    def adopted(self, ctx: ActionContext) -> None:
        """The reply is journalled: say what follows from it. A failure is tried again."""
        ledger = self._ledger
        ledger.written(ledger.changes())
        self._deliver(ctx.incus, ctx.root, ctx.now, ctx.seq)

    def prune(self, owners: Collection[str], children: Collection[str]) -> None:
        """Forget vanished containers; the children of a vanished orchestrator go by `disown`."""
        for key in self._self.keys() - owners:
            del self._self[key]
        for key, owner in list(self._owners.items()):
            runs = {*owner.cycles, *(key[0] for key in owner.events)}
            owner.prune({run for run in runs if run[0] in children})
            if key not in owners and not owner.cycles:
                del self._owners[key]
        self._save()

    def owners(self) -> set[str]:
        """Everyone with a negotiation of its own or of a child."""
        caches = (self._owners, self._self)
        return {key for cache in caches for key, owner in cache.items() if owner.cycles}

    def children_of(self, owner_key: str) -> set[str]:
        """The children that this orchestrator has a negotiation with."""
        owner = self._owners.get(owner_key)
        return {run[0] for run in owner.cycles} if owner is not None else set()

    def disown(
        self, ctx: ActionContext, *, clock: Callable[[], float], wall: Callable[[], float]
    ) -> None:
        """The sender is gone or no orchestrator now: tell each waiting agent once, then forget."""
        with self._step(ctx, Moment(clock(), wall())) as ctx:
            self._disown(ctx)

    def _disown(self, ctx: ActionContext) -> None:
        for cache, own in ((self._owners, False), (self._self, True)):
            if (owner := cache.get(ctx.sender.key)) is None:
                continue
            for run, cycle in list(owner.cycles.items()):
                node = next((n for n in ctx.nodes.values() if n.key == run[0]), None)
                if node is not None and node.running:
                    # Like the orchestrator itself, a child has nobody to restart it now.
                    if cycle.owes_note():
                        send_final_note(ctx, node, not_applied(NO_ORCHESTRATOR), self_target=True)
                    elif _tell_agent(ctx, node, cycle, NO_ORCHESTRATOR, own):
                        checkpoint_report.cut_short(ctx, node, NO_ORCHESTRATOR, self_target=own)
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
        with self._step(ctx, Moment(clock(), wall())) as ctx:
            return self._observe(
                ctx, nodes, identities, samples, finished, clock, wall, shared_uuids
            )

    def _observe(
        self,
        ctx: ActionContext,
        nodes: Mapping[str, Node],
        identities: Mapping[str, ChildRun],
        samples: Mapping[str, Sample],
        finished: Collection[str],
        clock: Callable[[], float],
        wall: Callable[[], float],
        shared_uuids: Collection[str],
    ) -> list[str]:
        restarted: list[str] = []
        owner = self._owners.setdefault(ctx.sender.key, Owner())
        current = set(identities.values())
        gone = [(run, cycle) for run, cycle in owner.cycles.items() if run not in current]
        owner.prune(current)
        for run, lost in gone:
            node = next((n for n in ctx.nodes.values() if n.key == run[0]), None)
            # A container that no longer exists is reported as such.
            if node is not None and node.short not in finished:
                _lose_run(Party(ctx, node, owner, run, clock, wall), lost, identities)
        for name, run in identities.items():
            child = nodes[name]
            party = Party(ctx, child, owner, run, clock, wall)
            uuid = child.config.get("volatile.uuid")
            if not child.running or not uuid or uuid in shared_uuids:
                cycle = owner.cycles.pop(run, None)
                if cycle is not None and uuid and name not in finished:
                    if child.running:
                        _lose_identity(party, cycle)
                    else:
                        _report_lost(party, cycle, STOPPED, stranded=False)
                continue
            action = child_action(ctx, child.config)
            if action == "off":
                if (cycle := owner.cycles.pop(run, None)) is not None and name not in finished:
                    _cancel(party, cycle, Reason.ACTION_CHANGED.text, configured=action)
                continue
            if name in finished:
                if (cycle := owner.cycles.get(run)) is not None:
                    # Whatever it still does while it is done calls for no request later.
                    cycle.measure(samples[name])
                    cycle.pressure_seen |= samples[name].usage["urgency"] == "pressure"
                    cycle.finish(wall())
                continue
            if _observe_run(party, samples[name], action):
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
        with self._step(ctx, Moment(clock(), wall())) as ctx:
            return self._observe_self(ctx, run, sample, clock, wall, shared_uuids)

    def _observe_self(
        self,
        ctx: ActionContext,
        run: ChildRun,
        sample: Sample,
        clock: Callable[[], float],
        wall: Callable[[], float],
        shared_uuids: Collection[str],
    ) -> bool:
        action = self_action(ctx)
        node = ctx.sender
        owner = self._self.get(node.key)
        if owner is None:
            owner = Owner(own=True)
        party = Party(ctx, node, owner, run, clock, wall, True)
        gone = [(old, cycle) for old, cycle in owner.cycles.items() if old != run]
        owner.prune({run})
        for old, lost in gone:
            _lose_run(replace(party, run=old), lost, {node.short: run})
        if action == "off":
            if (cycle := owner.cycles.pop(run, None)) is not None:
                _cancel(party, cycle, Reason.ACTION_CHANGED.text, configured=action)
            return False
        if (
            ctx.role() != "orchestrator"
            or not node.running
            or not node.config.get("volatile.uuid")
            or node.key in shared_uuids
        ):
            cycle = owner.cycles.pop(run, None)
            if cycle is not None and node.key in shared_uuids:
                _lose_identity(party, cycle)
            return False
        self._self[node.key] = owner
        return _observe_run(party, sample, action)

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
        self._ledger.begin(ctx.root, Moment(mono, wall))
        owner = self._owner(ctx.sender.key, self_target)

        def unused(reason: str) -> str:
            # A child's text reaches its orchestrator as an unread message anyway.
            owner.notify(run, "checkpoint-not-used", child.short, quiet=True, detail=reason)
            return reason

        cycle = owner.cycles.get(run)
        if cycle is None:
            return unused("no checkpoint window is open")

        def late() -> None:
            fields = {"action": cycle.action, "detail": LATE}
            owner.notify(run, "checkpoint-late", child.short, quiet=True, **fields)

        # Before anything else: a reply to another request must not touch this one.
        if (reason := cycle.unusable(request, mono)) is not None:
            if not cycle.is_late(request):
                return unused(reason)
            late()
            return reason

        def offer(agent: str) -> Offer:
            return Offer(
                request=cycle.request,
                agent=agent,
                accepted_at=datetime.fromtimestamp(wall, UTC),
                message=message,
                inbox_seq=BrokerStore(store_path(ctx.root)).last_seq(run[0]),
            )

        def ambiguous() -> str:
            """Refuse, but let the series go on; the held note never carries a permission."""
            cycle.deadline = None
            cycle.hold(shortly(offer(""), AMBIGUOUS, mono=mono, in_doubt=True))
            return unused(AMBIGUOUS)

        agent = ""
        if cycle.deadline is not None and cycle.action in ("compact", "fresh"):
            if compacted_since(ctx, cycle, cycle.watched_from, wall):
                cycle.compacted(wall)
                return unused(cycle.closed_reason)
            if mono < cycle.deadline and not labels.valid_session_id(cycle.session_id):
                return ambiguous()
            if (live := _sender_now(ctx, child, cycle, self_target)) is None:
                # Nothing was learned about the agent or the grant: keep the request open.
                again = "the session and grant could not be checked; send it again"
                return unused(again)
            if live.agent is None and mono < cycle.deadline:
                return ambiguous()
            agent, allowed = live.agent or "", live.allowed
        if cycle.deadline is None:
            if cycle.overdue:
                cycle.overdue = False
                late()
                return f"late: {LATE}"
            return unused(cycle.closed_reason)
        if mono >= cycle.deadline:
            # The next round counts the attempt and asks again, or ends the series.
            if not cycle.overdue:
                cycle.overdue = True
                owner.notify(
                    run, "checkpoint-overdue", child.short, quiet=True, action=cycle.action
                )
            late()
            return f"late: {LATE}"
        cycle.deadline = None
        cycle.waiting = None
        cycle.closed_reason = "already used"
        if action != cycle.configured or not allowed:
            # The true reason, and one report of it: see `report_refused`.
            cycle.unreported = (
                Reason.DEGRADED if action == cycle.configured else Reason.ACTION_CHANGED
            )
            cycle.void(cycle.tokens, wall)
            return unused(cycle.unreported.text)
        if cycle.action in ("compact", "fresh"):
            policy = ctx.cfg.orchestration_view().repo.checkpoint
            cycle.armed = False
            cycle.pending = PendingAction(
                note=text,
                offer=offer(agent),
                deadline=mono + START_LIMIT,
                completion_seconds=policy.completion_timeout_seconds,
            )
        return None

    def report_refused(
        self,
        ctx: ActionContext,
        node: Node,
        run: ChildRun,
        *,
        clock: Callable[[], float],
        wall: Callable[[], float],
        self_target: bool = False,
        text: str,
    ) -> None:
        """Report a reply that came too late for the grant or the action it was offered.

        `text` is what a child sent. Its orchestrator was not shown it, and cannot open a
        message that is already read, so the report carries it.
        """
        owner = self._owner(ctx.sender.key, self_target)
        cycle = owner.cycles.get(run)
        if cycle is None or (reason := cycle.unreported) is None:
            return
        cycle.unreported = None
        degraded = reason is Reason.DEGRADED
        checkpoint_report.action_failed(
            Party(self.staged(ctx), node, owner, run, clock, wall, self_target),
            "none" if degraded else cycle.action,
            reason.text,
            stage="start",
            uncertain=False,
            outcome="degraded" if degraded else "cancelled",
            reason=reason,
            addition=f"; its text: «{text}»",
        )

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
        if (reason := cycle.unusable(request, mono)) is not None:
            return reason
        if cycle.overdue or (cycle.deadline is not None and mono >= cycle.deadline):
            return f"late: {LATE}"
        if cycle.deadline is None:
            return cycle.closed_reason
        if cycle.waiting == decision:
            return "it is already deferred; send a checkpoint for it when you are ready"
        cycle.decide(decision, wall)
        return None

    def refused_for_good(self, owner_key: str, run: ChildRun, *, self_target: bool = False) -> bool:
        """Whether the reply just refused ended its series, which gets a report of its own."""
        cycle = self._owner(owner_key, self_target).cycles.get(run)
        return cycle is not None and cycle.unreported is not None

    def awaits_repeat(
        self, owner_key: str, run: ChildRun, request: str | None, *, mono: float
    ) -> bool:
        """Whether a child's reply only has to be sent again under the request's new id."""
        cycle = self._owner(owner_key, False).cycles.get(run)
        return cycle is not None and cycle.awaits_repeat(request, mono)

    def restarting(self, owner_key: str, child: str) -> bool:
        """Whether a crash left open which agent of this child runs: see `_recover_fresh`."""
        owner = self._owners.get(owner_key)
        cycles = owner.cycles.items() if owner is not None else ()
        return any(run[0] == child and cycle.restart_interrupted() for run, cycle in cycles)

    def acting(self, owner_key: str, run: ChildRun, *, self_target: bool = False) -> bool:
        """Whether an accepted checkpoint still has an action to carry out."""
        owner = (self._self if self_target else self._owners).get(owner_key)
        cycle = owner.cycles.get(run) if owner is not None else None
        return cycle is not None and cycle.pending is not None

    def unavailable(
        self, owner_key: str, run: ChildRun, child: str, reason: str, *, self_target: bool = False
    ) -> None:
        owner = self._owner(owner_key, self_target)
        owner.notify(run, "checkpoint-not-used", child, quiet=True, detail=reason)

    def _owner(self, key: str, self_target: bool) -> Owner:
        cache = self._self if self_target else self._owners
        return cache.setdefault(key, Owner(own=self_target))

    def cancel(self, owner_key: str, run: ChildRun, *, wall: float) -> None:
        """The child is done: drop its negotiation without a word."""
        owner = self._owners.get(owner_key)
        if owner is not None and (cycle := owner.cycles.get(run)) is not None:
            cycle.finish(wall)
            cycle.armed = False
            self._save()

    def in_doubt(
        self, owner_key: str, run: ChildRun, *, mono: float, self_target: bool = False
    ) -> None:
        """For now the session cannot be told from another in its container.

        That voids an unused permission. Everything else waits for the next usable
        reading: an open request, and also a submitted action, whose continuation needs
        the very same session anyway.
        """
        owner = (self._self if self_target else self._owners).get(owner_key)
        cycle = owner.cycles.get(run) if owner is not None else None
        if cycle is None or cycle.pending is None or cycle.pending.underway():
            return
        cycle.hold(shortly(cycle.pending.offer, AMBIGUOUS, mono=mono, in_doubt=True))

    def advance(
        self,
        contexts: Mapping[str, ActionContext],
        child_contexts: ChildContexts,
        *,
        clock: Callable[[], float],
        wall: Callable[[], float],
        shared_uuids: Collection[str],
        reload: Callable[[ActionContext], Config | None],
    ) -> None:
        """Carry one accepted checkpoint on between rounds.

        Everyone gets a turn before anyone gets a second one, the earliest start limit
        first. The transcript is read first; the container is asked only when it says that
        the turn has ended or the compaction is complete. `reload` gives the configuration
        of an orchestrator as it is now.
        """
        limits = {
            (self_target, owner_key, run): _urgency(cycle)
            for cache, self_target in ((self._owners, False), (self._self, True))
            for owner_key, owner in cache.items()
            for run, cycle in owner.cycles.items()
            if cycle.pending is not None or cycle.held is not None
        }
        self._served &= limits.keys()
        for turn in sorted(limits, key=lambda turn: (turn in self._served, limits[turn])):
            self_target, owner_key, run = turn
            owner = (self._self if self_target else self._owners)[owner_key]
            cycle = owner.cycles[run]
            if (base := contexts.get(owner_key)) is None:
                continue
            pending = cycle.pending
            nodes = [base.sender] if self_target else base.children()
            node = next((n for n in nodes if n.key == run[0]), None)
            # Every other change is for the next round, which knows how to report it.
            if (
                node is None
                or not node.running
                or node.key in shared_uuids
                or child_contexts.identity(node) != run
                or (
                    pending is not None
                    and pending.submitted is not None
                    and clock() < limits[turn][1]
                    and not answered(base, pending, cycle.session_id, wall())
                )
            ):
                continue
            if turn in self._served:
                self._served.clear()
            self._served.add(turn)
            now = datetime.fromtimestamp(wall(), UTC)
            try:
                sample = child_contexts.sample(node, now=now.timestamp(), done=False)
                with self._step(replace(base, now=now), Moment(clock(), wall())) as ctx:
                    party = Party(ctx, node, owner, run, clock, wall, self_target, reload)
                    restarted = advance_action(party, cycle, sample)
                if restarted:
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


class _Sender(NamedTuple):
    """Who sent a reply: its agent, None unless it is the one session that was asked."""

    agent: str | None
    # Whether the live grant still allows the action.
    allowed: bool


def _sender_now(ctx: ActionContext, node: Node, cycle: Cycle, own: bool) -> _Sender | None:
    """None if the container or the grant could not be read."""
    from jailbee.agent_input import ContainerNotRunningError, live_sessions
    from jailbee.incus import IncusError

    try:
        sessions = live_sessions(ctx.cfg, ctx.incus.with_exec_timeout(EXEC_TIMEOUT), node.full)
        allowed = read_restart_context(ctx, self_target=own) is not None
    except (IncusError, ContainerNotRunningError):
        return None
    asked = len(sessions) == 1 and sessions[0].session_id == cycle.session_id
    return _Sender(sessions[0].agent if asked else None, allowed)


def _tell_agent(ctx: ActionContext, node: Node, cycle: Cycle, reason: str, own: bool) -> bool:
    """Tell an agent that waits for its action, or for what follows it, that nothing is coming.

    True if a submitted compact leaves it to itself. An agent with newer work goes on
    anyway, so nobody has to look after it.
    """
    if cycle.owes_note():
        release(ctx, node, reason, self_target=own)
        return False
    pending = cycle.pending
    return pending is not None and let_go(
        ctx, node, pending, cycle.session_id, reason, wall=ctx.now.timestamp()
    )


def _cancel(
    party: Party, cycle: Cycle, reason: str, *, configured: str, same_agent: bool = True
) -> None:
    """End the negotiation for a change outside it: first the agent, then who else must know."""
    if not cycle.active():
        return
    waited = cycle.owes_note()
    begun = cycle.pending is not None and not waited
    stranded = not same_agent or _tell_agent(
        party.ctx, party.node, cycle, reason, party.self_target
    )
    checkpoint_report.cancelled(
        party,
        cycle.action,
        reason,
        configured=configured,
        waited=waited,
        begun=begun,
        stranded=stranded,
    )


def _lose_run(party: Party, cycle: Cycle, identities: Mapping[str, ChildRun]) -> None:
    """The agent that negotiated is not there any more, or not this orchestrator's."""
    ctx, node, run = party.ctx, party.node, party.run
    if labels.is_finished(node.config):
        return
    now = identities.get(node.short)
    if not party.self_target and node.config.get(labels.SPAWNED_BY) != ctx.sender.full:
        if node.running and cycle.owes_note():
            release(ctx, node, RELEASED)
        # After the command its new owner speaks to it, or nobody: it gets no note.
        _report_lost(party, cycle, RELEASED, stranded=node.running)
    elif not node.running:
        _report_lost(party, cycle, STOPPED, stranded=False)
    elif now is not None and now[2] != run[2]:
        # The orchestrator's own restart: the new agent has its instructions.
        _report_lost(party, cycle, "the agent was restarted", stranded=False)
    else:
        _report_lost(party, cycle, "the container was restarted", stranded=True)


def _lose_identity(party: Party, cycle: Cycle) -> None:
    """Another container has the same instance id: the agent cannot be acted on safely."""
    ctx, node = party.ctx, party.node
    if _tell_agent(ctx, node, cycle, SHARED, party.self_target):
        _report_lost(party, cycle, SHARED, stranded=True)


def _report_lost(party: Party, cycle: Cycle, reason: str, *, stranded: bool) -> None:
    """Report once that nobody will learn what became of an action that had begun."""
    pending = cycle.pending
    if pending is None or not pending.underway():
        return
    if went_on(party.ctx, pending, cycle.session_id, party.wall()):
        return
    checkpoint_report.action_failed(
        party,
        cycle.action,
        reason,
        stage=(
            "continuation"
            if pending.confirmed
            else "start"
            if pending.submitted is None
            else "completion"
        ),
        uncertain=not pending.confirmed or pending.continuing,
        stranded=stranded,
    )


def _urgency(cycle: Cycle) -> tuple[bool, float]:
    """Sorts an action that must still start before one that only has to be completed."""
    if cycle.pending is not None:
        return cycle.pending.submitted is not None, cycle.pending.deadline
    return True, cycle.held.due if cycle.held is not None else 0.0


def _observe_run(party: Party, sample: Sample, action: str) -> bool:
    """One round's look at an agent; True once it was restarted."""
    ctx, owner, run, wall = party.ctx, party.owner, party.run, party.wall
    session_id = sample.session_id
    cycle = owner.cycles.get(run)
    reminder = after = None
    if cycle is not None:
        if cycle.restart_interrupted():
            # A changed session is what is looked for, not a reason to end the negotiation.
            return advance_action(party, cycle, sample)
        if session_id is not None and session_id != cycle.session_id:
            _cancel(party, cycle, "session changed", configured=cycle.action, same_agent=False)
            owner.cycles.pop(run)
            return False
        if action != cycle.configured:
            _cancel(party, cycle, Reason.ACTION_CHANGED.text, configured=action)
            cycle.reconfigure(action, Reason.ACTION_CHANGED.text, wall())
        cycle.measure(sample)
        if cycle.pending is not None or cycle.held is not None:
            # Ignore crossings during an in-flight action, including stale samples.
            return advance_action(party, cycle, sample)
        # A used-up escalation belongs to the context before the compaction. If the new one is
        # not high, the drop itself says so.
        used_up = cycle.pressure_seen and sample.usage["level"] == "high"
        if (cycle.unsettled() or used_up) and compacted_since(
            ctx, cycle, cycle.watched_from, wall()
        ):
            # Silently: the agent has less context now and nothing to wait for.
            cycle.compacted(wall())
            owner.withdraw(run, "checkpoint-requested")
            return False
        cycle.rearm_on_drop(sample)
        if cycle.deadline is not None and party.clock() >= cycle.deadline:
            missed_reply(party, cycle, sample)
            if owner.cycles[run] is not cycle:
                return False
        reminder = cycle.reminder(sample)
        after = cycle.resumes_with(sample)
    asks = cycle is None or cycle.armed or reminder is not None or after is not None
    if sample.usage["level"] == "high" and asks:
        open_request(party, cycle, sample, action, reminder=reminder, after=after)
    return False
