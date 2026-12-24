"""Claude's transcript side of the agent activity lines: finding the transcript
of a live session and reading what the agent last did. No /proc, no network:
every test works under `tmp_path`."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from jailbee.accounts.adapters import claude_activity as ca
from jailbee.accounts.adapters.claude import ClaudeAdapter, read_session_files
from jailbee.accounts.adapters.claude_compact import latest_compaction
from jailbee.accounts.models import RECENT_EVENTS, ActivityEvent, ActivityPaths, AgentSession
from tests.transcript_turns import Turn

SID = "00000101-0000-4000-8000-000000000101"


def _session_file(home: Path, **fields: object) -> None:
    sessions = home / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)
    data = {"pid": 10, "procStart": "500", "status": "busy", **fields}
    (sessions / "10.json").write_text(json.dumps(data), encoding="utf-8")


def test_session_id_is_read_from_the_session_file(tmp_path: Path) -> None:
    _session_file(tmp_path, sessionId=SID)

    (session,) = read_session_files(tmp_path)

    assert session.session_id == SID


def test_a_missing_or_mistyped_session_id_is_none(tmp_path: Path) -> None:
    for fields in ({}, {"sessionId": 5}, {"sessionId": ""}, {"sessionId": None}):
        _session_file(tmp_path, **fields)

        (session,) = read_session_files(tmp_path)

        assert session.session_id is None, fields


def test_a_long_session_id_is_cut_not_trusted(tmp_path: Path) -> None:
    _session_file(tmp_path, sessionId="a" * 500)

    (session,) = read_session_files(tmp_path)

    assert session.session_id is not None
    assert len(session.session_id) == 64


def _assistant(*blocks: dict[str, object]) -> str:
    return json.dumps({"type": "assistant", "message": {"content": list(blocks)}})


def _tool(name: str, **tool_input: object) -> dict[str, object]:
    return {"type": "tool_use", "name": name, "input": tool_input}


def _text(text: str) -> dict[str, object]:
    return {"type": "text", "text": text}


def _tail(*lines: str) -> bytes:
    return "\n".join(lines).encode()


def _pair(raw: bytes) -> tuple[str | None, str | None]:
    tail = ca.parse_tail(raw)
    return tail.last_tool, tail.last_message


def test_the_latest_tool_and_the_latest_message_win_even_from_different_records() -> None:
    raw = _tail(
        _assistant(_tool("Read", file_path="/a.py")),
        _assistant(_text("first thoughts")),
        _assistant(_tool("Bash", command="uv run pytest -x")),
        _assistant(_text("all\n  green now")),
        _assistant(_tool("Edit", file_path="/b.py")),
    )

    assert _pair(raw) == ("Edit  /b.py", "all\n  green now")


def test_the_last_message_keeps_its_markdown_layout() -> None:
    text = "  Done:\r\n\n\n\n- one  \n\t- nested\n\n```\ncode\n```\n\n"
    raw = _tail(_assistant(_text(text)))

    tail = ca.parse_tail(raw)

    assert tail.last_message == "Done:\n\n- one\n    - nested\n\n```\ncode\n```"
    assert tail.recent[-1].text == "Done: - one - nested ``` code ```"  # history: one line


def test_only_assistant_records_count() -> None:
    raw = _tail(
        _assistant(_text("the real message")),
        json.dumps({"type": "user", "message": {"content": [_text("a prompt")]}}),
        json.dumps({"type": "attachment", "attachment": {"text": "x"}}),
    )

    assert _pair(raw) == (None, "the real message")


def test_garbage_and_oddly_shaped_lines_are_skipped() -> None:
    raw = _tail(
        _assistant(_text("kept")),
        "not json",
        "[1, 2]",
        json.dumps({"type": "assistant"}),
        json.dumps({"type": "assistant", "message": {"content": "str"}}),
        json.dumps({"type": "assistant", "message": {"content": [7, None]}}),
    )

    assert _pair(raw) == (None, "kept")


def test_a_tool_without_a_known_argument_shows_its_name_only() -> None:
    assert _pair(_tail(_assistant(_tool("Whatever", x=1)))) == ("Whatever", None)
    assert _pair(_tail(_assistant(_tool("Bash", command=5)))) == ("Bash", None)
    bad_input = json.dumps(
        {
            "type": "assistant",
            "message": {"content": [{"type": "tool_use", "name": "Bash", "input": "x"}]},
        }
    )
    assert _pair(_tail(bad_input)) == ("Bash", None)


def test_long_arguments_and_messages_are_cut_with_an_ellipsis() -> None:
    raw = _tail(
        _assistant(_tool("Bash", command="x" * 500)),
        _assistant(_text("y" * 3500)),
    )

    tail = ca.parse_tail(raw)

    assert tail.last_tool is not None and tail.last_message is not None
    assert tail.last_tool.split("  ", 1)[1] == "x" * (ca.ARG_CHARS - 1) + "…"
    assert tail.last_message == "y" * (ca.LAST_MESSAGE_CHARS - 1) + "…"
    assert ca.LAST_MESSAGE_CHARS == 3000
    # The history keeps the short cut.
    assert tail.recent[-1] == ActivityEvent("message", "y" * (ca.MESSAGE_CHARS - 1) + "…")


def test_recent_events_are_chronological_and_mix_tools_and_messages() -> None:
    raw = _tail(
        _assistant(_text("plan"), _tool("Read", file_path="/a.py")),
        "not json",
        json.dumps({"type": "user", "message": {"content": [_text("a prompt")]}}),
        _assistant(_tool("Bash", command="ls")),
        _assistant(_text("all\n green")),
    )

    assert ca.parse_tail(raw).recent == (
        ActivityEvent("message", "plan"),
        ActivityEvent("tool", "Read  /a.py"),
        ActivityEvent("tool", "Bash  ls"),
        ActivityEvent("message", "all green"),
    )


def test_recent_keeps_only_the_newest_twenty() -> None:
    raw = _tail(*(_assistant(_tool("Bash", command=f"step{i:02d}")) for i in range(25)))

    recent = ca.parse_tail(raw).recent

    assert RECENT_EVENTS == 20
    assert [e.text for e in recent] == [f"Bash  step{i:02d}" for i in range(5, 25)]


def test_a_full_history_does_not_stop_the_search_for_the_last_message() -> None:
    raw = _tail(
        _assistant(_text("the one message")),
        *(_assistant(_tool("Bash", command=f"s{i}")) for i in range(30)),
    )

    tail = ca.parse_tail(raw)

    assert tail.last_message == "the one message"
    assert len(tail.recent) == RECENT_EVENTS
    assert all(e.kind == "tool" for e in tail.recent)


def test_empty_texts_and_nameless_tools_make_no_event() -> None:
    raw = _tail(
        _assistant(_text("   ")),
        _assistant({"type": "tool_use", "input": {}}),
        _assistant(_text("kept")),
    )

    assert ca.parse_tail(raw).recent == (ActivityEvent("message", "kept"),)


def test_control_characters_never_reach_the_result() -> None:
    raw = _tail(_assistant(_text("a\x1b[31mred\x07\x00 b")))

    assert _pair(raw) == (None, "a[31mred b")


def test_control_characters_never_reach_recent_entries_or_the_last_message() -> None:
    dirty = "a\x1b[31mred\x07\x00 b\r\nc"
    raw = _tail(_assistant(_tool("Bash", command=dirty), _text(dirty)))

    tail = ca.parse_tail(raw)

    assert tail.recent  # premise: both events were recorded
    # The last message keeps its line breaks, and nothing else below a space.
    texts = [event.text for event in tail.recent] + (tail.last_message or "").split("\n")
    for text in texts:
        assert not any(ch < " " or ch == "\x7f" for ch in text), repr(text)
        assert "\x1b" not in text


def test_an_empty_tail_has_nothing() -> None:
    assert _pair(b"") == (None, None)


def test_a_tool_input_that_is_all_whitespace_shows_the_name_only() -> None:
    assert _pair(_tail(_assistant(_tool("Bash", command="  \n ")))) == ("Bash", None)


def test_read_tail_of_a_small_file_is_the_whole_file(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    path.write_bytes(b"AAAA\nBBBB\n")

    assert ca.read_tail(path, limit=100) == b"AAAA\nBBBB\n"


def test_read_tail_drops_the_line_the_cut_landed_in(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    path.write_bytes(b"AAAA\nBBBB\nCCCC\n")  # 15 bytes; last 9 start inside BBBB

    assert ca.read_tail(path, limit=9) == b"CCCC\n"


def test_read_tail_of_a_missing_file_is_none(tmp_path: Path) -> None:
    assert ca.read_tail(tmp_path / "nope.jsonl") is None


def test_read_tail_never_opens_a_fifo(tmp_path: Path) -> None:
    fifo = tmp_path / "t.jsonl"
    os.mkfifo(fifo)

    assert ca.read_tail(fifo) is None  # a blocking open would hang this test


def test_read_tail_does_not_follow_a_symlink(tmp_path: Path) -> None:
    target = tmp_path / "secret.jsonl"
    target.write_bytes(b"data\n")
    link = tmp_path / "t.jsonl"
    link.symlink_to(target)

    assert ca.read_tail(link) is None


def _transcript(home: Path, project: str = "-home-dev-repo", sid: str = SID) -> Path:
    directory = home / "projects" / project
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{sid}.jsonl"
    path.write_text(_assistant(_tool("Bash", command="ls")) + "\n", encoding="utf-8")
    return path


def test_locate_finds_the_transcript_in_whichever_project_holds_it(tmp_path: Path) -> None:
    _transcript(tmp_path, "-home-dev-other", sid="00000000-0000-0000-0000-000000000000")
    wanted = _transcript(tmp_path, "-home-dev-repo")

    paths = ca.locate(tmp_path, SID)

    assert paths == ActivityPaths(wanted, wanted.parent / SID / "subagents")


@pytest.mark.parametrize(
    "session_id",
    [None, "", "../../etc/passwd", "/etc/passwd", f"{SID}/../x", f"{SID}\x00", SID.upper() + "z"],
)
def test_locate_refuses_anything_that_is_not_a_uuid(tmp_path: Path, session_id: str | None) -> None:
    _transcript(tmp_path)

    assert ca.locate(tmp_path, session_id) is None


def test_locate_is_none_when_nothing_matches_or_projects_is_missing(tmp_path: Path) -> None:
    assert ca.locate(tmp_path, SID) is None
    _transcript(tmp_path, sid="00000000-0000-0000-0000-000000000000")
    assert ca.locate(tmp_path, SID) is None


def test_locate_skips_a_project_directory_that_is_a_symlink(tmp_path: Path) -> None:
    real = tmp_path / "elsewhere"
    real.mkdir()
    (real / f"{SID}.jsonl").write_text("{}\n", encoding="utf-8")
    projects = tmp_path / "projects"
    projects.mkdir()
    (projects / "-link").symlink_to(real, target_is_directory=True)

    assert ca.locate(tmp_path, SID) is None


def _subagent(directory: Path, name: str, age: float, now: float) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text("{}\n", encoding="utf-8")
    os.utime(path, (now - age, now - age))


def test_only_recently_written_subagent_files_count(tmp_path: Path) -> None:
    now = 1_000_000.0
    d = tmp_path / "subagents"
    _subagent(d, "agent-a.jsonl", 5, now)
    _subagent(d, "agent-b.jsonl", 29, now)
    _subagent(d, "agent-old.jsonl", 600, now)
    _subagent(d, "agent-a.meta.json", 1, now)
    _subagent(d, "notes.jsonl", 1, now)

    assert ca.count_fresh_subagents(d, now) == 2


def test_no_subagents_directory_means_zero_not_unknown(tmp_path: Path) -> None:
    assert ca.count_fresh_subagents(tmp_path / "subagents", 1.0) == 0


def test_a_subagent_symlink_is_not_counted(tmp_path: Path) -> None:
    now = 1_000_000.0
    d = tmp_path / "subagents"
    d.mkdir()
    target = tmp_path / "t.jsonl"
    target.write_text("{}\n", encoding="utf-8")
    os.utime(target, (now, now))
    (d / "agent-x.jsonl").symlink_to(target)

    assert ca.count_fresh_subagents(d, now) == 0


def test_an_unreadable_subagents_directory_is_unknown(tmp_path: Path) -> None:
    not_a_dir = tmp_path / "subagents"
    not_a_dir.write_text("x", encoding="utf-8")

    assert ca.count_fresh_subagents(not_a_dir, 1.0) is None


def test_old_subagent_transcript_does_not_prove_background_work_finished(tmp_path: Path) -> None:
    transcript = _transcript(tmp_path)
    transcript.write_text(_assistant(_text("waiting")) + "\n")
    paths = ActivityPaths(transcript, transcript.parent / SID / "subagents")
    assert ca.read_activity(paths, now=1_000_000).background_clear is True
    _subagent(paths.subagents, "agent-silent.jsonl", 3600, 1_000_000)
    activity = ca.read_activity(paths, now=1_000_000)
    assert activity.subagents == 0
    assert activity.background_clear is None


def test_read_activity_combines_the_tail_and_the_subagent_count(tmp_path: Path) -> None:
    now = 1_000_000.0
    transcript = _transcript(tmp_path)
    transcript.write_text(
        _assistant(_tool("Edit", file_path="/x.py")) + "\n" + _assistant(_text("done")) + "\n",
        encoding="utf-8",
    )
    paths = ActivityPaths(transcript, transcript.parent / SID / "subagents")
    _subagent(paths.subagents, "agent-a.jsonl", 3, now)

    activity = ca.read_activity(paths, now=now)

    assert activity is not None
    assert (activity.last_tool, activity.last_message) == ("Edit  /x.py", "done")
    assert activity.recent == (
        ActivityEvent("tool", "Edit  /x.py"),
        ActivityEvent("message", "done"),
    )
    assert activity.subagents == 1
    assert activity.shells is None  # not the adapter's to know
    assert activity.modified == paths.transcript.stat().st_mtime
    assert (activity.state, activity.since) == (None, None)  # the summary's job


def test_context_tracks_latest_main_assistant_usage_after_compaction(tmp_path: Path) -> None:
    transcript = _transcript(tmp_path)
    paths = ActivityPaths(transcript, tmp_path / "subagents")

    def record(tokens: int, *, sidechain: bool = False) -> str:
        return json.dumps(
            {
                "type": "assistant",
                "isSidechain": sidechain,
                "message": {
                    "content": [],
                    "usage": {
                        "input_tokens": tokens,
                        "cache_creation_input_tokens": 20,
                        "cache_read_input_tokens": 30,
                    },
                },
            }
        )

    transcript.write_text(record(160000) + "\n" + record(900000, sidechain=True) + "\n")
    activity = ca.read_activity(paths, now=1.0)
    assert activity is not None and activity.context_tokens == 160050
    with transcript.open("a") as output:
        output.write(record(10000) + "\n")
    activity = ca.read_activity(paths, now=1.0)
    assert activity is not None and activity.context_tokens == 10050


@pytest.mark.parametrize("marker", [{"isApiErrorMessage": True}, {"model": "<synthetic>"}])
def test_context_ignores_synthetic_error_usage(tmp_path: Path, marker: dict[str, object]) -> None:
    transcript = _transcript(tmp_path)
    paths = ActivityPaths(transcript, tmp_path / "subagents")
    real = {
        "type": "assistant",
        "message": {
            "usage": {
                "input_tokens": 150000,
                "cache_creation_input_tokens": 20,
                "cache_read_input_tokens": 30,
            }
        },
    }
    error = {
        "type": "assistant",
        "message": {
            "model": marker.get("model"),
            "usage": {
                "input_tokens": 0,
                "cache_creation_input_tokens": 0,
                "cache_read_input_tokens": 0,
            },
        },
        **{key: value for key, value in marker.items() if key != "model"},
    }
    transcript.write_text(json.dumps(real) + "\n" + json.dumps(error) + "\n")
    activity = ca.read_activity(paths, now=1.0)
    assert activity is not None and activity.context_tokens == 150050


def test_read_activity_without_a_readable_transcript_is_none(tmp_path: Path) -> None:
    paths = ActivityPaths(tmp_path / "gone.jsonl", tmp_path / "subagents")

    assert ca.read_activity(paths, now=1.0) is None


def test_the_adapter_locates_by_the_sessions_own_id(tmp_path: Path) -> None:
    transcript = _transcript(tmp_path)
    session = AgentSession("claude", 10, 500, "busy", None, None, None, session_id=SID)

    paths = ClaudeAdapter().locate_activity(tmp_path, session)

    assert paths is not None and paths.transcript == transcript


def test_locate_refuses_ids_whose_path_would_really_resolve(tmp_path: Path) -> None:
    """Positive controls: each hostile id points at a file that exists, so only
    the UUID check (not a missing file) can refuse it."""
    project = tmp_path / "projects" / "-home-dev-repo"
    (project / SID).mkdir(parents=True)
    (project / "x.jsonl").write_text("{}\n", encoding="utf-8")
    (tmp_path / "etc").mkdir()
    (tmp_path / "etc" / "passwd.jsonl").write_text("{}\n", encoding="utf-8")
    absolute = tmp_path / "abs"
    (tmp_path / "abs.jsonl").write_text("{}\n", encoding="utf-8")
    (project / f"{SID}x.jsonl").write_text("{}\n", encoding="utf-8")
    (project / f"{SID}\n.jsonl").write_text("{}\n", encoding="utf-8")
    extended = f"{SID}-0000"
    (project / f"{extended}.jsonl").write_text("{}\n", encoding="utf-8")
    upper_z = SID.upper() + "z"
    (project / f"{upper_z}.jsonl").write_text("{}\n", encoding="utf-8")

    for hostile in (
        f"{SID}/../x",
        "../../etc/passwd",
        str(absolute),
        f"{SID}x",
        f"{SID}\n",
        extended,
        upper_z,
    ):
        assert ca.locate(tmp_path, hostile) is None, hostile

    assert ca.locate(tmp_path, SID) is None  # no `<SID>.jsonl` itself


def test_read_activity_mtime_failure_is_unknown_not_an_exception(tmp_path, monkeypatch):
    transcript = _transcript(tmp_path)
    paths = ActivityPaths(transcript, tmp_path / "sub")

    def gone(path):
        raise OSError("gone")

    monkeypatch.setattr(Path, "lstat", gone)
    activity = ca.read_activity(paths, now=1.0)

    assert activity is not None
    assert activity.modified is None


def test_read_activity_does_not_follow_a_replacement_symlink_for_mtime(tmp_path, monkeypatch):
    transcript = _transcript(tmp_path)
    target = tmp_path / "target.jsonl"
    target.write_text("", encoding="utf-8")
    paths = ActivityPaths(transcript, tmp_path / "sub")
    read_tail = ca.read_tail

    def swapped(path):
        tail = read_tail(path)
        path.unlink()
        path.symlink_to(target)
        return tail

    monkeypatch.setattr(ca, "read_tail", swapped)
    activity = ca.read_activity(paths, now=1.0)

    assert activity is not None
    assert activity.modified is None


@pytest.mark.parametrize(
    "role, block",
    [
        ("assistant", {"type": "text", "text": "hello"}),
        ("assistant", {"type": "thinking", "thinking": "considering"}),
        ("assistant", {"type": "tool_use", "name": "Bash", "input": {}}),
        ("user", {"type": "tool_result", "tool_use_id": "one", "content": "done"}),
    ],
)
def test_real_events_supply_age_but_prompts_metadata_and_bad_dates_do_not(tmp_path, role, block):
    from datetime import UTC, datetime

    records = [
        {"type": role, "timestamp": "2026-01-01T00:00:14Z", "message": {"content": [block]}},
        {
            "type": "user",
            "timestamp": "2026-01-01T00:00:29Z",
            "message": {"content": [{"type": "text", "text": "prompt"}]},
        },
        {"type": "progress", "timestamp": "2026-01-01T00:00:29Z"},
        {
            "type": role,
            "timestamp": "2026-01-01T00:00:29Z",
            "message": {"content": [{"type": []}, {"type": {}}]},
        },
        {"type": [], "timestamp": "2026-01-01T00:00:29Z"},
        {"type": role, "timestamp": "broken", "message": {"content": [block]}},
        {"type": role, "timestamp": "2026-01-01T00:00:29", "message": {"content": [block]}},
        {"type": role, "message": {"content": [block]}},
        {"type": role, "timestamp": "2099-01-01T00:00:00Z", "message": {"content": [block]}},
    ]
    path = tmp_path / "session.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in records))
    os.utime(path, (1, 1))
    activity = ca.read_activity(ActivityPaths(path, tmp_path / "subagents"), now=1767225630)
    assert activity is not None
    assert activity.last_event_at == datetime(2026, 1, 1, 0, 0, 14, tzinfo=UTC)


def test_event_timestamp_is_found_even_after_recent_display_history_is_full():
    from datetime import UTC, datetime

    dated = json.dumps(
        {
            "type": "assistant",
            "timestamp": "2026-01-01T00:00:14Z",
            "message": {"content": [{"type": "thinking", "thinking": "work"}]},
        }
    )
    undated = _assistant(_tool("Read", file_path="/a.py"), _text("still working"))
    parsed = ca.parse_tail(_tail(dated, *([undated] * (RECENT_EVENTS + 1))), now=1767225630)
    assert parsed.last_event_at == datetime(2026, 1, 1, 0, 0, 14, tzinfo=UTC)
    assert len(parsed.recent) == RECENT_EVENTS


def test_recent_events_carry_the_time_of_their_record():
    from datetime import UTC, datetime

    def record(stamp: object, *blocks: dict[str, object]) -> str:
        data: dict[str, object] = {"type": "assistant", "message": {"content": list(blocks)}}
        if stamp is not None:
            data["timestamp"] = stamp
        return json.dumps(data)

    parsed = ca.parse_tail(
        _tail(
            record("2026-01-01T10:15:00Z", _tool("Read", file_path="/a.py")),
            record("2026-01-01T10:20:00+02:00", _text("later")),
            record("broken", _text("no usable time")),
            record(None, _text("no time")),
        )
    )
    assert [e.at for e in parsed.recent] == [
        datetime(2026, 1, 1, 10, 15, tzinfo=UTC),
        datetime(2026, 1, 1, 8, 20, tzinfo=UTC),
        None,
        None,
    ]


@pytest.mark.parametrize("kind", ["malformed", "oversized", "directory"])
def test_strict_adapter_rejects_invalid_session_records(tmp_path, kind):
    from jailbee.accounts.adapters.claude import MAX_SESSION_FILE_BYTES

    directory = tmp_path / "sessions"
    directory.mkdir()
    record = directory / "123.json"
    if kind == "directory":
        record.mkdir()
    else:
        record.write_bytes(b"{" if kind == "malformed" else b"x" * (MAX_SESSION_FILE_BYTES + 1))
    adapter = ClaudeAdapter()
    assert adapter.read_sessions(tmp_path) == []
    with pytest.raises((OSError, ValueError)):
        adapter.read_sessions_strict(tmp_path)


BACKGROUND_FIXTURES = Path(__file__).parent / "fixtures" / "transcripts" / "claude-background"
"""Sanitized excerpts of a real Claude Code 2.1.332 session: a background subagent
paused on request and finished, then the agent stopped while the JailBee inbox
monitor kept running; and a later turn that resumed that subagent."""

PAUSED = "paused-at-rest"
"""Not a file: `idle-after-paused-subagent.jsonl` without its queue records. That
session was about to wake for a notification, this one is at rest."""


def background_fixture(name: str) -> bytes:
    if name != PAUSED:
        return (BACKGROUND_FIXTURES / name).read_bytes()
    recorded = (BACKGROUND_FIXTURES / "idle-after-paused-subagent.jsonl").read_bytes()
    lines = recorded.splitlines(keepends=True)
    return b"".join(line for line in lines if json.loads(line)["type"] != "queue-operation")


def _background_session(tmp_path: Path, fixture: str, *, finished: bool) -> ActivityPaths:
    transcript = _transcript(tmp_path)
    transcript.write_bytes(background_fixture(fixture))
    subagents = transcript.parent / SID / "subagents"
    subagents.mkdir(parents=True)
    (subagents / "agent-a0000000000000001.jsonl").write_text("{}\n", encoding="utf-8")
    meta = {"agentType": "general-purpose", "requestShape": "background", "spawnDepth": 1}
    if finished:
        meta["finished"] = True
    (subagents / "agent-a0000000000000001.meta.json").write_text(json.dumps(meta))
    return ActivityPaths(transcript, subagents)


def test_a_finished_subagent_and_the_inbox_monitor_leave_background_clear(
    tmp_path: Path,
) -> None:
    paths = _background_session(tmp_path, PAUSED, finished=True)

    assert ca.read_activity(paths, now=1_000_000).background_clear is True


def test_a_prerelease_version_suffix_still_counts(tmp_path: Path) -> None:
    paths = _background_session(tmp_path, PAUSED, finished=True)
    text = paths.transcript.read_text(encoding="utf-8")
    paths.transcript.write_text(text.replace('"2.1.332"', '"2.1.340-beta.1"'))

    assert ca.read_activity(paths, now=1_000_000).background_clear is True


def _finished_turn(*names: str, padding: int = 0) -> bytes:
    """What Claude writes between two turn ends: queue operations and other records."""
    at = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
    turn = Turn(SID)
    records = turn.end(at)
    for name in names:
        if name == "user":
            records.append(turn.user(at, "Do this."))
        elif name == "tool":
            records += [turn.bash(at, "make", "t"), turn.result(at, "t", "x" * padding)]
        elif name == "end":
            records += turn.end(at)
        else:
            records.append(turn.queue(at, name))
    records += turn.end(at)
    return "".join(json.dumps(record) + "\n" for record in records).encode()


@pytest.mark.parametrize(
    ("records", "pending"),
    [
        (["user", "tool"], False),
        (["user", "enqueue", "tool"], True),
        (["user", "enqueue", "remove", "tool"], False),
        (["user", "enqueue", "enqueue", "remove", "tool"], True),
        (["user", "enqueue", "enqueue", "popAll", "tool"], False),
        (["user", "enqueue", "tool", "dequeue"], True),
        (["user", "enqueue", "dequeue", "tool"], True),  # A tool result starts no turn.
        (["dequeue", "user", "tool"], False),  # A woken turn: queued in the turn before.
        (["dequeue", "user", "enqueue", "dequeue"], True),
    ],
)
def test_input_left_behind_by_the_last_turn_is_pending(
    tmp_path: Path, records: list[str], pending: bool
) -> None:
    raw = _finished_turn(*records)
    assert ca.input_pending(raw) is pending
    assert ca.turn_end_background(raw) is not pending
    # Even without any subagent history, which alone would count as clear.
    transcript = _transcript(tmp_path)
    transcript.write_bytes(raw)
    paths = ActivityPaths(transcript, tmp_path / "none")
    activity = ca.read_activity(paths, now=1_000_000)
    assert activity is not None and activity.background_clear is not pending


def test_a_removal_lost_in_an_earlier_turn_does_not_block_for_ever() -> None:
    raw = _finished_turn("user", "enqueue", "dequeue", "enqueue", "end", "user", "tool")

    assert ca.input_pending(raw) is False


def test_a_compaction_settles_only_its_own_dequeue() -> None:
    assert ca.input_pending(_finished_turn("user", "enqueue", "dequeue"), compacted=True) is False
    raw = _finished_turn("user", "enqueue", "dequeue", "dequeue")
    assert ca.input_pending(raw, compacted=True) is True
    assert ca.input_pending(_finished_turn("user", "enqueue"), compacted=True) is True


def test_input_queued_early_in_a_long_turn_is_found(tmp_path: Path) -> None:
    transcript = _transcript(tmp_path)
    transcript.write_bytes(_finished_turn("user", "enqueue", "tool", padding=2 * ca.TAIL_BYTES))
    activity = ca.read_activity(ActivityPaths(transcript, tmp_path / "none"), now=1_000_000)
    assert activity is not None and activity.background_clear is False

    transcript.write_bytes(_finished_turn("user", "tool", padding=2 * ca.TAIL_BYTES))
    activity = ca.read_activity(ActivityPaths(transcript, tmp_path / "none"), now=1_000_000)
    assert activity is not None and activity.background_clear is True


def test_a_running_background_subagent_is_not_clear(tmp_path: Path) -> None:
    paths = _background_session(tmp_path, "idle-with-running-subagent.jsonl", finished=False)

    assert ca.read_activity(paths, now=1_000_000).background_clear is False


def test_a_turn_still_in_progress_proves_nothing(tmp_path: Path) -> None:
    paths = _background_session(tmp_path, PAUSED, finished=True)
    record = {
        "type": "assistant",
        "isSidechain": False,
        "message": {
            "content": [
                {
                    "type": "tool_use",
                    "id": "t1",
                    "name": "Agent",
                    "input": {"run_in_background": True},
                }
            ]
        },
    }
    with paths.transcript.open("a", encoding="utf-8") as out:
        out.write(json.dumps(record) + "\n")

    assert ca.read_activity(paths, now=1_000_000).background_clear is None


@pytest.mark.parametrize("version", [None, "2.1.159", "x", "2.1"])
def test_a_turn_end_from_an_unknown_claude_version_proves_nothing(
    tmp_path: Path, version: str | None
) -> None:
    # Before 2.1.160 an omitted pendingBackgroundAgentCount need not mean zero.
    paths = _background_session(tmp_path, PAUSED, finished=True)
    lines = paths.transcript.read_text(encoding="utf-8").splitlines()
    last = json.loads(lines[-1])
    assert last["subtype"] == "turn_duration"
    if version is None:
        del last["version"]
    else:
        last["version"] = version
    paths.transcript.write_text("\n".join([*lines[:-1], json.dumps(last)]) + "\n")

    assert ca.read_activity(paths, now=1_000_000).background_clear is None


def _edit_turn_end(paths: ActivityPaths, **fields: object) -> None:
    lines = paths.transcript.read_text(encoding="utf-8").splitlines()
    last = json.loads(lines[-1])
    assert last["subtype"] == "turn_duration"
    last.update(fields)
    paths.transcript.write_text("\n".join([*lines[:-1], json.dumps(last)]) + "\n")


def _append(paths: ActivityPaths, *records: dict[str, object]) -> None:
    with paths.transcript.open("a", encoding="utf-8") as out:
        for record in records:
            out.write(json.dumps(record) + "\n")


def test_a_running_workflow_is_not_clear(tmp_path: Path) -> None:
    # 2.1.332 counts a running Workflow here and omits pendingBackgroundAgentCount.
    paths = _background_session(tmp_path, PAUSED, finished=True)
    _edit_turn_end(paths, pendingWorkflowCount=1)

    assert ca.read_activity(paths, now=1_000_000).background_clear is False


def test_any_positive_pending_count_is_not_clear(tmp_path: Path) -> None:
    paths = _background_session(tmp_path, PAUSED, finished=True)
    _edit_turn_end(paths, pendingShellCount=2)

    assert ca.read_activity(paths, now=1_000_000).background_clear is False


@pytest.mark.parametrize("value", ["1", -1, True, None, 1.5, [1]])
def test_an_unreadable_pending_count_proves_nothing(tmp_path: Path, value: object) -> None:
    paths = _background_session(tmp_path, PAUSED, finished=True)
    _edit_turn_end(paths, pendingFutureThingCount=value)

    assert ca.read_activity(paths, now=1_000_000).background_clear is None


def test_explicit_zero_counts_stay_clear(tmp_path: Path) -> None:
    paths = _background_session(tmp_path, PAUSED, finished=True)
    _edit_turn_end(paths, pendingWorkflowCount=0, pendingBackgroundAgentCount=0)

    assert ca.read_activity(paths, now=1_000_000).background_clear is True


COMPACT_FIXTURES = Path(__file__).parent / "fixtures" / "transcripts" / "claude-compact"


@pytest.mark.parametrize("ending", ["tool result", "prompt", "other local command"])
def test_busy_activity_reads_only_the_normal_tail(tmp_path: Path, mocker, ending: str) -> None:
    paths = _background_session(tmp_path, PAUSED, finished=True)
    tool_result = {
        "type": "user",
        "sessionId": SID,
        "isSidechain": False,
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "x" * 4096}],
        },
    }
    _append(paths, *([tool_result] * 32))
    if ending == "prompt":
        _append(paths, {**tool_result, "message": {"role": "user", "content": "Keep going"}})
    elif ending == "other local command":
        records = [
            record
            for line in (COMPACT_FIXTURES / "manual.jsonl").read_bytes().splitlines()
            if (record := json.loads(line)).get("type") == "user"
            and not record.get("isCompactSummary")
        ]
        records[1]["message"]["content"] = records[1]["message"]["content"].replace(
            "/compact", "/cost"
        )
        _append(paths, *records)
    assert paths.transcript.stat().st_size > 64 * 1024
    read_tail = mocker.spy(ca, "read_tail")

    activity = ca.read_activity(paths, now=1_000_000)

    assert activity is not None and activity.background_clear is None
    read_tail.assert_called_once_with(paths.transcript)


def test_turn_end_scan_stops_at_new_work_even_with_an_old_compaction(mocker) -> None:
    compact = (COMPACT_FIXTURES / "manual.jsonl").read_bytes()
    busy = b'{"type":"user","message":{"role":"user","content":"Keep going"}}\n'
    loads = mocker.spy(ca.json, "loads")

    assert ca.turn_end_background(compact + busy) is None
    loads.assert_called_once_with(busy.rstrip(b"\n"))


def test_attachment_text_cannot_hint_a_compact_command(mocker) -> None:
    attachment = json.dumps(
        {"type": "attachment", "attachment": {"text": "<command-name>/compact</command-name>"}}
    ).encode()
    loads = mocker.spy(ca.json, "loads")

    ordinary = b'{"type":"attachment","attachment":{"text":"ordinary"}}'
    assert ca.turn_end_background(b"\n".join([attachment, *([ordinary] * 19)])) is None
    assert loads.call_count == 2  # last attachment and the single candidate line


@pytest.mark.parametrize(("pending", "expected"), [(0, True), (1, False)])
def test_manual_compaction_preserves_the_previous_turn_end(pending: int, expected: bool) -> None:
    turn_end, _, compact = (COMPACT_FIXTURES / "manual.jsonl").read_bytes().partition(b"\n")
    record = json.loads(turn_end)
    if pending:
        record["pendingBackgroundAgentCount"] = pending
    assert ca.turn_end_background(json.dumps(record).encode() + b"\n" + compact) is expected


@pytest.mark.parametrize("broken", ["parentUuid", "sessionId", "isMeta"])
def test_clipped_summary_with_broken_echo_reads_only_normal_tail(
    tmp_path: Path, mocker, broken: str
) -> None:
    records = [
        json.loads(line) for line in (COMPACT_FIXTURES / "manual.jsonl").read_bytes().splitlines()
    ]
    summary = next(record for record in records if record.get("isCompactSummary"))
    summary["message"]["content"] = "x" * 180_000
    caveat = next(record for record in records if record.get("isMeta") is True)
    command = next(
        record for record in records if "/compact</command-name>" in str(record.get("message"))
    )
    target = caveat if broken == "isMeta" else command
    target[broken] = False if broken == "isMeta" else "broken"
    transcript = tmp_path / "session.jsonl"
    transcript.write_text("".join(json.dumps(record) + "\n" for record in records))
    paths = ActivityPaths(transcript, tmp_path / "subagents")
    read_tail = mocker.spy(ca, "read_tail")

    ca.read_activity(paths, now=1_800_000_000)

    read_tail.assert_called_once_with(transcript)


def test_large_compaction_keeps_boundary_and_turn_end_visible(tmp_path: Path) -> None:
    project = tmp_path / "project"
    subagents = project / "subagents"
    subagents.mkdir(parents=True)
    source = next((COMPACT_FIXTURES / "subagents").glob("agent-*.jsonl"))
    (subagents / source.name).write_bytes(source.read_bytes())
    transcript = project / "session.jsonl"
    records = [
        json.loads(line) for line in (COMPACT_FIXTURES / "manual.jsonl").read_bytes().splitlines()
    ]
    # The captured session's unredacted tail was ~190 kB; restore that scale
    # without exposing the summary or the tool/file contents.
    summary = next(record for record in records if record.get("isCompactSummary"))
    summary["message"]["content"] = "x" * 180_000
    transcript.write_text("".join(json.dumps(record) + "\n" for record in records))
    paths = ActivityPaths(transcript, subagents)
    now = 1_800_000_000
    assert ca.read_activity(paths, now=now).background_clear is True
    assert latest_compaction(paths, records[0]["sessionId"], now=now, window=None) is not None


def test_automatic_compaction_cannot_confirm_a_manual_request(tmp_path: Path) -> None:
    transcript = tmp_path / "session.jsonl"
    raw = (COMPACT_FIXTURES / "manual.jsonl").read_bytes()
    transcript.write_bytes(raw.replace(b'"trigger":"manual"', b'"trigger":"auto"'))
    paths = ActivityPaths(transcript, tmp_path / "subagents")
    session_id = json.loads(raw.splitlines()[0])["sessionId"]
    assert latest_compaction(paths, session_id, now=1_800_000_000, window=None) is None


@pytest.mark.parametrize("missing_both", [False, True], ids=["renamed-parent", "both-missing"])
def test_compaction_requires_a_link_to_the_finished_turn(missing_both: bool) -> None:
    records = [
        json.loads(line) for line in (COMPACT_FIXTURES / "manual.jsonl").read_bytes().splitlines()
    ]
    boundary = next(record for record in records if "logicalParentUuid" in record)
    if missing_both:
        del records[0]["uuid"]
        del boundary["logicalParentUuid"]
    else:
        boundary["logicalParentUuid"] = "other-turn"
    raw = b"\n".join(json.dumps(record).encode() for record in records) + b"\n"
    assert ca.turn_end_background(raw) is None


@pytest.mark.parametrize("fields", [{"sessionId": SID}, {"isSidechain": True}])
def test_compaction_requires_a_main_turn_end_from_the_same_session(
    fields: dict[str, object],
) -> None:
    turn_end, _, compact = (COMPACT_FIXTURES / "manual.jsonl").read_bytes().partition(b"\n")
    record = json.loads(turn_end)
    record.update(fields)

    assert ca.turn_end_background(json.dumps(record).encode() + b"\n" + compact) is None


@pytest.mark.parametrize("later", ["attachment", "queue-operation", "assistant", "unknown"])
def test_manual_compaction_does_not_hide_new_work(later: str) -> None:
    compact = (COMPACT_FIXTURES / "manual.jsonl").read_bytes()
    record = {
        "type": later,
        "isSidechain": False,
        "sessionId": "00000001-0000-4000-8000-000000000001",
        "timestamp": "2026-12-09T10:22:42Z",
        "parentUuid": "row-28",
        "uuid": "later",
        "attachment": {"type": "environment"},
    }
    assert ca.turn_end_background(compact + json.dumps(record).encode() + b"\n") is None


TRAILING_METADATA: list[dict[str, object]] = [
    {
        "type": "api-request-route",
        "provider": "customEndpoint",
        "credential": "token",
        "sessionId": SID,
    },
    {"type": "last-prompt", "lastPrompt": "ok", "sessionId": SID},
    {"type": "ai-title", "aiTitle": "Fix things", "sessionId": SID},
    {"type": "cost-state", "sessionId": SID},
    {"type": "system", "subtype": "away_summary", "isSidechain": False, "content": "x"},
    {"type": "bridge-session", "sessionId": SID},
    *(
        {"type": kind, "sessionId": SID}
        for kind in (
            "mode",
            "atis-latch",
            "permission-mode",
            "session-owner",
            "artifact-comment-monitor",
            "artifact-autoreact-ledger",
            "tools-used",
            "custom-title",
            "agent-name",
            "continued-in",
            "history-suppression",
            "frame-link",
        )
    ),
    *(
        {"type": "system", "subtype": subtype, "isSidechain": False}
        for subtype in ("bridge_status", "informational", "local_command")
    ),
]


@pytest.mark.parametrize(
    ("fixture", "finished", "expected"),
    [
        (PAUSED, True, True),
        ("idle-with-running-subagent.jsonl", False, False),
    ],
)
def test_metadata_written_after_the_turn_end_does_not_hide_it(
    tmp_path: Path, fixture: str, finished: bool, expected: bool
) -> None:
    paths = _background_session(tmp_path, fixture, finished=finished)
    _append(paths, *TRAILING_METADATA)

    assert ca.read_activity(paths, now=1_000_000).background_clear is expected


@pytest.mark.parametrize(
    "record",
    [
        {"type": "queue-operation"},
        {"type": "api-request-shape"},
        {"type": "api-request-blob"},
        {"type": "api-request"},
        {"type": "attachment"},
        {"type": "file-history-snapshot"},
        {"type": "system", "subtype": "scheduled_task_fire"},
        {"type": "some-future-record"},
        {"type": "system", "subtype": "some_future_subtype"},
        {"type": "system"},
        {"sessionId": SID},
    ],
)
def test_anything_but_known_metadata_after_the_turn_end_proves_nothing(
    tmp_path: Path, record: dict[str, object]
) -> None:
    # Turn starters can precede the new turn's user record by tens of seconds,
    # and an unknown record type cannot be told apart from one.
    paths = _background_session(tmp_path, PAUSED, finished=True)
    _append(paths, {"sessionId": SID, **record})

    assert ca.read_activity(paths, now=1_000_000).background_clear is None


def test_a_started_workflow_without_a_turn_end_proves_nothing(tmp_path: Path) -> None:
    transcript = _transcript(tmp_path)
    transcript.write_text("{}\n", encoding="utf-8")
    subagents = transcript.parent / SID / "subagents"
    workflow = subagents / "workflows" / "wf_abc123"
    workflow.mkdir(parents=True)
    (workflow / "agent-a1.jsonl").write_text("{}\n", encoding="utf-8")

    assert ca.read_activity(ActivityPaths(transcript, subagents), now=0).background_clear is None


def test_an_empty_workflows_directory_is_no_history(tmp_path: Path) -> None:
    transcript = _transcript(tmp_path)
    transcript.write_text("{}\n", encoding="utf-8")
    subagents = transcript.parent / SID / "subagents"
    (subagents / "workflows").mkdir(parents=True)

    assert ca.read_activity(ActivityPaths(transcript, subagents), now=0).background_clear is True


def test_an_attachment_led_turn_without_a_user_record_proves_nothing(tmp_path: Path) -> None:
    paths = _background_session(tmp_path, PAUSED, finished=True)
    _append(
        paths,
        {"type": "attachment", "sessionId": SID},
        {"type": "assistant", "isSidechain": False, "message": {"content": []}},
    )

    assert ca.read_activity(paths, now=1_000_000).background_clear is None


def test_an_unreadable_workflows_directory_without_a_turn_end_proves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transcript = _transcript(tmp_path)
    transcript.write_text("{}\n", encoding="utf-8")
    subagents = transcript.parent / SID / "subagents"
    workflows = subagents / "workflows"
    workflows.mkdir(parents=True)
    real_scandir = os.scandir

    def scandir(path: object) -> object:
        if Path(str(path)) == workflows:
            raise PermissionError(str(path))
        return real_scandir(path)  # type: ignore[arg-type]  # str | PathLike at runtime

    monkeypatch.setattr(ca.os, "scandir", scandir)

    assert ca.read_activity(ActivityPaths(transcript, subagents), now=0).background_clear is None


@pytest.mark.parametrize("tail", ['{"type": "attachment", "sessi', "[1, 2]"])
def test_a_partly_written_or_odd_line_after_the_turn_end_proves_nothing(
    tmp_path: Path, tail: str
) -> None:
    # A record still being written may be the start of a new turn.
    paths = _background_session(tmp_path, PAUSED, finished=True)
    with paths.transcript.open("a", encoding="utf-8") as out:
        out.write(tail + "\n")

    assert ca.read_activity(paths, now=1_000_000).background_clear is None


@pytest.mark.parametrize("answer", [False, True])
def test_question_source_is_observed_until_a_real_user_reply(tmp_path, answer):
    path = tmp_path / "session.jsonl"
    question = "\u2753 **Q1** - **Deploy?**: Ship it?\na) Deploy\nb) Wait\n\u27a1\ufe0f a: Ready"
    records = [
        {
            "type": "assistant",
            "uuid": "record-1",
            "message": {"id": "message-1", "content": [_text(question)]},
        },
        {
            "type": "user",
            "message": {"content": [{"type": "tool_result", "tool_use_id": "t", "content": "ok"}]},
        },
        {
            "type": "user",
            "message": {"content": [_text("<system-reminder>Not a user answer</system-reminder>")]},
        },
    ]
    if answer:
        records.append({"type": "user", "message": {"content": "Q1: a"}})
    path.write_text("\n".join(json.dumps(record) for record in records) + "\n")
    activity = ca.read_activity(ActivityPaths(path, tmp_path / "subagents"), now=1800000000)
    assert activity.questions_known is True
    assert activity.question_source == (None if answer else "message-1")
    assert activity.question_title == (None if answer else "Deploy?")


@pytest.mark.parametrize(
    "question",
    [
        "```\n\u2753 **Q1** - **Example**: Ignore\n```",
        "Mention \u2753 **Q1** - **Example**: Ignore",
        "\u2753 **Q1** - **Broken**: Ignore\na) Yes\na) Duplicate",
        "\u2753 **Q1** - **Broken**: Ignore\na) Yes\n\u27a1\ufe0f ",
    ],
)
def test_non_question_examples_do_not_create_notification_sources(tmp_path, question):
    path = tmp_path / "session.jsonl"
    path.write_text(
        json.dumps(
            {
                "type": "assistant",
                "uuid": "record",
                "message": {"id": "message", "content": [_text(question)]},
            }
        )
        + "\n"
    )
    activity = ca.read_activity(ActivityPaths(path, tmp_path / "subagents"), now=1800000000)
    assert activity.question_source is None


def test_an_absurd_question_number_is_ignored_without_aborting_the_tail(tmp_path):
    from jailbee.transcripts.questions import question_title

    huge = "❓ **Q" + "9" * 5000 + "** - **Huge**: Ignore\na) Yes"
    valid = "❓ **Q2** - **Deploy?**: Ship it?\na) Deploy"
    assert question_title(huge) is None
    assert question_title(huge + "\n" + valid) == "Deploy?"
    assert question_title("❓ **Q" + "1" * 17 + "** - **Long**: Ignore") is None
    path = tmp_path / "session.jsonl"
    record = {"type": "assistant", "uuid": "r", "message": {"id": "m", "content": [_text(huge)]}}
    path.write_text(json.dumps(record) + "\n")
    activity = ca.read_activity(ActivityPaths(path, tmp_path / "subagents"), now=1800000000)
    assert activity.question_title is None


@pytest.mark.parametrize(
    ("text", "limit", "expected"),
    [
        ("  a \n\t b  ", 10, "a b"),
        ("abcdef", 6, "abcdef"),
        ("abcdefg", 6, "abcde…"),
        ("ab   cd   ef   gh", 6, "ab cd…"),
        ("a \x00 b", 10, "a  b"),  # a control character goes after the collapse
        ("a\u2028b\x85c", 10, "a b c"),  # Unicode line breaks are whitespace
        ("\x00" * 50 + "abc", 4, "abc"),
        (" " * 50 + "x" * 3, 3, "xxx"),
        ("ab" + " " * 40 + "cd" * 20, 5, "ab c…"),
    ],
)
def test_one_line_collapses_filters_and_cuts(text: str, limit: int, expected: str) -> None:
    assert ca.one_line(text, limit) == expected


class _ReadCounter(str):
    """A text that records how much of it is read: slices by their length,
    and any whole-text method as the full length."""

    read: int

    def __new__(cls, value: str) -> _ReadCounter:
        text = super().__new__(cls, value)
        text.read = 0
        return text

    def __getitem__(self, key: object) -> str:
        piece = str.__getitem__(self, key)  # type: ignore[index]  # str accepts what the caller passes
        self.read += len(piece)
        return piece

    def _whole(self) -> None:
        self.read += len(self)

    def split(self, *args: object, **kwargs: object) -> list[str]:
        self._whole()
        return str(self).split(*args, **kwargs)  # type: ignore[arg-type]  # forwarded unchanged

    def __iter__(self) -> Iterator[str]:
        self._whole()
        return iter(str(self))


def test_one_line_of_a_huge_argument_reads_only_what_it_shows() -> None:
    # A Write or Bash input can be megabytes; the summary keeps a few dozen
    # characters, so the work must not grow with the whole text.
    text = _ReadCounter("word " * 4_000_000)
    assert ca.one_line(text, 40) == ("word " * 8)[:39] + "…"
    assert text.read <= 1024, f"read {text.read} characters for a 40-character summary"


def test_question_headers_follow_the_shared_corpus_with_sub_numbers():
    from jailbee.transcripts.questions import question_title

    corpus = json.loads((Path(__file__).parent / "fixtures" / "question_headers.json").read_text())
    assert question_title(corpus["text"]) == corpus["first_title"]
    for case in corpus["cases"]:
        assert question_title(case["line"]) == case["title"], case["line"]


def _real_record(model: object, *, stamp: str, sidechain: bool = False, **extra: object) -> str:
    """An assistant record as Claude Code writes it: uuid, timestamp, message with model."""
    return json.dumps(
        {
            "parentUuid": "p",
            "isSidechain": sidechain,
            "type": "assistant",
            "uuid": f"u-{stamp}",
            "timestamp": stamp,
            "message": {
                "id": f"msg_{stamp}",
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": [{"type": "text", "text": "ok"}],
                "usage": {"input_tokens": 1, "output_tokens": 2},
            },
            **extra,
        }
    )


def test_the_latest_real_model_is_recorded_and_synthetic_or_unknown_records_ignored(
    tmp_path: Path,
) -> None:
    transcript = _transcript(tmp_path)
    paths = ActivityPaths(transcript, tmp_path / "subagents")
    lines = [
        _real_record("claude-opus-4-1-20250805", stamp="2026-11-30T10:00:00.000Z"),
        json.dumps(
            {
                "type": "user",
                "timestamp": "2026-11-30T10:00:01.000Z",
                "message": {
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": "t", "content": "x"}],
                },
            }
        ),
        _real_record("claude-sonnet-4-5-20250929", stamp="2026-11-30T10:00:02.000Z"),
        json.dumps({"type": "summary", "summary": "s", "leafUuid": "u"}),
        json.dumps({"type": "file-history-snapshot", "messageId": "m", "snapshot": {}}),
        # A subagent's model on the main transcript is not the session's.
        _real_record("claude-haiku-4-5", stamp="2026-11-30T10:00:03.000Z", sidechain=True),
        # Claude Code's own records: an interrupt and an API error.
        _real_record("<synthetic>", stamp="2026-11-30T10:00:04.000Z"),
        _real_record("<synthetic>", stamp="2026-11-30T10:00:05.000Z", isApiErrorMessage=True),
        _real_record(None, stamp="2026-11-30T10:00:06.000Z"),
        "not json at all",
    ]
    transcript.write_text("\n".join(lines) + "\n")

    activity = ca.read_activity(paths, now=2_000_000_000.0)

    assert activity is not None and activity.model == "claude-sonnet-4-5-20250929"


def test_a_transcript_without_a_real_reply_has_no_model(tmp_path: Path) -> None:
    transcript = _transcript(tmp_path)
    paths = ActivityPaths(transcript, tmp_path / "subagents")
    transcript.write_text(
        _real_record("<synthetic>", stamp="2026-11-30T10:00:04.000Z")
        + "\n"
        + _real_record(42, stamp="2026-11-30T10:00:05.000Z")
        + "\n"
    )

    activity = ca.read_activity(paths, now=2_000_000_000.0)

    assert activity is not None and activity.model is None


def _usage_record(
    cache_creation: object = ...,
    *,
    sidechain: bool = False,
    model: str = "claude-opus-4-5",
    **extra: object,
) -> str:
    """An assistant record shaped like Claude Code's, with real usage keys."""
    usage: dict[str, object] = {
        "input_tokens": 6,
        "cache_creation_input_tokens": 300,
        "cache_read_input_tokens": 52000,
        "output_tokens": 120,
        "service_tier": "standard",
    }
    if cache_creation is not ...:
        usage["cache_creation"] = cache_creation
    record: dict[str, object] = {
        "type": "assistant",
        "timestamp": "2026-11-30T10:00:00.000Z",
        "isSidechain": sidechain,
        "message": {
            "id": "msg_01",
            "role": "assistant",
            "model": model,
            "content": [{"type": "text", "text": "ok"}],
            "usage": usage,
        },
    }
    record.update(extra)
    return json.dumps(record)


