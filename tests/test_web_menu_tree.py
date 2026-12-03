"""One container menu tree for both dashboards.

The browser's container menu is the terminal dashboard's menu: the same
entries in the same order and the same groups, minus the entries only a
terminal can offer, plus a few browser-only leaves placed in the terminal's
matching spot. A terminal entry that opens its own picker (``Snapshots…``)
is a submenu of the equivalent browser leaves at the same position.
"""

from __future__ import annotations

from typing import Any

import pytest

from jailbee.dashboard.menus import MenuGroup, MenuItem
from jailbee.dashboard.model import RepoGroup
from jailbee.dashboard.tui.menu_state import menu_entries, open_menu
from jailbee.lifecycle import ServiceState
from jailbee.orchestration.view import GrantView
from tests.test_web_menu_layout import menus_for
from tests.web_fakes import container, flat_items, repo_group

# Entries a browser never offers: terminal attaches and the host's own browser
# and app windows.
TERMINAL_ONLY = {
    "Attach tmux",
    "Open shell",
    "Open PR",
}
# Terminal entries that open a picker of their own; the browser shows the
# picker's choices as a submenu of this name in the same place.
PICKER_SUBMENUS = {
    "Snapshots…": "Snapshots",
    "Mounts…": "Mounts",
    "Services…": "Services",
}
WEB_ONLY = {
    "Files",
    "Sessions",
    "Clear name",
    "Update and merge from base (git push --merge)",
}


def _group(*rows: Any) -> RepoGroup:
    group = repo_group("alpha", *rows)
    group.optional_mounts = ("aws",)
    group.autostart_services = ("api",)
    group.autostart_profiles = ("full",)
    group.orchestration_profiles = ("worker",)
    return group


STATES = {
    "stopped": lambda: container(
        "alpha-one", state="Stopped", repo_dir="/home/dev/alpha", alias="nick"
    ),
    "running with pending outbox": lambda: container(
        "alpha-one",
        pr_number=42,
        services=(ServiceState("api", "ready"),),
        optional_mounts=("aws",),
        alias="nick",
        repo_dir="/home/dev/alpha",
        outbox_pr=2,
        outbox_issue=1,
    ),
    "orchestrator": lambda: container(
        "alpha-one",
        repo_dir="/home/dev/alpha",
        grant=GrantView(4, (), (), False, ()),
    ),
}


def _terminal_skeleton(entries: list[MenuItem]) -> list[Any]:
    out: list[Any] = []
    for entry in entries:
        if isinstance(entry, MenuGroup):
            if entry.label in {"Repository ▸", "Global ▸"}:
                continue
            label = entry.label.removesuffix(" →")
            if label != "Launch":
                out.append((label, [a[0] for a in entry.actions if a[0] not in TERMINAL_ONLY]))
        elif entry[0] not in TERMINAL_ONLY:
            out.append(PICKER_SUBMENUS.get(entry[0], entry[0]))
    return out


def _web_skeleton(items: list[dict[str, Any]]) -> list[Any]:
    out: list[Any] = []
    for item in items:
        if item["label"] in {"Repository", "Global"}:
            continue
        if "items" in item:
            if item["label"] in PICKER_SUBMENUS.values():
                out.append(item["label"])
            else:
                leaves = [i["label"] for i in item["items"] if i["label"] not in WEB_ONLY]
                out.append((item["label"], leaves))
        elif item["label"] not in WEB_ONLY:
            out.append(item["label"])
    return out


def _both(state: str) -> tuple[list[dict[str, Any]], list[MenuItem]]:
    group = _group(STATES[state]())
    web = menus_for(group)["containers"]["alpha-one"]
    terminal = open_menu([group], "alpha-one")
    assert terminal is not None
    return web, list(menu_entries(terminal))


@pytest.mark.parametrize("state", list(STATES))
def test_web_tree_is_the_terminal_tree_minus_terminal_only_items(state: str) -> None:
    web, terminal = _both(state)
    expected = _terminal_skeleton(terminal)
    # The fixture reaches the picker entries, so their placement is compared.
    assert any(e in PICKER_SUBMENUS.values() for e in expected)
    # The web Mounts dialog replaces the terminal picker, without changing
    # the remaining shared menu tree.
    assert [entry for entry in _web_skeleton(web) if entry != "Mounts"] == [
        entry for entry in expected if entry != "Mounts"
    ]
    assert sum(entry == "Mounts" for entry in _web_skeleton(web)) == 1


def test_no_more_submenu_and_no_container_sections() -> None:
    for state in STATES:
        web, _ = _both(state)
        assert all(i["label"] != "More" for i in web), state
        web = [i for i in web if i["label"] not in {"Repository", "Global"}]
        nested = [leaf for entry in web for leaf in entry.get("items", [])]
        assert all(i.get("section", "") == "" for i in [*web, *nested]), state


def test_a_stopped_container_leads_with_start_outside_lifecycle() -> None:
    web, _ = _both("stopped")
    assert web[0]["label"] == "Start"
    lifecycle = next(i for i in web if i["label"] == "Lifecycle")
    assert "Start" not in {i["label"] for i in lifecycle["items"]}
    # The browser views follow the contextual Start.
    assert [i["label"] for i in web[1:3]] == ["Sessions", "Files"]


def test_pending_outbox_leads_a_running_menu_then_the_views() -> None:
    web, _ = _both("running with pending outbox")
    assert [i["label"] for i in web[:4]] == [
        "Outbox (3 pending)",
        "Clear outbox…",
        "Files",
        "Sessions",
    ]


def test_web_only_leaves_sit_beside_their_terminal_counterparts() -> None:
    web, _ = _both("running with pending outbox")
    top = [i["label"] for i in web]
    assert top[top.index("Rename…") + 1] == "Clear name"
    assert "Show memory" not in top
    assert "Show memory" not in {i["label"] for i in flat_items(web)}
    git = [i["label"] for i in next(i for i in web if i["label"] == "Git")["items"]]
    assert git[git.index("Update from base (git push)") + 1] == (
        "Update and merge from base (git push --merge)"
    )


def test_orchestration_is_one_leaf_opening_the_grant_editor() -> None:
    web, terminal = _both("orchestrator")
    leaf = next(i for i in web if i["label"] == "Orchestration…")
    assert "items" not in leaf and leaf["view"] == "orchestration"
    assert leaf["icon"] == "orchestration"
    assert "Orchestration…" in [e[0] for e in terminal if not isinstance(e, MenuGroup)]
