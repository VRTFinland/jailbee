"""Browser actions through the authenticated WebSocket boundary."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC

import pytest
from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteMountRoot, RemoteWebConfig
from jailbee.db import get_engine
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.web_fakes import (
    START,
    FakeSourceFactory,
    enabled_items,
    flat_items,
    snapshot,
    wait_until,
)


def receive(ws, kind):
    for _ in range(20):
        message = ws.receive_json()
        if message["type"] in ((kind,) if isinstance(kind, str) else kind):
            return message
    raise AssertionError(f"No {kind}")


def send(ws, kind, **fields):
    ws.send_json({"v": PROTOCOL_VERSION, "type": kind, **fields})


def test_new_container_form_dispatches_background_create(mocker):
    from jailbee.state_service.protocol import ActionEntry
    from tests.web_fakes import FakeSnapshotSource

    def admit(source, run):
        source.runs.append(run)
        source.entries[run.entry_id] = ActionEntry(
            run.entry_id,
            run.argv,
            run.cwd,
            run.target,
            run.origin,
            run.transport,
            run.repo_root,
            run.prefix,
        )
        source.on_update()

    mocker.patch.object(FakeSnapshotSource, "run_action", admit)
    factory = FakeSourceFactory(initial=snapshot())
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "allowlist", "allow": ["new"]}),
    )
    with TestClient(create_app(deps)) as client:
        response = client.post(
            "/api/repos/alpha/new-container", json={"branch": "work/topic", "base": "dev"}
        )
        assert response.status_code == 200
        (run,) = factory.only.runs
        assert response.json() == {"entry_id": run.entry_id, "initiated": True}
        assert run.argv == ["new", "--background", "--", "work/topic", "dev"]
        assert (run.cwd, run.prefix, run.target, run.transport) == (
            "/repos/alpha",
            "alpha",
            "work/topic",
            "web",
        )


def test_new_container_retry_after_admission_timeout_reuses_pending_action(mocker):
    from jailbee.state_service.protocol import ActionEntry
    from jailbee.web.routes import new_container_routes

    mocker.patch.object(new_container_routes, "_ADMISSION_TIMEOUT", 0.05)
    mocker.patch.object(new_container_routes, "_MAX_PENDING_CREATIONS", 1)
    factory = FakeSourceFactory(initial=snapshot())
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client:
        url = "/api/repos/alpha/new-container"
        payload = {"branch": "work", "base": "dev"}
        assert client.post(url, json=payload).status_code == 504
        (run,) = factory.only.runs
        assert client.post(url, json={**payload, "base": "main"}).status_code == 409
        assert client.post(url, json=payload).status_code == 504
        assert factory.only.runs == [run]
        factory.only.entries[run.entry_id] = ActionEntry(
            run.entry_id,
            run.argv,
            run.cwd,
            run.target,
            run.origin,
            run.transport,
            run.repo_root,
            run.prefix,
            finished=True,
            state="done",
            status=0,
        )
        response = client.post(url, json=payload)
        assert response.status_code == 200
        assert response.json() == {"entry_id": run.entry_id, "initiated": False}
        assert factory.only.runs == [run]

        other = {"branch": "other", "base": "dev"}
        assert client.post(url, json=other).status_code == 504
        late = factory.only.runs[-1]
        factory.only.entries[late.entry_id] = replace(
            factory.only.entries[run.entry_id],
            entry_id=late.entry_id,
            target="other",
            argv=late.argv,
        )
        assert client.post(url, json={"branch": "next", "base": "dev"}).status_code == 504
        assert [action.target for action in factory.only.runs] == ["work", "other", "next"]


def test_new_container_choices_use_the_selected_repos_default_and_host_branches(mocker):
    from jailbee.web.routes import new_container_routes

    factory = FakeSourceFactory(initial=snapshot())
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    load = mocker.patch.object(new_container_routes, "load_repo_config")
    load.return_value.default_branch = "develop"
    branches = mocker.patch.object(
        new_container_routes, "host_branches", return_value=("local/topic", "release")
    )
    with TestClient(create_app(deps)) as client:
        response = client.get("/api/repos/alpha/new-container")
        assert response.status_code == 200
        assert response.json() == {
            "default_branch": "develop",
            "branches": ["local/topic", "release"],
        }
        assert str(load.call_args.args[0]) == "/repos/alpha"
        branches.assert_called_once_with("/repos/alpha")


@pytest.mark.parametrize(
    "mode,scope,excluded,auth_enabled,status",
    [
        ("full", [], [], True, 401),
        ("full", ["alpha"], [], False, 404),
        ("full", [], ["alpha"], False, 404),
        ("allowlist", [], [], False, 403),
    ],
)
def test_new_container_routes_do_not_read_branches_or_dispatch_without_access(
    mocker, mode, scope, excluded, auth_enabled, status
):
    from jailbee.web.routes import new_container_routes
    from tests.web_fakes import FakeSnapshotSource

    read = mocker.patch.object(new_container_routes, "host_branches")
    run = mocker.patch.object(FakeSnapshotSource, "run_action")
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snapshot()),
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=auth_enabled,
        allow_unauthenticated_remote=True,
        repo_scope=RemoteRepoScope(frozenset(scope)),
        action_policy=RemoteWebConfig(
            commands={"mode": mode, "allow": ["stop"]}, excluded_repos=excluded
        ),
    )
    with TestClient(create_app(deps)) as client:
        url = "/api/repos/alpha/new-container"
        assert client.get(url).status_code == status
        assert client.post(url, json={"branch": "work", "base": "dev"}).status_code == status
    read.assert_not_called()
    run.assert_not_called()


def test_new_container_form_reports_state_service_refusal(mocker):
    from tests.web_fakes import FakeSnapshotSource

    def reject(source, run):
        source.rejected[run.entry_id] = "Repository is no longer visible"
        source.on_update()

    mocker.patch.object(FakeSnapshotSource, "run_action", reject)
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snapshot()),
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client:
        response = client.post(
            "/api/repos/alpha/new-container", json={"branch": "work", "base": "dev"}
        )
    assert response.status_code == 409
    assert response.json() == {"detail": "Repository is no longer visible"}


def test_child_submenu_is_first_and_orders_children_by_activity():
    from datetime import timedelta

    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.orchestration.view import ChildView
    from tests.test_web_menu_layout import menus_for
    from tests.web_fakes import container, repo_group

    child = ChildView("alpha-parent", "working", (), False, ())

    def row(name, age):
        stamp = START - timedelta(seconds=age)
        session = SessionMark("busy", since=stamp, last_event_at=stamp)
        summary = AgentSummary("claude", "busy", stamp, None, 1, sessions=(session,))
        return container(name, child=child, agent_status=(summary,))

    group = repo_group(
        "alpha",
        container("alpha-parent"),
        row("alpha-a-old", 600),
        row("alpha-z-new", 10),
        container(
            "alpha-m-creating", child=child, job_kind="create", job_live=True, job_phase="cloning"
        ),
        container("alpha-other"),
    )
    menus = menus_for(group)
    entries = menus["containers"]["alpha-parent"]
    assert entries[0]["label"] == "Child containers (3)"
    assert entries[0]["child_containers"] == ["alpha-m-creating", "alpha-z-new", "alpha-a-old"]
    assert not any("child_containers" in item for item in menus["containers"]["alpha-other"])


def test_child_submenu_includes_only_visible_cross_repository_children():
    from jailbee.orchestration.view import ChildView
    from tests.web_fakes import container, repo_group, snapshot_of

    child = ChildView("alpha-parent", "working", (), False, ())
    factory = FakeSourceFactory(
        initial=snapshot_of(
            repo_group("alpha", container("alpha-parent")),
            repo_group("beta", container("beta-child", repo="beta", child=child)),
            repo_group("secret", container("secret-child", repo="secret", child=child)),
        )
    )
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}, excluded_repos=["secret"]),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        menus = receive(ws, "action_menus")
    entry = menus["containers"]["alpha-parent"][0]
    assert entry["label"] == "Child containers (1)"
    assert entry["child_containers"] == ["beta-child"]
    assert "secret-child" not in str(menus)


@pytest.mark.parametrize("kind,name", [("containers", "alpha-one"), ("repositories", "alpha")])
@pytest.mark.parametrize(
    "mode,allow,excluded,unlocked,reason",
    [
        ("full", [], [], False, "remote.web.credential_groups is off"),
        ("full", [], [], True, None),
        ("allowlist", ["account group set", "account group use"], [], True, None),
        ("allowlist", ["restart"], [], True, "not allowed"),
        ("disabled", [], [], True, "disabled"),
        ("full", [], ["hidden"], True, "repositories are hidden"),
    ],
)
def test_credential_group_menu_runs_only_when_policy_permits(
    kind, name, mode, allow, excluded, unlocked, reason
):
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(
            commands={"mode": mode, "allow": allow},
            excluded_repos=excluded,
            credential_groups=unlocked,
        ),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        menu = receive(ws, "action_menus")
        item = next(i for i in flat_items(menu[kind][name]) if i["label"] == "Credential group…")
        assert "argv" not in item
        if reason:
            assert item["disabled"] is True
            assert reason in item["reason"]
            send(ws, "run_menu_item", request_id="refused", item_id=item["id"])
            reply = receive(ws, ("action_rejected", "action_started"))
            assert reply["type"] == "action_rejected"
            assert reason in reply["reason"]
            assert factory.only.runs == []
        else:
            assert not item.get("disabled")
            send(ws, "run_menu_item", request_id="change", item_id=item["id"])
            receive(ws, "action_started")
            request = factory.only.runs[-1]
            assert request.argv == (
                ["account", "group", "set"]
                if kind == "repositories"
                else ["account", "group", "use", "--container", "alpha-one"]
            )
            assert request.cwd == "/repos/alpha"
            assert request.target == name
            # A handle already sent to a browser never bypasses a policy change.
            deps.action_policy.credential_groups = False
            send(ws, "run_menu_item", request_id="revoked", item_id=item["id"])
            reply = receive(ws, ("action_rejected", "action_started"))
            assert reply["type"] == "action_rejected"
            assert "remote.web.credential_groups is off" in reply["reason"]
            assert len(factory.only.runs) == 1


def test_picker_refusals_and_agent_operations_keep_their_shared_slots():
    from tests.test_web_menu_layout import menus_for
    from tests.web_fakes import container, repo_group

    group = repo_group("alpha", container("alpha-one"))
    menus = menus_for(group)
    leaves = flat_items(menus["containers"]["alpha-one"])
    assert (
        next(item for item in leaves if item["label"] == "Open a new agent window now")["hotkey"]
        == "Y"
    )
    assert (
        next(item for item in leaves if item["label"] == "Close an agent session…")["hotkey"] == "K"
    )
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "allowlist", "allow": ["restart"]}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        leaves = flat_items(receive(ws, "action_menus")["containers"]["alpha-one"])
        denied = next(item for item in leaves if item["label"] == "Create snapshot")
        assert denied["disabled"] is True and "not allowed" in denied["reason"]
        send(ws, "run_menu_item", request_id="refused-picker", item_id=denied["id"])
        assert receive(ws, "action_rejected")["request_id"] == "refused-picker"
        assert not factory.only.runs


def test_accounts_query_filters_shared_usage_and_reports_scope_changes():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        repo_scope=RemoteRepoScope(frozenset({"hidden"})),
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        factory.only.view_rows["accounts"] = [
            {
                "agent": "claude",
                "account": "work@example.test",
                "group": "shared",
                "state": "live",
                "repos": ["alpha", "hidden"],
                "containers": ["alpha-one", "hidden-secret"],
                "quota": [],
            },
            {"agent": "claude", "repos": ["hidden"], "containers": ["hidden-secret"]},
        ]
        send(ws, "get_action_view", request_id="accounts", view="accounts")
        reply = receive(ws, "action_view")
        assert reply["request_id"] == "accounts" and reply["error"] is None
        assert len(reply["rows"]) == 1
        assert reply["rows"][0]["repos"] == ["alpha"]
        assert reply["rows"][0]["containers"] == ["alpha-one"]
        assert "hidden" not in str(reply)
        assert factory.only.view_queries[-1][2] == ["hidden"]
        factory.only.view_rows["quota"] = [
            {
                "agent": "codex",
                "account": "work",
                "group": None,
                "repos": ["alpha", "hidden"],
                "containers": ["alpha-one", "hidden-secret"],
                "observed_at": "2026-12-03T00:00:00+00:00",
                "windows": [],
            },
            {
                "agent": "codex",
                "account": "private",
                "repos": ["hidden"],
                "containers": ["hidden-secret"],
            },
        ]
        send(ws, "get_action_view", request_id="quota", view="quota")
        quotas = receive(ws, "action_view")
        assert quotas["error"] is None
        assert len(quotas["rows"]) == 1
        assert quotas["rows"][0]["account"] == "work"
        assert quotas["rows"][0]["containers"] == ["alpha-one"]
        assert "hidden" not in str(quotas)
        send(ws, "get_action_menus")
        assert any(
            i.get("view") == "accounts" for i in receive(ws, "action_menus")["global_actions"]
        )
        deps.action_policy.commands.mode = "disabled"
        send(ws, "get_action_view", request_id="revoked", view="accounts")
        denied = receive(ws, "action_view")
        assert denied["error"] and denied["rows"] == []


def test_action_menus_expose_one_container_tree_with_ancestors():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        menus = receive(ws, "action_menus")
    full = menus["containers"]["alpha-one"]
    assert "card_containers" not in menus
    assert [item["label"] for item in full if item["label"] in {"Repository", "Global"}] == [
        "Repository",
        "Global",
    ]
    assert all(
        item["section"] == "Ancestors" for item in full if item["label"] in {"Repository", "Global"}
    )


def test_full_context_trees_reuse_scopes_keys_and_global_items():
    from tests.test_web_menu_layout import menus_for
    from tests.web_fakes import container, repo_group

    menus = menus_for(repo_group("alpha", container("alpha-one")))
    root = menus["containers"]["alpha-one"]
    assert [item["label"] for item in root[-2:]] == ["Repository", "Global"]
    assert [item["hotkey"] for item in root[-2:]] == [",", "."]
    assert not any(item["label"] in {"Container", "Actions"} for item in root)
    repository = root[-2]["items"]
    assert [item["label"] for item in repository] == [
        item["label"] for item in menus["repositories"]["alpha"][:-1]
    ]
    egress = next(item for item in flat_items(repository) if item["label"] == "Egress…")
    assert egress["target"] == "repo:alpha" and egress["hotkey"] == "e"
    global_items = flat_items(root[-1]["items"])
    assert not any(item.get("view") == "notifications" for item in global_items)
    assert {item["label"] for item in global_items} >= {
        "Stop all…",
        "Accounts",
        "Settings",
        "Keyboard shortcuts",
    }
    assert "sessions" not in menus
    # The session breadcrumb and status menu still consume the session-only tree.
    session = menus["own_sessions"]["alpha-one"]
    assert [item["label"] for item in session] == [
        "Close session…",
        "Jump to…",
        "Jump to end",
        "Recent sessions",
    ]


def test_repository_egress_opens_read_only_scoped_view():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}, network=True),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        menu = receive(ws, "action_menus")
        item = next(i for i in flat_items(menu["repositories"]["alpha"]) if i["label"] == "Egress…")
        assert item["view"] == "egress"
        assert item["target"] == "repo:alpha"
        factory.only.view_rows["egress"] = [
            {"entry": "repo.example", "source": "repo", "redundant": False},
        ]
        send(ws, "get_action_view", request_id="repo", view="egress", name="repo:alpha")
        panel = receive(ws, "action_view")
        assert panel["error"] is None
        assert [row["entry"] for row in panel["rows"]] == ["repo.example"]
        assert panel["add"] is None and panel["rows"][0].get("remove") is None
        assert factory.only.view_queries[-1][1] == "repo:alpha"
        send(ws, "run_menu_item", request_id="no-command", item_id=item["id"])
        assert receive(ws, "action_rejected")["request_id"] == "no-command"
        assert not factory.only.runs
        send(ws, "get_action_view", request_id="hidden", view="egress", name="repo:hidden")
        assert receive(ws, "action_view")["error"]


@pytest.mark.parametrize("network", [False, True])
def test_egress_view_scoped_rows_opaque_actions_and_network_gate(network):
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}, network=network),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        factory.only.view_rows["egress"] = [
            {"entry": "repo.example", "source": "repo", "redundant": False},
            {"entry": "extra.example", "source": "container", "redundant": False},
        ]
        send(ws, "get_action_menus")
        menu = receive(ws, "action_menus")
        item = next(
            i for i in flat_items(menu["containers"]["alpha-one"]) if i["label"] == "Egress…"
        )
        assert item["view"] == "egress"
        send(ws, "get_action_view", request_id="egress", view="egress", name="alpha-one")
        panel = receive(ws, "action_view")
        assert panel["error"] is None
        assert panel["rows"][0].get("remove") is None
        remove = panel["rows"][1]["remove"]
        assert bool(panel["add"]) is network
        # Opaque remove becomes an explicit scoped command through the shared host.
        send(ws, "run_menu_item", request_id="remove", item_id=remove["id"])
        receive(ws, "action_started")
        assert factory.only.runs[-1].argv == ["net", "egress", "rm", "extra.example", "alpha-one"]
        if network:
            send(ws, "run_menu_item", request_id="add", item_id=panel["add"]["id"])
            receive(ws, "action_started")
            # Missing destination goes to the command's prompt channel, not a web form.
            assert factory.only.runs[-1].argv == [
                "net",
                "egress",
                "add",
                "--container",
                "alpha-one",
            ]
            deps.action_policy.network = False
            send(ws, "run_menu_item", request_id="revoked", item_id=panel["add"]["id"])
            assert receive(ws, "action_rejected")["request_id"] == "revoked"
        factory.only.view_rows["egress"] = []
        send(ws, "run_menu_item", request_id="stale", item_id=remove["id"])
        assert receive(ws, "action_rejected")["request_id"] == "stale"
        send(ws, "get_action_view", request_id="hidden", view="egress", name="hidden-secret")
        assert receive(ws, "action_view")["error"]
        factory.only.view_error = "Rules unavailable"
        send(ws, "get_action_view", request_id="failure", view="egress", name="alpha-one")
        assert receive(ws, "action_view")["error"] == "Rules unavailable"


def test_mount_action_waits_for_state_service_acceptance_or_refusal():
    initial = snapshot("alpha-one")
    initial.groups[0].optional_mounts = ("data",)
    factory = FakeSourceFactory(initial=initial)
    app = create_app(
        WebDeps(
            snapshot_source=factory,
            engine=get_engine(),
            pin=PinHolder(),
            auth_enabled=False,
            allow_unauthenticated_remote=True,
            action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full"), mounts=True),
        )
    )
    with TestClient(app) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        source = factory.only
        source.view_rows["mounts"] = [{"kind": "data", "description": "Data", "path": "/data"}]
        send(ws, "get_action_view", request_id="view", view="mounts", name="alpha-one")
        item = receive(ws, "action_view")["rows"][0]["mount"]
        send(ws, "run_menu_item", request_id="runner-refusal", item_id=item["id"])
        assert receive(ws, "action_accepted")["request_id"] == "runner-refusal"
        wait_until(lambda: bool(source.runs))
        request = source.runs[0]
        # A query in the same lane proves that dispatch completed while the
        # service has not yet responded; it must not emit a premature start.
        send(ws, "run_menu_item", request_id="retry", item_id=item["id"])
        wait_until(lambda: len(source.runs) == 2)
        source.rejected[request.entry_id] = "Repository no longer authorized"
        source.on_update()
        rejected = receive(ws, ("action_rejected", "action_started"))
        assert (rejected["type"], rejected["request_id"]) == ("action_rejected", "runner-refusal")
        assert rejected["reason"] == "Repository no longer authorized"
        acknowledge_mount(factory)
        started = receive(ws, ("action_rejected", "action_started"))
        assert (started["type"], started["request_id"], started["entry_id"]) == (
            "action_started",
            "retry",
            source.runs[-1].entry_id,
        )


def acknowledge_mount(factory, count=None):
    from jailbee.state_service.protocol import ActionEntry

    source = factory.only
    if count is not None:
        wait_until(lambda: len(source.runs) >= count)
    request = source.runs[-1]
    source.entries[request.entry_id] = ActionEntry(
        request.entry_id,
        request.argv,
        request.cwd,
        request.target,
        request.origin,
        "web",
        request.repo_root,
        request.prefix,
        owner_id=request.owner_id,
        request_id=request.request_id,
    )
    source.on_update()


def test_mounts_dialog_lists_disabled_kinds_and_runs_existing_actions(tmp_path):
    initial = snapshot("alpha-one")
    initial.groups[0].optional_mounts = ("aws", "data")
    initial.groups[0].web_mountable = ("data",)
    factory = FakeSourceFactory(initial=initial)
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="full"), mount_roots=[RemoteMountRoot(path=tmp_path)]
        ),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        factory.only.view_rows["mounts"] = [
            {"kind": "aws", "description": "AWS credentials", "path": "/root/.aws"},
            {"kind": "data", "description": "Data", "path": "/data"},
        ]
        send(ws, "get_action_view", request_id="mounts", view="mounts", name="alpha-one")
        reply = receive(ws, "action_view")
        assert reply["error"] is None
        aws, data = reply["rows"]
        assert aws["path"] == "/root/.aws"
        assert aws["mount"] is None
        assert "disabled by remote policy" in aws["mount_reason"]
        assert aws["unmount"] is not None
        assert data["mount"] is not None and data["unmount"] is not None
        assert "on" not in data
        send(ws, "run_menu_item", request_id="not-attached", item_id=aws["unmount"]["id"])
        decision = receive(ws, ("action_rejected", "action_started"))
        assert (decision["type"], decision["request_id"]) == ("action_rejected", "not-attached")
        assert not factory.only.runs
        send(ws, "run_menu_item", request_id="attach", item_id=data["mount"]["id"])
        acknowledge_mount(factory, 1)
        receive(ws, "action_started")
        assert factory.only.runs[-1].argv == ["mount", "--", "data", "alpha-one"]

        updated = snapshot("alpha-one", seq=2)
        updated.groups[0].optional_mounts = ("aws", "data")
        updated.groups[0].web_mountable = ("data",)
        updated.groups[0].containers[0].optional_mounts = ("aws",)
        factory.only.push(updated)
        # Even a new menu publication must not invalidate the dialog's own IDs.
        send(ws, "get_action_menus")
        receive(ws, "action_menus")
        send(ws, "run_menu_item", request_id="detach", item_id=aws["unmount"]["id"])
        acknowledge_mount(factory, 2)
        receive(ws, "action_started")
        assert factory.only.runs[-1].argv == ["unmount", "--", "aws", "alpha-one"]

        # A previously offered attach ID cannot override a current policy change.
        deps.action_policy.commands = RemoteCommandPolicy(mode="allowlist", allow=["ls"])
        source = factory.only
        run_action = source.run_action

        def acknowledge_unexpected_dispatch(request):
            run_action(request)
            acknowledge_mount(factory)

        # A guard regression also has a wire outcome, not a hung receive.
        source.run_action = acknowledge_unexpected_dispatch
        send(ws, "run_menu_item", request_id="now-denied", item_id=data["mount"]["id"])
        decision = receive(ws, ("action_rejected", "action_started"))
        assert (decision["type"], decision["request_id"]) == ("action_rejected", "now-denied")
        assert len(factory.only.runs) == 2


def test_egress_unlock_never_bypasses_command_allowlist():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(
            commands={"mode": "allowlist", "allow": ["net egress ls", "net egress rm"]},
            network=True,
        ),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        factory.only.view_rows["egress"] = [
            {"entry": "extra.example", "source": "container", "redundant": False}
        ]
        send(ws, "get_action_view", request_id="limited", view="egress", name="alpha-one")
        reply = receive(ws, "action_view")
        assert reply["add"] is None and reply["rows"][0]["remove"]


@pytest.mark.parametrize(
    "mounts,orchestration", [(False, "off"), (True, "off"), (False, "ssh"), (True, "ssh")]
)
def test_extra_actions_resolve_opaque_commands_and_obey_unlocks(mounts, orchestration):
    from jailbee.lifecycle import ServiceState

    initial = snapshot("alpha-one")
    group = initial.groups[0]
    group.optional_mounts = ("aws",)
    group.autostart_services = ("api",)
    group.orchestration_profiles = ("worker",)
    container = group.containers[0]
    container.services = (ServiceState("api", "ready"),)
    container.pr_number = 42
    factory = FakeSourceFactory(initial=initial)
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(
            commands={"mode": "full"}, mounts=mounts, orchestration=orchestration
        ),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        menu = receive(ws, "action_menus")["containers"]["alpha-one"]
        items = flat_items(menu)

        def subgroups(nodes):
            return {
                e["label"]: {leaf["label"] for leaf in flat_items(e["items"])}
                for e in nodes
                if "items" in e
            } | {
                label: children
                for e in nodes
                if "items" in e
                for label, children in subgroups(e["items"]).items()
            }

        groups = subgroups(menu)
        expected = {
            "List snapshots": ["snapshot", "ls", "alpha-one"],
            "Create snapshot": ["snapshot", "create", "alpha-one"],
            "Restore snapshot…": ["snapshot", "restore", "alpha-one"],
            "Delete snapshot…": ["snapshot", "delete", "alpha-one"],
            "List services": ["service", "ls", "alpha-one"],
            "Start services…": ["service", "start", "alpha-one"],
            "Stop services…": ["service", "stop", "alpha-one"],
            "Restart services…": ["service", "restart", "alpha-one"],
            "Service logs…": ["service", "logs", "alpha-one"],
            "Follow service logs…": ["service", "logs", "--follow", "alpha-one"],
            "Agent for this container…": ["agent", "use", "--container", "alpha-one"],
            "Bind to PR…": ["pr", "bind", "alpha-one"],
            "Unbind PR #42": ["pr", "unbind", "alpha-one"],
            "Fetch PR from GitHub": ["pr", "fetch", "alpha-one"],
        }
        labels = {item["label"] for item in items}
        assert "Mounts" in labels
        assert "Mount aws…" not in labels
        # Orchestration is one leaf opening the grant editor, as the terminal's entry.
        assert ("Orchestration…" in labels) is (orchestration != "off")
        assert "Orchestration" not in groups
        if orchestration != "off":
            editor = next(i for i in items if i["label"] == "Orchestration…")
            assert editor["view"] == "orchestration" and editor["icon"] == "orchestration"
            send(ws, "run_menu_item", request_id="editor", item_id=editor["id"])
            assert receive(ws, "action_rejected")["request_id"] == "editor"
        credential_group = next(i for i in items if i["label"] == "Credential group…")
        assert credential_group["disabled"] is True
        assert credential_group["reason"] == (
            "disabled for remote use: remote.web.credential_groups is off"
        )
        assert not labels & {"Open shell", "Attach tmux", "Open PR"}
        for label, argv in expected.items():
            item = next((i for i in flat_items(items) if i["label"] == label), None)
            assert item is not None, label
            assert "argv" not in item
            if label in {"Restore snapshot…", "Delete snapshot…"}:
                assert item["danger"] is True
                assert "asks_itself" not in item
            # A picker leaf sits in its submenu, where the terminal has its picker entry.
            family = {
                "snapshot": "Snapshots",
                "service": "Services",
                "mount": "Mounts",
            }.get(argv[0])
            if family is not None:
                assert label in groups[family], label
            assert item["section"] == ("Pull request" if argv[0] == "pr" else "")
            send(ws, "run_menu_item", request_id=label, item_id=item["id"])
            receive(ws, "action_started")
            assert factory.only.runs[-1].argv == argv
            assert factory.only.runs[-1].cwd == "/repos/alpha"
        # A previously issued handle cannot survive unlock revocation or scope changes.
        guarded = None
        if mounts:
            factory.only.view_rows["mounts"] = [
                {"kind": "aws", "description": "", "path": "/root/.aws"}
            ]
            send(ws, "get_action_view", request_id="mounts", view="mounts", name="alpha-one")
            guarded = receive(ws, "action_view")["rows"][0]["mount"]
        if guarded:
            deps.action_policy.mounts = False
            send(ws, "run_menu_item", request_id="revoked", item_id=guarded["id"])
            assert receive(ws, "action_rejected")["request_id"] == "revoked"
        stale = next(i for i in items if i["label"] == "List snapshots")
        deps.action_policy.excluded_repos.append("alpha")
        send(ws, "run_menu_item", request_id="excluded", item_id=stale["id"])
        reply = ws.receive_json()
        while reply["type"] not in {"action_rejected", "action_started"}:
            reply = ws.receive_json()
        assert reply["type"] == "action_rejected" and reply["request_id"] == "excluded"
        deps.action_policy.excluded_repos.clear()
        factory.only.push(snapshot(seq=2))
        send(ws, "get_action_menus")
        assert "alpha-one" not in (receive(ws, "action_menus").get("containers") or {})
        send(ws, "run_menu_item", request_id="gone", item_id=stale["id"])
        reply = ws.receive_json()
        while reply["type"] not in {"action_rejected", "action_started"}:
            reply = ws.receive_json()
        assert reply["type"] == "action_rejected" and reply["request_id"] == "gone"


def test_web_mount_roots_use_only_web_gathered_kinds_not_ssh(tmp_path, mocker, make_cfg):
    from jailbee.dashboard import model as dmodel
    from jailbee.global_config import GlobalConfig

    web_root, ssh_root = tmp_path / "web", tmp_path / "ssh"
    web_root.mkdir()
    ssh_root.mkdir()
    cfg = make_cfg(
        tmp_path / "alpha",
        optional_mounts={
            "web-data": {"host": str(web_root), "container": "/web"},
            "ssh-only": {"host": str(ssh_root), "container": "/ssh"},
        },
    )
    policy = RemoteWebConfig(commands={"mode": "full"}, mount_roots=[{"path": web_root}])
    global_cfg = GlobalConfig(remote={"web": policy, "ssh": {"mount_roots": [{"path": ssh_root}]}})
    initial = snapshot("alpha-one")
    mocker.patch.object(dmodel, "global_config_or_defaults", return_value=global_cfg)
    mocker.patch.object(dmodel, "load_repo_config", return_value=cfg)
    mocker.patch.object(dmodel, "list_containers", return_value=initial.groups[0].containers)
    groups = dmodel.gather_rows(mocker.MagicMock(), [cfg.repo_root], with_git=False)
    assert groups[0].remote_mountable == ("ssh-only",)
    assert groups[0].web_mountable == ("web-data",)
    factory = FakeSourceFactory(initial=replace(initial, groups=groups))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=policy,
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        items = flat_items(receive(ws, "action_menus")["containers"]["alpha-one"])
        labels = {i["label"] for i in items}
        assert "Mounts" in labels
        factory.only.view_rows["mounts"] = [
            {"kind": "web-data", "description": "", "path": "/web"},
            {"kind": "ssh-only", "description": "", "path": "/ssh"},
        ]
        send(ws, "get_action_view", request_id="mounts", view="mounts", name="alpha-one")
        rows = receive(ws, "action_view")["rows"]
        item = rows[0]["mount"]
        assert item is not None
        assert rows[1]["mount"] is None and rows[1]["mount_reason"]
        assert str(web_root) not in str(rows)
        send(ws, "run_menu_item", request_id="mount", item_id=item["id"])
        acknowledge_mount(factory, 1)
        receive(ws, "action_started")
        assert factory.only.runs[-1].argv == ["mount", "--", "web-data", "alpha-one"]
        policy.mount_roots.clear()
        send(ws, "run_menu_item", request_id="revoked", item_id=item["id"])
        assert receive(ws, "action_rejected")["request_id"] == "revoked"


def test_existing_grant_mount_and_autostart_narrowing_remain_independently_permitted():
    from jailbee import background
    from jailbee.orchestration.view import GrantView
    from tests.web_fakes import container

    initial = snapshot("alpha-one")
    group = initial.groups[0]
    group.optional_mounts = ("aws",)
    info = group.containers[0]
    info.optional_mounts = ("aws",)
    info.grant = GrantView(4, (), (), False, ())
    info.job_kind = background.JOB_AUTOSTART
    info.job_phase = "autostart:setup"
    info.job_pid = 123
    info.job_live = True
    group.containers.append(container("alpha-other"))
    factory = FakeSourceFactory(initial=initial)
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}, orchestration="ssh"),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        items = flat_items(receive(ws, "action_menus")["containers"]["alpha-one"])
        factory.only.view_rows["mounts"] = [
            {"kind": "aws", "description": "", "path": "/root/.aws"}
        ]
        send(ws, "get_action_view", request_id="mounts", view="mounts", name="alpha-one")
        unmount = receive(ws, "action_view")["rows"][0]["unmount"]
        send(ws, "run_menu_item", request_id="unmount", item_id=unmount["id"])
        acknowledge_mount(factory, 1)
        receive(ws, "action_started")
        assert factory.only.runs[-1].argv == ["unmount", "--", "aws", "alpha-one"]
        expected = {
            # Inside Autostart →, which labels its leaves as the terminal does.
            "Cancel…": ["autostart", "cancel", "alpha-one"],
        }
        for label, argv in expected.items():
            item = next(i for i in items if i["label"] == label)
            send(ws, "run_menu_item", request_id=label, item_id=item["id"])
            receive(ws, "action_started")
            assert factory.only.runs[-1].argv == argv
        # Revoke is the narrowing checked below: a second grant change would wait
        # for the first to settle (`grant_guard`).
        edits = {
            "save": (
                {"kind": "save_profile", "name": "lead"},
                ["orchestrate", "profile", "save", "--", "alpha-one", "lead"],
            ),
            "adopt": (
                {"kind": "adopt", "name": "alpha-other"},
                ["orchestrate", "adopt", "--", "alpha-one", "alpha-other"],
            ),
        }
        for request_id, (edit, argv) in edits.items():
            send(ws, "edit_orchestration", request_id=request_id, name="alpha-one", edit=edit)
            receive(ws, "action_started")
            assert factory.only.runs[-1].argv == argv
        deps.action_policy.orchestration = "off"
        send(
            ws,
            "edit_orchestration",
            request_id="revoked",
            name="alpha-one",
            edit={"kind": "limit", "value": 2},
        )
        assert receive(ws, "action_rejected")["request_id"] == "revoked"
        send(
            ws, "edit_orchestration", request_id="narrow", name="alpha-one", edit={"kind": "revoke"}
        )
        receive(ws, "action_started")
        assert factory.only.runs[-1].argv == ["orchestrate", "revoke", "--", "alpha-one"]
        send(ws, "get_action_menus")
        labels = {
            i["label"] for i in flat_items(receive(ws, "action_menus")["containers"]["alpha-one"])
        }
        assert "Orchestration…" in labels and "Mounts" in labels
        assert "Mount aws…" not in labels


def test_extra_lifecycle_autostart_and_memory_are_reachable_and_allowlist_filtered():
    from jailbee import background

    initial = snapshot("alpha-one")
    group = initial.groups[0]
    group.autostart_profiles = ("all", "none")
    container = group.containers[0]
    container.autostart_rerunnable = True
    container.job_kind = background.JOB_AUTOSTART
    container.job_phase = "failed"
    container.job_live = False
    factory = FakeSourceFactory(initial=initial)
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(
            commands={
                "mode": "allowlist",
                "allow": [
                    "restart",
                    "autostart run",
                    "autostart status",
                    "autostart profile",
                    "mem",
                ],
            }
        ),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        items = flat_items(receive(ws, "action_menus")["containers"]["alpha-one"])
        expected = {
            "Restart with…": ["restart", "--choose-options", "alpha-one"],
            "Profile…": ["autostart", "profile", "--choose", "alpha-one"],
            "Re-run…": ["autostart", "run", "alpha-one"],
            "Status": ["autostart", "status", "alpha-one"],
        }
        for label, argv in expected.items():
            item = next((i for i in flat_items(items) if i["label"] == label), None)
            assert item is not None, label
            assert item.get("output", False) is (label == "Status")
            send(ws, "run_menu_item", request_id=label, item_id=item["id"])
            receive(ws, "action_started")
            assert factory.only.runs[-1].argv == argv
        assert not any(
            "snapshot" in i["label"].lower() or "orchestration" in i["label"].lower()
            for i in enabled_items(items)
        )
        deps.action_policy.commands.allow = ["autostart status"]
        restart_with = next(i for i in flat_items(items) if i["label"] == "Restart with…")
        send(ws, "run_menu_item", request_id="revoked", item_id=restart_with["id"])
        assert receive(ws, "action_rejected")["request_id"] == "revoked"


def test_disabled_policy_sends_disabled_flag_with_only_view_items():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        action_policy=RemoteWebConfig(commands={"mode": "disabled"}),
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        listen="127.0.0.1",
        allow_unauthenticated_remote=True,
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        menus = receive(ws, "action_menus")
        assert menus["disabled"] is True
        assert set(menus["repositories"]) == {"alpha"}
        assert {i["view"] for i in enabled_items(menus["global_actions"])} == {
            "settings",
            "lock",
            "shortcuts",
        }
        items = [i for i in menus["containers"]["alpha-one"] if "view" in i]
        credential = next(
            i
            for i in flat_items(menus["containers"]["alpha-one"])
            if i["label"] == "Credential group…"
        )
        assert credential["disabled"] and credential["reason"]
        assert [(i["label"], i["view"]) for i in items] == [
            ("Files", "files"),
            ("Sessions", "sessions"),
        ]
        for item in items:
            send(ws, "run_menu_item", request_id=item["label"], item_id=item["id"])
            rejected = receive(ws, "action_rejected")
            assert rejected["request_id"] == item["label"]
            assert "browser view" in rejected["reason"]
        assert factory.only.runs == []


def test_restart_menu_resolves_current_target_and_audits_device():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    pin = PinHolder()
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=pin,
        action_policy=RemoteWebConfig(commands={"mode": "allowlist", "allow": ["restart"]}),
        repo_scope=RemoteRepoScope(frozenset({"hidden"})),
    )
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "Phone"}
        ).json()["token"]
        with client.websocket_connect("/api/ws") as ws:
            send(ws, "auth", token=token)
            receive(ws, "hello")
            send(ws, "get_action_menus")
            menu = receive(ws, "action_menus")
            items = enabled_items(
                [
                    i
                    for i in menu["containers"]["alpha-one"]
                    if i["label"] not in {"Repository", "Global"}
                ]
            )
            # Sessions is a browser view, offered whatever the command policy (Files
            # arrives disabled: no repository directory); everything else the
            # allowlist does not name arrives disabled too.
            assert [item["label"] for item in items] == ["Sessions", "Restart", "Restart with…"]
            items = items[1:]
            assert all("argv" not in item for item in items)
            send(ws, "run_menu_item", request_id="restart-1", item_id=items[0]["id"])
            accepted = receive(ws, "action_started")
            assert accepted["request_id"] == "restart-1"
            request = factory.only.runs[0]
            assert request.argv == ["restart", "alpha-one"]
            assert request.transport == "web"
            assert request.origin == "Phone"
            assert request.owner_id == factory.only.dashboard_id
            assert request.cwd == request.repo_root == "/repos/alpha"
            assert request.excluded_prefixes == ["hidden"]
            send(ws, "run_menu_item", request_id="bad", item_id="invented")
            assert receive(ws, "action_rejected")["request_id"] == "bad"
        from jailbee.web.auth_admin import recent_events

        rows = recent_events(deps.engine)
        assert any(row.event == "action_run" and row.device_name == "Phone" for row in rows)
        assert any(row.event == "action_refused" and row.device_name == "Phone" for row in rows)


def test_unknown_or_stale_choice_is_refused_and_runs_belong_to_the_requesting_tab():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "allowlist", "allow": ["restart"]}),
    )
    with (
        TestClient(create_app(deps)) as client,
        client.websocket_connect("/api/ws") as one,
        client.websocket_connect("/api/ws") as two,
    ):
        for ws in (one, two):
            send(ws, "auth", token="")
            receive(ws, "hello")
            send(ws, "get_action_menus")
        menu_one = receive(one, "action_menus")
        menu_two = receive(two, "action_menus")
        id_one = enabled_items(menu_one["containers"]["alpha-one"])[1]["id"]
        id_two = enabled_items(menu_two["containers"]["alpha-one"])[1]["id"]
        # Tabs share one menu computation (#226): the handle is the same, and
        # every run is still checked against the live policy and scope.
        assert id_one == id_two
        send(two, "run_menu_item", request_id="unknown", item_id="not-an-item")
        assert "stale" in receive(two, "action_rejected")["reason"]
        send(one, "run_menu_item", request_id="own", item_id=id_one)
        receive(one, "action_started")
        request = factory.only.runs[0]
        factory.only.rejected[request.entry_id] = "policy changed"
        factory.only.push(snapshot("alpha-one", seq=2))
        assert receive(one, "action_rejected")["request_id"] == "own"
        # The observer receives shared entries, not the other tab's run acknowledgement/refusal.
        send(two, "get_action_menus")
        assert receive(two, "action_menus")["containers"]
        factory.only.push(snapshot(seq=3))
        send(one, "run_menu_item", request_id="stale", item_id=id_one)
        assert "stale" in receive(one, "action_rejected")["reason"]
        assert len(factory.only.runs) == 1


def test_web_output_and_merge_actions_resolve_policy_checked_streaming_commands():
    from jailbee.lifecycle import ServiceState

    initial = snapshot("alpha-one")
    container = initial.groups[0].containers[0]
    container.services = (ServiceState("api", "ready"),)
    container.job_phase = "creating"
    factory = FakeSourceFactory(initial=initial)
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(
            commands={
                "mode": "allowlist",
                "allow": [
                    "git push",
                    "git diff",
                    "service logs",
                    "job log",
                    "mem",
                    "outbox browse",
                ],
            }
        ),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        items = flat_items(receive(ws, "action_menus")["containers"]["alpha-one"])
        expected = {
            "Update and merge from base (git push --merge)": [
                "git",
                "push",
                "--merge",
                "alpha-one",
            ],
            "Service logs…": ["service", "logs", "alpha-one"],
            "Job log": ["job", "log", "--follow", "alpha-one"],
            "Show diff (git diff)": ["git", "diff", "alpha-one"],
        }
        for label, argv in expected.items():
            item = next((item for item in flat_items(items) if item["label"] == label), None)
            assert item is not None, label
            assert item.get("output", False) is (not label.startswith("Update and merge"))
            send(ws, "run_menu_item", request_id=label, item_id=item["id"])
            receive(ws, "action_started")
            assert factory.only.runs[-1].argv == argv
            assert factory.only.runs[-1].transport == "web"
        # Never expose commands outside the configured allowlist.
        assert not any(
            item["label"] in {"Restart", "Stop", "Destroy", "Push PR…"}
            for item in enabled_items(items)
        )
        assert len(factory.only.runs) == len(expected)


def test_pr_push_label_changes_without_changing_menu_identity_or_dispatch(monkeypatch):
    monkeypatch.delenv("GH_REPO", raising=False)
    monkeypatch.delenv("GH_HOST", raising=False)
    initial = snapshot("alpha-one")
    factory = FakeSourceFactory(initial=initial)
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "allowlist", "allow": ["pr push"]}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")

        def menu_item(label):
            menu = receive(ws, "action_menus")["containers"]["alpha-one"]
            by_label = {item["label"]: item for item in enabled_items(flat_items(menu))}
            assert label in by_label
            return by_label[label]

        send(ws, "get_action_menus")
        initial_id = menu_item("Push PR…")["id"]
        for seq, (match, label) in enumerate((("absent", "Create PR"), (42, "Update PR #42")), 2):
            updated = snapshot("alpha-one", seq=seq)
            row = updated.groups[0].containers[0]
            row.pr_push_candidate = ("feature/one", None)
            row.pr_push_match = match
            factory.only.push(updated)
            assert menu_item(label)["id"] == initial_id
        send(ws, "run_menu_item", request_id="push", item_id=initial_id)
        receive(ws, "action_started")
        assert factory.only.runs[-1].argv == ["pr", "push", "alpha-one"]
        assert factory.only.runs[-1].transport == "web"


def test_web_pr_menu_disregards_unbound_evidence_when_gh_repo_is_overridden(monkeypatch):
    # The gatherer and the server that launches gh can have different environments.
    monkeypatch.setenv("GH_REPO", "other/repo")
    initial = snapshot("alpha-one")
    row = initial.groups[0].containers[0]
    row.pr_push_candidate = ("feature/one", None)
    row.pr_push_match = 42
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=initial),
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "allowlist", "allow": ["pr push"]}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        items = receive(ws, "action_menus")["containers"]["alpha-one"]
        labels = {item["label"] for item in enabled_items(flat_items(items))}
        assert "Push PR…" in labels and "Update PR #42" not in labels


def test_member_output_delta_and_replay():
    from jailbee.state_service.protocol import ActionEntry, MemberProgress

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "action_state")
        entry = ActionEntry(
            123,
            ["restart"],
            "/repos/alpha",
            "alpha-one",
            "Terminal dashboard",
            "none",
            "/repos/alpha",
            "alpha",
            member_progress={"one": MemberProgress("running", "😀")},
        )
        factory.only.entries[123] = entry
        factory.only.push(snapshot("alpha-one", seq=2))
        assert receive(ws, "action_state")["entries"][0]["member_progress"]["one"]["output"] == "😀"
        factory.only.entries[123] = replace(
            entry, member_progress={"one": MemberProgress("running", "😀x")}
        )
        factory.only.push(snapshot("alpha-one", seq=3))
        message = ws.receive_json()
        while message["type"] == "front_page":
            message = ws.receive_json()
        assert message["type"] == "action_output"
        assert message["outputs"] == [
            {"entry_id": 123, "member": "one", "offset": 2, "text": "x", "reset": False}
        ]
        factory.only.entries[123] = replace(
            entry, member_progress={"one": MemberProgress("running", "new")}
        )
        factory.only.push(snapshot("alpha-one", seq=4))
        assert receive(ws, "action_output")["outputs"] == [
            {"entry_id": 123, "member": "one", "offset": 0, "text": "new", "reset": True}
        ]
        send(ws, "get_action_state")
        assert (
            receive(ws, "action_state")["entries"][0]["member_progress"]["one"]["output"] == "new"
        )


def test_queue_output_delta_and_truncation_replace_without_duplicate_replay():
    from jailbee.state_service.protocol import ActionEntry

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "action_state")
        entry = ActionEntry(
            123,
            ["restart", "alpha-one"],
            "/repos/alpha",
            "alpha-one",
            "Terminal dashboard",
            "none",
            "/repos/alpha",
            "alpha",
            output="first\n",
            merge_targets=["destination"],
            request_id="tab-a-restart-uuid",
        )
        factory.only.entries[123] = entry
        factory.only.push(snapshot("alpha-one", seq=2))
        published = receive(ws, "action_state")["entries"][0]
        assert published["output"] == "first\n"
        assert published["merge_targets"] == ["destination"]
        assert published["request_id"] == "tab-a-restart-uuid"
        factory.only.entries[123] = replace(entry, output="first\nsecond\n")
        factory.only.push(snapshot("alpha-one", seq=3))
        update = ws.receive_json()
        while update["type"] == "front_page":
            update = ws.receive_json()
        assert update["type"] == "action_output"
        assert update["outputs"] == [
            {"entry_id": 123, "offset": 6, "text": "second\n", "reset": False}
        ]
        factory.only.entries[123] = replace(entry, output="[earlier output dropped]\nlast\n")
        factory.only.push(snapshot("alpha-one", seq=4))
        assert receive(ws, "action_output")["outputs"] == [
            {
                "entry_id": 123,
                "offset": 0,
                "text": "[earlier output dropped]\nlast\n",
                "reset": True,
            }
        ]
        send(ws, "get_action_state")
        assert (
            receive(ws, "action_state")["entries"][0]["output"]
            == "[earlier output dropped]\nlast\n"
        )
        with client.websocket_connect("/api/ws") as late:
            send(late, "auth", token="")
            replay = receive(late, "action_state")
            assert len(replay["entries"]) == 1
            assert replay["entries"][0]["output"] == "[earlier output dropped]\nlast\n"


def test_dismiss_one_and_clear_finished_are_scoped_policy_checked_and_audited():
    from jailbee.state_service.protocol import ActionEntry
    from jailbee.web.auth_admin import recent_events

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        repo_scope=RemoteRepoScope(frozenset({"hidden"})),
        action_policy=RemoteWebConfig(commands={"mode": "allowlist", "allow": ["restart"]}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "action_state")
        entry = ActionEntry(
            1,
            ["restart", "alpha-one"],
            "/repos/alpha",
            "alpha-one",
            "Desktop",
            "web",
            "/repos/alpha",
            "alpha",
            finished=True,
            state="done",
        )
        factory.only.entries.update(
            {
                1: entry,
                2: replace(entry, entry_id=2),
                3: replace(entry, entry_id=3, finished=False, state="running"),
                4: replace(entry, entry_id=4, prefix="hidden"),
                5: replace(entry, entry_id=5, argv=["destroy", "alpha-one"]),
            }
        )
        factory.only.push(snapshot("alpha-one", seq=2))
        listed = receive(ws, "action_state")["entries"]
        assert len(listed) == 4
        # Dismissal is view-only, even for a terminal command forbidden on the web.
        assert {e["entry_id"]: e["dismissable"] for e in listed} == {
            1: True,
            2: True,
            3: True,
            5: True,
        }
        for entry_id in (3, 4):
            send(ws, "dismiss_actions", request_id=f"denied-{entry_id}", entry_id=entry_id)
            result = receive(ws, "dismiss_result")
            assert result["request_id"] == f"denied-{entry_id}"
            assert str(entry_id) in result["refused"]
        send(ws, "dismiss_actions", request_id="one", entry_id=1)
        assert {e["entry_id"] for e in receive(ws, "action_state")["entries"]} == {2, 3, 5}
        send(ws, "dismiss_actions", request_id="finished")
        assert {e["entry_id"] for e in receive(ws, "action_state")["entries"]} == {3}
        assert set(factory.only.entries) == {3, 4}
        # The audit row is written after the state push that removed the entry.
        wait_until(
            lambda: sum(e.event == "action_dismiss" for e in recent_events(deps.engine)) == 3
        )
        assert any(e.event == "action_refused" for e in recent_events(deps.engine))


def test_stop_forwards_only_a_running_scoped_policy_checked_entry_and_audits():
    from jailbee.state_service.protocol import ActionEntry
    from jailbee.web.auth_admin import recent_events

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        repo_scope=RemoteRepoScope(frozenset({"hidden"})),
        action_policy=RemoteWebConfig(commands={"mode": "allowlist", "allow": ["restart"]}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "action_state")
        entry = ActionEntry(
            1,
            ["restart", "alpha-one"],
            "/repos/alpha",
            "alpha-one",
            "Desktop",
            "web",
            "/repos/alpha",
            "alpha",
            finished=False,
            state="running",
        )
        factory.only.entries.update(
            {
                1: entry,
                2: replace(entry, entry_id=2, finished=True, state="done"),
                4: replace(entry, entry_id=4, prefix="hidden"),
                5: replace(entry, entry_id=5, argv=["destroy", "alpha-one"]),
            }
        )
        factory.only.push(snapshot("alpha-one", seq=2))
        receive(ws, "action_state")
        # finished, out of scope, policy-refused and unknown entries are never forwarded
        for entry_id in (2, 4, 5, 99):
            send(ws, "stop_action", request_id=f"denied-{entry_id}", entry_id=entry_id)
            # A marker after it: a stop that was not refused fails here by
            # assertion instead of waiting for a rejection that never comes.
            send(ws, "get_action_state")
            seen = []
            while not seen or seen[-1]["type"] != "action_state":
                seen.append(ws.receive_json())
            rejected = [m for m in seen if m["type"] == "action_rejected"]
            assert [m["request_id"] for m in rejected] == [f"denied-{entry_id}"]
        assert factory.only.cancelled == []
        send(ws, "stop_action", request_id="one", entry_id=1)
        send(ws, "get_action_state")
        receive(ws, "action_state")
        assert factory.only.cancelled == [1]
        events = recent_events(deps.engine)
        assert sum(e.event == "action_stop" for e in events) == 1
        assert any(e.event == "action_refused" for e in events)


def test_queue_waits_for_atomic_source_replay_before_publishing():
    from jailbee.state_service.protocol import ActionEntry

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "action_state")
        factory.only.action_generation = None
        factory.only.entries[1] = ActionEntry(
            1, ["restart"], "/repos/alpha", "alpha-one", "Terminal", "none", "/repos/alpha", "alpha"
        )
        factory.only.push(snapshot("alpha-one", seq=2))
        # A menu reply is a deterministic socket barrier, with no sleeping or
        # negative receive timeout. No partial queue can precede it.
        send(ws, "get_action_menus")
        pending = []
        while (message := ws.receive_json())["type"] != "action_menus":
            pending.append(message)
        assert not any(m["type"] in {"action_state", "action_output"} for m in pending)
        factory.only.entries[2] = replace(factory.only.entries[1], entry_id=2)
        factory.only.action_generation = 2
        factory.only.push(snapshot("alpha-one", seq=3))
        assert {e["entry_id"] for e in receive(ws, "action_state")["entries"]} == {1, 2}


def test_terminal_64_bit_entry_ids_remain_addressable_from_javascript():
    from jailbee.prompt_channel import Prompt
    from jailbee.state_service.protocol import ActionEntry, ActionQuestion

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "action_state")
        entry_id = 9223372036854775807
        entry = ActionEntry(
            entry_id,
            ["restart"],
            "/repos/alpha",
            "alpha-one",
            "terminal-id",
            "none",
            "/repos/alpha",
            "alpha",
            state="awaiting",
        )
        factory.only.entries[entry_id] = entry
        factory.only.questions[entry_id] = ActionQuestion(
            entry_id, 1, Prompt(1, "confirm", "Proceed?")
        )
        factory.only.push(snapshot("alpha-one", seq=2))
        wire_id = receive(ws, "action_state")["entries"][0]["entry_id"]
        assert 0 < wire_id <= 2**53 - 1
        assert receive(ws, "action_questions")["questions"][0]["entry_id"] == wire_id
        send(
            ws, "answer_question", entry_id=wire_id, question_id=1, disposition="answer", value=True
        )
        send(ws, "get_action_menus")
        receive(ws, "action_menus")
        assert factory.only.answers == [(entry_id, 1, True)]
        factory.only.entries[entry_id] = replace(entry, finished=True, state="done")
        factory.only.push(snapshot("alpha-one", seq=3))
        receive(ws, "action_state")
        send(ws, "dismiss_actions", request_id="large-id", entry_id=wire_id)
        assert receive(ws, "action_state")["entries"] == []
        assert entry_id not in factory.only.entries


@pytest.mark.parametrize(
    "disposition,value,forwarded",
    [("answer", "renamed", "renamed"), ("cancel", "ignored", None)],
)
def test_answer_and_cancel_forward_the_value_or_none_to_the_source(disposition, value, forwarded):
    from jailbee.prompt_channel import Prompt
    from jailbee.state_service.protocol import ActionEntry, ActionQuestion

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "action_state")
        entry = ActionEntry(
            7,
            ["restart"],
            "/repos/alpha",
            "alpha-one",
            "terminal-id",
            "none",
            "/repos/alpha",
            "alpha",
            state="awaiting",
        )
        factory.only.entries[7] = entry
        factory.only.questions[7] = ActionQuestion(7, 1, Prompt(1, "text", "New name?"))
        factory.only.push(snapshot("alpha-one", seq=2))
        wire_id = receive(ws, "action_state")["entries"][0]["entry_id"]
        receive(ws, "action_questions")
        send(
            ws,
            "answer_question",
            entry_id=wire_id,
            question_id=1,
            disposition=disposition,
            value=value,
        )
        send(ws, "get_action_menus")
        receive(ws, "action_menus")
        assert factory.only.answers == [(7, 1, forwarded)]


def test_queue_remains_available_after_last_container_disappears():
    factory = FakeSourceFactory(initial=snapshot())
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        assert receive(ws, "action_menus")["disabled"] is False


@pytest.mark.parametrize("hidden_by", ["scope", "policy"])
def test_disabled_commands_keep_hidden_repositories_out_of_view_menus(hidden_by):
    from tests.web_fakes import container, repo_group, snapshot_of

    factory = FakeSourceFactory(
        initial=snapshot_of(
            repo_group("alpha", container("alpha-one")),
            repo_group("hidden", container("hidden-secret")),
        )
    )
    policy = RemoteWebConfig(commands={"mode": "disabled"})
    if hidden_by == "policy":
        policy.excluded_repos.append("hidden")
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        repo_scope=RemoteRepoScope(frozenset({"hidden"}) if hidden_by == "scope" else frozenset()),
        action_policy=policy,
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        menus = receive(ws, "action_menus")
        assert menus["disabled"] is True
        assert list(menus["containers"]) == ["alpha-one"]
        assert "hidden" not in str(menus)


@pytest.mark.parametrize("excluded", [False, True])
def test_full_policy_repository_menu_contains_maintenance_but_no_host_editors(excluded):
    factory = FakeSourceFactory(initial=snapshot())
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        repo_scope=RemoteRepoScope(frozenset({"hidden"}) if excluded else frozenset()),
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        menus = receive(ws, "action_menus")
        labels = {item["label"] for item in enabled_items(menus["repositories"]["alpha"])}
        assert {"New container…", "New from PR…", "Prune stale containers…"} <= labels
        remove = next(
            item
            for item in flat_items(menus["repositories"]["alpha"])
            if item["label"] == "Remove repo…"
        )
        assert remove["disabled"] is True
        assert remove["reason"] == "disabled for remote use: remote.web.repo_remove is off"
        send(ws, "run_menu_item", request_id="remove", item_id=remove["id"])
        assert receive(ws, "action_rejected")["reason"]
        assert not factory.only.runs
        assert ("Doctor" in labels) is not excluded
        assert ("Disk usage" in labels) is not excluded
        assert not {"Config", "Shell", "Global config"} & labels
        global_views = {item.get("view") for item in menus["global_actions"]}
        assert "help" in global_views
        assert "notifications" not in global_views
        assert not any(item["label"] in {"Quit", "Resume…"} for item in menus["global_actions"])
        config = next(item for item in menus["global_actions"] if item["label"] == "Global config")
        assert config["disabled"] is True
        assert config["reason"] == "Open global config from a local terminal"
        send(ws, "run_menu_item", request_id="global-config", item_id=config["id"])
        assert receive(ws, "action_rejected")["reason"]
        assert not factory.only.runs


def test_repository_remove_menu_runs_scoped_command_when_unlocked():
    factory = FakeSourceFactory(initial=snapshot())
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}, repo_remove=True),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        menus = receive(ws, "action_menus")
        remove = next(
            item
            for item in flat_items(menus["repositories"]["alpha"])
            if item["label"] == "Remove repo…"
        )
        assert remove.get("disabled", False) is False
        send(ws, "run_menu_item", request_id="remove", item_id=remove["id"])
        receive(ws, "action_started")
        assert factory.only.runs[-1].argv == ["repo", "rm", "alpha"]


def test_repository_and_global_menus_are_scoped_filtered_and_fresh():
    from tests.web_fakes import repo_group, snapshot_of

    initial = snapshot_of(repo_group("alpha"), repo_group("hidden"))
    initial = replace(initial, resumable_repos=["hidden", None])
    factory = FakeSourceFactory(initial=initial)
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        repo_scope=RemoteRepoScope(frozenset({"hidden"})),
        action_policy=RemoteWebConfig(
            commands={"mode": "allowlist", "allow": ["new", "stop", "resume"]}
        ),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        menus = receive(ws, "action_menus")
        assert menus["disabled"] is False
        assert set(menus["repositories"]) == {"alpha"}
        # What the allowlist does not name arrives disabled, not hidden.
        repository = [
            i
            for i in enabled_items(menus["repositories"]["alpha"])
            if not i.get("view") and i.get("context") == "repository"
        ]
        assert [item["label"] for item in repository] == ["New container…", "New from PR…"]
        assert [item["label"] for item in enabled_items(menus["global_actions"])] == [
            "Settings",
            "Lock now",
            "Keyboard shortcuts",
            "Stop all…",
            "Help",
        ]
        assert "Egress…" in {i["label"] for i in flat_items(menus["repositories"]["alpha"])}
        new = repository[0]
        assert "argv" not in new
        # The menu leaf opens a form instead of running bare `new`.
        send(ws, "run_menu_item", request_id="new", item_id=new["id"])
        assert "New container form" in receive(ws, "action_rejected")["reason"]
        assert factory.only.runs == []
        factory.only.push(replace(initial, seq=2, resumable_repos=["alpha"]))
        send(ws, "get_action_menus")
        menus = receive(ws, "action_menus")
        resume = next(item for item in menus["global_actions"] if item["label"] == "Resume…")
        stop_all = next(item for item in menus["global_actions"] if item["label"] == "Stop all…")
        for item in (stop_all, resume):
            send(ws, "run_menu_item", request_id=item["label"], item_id=item["id"])
            receive(ws, "action_started")
            request = factory.only.runs[-1]
            assert request.argv in (["stop", "--all"], ["resume"])
            assert request.prefix == ""
            assert request.excluded_prefixes == ["hidden"]
        factory.only.push(initial)
        send(ws, "run_menu_item", request_id="stale-resume", item_id=resume["id"])
        assert "stale" in receive(ws, "action_rejected")["reason"]
        assert len(factory.only.runs) == 2


def test_bulk_intersection_and_one_web_batch_resolve_fresh_targets():
    from jailbee.state_service.protocol import RunActionBatch
    from tests.web_fakes import container, repo_group, snapshot_of

    initial = snapshot_of(
        repo_group("alpha", container("alpha-one"), container("alpha-two")),
        repo_group("beta", container("beta-one", state="Stopped")),
        repo_group("hidden", container("hidden-one")),
    )
    factory = FakeSourceFactory(initial=initial)
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        repo_scope=RemoteRepoScope(frozenset({"hidden"})),
        action_policy=RemoteWebConfig(
            commands={"mode": "allowlist", "allow": ["restart", "start", "stop"]}
        ),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_bulk_actions", request_id="mixed", targets=["alpha-one", "beta-one"])
        assert receive(ws, "bulk_actions") == {
            "type": "bulk_actions",
            "v": PROTOCOL_VERSION,
            "request_id": "mixed",
            "actions": [],
        }
        send(ws, "get_bulk_actions", request_id="running", targets=["alpha-one", "alpha-two"])
        actions = receive(ws, "bulk_actions")["actions"]
        assert [item["verb"] for item in actions] == ["restart", "stop"]
        assert all("argv" not in item for item in actions)
        factory.only.push(
            snapshot_of(
                replace(initial.groups[0], repo_root="/moved/alpha"), *initial.groups[1:], seq=2
            )
        )
        send(
            ws,
            "run_bulk_action",
            request_id="bulk-run",
            verb="restart",
            targets=["alpha-two", "alpha-one"],
        )
        accepted = receive(ws, "action_started")
        assert accepted["request_id"] == "bulk-run"
        assert len(accepted["entry_ids"]) == 2
        assert len(set(accepted["entry_ids"])) == 2
        assert all(0 < entry_id <= 2**53 - 1 for entry_id in accepted["entry_ids"])
        assert len(factory.only.batches) == 1
        batch = factory.only.batches[0]
        assert isinstance(batch, RunActionBatch)
        assert batch.mode == "parallel"
        assert [r.target for r in batch.requests] == ["alpha-two", "alpha-one"]
        for request in batch.requests:
            assert request.argv == ["restart", request.target, "--background"]
            assert request.cwd == request.repo_root == "/moved/alpha"
            assert request.transport == "web"
            assert request.owner_id == factory.only.dashboard_id
            assert request.excluded_prefixes == ["hidden"]
        for targets in (
            ["alpha-one", "hidden-one"],
            ["alpha-one", "missing"],
            ["alpha-one", "beta-one"],
            [],
        ):
            send(ws, "run_bulk_action", request_id="invalid", verb="restart", targets=targets)
            assert receive(ws, "action_rejected")["request_id"] == "invalid"
        assert len(factory.only.batches) == 1


def test_bulk_menu_keeps_previous_actions_for_missing_target_but_execution_rechecks():
    from tests.web_fakes import container, repo_group, snapshot_of

    initial = snapshot_of(repo_group("alpha", container("alpha-one"), container("alpha-two")))
    factory = FakeSourceFactory(initial=initial)
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "allowlist", "allow": ["restart", "stop"]}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        targets = ["alpha-one", "alpha-two"]
        send(ws, "get_bulk_actions", request_id="initial", targets=targets)
        actions = receive(ws, "bulk_actions")["actions"]
        assert [item["verb"] for item in actions] == ["restart", "stop"]
        factory.only.push(snapshot_of(repo_group("alpha", container("alpha-one")), seq=2))
        receive(ws, "front_page")
        send(ws, "get_bulk_actions", request_id="gap", targets=list(reversed(targets)))
        assert receive(ws, "bulk_actions")["actions"] == actions
        send(ws, "run_bulk_action", request_id="refuse-gap", verb="restart", targets=targets)
        refused = receive(ws, ("action_rejected", "action_started"))
        assert refused["type"] == "action_rejected"
        assert refused["request_id"] == "refuse-gap"
        assert not factory.only.batches
        send(ws, "get_bulk_actions", request_id="changed", targets=["alpha-one", "missing"])
        assert receive(ws, "bulk_actions")["actions"] == []
        factory.only.push(
            snapshot_of(
                repo_group(
                    "alpha", container("alpha-one"), container("alpha-two", state="Stopped")
                ),
                seq=3,
            )
        )
        receive(ws, "front_page")
        send(ws, "get_bulk_actions", request_id="settled", targets=targets)
        assert receive(ws, "bulk_actions")["actions"] == []


def test_menu_and_bulk_resolution_runs_off_the_event_loop(mocker):
    """Resolving menus policy-checks every leaf of every container: seconds of
    CPU on a large dashboard. It must not run on the event loop, where it
    would stall every other request and socket of the server meanwhile."""
    import asyncio

    from jailbee.web.actions import BrowserActions

    on_loop: dict[str, bool] = {}

    def spy(name):
        original = getattr(BrowserActions, name)

        def wrapper(self, *args):
            try:
                asyncio.get_running_loop()
                on_loop[name] = True
            except RuntimeError:
                on_loop[name] = False
            return original(self, *args)

        mocker.patch.object(BrowserActions, name, wrapper)

    for name in ("menus", "bulk_menu", "run_bulk"):
        spy(name)
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snapshot("alpha-one")),
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        assert receive(ws, "action_menus")["containers"]["alpha-one"]
        send(ws, "get_bulk_actions", request_id="menu", targets=["alpha-one"])
        receive(ws, "bulk_actions")
        send(ws, "run_bulk_action", request_id="run", verb="restart", targets=["missing"])
        receive(ws, "action_rejected")
    assert on_loop == {"menus": False, "bulk_menu": False, "run_bulk": False}


def test_bulk_git_runs_once_per_repository_and_routes_every_child_question_to_its_tab():
    from jailbee.prompt_channel import Prompt
    from jailbee.state_service.protocol import ActionEntry, ActionQuestion
    from tests.web_fakes import container, repo_group, snapshot_of

    initial = snapshot_of(
        repo_group("alpha", container("alpha-one"), container("alpha-two")),
        repo_group("beta", container("beta-one", repo="beta")),
    )
    factory = FakeSourceFactory(initial=initial)
    pin = PinHolder()
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=pin,
        action_policy=RemoteWebConfig(
            commands={"mode": "allowlist", "allow": ["git pull", "git push"]}
        ),
    )
    with TestClient(create_app(deps)) as client:
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": pin.current, "device_name": "Tablet"}
        ).json()["token"]
        with client.websocket_connect("/api/ws") as one, client.websocket_connect("/api/ws") as two:
            for ws in (one, two):
                send(ws, "auth", token=token)
                receive(ws, "hello")
            send(
                one,
                "run_bulk_action",
                request_id="pull-many",
                verb="git pull",
                targets=["alpha-two", "beta-one", "alpha-one", "alpha-two"],
            )
            ack = receive(one, "action_started")
            assert len(factory.only.batches) == 1
            assert factory.only.batches[0].mode == "sequential"
            requests = factory.only.batches[0].requests
            assert [r.argv for r in requests] == [
                ["git", "pull", "alpha-two", "alpha-one"],
                ["git", "pull", "beta-one"],
            ]
            assert [r.cwd for r in requests] == ["/repos/alpha", "/repos/beta"]
            assert requests[0].batch_members == ["alpha-two", "alpha-one"]
            assert requests[1].batch_members == ["beta-one"]
            assert requests[0].batch_id == requests[1].batch_id
            assert ack["entry_ids"] == [r.entry_id for r in requests]
            assert all(
                r.origin == "Tablet" and r.owner_id == factory.only.dashboard_id for r in requests
            )
            for request in requests:
                factory.only.entries[request.entry_id] = ActionEntry(
                    request.entry_id,
                    request.argv,
                    request.cwd,
                    request.target,
                    request.origin,
                    request.transport,
                    request.repo_root,
                    request.prefix,
                    state="awaiting",
                    output="pull progress",
                )
                factory.only.questions[request.entry_id] = ActionQuestion(
                    request.entry_id, 1, Prompt(1, "text", "Target branch?")
                )
            factory.only.push(replace(initial, seq=2))
            assert all(q["show_now"] for q in receive(one, "action_questions")["questions"])
            assert not any(q["show_now"] for q in receive(two, "action_questions")["questions"])
            send(
                one,
                "run_bulk_action",
                request_id="push-many",
                verb="git push",
                targets=["alpha-one", "alpha-two", "beta-one"],
            )
            receive(one, "action_started")
            assert [r.argv for r in factory.only.batches[-1].requests] == [
                ["git", "push", "alpha-one", "alpha-two"],
                ["git", "push", "beta-one"],
            ]
            # Command-owned questions remain active, never bypassed by terminal confirmation flags.
            assert all("--no-confirm" not in r.argv for r in factory.only.batches[-1].requests)


def test_web_bulk_members_match_cli_output_boundaries(mocker, monkeypatch, capfd, tmp_path):
    import socket
    from types import SimpleNamespace

    from typer.testing import CliRunner

    from jailbee import prompting
    from jailbee.cli import app
    from jailbee.dashboard.member_progress import MARKER_ENV, MemberStream
    from jailbee.prompt_channel import PROMPT_FD_ENV

    factory = FakeSourceFactory(initial=snapshot("alpha-one", "alpha-two"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "allowlist", "allow": ["git pull"]}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(
            ws,
            "run_bulk_action",
            request_id="pull",
            verb="git pull",
            targets=["alpha-two", "alpha-one"],
        )
        receive(ws, "action_started")
        (request,) = factory.only.batches[0].requests

    cfg = SimpleNamespace(
        repo_root=tmp_path,
        container_prefix="alpha",
        pull=SimpleNamespace(
            ff="auto",
            destroy_container="never",
            delete_branch="never",
            tags="none",
        ),
    )
    mocker.patch("jailbee.cli._load_or_exit", return_value=cfg)
    incus = mocker.patch("jailbee.incus.Incus").return_value
    incus.exists.side_effect = lambda name: name in {"alpha-one", "alpha-two"}
    mocker.patch("jailbee.cli._do_single_pull")
    command, ui = socket.socketpair()
    try:
        monkeypatch.setenv(PROMPT_FD_ENV, str(command.fileno()))
        monkeypatch.setenv(MARKER_ENV, "test-marker")
        prompting.adopt_channel()
        result = CliRunner().invoke(app, request.argv)
        assert result.exit_code == 0, repr(result.exception)
        frames = capfd.readouterr().out
    finally:
        prompting.drop_channel()
        command.close()
        ui.close()
    events = []
    MemberStream("test-marker", tuple(request.batch_members), lambda _: None, events.append).feed(
        frames, final=True
    )
    assert [event.name for event in events if event.state == "running"] == request.batch_members
    assert request.batch_members == ["alpha-two", "alpha-one"]


def test_queue_replay_and_finishing_entry_reach_both_tabs():
    from jailbee.state_service.protocol import ActionEntry, MemberProgress

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "allowlist", "allow": ["restart"]}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as one:
        send(one, "auth", token="")
        receive(one, "hello")
        assert receive(one, "action_state")["entries"] == []
        entry = ActionEntry(
            123,
            ["git", "pull", "alpha one", "alpha two", "--into", "alpha two"],
            "/repos/alpha",
            "alpha-one",
            "Phone",
            "web",
            "/repos/alpha",
            "alpha",
            started_at=START,
            batch_id=777,
            batch_members=["alpha one", "alpha two"],
            member_progress={
                "alpha one": MemberProgress("running", "working\n"),
                "alpha two": MemberProgress(),
            },
        )
        factory.only.entries[123] = entry
        factory.only.push(snapshot("alpha-one", seq=2))
        running = receive(one, "action_state")["entries"][0]
        assert running["origin"] == "Phone"
        assert running["display_command"] == "jb git pull <container> --into 'alpha two'"
        assert running["batch_id"] == 777
        assert running["batch_members"] == ["alpha one", "alpha two"]
        assert running["member_progress"] == {
            "alpha one": {"state": "running", "output": "working\n"},
            "alpha two": {"state": "queued", "output": ""},
        }
        assert running["started_at"] is not None
        assert running["timestamp"] == START.isoformat().replace("+00:00", "Z")
        with client.websocket_connect("/api/ws") as two:
            send(two, "auth", token="")
            receive(two, "hello")
            replay = receive(two, "action_state")["entries"][0]
            assert replay["entry_id"] == 123
            assert replay["member_progress"] == running["member_progress"]
            finished_at = START.replace(minute=2)
            factory.only.entries[123] = replace(
                entry, finished=True, state="done", status=0, finished_at=finished_at
            )
            factory.only.push(snapshot("alpha-one", seq=3))
            for ws in (one, two):
                finished = receive(ws, "action_state")["entries"][0]
                assert finished["finished"] is True
                assert finished["timestamp"] == finished_at.isoformat().replace("+00:00", "Z")


def test_started_runs_are_recorded_on_the_event_loop_not_in_the_worker(mocker):
    """A run is resolved in a worker thread, but the run state the push loop
    iterates changes only on the event loop (a worker mutating it mid-iteration
    would raise "dictionary changed size" and drop the socket), and it is
    recorded before the dispatch, so a question the run asks at once is routed
    as this connection's own."""
    import threading

    from jailbee.web.actions import BrowserActions

    owners: list[BrowserActions] = []
    loop_threads: set[int] = set()
    mutations: list[tuple[int, bool]] = []

    class Runs(dict):
        def __init__(self, source):
            super().__init__()
            self.source = source

        def update(self, *args, **kwargs):
            # Dispatched yet? The fake source records each run it is asked for.
            mutations.append((threading.get_ident(), bool(self.source.runs)))
            super().update(*args, **kwargs)

    original_choosing = BrowserActions.choosing

    def choosing(self):
        loop_threads.add(threading.get_ident())
        if not owners:
            owners.append(self)
            self.runs = Runs(self.ctx.hub.source)
        original_choosing(self)

    mocker.patch.object(BrowserActions, "choosing", choosing)
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "question_attention", overlay="other")
        send(ws, "get_action_menus")
        items = flat_items(receive(ws, "action_menus")["containers"]["alpha-one"])
        restart = next(item for item in items if item["label"] == "Restart")
        send(ws, "run_menu_item", request_id="one", item_id=restart["id"])
        single = receive(ws, "action_started")
        send(ws, "run_bulk_action", request_id="bulk", verb="restart", targets=["alpha-one"])
        bulk = receive(ws, "action_started")
    assert len(loop_threads) == 1
    assert [thread for thread, _ in mutations] == [*loop_threads, *loop_threads]
    # Recorded before the source was asked to run anything.
    assert mutations[0][1] is False
    actions = owners[0]
    assert dict(actions.runs) == {
        single["entry_id"]: "one",
        **dict.fromkeys(bulk["entry_ids"], "bulk"),
    }
    assert actions.attention.overlay == "none"


