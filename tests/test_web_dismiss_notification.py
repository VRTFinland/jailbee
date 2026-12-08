"""The web X forwards a dismissal to the state service's dismiss model (#239)."""

from __future__ import annotations

from dataclasses import replace

from fastapi.testclient import TestClient

from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.state_service.protocol import ActionEntry, UserNotification
from jailbee.web.app import create_app
from tests.test_web_light_messages import deps, promptly, send, until
from tests.web_fakes import START, FakeSourceFactory, snapshot

QUESTION = '["command_question","9","1"]'


def notice(key: str, kind: str, prefix: str = "alpha") -> UserNotification:
    return UserNotification(
        key=key,
        type=kind,  # type: ignore[arg-type]  # test data names a literal notice type
        container=f"{prefix}-one",
        session=None,
        title="Merge?",
        body=None,
        created_at=START,
        prefix=prefix,
    )


def failed_entry(entry_id: int, prefix: str = "alpha") -> ActionEntry:
    return ActionEntry(
        entry_id,
        ["fork", f"{prefix}-one"],
        f"/repos/{prefix}",
        f"{prefix}-one",
        "Desktop",
        "web",
        f"/repos/{prefix}",
        prefix,
        finished=True,
        state="failed",
    )


def connect(factory: FakeSourceFactory, excluded: frozenset[str] | None = None):
    web = deps(factory)
    if excluded is not None:
        web = replace(web, repo_scope=RemoteRepoScope(excluded))
    return TestClient(create_app(web))


def test_a_question_is_archived_through_the_service_and_stays_pending():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"), notification_generation=1)
    with connect(factory) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        until(ws, "hello")
        factory.only.user_notifications[QUESTION] = notice(QUESTION, "questions")
        send(ws, "dismiss_notification", request_id="x", key=QUESTION)
        reply = promptly(ws, "resolve_result")
        assert reply == {**reply, "request_id": "x", "removed": [QUESTION], "refused": {}}
        stored = factory.only.user_notifications[QUESTION]
        assert stored.archived is True
        assert stored.resolved is False


def test_a_failed_entry_without_a_notice_is_acknowledged_by_its_action_key():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"), notification_generation=1)
    with connect(factory) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        until(ws, "hello")
        factory.only.entries[4] = failed_entry(4)
        send(ws, "dismiss_notification", request_id="x", key='["action","4"]')
        reply = promptly(ws, "resolve_result")
        assert reply["removed"] == ['["action","4"]']
        assert factory.only.dismissed_notices == ['["action","4"]']


def test_out_of_scope_or_unknown_keys_are_refused_without_reaching_the_service():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"), notification_generation=1)
    with (
        connect(factory, frozenset({"other"})) as client,
        client.websocket_connect("/api/ws") as ws,
    ):
        send(ws, "auth", token="")
        until(ws, "hello")
        hidden = '["command_question","5","1"]'
        factory.only.user_notifications[hidden] = notice(hidden, "questions", prefix="other")
        factory.only.entries[6] = failed_entry(6, prefix="other")
        for key in (hidden, '["action","6"]', "missing", '["action","77"]'):
            send(ws, "dismiss_notification", request_id=key, key=key)
            reply = promptly(ws, "resolve_result")
            assert reply["request_id"] == key
            assert reply["removed"] == []
            assert set(reply["refused"]) == {key}
        assert factory.only.dismissed_notices == []
        assert factory.only.user_notifications[hidden].archived is False


def test_a_service_failure_is_refused_with_a_retry_reason(mocker):
    factory = FakeSourceFactory(initial=snapshot("alpha-one"), notification_generation=1)
    with connect(factory) as client, client.websocket_connect("/api/ws") as ws:
        send(ws, "auth", token="")
        until(ws, "hello")
        factory.only.user_notifications[QUESTION] = notice(QUESTION, "questions")
        mocker.patch.object(factory.only, "dismiss_notification", side_effect=OSError("gone"))
        send(ws, "dismiss_notification", request_id="x", key=QUESTION)
        reply = promptly(ws, "resolve_result")
        assert reply["refused"] == {QUESTION: "Dismissal unavailable; retry"}
        mocker.patch.object(factory.only, "dismiss_notification", return_value=False)
        send(ws, "dismiss_notification", request_id="y", key=QUESTION)
        assert promptly(ws, "resolve_result")["refused"] == {
            QUESTION: "Notice already dismissed or unavailable"
        }
