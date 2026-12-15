import asyncio

from jailbee.dashboard.notifications import NotificationQueue
from jailbee.dashboard.questions import AnswerRegistry, QuestionRouter
from jailbee.prompt_channel import Prompt


def test_first_answer_wins_and_disconnect_cancels() -> None:
    async def exercise() -> None:
        registry = AnswerRegistry()
        answer = asyncio.get_running_loop().create_future()
        registry.register(1, answer)
        assert registry.resolve(1, "first")
        assert not registry.resolve(1, "second")
        assert await answer == "first"
        registry.finish(1)
        registry.disconnect(2)
        assert registry.disconnected(2)
        registry.finish(2)
        assert not registry.disconnected(2)

    asyncio.run(exercise())


def test_router_shows_questions_of_attended_actions_and_records_them() -> None:
    queue = NotificationQueue()
    started = queue.start("jailbee start", "one")
    observed = queue.start("jailbee start", "two")
    router = QuestionRouter(queue)
    router.dispatched([started])
    prompt = Prompt(1, "text", "Name?")
    assert router.arrived(started, prompt, on_top=True, overlay="none", suspended=False)
    assert queue.get(started).pending_question == prompt
    # Not started here: queued until answered here, then its follow-ups open.
    assert not router.arrived(observed, prompt, on_top=True, overlay="none", suspended=False)
    assert queue.get(observed).pending_question == prompt
    router.answered(observed)
    assert router.arrived(observed, prompt, on_top=True, overlay="none", suspended=False)
    # Later/Background here stops attending: the next question waits in the queue,
    # until one is answered here again.
    router.deferred(started)
    assert not router.arrived(started, prompt, on_top=True, overlay="none", suspended=False)
    router.answered(started)
    assert router.arrived(started, prompt, on_top=True, overlay="none", suspended=False)
    router.finished(started)
    assert not router.arrived(started, prompt, on_top=True, overlay="none", suspended=False)
