"""The browser's container menus carry the terminal dashboard's grouping.

Grouping is presentation only: the same leaves, in groups. The wire item is
either a leaf (``id``, ``label``, ``section``...) or a group (``label``,
``icon``, ``items`` of leaves).
"""

from __future__ import annotations

import pytest

from jailbee.dashboard.menus import (
    MenuGroup,
    MenuItem,
    arrange_container_actions,
    group_menu_actions,
)
from jailbee.dashboard.model import RepoGroup
from jailbee.dashboard.tui.menu_state import menu_entries, open_menu, open_repo_menu
from jailbee.web.menu_layout import GROUP_ICONS, ICON_KEYS
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.test_web_menu_layout import _rich_menus, menus_for
from tests.web_fakes import container, flat_items, repo_group

LEAVES = [
    ("Files", "view:files"),
    ("Sessions", "view:sessions"),
    ("Send commits to host (git pull)", "git pull"),
    ("Merge into…", "merge"),
    ("Create/update PR", "pr push"),
    ("Bind to PR…", "pr bind"),
    ("Network: loose", "net loose"),
    ("Egress…", "net egress ls"),
    ("Launch Chrome", "apps chrome"),
    ("Rename…", "rename"),
    ("Restart", "restart"),
    ("Destroy", "destroy"),
]


def grouped(leaves: list[tuple[str, str]]) -> list[MenuItem]:
    """The browser's container tree of ``leaves``, as `BrowserActions.menus` builds it."""
    return group_menu_actions(
        arrange_container_actions(leaves),
        include_network=True,
        terminal_order=True,
        clear_name=True,
    )


def test_protocol_version_is_bumped_for_grouped_items() -> None:
    assert PROTOCOL_VERSION >= 27


# The groups a leaf may legitimately be in on one frontend only, by label:
# the terminal's "Open PR" opens a browser on the host's display, which the web
# never offers; the web's merge-mode update has no terminal leaf.
TERMINAL_ONLY = {"PR": {"Open PR"}}
WEB_ONLY = {"Git": {"Update and merge from base (git push --merge)"}}
# Launch is never on the web.
NOT_GROUPED_ON_WEB = {"Launch"}


def _terminal_groups(entries) -> dict[str, set[str]]:
    groups = {
        item.label.removesuffix(" →"): {label for label, _ in item.actions}
        for item in entries
        if isinstance(item, MenuGroup) and item.label not in {"Repository ▸", "Global ▸"}
    }
    return {
        label: leaves - TERMINAL_ONLY.get(label, set()) | WEB_ONLY.get(label, set())
        for label, leaves in groups.items()
        if label not in NOT_GROUPED_ON_WEB
    }


# Browser submenus that stand for a terminal entry opening its own picker
# (compared by position in test_web_menu_tree).
PICKER_SUBMENUS = {"Snapshots", "Mounts", "Services", "Orchestration"}


def _web_groups(items) -> dict[str, set[str]]:
    return {
        i["label"]: {leaf["label"] for leaf in i["items"]}
        for i in items
        if "items" in i and i["label"] not in PICKER_SUBMENUS | {"Repository", "Global"}
    }


def _autostart_group(**fields) -> RepoGroup:
    row = container("alpha-one", pr_number=42, repo_dir="/home/dev/alpha", **fields)
    group = repo_group("alpha", row)
    group.autostart_profiles = ("full",)
    return group


AUTOSTART_STATES = {
    # A profile to choose and no job: the group holds Profile… alone.
    "profile only": {},
    # An autostart job whose worker runs: Status and Cancel…
    "job running": {
        "job_kind": "autostart",
        "job_phase": "starting",
        "job_pid": 4242,
        "job_live": True,
    },
    # A failed run that can be re-run: Re-run… and Status.
    "failed, re-runnable": {
        "job_kind": "autostart",
        "job_phase": "failed",
        "job_pid": 4242,
        "job_live": False,
        "autostart_rerunnable": True,
    },
}


@pytest.mark.parametrize("state", list(AUTOSTART_STATES))
def test_web_container_groups_match_the_terminal_menu(state: str) -> None:
    """The web's actual container leaves group as the terminal's menu does.

    Compared by group label and which leaf labels sit in each group, against
    the terminal dashboard's own menu (`open_menu` + `menu_entries`) for the
    same container: a verb that one frontend names differently (the web's
    ``extra:`` prompt-command verbs, say) lands in another group and fails here.
    """
    group = _autostart_group(**AUTOSTART_STATES[state])
    web = menus_for(group)["containers"]["alpha-one"]
    terminal_menu = open_menu([group], "alpha-one")
    assert terminal_menu is not None
    terminal = _terminal_groups(menu_entries(terminal_menu))
    assert "Autostart" in terminal
    assert _web_groups(web) == terminal
    # Grouping adds and drops nothing: every leaf appears exactly once.
    labels = [leaf["label"] for leaf in flat_items(web) if leaf.get("context") == "container"]
    assert len(labels) == len(set(labels))


def test_web_repository_groups_match_the_terminal_menu() -> None:
    group = repo_group("alpha", container("alpha-one", repo_dir="/home/dev/alpha"))
    web = menus_for(group)["repositories"]["alpha"]
    terminal_menu = open_repo_menu([group], "alpha", frozenset())
    assert terminal_menu is not None
    terminal = _terminal_groups(menu_entries(terminal_menu))
    assert set(terminal) == {"Network", "Diagnostics"}
    assert _web_groups(web) == terminal


