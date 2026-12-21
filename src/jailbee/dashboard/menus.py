"""What can be done to a container or repo: action lists, verb sets and gates.

Frontend-agnostic: the terminal menus and the web action menu both read it.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from jailbee.config.models_remote import RemotePolicy
from jailbee.dashboard import actions as dact
from jailbee.dashboard.commands import (
    Transport,
    dashboard_action_argv,
    refusal_reason,
    remote_unlocks,
)
from jailbee.dashboard.model import AppMenuEntry, RepoGroup, RepoTarget, Row, _find_group

if TYPE_CHECKING:
    from jailbee.git_status import GitStatus


_NETWORK_MODES: tuple[str, ...] = ("strict", "loose")


@dataclass(frozen=True)
class MenuContext:
    """Everything :func:`menu_actions` needs to know about one row.

    Assembled by :func:`actions_for_container` from a ``ContainerInfo`` +
    ``RepoGroup`` pair. A dataclass rather than a tenth keyword argument: the
    call sites had already stopped being readable, and every field here is a
    plain fact about the row rather than an option.

    ``has_job`` is "there is a background-job row at all" (what makes the log
    worth offering); ``job_running`` is "its worker is still alive" (what makes
    ``--follow`` the right form); ``job_clearable`` is the failed/stale case
    that "Clear failed job" corrects.

    ``pr_author`` splits the PR containers the way the PR column's ``↓`` marker
    already does: False is a container built from someone else's PR (a review),
    True one whose PR jailbee opened from the container's own branch.

    ``apps`` mirrors the repo's GUI app registry (sourced from
    ``RepoGroup.apps``) rather than two integration switches — one
    "Launch <label>" entry appears per :class:`AppMenuEntry`, in order.

    ``remote`` is a remote SSH session (see :func:`run`), which gets no app
    launches: a GUI app would open on the host's display, not the client's.
    ``gui_remote`` (``remote.ssh.rdp``, or ``remote.ssh.waypipe`` in a waypipe
    session) lets a remote session launch apps, which then draw on the shared
    RDP display (rdp) or on the client (waypipe session).
    """

    state: str
    has_repo: bool
    mode: str = "clone"
    apps: list[AppMenuEntry] = field(default_factory=list)
    current_network: str | None = None
    pr_number: int | None = None
    pr_author: bool = False
    pr_push_match: int | Literal["absent"] | None = None
    job_clearable: bool = False
    has_job: bool = False
    job_running: bool = False
    git_status: GitStatus | None = None
    remote: bool = False
    gui_remote: bool = False
    alias: str | None = None
    memory_limit: str | None = None
    memory_override: bool = False
    sent_count: int = 0
    # Store counts (`ContainerInfo.outbox_pr` / `outbox_issue`); known for
    # stopped and mount rows too, unlike `git_status`.
    outbox_pr: int | None = None
    outbox_issue: int | None = None
    context_container: str | None = None
    container_name: str | None = None
    container_label: str | None = None
    context_label: str | None = None


@dataclass(frozen=True)
class MenuGroup:
    """A presentation-only submenu of already permitted action leaves."""

    label: str
    actions: tuple[tuple[str, str], ...]


MenuItem = tuple[str, str] | MenuGroup


def global_action_argv(verb: str) -> list[str] | None:
    """The CLI command behind a host-wide action; UI-only entries have none."""
    commands = {
        "global-stop-all": ["stop", "--all"],
        "global-resume": ["resume"],
        "global-accounts": ["account", "ls"],
        "global-config-edit-global": ["config", "edit", "--global"],
    }
    return commands.get(verb)


def repository_action_argv(verb: str) -> list[str]:
    """Repository actions leave missing values to the command's prompt channel."""
    return {
        "new-pr": ["new", "--pr", "0"],
        "agent": dact.agent_use_argv(),
        "credential-group": ["account", "group", "set"],
        "base-build": dact.base_build_argv(),
        "net egress ls": ["net", "egress", "ls", "--repo"],
    }.get(verb, verb.split())


def repository_menu_actions(
    group: RepoGroup, policy: RemotePolicy, *, transport: Transport
) -> list[tuple[str, str]]:
    """Command-backed repository leaves, without terminal editors or local pickers."""
    return repository_actions_and_refusals(group, policy, transport=transport)[0]


def repository_actions_and_refusals(
    group: RepoGroup, policy: RemotePolicy | None, *, transport: Transport
) -> tuple[list[tuple[str, str]], list[tuple[str, str, str]]]:
    """The permitted repository leaves and the refused ``(label, verb, reason)`` ones."""
    if RepoTarget.of(group) is None:
        return [], []
    extras = dact.repo_extras(policy, transport=transport, keep_refused=True)
    leaves = [
        ("New container…", "new"),
        ("New from PR…", "new-pr"),
        ("Credential group…", "credential-group"),
        ("Egress…", "net egress ls"),
        ("Agent…", dact.REPO_AGENT),
    ]
    leaves.extend([extras.apply] if extras.apply else [])
    leaves.extend(extras.diagnostics)
    leaves.extend([extras.prune] if extras.prune else [])
    if any(advisory.action == "base_build" for advisory in group.advisories):
        leaves.append(("Build base image…", dact.REPO_BASE_BUILD))
    return _split_refusals(leaves, repository_action_argv, policy, transport=transport)


def _split_refusals(
    leaves: Sequence[tuple[str, str]],
    argv_of: Callable[[str], list[str] | None],
    policy: RemotePolicy | None,
    *,
    transport: Transport,
) -> tuple[list[tuple[str, str]], list[tuple[str, str, str]]]:
    """Split ``leaves`` by the transport's policy; a leaf with no command is permitted."""
    permitted_leaves: list[tuple[str, str]] = []
    refused: list[tuple[str, str, str]] = []
    for label, verb in leaves:
        argv = argv_of(verb)
        reason = None if argv is None else refusal_reason(argv, policy, transport=transport)
        if reason is None:
            permitted_leaves.append((label, verb))
        else:
            refused.append((label, verb, reason))
    return permitted_leaves, refused


# The repository menu's groups: label and member verbs. Each group sits where
# its first leaf would, on the terminal and the web alike.
_REPOSITORY_GROUPS: tuple[tuple[str, frozenset[str]], ...] = (
    ("Network →", frozenset({"net egress ls"})),
    (dact.DIAGNOSTICS_LABEL, frozenset({dact.REPO_DOCTOR, dact.REPO_DISK_USAGE})),
)


