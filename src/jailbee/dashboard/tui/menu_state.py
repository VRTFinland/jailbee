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
    _NETWORK_MODES,
    MenuGroup,
    MenuItem,
    _insert_after_job,
    _insert_before_network,
    _with_credential_group,
    actions_for_container,
    group_menu_actions,
)
from jailbee.dashboard.model import RepoGroup, RepoTarget, _find_group
from jailbee.dashboard.tui.keys import KEY_BINDINGS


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
    if container.state in ("Running", "Stopped") and permitted(
        ["restart", name], ssh_policy, transport=transport
    ):
        anchor = "restart" if container.state == "Running" else "start"
        at = next((i for i, (_, verb) in enumerate(actions) if verb == anchor), len(actions) - 1)
        actions.insert(at + 1, ("Restart with…", "restart-with"))
    if group.autostart_profiles and permitted(
        ["autostart", "profile", name, "x"], ssh_policy, transport=transport
    ):
        actions.append(("Profile…", "autostart-profile"))
    actions = _insert_after_job(actions, extras.after_job)
    if extras.before_network:
        actions = _insert_before_network(actions, extras.before_network)
    # Probed with placeholders: the policy judges the command, not its values.
    if permitted(["account", "group", "use", "x", "y"], ssh_policy, transport=transport):
        actions = _with_credential_group(actions)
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
            actions.append(MenuGroup("Network →", (("Egress…", "net egress ls"),)))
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
        if extras.diagnostics:
            actions.append(MenuGroup(dact.DIAGNOSTICS_LABEL, extras.diagnostics))
        if extras.prune is not None:
            actions.append(extras.prune)
    if permitted(dact.repo_remove_argv(prefix), ssh_policy, transport=transport):
        actions.append(("Remove repo…", dact.REPO_REMOVE))
    actions.append(("Unfold" if prefix in folded else "Fold", "fold"))
    return RepoMenuState(prefix, actions)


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


# Each menu entry's own key, by leaf verb (labels carry counts) or group label.
# Scoped to the level that is open, so `l` is Lifecycle at the root and `git
# pull` inside Git. The same letters work in the table without Enter, so a
# root letter is never one the table itself answers (`n`, `A`, `O`, `M`, `r`, …):
# that is why Snapshots is `N`, autostart status `T` and prune `X`. Destroy is a
# capital. Every entry a menu can show has one,
# unique among the entries that can share its level, so no key moves when
# another entry comes or goes; the tests enumerate those combinations. Only
# app launches (`Launch →`, labels from the repo's config) take a free letter
# of their label (see `menu_hotkeys`).
_MENU_KEYS: dict[str, str] = {
    # container root (start and shell never share it)
    "tmux": "t",
    "shell": "s",
    "outbox browse": "o",
    "outbox clear": "X",
    "Launch →": "a",
    "start": "s",
    "job log": "b",
    "job log --follow": "b",
    "job clear": "x",
    "Autostart →": "u",  # `a` launches apps; `A` is a table action.
    dact.AUTOSTART_RERUN: "r",
    "autostart-profile": "p",
    dact.AUTOSTART_STATUS: "T",
    dact.AUTOSTART_CANCEL: "C",
    "Git →": "g",
    "PR →": "p",
    "Lifecycle →": "l",
    dact.SNAPSHOTS: "N",
    dact.MOUNTS: "m",
    dact.SERVICES: "V",  # lowercase `v` belongs to the table's details panel
    dact.ORCHESTRATION: "G",  # grants; `O` is the table's optimize-widths key
    dact.CONTAINER_AGENT: "i",  # `g` is Git →, `e` and `A` are table keys
    dact.AGENT_WINDOW: "Y",
    "credential-group": "c",
    "Network →": "w",
    "fork": "f",
    "rename": "R",
    "mem": "z",
    # Git →
    "merge": "m",
    "git pull": "l",
    "git push": "u",
    "git push --pr": "r",
    "git retarget": "b",
    "git diff": "d",
    # PR →
    "pr open": "p",
    "pr push": "P",
    "pr bind": "b",
    "pr unbind": "u",
    "pr fetch": "F",
    # Lifecycle → (each also alone at the root when the SSH policy hides the rest)
    "restart": "r",
    "restart-with": "W",
    "stop": "H",  # not `s`: shell and start own it, and a lone stop can sit beside them
    "destroy": "D",
    # Network → (modes take their own initial, see `_preferred_menu_key`)
    "net egress ls": "e",
    # repo menu
    "new": "n",
    "new-pr": "p",
    "accounts": "a",
    dact.REPO_AGENT: "g",
    dact.REPO_APPLY: "y",
    dact.REPO_BASE_BUILD: "b",
    dact.REPO_DISMISS_ADVISORIES: "i",
    dact.REPO_UPGRADE_ALL: "U",
    dact.DIAGNOSTICS_LABEL: "d",
    dact.REPO_PRUNE: "X",
    dact.REPO_SENT: "s",
    dact.REPO_REMOVE: "R",
    "fold": "f",
    # Diagnostics →
    dact.REPO_DOCTOR: "d",
    dact.REPO_DISK_USAGE: "u",
}

# Tokens the open menu already answers (the menu box's own key handling); their keys
# can never be an entry's own.
_MENU_HANDLED_TOKENS = frozenset(
    {"up", "down", "enter", "cancel", "quit", "help", "settings", "interrupt"}
)
_MENU_RESERVED_KEYS = frozenset(
    key
    for b in KEY_BINDINGS
    if b.token in _MENU_HANDLED_TOKENS
    for key in b.keys
    if len(key) == 1 and key.isascii() and key.isprintable()
)


def _preferred_menu_key(item: MenuItem) -> str | None:
    if isinstance(item, MenuGroup):
        return _MENU_KEYS.get(item.label)
    verb = item[1]
    if verb.startswith("net ") and verb.removeprefix("net ") in _NETWORK_MODES:
        return verb.removeprefix("net ")[0]
    return _MENU_KEYS.get(verb)


def menu_hotkeys(entries: Sequence[MenuItem]) -> list[str | None]:
    """Each entry's key at this level, parallel to ``entries``.

    Preferred keys (:data:`_MENU_KEYS`) are handed out first, in entry order,
    so a fixed key never moves because an entry above it appeared. The rest
    take the first free letter of their label, then a digit; None once those
    run out. Keys the open menu already handles are never assigned.
    """
    global_keys = {
        "global-stop-all": "s",
        "global-resume": "r",
        "global-accounts": "A",
        "global-queue": "Q",
        "global-config-edit-global": "E",
        "global-settings": "F2",
        "global-help": "h",
        "global-quit": "q",
    }
    if entries and all(isinstance(i, tuple) and i[1] in global_keys for i in entries):
        return [global_keys[i[1]] if isinstance(i, tuple) else None for i in entries]
    taken = set(_MENU_RESERVED_KEYS)
    keys: list[str | None] = [None] * len(entries)
    for i, item in enumerate(entries):
        key = _preferred_menu_key(item)
        if key is not None and key not in taken:
            keys[i] = key
            taken.add(key)
    for i, item in enumerate(entries):
        if keys[i] is not None:
            continue
        label = item.label if isinstance(item, MenuGroup) else item[0]
        candidates = [ch for ch in label.lower() if ch.isascii() and ch.isalpha()]
        key = next((ch for ch in (*candidates, *"123456789") if ch not in taken), None)
        keys[i] = key
        if key is not None:
            taken.add(key)
    return keys
