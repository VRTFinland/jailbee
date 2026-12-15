"""Shared questions reach dashboards through the state-client interface."""

import asyncio
from dataclasses import replace
from threading import Event

import pytest

from jailbee.dashboard.model import RepoGroup
from jailbee.dashboard.runner import RunResult
from jailbee.dashboard.tui import prompt_modals as pm
from jailbee.prompt_channel import Prompt
from jailbee.state_service.protocol import ActionEntry, ActionQuestion, ActionQuestionResolved
from tests.dashboard_fixtures import ci
from tests.dashboard_pilot import make_app, pause_until


def test_refresh_after_pilot_teardown_is_safe(mocker, tmp_path):
    app = make_app(mocker, [RepoGroup("alpha", str(tmp_path), None, [])])

    async def scenario():
        async with app.run_test() as pilot:
            await pilot.pause()
            close_all = app._close_all

            async def close_then_refresh():
                await close_all()
                app._painted = None
                app.refresh_frame()

            app._close_all = close_then_refresh

    asyncio.run(scenario())


def test_incus_wrapper_blocks_bare_binary_even_with_custom_path(monkeypatch, tmp_path):
    from jailbee.incus import Incus

    binary = tmp_path / "incus"
    marker = tmp_path / "invoked"
    binary.write_text(f"#!/bin/sh\nprintf invoked > {marker}\n")
    binary.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(AssertionError, match=r"unmocked.*incus"):
        Incus().list_containers()
    assert not marker.exists()


def test_observer_sees_pending_question_and_resolution_closes_modal(mocker, tmp_path):
    app = make_app(mocker, [RepoGroup("alpha", str(tmp_path), None, [])])
    client = app.session.client
    client._action_entries[42] = ActionEntry(
        42,
        ["destroy", "alpha"],
        str(tmp_path),
        "alpha",
        "other",
        "none",
        str(tmp_path),
        "alpha",
    )
    client._action_questions[42] = ActionQuestion(42, 7, Prompt(1, "text", "Destroy?"))

    async def scenario():
        async with app.run_test() as pilot:
            app.refresh_frame()
            assert len(app.screen_stack) == 1
            assert app.session.queue.get(42).pending_question.question == "Destroy?"
            await pilot.press("Q", "enter")
            assert isinstance(app.screen, pm.TextModal)
            client._action_questions.clear()
            client._question_resolutions.append(ActionQuestionResolved(42, 7, "other"))
            app.refresh_frame()
            await pilot.pause()
            assert not isinstance(app.screen, pm.TextModal)
            assert "answered in another dashboard" in app.session.notice

    asyncio.run(scenario())


@pytest.mark.parametrize("verb", ["destroy", "merge"])
def test_origin_receives_service_question_and_answers_child(mocker, tmp_path, verb):
    app = make_app(mocker, [RepoGroup("alpha", str(tmp_path), None, [ci("alpha-a", "alpha")])])
    app.threaded_actions = True
    client = app.session.client
    answers = []
    finished = Event()

    def run(argv, *, on_prompt, **kwargs):
        answers.append(on_prompt(Prompt(1, "text", "Proceed?")))
        finished.set()
        return RunResult(status=0)

    client.action_runner = run

    async def scenario():
        async with app.run_test() as pilot:
            try:
                app.session.run_dashboard_command("alpha-a", "container", [verb, "alpha-a"])
                assert await pause_until(pilot, lambda: isinstance(app.screen, pm.TextModal)), (
                    "the question did not open at its origin"
                )
                assert client.action_questions()
                await pilot.pause()  # settle the modal's mount before sending answer keys
                from textual.widgets import Input

                assert isinstance(app.focused, Input)
                await pilot.press("y", "enter")
                assert await asyncio.to_thread(finished.wait, 5)
                assert answers == ["y"]
                assert client.action_requests[0].argv[:2] == [verb, "alpha-a"]
            finally:
                client.release_test_questions()

    asyncio.run(scenario())