def group_repository_actions(actions: Sequence[MenuItem]) -> list[MenuItem]:
    """Repository leaves with ``Network →`` and ``Diagnostics →`` nested.

    Each group takes the place of its first leaf and keeps its leaves' order.
    Presentation only: no leaf is added, dropped or made eligible.
    """
    result: list[MenuItem] = []
    for item in actions:
        label = next(
            (
                label
                for label, verbs in _REPOSITORY_GROUPS
                if isinstance(item, tuple) and item[1] in verbs
            ),
            None,
        )
        if label is None:
            result.append(item)
        elif not any(isinstance(i, MenuGroup) and i.label == label for i in result):
            verbs = dict(_REPOSITORY_GROUPS)[label]
            members = tuple(i for i in actions if isinstance(i, tuple) and i[1] in verbs)
            result.append(MenuGroup(label, members))
    return result


def terminal_config_edit_available(*, remote: bool, transport: Transport) -> bool:
    """The terminal editor needs a local terminal, not a remote hand-off."""
    return not remote and transport == "none"


def global_menu_actions(
    policy: RemotePolicy | None = None,
    *,
    transport: Transport = "none",
    frontend: Literal["terminal", "web"] = "terminal",
    remote: bool = False,
    resumable_repos: Sequence[str | None] = (),
) -> list[tuple[str, str]]:
    """Global leaves, filtered by command policy and snapshot resume candidates."""
    return global_actions_and_refusals(
        policy,
        transport=transport,
        frontend=frontend,
        remote=remote,
        resumable_repos=resumable_repos,
    )[0]


def global_actions_and_refusals(
    policy: RemotePolicy | None = None,
    *,
    transport: Transport = "none",
    frontend: Literal["terminal", "web"] = "terminal",
    remote: bool = False,
    resumable_repos: Sequence[str | None] = (),
) -> tuple[list[tuple[str, str]], list[tuple[str, str, str]]]:
    """The permitted global leaves and the refused ``(label, verb, reason)`` ones."""
    from jailbee.remote_ssh.repo_scope import scope_for_session

    excluded: set[str] = set()
    if transport != "none":
        excluded.update(scope_for_session().excluded)
        if policy is not None:
            excluded.update(policy.excluded_repos)
    resumable = any(
        transport == "none" or (prefix is not None and prefix not in excluded)
        for prefix in resumable_repos
    )
    items = [
        ("Stop all…", "global-stop-all"),
        ("Resume…", "global-resume"),
        ("Accounts", "global-accounts"),
        ("Notifications", "global-queue"),
        ("Global config", "global-config-edit-global"),
        ("Settings", "global-settings"),
        ("Help", "global-help"),
        ("Quit", "global-quit"),
    ]
    offered = [
        item
        for item in items
        if not (item[1] == "global-resume" and not resumable)
        and not (
            frontend == "web" and item[1] in {"global-quit", "global-settings", "global-queue"}
        )
        and not (
            item[1] == "global-config-edit-global"
            and (
                frontend == "web"
                or not terminal_config_edit_available(remote=remote, transport=transport)
            )
        )
    ]
    return _split_refusals(offered, global_action_argv, policy, transport=transport)


_PR_MENU_VERBS = frozenset(
    {
        "pr open",
        "pr push",
        "pr bind",
        "pr unbind",
        "pr fetch",
        "submodule pr push",
        "review apply",
    }
)
_GIT_MENU_VERBS = frozenset(
    {
        "merge",
        "git pull",
        "git push",
        # Web only: the explicit merge mode of the base update.
        "git push --merge",
        "git push --pr",
        "git retarget",
        "git diff",
    }
)
# The ``Autostart →`` group: its leaves' verbs and labels, in display order.
# A web leaf names the same verb behind `dact.PROMPT_COMMAND_PREFIX`.
AUTOSTART_MENU_LABELS: dict[str, str] = {
    dact.AUTOSTART_RERUN: "Re-run…",
    dact.AUTOSTART_STATUS: "Status",
    dact.AUTOSTART_CANCEL: "Cancel…",
    dact.AUTOSTART_PROFILE: "Profile…",
}


def bare_verb(verb: str) -> str:
    """``verb`` as the terminal names it: a web leaf prefixes its prompt
    commands with `dact.PROMPT_COMMAND_PREFIX`. Every grouping rule that
    matches such a verb goes through here, so both frontends group alike."""
    if verb.startswith(("merge-from:", "merge-into:")):
        return "merge"
    return verb.removeprefix(dact.PROMPT_COMMAND_PREFIX)


def autostart_verb(verb: str) -> str | None:
    """The `AUTOSTART_MENU_LABELS` key ``verb`` stands for, on either frontend."""
    base = bare_verb(verb)
    return base if base in AUTOSTART_MENU_LABELS else None


# Legacy apply leaves only ever exist with pending work: the terminal hoists
# them. "Outbox" is offered unless both outboxes are known to be empty, and
# `menu_actions` places it by its count.
_PENDING_APPLY_VERBS = frozenset({"review apply", "issue apply"})
_SESSION_VERBS = frozenset({"tmux", "shell"})


# Browser prompt-command families that stand for one terminal entry opening a
# picker of its own (``Snapshots…``): the browser shows the family as a submenu
# in that entry's place. By bare-verb prefix: the terminal verb whose slot the
# family takes, and the submenu's label.
_PICKER_FAMILIES: tuple[tuple[str, str, str], ...] = (
    ("snapshot:", dact.SNAPSHOTS, "Snapshots →"),
    ("mount:", dact.MOUNTS, "Mounts →"),
    ("unmount:", dact.MOUNTS, "Mounts →"),
    ("service:", dact.SERVICES, "Services →"),
    ("orchestration:", dact.ORCHESTRATION, "Orchestration →"),
)
_PICKER_GROUP_SLOTS = {label: slot for _, slot, label in _PICKER_FAMILIES}
# Single browser prompt-command leaves named apart from their terminal entry.
_PROMPT_SLOTS = {"agent": dact.CONTAINER_AGENT}
# A browser-only leaf that opens a browser view (Files, Sessions) runs no command.
VIEW_VERB_PREFIX = "view:"
# Browser views that replace a terminal entry and take its slot: the web
# Mounts dialog stands where the terminal has ``Mounts →``.
_VIEW_SLOTS = {VIEW_VERB_PREFIX + "mounts": dact.MOUNTS}


def _picker_family(verb: str) -> tuple[str, str] | None:
    """(terminal verb, submenu label) of a browser picker-family leaf, else None."""
    if not verb.startswith(dact.PROMPT_COMMAND_PREFIX):
        return None
    base = bare_verb(verb)
    return next(((slot, label) for p, slot, label in _PICKER_FAMILIES if base.startswith(p)), None)


