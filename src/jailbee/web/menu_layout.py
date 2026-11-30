"""How the browser groups and decorates the server-resolved action menus.

Grouping is data: each menu item names a slash-separated ``section`` path, and
`SECTIONS` describes each path — its label, icon key and whether it renders as
an inline group (a heading, dividers around it) or a submenu. The browser
builds its menu tree from these alone, so regrouping a menu changes this module,
not the frontend.

Icon keys are stable, semantic names (``"git-update"``, not a symbol name); the
browser maps them to bundled Material Symbols through
`frontend/src/components/ui/menu-icons.json`, which must name every key in
`ICON_KEYS`. An unknown key renders without an icon.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, TypedDict

if TYPE_CHECKING:
    from jailbee.dashboard.menus import MenuItem


class SectionSpec(TypedDict):
    path: str
    label: str
    icon: str
    kind: Literal["group", "submenu"]


def _spec(
    path: str, icon: str, kind: Literal["group", "submenu"], label: str | None = None
) -> SectionSpec:
    return {
        "path": path,
        "label": path.rsplit("/", 1)[-1] if label is None else label,
        "icon": icon,
        "kind": kind,
    }


# The container menu's one grouping, in display order: the card menu, the
# right-click menu, the details view and the read view's Container submenu all
# render it. `ordered` sorts a menu into this order, so a section's position
# here is its position on screen. A group labelled "" draws no heading.
SECTIONS: tuple[SectionSpec, ...] = (
    _spec("Open", "files", "group", ""),
    _spec("Git", "git", "group"),
    _spec("PR", "pull-request", "group", "Pull request"),
    _spec("Network", "network", "submenu"),
    _spec("More", "more", "submenu"),
    _spec("More/Snapshots", "snapshot", "submenu"),
    _spec("More/Services", "service", "submenu"),
    _spec("More/Mounts", "mount", "submenu"),
    _spec("More/Orchestration", "orchestration", "submenu"),
    _spec("More/Settings", "settings", "group", ""),
    _spec("Lifecycle", "lifecycle", "group", ""),
)

# The repository menu: create, configure, maintain, then the base image. Its
# paths sit under "Repository/" so they never meet a container path.
REPOSITORY_SECTIONS: tuple[SectionSpec, ...] = (
    # No item names "Repository" itself: this describes the parent of the
    # paths below as a heading-less group (an undescribed parent would render
    # as a "Repository" submenu).
    _spec("Repository", "new", "group", ""),
    _spec("Repository/Create", "new", "group", ""),
    _spec("Repository/Configure", "config", "group", ""),
    _spec("Repository/Maintenance", "doctor", "group", ""),
    _spec("Repository/Base image", "base-build", "group", ""),
)

# The global menu: the all-container actions under a heading, then the views
# (notifications, accounts) and the settings rows (the browser adds its own
# Settings and Keyboard shortcuts there, before Help) as heading-less groups.
GLOBAL_SECTIONS: tuple[SectionSpec, ...] = (
    _spec("Containers", "stop-all", "group"),
    _spec("Views", "notifications", "group", ""),
    _spec("Settings", "settings", "group", ""),
)
_GLOBAL_SECTION = {
    "global-resume": "Containers",
    "global-stop-all": "Containers",
    "global-queue": "Views",
    "global-accounts": "Views",
}

_REPOSITORY_SECTION = {
    "new": "Repository/Create",
    "new-pr": "Repository/Create",
    "net egress ls": "Repository/Configure",
    "agent": "Repository/Configure",
    "apply": "Repository/Configure",
    "doctor": "Repository/Maintenance",
    "disk-usage": "Repository/Maintenance",
    "prune": "Repository/Maintenance",
    "base-build": "Repository/Base image",
}


def repository_section(verb: str) -> str:
    """The repository menu section path of ``verb``."""
    return _REPOSITORY_SECTION.get(verb, "Repository/Configure")


def global_section(verb: str) -> str:
    """The global menu section path of ``verb``."""
    return _GLOBAL_SECTION.get(verb, "Settings")


# The global menu's display order; verbs not listed keep their order after these.
_GLOBAL_ORDER: tuple[str, ...] = (
    "global-resume",
    "global-stop-all",
    "global-queue",
    "global-accounts",
    "global-config-edit-global",
    "global-settings",
    "global-help",
    "global-quit",
)


def ordered_global(leaves: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Global ``(label, verb)`` leaves in the browser's display order."""
    rank = {verb: index for index, verb in enumerate(_GLOBAL_ORDER)}
    return sorted(leaves, key=lambda leaf: rank.get(leaf[1], len(rank)))


def section_descriptors() -> list[dict[str, str]]:
    """`SECTIONS` as the ``ActionMenus.sections`` wire value."""
    return [
        {"path": s["path"], "label": s["label"], "icon": s["icon"], "kind": s["kind"]}
        for s in (*SECTIONS, *REPOSITORY_SECTIONS, *GLOBAL_SECTIONS)
    ]


