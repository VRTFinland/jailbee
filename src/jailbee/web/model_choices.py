"""Picker options for the runner attributed to a live agent process."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from pydantic import BaseModel

from jailbee import agent_input
from jailbee.agent_input import Outcome
from jailbee.config.models_litellm import TIERS
from jailbee.incus import IncusError
from jailbee.litellm_render import tier_alias
from jailbee.web import chat

if TYPE_CHECKING:
    from jailbee.web.context import WebContext


class ModelChoice(BaseModel):
    tier: str
    model: str
    label: str | None = None


def choices_for(ctx: WebContext, prefix: str, agent: str, session_id: str) -> list[ModelChoice]:
    resolved = chat.target(ctx, prefix, agent, session_id)
    if isinstance(resolved, Outcome):
        return []
    cfg, incus, owner = resolved
    try:
        matches = [
            session
            for session in agent_input.live_sessions(cfg, incus, owner)
            if session.session_id == session_id and session.agent == agent
        ]
    except (agent_input.ContainerNotRunningError, OSError, IncusError):
        return []
    if len(matches) != 1:
        return []
    session = matches[0]
    if session.runner == "claude":
        return [ModelChoice(tier=tier, model=tier) for tier in TIERS]
    if session.runner != "claude-jb" or session.profile is None:
        return []
    view = cfg.litellm_view()
    profile = view.config.effective_profiles().get(session.profile) if view.config.enabled else None
    if profile is None:
        return []
    routes = view.config.effective_routes()
    choices = []
    for tier, name in profile.tiers.items():
        model = tier_alias(view.scope, profile.name, tier)
        route = routes[name].model
        label = route.rpartition("/")[2]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:@-]{0,127}", label) or "://" in route:
            label = ""
        choices.append(ModelChoice(tier=tier, model=model, label=label or None))
    return choices
