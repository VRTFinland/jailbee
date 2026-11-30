"""The browser's container menus carry the terminal dashboard's grouping.

Grouping is presentation only: the same leaves, in groups. The wire item is
either a leaf (``id``, ``label``, ``section``...) or a group (``label``,
``icon``, ``items`` of leaves).
"""

from __future__ import annotations

from jailbee.dashboard.menus import MenuGroup, group_menu_actions
from jailbee.web.menu_layout import GROUP_ICONS, ICON_KEYS, grouped, section
from jailbee.web.protocol import PROTOCOL_VERSION
from tests.test_web_menu_layout import _rich_menus
from tests.web_fakes import flat_items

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


def test_protocol_version_is_bumped_for_grouped_items() -> None:
    assert PROTOCOL_VERSION >= 27


def test_grouped_equals_the_terminal_grouping_and_drops_nothing() -> None:
    result = grouped(LEAVES)
    terminal = group_menu_actions(
        [leaf for leaf in LEAVES if section(leaf[1]) != "Lifecycle"],
        include_network=True,
        terminal_order=True,
    )
    assert result[: len(terminal)] == terminal
    assert [g.label for g in result if isinstance(g, MenuGroup)] == [
        "Launch →",
        "Git →",
        "PR →",
        "Network →",
    ]
    flattened = [
        leaf
        for item in result
        for leaf in (item.actions if isinstance(item, MenuGroup) else (item,))
    ]
    assert sorted(flattened) == sorted(LEAVES)


def test_clear_name_stays_right_after_rename() -> None:
    # The terminal drops "Clear name" (its Rename prompt clears); the browser
    # has no such prompt, so grouping keeps the leaf next to Rename.
    clear = ("Clear name", "rename --clear")
    leaves = [*LEAVES[:-2], clear, *LEAVES[-2:]]
    result = grouped(leaves)
    at = result.index(("Rename…", "rename"))
    assert result[at + 1] == clear
    assert result.count(clear) == 1


def test_lifecycle_leaves_stay_ungrouped_and_destroy_is_last() -> None:
    result = grouped(LEAVES)
    assert result[-2:] == [("Restart", "restart"), ("Destroy", "destroy")]


def test_group_icons_are_known_icon_keys() -> None:
    assert set(GROUP_ICONS.values()) <= ICON_KEYS


def test_wire_container_menu_nests_git_pr_and_network_leaves() -> None:
    items = _rich_menus()["containers"]["alpha-one"]
    groups = {i["label"]: i for i in items if "items" in i}
    assert list(groups) == ["Git", "PR", "Network"]
    assert [i["label"] for i in groups["PR"]["items"]] == [
        "Create/update PR",
        "Bind to PR…",
        "Unbind PR #42",
        "Refresh PR head",
    ]
    assert [i["label"] for i in groups["Network"]["items"]] == ["Network: loose", "Egress…"]
    assert groups["Git"]["icon"] == "git"
    # The terminal's Git group: Fork and "git push --merge" are not in it, so
    # they stay top-level leaves (never dropped).
    assert [i["label"] for i in groups["Git"]["items"]] == [
        "Send commits to host (git pull)",
        "Update from base (git push)",
        "Refresh from PR head (git push --pr)",
        "Show diff (git diff)",
        "Merge into…",
        "Change base branch (git retarget)",
    ]
    assert {"Fork…", "Update and merge from base (git push --merge)"} <= {
        i["label"] for i in items if "items" not in i
    }
    assert all(i["section"] == "" for i in items if "items" not in i and i["label"] == "Fork…")
    # Nested leaves are ordinary leaves: id, icon, view.
    leaf = groups["Network"]["items"][1]
    assert leaf["id"] and leaf["view"] == "egress" and leaf["icon"] == "egress"
    # Nothing nested also appears at the top level.
    top_labels = [i["label"] for i in items if "items" not in i]
    assert "Egress…" not in top_labels and "Unbind PR #42" not in top_labels
    assert top_labels[:3] == ["Files", "Sessions", "Outbox"]
    assert top_labels[-1] == "Destroy"


def test_wire_groups_hold_every_leaf_once() -> None:
    menus = _rich_menus()
    for name, items in menus["containers"].items():
        ids = [i["id"] for i in flat_items(items)]
        assert len(ids) == len(set(ids)), name
    stopped = menus["containers"]["alpha-two"]
    assert [i["label"] for i in stopped if "items" in i] == ["PR", "Network"]
