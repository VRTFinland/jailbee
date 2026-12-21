"""The Claude transcript source, driven directly against JSONL fixtures.

The fixtures under `tests/fixtures/transcripts/claude/` are sanitized copies of
the record shapes Claude Code 2.1.3xx writes; no real conversation content.
"""

from __future__ import annotations

import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from jailbee.transcripts.base import (
    AssistantText,
    ReadResult,
    SubagentRef,
    Thinking,
    ToolCall,
    ToolResult,
    UserMessage,
)
from jailbee.transcripts.claude import ClaudeSource

FIXTURES = Path(__file__).parent / "fixtures" / "transcripts" / "claude"
SID = "11111111-1111-4111-8111-111111111111"
OTHER_SID = "22222222-2222-4222-8222-222222222222"
AGENT_ID = "a1b2c3d4e5f6a7b8c"


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """A writable copy of the fixture config home."""
    target = tmp_path / "claude"
    shutil.copytree(FIXTURES, target)
    return target


@pytest.fixture
def source() -> ClaudeSource:
    return ClaudeSource()


def _transcript(home: Path) -> Path:
    return home / "projects" / "-work-repo" / f"{SID}.jsonl"


def test_reading_a_transcript_yields_user_and_assistant_entries_in_order(
    home: Path, source: ClaudeSource
) -> None:
    result = source.read(_transcript(home))

    users = [e for e in result.entries if isinstance(e, UserMessage)]
    answers = [e for e in result.entries if isinstance(e, AssistantText)]
    assert [u.text for u in users] == [
        "Fix the login bug\n  in the   auth module",
        "Thanks, now add a test",
    ]
    assert [(a.text, a.model) for a in answers] == [
        ("I'll read the file.", "claude-opus-5-5"),
        ("Done.", "claude-sonnet-5"),
    ]
    assert result.offset == _transcript(home).stat().st_size


def test_assistant_records_share_api_message_id(tmp_path: Path, source: ClaudeSource) -> None:
    path = tmp_path / "session.jsonl"
    blocks = [
        {"type": "thinking", "thinking": "Consider the options."},
        {"type": "text", "text": "❓ **Q1** - **Deploy**: Choose.\na) Canary\n"},
        {"type": "text", "text": "b) Direct\n➡️ a: Safe\n"},
        {"type": "tool_use", "id": "toolu_1", "name": "Read", "input": {"file_path": "/x"}},
    ]
    _write(
        path,
        *(
            {
                "type": "assistant",
                "uuid": f"record-{i}",
                "message": {
                    "id": "msg_shared",
                    "role": "assistant",
                    "model": "claude-opus-5-5",
                    "content": [block],
                },
            }
            for i, block in enumerate(blocks)
        ),
    )
    entries = source.read(path).entries
    assert [type(entry) for entry in entries] == [Thinking, AssistantText, AssistantText, ToolCall]
    assert [entry.message_id for entry in entries] == ["msg_shared"] * 4
    assert [entry.text for entry in entries if isinstance(entry, AssistantText)] == [
        "❓ **Q1** - **Deploy**: Choose.\na) Canary\n",
        "b) Direct\n➡️ a: Safe\n",
    ]


def test_verified_progress_is_assistant_text(tmp_path: Path, source: ClaudeSource) -> None:
    path = tmp_path / "session.jsonl"
    record = {
        "type": "assistant",
        "uuid": "u-2",
        "thinkingDisplay": "updates",
        "staysIfReplyIsCut": True,
        "message": {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "content": [{"type": "thinking", "thinking": "Checking the parser."}],
        },
    }
    _write(path, record)
    (entry,) = source.read(path).entries
    assert isinstance(entry, AssistantText)
    assert (entry.id, entry.message_id, entry.text) == ("u-2:0", "msg_1", "Checking the parser.")
    first = source.read(path)
    record["uuid"] = "u-3"
    with path.open("a") as stream:
        stream.write(json.dumps(record) + "\n")
    live = source.read_from(path, first.offset)
    assert [e.id for e in live.entries] == ["u-3:0"]
    assert list(first.entries) + list(live.entries) == list(source.read(path).entries)


