"""Placement and keys at the public context-menu seam (spec B appendix)."""

from dataclasses import replace

import pytest

from jailbee.config.models_remote import RemotePolicy
from jailbee.dashboard.context_menu import MenuNode, context_menu_tree
from jailbee.dashboard.model import RepoGroup
from tests.dashboard_fixtures import ci


def test_children_are_first_in_web_container_menu_but_absent_from_terminal() -> None:
    from datetime import UTC, datetime

    from jailbee.orchestration.view import ChildView

    parent = ci("alpha-parent", "alpha")
    child = replace(
        ci("alpha-child", "alpha"), child=ChildView(parent.name, "working", (), False, ())
    )
    group = RepoGroup("alpha", "/repo", None, [parent, child])
    web = context_menu_tree(
        "container",
        include_ancestors=False,
        group=group,
        container=parent.name,
        frontend="web",
        now=datetime.now(UTC),
    )
    assert web[0].label == "Child containers (1)"
    assert web[0].child_containers == (child.name,)
    terminal = context_menu_tree(
        "container",
        include_ancestors=False,
        group=group,
        container=parent.name,
        frontend="terminal",
    )
    assert all(not node.child_containers for node in terminal)
    empty = context_menu_tree(
        "container",
        include_ancestors=False,
        group=group,
        container=child.name,
        frontend="web",
        now=datetime.now(UTC),
    )
    assert all(not node.child_containers for node in empty)


def test_terminal_picker_families_are_submenus():
    row = ci("alpha-one", "alpha")
    group = RepoGroup(
        "alpha", "/repo", None, [row], optional_mounts=("aws",), autostart_services=("api",)
    )
    tree = context_menu_tree("container", include_ancestors=False, group=group, container=row.name)
    by_verb = {node.verb: node for node in tree}
    by_verb.update({child.verb: child for node in tree for child in node.children})
    assert {
        by_verb[verb].kind for verb in ("snapshots", "mounts", "services", "orchestration")
    } == {"submenu"}


def test_session_ancestors_are_unsupported() -> None:
    group = RepoGroup("alpha", "/repo", None, [ci("alpha-one", "alpha")])
    with pytest.raises(ValueError, match=r"session.*ancestors"):
        context_menu_tree("session", include_ancestors=True, group=group, container="alpha-one")


def test_historical_reader_keeps_session_actions_without_container() -> None:
    group = RepoGroup("alpha", "/repo", None, [])
    tree = context_menu_tree(
        "session", include_ancestors=False, group=group, frontend="web", container=None
    )
    assert {node.view for node in tree} >= {"jump", "jump-end", "more-sessions"}
    recent = next(node for node in tree if node.view == "more-sessions")
    assert recent.label == "Recent sessions"
    assert recent.web_only
    assert next(node for node in tree if node.view == "close-session").reason


def test_global_menu_exposes_sections_and_hotkeys() -> None:
    tree = context_menu_tree("global", include_ancestors=True, resumable_repos=("alpha",))
    assert [(node.label, node.key, node.section) for node in tree] == [
        ("Stop all…", "s", "System"),
        ("Resume…", "r", "System"),
        ("Accounts", "A", "Views"),
        ("Notifications", "Q", "Views"),
        ("Global config", "E", "Settings"),
        ("Settings", "F2", "Settings"),
        ("Help", "h", "Settings"),
        ("Quit", "q", "Settings"),
    ]


def test_web_global_menu_orders_settings_before_actions_and_omits_notifications() -> None:
    tree = context_menu_tree(
        "global", include_ancestors=False, frontend="web", resumable_repos=("alpha",)
    )
    assert [(node.label, node.section) for node in tree] == [
        ("Settings", "Settings"),
        ("Accounts", "Settings"),
        ("Global config", "Settings"),
        ("Keyboard shortcuts", "Settings"),
        ("Stop all…", "Actions"),
        ("Resume…", "Actions"),
        ("Help", "Help"),
    ]
    config = next(node for node in tree if node.label == "Global config")
    assert config.reason == "Open global config from a local terminal"
    assert config.view is None


@pytest.mark.parametrize("extra_verb", ["global-quit", "global-inspect"])
def test_web_global_menu_keeps_unranked_actions_after_known_items(extra_verb: str) -> None:
    tree = context_menu_tree(
        "global",
        include_ancestors=False,
        frontend="web",
        global_actions=[("Inspect", extra_verb), ("Accounts", "global-accounts")],
    )
    assert [node.verb for node in tree] == [
        "view:settings",
        "global-accounts",
        "global-config-edit-global",
        "view:shortcuts",
        extra_verb,
    ]


