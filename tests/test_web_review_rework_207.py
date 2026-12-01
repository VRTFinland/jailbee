"""Review rework of #207: pasted text, typed tag text and edit diffs (ClaudeSource records)."""

from __future__ import annotations

import json
from pathlib import Path

from jailbee.transcripts.base import ToolCall
from jailbee.transcripts.claude import ClaudeSource
from jailbee.web.answer_message import split_pastes
from jailbee.web.file_links import LinkBase
from jailbee.web.protocol import RenderedToolCall, RenderedUser
from jailbee.web.transcript_render import RenderCache, entry_content, render_entries

SESSION = "44444444-4444-4444-8444-444444444444"


def _record(n: int, kind: str, content: object) -> dict[str, object]:
    message: dict[str, object] = {"role": kind, "content": content}
    if kind == "assistant":
        message["model"] = "claude-opus-5-5"
    return {
        "uuid": f"r{n:07d}-0000-4000-8000-000000000000",
        "timestamp": f"2026-11-02T10:00:{n:02d}.000Z",
        "sessionId": SESSION,
        "type": kind,
        "message": message,
    }


def _read(tmp_path: Path, records: list[dict[str, object]]):  # type: ignore[no-untyped-def]  # entry tuple
    path = tmp_path / f"{SESSION}.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return ClaudeSource().read(path).entries


def _user(tmp_path: Path, text: str) -> RenderedUser:
    entries = _read(tmp_path, [_record(1, "user", text)])
    [user] = [e for e in render_entries(entries, RenderCache()) if isinstance(e, RenderedUser)]
    return user


def _edit_call(tmp_path: Path, tool_input: dict[str, object], name: str = "Edit"):  # type: ignore[no-untyped-def]
    entries = _read(
        tmp_path,
        [
            _record(1, "user", "go"),
            _record(
                2,
                "assistant",
                [{"type": "tool_use", "id": "toolu_x", "name": name, "input": tool_input}],
            ),
        ],
    )
    rendered = render_entries(entries, RenderCache())
    [call] = [e for e in rendered if isinstance(e, RenderedToolCall)]
    [raw] = [e for e in entries if isinstance(e, ToolCall)]
    return call, entries, raw


# -- pasted text is shown verbatim ------------------------------------------------


def test_paste_keeps_line_breaks_and_hash_lines_verbatim(tmp_path: Path) -> None:
    user = _user(
        tmp_path,
        '<pasted_content id="ab12">\n# not a heading\nline <b>two</b>\n\n- not a list\n'
        '</pasted_content id="ab12">',
    )
    [body] = user.pasted
    assert body.startswith('<pre class="pasted-raw">')
    assert "# not a heading\nline &lt;b&gt;two&lt;/b&gt;\n\n- not a list" in body
    assert "<h1" not in body and "<ul" not in body and "<b>" not in body


def test_paste_with_crlf_is_split_off_and_normalised(tmp_path: Path) -> None:
    user = _user(
        tmp_path,
        'before\r\n<pasted_content id="ab12">\r\nrow 1\r\nrow 2\r\n'
        '</pasted_content id="ab12">\r\nafter',
    )
    [body] = user.pasted
    assert "row 1\nrow 2" in body and "\r" not in body
    assert "pasted_content" not in user.html and "before" in user.html and "after" in user.html


def test_long_paste_is_clamped_to_the_first_lines(tmp_path: Path) -> None:
    lines = "\n".join(f"line {i}" for i in range(100))
    user = _user(tmp_path, f'<pasted_content id="ab12">\n{lines}\n</pasted_content id="ab12">')
    [body] = user.pasted
    assert "line 0" in body and "line 19" in body
    assert "line 20" not in body and "line 99" not in body
    assert "80 more lines" in body


# -- split_pastes keeps what the user typed ---------------------------------------


def test_code_span_mentioning_the_tag_is_kept(tmp_path: Path) -> None:
    user = _user(
        tmp_path, 'The `<pasted_content id="x">` tag is shown raw, and `</pasted_content>` too'
    )
    assert user.pasted is None
    assert "pasted_content" in user.html


def test_fenced_block_mentioning_the_tag_is_kept(tmp_path: Path) -> None:
    text = (
        'Look:\n```\n<pasted_content id="x">\nbody\n```\nand a stray <pasted_content id="zz"> here'
    )
    typed, pastes = split_pastes(text)
    assert pastes == []
    assert '```\n<pasted_content id="x">\nbody\n```' in typed
    assert 'id="zz"' not in typed  # outside code a lone tag is still dropped
    user = _user(tmp_path, text)
    assert "pasted_content" in user.html


