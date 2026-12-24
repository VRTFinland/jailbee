"""Relaunch only the prompted agent, without container or service startup."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from jailbee import agent_input, autostart, initial_prompt, lifecycle, tmux
from jailbee.agents import primary_agent
from jailbee.orchestration import agent_watch
from jailbee.orchestration.labels import child_env

if TYPE_CHECKING:
    from collections.abc import Callable

    from jailbee.config import Config
    from jailbee.incus import Incus
    from jailbee.orchestration.runner import Runner


class NotReadyError(RuntimeError):
    """Nothing was closed: the old agent still runs, so the relaunch can be tried again."""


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
    returns stops the relaunch. With `checkpoint_session` the pane lock is held from
    the last checks to the kill, so that no message is typed into a closing agent.
    Whatever fails before the kill raises `NotReadyError`.
    """
    target = "claude" if runner is not None else primary_agent(cfg).name
    closing = False
    try:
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
        with (
            agent_input.hold_session(cfg, incus, child, checkpoint_session)
            if checkpoint_session is not None
            else nullcontext()
        ) as pane:
            _check_unchanged(cfg, incus, child, idle_evidence, checkpoint_session)
            if pane is not None:
                if (blocked := agent_input.input_blocked(incus, child, pane)) is not None:
                    raise NotReadyError(blocked.message)
            if still_offered is not None and (reason := still_offered()) is not None:
                raise NotReadyError(reason)
            # Stop the old wrapper before resetting its runtime/exit files: it must not
            # write a late exit status into the new session's monitoring state.
            closing = True
            if checkpoint_session is not None:
                # The caller bounds each look into the container. From here on a call cut
                # short could leave the child without an agent, so the limit is generous.
                incus = agent_input.for_replacement(incus)
            tmux.kill_window(incus, child, tmux.window_for(old_agent), checked=True)
    except NotReadyError:
        raise
    except BlockingIOError as exc:
        raise NotReadyError("another turn is being submitted") from exc
    except Exception as exc:
        if closing:
            raise
        raise NotReadyError(str(exc)) from exc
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


def _check_unchanged(
    cfg: Config,
    incus: Incus,
    child: str,
    idle_evidence: agent_watch.RestartIdleEvidence | None,
    checkpoint_session: str | None,
) -> None:
    if idle_evidence is not None:
        status = agent_watch.probe(incus, child, uid=cfg.container_user.uid, background=True)
        evidence = agent_watch.restart_idle_evidence(cfg, child, status, now=datetime.now(UTC))
        if evidence != idle_evidence:
            raise NotReadyError(
                "agent idle evidence changed before relaunch; refusing to interrupt work"
            )
    if checkpoint_session is not None:
        sessions = agent_input.live_sessions(cfg, incus, child)
        if len(sessions) != 1 or sessions[0].session_id != checkpoint_session:
            raise NotReadyError("checkpoint session changed before relaunch")
