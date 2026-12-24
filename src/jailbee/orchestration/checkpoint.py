"""Child checkpoint cycles, driven by the broker's children refresh."""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from jailbee import agent_input
from jailbee.context_levels import grown_by_step
from jailbee.orchestration import agent_watch, labels
from jailbee.orchestration.checkpoint_actions import (
    IDLE_TIMEOUT,
    PendingAction,
    apply_fresh,
    apply_fresh_self,
    child_action,
    compact_command,
    compact_step,
    live_restart_context,
    read_restart_context,
    self_action,
)
from jailbee.orchestration.checkpoint_messages import (
    deliver_note,
    notify_self_failure,
    request_body,
    send_not_applied,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping

    from jailbee.orchestration.actions import ActionContext, CheckpointWaiting, Node
    from jailbee.orchestration.child_context import ChildRun, ContextUsage


def new_request_id() -> str:
    """Name one checkpoint request; a reply authorizes only the request it names."""
    return "ck-" + secrets.token_hex(6)


@dataclass
class _Cycle:
    # None once the checkpoint reply is no longer awaited.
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
    # The last measured tokens, and what they were when the agent declined.
    tokens: int | None = None
    baseline: int | None = None
    declined: bool = False

    def decline(self, at: float) -> None:
        """Close the negotiation; only growth from here, or a drop, reopens it."""
        self.deadline = None
        self.armed = False
        self.declined = True
        self.baseline = self.tokens
        self.closed_reason = "it was declined"
        # A sample from before the decision neither rearms nor counts as growth.
        self.rearm_after = at

    def measure(self, reading: ContextUsage, sampled_at: float | None) -> bool:
        """Take a sample; True when a declined context has grown by a step."""
        tokens = reading["tokens"]
        if tokens is None:
            return False
        self.tokens = tokens
        if not self.declined or sampled_at is None or sampled_at <= self.rearm_after:
            return False
        if self.baseline is None or tokens < self.baseline:
            self.baseline = tokens
        return grown_by_step(self.baseline, tokens, reading["window"])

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


@dataclass
class _Owner:
    cycles: dict[ChildRun, _Cycle] = field(default_factory=dict)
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

    def prune(self, owners: Collection[str], children: Collection[str]) -> None:
        for cache in (self._owners, self._self):
            for key in cache.keys() - owners:
                del cache[key]
        for owner in self._owners.values():
            runs = {*owner.cycles, *(run for run, _ in owner.events)}
            owner.prune({run for run in runs if run[0] in children})

    def observe(
        self,
        ctx: ActionContext,
        nodes: Mapping[str, Node],
        identities: Mapping[str, ChildRun],
        readings: Mapping[str, ContextUsage],
        sample_times: Mapping[str, float | None],
        sessions: Mapping[str, str | None],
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
                if (cycle := owner.cycles.pop(run, None)) is not None and (
                    cycle.deadline is not None or cycle.pending is not None
                ):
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
                    cycle.deadline = None
                    cycle.pending = None
                continue
            if _observe_run(
                ctx,
                child,
                owner,
                run,
                readings[name],
                sample_times[name],
                action,
                mono=mono,
                clock=clock,
                wall=wall,
                session_id=sessions[name],
            ):
                restarted.append(child.key)
        return restarted

    def observe_self(
        self,
        ctx: ActionContext,
        run: ChildRun,
        reading: ContextUsage,
        sampled_at: float | None,
        session_id: str | None,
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
                and (cycle.deadline is not None or cycle.pending is not None)
            ):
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
            reading,
            sampled_at,
            action,
            mono=clock(),
            clock=clock,
            wall=wall,
            self_target=True,
            session_id=session_id,
        )

    def received(
        self,
        ctx: ActionContext,
        child: Node,
        run: ChildRun,
        text: str,
        *,
        request: str | None,
        mono: float,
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
        if cycle.deadline is not None and cycle.action in ("compact", "fresh"):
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
            cycle.pending = PendingAction(text, mono + timeout)
        return None

    def declined(
        self,
        owner_key: str,
        run: ChildRun,
        *,
        request: str | None,
        mono: float,
        wall: float,
        self_target: bool = False,
    ) -> str | None:
        """Close the named request without an action; else say why it stays as it was."""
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
        cycle.decline(wall)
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
    ) -> None:
        owner = (self._self if self_target else self._owners).get(owner_key)
        if owner is not None and (cycle := owner.cycles.get(run)) is not None:
            if child is not None and (cycle.deadline is not None or cycle.pending is not None):
                owner.notify(
                    run,
                    "checkpoint-applied",
                    child,
                    action=cycle.action,
                    outcome="cancelled",
                    detail="session is ambiguous",
                )
            cycle.deadline = None
            cycle.pending = None
            cycle.armed = False

    def take_events(self, owner_key: str) -> list[dict[str, object]]:
        events: list[dict[str, object]] = []
        for cache in (self._owners, self._self):
            if (owner := cache.get(owner_key)) is not None:
                events.extend(owner.events.values())
                owner.events.clear()
        return events


def _observe_run(
    ctx: ActionContext,
    node: Node,
    owner: _Owner,
    run: ChildRun,
    reading: ContextUsage,
    sampled_at: float | None,
    action: str,
    *,
    mono: float,
    clock: Callable[[], float],
    wall: Callable[[], float],
    self_target: bool = False,
    session_id: str | None = None,
) -> bool:
    cycle = owner.cycles.get(run)
    grown = False
    if cycle is not None:
        if session_id is not None and session_id != cycle.session_id:
            if cycle.deadline is not None or cycle.pending is not None:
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
            if cycle.deadline is not None or cycle.pending is not None:
                owner.notify(
                    run,
                    "checkpoint-applied",
                    node.short,
                    action=action,
                    outcome="cancelled",
                    detail="action changed",
                )
            cycle.deadline = None
            cycle.pending = None
            cycle.overdue = False
        if cycle.pending is not None:
            # Ignore crossings during an in-flight action, including stale samples.
            return _advance_action(
                ctx,
                node,
                owner,
                run,
                cycle,
                clock,
                wall,
                reading,
                sampled_at,
                self_target=self_target,
            )
        if cycle.deadline is not None and mono >= cycle.deadline:
            cycle.deadline = None
            cycle.overdue = True
            owner.notify(run, "checkpoint-overdue", node.short, action=cycle.action)
        _rearm_on_drop(cycle, reading, sampled_at)
        grown = cycle.measure(reading, sampled_at)
        if cycle.reopened and cycle.deadline is not None and cycle.armed:
            cycle.deadline = None
            cycle.closed_reason = "context dropped"
            owner.events.pop((run, "checkpoint-requested"), None)
    if reading["level"] != "high" or (cycle is not None and not cycle.armed and not grown):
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
    timeout = ctx.cfg.orchestration_view().repo.checkpoint.timeout_seconds
    deadline = mono + timeout if cycle is None or cycle.deadline is None else cycle.deadline
    renewed = _Cycle(deadline, effective, action, session_id=session_id)
    renewed.tokens = reading["tokens"]
    if cycle is not None:
        renewed.retired = cycle.retire()
    body = request_body(
        reading,
        effective,
        request=renewed.request,
        until=wall() + deadline - mono,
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


def _rearm_on_drop(cycle: _Cycle, reading: ContextUsage, sampled_at: float | None) -> None:
    """A fresh sample below high lets the next high crossing request a checkpoint."""
    if (
        reading["level"] in ("ok", "warn")
        and sampled_at is not None
        and sampled_at > cycle.rearm_after
    ):
        cycle.armed = True


def _fresh(
    ctx: ActionContext,
    child: Node,
    owner: _Owner,
    run: ChildRun,
    text: str,
    *,
    self_session: str | None = None,
    self_target: bool = False,
) -> bool | CheckpointWaiting:
    """True once restarted, False once settled otherwise, else why it must wait."""
    from jailbee.orchestration.actions import CheckpointWaiting

    try:
        if self_target:
            result = apply_fresh_self(ctx, child, self_session, text)
        else:
            result = apply_fresh(ctx, child, text, session_id=self_session)
    except Exception:
        result = ("fresh", "failed", "checkpoint restart could not be applied")
    if isinstance(result, CheckpointWaiting):
        return result
    action, outcome, detail = result
    if outcome == "waiting":
        return CheckpointWaiting(detail)
    owner.notify(
        run, "checkpoint-applied", child.short, action=action, outcome=outcome, detail=detail
    )
    if self_target and outcome in ("failed", "refused"):
        notify_self_failure(child, action, detail)
    return outcome == "started"


def _advance_action(
    ctx: ActionContext,
    child: Node,
    owner: _Owner,
    run: ChildRun,
    cycle: _Cycle,
    clock: Callable[[], float],
    wall: Callable[[], float],
    reading: ContextUsage,
    sampled_at: float | None,
    *,
    self_target: bool = False,
) -> bool:
    pending = cycle.pending
    assert pending is not None
    timed_out = clock() >= pending.deadline
    if cycle.action == "fresh" or (pending.submitted is None and timed_out):
        if timed_out:
            detail = IDLE_TIMEOUT
            if pending.waiting:
                detail += f": {pending.waiting}"
            reason = IDLE_TIMEOUT
            if pending.waiting_reason or pending.waiting:
                reason += f" ({pending.waiting_reason or pending.waiting})"

            def failed() -> None:
                cycle.pending = None
                owner.notify(
                    run, "checkpoint-failed", child.short, action=cycle.action, detail=detail
                )
                if self_target:
                    notify_self_failure(child, cycle.action, detail)

            # Tell the agent first in both cases: a failed delivery leaves the cycle as it
            # was, so the next round retries.
            if cycle.reopened or reading["level"] != "high":
                # Bound: one reopened window per request, then the cycle stays disarmed.
                # A drop since the request needs no new checkpoint: it re-arms as usual.
                send_not_applied(ctx, child, reason, until=None, self_target=self_target)
                failed()
                _rearm_on_drop(cycle, reading, sampled_at)
                return False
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
            cycle.retired, cycle.request = cycle.retire(), request
            owner.notify(
                run,
                "checkpoint-requested",
                child.short,
                action=cycle.action,
                request=cycle.request,
                context=reading,
            )
            return False
        result = _fresh(
            ctx,
            child,
            owner,
            run,
            pending.note,
            self_session=cycle.session_id,
            self_target=self_target,
        )
        if not isinstance(result, bool):
            pending.waiting, pending.waiting_reason = result.detail, result.reason
            return False
        cycle.pending = None
        return result
    try:
        outcome = compact_step(
            ctx, child, pending, clock, wall, self_target=self_target, session_id=cycle.session_id
        )
    except Exception:
        outcome = agent_input.Outcome("failed", "checkpoint input could not be submitted")
    if outcome.code == "waiting":
        return False
    if (
        outcome.code == "failed"
        and outcome.message == IDLE_TIMEOUT
        and pending.submitted is None
        and clock() >= pending.deadline
    ):
        return _advance_action(
            ctx, child, owner, run, cycle, clock, wall, reading, sampled_at, self_target=self_target
        )
    cycle.pending = None
    name = child.short
    if outcome.code == "degraded":
        owner.notify(
            run,
            "checkpoint-applied",
            name,
            action="none",
            outcome="degraded",
            detail=outcome.message,
        )
    elif outcome.code in ("delivered", "ineffective"):
        owner.notify(run, "checkpoint-applied", name, action="compact", outcome="done")
        if outcome.code == "ineffective":
            # A stale pre-compact drop cannot rearm a failed reduction.
            cycle.rearm_after = wall()
            owner.notify(run, "checkpoint-ineffective", name, action="compact")
    else:
        owner.notify(run, "checkpoint-failed", name, action="compact", detail=outcome.message)
        if self_target:
            notify_self_failure(child, "compact", outcome.message)
    return False
