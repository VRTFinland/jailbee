"""Open action menus as immutable state, and the moves between them."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from rich.cells import cell_len
from rich.text import Text

from jailbee.config.models_remote import RemotePolicy
from jailbee.dashboard import actions as dact
from jailbee.dashboard.advisories import owing_repos
from jailbee.dashboard.commands import (
    Transport,
    permitted,
)
from jailbee.dashboard.menus import (
    CREDENTIAL_GROUP,
    RESTART_WITH,
    MenuGroup,
    MenuItem,
    actions_for_container,
    arrange_container_actions,
    group_menu_actions,
    group_repository_actions,
)
from jailbee.dashboard.menus import (
    _preferred_menu_key as _preferred_menu_key,
)
from jailbee.dashboard.menus import (
    menu_hotkeys as menu_hotkeys,
)
from jailbee.dashboard.model import RepoGroup, RepoTarget, _find_group


@dataclass
class MenuState:
    """An open action menu, drawn by the native menu box.

    ``start_group``/``start_index`` say where the menu opens: the root at 0,
    or, coming back from the Egress panel, the level and row it was opened
    from. The live cursor and level are the menu widget's own.

    ``actions`` is captured when the menu opens rather than recomputed per
    frame: the dashboard keeps refreshing behind the menu, and a list that
    re-derived itself from live state would reorder rows under the cursor
    mid-keystroke. The staleness that buys is bounded — dispatching a verb
    the container has since outgrown just lets the real ``jailbee`` command
    report the problem, exactly as the previous questionary menu did.
    """

    container: str
    actions: list[tuple[str, str]]
    start_group: str | None = None
    start_index: int = 0
    # Opened by a letter typed in the table: Esc in a level goes back to the
    # table the user came from, not to a root they never saw.
    direct: bool = False


@dataclass
class RepoMenuState:
    """Repo-scoped actions for a selected header, distinct from container verbs."""

    repo: str
    actions: list[MenuItem]
    start_group: str | None = None
    start_index: int = 0
    direct: bool = False  # as in MenuState


@dataclass
class GlobalMenuState:
    """Host-wide actions, independent of the selected repo or container."""

    actions: list[MenuItem]
    start_group: str | None = None
    start_index: int = 0
    direct: bool = False


ActionMenuState = MenuState | RepoMenuState | GlobalMenuState


def open_menu(
    groups: list[RepoGroup],
    name: str | None,
    *,
    remote: bool = False,
    ssh_policy: RemotePolicy | None = None,
    transport: Transport = "none",
) -> MenuState | None:
    """The menu for ``name``, or None when there is nothing to show.

    None covers every no-actions case — unknown container, nothing selected,
    or a remote session's view-only (orphan) group. Callers surface :func:`view_only_note`
    instead, because an empty menu frame is indistinguishable from a broken one.

    The terminal menu also offers ``Credential group…`` and the
    :mod:`jailbee.dashboard.actions` entries (autostart, snapshots, mounts),
    which the dashboard handles itself rather than dispatching. They are added
    here, not in :func:`menu_actions`, because the web dashboard shares that list.
    """
    actions = actions_for_container(
        groups, name, remote=remote, ssh_policy=ssh_policy, transport=transport, orphans=True
    )
    if name is None:
        return None
    group = _find_group(groups, name)
    container = (
        next((c for c in group.containers if c.name == name), None) if group is not None else None
    )
    if group is None or container is None:
        return None
    # An orphan group has only its own few actions (none when remote) and no
    # terminal extra: those all address a repo.
    if RepoTarget.of(group) is None:
        return MenuState(name, actions) if actions else None
    extras = dact.container_extras(
        container,
        group.optional_mounts,
        ssh_policy,
        transport=transport,
        remote_mountable=group.remote_mountable,
        rows=group.containers,
        services=group.autostart_services,
    )
    own: list[tuple[str, str]] = []
    if container.state in ("Running", "Stopped") and permitted(
        ["restart", name], ssh_policy, transport=transport
    ):
        own.append(RESTART_WITH)
    if group.autostart_profiles and permitted(
        ["autostart", "profile", name, "x"], ssh_policy, transport=transport
    ):
        own.append(("Profile…", dact.AUTOSTART_PROFILE))
    own += [*extras.after_job, *extras.before_network]
    # Probed with placeholders: the policy judges the command, not its values.
    if permitted(["account", "group", "use", "x", "y"], ssh_policy, transport=transport):
        own.append(CREDENTIAL_GROUP)
    # Placed where both dashboards draw them: the menu tree is shared.
    actions = arrange_container_actions([*actions, *own])
    # The shared list can be empty (an SSH allowlist naming no lifecycle or
    # shell verb) while a terminal-only entry is still permitted; nothing at
    # all means no menu.
    if not actions:
        return None
    return MenuState(name, actions)


def _advisory_entries(
    all_groups: list[RepoGroup],
    group: RepoGroup,
    ssh_policy: RemotePolicy | None,
    *,
    transport: Transport,
) -> list[MenuItem]:
    """Run / dismiss / upgrade-all entries for a repo's advisories, each hidden when refused."""
    out: list[MenuItem] = []
    if any(a.action == "base_build" for a in group.advisories) and permitted(
        dact.base_build_argv(), ssh_policy, transport=transport
    ):
        out.append(("Run base build", dact.REPO_BASE_BUILD))
    # Dismissing writes the local state DB; it is not a jb command, so never over SSH.
    if group.advisories and transport == "none":
        out.append(("Dismiss notice…", dact.REPO_DISMISS_ADVISORIES))
    if owing_repos(all_groups) >= 2 and permitted(
        dact.upgrade_all_argv(), ssh_policy, transport=transport
    ):
        out.append(("Upgrade all repos…", dact.REPO_UPGRADE_ALL))
    return out


