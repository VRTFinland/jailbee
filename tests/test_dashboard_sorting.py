"""The sorting core: within-group order, fallbacks, and the sort-state transitions."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from jailbee.agent_status import AgentSummary
from jailbee.dashboard import sorting as ds
from jailbee.dashboard.model import RepoGroup
from jailbee.lifecycle import ContainerInfo
from jailbee.orchestration.view import ChildView

NOW = datetime(2026, 10, 9, 12, 0, tzinfo=UTC)


def _c(name: str, *, age_h: float | None = 1, **over: object) -> ContainerInfo:
    c = ContainerInfo(
        name=name,
        state="Running",
        network="strict",
        ip=None,
        memory_limit=None,
        repo="p",
        created_at=None if age_h is None else NOW - timedelta(hours=age_h),
    )
    return dataclasses.replace(c, **over)  # type: ignore[arg-type]  # test helper


def _names(groups: list[RepoGroup]) -> list[list[str]]:
    return [[c.name for c in g.containers] for g in groups]


ENABLED = ("name", "state", "cpu", "created")


def test_default_order_is_restored_from_any_input_order():
    """Undated first, then newest first — even when the input is in another sort's order."""
    old, new, undated = _c("p-old", age_h=5), _c("p-new", age_h=1), _c("p-undated", age_h=None)
    group = RepoGroup("p", "/r", None, [old, new, undated])
    out = ds.sort_groups([group], ds.DEFAULT_SORT, ENABLED, now=NOW)
    assert _names(out) == [["p-undated", "p-new", "p-old"]]


def test_sorts_inside_each_group_and_never_reorders_groups():
    b = RepoGroup("b", "/b", None, [_c("b-1", state="Stopped"), _c("b-2")])
    a = RepoGroup("a", "/a", None, [_c("a-1", state="Stopped"), _c("a-2")])
    out = ds.sort_groups([b, a], ds.SortSpec("state", False), ENABLED, now=NOW)
    assert [g.prefix for g in out] == ["b", "a"]
    assert _names(out) == [["b-2", "b-1"], ["a-2", "a-1"]]


@pytest.mark.parametrize(
    "sort,stopped_roots",
    [
        (ds.DEFAULT_SORT, ["p-stopped", "p-stopped-parent", "p-orphan-active"]),
        (ds.SortSpec("name", True), ["p-stopped-parent", "p-orphan-active", "p-stopped"]),
    ],
)
def test_running_first_inside_repositories_and_orchestrator_families(sort, stopped_roots):
    running = _c("p-active", age_h=10)
    stopped = _c("p-stopped", age_h=0, state="Stopped")
    parent = _c("p-parent", age_h=4)
    running_child = _c("p-a-child", age_h=5, child=ChildView("p-parent", "working", (), False, ()))
    stopped_child = _c(
        "p-z-child", age_h=0, state="Stopped", child=ChildView("p-parent", "done", (), False, ())
    )
    stopped_parent = _c("p-stopped-parent", age_h=2, state="Stopped")
    active_child = _c(
        "p-orphan-active", child=ChildView("p-stopped-parent", "working", (), False, ())
    )
    groups = [
        RepoGroup(
            "p",
            "/p",
            None,
            [stopped, active_child, stopped_parent, stopped_child, running_child, parent, running],
        ),
        RepoGroup("q", "/q", None, [_c("q-stopped", state="Stopped"), _c("q-active", age_h=10)]),
    ]
    names = _names(ds.sort_groups(groups, sort, ENABLED, now=NOW))
    assert names == [
        ["p-parent", "p-a-child", "p-z-child", "p-active", *stopped_roots],
        ["q-active", "q-stopped"],
    ]


def test_live_create_sorts_as_running_and_active_now():
    creating = _c("p-create", state="—", job_kind="create", job_phase="cloning", job_live=True)
    stopped = _c("p-stopped", age_h=None, state="Stopped")
    running = _c(
        "p-running",
        age_h=3,
        agent_status=(AgentSummary("claude", "busy", NOW - timedelta(seconds=5), None, 1),),
    )
    group = RepoGroup("p", "/r", None, [stopped, running, creating])
    assert _names(ds.sort_groups([group], ds.DEFAULT_SORT, ENABLED, now=NOW)) == [
        ["p-create", "p-running", "p-stopped"]
    ]
    assert (
        _names(ds.sort_groups([group], ds.SortSpec("agent_compact"), ("agent_compact",), now=NOW))[
            0
        ][0]
        == "p-create"
    )


@pytest.mark.parametrize("field", ["agent", "agent_compact"])
def test_live_create_sorts_as_busy_now_after_agents_needing_attention(field):
    creating = _c("p-create", state="—", job_kind="create", job_phase="cloning", job_live=True)
    waiting = _c(
        "p-waiting",
        agent_status=(AgentSummary("claude", "waiting", NOW - timedelta(minutes=5), None, 1),),
    )
    error = _c(
        "p-error",
        agent_status=(AgentSummary("claude", "error:quota", NOW - timedelta(minutes=10), None, 1),),
    )
    busy = _c(
        "p-busy",
        agent_status=(AgentSummary("claude", "busy", NOW - timedelta(seconds=5), None, 1),),
    )
    group = RepoGroup("p", "/r", None, [busy, creating, waiting, error])
    assert _names(ds.sort_groups([group], ds.SortSpec(field), (field,), now=NOW)) == [
        ["p-error", "p-waiting", "p-create", "p-busy"]
    ]