def test_clear_name_stays_right_after_rename() -> None:
    # The terminal drops "Clear name" (its Rename prompt clears); the browser
    # has no such prompt, so grouping keeps the leaf next to Rename.
    clear = ("Clear name", "rename --clear")
    leaves = [*LEAVES[:-2], clear, *LEAVES[-2:]]
    result = grouped(leaves)
    at = result.index(("Rename…", "rename"))
    assert result[at + 1] == clear
    assert result.count(clear) == 1


def test_lifecycle_leaves_nest_under_the_terminals_group() -> None:
    result = grouped(LEAVES)
    group = next(
        i
        for i in result
        if isinstance(i, MenuGroup)
        and i.label not in {"Repository ▸", "Global ▸"}
        and i.label == "Lifecycle →"
    )
    assert group.actions == (("Restart", "restart"), ("Destroy", "destroy"))
    assert ("Restart", "restart") not in result and ("Destroy", "destroy") not in result


def test_a_lone_destroy_stays_a_last_leaf() -> None:
    result = grouped([("Rename…", "rename"), ("Destroy", "destroy")])
    assert result[-1] == ("Destroy", "destroy")
    assert not any(not isinstance(i, tuple) for i in result)


def test_group_icons_are_known_icon_keys() -> None:
    assert set(GROUP_ICONS.values()) <= ICON_KEYS


def test_wire_container_menu_nests_git_pr_and_network_leaves() -> None:
    items = _rich_menus()["containers"]["alpha-one"]
    groups = {i["label"]: i for i in items if "items" in i}
    assert list(groups) == [
        "Git",
        "PR",
        "Lifecycle",
        "Services",
        "Network",
        "Snapshots",
        "Autostart",
        "Repository",
        "Global",
    ]
    lifecycle = groups["Lifecycle"]
    assert lifecycle["icon"] == "lifecycle"
    assert [i["label"] for i in lifecycle["items"]] == [
        "Restart",
        "Restart with…",
        "Stop",
        "Destroy",
    ]
    assert [i["label"] for i in groups["Autostart"]["items"]] == ["Profile…"]
    assert [i["label"] for i in groups["PR"]["items"]] == [
        "Create/update PR",
        "Bind to PR…",
        "Unbind PR #42",
        "Refresh PR head",
    ]
    assert [i["label"] for i in groups["Network"]["items"]] == ["Network: loose", "Egress…"]
    assert groups["Git"]["icon"] == "git"
    # The terminal's Git group, in its order, with the web's merge-mode update
    # next to the base update; Fork is not in it, so it stays a top-level leaf.
    assert [i["label"] for i in groups["Git"]["items"]] == [
        "Merge into…",
        "Send commits to host (git pull)",
        "Update from base (git push)",
        "Update and merge from base (git push --merge)",
        "Refresh from PR head (git push --pr)",
        "Change base branch (git retarget)",
        "Show diff (git diff)",
    ]
    assert "Fork…" in {i["label"] for i in items if "items" not in i}
    assert all(i["section"] == "" for i in items if "items" not in i and i["label"] == "Fork…")
    # Nested leaves are ordinary leaves: id, icon, view.
    leaf = groups["Network"]["items"][1]
    assert leaf["id"] and leaf["view"] == "egress" and leaf["icon"] == "egress"
    # Nothing nested also appears at the top level.
    top_labels = [i["label"] for i in items if "items" not in i]
    assert "Egress…" not in top_labels and "Unbind PR #42" not in top_labels
    assert top_labels[:3] == ["Files", "Sessions", "Outbox"]
    # The Mounts dialog takes the terminal's Mounts → slot, with its key.
    mounts = next(i for i in items if i["label"] == "Mounts")
    assert mounts["view"] == "mounts" and mounts["hotkey"] == "m"
    assert top_labels.index("Mounts") > top_labels.index("Outbox")
    assert "Destroy" not in top_labels and "Restart" not in top_labels


def test_wire_groups_hold_every_leaf_once() -> None:
    menus = _rich_menus()
    for name, items in menus["containers"].items():
        ids = [i["id"] for i in flat_items(items)]
        assert len(ids) == len(set(ids)), name
    stopped = menus["containers"]["alpha-two"]
    assert [i["label"] for i in stopped if "items" in i] == [
        "PR",
        "Lifecycle",
        "Network",
        "Snapshots",
        "Autostart",
        "Repository",
        "Global",
    ]


def test_wire_repository_menu_nests_network_and_diagnostics_in_their_sections() -> None:
    items = _rich_menus()["repositories"]["alpha"]
    groups = {i["label"]: i for i in items if "items" in i}
    assert [i["label"] for i in groups["Network"]["items"]] == ["Egress…"]
    assert [i["label"] for i in groups["Diagnostics"]["items"]] == ["Doctor", "Disk usage"]
    # A repository group sits in the section its leaves come from, so the
    # browser draws it among them rather than after the whole menu.
    assert groups["Network"]["section"] == "Configure"
    assert groups["Diagnostics"]["section"] == "Maintenance"
    assert groups["Network"]["icon"] == "network"
    assert groups["Diagnostics"]["icon"] in ICON_KEYS
    top = [i["label"] for i in items if "items" not in i]
    assert "Egress…" not in top and "Doctor" not in top


def test_container_groups_carry_no_section() -> None:
    items = _rich_menus()["containers"]["alpha-one"]
    assert all(i.get("section", "") == "" for i in items if "items" in i)
