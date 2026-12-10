"""Hook wording is observed at the published state-service client boundary."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

from jailbee.state_service.protocol import UserNotification
from tests.load_env import scaled
from tests.test_state_server import T0, Running, reap_servers, wait_until  # noqa: F401
from tests.test_state_server import sock_path as _socket_fixture
from tests.test_user_notifications import Gathered, connect

notification_socket = _socket_fixture


class HookGathered(Gathered):
    def __init__(self):
        super().__init__()
        self.messages = []

    def jump(self, seconds, *, uuid="instance-1"):
        self.seq += seconds
        self.push("waiting", latest_task="New operation")
        snapshot = self.pending.get_nowait()
        snapshot.groups[0].containers[0] = replace(snapshot.groups[0].containers[0], uuid=uuid)
        self.pending.put(snapshot)

    def take_notifications(self):
        entries, self.messages = self.messages, []
        return entries

    def hook(self, body, *, session="session-1", source="hook:permission_prompt"):
        self.messages.append(
            UserNotification(
                key="hook-message",
                type="agent",
                container="alpha-one",
                session=session,
                title="alpha-one: Claude notification",
                body=body,
                created_at=T0 + timedelta(seconds=self.seq),
                prefix="alpha",
                agent="claude",
                source=source,
            )
        )


def test_pending_hook_expires_and_does_not_cross_container_incarnation(notification_socket):
    gathered = HookGathered()
    Running(gathered, notification_socket)
    client = connect(notification_socket)
    try:
        gathered.push("busy")
        client.wait_first_snapshot(scaled(3))
        gathered.hook("Obsolete permission")
        gathered.push("busy")
        wait_until(lambda: client.latest().seq == 2, "cached hook")
        gathered.jump(30)
        wait_until(lambda: bool(client.notifications()), "wait after TTL")
        assert next(iter(client.notifications().values())).body == "New operation"
        gathered.push("busy")
        wait_until(
            lambda: all(n.resolved for n in client.notifications().values()), "resolved wait"
        )
        gathered.hook("Old instance permission")
        gathered.push("busy")
        wait_until(lambda: client.latest().seq == 35, "second cached hook")
        gathered.jump(0, uuid="replacement-instance")
        wait_until(lambda: client.latest().seq == 36, "replacement container")
        active = [n for n in client.notifications().values() if not n.resolved]
        assert len(active) == 1
        assert active[0].body == "New operation"
    finally:
        client.close()


def test_unmatched_and_explicit_agent_messages_are_published_normally(notification_socket):
    gathered = HookGathered()
    Running(gathered, notification_socket)
    client = connect(notification_socket)
    try:
        gathered.push("busy")
        client.wait_first_snapshot(scaled(3))
        gathered.hook("No known session", session=None, source="notify")
        gathered.push("busy")
        wait_until(lambda: bool(client.notifications()), "ordinary message")
        notice = next(iter(client.notifications().values()))
        assert (notice.type, notice.session, notice.body) == ("agent", None, "No known session")
    finally:
        client.close()


def test_hook_arriving_before_wait_is_applied_without_an_agent_notice(notification_socket):
    gathered = HookGathered()
    Running(gathered, notification_socket)
    client = connect(notification_socket)
    try:
        gathered.push("busy")
        client.wait_first_snapshot(scaled(3))
        gathered.hook("Waiting for permission")
        gathered.push("busy")
        wait_until(lambda: client.latest().seq == 2, "hook before wait")
        assert client.notifications() == {}
        gathered.push("waiting", latest_task="Deploy")
        wait_until(lambda: bool(client.notifications()), "late waiting transition")
        assert len(client.notifications()) == 1
        notice = next(iter(client.notifications().values()))
        assert (notice.type, notice.body) == ("waiting", "Waiting for permission")
    finally:
        client.close()


def test_hook_refines_same_waiting_key_and_survives_next_tick(notification_socket):
    gathered = HookGathered()
    Running(gathered, notification_socket)
    client = connect(notification_socket)
    try:
        gathered.push("waiting", latest_task="Deploy")
        client.wait_first_snapshot(scaled(3))
        original = next(iter(client.notifications().values()))
        gathered.hook("Claude needs your permission to use Bash")
        gathered.push("waiting", latest_task="Deploy")
        wait_until(
            lambda: (
                client.notifications()[original.key].body
                == "Claude needs your permission to use Bash"
            ),
            "hook refinement",
        )
        gathered.push("waiting", latest_task="Still deploying")
        wait_until(lambda: client.latest().seq == 3, "next observation")
        assert list(client.notifications()) == [original.key]
        assert (
            client.notifications()[original.key].body == "Claude needs your permission to use Bash"
        )
        assert client.notifications()[original.key].created_at == original.created_at
        gathered.hook("Now needs permission to use Read")
        gathered.push("waiting")
        wait_until(
            lambda: client.notifications()[original.key].body == "Now needs permission to use Read",
            "second refinement",
        )
        assert list(client.notifications()) == [original.key]
        gathered.push("busy")
        wait_until(lambda: client.notifications()[original.key].resolved, "waiting resolves")
        gathered.push("waiting", latest_task="New operation")
        wait_until(lambda: not client.notifications()[original.key].resolved, "next wait")
        assert client.notifications()[original.key].body == "New operation"
    finally:
        client.close()


def test_hook_for_a_session_the_service_does_not_know_never_becomes_its_own_notice(
    notification_socket,
):
    gathered = HookGathered()
    Running(gathered, notification_socket)
    client = connect(notification_socket)
    try:
        gathered.push("busy")
        client.wait_first_snapshot(scaled(3))
        gathered.hook("Spoofed wording", session="not-a-live-session")
        gathered.push("busy")
        wait_until(lambda: client.latest().seq == 2, "hook observed")
        gathered.push("waiting", latest_task="Deploy")
        wait_until(lambda: bool(client.notifications()), "waiting notice")
        assert [(n.type, n.body) for n in client.notifications().values()] == [
            ("waiting", "Deploy")
        ]
    finally:
        client.close()
