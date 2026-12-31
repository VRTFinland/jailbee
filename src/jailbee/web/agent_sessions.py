"""New session and Resume from the web: `jailbee agent open` as a dedicated request.

`agent open` stays out of the generic web action menus (`actions.available`);
the sessions list offers it instead, through `OpenAgentSession`. The browser
names only the container, optionally a runner and a session to resume; the
command line is built here from validated values and checked against the
`remote.web` policy and repository scope exactly as a menu action is (ADR
0006), then handed to the state service's action runner. The same check
decides whether the sessions list offers the control (`new_session_options`):
offering it is presentation, the check on the request is the authorization.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from jailbee.dashboard.agent_choice import PLAIN, label_profile, runner_agents
from jailbee.dashboard.commands import check_dashboard_command
from jailbee.orchestration.labels import valid_session_id
from jailbee.orchestration.runner_model import RUNNER_AGENTS
from jailbee.remote_ssh.router import RouteError
from jailbee.web.container_sessions import NewSessionOptions

if TYPE_CHECKING:
    from jailbee.dashboard.model import RepoGroup
    from jailbee.lifecycle import ContainerInfo
    from jailbee.web.actions import BrowserActions
    from jailbee.web.context import WebContext
    from jailbee.web.protocol import (
        ActionRejected,
        ActionStarted,
        CloseAgentSession,
        OpenAgentSession,
        RestartAgentSession,
    )


def open_argv(container: str, agent: str | None, session_id: str | None) -> list[str]:
    """`jailbee agent open` for the request; refuses values the CLI must not see."""
    if agent is not None and agent not in RUNNER_AGENTS:
        raise ValueError(f"Unknown agent; choose from: {', '.join(RUNNER_AGENTS)}")
    if session_id is not None and not valid_session_id(session_id):
        raise ValueError("Invalid session id")
    argv = ["agent", "open", container]
    if agent is not None:
        argv += ["--agent", agent]
    if session_id is not None:
        argv += ["--resume", session_id]
    return argv


def _target(ctx: WebContext, name: str) -> tuple[RepoGroup, ContainerInfo] | None:
    """The running container in a repository the web may act on; None otherwise."""
    snapshot = ctx.hub.latest()
    excluded = ctx.scope.excluded | frozenset(ctx.deps.action_policy.excluded_repos)
    for group in snapshot.groups if snapshot else []:
        if group.prefix in excluded:
            continue
        for c in group.containers:
            if c.name == name and c.state == "Running":
                return group, c
    return None


def _check(ctx: WebContext, argv: list[str]) -> None:
    check_dashboard_command(
        argv,
        ctx.deps.action_policy.policy,
        transport="web",
        excluded_prefixes=ctx.scope.excluded,
    )


def effective_agent(group: RepoGroup, c: ContainerInfo) -> str | None:
    """The agent "New session" starts, read from the card's runner label.

    The label is `profile/tier` (`claude` is the plain agent, any other profile
    is `claude-jb`), or a parenthesised legacy launch: a LiteLLM profile under
    `litellm.autostart`, else the primary agent's name.
    """
    if not c.agent_runner:
        return None
    profile, legacy = label_profile(c.agent_runner)
    if profile == PLAIN:
        return PLAIN
    if not legacy or profile in group.runner_profiles:
        return "claude-jb"
    return profile


def new_session_options(ctx: WebContext, name: str) -> NewSessionOptions | None:
    """The New session control for the container; None where it would be refused."""
    found = _target(ctx, name)
    return row_session_options(ctx, *found) if found else None


def row_session_options(
    ctx: WebContext, group: RepoGroup, c: ContainerInfo
) -> NewSessionOptions | None:
    """Project options from the same container snapshot used to build the row."""
    if (
        c.state != "Running"
        or group.repo_root is None
        or not ctx.scope.allows(group.prefix)
        or group.prefix in ctx.deps.action_policy.excluded_repos
    ):
        return None
    try:
        _check(ctx, open_argv(c.name, None, None))
    except RouteError:
        return None
    effective = effective_agent(group, c)
    # The snapshot names LiteLLM's profiles only where LiteLLM is enabled.
    offered = runner_agents(bool(group.runner_profiles))
    return NewSessionOptions(
        effective=effective,
        agents=[a for a in offered if a != effective],
        resumable=_resumable(effective),
    )


def _resumable(effective: str | None) -> list[str]:
    """The session agents Resume reopens: Resume starts the container's effective
    launch (no ``--agent``), so only sessions of the adapter that launch runs
    (`claude` for both claude and claude-jb) and only where it resumes at all."""
    if effective is None:
        return []
    adapter = PLAIN if effective in RUNNER_AGENTS else effective
    return [adapter] if _resumes(adapter) else []


def _resumes(agent: str) -> bool:
    """Whether sessions recorded under ``agent`` reopen with that runner: it is
    a session agent (an adapter) with resume arguments `agent open` passes on."""
    from jailbee.accounts.adapters.base import get_adapter

    try:
        return get_adapter(agent).resume_args(_PROBE_ID) is not None
    except KeyError:
        return False


_PROBE_ID = "00000000-0000-4000-8000-000000000000"
"""A well-formed session id, to ask an adapter whether it resumes at all."""


def open_agent_session(
    actions: BrowserActions, message: OpenAgentSession
) -> ActionStarted | ActionRejected:
    """Run `jailbee agent open` for the request, or refuse it (audited either way)."""
    ctx = actions.ctx
    try:
        ctx.hub.require_current()
        argv = open_argv(message.container, message.agent, message.session_id)
        found = _target(ctx, message.container)
        if found is None:
            raise ValueError("Container unavailable, stopped or outside repository scope")
        group, _ = found
        if group.repo_root is None:
            raise ValueError("Repository unavailable")
        return actions.start_command(
            message.request_id,
            argv,
            target=message.container,
            root=group.repo_root,
            prefix=group.prefix,
        )
    except (ValueError, RouteError, RuntimeError, OSError) as exc:
        return actions.refused(message.request_id, exc)


def close_argv(container: str, session_id: str) -> list[str]:
    """`jailbee agent close` for the request; refuses an id the CLI must not see."""
    if not valid_session_id(session_id):
        raise ValueError("Invalid session id")
    return ["agent", "close", container, session_id]


def close_agent_session(
    actions: BrowserActions, message: CloseAgentSession
) -> ActionStarted | ActionRejected:
    """Run `jailbee agent close` for the request, or refuse it (audited either way)."""
    ctx = actions.ctx
    try:
        ctx.hub.require_current()
        argv = close_argv(message.container, message.session_id)
        found = _target(ctx, message.container)
        if found is None:
            raise ValueError("Container unavailable, stopped or outside repository scope")
        group, _ = found
        if group.repo_root is None:
            raise ValueError("Repository unavailable")
        return actions.start_command(
            message.request_id,
            argv,
            target=message.container,
            root=group.repo_root,
            prefix=group.prefix,
        )
    except (ValueError, RouteError, RuntimeError, OSError) as exc:
        return actions.refused(message.request_id, exc)


def restart_agent_session(
    actions: BrowserActions, message: RestartAgentSession
) -> ActionStarted | ActionRejected:
    """Build and authorize the restart; the command owns the confirmation."""
    try:
        actions.ctx.hub.require_current()
        argv = close_argv(message.container, message.session_id)
        argv[1] = "restart"
        if message.choose:
            argv.append("--choose")
        found = _target(actions.ctx, message.container)
        if found is None:
            raise ValueError("Container unavailable, stopped or outside repository scope")
        group, _ = found
        if group.repo_root is None:
            raise ValueError("Repository unavailable")
        return actions.start_command(
            message.request_id,
            argv,
            target=message.container,
            root=group.repo_root,
            prefix=group.prefix,
        )
    except (ValueError, RouteError, RuntimeError, OSError) as exc:
        return actions.refused(message.request_id, exc)
