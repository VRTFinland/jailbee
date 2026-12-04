"""Context merges through the authenticated menu/action protocol."""

import pytest
from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteWebConfig
from jailbee.db import get_engine
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from tests.test_web_actions import receive, send
from tests.web_fakes import FakeSourceFactory, flat_items, snapshot


def test_other_container_offers_both_concrete_merge_directions():
    factory = FakeSourceFactory(initial=snapshot("alpha-one", "alpha-two"))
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
        send(ws, "get_action_menus", context_container="alpha-one")
        menus = receive(ws, "action_menus")
        own = flat_items(menus["containers"]["alpha-one"])
        other = flat_items(menus["containers"]["alpha-two"])
        assert not any(i["label"].startswith("Merge one into") for i in own)
        forward = next(i for i in other if i["label"] == "Merge one into two")
        backward = next(i for i in other if i["label"] == "Merge two into one")
        assert forward["id"] != backward["id"]
        assert forward["asks_itself"] is True
        send(ws, "run_menu_item", request_id="merge", item_id=forward["id"])
        receive(ws, "action_started")
        assert factory.only.runs[-1].argv == [
            "git",
            "merge",
            "alpha-one",
            "--into",
            "alpha-two",
            "--confirm",
        ]
        assert factory.only.runs[-1].target == "alpha-two"
        deps.action_policy.commands.mode = "disabled"
        send(ws, "run_menu_item", request_id="revoked", item_id=backward["id"])
        assert receive(ws, "action_rejected")["request_id"] == "revoked"
        assert len(factory.only.runs) == 1


@pytest.mark.parametrize("context_mode,context_state", [("mount", "Running"), ("clone", "Stopped")])
def test_unmergeable_context_is_not_offered(context_mode, context_state):
    initial = snapshot("alpha-one", "alpha-two")
    initial.groups[0].containers[0].mode = context_mode
    initial.groups[0].containers[0].state = context_state
    factory = FakeSourceFactory(initial=initial)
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
        send(ws, "get_action_menus", context_container="alpha-one")
        menus = receive(ws, "action_menus")
        assert not any(
            i["label"].startswith(("Merge one into", "Merge two into"))
            for i in flat_items(menus["containers"]["alpha-two"])
        )


@pytest.mark.parametrize("include_other", [True, False])
def test_other_group_context_never_offers_cross_container_merges(include_other):
    from jailbee.dashboard.menus import container_actions_and_refusals
    from tests.web_fakes import container, repo_group

    alpha = repo_group("alpha", container("alpha-one"))
    other = repo_group("beta", container("beta-one", repo="beta"))
    groups = [alpha, other] if include_other else [alpha]
    actions, refused = container_actions_and_refusals(
        groups, "alpha-one", context_container="beta-one"
    )
    assert not any(verb.startswith(("merge-from:", "merge-into:")) for _, verb in actions)
    assert not any(verb.startswith(("merge-from:", "merge-into:")) for _, verb, _ in refused)