@pytest.mark.parametrize(
    "change",
    [
        {"thinkingDisplay": "other"},
        {"thinkingDisplay": None},
        {"staysIfReplyIsCut": False},
        {"staysIfReplyIsCut": 1},
        {"message.type": "other"},
        {"message.role": "user"},
        {"thinking": "  "},
        {"thinking": None},
        {"extra": True},
    ],
)
def test_ambiguous_progress_remains_thinking(
    tmp_path: Path, source: ClaudeSource, change: dict[str, object]
) -> None:
    path = tmp_path / "session.jsonl"
    block: dict[str, object] = {"type": "thinking", "thinking": "Private thought"}
    message: dict[str, object] = {"type": "message", "role": "assistant", "content": [block]}
    record: dict[str, object] = {
        "type": "assistant",
        "thinkingDisplay": "updates",
        "staysIfReplyIsCut": True,
        "message": message,
    }
    for key, value in change.items():
        if key.startswith("message."):
            message[key.removeprefix("message.")] = value
        elif key == "thinking":
            block[key] = value
        elif key == "extra":
            message["content"] = [block, {"type": "text", "text": "Other"}]
        else:
            record[key] = value
    _write(path, record)
    assert isinstance(source.read(path).entries[0], Thinking)


def test_thinking_is_an_entry_with_its_model(home: Path, source: ClaudeSource) -> None:
    entries = source.read(_transcript(home)).entries

    (thinking,) = [e for e in entries if isinstance(e, Thinking)]
    assert (thinking.text, thinking.model) == ("Read auth.py first.", "claude-opus-5-5")


def test_a_tool_call_has_a_one_line_summary_and_its_input(home: Path, source: ClaudeSource) -> None:
    entries = source.read(_transcript(home)).entries

    read_call = next(e for e in entries if isinstance(e, ToolCall) and e.name == "Read")
    assert read_call.summary == "Read  /work/repo/auth.py"
    assert read_call.input == {"file_path": "/work/repo/auth.py"}
    assert read_call.model == "claude-opus-5-5"


def test_a_tool_result_is_linked_to_its_call(home: Path, source: ClaudeSource) -> None:
    entries = source.read(_transcript(home)).entries

    calls = {e.call_id: e for e in entries if isinstance(e, ToolCall)}
    results = [e for e in entries if isinstance(e, ToolResult)]
    assert [(calls[r.call_id].name, r.text) for r in results] == [
        ("Read", "def login():\n    pass\n"),
        ("Agent", "Looks fine."),
    ]
    assert not any(r.truncated for r in results)


def _write(path: Path, *records: object, tail: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records) + tail, encoding="utf-8")


def _user_text(uuid: str, text: str) -> dict[str, object]:
    return {"type": "user", "uuid": uuid, "message": {"role": "user", "content": text}}


def test_a_long_tool_result_is_truncated_and_says_so(tmp_path: Path, source: ClaudeSource) -> None:
    path = tmp_path / "t.jsonl"
    long_output = "x" * 10_000
    _write(
        path,
        {
            "type": "user",
            "uuid": "r1",
            "message": {
                "content": [
                    {"type": "tool_result", "tool_use_id": "toolu_1", "content": long_output}
                ]
            },
        },
    )

    (result,) = source.read(path).entries

    assert isinstance(result, ToolResult)
    assert result.truncated
    assert result.full_length == 10_000
    assert 0 < len(result.text) < 10_000
    assert long_output.startswith(result.text)


def test_a_reminder_appended_to_a_long_result_survives_the_cut(
    tmp_path: Path, source: ClaudeSource
) -> None:
    """The reminder is split off before truncation, so it never leaks half-cut
    into the output and never counts toward its length."""
    path = tmp_path / "t.jsonl"
    reminder = "<system-reminder>note</system-reminder>"
    content = [
        {"type": "text", "text": "x" * 10_000},
        {"type": "text", "text": reminder},
    ]
    _write(
        path,
        {
            "type": "user",
            "uuid": "r1",
            "message": {
                "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": content}]
            },
        },
    )

    (result,) = source.read(path).entries

    assert isinstance(result, ToolResult)
    assert result.full_length == 10_000
    assert "system-reminder" not in result.text
    assert result.context == reminder


