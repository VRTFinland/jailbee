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

import secrets
from typing import TYPE_CHECKING

from jailbee.dashboard.commands import check_dashboard_command
from jailbee.orchestration.labels import valid_session_id
from jailbee.orchestration.runner_model import RUNNER_AGENTS
from jailbee.remote_ssh.router import RouteError
from jailbee.state_service.protocol import RunAction
from jailbee.web.container_sessions import NewSessionOptions
from jailbee.web.protocol import ActionRejected, ActionStarted

if TYPE_CHECKING:
    from jailbee.dashboard.model import RepoGroup
    from jailbee.lifecycle import ContainerInfo
    from jailbee.web.actions import BrowserActions
    from jailbee.web.context import WebContext
    from jailbee.web.protocol import OpenAgentSession

PLAIN = "claude"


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
    label = c.agent_runner
    if not label:
        return None
    legacy = label.startswith("(") and label.endswith(")")
    profile = label.strip("()").partition("/")[0]
    if profile == PLAIN:
        return PLAIN
    if not legacy or profile in group.runner_profiles:
        return "claude-jb"
    return profile


def new_session_options(ctx: WebContext, name: str) -> NewSessionOptions | None:
    """The New session control for the container; None where it would be refused."""
    found = _target(ctx, name)
    if found is None:
        return None
    try:
        _check(ctx, open_argv(name, None, None))
    except RouteError:
        return None
    group, c = found
    effective = effective_agent(group, c)
    # `claude-jb` runs only through LiteLLM, whose profiles the snapshot names.
    offered = [a for a in RUNNER_AGENTS if a == PLAIN or group.runner_profiles]
    return NewSessionOptions(effective=effective, agents=[a for a in offered if a != effective])


def open_agent_session(
    actions: BrowserActions, message: OpenAgentSession
) -> ActionStarted | ActionRejected:
    """Run `jailbee agent open` for the request, or refuse it (audited either way)."""
    ctx = actions.ctx
    try:
        argv = open_argv(message.container, message.agent, message.session_id)
        found = _target(ctx, message.container)
        if found is None:
            raise ValueError("Container unavailable, stopped or outside repository scope")
        group, _ = found
        if group.repo_root is None:
            raise ValueError("Repository unavailable")
        _check(ctx, argv)
        entry_id = secrets.randbelow(2**52 - 1) + 1
        request = RunAction(
            entry_id,
            argv,
            group.repo_root,
            message.container,
            actions.device,
            "web",
            group.repo_root,
            group.prefix,
            excluded_prefixes=sorted(ctx.scope.excluded),
            owner_id=ctx.hub.source.dashboard_id,
        )
        actions._start(message.request_id, [entry_id], lambda: ctx.hub.source.run_action(request))
        actions.audit("action_run", " ".join(argv))
        return ActionStarted(request_id=message.request_id, entry_id=entry_id)
    except (ValueError, RouteError, RuntimeError, OSError) as exc:
        actions.audit("action_refused", str(exc))
        return ActionRejected(request_id=message.request_id, reason=str(exc))
