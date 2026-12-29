"""Autostart orchestration: run a trigger's stages inside a container.

A *stage* owns the container-scoped side effects — the network profile and
the optional mounts — for as long as its chains run. Chains inside a stage
run in parallel; steps inside a chain run in order. A flat step list is
normalized by ``autostart_plan.normalize_stages`` into one implicit
single-chain stage with no network switch and no mounts.

``background: True`` runs a step in a detached tmux window and returns
immediately. A sync step blocks until it exits — a single-chain stage waits
on ``tmux wait-for`` (``tmux.run_step``), a multi-chain stage polls its
sentinels (``tmux.poll_steps``), because one wait-for channel cannot serve
several steps at once.
"""

from __future__ import annotations

import logging
import os
import signal
import time
from contextlib import contextmanager
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Literal, NamedTuple

from jailbee import tmux
from jailbee.autostart_plan import AGENTS_STAGE as AGENTS_STAGE
from jailbee.autostart_plan import AutostartPlan as AutostartPlan
from jailbee.autostart_plan import AutostartTrigger as AutostartTrigger
from jailbee.autostart_plan import plan_autostart as plan_autostart
from jailbee.config import AutostartChain, AutostartStage, AutostartStep, Config
from jailbee.incus import Incus
from jailbee.mounts import add_optional_mount, is_attached, remove_optional_mount
from jailbee.tmux import TmuxStepError
from jailbee.tui import error_plain, info, success, warn

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from types import FrameType

    from jailbee.background import AutostartJob
    from jailbee.orchestration.runner import Runner

log = logging.getLogger(__name__)

# How long the multi-chain driver waits between sentinel sweeps. One
# `incus exec` covers every in-flight step, so this is the whole polling
# cost of a stage, however many chains it runs.
_POLL_INTERVAL_SEC = 0.5

# rc → short human-readable cause. Anything else falls back to "exit code N".
_EXIT_HINTS: dict[int, str] = {
    126: "command not executable",
    127: "command not found",
    130: "interrupted (SIGINT)",
    137: "killed (SIGKILL / out of memory?)",
    143: "terminated (SIGTERM)",
}


class _StepTimeout(NamedTuple):
    limit: int
    elapsed: float

    def describe(self) -> str:
        return (
            f"timed out after {self.elapsed:.1f}s (limit: {self.limit}s). "
            "Raise `autostart.step_timeout` or the step's `timeout`"
        )


class AutostartStepError(RuntimeError):
    """An autostart step failed. Renders to a user-facing message that
    names the container and step and points at ``jailbee tmux`` for inspection,
    so CLI callers don't need to render a Python traceback for what is
    almost always a config / script issue inside the container.

    Subclasses ``RuntimeError`` so existing ``except RuntimeError`` /
    ``pytest.raises(RuntimeError)`` paths keep working.
    """

    def __init__(
        self,
        *,
        container: str,
        step_name: str,
        reason: str,
        exit_code: int | None = None,
        original: BaseException | None = None,
        timeout: _StepTimeout | None = None,
    ) -> None:
        self.timeout = timeout
        self.container = container
        self.step_name = step_name
        self.reason = reason
        self.exit_code = exit_code
        self.original = original
        super().__init__(self._render())

    def _render(self) -> str:
        if self.reason == "exit":
            hint = _EXIT_HINTS.get(self.exit_code or -1)
            cause = f"{hint} (exit {self.exit_code})" if hint else f"exit code {self.exit_code}"
        elif self.reason == "timeout":
            cause = self.timeout.describe() if self.timeout is not None else "timed out"
        elif self.reason == "died_early":
            cause = "exited immediately after launch"
        elif self.reason == "crashed":
            cause = "tmux session lost — exit code unknown"
        else:
            cause = self.reason
        return (
            f"Autostart step '{self.step_name}' failed in '{self.container}': {cause}.\n"
            f"  Inspect the failed window:  jailbee tmux {self.container}"
        )


class AutostartCancelledError(Exception):
    """A detached autostart run was asked to stop — `jailbee autostart cancel`.

    Deliberately an ordinary `Exception` rather than `SystemExit`: on its way
    out it must be caught by the worker's `except Exception`, which marks the
    job row failed carrying this message, so a cancelled run never looks
    in-flight afterwards. It still passes through
    `_run_chains_in_parallel`'s `except BaseException` first, which interrupts
    the steps in flight before the stage unwinds.
    """

    def __init__(self, *, container: str, signum: int) -> None:
        self.container = container
        self.signum = signum
        super().__init__(f"Autostart run for '{container}' cancelled (signal {signum}).")


@contextmanager
def _cancel_on_sigterm(container: str) -> Iterator[None]:
    """Turn SIGTERM into :class:`AutostartCancelledError` for the duration of a run.

    `jailbee autostart cancel` signals the supervisor, and SIGTERM's default
    action terminates the process without unwinding: `run_stage`'s ``finally``
    (unmount, compare-and-swap network restore) and `run_detached`'s (clearing
    ``user.jailbee.autostart_in_progress``) would both be skipped, leaving
    optional mounts attached and the container on the stage's network mode.
    Raising instead makes cancellation take the same route a failing stage
    already takes.

    Installed here rather than in `cli._autostart_worker` so it covers both
    processes that ever run detached stages — the spawned supervisor and the
    background worker finishing its own continuation in-process.

    **One-shot.** The handler puts the previous handling back before it
    raises, so the unwind it starts cannot itself be cancelled: that unwind —
    interrupting the step, unmounting, restoring the network, clearing the
    flag — runs inside ``finally`` blocks, where a second raise would skip
    exactly the cleanup the first signal exists to perform. A caller who
    really wants the process gone signals again and gets SIGTERM's default.

    The previous handler is also restored on the way out, because on the
    in-process path the worker has more to do afterwards (it marks its row and
    exits) and must not keep a handler that raises into unrelated code. Both
    the install and the ``yield`` sit inside that ``finally``'s ``try``, so a
    signal arriving in the instant between them cannot escape leaving a
    raising handler behind.

    A handler can only be installed from the main thread. Nothing calls this
    off one today; should something start to, `signal.signal` raises
    ``ValueError`` and the run continues with SIGTERM's default handling —
    losing clean cancellation is not a reason to fail the run itself.
    """
    # Read rather than taken from `signal.signal`'s return value: the handler
    # closes over it, and it has to be bound before the handler can possibly
    # run — which is the moment the install returns.
    previous = signal.getsignal(signal.SIGTERM)

    def handler(signum: int, frame: FrameType | None) -> None:
        signal.signal(signal.SIGTERM, previous)
        raise AutostartCancelledError(container=container, signum=signum)

    installed = False
    try:
        try:
            signal.signal(signal.SIGTERM, handler)
            installed = True
        except ValueError:
            pass  # not the main thread — SIGTERM keeps its default handling
        yield
    finally:
        if installed:
            signal.signal(signal.SIGTERM, previous)


