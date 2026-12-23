"""Resolve and deliver web chat through the shared agent input boundary."""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING

from anyio import CapacityLimiter, to_thread

from jailbee import agent_input
from jailbee.accounts.adapters.base import get_adapter
from jailbee.agent_input import Outcome
from jailbee.config import load_repo_config
from jailbee.incus import Incus, IncusError
from jailbee.web.model_changes import (
    CANCELLED,
    CONFIRM_SECONDS,
    CONFLICT,
    DEFER_SECONDS,
    DEFERRED,
    DEFERRED_BUSY,
    DENIED,
    EXPIRED,
    IDLE,
    INVALIDATED,
    UNVERIFIED,
    WAITING,
    LiveTarget,
    ModelChange,
    ModelChangeResult,
    ModelChangeStripe,
    OrdinarySends,
    SessionKey,
    baseline_for,
    receipt,
)
from jailbee.web.protocol import ChatAvailability

if TYPE_CHECKING:
    from collections.abc import Callable

    from jailbee.config import Config
    from jailbee.web.context import WebContext


log = logging.getLogger(__name__)


def target(
    ctx: WebContext, prefix: str, agent: str, session_id: str, *, bounded: bool = False
) -> tuple[Config, Incus, str] | Outcome:
    if not ctx.deps.agent_chat:
        return Outcome("permission_denied", "Agent chat is disabled")
    if agent != "claude":
        return Outcome("unsupported_agent", "Unsupported agent")
    snapshot = ctx.hub.latest()
    if snapshot is None:
        return Outcome("no_live_session", "No live session")
    group = next((g for g in snapshot.groups if g.prefix == prefix), None)
    if group is None or group.repo_root is None:
        return Outcome("no_live_session", "No live session")
    owners = [
        c.name
        for c in group.containers
        if any(
            summary.agent == agent and session_id in summary.session_ids
            for summary in c.agent_status
        )
    ]
    if len(owners) != 1:
        return Outcome("no_live_session", "No live session")
    owner = owners[0]
    try:
        cfg = load_repo_config(Path(group.repo_root))
    except Exception:
        log.warning("Unable to load repository configuration for agent chat")
        return Outcome("configuration_error", "Repository configuration unavailable")
    incus = (ctx.deps.incus_factory or Incus)()
    if bounded and ctx.deps.incus_factory is None:
        incus = incus.with_deadline(time.monotonic() + 15)
    return cfg, incus, owner


def availability(ctx: WebContext, prefix: str, agent: str, session_id: str) -> ChatAvailability:
    result = target(ctx, prefix, agent, session_id)
    if not isinstance(result, Outcome):
        cfg, incus, owner = result
        try:
            result = agent_input.availability(cfg, incus, owner, session_id)
        except Exception:
            log.warning("Unable to check agent chat availability")
            result = Outcome("delivery_error", "Agent chat unavailable")
    return ChatAvailability(
        available=result.code == "available", code=result.code, message=result.message
    )


def _authorized(ctx: WebContext, prefix: str, token: str) -> bool:
    return (
        ctx.deps.agent_chat
        and ctx.scope.allows(prefix)
        and (
            not ctx.deps.auth_enabled
            or (ctx.sessions.is_active(token) and ctx.session_lock.state(token) != "locked")
        )
    )


def _live_target(
    resolved: tuple[Config, Incus, str], key: SessionKey, expected: LiveTarget | None = None
) -> LiveTarget | Outcome:
    cfg, incus, owner = resolved
    if expected is not None and (owner, cfg.repo_root) != (expected.owner, expected.repo_root):
        return INVALIDATED
    if expected is None:
        try:
            matches = [
                s
                for s in agent_input.live_sessions(cfg, incus, owner)
                if (s.agent, s.session_id) == key[1:]
            ]
        except agent_input.ContainerNotRunningError:
            return Outcome("container_not_running", "Container not running")
        except (OSError, IncusError):
            return Outcome("delivery_error", "Agent chat unavailable")
        if len(matches) != 1:
            return Outcome("no_live_session", "No live session")
        process = (matches[0].pid, matches[0].proc_start)
    else:
        process = expected.process
    outcome, pane = agent_input.model_pane(cfg, incus, owner, key[2], process)
    if pane is None:
        return outcome if expected is None or outcome.code == "delivery_error" else INVALIDATED
    live = LiveTarget(owner, cfg.repo_root, process, pane)
    return INVALIDATED if expected is not None and live != expected else live


