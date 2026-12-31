"""Server-resolved browser menu choices; execution stays in the state service."""

from __future__ import annotations

import asyncio
import os
import secrets
import shlex
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal

import anyio.from_thread

from jailbee.dashboard import actions as dact
from jailbee.dashboard import merge as merge_rules
from jailbee.dashboard.bulk import (
    BULK_KEYS,
    BULK_LABELS,
    BULK_VERBS,
    TRACKED_VERBS,
    BulkAction,
    bulk_actions,
    bulk_argv,
    foreground_runs,
)
from jailbee.dashboard.commands import (
    check_dashboard_command,
    dashboard_action_argv,
    refusal_reason,
)
from jailbee.dashboard.menus import (
    ATTACH_VERBS,
    MenuGroup,
    MenuItem,
    container_actions_and_refusals,
    global_action_argv,
    global_actions_and_refusals,
    repository_action_argv,
    repository_actions_and_refusals,
)
from jailbee.dashboard.model import RepoTarget
from jailbee.dashboard.notifications import NotificationQueue, QueueEntry, new_entry_id
from jailbee.dashboard.questions import QuestionRouter
from jailbee.remote_ssh.router import RouteError
from jailbee.state_service.protocol import RunAction, RunActionBatch
from jailbee.web import auth_admin
from jailbee.web.menu_layout import (
    DANGER_VERBS,
    FILES_VERB,
    GROUP_ICONS,
    JOB_ACTIONS,
    ORCHESTRATION_VERB,
    SESSIONS_VERB,
    global_section,
    icon_key,
    repository_section,
)
from jailbee.web.orchestrators import Orchestrators
from jailbee.web.protocol import (
    ActionMenus,
    ActionOutput,
    ActionQuestions,
    ActionRejected,
    ActionStarted,
    ActionState,
    AnswerQuestion,
    BulkActions,
    GetBulkActions,
    QuestionAttention,
    QuestionRefused,
    RunBulkAction,
    RunMerge,
)
from jailbee.web.quick_actions import (
    JOB_LOG_VERB,
    MOUNTS_VERB,
    QUICK_PREFIX,
    QuickAction,
    quick_actions,
)
from jailbee.web.state import StaleStateError

if TYPE_CHECKING:
    from jailbee.dashboard.model import RepoGroup
    from jailbee.lifecycle import ContainerInfo
    from jailbee.state_service.protocol import ActionEntry
    from jailbee.web.context import WebContext
    from jailbee.web.protocol import RunMenuItem, StopAction


def _display_command(entry: ActionEntry) -> str:
    """Quote only the argv, replacing the bulk planner's target span."""
    argv = entry.argv
    if entry.batch_id is not None and entry.batch_members:
        for verb in BULK_VERBS:
            prefix = verb.split()
            start = len(prefix)
            end = start + len(entry.batch_members)
            if argv[:start] == prefix and argv[start:end] == entry.batch_members:
                return " ".join(["jb", *prefix, "<container>", *map(shlex.quote, argv[end:])])
    return shlex.join(["jb", *argv])


def host_environment() -> dict[str, str]:
    """The environment a browser-started action runs with: this web server's own.

    The state service runs each action with the environment its request
    carries, never its own startup shell's, so the web server sends the one it
    was started with — the host user's (`jb serve` from a login shell, or the
    user unit `jailbee remote web enable` installs with the login PATH), as the
    terminal dashboard sends its own. Nothing a browser sends reaches it; the
    state service adds the remote-session markers on top.
    """
    return dict(os.environ)


