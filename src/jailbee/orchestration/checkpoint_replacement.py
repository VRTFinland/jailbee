"""Whether a `fresh` restart that a broker crash cut short has replaced the agent."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Literal

from jailbee import agent_input, tmux
from jailbee.agents import primary_agent
from jailbee.orchestration import agent_watch, labels

if TYPE_CHECKING:
    from jailbee.orchestration.checkpoint_actions import PendingAction
    from jailbee.orchestration.checkpoint_series import Party


log = logging.getLogger(__name__)

type Agent = Literal["old", "replaced", "none", "unknown"]


def agent_now(party: Party, pending: PendingAction) -> Agent:
    """Which agent runs now: only `old` may be restarted, and only `none` is known to be gone."""
    ctx, node, intent = party.ctx, party.node, pending.intent
    if intent is None:
        return "unknown"
    try:
        sessions = agent_input.live_sessions(ctx.cfg, ctx.incus, node.full)
        if any((s.pid, s.proc_start) == intent.process for s in sessions):
            return "old"
        if party.self_target:
            # Its new session was named in advance. Any other one is somebody else's.
            planned = any(s.session_id == pending.replacement for s in sessions)
            return "replaced" if planned else "unknown"
        status = agent_watch.probe(ctx.incus, node.full, uid=ctx.cfg.container_user.uid)
        if status is None:
            return "unknown"
        if status.alive:
            same = (status.pid, status.proc_start) == intent.process
            return "old" if same else "replaced"
        # A window without a recorded agent may still be starting one.
        agent = "claude" if node.config.get(labels.RUNNER) else primary_agent(ctx.cfg).name
        window = tmux.window_for(agent or "claude")
        if sessions or tmux.has_window(ctx.incus, node.full, window):
            return "unknown"
        return "none"
    except Exception:
        log.warning("Could not tell which agent runs in %s", node.full, exc_info=True)
        return "unknown"