def _w(five: object, hour: object) -> dict[str, object]:
    return {"ephemeral_5m_input_tokens": five, "ephemeral_1h_input_tokens": hour}


_TRAILERS = (
    json.dumps({"type": "summary", "summary": "s", "leafUuid": "u"}),
    json.dumps({"type": "file-history-snapshot", "messageId": "m", "snapshot": {}}),
    json.dumps(
        {"type": "system", "subtype": "stop_hook_summary", "timestamp": "2026-11-30T10:01Z"}
    ),
    "not json at all",
)


@pytest.mark.parametrize(
    ("records", "expected"),
    [
        ([_usage_record(_w(347, 0))], 300.0),
        ([_usage_record(_w(0, 30695))], 3600.0),
        # Both written in one turn: 1h wins.
        ([_usage_record(_w(120, 4000))], 3600.0),
        # The last cache-writing turn decides, whichever TTL it used.
        ([_usage_record(_w(0, 900)), _usage_record(_w(50, 0))], 300.0),
        ([_usage_record(_w(50, 0)), _usage_record(_w(0, 900))], 3600.0),
        # Turns that wrote nothing (a pure cache read) do not decide.
        ([_usage_record(_w(0, 900)), _usage_record(_w(0, 0))], 3600.0),
        ([_usage_record(_w(0, 900)), _usage_record(...)], 3600.0),
        # A subagent's writes are not the session's.
        ([_usage_record(_w(0, 900)), _usage_record(_w(50, 0), sidechain=True)], 3600.0),
        # Claude Code's own records carry no real usage.
        ([_usage_record(_w(0, 900)), _usage_record(_w(50, 0), model="<synthetic>")], 3600.0),
        ([_usage_record(_w(0, 900)), _usage_record(_w(50, 0), isApiErrorMessage=True)], 3600.0),
        # Missing, empty or malformed data: no TTL recorded.
        ([_usage_record(...)], None),
        ([_usage_record(_w(0, 0))], None),
        ([_usage_record({})], None),
        ([_usage_record(None)], None),
        ([_usage_record("1h")], None),
        ([_usage_record(_w("5", True))], None),
        ([_usage_record(_w(-3, None))], None),
        ([], None),
    ],
)
def test_the_cache_write_ttl_comes_from_the_last_cache_writing_turn(
    records: list[str], expected: float | None
) -> None:
    tail = ca.parse_tail(_tail(*records, *_TRAILERS))

    assert tail.cache_write_ttl_seconds == expected