def test_web_single_destroy_of_creating_container_uses_bulk_destroy_argv():
    from tests.web_fakes import container, repo_group, snapshot_of

    name = "alpha-creating"
    factory = FakeSourceFactory(
        initial=snapshot_of(repo_group("alpha", container(name, state="Creating")))
    )
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "allowlist", "allow": ["destroy"]}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        items = flat_items(receive(ws, "action_menus")["containers"][name])
        destroy = next(item for item in items if item["label"] == "Destroy")
        send(ws, "run_menu_item", request_id="single", item_id=destroy["id"])
        receive(ws, "action_started")
        send(ws, "run_bulk_action", request_id="bulk", verb="destroy", targets=[name])
        receive(ws, "action_started")

    assert factory.only.runs[0].argv == ["destroy", name, "--force", "--background"]
    assert factory.only.runs[0].argv == factory.only.batches[0].requests[0].argv


def test_web_actions_run_with_the_web_servers_host_environment(monkeypatch):
    """A browser-started action gets the host user's environment (HOME, PATH,
    the SSH agent), the same as a terminal-dashboard action; without it `git
    push` finds no config or credentials. The environment is the web server
    process's own: the wire protocol has no field a browser could set it with."""
    from jailbee.prompt_channel import Prompt
    from jailbee.state_service.protocol import ActionEntry, ActionQuestion
    from tests.web_fakes import container, repo_group, snapshot_of

    monkeypatch.setenv("HOME", "/home/web-user")
    monkeypatch.setenv("PATH", "/home/web-user/.local/bin:/usr/bin")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/run/user/1000/agent.sock")
    initial = snapshot_of(repo_group("alpha", container("alpha-one"), container("alpha-two")))
    factory = FakeSourceFactory(initial=initial)
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "allowlist", "allow": ["restart"]}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        items = flat_items(receive(ws, "action_menus")["containers"]["alpha-one"])
        restart = next(item for item in items if item["label"] == "Restart")
        send(ws, "run_menu_item", request_id="one", item_id=restart["id"])
        receive(ws, "action_started")
        source = factory.only
        request = source.runs[0]
        entry = ActionEntry(
            request.entry_id,
            ["restart", "alpha one"],
            request.cwd,
            request.target,
            request.origin,
            "web",
            request.repo_root,
            request.prefix,
            state="awaiting",
        )
        source.entries[entry.entry_id] = entry
        source.questions[entry.entry_id] = ActionQuestion(
            entry.entry_id, 1, Prompt(1, "text", "Value?")
        )
        source.push(replace(initial, seq=2))
        receive(ws, "action_questions")
        send(
            ws,
            "answer_question",
            entry_id=entry.entry_id,
            question_id=1,
            disposition="answer",
            value="answer-not-in-command",
        )
        send(ws, "get_action_menus")
        receive(ws, "action_menus")
        assert source.answers == [(entry.entry_id, 1, "answer-not-in-command")]
        source.entries[entry.entry_id] = replace(
            entry, state="running", output="answer-not-in-command"
        )
        source.push(replace(initial, seq=3))
        while True:
            shown = receive(ws, "action_state")["entries"][0]
            if shown["state"] == "running":
                break
        assert shown["display_command"] == "jb restart 'alpha one'"
        assert request.environment["SSH_AUTH_SOCK"] not in shown["display_command"]
        assert "answer-not-in-command" not in shown["display_command"]
        send(
            ws,
            "run_bulk_action",
            request_id="bulk",
            verb="restart",
            targets=["alpha-one", "alpha-two"],
        )
        receive(ws, "action_started")
    requests = [factory.only.runs[0], *factory.only.batches[0].requests]
    assert len(requests) == 3
    for request in requests:
        assert request.environment["HOME"] == "/home/web-user"
        assert request.environment["PATH"] == "/home/web-user/.local/bin:/usr/bin"
        assert request.environment["SSH_AUTH_SOCK"] == "/run/user/1000/agent.sock"