def test_repository_placement_replaces_accounts_and_sent_with_global() -> None:
    group = RepoGroup("alpha", "/repo", None, [ci("alpha-one", "alpha")], sent_count=3)
    tree = context_menu_tree(
        "repository", include_ancestors=True, group=group, resumable_repos=("alpha",)
    )
    assert [(node.label, node.key, node.section) for node in tree] == [
        ("New container…", "n", "Create"),
        ("New from PR…", "p", "Create"),
        ("Credential group…", "c", "Configure"),
        ("Agent…", "g", "Configure"),
        ("Network →", "w", "Configure"),
        ("Apply config…", "y", "Configure"),
        ("Diagnostics →", "d", "Maintenance"),
        ("Prune stale containers…", "X", "Maintenance"),
        ("Remove repo…", "R", "Maintenance"),
        ("Fold", "f", "Maintenance"),
        ("Global ▸", ".", "Ancestors"),
    ]
    network = next(node for node in tree if node.label == "Network →")
    assert [(node.label, node.key) for node in network.children] == [("Egress…", "e")]
    assert tree[-1].children == context_menu_tree(
        "global", include_ancestors=True, resumable_repos=("alpha",)
    )


def test_container_ancestors_and_existing_groups() -> None:
    group = RepoGroup("alpha", "/repo", None, [ci("alpha-one", "alpha")])
    tree = context_menu_tree(
        "container", include_ancestors=True, group=group, container="alpha-one"
    )
    assert [(n.label, n.key) for n in tree] == [
        ("Attach tmux", "t"),
        ("Open shell", "s"),
        ("Outbox", "o"),
        ("Agent →", "i"),
        ("Git & PR →", "g"),
        ("Network →", "w"),
        ("Lifecycle →", "l"),
        ("Repository ▸", ","),
        ("Global ▸", "."),
    ]
    assert (
        tree[-2].children
        == context_menu_tree("repository", include_ancestors=True, group=group)[:-1]
    )
    assert tree[-1].children == context_menu_tree("global", include_ancestors=True)


def test_session_and_browser_view_items_have_fixed_keys_and_flags() -> None:
    row = replace(ci("alpha-one", "alpha", state="Stopped"), repo_dir="/repo")
    group = RepoGroup("alpha", "/repo", None, [row])
    tree = context_menu_tree(
        "container",
        include_ancestors=True,
        group=group,
        container=row.name,
        frontend="web",
        transport="web",
        policy=RemotePolicy(),
        files_enabled=True,
        lock_available=True,
        container_actions=[("Start", "start"), ("Sessions", "view:sessions")],
        container_refused=[("Files", "view:files", "View unavailable")],
        session_items=(
            MenuNode("Yesterday", "view:session:old", None, web_only=True, view="session"),
        ),
    )
    assert [(n.label, n.key) for n in tree[:2]] == [("Files", "F"), ("Sessions", "e")]
    assert tree[0].reason == "View unavailable"
    assert tree[0].web_only and tree[0].view == "files"
    assert tree[2].children[0].verb == "start"
    global_nodes = tree[-1].children
    assert [(n.label, n.key) for n in global_nodes] == [
        ("Settings", "F2"),
        ("Accounts", "A"),
        ("Global config", "E"),
        ("Lock now", None),
        ("Keyboard shortcuts", "?"),
        ("Stop all…", "s"),
        ("Help", "h"),
    ]
    history = next(n for n in tree[-2].children if n.label == "Session history")
    assert history.key == "v" and history.web_only and history.view == "session-history"


@pytest.mark.parametrize("kind", ["global", "repository", "container"])
def test_refused_actions_remain_visible_with_a_reason(kind) -> None:
    group = RepoGroup("alpha", "/repo", None, [ci("alpha-one", "alpha")])
    tree = context_menu_tree(
        kind,
        include_ancestors=True,
        group=group,
        container="alpha-one",
        policy=RemotePolicy(commands={"mode": "disabled"}),
        frontend="web",
        transport="web",
        resumable_repos=("alpha",),
    )

    def walk(nodes):
        for node in nodes:
            yield node
            yield from walk(node.children)

    nodes = list(walk(tree))
    stop_all = next(n for n in nodes if n.verb == "global-stop-all")
    assert stop_all.reason and "disabled for remote use" in stop_all.reason
    if kind != "global":
        apply = next(n for n in nodes if n.verb == "apply")
        assert apply.reason and "disabled for remote use" in apply.reason
    if kind in ("container", "session"):
        loose = next(n for n in nodes if n.verb == "net loose")
        assert loose.reason and "disabled for remote use" in loose.reason


