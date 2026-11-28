"""Notification conversion for completed dashboard actions."""

from datetime import UTC, datetime

from jailbee.state_service.protocol import ActionEntry


def test_completed_action_notifications_identify_scope_and_target():
    from jailbee.state_service.action_notifications import action_notification

    entry = ActionEntry(
        42,
        ["new", "feature"],
        "/repo",
        "alpha-feature",
        "web",
        "web",
        "/repo",
        "alpha",
        finished=True,
        state="failed",
        error="failed",
        finished_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    notice = action_notification(entry)
    assert notice.type == "action_failed"
    assert notice.container == "alpha-feature"
    assert notice.prefix == "alpha"
    assert notice.repo_root == "/repo"
    assert notice.key == '["action","42"]'
    assert notice.body == "failed"


def test_child_reports_from_broker_store(tmp_path):
    from jailbee.orchestration.store import BrokerStore
    from jailbee.state_service.child_notifications import child_reports

    store = BrokerStore(tmp_path / "broker.db")
    for kind in ("done", "blocked"):
        store.insert_item(
            "parent-uuid",
            "alpha-parent",
            {
                "id": kind,
                "type": "message",
                "kind": kind,
                "from": "worker",
                "body": "Needs attention",
            },
            now=100,
        )
    notices, _cursor = child_reports(
        store, "parent-uuid", "alpha-parent", "alpha", "/repo", children={"alpha-worker"}
    )
    assert len(notices) == 2
    assert all(n.container == "alpha-worker" and n.type == "child" for n in notices)
    assert all("parent" in n.title and "worker" in n.title for n in notices)
    assert {n.key for n in notices} == {
        '["child","parent-uuid","done"]',
        '["child","parent-uuid","blocked"]',
    }


def test_successful_repo_free_action_opens_dashboard():
    from jailbee.state_service.action_notifications import action_notification

    entry = ActionEntry(
        43,
        ["update"],
        "/home",
        "",
        "web",
        "web",
        "",
        "",
        finished=True,
        state="done",
        finished_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    notice = action_notification(entry)
    assert notice.type == "action_succeeded"
    assert notice.container == ""
    assert notice.repo_root is None


def _broker_snapshot(tmp_path, gathered_at):
    from dataclasses import replace

    from jailbee.dashboard.model import RepoGroup
    from jailbee.lifecycle import ContainerInfo
    from jailbee.orchestration.view import ChildView
    from jailbee.state_service.protocol import Snapshot

    parent = ContainerInfo(
        name="alpha-parent",
        state="Running",
        network="strict",
        ip=None,
        memory_limit=None,
        repo="alpha",
        mode="clone",
        uuid="parent-uuid",
    )
    child = replace(
        parent,
        name="alpha-worker",
        uuid="child-uuid",
        child=ChildView("alpha-parent", "working", (), False, ()),
    )
    return Snapshot(
        1, gathered_at, False, [RepoGroup("alpha", str(tmp_path), None, [parent, child])]
    )


def _report(store, ident, kind, *, now, on_done=None):
    item = {"id": ident, "type": "message", "kind": kind, "from": "worker", "body": "b"}
    if on_done:
        item["on_done"] = on_done
    store.insert_item("parent-uuid", "alpha-parent", item, now=now)


def test_first_observation_adopts_history_silently_then_publishes_new_reports(tmp_path):
    from jailbee.db import state_dir
    from jailbee.orchestration.store import BrokerStore, store_path
    from jailbee.state_service.child_notifications import observe_reports

    now = datetime.now(UTC)
    store = BrokerStore(store_path(state_dir() / "orchestration"))
    # Recent history and a finished child's report that bypasses the child filter.
    _report(store, "old-done", "done", now=now.timestamp() - 60, on_done="destroy")
    _report(store, "old-blocked", "blocked", now=now.timestamp() - 60)
    snapshot = _broker_snapshot(tmp_path, now)

    notices, cursors = observe_reports(snapshot, {})
    assert notices == []
    assert cursors  # the adopted position is persisted, so a restart stays silent
    notices, more = observe_reports(snapshot, cursors)
    assert notices == [] and more == {}

    _report(store, "fresh", "blocked", now=now.timestamp())
    notices, _ = observe_reports(snapshot, cursors)
    assert [n.key for n in notices] == ['["child","parent-uuid","fresh"]']


def test_first_observation_without_reports_still_records_a_cursor(tmp_path):
    from jailbee.db import state_dir
    from jailbee.orchestration.store import BrokerStore, store_path
    from jailbee.state_service.child_notifications import observe_reports

    now = datetime.now(UTC)
    store = BrokerStore(store_path(state_dir() / "orchestration"))
    snapshot = _broker_snapshot(tmp_path, now)
    notices, cursors = observe_reports(snapshot, {})
    assert notices == [] and cursors['["child-reports","parent-uuid"]'] == 0
    _report(store, "first", "done", now=now.timestamp())
    notices, _ = observe_reports(snapshot, cursors)
    assert [n.key for n in notices] == ['["child","parent-uuid","first"]']


def test_reports_older_than_retention_are_skipped_but_consumed(tmp_path):
    from jailbee.db import state_dir
    from jailbee.orchestration.store import BrokerStore, store_path
    from jailbee.state_service.child_notifications import observe_reports
    from jailbee.state_service.notifications import MAX_RESOLVED_AGE

    now = datetime.now(UTC)
    store = BrokerStore(store_path(state_dir() / "orchestration"))
    stale = (now - MAX_RESOLVED_AGE).timestamp() - 60
    _report(store, "stale", "blocked", now=stale)
    _report(store, "ancient", "done", now=100, on_done="keep")
    snapshot = _broker_snapshot(tmp_path, now)
    key = '["child-reports","parent-uuid"]'
    notices, cursors = observe_reports(snapshot, {key: 0})
    assert notices == []
    assert cursors[key] > 0