def test_a_subagent_reference_follows_the_agent_tool_result(
    home: Path, source: ClaudeSource
) -> None:
    entries = source.read(_transcript(home)).entries

    (ref,) = [e for e in entries if isinstance(e, SubagentRef)]
    agent_call = next(e for e in entries if isinstance(e, ToolCall) and e.name == "Agent")
    assert ref.call_id == agent_call.call_id
    assert (ref.agent_id, ref.agent_type) == (AGENT_ID, "general-purpose")


def test_a_subagent_id_resolves_to_its_transcript(home: Path, source: ClaudeSource) -> None:
    path = source.subagent_transcript(home, SID, AGENT_ID)

    assert path is not None
    sub_entries = source.read(path).entries
    assert [type(e).__name__ for e in sub_entries] == ["UserMessage", "AssistantText"]
    assert isinstance(sub_entries[1], AssistantText)
    assert sub_entries[1].model == "claude-haiku-5"


@pytest.mark.parametrize("agent_id", ["../x", "a/b", "", "nope", "a" * 200])
def test_an_unknown_or_unsafe_subagent_id_resolves_to_nothing(
    home: Path, source: ClaudeSource, agent_id: str
) -> None:
    assert source.subagent_transcript(home, SID, agent_id) is None


def test_locate_finds_a_session_and_its_subagents(home: Path, source: ClaudeSource) -> None:
    files = source.locate(home, SID)

    assert files is not None
    assert files.transcript == _transcript(home)
    assert list(files.subagents) == [AGENT_ID]
    assert files.subagents[AGENT_ID].name == f"agent-{AGENT_ID}.jsonl"


def test_locate_refuses_a_non_uuid_session_id(home: Path, source: ClaudeSource) -> None:
    assert source.locate(home, "../../etc/passwd") is None
    assert source.locate(home, "33333333-3333-4333-8333-333333333333") is None


def test_a_symlinked_subagent_directory_is_not_followed(
    home: Path, tmp_path: Path, source: ClaudeSource
) -> None:
    session_dir = home / "projects" / "-work-repo" / SID
    moved = tmp_path / "elsewhere"
    session_dir.rename(moved)
    session_dir.symlink_to(moved)

    assert source.subagent_transcript(home, SID, AGENT_ID) is None
    files = source.locate(home, SID)
    assert files is not None
    assert files.subagents == {}


def test_a_partial_trailing_line_waits_for_the_next_read(
    tmp_path: Path, source: ClaudeSource
) -> None:
    path = tmp_path / "t.jsonl"
    whole = json.dumps(_user_text("r1", "first")) + "\n"
    second = json.dumps(_user_text("r2", "second")) + "\n"
    path.write_text(whole + second[:10], encoding="utf-8")

    first_read = source.read(path)

    assert [e.text for e in first_read.entries if isinstance(e, UserMessage)] == ["first"]
    assert first_read.offset == len(whole.encode())

    path.write_text(whole + second, encoding="utf-8")
    next_read = source.read_from(path, first_read.offset)

    assert [e.text for e in next_read.entries if isinstance(e, UserMessage)] == ["second"]
    assert next_read.offset == path.stat().st_size


def test_a_read_from_the_end_returns_nothing_new(home: Path, source: ClaudeSource) -> None:
    path = _transcript(home)
    end = path.stat().st_size

    assert source.read_from(path, end) == ReadResult((), end, end)