def test_missing_values_go_last_in_both_directions():
    group = RepoGroup(
        "p",
        "/r",
        None,
        [_c("p-none", cpu_percent=None), _c("p-low", cpu_percent=1), _c("p-hi", cpu_percent=90)],
    )
    up = ds.sort_groups([group], ds.SortSpec("cpu", False), ENABLED, now=NOW)
    down = ds.sort_groups([group], ds.SortSpec("cpu", True), ENABLED, now=NOW)
    assert _names(up) == [["p-low", "p-hi", "p-none"]]
    assert _names(down) == [["p-hi", "p-low", "p-none"]]


def test_ties_keep_the_default_order_in_both_directions():
    group = RepoGroup("p", "/r", None, [_c("p-old", age_h=5), _c("p-new", age_h=1)])
    for desc in (False, True):
        out = ds.sort_groups([group], ds.SortSpec("state", desc), ENABLED, now=NOW)
        assert _names(out) == [["p-new", "p-old"]]


def test_a_sort_column_that_is_not_enabled_sorts_by_default():
    group = RepoGroup(
        "p", "/r", None, [_c("p-old", age_h=5, ip="10.0.0.1"), _c("p-new", ip="10.0.0.9")]
    )
    out = ds.sort_groups([group], ds.SortSpec("ip", True), ENABLED, now=NOW)
    assert _names(out) == [["p-new", "p-old"]]
    assert ds.active_sort(ds.SortSpec("ip", True), ENABLED, now=NOW) == ds.DEFAULT_SORT
    assert ds.active_sort(ds.SortSpec("nope", True), ("nope",), now=NOW) == ds.DEFAULT_SORT


def test_input_groups_are_not_mutated():
    containers = [_c("p-a", state="Stopped"), _c("p-b")]
    group = RepoGroup("p", "/r", None, containers)
    ds.sort_groups([group], ds.SortSpec("state", False), ENABLED, now=NOW)
    assert group.containers is containers
    assert [c.name for c in containers] == ["p-a", "p-b"]


def test_default_order_puts_a_fork_under_its_parent():
    parent = _c("p-parent", age_h=5)
    mid = _c("p-mid", age_h=3)
    fork = _c(
        "p-fork", age_h=1, child=ChildView("p-parent", "working", (), False, ())
    )  # newest, would sort first
    group = RepoGroup("p", "/r", None, [parent, mid, fork])
    out = ds.sort_groups([group], ds.DEFAULT_SORT, ENABLED, now=NOW)
    assert _names(out) == [["p-mid", "p-parent", "p-fork"]]


def test_a_column_sort_orders_roots_and_siblings_but_keeps_forks_under_parents():
    a = _c("p-a", cpu_percent=10)
    b = _c("p-b", cpu_percent=50)
    a1 = _c("p-a1", cpu_percent=5, child=ChildView("p-a", "working", (), False, ()))
    a2 = _c(
        "p-a2", cpu_percent=90, child=ChildView("p-a", "working", (), False, ())
    )  # flat cpu desc: a2, b, a, a1
    group = RepoGroup("p", "/r", None, [a, b, a1, a2])
    out = ds.sort_groups([group], ds.SortSpec("cpu", True), ENABLED, now=NOW)
    assert _names(out) == [["p-b", "p-a", "p-a2", "p-a1"]]


def test_a_fork_with_no_sort_key_stays_under_its_parent():
    parent = _c("p-parent", cpu_percent=10)
    other = _c("p-other", cpu_percent=50)
    fork = _c(
        "p-fork",
        cpu_percent=None,
        state="Stopped",
        child=ChildView("p-parent", "working", (), False, ()),
    )
    group = RepoGroup("p", "/r", None, [parent, other, fork])
    out = ds.sort_groups([group], ds.SortSpec("cpu", False), ENABLED, now=NOW)
    names = _names(out)[0]
    assert names == ["p-parent", "p-fork", "p-other"]


def test_click_a_new_column_uses_its_first_direction_and_a_second_click_flips():
    first = ds.click_sort(ds.DEFAULT_SORT, "created", now=NOW)
    assert first == ds.SortSpec("created", True)
    assert ds.click_sort(first, "created", now=NOW) == ds.SortSpec("created", False)
    assert ds.click_sort(first, "name", now=NOW) == ds.SortSpec("name", False)


def test_cycle_walks_shown_columns_with_a_default_stop():
    shown = ("name", "state", "cpu")
    s = ds.DEFAULT_SORT
    seen = []
    for _ in range(4):
        s = ds.cycle_sort(s, shown, 1, now=NOW)
        seen.append(s.field)
    assert seen == ["name", "state", "cpu", None]
    assert ds.cycle_sort(ds.DEFAULT_SORT, shown, -1, now=NOW).field == "cpu"
    assert ds.cycle_sort(ds.SortSpec("cpu"), shown, 1, now=NOW) == ds.DEFAULT_SORT
    assert ds.cycle_sort(ds.DEFAULT_SORT, shown, 1, now=NOW) == ds.SortSpec("name", False)
    assert ds.cycle_sort(ds.SortSpec("name"), shown, 2, now=NOW) == ds.SortSpec("cpu", True)


def test_cycle_from_a_column_no_longer_shown_starts_over():
    assert ds.cycle_sort(ds.SortSpec("ip"), ("name", "state"), 1, now=NOW).field == "name"


def test_invert_flips_only_a_real_sort():
    assert ds.invert_sort(ds.SortSpec("cpu", True)) == ds.SortSpec("cpu", False)
    assert ds.invert_sort(ds.DEFAULT_SORT) == ds.DEFAULT_SORT


def test_mark_and_notice():
    assert ds.sort_mark(ds.SortSpec("cpu", True)) == "▼"
    assert ds.sort_mark(ds.SortSpec("cpu", False)) == "▲"
    assert ds.sort_notice(ds.DEFAULT_SORT) == "Sorted: newest first"
    assert ds.sort_notice(ds.SortSpec("cpu", True)) == "Sorted by cpu ▼"
