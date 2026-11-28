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