def has_graphical_session() -> bool:
    """Return True if the host has a Wayland or X display set."""
    return bool(os.environ.get("WAYLAND_DISPLAY")) or bool(
        os.environ.get("DISPLAY"),
    )


def _github_token(cfg: Config) -> str | None:
    """The stripped GitHub token that applies to this repo, or None.

    None when github.enabled is false, no token applies
    (``GithubConfig.token_for`` returns None), or the token is empty after
    strip (validate_runtime would have flagged this; defensive guard).
    """
    if not cfg.github.enabled:
        return None
    secret = cfg.github.token_for(cfg.container_prefix)
    if secret is None:
        return None
    return secret.get_secret_value().strip() or None


_GITHUB_PROFILE = "/etc/profile.d/jailbee-github.sh"

# The token arrives on stdin, never in argv (visible in the host's `ps`).
# /etc/profile.d/ requires root, and the dev user has passwordless sudo baked
# into the golden image (provision/install.sh:74-77).
_WRITE_GITHUB_PROFILE = (
    "IFS= read -r token && "
    f"printf 'export GH_TOKEN=%s\\n' \"$token\" | sudo tee {_GITHUB_PROFILE} > /dev/null "
    f"&& sudo chmod 0644 {_GITHUB_PROFILE}"
)
_REMOVE_GITHUB_PROFILE = f"rm -f {_GITHUB_PROFILE}"


def inject_github_token(
    cfg: Config,
    incus: Incus,
    container: str,
    *,
    mirror_endpoint: tuple[str, int] | None = None,
) -> None:
    """Write /etc/profile.d/jailbee-github.sh into ``container`` when the github
    integration applies; remove it otherwise.

    GH_TOKEN is auto-enabled *infrastructure*, not one of the user's
    configured autostart commands — like the Claude install, it must land
    regardless of ``--no-autostart`` so `gh` works in every container. It is
    therefore injected outside ``run_autostart`` and BEFORE the user's
    on_start steps: each step runs in a fresh ``bash -lc`` login shell that
    sources /etc/profile.d, so writing the file first makes GH_TOKEN visible
    to any step that calls `gh`.

    Re-run on every boot path (`jailbee new`, `jailbee start`/`restart`, `jailbee apply`)
    so a rotated PAT in config is picked up. When github.enabled is off or no
    token applies to this container's prefix, the file is removed instead, so
    a token taken out of config does not linger in the container.

    ``mirror_endpoint`` is accepted for call-site symmetry with the other
    boot-path helpers but is not forwarded: the token step declares no
    ``network``, so there is no profile round-trip whose /etc/hosts pin
    would need re-writing. Switching the profile is a *stage's* job now
    (see ``run_stage``), and this step is not part of a stage.
    """
    token = _github_token(cfg)
    # A root `incus exec`, not a tmux step: this must not create the tmux
    # session. Window 0 is a non-login shell that inherits the *server's*
    # environment, and the server is started by whichever `ensure_session`
    # runs first (`agents.ensure_agents` on `jailbee new`) — if the file does
    # not exist yet by then, window 0 never sees GH_TOKEN. Callers therefore
    # invoke this before anything that creates the session.
    if token is None:
        # A removed or disabled token must not outlive its config entry.
        incus.exec(container, ["bash", "-c", _REMOVE_GITHUB_PROFILE])
        return
    incus.exec_with_input(container, ["bash", "-c", _WRITE_GITHUB_PROFILE], token + "\n")


def litellm_autostart_on(cfg: Config) -> bool:
    """Whether this repo's containers run Claude through `claude-jb` (`litellm.autostart`)."""
    litellm = cfg.litellm_view().config
    return litellm.enabled and litellm.autostart


def claude_jb_command(command: str) -> str | None:
    """`command` with its leading `claude` swapped for `claude-jb`, or None.

    Only when the first word is `claude` or a path to it: flags are kept, and a
    command that starts with anything else (`env X=1 claude`, a wrapper script)
    is not guessed at. Shared by the autostart window and `jailbee pr`, so the
    two always agree on what "run Claude through the proxy" means.
    """
    first, _, rest = command.strip().partition(" ")
    if PurePosixPath(first).name != "claude":
        return None
    return f"claude-jb {rest}".rstrip()


def _agent_command(cfg: Config, name: str, command: str) -> str:
    """`claude-jb` in place of `claude` when this repo's `litellm.autostart` is on.

    Only the Claude agent, only with LiteLLM enabled, and only when the first
    word is `claude` or a path to it (see `claude_jb_command`): a command that
    starts with anything else is left exactly as configured. The profile comes
    from `claude-jb`'s own selection (spec §6.1). `install_check` keeps probing
    `claude`: `claude-jb` is in the golden image, not installed per agent.
    """
    if name != "claude" or not litellm_autostart_on(cfg):
        return command
    return claude_jb_command(command) or command


