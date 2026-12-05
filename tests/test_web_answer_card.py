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


@pytest.mark.parametrize("unanswered", ["", "  "])
def test_combined_partial_answers_keep_trailing_markdown(unanswered):
    entry = rendered(f"Q1: {unanswered}\nQ12: a\n\nPlease **proceed** carefully.")
    assert entry.answers is not None
    assert [(a.number, a.value) for a in entry.answers] == [("1", "(no answer)"), ("12", "a")]
    assert "<strong>proceed</strong>" in entry.html
    assert "Q12:" not in entry.html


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


@pytest.mark.parametrize("text", ["Hello\nQ1: a", "Q1 a", "Q1: a\nextra text"])
def test_other_messages_stay_normal(text):
    assert rendered(text).answers is None


def test_pasted_wrapper_never_reaches_html_and_body_is_split_off():
    entry = rendered('<pasted_content id="a123">\nline one\nline two\n</pasted_content id="a123">')
    assert "pasted_content" not in entry.html
    assert entry.html == ""
    assert len(entry.pasted) == 1
    assert "line one" in entry.pasted[0]
    assert "pasted_content" not in entry.pasted[0]
    assert entry.answers is None


def test_bracketed_paste_is_split_off():
    entry = rendered("\x1b[200~first\nsecond\x1b[201~")
    assert "\x1b" not in entry.html
    assert entry.html == ""
    assert "second" in entry.pasted[0]


def test_mixed_message_keeps_typed_text_and_pastes_separately():
    entry = rendered(
        'Please look at this:\n<pasted_content id="ab12">\nTraceback here\n'
        '</pasted_content id="ab12">\nthanks'
    )
    assert "Please look at this" in entry.html
    assert "thanks" in entry.html
    assert "Traceback" not in entry.html
    assert "pasted_content" not in entry.html
    assert len(entry.pasted) == 1
    assert "Traceback here" in entry.pasted[0]


def test_two_pastes_and_stray_tag():
    entry = rendered(
        '<pasted_content id="a1">\none\n</pasted_content id="a1"> and '
        '<pasted_content id="b2">\ntwo\n</pasted_content id="b2"> <pasted_content id="zz">'
    )
    assert len(entry.pasted) == 2
    assert "pasted_content" not in entry.html
    assert "zz" not in entry.html  # the stray tag is dropped, not shown as text
    assert "&lt;" not in entry.html


def test_answer_shaped_paste_keeps_answers_and_hides_the_tag():
    entry = rendered('<pasted_content id="a123">\nQ1: a\n</pasted_content id="a123">')
    assert entry.answers[0].value == "a"
    assert "pasted_content" not in entry.html


def test_plain_message_has_no_pasted_blocks():
    entry = rendered("just text")
    assert entry.pasted is None
    assert "just text" in entry.html