def test_ssh_network_order_does_not_depend_on_policy() -> None:
    group = RepoGroup("alpha", "/repo", None, [ci("alpha-one", "alpha")])
    orders = []
    for policy in (RemotePolicy(network=True), RemotePolicy(network=False)):
        tree = context_menu_tree(
            "container",
            include_ancestors=True,
            group=group,
            container="alpha-one",
            remote=True,
            transport="ssh",
            policy=policy,
        )
        network = next(node for node in tree if node.label == "Network →")
        orders.append([node.verb for node in network.children])
    assert orders[0] == orders[1]
    assert orders[0].index("net loose") < orders[0].index("net egress ls")


def test_terminal_tree_drills_into_ancestors_and_keeps_keys(tmp_path) -> None:
    from jailbee.dashboard.tui.menu_state import (
        menu_entries,
        menu_hotkeys,
        open_menu,
        open_repo_menu,
    )

    group = RepoGroup("alpha", str(tmp_path), None, [ci("alpha-one", "alpha")])
    menu = open_menu([group], "alpha-one", resumable_repos=("alpha",))
    assert menu is not None
    root = menu_entries(menu)
    assert not any(node.verb.startswith("context:") for node in root if isinstance(node, MenuNode))
    assert "," not in menu_hotkeys(root)
    repo = open_repo_menu([group], "alpha", frozenset())
    assert repo is not None and menu_hotkeys(menu_entries(repo))[-1] == "."


def test_terminal_refused_hotkey_cannot_dispatch(mocker, tmp_path) -> None:
    from tests.dashboard_pilot import drive

    group = RepoGroup("alpha", str(tmp_path), None, [ci("alpha-one", "alpha")])
    run = drive(
        mocker,
        ["f10", "s"],
        [group],
        transport="ssh",
        remote=True,
        ssh_policy=RemotePolicy(commands={"mode": "disabled"}),
    )
    assert not run.entries
    assert run.natives[-1] is not None and run.natives[-1].kind == "menu"


@pytest.mark.parametrize(
    "state,mode,pr,pending",
    [
        ("Running", "clone", None, 0),
        ("Stopped", "clone", None, 0),
        ("Running", "mount", None, 0),
        ("Running", "clone", 42, 0),
        ("Running", "clone", 42, 3),
    ],
)
@pytest.mark.parametrize("kind", ["container", "repository", "global"])
def test_appendix_paths_keys_and_uniqueness_across_context_states(state, mode, pr, pending, kind):
    frontend = "terminal"
    row = replace(
        ci("alpha-one", "alpha", state, mode=mode, pr_number=pr),
        repo_dir="/repo",
        outbox_pr=pending,
        outbox_issue=0,
    )
    group = RepoGroup(
        "alpha",
        "/repo",
        None,
        [row],
        optional_mounts=("aws",),
        autostart_services=("api",),
        autostart_profiles=("full",),
    )
    tree = context_menu_tree(
        kind,
        include_ancestors=True,
        group=group,
        container=row.name,
        frontend=frontend,
        transport="web" if frontend == "web" else "none",
        policy=RemotePolicy() if frontend == "web" else None,
        resumable_repos=("alpha",),
        files_enabled=True,
    )

    def walk(nodes, path=()):
        keys = [n.key for n in nodes if n.key]
        assert len(keys) == len(set(keys)), (path, keys)
        for n in nodes:
            yield path, n
            yield from walk(n.children, (*path, n.label))

    placements = list(walk(tree))
    by_verb = {n.verb: (path, n.key) for path, n in placements if not n.children}
    global_path = () if kind == "global" else ("Global ▸",)
    assert by_verb["global-stop-all"] == (global_path, "s")
    assert by_verb["global-resume"] == (global_path, "r")
    assert by_verb["global-accounts"] == (global_path, "A")
    assert by_verb["global-queue"] == (global_path, "Q")
    if kind != "global":
        repo_path = () if kind == "repository" else ("Repository ▸",)
        for verb, path, key in [
            ("new", repo_path, "n"),
            ("new-pr", repo_path, "p"),
            ("apply", repo_path, "y"),
            ("doctor", (*repo_path, "Diagnostics →"), "d"),
        ]:
            assert by_verb[verb] == (path, key)
        assert ((*repo_path, "Network →"), "e") in [
            (path, n.key) for path, n in placements if n.verb == "net egress ls"
        ]
        assert "accounts" not in by_verb and "sent" not in by_verb
    if kind in ("container", "session"):
        if frontend == "web":
            assert "shell" not in by_verb and "tmux" not in by_verb
            assert by_verb["view:files"] == ((), "F")
            assert by_verb["extra:agent"] == ((), "i")
            assert next(n.key for n in tree if n.label == "Snapshots →") == "N"
            if state == "Running":
                assert next(n.key for n in tree if n.label == "Services →") == "V"
        else:
            assert next((path, n.key) for path, n in placements if n.verb == "snapshots") == (
                ("Lifecycle →",),
                "N",
            )
        assert ("git push" in by_verb) == (state == "Running" and mode == "clone")
        assert ("git push --pr" in by_verb) == (
            state == "Running" and mode == "clone" and pr is not None
        )
        if pending:
            assert next(n.key for n in tree if n.verb == "outbox browse") == "o"