def test_typed_blank_lines_survive_when_a_paste_is_removed() -> None:
    typed, pastes = split_pastes(
        'one\n\n\n\ntwo\n<pasted_content id="ab12">\nbody\n</pasted_content id="ab12">\nthree'
    )
    assert pastes == ["body"]
    assert typed == "one\n\n\n\ntwo\n\nthree"


def test_a_message_without_a_paste_is_returned_as_typed() -> None:
    assert split_pastes("a\n\n\n\nb\n") == ("a\n\n\n\nb\n", [])


# -- edit diffs ---------------------------------------------------------------------


def test_replace_all_is_marked(tmp_path: Path) -> None:
    call, entries, raw = _edit_call(
        tmp_path,
        {"file_path": "/r/a.py", "old_string": "x", "new_string": "y", "replace_all": True},
    )
    assert "(all occurrences)" in call.summary
    assert "replace all occurrences" in (entry_content(entries, raw.id, RenderCache()) or "")


def test_identical_edit_shows_no_change(tmp_path: Path) -> None:
    call, entries, raw = _edit_call(
        tmp_path, {"file_path": "/r/a.py", "old_string": "same", "new_string": "same"}
    )
    assert call.summary.endswith("+0 \u22120 (no change)")
    html = entry_content(entries, raw.id, RenderCache()) or ""
    assert "no change" in html and "ui-output-added" not in html


def test_trailing_newline_only_edit_is_a_visible_change(tmp_path: Path) -> None:
    call, entries, raw = _edit_call(
        tmp_path, {"file_path": "/r/a.py", "old_string": "a\n", "new_string": "a"}
    )
    assert "no change" not in call.summary
    html = entry_content(entries, raw.id, RenderCache()) or ""
    assert "ui-output-removed" in html or "ui-output-added" in html


def test_diff_splits_on_newline_only(tmp_path: Path) -> None:
    call, _, _ = _edit_call(
        tmp_path,
        {"file_path": "/r/a.py", "old_string": "a\x0cb\u2028c", "new_string": "a\x0cb\u2028d"},
    )
    # One line changed, not three split pieces.
    assert call.summary.endswith("+1 \u22121")


def test_write_trailing_newline_adds_no_extra_line(tmp_path: Path) -> None:
    call, _, _ = _edit_call(tmp_path, {"file_path": "/r/c.txt", "content": "x\ny\n"}, "Write")
    assert call.summary.endswith("+2 \u22120")


def test_empty_write_says_so(tmp_path: Path) -> None:
    call, entries, raw = _edit_call(tmp_path, {"file_path": "/r/c.txt", "content": ""}, "Write")
    assert "(no change)" in call.summary
    assert "empty file" in (entry_content(entries, raw.id, RenderCache()) or "")


# -- the diff header path is escaped ----------------------------------------------


def test_diff_header_path_is_escaped_with_and_without_a_link_base(tmp_path: Path) -> None:
    hostile = '/a/"><img src=x onerror=1>.py'
    _, entries, raw = _edit_call(
        tmp_path, {"file_path": hostile, "old_string": "a", "new_string": "b"}
    )
    plain = entry_content(entries, raw.id, RenderCache()) or ""
    assert "<img" not in plain
    assert "&lt;img" in plain
    linked = (
        entry_content(
            entries,
            raw.id,
            RenderCache(),
            link_base=LinkBase(directory="/a", route="/files", container="c"),
        )
        or ""
    )
    assert "<img" not in linked
    assert "data-container-file=" in linked  # the path did link, and is still escaped


def test_changed_lines_that_start_with_dashes_or_pluses_are_shown(tmp_path: Path) -> None:
    call, entries, raw = _edit_call(
        tmp_path,
        {
            "file_path": "/r/a.sql",
            "old_string": "-- drop\nSELECT 1\n++i",
            "new_string": "SELECT 1\n--- x",
        },
    )
    html = entry_content(entries, raw.id, RenderCache()) or ""
    assert ">--- drop</span>" in html and ">+--- x</span>" in html and ">-++i</span>" in html
    assert call.summary.endswith("+1 \u22122")
