"""Browser menu layout: icon keys per action and section descriptors.

The browser maps each icon key to a bundled Material Symbol through
`frontend/src/components/ui/menu-icons.json`; that file must name every key
the server can send, so a new verb without a mapping fails here.
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteWebConfig, RemoteWebFilesConfig
from jailbee.dashboard.model import RepoGroup
from jailbee.db import get_engine
from jailbee.lifecycle import ServiceState
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.menu_layout import ICON_KEYS, icon_key, repository_section, section
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.web_fakes import FakeSourceFactory, container, flat_items, repo_group, snapshot_of

MENU_ICONS = (
    Path(__file__).parents[1] / "frontend" / "src" / "components" / "ui" / "menu-icons.json"
)


def _receive(ws, kind):
    for _ in range(20):
        message = ws.receive_json()
        if message["type"] == kind:
            return message
    raise AssertionError(f"No {kind}")


def _rich_menus(*, files: bool = True) -> dict:
    """Menus for a running and a stopped container with every optional extra on."""
    running = container(
        "alpha-one",
        pr_number=42,
        services=(ServiceState("api", "ready"),),
        optional_mounts=("aws",),
        alias="nick",
        repo_dir="/home/dev/alpha",
    )
    stopped = container("alpha-two", state="Stopped", repo_dir="/home/dev/alpha")
    group = repo_group("alpha", running, stopped)
    group.optional_mounts = ("aws",)
    group.autostart_services = ("api",)
    group.autostart_profiles = ("full",)
    group.orchestration_profiles = ("worker",)
    return menus_for(group, files=files)


def menus_for(group: RepoGroup, *, files: bool = True) -> dict:
    """The ``action_menus`` message a full-command web policy sends for ``group``."""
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
        files=RemoteWebFilesConfig(enabled=files),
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
        *(("container", i) for leaves in containers.values() for i in flat_items(leaves)),
        *(
            ("repository", i)
            for leaves in menus["repositories"].values()
            for i in flat_items(leaves)
        ),
        *(("global", i) for i in menus["global_actions"]),
    ]
    assert {kind for kind, _ in items} == {"container", "repository", "global"}
    # The fixture reaches the optional extras, not only the base menu.
    labels = {i["label"] for leaves in containers.values() for i in flat_items(leaves)}
    assert {"Mount aws…", "Grant orchestration with defaults", "List services"} <= labels
    for kind, item in items:
        assert item.get("icon") in ICON_KEYS, (kind, item["label"], item.get("icon"))


def test_report_style_repository_actions_are_marked_show_output() -> None:
    menus = _rich_menus()
    items = [i for leaves in menus["repositories"].values() for i in flat_items(leaves)]
    marked = {i["label"] for i in items if i.get("show_output")}
    assert marked == {"Doctor", "Disk usage"}
    assert not any(
        i.get("show_output") for leaves in menus["containers"].values() for i in flat_items(leaves)
    )


def test_icon_keys_follow_the_action_not_the_label() -> None:
    menus = _rich_menus()
    by_label = {i["label"]: i for i in flat_items(menus["containers"]["alpha-one"])}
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
    used = {i["section"] for leaves in menus["containers"].values() for i in flat_items(leaves)}
    used |= {i["section"] for leaves in menus["repositories"].values() for i in flat_items(leaves)}
    used |= {i["section"] for i in menus["global_actions"]}
    for path in used - {""}:
        parts = path.split("/")
        for depth in range(1, len(parts) + 1):
            assert "/".join(parts[:depth]) in sections, path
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
    assert section("frobnicate") == "More/Settings"


def test_committed_icon_map_names_every_server_icon_key() -> None:
    assert set(json.loads(MENU_ICONS.read_text())) == set(ICON_KEYS)


def _runs(paths: list[str]) -> list[str]:
    """Consecutive duplicates collapsed: the order blocks appear in."""
    return [p for i, p in enumerate(paths) if i == 0 or paths[i - 1] != p]


def test_container_menu_follows_the_shared_grouping_order() -> None:
    menus = _rich_menus()
    items = menus["containers"]["alpha-one"]
    top = [i["section"].split("/")[0] if "items" not in i else i["label"] for i in items]
    # "" is the top-level leaves the terminal leaves out of its groups (Fork…).
    # Autostart follows the Open entries, as the terminal's follows the job entries.
    assert _runs(top) == ["Open", "Autostart", "Git", "PR", "Lifecycle", "Network", "", "More"]
    assert [i["label"] for i in items[:3]] == ["Files", "Sessions", "Outbox"]
    leaves = flat_items(items)
    more = [i["section"] for i in leaves if i["section"].startswith("More/")]
    assert _runs(more) == [
        "More/Snapshots",
        "More/Services",
        "More/Mounts",
        "More/Orchestration",
        "More/Settings",
    ]
    settings = [i["label"] for i in leaves if i["section"] == "More/Settings"]
    assert settings[:2] == ["Rename…", "Clear name"]
    lifecycle = next(i for i in items if i.get("label") == "Lifecycle" and "items" in i)
    assert [i["label"] for i in lifecycle["items"]] == [
        "Restart",
        "Restart with…",
        "Stop",
        "Destroy",
    ]
    group = next(i for i in items if i.get("label") == "Lifecycle" and "items" in i)
    assert group["items"][-1]["label"] == "Destroy"
    assert group["items"][-1]["danger"] is True
    pr = next(i for i in items if i.get("label") == "PR" and "items" in i)
    assert pr["items"][0]["label"] == "Create/update PR"


def test_container_sections_are_described_in_display_order() -> None:
    sections = _rich_menus()["sections"]
    top = [s["path"] for s in sections if "/" not in s["path"]]
    # Global and repository paths may follow; the container blocks lead, in order.
    assert top[:6] == ["Open", "Git", "PR", "Network", "More", "Lifecycle"]
    by_path = {s["path"]: s for s in sections}
    assert by_path["Open"]["kind"] == "group"
    assert by_path["Open"]["label"] == ""
    assert by_path["PR"] == {
        "path": "PR",
        "label": "Pull request",
        "icon": "pull-request",
        "kind": "group",
    }
    assert by_path["Lifecycle"]["label"] == ""
    assert by_path["More/Settings"]["kind"] == "group"
    assert by_path["More/Settings"]["label"] == ""


def test_files_item_opens_a_view_and_is_enabled_only_while_running() -> None:
    containers = _rich_menus()["containers"]
    running = next(i for i in containers["alpha-one"] if i["label"] == "Files")
    stopped = next(i for i in containers["alpha-two"] if i["label"] == "Files")
    assert running["view"] == "files"
    assert running["icon"] == "files"
    assert not running.get("disabled", False)
    assert stopped["disabled"] is True
    sessions = next(i for i in containers["alpha-one"] if i["label"] == "Sessions")
    assert sessions["view"] == "sessions"


def test_files_item_is_absent_when_file_access_is_off() -> None:
    containers = _rich_menus(files=False)["containers"]
    assert all(i["label"] != "Files" for i in containers["alpha-one"])


def test_repository_menu_is_grouped_create_configure_maintain_base_image() -> None:
    menus = _rich_menus()
    items = menus["repositories"]["alpha"]
    assert _runs([i["section"] for i in items])[:3] == [
        "Repository/Create",
        "Repository/Configure",
        "Repository/Maintenance",
    ]
    by_section: dict[str, list[str]] = {}
    for item in items:
        by_section.setdefault(item["section"], []).append(item["label"])
    assert by_section["Repository/Create"] == ["New container…", "New from PR…"]
    # Egress… sits in the Network group and the diagnostics in theirs, each
    # group in its leaves' section (see test_web_menu_groups).
    assert by_section["Repository/Configure"][:2] == ["Network", "Agent…"]
    assert repository_section("apply") == "Repository/Configure"
    assert by_section["Repository/Maintenance"] == ["Diagnostics", "Prune stale containers…"]
    sections = {s["path"]: s for s in menus["sections"]}
    for path in ("Repository/Create", "Repository/Configure", "Repository/Maintenance"):
        assert sections[path]["kind"] == "group"
        assert sections[path]["label"] == ""
    assert sections["Repository/Base image"]["kind"] == "group"
    assert repository_section("base-build") == "Repository/Base image"


def test_global_menu_groups_containers_then_views_then_settings() -> None:
    from dataclasses import replace

    from tests.web_fakes import repo_group, snapshot_of

    initial = replace(snapshot_of(repo_group("alpha")), resumable_repos=["alpha"])
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(initial=initial),
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with TestClient(create_app(deps)) as client, client.websocket_connect("/api/ws") as ws:
        ws.send_json({"v": PROTOCOL_VERSION, "type": "auth", "token": ""})
        _receive(ws, "hello")
        ws.send_json({"v": PROTOCOL_VERSION, "type": "get_action_menus"})
        menus = _receive(ws, "action_menus")
    items = menus["global_actions"]
    assert [(i["label"], i["section"]) for i in items] == [
        ("Resume…", "Containers"),
        ("Stop all…", "Containers"),
        ("Notifications", "Views"),
        ("Accounts", "Views"),
        ("Help", "Settings"),
    ]
    sections = {s["path"]: s for s in menus["sections"]}
    assert sections["Containers"] == {
        "path": "Containers",
        "label": "Containers",
        "icon": "stop-all",
        "kind": "group",
    }
    # Views and settings are heading-less groups: dividers, no headings.
    for path in ("Views", "Settings"):
        assert sections[path]["kind"] == "group"
        assert sections[path]["label"] == ""