def test_entry_ids_are_the_same_whole_or_incremental(home: Path, source: ClaudeSource) -> None:
    path = _transcript(home)
    data = path.read_bytes()
    middle = data.index(b"\n", len(data) // 2) + 1

    whole = source.read(path)
    path.write_bytes(data[:middle])
    head = source.read(path)
    path.write_bytes(data)
    tail = source.read_from(path, head.offset)

    assert [e.id for e in head.entries + tail.entries] == [e.id for e in whole.entries]
    assert len({e.id for e in whole.entries}) == len(whole.entries)


def test_a_malformed_line_is_skipped(tmp_path: Path, source: ClaudeSource) -> None:
    path = tmp_path / "t.jsonl"
    path.write_text(
        json.dumps(_user_text("r1", "before"))
        + "\n{not json\n[1, 2]\n"
        + json.dumps({"type": "assistant", "message": {"content": "not a list"}})
        + "\n"
        + json.dumps(_user_text("r2", "after"))
        + "\n",
        encoding="utf-8",
    )

    result = source.read(path)

    assert [e.text for e in result.entries if isinstance(e, UserMessage)] == ["before", "after"]
    assert result.offset == path.stat().st_size


def test_a_missing_file_or_fifo_reads_as_nothing(tmp_path: Path, source: ClaudeSource) -> None:
    fifo = tmp_path / "fifo.jsonl"
    os.mkfifo(fifo)

    assert source.read(tmp_path / "missing.jsonl").entries == ()
    assert source.read(fifo).entries == ()


def test_an_offset_past_a_shrunken_file_reads_it_from_the_start(
    tmp_path: Path, source: ClaudeSource
) -> None:
    path = tmp_path / "t.jsonl"
    _write(path, _user_text("r1", "replaced"))

    result = source.read_from(path, 10_000)

    assert [e.text for e in result.entries if isinstance(e, UserMessage)] == ["replaced"]
    assert result.offset == path.stat().st_size


def test_a_cache_skips_an_unchanged_transcript_and_rereads_a_grown_one(
    home: Path, source: ClaudeSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.transcripts import claude
    from jailbee.transcripts.base import SessionInfoCache

    reads: list[str] = []
    real = claude.session_info

    def counting(session_id: str, path: Path) -> object:
        reads.append(session_id)
        return real(session_id, path)

    monkeypatch.setattr(claude, "session_info", counting)
    cache = SessionInfoCache()
    source.list_sessions(home, cache)
    assert sorted(reads) == [SID, OTHER_SID]
    reads.clear()
    source.list_sessions(home, cache)
    assert reads == []  # nothing changed
    path = home / "projects" / "-work-repo" / f"{SID}.jsonl"
    with path.open("a") as f:
        f.write(json.dumps(_user_text("late", "later question")) + "\n")
    source.list_sessions(home, cache)
    assert reads == [SID]


def test_sessions_are_listed_newest_activity_first(home: Path, source: ClaudeSource) -> None:
    sessions = source.list_sessions(home)

    assert [s.session_id for s in sessions] == [SID, OTHER_SID]
    assert sessions[0].path == _transcript(home)


def test_session_metadata_comes_from_the_transcript(home: Path, source: ClaudeSource) -> None:
    info = source.list_sessions(home)[0]

    assert info.title == "Login bug fix"
    assert info.started == datetime(2026, 11, 1, 10, 0, 0, tzinfo=UTC)
    assert info.last_activity == datetime(2026, 11, 1, 10, 5, 1, tzinfo=UTC)
    assert info.models == ("claude-opus-5-5", "claude-sonnet-5")


def test_session_title_uses_the_typed_prompt_after_local_command_records(
    home: Path, source: ClaudeSource
) -> None:
    _write(
        _transcript(home),
        _user_text(
            "command",
            "<command-name>/clear</command-name>"
            " <command-message>clear</command-message> <command-args></command-args>",
        ),
        _user_text("caveat", "<local-command-caveat>Ignore local output</local-command-caveat>"),
        _user_text("stdout", "<local-command-stdout>Cleared</local-command-stdout>"),
        _user_text("prompt", "Fix the session titles"),
    )

    info = next(s for s in source.list_sessions(home) if s.session_id == SID)

    assert info.title == "Fix the session titles"


def test_title_record_overrides_first_prompt(home: Path, source: ClaudeSource) -> None:
    _write(
        _transcript(home),
        _user_text("prompt", "First prompt"),
        {"type": "unknown", "content": "ignored"},
        {"type": "ai-title", "aiTitle": "Agent title", "sessionId": SID},
    )
    info = source.session_info(SID, _transcript(home))
    assert info is not None
    assert info.title == "Agent title"
    assert info.title_is_fallback is False


@pytest.mark.parametrize("tail", [False, True], ids=["head", "tail"])
def test_custom_title_wins_over_later_ai_titles(
    home: Path, source: ClaudeSource, tail: bool
) -> None:
    path = _transcript(home)
    records = [
        {"type": "custom-title", "customTitle": "Initial rename", "sessionId": SID},
        {"type": "ai-title", "aiTitle": "Initial AI title", "sessionId": SID},
        _user_text("rename", "<command-name>/rename</command-name>"),
        {"type": "unknown", "content": "ignored"},
        {"type": "custom-title", "customTitle": "Chosen title", "sessionId": SID},
        {"type": "ai-title", "aiTitle": "Later AI title", "sessionId": SID},
    ]
    # Put all four title records in the opening, or beyond a long transcript's head.
    filler = {"type": "unknown", "content": "x" * (4 * 1024 * 1024 + 128)}
    prompt = _user_text("user", "First typed prompt")
    if tail:
        _write(path, prompt, filler, *records)
    else:
        _write(path, *records, prompt, filler, _user_text("later", "Follow-up"))
    with path.open("a") as stream:
        stream.write('{"type":"custom-title","customTitle":"Incomplete')

    info = source.session_info(SID, path)
    assert info is not None
    assert (info.title, info.title_is_fallback) == ("Chosen title", False)


def test_a_command_only_session_uses_the_agent_label(home: Path, source: ClaudeSource) -> None:
    _write(
        _transcript(home),
        _user_text("caveat", "<local-command-caveat>Ignore local output</local-command-caveat>"),
        _user_text(
            "command",
            "<command-name>/model</command-name>"
            " <command-message>model</command-message> <command-args>opus</command-args>",
        ),
        _user_text("stdout", "<local-command-stdout>Model changed</local-command-stdout>"),
        _user_text("next", "<command-name>/clear</command-name>"),
    )

    info = next(s for s in source.list_sessions(home) if s.session_id == SID)

    assert info.title == "Claude session"
    assert info.title_is_fallback is True


@pytest.mark.parametrize(
    "preamble",
    [
        _user_text("caveat", "<local-command-caveat>Local only</local-command-caveat>"),
        _user_text("stdout", "<local-command-stdout>Output</local-command-stdout>"),
        _user_text("reminder", "  <system-reminder>Injected\ncontext</system-reminder>"),
        _user_text("task", "<task-notification>Agent finished</task-notification>"),
        _user_text("bash", "<bash-input>pwd</bash-input>"),
        {
            "type": "user",
            "message": {
                "content": [
                    {"type": "text", "text": "<command-name>/model</command-name>"},
                    {"type": "text", "text": "Fix the session titles"},
                ]
            },
        },
    ],
)
def test_session_title_skips_each_kind_of_agent_preamble(
    home: Path, source: ClaudeSource, preamble: object
) -> None:
    _write(
        _transcript(home),
        preamble,
        _user_text("prompt", "Fix the session titles"),
        _user_text("later", "A later prompt"),
    )

    info = next(s for s in source.list_sessions(home) if s.session_id == SID)

    assert info.title == "Fix the session titles"


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("<example>broken</example>", "<example>broken</example>"),
        (
            "<system-reminder>Injected</system-reminder>\nFix the session titles",
            "Fix the session titles",
        ),
        (
            [
                {"type": "text", "text": "<command-name>/model</command-name>"},
                {"type": "text", "text": "Fix the session titles"},
            ],
            "Fix the session titles",
        ),
    ],
)
def test_the_first_typed_text_survives_markup_and_text_block_boundaries(
    home: Path, source: ClaudeSource, content: object, expected: str
) -> None:
    _write(
        _transcript(home),
        {"type": "user", "message": {"content": content}},
        _user_text("later", "A later prompt"),
    )

    info = next(s for s in source.list_sessions(home) if s.session_id == SID)

    assert info.title == expected


