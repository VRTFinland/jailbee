"""Browser menu layout: icon keys per action and section descriptors.

The browser maps each icon key to a bundled Material Symbol through
`frontend/src/components/ui/menu-icons.json`; that file must name every key
the server can send, so a new verb without a mapping fails here.
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteWebConfig
from jailbee.db import get_engine
from jailbee.lifecycle import ServiceState
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.menu_layout import ICON_KEYS, icon_key, section
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.web_fakes import FakeSourceFactory, container, repo_group, snapshot_of

MENU_ICONS = (
    Path(__file__).parents[1] / "frontend" / "src" / "components" / "ui" / "menu-icons.json"
)


def _receive(ws, kind):
    for _ in range(20):
        message = ws.receive_json()
        if message["type"] == kind:
            return message
    raise AssertionError(f"No {kind}")


def _rich_menus() -> dict:
    """Menus for a running and a stopped container with every optional extra on."""
    running = container(
        "alpha-one",
        pr_number=42,
        services=(ServiceState("api", "ready"),),
        optional_mounts=("aws",),
        alias="nick",
    )
    stopped = container("alpha-two", state="Stopped")
    group = repo_group("alpha", running, stopped)
    group.optional_mounts = ("aws",)
    group.autostart_services = ("api",)
    group.autostart_profiles = ("full",)
    group.orchestration_profiles = ("worker",)
    factory = FakeSourceFactory(initial=snapshot_of(group))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(
            commands={"mode": "full"}, mounts=True, orchestration="ssh", network=True
        ),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        ws.send_json({"v": PROTOCOL_VERSION, "type": "auth", "token": ""})
        _receive(ws, "hello")
        ws.send_json({"v": PROTOCOL_VERSION, "type": "get_action_menus"})
        return _receive(ws, "action_menus")


def test_every_container_repository_and_global_item_carries_a_known_icon_key() -> None:
    menus = _rich_menus()
    containers = menus["containers"]
    items = [
        *(("container", i) for leaves in containers.values() for i in leaves),
        *(("repository", i) for leaves in menus["repositories"].values() for i in leaves),
        *(("global", i) for i in menus["global_actions"]),
    ]
    assert {kind for kind, _ in items} == {"container", "repository", "global"}
    # The fixture reaches the optional extras, not only the base menu.
    labels = {i["label"] for leaves in containers.values() for i in leaves}
    assert {"Mount aws…", "Grant orchestration with defaults", "List services"} <= labels
    for kind, item in items:
        assert item.get("icon") in ICON_KEYS, (kind, item["label"], item.get("icon"))


def test_icon_keys_follow_the_action_not_the_label() -> None:
    menus = _rich_menus()
    by_label = {i["label"]: i for i in menus["containers"]["alpha-one"]}
    assert by_label["Destroy"]["icon"] == "destroy"
    assert by_label["Restart"]["icon"] == "restart"
    assert by_label["Update from base (git push)"]["icon"] == "git-update"
    assert by_label["Mount aws…"]["icon"] == "mount"
    assert by_label["Grant orchestration profile worker"]["icon"] == "orchestration-grant"
    globals_ = {i["label"]: i for i in menus["global_actions"]}
    assert globals_["Stop all…"]["icon"] == "stop-all"
    repo = {i["label"]: i for i in menus["repositories"]["alpha"]}
    assert repo["New container…"]["icon"] == "new"


def test_sections_describe_every_used_path_and_its_ancestors() -> None:
    menus = _rich_menus()
    sections = {s["path"]: s for s in menus["sections"]}
    used = {i["section"] for leaves in menus["containers"].values() for i in leaves}
    used |= {i["section"] for leaves in menus["repositories"].values() for i in leaves}
    used |= {i["section"] for i in menus["global_actions"]}
    for path in used - {""}:
        parts = path.split("/")
        for depth in range(1, len(parts) + 1):
            assert "/".join(parts[:depth]) in sections, path
    # Today's container grouping: Git and Lifecycle inline, the rest submenus.
    assert sections["Git"] == {"path": "Git", "label": "Git", "icon": "git", "kind": "group"}
    assert sections["Lifecycle"]["kind"] == "group"
    assert sections["More"]["kind"] == "submenu"
    assert sections["More/Snapshots"] == {
        "path": "More/Snapshots",
        "label": "Snapshots",
        "icon": "snapshot",
        "kind": "submenu",
    }
    for descriptor in sections.values():
        assert descriptor["icon"] in ICON_KEYS


def test_unknown_verbs_have_no_icon_key() -> None:
    assert icon_key("frobnicate") is None
    assert section("frobnicate") == "More"


def test_committed_icon_map_names_every_server_icon_key() -> None:
    assert set(json.loads(MENU_ICONS.read_text())) == set(ICON_KEYS)
