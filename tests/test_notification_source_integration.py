"""Action and broker sources observed through connected state-service clients."""

from __future__ import annotations

import time

import pytest

from jailbee.state_service.client import StateClient
from jailbee.state_service.protocol import RunAction
from tests.test_state_server import FakeGatherer, Running, reap_servers, wait_until  # noqa: F401
from tests.test_state_server import sock_path as _socket_fixture
from tests.test_user_notifications import Gathered
from tests.load_env import scaled

notification_socket = _socket_fixture


@pytest.mark.parametrize("prune", [False, True])
@pytest.mark.parametrize("child_alive", [True, False])
def test_broker_reports_are_observed_without_consuming_and_opening_stays_resolved(
    notification_socket, tmp_path, prune, child_alive, monkeypatch
):
    from dataclasses import replace
    from datetime import UTC, datetime

    from jailbee.db import get_engine, state_dir
    from jailbee.lifecycle import ContainerInfo
    from jailbee.orchestration.store import BrokerStore, store_path
    from jailbee.orchestration.view import ChildView

    monkeypatch.setattr("jailbee.state_service.child_notifications.REPORT_PAGE_SIZE", 1)
    from jailbee.dashboard.model import RepoGroup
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
    other = replace(child, name="alpha-stranger", child=None)
    root = state_dir() / "orchestration"
    store = BrokerStore(store_path(root))
    if not child_alive:
        import json

        (root / "inbox-state").mkdir(parents=True)
        (root / "inbox-state" / f"{parent.name}.json").write_text(
            json.dumps(
                {"owner": parent.uuid, "children": [{"full": child.name, "key": child.uuid}]}
            )
        )
    store.set_recipient(parent.name, parent.uuid, now=1)
    # History from before this observer existed, even a finished one that
    # bypasses the child filter, never becomes a notice.
    store.insert_item(
        parent.uuid,
        parent.name,
        {
            "id": "historical",
            "type": "message",
            "kind": "done",
            "from": "worker",
            "on_done": "destroy",
        },
        now=datetime.now(UTC).timestamp() - 60,
        acked=True,
    )
    gathered = Gathered()

    def push(*, age_out=False):
        from datetime import timedelta

        gathered.seq += 1
        gathered.pending.put(
            Snapshot(
                gathered.seq,
                datetime.now(UTC) + (timedelta(days=8) if age_out else timedelta()),
                False,
                [
                    RepoGroup(
                        "alpha",
                        str(tmp_path),
                        None,
                        [parent, child, other] if child_alive else [parent, other],
                    )
                ],
            )
        )

    def insert_reports():
        for ident, kind, sender in (
            ("done-report", "done", "worker"),
            ("blocked-report", "blocked", "alpha-worker"),
            ("not-a-child", "blocked", "stranger"),
        ):
            store.insert_item(
                parent.uuid,
                parent.name,
                {
                    "id": ident,
                    "type": "message",
                    "kind": kind,
                    "from": sender,
                    "body": "Please inspect the result",
                },
                now=datetime.now(UTC).timestamp(),
                acked=ident == "done-report",
            )

    running = Running(gathered, notification_socket, engine=get_engine())
    client = StateClient(tmp_path, version="v1", spawn=lambda: None, backoff=(0.01,))
    client.start()
    try:
        # The first gather adopts the broker's position: earlier reports are
        # history. Reports that arrive after it are news.
        push()
        client.wait_first_snapshot(scaled(3))
        wait_until(lambda: client.latest().seq == 1, "cursor adoption")
        assert client.notifications() == {}
        insert_reports()
        for _ in range(3):
            push()
        wait_until(lambda: client.latest().seq == 4, "bounded report pages")
        wait_until(lambda: len(client.notifications()) == 2, "child report delivery")
        notices = list(client.notifications().values())
        assert all(n.type == "child" and n.container == child.name for n in notices)
        assert all(parent.name in n.title and child.name in n.title for n in notices)
        assert all(n.prefix == "alpha" and n.repo_root == str(tmp_path) for n in notices)
        assert len(store.unacked(parent.uuid)) == 2
        for notice in notices:
            client.resolve_notification(notice.key)
        wait_until(
            lambda: all(n.resolved for n in client.notifications().values()), "open resolution"
        )
        push()
        wait_until(lambda: client.latest().seq == 5, "subsequent gather")
        assert all(n.resolved for n in client.notifications().values())
        if prune:
            push(age_out=True)
            wait_until(lambda: client.latest().seq == 6, "notification retention gather")
            assert client.notifications() == {}
    finally:
        client.close()
    running.server._stopping = True
    running.thread.join(5)
    assert not running.thread.is_alive()
    notification_socket.unlink(missing_ok=True)
    Running(gathered, notification_socket, engine=get_engine())
    client = StateClient(tmp_path, version="v1", spawn=lambda: None, backoff=(0.01,))
    client.start()
    try:
        push()
        client.wait_first_snapshot(scaled(3))
        assert len(client.notifications()) == (0 if prune else 2)
        assert all(n.resolved for n in client.notifications().values())
        assert len(store.unacked(parent.uuid)) == 2
    finally:
        client.close()