def test_litellm_zero_cache_write_keeps_alias_for_cache_resolution() -> None:
    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.dashboard.model import ContainerInfo, RepoGroup
    from jailbee.dashboard.prompt_cache import annotate_cache_ttl

    records = [
        json.dumps({"type": "user", "message": {"role": "user", "content": "Hello"}}),
        _usage_record(_w(0, 0), model="jb.codex.capable"),
        json.dumps(
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": "tool-1", "content": "done"}
                    ],
                },
            }
        ),
        *_TRAILERS,
    ]
    parsed = ca.parse_tail(_tail(*records))
    info = ContainerInfo("x", "Running", "strict", None, None, repo="a")
    info.agent_status = (
        AgentSummary(
            "claude",
            "idle",
            None,
            None,
            1,
            sessions=(
                SessionMark(
                    "idle",
                    model=parsed.model,
                    cache_write_ttl_seconds=parsed.cache_write_ttl_seconds,
                ),
            ),
        ),
    )
    annotate_cache_ttl(
        [RepoGroup("a", "/a", None, [info])], (), {"jb.codex.capable": "chatgpt/gpt-5"}
    )
    assert info.agent_status[0].sessions[0].cache_ttl_seconds == 1800


def test_the_cache_write_ttl_reaches_the_activity(tmp_path: Path) -> None:
    transcript = _transcript(tmp_path)
    transcript.write_text("\n".join([_usage_record(_w(0, 9000)), *_TRAILERS]) + "\n")

    activity = ca.read_activity(ActivityPaths(transcript, tmp_path / "subagents"), now=2e9)

    assert activity is not None and activity.cache_write_ttl_seconds == 3600.0