def test_listing_parses_only_candidate_lines_even_when_commands_precede_a_large_session(
    home: Path, source: ClaudeSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(
        _transcript(home),
        _user_text("command", "<command-name>/model</command-name>"),
        *({"type": "assistant", "message": {"content": "x" * 10_000}} for _ in range(200)),
        _user_text("prompt", "Fix the session titles"),
    )
    loads = json.loads
    parsed: list[object] = []

    def count_loads(data: object) -> object:
        parsed.append(data)
        return loads(data)

    monkeypatch.setattr(json, "loads", count_loads)

    info = source.session_info(SID, _transcript(home))

    assert info is not None and info.title == "Fix the session titles"
    assert len(parsed) == 2


def test_command_only_sessions_have_a_bounded_title_parse_budget(
    home: Path, source: ClaudeSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(
        _transcript(home),
        _user_text("command", "<command-name>/model</command-name>"),
        *(
            _user_text(str(i), "<local-command-stdout>Output</local-command-stdout>")
            for i in range(500)
        ),
    )
    loads = json.loads
    parsed = 0

    def count_loads(data: object) -> object:
        nonlocal parsed
        parsed += 1
        return loads(data)

    monkeypatch.setattr(json, "loads", count_loads)

    info = source.session_info(SID, _transcript(home))

    assert info is not None and info.title == "Claude session"
    assert parsed <= 32


@pytest.mark.parametrize(
    ("candidate", "expected"), [(32, "A prompt at the boundary"), (33, "Claude session")]
)
def test_the_title_budget_keeps_prompts_at_but_not_beyond_its_boundary(
    home: Path, source: ClaudeSource, candidate: int, expected: str
) -> None:
    _write(
        _transcript(home),
        _user_text("command", "<command-name>/model</command-name>"),
        *(
            _user_text(str(i), "<local-command-stdout>Output</local-command-stdout>")
            for i in range(candidate - 2)
        ),
        _user_text("prompt", "A prompt at the boundary"),
    )

    info = source.session_info(SID, _transcript(home))

    assert info is not None and info.title == expected


def test_a_claude_jb_session_reports_its_gateway_model_names(
    home: Path, source: ClaudeSource
) -> None:
    info = next(s for s in source.list_sessions(home) if s.session_id == OTHER_SID)

    assert info.models == ("jb.codex.standard",)
    assert info.title == "hello there"


def test_the_title_skips_meta_and_tool_results_and_is_cut(
    tmp_path: Path, source: ClaudeSource
) -> None:
    home = tmp_path / "claude"
    sid = "44444444-4444-4444-8444-444444444444"
    _write(
        home / "projects" / "-p" / f"{sid}.jsonl",
        {"type": "user", "isMeta": True, "message": {"content": "<system-reminder>"}},
        {
            "type": "user",
            "message": {"content": [{"type": "tool_result", "tool_use_id": "t", "content": "x"}]},
        },
        _user_text("r1", "word " * 100),
    )

    (info,) = source.list_sessions(home)

    assert info.title.startswith("word word")
    assert info.title.endswith("…")
    assert len(info.title) < 200


def test_an_empty_session_has_an_empty_title_and_no_models(
    tmp_path: Path, source: ClaudeSource
) -> None:
    home = tmp_path / "claude"
    sid = "55555555-5555-4555-8555-555555555555"
    _write(home / "projects" / "-p" / f"{sid}.jsonl", {"type": "permission-mode"})

    (info,) = source.list_sessions(home)

    assert (info.title, info.models, info.started, info.last_activity) == (
        "Claude session",
        (),
        None,
        None,
    )


def test_only_session_transcripts_are_listed(tmp_path: Path, source: ClaudeSource) -> None:
    home = tmp_path / "claude"
    project = home / "projects" / "-p"
    _write(project / "notes.jsonl", _user_text("r", "not a session"))
    (project / "linked").mkdir()
    (home / "projects" / "-link").symlink_to(project)

    assert source.list_sessions(home) == []
    assert source.list_sessions(tmp_path / "nowhere") == []


def test_a_synthetic_message_names_no_model(tmp_path: Path, source: ClaudeSource) -> None:
    home = tmp_path / "claude"
    sid = "66666666-6666-4666-8666-666666666666"
    path = home / "projects" / "-p" / f"{sid}.jsonl"
    _write(
        path,
        {
            "type": "assistant",
            "uuid": "r1",
            "message": {
                "model": "<synthetic>",
                "content": [{"type": "text", "text": "API Error: overloaded"}],
            },
        },
    )

    (info,) = source.list_sessions(home)
    (entry,) = source.read(path).entries

    assert info.models == ()
    assert isinstance(entry, AssistantText)
    assert entry.model is None


def _bytes_read() -> int:
    """This process's `rchar`: every byte a read syscall returned."""
    with open("/proc/self/io") as stream:
        for line in stream:
            if line.startswith("rchar:"):
                return int(line.split()[1])
    raise AssertionError("no rchar")


def _large_session(path: Path, *, prompt: str | None, middle_bytes: int) -> None:
    """A session of about `middle_bytes`: an opening, a long middle, a recent close."""
    blob = "x" * 8000
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as stream:
        opening = {
            "type": "user",
            "timestamp": "2026-11-01T10:00:00.000Z",
            "message": {
                "content": prompt if prompt is not None else "<command-name>/x</command-name>"
            },
        }
        stream.write(json.dumps(opening) + "\n")
        early = {
            "type": "assistant",
            "timestamp": "2026-11-01T10:00:01.000Z",
            "message": {"model": "claude-early", "content": [{"type": "text", "text": "hi"}]},
        }
        stream.write(json.dumps(early) + "\n")
        written = 0
        while written < middle_bytes:
            middle = {
                "type": "assistant",
                "timestamp": "2026-11-01T11:00:00.000Z",
                "message": {"model": "claude-middle", "content": [{"type": "text", "text": blob}]},
            }
            line = json.dumps(middle) + "\n"
            stream.write(line)
            written += len(line)
        late = {
            "type": "assistant",
            "timestamp": "2026-11-02T09:30:00.000Z",
            "message": {"model": "claude-late", "content": [{"type": "text", "text": "bye"}]},
        }
        stream.write(json.dumps(late) + "\n")


@pytest.mark.skipif(not Path("/proc/self/io").exists(), reason="needs Linux /proc/self/io")
@pytest.mark.parametrize(
    ("prompt", "bound"),
    [("Fix the slow list", 512 * 1024), (None, 5 * 1024 * 1024)],
    ids=["typed-prompt", "no-prompt"],
)
def test_session_info_reads_a_bounded_head_and_tail_of_a_large_transcript(
    tmp_path: Path, source: ClaudeSource, prompt: str | None, bound: int
) -> None:
    path = tmp_path / "projects" / "-p" / f"{SID}.jsonl"
    _large_session(path, prompt=prompt, middle_bytes=40 * 1024 * 1024)

    before = _bytes_read()
    info = source.session_info(SID, path)
    read = _bytes_read() - before

    assert info is not None
    assert read < bound
    assert info.title == (prompt or "Claude session")
    assert info.started == datetime(2026, 11, 1, 10, 0, 0, tzinfo=UTC)
    assert info.last_activity == datetime(2026, 11, 2, 9, 30, 0, tzinfo=UTC)
    # Models come from what the head and the tail read; the most recent is last.
    assert info.models[-1] == "claude-late"


def test_the_last_activity_is_found_behind_one_huge_last_record(
    tmp_path: Path, source: ClaudeSource
) -> None:
    # Claude writes `timestamp` near the end of a record, after the message: a
    # pasted image makes the last line longer than the whole tail budget.
    path = tmp_path / "projects" / "-p" / f"{SID}.jsonl"
    _large_session(path, prompt="Fix it", middle_bytes=2 * 1024 * 1024)
    image = {"type": "image", "source": {"type": "base64", "data": "y" * 5_000_000}}
    huge = {
        "parentUuid": "p",
        "isSidechain": False,
        "type": "user",
        "message": {"role": "user", "content": [image]},
        "uuid": "u",
        "timestamp": "2026-11-03T08:00:00.000Z",
    }
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(huge) + "\n")

    counted = Path("/proc/self/io").exists()
    before = _bytes_read() if counted else 0
    info = source.session_info(SID, path)
    read = _bytes_read() - before if counted else 0

    assert info is not None
    assert info.last_activity == datetime(2026, 11, 3, 8, 0, 0, tzinfo=UTC)
    assert read < 1024 * 1024


class _FlakyStore:
    """A `SessionInfoStore` whose first save fails."""

    def __init__(self) -> None:
        self.saved: dict[Path, object] = {}
        self.attempts = 0

    def load_dir(self, directory: Path) -> dict[Path, object]:
        return {}

    def save(self, entries: list[tuple[Path, object, object]]) -> bool:
        self.attempts += 1
        if self.attempts == 1:
            return False
        self.saved.update({path: info for path, _stamp, info in entries})
        return True


def test_infos_a_failed_save_lost_are_saved_by_the_next_flush(
    home: Path, source: ClaudeSource
) -> None:
    from jailbee.transcripts.base import SessionInfoCache

    store = _FlakyStore()
    cache = SessionInfoCache(store)  # type: ignore[arg-type]  # a duck-typed fake store
    source.list_sessions(home, cache)
    cache.flush()
    assert store.saved == {}

    cache.flush()

    assert sorted(p.stem for p in store.saved) == [SID, OTHER_SID]


def _started_in(home: Path, project: str, session_id: str, cwd: str | None) -> None:
    record: dict[str, object] = {**_user_text("u", f"in {cwd}")}
    if cwd is not None:
        record["cwd"] = cwd
    _write(home / "projects" / project / f"{session_id}.jsonl", record)


def test_a_dash_extended_directory_lists_only_sessions_whose_cwd_is_below_the_repo(
    tmp_path: Path, source: ClaudeSource
) -> None:
    _started_in(tmp_path, "-r-a-b", SID, "/r/a/b")
    _started_in(tmp_path, "-r-a-b", OTHER_SID, "/r/a-b")  # a sibling repository
    _started_in(tmp_path, "-r-a-c", "33333333-3333-4333-8333-333333333333", None)
    _started_in(tmp_path, "-r-a-d-e", "44444444-4444-4444-8444-444444444444", '/r/a/d"e')

    listed = source.list_sessions(tmp_path, cwds=["/r/a"])

    # Without a recorded cwd, a dash-extended directory cannot be told apart.
    assert sorted(s.cwd or "" for s in listed) == ["/r/a/b", '/r/a/d"e']


def test_session_info_names_where_and_on_which_branch_the_session_started(
    tmp_path: Path, source: ClaudeSource
) -> None:
    path = tmp_path / "projects" / "-home-dev-repo" / f"{SID}.jsonl"
    _write(
        path,
        {"type": "file-history-snapshot", "messageId": "m"},
        {**_user_text("one", "Fix it"), "cwd": "/home/dev/repo", "gitBranch": "feat/x"},
        {**_user_text("two", "And this"), "cwd": "/home/dev/repo/sub", "gitBranch": "other"},
    )

    info = source.session_info(SID, path)

    assert info is not None
    assert (info.cwd, info.git_branch) == ("/home/dev/repo", "feat/x")


def test_session_info_without_a_cwd_or_branch_names_none(
    tmp_path: Path, source: ClaudeSource
) -> None:
    path = tmp_path / "projects" / "-r" / f"{SID}.jsonl"
    _write(path, {**_user_text("one", "Fix it"), "cwd": "/r", "gitBranch": ""})

    info = source.session_info(SID, path)

    assert info is not None
    assert (info.cwd, info.git_branch) == ("/r", None)
