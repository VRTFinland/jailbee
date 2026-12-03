"""Placement through the browser's production action-menu path."""

import pytest
from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteWebConfig
from jailbee.db import get_engine
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.test_web_menu_layout import _receive, menus_for
from tests.web_fakes import FakeSourceFactory, container, repo_group, snapshot_of


def test_browser_container_views_and_ancestors_are_placed() -> None:
    group = repo_group(
        "alpha",
        container("alpha-one", repo_dir="/repo"),
        container("alpha-two", state="Stopped", repo_dir="/repo"),
    )
    menus = menus_for(group)["containers"]
    running = menus["alpha-one"]
    stopped = menus["alpha-two"]
    assert [(item["label"], item.get("hotkey")) for item in running[:2]] == [
        ("Files", "F"),
        ("Sessions", None),
    ]
    assert [item["label"] for item in running[-2:]] == ["Repository", "Global"]
    files = next(item for item in stopped if item["label"] == "Files")
    assert files["disabled"] and files["reason"]
    assert files["view"] == "files"


@pytest.mark.parametrize("path", [("Git & PR",), ("Lifecycle", "Snapshots")])
def test_browser_submenu_order_is_independent_of_allowlist(path: tuple[str, ...]) -> None:
    group = repo_group("alpha", container("alpha-one", repo_dir="/repo", pr_number=42))

    def menu(mode, allow):
        deps = WebDeps(
            snapshot_source=FakeSourceFactory(initial=snapshot_of(group)),
            engine=get_engine(),
            pin=PinHolder(),
            auth_enabled=False,
            allow_unauthenticated_remote=True,
            action_policy=RemoteWebConfig(commands={"mode": mode, "allow": allow}),
        )
        with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
            ws.send_json({"v": PROTOCOL_VERSION, "type": "auth", "token": ""})
            _receive(ws, "hello")
            ws.send_json({"v": PROTOCOL_VERSION, "type": "get_action_menus"})
            return _receive(ws, "action_menus")["containers"]["alpha-one"]

    full = menu("full", [])
    restricted = menu("allowlist", ["pr fetch", "snapshot restore"])
    for label in path:
        full_group = next(item for item in full if item["label"] == label)
        restricted_group = next(item for item in restricted if item["label"] == label)
        full, restricted = full_group["items"], restricted_group["items"]
    assert [item["label"] for item in restricted_group["items"]] == [
        item["label"] for item in full_group["items"]
    ]