@pytest.mark.parametrize("status, expected_type", [(1, "action_failed"), (0, "action_succeeded")])
def test_action_completion_and_queue_dismissal_notify_every_scoped_client(
    notification_socket, tmp_path, status, expected_type
):
    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            return status

        def kill(self):
            pass

    Running(
        FakeGatherer(),
        notification_socket,
        action_spawn=lambda *args, **kw: Child(kw["prompt_sock"]),
    )
    clients = [
        StateClient(
            root,
            dashboard_id=identity,
            excluded_prefixes=excluded,
            version="v1",
            spawn=lambda: None,
            backoff=(0.01,),
        )
        for root, identity, excluded in (
            (None, "origin", ()),
            (tmp_path, "observer", ()),
            (tmp_path / "other", "outside", ()),
            (None, "excluded", ("alpha",)),
        )
    ]
    one, two, outside, excluded = clients
    for client in clients:
        client.start()
        wait_until(lambda client=client: client.action_connection() is not None, "client connected")
    try:
        one.run_action(
            RunAction(
                42,
                ["stop", "worker"],
                str(tmp_path),
                "alpha-worker",
                "origin",
                "none",
                str(tmp_path),
                "alpha",
            )
        )
        wait_until(
            lambda: bool(one.notifications()) and bool(two.notifications()), "action notices"
        )
        notice = next(iter(one.notifications().values()))
        assert (notice.type, notice.container, notice.prefix, notice.repo_root) == (
            expected_type,
            "alpha-worker",
            "alpha",
            str(tmp_path),
        )
        assert notice.resolved is False
        assert outside.notifications() == excluded.notifications() == {}
        # A client cannot resolve a notice outside its own scope.
        for stranger in (outside, excluded):
            stranger.resolve_notification(notice.key)
        time.sleep(0.2)
        assert not one.notifications()[notice.key].resolved
        two.dismiss_action(42)
        wait_until(lambda: one.notifications()[notice.key].resolved, "dismiss resolution")
        wait_until(lambda: two.notifications()[notice.key].resolved, "observer resolution")
        assert one.action_entries() == two.action_entries() == {}
    finally:
        for client in clients:
            client.close()


def test_a_repo_free_action_notice_follows_the_action_s_own_visibility(
    notification_socket, tmp_path
):
    """`stop --all` may touch every repo: a client scoped away from some repo
    sees neither the action nor its notice, and cannot resolve it."""

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            return 1

        def kill(self):
            pass

    running = Running(
        FakeGatherer(),
        notification_socket,
        action_spawn=lambda *args, **kw: Child(kw["prompt_sock"]),
    )
    origin, scoped = (
        StateClient(
            None,
            dashboard_id=identity,
            excluded_prefixes=excluded,
            version="v1",
            spawn=lambda: None,
            backoff=(0.01,),
        )
        for identity, excluded in (("origin", ()), ("scoped", ("alpha",)))
    )
    for client in (origin, scoped):
        client.start()
        wait_until(lambda client=client: client.action_connection() is not None, "connected")
    try:
        origin.run_action(
            RunAction(42, ["stop", "--all"], str(tmp_path), "", "origin", "none", "", "")
        )
        wait_until(lambda: bool(origin.notifications()), "origin notice")
        notice = next(iter(origin.notifications().values()))
        assert notice.repo_root is None and notice.prefix == ""
        assert scoped.action_entries() == {}
        time.sleep(0.2)
        assert scoped.notifications() == {}
        scoped.resolve_notification(notice.key)
        time.sleep(0.2)
        assert not running.server.notifications.entries[notice.key].resolved
        assert not origin.notifications()[notice.key].resolved
        # Once the action itself is gone, its notice stays hidden from the scoped client.
        origin.dismiss_action(42)
        wait_until(lambda: origin.notifications()[notice.key].resolved, "dismiss resolution")
        assert 42 not in running.server._actions
        assert scoped.notifications() == {}
    finally:
        for client in (origin, scoped):
            client.close()