def effective_runner(
    cfg: Config, runner: Runner | None, default_runner: Runner | None, *, warn: bool = True
) -> Runner | None:
    """The runner a container's Claude window is launched with, or None (legacy path).

    The container's own ``runner`` label wins; else the repo's ``default_runner``,
    unless it is on `claude-jb` while `litellm.enabled` is off (warning, ignored).
    Autostart, "open a new agent window" and the dashboard card all resolve
    through this one function, so they name the same agent. ``warn=False`` is for
    callers that only display the answer (the dashboard's gather loop).
    """
    if runner is not None:
        return runner
    if default_runner is None:
        return None
    if default_runner.agent == "claude-jb" and not cfg.litellm_view().config.enabled:
        if warn:
            log.warning(
                "default runner %s not applied: litellm is not enabled, "
                "so `claude-jb` has no proxy to use",
                default_runner.describe(),
            )
        return None
    return default_runner


def agent_autostart_steps(
    cfg: Config,
    *,
    initial_prompt: bool = False,
    extra_env: Mapping[str, str] | None = None,
    runner: Runner | None = None,
    default_runner: Runner | None = None,
    resume: str | None = None,
    launch: str | None = None,
) -> list[AutostartStep]:
    """One backgrounded tmux window per agent with `autostart`.

    ``launch`` names one agent that gets a step whether or not it has `autostart`
    (the dashboard's "open a new agent window"); its command is resolved exactly
    as at autostart.

    Appended (not prepended) to on_start so user steps finish first, and
    ordered with `claude` last (see `agents.enabled_agent_specs`) because
    `_attach_tmux` selects the *last* one of these by name
    (`tmux.select_window`) when it first lands you in the session — not
    because tmux itself would otherwise focus the most-recently-created
    window. That pick applies to the first attach only; after that the
    window the user was last on wins (`tmux.landing_window`).

    Each step's network is left unset (`None`): the agent's egress hosts
    are already folded into `effective_egress_allow()` when the agent is
    enabled (see `agents.enabled_agent_specs`), so the container's current
    network mode is already the right one.

    `continue_on_error` is True: an agent is an optional integration, so a
    launch failure (binary never installed) degrades to a warning instead of
    failing the whole `jailbee new`.

    An agent whose `command` is empty after stripping is skipped rather than
    emitted as a step: `run=f"exec {spec.command}"` would otherwise produce
    a bare `exec ` that fails opaquely in the tmux window.
    `validate_runtime` already reports `enabled=true` with an empty command
    as a config issue; this is defense-in-depth, not the primary check.

    The agent's `env` is copied onto the step, so `agents.<name>.env` reaches
    the launched binary via tmux's `-e` flags. `_apply_step` layers it over
    `autostart.env`, so a per-agent key wins over the global one. It is the
    same mapping the install/update step gets (see `agents._ensure_one`), which
    is why Claude's `JAILBEE_CLAUDE_AUTO_UPDATE` flag needs no separate wiring.

    With `litellm.autostart` on, the Claude step runs `claude-jb` — see
    `_agent_command`.

    With ``initial_prompt=True`` (a prompt file is waiting in the container, see
    `initial_prompt`), the primary agent (`agents.primary_agent`) is launched
    even when its own `autostart` is off, through `initial_prompt.prompted_run`:
    the step consumes the prompt file once and appends the agent's `prompt_args`.
    The step's `run` never carries the prompt text, and the command keeps its
    configured flags. Other agents launch as usual. A primary without
    `prompt_args` gets its plain command.

    ``extra_env`` is put on every agent step beneath the agent's own `env`, so
    an `agents.<name>.env` key wins over the same key here.

    With a ``runner`` (an orchestration child, see `orchestration.runner`) the
    prompted agent is `claude` whatever the primary is, and its command is the
    configured one rewritten by `runner_command` — the runner's flags are on
    the window whether or not a prompt is pending, and the `litellm.autostart`
    swap does not apply. A command `runner_command` refuses falls back to the
    configured one with a warning (validation already refused it).

    ``default_runner`` is the repo's default (`agents.default_runner`) and applies
    to a container with no ``runner`` label: it rewrites the Claude command the
    same way, but does not change which agent is the prompted primary. Order:
    runner label, then ``default_runner``, then the `litellm.autostart` path.
    A ``default_runner`` on `claude-jb` while `litellm.enabled` is off is not
    applied (warning, legacy path): the repo-committed key cannot make a host
    without the proxy autostart a failing window.
    """
    from jailbee.agents import enabled_agent_specs, primary_agent
    from jailbee.initial_prompt import CONSUMED_PATH, PROMPT_ENV, prompted_run

    primary: str | None = None
    if initial_prompt:
        primary = "claude" if runner is not None else primary_agent(cfg).name
    steps: list[AutostartStep] = []
    effective = effective_runner(cfg, runner, default_runner)
    for spec in enabled_agent_specs(cfg):
        is_primary = spec.name == primary
        if not (spec.autostart or is_primary or spec.name == launch) or not spec.command.strip():
            continue
        command = _agent_command(cfg, spec.name, spec.command)
        if effective is not None and spec.name == "claude":
            from jailbee.orchestration.runner import runner_command

            rewritten = runner_command(spec.command, effective)
            if rewritten is None:
                log.warning(
                    "runner %s not applied: agents.claude.command %r is not a claude command",
                    effective.describe(),
                    spec.command,
                )
            else:
                command = rewritten
        if spec.name == "claude":
            from jailbee.claude_plugin import with_settings

            command = with_settings(command)
        env = {**(extra_env or {}), **dict(spec.env)}
        prompt_args = cfg.agents[spec.name].prompt_args if is_primary else None
        if is_primary and prompt_args:
            resume_words = ""
            if resume:
                from jailbee.accounts.adapters.base import get_adapter
                from jailbee.orchestration.labels import valid_session_id

                try:
                    resume_words = (
                        get_adapter(spec.name).resume_args(resume)
                        if valid_session_id(resume)
                        else None
                    ) or ""
                except KeyError:
                    pass
                if not resume_words:
                    log.warning("agent %s cannot resume session %r", spec.name, resume)
            run = prompted_run(
                command,
                prompt_args,
                report_exit=(extra_env or {}).get("JAILBEE_ROLE") == "child",
                agent=spec.name,
                resume_args=resume_words,
            )
            env[PROMPT_ENV] = CONSUMED_PATH
        else:
            run = f"exec {command}"
        steps.append(
            AutostartStep(name=spec.name, run=run, background=True, continue_on_error=True, env=env)
        )
    return steps