def terminal_slot(verb: str) -> str:
    """The terminal menu entry a leaf takes the place of.

    A browser prompt-command leaf stands in for the terminal entry it replaces
    (``extra:snapshot:ls`` for ``Snapshots…``, ``extra:agent`` for ``Agent for
    this container…``, ``extra:restart-with`` for ``Restart with…``); every
    other leaf is its own slot. Both frontends place and group leaves by slot,
    which is what keeps their menus one tree.
    """
    family = _picker_family(verb)
    if family is not None:
        return family[0]
    if verb in _VIEW_SLOTS:
        return _VIEW_SLOTS[verb]
    base = bare_verb(verb)
    return _PROMPT_SLOTS.get(base, base) if base != verb else verb


def group_menu_actions(
    actions: Sequence[tuple[str, str]],
    *,
    include_network: bool = False,
    terminal_order: bool = False,
    clear_name: bool = False,
) -> list[MenuItem]:
    """Group filtered Launch, PR and Git leaves; optionally group Network for the TUI.

    Relative order within each submenu and among ungrouped leaves is retained;
    this function never changes eligibility or adds executable verbs.

    ``terminal_order`` is the container menu both dashboards draw, see
    :func:`_terminal_order`; it also gathers the browser's picker families
    (`_PICKER_FAMILIES`) into one submenu each. It is opt-in: without it the
    list keeps its canonical order. ``clear_name`` keeps the "Clear name" leaf,
    which the terminal drops because its Rename prompt clears; the browser has
    no such prompt.
    """
    pr_verbs = _PR_MENU_VERBS - _PENDING_APPLY_VERBS if terminal_order else _PR_MENU_VERBS
    launch_actions = tuple(action for action in actions if action[0].startswith("Launch "))
    pr_actions = tuple(action for action in actions if action[1] in pr_verbs)
    git_actions = tuple(action for action in actions if bare_verb(action[1]) in _GIT_MENU_VERBS)
    network_actions = tuple(action for action in actions if action[1].startswith("net "))
    autostart_actions = tuple(
        (label, action[1])
        for base, label in AUTOSTART_MENU_LABELS.items()
        for action in actions
        if autostart_verb(action[1]) == base
    )
    result: list[MenuItem] = []
    seen: set[str] = set()
    for action in actions:
        verb = action[1]
        # Single-container Rename owns clearing; retain the leaf for bulk eligibility.
        if verb == "rename --clear" and not clear_name:
            continue
        family = _picker_family(verb) if terminal_order else None
        if family is not None:
            if family[1] not in seen:
                members = tuple(a for a in actions if _picker_family(a[1]) == family)
                result.append(MenuGroup(family[1], members))
                seen.add(family[1])
        elif action[0].startswith("Launch "):
            if "launch" not in seen:
                result.append(MenuGroup("Launch →", launch_actions))
                seen.add("launch")
        elif verb in pr_verbs:
            if "pr" not in seen:
                result.append(MenuGroup("PR →", pr_actions))
                seen.add("pr")
        elif bare_verb(verb) in _GIT_MENU_VERBS:
            if "git" not in seen:
                result.append(MenuGroup("Git →", git_actions))
                seen.add("git")
        elif terminal_order and autostart_verb(verb) is not None:
            if "autostart" not in seen:
                result.append(MenuGroup("Autostart →", autostart_actions))
                seen.add("autostart")
        elif include_network and verb.startswith("net "):
            if "network" not in seen:
                result.append(MenuGroup("Network →", network_actions))
                seen.add("network")
        else:
            result.append(action)
    return _terminal_order(result) if terminal_order else result


def _terminal_order(items: list[MenuItem]) -> list[MenuItem]:
    """The terminal dashboard's arrangement of already grouped menu items.

    Pending apply leaves lead and ``Launch →`` follows the session entry.
    ``Git →``, ``PR →``, ``Lifecycle →`` (restart/stop/destroy; a lone Destroy
    stays a leaf) and ``Network →`` form one block, in that order, where the
    first of them used to be. Everything else keeps its relative order.
    """

    def is_leaf(item: MenuItem, verbs: frozenset[str]) -> bool:
        return isinstance(item, tuple) and item[1] in verbs

    def group(label: str) -> MenuGroup | None:
        return next((i for i in items if isinstance(i, MenuGroup) and i.label == label), None)

    pending = [i for i in items if is_leaf(i, _PENDING_APPLY_VERBS)]
    rest = [i for i in items if not is_leaf(i, _PENDING_APPLY_VERBS)]

    launch = group("Launch →")
    if launch is not None:
        rest.remove(launch)
        session = max((n for n, i in enumerate(rest) if is_leaf(i, _SESSION_VERBS)), default=-1)
        rest.insert(session + 1, launch)

    lifecycle = [
        i for i in rest if isinstance(i, tuple) and bare_verb(i[1]) in _CONTAINER_LIFECYCLE_VERBS
    ]
    git, pr, network = group("Git →"), group("PR →"), group("Network →")
    block: list[MenuItem] = [g for g in (git, pr) if g is not None]
    block += [MenuGroup("Lifecycle →", tuple(lifecycle))] if len(lifecycle) > 1 else lifecycle
    block += [network] if network is not None else []
    members = {id(i) for i in (git, pr, network, *lifecycle) if i is not None}

    arranged: list[MenuItem] = []
    for item in rest:
        if id(item) not in members:
            arranged.append(item)
        elif block:
            arranged.extend(block)
            block = []

    def slot(item: MenuItem) -> str | None:
        if isinstance(item, MenuGroup):
            return _PICKER_GROUP_SLOTS.get(item.label)
        return terminal_slot(item[1])

    service = next((i for i in arranged if slot(i) == dact.SERVICES), None)
    network_index = next(
        (n for n, i in enumerate(arranged) if isinstance(i, MenuGroup) and i.label == "Network →"),
        None,
    )
    if service is not None and network_index is not None:
        adjacent = [i for i in arranged if slot(i) in {dact.MOUNTS, dact.SERVICES}]
        arranged = [i for i in arranged if i not in adjacent]
        network_index = next(
            n for n, i in enumerate(arranged) if isinstance(i, MenuGroup) and i.label == "Network →"
        )
        arranged[network_index:network_index] = adjacent
    return [*pending, *arranged]


# The GitStatus cell values that mean "there is provably nothing to do". Every
# other value — including "—" and "?" — means unknown, and an unknown answer
# never hides an entry.
_NO_COMMITS = "0"
_NO_CHANGES = "clean"