@pytest.mark.parametrize(
    "ignored",
    [
        {"type": "progress", "message": {"model": "claude-haiku-4-5"}},
        {"type": "assistant", "isApiErrorMessage": True, "message": {"model": "claude-haiku-4-5"}},
        {"type": "assistant", "message": {"model": ca.SYNTHETIC_MODEL}},
        {"type": "assistant", "isSidechain": True, "message": {"model": "claude-haiku-4-5"}},
    ],
)
def test_first_response_model_ignores_non_response_records(tmp_path, ignored):
    path = tmp_path / "session.jsonl"
    first = _real_record("claude-opus-4-6", stamp="2026-01-01T00:00:00Z")
    latest = _real_record("claude-sonnet-4-6", stamp="2026-01-01T00:00:00Z")
    path.write_text(
        json.dumps(ignored)
        + "\n"
        + first
        + "\n"
        + latest
        + "\n"
        + json.dumps({"type": "unknown"})
        + "\n"
    )
    activity = ca.read_activity(ActivityPaths(path, tmp_path / "subagents"), now=2e9)
    assert activity is not None
    assert activity.first_model == "claude-opus-4-6"
    assert activity.model == "claude-sonnet-4-6"


def test_first_response_model_does_not_infer_a_baseline_from_a_truncated_prefix(tmp_path):
    path = tmp_path / "session.jsonl"
    latest = _real_record("claude-opus-4-5", stamp="2026-01-01T00:00:00Z")
    path.write_text(
        json.dumps({"type": "user", "message": {"content": "x" * ca.TAIL_BYTES}})
        + "\n"
        + latest
        + "\n"
    )
    activity = ca.read_activity(ActivityPaths(path, tmp_path / "subagents"), now=2e9)
    assert activity is not None
    assert activity.first_model is None
    assert activity.model == "claude-opus-4-5"