def _on_loop(
    fn: Callable[..., None], *args: Any, token: anyio.lowlevel.EventLoopToken | None = None
) -> None:
    """Run ``fn`` on the event loop: directly there, or from a threadpool worker."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        anyio.from_thread.run_sync(fn, *args, token=token)
    else:
        fn(*args)


def _terminal_only(verb: str) -> bool:
    """A container leaf the browser never offers: it needs a terminal, window or editor."""
    return (
        verb in ATTACH_VERBS
        or verb.startswith("apps ")
        or verb in {"config edit", "pr open", "agent open"}
    )


def _mount_leaf(verb: str) -> bool:
    """A per-kind mount toggle, which the web Mounts dialog lists instead."""
    return verb.startswith(("extra:mount:", "extra:unmount:"))


@dataclass(frozen=True)
class _ResolvedRun:
    """One command of a web batch, resolved and ready for the policy check."""

    argv: list[str]
    cwd: str  # the repo root the child runs in
    prefix: str
    target: str  # what the notification entry names
    members: list[str]  # the containers it acts on


def _repo_cwd(group: RepoGroup) -> str:
    """Where a child acting on ``group`` runs, as `RepoTarget` decides; refuses an orphan group."""
    target = RepoTarget.of(group)
    if target is None:
        raise ValueError("Repository unavailable")
    return str(target.cwd())


class BrowserActions:
    """One tab's opaque choices and request/run correlation, never shared by tabs."""

    def __init__(self, ctx: WebContext, device: str) -> None:
        self.ctx = ctx
        self.device = device
        # Dedicated view workers are not AnyIO workers; retain their loop token.
        self._loop_token: anyio.lowlevel.EventLoopToken | None
        try:
            self._loop_token = anyio.lowlevel.current_token()
        except RuntimeError:
            self._loop_token = None
        self.context_container: str | None = None
        self.egress_choices: dict[str, tuple[str, str | None]] = {}
        self.items: dict[str, tuple[str, str, str]] = {}
        self.ids: dict[tuple[str, str, str], str] = {}
        self.runs: dict[int, str] = {}
        self.awaiting_mount_starts: set[int] = set()
        self._bulk_menu_targets: frozenset[str] = frozenset()
        self._bulk_menu_actions: list[dict[str, str | bool | list[str]]] = []
        self.rejections: set[int] = set()
        self.last_state: ActionState | None = None
        self.action_generation: int | None = None
        self.queue = NotificationQueue()
        self.router = QuestionRouter(self.queue)
        self.attention = QuestionAttention()
        self.last_questions: ActionQuestions | None = None
        self.seen_questions: set[tuple[int, int]] = set()
        self.deferred: set[tuple[int, int]] = set()
        self.answering: dict[int, int] = {}
        self.answer_rejections: dict[int, str | None] = {}
        self.visible_entries: set[int] = set()
        self.stops: dict[int, tuple[str, str | None]] = {}
        self.entry_aliases: dict[int, int] = {}
        self.outboxes: dict[str, Any] = {}
        self.outbox_started: list[ActionStarted] = []

    def wire_id(self, entry_id: int) -> int:
        """An entry's browser handle: its own id, exact in JavaScript.

        Every dashboard now draws ids below 2**52 (`new_entry_id`). An entry
        persisted by an older terminal dashboard can still carry a 63-bit id; it
        gets a lossless alias, and its notice stays keyed by the real id.
        """
        if entry_id <= 2**53 - 1:
            return entry_id
        if entry_id not in self.entry_aliases:
            occupied = set(self.ctx.hub.source.action_entries()) | set(self.entry_aliases.values())
            alias = new_entry_id()
            while alias in occupied:
                alias = new_entry_id()
            self.entry_aliases[entry_id] = alias
        return self.entry_aliases[entry_id]

    def source_id(self, wire_id: int) -> int:
        return next(
            (source for source, alias in self.entry_aliases.items() if alias == wire_id), wire_id
        )

    def available(self) -> dict[str, list[tuple[str, str]]]:
        """Each container's runnable leaves: the run and bulk allowlist."""
        return self.container_leaves()[0]

    def container_leaves(
        self, context: str | Literal[False] | None = False, *, only: str | None = None
    ) -> tuple[dict[str, list[tuple[str, str]]], dict[str, list[tuple[str, str, str]]]]:
        """Each container's runnable leaves, and the policy-refused ones with their reason.

        The refused leaves are for display only (a disabled menu row): they
        are never part of the allowlist `run` and `bulk_plans` check against.
        ``context`` is the menu context to resolve merge rows for; by default
        this tab's own `context_container`. ``only`` limits the work to one
        container, so checking one click costs one container's menu, not the
        whole dashboard's.
        """
        context_container = self.context_container if context is False else context
        snapshot = self.ctx.hub.latest()
        result: dict[str, list[tuple[str, str]]] = {}
        refused: dict[str, list[tuple[str, str, str]]] = {}
        if snapshot is None:
            return result, refused
        for group in snapshot.groups:
            if (
                not self.ctx.scope.allows(group.prefix)
                or group.prefix in self.ctx.deps.action_policy.excluded_repos
            ):
                continue
            for container in group.containers:
                if only is not None and container.name != only:
                    continue
                leaves, refusals = container_actions_and_refusals(
                    snapshot.groups,
                    container.name,
                    remote=True,
                    ssh_policy=self.ctx.deps.action_policy.policy,
                    transport="web",
                    context_container=context_container,
                )
                result[container.name] = []
                refused[container.name] = []
                commands = dact.container_prompt_commands(
                    container, group, self.ctx.deps.action_policy.policy, transport="web"
                )
                for label, verb in leaves:
                    if _terminal_only(verb):
                        continue
                    argv = (
                        commands[verb][1]
                        if verb in commands
                        else dashboard_action_argv(verb, container.name)
                    )
                    reason = refusal_reason(
                        argv,
                        self.ctx.deps.action_policy.policy,
                        transport="web",
                        excluded_prefixes=self.ctx.scope.excluded,
                    )
                    if reason is not None:
                        refused[container.name].append((label, verb, reason))
                        continue
                    result[container.name].append((label, verb))
                refused[container.name].extend(
                    refusal for refusal in refusals if not _terminal_only(refusal[1])
                )
        return result, refused

    def menus(self) -> ActionMenus:
        commands_disabled = self.ctx.deps.action_policy.commands.mode == "disabled"
        live: set[tuple[str, str, str]] = set()

        def wire(
            kind: str,
            name: str,
            leaves: Sequence[MenuItem],
            disabled: Mapping[str, str] = MappingProxyType({}),
        ) -> list[dict[str, Any]]:
            items: list[dict[str, Any]] = []
            for entry in leaves:
                if isinstance(entry, MenuGroup):
                    group_label = entry.label.removesuffix(" →")
                    nested = wire(kind, name, list(entry.actions), disabled)
                    if not nested:
                        continue
                    for leaf in nested:
                        leaf["section"] = ""
                    group: dict[str, Any] = {"label": group_label, "items": nested}
                    if group_label in GROUP_ICONS:
                        group["icon"] = GROUP_ICONS[group_label]
                    # A container group sits at the menu's top level, like the
                    # terminal's; a repository group among its leaves' section.
                    if kind == "repository" and entry.actions:
                        group["section"] = repository_section(entry.actions[0][1])
                    items.append(group)
                    continue
                label, verb = entry
                key = (kind, name, verb)
                live.add(key)
                item_id = self.ids.setdefault(key, secrets.token_urlsafe(18))
                if kind == "container" and (
                    verb.startswith("extra:mount:") or verb.startswith("extra:unmount:")
                ):
                    continue
                item: dict[str, str | bool] = {
                    "id": item_id,
                    "label": label,
                    # A container menu has no sections: its tree is the groups.
                    "section": (
                        ""
                        if kind == "container"
                        else repository_section(verb)
                        if kind == "repository"
                        else global_section(verb)
                    ),
                    "danger": verb in DANGER_VERBS,
                }
                if verb in {
                    "git diff",
                    f"{QUICK_PREFIX}diff-target",
                    f"{QUICK_PREFIX}diff-wt",
                    "job log",
                    "job log --follow",
                    "service logs",
                    "extra:service:logs",
                    "extra:service:follow",
                    f"extra:{dact.AUTOSTART_STATUS}",
                    dact.REPO_DOCTOR,
                    dact.REPO_DISK_USAGE,
                    f"{QUICK_PREFIX}autostart-status",
                } or verb.startswith(JOB_LOG_VERB):
                    item["output"] = True
                item["target"] = name
                icon = "mount" if verb == MOUNTS_VERB else icon_key(verb)
                if icon is not None:
                    item["icon"] = icon
                if kind == "container" and verb in JOB_ACTIONS:
                    item["job_action"] = JOB_ACTIONS[verb]
                view = {
                    "global-accounts": "accounts",
                    "global-queue": "notifications",
                    "global-help": "help",
                }.get(verb)
                if kind == "global" and view:
                    item["view"] = view
                if verb == "outbox browse":
                    item["view"] = "outbox"
                if verb == MOUNTS_VERB:
                    item["view"] = "mounts"
                if kind in {"container", "repository"} and verb == "net egress ls":
                    item["view"] = "egress"
                    item["target"] = f"repo:{name}" if kind == "repository" else name
                if kind == "container" and verb in {FILES_VERB, SESSIONS_VERB}:
                    item["view"] = verb.removeprefix("view:")
                if kind == "container" and verb == ORCHESTRATION_VERB:
                    item["view"] = "orchestration"
                if verb in disabled:
                    item["disabled"] = True
                    if disabled[verb]:
                        item["reason"] = disabled[verb]
                items.append(item)
            return items

        # Browser-view items (Files, Sessions) run no command, so a container
        # keeps them even when commands are disabled or none is allowed.
        card_leaves, card_refused = self.container_leaves()
        available, refused = ({}, {}) if commands_disabled else (card_leaves, card_refused)
        editors = set() if commands_disabled else self.orchestration_offered()
        repo_leaves, repo_refused = ({}, {}) if commands_disabled else self.repository_leaves()
        global_allowed, global_refused = ([], []) if commands_disabled else self.global_leaves()
        if commands_disabled:
            # Credential assignment keeps its placement even under a read-only
            # command policy; the row explains why it cannot be selected.
            _, denied_repositories = self.repository_leaves()
            refused = {
                name: [entry for entry in entries if entry[1] == "credential-group"]
                for name, entries in card_refused.items()
            }
            repo_refused = {
                name: [entry for entry in entries if entry[1] == "credential-group"]
                for name, entries in denied_repositories.items()
            }
        from jailbee.dashboard.context_menu import MenuNode, context_menu_tree

        orchestrators = self.orchestrators()

        def quick_wire(info: ContainerInfo, group: RepoGroup) -> list[dict[str, Any]]:
            items = []
            for quick in self.quick_actions(info, group, card_leaves, card_refused, orchestrators):
                (item,) = wire(
                    "container",
                    info.name,
                    [(quick.label, quick.verb)],
                    {} if quick.reason is None else {quick.verb: quick.reason},
                )
                items.append({**item, "quick": quick.key})
            return items

        def context_wire(
            nodes: Sequence[MenuNode], group: Any = None, container: str = ""
        ) -> list[dict[str, Any]]:
            result: list[dict[str, Any]] = []
            for node in nodes:
                kind = node.context or "global"
                name = (
                    container
                    if kind in {"container", "session"}
                    else group.prefix
                    if kind == "repository" and group
                    else ""
                )
                if node.child_containers:
                    item: dict[str, Any] = {
                        "label": node.label,
                        "icon": "orchestration",
                        "items": [],
                        "child_containers": list(node.child_containers),
                    }
                elif node.children:
                    group_label = node.label.removesuffix(" ▸").removesuffix(" →")
                    children = context_wire(node.children, group, container)
                    # A group whose every leaf is dialog-only (the Mounts
                    # dialog replaces "Mounts →") is dropped, not shown empty.
                    if not children:
                        continue
                    item = {
                        "label": group_label,
                        "icon": GROUP_ICONS.get(
                            group_label,
                            {"Repository": "new", "Global": "settings", "Session": "sessions"}.get(
                                group_label, "list"
                            ),
                        ),
                        "items": children,
                        "section": node.section,
                    }
                else:
                    wired = wire(
                        kind,
                        name,
                        [(node.label, node.verb)],
                        {node.verb: node.reason} if node.reason is not None else {},
                    )
                    if not wired:
                        continue
                    item = wired[0]
                    item["section"] = node.section
                    item["target"] = f"repo:{name}" if kind == "repository" else name
                    if node.view:
                        item["view"] = node.view
                        item["icon"] = {
                            "settings": "settings",
                            "shortcuts": "help",
                            "lock": "network-strict",
                            "session-history": "sessions",
                            "more-sessions": "sessions",
                            "jump": "list",
                            "jump-end": "list",
                            "close-session": "cancel",
                            "restart-session": "restart",
                            "restart-as": "restart",
                            "orchestration": "orchestration",
                        }.get(node.view, item.get("icon", "list"))
                if node.short_title:
                    item["short_title"] = node.short_title
                if node.hotkey:
                    item["hotkey"] = node.hotkey
                item["context"] = kind
                result.append(item)
            return result

        groups = self.view_groups()
        shared: dict[str, Any] = dict(
            all_groups=groups,
            policy=self.ctx.deps.action_policy.policy,
            transport="web",
            frontend="web",
            include_ancestors=True,
            global_actions=global_allowed,
            global_refused=global_refused,
            lock_available=True,
        )
        global_actions = context_wire(context_menu_tree("global", **shared))
        repositories = {}
        containers = {}
        card: dict[str, list[dict[str, Any]]] = {}
        own_repositories = {}
        own_sessions = {}
        for group in groups:
            repo_args: dict[str, Any] = dict(
                repository_actions=repo_leaves.get(group.prefix, []),
                repository_refused=repo_refused.get(group.prefix, []),
            )
            repositories[group.prefix] = context_wire(
                context_menu_tree("repository", group=group, **repo_args, **shared), group
            )
            own_repositories[group.prefix] = context_wire(
                context_menu_tree(
                    "repository", group=group, **repo_args, **{**shared, "include_ancestors": False}
                ),
                group,
            )
            own_sessions[f"repo:{group.prefix}"] = context_wire(
                context_menu_tree(
                    "session",
                    group=group,
                    container=None,
                    **repo_args,
                    **{**shared, "include_ancestors": False},
                ),
                group,
            )
            for container in group.containers:
                card[container.name] = quick_wire(container, group)
                views, disabled = self.view_leaves().get(container.name, ([], frozenset()))
                allowed = [
                    *views,
                    *available.get(container.name, []),
                    *(
                        [("Orchestration…", ORCHESTRATION_VERB)]
                        if container.name in editors
                        else []
                    ),
                ]
                denied = [
                    *refused.get(container.name, []),
                    *(
                        (label, verb, "View unavailable")
                        for label, verb in views
                        if verb in disabled
                    ),
                ]
                allowed = [(label, verb) for label, verb in allowed if verb not in disabled]
                # The Mounts dialog (``view:mounts``) takes the terminal's
                # ``Mounts →`` slot; its per-kind leaves are the dialog's rows.
                if any(verb == "view:mounts" for _, verb in views):
                    allowed = [leaf for leaf in allowed if not _mount_leaf(leaf[1])]
                    denied = [leaf for leaf in denied if not _mount_leaf(leaf[1])]
                snapshot = self.ctx.hub.latest()
                args: dict[str, Any] = dict(
                    now=snapshot.gathered_at if snapshot else None,
                    group=group,
                    container=container.name,
                    container_actions=allowed,
                    container_refused=denied,
                    **repo_args,
                    **shared,
                )
                containers[container.name] = context_wire(
                    context_menu_tree("container", **args), group, container.name
                )
                own_sessions[container.name] = context_wire(
                    context_menu_tree("session", **{**args, "include_ancestors": False}),
                    group,
                    container.name,
                )
        self.ids = {key: value for key, value in self.ids.items() if key in live}
        self.items = {value: key for key, value in self.ids.items()}
        return ActionMenus(
            disabled=commands_disabled,
            containers=containers or None,
            card=card or None,
            repositories=repositories or None,
            global_actions=global_actions or None,
            own_repositories=own_repositories or None,
            own_sessions=own_sessions or None,
            sections=[
                {
                    "path": label,
                    "label": ""
                    if label in {"Quick", "Housekeeping", "Ancestors", "Help"}
                    else label,
                    "icon": {
                        "Quick": "list",
                        "Git": "list",
                        "Pull request": "list",
                        "Housekeeping": "list",
                        "Ancestors": "list",
                        "Create": "new",
                        "Configure": "config",
                        "Maintenance": "doctor",
                        "Base image": "base-build",
                        "Actions": "stop-all",
                        "Settings": "settings",
                        "Help": "help",
                    }[label],
                    "kind": "group",
                }
                for label in (
                    "Quick",
                    "Git",
                    "Pull request",
                    "Housekeeping",
                    "Ancestors",
                    "Create",
                    "Configure",
                    "Maintenance",
                    "Base image",
                    "Settings",
                    "Actions",
                    "Help",
                )
            ],
        )

    def orchestrators(self) -> Orchestrators:
        """Which orchestrators' names this server's viewers may read."""
        snapshot = self.ctx.hub.latest()
        return Orchestrators.of(snapshot.groups if snapshot else [], self.ctx.scope)

    def quick_actions(
        self,
        info: ContainerInfo,
        group: RepoGroup,
        leaves: Mapping[str, list[tuple[str, str]]],
        refused: Mapping[str, list[tuple[str, str, str]]],
        orchestrators: Orchestrators,
    ) -> list[QuickAction]:
        """``info``'s card actions under the current policy."""
        from jailbee.state_service.action_views import check_view_policy

        policy = self.ctx.deps.action_policy.policy
        try:
            check_view_policy(policy, "mounts")
            mounts_refusal = None
        except RouteError as error:
            mounts_refusal = f"disabled for remote use: {error}"
        return quick_actions(
            info,
            group,
            leaves=leaves.get(info.name, []),
            refused=refused.get(info.name, []),
            refusal=lambda argv: refusal_reason(
                argv, policy, transport="web", excluded_prefixes=self.ctx.scope.excluded
            ),
            mounts_refusal=mounts_refusal,
            orchestrators=orchestrators,
        )

    def _run_quick(self, message: RunMenuItem, name: str, verb: str) -> ActionStarted:
        """Resolve a card-only verb against the current snapshot and policy, then run it."""
        found = next(
            (
                (group, info)
                for group in self.view_groups()
                for info in group.containers
                if info.name == name
            ),
            None,
        )
        if found is None:
            raise ValueError("Unknown or stale menu item")
        group, info = found
        offered = self.quick_actions(info, group, {}, {}, self.orchestrators())
        action = next((a for a in offered if a.verb == verb), None)
        if action is None and verb.startswith(JOB_LOG_VERB):
            raise ValueError("That job is no longer the container's current one")
        if action is None or action.argv is None:
            raise ValueError("Unknown or stale menu item")
        if action.reason is not None:
            raise ValueError(action.reason)
        return self.start_command(
            message.request_id,
            list(action.argv),
            target=name,
            root=_repo_cwd(group),
            prefix=group.prefix,
        )

    def orchestration_offered(self) -> set[str]:
        """The containers whose menu opens the orchestration grant editor.

        A browser view, not a command: the editor runs each change through
        `web.orchestration`, which checks it again.
        """
        snapshot = self.ctx.hub.latest()
        policy = self.ctx.deps.action_policy.policy
        return {
            info.name
            for group in (snapshot.groups if snapshot else [])
            if self.ctx.scope.allows(group.prefix)
            and group.prefix not in self.ctx.deps.action_policy.excluded_repos
            for info in group.containers
            if dact.orchestration_offered(info, policy, transport="web", rows=group.containers)
        }

    def view_leaves(self) -> dict[str, tuple[list[tuple[str, str]], frozenset[str]]]:
        """Each container's browser-view items and which of them are disabled.

        Files needs the file feature, a repository directory and a running
        container; it is shown disabled otherwise. Sessions always opens.
        """
        snapshot = self.ctx.hub.latest()
        result: dict[str, tuple[list[tuple[str, str]], frozenset[str]]] = {}
        for group in snapshot.groups if snapshot else []:
            if (
                not self.ctx.scope.allows(group.prefix)
                or group.prefix in self.ctx.deps.action_policy.excluded_repos
            ):
                continue
            for container in group.containers:
                leaves = [("Sessions", SESSIONS_VERB)]
                if (
                    group.optional_mounts
                    and self.ctx.deps.action_policy.commands.mode != "disabled"
                ):
                    leaves.append(("Mounts", "view:mounts"))
                disabled: frozenset[str] = frozenset()
                if self.ctx.deps.files.enabled:
                    leaves.insert(0, ("Files", FILES_VERB))
                    if container.state != "Running" or not container.repo_dir:
                        disabled = frozenset({FILES_VERB})
                result[container.name] = (leaves, disabled)
        return result

    def filtered(
        self,
        leaves: list[tuple[str, str]],
        refused: list[tuple[str, str, str]] | None = None,
        *,
        global_menu: bool = False,
    ) -> tuple[list[tuple[str, str]], list[tuple[str, str, str]]]:
        """``leaves`` the web policy and scope still permit, and the refused ones with reasons.

        ``refused`` are leaves the menu builder already refused; they pass through.
        """
        allowed: list[tuple[str, str]] = []
        denied = list(refused or [])
        for label, verb in leaves:
            argv = global_action_argv(verb) if global_menu else repository_action_argv(verb)
            reason = (
                None
                if argv is None
                else refusal_reason(
                    argv,
                    self.ctx.deps.action_policy.policy,
                    transport="web",
                    excluded_prefixes=self.ctx.scope.excluded,
                )
            )
            if reason is None:
                allowed.append((label, verb))
            else:
                denied.append((label, verb, reason))
        return allowed, denied

    def repository_leaves(
        self,
    ) -> tuple[dict[str, list[tuple[str, str]]], dict[str, list[tuple[str, str, str]]]]:
        """Each repository's runnable leaves, and the policy-refused ones for display only."""
        snapshot = self.ctx.hub.latest()
        allowed: dict[str, list[tuple[str, str]]] = {}
        denied: dict[str, list[tuple[str, str, str]]] = {}
        for group in snapshot.groups if snapshot else []:
            if not self.ctx.scope.allows(group.prefix):
                continue
            permitted, refused = repository_actions_and_refusals(
                group, self.ctx.deps.action_policy.policy, transport="web"
            )
            allowed[group.prefix], denied[group.prefix] = self.filtered(permitted, refused)
            if group.repo_root is not None:
                reason = refusal_reason(
                    dact.repo_remove_argv(group.prefix),
                    self.ctx.deps.action_policy.policy,
                    transport="web",
                    excluded_prefixes=self.ctx.scope.excluded,
                )
                if reason is None:
                    allowed[group.prefix].append(("Remove repo…", dact.REPO_REMOVE))
                else:
                    denied[group.prefix].append(("Remove repo…", dact.REPO_REMOVE, reason))
            if (
                group.repo_root is not None
                and group.prefix not in self.ctx.deps.action_policy.excluded_repos
            ):
                count = sum((c.outbox_pr or 0) + (c.outbox_issue or 0) for c in group.containers)
                reason = refusal_reason(
                    ["outbox", "ls"],
                    self.ctx.deps.action_policy.policy,
                    transport="web",
                    excluded_prefixes=frozenset(),
                )
                if reason is None:
                    allowed[group.prefix].append((f"Outbox ({count})", "outbox browse"))
                else:
                    denied[group.prefix].append((f"Outbox ({count})", "outbox browse", reason))
        return allowed, denied

    def repositories(self) -> dict[str, list[tuple[str, str]]]:
        return self.repository_leaves()[0]

    def globals(self) -> list[tuple[str, str]]:
        return self.global_leaves()[0]

    def global_leaves(self) -> tuple[list[tuple[str, str]], list[tuple[str, str, str]]]:
        """The runnable global leaves, and the policy-refused ones for display only."""
        snapshot = self.ctx.hub.latest()
        permitted, refused = global_actions_and_refusals(
            self.ctx.deps.action_policy.policy,
            transport="web",
            frontend="web",
            remote=True,
            resumable_repos=[
                prefix
                for prefix in snapshot.resumable_repos
                if prefix is not None and self.ctx.scope.allows(prefix)
            ]
            if snapshot
            else [],
        )
        leaves, refused = self.filtered(permitted, refused, global_menu=True)
        from jailbee.state_service.action_views import check_view_policy

        try:
            check_view_policy(self.ctx.deps.action_policy.policy, "accounts")
            if not any(verb == "global-accounts" for _, verb in leaves):
                leaves.append(("Accounts", "global-accounts"))
        except RouteError as error:
            if not any(verb == "global-accounts" for _, verb, _ in refused):
                refused.append(("Accounts", "global-accounts", f"disabled for remote use: {error}"))
        return leaves, refused

    def view_groups(self) -> list[Any]:
        snapshot = self.ctx.hub.latest()
        excluded = self.ctx.scope.excluded | frozenset(self.ctx.deps.action_policy.excluded_repos)
        return [g for g in snapshot.groups if g.prefix not in excluded] if snapshot else []

    async def read_view(self, message: Any) -> Any:
        from jailbee.state_service.action_views import check_view_policy
        from jailbee.web.protocol import ActionView

        try:
            if message.view == "outbox":
                from jailbee.web.outbox import outbox_view

                return ActionView(
                    request_id=message.request_id,
                    editor=await self.ctx.view_workers.run(
                        self, lambda: outbox_view(self, message)
                    ),
                )
            if message.view == "orchestration":
                from jailbee.web.orchestration import orchestration_view

                return ActionView(
                    request_id=message.request_id,
                    editor=await self.ctx.view_workers.run(
                        self, lambda: orchestration_view(self, message.name)
                    ),
                )
            check_view_policy(self.ctx.deps.action_policy.policy, message.view)
            groups = self.view_groups()

            def scope_key(values: list[Any]) -> list[Any]:
                return [(g.prefix, g.repo_root, [c.name for c in g.containers]) for g in values]

            scope_before = scope_key(groups)
            repository_egress = message.view == "egress" and (message.name or "").startswith(
                "repo:"
            )
            if message.view == "egress" and not (
                any(g.prefix == message.name.removeprefix("repo:") for g in groups)
                if repository_egress
                else any(c.name == message.name for g in groups for c in g.containers)
            ):
                raise ValueError("Target unavailable or outside repository scope")
            excluded = sorted(
                self.ctx.scope.excluded | frozenset(self.ctx.deps.action_policy.excluded_repos)
            )
            source = self.ctx.hub.source
            reply = await self.ctx.view_workers.run(
                self, lambda: source.action_view(message.view, message.name, excluded)
            )
            if reply.error:
                raise ValueError(reply.error)
            check_view_policy(self.ctx.deps.action_policy.policy, message.view)
            if scope_before != scope_key(self.view_groups()):
                raise ValueError("Repository scope changed; refresh this view")
            rows = reply.rows
            if message.view == "mounts":
                group = next(
                    (g for g in groups if any(c.name == message.name for c in g.containers)), None
                )
                if group is None:
                    raise ValueError("Container unavailable or outside repository scope")
                rows = [self.mount_row(message.name, group, row) for row in rows]
            if message.view in {"accounts", "quota"}:
                prefixes = {g.prefix for g in groups}
                names = {c.name for g in groups for c in g.containers}
                rows = [
                    {
                        **row,
                        "repos": sorted(set(row.get("repos", [])) & prefixes),
                        "containers": sorted(set(row.get("containers", [])) & names),
                        "quota": [q for q in row.get("quota", []) if q.get("container") in names],
                    }
                    for row in rows
                    if set(row.get("repos", [])) & prefixes
                    or set(row.get("containers", [])) & names
                ]
            add = None
            if message.view == "egress" and not repository_egress:
                self.egress_choices = {
                    key: choice
                    for key, choice in self.egress_choices.items()
                    if choice[0] != message.name
                }

                def choice(entry: str | None) -> dict[str, str | bool] | None:
                    argv = self.egress_argv(message.name, entry)
                    try:
                        check_dashboard_command(
                            argv,
                            self.ctx.deps.action_policy.policy,
                            transport="web",
                            excluded_prefixes=self.ctx.scope.excluded,
                        )
                    except RouteError:
                        return None
                    item_id = secrets.token_urlsafe(18)
                    self.egress_choices[item_id] = (message.name, entry)
                    return {
                        "id": item_id,
                        "label": "Add rule" if entry is None else "Remove",
                        "section": "Network",
                        "danger": False,
                    }

                rows = [
                    {
                        **row,
                        "remove": choice(row["entry"]) if row["source"] == "container" else None,
                    }
                    for row in rows
                ]
                add = choice(None)
            return ActionView(request_id=message.request_id, rows=rows, add=add)
        except Exception as exc:
            self.audit("action_refused", "view unavailable")
            return ActionView(
                request_id=message.request_id,
                error=str(exc)
                if isinstance(exc, (ValueError, RouteError))
                else "View unavailable; retry when connected",
            )

    def mount_row(
        self,
        name: str,
        group: RepoGroup,
        row: dict[str, Any],
    ) -> dict[str, Any]:
        """A mount's facts and what may be done about it.

        Copies the named facts only: a host path the state service might send
        by mistake stops here. Only a configured kind gets an action.
        """
        kind = row["kind"]
        policy = self.ctx.deps.action_policy.policy
        result: dict[str, Any] = {
            "kind": kind,
            "category": row.get("category", "optional"),
            "description": row.get("description", ""),
            "path": row.get("path", ""),
            "attached": row.get("attached"),
            "mode": row.get("mode"),
        }
        if result["category"] == "permanent" or kind not in group.optional_mounts:
            fixed = (
                "This mount is part of the container and cannot be changed here"
                if result["category"] == "permanent"
                else "This kind is no longer in the repository's configuration,"
                " so it cannot be mounted or unmounted here"
            )
            return {
                **result,
                "mount": None,
                "mount_reason": fixed,
                "unmount": None,
                "unmount_reason": fixed,
            }
        # Publish both directions independently of attachment. The normal run
        # allowlist still checks each ID against the current snapshot and policy.
        for verb, argv in (
            ("mount", dact.mount_argv(kind, name)),
            ("unmount", dact.unmount_argv(kind, name)),
        ):
            reason = (
                "Mounting this kind is disabled by remote policy"
                if verb == "mount" and not (policy.mounts or kind in group.web_mountable)
                else refusal_reason(
                    argv, policy, transport="web", excluded_prefixes=self.ctx.scope.excluded
                )
            )
            action = None
            if reason is None:
                key = ("container", name, f"extra:{verb}:{kind}")
                item_id = self.ids.setdefault(key, secrets.token_urlsafe(18))
                self.items[item_id] = key
                action = {
                    "id": item_id,
                    # Mounting an attached kind sets a new duration.
                    "label": f"Extend {kind}"
                    if verb == "mount" and row.get("attached")
                    else f"{verb.capitalize()} {kind}",
                    "section": "",
                    "danger": False,
                }
            result[verb] = action
            result[f"{verb}_reason"] = reason
        return result

    def audit(self, event: auth_admin.AuthEventKind, source: str) -> None:
        auth_admin.record_event(
            self.ctx.deps.engine,
            event,
            clock=self.ctx.deps.clock,
            device_name=self.device,
            source=source,
        )

    @staticmethod
    def egress_argv(name: str, entry: str | None) -> list[str]:
        return (
            ["net", "egress", "add", "--container", name]
            if entry is None
            else ["net", "egress", "rm", entry, name]
        )

    def choosing(self) -> None:
        """A command was chosen. Event loop only, before the run is resolved.

        Choosing a command closes its menu; a fast prompt must not race the
        browser's overlay-removal observation."""
        self.attention = self.attention.model_copy(update={"overlay": "none"})

    def _track(
        self, ids: list[int], request_id: str, surface: str | None, await_mount_start: bool
    ) -> None:
        self.runs.update(dict.fromkeys(ids, request_id))
        if await_mount_start:
            self.awaiting_mount_starts.update(ids)
        self.router.dispatched(ids, surface=surface)

    def _untrack(self, ids: list[int]) -> None:
        for entry_id in ids:
            self.runs.pop(entry_id, None)
            self.awaiting_mount_starts.discard(entry_id)
            self.router.finished(entry_id)

    def _start(
        self,
        request_id: str,
        ids: list[int],
        send: Callable[[], None],
        originating_surface: str | None = None,
        *,
        await_mount_start: bool = False,
    ) -> None:
        """Track the runs, then dispatch them.

        `run`, `run_egress` and `run_bulk` resolve in a worker thread, but the
        run state `updates` iterates belongs to the event loop: it is changed
        there, before the dispatch, so a question the run asks at once is
        already routed as this connection's own.

        Every run comes through here, so this is where retained state is refused
        whatever path led to it; each path also asks before it resolves
        anything, or its reason would be about a target it could not find.
        """
        self.ctx.hub.require_current()
        _on_loop(
            self._track,
            ids,
            request_id,
            originating_surface,
            await_mount_start,
            token=self._loop_token,
        )
        try:
            send()
        except BaseException:
            _on_loop(self._untrack, ids, token=self._loop_token)
            raise

    def run_egress(self, message: RunMenuItem) -> ActionStarted | ActionRejected:
        try:
            self.ctx.hub.require_current()
            name, entry = self.egress_choices[message.item_id]
            group = next(
                (g for g in self.view_groups() if any(c.name == name for c in g.containers)), None
            )
            if group is None or group.repo_root is None:
                raise ValueError("Container unavailable or outside repository scope")
            argv = self.egress_argv(name, entry)
            check_dashboard_command(
                argv,
                self.ctx.deps.action_policy.policy,
                transport="web",
                excluded_prefixes=self.ctx.scope.excluded,
            )
            reply = self.ctx.hub.source.action_view("egress", name, sorted(self.ctx.scope.excluded))
            if reply.error or (
                entry is not None
                and not any(
                    row.get("entry") == entry and row.get("source") == "container"
                    for row in reply.rows
                )
            ):
                raise ValueError(reply.error or "Rule no longer removable; refresh this view")
            # Scope/policy must still hold after the state-service read
            # (`start_command` checks the policy again).
            if group not in self.view_groups():
                raise ValueError("Repository scope changed")
            return self.start_command(
                message.request_id, argv, target=name, root=group.repo_root, prefix=group.prefix
            )
        except (ValueError, RouteError, RuntimeError, OSError) as exc:
            return self.refused(message.request_id, exc)

    def menu_item(self, item_id: str) -> tuple[tuple[str, str, str], str | None] | None:
        """What a menu item id stands for, and the menu context it was drawn in.

        This tab's own dialog rows (mounts) first, then the shared menus
        (`MenuPublisher`) every connection is pushed.
        """
        own = self.items.get(item_id)
        if own is not None:
            return own, self.context_container
        return self.ctx.menus.item(item_id)

    def accept(self, message: RunMenuItem) -> ActionRejected | None:
        """The immediate answer to a run request, on the event loop: None (accepted:
        `run` resolves it next, off the loop) or the audited refusal of an item
        this server never drew. Cheap by design; every check that reads the
        policy or the snapshot stays in `run`."""
        if message.item_id in self.egress_choices or self.menu_item(message.item_id) is not None:
            return None
        try:
            # Retained state cannot say what an item that its menus dropped was.
            self.ctx.hub.require_current()
        except StaleStateError as exc:
            return self.refused(message.request_id, exc)
        return self.refused(message.request_id, ValueError("Unknown or stale menu item"))

    def run(self, message: RunMenuItem) -> ActionStarted | ActionRejected | None:
        if message.item_id in self.egress_choices:
            return self.run_egress(message)
        try:
            self.ctx.hub.require_current()
            choice = self.menu_item(message.item_id)
            if choice is None:
                raise ValueError("Unknown or stale menu item")
            (kind, name, verb), context = choice
            if kind == "container" and verb.startswith(QUICK_PREFIX):
                return self._run_quick(message, name, verb)
            if kind == "container":
                permitted, refusals = self.container_leaves(context, only=name)
                leaves = permitted.get(name, [])
                refused = refusals.get(name, [])
            elif kind == "repository":
                allowed_by_repo, refused_by_repo = self.repository_leaves()
                leaves = allowed_by_repo.get(name, [])
                refused = refused_by_repo.get(name, [])
            else:
                leaves, refused = self.global_leaves()
            # A leaf the policy refused is shown disabled, never run.
            for _, refused_verb, reason in refused:
                if refused_verb == verb:
                    raise ValueError(reason)
            if (
                verb in {"global-accounts", "outbox browse"}
                or (kind in {"container", "repository"} and verb == "net egress ls")
                or verb in {FILES_VERB, SESSIONS_VERB, ORCHESTRATION_VERB}
                or verb.startswith("view:")
            ):
                raise ValueError("This menu item opens a scoped browser view")
            if verb not in {v for _, v in leaves}:
                raise ValueError("Unknown or stale menu item")
            if kind == "repository" and verb == "new":
                raise ValueError("Use the New container form")
            snapshot = self.ctx.hub.latest()
            if kind == "global":
                argv = global_action_argv(verb)
                if argv is None:
                    raise ValueError("This menu item opens a browser view")
                root, prefix = str(Path.home()), ""
                name = "Host"
            else:
                assert snapshot is not None
                group = next(
                    g
                    for g in snapshot.groups
                    if (
                        g.prefix == name
                        if kind == "repository"
                        else any(c.name == name for c in g.containers)
                    )
                )
                if group.repo_root is None:
                    raise ValueError("Repository unavailable")
                root, prefix = group.repo_root, group.prefix
                if kind == "repository":
                    argv = (
                        dact.repo_remove_argv(prefix)
                        if verb == dact.REPO_REMOVE
                        else repository_action_argv(verb)
                    )
                else:
                    container = next(c for c in group.containers if c.name == name)
                    commands = dact.container_prompt_commands(
                        container, group, self.ctx.deps.action_policy.policy, transport="web"
                    )
                    if verb == "destroy":
                        # The browser has already confirmed the destructive action.
                        argv = bulk_argv(verb, name)
                    else:
                        argv = (
                            commands[verb][1]
                            if verb in commands
                            else dashboard_action_argv(verb, name)
                        )
            await_mount_start = kind == "container" and _mount_leaf(verb)
            started = self.start_command(
                message.request_id,
                argv,
                target=name,
                root=root,
                prefix=prefix,
                await_mount_start=await_mount_start,
            )
            # Mounts use the runner's authoritative entry or refusal, not dispatch.
            return None if await_mount_start else started
        except (ValueError, RouteError, RuntimeError, OSError) as exc:
            return self.refused(message.request_id, exc)

    def start_command(
        self,
        request_id: str,
        argv: list[str],
        *,
        target: str,
        root: str,
        prefix: str,
        originating_surface: str | None = None,
        approved_outbox: bool = False,
        await_mount_start: bool = False,
    ) -> ActionStarted:
        """Check ``argv`` against the web policy, then run it on the action runner.

        ``target`` names the run (a container, a repository or ``Host``), run
        from ``root`` in the repository ``prefix``. Audited as `action_run`;
        a refusal raises (`RouteError`, or the runner's `RuntimeError`/`OSError`)
        for the caller to answer with :meth:`refused`.
        """
        check_dashboard_command(
            argv,
            self.ctx.deps.action_policy.policy,
            transport="web",
            excluded_prefixes=self.ctx.scope.excluded,
            approved_outbox=approved_outbox,
        )
        entry_id = new_entry_id()
        request = RunAction(
            entry_id=entry_id,
            argv=argv,
            cwd=root,
            target=target,
            origin=self.device,
            transport="web",
            repo_root=root,
            prefix=prefix,
            excluded_prefixes=sorted(self.ctx.scope.excluded),
            environment=host_environment(),
            owner_id=self.ctx.hub.source.dashboard_id,
            request_id=request_id,
            approved_outbox=approved_outbox,
        )
        self._start(
            request_id,
            [entry_id],
            lambda: self.ctx.hub.source.run_action(request),
            originating_surface,
            await_mount_start=await_mount_start,
        )
        self.audit("action_run", " ".join(argv))
        return ActionStarted(request_id=request_id, entry_id=entry_id)

    def refused(self, request_id: str, exc: Exception) -> ActionRejected:
        """The audited refusal of a request, with the exception's text as its reason."""
        self.audit("action_refused", str(exc))
        return ActionRejected(request_id=request_id, reason=str(exc))

    def bulk_plans(self, targets: list[str]) -> list[BulkAction]:
        snapshot = self.ctx.hub.latest()
        available = self.available()
        names = list(dict.fromkeys(targets))
        if not snapshot or not names or any(name not in available for name in names):
            return []
        return [
            plan
            for plan in bulk_actions(
                snapshot.groups,
                names,
                remote=True,
                ssh_policy=self.ctx.deps.action_policy.policy,
                transport="web",
            )
            if not plan.skipped
            and all(plan.verb in {verb for _, verb in available[name]} for name in names)
        ]

    def bulk_menu(self, message: GetBulkActions) -> BulkActions:
        targets = frozenset(message.targets)
        snapshot = self.ctx.hub.latest()
        present = (
            {c.name for group in snapshot.groups for c in group.containers} if snapshot else set()
        )
        # Presentation only: a gather gap retains this tab's last menu. Execution
        # always calls bulk_plans again and never consults this cache.
        if targets and targets == self._bulk_menu_targets and not targets.issubset(present):
            return BulkActions(request_id=message.request_id, actions=self._bulk_menu_actions)
        actions: list[dict[str, str | bool | list[str]]] = []
        for plan in self.bulk_plans(message.targets):
            item: dict[str, str | bool | list[str]] = {
                "verb": plan.verb,
                "label": BULK_LABELS[plan.verb],
                "danger": plan.verb == "destroy",
                "hotkey": BULK_KEYS[plan.verb],
            }
            if plan.verb == "merge" and snapshot is not None:
                item["targets"] = self._merge_targets(snapshot.groups, plan.eligible)
            actions.append(item)
        self._bulk_menu_targets = targets
        self._bulk_menu_actions = actions
        return BulkActions(request_id=message.request_id, actions=actions)

    @staticmethod
    def _merge_targets(groups: Sequence[RepoGroup], sources: Sequence[str]) -> list[str]:
        """The rows ``sources`` may merge into by the shared rules; none if it cannot start."""
        rows = merge_rules.rows_of(groups)
        started = merge_rules.start(rows, sources)
        return [] if isinstance(started, str) else list(merge_rules.eligible_targets(rows, started))

    def run_merge(self, message: RunMerge) -> ActionStarted | ActionRejected:
        """Merge ``message.sources`` into ``message.targets`` by the shared rules.

        The argv is rebuilt here, never taken from the browser: every target
        must still be one the core accepts for these sources. Without
        ``--no-confirm``: the CLI asks "Merge X into Y?" over the prompt
        channel, shown by the originating tab (ADR 0003).
        """
        try:
            self.ctx.hub.require_current()
            sources = list(dict.fromkeys(message.sources))
            if not any(plan.verb == "merge" for plan in self.bulk_plans(sources)):
                raise ValueError("Selection unavailable or merge no longer allowed")
            snapshot = self.ctx.hub.latest()
            assert snapshot is not None
            rows = merge_rules.rows_of(snapshot.groups)
            started = merge_rules.start(rows, sources)
            if isinstance(started, str):
                raise ValueError(started)
            rejected = [t for t in message.targets if not merge_rules.is_eligible(rows, started, t)]
            if rejected:
                raise ValueError(f"Cannot merge into {', '.join(rejected)}")
            targets = merge_rules.order_targets(rows, set(message.targets))
            group = next(g for g in snapshot.groups if g.prefix == started.prefix)
            argv = merge_rules.merge_argv(started.sources, targets, no_confirm=False)
            run = _ResolvedRun(
                argv, _repo_cwd(group), group.prefix, ", ".join(targets), list(targets)
            )
            return self._run_resolved(message.request_id, [run], "sequential")
        except (ValueError, RouteError, RuntimeError, OSError) as exc:
            self.audit("action_refused", str(exc))
            return ActionRejected(request_id=message.request_id, reason=str(exc))

    def run_bulk(self, message: RunBulkAction) -> ActionStarted | ActionRejected:
        try:
            self.ctx.hub.require_current()
            plan = next(
                (plan for plan in self.bulk_plans(message.targets) if plan.verb == message.verb),
                None,
            )
            # Merge needs its targets: `run_merge`, from the list's merge-target mode.
            if plan is None or message.verb not in BULK_VERBS or plan.verb == "merge":
                raise ValueError("Selection unavailable or bulk action no longer allowed")
            snapshot = self.ctx.hub.latest()
            assert snapshot is not None
            resolved: list[_ResolvedRun] = []
            if plan.mode == "foreground":
                for run in foreground_runs(snapshot.groups, plan):
                    # The CLI, not a browser confirmation, owns all questions.
                    argv = [arg for arg in run.argv if arg != "--no-confirm"]
                    resolved.append(
                        _ResolvedRun(
                            argv,
                            str(run.target.cwd()),
                            run.prefix,
                            ", ".join(run.names),
                            list(run.names),
                        )
                    )
            else:
                for name in plan.eligible:
                    group = next(
                        g for g in snapshot.groups if any(c.name == name for c in g.containers)
                    )
                    argv = (
                        bulk_argv(plan.verb, name)
                        if plan.verb == "destroy"
                        else (
                            dashboard_action_argv(plan.verb, name)
                            + (["--background"] if plan.verb in TRACKED_VERBS else [])
                        )
                    )
                    resolved.append(
                        _ResolvedRun(argv, _repo_cwd(group), group.prefix, name, [name])
                    )
            return self._run_resolved(
                message.request_id,
                resolved,
                "sequential" if plan.mode == "foreground" else "parallel",
            )
        except (ValueError, RouteError, RuntimeError, OSError) as exc:
            self.audit("action_refused", str(exc))
            return ActionRejected(request_id=message.request_id, reason=str(exc))

    def _run_resolved(
        self,
        request_id: str,
        resolved: list[_ResolvedRun],
        mode: Literal["sequential", "parallel"],
    ) -> ActionStarted:
        """Policy-check and start ``resolved`` as one batch."""
        requests = []
        occupied = set(self.ctx.hub.source.action_entries()) | set(self.runs)
        batch_id = new_entry_id()
        while batch_id in occupied:
            batch_id = new_entry_id()
        occupied.add(batch_id)
        for run in resolved:
            check_dashboard_command(
                run.argv,
                self.ctx.deps.action_policy.policy,
                transport="web",
                excluded_prefixes=self.ctx.scope.excluded,
            )
            entry_id = new_entry_id()
            while entry_id in occupied:
                entry_id = new_entry_id()
            occupied.add(entry_id)
            requests.append(
                RunAction(
                    entry_id,
                    run.argv,
                    run.cwd,
                    run.target,
                    self.device,
                    "web",
                    run.cwd,
                    run.prefix,
                    excluded_prefixes=sorted(self.ctx.scope.excluded),
                    environment=host_environment(),
                    owner_id=self.ctx.hub.source.dashboard_id,
                    batch_id=batch_id,
                    batch_members=run.members,
                )
            )
        if not requests:
            raise ValueError("Repository unavailable")
        ids = [request.entry_id for request in requests]
        batch = RunActionBatch(requests, mode=mode)
        self._start(request_id, ids, lambda: self.ctx.hub.source.run_action_batch(batch))
        for request in requests:
            self.audit("action_run", " ".join(request.argv))
        return ActionStarted(request_id=request_id, entry_id=ids[0], entry_ids=ids)

    def _check_dismissable(self, entry: ActionEntry) -> None:
        """Raise unless the web policy lets this connection dismiss ``entry`` once finished.

        A dismissal is policy-checked as the entry's own command: an entry a
        terminal dashboard started (say `net loose` with `remote.web.network`
        off) is listed but may not be dismissed from the web.
        """
        check_dashboard_command(
            entry.argv,
            self.ctx.deps.action_policy.policy,
            transport="web",
            excluded_prefixes=self.ctx.scope.excluded,
        )

    def _dismissable(self, entry: ActionEntry) -> bool:
        try:
            self._check_dismissable(entry)
        except (RouteError, ValueError):
            return False
        return True

    def stop(self, message: StopAction) -> ActionRejected | None:
        """Stop a running entry's command, under the checks a dismissal makes."""
        source = self.ctx.hub.source
        entry_id = self.source_id(message.entry_id)
        entry = source.action_entries().get(entry_id)
        try:
            if self.ctx.deps.action_policy.commands.mode == "disabled":
                raise ValueError("Commands disabled")
            if entry is None or entry.finished or not self.ctx.scope.allows(entry.prefix):
                raise ValueError("Entry unavailable or already finished")
            self._check_dismissable(entry)
            before = source.action_rejection(entry.entry_id)
            source.cancel_action(entry.entry_id, cancelled=message.cancelled)
            self.stops[entry.entry_id] = (message.request_id, before)
        except (ValueError, RouteError, RuntimeError, OSError) as exc:
            self.audit("action_refused", f"stop {entry_id}: {exc}")
            return ActionRejected(request_id=message.request_id, reason=str(exc))
        self.audit("action_stop", f"entry {entry_id}")
        return None

    def set_attention(self, message: QuestionAttention) -> None:
        self.attention = message

    def answer(self, message: AnswerQuestion) -> QuestionRefused | None:
        source_id = self.source_id(message.entry_id)
        refusal = self._answer_source(message.model_copy(update={"entry_id": source_id}))
        return (
            refusal.model_copy(update={"entry_id": self.wire_id(refusal.entry_id)})
            if refusal
            else None
        )

    def _answer_source(self, message: AnswerQuestion) -> QuestionRefused | None:
        question = self.ctx.hub.source.action_questions().get(message.entry_id)
        entry = self.ctx.hub.source.action_entries().get(message.entry_id)
        reason = None
        if self.ctx.deps.action_policy.commands.mode == "disabled":
            reason = "Commands disabled"
        elif (
            entry is None
            or not self.ctx.scope.allows(entry.prefix)
            or question is None
            or question.question_id != message.question_id
        ):
            reason = "Question is no longer pending"
        elif not question.can_answer and message.disposition != "later":
            reason = question.reason or "Answer in a local dashboard"
        if reason:
            self.audit(
                "action_refused", f"question {message.entry_id}/{message.question_id}: {reason}"
            )
            return QuestionRefused(
                entry_id=message.entry_id, question_id=message.question_id, reason=reason
            )
        event: auth_admin.AuthEventKind
        key = (message.entry_id, message.question_id)
        if message.disposition == "later":
            self.deferred.add(key)
            self.router.deferred(message.entry_id)
            event = "question_later"
        else:
            self.answering[message.entry_id] = message.question_id
            self.answer_rejections[message.entry_id] = self.ctx.hub.source.action_rejection(
                message.entry_id
            )
            try:
                self.ctx.hub.source.answer_action_question(
                    message.entry_id,
                    message.question_id,
                    message.value if message.disposition == "answer" else None,
                )
            except (RuntimeError, OSError):
                reason = "Question answer unavailable"
                self.audit(
                    "action_refused", f"question {message.entry_id}/{message.question_id}: {reason}"
                )
                return QuestionRefused(
                    entry_id=message.entry_id, question_id=message.question_id, reason=reason
                )
            self.router.answered(message.entry_id)
            event = "question_answer" if message.disposition == "answer" else "question_cancel"
        self.audit(event, f"question {message.entry_id}/{message.question_id}")
        return None

    def question_updates(self) -> list[ActionQuestions]:
        source = self.ctx.hub.source
        if source.action_connection() is None:
            return []
        entries = {
            key: entry
            for key, entry in source.action_entries().items()
            if self.ctx.scope.allows(entry.prefix)
        }
        self.queue.sync_shared(
            QueueEntry(
                id=entry.entry_id,
                command=" ".join(entry.argv),
                target=entry.target,
                state=entry.state,
            )
            for entry in entries.values()
        )
        questions = []
        for question in source.action_questions().values():
            if question.entry_id not in entries:
                continue
            key = (question.entry_id, question.question_id)
            fresh = key not in self.seen_questions
            self.seen_questions.add(key)
            show = self.router.arrived(
                question.entry_id,
                question.prompt,
                on_top=self.attention.on_top,
                overlay=self.attention.overlay,
                suspended=self.attention.suspended,
                top_surface=self.attention.top_surface,
            )
            questions.append(
                {
                    "entry_id": self.wire_id(question.entry_id),
                    "question_id": question.question_id,
                    "prompt": question.prompt.to_json(),
                    "can_answer": question.can_answer,
                    "reason": question.reason,
                    "show_now": fresh and show,
                }
            )
        state = ActionQuestions(questions=questions)
        # show_now is an arrival decision, not a periodic reopening instruction.
        comparable = state.model_copy(deep=True)
        for payload in comparable.questions:
            payload["show_now"] = False
        if comparable == self.last_questions:
            return []
        self.last_questions = comparable
        return [state]

    def updates(
        self,
    ) -> list[ActionStarted | ActionRejected | ActionState | ActionOutput | QuestionRefused]:
        source = self.ctx.hub.source
        updates: list[
            ActionStarted | ActionRejected | ActionState | ActionOutput | QuestionRefused
        ] = list(self.outbox_started)
        self.outbox_started.clear()
        generation = source.action_connection()
        if generation is None:
            return updates
        if generation != self.action_generation:
            self.action_generation = generation
            self.last_state = None
        for entry_id, (request_id, before) in list(self.stops.items()):
            reason = source.action_rejection(entry_id)
            if reason and reason != before:
                self.stops.pop(entry_id)
                updates.append(ActionRejected(request_id=request_id, reason=reason))
            elif (entry := source.action_entries().get(entry_id)) is None or entry.finished:
                self.stops.pop(entry_id)
        for entry_id, question_id in list(self.answering.items()):
            reason = source.action_rejection(entry_id)
            if reason and reason != self.answer_rejections.get(entry_id):
                self.answering.pop(entry_id)
                self.audit("action_refused", f"question {entry_id}/{question_id}: {reason}")
                updates.append(
                    QuestionRefused(
                        entry_id=self.wire_id(entry_id), question_id=question_id, reason=reason
                    )
                )
        shared = source.action_entries()
        for entry_id, request_id in list(self.runs.items()):
            reason = source.action_rejection(entry_id)
            if entry_id in self.awaiting_mount_starts:
                if reason:
                    self._untrack([entry_id])
                    updates.append(self.refused(request_id, ValueError(reason)))
                elif entry_id in shared:
                    self.awaiting_mount_starts.remove(entry_id)
                    updates.append(
                        ActionStarted(request_id=request_id, entry_id=self.wire_id(entry_id))
                    )
            elif reason and entry_id not in self.rejections:
                self.rejections.add(entry_id)
                self.audit("action_refused", reason)
                updates.append(ActionRejected(request_id=request_id, reason=reason))
        entries: list[dict[str, Any]] = [
            {
                "entry_id": self.wire_id(entry.entry_id),
                "argv": entry.argv,
                "display_command": _display_command(entry),
                "batch_id": entry.batch_id,
                "batch_members": entry.batch_members,
                **(
                    {
                        "member_progress": {
                            name: {"state": member.state, "output": member.output}
                            for name, member in entry.member_progress.items()
                        }
                    }
                    if entry.member_progress
                    else {}
                ),
                "started_at": entry.started_at,
                "merge_targets": entry.merge_targets,
                "request_id": entry.request_id,
                "target": entry.target,
                "origin": entry.origin,
                "transport": entry.transport,
                "state": entry.state,
                "finished": entry.finished,
                "timestamp": entry.finished_at if entry.finished else entry.started_at,
                "status": entry.status,
                "refused": entry.refused,
                "error": entry.error,
                "output": entry.output,
                # the dismissal's own policy check: a sweep skips the entries it would refuse
                "dismissable": entry.finished or self._dismissable(entry),
            }
            for entry in shared.values()
            if self.ctx.scope.allows(entry.prefix)
        ]
        self.visible_entries.update(
            entry.entry_id for entry in shared.values() if self.ctx.scope.allows(entry.prefix)
        )
        state = ActionState(entries=entries)
        previous = self.last_state
        if state != previous:
            self.last_state = state

            # A full replacement is the atomic connect/reconnect and metadata
            # boundary. Output-only wakes can be much smaller; a changed retained
            # prefix (truncation or source replay) must replace, never append.
            def metadata(value: ActionState) -> list[dict[str, object]]:
                return [
                    {
                        key: (
                            {name: {"state": member["state"]} for name, member in item.items()}
                            if key == "member_progress"
                            else item
                        )
                        for key, item in entry.items()
                        if key != "output"
                    }
                    for entry in value.entries
                ]

            if previous is None or metadata(previous) != metadata(state):
                updates.append(state)
            else:
                outputs = []

                def add_delta(
                    entry_id: int, before: str, after: str, member: str | None = None
                ) -> None:
                    if before == after:
                        return
                    append = after.startswith(before)
                    delta = {
                        "entry_id": entry_id,
                        "offset": len(before.encode("utf-16-le")) // 2 if append else 0,
                        "text": after[len(before) :] if append else after,
                        "reset": not append,
                    }
                    if member is not None:
                        delta["member"] = member
                    outputs.append(delta)

                for old, new in zip(previous.entries, entries, strict=True):
                    add_delta(new["entry_id"], old["output"], new["output"])
                    for name, member in new.get("member_progress", {}).items():
                        add_delta(
                            new["entry_id"],
                            old["member_progress"][name]["output"],
                            member["output"],
                            name,
                        )
                updates.append(ActionOutput(outputs=outputs))
        return updates
