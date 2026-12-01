"""The web orchestration grant editor: its rows, and each change run as a dashboard action.

The browser draws `orchestration_editor.editor_view` as a dialog and sends one
`EditOrchestration` per change. The change becomes the terminal editor's own
`jailbee orchestrate ...` command (`orchestration_editor.edit_argv`, which
refuses a widening past the web's remote bound), run through the state service
runner like any web action, so both dashboards see its entry and notice.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from jailbee.dashboard.orchestration_editor import EditRefused, GrantEdit, edit_argv, editor_view
from jailbee.remote_ssh.router import RouteError

if TYPE_CHECKING:
    from jailbee.dashboard.model import RepoGroup
    from jailbee.lifecycle import ContainerInfo
    from jailbee.web.actions import BrowserActions
    from jailbee.web.protocol import ActionRejected, ActionStarted, EditOrchestration

UNAVAILABLE = "Orchestration is not available for this container"


def _target(actions: BrowserActions, name: str | None) -> tuple[RepoGroup, ContainerInfo]:
    """The container in a repository the web may act on; ValueError otherwise."""
    if actions.ctx.deps.action_policy.commands.mode == "disabled":
        raise ValueError("Orchestration unavailable: commands disabled")
    for group in actions.view_groups():
        if not actions.ctx.scope.allows(group.prefix):
            continue
        for info in group.containers:
            if info.name == name:
                return group, info
    raise ValueError("Container unavailable or outside repository scope")


def orchestration_view(actions: BrowserActions, name: str | None) -> dict[str, Any]:
    """The editor for ``name`` as the web may use it; ValueError when not offered."""
    group, info = _target(actions, name)
    view = editor_view(group, info, actions.ctx.deps.action_policy.policy, transport="web")
    if view is None:
        raise ValueError(UNAVAILABLE)
    return view


def edit_orchestration(
    actions: BrowserActions, message: EditOrchestration
) -> ActionStarted | ActionRejected:
    """Run the command for one editor change, or refuse it (audited either way)."""
    try:
        group, info = _target(actions, message.name)
        if group.repo_root is None:
            raise ValueError("Repository unavailable")
        try:
            edit = GrantEdit.model_validate(message.edit)
        except ValidationError as exc:
            raise ValueError("Malformed orchestration change") from exc
        argv = edit_argv(
            group, info, edit, actions.ctx.deps.action_policy.policy, transport="web"
        )
        return actions.start_command(
            message.request_id, argv, target=info.name, root=group.repo_root, prefix=group.prefix
        )
    except (EditRefused, ValueError, RouteError, RuntimeError, OSError) as exc:
        return actions.refused(message.request_id, exc)
