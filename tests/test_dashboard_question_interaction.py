"""Questions follow the action until the user moves on."""

import asyncio
from threading import Event

import pytest

from jailbee.dashboard import runner as drunner
from jailbee.dashboard.model import RepoGroup
from textual.widgets import Input

from jailbee.dashboard.tui import prompt_modals as pm
from jailbee.prompt_channel import Prompt
from tests.dashboard_fixtures import ci
from tests.dashboard_pilot import make_app


@pytest.mark.parametrize(
    "argv",
    [
        ["start", "alpha-a"],
        ["merge", "alpha-a"],
        ["git", "pull", "alpha-a"],
        ["pr", "push", "alpha-a"],
        ["git", "merge", "alpha-a"],
        ["git", "push", "alpha-a", "--merge"],
    ],
)
def test_question_opens_after_dispatch_without_interaction(mocker, tmp_path, argv):
    def run(argv, *, on_prompt, **kwargs):
        on_prompt(Prompt(1, "text", "Name?"))
        return drunner.RunResult(status=0)

    app = make_app(mocker, [RepoGroup("alpha", str(tmp_path), None, [ci("alpha-a", "alpha")])])
    app.session.client.action_runner = run
    app.threaded_actions = True

    async def scenario():
        async with app.run_test() as pilot:
            app.session.run_dashboard_command("alpha-a", "container", argv)
            async with asyncio.timeout(5):
                while not isinstance(app.screen, pm.TextModal):
                    await pilot.pause(0.01)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "argv",
    [
        ["start", "alpha-a"],
        ["merge", "alpha-a"],
        ["git", "pull", "alpha-a"],
        ["pr", "push", "alpha-a"],
        ["git", "merge", "alpha-a"],
        ["git", "push", "alpha-a", "--merge"],
    ],
)
def test_key_after_dispatch_defers_question(mocker, tmp_path, argv):
    release = Event()

    def run(argv, *, on_prompt, **kwargs):
        assert release.wait(5)
        on_prompt(Prompt(1, "text", "Name?"))
        return drunner.RunResult(status=0)

    app = make_app(mocker, [RepoGroup("alpha", str(tmp_path), None, [ci("alpha-a", "alpha")])])
    app.session.client.action_runner = run
    app.threaded_actions = True

    async def scenario():
        async with app.run_test() as pilot:
            try:
                app.session.run_dashboard_command("alpha-a", "container", argv)
                await pilot.press("down")
                release.set()
                async with asyncio.timeout(5):
                    while not any(e.pending_question for e in app.session.queue):
                        await pilot.pause(0.01)
                assert len(app.screen_stack) == 1
            finally:
                release.set()

    asyncio.run(scenario())


def test_outbox_publication_question_opens_over_origin(mocker, tmp_path):
    from jailbee.dashboard.outbox import OutboxState
    from jailbee.dashboard.tui.outbox_wiring import SessionOutboxRunner
    from tests.test_dashboard_outbox import _proposal, _state

    ready = Event()
    release = Event()

    def run(argv, *, on_prompt, **kwargs):
        ready.set()
        assert release.wait(5)
        on_prompt(Prompt(1, "confirm", "Publish 1 pending actions?", default=False))
        return drunner.RunResult(status=0)

    app = make_app(mocker, [RepoGroup("alpha", str(tmp_path), None, [ci("alpha-a", "alpha")])])
    app.session.client.action_runner = run
    app.threaded_actions = True

    async def scenario():
        async with app.run_test() as pilot:
            app.session.outbox = object()
            app.session.overlay = _state(_proposal(), scope_name="alpha-a")
            SessionOutboxRunner(app.session, "alpha-a").publish(
                ["outbox", "apply", "alpha-a", "pr/a.json"], lambda result: None
            )
            assert await asyncio.to_thread(ready.wait, 5)
            release.set()
            for _ in range(100):
                await pilot.pause(0.01)
                if app.modal_open or any(e.pending_question for e in app.session.queue):
                    break
            assert isinstance(app.screen, pm.ConfirmModal)
            assert isinstance(app.session.overlay, OutboxState)
            await pilot.press("escape")

    asyncio.run(scenario())


@pytest.mark.parametrize("user_moves_on", [False, True])
def test_followup_opens_only_without_interaction_after_answer(mocker, tmp_path, user_moves_on):
    release = Event()
    first_answered = Event()
    release_followup = Event()
    answers = []

    def run(argv, *, on_prompt, **kwargs):
        assert release.wait(5)
        answers.append(on_prompt(Prompt(1, "text", "First?")))
        first_answered.set()
        assert release_followup.wait(5)
        answers.append(on_prompt(Prompt(2, "text", "Second?")))
        return drunner.RunResult(status=0)

    app = make_app(mocker, [RepoGroup("alpha", str(tmp_path), None, [ci("alpha-a", "alpha")])])
    app.session.client.action_runner = run
    app.threaded_actions = True

    async def scenario():
        async with app.run_test() as pilot:
            try:
                app.session.run_dashboard_command("alpha-a", "container", ["start", "alpha-a"])
                app._timer_tick()
                release.set()
                async with asyncio.timeout(5):
                    while not isinstance(app.screen, pm.TextModal):
                        await pilot.pause(0.01)
                await pilot.pause()
                assert isinstance(app.focused, Input), "wait for the mounted answer field"
                await pilot.press("a", "enter")
                assert await asyncio.to_thread(first_answered.wait, 5)
                assert not app.modal_open
                if user_moves_on:
                    await pilot.press("down")
                else:
                    app._timer_tick()
                release_followup.set()
                async with asyncio.timeout(5):
                    while not any(
                        e.pending_question and e.pending_question.question == "Second?"
                        for e in app.session.queue
                    ):
                        await pilot.pause(0.01)
                if user_moves_on:
                    assert not app.modal_open
                    await pilot.press("Q", "enter")
                async with asyncio.timeout(5):
                    while not isinstance(app.screen, pm.TextModal):
                        await pilot.pause(0.01)
                await pilot.pause()
                assert isinstance(app.focused, Input), "wait for the mounted answer field"
                assert app.screen.prompt.question == "Second?"
                await pilot.press("b", "enter")
                async with asyncio.timeout(5):
                    while len(answers) < 2:
                        await pilot.pause(0.01)
                assert answers == ["a", "b"]
            finally:
                release.set()
                release_followup.set()

    asyncio.run(scenario())


