"""File edits in the transcript: a one-line summary with counts, a diff on expand.

Through `ClaudeSource` on a hand-written transcript (calls, results and unrelated
records interleaved), then `render_entries` / `entry_content`.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("markdown")

from jailbee.transcripts.base import ToolCall
from jailbee.transcripts.claude import ClaudeSource
from jailbee.web.protocol import RenderedToolCall
from jailbee.web.transcript_render import RenderCache, entry_content, render_entries

SESSION = "33333333-3333-4333-8333-333333333333"


def _record(n: int, kind: str, content: object, **extra: object) -> dict[str, object]:
    message: dict[str, object] = {"role": kind, "content": content}
    if kind == "assistant":
        message["model"] = "claude-opus-5-5"
    return {
        "uuid": f"r{n:07d}-0000-4000-8000-000000000000",
        "timestamp": f"2026-11-02T10:00:{n:02d}.000Z",
        "sessionId": SESSION,
        "type": kind,
        "message": message,
        **extra,
    }


def _call(n: int, call_id: str, name: str, tool_input: dict[str, object]) -> dict[str, object]:
    return _record(
        n, "assistant", [{"type": "tool_use", "id": call_id, "name": name, "input": tool_input}]
    )


def _result(n: int, call_id: str, text: str) -> dict[str, object]:
    return _record(n, "user", [{"type": "tool_result", "tool_use_id": call_id, "content": text}])


RECORDS = [
    _record(1, "user", "Fix it"),
    _call(
        2,
        "toolu_edit",
        "Edit",
        {
            "file_path": "/repo/a.py",
            "old_string": "keep\nold <b>\nkeep2",
            "new_string": "keep\nnew1\nnew2\nkeep2",
        },
    ),
    {"type": "file-history-snapshot", "messageId": "x", "snapshot": {}},
    _call(3, "toolu_bash", "Bash", {"command": "ls", "description": "list"}),
    _result(4, "toolu_edit", "The file /repo/a.py has been updated."),
    _result(5, "toolu_bash", "a.py"),
    _call(
        6,
        "toolu_multi",
        "MultiEdit",
        {
            "file_path": "/repo/b.py",
            "edits": [
                {"old_string": "one", "new_string": "uno"},
                {"old_string": "two\nthree", "new_string": "dos"},
            ],
        },
    ),
    _result(7, "toolu_multi", "Applied 2 edits."),
    _call(8, "toolu_write", "Write", {"file_path": "/repo/c.txt", "content": "x\ny\nz\n"}),
    _result(9, "toolu_write", "File created."),
]


@pytest.fixture
def entries(tmp_path: Path):  # type: ignore[no-untyped-def]  # test fixture, entry tuple
    path = tmp_path / f"{SESSION}.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in RECORDS))
    return ClaudeSource().read(path).entries


def _summary(entries, call_id: str) -> str:  # type: ignore[no-untyped-def]
    rendered = render_entries(entries, RenderCache())
    [call] = [e for e in rendered if isinstance(e, RenderedToolCall) and e.call_id == call_id]
    return call.summary


def _diff(entries, call_id: str) -> str:  # type: ignore[no-untyped-def]
    [entry] = [e for e in entries if isinstance(e, ToolCall) and e.call_id == call_id]
    html = entry_content(entries, entry.id, RenderCache())
    assert html is not None
    return html


def test_edit_summary_has_path_and_counts(entries) -> None:  # type: ignore[no-untyped-def]
    assert _summary(entries, "toolu_edit") == "\u270e /repo/a.py +2 \u22121"


def test_multiedit_summary_sums_its_edits(entries) -> None:  # type: ignore[no-untyped-def]
    assert _summary(entries, "toolu_multi") == "\u270e /repo/b.py +2 \u22123"


def test_write_summary_counts_content_lines_as_additions(entries) -> None:  # type: ignore[no-untyped-def]
    assert _summary(entries, "toolu_write") == "\u270e /repo/c.txt +3 \u22120"


def test_other_tools_keep_their_summary(entries) -> None:  # type: ignore[no-untyped-def]
    assert "✎" not in _summary(entries, "toolu_bash")


def test_edit_expands_to_a_diff_with_escaped_lines(entries) -> None:  # type: ignore[no-untyped-def]
    html = _diff(entries, "toolu_edit")
    assert '<span class="ui-output-removed">-old &lt;b&gt;</span>' in html
    assert '<span class="ui-output-added">+new1</span>' in html
    assert '<span class="ui-output-added">+new2</span>' in html
    assert '<span class="ui-output-context"> keep</span>' in html
    assert '<span class="ui-output-context"> keep2</span>' in html
    assert "&lt;b&gt;" in html and "<b>" not in html
    assert '"old_string"' not in html


def test_multiedit_diff_shows_every_edit(entries) -> None:  # type: ignore[no-untyped-def]
    html = _diff(entries, "toolu_multi")
    for line in ("-one", "+uno", "-two", "-three", "+dos"):
        assert f">{line}</span>" in html


def test_write_diff_is_all_additions(entries) -> None:  # type: ignore[no-untyped-def]
    html = _diff(entries, "toolu_write")
    assert html.count('class="ui-output-added"') == 3
    assert "ui-output-removed" not in html


def test_edit_without_diffable_input_falls_back_to_json() -> None:
    call = ToolCall(
        id="e", timestamp=None, call_id="e", name="Edit", summary="Edit", input={"file_path": "a"}
    )
    html = entry_content([call], "e", RenderCache())
    assert html is not None and "file_path" in html