# Browser-only container items: they open a view and run no command.
FILES_VERB = "view:files"
SESSIONS_VERB = "view:sessions"

_MORE_GROUPS = {
    "snapshot": "Snapshots",
    "service": "Services",
    "mount": "Mounts",
    "unmount": "Mounts",
    "orchestration": "Orchestration",
}

_OPEN_VERBS = frozenset(
    {
        FILES_VERB,
        SESSIONS_VERB,
        "outbox browse",
        "outbox clear",
        "job log",
        "job log --follow",
        "job clear",
    }
)


def section(verb: str) -> str:
    """The container menu section path of ``verb``."""
    from jailbee.dashboard.menus import autostart_verb

    # Autostart leaves are grouped as ``Autostart →``; sorting them with the
    # Open entries puts the group right after the job entries, as the terminal does.
    if verb in _OPEN_VERBS or autostart_verb(verb) is not None:
        return "Open"
    if verb == "extra:restart-with":
        return "Lifecycle"
    if verb.startswith("extra:"):
        label = _MORE_GROUPS.get(verb.split(":")[1])
        return f"More/{label}" if label else "More/Settings"
    if verb in {"start", "restart", "stop", "destroy", "freeze", "unfreeze"}:
        return "Lifecycle"
    if verb == "git retarget":
        return "More/Settings"
    if verb.startswith(("git ", "merge", "fork")):
        return "Git"
    if verb.startswith(("pr ", "submodule pr ")):
        return "PR"
    if verb.startswith("net "):
        return "Network"
    return "More/Settings"


# Within a section, verbs listed here come first, in this order; the rest keep
# their resolved order, and `destroy` is always the menu's last row.
_VERB_ORDER: tuple[str, ...] = (
    FILES_VERB,
    SESSIONS_VERB,
    "outbox browse",
    "outbox clear",
    "git pull",
    "git push",
    "git push --merge",
    "git push --pr",
    "git diff",
    "merge",
    "fork",
    "pr push",
    "submodule pr push",
    "rename",
    "rename --clear",
    "credential-group",
    "git retarget",
    "start",
    "unfreeze",
    "restart",
    "extra:restart-with",
    "freeze",
    "stop",
)
_SECTION_RANK = {spec["path"]: rank for rank, spec in enumerate(SECTIONS)}
_VERB_RANK = {verb: rank for rank, verb in enumerate(_VERB_ORDER)}


