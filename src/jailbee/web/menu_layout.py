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

from typing import Literal, TypedDict


class SectionSpec(TypedDict):
    path: str
    label: str
    icon: str
    kind: Literal["group", "submenu"]


def _spec(path: str, icon: str, kind: Literal["group", "submenu"]) -> SectionSpec:
    return {"path": path, "label": path.rsplit("/", 1)[-1], "icon": icon, "kind": kind}


SECTIONS: tuple[SectionSpec, ...] = (
    _spec("Git", "git", "group"),
    _spec("PR", "pull-request", "submenu"),
    _spec("Network", "network", "submenu"),
    _spec("More", "more", "submenu"),
    _spec("More/Snapshots", "snapshot", "submenu"),
    _spec("More/Services", "service", "submenu"),
    _spec("More/Mounts", "mount", "submenu"),
    _spec("More/Orchestration", "orchestration", "submenu"),
    _spec("More/Autostart", "autostart", "submenu"),
    _spec("Lifecycle", "lifecycle", "group"),
)



def section_descriptors() -> list[dict[str, str]]:
    """`SECTIONS` as the ``ActionMenus.sections`` wire value."""
    return [
        {"path": s["path"], "label": s["label"], "icon": s["icon"], "kind": s["kind"]}
        for s in SECTIONS
    ]


_MORE_GROUPS = {
    "snapshot": "Snapshots",
    "service": "Services",
    "mount": "Mounts",
    "unmount": "Mounts",
    "orchestration": "Orchestration",
    "autostart-profile": "Autostart",
    "autostart-rerun": "Autostart",
    "autostart-status": "Autostart",
    "autostart-cancel": "Autostart",
}


def section(verb: str) -> str:
    """The container menu section path of ``verb``."""
    if verb == "extra:restart-with":
        return "Lifecycle"
    if verb.startswith("extra:"):
        label = _MORE_GROUPS.get(verb.split(":")[1])
        return f"More/{label}" if label else "More"
    if verb in {"start", "restart", "stop", "destroy", "freeze", "unfreeze"}:
        return "Lifecycle"
    if verb.startswith(("git ", "merge", "fork")):
        return "Git"
    if verb.startswith("pr "):
        return "PR"
    if verb.startswith("net "):
        return "Network"
    return "More"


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
    # Container: session and outbox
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

ICON_KEYS: frozenset[str] = frozenset(
    {
        *_VERB_ICONS.values(),
        *(icon for _, icon in _PREFIX_ICONS),
        *(spec["icon"] for spec in SECTIONS),
    }
)


def icon_key(verb: str) -> str | None:
    """The icon key of a menu ``verb``; None renders without an icon.

    Verbs are unique across the container, repository and global menus.
    """
    if verb in _VERB_ICONS:
        return _VERB_ICONS[verb]
    return next((icon for prefix, icon in _PREFIX_ICONS if verb.startswith(prefix)), None)