def _network_deps(network: bool) -> WebDeps:
    return WebDeps(
        snapshot_source=FakeSourceFactory(initial=snapshot("alpha-one")),
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}, network=network),
    )


@pytest.mark.parametrize("network", [False, True])
def test_policy_refused_leaf_is_sent_disabled_with_its_reason_and_never_runs(network):
    deps = _network_deps(network)
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        items = flat_items(receive(ws, "action_menus")["containers"]["alpha-one"])
        loose = next(i for i in items if i["label"].startswith("Network: loose"))
        if network:
            assert "disabled" not in loose and "reason" not in loose
            return
        assert loose["disabled"] is True
        assert loose["reason"] == "disabled for remote use: remote.web.network is off"
        # Only refused leaves carry a reason; a permitted one is untouched.
        stop = next(i for i in items if i["label"] == "Stop")
        assert "disabled" not in stop and "reason" not in stop
        send(ws, "run_menu_item", request_id="loose", item_id=loose["id"])
        rejected = receive(ws, "action_rejected")
        assert rejected["request_id"] == "loose"
        assert rejected["reason"] == loose["reason"]
        # The refused verb is not in the bulk allowlist either.
        send(ws, "get_bulk_actions", request_id="bulk", targets=["alpha-one"])
        bulk = receive(ws, "bulk_actions")
        assert all("loose" not in a["label"].lower() for a in bulk["actions"])


