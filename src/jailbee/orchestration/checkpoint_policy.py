"""Which checkpoint action applies to an agent, and whether it is still allowed.

Read from the live labels wherever something is about to happen.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from jailbee.orchestration import labels
from jailbee.orchestration.checkpoint_state import Reason

if TYPE_CHECKING:
    from collections.abc import Mapping

    from jailbee.config import Config
    from jailbee.orchestration.actions import ActionContext, Node


def child_action(ctx: ActionContext, config: Mapping[str, str]) -> str:
    value = config.get(labels.CHECKPOINT)
    if value in ("fresh", "compact", "none", "off"):
        return value
    grant = ctx.raw_grant()
    if grant is not None and grant.checkpoint_action is not None:
        return grant.checkpoint_action
    return ctx.cfg.orchestration_view().repo.checkpoint.action


def self_action(ctx: ActionContext) -> str:
    grant = ctx.raw_grant()
    if grant is not None and grant.checkpoint_self_action is not None:
        return grant.checkpoint_self_action
    return ctx.cfg.orchestration_view().repo.checkpoint.self_action


def action_now(
    ctx: ActionContext, node: Node, cfg: Config | None, *, self_target: bool = False
) -> str | None:
    """The action configured at this moment, from the live labels; None if that is unknown."""
    if cfg is None:
        return None
    try:
        raw = ctx.incus.config_get_checked(ctx.sender.full, labels.GRANT) or ""
        sender = replace(ctx.sender, config={**ctx.sender.config, labels.GRANT: raw})
        live = replace(ctx, cfg=cfg, sender=sender)
        if self_target:
            return self_action(live)
        override = ctx.incus.config_get_checked(node.full, labels.CHECKPOINT) or ""
        return child_action(live, {labels.CHECKPOINT: override})
    except Exception:
        return None


def compact_command(cfg: Config, agent: str) -> str | None:
    """Only a supported agent definition may supply the pane command."""
    definition = cfg.claude if agent == "claude" else cfg.agents.get(agent)
    return definition.compact_command if definition is not None else None


def live_restart_context(ctx: ActionContext, *, self_target: bool = False) -> ActionContext | None:
    """The live grant if it allows a restart; an unreadable grant allows nothing."""
    try:
        return read_restart_context(ctx, self_target=self_target)
    except Exception:
        return None


def read_restart_context(ctx: ActionContext, *, self_target: bool = False) -> ActionContext | None:
    """Use the current label, clamped to the repo's cap, not the inventory grant."""
    if ctx.incus.config_get_checked(ctx.sender.full, "volatile.uuid") != ctx.sender.key:
        return None
    if self_target and ctx.incus.config_get_checked(ctx.sender.full, labels.SPAWNED_BY):
        return None
    raw = ctx.incus.config_get_checked(ctx.sender.full, labels.GRANT)
    sender = replace(ctx.sender, config={**ctx.sender.config, labels.GRANT: raw or ""})
    live = replace(ctx, sender=sender)
    grant = live.grant()
    return live if grant is not None and "restart" in grant.operations else None


def child_refusal(ctx: ActionContext, child: Node) -> Reason | None:
    """Why this child must not be acted on: another owner, finished, or about to go."""

    def read(key: str) -> str:
        return ctx.incus.config_get_checked(child.full, key) or ""

    if read("volatile.uuid") != child.key or read(labels.SPAWNED_BY) != ctx.sender.full:
        return Reason.OWNER_CHANGED
    state = {key: read(key) for key in (labels.STATE, labels.DONE_SHA, labels.LAST_IMPORT)}
    if labels.is_finished(state) or read(labels.PENDING_DESTROY):
        return Reason.FINISHED
    return None
