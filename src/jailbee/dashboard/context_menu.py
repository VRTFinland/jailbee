"""One frontend-independent context menu, including ancestors and refusals.

Sections are inline groups (dividers), children are drill-in submenus. A view
verb is presentation-only; command authorization remains at dispatch time.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal

from jailbee.config.models_remote import RemotePolicy
from jailbee.dashboard import actions as dact
from jailbee.dashboard.advisories import owing_repos
from jailbee.dashboard.commands import Transport, refusal_reason
from jailbee.dashboard.menus import (
    CREDENTIAL_GROUP,
    RESTART_WITH,
    MenuGroup,
    MenuItem,
    arrange_container_actions,
    bare_verb,
    container_actions_and_refusals,
    global_actions_and_refusals,
    group_menu_actions,
    group_repository_actions,
    menu_hotkeys,
    repository_actions_and_refusals,
    terminal_slot,
)
from jailbee.dashboard.model import RepoGroup, RepoTarget

ContextKind = Literal["session", "container", "repository", "global"]
Frontend = Literal["terminal", "web"]
Leaf = tuple[str, str]
RefusedLeaf = tuple[str, str, str]


@dataclass(frozen=True)
class MenuNode:
    """An action/view or a submenu. ``reason`` means visible but disabled.

    ``section`` names an inline group, not another navigation level. Keys are
    scoped to siblings. ``view`` identifies a browser-local action; ``web_only``
    prevents terminal adapters from displaying it. Ancestors use ``context:*``
    verbs, leaving their children's executable verbs unchanged.
    """

    label: str
    verb: str
    key: str | None
    section: str = ""
    reason: str | None = None
    web_only: bool = False
    view: str | None = None
    children: tuple[MenuNode, ...] = ()
    context: ContextKind | None = None
    child_containers: tuple[str, ...] = ()
    dynamic: bool = False  # The terminal loads this submenu when opened.
    short_title: str | None = None

    @property
    def hotkey(self) -> str | None:
        return self.key

    @property
    def kind(self) -> Literal["action", "view", "submenu"]:
        return (
            "submenu"
            if self.children or self.child_containers or self.dynamic
            else "view"
            if self.view
            else "action"
        )


# Kept for the initial consumer of the context-menu seam.
ContextMenuNode = MenuNode


def _nodes(
    items: Sequence[MenuItem], reasons: dict[str, str] | None = None
) -> tuple[MenuNode, ...]:
    reasons = reasons or {}
    result = []
    for item, key in zip(items, menu_hotkeys(items), strict=True):
        if isinstance(item, MenuGroup):
            children = _nodes(item.actions, reasons)
            result.append(
                MenuNode(
                    item.label,
                    "group:" + item.label.removesuffix(" →").lower(),
                    key,
                    children=children,
                    reason="All actions are unavailable"
                    if all(c.reason for c in children)
                    else None,
                )
            )
        else:
            label, verb = item
            view = verb.removeprefix("view:") if verb.startswith("view:") else None
            result.append(
                MenuNode(
                    label, verb, key, reason=reasons.get(verb), view=view, web_only=view is not None
                )
            )
    return tuple(result)


def _scoped(nodes: Sequence[MenuNode], context: ContextKind) -> tuple[MenuNode, ...]:
    return tuple(
        replace(node, context=context, children=_scoped(node.children, context)) for node in nodes
    )


def _repository(
    group: RepoGroup,
    policy: RemotePolicy | None,
    transport: Transport,
    frontend: Frontend,
    folded: frozenset[str],
    all_groups: Sequence[RepoGroup],
    actions: Sequence[Leaf] | None = None,
    refusals: Sequence[RefusedLeaf] = (),
) -> tuple[MenuNode, ...]:
    allowed, refused = (
        repository_actions_and_refusals(group, policy, transport=transport)
        if actions is None
        else (list(actions), list(refusals))
    )
    leaves = [*allowed, *((label, verb) for label, verb, _ in refused)]
    reasons = {verb: reason for _, verb, reason in refused}

    def add(label: str, verb: str, argv: list[str] | None = None) -> None:
        leaves.append((label, verb))
        reason = refusal_reason(argv, policy, transport=transport) if argv is not None else None
        if reason:
            reasons[verb] = reason

    if RepoTarget.of(group) is not None and frontend == "terminal" and actions is None:
        if not any(verb == CREDENTIAL_GROUP[1] for _, verb in leaves):
            add(*CREDENTIAL_GROUP, ["account", "group", "set", "x"])
        if group.advisories and transport == "none":
            add("Dismiss notice…", dact.REPO_DISMISS_ADVISORIES)
        if owing_repos(list(all_groups)) >= 2:
            add("Upgrade all repos…", dact.REPO_UPGRADE_ALL, dact.upgrade_all_argv())
    if frontend == "terminal" and actions is None:
        add("Remove repo…", dact.REPO_REMOVE, dact.repo_remove_argv(group.prefix))
        add("Unfold" if group.prefix in folded else "Fold", "fold")
    elif frontend == "web" and RepoTarget.of(group) is not None:
        add("Session history", "view:session-history")
    # "Outbox (N)" (``outbox browse``) is supplied by the web's repository
    # leaves (spec C+D); it sits after Network, before Apply.
    order = (
        "new",
        "new-pr",
        "credential-group",
        "agent",
        "net egress ls",
        "outbox browse",
        "apply",
        "doctor",
        "disk-usage",
        "prune",
        "repo-remove",
        "fold",
        "view:session-history",
        "base-build",
        "dismiss-advisories",
        "upgrade-all",
    )
    leaves.sort(key=lambda item: order.index(item[1]) if item[1] in order else len(order))
    sections = {
        "new": "Create",
        "new-pr": "Create",
        "credential-group": "Configure",
        "agent": "Configure",
        "net egress ls": "Configure",
        "outbox browse": "Configure",
        "apply": "Configure",
        "base-build": "Base image",
        "dismiss-advisories": "Base image",
        "upgrade-all": "Base image",
    }
    tree = _nodes(group_repository_actions(leaves), reasons)
    result = []
    for node in tree:
        section = (
            "Configure"
            if node.children and node.label == "Network →"
            else sections.get(node.verb, "Maintenance")
        )
        if node.verb == "view:session-history":
            node = replace(node, key="v")
        result.append(replace(node, section=section))
    return tuple(result)


def _session_nodes(
    session_items: Sequence[MenuNode],
    container: str | None,
    policy: RemotePolicy | None,
    transport: Transport,
    *,
    live: bool = False,
    frontend: Frontend = "terminal",
) -> tuple[MenuNode, ...]:
    session = (
        *session_items,
        MenuNode(
            "Recent sessions", "view:more-sessions", None, web_only=True, view="more-sessions"
        ),
        MenuNode("Jump to…", "view:jump", "j", web_only=True, view="jump"),
        MenuNode("Jump to end", "view:jump-end", None, web_only=True, view="jump-end"),
        *(
            (
                MenuNode(
                    "Restart session",
                    "view:restart-session" if transport == "web" else dact.AGENT_RESTART,
                    "X",
                    view="restart-session",
                    reason=refusal_reason(
                        dact.agent_restart_argv(container), policy, transport=transport
                    )
                    if container
                    else "Session is not live",
                ),
                MenuNode(
                    "Restart as…",
                    "view:restart-as" if transport == "web" else dact.AGENT_RESTART_AS,
                    None,
                    view="restart-as",
                    reason=refusal_reason(
                        [*dact.agent_restart_argv(container), "--choose"],
                        policy,
                        transport=transport,
                    )
                    if container
                    else "Session is not live",
                ),
            )
            if live
            else ()
        ),
        MenuNode(
            "Close session…",
            "view:close-session",
            "K",
            web_only=True,
            view="close-session",
            reason=refusal_reason(dact.agent_close_argv(container), policy, transport=transport)
            if container
            else "Session is not live",
        ),
    )
    if frontend == "web":
        order = {
            "restart-session": 0,
            "restart-as": 1,
            "close-session": 2,
            "jump": 3,
            "jump-end": 4,
            "more-sessions": 5,
        }
        session = tuple(sorted(session, key=lambda node: order.get(node.view or "", 5)))
    return _scoped(session, "session")


def _regroup_container(nodes: tuple[MenuNode, ...]) -> tuple[MenuNode, ...]:
    """Place eligible actions into shared, frontend-independent sections."""
    flat = list(nodes)
    by_label = {n.label: n for n in flat if n.children}

    def take(predicate: Callable[[MenuNode], bool]) -> list[MenuNode]:
        selected = [n for n in flat if predicate(n)]
        for n in selected:
            flat.remove(n)
        return selected

    def slot(n: MenuNode) -> str:
        return terminal_slot(n.verb)

    quick = take(
        lambda n: (
            slot(n) in {"tmux", "shell", "outbox browse", "view:files", "view:sessions", "mounts"}
        )
    )
    quick.sort(
        key=lambda n: {
            "view:files": 0,
            "view:sessions": 1,
            "tmux": 0,
            "shell": 1,
            "outbox browse": 2,
            "mounts": 3,
        }.get(slot(n), 4)
    )
    titles = {
        "tmux": "tmux",
        "shell": "Shell",
        "outbox browse": "Outbox",
        "view:files": "Files",
        "view:sessions": "Sessions",
        "mounts": "Mounts",
    }
    quick = [replace(n, section="Quick", short_title=titles[slot(n)]) for n in quick]
    agent_order = [
        "agent-window",
        "agent-restart",
        "agent-restart-as",
        "agent-close",
        "container-agent",
        "credential-group",
        "orchestration",
    ]
    agent = take(lambda n: slot(n) in agent_order)
    agent.sort(key=lambda n: agent_order.index(slot(n)))
    agent = [
        replace(n, key=None if slot(n) in {"container-agent", "agent-restart-as"} else n.key)
        for n in agent
    ]
    git = by_label.get("Git →")
    pr = by_label.get("PR →")
    take(lambda n: n is git or n is pr)
    git_order = [
        "merge",
        "git push",
        "git push --merge",
        "git pull",
        "git push --pr",
        "git retarget",
        "git diff",
    ]
    git_nodes = sorted(
        git.children if git else (), key=lambda n: git_order.index(bare_verb(n.verb))
    )
    git_nodes = [replace(n, section="Git") for n in git_nodes]
    pr_nodes = [replace(n, section="Pull request") for n in (pr.children if pr else ())]
    network = by_label.get("Network →")
    take(lambda n: n is network)
    lifecycle_group = by_label.get("Lifecycle →")
    take(lambda n: n is lifecycle_group)
    lifecycle = list(lifecycle_group.children if lifecycle_group else ())
    life_order = [
        "start",
        "restart",
        "restart-with",
        "stop",
        "destroy",
        "fork",
        "rename",
        "rename --clear",
        "snapshots",
        "autostart",
        "mem",
    ]
    lifecycle.extend(
        take(lambda n: slot(n) in life_order or n.label in {"Snapshots →", "Autostart →"})
    )

    def life_slot(n: MenuNode) -> str:
        return {"Snapshots →": "snapshots", "Autostart →": "autostart"}.get(n.label, slot(n))

    lifecycle.sort(key=lambda n: life_order.index(life_slot(n)))
    lifecycle = [
        replace(n, section="Housekeeping" if life_order.index(life_slot(n)) >= 5 else "")
        for n in lifecycle
    ]

    def group(label: str, verb: str, key: str, children: Sequence[MenuNode]) -> MenuNode:
        return MenuNode(
            label,
            verb,
            key,
            children=tuple(children),
            context="container",
            reason="All actions are unavailable"
            if children and all(n.reason for n in children)
            else None,
        )

    result = list(quick)
    for label, verb, key, children in (
        ("Agent →", "group:agent", "i", agent),
        ("Git & PR →", "group:git & pr", "g", [*git_nodes, *pr_nodes]),
        ("Network →", "group:network", "w", network.children if network else ()),
        ("Lifecycle →", "group:lifecycle", "l", lifecycle),
    ):
        if children:
            result.append(group(label, verb, key, children))
    return tuple([*result, *flat])


def context_menu_tree(
    kind: ContextKind,
    *,
    include_ancestors: bool,
    group: RepoGroup | None = None,
    container: str | None = None,
    policy: RemotePolicy | None = None,
    transport: Transport = "none",
    frontend: Frontend = "terminal",
    remote: bool = False,
    resumable_repos: Sequence[str | None] = (),
    folded: frozenset[str] = frozenset(),
    all_groups: Sequence[RepoGroup] = (),
    files_enabled: bool = False,
    lock_available: bool = False,
    session_items: Sequence[MenuNode] = (),
    container_actions: Sequence[Leaf] | None = None,
    container_refused: Sequence[RefusedLeaf] = (),
    now: datetime | None = None,
    repository_actions: Sequence[Leaf] | None = None,
    repository_refused: Sequence[RefusedLeaf] = (),
    global_actions: Sequence[Leaf] | None = None,
    global_refused: Sequence[RefusedLeaf] = (),
) -> tuple[MenuNode, ...]:
    """Build a complete context from a snapshot, without gathering or I/O.

    Container/session contexts require ``group`` and the container's name;
    repository requires ``group``. ``session_items`` supplies recent-session
    view rows (and Recent sessions) from the reader's existing session model.
    Files and Lock are feature-gated. Resume candidates must already respect
    the caller's repository scope, as with the existing global builder.
    """
    if kind == "session" and include_ancestors:
        raise ValueError("session context does not support ancestors")
    allowed, refused = (
        global_actions_and_refusals(
            policy,
            transport=transport,
            frontend=frontend,
            remote=remote,
            resumable_repos=resumable_repos,
        )
        if global_actions is None
        else (list(global_actions), list(global_refused))
    )
    reasons = {verb: reason for _, verb, reason in refused}
    order = (
        "global-stop-all",
        "global-resume",
        "global-accounts",
        "global-queue",
        "global-config-edit-global",
        "global-settings",
        "global-help",
        "global-quit",
    )
    leaves = sorted(
        [*allowed, *((label, verb) for label, verb, _ in refused)],
        key=lambda item: order.index(item[1]) if item[1] in order else len(order),
    )
    global_nodes = tuple(
        replace(
            node,
            section="System"
            if node.verb in order[:2]
            else "Views"
            if node.verb in order[2:4]
            else "Settings",
        )
        for node in _nodes(leaves, reasons)
    )
    if frontend == "web":
        local = [
            MenuNode("Settings", "view:settings", "F2", "Settings", web_only=True, view="settings")
        ]
        if lock_available:
            local.append(
                MenuNode("Lock now", "view:lock", None, "Settings", web_only=True, view="lock")
            )
        local.append(
            MenuNode(
                "Keyboard shortcuts",
                "view:shortcuts",
                "?",
                "Settings",
                web_only=True,
                view="shortcuts",
            )
        )
        # The local editor remains terminal-only; disclose it without minting
        # a runnable web command (and let the browser hide unavailable leaves).
        config = MenuNode(
            "Global config",
            "global-config-edit-global",
            "E",
            "Settings",
            reason="Open global config from a local terminal",
        )
        web_order = {
            "view:settings": 0,
            "global-accounts": 1,
            "global-config-edit-global": 2,
            "view:lock": 3,
            "view:shortcuts": 4,
            "global-stop-all": 5,
            "global-resume": 6,
            "global-help": 7,
        }
        global_nodes = tuple(
            replace(
                node,
                section="Actions"
                if node.verb in {"global-stop-all", "global-resume"}
                else "Help"
                if node.verb == "global-help"
                else "Settings",
            )
            for node in sorted(
                [*(node for node in global_nodes if node.verb != "global-queue"), *local, config],
                key=lambda node: web_order.get(node.verb, len(web_order)),
            )
        )
    if kind == "global":
        return _scoped(global_nodes, "global")
    global_nodes = _scoped(global_nodes, "global")
    if group is None:
        raise ValueError(f"{kind} context requires a repository group")
    repository = _scoped(
        _repository(
            group,
            policy,
            transport,
            frontend,
            folded,
            all_groups or (group,),
            repository_actions,
            repository_refused,
        ),
        "repository",
    )
    global_parent = MenuNode(
        "Global ▸", "context:global", ".", children=global_nodes, context="global"
    )
    if kind == "repository":
        return (
            (*repository, replace(global_parent, section="Ancestors"))
            if include_ancestors
            else repository
        )
    if kind not in ("container", "session"):
        raise ValueError(f"Unsupported context: {kind}")
    row = next((row for row in group.containers if row.name == container), None)
    if row is None and kind == "session" and frontend == "web":
        return _scoped(
            _session_nodes(session_items, None, policy, transport, frontend=frontend), "session"
        )
    if row is None:
        raise ValueError("Container context requires a container in its repository group")
    is_web = frontend == "web"
    allowed, refused = (
        container_actions_and_refusals(
            [group],
            container,
            remote=remote or is_web,
            ssh_policy=policy,
            transport=transport,
            orphans=not is_web,
        )
        if container_actions is None
        else (list(container_actions), list(container_refused))
    )
    reasons = {verb: reason for _, verb, reason in refused}
    leaves = [*allowed, *((label, verb) for label, verb, _ in refused)]
    # Rebuild the eligible order without the caller's policy; web-only PR and
    # picker leaves are produced only by the web builder.
    canonical, canonical_refused = container_actions_and_refusals(
        [group],
        container,
        remote=remote or is_web,
        ssh_policy=RemotePolicy(network=True, mounts=True) if is_web else None,
        transport="web" if is_web else "none",
        orphans=not is_web,
    )
    canonical.extend((label, verb) for label, verb, _ in canonical_refused)
    rank = {verb: index for index, (_, verb) in enumerate(canonical)}
    positions = [index for index, (_, verb) in enumerate(leaves) if verb in rank]
    ordered = sorted((leaves[index] for index in positions), key=lambda leaf: rank[leaf[1]])
    for index, leaf in zip(positions, ordered, strict=True):
        leaves[index] = leaf
    if RepoTarget.of(group) is None:
        return _nodes(leaves, reasons)
    if not is_web and container_actions is None:
        extras = dact.container_extras(
            row,
            group.optional_mounts,
            None,
            transport="none",
            remote_mountable=group.remote_mountable,
            rows=group.containers,
            services=group.autostart_services,
        )
        extra_leaves = [*extras.after_job, *extras.before_network]
        if row.state in ("Running", "Stopped"):
            extra_leaves.append(RESTART_WITH)
        if group.autostart_profiles:
            extra_leaves.append(("Profile…", dact.AUTOSTART_PROFILE))
        extra_leaves.append(CREDENTIAL_GROUP)
        argv_for = {
            dact.SNAPSHOTS: dact.snapshot_ls_argv(row.name),
            dact.MOUNTS: ["mount", "x", row.name],
            dact.SERVICES: dact.service_ls_argv(row.name),
            dact.ORCHESTRATION: dact.orchestrate_grant_argv(row.name),
            dact.CONTAINER_AGENT: dact.container_agent_argv(row.name),
            dact.AGENT_WINDOW: dact.agent_window_argv(row.name),
            dact.AGENT_CLOSE: dact.agent_close_argv(row.name),
            dact.AGENT_RESTART: dact.agent_restart_argv(row.name),
            dact.AGENT_RESTART_AS: [*dact.agent_restart_argv(row.name), "--choose"],
            dact.AUTOSTART_RERUN: dact.autostart_rerun_argv(row.name),
            dact.AUTOSTART_STATUS: dact.autostart_status_argv(row.name),
            dact.AUTOSTART_CANCEL: dact.autostart_cancel_argv(row.name),
            "restart-with": ["restart", "--choose-options", row.name],
            dact.AUTOSTART_PROFILE: ["autostart", "profile", row.name, "x"],
            "credential-group": ["account", "group", "use", "x", "y"],
        }
        permitted_extras = dact.container_extras(
            row,
            group.optional_mounts,
            policy,
            transport=transport,
            remote_mountable=group.remote_mountable,
            rows=group.containers,
            services=group.autostart_services,
        )
        usable = {
            verb for _, verb in (*permitted_extras.after_job, *permitted_extras.before_network)
        }
        for label, verb in extra_leaves:
            leaves.append((label, verb))
            reason = refusal_reason(argv_for[verb], policy, transport=transport)
            if verb in {dact.MOUNTS, dact.ORCHESTRATION} and verb in usable:
                reason = None  # The picker may allow revocation but not widening.
            if reason:
                reasons[verb] = reason
    items = group_menu_actions(
        arrange_container_actions(leaves),
        include_network=True,
        terminal_order=True,
        clear_name=is_web,
    )
    nodes = _scoped(_nodes(items, reasons), "container")
    if is_web:
        views = {"view:files": ("F", "files"), "view:sessions": ("e", "sessions")}
        nodes = tuple(
            replace(n, key=views[n.verb][0])
            if n.verb in views
            else replace(n, verb="view:orchestration", view="orchestration", web_only=True)
            if n.verb == dact.ORCHESTRATION
            else replace(n, view="restart-session")
            if terminal_slot(n.verb) == dact.AGENT_RESTART
            else replace(n, view="restart-as")
            if terminal_slot(n.verb) == dact.AGENT_RESTART_AS
            else n
            for n in nodes
        )
    if not is_web:
        dynamic = {dact.SNAPSHOTS, dact.MOUNTS, dact.SERVICES, dact.ORCHESTRATION}
        nodes = tuple(
            replace(n, label=n.label.removesuffix("…") + " →", dynamic=True)
            if n.verb in dynamic
            else n
            for n in nodes
        )
    nodes = _regroup_container(nodes)
    if is_web and kind == "container":
        from jailbee.dashboard.sorting import container_activity_key

        children = [
            child
            for visible_group in (all_groups or (group,))
            for child in visible_group.containers
            if child.child is not None
            and child.child.orchestrator == row.name
            and child.name != row.name
        ]
        if children:
            timestamp = now or datetime.now(UTC)
            children.sort(key=lambda child: container_activity_key(child, now=timestamp))
            nodes = (
                MenuNode(
                    f"Child containers ({len(children)})",
                    "view:child-containers",
                    None,
                    web_only=True,
                    child_containers=tuple(child.name for child in children),
                    context="container",
                ),
                *nodes,
            )
    if not include_ancestors:
        return (
            _scoped(
                _session_nodes(
                    session_items,
                    row.name,
                    policy,
                    transport,
                    live=row.state == "Running" and any(a.session_ids for a in row.agent_status),
                    frontend=frontend,
                ),
                "session",
            )
            if kind == "session"
            else nodes
        )
    ancestors = (
        MenuNode(
            "Repository ▸", "context:repository", ",", children=repository, context="repository"
        ),
        global_parent,
    )
    return (*nodes, *(replace(node, section="Ancestors") for node in ancestors))
