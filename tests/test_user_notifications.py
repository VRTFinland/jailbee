"""User notifications observed through the state service's client seam."""

from __future__ import annotations

import queue
from datetime import timedelta

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.dashboard.model import RepoGroup
from jailbee.db import get_engine
from jailbee.lifecycle import ContainerInfo
from jailbee.state_service.client import StateClient
from jailbee.state_service.protocol import Snapshot
from tests.test_state_server import T0, Running, reap_servers, wait_until  # noqa: F401
from tests.test_state_server import sock_path as _socket_fixture

notification_socket = _socket_fixture


class Gathered:
    def __init__(self):
        self.pending = queue.Queue()
        self.seq = 0

    def take_notifications(self):  # no notification spool
        return []

    def tick(self, **kwargs):
        try:
            return self.pending.get_nowait()
        except queue.Empty:
            return None

    def push_destroyed(self):
        """A gather after alpha-one was destroyed: its repository lists no container."""
        self.seq += 1
        self.pending.put(
            Snapshot(
                self.seq,
                T0 + timedelta(seconds=self.seq),
                True,
                [RepoGroup("alpha", None, None, [])],
            )
        )

    def push(self, state, **fields):
        mark = SessionMark(state, T0, "session-1", **fields)
        info = ContainerInfo(
            name="alpha-one",
            state="Running",
            network="strict",
            ip=None,
            memory_limit=None,
            repo="alpha",
            mode="clone",
            uuid="instance-1",
            agent_status=(
                AgentSummary(
                    "claude", state, T0, None, 1, session_ids=("session-1",), sessions=(mark,)
                ),
            ),
        )
        self.seq += 1
        self.pending.put(
            Snapshot(
                self.seq,
                T0 + timedelta(seconds=self.seq),
                True,
                [RepoGroup("alpha", None, None, [info])],
            )
        )


def connect(path):
    client = StateClient(None, version="v1", spawn=lambda: None, backoff=(0.01,))
    client.start()
    return client


def test_waiting_is_merged_and_resolved_for_every_client(notification_socket):
    gathered = Gathered()
    Running(gathered, notification_socket)
    one, two = connect(notification_socket), connect(notification_socket)
    try:
        gathered.push("busy")
        one.wait_first_snapshot(3)
        assert one.notifications() == {}
        gathered.push("waiting", latest_task="Review deployment")
        wait_until(lambda: bool(one.notifications()) and bool(two.notifications()), "waiting")
        notice = next(iter(one.notifications().values()))
        assert (notice.type, notice.container, notice.session) == (
            "waiting",
            "alpha-one",
            "session-1",
        )
        assert "alpha-one" in notice.title and "session-1" in notice.title
        assert notice.resolved is False
        gathered.push("waiting", latest_task="Approve deployment")
        wait_until(
            lambda: next(iter(one.notifications().values())).body == "Approve deployment", "update"
        )
        assert list(one.notifications()) == [notice.key]
        assert one.notifications()[notice.key].created_at == notice.created_at
        gathered.push("busy")
        wait_until(lambda: one.notifications()[notice.key].resolved, "resolution")
        wait_until(lambda: two.notifications()[notice.key].resolved, "second resolution")
        gathered.push("waiting")
        wait_until(lambda: not one.notifications()[notice.key].resolved, "next wait")
        assert list(one.notifications()) == [notice.key]
        assert one.notifications()[notice.key].created_at > notice.created_at
    finally:
        one.close()
        two.close()


def test_notifications_survive_service_restart(notification_socket):
    gathered = Gathered()
    running = Running(gathered, notification_socket, engine=get_engine())
    client = connect(notification_socket)
    try:
        gathered.push("waiting")
        client.wait_first_snapshot(3)
        notice = next(iter(client.notifications().values()))
    finally:
        client.close()
    running.server._stopping = True
    running.thread.join(timeout=5)
    assert not running.thread.is_alive()
    notification_socket.unlink(missing_ok=True)
    Running(Gathered(), notification_socket, engine=get_engine())
    client = connect(notification_socket)
    try:
        wait_until(lambda: bool(client.notifications()), "persisted notification replay")
        assert client.notifications()[notice.key] == notice
    finally:
        client.close()


def test_question_arrival_answer_and_discard_resolve_across_clients(notification_socket):
    gathered = Gathered()
    Running(gathered, notification_socket)
    one, two = connect(notification_socket), connect(notification_socket)
    try:
        gathered.push(
            "idle", question_source="message-1", question_title="Deploy?", questions_known=True
        )
        one.wait_first_snapshot(3)
        notice = next(entry for entry in one.notifications().values() if entry.type == "questions")
        assert notice.source == "message-1"
        assert "Deploy?" in notice.body
        gathered.push("busy", questions_known=True)
        wait_until(lambda: one.notifications()[notice.key].resolved, "answered questions")
        gathered.push(
            "idle", question_source="message-2", question_title="Continue?", questions_known=True
        )
        wait_until(
            lambda: any(
                n.type == "questions" and not n.resolved for n in two.notifications().values()
            ),
            "new questions",
        )
        newer = next(
            n for n in two.notifications().values() if n.type == "questions" and not n.resolved
        )
        one.resolve_notification(newer.key)
        wait_until(lambda: two.notifications()[newer.key].resolved, "discard fanout")
        gathered.push(
            "idle", question_source="message-2", question_title="Continue?", questions_known=True
        )
        # The next gather acknowledges the same source without resurrecting a discard.
        gathered.push("busy")
        wait_until(
            lambda: one.latest().groups[0].containers[0].agent_status[0].state == "busy",
            "next gather",
        )
        assert all(n.resolved for n in one.notifications().values())
    finally:
        one.close()
        two.close()