def _on_start_agent_steps(
    cfg: Config, incus: Incus, container: str, trigger: AutostartTrigger, repo_dir: str
) -> tuple[list[AutostartStep], bool]:
    """The synthetic agent steps for `trigger` (only on_start has any), and
    whether an initial prompt is pending — the planner's ``agents_last``."""
    if trigger != AutostartTrigger.ON_START:
        return [], False
    from jailbee.initial_prompt import prompt_pending

    pending = prompt_pending(incus, container, uid=cfg.container_user.uid)
    from jailbee.agent_resume import boot_entries, restore_steps
    from jailbee.agents import primary_agent
    from jailbee.orchestration.labels import child_env, orchestrator_env
    from jailbee.orchestration.runner import read_resume, read_runner

    extra_env = {**child_env(cfg, incus, container), **orchestrator_env(cfg, incus, container)}
    runner = read_runner(incus, container)
    steps = agent_autostart_steps(
        cfg,
        initial_prompt=pending,
        extra_env=extra_env,
        runner=runner,
        default_runner=cfg.orchestration_view().default_runner,
        resume=read_resume(incus, container),
    )
    entries = boot_entries(
        cfg, incus, container, repo_dir, retain=cfg.autostart.resume_agent_sessions
    )
    if cfg.autostart.resume_agent_sessions:
        prompted = (
            ("claude" if runner is not None else primary_agent(cfg).name) if pending else None
        )
        steps = restore_steps(cfg, steps, entries, prompted=prompted, extra_env=extra_env)
    return steps, pending


def run_autostart(
    cfg: Config,
    incus: Incus,
    container: str,
    trigger: AutostartTrigger,
    repo_dir: str,
    *,
    mirror_endpoint: tuple[str, int] | None = None,
    override: Literal["wait", "no_wait"] | None = None,
    already_detached: bool = False,
    on_progress: Callable[[str, str, str], None] | None = None,
    skip_services: bool = False,
    skip_agents: bool = False,
) -> AutostartPlan:
    """Run this trigger's blocking stages and return the plan.

    The returned plan's ``detached`` list is what the caller hands to the
    supervisor; it is empty unless a stage is marked ``detach: true`` (or
    ``--no-wait`` was passed), so every existing caller keeps today's
    fully-blocking behaviour and can ignore the return value.

    ``mirror_endpoint=(ip, port)`` is forwarded to every transient
    ``switch_network`` call a stage triggers, so the strict-mode
    ``jailbee-registry-mirror.incus`` row in /etc/hosts survives an
    autostart-driven ``strict → loose → strict`` round-trip.
    """
    # The synthetic per-agent steps (empty when no agent has autostart on)
    # are the planner's to place — claude sorts last (`enabled_agent_specs`)
    # because `_attach_tmux` selects the last one of these by name when it
    # lands you in the session. The GitHub token is NOT written here: it's
    # infrastructure, not a user autostart command, so ``inject_github_token``
    # handles it independently of --no-autostart.
    # A pending initial prompt puts the agents after every stage, detached
    # ones included: the prompted agent starts working at once, and must not
    # do so in a container whose autostart has not finished.
    from jailbee.services.autostart import services_stage_wanted

    agent_steps, prompted = (
        ([], False)
        if skip_agents
        else _on_start_agent_steps(cfg, incus, container, trigger, repo_dir)
    )
    plan = plan_autostart(
        cfg.autostart,
        trigger,
        agent_steps=agent_steps,
        override=override,
        already_detached=already_detached,
        agents_last=prompted,
        services_stage=not skip_services
        and trigger == AutostartTrigger.ON_START
        and services_stage_wanted(cfg, incus, container),
    )
    if trigger == AutostartTrigger.ON_START and not skip_agents:
        from dataclasses import replace

        plan = replace(plan, agent_steps=list(agent_steps), agents_last=prompted)
    if not plan.blocking:
        return plan

    total = sum(len(s.all_chains()) for s in plan.blocking)
    info(f"Running {len(plan.blocking)} autostart stage(s), {total} chain(s) in {container}")

    # The loose-revert timer (see loose_revert.py) skips containers
    # carrying this flag, so a stage that swaps the network profile
    # mid-autostart doesn't race the auto-revert path. Cleared in
    # ``finally`` so a stage failure still releases the lock — but only
    # when nothing is left to run: with detached stages pending, the
    # supervisor owns the flag from here and re-stamps it with its own pid.
    #
    # "Pending" means *actually handed off*, which is why the hand-off is
    # recorded only once ``run_stages`` has returned: a blocking stage that
    # raises never reaches the hand-off — the exception propagates past every
    # caller's ``on_detach`` (`lifecycle.new_container`,
    # `cli._post_start_actions`), so no supervisor is ever spawned. Keeping
    # the flag then leaves the literal ``"1"`` behind with no owning process,
    # and `loose_revert.autostart_holds` honours that forever: the container
    # is exempt from TTL auto-revert for the rest of its life. That is the
    # hole in the unsafe direction the pid stamping exists to prevent.
    handed_off = False
    incus.config_set(container, "user.jailbee.autostart_in_progress", "1")
    try:
        run_stages(
            cfg,
            incus,
            container,
            plan.blocking,
            repo_dir,
            mirror_endpoint=mirror_endpoint,
            on_progress=on_progress,
            trigger=trigger,
        )
        handed_off = bool(plan.detached)
    finally:
        if not handed_off:
            incus.config_unset(container, "user.jailbee.autostart_in_progress")

    success("Autostart complete" if not plan.detached else "Autostart: handing off to background")
    return plan