def test_policy_refused_repository_and_global_leaves_are_disabled_with_a_reason_and_never_run():
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snapshot("alpha-one")),
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "allowlist", "allow": ["new"]}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        menus = receive(ws, "action_menus")
        repository = flat_items(menus["repositories"]["alpha"])
        new = next(i for i in repository if i["label"] == "New container…")
        assert "disabled" not in new and "reason" not in new
        egress = next(i for i in repository if i["label"] == "Egress…")
        assert egress["disabled"] is True
        assert egress["reason"].startswith("disabled for remote use: ")
        stop_all = next(i for i in menus["global_actions"] if i["label"] == "Stop all…")
        assert stop_all["disabled"] is True
        assert stop_all["reason"] == "disabled for remote use: Jailbee command is not allowed: stop"
        # The refused leaves never run, and say why.
        for refused in (egress, stop_all):
            send(ws, "run_menu_item", request_id=refused["label"], item_id=refused["id"])
            rejected = receive(ws, "action_rejected")
            assert rejected["request_id"] == refused["label"]
            assert rejected["reason"] == refused["reason"]
        # The permitted New leaf opens a form instead of running bare `new`.
        send(ws, "run_menu_item", request_id="new", item_id=new["id"])
        assert "New container form" in receive(ws, "action_rejected")["reason"]


