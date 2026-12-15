"""Command questions at the browser socket seam."""

from fastapi.testclient import TestClient

from jailbee.config.models_remote import RemoteWebConfig
from jailbee.db import get_engine
from jailbee.prompt_channel import Prompt
from jailbee.state_service.protocol import ActionEntry, ActionQuestion, ActionQuestionResolved
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from tests.test_web_actions import receive, send
from tests.web_fakes import FakeSourceFactory, enabled_items, snapshot


def test_questions_answers_later_and_resolution_fanout():
    from jailbee.web.protocol import decode_client

    decode_client('{"type":"answer_question","entry_id":123,"question_id":7,"disposition":"later"}')
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        action_policy=RemoteWebConfig(commands={"mode": "full"}),
    )
    with (
        TestClient(create_app(deps)) as client,
        client.websocket_connect("/api/ws") as one,
        client.websocket_connect("/api/ws") as two,
    ):
        token = client.post(
            "/api/auth", json={"method": "pin", "pin": deps.pin.current, "device_name": "Phone"}
        ).json()["token"]
        for ws in (one, two):
            send(ws, "auth", token=token)
            receive(ws, "hello")
            receive(ws, "action_state")
            receive(ws, "action_questions")
        entry = ActionEntry(
            123,
            ["rename", "alpha-one"],
            "/repos/alpha",
            "alpha-one",
            "Phone",
            "web",
            "/repos/alpha",
            "alpha",
        )
        factory.only.entries[123] = entry
        factory.only.questions[123] = ActionQuestion(
            123, 7, Prompt(7, "secret", "Token?"), False, "Answer locally"
        )
        factory.only.push(snapshot("alpha-one", seq=2))
        for ws in (one, two):
            question = receive(ws, "action_questions")["questions"][0]
            assert question["can_answer"] is False
            assert question["reason"] == "Answer locally"
            assert question["show_now"] is False
        send(
            one,
            "answer_question",
            entry_id=123,
            question_id=7,
            disposition="answer",
            value="never-log-this",
        )
        assert receive(one, "question_refused")["reason"] == "Answer locally"
        assert factory.only.answers == []
        factory.only.questions[123] = ActionQuestion(123, 7, Prompt(7, "secret", "Token?"))
        factory.only.push(snapshot("alpha-one", seq=3))
        receive(one, "action_questions")
        receive(two, "action_questions")
        send(one, "answer_question", entry_id=123, question_id=7, disposition="later")
        # A roundtrip after Later proves it leaves the command waiting.
        send(one, "get_action_menus")
        receive(one, "action_menus")
        assert factory.only.answers == []
        send(
            two,
            "answer_question",
            entry_id=123,
            question_id=7,
            disposition="answer",
            value="never-log-this",
        )
        send(two, "get_action_menus")
        receive(two, "action_menus")
        assert factory.only.answers == [(123, 7, "never-log-this")]
        factory.only.questions.clear()
        factory.only.resolutions.append(ActionQuestionResolved(123, 7, "terminal"))
        factory.only.push(snapshot("alpha-one", seq=4))
        for ws in (one, two):
            assert receive(ws, "question_resolved")["question_id"] == 7
        factory.only.questions[123] = ActionQuestion(123, 8, Prompt(8, "confirm", "Destroy?"))
        factory.only.push(snapshot("alpha-one", seq=5))
        while not (questions := receive(one, "action_questions")["questions"]):
            pass
        assert questions[0]["question_id"] == 8
        send(one, "answer_question", entry_id=123, question_id=8, disposition="cancel")
        send(one, "get_action_menus")
        receive(one, "action_menus")
        assert factory.only.answers[-1] == (123, 8, None)
        from jailbee.web.auth_admin import recent_events

        rows = recent_events(deps.engine)
        assert {"question_later", "question_answer", "question_cancel", "action_refused"} <= {
            row.event for row in rows if row.device_name == "Phone"
        }
        assert "never-log-this" not in str(rows)