def _bridge_possible(ctx: MenuContext) -> bool:
    """Whether the PR and git-bridge verbs can run for this row at all.

    They all read the container's own clone, so they need a running container
    that has one: ``sync.assert_container_publishable`` rejects a stopped or
    mount-mode container up front, and offering an entry whose only outcome is
    that error is worse than not offering it.
    """
    return ctx.state == "Running" and ctx.mode != "mount"


def _has_commits_for_host(git: GitStatus | None) -> bool:
    """Whether `jailbee git pull` has commits to send to the host."""
    return git is None or git.ahead_of_host != _NO_COMMITS


def _has_diff_to_show(git: GitStatus | None) -> bool:
    """Whether `jailbee git diff` would print anything."""
    if git is None:
        return True
    return not (git.wt == _NO_CHANGES and git.ahead_of_host == _NO_COMMITS)


def _outbox_counts(ctx: MenuContext) -> tuple[int | None, int | None]:
    """(PR, issue) manifests waiting in the host store; None = unknown.

    The row's own store counts win: they exist for stopped and mount rows,
    whose ``git_status`` is None. The probe's copy is the fallback.
    """
    git = ctx.git_status
    pr = ctx.outbox_pr if ctx.outbox_pr is not None else git.pending_pr_actions if git else None
    issue = (
        ctx.outbox_issue
        if ctx.outbox_issue is not None
        else git.pending_issue_actions
        if git
        else None
    )
    return pr, issue


def _outbox_pending(ctx: MenuContext) -> int | None:
    """Manifests waiting in the PR and issue outboxes, or None when unknown."""
    counts = _outbox_counts(ctx)
    if all(n is None for n in counts):
        return None
    return sum(n or 0 for n in counts)


def _outbox_empty(ctx: MenuContext) -> bool:
    """Whether both outboxes are known to be empty; unknown is not empty."""
    return _outbox_counts(ctx) == (0, 0)


def menu_actions(ctx: MenuContext) -> list[tuple[str, str]]:
    """(label, jailbee-subcommand) options for the highlighted container.

    Empty for orphan rows (no repo root ⇒ nothing to address a child at, see
    :meth:`RepoTarget.of`); a repo with no config file of its own is *not* one
    of those and gets the full menu. One "Launch <label>" entry appears per
    :class:`AppMenuEntry` in ``ctx.apps`` (sourced from ``RepoGroup.apps``,
    itself `apps.resolve_apps`) — offering only apps the repo's own config
    actually registers, since dispatching `jailbee <verb>` for one that is not
    would just fail.

    For running containers, one "Network: <mode>" entry appears per mode
    other than ``ctx.current_network`` (sourced from ``ContainerInfo.network``),
    dispatching the two-token ``jailbee net <mode>`` subcommand. A loose
    container also gets "Extend loose…" (``net loose`` again), which restarts
    the auto-revert TTL without a detour through strict.

    Running rows lead with session actions, Outbox and app actions, followed by
    job diagnostics, PR leaves (including submodule PR when changes are probed),
    Git leaves, network modes and lifecycle actions.
    Git pull and diff are hidden when status proves they would do nothing;
    unknown status still offers them. Stopped rows lead with Start and Outbox, followed
    by eligible diagnostics and Open PR, then Destroy.

    A review container — one carrying a PR that jailbee did not open from its
    own branch (``pr_number`` set, ``pr_author`` false) — gains "Refresh from
    PR head" beside the base update: the same `git push`, sourced from the PR
    instead of the base branch. It is withheld from an authored PR, whose head
    the container's branch is upstream of, so the refresh could only be a
    no-op.

    "Outbox" (``outbox browse``) is offered on addressable running and stopped
    containers (its data is host-side), including mount mode, unless the probe
    counted no manifest in both outboxes and the container has no Sent records
    (``ctx.sent_count``); an
    unknown count still offers it. Its fixed stores do not require
    a clone or an existing PR. The terminal dashboard opens its Outbox box
    for it (`jailbee.dashboard.tui.outbox_box`).
    With manifests pending in the PR or issue outbox (read from
    the store counts, else ``ctx.git_status``) it leads the menu and
    carries the count; with an unknown count it follows "Open shell".

    Verbs may carry flags (``"pr open"``, ``"job log --follow"``,
    ``"apps run <name> --container"`` for a config-sourced app — see
    :func:`_app_menu_verb`): every front-end splits them into argv, and Typer
    accepts options before the positional container name.
    """
    if not ctx.has_repo:
        return []
    actions: list[tuple[str, str]] = []
    if ctx.state == "Running":
        session = [("Attach tmux", "tmux"), ("Open shell", "shell")]
        pending = _outbox_pending(ctx)
        if pending:
            actions.extend(
                [
                    (f"Outbox ({pending} pending)", "outbox browse"),
                    ("Clear outbox…", "outbox clear"),
                    *session,
                ]
            )
        elif _outbox_empty(ctx) and not ctx.sent_count:
            actions.extend(session)
        else:
            actions.extend([*session, ("Outbox", "outbox browse")])
        for app in [] if (ctx.remote and not ctx.gui_remote) else ctx.apps:
            actions.append((f"Launch {app.label}", app.verb))
    elif ctx.state == "Stopped":
        # The outbox is host-side data: a stopped container's proposals are
        # as browsable as a running one's.
        actions.append(("Start", "start"))
        pending = _outbox_pending(ctx)
        if pending:
            actions.extend(
                [
                    (f"Outbox ({pending} pending)", "outbox browse"),
                    ("Clear outbox…", "outbox clear"),
                ]
            )
        elif not (_outbox_empty(ctx) and not ctx.sent_count):
            actions.append(("Outbox", "outbox browse"))
    if ctx.job_clearable:
        actions.append(("Clear failed job", "job clear"))
    if ctx.has_job:
        actions.append(("Job log", "job log --follow" if ctx.job_running else "job log"))
    if ctx.pr_number is not None and not ctx.remote:
        # `pr open` is a browser on the host's display.
        actions.append(("Open PR", "pr open"))
    if _bridge_possible(ctx):
        match = ctx.pr_push_match
        if match is None:
            label = "Push PR…"
        elif match == "absent":
            label = "Create PR"
        else:
            label = f"Update PR #{match}"
        actions.append((label, "pr push"))
        if ctx.git_status is not None and ctx.git_status.submodules:
            # The submodule command opens its own picker. A submodule whose
            # gitlink is not yet bumped is missing from this probe.
            actions.append(("Create/update submodule PR…", "submodule pr push"))
    if ctx.state in ("Running", "Stopped") and not ctx.remote:
        actions.append(("Bind to PR…", "pr bind"))
        if ctx.pr_number is not None:
            actions.append((f"Unbind PR #{ctx.pr_number}", "pr unbind"))
            actions.append(("Fetch PR from GitHub", "pr fetch"))
    if _bridge_possible(ctx):
        actions.append(("Merge this container into…", "merge"))
        if ctx.context_container and ctx.context_container != ctx.container_name:
            source = ctx.context_label or ctx.context_container
            target = ctx.container_label or ctx.container_name
            actions.extend(
                [
                    (f"Merge {source} into {target}", f"merge-from:{ctx.context_container}"),
                    (f"Merge {target} into {source}", f"merge-into:{ctx.context_container}"),
                ]
            )
        if _has_commits_for_host(ctx.git_status):
            actions.append(("Send commits to host (git pull)", "git pull"))
        actions.append(("Update from base (git push)", "git push"))
        if ctx.pr_number is not None and not ctx.pr_author:
            actions.append(("Refresh from PR head (git push --pr)", "git push --pr"))
        actions.append(("Change base branch (git retarget)", "git retarget"))
        if _has_diff_to_show(ctx.git_status):
            actions.append(("Show diff (git diff)", "git diff"))
    if _bridge_possible(ctx):
        actions.append(("Fork…", "fork"))
    if ctx.state in ("Running", "Stopped"):
        # An alias is metadata, so a stopped container takes one too.
        actions.append(("Rename…", "rename"))
        if ctx.alias:
            actions.append(("Clear name", "rename --clear"))
        limit = ctx.memory_limit or "unknown"
        actions.append((f"Memory: {limit}{'*' if ctx.memory_override else ''}…", "mem"))
    if ctx.state == "Running":
        for mode in _NETWORK_MODES:
            if mode != ctx.current_network:
                actions.append((f"Network: {mode}", f"net {mode}"))
            elif mode == "loose":
                # `net loose` on a loose container asks for a new TTL from now.
                actions.append(("Extend loose…", "net loose"))
        actions.append(("Egress…", "net egress ls"))
        actions += [
            ("Restart", "restart"),
            ("Stop", "stop"),
            ("Destroy", "destroy"),
        ]
        return actions
    if ctx.state == "Stopped":
        actions.append(("Egress…", "net egress ls"))
    return [*actions, ("Destroy", "destroy")]