def _submit(
    ctx: WebContext,
    key: SessionKey,
    stripe: ModelChangeStripe,
    change: ModelChange,
    resolved: tuple[Config, Incus, str],
) -> Outcome:
    if key in stripe.sending:
        return DEFERRED_BUSY
    cfg, incus, owner = resolved
    submission_started = False

    def before_submit() -> Outcome | None:
        nonlocal submission_started
        adapter = get_adapter(key[1])
        live = agent_input.live_sessions(cfg, incus, owner)
        session = next(
            (
                s
                for s in live
                if (s.agent, s.session_id) == key[1:]
                and (s.pid, s.proc_start) == change.target.process
            ),
            None,
        )
        if session is None:
            return INVALIDATED
        if agent_input.model_waiting(session):
            return DEFERRED
        paths = adapter.locate_activity(adapter.config_home(cfg), session)
        change.baseline = baseline_for(paths.transcript if paths else None)
        if not _authorized(ctx, key[0], change.token):
            return DENIED
        if ctx.deps.monotonic() >= change.deadline:
            return EXPIRED
        current = target(ctx, *key, bounded=True)
        if isinstance(current, Outcome) or (current[2], current[0].repo_root) != (
            owner,
            cfg.repo_root,
        ):
            return INVALIDATED
        submission_started = True
        return None

    try:
        delivered = agent_input.send(
            cfg,
            incus,
            owner,
            key[2],
            f"/model {change.model}",
            before_submit=before_submit,
            expected_process=change.target.process,
            expected_pane=change.target.pane,
            model_change=True,
        )
    except agent_input.ContainerNotRunningError:
        return INVALIDATED
    except Exception:
        log.exception("Unable to deliver model change")
        delivered = Outcome("delivery_error", "Agent chat unavailable")
    if submission_started:
        # Failed delivery might have pasted or submitted input. A later receipt
        # could instead belong to a manual command; do not confirm or retry it.
        if delivered.code != "delivered":
            return UNVERIFIED
        change.deadline = ctx.deps.monotonic() + CONFIRM_SECONDS
        change.token = ""
        return WAITING
    if delivered == DEFERRED or delivered.code == "waiting_at_dialog":
        return DEFERRED
    if delivered.code == "pane_busy":
        return DEFERRED_BUSY
    if delivered.code in {"no_live_session", "no_pane", "container_not_running"}:
        return INVALIDATED
    return delivered


def _advance(
    ctx: WebContext,
    key: SessionKey,
    stripe: ModelChangeStripe,
    change: ModelChange,
    *,
    retry: bool = False,
) -> None:
    if not change.pending:
        return
    now = ctx.deps.monotonic()
    if change.deferred and not _authorized(ctx, key[0], change.token):
        change.finish(DENIED, now)
        return
    if now >= change.deadline:
        change.finish(EXPIRED if change.deferred else UNVERIFIED, now)
        return
    if ctx.hub.latest() is None:
        return
    resolved = target(ctx, *key, bounded=True)
    current: LiveTarget | Outcome
    if isinstance(resolved, Outcome):
        current = INVALIDATED if resolved.code == "no_live_session" else resolved
    else:
        current = _live_target(resolved, key, change.target)
        if not isinstance(current, Outcome):
            if change.outcome == WAITING:
                if evidence := receipt(change.baseline, key[2], change.model):
                    if evidence.code == "model_confirmed":
                        stripe.remember(key, change)
                    change.finish(evidence, now)
                return
            if not retry:
                return
            current = _submit(ctx, key, stripe, change, resolved)
            if current == WAITING:
                change.outcome = current
                return
            if current.code == DEFERRED.code:
                change.outcome = current
                return
        elif current.code == "delivery_error":
            return  # No delivery attempted; the process check can be retried.
    if current == INVALIDATED:
        stripe.confirmed.pop(key, None)
    change.finish(current, ctx.deps.monotonic())


def _result(change: ModelChange | None, confirmed: str | None = None) -> ModelChangeResult:
    if change is None:
        return ModelChangeResult(IDLE.code, IDLE.message, last_confirmed_model=confirmed)
    return ModelChangeResult(
        change.outcome.code,
        change.outcome.message,
        change.model,
        change.request_id,
        confirmed,
    )