def test_first_model_comes_from_prefix_not_tail(tmp_path):
    path = tmp_path / "session.jsonl"
    first = _real_record("claude-opus-4-6", stamp="2026-01-01T00:00:00Z")
    side = _real_record("claude-haiku-4-5", stamp="2026-01-01T00:00:00Z", sidechain=True)
    latest = _real_record("claude-opus-4-5", stamp="2026-01-01T00:00:00Z")
    path.write_text(side + "\n" + first + "\n" + " \n" * 40000 + latest + "\n")
    activity = ca.read_activity(ActivityPaths(path, tmp_path / "subagents"), now=2e9)
    assert activity.first_model == "claude-opus-4-6"
    assert activity.model == "claude-opus-4-5"


def test_paused_capture_keeps_the_same_synthetic_inbox_message_id() -> None:
    records = map(json.loads, background_fixture("idle-after-paused-subagent.jsonl").splitlines())
    report = next(record for record in records if record.get("toolUseResult", {}).get("stdout"))

    expected = "message-20261205190543-0001"
    assert report["toolUseResult"]["stdout"].strip() == expected
    assert report["message"]["content"][0]["content"].strip() == expected


def test_a_recorded_turn_that_a_notification_is_about_to_follow_is_not_idle(
    tmp_path: Path,
) -> None:
    # Really observed: a Monitor event was enqueued and taken from the queue in the
    # last turn, and the turn that it starts is not on disk yet.
    paths = _background_session(tmp_path, "idle-after-paused-subagent.jsonl", finished=True)
    raw = paths.transcript.read_bytes()
    assert ca.input_pending(raw) is True
    assert ca.turn_end_background(raw) is False
    settled = _background_session(tmp_path / "settled", PAUSED, finished=True)
    assert ca.turn_end_background(settled.transcript.read_bytes()) is True