def open_repo_menu(
    groups: list[RepoGroup],
    prefix: str,
    folded: frozenset[str],
    *,
    ssh_policy: RemotePolicy | None = None,
    transport: Transport = "none",
    all_groups: list[RepoGroup] | None = None,
) -> RepoMenuState | None:
    """Offer creation, the credential group, egress and repo-level CLI entries, folding for all.

    Removal and folding are offered even when the repo has no root.

    The credential group and egress entries are hidden when the SSH policy
    refuses them, so a session never sees an entry that can only fail.
    ``all_groups`` (default ``groups``) is every repo, hidden ones included,
    for the "upgrade all" decision: `jb upgrade` sweeps them all.
    """
    group = next((g for g in groups if g.prefix == prefix), None)
    if group is None:
        return None
    actions: list[MenuItem] = []
    if RepoTarget.of(group) is not None:
        actions.append(("New container…", "new"))
        actions.append(("New from PR…", "new-pr"))
        # Probed with a placeholder group: the policy judges the command, not its value.
        if permitted(["account", "group", "set", "x"], ssh_policy, transport=transport):
            actions.append(("Credential group…", "credential-group"))
        if permitted(["account", "ls"], ssh_policy, transport=transport):
            actions.append(("Accounts…", "accounts"))
        if permitted(dact.agent_use_argv(), ssh_policy, transport=transport):
            actions.append(("Agent…", dact.REPO_AGENT))
        if permitted(["net", "egress", "ls", "--repo"], ssh_policy, transport=transport):
            actions.append(("Egress…", "net egress ls"))
        if group.sent_count and permitted(
            ["outbox", "sent", "ls", "--repo", "x"], ssh_policy, transport=transport
        ):
            actions.append(("Sent…", dact.REPO_SENT))
        extras = dact.repo_extras(ssh_policy, transport=transport)
        if extras.apply is not None:
            actions.append(extras.apply)
        actions.extend(
            _advisory_entries(
                groups if all_groups is None else all_groups, group, ssh_policy, transport=transport
            )
        )
        actions.extend(extras.diagnostics)
        if extras.prune is not None:
            actions.append(extras.prune)
    if permitted(dact.repo_remove_argv(prefix), ssh_policy, transport=transport):
        actions.append(("Remove repo…", dact.REPO_REMOVE))
    actions.append(("Unfold" if prefix in folded else "Fold", "fold"))
    return RepoMenuState(prefix, group_repository_actions(actions))


def menu_entries(menu: ActionMenuState, group: str | None = None) -> Sequence[MenuItem]:
    """Visible entries of the root (``group`` None) or of one group, from captured leaves."""
    items = (
        menu.actions
        if isinstance(menu, (RepoMenuState, GlobalMenuState))
        else group_menu_actions(menu.actions, include_network=True, terminal_order=True)
    )
    if group is None:
        return items
    return next(
        (item.actions for item in items if isinstance(item, MenuGroup) and item.label == group),
        (),
    )


def menu_title(menu: ActionMenuState, group: str | None) -> str:
    """The border title of one level: ``owner →`` at the root, ``owner → Group`` inside."""
    if isinstance(menu, GlobalMenuState):
        return "Global"
    owner = menu.repo if isinstance(menu, RepoMenuState) else menu.container
    return f"{owner} → {group.removesuffix(' →')}" if group else f"{owner} →"


def menu_option_text(item: MenuItem, key: str | None) -> Text:
    """One entry: its key in brackets (bold), then its label; one line."""
    label = item.label if isinstance(item, MenuGroup) else item[0]
    text = Text(no_wrap=True, overflow="ellipsis")
    text.append(f"[{key}]" if key else "   ", style="bold" if key else "")
    text.append(f" {label}")
    return text


def menu_width(menu: ActionMenuState) -> int:
    """Content cells the widest level needs (and the title in the border), chrome excluded."""
    levels: list[str | None] = [
        None,
        *(i.label for i in menu_entries(menu) if isinstance(i, MenuGroup)),
    ]
    widest = max(
        (
            menu_option_text(item, key).cell_len
            for level in levels
            for item, key in zip(
                menu_entries(menu, level), menu_hotkeys(menu_entries(menu, level)), strict=True
            )
        ),
        default=0,
    )
    title = max(cell_len(menu_title(menu, level)) for level in levels)
    return max(widest, title + 2)