_CONTAINER_LIFECYCLE_VERBS = frozenset(
    {"restart", "restart-with", "stop", "destroy", "autostart-profile"}
)
_JOB_VERBS = frozenset({"job clear", "job log", "job log --follow"})

# Container-menu verbs the terminal dashboard handles itself. They are never in
# the shared `menu_actions` list and never passed to `dispatch`.
TERMINAL_MENU_VERBS: frozenset[str] = frozenset(
    {"credential-group", "autostart-profile", "restart-with", *dact.CONTAINER_VERBS}
)


def _insert_before_network(
    actions: Sequence[tuple[str, str]], extra: Sequence[tuple[str, str]]
) -> list[tuple[str, str]]:
    """``extra`` before the first ``net …`` leaf, else before lifecycle, else last."""
    at = next(
        (i for i, (_label, verb) in enumerate(actions) if verb.startswith("net ")),
        None,
    )
    if at is None:
        at = next(
            (
                i
                for i, (_label, verb) in enumerate(actions)
                if bare_verb(verb) in _CONTAINER_LIFECYCLE_VERBS
            ),
            len(actions),
        )
    return [*actions[:at], *extra, *actions[at:]]


def _insert_after_job(
    actions: Sequence[tuple[str, str]], extra: Sequence[tuple[str, str]]
) -> list[tuple[str, str]]:
    """``extra`` right after the last job entry; before network when there is none.

    There may be none: an SSH policy can hide `job log` while permitting
    `autostart status`.
    """
    at = max((i for i, (_label, verb) in enumerate(actions) if verb in _JOB_VERBS), default=None)
    if at is None:
        return _insert_before_network(actions, extra)
    return [*actions[: at + 1], *extra, *actions[at + 1 :]]


_AFTER_JOB_SLOTS = frozenset({dact.AUTOSTART_RERUN, dact.AUTOSTART_STATUS, dact.AUTOSTART_CANCEL})
# The entries placed just before network, in display order (`dact.container_extras`).
_BEFORE_NETWORK_SLOTS: tuple[str, ...] = (
    dact.SNAPSHOTS,
    dact.MOUNTS,
    dact.SERVICES,
    dact.ORCHESTRATION,
    dact.CONTAINER_AGENT,
    dact.AGENT_WINDOW,
    dact.AGENT_CLOSE,
    dact.AGENT_RESTART,
    dact.AGENT_RESTART_AS,
)
CREDENTIAL_GROUP = ("Credential group…", "credential-group")
RESTART_WITH = ("Restart with…", "restart-with")
_PLACED_SLOTS = frozenset(
    {
        RESTART_WITH[1],
        dact.AUTOSTART_PROFILE,
        CREDENTIAL_GROUP[1],
        *_AFTER_JOB_SLOTS,
        *_BEFORE_NETWORK_SLOTS,
    }
)