def _confirmed(stripe: ModelChangeStripe, key: SessionKey, live: LiveTarget) -> str | None:
    last = stripe.confirmed.get(key)
    if last is None:
        return None
    if last[0] != live:
        del stripe.confirmed[key]
        return None
    return last[1]


def _last_confirmed(ctx: WebContext, key: SessionKey, stripe: ModelChangeStripe) -> str | None:
    if (last := stripe.confirmed.get(key)) is None:
        return None
    resolved = target(ctx, *key, bounded=True)
    if not isinstance(resolved, Outcome):
        live = _live_target(resolved, key, last[0])
        if isinstance(live, LiveTarget):
            return last[1]
        if live == INVALIDATED:
            del stripe.confirmed[key]
    elif resolved.code == "no_live_session" and ctx.hub.latest() is not None:
        del stripe.confirmed[key]
    return None


def model_status(ctx: WebContext, prefix: str, agent: str, session_id: str) -> ModelChangeResult:
    if not ctx.deps.agent_chat:
        return ModelChangeResult("permission_denied", "Agent chat is disabled")
    key = (prefix, agent, session_id)
    stripe = ctx.model_changes.stripe(key)
    with stripe.lock:
        stripe.prune(ctx.deps.monotonic())
        change = stripe.changes.get(key)
        if change is not None:
            _advance(ctx, key, stripe, change)
        return _status(ctx, key, stripe, change)


def _status(
    ctx: WebContext, key: SessionKey, stripe: ModelChangeStripe, change: ModelChange | None
) -> ModelChangeResult:
    confirmed = _last_confirmed(ctx, key, stripe)
    if change is not None and change.outcome.code == "model_confirmed" and confirmed is None:
        return _result(None)
    return _result(change, confirmed)


def change_model(
    ctx: WebContext, key: SessionKey, model: str, token: str, request_id: str, replaces: str | None
) -> ModelChangeResult:
    stripe = ctx.model_changes.stripe(key)
    with stripe.lock:
        now = ctx.deps.monotonic()
        stripe.prune(now)
        if not _authorized(ctx, key[0], token):
            return ModelChangeResult(DENIED.code, DENIED.message)
        previous = stripe.changes.get(key)
        if previous is not None:
            _advance(ctx, key, stripe, previous)
            if previous.request_id == request_id:
                if previous.model != model or previous.replaces != replaces:
                    return ModelChangeResult(CONFLICT.code, CONFLICT.message)
                return _status(ctx, key, stripe, previous)
        refusal = stripe.claim(key, request_id, int(ctx.deps.clock().timestamp() * 1000))
        if refusal is not None:
            return ModelChangeResult(refusal.code, refusal.message)
        if (
            replaces is not None
            and (previous is None or previous.request_id != replaces or not previous.deferred)
        ) or (previous is not None and previous.pending and replaces is None):
            return ModelChangeResult(CONFLICT.code, CONFLICT.message)
        resolved = target(ctx, *key, bounded=True)
        live = resolved if isinstance(resolved, Outcome) else _live_target(resolved, key)
        if isinstance(live, Outcome):
            return ModelChangeResult(live.code, live.message)
        confirmed = _confirmed(stripe, key, live)
        if previous is not None and previous.deferred and previous.target != live:
            previous.finish(INVALIDATED, ctx.deps.monotonic())
            return _result(previous, confirmed)
        assert not isinstance(resolved, Outcome)
        change = ModelChange(live, model, now + DEFER_SECONDS, token, request_id, replaces)
        change.outcome = (
            CANCELLED
            if previous is not None and previous.deferred and model == confirmed
            else _submit(ctx, key, stripe, change, resolved)
        )
        if not change.pending:
            change.finish(change.outcome, ctx.deps.monotonic())
        stripe.changes[key] = change
        return _result(change, confirmed)


def cancel_model(
    ctx: WebContext, key: SessionKey, request_id: str, token: str
) -> ModelChangeResult:
    stripe = ctx.model_changes.stripe(key)
    with stripe.lock:
        if not _authorized(ctx, key[0], token):
            return ModelChangeResult(DENIED.code, DENIED.message)
        stripe.prune(ctx.deps.monotonic())
        change = stripe.changes.get(key)
        if change is None or change.request_id != request_id:
            return ModelChangeResult(CONFLICT.code, CONFLICT.message)
        _advance(ctx, key, stripe, change)
        if change.deferred:
            change.finish(CANCELLED, ctx.deps.monotonic())
        return _status(ctx, key, stripe, change)


