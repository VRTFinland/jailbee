"""Read-view rendering: user headings as bold body text, tool-call descriptions."""

from __future__ import annotations

from jailbee.transcripts.base import AssistantText, ToolCall, UserMessage
from jailbee.web.protocol import RenderedAssistant, RenderedToolCall, RenderedUser
from jailbee.web.transcript_render import RenderCache, render_entries


def _user(text: str) -> RenderedUser:
    (rendered,) = render_entries([UserMessage(id="u1", timestamp=None, text=text)], RenderCache())
    assert isinstance(rendered, RenderedUser)
    return rendered


def test_a_heading_in_a_user_message_is_bold_body_text() -> None:
    html = _user("# Goal\n\nDo the thing\n\n### Notes\n\nmore").html
    assert "<h1" not in html and "<h3" not in html
    assert "<strong>Goal</strong>" in html
    assert "<strong>Notes</strong>" in html
    assert "<p>Do the thing</p>" in html


def test_user_heading_keeps_inline_markup_and_leaves_code_fences_alone() -> None:
    html = _user("## Fix `login` now\n\n```\n# not a heading\n```").html
    assert "<h2" not in html
    assert "<strong>Fix <code>login</code> now</strong>" in html
    assert "# not a heading" in html


def test_an_agent_heading_is_still_a_heading() -> None:
    (rendered,) = render_entries(
        [AssistantText(id="a1", timestamp=None, text="## Plan\n\nok", model=None)], RenderCache()
    )
    assert isinstance(rendered, RenderedAssistant)
    assert "<h2>Plan</h2>" in rendered.html


def _call(tool_input: dict[str, object], summary: str) -> RenderedToolCall:
    entry = ToolCall(
        id="c1",
        timestamp=None,
        call_id="toolu_1",
        name="Bash",
        summary=summary,
        input=tool_input,
        model=None,
    )
    (rendered,) = render_entries([entry], RenderCache())
    assert isinstance(rendered, RenderedToolCall)
    return rendered


def test_a_tool_call_with_a_description_carries_it_beside_the_summary() -> None:
    rendered = _call(
        {"command": "uv run pytest -q", "description": "Run the unit tests"},
        "Bash  uv run pytest -q",
    )
    assert rendered.description == "Run the unit tests"
    assert rendered.summary == "Bash  uv run pytest -q"


def test_a_tool_call_without_a_description_has_none() -> None:
    assert _call({"command": "ls"}, "Bash  ls").description is None


def test_a_blank_or_non_string_description_is_ignored() -> None:
    assert _call({"command": "ls", "description": "  "}, "Bash  ls").description is None
    assert _call({"command": "ls", "description": 3}, "Bash  ls").description is None