def test_a_policy_refused_leaf_is_not_runnable_and_gets_no_bulk_plan():
    """A leaf only the web's own check refuses is display-only: never in `available()`.

    With repositories hidden, `git retarget` passes the menu's policy pass but
    `refusal_reason` (which knows the hidden repositories) refuses it.
    """
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snapshot("alpha-one")),
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        repo_scope=RemoteRepoScope(frozenset({"hidden"})),
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    from jailbee.web.actions import BrowserActions

    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")  # the socket holds the hub's source
        ctx = client.app.state.web  # type: ignore[attr-defined]  # test reaches into the app context
        actions = BrowserActions(ctx, "Desktop")
        _, refused = actions.container_leaves()
        assert ("git retarget", "unavailable while repositories are hidden from this session") in {
            (verb, reason) for _, verb, reason in refused["alpha-one"]
        }
        available = {verb for _, verb in actions.available()["alpha-one"]}
        assert "git retarget" not in available and "restart" in available
        plans = {plan.verb for plan in actions.bulk_plans(["alpha-one"])}
        assert "restart" in plans and plans <= available


def test_clear_finished_disabled_refuses_every_item_and_audits():
    from datetime import datetime

    from jailbee.state_service.protocol import ActionEntry, UserNotification
    from jailbee.web.auth_admin import recent_events

    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "disabled"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        factory.only.entries[1] = ActionEntry(
            1,
            ["restart", "alpha-one"],
            "/repos/alpha",
            "alpha-one",
            "Desktop",
            "web",
            "/repos/alpha",
            "alpha",
            finished=True,
            state="done",
        )
        factory.only.user_notifications["n"] = UserNotification(
            "n", "agent", "alpha-one", None, "Hi", None, datetime.now(UTC), prefix="alpha"
        )
        send(
            ws,
            "clear_finished",
            request_id="disabled",
            entry_ids=[1],
            notice_keys=["n"],
            job_targets=["alpha-one"],
        )
        result = receive(ws, "clear_finished_result")
        assert set(result["entry_rejections"]) == {"1"}
        assert set(result["notice_rejections"]) == {"n"}
        assert set(result["job_rejections"]) == {"alpha-one"}
        assert 1 in factory.only.entries
        assert not factory.only.user_notifications["n"].resolved
        assert factory.only.dismissed_job_targets == []
        assert sum(e.event == "action_refused" for e in recent_events(deps.engine)) == 3


