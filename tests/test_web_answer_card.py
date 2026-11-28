"""Answer messages are recognized at the rendered transcript boundary."""

import json
from pathlib import Path

import pytest

from jailbee.transcripts.base import UserMessage
from jailbee.web.transcript_render import RenderCache, render_entries

FIXTURE = Path(__file__).parent / "fixtures" / "answer_message.json"


def rendered(text: str):
    return render_entries([UserMessage(id="u", timestamp=None, text=text)], RenderCache())[0]


def test_browser_answers_are_recognized():
    fixture = json.loads(FIXTURE.read_text())
    entry = rendered(fixture["message"])
    assert [a.model_dump() for a in entry.answers] == fixture["answers"]


def test_source_qualified_duplicate_questions_are_preserved():
    entry = rendered("Q12 (earlier message 1): b – revised\nQ12 (latest message): a – new")  # noqa: RUF001
    assert [(a.number, a.source, a.value, a.note) for a in entry.answers] == [
        ("12", "earlier message 1", "b", "revised"),
        ("12", "latest message", "a", "new"),
    ]


def test_pasted_answers_are_recognized_only_with_matching_wrapper():
    entry = rendered('<pasted_content id="a123">\nQ1: a\n</pasted_content id="a123">')
    assert entry.answers[0].value == "a"
    assert (
        rendered('<pasted_content id="a123">\nQ1: a\n</pasted_content id="b456">').answers is None
    )
    assert (
        rendered('extra\n<pasted_content id="a123">\nQ1: a\n</pasted_content id="a123">').answers
        is None
    )


@pytest.mark.parametrize("text", ["Hello\nQ1: a", "Q1 a", "Q1: a\nextra text", "Q1: "])
def test_other_messages_stay_normal(text):
    assert rendered(text).answers is None