def test_questions_open_in_the_tab_that_started_or_answered_until_put_aside():
    factory = FakeSourceFactory(initial=snapshot("alpha-one"))
    deps = WebDeps(
        snapshot_source=factory,
        engine=get_engine(),
        pin=PinHolder(),
        auth_enabled=False,
        allow_unauthenticated_remote=True,
        action_policy=RemoteWebConfig(commands={"mode": "allowlist", "allow": ["restart"]}),
    )
    with (
        TestClient(create_app(deps)) as client,
        client.websocket_connect("/api/ws") as one,
        client.websocket_connect("/api/ws") as two,
    ):
        for ws in (one, two):
            send(ws, "auth", token="")
            receive(ws, "hello")
            receive(ws, "action_questions")
        send(one, "get_action_menus")
        menu = receive(one, "action_menus")
        send(
            one,
            "run_menu_item",
            request_id="run",
            item_id=enabled_items(menu["containers"]["alpha-one"])[1]["id"],
        )
        started = receive(one, "action_started")
        entry_id = started["entry_id"]
        factory.only.entries[entry_id] = ActionEntry(
            entry_id,
            ["restart", "alpha-one"],
            "/repos/alpha",
            "alpha-one",
            "Phone",
            "web",
            "/repos/alpha",
            "alpha",
            owner_id=factory.only.dashboard_id,
        )

        def ask(question_id):
            factory.only.questions[entry_id] = ActionQuestion(
                entry_id, question_id, Prompt(question_id, "text", "Options?")
            )
            factory.only.push(snapshot("alpha-one", seq=question_id + 1))

        ask(1)
        assert receive(one, "action_questions")["questions"][0]["show_now"] is True
        assert receive(two, "action_questions")["questions"][0]["show_now"] is False
        # Moving around the table (a menu opens and closes) keeps attention:
        # the next question of the action this tab started opens at once.
        send(one, "question_attention", suspended=False, on_top=True, overlay="other")
        send(one, "question_attention", suspended=False, on_top=True, overlay="none")
        send(one, "get_action_menus")
        receive(one, "action_menus")
        ask(2)
        assert receive(one, "action_questions")["questions"][0]["show_now"] is True
        assert receive(two, "action_questions")["questions"][0]["show_now"] is False
        # Later puts the action aside: its next question waits in the queue.
        send(one, "answer_question", entry_id=entry_id, question_id=2, disposition="later")
        send(one, "get_action_menus")
        receive(one, "action_menus")
        ask(3)
        assert receive(one, "action_questions")["questions"][0]["show_now"] is False
        assert receive(two, "action_questions")["questions"][0]["show_now"] is False
        # Answering from the queue makes an observer attend the follow-ups too.
        send(
            two,
            "answer_question",
            entry_id=entry_id,
            question_id=3,
            disposition="answer",
            value="ok",
        )
        send(two, "get_action_menus")
        receive(two, "action_menus")
        ask(4)
        assert receive(one, "action_questions")["questions"][0]["show_now"] is False
        assert receive(two, "action_questions")["questions"][0]["show_now"] is True
        # So does answering it again in the tab that put it aside.
        send(
            one,
            "answer_question",
            entry_id=entry_id,
            question_id=4,
            disposition="answer",
            value="ok",
        )
        send(one, "get_action_menus")
        receive(one, "action_menus")
        ask(5)
        assert receive(one, "action_questions")["questions"][0]["show_now"] is True
        assert receive(two, "action_questions")["questions"][0]["show_now"] is True
        send(two, "question_attention", suspended=True, on_top=True, overlay="none")
        send(two, "get_action_menus")
        receive(two, "action_menus")
        ask(6)
        assert receive(two, "action_questions")["questions"][0]["show_now"] is False
        send(two, "question_attention", suspended=False, on_top=True, overlay="other")
        send(two, "get_action_menus")
        receive(two, "action_menus")
        ask(7)
        assert receive(two, "action_questions")["questions"][0]["show_now"] is False
        send(two, "question_attention", suspended=False, on_top=False, overlay="none")
        send(two, "get_action_menus")
        receive(two, "action_menus")
        ask(8)
        assert receive(two, "action_questions")["questions"][0]["show_now"] is False