def test_clear_finished_scopes_each_kind_and_audits_results():
    from datetime import datetime

    from jailbee.state_service.protocol import ActionEntry, UserNotification
    from jailbee.web.auth_admin import recent_events
    from tests.web_fakes import container, repo_group, snapshot_of

    factory = FakeSourceFactory(
        initial=snapshot_of(
            repo_group("alpha", container("alpha-one")),
            repo_group("hidden", container("hidden-one", repo="hidden")),
        )
    )
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        repo_scope=RemoteRepoScope(frozenset({"hidden"})),
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        entry = ActionEntry(
            1,
            ["restart", "alpha-one"],
            "/repos/alpha",
            "alpha-one",
            "Desktop",
            "web",
            "/repos/alpha",
            "alpha",
            finished=True,
            state="done",
        )
        factory.only.entries.update({1: entry, 2: replace(entry, entry_id=2, prefix="hidden")})
        notice = UserNotification(
            "ok", "agent", "alpha-one", None, "Hi", None, datetime.now(UTC), prefix="alpha"
        )
        factory.only.user_notifications.update(
            {"ok": notice, "hidden": replace(notice, key="hidden", prefix="hidden")}
        )
        send(
            ws,
            "clear_finished",
            request_id="scoped",
            entry_ids=[1, 2],
            notice_keys=["ok", "hidden"],
            job_targets=["alpha-one", "hidden-one"],
        )
        result = receive(ws, "clear_finished_result")
        assert set(result["entry_rejections"]) == {"2"}
        assert set(result["notice_rejections"]) == {"hidden"}
        assert set(result["job_rejections"]) == {"hidden-one"}
        assert 1 not in factory.only.entries and 2 in factory.only.entries
        assert factory.only.user_notifications["ok"].resolved
        assert not factory.only.user_notifications["hidden"].resolved
        assert factory.only.dismissed_job_targets == ["alpha-one"]
        send(
            ws,
            "clear_finished",
            request_id="old-job",
            entry_ids=[],
            notice_keys=[],
            job_targets=["alpha-one"],
            job_identities={"alpha-one": "previous-incarnation"},
        )
        changed = receive(ws, "clear_finished_result")
        assert changed["job_rejections"] == {"alpha-one": "Job changed; review the new job"}
        assert factory.only.dismissed_job_targets == ["alpha-one"]
        send(
            ws,
            "clear_finished",
            request_id="no-identity",
            entry_ids=[],
            notice_keys=[],
            job_targets=["alpha-one"],
            job_identities={"alpha-one": ""},
        )
        unknown = receive(ws, "clear_finished_result")
        assert unknown["job_rejections"] == {"alpha-one": "Job unavailable or missing identity"}
        assert factory.only.dismissed_job_targets == ["alpha-one"]
        events = recent_events(deps.engine)
        assert sum(e.event == "action_dismiss" for e in events) == 3
        assert sum(e.event == "action_refused" for e in events) == 5


