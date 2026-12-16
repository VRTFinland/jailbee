"""Resolve and deliver web chat through the shared agent input boundary."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from jailbee import agent_input
from jailbee.agent_input import Outcome
from jailbee.config import load_repo_config
from jailbee.incus import Incus
from jailbee.web.protocol import ChatAvailability

if TYPE_CHECKING:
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


def change_model(ctx: WebContext, prefix: str, agent: str, session_id: str) -> Outcome:
    status = availability(ctx, prefix, agent, session_id)
    if not status.available:
        return Outcome(status.code, status.message)
    # Foreground process identity does not prove that the terminal editor is
    # empty and writable. The pane lock does not serialize terminal keystrokes.
    return Outcome(
        "model_unavailable",
        "Cannot verify that the prompt is ready. Change the model in the terminal.",
    )


def send(ctx: WebContext, prefix: str, agent: str, session_id: str, text: str) -> Outcome:
    result = target(ctx, prefix, agent, session_id)
    if isinstance(result, Outcome):
        return result
    return send_to_target(result, session_id, text)


def send_to_target(target: tuple[Config, Incus, str], session_id: str, text: str) -> Outcome:
    """Deliver to an already resolved owner with the usual error handling."""
    cfg, incus, owner = target
    try:
        return agent_input.send(cfg, incus, owner, session_id, text)
    except Exception:
        log.warning("Unable to deliver agent chat message")
        return Outcome("delivery_error", "Agent chat unavailable")
