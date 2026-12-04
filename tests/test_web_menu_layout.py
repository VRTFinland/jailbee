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
from jailbee.web.menu_layout import ICON_KEYS, icon_key, repository_section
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


def test_breadcrumb_menus_contain_only_the_clicked_context_and_reuse_action_ids() -> None:
    menus = _rich_menus()
    for key, target, context, full in [
        ("own_repositories", "alpha", "repository", "repositories"),
        ("own_sessions", "alpha-one", "session", None),
        ("card_containers", "alpha-one", "container", "containers"),
    ]:
        own = menus[key][target]
        assert own
        assert {item["context"] for item in flat_items(own)} == {context}
        assert not {"Repository", "Global", "Session"} & {item["label"] for item in own}
        if full is not None:
            assert {item["id"] for item in flat_items(own)} <= {
                item["id"] for item in flat_items(menus[full][target])
            }
    # Breadcrumb and status menus share this session-only tree; the quick menu
    # no longer needs a duplicate tree containing container and ancestor actions.
    assert not menus.get("sessions")
    assert {item["view"] for item in menus["own_sessions"]["alpha-one"]} >= {
        "more-sessions",
        "jump",
        "jump-end",
        "close-session",
    }


def test_section_descriptors_have_unique_paths() -> None:
    sections = _rich_menus()["sections"]
    paths = [section["path"] for section in sections]
    assert len(paths) == len(set(paths)), paths
    assert paths.count("Ancestors") == 1


def test_regrouped_container_submenus_keep_their_semantic_icons() -> None:
    menu = _rich_menus()["card_containers"]["alpha-one"]
    icons = {item["label"]: item["icon"] for item in menu if "items" in item}
    assert icons["Agent"] == "agent"
    assert icons["Git & PR"] == "git"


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
    assert {"Mounts", "Orchestration…", "List services"} <= labels
    for kind, item in items:
        assert item.get("icon") in ICON_KEYS, (kind, item["label"], item.get("icon"))


def test_report_style_repository_actions_are_marked_show_output() -> None:
    menus = _rich_menus()
    items = [i for leaves in menus["repositories"].values() for i in flat_items(leaves)]
    marked = {i["label"] for i in items if i.get("show_output")}
    assert marked == {"Doctor", "Disk usage"}
    assert not any(
        i.get("show_output")
        for leaves in menus["containers"].values()
        for i in flat_items(leaves)
        if i.get("context") == "container"
    )


def test_icon_keys_follow_the_action_not_the_label() -> None:
    menus = _rich_menus()
    by_label = {i["label"]: i for i in flat_items(menus["containers"]["alpha-one"])}
    assert by_label["Destroy"]["icon"] == "destroy"
    assert by_label["Restart"]["icon"] == "restart"
    assert by_label["Update from base (git push)"]["icon"] == "git-update"
    assert by_label["Mounts"]["icon"] == "mount"
    assert by_label["Orchestration…"]["icon"] == "orchestration"
    globals_ = {i["label"]: i for i in menus["global_actions"]}
    assert globals_["Stop all…"]["icon"] == "stop-all"
    repo = {i["label"]: i for i in menus["repositories"]["alpha"]}
    assert repo["New container…"]["icon"] == "new"


def test_job_items_carry_their_role_and_no_other_item_does() -> None:
    from jailbee import background

    running = container(
        "alpha-live",
        repo_dir="/home/dev/alpha",
        job_phase="services",
        job_pid=4242,
        job_live=True,
        job_kind=background.JOB_AUTOSTART,
    )
    dead = container(
        "alpha-dead",
        repo_dir="/home/dev/alpha",
        job_phase="creating",
        job_pid=4243,
        job_live=False,
        job_kind=background.JOB_AUTOSTART,
    )
    menus = menus_for(repo_group("alpha", running, dead))["containers"]
    roles = {
        name: {i["label"]: i.get("job_action") for i in flat_items(leaves) if "job_action" in i}
        for name, leaves in menus.items()
    }
    assert roles["alpha-live"] == {"Job log": "log", "Cancel…": "cancel"}
    assert roles["alpha-dead"] == {"Clear failed job": "clear", "Job log": "log"}
    # The role is a job item's alone: the look-alike icon keys carry nothing else.
    labelled = {
        i["label"]: i
        for leaves in menus.values()
        for i in flat_items(leaves)
        if "job_action" not in i
    }
    assert not {"Job log", "Cancel…", "Clear failed job"} & labelled.keys()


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
    for descriptor in sections.values():
        assert descriptor["icon"] in ICON_KEYS


def test_unknown_verbs_have_no_icon_key() -> None:
    assert icon_key("frobnicate") is None


def test_committed_icon_map_names_every_server_icon_key() -> None:
    assert set(json.loads(MENU_ICONS.read_text())) == set(ICON_KEYS)


def _runs(paths: list[str]) -> list[str]:
    """Consecutive duplicates collapsed: the order blocks appear in."""
    return [p for i, p in enumerate(paths) if i == 0 or paths[i - 1] != p]


def test_container_menu_sections_are_described() -> None:
    menus = _rich_menus()
    paths = {s["path"] for s in menus["sections"]}
    assert {"Quick", "Git", "Pull request", "Housekeeping", "Ancestors"} <= paths
    for items in menus["containers"].values():
        assert all(not item.get("section") or item["section"] in paths for item in items)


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
        "Create",
        "Configure",
        "Maintenance",
    ]
    by_section: dict[str, list[str]] = {}
    for item in items:
        by_section.setdefault(item["section"], []).append(item["label"])
    assert by_section["Create"] == ["New container…", "New from PR…"]
    # Egress… sits in the Network group and the diagnostics in theirs, each
    # group in its leaves' section (see test_web_menu_groups).
    assert by_section["Configure"][:3] == ["Credential group…", "Agent…", "Network"]
    assert repository_section("apply") == "Repository/Configure"
    assert by_section["Maintenance"] == [
        "Diagnostics",
        "Prune stale containers…",
        "Remove repo…",
        "Session history",
    ]
    sections = {s["path"]: s for s in menus["sections"]}
    for path in ("Create", "Configure", "Maintenance"):
        assert sections[path]["kind"] == "group"
        assert sections[path]["label"] == path
    assert sections["Base image"]["kind"] == "group"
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
        ("Settings", "Settings"),
        ("Accounts", "Settings"),
        ("Global config", "Settings"),
        ("Lock now", "Settings"),
        ("Keyboard shortcuts", "Settings"),
        ("Stop all…", "Actions"),
        ("Resume…", "Actions"),
        ("Help", "Help"),
    ]
    sections = {s["path"]: s for s in menus["sections"]}
    assert sections["Actions"] == {
        "path": "Actions",
        "label": "Actions",
        "icon": "stop-all",
        "kind": "group",
    }
    assert sections["Settings"]["kind"] == "group"
    assert sections["Settings"]["label"] == "Settings"
    assert sections["Help"]["kind"] == "group"
    assert sections["Help"]["label"] == ""