def _with_credential_group(actions: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """``actions`` with ``Credential group…`` just before network and lifecycle.

    That is before the first ``net …`` leaf (the ``Network →`` group), or the
    first lifecycle leaf when there is no network entry; last otherwise.
    """
    return _insert_before_network(actions, (CREDENTIAL_GROUP,))


def _leads_menu(leaf: tuple[str, str]) -> bool:
    """A contextual leaf the session entries follow: Start, or the pending outbox."""
    label, verb = leaf
    return verb in {"start", "outbox clear"} or (verb == "outbox browse" and label != "Outbox")


def arrange_container_actions(leaves: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
    """A container's leaves in the order both dashboards draw their menu.

    ``leaves`` is the shared :func:`actions_for_container` list plus each
    frontend's own leaves, in any position. Those are placed by their
    :func:`terminal_slot`: ``Restart with…`` after Restart (Start when
    stopped), the autostart ``Profile…`` last, the autostart job entries after
    the job entries, the picker entries (snapshots, mounts, services,
    orchestration, the container agent) and then ``Credential group…`` just
    before network. Browser-only leaves sit where the terminal has their
    counterpart: the views (Files, Sessions) take the session entries' place,
    after Start and the pending outbox. Every
    other leaf keeps its relative order. :func:`group_menu_actions` with
    ``terminal_order`` then groups the result into the menu tree.
    """

    def slotted(*slots: str) -> list[tuple[str, str]]:
        return [leaf for leaf in leaves if terminal_slot(leaf[1]) in slots]

    actions = [
        leaf
        for leaf in leaves
        if terminal_slot(leaf[1]) not in _PLACED_SLOTS and not leaf[1].startswith(VIEW_VERB_PREFIX)
    ]
    for leaf in slotted(RESTART_WITH[1]):
        anchor = next((i for i, (_, v) in enumerate(actions) if v == "restart"), None)
        if anchor is None:
            anchor = next((i for i, (_, v) in enumerate(actions) if v == "start"), None)
        actions.insert(len(actions) if anchor is None else anchor + 1, leaf)
    actions += slotted(dact.AUTOSTART_PROFILE)
    after_job = slotted(*_AFTER_JOB_SLOTS)
    if after_job:
        actions = _insert_after_job(actions, after_job)
    rank = {slot: n for n, slot in enumerate(_BEFORE_NETWORK_SLOTS)}
    before = sorted(slotted(*_BEFORE_NETWORK_SLOTS), key=lambda leaf: rank[terminal_slot(leaf[1])])
    if before:
        actions = _insert_before_network(actions, before)
    if slotted(CREDENTIAL_GROUP[1]):
        actions = _with_credential_group(actions)
    views = [
        leaf
        for leaf in leaves
        if leaf[1].startswith(VIEW_VERB_PREFIX) and leaf[1] not in _VIEW_SLOTS
    ]
    lead = next((i for i, leaf in enumerate(actions) if not _leads_menu(leaf)), len(actions))
    return [*actions[:lead], *views, *actions[lead:]]


def actions_for_container(
    groups: list[RepoGroup],
    name: str | None,
    *,
    remote: bool = False,
    ssh_policy: RemotePolicy | None = None,
    transport: Transport = "none",
    orphans: bool = False,
) -> list[tuple[str, str]]:
    """Resolve the ``(label, verb)`` action list for a container by name.

    Only the permitted leaves: :func:`container_actions_and_refusals` also
    returns the ones a remote policy refused.

    Single source of truth shared by the TUI action menu and the web
    dashboard. Returns ``[]`` for an unknown container or a
    view-only (orphan) group — unless ``orphans`` is set, which only the
    terminal dashboard does: it gives an orphan the :func:`orphan_actions`
    (`jailbee orphan …`, never offered remotely: they are host commands).
    ``remote`` is :attr:`MenuContext.remote`.
    """
    return container_actions_and_refusals(
        groups, name, remote=remote, ssh_policy=ssh_policy, transport=transport, orphans=orphans
    )[0]


def container_actions_and_refusals(
    groups: list[RepoGroup],
    name: str | None,
    *,
    remote: bool = False,
    ssh_policy: RemotePolicy | None = None,
    transport: Transport = "none",
    orphans: bool = False,
    context_container: str | None = None,
) -> tuple[list[tuple[str, str]], list[tuple[str, str, str]]]:
    """The permitted ``(label, verb)`` leaves and the refused ``(label, verb, reason)`` ones.

    The refused leaves are what the transport's policy removes from the menu;
    the web dashboard shows them disabled with the reason. They are never
    permitted, and a local transport refuses nothing.
    """
    group = _find_group(groups, name)
    if group is None or name is None:
        return [], []
    container = next((c for c in group.containers if c.name == name), None)
    if container is None:
        return [], []
    if RepoTarget.of(group) is None:
        return (
            orphan_actions(container.state)
            if orphans and not (remote or transport != "none")
            else []
        ), []
    from jailbee import background
    from jailbee.pr import gh_repo_overridden

    match = container.pr_push_match
    if match is not None and container.pr_push_candidate and container.pr_push_candidate[1] is None:
        # The launcher need not share the state service's gh environment.
        if gh_repo_overridden():
            match = None

    job_clearable = (
        container.job_phase is not None
        and container.job_pid is not None
        and background.clearable(container.job_phase, container.job_pid, live=container.job_live)
    )
    context = next((c for c in group.containers if c.name == context_container), None)
    if context is None or context.state != "Running" or context.mode == "mount":
        context_container = None
    actions = menu_actions(
        MenuContext(
            state=container.state,
            has_repo=RepoTarget.of(group) is not None,
            mode=container.mode,
            apps=group.apps,
            current_network=container.network,
            pr_number=container.pr_number,
            pr_author=container.pr_author,
            pr_push_match=match,
            job_clearable=job_clearable,
            # A stop row has no log: the stopping command is its own process.
            has_job=container.job_phase is not None and container.job_kind != background.JOB_STOP,
            # A job row that is not clearable is one whose worker is still
            # alive — that is what makes `--follow` the right form.
            job_running=container.job_phase is not None and not job_clearable,
            git_status=container.git_status,
            remote=remote,
            gui_remote=bool(
                remote and ssh_policy is not None and remote_unlocks(ssh_policy, transport).gui
            ),
            alias=container.alias,
            memory_limit=container.memory_limit,
            memory_override=container.memory_override,
            sent_count=container.sent_count,
            outbox_pr=container.outbox_pr,
            outbox_issue=container.outbox_issue,
            context_container=context_container,
            container_name=name,
            container_label=name.removeprefix(group.prefix + "-"),
            context_label=context_container.removeprefix(group.prefix + "-")
            if context_container
            else None,
        )
    )
    commands: dict[str, tuple[str, list[str]]] = {}
    if transport == "web":
        if container.state in ("Running", "Stopped"):
            actions.append(("Bind to PR…", "pr bind"))
            if container.pr_number is not None:
                actions.extend(
                    (
                        (f"Unbind PR #{container.pr_number}", "pr unbind"),
                        ("Fetch PR from GitHub", "pr fetch"),
                    )
                )
        commands = dact.container_prompt_commands(
            container, group, ssh_policy, transport=transport, include_refused=True
        )
        actions.extend((label, verb) for verb, (label, _) in commands.items())
        # Explicit merge mode is useful on the web: its progress and conflict
        # questions stay in the expanded action, with no terminal hand-off.
        # It sits right after the base update, in the terminal's Git group.
        update = next((i for i, (_, verb) in enumerate(actions) if verb == "git push"), None)
        if update is not None:
            actions.insert(
                update + 1, ("Update and merge from base (git push --merge)", "git push --merge")
            )
    if transport != "none":

        def argv_of(verb: str) -> list[str]:
            if verb in commands:
                return commands[verb][1]
            return dashboard_action_argv(verb, name, force=verb in ATTACH_VERBS)

        return _split_refusals(actions, argv_of, ssh_policy, transport=transport)
    return actions, []


ORPHAN_VERB_PREFIX = "orphan "


def orphan_actions(state: str) -> list[tuple[str, str]]:
    """The whole menu of an orphan row: what `jailbee orphan` can do without a repo.

    Session, then lifecycle; `Start` only for a stopped one, the rest only for
    a running one, `Destroy` always.
    """
    if state == "Running":
        return [
            ("Attach tmux", "orphan tmux"),
            ("Open shell", "orphan shell"),
            ("Stop", "orphan stop"),
            ("Destroy", "orphan destroy"),
        ]
    if state == "Stopped":
        return [("Start", "orphan start"), ("Destroy", "orphan destroy")]
    return [("Destroy", "orphan destroy")]


def view_only_note(groups: list[RepoGroup], name: str | None) -> str | None:
    """Why ``name`` offers no actions, as one user-facing sentence.

    ``None`` when there is nothing to explain: the container has actions, or
    it isn't on screen at all (a stale selection). Every front-end shows this
    the way its medium allows — a transient subtitle notice in the TUI, a
    disabled entry in the web menus — because an action menu that silently
    declines to open
    is indistinguishable from a broken one.

    The one remaining cause is an orphan group: jailbee-managed containers
    whose repo could not be located at all. It is deliberately not phrased as
    "no config loaded" any more — a repo with no config file still *has* a
    loaded config (a synthesized one) and is fully actionable, so that wording
    described the wrong thing.
    """
    group = _find_group(groups, name)
    if group is None or RepoTarget.of(group) is not None:
        return None
    return f"No repo found for '{group.prefix}' — '{name}' is view-only"


def new_container_target(groups: list[RepoGroup], selected: Row | None) -> RepoGroup | None:
    """The repo a new container would be created in, for the current selection.

    A container row yields its own group; a repo header yields that group.
    None when nothing is selected, when the selection is stale (the row moved
    out from under the cursor between frames), or when the group has no repo
    root to create in — an orphan group is jailbee-managed containers whose
    repo could not be located, the same reason it gets no action menu. A repo
    with no config file is not one of those: `jailbee new` run in its root
    synthesizes the same config the dashboard is already showing.
    """
    if selected is None:
        return None
    if selected.kind == "repo":
        group = next((g for g in groups if g.prefix == selected.key), None)
    else:
        group = _find_group(groups, selected.key)
    if group is None or RepoTarget.of(group) is None:
        return None
    return group


def new_container_reject_note_for_prefix(groups: list[RepoGroup], prefix: str) -> str | None:
    """Why a container cannot be created in the repo named ``prefix``, or None
    when it can.

    The prefix-keyed counterpart to :func:`new_container_reject_note`, shared
    by both front-ends so a single sentence is authored per refusal reason
    rather than each front-end wording it independently (that duplication is
    what let a "No repo selected" dialog fire for an orphan
    group that had a real prefix). The TUI, which resolves a
    ``Row`` rather than a bare prefix, delegates to this for its repo-header
    case. An empty or unrecognised ``prefix`` gets the generic "select a
    repo" wording; a real group with no repo root names itself.
    """
    group = next((g for g in groups if g.prefix == prefix), None) if prefix else None
    if group is None:
        return "Select a repo or a container first"
    if RepoTarget.of(group) is not None:
        return None
    return f"'{group.prefix}' has no repo directory — nothing to create against"


REMOTE_CONFIG_EDIT_NOTE = "Config editing is not available over remote SSH"


def config_edit_reject_note_for_prefix(
    groups: list[RepoGroup], prefix: str, *, global_layer: bool = False
) -> str | None:
    """Why the config editor cannot be opened for ``prefix``, or None when it can.

    The config-editing twin of :func:`new_container_reject_note_for_prefix`:
    the same "is this a real repo" test (:meth:`RepoTarget.of`), but its own
    sentence, so a refusal names configuring rather than creating. Shared by
    both front-ends, so the wording is authored once.

    A repo with no ``.jailbee/config.yaml`` (``config_path is None`` on a group
    that does have a root) is refused for the *repo* layer only. Its effective
    config comes from a third source the editor knows nothing about —
    ``global.yaml``'s ``scratch.config`` — so every row would be wrong and the
    first save would create a file that stops that source being used at all.
    ``jailbee config edit`` refuses it too; refusing here as well is what turns
    "exited 1" into a sentence. The *global* layer is unaffected: it edits
    ``global.yaml``, which is exactly where such a directory's settings live.
    """
    group = next((g for g in groups if g.prefix == prefix), None) if prefix else None
    if group is None:
        return "Select a repo or a container first"
    if RepoTarget.of(group) is None:
        return f"'{group.prefix}' has no repo directory — no config to edit"
    if not global_layer and group.config_path is None:
        return (
            f"'{group.prefix}' has no config file — its settings come from "
            f"global.yaml's scratch.config. Run 'jailbee config init' there first"
        )
    return None


def new_container_reject_note(groups: list[RepoGroup], selected: Row | None) -> str | None:
    """Why a container cannot be created here, or None when it can.

    The counterpart to :func:`view_only_note`: a front-end that silently does
    nothing is indistinguishable from a broken one, so every refusal has a
    sentence naming its own cause. Delegates to
    :func:`new_container_reject_note_for_prefix` once a ``Row`` has been
    resolved to a prefix, so the "has no repo directory" sentence is phrased
    in exactly one place.
    """
    if new_container_target(groups, selected) is not None:
        return None
    if selected is None:
        return "Select a repo or a container first"
    if selected.kind == "repo":
        if not any(g.prefix == selected.key for g in groups):
            # Same wording the container branch below uses for the same
            # cause: the row's group vanished between frames. "Select a
            # repo" would be false advice — one was selected.
            return f"'{selected.key}' is no longer listed"
        return new_container_reject_note_for_prefix(groups, selected.key)
    group = _find_group(groups, selected.key)
    if group is None:
        return f"'{selected.key}' is no longer listed"
    return new_container_reject_note_for_prefix(groups, group.prefix)


def new_container_base_default(repo_root: str | None) -> str | None:
    """The branch ``repo_root``'s checkout is on, for the base field's default.

    Read from the *group's* repo, not the process's cwd: both dashboards are
    cross-repo, so the branch offered has to belong to the repo the row is in.
    None for a null root (an orphan group) or a detached HEAD — an empty field
    beats a guess, and `jailbee new` would fork off the wrong branch.
    """
    if repo_root is None:
        return None
    from jailbee import git

    return git.get_current_branch(Path(repo_root))


def host_branches(repo_root: str | None, *, exclude: str | None = None) -> tuple[str, ...]:
    """Local and fetched upstream branches for new-container and retarget prompts.

    The group's repo, not the cwd, for the same reason as
    :func:`new_container_base_default`. Empty for a null root (an orphan group)
    or a failing ``git`` — the prompt then takes plain text.
    """
    if repo_root is None:
        return ()
    from jailbee import git

    return tuple(b for b in git.list_base_candidates(Path(repo_root)) if b != exclude)


def new_container_argv(
    target: RepoTarget, branch: str, base: str, extra: Sequence[str] = ()
) -> list[str]:
    """``jailbee new <branch> <base>``, plus ``target``'s ``--config`` if any.

    A repo with no config file gets no flag; the caller runs the child in
    ``target.cwd()`` instead — see :class:`RepoTarget`.

    ``base`` is positional, not a flag: `jailbee new`'s second positional is
    the branch a *new* branch forks off (`lifecycle.resolve_clone_ref`).
    Omitted, a new branch forks off `cfg.default_branch` instead — which is
    not what someone picking their current branch means. (`--from-base` is the
    golden-image alias and has nothing to do with git.)

    `--background`: creation detaches and the terminal returns at once instead
    of holding the operator for the whole provision; progress shows in the JOB
    column.

    No `--yes`: `jailbee new` asks about reusing an existing branch and about
    the branch-autostart escalation, and the TUI gives it a terminal to ask in
    rather than answering for the user — by re-running it in the foreground
    when a detached attempt stopped to ask. Those questions are asked by the
    foreground parent before it detaches.

    Both answers are typed free text, so they follow `--`: a branch named
    `--mount` or `--yes` is refused as a branch name by `jailbee new`, never
    read as the option it spells.
    """
    return ["jailbee", "new", *target.flags(), "--background", *extra, "--", branch, base]


def fork_container_argv(target: RepoTarget, source: str, name: str) -> list[str]:
    """``jailbee fork --background <source> <name>``; both names follow ``--``."""
    return ["jailbee", "fork", *target.flags(), "--background", "--", source, name]


def rename_argv(container: str, alias: str) -> list[str]:
    """``rename <container> -- <alias>``, or ``rename <container> --clear`` for an empty alias.

    The alias follows ``--``: a typed ``--clear`` or ``-x`` is an alias for
    `aliases.set_alias` to judge, never an option.
    """
    return ["rename", container, "--", alias] if alias else ["rename", container, "--clear"]


def new_pr_container_argv(target: RepoTarget, number: int, extra: Sequence[str] = ()) -> list[str]:
    """Create a review container using the CLI's existing PR resolution flow."""
    return ["jailbee", "new", *target.flags(), "--background", "--pr", str(number), *extra]


# Verbs routed through the CLI's attach guard, which asks "continue anyway?"
# when the container's background job failed or is unfinished. Both dashboards
# have already shown that state in the JOB column, so the question would only
# ask the operator to re-read what they were looking at when they acted on the
# row — hence both dispatch these with `--force`. Shared rather than copied, for
# the same reason as :data:`PRINTING_VERBS`.
#
# The one place that decides `--force` at runtime (`_dispatch_action`, below)
# takes a `RepoTarget` — repo_root/config_path, no loaded `Config` — so it too
# reads this constant rather than a repo's own `apps:` entries. A config-aware
# version would need a real call site with a `Config` in hand before it is
# worth adding.
ATTACH_VERBS: frozenset[str] = frozenset({"shell", "tmux", "ide", "chrome", "firefox", "browser"})

# The attach verbs that open a window rather than a terminal.
_GUI_VERBS: frozenset[str] = ATTACH_VERBS - {"shell", "tmux"}

# The verb prefix `_app_menu_verb` composes for a config-sourced `apps:`
# entry (see its docstring). These are attach verbs too — the app launches
# in a container exactly like `ide`/`chrome` — but can't join ATTACH_VERBS
# itself: each carries its own app name, so there is no fixed set of them to
# enumerate. Checked by prefix instead, in :func:`_dispatch_action`.
APPS_RUN_PREFIX = "apps run "


def _is_gui_verb(verb: str) -> bool:
    return verb in _GUI_VERBS or verb.startswith(APPS_RUN_PREFIX)


# Verbs whose whole point is the text they print, rather than the state they
# change. The TUI needs to know which those are, to keep their
# output on screen, so the list lives here, beside
# :func:`menu_actions`, which is where the verb vocabulary is defined.
#
# Matched exactly, not by leading token: `pr open` only opens a browser, and
# `job log` and `git push` each appear in two forms.
PRINTING_VERBS: frozenset[str] = frozenset(
    {
        "pr push",
        "pr fetch",
        "submodule pr push",
        "git push",
        "git push --pr",
        "git pull",
        "git diff",
        "git retarget",
        "merge",
        "job log",
        "job log --follow",
        "net egress ls",
    }
)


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
    dact.AUTOSTART_PROFILE: "p",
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
    dact.AGENT_CLOSE: "K",
    dact.AGENT_RESTART: "X",
    "credential-group": "c",
    "Network →": "w",
    "fork": "f",
    "rename": "R",
    "mem": "z",
    # Git →
    "merge": "m",
    "git pull": "l",
    "git push": "u",
    "git push --merge": "M",
    "git push --pr": "r",
    "git retarget": "b",
    "git diff": "d",
    # PR →
    "pr open": "p",
    "pr push": "P",
    "pr bind": "B",
    "pr unbind": "U",
    "pr fetch": "F",
    # Lifecycle → (each also alone at the root when the SSH policy hides the rest)
    "restart": "r",
    "restart-with": "W",
    "stop": "H",  # not `s`: shell and start own it, and a lone stop can sit beside them
    "destroy": "D",
    # Network → (modes take their own initial, see `_preferred_menu_key`)
    "net egress ls": "e",
    "Repository ▸": ",",
    "Global ▸": ".",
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

# Printable menu navigation and global control keys cannot select entries.
_MENU_RESERVED_KEYS = frozenset({"j", "k", "q", "h", "S"})


def _preferred_menu_key(item: MenuItem) -> str | None:
    if isinstance(item, MenuGroup):
        slot = _PICKER_GROUP_SLOTS.get(item.label)
        return _MENU_KEYS.get(slot or item.label)
    verb = terminal_slot(item[1])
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
        "global-toggle-notifications": "F8",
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
