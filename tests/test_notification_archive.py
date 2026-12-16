"""The dismiss model (#239): dismissing puts a notification away without destroying work.

Questions and waiting agents are archived: still pending and answerable, no
longer attention. Failures are acknowledged. The state is the state service's,
shared by every client.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime

import pytest

from jailbee.state_service.client import StateClient
from jailbee.state_service.notifications import NotificationProducer
from jailbee.state_service.protocol import ActionEntry, RunAction, UserNotification
from tests.load_env import scaled
from tests.test_state_client import _until
from tests.test_state_server import FakeGatherer, Running, reap_servers  # noqa: F401
from tests.test_user_notifications import QUESTION, Gathered

NOW = datetime.now(UTC)


def _notice(key, type_, session=None):
    return UserNotification(key, type_, "alpha-one", session, f"{key} title", None, NOW)


def _client(name, **kw):
    client = StateClient(
        None, dashboard_id=name, version="v1", spawn=lambda: None, backoff=(0.05,), **kw
    )
    client.start()
    client.wait_first_snapshot(scaled(3))
    return client


@pytest.fixture
def service(runtime_dir):
    from jailbee.state_service import paths

    paths.ensure_runtime_dir()
    return paths.socket_path()


def _questions(producer):
    return {key: e for key, e in producer.entries.items() if e.type == "questions"}


def _waiting(producer):
    return {key: e for key, e in producer.entries.items() if e.type == "waiting"}


def _state(entry):
    return (entry.archived, entry.resolved)


def test_an_archived_question_set_stays_pending_and_archived_across_gathers():
    producer, gathered = NotificationProducer(), Gathered()
    gathered.push("idle", **QUESTION)
    producer.observe(gathered.take())
    [key] = _questions(producer)
    assert producer.archive(key)
    assert _state(_questions(producer)[key]) == (True, False)
    # The same question set is gathered again: still pending, still archived.
    gathered.push("idle", **QUESTION)
    producer.observe(gathered.take())
    assert _state(_questions(producer)[key]) == (True, False)
    # Archiving twice changes nothing.
    assert producer.archive(key) is False


def test_a_new_question_set_of_an_archived_session_is_active():
    producer, gathered = NotificationProducer(), Gathered()
    gathered.push("idle", **QUESTION)
    producer.observe(gathered.take())
    [old] = _questions(producer)
    producer.archive(old)
    gathered.push(
        "idle", question_source="message-2", question_title="Continue?", questions_known=True
    )
    producer.observe(gathered.take())
    [new] = [k for k, e in _questions(producer).items() if not e.resolved]
    assert new != old
    assert _questions(producer)[new].archived is False


def test_an_archived_waiting_notice_stays_archived_for_its_episode_only():
    producer, gathered = NotificationProducer(), Gathered()
    gathered.push("waiting")
    producer.observe(gathered.take())
    [key] = _waiting(producer)
    assert producer.archive(key)
    gathered.push("waiting", latest_task="still waiting")
    producer.observe(gathered.take())
    assert _state(_waiting(producer)[key]) == (True, False)
    # The session works, then waits again: a new episode, active.
    gathered.push("busy")
    producer.observe(gathered.take())
    gathered.push("waiting")
    producer.observe(gathered.take())
    assert _state(_waiting(producer)[key]) == (False, False)


def test_a_resolved_or_unknown_notice_cannot_be_archived():
    producer, gathered = NotificationProducer(), Gathered()
    gathered.push("waiting")
    producer.observe(gathered.take())
    [key] = _waiting(producer)
    producer.resolve(key)
    assert producer.archive(key) is False
    assert producer.archive("missing") is False


# --- through the state service, shared by every client ------------------------


@pytest.mark.parametrize(
    ("type_", "session", "archived", "resolved"),
    [
        # Pending questions and waiting agents: archived, not answered.
        ("questions", "session-1", True, False),
        # Messages and one-shot notices are archived too: kept in the archive,
        # not resolved away. An action notice without its entry is one of them.
        ("action_failed", None, True, False),
        ("action_succeeded", None, True, False),
        ("agent", "session-1", True, False),
        ("child", None, True, False),
    ],
)
def test_dismissing_a_notice_has_its_kinds_outcome_for_every_client(
    service, type_, session, archived, resolved
):
    running = Running(FakeGatherer(), service)
    running.server.notifications.entries["notice"] = _notice("notice", type_, session)
    one, two = _client("one"), _client("two")
    try:
        _until(lambda: "notice" in two.notifications())
        assert one.dismiss_notification("notice") is True
        _until(lambda: two.notifications()["notice"] != _notice("notice", type_, session))
        shared = two.notifications()["notice"]
        assert (shared.archived, shared.resolved) == (archived, resolved)
        # A second dismissal has nothing left to do.
        assert one.dismiss_notification("notice") is False
    finally:
        one.close()
        two.close()


def test_a_waiting_agent_dismissed_stays_archived_while_it_waits(service):
    # A gathered session: the gather keeps the waiting notice alive.
    gathered = Gathered()
    Running(gathered, service)
    gathered.push("waiting")
    one = _client("one")
    gathered.push("waiting")
    two = _client("two")
    try:
        _until(lambda: bool(two.notifications()))
        [key] = two.notifications()
        assert one.dismiss_notification(key) is True
        _until(lambda: two.notifications()[key].archived)
        gathered.push("waiting", latest_task="Approve deployment")
        _until(lambda: two.notifications()[key].body == "Approve deployment")
        assert (two.notifications()[key].archived, two.notifications()[key].resolved) == (
            True,
            False,
        )
    finally:
        one.close()
        two.close()


def test_a_dashboard_cannot_dismiss_outside_its_scope(service):
    from dataclasses import replace

    from jailbee.state_service.action_notifications import action_key

    running = Running(FakeGatherer(), service)
    running.server.notifications.entries["ask"] = replace(
        _notice("ask", "questions", "session-1"), prefix="alpha"
    )
    running.server._actions[5] = ActionEntry(
        5, ["merge"], "/", "alpha", "dashboard", "none", "/", "alpha", state="failed", finished=True
    )
    outsider = _client("outside", excluded_prefixes=("alpha",))
    try:
        assert outsider.dismiss_notification("ask") is False
        assert outsider.dismiss_notification(action_key(5)) is False
        held = running.server.notifications.entries
        assert held["ask"].archived is False
        assert action_key(5) not in held
    finally:
        outsider.close()


def test_dismissing_a_missing_notice_is_refused(service):
    Running(FakeGatherer(), service)
    client = _client("one")
    try:
        assert client.dismiss_notification("missing") is False
    finally:
        client.close()


def test_dismissing_an_unnoticed_failure_acknowledges_it_and_keeps_the_entry(service):
    from jailbee.state_service.action_notifications import action_key

    running = Running(FakeGatherer(), service)
    # A stopped command finishes interrupted, without a failure notice of its own.
    running.server._actions[5] = ActionEntry(
        5, ["merge"], "/", "alpha", "dashboard", "none", "", "", state="interrupted", finished=True
    )
    one, two = _client("one"), _client("two")
    try:
        _until(lambda: 5 in two.action_entries())
        assert one.dismiss_notification(action_key(5)) is True
        _until(lambda: action_key(5) in two.notifications())
        notice = two.notifications()[action_key(5)]
        assert (notice.type, notice.resolved) == ("action_failed", True)
        assert 5 in two.action_entries()
    finally:
        one.close()
        two.close()


@pytest.mark.parametrize("retention", ["age", "resolved-count", "failure-count"])
def test_dismissed_failed_action_stays_acknowledged_after_restart(service, tmp_path, retention):
    from dataclasses import replace
    from datetime import timedelta

    from sqlalchemy import create_engine

    from jailbee.dashboard.notifications import archived_action_ids
    from jailbee.db import _ensure_schema
    from jailbee.db.actions import save as save_action
    from jailbee.db.notifications import load as load_notifications
    from jailbee.db.notifications import save as save_notifications
    from jailbee.state_service.action_notifications import action_key, action_notification
    from jailbee.state_service.notifications import MAX_FAILED_NOTICES, MAX_RESOLVED
    from tests.test_state_server import wait_until

    now = datetime.now(UTC)

    class TimedGatherer(FakeGatherer):
        def __init__(self, timestamp):
            super().__init__()
            self.timestamp = timestamp

        def tick(self, **kwargs):
            snapshot = super().tick(**kwargs)
            return replace(snapshot, gathered_at=self.timestamp) if snapshot is not None else None

    engine = create_engine(f"sqlite:///{tmp_path / 'state.db'}")
    _ensure_schema(engine)
    entry = ActionEntry(
        123,
        ["agent", "restart", "alpha-one"],
        str(tmp_path),
        "alpha-one",
        "web",
        "web",
        str(tmp_path),
        "alpha",
        error="Cannot safely recover this session's runner profile",
        status=1,
        finished=True,
        state="failed",
        finished_at=now,
    )
    key = action_key(entry.entry_id)
    save_action(engine, entry)
    save_notifications(engine, [action_notification(entry)])
    running = Running(TimedGatherer(now), service, engine=engine)
    client = _client("one")
    try:
        _until(lambda: key in client.notifications())
        assert entry.entry_id in client.action_entries()
        assert not client.notifications()[key].resolved
        assert client.dismiss_notification(key) is True
        assert client.notifications()[key].resolved
    finally:
        client.close()
        running.server._stopping = True
        running.thread.join(5)
        assert not running.thread.is_alive()

    later = now + timedelta(days=8 if retention == "age" else 0, seconds=1)
    if retention != "age":
        resolved = retention == "resolved-count"
        count = MAX_RESOLVED if resolved else MAX_FAILED_NOTICES
        save_notifications(
            engine,
            load_notifications(engine)
            + [
                replace(
                    action_notification(entry),
                    key=f"message-{index}" if resolved else action_key(1000 + index),
                    type="agent" if resolved else "action_failed",
                    created_at=later,
                    resolved=resolved,
                )
                for index in range(count)
            ],
        )

    Running(TimedGatherer(later), service, engine=engine)
    client = _client("two")
    try:
        wait_until(lambda: client.notification_connection() is not None, "notice replay")
        wait_until(lambda: client.latest() is not None, "retention gather")
        assert client.latest().gathered_at == later
        assert client.action_entries()[entry.entry_id].error == entry.error
        assert entry.entry_id in archived_action_ids(client.notifications().values()).acknowledged
    finally:
        client.close()


def test_a_running_action_without_a_notice_is_not_acknowledged(service):
    from jailbee.state_service.action_notifications import action_key

    running = Running(FakeGatherer(), service)
    running.server._actions[5] = ActionEntry(
        5, ["merge"], "/", "alpha", "dashboard", "none", "", "", state="running"
    )
    client = _client("one")
    try:
        _until(lambda: 5 in client.action_entries())
        assert client.dismiss_notification(action_key(5)) is False
        assert action_key(5) not in client.notifications()
    finally:
        client.close()


@pytest.mark.parametrize(
    ("state", "cancelled", "title"),
    [
        ("done", False, "Action succeeded: merge"),
        ("cancelled", True, "Action cancelled: merge"),
        # A cancelled command whose run reported an error.
        ("failed", True, "Action cancelled: merge"),
    ],
)
def test_dismissing_finished_work_without_a_notice_archives_it_and_keeps_the_entry(
    service, state, cancelled, title
):
    """Done and cancelled work is acknowledged into the archive, not deleted:
    the entry stays (the archive's row) and a resolved notice says so."""
    from jailbee.state_service.action_notifications import action_key

    running = Running(FakeGatherer(), service)
    # A cancelled command finishes without a notice of its own; a done one may
    # have lost its notice to the notice bounds.
    running.server._actions[6] = ActionEntry(
        6,
        ["merge"],
        "/",
        "alpha",
        "dashboard",
        "none",
        "",
        "",
        state=state,
        finished=True,
        cancelled=cancelled,
    )
    one, two = _client("one"), _client("two")
    try:
        _until(lambda: 6 in two.action_entries())
        assert one.dismiss_notification(action_key(6)) is True
        _until(lambda: action_key(6) in two.notifications())
        notice = two.notifications()[action_key(6)]
        assert (notice.resolved, notice.title) == (True, title)
        assert 6 in two.action_entries()
        # Already acknowledged: a second dismissal has nothing left to do.
        assert one.dismiss_notification(action_key(6)) is False
    finally:
        one.close()
        two.close()


def test_dismissing_a_finished_entry_s_own_notice_acknowledges_it(service):
    """A done entry with its completion notice: X resolves (acknowledges) the
    notice, which files the entry in the archive; nothing is deleted."""
    from dataclasses import replace

    from jailbee.state_service.action_notifications import action_key

    running = Running(FakeGatherer(), service)
    running.server._actions[7] = ActionEntry(
        7, ["merge"], "/", "alpha", "dashboard", "none", "", "", state="done", finished=True
    )
    running.server.notifications.entries[action_key(7)] = replace(
        _notice(action_key(7), "action_succeeded"), container="alpha"
    )
    client = _client("one")
    try:
        _until(lambda: 7 in client.action_entries())
        assert client.dismiss_notification(action_key(7)) is True
        _until(lambda: client.notifications()[action_key(7)].resolved)
        assert client.notifications()[action_key(7)].archived is False
        assert 7 in client.action_entries()
    finally:
        client.close()


def test_an_archived_command_question_stays_answerable_and_the_next_is_active(service):
    from jailbee.prompt_channel import CommandEnd, Prompt

    answers = []

    class Child:
        stdout = None

        def __init__(self, sock):
            def ask():
                command = CommandEnd(sock)
                answers.append(command.ask(lambda n: Prompt(n, "confirm", "Proceed?")))
                answers.append(command.ask(lambda n: Prompt(n, "confirm", "Really?")))
                command.close()

            self.thread = threading.Thread(target=ask)
            self.thread.start()

        def wait(self):
            self.thread.join(timeout=scaled(3))
            return 0

        def kill(self):
            pass

    Running(FakeGatherer(), service, action_spawn=lambda *a, **kw: Child(kw["prompt_sock"]))
    one, two = _client("one"), _client("two")
    try:
        one.run_action(RunAction(17, ["ls"], "/", "target", "one", "none", "/", "repo"))
        _until(lambda: 17 in two.action_questions())
        first = two.action_questions()[17]
        key = f'["command_question","17","{first.question_id}"]'
        _until(lambda: key in two.notifications())
        assert two.dismiss_notification(key) is True
        _until(lambda: one.notifications()[key].archived)
        assert one.notifications()[key].resolved is False
        # Archiving is not an answer: the command still waits for one.
        assert one.action_questions()[17] == first
        assert one.action_entries()[17].state == "awaiting"
        assert answers == []
        one.answer_action_question(17, first.question_id, True)
        _until(lambda: 17 in two.action_questions() and two.action_questions()[17] != first)
        second = two.action_questions()[17]
        newer = f'["command_question","17","{second.question_id}"]'
        _until(lambda: newer in two.notifications())
        assert (two.notifications()[newer].archived, two.notifications()[newer].resolved) == (
            False,
            False,
        )
        assert answers[0].value is True
        # The answered question's notice closed.
        assert two.notifications()[key].resolved
        one.answer_action_question(17, second.question_id, True)
        _until(lambda: len(answers) == 2)
    finally:
        one.close()
        two.close()
