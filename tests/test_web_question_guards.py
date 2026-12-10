"""WebSocket question visibility and authorization regressions."""

import pytest
from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteWebConfig
from jailbee.db import get_engine
from jailbee.prompt_channel import Prompt
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.state_service.protocol import ActionEntry, ActionQuestion, ActionQuestionResolved
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.auth_admin import recent_events
from tests.test_web_actions import receive, send
from tests.web_fakes import FakeSourceFactory, flat_items, snapshot


@pytest.mark.parametrize("disabled", [False, True])
def test_answer_rejects_out_of_scope_or_disabled_question(disabled):
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        repo_scope=RemoteRepoScope(frozenset() if disabled else frozenset({"hidden"})),
        action_policy=RemoteWebConfig(commands={"mode": "disabled" if disabled else "full"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        factory.only.entries[123] = ActionEntry(
            123,
            ["restart", "alpha-one"],
            "/repos/alpha",
            "alpha-one",
            "Phone",
            "web",
            "/repos/alpha",
            "alpha" if disabled else "hidden",
        )
        factory.only.questions[123] = ActionQuestion(123, 7, Prompt(7, "text", "Question?"))
        send(ws, "answer_question", entry_id=123, question_id=7, disposition="answer", value="x")
        send(ws, "get_action_menus")
        replies = []
        while True:
            reply = ws.receive_json()
            if reply["type"] == "action_menus":
                break
            replies.append(reply)
        assert any(r["type"] == "question_refused" and r["question_id"] == 7 for r in replies)
        assert factory.only.answers == []
        assert any(event.event == "action_refused" for event in recent_events(deps.engine))


def test_disabled_socket_drains_resolutions_on_wake():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
    )
    app = create_app(deps)
    with TestClient(app) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        receive(ws, "hello")
        receive(ws, "front_page")
        factory.only.resolutions.append(ActionQuestionResolved(123, 7, "terminal"))
        factory.only.push(snapshot("alpha-one", seq=2))
        receive(ws, "front_page")
        assert all(not subscriber.resolutions for subscriber in app.state.web.hub._subscribers)


def test_resolution_for_hidden_entry_is_not_sent():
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
        receive(ws, "front_page")
        factory.only.entries[123] = ActionEntry(
            123,
            ["restart", "alpha-one"],
            "/repos/alpha",
            "alpha-one",
            "Phone",
            "web",
            "/repos/alpha",
            "hidden",
        )
        factory.only.resolutions.append(ActionQuestionResolved(123, 7, "terminal"))
        factory.only.push(snapshot("alpha-one", seq=2))
        while True:
            message = ws.receive_json()
            assert message["type"] != "question_resolved"
            if message["type"] == "front_page":
                break


@pytest.mark.parametrize("bulk", [False, True])
@pytest.mark.parametrize("change", ["snapshot", "policy"])
def test_changed_snapshot_or_revoked_policy_reject_issued_action(bulk, change):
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
        menu = receive(ws, "action_menus")
        item = next(
            i for i in flat_items(menu["containers"]["alpha-one"]) if i["label"] == "Restart"
        )
        if change == "snapshot":
            factory.only.push(snapshot(seq=2))
            while receive(ws, "front_page")["view"]["seq"] != 2:
                pass
        else:
            # Keep the allowlist valid while removing the issued permission.
            deps.action_policy.commands.allow = ["stop"]
        if bulk:
            send(ws, "run_bulk_action", request_id="denied", verb="restart", targets=["alpha-one"])
        else:
            send(ws, "run_menu_item", request_id="denied", item_id=item["id"])
        reply = receive(ws, ("action_rejected", "action_started"))
        assert reply["type"] == "action_rejected"
        assert reply["request_id"] == "denied"
        if change == "policy":
            reason = "no longer allowed" if bulk else "not allowed"
            assert reason in reply["reason"]
        assert not factory.only.runs and not factory.only.batches
        assert any(event.event == "action_refused" for event in recent_events(deps.engine))


@pytest.mark.parametrize("bulk", [False, True])
def test_run_checks_resolved_command_against_current_policy(bulk, monkeypatch):
    from jailbee.web import actions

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
        menu = receive(ws, "action_menus")
        item = next(
            i for i in flat_items(menu["containers"]["alpha-one"]) if i["label"] == "Restart"
        )
        original = actions.dashboard_action_argv
        restart_calls = 0

        def changed_command(verb, name):
            nonlocal restart_calls
            if verb == "restart":
                restart_calls += 1
                if restart_calls > 1:
                    return ["destroy", name]
            return original(verb, name)

        monkeypatch.setattr(actions, "dashboard_action_argv", changed_command)
        if bulk:
            send(ws, "run_bulk_action", request_id="denied", verb="restart", targets=["alpha-one"])
        else:
            send(ws, "run_menu_item", request_id="denied", item_id=item["id"])
        while True:
            reply = ws.receive_json()
            if reply["type"] in {"action_rejected", "action_started"}:
                break
        assert reply["type"] == "action_rejected"
        assert not factory.only.runs and not factory.only.batches
        assert any(event.event == "action_refused" for event in recent_events(deps.engine))