def run_detached(
    cfg: Config,
    incus: Incus,
    spec: AutostartJob,
    *,
    on_phase: Callable[[str], None] | None = None,
    on_progress: Callable[[str, str, str], None] | None = None,
) -> None:
    """Run every stage the foreground deferred, in this (detached) process.

    The supervisor's whole algorithm, kept out of `cli._autostart_worker` so
    it is reachable without a `CliRunner`. ``cfg`` must already carry the
    *effective* autostart block from ``spec`` — the caller grafts it, because
    on the create path that block is the target branch's, not the host
    checkout's.

    ``on_phase(stage_name)`` is called before each stage, so the caller can
    record it on the job row; ``on_progress`` is forwarded to the executor.
    Neither is required.

    Owns the in-progress flag for the whole run: it re-stamps
    ``user.jailbee.autostart_in_progress`` with *this* process's pid (the
    foreground left the literal ``"1"``, which `loose_revert` reads as "held
    forever") and clears it in ``finally``. A crash that skips the ``finally``
    is still safe — the pid in the key stops existing.

    Cancellable for its whole length: SIGTERM — what `jailbee autostart
    cancel` sends — raises :class:`AutostartCancelledError` instead of killing the
    process outright, so the stage's mounts come off, its network mode is put
    back, the flag is cleared and the caller can mark the run cancelled. See
    :func:`_cancel_on_sigterm`.

    It ends with one line saying how the run ended — done, failed or
    cancelled, with its duration — so a finished run and a hung one read
    differently in the worker log.
    """
    began = time.monotonic()
    try:
        _run_detached(cfg, incus, spec, on_phase=on_phase, on_progress=on_progress)
    except AutostartCancelledError:
        warn(f"Autostart: cancelled after {time.monotonic() - began:.1f}s")
        raise
    except Exception as e:
        error_plain(f"Autostart: failed after {time.monotonic() - began:.1f}s: {e}")
        raise
    success(f"Autostart: done in {time.monotonic() - began:.1f}s")


def _run_detached(
    cfg: Config,
    incus: Incus,
    spec: AutostartJob,
    *,
    on_phase: Callable[[str], None] | None,
    on_progress: Callable[[str, str, str], None] | None,
) -> None:
    """:func:`run_detached` without its closing line."""
    from jailbee.autostart_plan import TRIGGER_ORDER
    from jailbee.boot_state import current_start, record
    from jailbee.services.autostart import services_stage_wanted

    boot_identity = spec.boot_identity or (
        None if spec.rerun else current_start(incus, spec.container_name)
    )

    if spec.rerun:
        from jailbee.autostart_rerun import validate_remote, validate_windows

        validate_windows(cfg, cfg.autostart)
        validate_remote(cfg.autostart)

    with _cancel_on_sigterm(spec.container_name):
        incus.config_set(
            spec.container_name, "user.jailbee.autostart_in_progress", str(os.getpid())
        )
        try:
            # Inside the `try`, deliberately: a job file carrying a `from_trigger`
            # this build does not know raises here, and that run must still reach
            # the `finally` rather than exit with the flag left stamped.
            #
            # The foreground ran this trigger's blocking stages and stopped at the
            # boundary; everything from here, in this trigger and every later one,
            # is ours. `already_detached=True` is what makes the planner return the
            # whole remaining list rather than re-splitting it.
            start_at = TRIGGER_ORDER.index(AutostartTrigger(spec.from_trigger))
            for i, trigger in enumerate(TRIGGER_ORDER[start_at:]):
                agent_steps: list[AutostartStep] | tuple[AutostartStep, ...]
                if spec.rerun:
                    agent_steps, prompted = (), False
                elif trigger == AutostartTrigger.ON_START and spec.agent_steps is not None:
                    agent_steps, prompted = spec.agent_steps, spec.agents_last
                else:
                    agent_steps, prompted = _on_start_agent_steps(
                        cfg, incus, spec.container_name, trigger, spec.repo_dir
                    )
                plan = plan_autostart(
                    cfg.autostart,
                    trigger,
                    agent_steps=agent_steps,
                    agents_last=prompted,
                    services_stage=not spec.rerun
                    and trigger == AutostartTrigger.ON_START
                    and services_stage_wanted(
                        cfg, incus, spec.container_name, services_present=spec.services_present
                    ),
                    # The override the foreground split on: `_boundary` branches
                    # on it, so recomputing without it can disagree with what was
                    # actually deferred. Inert for a later trigger, where
                    # `already_detached` short-circuits the boundary to 0.
                    override=spec.override,
                    # The trigger we resumed into keeps its own split (its blocking
                    # half already ran); every later trigger is detached in full.
                    already_detached=spec.rerun or i > 0,
                )
                # `plan.detached` alone, deliberately: under `already_detached`
                # the planner's boundary is 0 on every branch, so `plan.blocking`
                # is provably empty. Adding it "for safety" would silently absorb
                # a future planner change instead of failing loudly on it.
                for stage in plan.detached:
                    if on_phase is not None:
                        on_phase(stage.stage)
                    run_stages(
                        cfg,
                        incus,
                        spec.container_name,
                        [stage],
                        spec.repo_dir,
                        mirror_endpoint=spec.mirror_endpoint,
                        on_progress=on_progress,
                        # Compare-and-swap, unlike the foreground path: a detached
                        # stage can finish long after the user ran `jailbee net` by
                        # hand, and a blind restore would undo their choice.
                        cas_restore=True,
                        trigger=trigger,
                    )
        finally:
            incus.config_unset(spec.container_name, "user.jailbee.autostart_in_progress")
        if not spec.rerun:
            record(incus, spec.container_name, "handled", expected_start=boot_identity)


def _detach_mounts(
    cfg: Config, incus: Incus, container: str, mounted: list[str]
) -> AutostartCancelledError | None:
    """Undo ``mounted`` in reverse, warning and continuing on failure.

    Log-and-continue, because a missing or already-removed device must not
    mask the underlying step failure or block the rest of the cleanup — with
    one exception, which is why this returns something. `AutostartCancelledError`
    is an ordinary `Exception` (deliberately: the worker's `except Exception`
    has to catch it), so a SIGTERM arriving *during* the cleanup would be
    warned about and dropped, and the caller would carry on to the next stage
    of a run the user just cancelled.

    It is returned rather than raised so the caller can finish the rest of
    its cleanup — the network restore, which `_cancel_on_sigterm` promises —
    before letting the cancellation out. Nothing will raise it a second time:
    the handler puts the previous handling back before it raises.
    """
    cancelled: AutostartCancelledError | None = None
    for m in reversed(mounted):
        try:
            remove_optional_mount(cfg, incus, container, m)
        except AutostartCancelledError as e:
            cancelled = e
        except Exception as e:
            warn(f"Failed to unmount '{m}' from {container}: {e}")
    return cancelled