def test_supplied_eligible_leaves_are_not_widened_and_keep_scope_metadata():
    group = RepoGroup("alpha", "/repo", None, [ci("alpha-one", "alpha")])
    tree = context_menu_tree(
        "container",
        include_ancestors=True,
        group=group,
        container="alpha-one",
        frontend="web",
        container_actions=[("Rename…", "rename"), ("Credential group…", "credential-group")],
        container_refused=[("Stop", "stop", "policy forbids stop")],
        repository_actions=[("Credential group…", "credential-group")],
        repository_refused=[("Apply config…", "apply", "policy forbids apply")],
        global_actions=[("Notifications", "global-queue")],
        global_refused=[],
    )
    agent, lifecycle = tree[:2]
    assert [(n.verb, n.key) for n in agent.children] == [("credential-group", "c")]
    assert [(n.verb, n.key) for n in lifecycle.children] == [("stop", "H"), ("rename", "R")]
    assert lifecycle.children[0].reason == "policy forbids stop"
    assert all(n.context == "container" for n in (*agent.children, *lifecycle.children))
    assert tree[-1].kind == "submenu"
    assert [(n.verb, n.hotkey, n.context) for n in tree[-2].children] == [
        ("credential-group", "c", "repository"),
        ("apply", "y", "repository"),
        ("view:session-history", "v", "repository"),
    ]
    assert [n.verb for n in tree[-1].children] == [
        "view:settings",
        "global-config-edit-global",
        "view:shortcuts",
    ]
    assert all(n.context == "global" for n in tree[-1].children)
    empty = context_menu_tree(
        "global", include_ancestors=True, global_actions=[], global_refused=[]
    )
    assert empty == ()


def test_repository_outbox_takes_its_reserved_configure_slot():
    """The web's repository "Outbox (N)" (spec C+D) sits after Network, before
    Apply, under its reserved key."""
    group = RepoGroup("alpha", "/repo", None, [ci("alpha-one", "alpha")])
    tree = context_menu_tree(
        "repository",
        include_ancestors=True,
        group=group,
        frontend="web",
        repository_actions=[
            ("Apply config…", "apply"),
            ("Outbox (2)", "outbox browse"),
            ("Egress…", "net egress ls"),
            ("Agent…", "agent"),
        ],
        global_actions=[],
    )
    leaves = [n for n in tree if n.context == "repository"]
    outbox = next(n for n in leaves if n.verb == "outbox browse")
    assert (outbox.key, outbox.section) == ("o", "Configure")
    verbs = [n.verb for n in leaves]
    assert verbs.index("outbox browse") == verbs.index("apply") - 1
    assert verbs.index("outbox browse") > verbs.index("agent")


def test_ancestor_flag_controls_context_parents():
    kind = "container"
    group = RepoGroup("alpha", "/repo", None, [ci("alpha-one", "alpha")])
    without = context_menu_tree(kind, group=group, container="alpha-one", include_ancestors=False)
    with_parents = context_menu_tree(
        kind, group=group, container="alpha-one", include_ancestors=True
    )
    assert not any(node.verb.startswith("context:") for node in without)
    assert [node.verb for node in with_parents if node.verb.startswith("context:")] == (
        ["context:repository", "context:global"]
    )


def test_session_without_ancestors_contains_session_actions_only():
    group = RepoGroup("alpha", "/repo", None, [ci("alpha-one", "alpha")])
    tree = context_menu_tree(
        "session", group=group, container="alpha-one", frontend="web", include_ancestors=False
    )
    assert {node.view for node in tree} >= {"jump", "jump-end", "more-sessions"}
    assert all(node.context == "session" for node in tree)


