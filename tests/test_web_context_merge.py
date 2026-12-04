"""Context merges through the authenticated menu/action protocol."""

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
        snapshot_source=factory, engine=get_engine(), pin=PinHolder(),
        auth_enabled=False, allow_unauthenticated_remote=True,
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
        send(ws, "run_menu_item", request_id="merge", item_id=forward["id"])
        receive(ws, "action_started")
        assert factory.only.runs[-1].argv == [
            "git", "merge", "alpha-one", "--into", "alpha-two", "--confirm",
        ]
        assert factory.only.runs[-1].target == "alpha-two"