def _advance_pending(ctx: WebContext, keys: list[SessionKey]) -> None:
    for key in keys:
        stripe = ctx.model_changes.stripe(key)
        if not stripe.lock.acquire(blocking=False):
            return  # A request won the stripe after the sweep; try again next wake.
        try:
            if change := stripe.changes.get(key):
                try:
                    _advance(ctx, key, stripe, change, retry=True)
                except Exception:
                    log.exception("Unable to observe pending model change")
        finally:
            stripe.lock.release()


async def run_model_changes(ctx: WebContext) -> None:
    """Keep the shared state source open and deliver without any browser lease."""
    subscriber = None
    # Ordinary sends can occupy the web thread pool while waiting on pane I/O.
    # Reserve bounded independent progress, with at most one task per stripe.
    limiter = CapacityLimiter(4)
    active: dict[int, asyncio.Task[None]] = {}
    try:
        async with asyncio.TaskGroup() as group:
            while True:
                ctx.model_changes.wake.clear()
                active = {index: task for index, task in active.items() if not task.done()}
                batches, contended = ctx.model_changes.pending(ctx.deps.monotonic())
                if not batches and not contended and not active:
                    if subscriber is not None:
                        ctx.hub.detach(subscriber)
                        subscriber = None
                    await ctx.model_changes.wake.wait()
                    continue
                if subscriber is None:
                    subscriber = ctx.hub.attach()
                for index, keys in batches.items():
                    if index not in active:
                        active[index] = group.create_task(
                            to_thread.run_sync(_advance_pending, ctx, keys, limiter=limiter)
                        )
                try:
                    async with asyncio.timeout(2):
                        await subscriber.wait()
                except TimeoutError:
                    pass
                subscriber.resolutions.clear()  # This subscription only needs snapshots.
    finally:
        if subscriber is not None:
            ctx.hub.detach(subscriber)


def send(ctx: WebContext, prefix: str, agent: str, session_id: str, text: str) -> Outcome:
    result = target(ctx, prefix, agent, session_id)
    if isinstance(result, Outcome):
        return result
    return send_to_target(result, session_id, text)


async def guarded_send(
    ctx: WebContext,
    prefix: str,
    agent: str,
    session_id: str,
    deliver: Callable[[], Outcome],
    *,
    limiter: CapacityLimiter | None = None,
) -> Outcome:
    """Run ``deliver`` in a thread of ``limiter`` once it is this message's turn.

    Messages to one session go one at a time, and an upload can take minutes, so
    a waiting message holds no thread. Finishes even if the caller is cancelled:
    a delivery in a thread cannot be stopped, and the next must not overtake it.
    """
    key = (prefix, agent, session_id)

    async def run() -> Outcome:
        sends = await to_thread.run_sync(_reserve, ctx, key)
        if isinstance(sends, Outcome):
            return sends
        try:
            async with sends.lock:
                return await to_thread.run_sync(deliver, limiter=limiter)
        finally:
            await to_thread.run_sync(_release, ctx, key, sends)

    return await asyncio.shield(asyncio.create_task(run()))


def _reserve(ctx: WebContext, key: SessionKey) -> OrdinarySends | Outcome:
    stripe = ctx.model_changes.stripe(key)
    with stripe.lock:
        previous = stripe.changes.get(key)
        if previous is not None:
            _advance(ctx, key, stripe, previous)
            if previous.pending:
                return previous.outcome
        # Reserve this session before releasing the stripe: uploads and pane I/O
        # must not stall other sessions or let a model change overtake this send.
        sends = stripe.sending.get(key)
        if sends is None:
            sends = stripe.sending[key] = OrdinarySends()
        sends.count += 1
        return sends


def _release(ctx: WebContext, key: SessionKey, sends: OrdinarySends) -> None:
    stripe = ctx.model_changes.stripe(key)
    with stripe.lock:
        sends.count -= 1
        if not sends.count:
            del stripe.sending[key]


def send_to_target(target: tuple[Config, Incus, str], session_id: str, text: str) -> Outcome:
    """Deliver to an already resolved owner with the usual error handling."""
    cfg, incus, owner = target
    try:
        return agent_input.send(cfg, incus, owner, session_id, text)
    except Exception:
        log.warning("Unable to deliver agent chat message")
        return Outcome("delivery_error", "Agent chat unavailable")