def run_stages(
    cfg: Config,
    incus: Incus,
    container: str,
    stages: list[AutostartStage],
    repo_dir: str,
    *,
    mirror_endpoint: tuple[str, int] | None = None,
    on_progress: Callable[[str, str, str], None] | None = None,
    cas_restore: bool = False,
    trigger: AutostartTrigger | None = None,
) -> None:
    """Run stages; the persisted create marker opts into attempted-stage tracking."""
    from jailbee import autostart_outcomes

    def record_progress(stage_name: str, step: str, state: str) -> None:
        if on_progress is not None:
            on_progress(stage_name, step, state)
        if trigger is not None:
            autostart_outcomes.record(container, trigger.value, stage_name, step, state)

    for stage in stages:
        try:
            from jailbee.autostart_plan import GeneratedServicesStage

            if isinstance(stage, GeneratedServicesStage):
                from jailbee.services.autostart import run_services_stage

                run_services_stage(
                    cfg,
                    incus,
                    container,
                    repo_dir,
                    mirror_endpoint=mirror_endpoint,
                    on_progress=on_progress,
                    cas_restore=cas_restore,
                    stage_services=stage.services,
                    excluded_services=stage.excluded_services,
                    progress_stage=stage.progress_stage,
                )
            else:
                run_stage(
                    cfg,
                    incus,
                    container,
                    stage,
                    repo_dir,
                    mirror_endpoint=mirror_endpoint,
                    on_progress=record_progress
                    if trigger is not None and stage.stage != AGENTS_STAGE
                    else on_progress,
                    cas_restore=cas_restore,
                )
        finally:
            if trigger is AutostartTrigger.ON_CREATE:
                from jailbee.autostart_profiles import created_stages, record_created

                # The persisted marker opts a container into one-shot tracking,
                # including built-ins; an absent marker keeps legacy semantics.
                if created_stages(incus, container) is not None:
                    record_created(incus, container, stage.stage)


def run_stage(
    cfg: Config,
    incus: Incus,
    container: str,
    stage: AutostartStage,
    repo_dir: str,
    *,
    mirror_endpoint: tuple[str, int] | None = None,
    on_progress: Callable[[str, str, str], None] | None = None,
    cas_restore: bool = False,
) -> None:
    """Run one stage: switch once, mount once, run the chains, undo.

    This is the only function that touches container-wide state during an
    autostart run. Chains are started together and driven by polling, so no
    profile swap or mount change can happen underneath a running step.

    ``cas_restore`` picks how the entry network mode is put back:

    * ``False`` — the foreground path, and what the synchronous executor
      always did: restore unconditionally, warning if the switch fails.
    * ``True`` — compare-and-swap. A *detached* stage may finish long after
      the user ran `jailbee net` by hand, so the mode is re-read and the
      restore skipped unless it is still the one this stage set. The
      detached supervisor passes ``True``; nothing in the blocking path
      needs it, because nobody can race a stage the CLI is blocking on.
    """
    from jailbee.lifecycle import current_network_mode, switch_network

    entry_mode = current_network_mode(cfg, incus, container)
    switched_to: str | None = None
    if stage.network is not None and entry_mode is not None and entry_mode != stage.network:
        switch_network(cfg, incus, container, stage.network, mirror_endpoint=mirror_endpoint)
        switched_to = stage.network

    mounted: list[str] = []
    info(f"  → stage: {stage.stage} [dim](net: {stage.network or entry_mode or 'unknown'})[/dim]")
    try:
        for m in stage.mounts:
            if is_attached(incus, container, m):
                # Held by a human, a spawn right or a runtime grant: not ours to
                # attach (the device add would fail) nor to detach afterwards.
                continue
            add_optional_mount(cfg, incus, container, m)
            mounted.append(m)
        _run_chains(cfg, incus, container, stage, repo_dir, on_progress=on_progress)
    finally:
        cancelled = _detach_mounts(cfg, incus, container, mounted)
        if switched_to is not None and entry_mode is not None:
            now_mode = current_network_mode(cfg, incus, container) if cas_restore else switched_to
            if now_mode == switched_to:
                try:
                    switch_network(
                        cfg, incus, container, entry_mode, mirror_endpoint=mirror_endpoint
                    )
                except Exception as e:
                    warn(f"Failed to restore network to '{entry_mode}' on {container}: {e}")
            else:
                info(
                    f"    ↳ leaving network as '{now_mode}' — changed since "
                    f"stage '{stage.stage}' started"
                )
        if cancelled is not None:
            # Raised only now, so the cleanup this `finally` exists for — the
            # unmounts above and the network restore — completes first. See
            # `_detach_mounts` for why it is not raised where it happened.
            raise cancelled


def _run_chains(
    cfg: Config,
    incus: Incus,
    container: str,
    stage: AutostartStage,
    repo_dir: str,
    *,
    on_progress: Callable[[str, str, str], None] | None = None,
) -> None:
    """Run every chain in ``stage``, picking a driver on the chain count.

    A stage with a single chain has nothing to overlap, so it keeps the
    blocking ``tmux.run_step`` call the flat executor always used (see
    ``_apply_step``). `tests/test_autostart.py` pins its every observable:
    ``run_step``'s kwargs, the elapsed log line and the ``TmuxStepError``
    mapping.

    Two or more chains cannot share one ``tmux wait-for`` channel, so they
    are launched together and driven by sentinel polling instead, with
    their timeouts tracked host-side.
    """
    chains = stage.all_chains()
    if not chains:
        return

    tmux.ensure_session(incus, container, start_dir=repo_dir)
    if len(chains) <= 1:
        _run_chain_serially(
            cfg, incus, container, stage, chains[0], repo_dir, on_progress=on_progress
        )
    else:
        _run_chains_in_parallel(
            cfg, incus, container, stage, chains, repo_dir, on_progress=on_progress
        )


