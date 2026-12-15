"""The merge rules every dashboard frontend shares (`jailbee.dashboard.merge`)."""

from __future__ import annotations

from jailbee.dashboard.merge import (
    MergeRow,
    MergeStart,
    eligible_targets,
    is_eligible,
    merge_argv,
    merge_question,
    order_targets,
    prune,
    rows_of,
    start,
)
from jailbee.dashboard.model import RepoGroup
from tests.dashboard_fixtures import ci

ROWS = [
    MergeRow("r-a", "r", "Running", "clone"),
    MergeRow("r-b", "r", "Running", "clone"),
    MergeRow("r-stopped", "r", "Stopped", "clone"),
    MergeRow("r-mount", "r", "Running", "mount"),
    MergeRow("r-c", "r", "Running", "clone"),
    MergeRow("q-a", "q", "Running", "clone"),
]


# -- start validation --------------------------------------------------------


def test_start_orders_sources_by_listing_and_names_their_repo():
    assert start(ROWS, ["r-c", "r-a"]) == MergeStart("r", ("r-a", "r-c"))


def test_start_refuses_a_source_not_listed():
    assert start(ROWS, ["r-a", "gone"]) == "Merge source is gone"
    assert start(ROWS, []) == "Merge source is gone"


def test_start_refuses_sources_from_two_repos():
    assert start(ROWS, ["r-a", "q-a"]) == "Merge sources must be in one repo"


def test_start_refuses_when_no_target_is_eligible():
    rows = [
        MergeRow("r-a", "r", "Running", "clone"),
        MergeRow("r-stopped", "r", "Stopped", "clone"),
        MergeRow("r-mount", "r", "Running", "mount"),
        MergeRow("q-a", "q", "Running", "clone"),
    ]
    assert start(rows, ["r-a"]) == "No running clone-mode container to merge into"


# -- eligibility -------------------------------------------------------------


def test_eligible_targets_are_running_clone_mode_rows_of_the_sources_repo_in_listing_order():
    assert eligible_targets(ROWS, MergeStart("r", ("r-b",))) == ("r-a", "r-c")


def test_each_rule_excludes_a_target_on_its_own():
    pick = MergeStart("r", ("r-a",))
    assert is_eligible(ROWS, pick, "r-b")
    assert not is_eligible(ROWS, pick, "q-a")  # other repo
    assert not is_eligible(ROWS, pick, "r-stopped")  # not running
    assert not is_eligible(ROWS, pick, "r-mount")  # mount mode
    assert not is_eligible(ROWS, pick, "r-a")  # a source
    assert not is_eligible(ROWS, pick, "gone")  # not listed


def test_rows_of_reads_groups_in_listing_order(tmp_path):
    groups = [
        RepoGroup("r", str(tmp_path), None, [ci("r-a", "r"), ci("r-m", "r", mode="mount")]),
        RepoGroup("q", str(tmp_path), None, [ci("q-a", "q", "Stopped")]),
    ]
    assert rows_of(groups) == [
        MergeRow("r-a", "r", "Running", "clone"),
        MergeRow("r-m", "r", "Running", "mount"),
        MergeRow("q-a", "q", "Stopped", "clone"),
    ]


# -- argv and question -------------------------------------------------------


def test_order_targets_follows_the_listing_not_the_pick_order():
    assert order_targets(ROWS, {"r-c", "r-a"}) == ["r-a", "r-c"]


def test_argv_lists_sources_then_each_target_after_into():
    assert merge_argv(("r-a", "r-b"), ["r-c", "r-d"], no_confirm=True) == [
        "merge",
        "r-a",
        "r-b",
        "--into",
        "r-c",
        "--into",
        "r-d",
        "--no-confirm",
    ]
    assert merge_argv(("r-a",), ["r-c"], no_confirm=False) == [
        "merge",
        "r-a",
        "--into",
        "r-c",
        "--confirm",
    ]


def test_question_names_both_ends():
    assert merge_question(["a", "b"], ["c"]) == "Merge a, b into c?"


# -- pruning -----------------------------------------------------------------


def test_prune_drops_vanished_sources_and_targets_that_are_no_longer_eligible():
    rows = [
        MergeRow("r-a", "r", "Running", "clone"),
        MergeRow("r-c", "r", "Stopped", "clone"),
        MergeRow("r-d", "r", "Running", "clone"),
    ]
    pick = MergeStart("r", ("r-a", "r-b"))
    assert prune(rows, pick, frozenset({"r-c", "r-d", "r-x"})) == (
        MergeStart("r", ("r-a",)),
        frozenset({"r-d"}),
    )


def test_prune_ends_the_mode_when_no_source_is_left():
    rows = [MergeRow("r-d", "r", "Running", "clone")]
    assert prune(rows, MergeStart("r", ("r-a",)), frozenset({"r-d"})) is None