@pytest.mark.parametrize(
    ("padding", "whole", "size"),
    [
        (ca.TAIL_BYTES, True, ca.COMPACTION_TAIL_BYTES),
        (2 * ca.COMPACTION_TAIL_BYTES, True, ca.TURN_TAIL_BYTES),
        (ca.TURN_TAIL_BYTES + 1, False, ca.TURN_TAIL_BYTES),
    ],
)
def test_the_last_turn_is_read_from_its_start_or_said_to_be_cut(
    tmp_path: Path, padding: int, whole: bool, size: int
) -> None:
    transcript = tmp_path / "session.jsonl"
    before = _finished_turn("user", padding=ca.COMPACTION_TAIL_BYTES)
    transcript.write_bytes(before + _finished_turn("user", "enqueue", "tool", padding=padding))

    tail = ca.read_last_turn(transcript)

    assert tail is not None and tail.whole_turn is whole
    assert len(tail.raw) <= size
    assert ca.input_pending(tail.raw) is whole


def _sidechain(raw: bytes) -> bytes:
    records = [json.loads(line) for line in raw.splitlines()]
    return b"".join(json.dumps({**r, "isSidechain": True}).encode() + b"\n" for r in records)


def test_records_of_a_sidechain_say_nothing_about_the_main_queue() -> None:
    raw = _finished_turn("user", "enqueue", "dequeue")
    assert ca.input_pending(raw) is True
    # Neither its prompt nor its turn end settles what the main agent has taken.
    prompt = _sidechain(_finished_turn("user"))
    lines = raw.splitlines(keepends=True)
    assert ca.input_pending(b"".join([*lines[:-1], prompt, lines[-1]])) is True


def test_a_sidechain_neither_opens_nor_counts_for_a_snapshot_repeat() -> None:
    def snapshot(**marks: bool) -> dict[str, object]:
        body = {"messageId": "m", "trackedFileBackups": {}, **marks}
        kind = "file-history-snapshot"
        return {"type": kind, "messageId": "m", "snapshot": body, "isSnapshotUpdate": False}

    end = {"type": "system", "subtype": "turn_duration", "version": "2.1.357"}
    prompt = {"type": "user", "uuid": "m", "message": {"role": "user", "content": "x"}}
    repeat = snapshot(hasUntrackedChanges=True)
    counted = {**end, "pendingBackgroundAgentCount": 1}

    def kept(*records: dict[str, object]) -> int:
        raw = b"".join(json.dumps(r).encode() + b"\n" for r in records)
        return len(records) - len(ca.without_subagent_snapshots(raw).splitlines())

    side = {"isSidechain": True}
    assert kept(snapshot(), prompt, counted, repeat) == 1
    assert kept(snapshot(), {**prompt, **side}, counted, repeat) == 0
    assert kept(snapshot(), prompt, end, {**counted, **side}, repeat) == 0