def test_remote_question_is_read_only_without_abort(mocker, tmp_path):
    from textual.widgets import Button, Input

    app = make_app(mocker, [RepoGroup("alpha", str(tmp_path), None, [])])
    client = app.session.client
    client._action_entries[42] = ActionEntry(
        42,
        ["destroy", "alpha"],
        str(tmp_path),
        "alpha",
        "other",
        "none",
        str(tmp_path),
        "alpha",
    )
    client._action_questions[42] = ActionQuestion(
        42, 7, Prompt(1, "text", "Destroy?"), can_answer=False, reason="answer in a local dashboard"
    )

    async def scenario():
        async with app.run_test() as pilot:
            app.refresh_frame()
            await pilot.press("Q", "enter")
            assert "answer in a local dashboard" in str(
                app.screen.query_one("#readonly-hint").render()
            )
            assert not app.screen.query(Input)
            assert not app.screen.query("#abort-command")
            assert not any("Abort" in str(button.label) for button in app.screen.query(Button))
            client._action_questions.clear()
            client._question_resolutions.append(ActionQuestionResolved(42, 7, "other"))
            app.refresh_frame()
            await pilot.pause()
            assert not isinstance(app.screen, pm.ReadOnlyQuestion)

    asyncio.run(scenario())


@pytest.mark.parametrize("covered", [False, True])
def test_resolution_closes_only_the_matching_question(mocker, tmp_path, covered):
    app = make_app(mocker, [RepoGroup("alpha", str(tmp_path), None, [])])
    client = app.session.client
    client._action_entries[42] = ActionEntry(
        42,
        ["start", "alpha"],
        str(tmp_path),
        "alpha",
        "other",
        "none",
        str(tmp_path),
        "alpha",
    )
    client._action_questions[42] = ActionQuestion(42, 7, Prompt(1, "text", "First?"))

    async def scenario():
        async with app.run_test() as pilot:
            app.refresh_frame()
            await pilot.press("Q", "enter")
            assert isinstance(app.screen, pm.TextModal)
            if covered:
                app.show_output("Other", "Still open", failed=False)
                await pilot.pause()
                top = app.screen
            client._question_resolutions.append(ActionQuestionResolved(42, 7, "other"))
            client._action_questions[42] = ActionQuestion(42, 8, Prompt(2, "text", "Second?"))
            app.refresh_frame()
            await pilot.pause()
            if covered:
                assert app.screen is top
                assert len(app.screen_stack) == 2
                await pilot.press("escape")
            assert app.session.queue.get(42).pending_question.question == "Second?"
            app.show_question(42)
            await pilot.pause()
            assert isinstance(app.screen, pm.TextModal)
            assert app.screen.prompt.question == "Second?"
            assert "answered in another dashboard" in app.session.notice

    asyncio.run(scenario())


def test_disconnected_question_does_not_claim_answer_elsewhere(mocker, tmp_path):
    app = make_app(mocker, [RepoGroup("alpha", str(tmp_path), None, [])])
    client = app.session.client
    client._action_entries[42] = ActionEntry(
        42, ["start"], str(tmp_path), "alpha", "other", "none", str(tmp_path), "alpha"
    )
    client._action_questions[42] = ActionQuestion(42, 7, Prompt(1, "text", "First?"))

    async def scenario():
        async with app.run_test() as pilot:
            app.refresh_frame()
            await pilot.press("Q", "enter")
            client._action_questions.clear()
            client._question_resolutions.append(ActionQuestionResolved(42, 7, None))
            app.refresh_frame()
            await pilot.pause()
            assert "answered in another dashboard" not in (app.session.notice or "")

    asyncio.run(scenario())


def _pr_push_app(mocker, tmp_path):  # type: ignore[no-untyped-def]
    """A dashboard whose `pr push` asks one question through the shared-question path."""
    group = RepoGroup("alpha", str(tmp_path), None, [ci("alpha-a", "alpha")])
    app = make_app(mocker, [group])
    app.threaded_actions = True
    client = app.session.client
    register = client._register_action

    def owned(request):  # type: ignore[no-untyped-def]
        # The state service stamps a local dashboard's action with its own identity.
        entry = register(request)
        entry = replace(entry, owner_id=client.dashboard_id)
        client._action_entries[entry.entry_id] = entry
        return entry

    client._register_action = owned
    asked = Event()

    def run(argv, *, on_prompt, **kwargs):  # type: ignore[no-untyped-def]
        asked.set()
        on_prompt(Prompt(1, "confirm", "Push the branch?"))
        return RunResult(status=0)

    client.action_runner = run
    return app, group, asked