def ordered(leaves: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Container ``(label, verb)`` leaves sorted into the `SECTIONS` display order."""

    def key(indexed: tuple[int, tuple[str, str]]) -> tuple[int, int, int, int]:
        index, (_, verb) = indexed
        return (
            verb == "destroy",
            _SECTION_RANK.get(section(verb), len(SECTIONS)),
            _VERB_RANK.get(verb, len(_VERB_ORDER)),
            index,
        )

    return [leaf for _, leaf in sorted(enumerate(leaves), key=key)]


DANGER_VERBS = frozenset(
    {
        "destroy",
        "prune",
        "global-stop-all",
        "outbox clear",
        "extra:snapshot:restore",
        "extra:snapshot:delete",
        "extra:autostart-cancel",
        "extra:orchestration:revoke",
    }
)

# Exact verbs first; `_PREFIX_ICONS` covers verbs carrying a name (a mount kind,
# an orchestration profile, an app).
_VERB_ICONS: dict[str, str] = {
    # Container: open
    FILES_VERB: "files",
    SESSIONS_VERB: "sessions",
    "tmux": "terminal",
    "shell": "terminal",
    "outbox browse": "outbox",
    "outbox clear": "outbox-clear",
    "job clear": "job-clear",
    "job log": "job-log",
    "job log --follow": "job-log",
    # Pull request
    "pr open": "pr-open",
    "pr push": "pr-push",
    "submodule pr push": "pr-push",
    "pr bind": "pr-bind",
    "pr unbind": "pr-unbind",
    "pr fetch": "pr-fetch",
    # Git
    "merge": "git-merge",
    "git pull": "git-pull",
    "git push": "git-update",
    "git push --pr": "pr-fetch",
    "git push --merge": "git-merge",
    "git retarget": "git-retarget",
    "git diff": "git-diff",
    "fork": "fork",
    # Container settings
    "rename": "rename",
    "rename --clear": "rename-clear",
    "mem": "memory",
    "credential-group": "credential-group",
    "extra:memory": "memory",
    "extra:agent": "agent",
    # Network
    "net strict": "network-strict",
    "net loose": "network-loose",
    "net egress ls": "egress",
    # Lifecycle
    "start": "start",
    "restart": "restart",
    "stop": "stop",
    "destroy": "destroy",
    "freeze": "stop",
    "unfreeze": "start",
    "extra:restart-with": "restart",
    # Snapshots
    "extra:snapshot:ls": "list",
    "extra:snapshot:create": "create",
    "extra:snapshot:restore": "restore",
    "extra:snapshot:delete": "delete",
    # Services
    "extra:service:ls": "list",
    "extra:service:start": "start",
    "extra:service:stop": "stop",
    "extra:service:restart": "restart",
    "extra:service:logs": "logs",
    "extra:service:follow": "logs",
    # Orchestration
    "extra:orchestration:show": "orchestration",
    "extra:orchestration:grant": "orchestration-grant",
    "extra:orchestration:revoke": "orchestration-revoke",
    "extra:orchestration:save": "save",
    "extra:orchestration:adopt": "adopt",
    "extra:orchestration:release": "release",
    # Autostart
    "extra:autostart-profile": "autostart",
    "extra:autostart-rerun": "restart",
    "extra:autostart-status": "autostart",
    "extra:autostart-cancel": "cancel",
    # Repository
    "new": "new",
    "new-pr": "new-pr",
    "agent": "agent",
    "apply": "apply",
    "doctor": "doctor",
    "disk-usage": "disk-usage",
    "prune": "prune",
    "base-build": "base-build",
    # Global
    "global-stop-all": "stop-all",
    "global-resume": "resume",
    "global-accounts": "accounts",
    "global-queue": "notifications",
    "global-config-edit-global": "config",
    "global-settings": "settings",
    "global-help": "help",
    "global-quit": "quit",
}

_PREFIX_ICONS: tuple[tuple[str, str], ...] = (
    ("extra:orchestration:profile:", "orchestration-grant"),
    ("extra:mount:", "mount"),
    ("extra:unmount:", "unmount"),
    ("apps ", "launch"),
)

# The icon of each terminal group the container and repository menus nest
# (labels without the terminal's " →" arrow, which the browser draws itself).
GROUP_ICONS: dict[str, str] = {
    "Launch": "launch",
    "Git": "git",
    "PR": "pull-request",
    "Network": "network",
    "Lifecycle": "lifecycle",
    "Autostart": "autostart",
    "Diagnostics": "doctor",
}


def grouped(leaves: list[tuple[str, str]]) -> list[MenuItem]:
    """Container leaves as the terminal dashboard groups them.

    The result is :func:`group_menu_actions` with terminal order and the
    Network group, so Restart, Stop and Destroy nest under ``Lifecycle →``
    exactly when the terminal makes that group. Leaves the terminal never groups
    (Start, Freeze, a lone Destroy) stay plain after the menu, Destroy last.
    Presentation only: no leaf is added, dropped or made eligible.
    """
    from jailbee.dashboard.menus import MenuGroup, group_menu_actions

    # The terminal names the restart-with prompt command without the web prefix.
    to_terminal = {"extra:restart-with": "restart-with"}
    to_web = {v: k for k, v in to_terminal.items()}
    renamed = [(label, to_terminal.get(verb, verb)) for label, verb in leaves]
    grouped_items = group_menu_actions(renamed, include_network=True, terminal_order=True)

    def restore(item: MenuItem) -> MenuItem:
        if isinstance(item, MenuGroup):
            return MenuGroup(item.label, tuple((n, to_web.get(v, v)) for n, v in item.actions))
        return (item[0], to_web.get(item[1], item[1]))

    result = [restore(item) for item in grouped_items]
    # The terminal drops "Clear name" (its Rename prompt clears); the browser
    # has no such prompt, so the leaf stays right after Rename.
    clear = next((leaf for leaf in leaves if leaf[1] == "rename --clear"), None)
    if clear is not None:
        rename = next((n for n, item in enumerate(result) if item == ("Rename…", "rename")), None)
        result.insert(len(result) if rename is None else rename + 1, clear)
    # Lifecycle leaves the terminal leaves ungrouped sit last, Destroy at the very end.
    tail = [i for i in result if isinstance(i, tuple) and section(i[1]) == "Lifecycle"]
    return [i for i in result if not any(i is t for t in tail)] + tail


ICON_KEYS: frozenset[str] = frozenset(
    {
        *GROUP_ICONS.values(),
        *_VERB_ICONS.values(),
        *(icon for _, icon in _PREFIX_ICONS),
        *(spec["icon"] for spec in (*SECTIONS, *REPOSITORY_SECTIONS, *GLOBAL_SECTIONS)),
    }
)


def icon_key(verb: str) -> str | None:
    """The icon key of a menu ``verb``; None renders without an icon.

    Verbs are unique across the container, repository and global menus.
    """
    if verb in _VERB_ICONS:
        return _VERB_ICONS[verb]
    return next((icon for prefix, icon in _PREFIX_ICONS if verb.startswith(prefix)), None)