@pytest.mark.parametrize("relay_before_handoff", [False, True])
def test_question_arriving_during_blocking_handoff_opens_queue_not_modal(
    mocker, tmp_path, relay_before_handoff
):
    release = Event()
    arriving = Event()
    ready = Event()
    answers = []

    def run(argv, *, on_prompt, **kwargs):
        ready.set()
        assert release.wait(5)
        answers.append(on_prompt(Prompt(1, "text", "Name?")))
        return drunner.RunResult(status=0)

    app = make_app(mocker, [RepoGroup("alpha", str(tmp_path), None, [ci("alpha-a", "alpha")])])
    app.session.client.action_runner = run
    app.threaded_actions = True

    call_from_thread = app.call_from_thread

    resume_relay = Event()

    def relay(*args, **kwargs):
        if relay_before_handoff or app.session.handed_off:
            arriving.set()
            if relay_before_handoff:
                assert resume_relay.wait(5)
        return call_from_thread(*args, **kwargs)

    mocker.patch.object(app, "call_from_thread", side_effect=relay)

    def terminal_command():
        release.set()
        assert arriving.wait(5)
        resume_relay.set()
        return 0

    async def scenario():
        async with app.run_test() as pilot:
            try:
                app.session.run_dashboard_command("alpha-a", "container", ["start", "alpha-a"])
                assert await asyncio.to_thread(ready.wait, 5)
                if relay_before_handoff:
                    release.set()
                    # Keep the UI thread blocked until the hand-off starts: the
                    # shared snapshot is already visible before the relay runs.
                    assert arriving.wait(5)
                assert app.hand_off(terminal_command) == 0
                async with asyncio.timeout(5):
                    while not any(e.pending_question for e in app.session.queue):
                        await pilot.pause(0.01)
                assert not app.modal_open
                assert app.session.overlay is not None
                assert app.session.overlay.purpose == "queue"
                await pilot.press("enter")
                async with asyncio.timeout(5):
                    while not isinstance(app.screen, pm.TextModal):
                        await pilot.pause(0.01)
                await pilot.press("x", "enter")
                async with asyncio.timeout(5):
                    while not answers:
                        await pilot.pause(0.01)
                assert answers == ["x"]
            finally:
                release.set()
                app.exit()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, True),
        ({"dispatch_interaction": None}, False),
        ({"dispatch_interaction": 6}, False),
        ({"interaction": 8}, False),
        ({"dispatch_interaction": 6, "answer_interaction": 7}, True),
        ({"dispatch_interaction": None, "answer_interaction": 6}, False),
        ({"overlay": "queue"}, True),
        ({"overlay": "other"}, False),
        ({"on_top": False}, False),
        ({"suspended": True}, False),
        ({"interaction": 0, "dispatch_interaction": 0}, True),
        (
            {
                "origin_surface": "outbox:1",
                "top_surface": "outbox:1",
                "overlay": "other",
                "interaction": 9,
            },
            True,
        ),
        ({"origin_surface": "outbox:1", "top_surface": "outbox:2", "overlay": "other"}, False),
        ({"origin_surface": "outbox:1", "top_surface": "outbox:1", "suspended": True}, False),
        ({"origin_surface": None, "top_surface": "outbox:1", "dispatch_interaction": None}, False),
    ],
)
def test_routing_uses_visibility_suspension_and_interaction_epochs(changes, expected):
    from jailbee.dashboard.notifications import should_show_question

    inputs = dict(
        on_top=True,
        overlay="none",
        dispatch_interaction=7,
        answer_interaction=None,
        interaction=7,
        suspended=False,
    )
    assert should_show_question(**(inputs | changes)) is expected


def test_click_on_dashboard_disarms_action(mocker, tmp_path):
    release = Event()

    def run(argv, *, on_prompt, **kwargs):
        assert release.wait(5)
        on_prompt(Prompt(1, "text", "Name?"))
        return drunner.RunResult(status=0)

    app = make_app(mocker, [RepoGroup("alpha", str(tmp_path), None, [ci("alpha-a", "alpha")])])
    app.session.client.action_runner = run
    app.threaded_actions = True

    async def scenario():
        async with app.run_test() as pilot:
            try:
                app.session.run_dashboard_command("alpha-a", "container", ["start", "alpha-a"])
                await pilot.click("#frame", offset=(2, 2))
                release.set()
                async with asyncio.timeout(5):
                    while not any(e.pending_question for e in app.session.queue):
                        await pilot.pause(0.01)
                assert not app.modal_open
            finally:
                release.set()

    asyncio.run(scenario())
