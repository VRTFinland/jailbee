"""User notifications observed through the state service's client seam."""

from __future__ import annotations

import queue
from datetime import UTC, datetime, timedelta

import pytest

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.dashboard.model import RepoGroup
from jailbee.db import get_engine
from jailbee.lifecycle import ContainerInfo
from jailbee.state_service.client import StateClient
from jailbee.state_service.protocol import Snapshot, UserNotification
from tests.load_env import scaled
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

    def push_destroyed(self, at=None):
        """A gather that lists no alpha-one (destroyed, or its repository briefly unloadable)."""
        self.seq += 1
        self.pending.put(
            Snapshot(
                self.seq,
                at or T0 + timedelta(seconds=self.seq),
                True,
                [RepoGroup("alpha", None, None, [])],
            )
        )

    def take(self):
        return self.pending.get_nowait()

    def push(self, state, uuid="instance-1", at=None, **fields):
        mark = SessionMark(state, T0, "session-1", **fields)
        info = ContainerInfo(
            name="alpha-one",
            state="Running",
            network="strict",
            ip=None,
            memory_limit=None,
            repo="alpha",
            mode="clone",
            uuid=uuid,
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
                at or T0 + timedelta(seconds=self.seq),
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
        one.wait_first_snapshot(scaled(3))
        assert one.notifications() == {}
        gathered.push("waiting", latest_task="Review deployment")
        wait_until(lambda: bool(one.notifications()) and bool(two.notifications()), "waiting")
        notice = next(iter(one.notifications().values()))
        assert (notice.type, notice.container, notice.session) == (
            "waiting",
            "alpha-one",
            "session-1",
        )
        assert notice.title == "alpha-one: is waiting"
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
        client.wait_first_snapshot(scaled(3))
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
        one.wait_first_snapshot(scaled(3))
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
        client.wait_first_snapshot(scaled(3))
        wait_until(
            lambda: any(n.type == "questions" for n in client.notifications().values()), "questions"
        )
        for minutes in (1, 3, 6):
            gathered.push_destroyed(at=T0 + timedelta(minutes=minutes))
        wait_until(
            lambda: not any(n.type == "questions" for n in client.notifications().values()),
            "questions dropped with the container",
        )
    finally:
        client.close()


QUESTION = {"question_source": "message-1", "question_title": "Deploy?", "questions_known": True}


def test_one_session_omits_even_a_known_title():
    from dataclasses import replace

    from jailbee.state_service.notifications import NotificationProducer

    gathered = Gathered()
    gathered.push("waiting", **QUESTION)
    snapshot = gathered.take()
    container = snapshot.groups[0].containers[0]
    summary = container.agent_status[0]
    container.agent_status = (
        replace(summary, sessions=(replace(summary.sessions[0], title="Review deployment"),)),
    )
    producer = NotificationProducer()
    producer.observe(snapshot)
    assert {n.title for n in producer.entries.values()} == {
        "alpha-one: is waiting",
        "alpha-one: has questions",
    }


def test_waiting_activity_gap_does_not_republish_an_unresolved_notice():
    from dataclasses import replace

    from jailbee.state_service.notifications import NotificationProducer

    gathered = Gathered()
    gathered.push("waiting", latest_task="Review deployment", **QUESTION)
    snapshot = gathered.take()
    producer = NotificationProducer()
    assert producer.observe(snapshot)
    original = dict(producer.entries)
    container = snapshot.groups[0].containers[0]
    summary = container.agent_status[0]
    mark = summary.sessions[0]
    for task in (None, "Review deployment"):
        container.agent_status = (
            replace(summary, sessions=(replace(mark, latest_task=task, title=""),)),
        )
        assert producer.observe(snapshot) is False
        assert producer.entries == original


@pytest.mark.parametrize("initial_count", [1, 2])
def test_unresolved_titles_remain_stable_when_session_count_changes(initial_count):
    from dataclasses import replace

    from jailbee.state_service.notifications import NotificationProducer

    gathered = Gathered()
    gathered.push("waiting", **QUESTION)
    snapshot = gathered.take()
    container = snapshot.groups[0].containers[0]
    summary = container.agent_status[0]
    mark = replace(summary.sessions[0], title="Review deployment")
    container.agent_status = (replace(summary, count=initial_count, sessions=(mark,)),)
    producer = NotificationProducer()
    assert producer.observe(snapshot)
    original = dict(producer.entries)
    for count, title in ((2, "Review deployment"), (2, ""), (2, "New activity"), (1, "")):
        container.agent_status = (
            replace(summary, count=count, sessions=(replace(mark, title=title),)),
        )
        assert producer.observe(snapshot) is False
        assert producer.entries == original


def test_multiple_sessions_use_short_titles_without_changing_identity():
    from dataclasses import replace

    from jailbee.state_service.notifications import NotificationProducer

    gathered = Gathered()
    gathered.push("waiting", **QUESTION)
    snapshot = gathered.take()
    container = snapshot.groups[0].containers[0]
    summary = container.agent_status[0]
    first = replace(summary.sessions[0], title="Review deployment plan for production")
    second = replace(first, session_id="session-2", title="Supercalifragilisticexpialidocious")
    container.agent_status = (replace(summary, count=2, sessions=(first, second)),)
    producer = NotificationProducer()
    producer.observe(snapshot)
    titles = {(n.session, n.type): n.title for n in producer.entries.values()}
    assert titles[("session-1", "waiting")] == "alpha-one: is waiting (Review deployment plan…)"
    assert (
        titles[("session-1", "questions")] == "alpha-one: has questions (Review deployment plan…)"
    )
    assert titles[("session-2", "waiting")] == "alpha-one: is waiting (Supercalifragilisticexp…)"
    assert all(n.session in n.key for n in producer.entries.values())


@pytest.mark.parametrize("label", ["abcdefghijklmnopqrstuvw", "abcdefghij abcdefghijkl"])
def test_multiple_sessions_keep_a_complete_23_character_word(label):
    from dataclasses import replace

    from jailbee.state_service.notifications import NotificationProducer

    gathered = Gathered()
    gathered.push("waiting", **QUESTION)
    snapshot = gathered.take()
    container = snapshot.groups[0].containers[0]
    summary = container.agent_status[0]
    session = replace(summary.sessions[0], title=f"{label} suffix")
    container.agent_status = (replace(summary, count=2, sessions=(session,)),)
    producer = NotificationProducer()
    producer.observe(snapshot)
    assert any(n.title == f"alpha-one: is waiting ({label}…)" for n in producer.entries.values())


def test_multiple_sessions_with_empty_title_have_no_label():
    from dataclasses import replace

    from jailbee.state_service.notifications import NotificationProducer

    gathered = Gathered()
    gathered.push("waiting", **QUESTION)
    snapshot = gathered.take()
    container = snapshot.groups[0].containers[0]
    summary = container.agent_status[0]
    container.agent_status = (replace(summary, count=2, sessions=summary.sessions * 2),)
    producer = NotificationProducer()
    producer.observe(snapshot)
    assert {n.title for n in producer.entries.values()} == {
        "alpha-one: is waiting",
        "alpha-one: has questions",
    }


def _questions(producer):
    return {key: e for key, e in producer.entries.items() if e.type == "questions"}


def test_a_dismissed_question_set_stays_resolved_across_a_snapshot_gap():
    from jailbee.state_service.notifications import NotificationProducer

    producer, gathered = NotificationProducer(), Gathered()
    gathered.push("idle", **QUESTION)
    producer.observe(gathered.take())
    [key] = _questions(producer)
    assert producer.resolve(key)
    # The repository is briefly unloadable, long enough to drop a live set...
    for minutes in (1, 3, 6):
        gathered.push_destroyed(at=T0 + timedelta(minutes=minutes))
        producer.observe(gathered.take())
    gathered.push("idle", at=T0 + timedelta(minutes=7), **QUESTION)
    producer.observe(gathered.take())
    # ...but the discard is final: the same source must not come back unresolved.
    assert _questions(producer)[key].resolved


def test_a_brief_snapshot_gap_keeps_an_unanswered_question_set():
    from jailbee.state_service.notifications import NotificationProducer

    producer, gathered = NotificationProducer(), Gathered()
    gathered.push("idle", **QUESTION)
    producer.observe(gathered.take())
    [(key, notice)] = _questions(producer).items()
    for seconds in (5, 10, 15):
        gathered.push_destroyed(at=T0 + timedelta(seconds=seconds))
        producer.observe(gathered.take())
    assert _questions(producer) == {key: notice}
    gathered.push("idle", at=T0 + timedelta(minutes=10), **QUESTION)
    producer.observe(gathered.take())
    # Seen again: the gap is forgotten, so a later gap starts counting afresh.
    gathered.push_destroyed(at=T0 + timedelta(minutes=16))
    producer.observe(gathered.take())
    assert _questions(producer) == {key: notice}


def test_a_dismissed_live_question_set_outlives_the_resolved_retention():
    # The discard record of a set its session still shows is no history to trim:
    # without it the next gather republishes the set and Web Push sends it again.
    from jailbee.state_service.notifications import MAX_RESOLVED, NotificationProducer
    from jailbee.state_service.protocol import UserNotification

    producer, gathered = NotificationProducer(), Gathered()
    gathered.push("idle", **QUESTION)
    producer.observe(gathered.take())
    [key] = _questions(producer)
    producer.resolve(key)
    for index in range(MAX_RESOLVED + 5):
        newer = T0 + timedelta(minutes=1, seconds=index)
        producer.publish(
            UserNotification(f"agent-{index}", "agent", "alpha-one", None, "m", None, newer)
        )
        producer.resolve(f"agent-{index}")
    for at in (T0 + timedelta(minutes=10), T0 + timedelta(minutes=11), T0 + timedelta(days=8)):
        gathered.push("idle", at=at, **QUESTION)
        producer.observe(gathered.take())
        held = producer.entries.get(key)
        assert held is not None and held.resolved, f"discard lost at {at}"


def test_two_missed_gathers_keep_a_question_set_however_long_apart():
    # An idle service gathers rarely: elapsed time alone is no lasting absence.
    from jailbee.state_service.notifications import NotificationProducer

    producer, gathered = NotificationProducer(), Gathered()
    gathered.push("idle", **QUESTION)
    producer.observe(gathered.take())
    [key] = _questions(producer)
    for minutes in (1, 30):
        gathered.push_destroyed(at=T0 + timedelta(minutes=minutes))
        producer.observe(gathered.take())
    assert key in producer.entries


def test_a_same_name_container_with_a_new_uuid_drops_the_old_question_set():
    from jailbee.state_service.notifications import NotificationProducer

    producer, gathered = NotificationProducer(), Gathered()
    gathered.push("idle", **QUESTION)
    producer.observe(gathered.take())
    [old] = _questions(producer)
    # `jb destroy alpha-one` and `jb new alpha-one`: the name is back, the instance is not.
    for minutes in (1, 3, 6):
        gathered.push("busy", uuid="instance-2", at=T0 + timedelta(minutes=minutes))
        producer.observe(gathered.take())
    assert old not in producer.entries


def test_resolved_question_survives_restart_and_stays_discarded(notification_socket):
    gathered = Gathered()
    running = Running(gathered, notification_socket, engine=get_engine())
    client = connect(notification_socket)
    try:
        gathered.push(
            "idle", question_source="message-1", question_title="Deploy?", questions_known=True
        )
        client.wait_first_snapshot(scaled(3))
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
        client.wait_first_snapshot(scaled(3))
        assert client.notifications()[notice.key].resolved
    finally:
        client.close()


def test_a_client_gets_an_authoritative_replay_even_without_notifications(notification_socket):
    gathered = Gathered()
    Running(gathered, notification_socket)
    client = connect(notification_socket)
    try:
        gathered.push("busy")
        client.wait_first_snapshot(scaled(3))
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
    assert sorted(entry.type for entry in producer.entries.values()) == [
        "action_failed",
        "agent",
        "waiting",
    ]
    assert not producer.entries["old-failure"].resolved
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


def test_failed_notices_have_separate_global_cap_without_age_cutoff():
    from jailbee.state_service.notifications import NotificationProducer

    producer = NotificationProducer(archive_expiry=None)
    for index in range(250):
        producer.publish(
            UserNotification(
                f"failure-{index}",
                "action_failed",
                "alpha-one",
                None,
                f"container-{index % 3}",
                None,
                T0 - timedelta(days=8) + timedelta(seconds=index),
            )
        )
    producer.publish(UserNotification("agent", "agent", "alpha-one", None, "agent", None, T0))
    producer.observe(Snapshot(1, T0, True, []))
    assert {e.key for e in producer.entries.values() if e.type == "action_failed"} == {
        f"failure-{index}" for index in range(150, 250)
    }
    assert "agent" in producer.entries
    assert producer.resolve("failure-150")
    assert producer.entries["failure-150"].resolved


def test_failed_notice_cap_applies_to_loaded_resolved_and_unresolved_entries():
    from jailbee.state_service.notifications import NotificationProducer

    entries = [
        UserNotification(
            f"failure-{index}",
            "action_failed",
            "failure",
            None,
            "container",
            None,
            T0 - timedelta(days=30) + timedelta(seconds=index),
            resolved=index % 2 == 0,
        )
        for index in range(120)
    ]
    producer = NotificationProducer(entries, archive_expiry=None)
    assert set(producer.entries) == {f"failure-{index}" for index in range(20, 120)}
    assert producer.observe(Snapshot(1, T0, True, []))
    assert not producer.observe(Snapshot(2, T0, True, []))


def _cooling(producer):
    return {k: e for k, e in producer.entries.items() if e.type == "cache_cooling"}


def _cooling_producer():
    from jailbee.state_service.notifications import NotificationProducer

    return NotificationProducer(), Gathered()


def _event_at(seconds_ago, now):
    return now - timedelta(seconds=seconds_ago)


def test_cache_cooling_is_not_enabled_by_default():
    from jailbee.notification_types import DEFAULT_NOTIFICATION_TYPES, NOTIFICATION_TYPES

    assert "cache_cooling" in NOTIFICATION_TYPES
    assert "cache_cooling" not in DEFAULT_NOTIFICATION_TYPES


def test_cache_cooling_fires_once_on_the_cooling_transition_of_a_waiting_session():
    producer, gathered = _cooling_producer()
    event = T0
    ttl = 300.0
    for seconds, expected in ((100, 0), (250, 1), (260, 1), (270, 1)):
        at = T0 + timedelta(seconds=seconds)
        gathered.push("waiting", at=at, last_event_at=event, cache_ttl_seconds=ttl)
        producer.observe(gathered.take())
        assert len(_cooling(producer)) == expected
    [notice] = _cooling(producer).values()
    assert not notice.resolved and notice.session == "session-1"
    assert notice.title == "alpha-one: prompt cache is cooling"
    assert notice.stale_after == T0 + timedelta(seconds=300)


def test_cache_cooling_fires_for_an_idle_session_but_not_a_busy_one():
    producer, gathered = _cooling_producer()
    at = T0 + timedelta(seconds=250)
    gathered.push("busy", at=at, last_event_at=T0, cache_ttl_seconds=300.0)
    producer.observe(gathered.take())
    assert not _cooling(producer)
    gathered.push("idle", at=at + timedelta(seconds=1), last_event_at=T0, cache_ttl_seconds=300.0)
    producer.observe(gathered.take())
    assert len(_cooling(producer)) == 1


def test_cache_cooling_ends_on_resume_and_is_not_repeated_in_the_episode():
    producer, gathered = _cooling_producer()
    gathered.push(
        "waiting", at=T0 + timedelta(seconds=250), last_event_at=T0, cache_ttl_seconds=300.0
    )
    producer.observe(gathered.take())
    assert len(_cooling(producer)) == 1
    gathered.push("busy", at=T0 + timedelta(seconds=255), last_event_at=T0, cache_ttl_seconds=300.0)
    assert producer.observe(gathered.take())
    # An ended episode leaves no record behind to fill the resolved history.
    assert _cooling(producer) == {}
    # Same episode (no new event) still cooling and waiting: not published again.
    gathered.push(
        "waiting", at=T0 + timedelta(seconds=260), last_event_at=T0, cache_ttl_seconds=300.0
    )
    producer.observe(gathered.take())
    assert _cooling(producer) == {}
    # A new turn ends and cools again: a new notice.
    event = T0 + timedelta(seconds=400)
    gathered.push(
        "waiting", at=event + timedelta(seconds=250), last_event_at=event, cache_ttl_seconds=300.0
    )
    producer.observe(gathered.take())
    [notice] = _cooling(producer).values()
    assert not notice.resolved


def test_cache_cooling_ends_when_the_cache_turns_cold():
    producer, gathered = _cooling_producer()
    gathered.push(
        "waiting", at=T0 + timedelta(seconds=250), last_event_at=T0, cache_ttl_seconds=300.0
    )
    producer.observe(gathered.take())
    gathered.push(
        "waiting", at=T0 + timedelta(seconds=300), last_event_at=T0, cache_ttl_seconds=300.0
    )
    assert producer.observe(gathered.take())
    assert _cooling(producer) == {}


def test_a_dismissed_cache_cooling_notice_stays_dismissed_for_its_episode():
    from jailbee.state_service.notifications import NotificationProducer

    producer, gathered = _cooling_producer()
    gathered.push(
        "waiting", at=T0 + timedelta(seconds=250), last_event_at=T0, cache_ttl_seconds=300.0
    )
    producer.observe(gathered.take())
    [key] = _cooling(producer)
    assert producer.resolve(key)
    # The dismissal is the persisted record: a restarted service (a producer
    # built from the stored entries) does not publish the episode again.
    restarted = NotificationProducer(producer.entries.values())
    gathered.push(
        "waiting", at=T0 + timedelta(seconds=260), last_event_at=T0, cache_ttl_seconds=300.0
    )
    restarted.observe(gathered.take())
    assert [e.resolved for e in _cooling(restarted).values()] == [True]
    # Once the episode ends the record goes.
    gathered.push("busy", at=T0 + timedelta(seconds=270), last_event_at=T0, cache_ttl_seconds=300.0)
    assert restarted.observe(gathered.take())
    assert _cooling(restarted) == {}


def test_cache_cooling_episodes_do_not_evict_resolved_history():
    from jailbee.state_service.notifications import MAX_RESOLVED

    producer, gathered = _cooling_producer()
    for index in range(MAX_RESOLVED):
        producer.publish(
            UserNotification(
                key=f"agent-{index}",
                type="agent",
                title="message",
                body=None,
                container="alpha-one",
                session=None,
                created_at=T0 + timedelta(seconds=index),
                resolved=True,
            )
        )
    for turn in range(5):
        event = T0 + timedelta(seconds=1000 * turn + 500)
        gathered.push(
            "idle", at=event + timedelta(seconds=250), last_event_at=event, cache_ttl_seconds=300.0
        )
        producer.observe(gathered.take())
        # A dismissed episode is held while it cools, outside the history.
        for key in list(_cooling(producer)):
            producer.resolve(key)
        gathered.push(
            "idle", at=event + timedelta(seconds=255), last_event_at=event, cache_ttl_seconds=300.0
        )
        producer.observe(gathered.take())
        assert sum(e.type == "agent" for e in producer.entries.values()) == MAX_RESOLVED
        gathered.push(
            "busy", at=event + timedelta(seconds=260), last_event_at=event, cache_ttl_seconds=300.0
        )
        producer.observe(gathered.take())
    # An idle session: no waiting notice of its own enters the history.
    agents = [e for e in producer.entries.values() if e.type == "agent"]
    assert len(agents) == MAX_RESOLVED


def _waiting(producer):
    return {key: e for key, e in producer.entries.items() if e.type == "waiting"}


def test_a_waiting_notice_resolved_by_the_user_stays_resolved_until_the_next_wait():
    """Finding 226/08-8b: a dismissal holds for the episode, not one gather."""
    from jailbee.state_service.notifications import NotificationProducer

    producer, gathered = NotificationProducer(), Gathered()
    gathered.push("waiting")
    producer.observe(gathered.take())
    [key] = _waiting(producer)
    assert producer.resolve(key)
    gathered.push("waiting", latest_task="still waiting")
    assert producer.observe(gathered.take()) is False
    assert _waiting(producer)[key].resolved
    # The session works, then waits again: a new episode raises it anew.
    gathered.push("busy")
    producer.observe(gathered.take())
    gathered.push("waiting")
    producer.observe(gathered.take())
    assert not _waiting(producer)[key].resolved


def test_expired_action_and_notice_stay_dismissed_after_restart(notification_socket, tmp_path):
    from jailbee.state_service.protocol import RunAction

    class Child:
        stdout = None

        def __init__(self, sock):
            sock.close()

        def wait(self):
            return 0

        def kill(self):
            pass

    gathered = Gathered()
    engine = get_engine()
    running = Running(
        gathered,
        notification_socket,
        engine=engine,
        action_spawn=lambda *args, **kwargs: Child(kwargs["prompt_sock"]),
        archive_expiry=timedelta(minutes=30),
    )
    client = StateClient(
        None, dashboard_id="web", version="v1", spawn=lambda: None, backoff=(0.01,)
    )
    client.start()
    try:
        now = datetime.now(UTC)
        gathered.push("idle", at=now)
        client.wait_first_snapshot(scaled(3))
        client.run_action(
            RunAction(
                123, ["true"], str(tmp_path), "alpha-one", "web", "none", str(tmp_path), "alpha"
            )
        )
        wait_until(
            lambda: 123 in client.action_entries() and client.action_entries()[123].finished,
            "finished action",
        )
        wait_until(
            lambda: any(n.type == "action_succeeded" for n in client.notifications().values()),
            "success notice",
        )
        notice = next(n for n in client.notifications().values() if n.type == "action_succeeded")
        gathered.push("idle", at=datetime.now(UTC) + timedelta(minutes=31))
        wait_until(lambda: 123 not in client.action_entries(), "expired action")
        wait_until(lambda: client.notifications()[notice.key].resolved, "expired notice")
    finally:
        client.close()
    running.server._stopping = True
    running.thread.join(timeout=5)
    assert not running.thread.is_alive()
    notification_socket.unlink(missing_ok=True)
    Running(Gathered(), notification_socket, engine=engine, archive_expiry=timedelta(minutes=30))
    client = connect(notification_socket)
    try:
        wait_until(lambda: client.action_connection() is not None, "action replay")
        wait_until(lambda: client.notification_connection() is not None, "notice replay")
        assert 123 not in client.action_entries()
        assert client.notifications()[notice.key].resolved
    finally:
        client.close()


def test_custom_archive_expiry_respects_its_boundary():
    from jailbee.state_service.notifications import NotificationProducer

    entries = [
        UserNotification("old", "agent", "old", None, "old", None, T0 - timedelta(minutes=31)),
        UserNotification(
            "fresh", "agent", "fresh", None, "fresh", None, T0 - timedelta(minutes=29)
        ),
    ]
    producer = NotificationProducer(entries, archive_expiry=timedelta(minutes=30))
    assert producer.observe(Snapshot(1, T0, True, []))
    assert producer.entries["old"].resolved
    assert not producer.entries["fresh"].resolved


def test_archive_expiry_resolves_only_old_informational_notices():
    from jailbee.state_service.notifications import NotificationProducer

    def notice(key, kind, age):
        return UserNotification(key, kind, "alpha-one", None, key, None, T0 - age)

    producer = NotificationProducer(
        [
            notice("agent", "agent", timedelta(hours=2)),
            notice("child", "child", timedelta(hours=2)),
            notice("success", "action_succeeded", timedelta(hours=2)),
            notice("fresh", "agent", timedelta(minutes=59)),
            notice("failure", "action_failed", timedelta(hours=2)),
            notice("questions", "questions", timedelta(hours=2)),
        ]
    )
    snapshot = Snapshot(1, T0, True, [])
    assert producer.observe(snapshot)
    for key in ("agent", "child", "success"):
        assert producer.entries[key].resolved
    for key in ("fresh", "failure", "questions"):
        assert not producer.entries[key].resolved
    producer.observe(snapshot)
    assert producer.entries["agent"].resolved


@pytest.mark.parametrize("expiry", [timedelta(hours=720), None])
def test_old_archive_action_survives_restart_until_configured_expiry(db_engine, expiry):
    from jailbee.db import actions
    from jailbee.state_service.protocol import ActionEntry
    from jailbee.state_service.server import StateServer

    old = datetime.now(UTC) - timedelta(days=8)
    for i, state in enumerate(("done", "cancelled", "failed"), 1):
        actions.save(
            db_engine,
            ActionEntry(
                i,
                ["test"],
                "/",
                "target",
                "web",
                "none",
                "/repo",
                "repo",
                finished=True,
                state=state,
                finished_at=old,
            ),
        )
    server = StateServer(Gathered(), engine=db_engine, archive_expiry=expiry)
    assert set(server._actions) == {1, 2, 3}
    server._engine = None
    server.expire_archive_actions(old + timedelta(days=8))
    assert set(server._actions) == {1, 2, 3}
    if expiry is not None:
        server.expire_archive_actions(old + expiry)
        assert set(server._actions) == {1, 2, 3}
        server.expire_archive_actions(old + expiry + timedelta(seconds=1))
        assert set(server._actions) == {3}


@pytest.mark.parametrize("expiry", [timedelta(hours=720), None])
def test_old_archive_notice_survives_restart_until_configured_expiry(db_engine, expiry):
    from jailbee.db import notifications
    from jailbee.state_service.notifications import NotificationProducer

    notice = UserNotification("a", "agent", "a", None, "a", None, T0 - timedelta(days=8))
    notifications.save(db_engine, [notice])
    producer = NotificationProducer(notifications.load(db_engine), archive_expiry=expiry)
    producer.observe(Snapshot(1, T0, True, []))
    notifications.save(db_engine, list(producer.entries.values()))
    restarted = NotificationProducer(notifications.load(db_engine), archive_expiry=expiry)
    restarted.observe(Snapshot(2, T0, True, []))
    assert not restarted.entries["a"].resolved
    if expiry is not None:
        restarted.observe(Snapshot(3, notice.created_at + expiry, True, []))
        assert not restarted.entries["a"].resolved
        restarted.observe(Snapshot(4, notice.created_at + expiry + timedelta(seconds=1), True, []))
        assert restarted.entries.get("a") is None or restarted.entries["a"].resolved


def test_archive_expiry_can_be_disabled():
    from jailbee.state_service.notifications import NotificationProducer

    notice = UserNotification("a", "agent", "a", None, "a", None, T0 - timedelta(hours=2))
    producer = NotificationProducer([notice], archive_expiry=None)
    producer.observe(Snapshot(1, T0, True, []))
    assert not producer.entries["a"].resolved


def test_expiry_dismisses_finished_action_rows_but_not_failed_or_running():
    from jailbee.state_service.protocol import ActionEntry
    from jailbee.state_service.server import StateServer

    server = StateServer(Gathered())

    def action(i, state, age, finished=True):
        return ActionEntry(
            i,
            ["test"],
            "/",
            "alpha",
            "web",
            "web",
            "",
            "",
            state=state,
            finished=finished,
            started_at=T0 - age,
            finished_at=T0 - age if finished else None,
        )

    server._actions = {
        a.entry_id: a
        for a in [
            action(1, "done", timedelta(hours=2)),
            action(2, "cancelled", timedelta(hours=2)),
            action(3, "failed", timedelta(hours=2)),
            action(4, "running", timedelta(hours=2), False),
            action(5, "done", timedelta(minutes=59)),
        ]
    }
    server.expire_archive_actions(T0)
    assert set(server._actions) == {3, 4, 5}


def test_cooling_archive_expires_during_episode_and_stays_resolved_after_restart():
    from jailbee.state_service.notifications import NotificationProducer

    producer = NotificationProducer(archive_expiry=timedelta(seconds=30))
    gathered = Gathered()
    for seconds in (250, 281, 282):
        gathered.push(
            "idle", at=T0 + timedelta(seconds=seconds), last_event_at=T0, cache_ttl_seconds=300.0
        )
        producer.observe(gathered.take())
        [notice] = _cooling(producer).values()
        assert notice.resolved == (seconds > 280)
    restarted = NotificationProducer(
        producer.entries.values(), archive_expiry=timedelta(seconds=30)
    )
    gathered.push("idle", at=T0 + timedelta(seconds=283), last_event_at=T0, cache_ttl_seconds=300.0)
    restarted.observe(gathered.take())
    assert [entry.resolved for entry in _cooling(restarted).values()] == [True]


def test_action_archive_expiry_starts_at_finish_not_request_or_launch():
    from jailbee.state_service.protocol import ActionEntry
    from jailbee.state_service.server import StateServer

    server = StateServer(Gathered())

    def action(i, started, finished):
        return ActionEntry(
            i,
            ["test"],
            "/",
            "alpha",
            "web",
            "web",
            "",
            "",
            state="done",
            finished=True,
            started_at=started,
            finished_at=finished,
        )

    server._actions = {
        1: action(1, T0 - timedelta(hours=2), T0 - timedelta(minutes=1)),
        2: action(2, None, T0 - timedelta(minutes=59)),
        3: action(3, None, T0 - timedelta(hours=2)),
    }
    server.expire_archive_actions(T0)
    assert set(server._actions) == {1, 2}
    server.expire_archive_actions(T0 + timedelta(minutes=59))
    assert set(server._actions) == {1}
    server.expire_archive_actions(T0 + timedelta(minutes=59, seconds=1))
    assert not server._actions


def test_the_one_shot_cap_drops_archived_notices_before_unseen_ones():
    from jailbee.state_service.notifications import (
        MAX_UNRESOLVED_ONE_SHOT_PER_CONTAINER,
        NotificationProducer,
    )
    from jailbee.state_service.protocol import UserNotification

    def notice(key, index):
        return UserNotification(
            key, "agent", "busy", None, key, None, T0 + timedelta(seconds=index)
        )

    producer = NotificationProducer()
    producer.publish(notice("unseen-oldest", 0))
    for index in range(1, MAX_UNRESOLVED_ONE_SHOT_PER_CONTAINER):
        producer.publish(notice(f"seen-{index}", index))
        assert producer.archive(f"seen-{index}")
    producer.publish(notice("newest", 1000))
    # The newest pushes one out: an archived one goes, not the unseen oldest.
    assert "unseen-oldest" in producer.entries
    assert "seen-1" not in producer.entries
    assert "newest" in producer.entries