def test_run_checks_only_the_target_containers_leaves(mocker):
    """One click resolves one container's menu, however many are visible.

    Finding 226/08-7: `run` built every visible container's leaves to check
    one item, so run→started grew linearly with the dashboard.
    """
    import jailbee.web.actions as web_actions

    names = [f"alpha-{i:02d}" for i in range(12)]
    factory = FakeSourceFactory(initial=snapshot(*names))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_action_menus")
        menus = receive(ws, "action_menus")
        restart = next(
            i for i in flat_items(menus["containers"]["alpha-07"]) if i["label"] == "Restart"
        )
        resolved: list[str] = []
        real = web_actions.container_actions_and_refusals

        def counting(groups, name, **kwargs):
            resolved.append(name)
            return real(groups, name, **kwargs)

        mocker.patch.object(web_actions, "container_actions_and_refusals", counting)
        send(ws, "run_menu_item", request_id="r", item_id=restart["id"])
        receive(ws, "action_started")
        assert resolved == ["alpha-07"]
        assert factory.only.runs[-1].argv == ["restart", "alpha-07"]


def _merge_fixture():
    from tests.web_fakes import container, repo_group, snapshot_of

    return snapshot_of(
        repo_group(
            "alpha",
            container("alpha-one"),
            container("alpha-two"),
            container("alpha-stopped", state="Stopped"),
            container("alpha-mount", mode="mount"),
            container("alpha-three"),
        ),
        repo_group("beta", container("beta-one", repo="beta")),
    )