def test_question_notice_of_a_destroyed_container_is_dropped(notification_socket):
    # Nothing can answer or open it any more, so it must not hold the tab count.
    gathered = Gathered()
    Running(gathered, notification_socket)
    client = connect(notification_socket)
    try:
        gathered.push(
            "idle", question_source="message-1", question_title="Deploy?", questions_known=True
        )
        client.wait_first_snapshot(3)
        wait_until(
            lambda: any(n.type == "questions" for n in client.notifications().values()), "questions"
        )
        gathered.push_destroyed()
        wait_until(
            lambda: not any(n.type == "questions" for n in client.notifications().values()),
            "questions dropped with the container",
        )
    finally:
        client.close()


def test_resolved_question_survives_restart_and_stays_discarded(notification_socket):
    gathered = Gathered()
    running = Running(gathered, notification_socket, engine=get_engine())
    client = connect(notification_socket)
    try:
        gathered.push(
            "idle", question_source="message-1", question_title="Deploy?", questions_known=True
        )
        client.wait_first_snapshot(3)
        notice = next(iter(client.notifications().values()))
        client.resolve_notification(notice.key)
        wait_until(lambda: client.notifications()[notice.key].resolved, "persisted discard")
    finally:
        client.close()
    running.server._stopping = True
    running.thread.join(timeout=5)
    assert not running.thread.is_alive()
    notification_socket.unlink(missing_ok=True)
    resumed = Gathered()
    Running(resumed, notification_socket, engine=get_engine())
    client = connect(notification_socket)
    try:
        wait_until(lambda: bool(client.notifications()), "resolved replay")
        assert client.notifications()[notice.key].resolved
        resumed.push(
            "idle", question_source="message-1", question_title="Deploy?", questions_known=True
        )
        client.wait_first_snapshot(3)
        assert client.notifications()[notice.key].resolved
    finally:
        client.close()


def test_a_client_gets_an_authoritative_replay_even_without_notifications(notification_socket):
    gathered = Gathered()
    Running(gathered, notification_socket)
    client = connect(notification_socket)
    try:
        gathered.push("busy")
        client.wait_first_snapshot(3)
        wait_until(lambda: client.notification_connection() is not None, "empty replay")
        assert client.notifications() == {}
    finally:
        client.close()


def test_unresolved_one_shot_notices_expire_after_the_retention_but_waiting_does_not():
    from jailbee.state_service.notifications import NotificationProducer
    from jailbee.state_service.protocol import UserNotification

    def notice(key, kind, age):
        return UserNotification(key, kind, "alpha-one", None, key, None, T0 - age)

    producer = NotificationProducer(
        [
            notice("old-agent", "agent", timedelta(days=8)),
            notice("old-child", "child", timedelta(days=8)),
            notice("old-success", "action_succeeded", timedelta(days=8)),
            notice("old-failure", "action_failed", timedelta(days=8)),
            notice("recent-agent", "agent", timedelta(days=6)),
        ]
    )
    gathered = Gathered()
    gathered.push("waiting")
    assert producer.observe(gathered.pending.get_nowait())
    assert sorted(entry.type for entry in producer.entries.values()) == ["agent", "waiting"]
    assert "recent-agent" in producer.entries


def test_unresolved_one_shot_notices_are_capped_per_container_and_overall():
    from jailbee.state_service.notifications import (
        MAX_UNRESOLVED_ONE_SHOT,
        MAX_UNRESOLVED_ONE_SHOT_PER_CONTAINER,
        NotificationProducer,
    )
    from jailbee.state_service.protocol import UserNotification

    def notice(key, container, index, kind="agent"):
        return UserNotification(
            key, kind, container, None, key, None, T0 + timedelta(seconds=index)
        )

    producer = NotificationProducer()
    waiting = notice("waiting", "runaway", -1, kind="waiting")
    producer.publish(waiting)
    for index in range(MAX_UNRESOLVED_ONE_SHOT_PER_CONTAINER * 3):
        producer.publish(notice(f"runaway-{index}", "runaway", index))
    runaway = [e for e in producer.entries.values() if e.type == "agent"]
    assert len(runaway) == MAX_UNRESOLVED_ONE_SHOT_PER_CONTAINER
    # The oldest go; the newest and every ongoing (waiting) notice stay.
    assert f"runaway-{MAX_UNRESOLVED_ONE_SHOT_PER_CONTAINER * 3 - 1}" in producer.entries
    assert "runaway-0" not in producer.entries
    assert "waiting" in producer.entries

    containers = MAX_UNRESOLVED_ONE_SHOT // MAX_UNRESOLVED_ONE_SHOT_PER_CONTAINER + 5
    for container in range(containers):
        for index in range(MAX_UNRESOLVED_ONE_SHOT_PER_CONTAINER):
            key = f"c{container}-{index}"
            producer.publish(notice(key, f"c{container}", 1000 + container * 100 + index, "child"))
    one_shot = [e for e in producer.entries.values() if e.type != "waiting"]
    assert len(one_shot) == MAX_UNRESOLVED_ONE_SHOT
    assert f"c{containers - 1}-{MAX_UNRESOLVED_ONE_SHOT_PER_CONTAINER - 1}" in producer.entries
    assert len(producer.entries) == MAX_UNRESOLVED_ONE_SHOT + 1