class _StepInvocation(NamedTuple):
    """How one step is handed to tmux: its env, its cwd, its deadline."""

    env: dict[str, str]
    cwd: str
    timeout: int


def _step_invocation(cfg: Config, step: AutostartStep, repo_dir: str) -> _StepInvocation:
    """Resolve a step's env/cwd/timeout against the trigger-wide defaults.

    One function because there are two drivers: `_apply_step` (serial) and
    `_run_chains_in_parallel.launch_next` computed this identically and
    independently, which is exactly how the two paths drift apart — a step's
    behaviour must not depend on how many chains its stage happens to have.
    """
    from jailbee.agent_resume import BOOT_EXTRA_ENV, BOOT_SESSION_ENV

    env = {**cfg.autostart.env, **step.env, "REPO_DIR": repo_dir}
    env.pop(BOOT_SESSION_ENV, None)
    env.pop(BOOT_EXTRA_ENV, None)
    return _StepInvocation(
        env=env,
        cwd=repo_dir if not step.working_dir else f"{repo_dir}/{step.working_dir}",
        timeout=_step_timeout(cfg, step),
    )


def _step_timeout(cfg: Config, step: AutostartStep) -> int:
    return step.timeout if step.timeout is not None else cfg.autostart.step_timeout


def _run_chain_serially(
    cfg: Config,
    incus: Incus,
    container: str,
    stage: AutostartStage,
    chain: AutostartChain,
    repo_dir: str,
    *,
    on_progress: Callable[[str, str, str], None] | None = None,
) -> None:
    """Run one chain's steps one at a time, blocking on each."""
    for step in chain.steps:
        if on_progress is not None:
            on_progress(stage.stage, step.name, "start")
        try:
            _apply_step(cfg, incus, container, step, repo_dir)
        except AutostartCancelledError:
            # A cancellation is not a step failure, and `continue_on_error`
            # must never swallow one: leave the step's progress entry
            # dangling (`jailbee autostart status` reads that as interrupted,
            # which is what happened) and let it out.
            raise
        except Exception as e:
            if on_progress is not None:
                on_progress(stage.stage, step.name, "fail")
            if step.continue_on_error:
                warn(f"Step '{step.name}' failed (continue_on_error): {e}")
                continue
            raise
        if on_progress is not None:
            on_progress(stage.stage, step.name, "ok")


def _run_chains_in_parallel(
    cfg: Config,
    incus: Incus,
    container: str,
    stage: AutostartStage,
    chains: list[AutostartChain],
    repo_dir: str,
    *,
    on_progress: Callable[[str, str, str], None] | None = None,
) -> None:
    """Drive every chain in ``stage`` concurrently until all are done.

    One step per chain is in flight at a time. A chain whose step fails
    stops advancing; sibling chains are *not* killed — a half-finished
    install leaves worse state than a finished one — but no further steps
    are launched in them either, and the stage fails once the in-flight
    ones have exited.
    """
    by_name = {c.name: c for c in chains}
    cursors = {c.name: 0 for c in chains}
    in_flight: dict[str, tmux.StepHandle] = {}
    step_by_name: dict[str, AutostartStep] = {}
    chain_by_step: dict[str, str] = {}
    failure: AutostartStepError | None = None
    started: dict[str, float] = {}

    def record_failure(
        name: str,
        *,
        reason: str,
        exit_code: int | None = None,
        original: BaseException | None = None,
        timeout: _StepTimeout | None = None,
    ) -> None:
        """Remember the first failure; the stage raises it once it is quiet."""
        nonlocal failure
        if failure is None:
            failure = AutostartStepError(
                container=container,
                step_name=name,
                reason=reason,
                exit_code=exit_code,
                original=original,
                timeout=timeout,
            )

    def launch_next(chain: AutostartChain) -> None:
        i = cursors[chain.name]
        if i >= len(chain.steps):
            return
        step = chain.steps[i]
        cursors[chain.name] = i + 1
        env, cwd, timeout = _step_invocation(cfg, step, repo_dir)
        step_by_name[step.name] = step
        chain_by_step[step.name] = chain.name
        started[step.name] = time.monotonic()
        info(f"    → step: {step.name}")
        if on_progress is not None:
            on_progress(stage.stage, step.name, "start")
        try:
            handle = tmux.launch_step(
                incus,
                container,
                name=step.name,
                command=step.run,
                env=env,
                cwd=cwd,
                background=step.background,
                timeout=timeout,
            )
        except TmuxStepError as e:
            # `launch_step` raises only for a background step that died
            # inside its probe window. Report it like any other failed step
            # so the error type and `continue_on_error` hold here too.
            _finish_step(cfg, incus, container, step, -1, stage, on_progress, started)
            if step.continue_on_error:
                warn(f"Step '{step.name}' failed (continue_on_error): {e}")
                launch_next(chain)
            else:
                record_failure(step.name, reason=e.reason, exit_code=e.exit_code, original=e)
            return
        if step.background:
            # Fire-and-forget: the chain advances immediately.
            _finish_step(cfg, incus, container, step, 0, stage, on_progress, started)
            launch_next(chain)
            return
        in_flight[step.name] = handle

    try:
        for chain in chains:
            launch_next(chain)

        while in_flight:
            done = tmux.poll_steps(incus, container, list(in_flight.values()))
            for name, rc in done.items():
                if in_flight.pop(name, None) is None:
                    # A sentinel for a step this driver is not tracking. The
                    # loader guarantees unique step names per trigger, but
                    # `run_stage` is also callable on stages built in code
                    # (the detached supervisor's), which never went through
                    # it — so skip the stray name instead of raising and
                    # abandoning the steps that *are* in flight.
                    continue
                step = step_by_name[name]
                _finish_step(cfg, incus, container, step, rc, stage, on_progress, started)
                if rc != 0 and not step.continue_on_error:
                    record_failure(name, reason="exit", exit_code=rc)
                    continue
                if rc != 0:
                    warn(f"Step '{name}' failed (continue_on_error): exit {rc}")
                if failure is None:
                    launch_next(by_name[chain_by_step[name]])

            now = time.monotonic()
            for name, handle in list(in_flight.items()):
                # Every handle here carries a real deadline: a background step
                # never enters `in_flight` (it is fire-and-forget above), and
                # a zero deadline is exactly the "already expired" case.
                if now >= handle.deadline:
                    tmux.interrupt_step(incus, container, handle)
                    in_flight.pop(name)
                    timed_out = step_by_name[name]
                    timeout = _StepTimeout(_step_timeout(cfg, timed_out), now - started[name])
                    _finish_step(cfg, incus, container, timed_out, -1, stage, on_progress, started)
                    # The exit-code branch above, for the other way a step can
                    # fail: `continue_on_error` covers a timeout too. The
                    # serial driver has always honoured it there (a
                    # `TmuxStepError(reason="timeout")` becomes an
                    # `AutostartStepError` like any other), and the same YAML
                    # must not behave differently just because its stage has a
                    # second chain.
                    if timed_out.continue_on_error:
                        warn(f"Step '{name}' {timeout.describe()} (continue_on_error)")
                        if failure is None:
                            launch_next(by_name[chain_by_step[name]])
                    else:
                        record_failure(name, reason="timeout", timeout=timeout)

            if in_flight:
                time.sleep(_POLL_INTERVAL_SEC)
    except BaseException:
        # Anything unexpected — a mount that won't attach, a non-tmux error
        # out of `launch_step`, a raising `on_progress`, or a Ctrl-C — must
        # not leave steps running: `run_stage`'s `finally` is about to
        # unmount and flip the network profile, and doing that underneath a
        # live step is the one thing the stage design promises not to do.
        for handle in list(in_flight.values()):
            try:
                tmux.interrupt_step(incus, container, handle)
            except Exception as e:  # best-effort: never mask the real error
                warn(f"Failed to interrupt '{handle.name}' in {container}: {e}")
        raise

    if failure is not None:
        raise failure


