"""How the browser decorates the server-resolved action menus.

The container menu's order and grouping are not decided here: both dashboards
draw the one tree `jailbee.dashboard.menus` builds (`arrange_container_actions`
then `group_menu_actions`). This module only adds presentation: icon keys,
danger marks, and the sections of the repository and global menus. There each
item names a slash-separated ``section`` path, and `REPOSITORY_SECTIONS` /
`GLOBAL_SECTIONS` describe each path — its label, icon key and whether it
renders as an inline group (a heading, dividers around it) or a submenu.

Icon keys are stable, semantic names (``"git-update"``, not a symbol name); the
browser maps them to bundled Material Symbols through
`frontend/src/components/ui/menu-icons.json`, which must name every key in
`ICON_KEYS`. An unknown key renders without an icon.
"""

from __future__ import annotations

from typing import Literal, TypedDict

from jailbee.dashboard.menus import VIEW_VERB_PREFIX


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

# The global menu: the all-container actions under a System heading, then the views
# (notifications, accounts) and the settings rows (the browser adds its own
# Settings and Keyboard shortcuts there, before Help) as heading-less groups.
GLOBAL_SECTIONS: tuple[SectionSpec, ...] = (
    _spec("System", "stop-all", "group"),
    _spec("Views", "notifications", "group", ""),
    _spec("Settings", "settings", "group", ""),
)
_GLOBAL_SECTION = {
    "global-resume": "System",
    "global-stop-all": "System",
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
    """The repository and global sections as the ``ActionMenus.sections`` wire value."""
    return [
        {"path": s["path"], "label": s["label"], "icon": s["icon"], "kind": s["kind"]}
        for s in (*REPOSITORY_SECTIONS, *GLOBAL_SECTIONS)
    ]


# Browser-only container items: they open a view and run no command.
FILES_VERB = VIEW_VERB_PREFIX + "files"
SESSIONS_VERB = VIEW_VERB_PREFIX + "sessions"
# "Orchestration…": opens the grant editor dialog, in the terminal's slot.
ORCHESTRATION_VERB = "extra:orchestration"

DANGER_VERBS = frozenset(
    {
        "destroy",
        "prune",
        "repo-remove",
        "global-stop-all",
        "outbox clear",
        "extra:snapshot:restore",
        "extra:snapshot:delete",
        "extra:autostart-cancel",
    }
)

# Exact verbs first; `_PREFIX_ICONS` covers verbs carrying a name (a mount kind,
# an app).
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
    "extra:agent-window": "agent",
    "extra:agent-close": "cancel",
    "extra:agent-restart": "restart",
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
    "extra:orchestration": "orchestration",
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
    "repo-remove": "delete",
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

# The verbs of a container's background-job items, and the role each plays. The
# browser's notification drawer lists a job row's actions by this role, not by
# icon key or label.
JOB_ACTIONS: dict[str, Literal["log", "clear", "cancel"]] = {
    "job log": "log",
    "job log --follow": "log",
    "job clear": "clear",
    "extra:autostart-cancel": "cancel",
}

_PREFIX_ICONS: tuple[tuple[str, str], ...] = (
    ("extra:mount:", "mount"),
    ("extra:unmount:", "unmount"),
    ("apps ", "launch"),
)

# The icon of each terminal group the container and repository menus nest
# (labels without the terminal's " →" arrow, which the browser draws itself).
GROUP_ICONS: dict[str, str] = {
    "Launch": "launch",
    "Agent": "agent",
    "Git & PR": "git",
    "Git": "git",
    "PR": "pull-request",
    "Network": "network",
    "Lifecycle": "lifecycle",
    "Autostart": "autostart",
    "Snapshots": "snapshot",
    "Services": "service",
    "Mounts": "mount",
    "Orchestration": "orchestration",
    "Diagnostics": "doctor",
}


ICON_KEYS: frozenset[str] = frozenset(
    {
        *GROUP_ICONS.values(),
        *_VERB_ICONS.values(),
        *(icon for _, icon in _PREFIX_ICONS),
        *(spec["icon"] for spec in (*REPOSITORY_SECTIONS, *GLOBAL_SECTIONS)),
    }
)


def icon_key(verb: str) -> str | None:
    """The icon key of a menu ``verb``; None renders without an icon.

    Verbs are unique across the container, repository and global menus.
    """
    if verb in _VERB_ICONS:
        return _VERB_ICONS[verb]
    return next((icon for prefix, icon in _PREFIX_ICONS if verb.startswith(prefix)), None)
