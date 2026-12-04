"""Open action menus as immutable state, and the moves between them."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from rich.cells import cell_len
from rich.text import Text

from jailbee.config.models_remote import RemotePolicy
from jailbee.dashboard.commands import Transport
from jailbee.dashboard.context_menu import MenuNode, context_menu_tree
from jailbee.dashboard.menus import (
    MenuGroup,
    MenuItem,
    actions_for_container,
    arrange_container_actions,
    group_menu_actions,
)
from jailbee.dashboard.menus import _preferred_menu_key as _preferred_menu_key
from jailbee.dashboard.menus import menu_hotkeys as menu_hotkeys
from jailbee.dashboard.model import RepoGroup, _find_group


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
    tree: tuple[MenuNode, ...] = ()
    display_name: str | None = None


@dataclass
class RepoMenuState:
    """Repo-scoped actions for a selected header, distinct from container verbs."""

    repo: str
    actions: list[MenuItem]
    start_group: str | None = None
    start_index: int = 0
    direct: bool = False  # as in MenuState
    tree: tuple[MenuNode, ...] = ()


@dataclass
class GlobalMenuState:
    """Host-wide actions, independent of the selected repo or container."""

    actions: list[MenuItem]
    start_group: str | None = None
    start_index: int = 0
    direct: bool = False
    tree: tuple[MenuNode, ...] = ()


ActionMenuState = MenuState | RepoMenuState | GlobalMenuState


def _items(nodes: Sequence[MenuNode]) -> list[MenuItem]:
    """Legacy leaf/group view used by table letters and non-widget callers."""

    def leaves(children: Sequence[MenuNode]) -> list[tuple[str, str]]:
        return [
            leaf
            for child in children
            if not child.web_only
            for leaf in (leaves(child.children) if child.children else [(child.label, child.verb)])
        ]

    return [
        MenuGroup(node.label, tuple(leaves(node.children)))
        if node.children
        else (node.label, node.verb)
        for node in nodes
        if not node.web_only
    ]


def open_menu(
    groups: list[RepoGroup],
    name: str | None,
    *,
    remote: bool = False,
    ssh_policy: RemotePolicy | None = None,
    transport: Transport = "none",
    folded: frozenset[str] = frozenset(),
    all_groups: Sequence[RepoGroup] = (),
    resumable_repos: Sequence[str | None] = (),
) -> MenuState | None:
    """Capture the shared context tree for one container (orphans keep their small menu)."""
    group = _find_group(groups, name)
    if group is None or name is None:
        return None
    tree = context_menu_tree(
        "container",
        include_ancestors=False,
        group=group,
        container=name,
        policy=ssh_policy,
        transport=transport,
        remote=remote,
        folded=folded,
        all_groups=all_groups or groups,
        resumable_repos=resumable_repos,
    )
    if not tree:
        return None

    # Existing terminal pickers query their own leaf's eligibility here. Ancestors
    # never join this list: their verbs belong to another dispatch scope.
    def leaves(nodes: Sequence[MenuNode]) -> list[tuple[str, str]]:
        return [
            leaf
            for node in nodes
            if not node.verb.startswith("context:") and not node.reason
            for leaf in (leaves(node.children) if node.children else [(node.label, node.verb)])
        ]

    shared = actions_for_container(
        groups, name, remote=remote, ssh_policy=ssh_policy, transport=transport, orphans=True
    )
    shared_verbs = {verb for _, verb in shared}
    actions = arrange_container_actions(
        [*shared, *(leaf for leaf in leaves(tree) if leaf[1] not in shared_verbs)]
    )
    info = next((c for c in group.containers if c.name == name), None)
    return MenuState(name, actions, tree=tree, display_name=info.shown_name if info else name)


def open_repo_menu(
    groups: list[RepoGroup],
    prefix: str,
    folded: frozenset[str],
    *,
    ssh_policy: RemotePolicy | None = None,
    transport: Transport = "none",
    all_groups: list[RepoGroup] | None = None,
    remote: bool = False,
    resumable_repos: Sequence[str | None] = (),
) -> RepoMenuState | None:
    """Capture repository actions and the Global ancestor from the shared tree."""
    group = next((g for g in groups if g.prefix == prefix), None)
    if group is None:
        return None
    tree = context_menu_tree(
        "repository",
        include_ancestors=True,
        group=group,
        policy=ssh_policy,
        transport=transport,
        folded=folded,
        all_groups=groups if all_groups is None else all_groups,
        remote=remote,
        resumable_repos=resumable_repos,
    )
    return RepoMenuState(prefix, _items(tree), tree=tree)


def open_global_menu(
    *,
    policy: RemotePolicy | None = None,
    transport: Transport = "none",
    remote: bool = False,
    resumable_repos: Sequence[str | None] = (),
    notifications_enabled: bool | None = None,
) -> GlobalMenuState:
    tree = context_menu_tree(
        "global",
        include_ancestors=True,
        policy=policy,
        transport=transport,
        remote=remote,
        resumable_repos=resumable_repos,
    )
    if notifications_enabled is not None:
        from jailbee.dashboard.context_menu import _nodes

        toggle = _nodes(
            [
                (
                    "Desktop notifications: " + ("on" if notifications_enabled else "off"),
                    "global-toggle-notifications",
                )
            ]
        )
        index = next(
            (i + 1 for i, node in enumerate(tree) if node.verb == "global-queue"), len(tree)
        )
        tree = (*tree[:index], *toggle, *tree[index:])
    return GlobalMenuState(_items(tree), tree=tree)


def menu_nodes(menu: ActionMenuState, group: str | None = None) -> tuple[MenuNode, ...]:
    """A captured tree level. Paths use ' / ' between submenu labels."""
    nodes = menu.tree
    if not nodes:
        # Hand-built states (bulk/test callers) retain the original leaf interface.
        from jailbee.dashboard.context_menu import _nodes

        items = (
            menu.actions
            if isinstance(menu, (RepoMenuState, GlobalMenuState))
            else group_menu_actions(menu.actions, include_network=True, terminal_order=True)
        )
        nodes = _nodes(items)
    for label in group.split(" / ") if group else ():
        nodes = next((node.children for node in nodes if node.label == label), ())
    return tuple(node for node in nodes if not node.web_only)


def menu_entries(menu: ActionMenuState, group: str | None = None) -> Sequence[MenuItem]:
    """Compatibility view of one shared tree level, without losing ancestor paths."""
    items = _items(menu_nodes(menu, group))
    return tuple(items) if group else items


def table_letter_target(menu: ActionMenuState, char: str) -> tuple[str | None, int] | None:
    """Keep table accelerators stable when shared menus regroup their entries."""
    if isinstance(menu, MenuState):
        legacy = group_menu_actions(menu.actions, include_network=True, terminal_order=True)
        item = next(
            (item for item, key in zip(legacy, menu_hotkeys(legacy), strict=True) if key == char),
            None,
        )
        if item is None:
            return None
        if isinstance(item, MenuGroup):
            label = "Git & PR →" if item.label in {"Git →", "PR →"} else item.label
            verb = None
        else:
            label, verb = item
    else:
        entry = next((node for node in menu_nodes(menu) if node.key == char), None)
        if entry is None:
            return None
        label, verb = entry.label, entry.verb

    def find(path: str | None) -> tuple[str | None, int] | None:
        for index, node in enumerate(menu_nodes(menu, path)):
            if node.verb == verb if verb is not None else node.label == label:
                return (path, index) if not node.reason else None
            if node.children and not node.reason:
                nested = find(f"{path} / {node.label}" if path else node.label)
                if nested is not None:
                    return nested
        return None

    return find(None)


def menu_title(menu: ActionMenuState, group: str | None) -> str:
    """The border title of one level: ``owner →`` at the root, ``owner → Group`` inside."""
    if isinstance(menu, GlobalMenuState):
        return "Global"
    owner = menu.repo if isinstance(menu, RepoMenuState) else menu.display_name or menu.container
    return f"{owner} → {group.removesuffix(' →')}" if group else f"{owner} →"


def menu_option_text(item: MenuItem, key: str | None) -> Text:
    """One entry: its key in brackets (bold), then its label; one line."""
    label = item.label if isinstance(item, MenuGroup) else item[0]
    text = Text(no_wrap=True, overflow="ellipsis")
    text.append(f"[{key}]" if key else "   ", style="bold" if key else "")
    text.append(f" {label}")
    return text


def menu_width(menu: ActionMenuState) -> int:
    """Content cells needed by every level, including headings and refusal reasons."""

    def widths(nodes: Sequence[MenuNode]) -> list[int]:
        label_width = max(
            (
                cell_len(
                    (f"{node.label} — {node.reason}" if node.reason else node.label).removesuffix(
                        " →"
                    )
                )
                for node in nodes
            ),
            default=0,
        )
        key_width = max((cell_len(f"[{node.key}]") for node in nodes if node.key), default=0)
        return [
            label_width + key_width + 3,
            *(cell_len(node.section) for node in nodes),
            *(width for node in nodes for width in widths(node.children)),
        ]

    return max([cell_len(menu_title(menu, None)) + 2, *widths(menu_nodes(menu))])
