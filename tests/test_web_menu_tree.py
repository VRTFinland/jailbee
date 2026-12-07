"""One container menu tree for both dashboards.

The browser's container menu is the terminal dashboard's menu: the same
entries in the same order and the same groups, minus the entries only a
terminal can offer, plus a few browser-only leaves placed in the terminal's
matching spot. A terminal entry that opens its own picker (``Snapshots →``)
is a submenu of the equivalent browser leaves at the same position.
"""

from __future__ import annotations

from typing import Any

import pytest

from jailbee.dashboard.context_menu import MenuNode
from jailbee.dashboard.model import RepoGroup
from jailbee.dashboard.tui.menu_state import open_menu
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
    "Snapshots →": "Snapshots",
    "Mounts →": "Mounts",
    "Services →": "Services",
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


def _terminal_skeleton(entries: tuple[MenuNode, ...]) -> list[Any]:
    out: list[Any] = []
    for entry in entries:
        if entry.label in TERMINAL_ONLY or entry.label in {"Repository ▸", "Global ▸", "Launch →"}:
            continue
        label = entry.label.removesuffix(" →")
        if entry.children:
            if label in PICKER_SUBMENUS.values() or label == "Autostart":
                out.append(label)
            else:
                out.append((label, _terminal_skeleton(entry.children)))
        else:
            out.append(
                PICKER_SUBMENUS.get(
                    entry.label,
                    "Orchestration…"
                    if entry.dynamic and entry.verb == "orchestration"
                    else entry.label,
                )
            )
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


def _both(state: str) -> tuple[list[dict[str, Any]], tuple[MenuNode, ...]]:
    group = _group(STATES[state]())
    web = menus_for(group)["containers"]["alpha-one"]
    terminal = open_menu([group], "alpha-one")
    assert terminal is not None
    return web, terminal.tree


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


def test_quick_actions_are_marked_and_precede_submenus() -> None:
    for state in STATES:
        web, terminal = _both(state)
        quick = [item for item in web if item.get("section") == "Quick"]
        assert [item["label"] for item in quick[:2]] == ["Files", "Sessions"]
        assert all("items" not in item for item in quick)
        assert all(item.get("short_title") and len(item["short_title"]) <= 8 for item in quick)
        assert all(
            node.short_title and len(node.short_title) <= 8
            for node in terminal
            if node.section == "Quick"
        )
        assert web.index(quick[-1]) < next(
            i for i, item in enumerate(web) if item["label"] == "Agent"
        )


def test_stopped_container_start_is_in_lifecycle() -> None:
    web, _ = _both("stopped")
    lifecycle = next(i for i in web if i["label"] == "Lifecycle")
    assert lifecycle["items"][0]["label"] == "Start"


def test_pending_outbox_is_in_quick_group() -> None:
    web, _ = _both("running with pending outbox")
    assert [i["label"] for i in web[:4]] == ["Files", "Sessions", "Outbox (3 pending)", "Mounts"]
    assert all(i["section"] == "Quick" for i in web[:4])


def test_web_only_leaves_sit_beside_their_terminal_counterparts() -> None:
    web, _ = _both("running with pending outbox")
    lifecycle = next(i for i in web if i["label"] == "Lifecycle")["items"]
    labels = [i["label"] for i in lifecycle]
    assert labels[labels.index("Rename…") + 1] == "Clear name"
    assert "Show memory" not in {i["label"] for i in flat_items(web)}
    git = [i["label"] for i in next(i for i in web if i["label"] == "Git & PR")["items"]]
    assert (
        git[git.index("Update from base (git push)") + 1]
        == "Update and merge from base (git push --merge)"
    )


def test_orchestration_is_one_leaf_opening_the_grant_editor() -> None:
    web, terminal = _both("orchestrator")
    agent = next(i for i in web if i["label"] == "Agent")
    leaf = next(i for i in agent["items"] if i["label"] == "Orchestration…")
    assert "items" not in leaf and leaf["view"] == "orchestration"
    assert leaf["icon"] == "orchestration"
    terminal_agent = next(e for e in terminal if e.label == "Agent →")
    assert next(e for e in terminal_agent.children if e.verb == "orchestration").kind == "submenu"