def _finish_step(
    cfg: Config,
    incus: Incus,
    container: str,
    step: AutostartStep,
    rc: int,
    stage: AutostartStage,
    on_progress: Callable[[str, str, str], None] | None,
    started: dict[str, float],
) -> None:
    """Report one finished step."""
    elapsed = time.monotonic() - started.get(step.name, time.monotonic())
    info(f"    ↳ {step.name}: {elapsed:.1f}s (exit {rc})")
    if on_progress is not None:
        on_progress(stage.stage, step.name, "ok" if rc == 0 else "fail")


def _apply_step(
    cfg: Config,
    incus: Incus,
    container: str,
    step: AutostartStep,
    repo_dir: str,
    *,
    mirror_endpoint: tuple[str, int] | None = None,
    network: str | None = None,
) -> None:
    """Run one step to completion, blocking on its tmux window.

    The serial driver's unit of work. What a step owns itself is handled
    here: its elapsed log line and the mapping of ``TmuxStepError`` onto
    ``AutostartStepError``.

    ``network`` is None for every step that belongs to a stage: the profile
    is then the *stage's* to switch and restore (see ``run_stage``), and a
    second swap here would fight it. It is set by the one caller that runs a
    step outside any stage — ``agents._ensure_one``, whose install/update
    commands may need ``loose`` to reach the registry before an autostart
    stage exists. ``mirror_endpoint`` is forwarded to those swaps so the
    strict-mode mirror row in /etc/hosts survives the round-trip.
    """
    from jailbee.lifecycle import current_network_mode, switch_network

    prev_network: str | None = None
    if network is not None:
        current = current_network_mode(cfg, incus, container)
        if current is not None and current != network:
            prev_network = current
            switch_network(cfg, incus, container, network, mirror_endpoint=mirror_endpoint)

    # Announced before the step, not only after it: a stage built from four
    # flat steps would otherwise print nothing between its header and each
    # step's completion, so a long `npm install` reads as a hang. The
    # profile is not named here — it belongs to the stage, which prints it.
    info(f"    → step: {step.name}")
    t0 = time.monotonic()
    try:
        env, cwd, timeout = _step_invocation(cfg, step, repo_dir)

        try:
            from jailbee.agent_resume import BOOT_EXTRA_ENV

            options = {"replace": False} if step.env.get(BOOT_EXTRA_ENV) else {}
            tmux.run_step(
                incus,
                container,
                name=step.name,
                command=step.run,
                env=env,
                cwd=cwd,
                background=step.background,
                timeout=timeout,
                **options,
            )
            from jailbee.agent_resume import BOOT_SESSION_ENV, acknowledge_boot

            if session_id := step.env.get(BOOT_SESSION_ENV):
                acknowledge_boot(cfg, incus, container, session_id)
        except TmuxStepError as e:
            raise AutostartStepError(
                container=container,
                step_name=step.name,
                reason=e.reason,
                exit_code=e.exit_code,
                original=e,
                timeout=_StepTimeout(timeout, time.monotonic() - t0)
                if e.reason == "timeout"
                else None,
            ) from e
        except AutostartCancelledError:
            # The stage's `finally` is about to flip the network back — under a step
            # still running, which is the one thing the stage design promises
            # not to do (see `_run_chains_in_parallel`'s abort path, which
            # interrupts its handles for the same reason). The serial driver
            # holds no handle, but the window name is derived from the step
            # name, so the same C-c reaches it. Best-effort and non-blocking,
            # exactly like the parallel path: it narrows the window in which
            # cleanup races a live step, it does not close it.
            if not step.env.get(BOOT_EXTRA_ENV):
                tmux.interrupt_window(incus, container, tmux.window_for(step.name))
            raise
    finally:
        if prev_network is not None:
            try:
                switch_network(cfg, incus, container, prev_network, mirror_endpoint=mirror_endpoint)
            except Exception as e:
                warn(f"Failed to restore network to '{prev_network}' on {container}: {e}")
        elapsed = time.monotonic() - t0
        info(f"    ↳ {step.name}: {elapsed:.1f}s")


def maybe_warn_no_gui() -> None:
    """Print a friendly warning when autostart wants GUI but there's no session."""
    if not has_graphical_session():
        warn("No graphical session detected — GUI app launches skipped")