def test_container_menu_groups_related_actions():
    group = RepoGroup("alpha", "/repo", None, [ci("alpha-one", "alpha")])
    tree = context_menu_tree(
        "container", include_ancestors=False, group=group, container="alpha-one"
    )
    assert [(n.label, n.key) for n in tree if n.children] == [
        ("Agent →", "i"),
        ("Git & PR →", "g"),
        ("Network →", "w"),
        ("Lifecycle →", "l"),
    ]


def test_container_menu_keys_unique_and_not_reserved():
    group = RepoGroup("alpha", "/repo", None, [ci("alpha-one", "alpha", pr_number=42)])
    tree = context_menu_tree(
        "container", include_ancestors=False, group=group, container="alpha-one"
    )

    def check(nodes):
        keys = [node.key for node in nodes if node.key]
        assert len(keys) == len(set(keys))
        assert not set(keys) & {"j", "k", "q", "h", "S"}
        for node in nodes:
            check(node.children)

    check(tree)


@pytest.mark.parametrize("frontend", ["web", "terminal"])
def test_restart_has_x_only_for_live_sessions(frontend):
    from jailbee.agent_status import AgentSummary, SessionMark

    row = ci("alpha-one", "alpha")
    row.agent_status = (
        AgentSummary(
            "claude",
            "idle",
            None,
            None,
            1,
            session_ids=("live",),
            sessions=(SessionMark("idle", session_id="live"),),
        ),
    )
    group = RepoGroup("alpha", "/repo", None, [row])
    tree = context_menu_tree(
        "container",
        include_ancestors=False,
        group=group,
        container=row.name,
        frontend=frontend,
        transport="web" if frontend == "web" else "none",
    )
    agent = next(n for n in tree if n.label == "Agent →")
    labels = [n.label for n in agent.children]
    restart_index = next(i for i, label in enumerate(labels) if label.startswith("Restart session"))
    assert labels[restart_index + 1] == "Restart as…"
    assert agent.children[restart_index + 1].key is None
    assert [(n.label, n.key) for n in agent.children if "Restart session" in n.label] == [
        ("Restart session" if frontend == "web" else "Restart session…", "X")
    ]
    session = context_menu_tree(
        "session",
        include_ancestors=False,
        group=group,
        container=row.name,
        frontend=frontend,
        transport="web" if frontend == "web" else "none",
    )
    assert [(n.label, n.key) for n in session if n.view == "restart-session"] == [
        ("Restart session", "X")
    ]
    if frontend == "web":
        assert [n.label for n in session] == [
            "Restart session",
            "Restart as…",
            "Close session…",
            "Jump to…",
            "Jump to end",
            "Recent sessions",
        ]
        assert next(n for n in agent.children if "Restart session" in n.label).view == (
            next(n for n in session if n.label == "Restart session").view
        )
    row.agent_status = ()
    closed = context_menu_tree(
        "session",
        include_ancestors=False,
        group=group,
        container=row.name,
        frontend=frontend,
        transport="web" if frontend == "web" else "none",
    )
    assert not any(n.view == "restart-session" for n in closed)


@pytest.mark.parametrize("transport,frontend", [("ssh", "terminal"), ("web", "web")])
@pytest.mark.parametrize("allowed", [True, False])
def test_restart_menu_respects_remote_allowlist(transport, frontend, allowed):
    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.dashboard.actions import AGENT_RESTART, container_extras
    from jailbee.dashboard.commands import refusal_reason

    row = ci("alpha-one", "alpha")
    row.agent_status = (
        AgentSummary(
            "claude",
            "idle",
            None,
            None,
            1,
            session_ids=("live",),
            sessions=(SessionMark("idle", session_id="live"),),
        ),
    )
    group = RepoGroup("alpha", "/repo", None, [row])
    policy = RemotePolicy(
        commands={"mode": "allowlist", "allow": ["agent restart" if allowed else "agent close"]}
    )
    reason = refusal_reason(["agent", "restart", row.name], policy, transport=transport)
    assert (reason is None) is allowed
    if not allowed:
        assert "disabled for remote use" in reason
    extras = container_extras(row, (), policy, transport=transport)
    assert (AGENT_RESTART in {verb for _, verb in extras.before_network}) is allowed
    for kind in ("container", "session"):
        tree = context_menu_tree(
            kind,
            include_ancestors=False,
            group=group,
            container=row.name,
            frontend=frontend,
            transport=transport,
            policy=policy,
            remote=True,
        )

        def walk(nodes):
            for node in nodes:
                yield node
                yield from walk(node.children)

        restart = next(
            n for n in walk(tree) if n.view == "restart-session" or n.verb == AGENT_RESTART
        )
        assert restart.reason == reason
