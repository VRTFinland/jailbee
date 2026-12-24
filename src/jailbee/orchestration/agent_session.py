"""Relaunch only the prompted agent, without container or service startup."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from jailbee import autostart, initial_prompt, lifecycle, tmux
from jailbee.agents import primary_agent
from jailbee.orchestration import agent_watch
from jailbee.orchestration.labels import child_env

if TYPE_CHECKING:
    from collections.abc import Callable

    from jailbee.config import Config
    from jailbee.incus import Incus
    from jailbee.orchestration.runner import Runner


class NotReadyError(RuntimeError):
    """The agent changed at the last check; nothing was closed, so it can be tried again."""


def relaunch(
    cfg: Config,
    incus: Incus,
    child: str,
    prompt: str,
    *,
    runner: Runner | None,
    old_agent: str,
    resume: str | None = None,
    idle_evidence: agent_watch.RestartIdleEvidence | None = None,
    checkpoint_session: str | None = None,
    still_offered: Callable[[], str | None] | None = None,
) -> None:
    """Replace one agent window using the same prompt wrapper as a boot.

    `still_offered` is the last check before the old agent is closed: a reason it
    returns stops the relaunch.
    """
    target = "claude" if runner is not None else primary_agent(cfg).name
    steps = autostart.agent_autostart_steps(
        cfg,
        initial_prompt=True,
        extra_env=child_env(cfg, incus, child),
        runner=runner,
        default_runner=cfg.orchestration_view().default_runner,
        resume=resume,
    )
    step = next(s for s in steps if s.name == target)
    repo_dir = lifecycle.container_repo_dir(cfg, incus, child)
    env, cwd, timeout = autostart._step_invocation(cfg, step, repo_dir)
    # Stop the old wrapper before resetting its runtime/exit files: it must not
    # write a late exit status into the new session's monitoring state.
    if idle_evidence is not None:
        status = agent_watch.probe(incus, child, uid=cfg.container_user.uid, background=True)
        evidence = agent_watch.restart_idle_evidence(cfg, child, status, now=datetime.now(UTC))
        if evidence != idle_evidence:
            raise NotReadyError(
                "agent idle evidence changed before relaunch; refusing to interrupt work"
            )
    if checkpoint_session is not None:
        from jailbee.agent_input import live_sessions

        sessions = live_sessions(cfg, incus, child)
        if len(sessions) != 1 or sessions[0].session_id != checkpoint_session:
            raise RuntimeError("checkpoint session changed before relaunch")
    if still_offered is not None and (reason := still_offered()) is not None:
        raise NotReadyError(reason)
    tmux.kill_window(incus, child, tmux.window_for(old_agent), checked=True)
    if target != old_agent:
        tmux.kill_window(incus, child, tmux.window_for(step.name), checked=True)
    tmux.ensure_session(incus, child, start_dir=repo_dir)
    initial_prompt.write_prompt(
        incus, child, prompt, uid=cfg.container_user.uid, gid=cfg.container_user.gid
    )
    tmux.launch_step(
        incus,
        child,
        name=step.name,
        command=step.run,
        env=env,
        cwd=cwd,
        background=True,
        timeout=timeout,
    )