def _bulk_reply(snapshot, targets):
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=snapshot),
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(
            commands={"mode": "allowlist", "allow": ["git merge", "stop"]}
        ),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "get_bulk_actions", request_id="sel", targets=targets)
        return receive(ws, "bulk_actions")["actions"]


def test_bulk_merge_entry_carries_the_core_eligible_targets_and_other_verbs_none():
    actions = _bulk_reply(_merge_fixture(), ["alpha-two"])
    by_verb = {item["verb"]: item for item in actions}
    assert by_verb["merge"]["targets"] == ["alpha-one", "alpha-three"]
    assert "targets" not in by_verb["stop"]


def test_bulk_merge_entry_has_no_targets_when_the_merge_cannot_start():
    from tests.web_fakes import container, repo_group, snapshot_of

    lone = snapshot_of(
        repo_group("alpha", container("alpha-one"), container("alpha-x", state="Stopped"))
    )
    by_verb = {item["verb"]: item for item in _bulk_reply(lone, ["alpha-one"])}
    assert by_verb["merge"]["targets"] == []


def test_terminal_merge_mode_and_web_bulk_reply_agree_on_eligible_targets(mocker):
    from tests.dashboard_pilot import bare_session

    snapshot = _merge_fixture()
    for sources in (["alpha-two"], ["alpha-one", "alpha-three"]):
        web = _bulk_reply(snapshot, sources)
        web_targets = next(item for item in web if item["verb"] == "merge")["targets"]
        session, _ = bare_session(mocker, [replace(g) for g in snapshot.groups])
        session.begin_merge_pick(sources)
        assert session.merge_pick is not None
        names = [c.name for g in snapshot.groups for c in g.containers]
        tui_targets = [name for name in names if session.merge_target_eligible(name)]
        assert web_targets == tui_targets
        assert tui_targets  # the fixture has eligible targets for both selections


def test_bulk_entries_carry_the_terminal_dashboard_letters():
    by_verb = {item["verb"]: item for item in _bulk_reply(_merge_fixture(), ["alpha-two"])}
    # The terminal dashboard's "N selected" list letters (dashboard/bulk.py BULK_KEYS).
    assert by_verb["merge"]["hotkey"] == "m"
    assert by_verb["stop"]["hotkey"] == "H"


def _run_merge(snapshot, sources, targets, *, allow=("git merge",), excluded=(), scope=frozenset()):
    """Send ``run_merge``; the reply and the batches the state service was asked to run."""
    factory = FakeSourceFactory(initial=snapshot)
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        repo_scope=RemoteRepoScope(frozenset(scope)),
        action_policy=RemoteWebConfig(
            commands={"mode": "allowlist", "allow": list(allow)}, excluded_repos=list(excluded)
        ),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "run_merge", request_id="m", sources=sources, targets=targets)
        reply = receive(ws, ("action_started", "action_rejected"))
        return reply, factory.only.batches


def test_run_merge_runs_the_core_argv_in_listing_order_and_lets_the_cli_ask():
    reply, batches = _run_merge(_merge_fixture(), ["alpha-two"], ["alpha-three", "alpha-one"])
    assert reply["type"] == "action_started"
    assert len(batches) == 1
    (request,) = batches[0].requests
    # Targets in listing order; `--confirm`, never `--no-confirm`: the CLI's own
    # "Merge X into Y?" travels to the browser over the prompt channel (ADR 0003).
    assert request.argv == [
        "merge",
        "alpha-two",
        "--into",
        "alpha-one",
        "--into",
        "alpha-three",
        "--confirm",
    ]
    assert request.cwd == "/repos/alpha"
    assert request.prefix == "alpha"
    assert request.batch_members == ["alpha-one", "alpha-three"]
    assert reply["entry_ids"] == [request.entry_id]


@pytest.mark.parametrize(
    "target",
    ["alpha-stopped", "alpha-mount", "beta-one", "alpha-two", "alpha-gone"],
    ids=["stopped", "mount-mode", "other-repo", "a-source", "vanished"],
)
def test_run_merge_refuses_a_target_the_core_rejects(target):
    reply, batches = _run_merge(_merge_fixture(), ["alpha-two"], ["alpha-one", target])
    assert reply["type"] == "action_rejected"
    assert target in reply["reason"]
    assert batches == []


def test_run_merge_refuses_vanished_sources_and_sources_in_two_repos():
    reply, batches = _run_merge(_merge_fixture(), ["alpha-gone"], ["alpha-one"])
    assert reply["type"] == "action_rejected"
    assert batches == []
    reply, batches = _run_merge(_merge_fixture(), ["alpha-two", "beta-one"], ["alpha-one"])
    assert reply["type"] == "action_rejected"
    assert "one repo" in reply["reason"]
    assert batches == []


def _two_repo_merge_snapshot(**source_fields):
    from tests.web_fakes import container, repo_group, snapshot_of

    return snapshot_of(
        repo_group("alpha", container("alpha-one"), container("alpha-two")),
        repo_group(
            "secret",
            container("secret-one", repo="secret"),
            container("secret-two", repo="secret", **source_fields),
        ),
    )


@pytest.mark.parametrize("hidden_by", ["policy", "scope"])
def test_run_merge_refuses_a_source_in_a_hidden_repository(hidden_by):
    hidden = {"excluded": ["secret"]} if hidden_by == "policy" else {"scope": {"secret"}}
    snap = _two_repo_merge_snapshot()
    # The same request is accepted for a visible repo, so the refusal is the guard's.
    reply, batches = _run_merge(snap, ["alpha-two"], ["alpha-one"], **hidden)
    assert reply["type"] == "action_started"
    assert len(batches) == 1
    reply, batches = _run_merge(snap, ["secret-two"], ["secret-one"], **hidden)
    assert reply["type"] == "action_rejected"
    assert "unavailable" in reply["reason"]
    assert batches == []  # nothing launched


@pytest.mark.parametrize(
    "fields", [{"state": "Stopped"}, {"mode": "mount"}], ids=["stopped", "mount"]
)
def test_run_merge_refuses_a_source_that_cannot_merge_now(fields):
    snap = _two_repo_merge_snapshot(**fields)
    reply, batches = _run_merge(snap, ["secret-two"], ["secret-one"])
    assert reply["type"] == "action_rejected"
    assert "unavailable" in reply["reason"]
    assert batches == []


def test_run_merge_refuses_without_a_target_or_merge_permission():
    import json

    from jailbee.web.protocol import ProtocolError, decode_client

    message = {"type": "run_merge", "v": PROTOCOL_VERSION, "request_id": "m", "sources": ["a"]}
    assert decode_client(json.dumps({**message, "targets": ["b"]})).type == "run_merge"
    with pytest.raises(ProtocolError):
        decode_client(json.dumps({**message, "targets": []}))
    reply, batches = _run_merge(_merge_fixture(), ["alpha-two"], ["alpha-one"], allow=("stop",))
    assert reply["type"] == "action_rejected"
    assert batches == []


def test_bulk_merge_without_targets_is_gone():
    reply, _ = _run_merge(_merge_fixture(), ["alpha-two"], ["alpha-one"])
    assert reply["type"] == "action_started"
    factory = FakeSourceFactory(initial=_merge_fixture())
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        send(ws, "run_bulk_action", request_id="b", verb="merge", targets=["alpha-two"])
        assert receive(ws, ("action_started", "action_rejected"))["type"] == "action_rejected"
    assert factory.only.batches == []