async def _await_shared_question(app, pilot, question=None):  # type: ignore[no-untyped-def]
    """Wait until the state client holds ``question`` (any, if None), then let
    the dashboard's refreshes route it, as its timer would."""
    client = app.session.client

    def held() -> bool:
        return any(
            question is None or q.prompt.question == question
            for q in client.action_questions().values()
        )

    assert await pause_until(pilot, held), f"question {question!r} never reached the client"
    for _ in range(5):
        app.refresh_frame()
        await pilot.pause(0.01)


async def _await_confirm(app, pilot) -> None:  # type: ignore[no-untyped-def]
    """Assert that a confirm question opens by itself as a modal."""
    assert await pause_until(pilot, lambda: isinstance(app.screen, pm.ConfirmModal), refresh=app), (
        "the question did not open as a modal"
    )


async def _await_answered(app, pilot) -> None:  # type: ignore[no-untyped-def]
    """Assert that the open question was answered (none remains pending)."""
    client = app.session.client
    assert await pause_until(pilot, lambda: not client.action_questions()), (
        "the question was not answered"
    )


@pytest.mark.parametrize("letter", [False, True], ids=["menu", "table-letter"])
def test_pr_push_from_the_table_opens_its_question_as_a_modal(mocker, tmp_path, letter):
    from tests.dashboard_pilot import container_menu_keys

    app, group, asked = _pr_push_app(mocker, tmp_path)
    client = app.session.client
    keys = ["j", "g", "P"] if letter else container_menu_keys(group, "pr push")

    async def scenario():
        async with app.run_test() as pilot:
            try:
                for key in keys:
                    await pilot.press(key)
                assert await asyncio.to_thread(asked.wait, 5)
                await _await_shared_question(app, pilot)
                assert client.action_requests[0].argv[:2] == ["pr", "push"]
                assert "Awaiting answer" not in (app.session.notice or "")
                assert isinstance(app.screen, pm.ConfirmModal)
            finally:
                client.release_test_questions()

    asyncio.run(scenario())


def test_pr_push_clicked_in_the_menu_opens_its_question_as_a_modal(mocker, tmp_path):
    from textual.widgets import OptionList

    from tests.dashboard_pilot import NATIVE_LIST, _option_target, container_menu_keys

    app, group, asked = _pr_push_app(mocker, tmp_path)
    client = app.session.client

    async def scenario():
        async with app.run_test(size=(120, 35)) as pilot:
            try:
                keys = container_menu_keys(group, "pr push")
                for key in keys[:-1]:
                    await pilot.press(key)
                    await pilot.pause()
                box = app.frame.native_box
                assert box is not None
                options = box.query_one(NATIVE_LIST, OptionList)
                index = next(
                    i
                    for i in range(options.option_count)
                    if "Create/update PR" in str(options.get_option_at_index(i).prompt)
                )
                widget, offset = _option_target(app, index)
                await pilot.click(widget, offset=offset)
                assert await asyncio.to_thread(asked.wait, 5)
                await _await_shared_question(app, pilot)
                assert client.action_requests[0].argv[:2] == ["pr", "push"]
                assert "Awaiting answer" not in (app.session.notice or "")
                assert isinstance(app.screen, pm.ConfirmModal)
            finally:
                client.release_test_questions()

    asyncio.run(scenario())


def test_pr_push_second_question_opens_as_a_modal(mocker, tmp_path):
    from tests.dashboard_pilot import container_menu_keys

    app, group, _asked = _pr_push_app(mocker, tmp_path)
    client = app.session.client
    answers = []
    second = Event()

    def run(argv, *, on_prompt, **kwargs):  # type: ignore[no-untyped-def]
        answers.append(on_prompt(Prompt(1, "confirm", "Use the AI description?")))
        second.set()
        answers.append(on_prompt(Prompt(2, "confirm", "Create the PR?")))
        return RunResult(status=0)

    client.action_runner = run

    async def scenario():
        async with app.run_test() as pilot:
            try:
                for key in container_menu_keys(group, "pr push"):
                    await pilot.press(key)
                await _await_confirm(app, pilot)
                await pilot.pause()
                await pilot.press("y")
                assert await asyncio.to_thread(second.wait, 5)
                await _await_shared_question(app, pilot, "Create the PR?")
                assert "Awaiting answer" not in (app.session.notice or "")
                assert isinstance(app.screen, pm.ConfirmModal)
            finally:
                client.release_test_questions()

    asyncio.run(scenario())


