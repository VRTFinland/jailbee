"""Resolve and deliver web chat through the shared agent input boundary."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from jailbee import agent_input
from jailbee.accounts.adapters.base import get_adapter
from jailbee.agent_input import Outcome
from jailbee.config import load_repo_config
from jailbee.incus import Incus, IncusError
from jailbee.web.model_changes import (
    CONFIRM_SECONDS,
    IDLE,
    UNVERIFIED,
    WAITING,
    ModelChange,
    ModelChangeResult,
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
    ctx: WebContext, prefix: str, agent: str, session_id: str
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
    return cfg, (ctx.deps.incus_factory or Incus)(), owner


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


def _current(ctx: WebContext, key: tuple[str, str, str], change: ModelChange) -> ModelChangeResult:
    if change.outcome != WAITING:
        return ModelChangeResult(change.outcome.code, change.outcome.message, change.model)
    if ctx.deps.monotonic() >= change.deadline:
        change.outcome = UNVERIFIED
    else:
        resolved = target(ctx, *key)
        if isinstance(resolved, Outcome):
            change.outcome = resolved
        else:
            cfg, incus, owner = resolved
            try:
                live = agent_input.live_sessions(cfg, incus, owner)
            except agent_input.ContainerNotRunningError:
                live = []
            except (OSError, IncusError):
                return ModelChangeResult(WAITING.code, WAITING.message, change.model)
            matches = [s for s in live if s.session_id == key[2]]
            if (
                owner != change.owner
                or len(matches) != 1
                or (matches[0].pid, matches[0].proc_start) != change.process
            ):
                change.outcome = Outcome("model_invalidated", "The live agent session changed.")
            elif evidence := receipt(change.baseline, key[2], change.model):
                change.outcome = evidence
    return ModelChangeResult(change.outcome.code, change.outcome.message, change.model)


def model_status(ctx: WebContext, prefix: str, agent: str, session_id: str) -> ModelChangeResult:
    if not ctx.deps.agent_chat:
        return ModelChangeResult("permission_denied", "Agent chat is disabled")
    key = (prefix, agent, session_id)
    stripe = ctx.model_changes.stripe(key)
    with stripe.lock:
        stripe.prune(ctx.deps.monotonic())
        change = stripe.changes.get(key)
        return _current(ctx, key, change) if change else ModelChangeResult(IDLE.code, IDLE.message)


def change_model(
    ctx: WebContext,
    prefix: str,
    agent: str,
    session_id: str,
    model: str,
    *,
    authorize: Callable[[], bool],
) -> ModelChangeResult:
    key = (prefix, agent, session_id)
    stripe = ctx.model_changes.stripe(key)
    with stripe.lock:
        stripe.prune(ctx.deps.monotonic())
        if not authorize():
            return ModelChangeResult("permission_denied", "Agent chat is disabled")
        previous = stripe.changes.get(key)
        if previous is not None and _current(ctx, key, previous).code == WAITING.code:
            return ModelChangeResult(WAITING.code, WAITING.message, previous.model)
        resolved = target(ctx, *key)
        if isinstance(resolved, Outcome):
            return ModelChangeResult(resolved.code, resolved.message)
        cfg, incus, owner = resolved
        try:
            matches = [
                s
                for s in agent_input.live_sessions(cfg, incus, owner)
                if s.session_id == session_id and s.agent == agent
            ]
        except agent_input.ContainerNotRunningError:
            return ModelChangeResult("container_not_running", "Container not running")
        except (OSError, IncusError):
            return ModelChangeResult("delivery_error", "Agent chat unavailable")
        if len(matches) != 1:
            return ModelChangeResult("no_live_session", "No live session")
        session = matches[0]
        process = (session.pid, session.proc_start)
        change = ModelChange(owner, process, model, 0)
        submission_started = False

        def before_submit() -> Outcome | None:
            nonlocal submission_started
            adapter = get_adapter(agent)
            paths = adapter.locate_activity(adapter.config_home(cfg), session)
            change.baseline = baseline_for(paths.transcript if paths else None)
            if not authorize():
                return Outcome("permission_denied", "Agent chat is unavailable to this device")
            current = target(ctx, *key)
            if isinstance(current, Outcome):
                return current
            if current[2] != owner or current[0].repo_root != cfg.repo_root:
                return Outcome("no_live_session", "No live session")
            submission_started = True
            return None

        delivered = agent_input.send(
            cfg,
            incus,
            owner,
            session_id,
            f"/model {model}",
            before_submit=before_submit,
            expected_process=process,
        )
        if delivered.code != "delivered" and not (
            submission_started and delivered.code == "delivery_error"
        ):
            return ModelChangeResult(delivered.code, delivered.message)
        change.deadline = ctx.deps.monotonic() + CONFIRM_SECONDS
        stripe.changes[key] = change
        return ModelChangeResult(WAITING.code, WAITING.message, model)


def send(ctx: WebContext, prefix: str, agent: str, session_id: str, text: str) -> Outcome:
    result = target(ctx, prefix, agent, session_id)
    if isinstance(result, Outcome):
        return result
    return send_to_target(result, session_id, text)


def guarded_send(
    ctx: WebContext, prefix: str, agent: str, session_id: str, deliver: Callable[[], Outcome]
) -> Outcome:
    key = (prefix, agent, session_id)
    stripe = ctx.model_changes.stripe(key)
    with stripe.lock:
        previous = stripe.changes.get(key)
        if previous is not None and _current(ctx, key, previous).code == WAITING.code:
            return WAITING
        return deliver()


def send_to_target(target: tuple[Config, Incus, str], session_id: str, text: str) -> Outcome:
    """Deliver to an already resolved owner with the usual error handling."""
    cfg, incus, owner = target
    try:
        return agent_input.send(cfg, incus, owner, session_id, text)
    except Exception:
        log.warning("Unable to deliver agent chat message")
        return Outcome("delivery_error", "Agent chat unavailable")