def test_pr_push_question_opens_after_input_during_its_preflight(mocker, tmp_path):
    """The user starts Create/update PR, moves the cursor while `pr push`
    pushes and drafts the description, then its question arrives."""
    from tests.dashboard_pilot import container_menu_keys

    app, group, _asked = _pr_push_app(mocker, tmp_path)
    client = app.session.client
    started = Event()
    preflight_done = Event()

    def run(argv, *, on_prompt, **kwargs):  # type: ignore[no-untyped-def]
        started.set()
        assert preflight_done.wait(5)
        on_prompt(Prompt(1, "confirm", "Use the AI-generated description?"))
        return RunResult(status=0)

    client.action_runner = run

    async def scenario():
        async with app.run_test() as pilot:
            try:
                for key in container_menu_keys(group, "pr push"):
                    await pilot.press(key)
                assert await asyncio.to_thread(started.wait, 5)
                await pilot.press("k")  # a look elsewhere while the push runs
                preflight_done.set()
                await _await_shared_question(app, pilot)
                assert "Awaiting answer" not in (app.session.notice or "")
                assert isinstance(app.screen, pm.ConfirmModal)
            finally:
                preflight_done.set()
                client.release_test_questions()

    asyncio.run(scenario())


def _guarded_pr_push_app(mocker, tmp_path):  # type: ignore[no-untyped-def]
    """A PR push app whose question key guard runs on an injected clock."""
    from jailbee.dashboard.notifications import QUESTION_KEY_GUARD_SECONDS

    app, group, _asked = _pr_push_app(mocker, tmp_path)
    now = [1000.0]
    app.question_key_guard_seconds = QUESTION_KEY_GUARD_SECONDS
    app.clock = lambda: now[0]
    return app, group, now


def test_auto_opened_question_ignores_keys_within_the_guard(mocker, tmp_path):
    from jailbee.dashboard.notifications import QUESTION_KEY_GUARD_SECONDS
    from tests.dashboard_pilot import container_menu_keys

    app, group, now = _guarded_pr_push_app(mocker, tmp_path)
    client = app.session.client

    async def scenario():
        async with app.run_test() as pilot:
            try:
                for key in container_menu_keys(group, "pr push"):
                    await pilot.press(key)
                await _await_confirm(app, pilot)
                await pilot.pause()
                modal = app.screen
                # A keystroke meant for the table: still within the guard.
                now[0] += QUESTION_KEY_GUARD_SECONDS - 0.01
                await pilot.press("y", "escape", "ctrl+c", "enter")
                await pilot.pause()
                assert app.screen is modal
                assert client.action_questions(), "no key answered the question"
                now[0] += 0.01
                await pilot.press("y")
                await _await_answered(app, pilot)
                assert app.screen is not modal
            finally:
                client.release_test_questions()

    asyncio.run(scenario())


def test_question_opened_from_the_queue_takes_keys_at_once(mocker, tmp_path):
    from jailbee.dashboard.notifications import QUESTION_KEY_GUARD_SECONDS
    from tests.dashboard_pilot import container_menu_keys

    app, group, now = _guarded_pr_push_app(mocker, tmp_path)
    client = app.session.client

    async def scenario():
        async with app.run_test() as pilot:
            try:
                for key in container_menu_keys(group, "pr push"):
                    await pilot.press(key)
                await _await_confirm(app, pilot)
                await pilot.pause()
                now[0] += QUESTION_KEY_GUARD_SECONDS
                await pilot.press("escape")  # Later: the question waits in the queue
                assert await pause_until(pilot, lambda: not app.modal_open), "Later kept the modal"
                assert client.action_questions()
                await pilot.press("Q", "enter")
                await _await_confirm(app, pilot)
                await pilot.pause()
                await pilot.press("y")  # the clock has not moved since it opened
                await _await_answered(app, pilot)
            finally:
                client.release_test_questions()

    asyncio.run(scenario())


def test_auto_opened_question_takes_clicks_within_the_guard(mocker, tmp_path):
    from textual.widgets import OptionList

    from tests.dashboard_pilot import container_menu_keys

    app, group, _now = _guarded_pr_push_app(mocker, tmp_path)
    client = app.session.client

    async def scenario():
        async with app.run_test() as pilot:
            try:
                for key in container_menu_keys(group, "pr push"):
                    await pilot.press(key)
                await _await_confirm(app, pilot)
                await pilot.pause()
                from textual.events import Click, MouseDown, MouseUp
                from textual.pilot import _get_mouse_message_arguments

                # As the driver sends them: through the app's own event handling
                # (`pilot.click` bypasses it), at "Yes", the second row.
                where = _get_mouse_message_arguments(
                    app.screen.query_one(OptionList), (2, 1), button=1
                )
                for event in (MouseDown, MouseUp, Click):
                    app.post_message(event(**where, **({"chain": 1} if event is Click else {})))
                    await pilot.pause()
                await _await_answered(app, pilot)
            finally:
                client.release_test_questions()

    asyncio.run(scenario())


def test_later_stops_auto_opening_the_actions_next_question(mocker, tmp_path):
    """Later on a question of an action started here: its next one waits in the queue."""
    from jailbee.dashboard.notifications import QUESTION_KEY_GUARD_SECONDS
    from tests.dashboard_pilot import container_menu_keys

    app, group, now = _guarded_pr_push_app(mocker, tmp_path)
    client = app.session.client
    second = Event()

    def run(argv, *, on_prompt, **kwargs):  # type: ignore[no-untyped-def]
        on_prompt(Prompt(1, "confirm", "Push the branch?"))
        second.set()
        on_prompt(Prompt(2, "confirm", "Create the PR?"))
        return RunResult(status=0)

    client.action_runner = run

    async def scenario():
        async with app.run_test() as pilot:
            try:
                for key in container_menu_keys(group, "pr push"):
                    await pilot.press(key)
                await _await_confirm(app, pilot)
                await pilot.pause()
                now[0] += QUESTION_KEY_GUARD_SECONDS
                await pilot.press("escape")  # Later
                assert await pause_until(pilot, lambda: not app.modal_open), "Later kept the modal"
                # Another dashboard answers the first question; the action asks again.
                (entry_id, first), *_ = client.action_questions().items()
                client.answer_action_question(entry_id, first.question_id, True)
                assert await asyncio.to_thread(second.wait, 5)
                await _await_shared_question(app, pilot, "Create the PR?")
                pending = app.session.queue.get(entry_id).pending_question
                assert pending is not None and pending.question == "Create the PR?"
                assert not app.modal_open, "the next question opened despite Later"
            finally:
                client.release_test_questions()

    asyncio.run(scenario())


def test_answering_an_observed_question_here_opens_its_follow_up(mocker, tmp_path):
    """A question of an action another dashboard started, answered here from the
    queue: its follow-up opens by itself, as in the web dashboard."""
    from textual.widgets import Input

    app = make_app(mocker, [RepoGroup("alpha", str(tmp_path), None, [])])
    client = app.session.client
    client._action_entries[42] = ActionEntry(
        42, ["start", "alpha"], str(tmp_path), "alpha", "other", "none", str(tmp_path), "alpha"
    )
    client._action_questions[42] = ActionQuestion(42, 7, Prompt(1, "text", "First?"))
    client._question_waiters[42] = (Event(), [])

    async def scenario():
        async with app.run_test() as pilot:
            app.refresh_frame()
            await pilot.pause()
            assert not app.modal_open, "a question of another dashboard's action opened by itself"
            await pilot.press("Q", "enter")
            assert isinstance(app.screen, pm.TextModal)
            await pilot.pause()
            assert isinstance(app.focused, Input)
            await pilot.press("a", "enter")
            assert await pause_until(pilot, lambda: 42 not in client.action_questions())
            client._action_questions[42] = ActionQuestion(42, 8, Prompt(2, "text", "Second?"))
            client._question_waiters[42] = (Event(), [])
            assert await pause_until(
                pilot, lambda: isinstance(app.screen, pm.TextModal), refresh=app
            ), "the follow-up of a question answered here did not open"
            assert app.screen.prompt.question == "Second?"

    asyncio.run(scenario())
