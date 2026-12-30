"""The reader that turns live sessions into activity, and how it is worded."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from jailbee import agent_activity as aa
from jailbee.accounts.adapters import base
from jailbee.accounts.models import ActivityEvent, ActivityPaths, AgentActivity, AgentSession
from jailbee.agent_status import AgentSummary, match_sessions
from jailbee.procstat import ProcSample

NOW = datetime(2026, 10, 6, 12, 0, tzinfo=UTC)
HOME = Path("/shared/claude")
_CANNED = AgentActivity("Bash  ls", "hi", 1)


def _session(sid: str | None = "sid-1", agent: str = "claude") -> AgentSession:
    return AgentSession(agent, 10, 500, "busy", None, None, None, session_id=sid)


class _Adapter:
    """Records what the reader asks, answers with canned activity."""

    name = "claude"

    def __init__(self, activity: AgentActivity | None = _CANNED) -> None:
        self.activity = activity
        self.locates = 0
        self.reads = 0
        self.locatable = True

    def locate_activity(self, config_home: Path, session: AgentSession) -> ActivityPaths | None:
        self.locates += 1
        if not self.locatable:
            return None
        return ActivityPaths(config_home / "t.jsonl", config_home / "sub")

    def read_activity(self, paths: ActivityPaths, *, now: float) -> AgentActivity | None:
        self.reads += 1
        return self.activity


@pytest.fixture
def adapter(monkeypatch: pytest.MonkeyPatch) -> _Adapter:
    fake = _Adapter()
    monkeypatch.setattr(base, "get_adapter", lambda name: fake)
    return fake


def _lookup(reader: aa.ActivityReader, procs: dict[int, ProcSample] | None = None) -> Any:
    return reader.lookup_for(
        {("c", "claude"): HOME}, lambda container: procs if procs is not None else {}
    )


@pytest.mark.parametrize(
    ("args", "tokens", "window"),
    [
        (("claude", "--model", "opus[1m]"), 100000, 1000000),
        (("claude", "--model=opus[1m]"), 100000, 1000000),
        (("claude", "-p", "use opus[1m]"), 100000, 200000),
        (("claude",), 200001, 1000000),
        (None, 100000, None),
        (None, 200001, 1000000),
    ],
)
def test_session_window_from_process_and_context(
    adapter: _Adapter, args: tuple[str, ...] | None, tokens: int, window: int | None
) -> None:
    adapter.activity = AgentActivity(None, None, context_tokens=tokens)
    lookup = aa.ActivityReader().lookup_for(
        {("c", "claude"): HOME}, lambda _: {}, cmdline=lambda _: args
    )
    activity = lookup("c", _session(), 1010)
    assert activity is not None and activity.context_window == window


def test_gathered_activity_carries_first_typed_session_title(
    adapter: _Adapter, tmp_path: Path
) -> None:
    import json

    from jailbee.agent_status import summarize

    transcript = tmp_path / "t.jsonl"
    transcript.write_text(
        json.dumps(
            {
                "type": "user",
                "uuid": "u1",
                "message": {"role": "user", "content": "Review the deployment plan"},
            }
        )
        + "\n"
    )
    reader = aa.ActivityReader()
    lookup = reader.lookup_for({("c", "claude"): tmp_path}, lambda _: {})
    activity = lookup("c", _session(), 1010)
    assert activity is not None
    summary = summarize([_session()], session_activity={(10, 500): activity})[0]
    assert summary.sessions[0].title == "Review the deployment plan"
    assert summary.sessions[0].title_is_fallback is True


def test_an_agent_given_title_is_not_a_fallback(adapter: _Adapter, tmp_path: Path) -> None:
    import json

    from jailbee.agent_status import summarize

    (tmp_path / "t.jsonl").write_text(
        json.dumps({"type": "ai-title", "aiTitle": "Review deployment"}) + "\n"
    )
    lookup = aa.ActivityReader().lookup_for({("c", "claude"): tmp_path}, lambda _: {})
    activity = lookup("c", _session(), 1010)
    assert activity is not None
    mark = summarize([_session()], session_activity={(10, 500): activity})[0].sessions[0]
    assert (mark.title, mark.title_is_fallback) == ("Review deployment", False)


def test_live_session_without_a_prompt_uses_its_recorded_profile(
    adapter: _Adapter, tmp_path: Path
) -> None:
    (tmp_path / "t.jsonl").write_text("{}\n")
    lookup = aa.ActivityReader().lookup_for({("c", "claude"): tmp_path}, lambda _: {})
    activity = lookup("c", replace(_session(), profile="codex"), 1010)
    assert activity is not None and activity.session_title == "Codex session"


def test_title_read_failure_does_not_hide_activity(
    adapter: _Adapter, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.transcripts import base as transcripts

    (tmp_path / "t.jsonl").write_text("{}\n")

    class BrokenSource:
        def session_info(self, session_id: str, path: Path) -> None:
            raise ValueError("bad title")

    monkeypatch.setattr(transcripts, "get_source", lambda agent: BrokenSource())
    lookup = aa.ActivityReader().lookup_for({("c", "claude"): tmp_path}, lambda _: {})
    result = lookup("c", _session(), 1)
    assert result is not None
    assert result.last_tool == "Bash  ls"


def test_growing_transcript_title_reads_are_rate_limited(
    adapter: _Adapter, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from jailbee.transcripts import base as transcripts

    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}\n")
    calls = []

    class Source:
        def session_info(self, session_id: str, path: Path) -> Any:
            calls.append(path)
            return SimpleNamespace(title="Review deployment", title_is_fallback=False)

    monkeypatch.setattr(transcripts, "get_source", lambda agent: Source())
    now = [0.0]
    reader = aa.ActivityReader(monotonic=lambda: now[0])
    lookup = reader.lookup_for({("c", "claude"): tmp_path}, lambda _: {})
    first = lookup("c", _session(), 1)
    assert first is not None and first.session_title == "Review deployment"
    for seconds in (1, 10, 29):
        now[0] = seconds
        with transcript.open("a") as stream:
            stream.write("{}\n")
        updated = lookup("c", _session(), 1)
        assert updated is not None and updated.session_title == "Review deployment"
    assert calls == [transcript]
    now[0] = 30
    lookup("c", _session(), 1)
    assert calls == [transcript, transcript]


def test_custom_title_appended_after_fallback(adapter: _Adapter, tmp_path: Path) -> None:
    import json

    transcript = tmp_path / "t.jsonl"
    transcript.write_text(
        json.dumps(
            {"type": "user", "uuid": "u1", "message": {"role": "user", "content": "Initial prompt"}}
        )
        + "\n"
    )
    now = [0.0]
    reader = aa.ActivityReader(monotonic=lambda: now[0])
    lookup = reader.lookup_for({("c", "claude"): tmp_path}, lambda _: {})
    first = lookup("c", _session(), 1)
    with transcript.open("a") as stream:
        stream.write(
            json.dumps(
                {"type": "custom-title", "customTitle": "Renamed session", "sessionId": "sid-1"}
            )
            + "\n"
        )
    now[0] = 30
    second = lookup("c", _session(), 1)
    assert first is not None and first.session_title == "Initial prompt"
    assert second is not None and second.session_title == "Renamed session"


def test_known_title_survives_transcript_stat_failure(
    adapter: _Adapter, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from jailbee.transcripts import base as transcripts

    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}\n")

    class Source:
        def session_info(self, session_id: str, path: Path) -> Any:
            return SimpleNamespace(title="Review deployment", title_is_fallback=False)

    monkeypatch.setattr(transcripts, "get_source", lambda agent: Source())
    lookup = aa.ActivityReader().lookup_for({("c", "claude"): tmp_path}, lambda _: {})
    first = lookup("c", _session(), 1)
    assert first is not None and first.session_title == "Review deployment"
    original_stat = Path.stat

    def failing_stat(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path == transcript:
            raise OSError("temporarily unavailable")
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", failing_stat)
    second = lookup("c", _session(), 1)
    assert second is not None and second.session_title == "Review deployment"


def test_the_shell_count_is_the_session_processs_shell_children(adapter: _Adapter) -> None:
    reader = aa.ActivityReader()
    procs = {
        1010: ProcSample("claude", 0, 500, ppid=1),
        1011: ProcSample("bash", 0, 600, ppid=1010),
        1012: ProcSample("bash", 0, 601, ppid=1010),
        1013: ProcSample("bash", 0, 602, ppid=7),
    }

    got = _lookup(reader, procs)("c", _session(), 1010)

    assert got == AgentActivity("Bash  ls", "hi", subagents=1, shells=2)


def test_the_path_is_located_once_per_session_not_once_per_tick(adapter: _Adapter) -> None:
    reader = aa.ActivityReader()
    lookup = _lookup(reader)

    for _ in range(3):
        reader.begin()
        lookup("c", _session(), 1010)
        reader.finish()

    assert adapter.locates == 1
    assert adapter.reads == 3  # the transcript itself is read every tick


def test_a_session_that_stopped_being_live_is_forgotten(adapter: _Adapter) -> None:
    reader = aa.ActivityReader()
    lookup = _lookup(reader)
    reader.begin()
    lookup("c", _session("a"), 1010)
    lookup("c", _session("b"), 1011)
    reader.finish()
    assert reader.cached == 2

    reader.begin()
    lookup("c", _session("a"), 1010)
    reader.finish()

    assert reader.cached == 1


def test_an_unlocatable_transcript_is_retried_next_tick(adapter: _Adapter) -> None:
    reader = aa.ActivityReader()
    lookup = _lookup(reader)
    adapter.locatable = False
    reader.begin()
    assert lookup("c", _session(), 1010) is None
    reader.finish()
    assert reader.cached == 0

    adapter.locatable = True
    reader.begin()
    assert lookup("c", _session(), 1010) is not None
    assert adapter.locates == 2


def test_a_transcript_that_reads_as_nothing_is_located_again_next_tick(
    adapter: _Adapter,
) -> None:
    reader = aa.ActivityReader()
    lookup = _lookup(reader)
    adapter.activity = None
    reader.begin()
    assert lookup("c", _session(), 1010) is None
    reader.finish()
    assert reader.cached == 0

    adapter.activity = _CANNED
    reader.begin()
    assert lookup("c", _session(), 1010) is not None
    assert adapter.locates == 2


def test_a_processes_callable_that_raises_never_ends_the_tick(adapter: _Adapter) -> None:
    def boom(container: str) -> dict[int, ProcSample]:
        raise OSError("proc gone")

    reader = aa.ActivityReader()
    lookup = reader.lookup_for({("c", "claude"): HOME}, boom)

    assert lookup("c", _session(), 1010) is None


def test_two_containers_with_one_session_id_are_cached_apart(adapter: _Adapter) -> None:
    reader = aa.ActivityReader()
    lookup = reader.lookup_for({("c", "claude"): HOME, ("d", "claude"): HOME}, lambda c: {})
    reader.begin()
    lookup("c", _session(), 1)
    lookup("d", _session(), 2)
    reader.finish()

    assert reader.cached == 2


def test_nothing_is_read_without_a_session_id_or_a_config_home(adapter: _Adapter) -> None:
    reader = aa.ActivityReader()
    lookup = _lookup(reader)

    assert lookup("c", _session(sid=None), 1) is None
    assert lookup("unknown-container", _session(), 1) is None
    assert (adapter.locates, adapter.reads) == (0, 0)


def test_an_adapter_that_raises_never_ends_the_tick(
    adapter: _Adapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("format changed")

    monkeypatch.setattr(adapter, "read_activity", boom)

    assert _lookup(aa.ActivityReader())("c", _session(), 1) is None


def test_an_agent_with_no_adapter_has_no_activity(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(name: str) -> None:
        raise KeyError(name)

    monkeypatch.setattr(base, "get_adapter", missing)

    assert _lookup(aa.ActivityReader())("c", _session(), 1) is None


def test_the_clock_is_what_the_adapter_is_told(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[float] = []

    class Spy(_Adapter):
        def read_activity(self, paths: ActivityPaths, *, now: float) -> AgentActivity | None:
            seen.append(now)
            return self.activity

    monkeypatch.setattr(base, "get_adapter", lambda name: Spy())

    _lookup(aa.ActivityReader(clock=lambda: 123.5))("c", _session(), 1)

    assert seen == [123.5]


def _summary(**kw: Any) -> AgentSummary:
    base_kw: dict[str, Any] = {
        "agent": "claude",
        "state": "busy",
        "since": NOW - timedelta(minutes=2),
        "waiting_for": None,
        "count": 1,
        "activity": AgentActivity("Bash  uv run pytest -x", "done", 2, 1),
    }
    return AgentSummary(**(base_kw | kw))


def test_describe_words_the_three_lines() -> None:
    text = aa.describe(_summary(), NOW)

    assert text is not None
    assert text.lines() == (
        "activity age unknown (busy for 2m) · ~2 subagents · 1 shell",
        "↳ Bash  uv run pytest -x",
        "“done”",
    )


def test_describe_singular_and_omitted_counts() -> None:
    one = aa.describe(_summary(activity=AgentActivity(None, None, 1, 0)), NOW)
    unknown = aa.describe(_summary(activity=AgentActivity(None, None, None, None)), NOW)

    assert one is not None and unknown is not None
    assert one.lines() == (
        "activity age unknown (busy for 2m) · ~1 subagent",
    )  # 0 shells is not worth a word
    assert unknown.lines() == ("activity age unknown (busy for 2m)",)


def test_describe_hides_the_tool_when_the_selected_session_is_idle() -> None:
    activity = AgentActivity("Bash  ls", "done", 2, 1, state="idle")

    text = aa.describe(_summary(state="busy", activity=activity), NOW)

    assert text is not None
    assert text.lines() == ("activity age unknown (idle) · ~2 subagents · 1 shell", "“done”")


def test_describe_keeps_the_tool_when_the_selected_session_is_busy() -> None:
    activity = AgentActivity("Bash  ls", "working", 2, 1, state="busy")

    text = aa.describe(_summary(state="idle", activity=activity), NOW)

    assert text is not None
    assert text.lines() == (
        "activity age unknown (busy) · ~2 subagents · 1 shell",
        "↳ Bash  ls",
        "“working”",
    )


def test_describe_passes_the_recent_events_through() -> None:
    recent = (ActivityEvent("tool", "Read  /a.py"), ActivityEvent("message", "hi"))
    activity = AgentActivity("Bash  ls", "done", 2, 1, recent=recent)

    text = aa.describe(_summary(activity=activity), NOW)

    assert text is not None
    assert text.recent == recent


def test_the_tooltip_lines_cut_a_long_message_but_the_text_keeps_it() -> None:
    long = "z" * 1000
    text = aa.describe(_summary(activity=AgentActivity("Bash  ls", long, 2, 1)), NOW)

    assert text is not None
    assert text.message == long
    assert text.lines()[-1] == "“" + "z" * (aa.TOOLTIP_MESSAGE_CHARS - 1) + "…”"
    assert aa.TOOLTIP_MESSAGE_CHARS == 200


def test_the_tooltip_flattens_a_multi_line_message_but_the_text_keeps_it() -> None:
    markdown = "Done:\n\n- one\n- two"
    text = aa.describe(_summary(activity=AgentActivity("Bash  ls", markdown)), NOW)

    assert text is not None
    assert text.message == markdown
    assert text.lines()[-1] == "“Done: - one - two”"


def test_describe_without_activity_is_none() -> None:
    assert aa.describe(_summary(activity=None), NOW) is None


def test_describe_a_state_without_a_date_or_from_the_future_has_no_duration() -> None:
    undated = aa.describe(_summary(since=None), NOW)
    future = aa.describe(_summary(since=NOW + timedelta(hours=1)), NOW)

    assert undated is not None and future is not None
    assert undated.head == "activity age unknown (busy) · ~2 subagents · 1 shell"
    assert future.head == "activity age unknown (busy) · ~2 subagents · 1 shell"


def test_describe_head_uses_the_activitys_own_session_state_and_since() -> None:
    mine = AgentActivity(
        "Bash  ls", None, state="idle", since=NOW - timedelta(hours=1), modified=1.0
    )
    text = aa.describe(_summary(state="waiting", activity=mine), NOW)

    assert text is not None
    assert text.head == "activity age unknown (idle for 1h)"


def test_describe_does_not_borrow_the_summary_date_for_an_undated_activity() -> None:
    text = aa.describe(_summary(activity=AgentActivity("t", None, state="idle")), NOW)

    assert text is not None
    assert text.head == "activity age unknown (idle)"


def test_all_live_sessions_stay_cached_and_missing_transcripts_are_retried(
    adapter: _Adapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    def locate(home: Path, session: AgentSession) -> ActivityPaths | None:
        if session.session_id == "missing":
            return None
        return ActivityPaths(home / f"{session.session_id}.jsonl", home / "sub")

    monkeypatch.setattr(adapter, "locate_activity", locate)
    reader = aa.ActivityReader()
    lookup = _lookup(reader)
    live = [
        replace(_session(sid), pid=pid, proc_start=pid)
        for pid, sid in enumerate(("a", "b", "missing"), start=10)
    ]

    def tick(sessions: list[AgentSession]) -> None:
        reader.begin()
        match_sessions(
            {"c": sessions}, {"c": {s.pid: s.proc_start for s in sessions}}, lambda p: p, lookup
        )
        reader.finish()

    tick(live)
    assert reader.cached == 2  # both readable sessions, not just the rank top
    tick(live)
    assert reader.cached == 2
    tick(live[1:])
    assert reader.cached == 1  # only the dead session is evicted
    monkeypatch.setattr(
        adapter, "locate_activity", lambda home, session: ActivityPaths(home / "t", home)
    )
    tick(live[1:])
    assert reader.cached == 2  # the missing transcript is retried without a new session


def test_details_show_event_age_separately_from_selected_status_duration():
    activity = AgentActivity(
        "Bash",
        None,
        state="busy",
        since=NOW - timedelta(minutes=23),
        last_event_at=NOW - timedelta(seconds=14),
    )
    text = aa.describe(_summary(state="waiting", activity=activity), NOW)
    assert text is not None
    assert text.head == "active 14s ago (busy for 23m)"


def test_describe_head_drops_an_idle_duration_that_repeats_the_activity_age() -> None:
    idle = AgentActivity(
        "t",
        None,
        state="idle",
        since=NOW - timedelta(minutes=25),
        last_event_at=NOW - timedelta(minutes=25),
    )
    text = aa.describe(_summary(activity=idle), NOW)

    assert text is not None
    assert text.head == "active 25m ago"


def test_describe_head_keeps_an_idle_duration_that_differs_from_the_activity_age() -> None:
    idle = AgentActivity(
        "t",
        None,
        state="idle",
        since=NOW - timedelta(minutes=25),
        last_event_at=NOW - timedelta(minutes=3),
    )
    text = aa.describe(_summary(activity=idle), NOW)

    assert text is not None
    assert text.head == "active 3m ago (idle for 25m)"


def test_describe_head_keeps_the_subagent_count_when_the_idle_duration_is_dropped() -> None:
    idle = AgentActivity(
        "t",
        None,
        2,
        state="idle",
        since=NOW - timedelta(minutes=25),
        last_event_at=NOW - timedelta(minutes=25),
    )
    text = aa.describe(_summary(activity=idle), NOW)

    assert text is not None
    assert text.head == "active 25m ago · ~2 subagents"


def test_describe_words_an_api_error_instead_of_its_raw_text() -> None:
    from jailbee.accounts.models import AgentApiError

    error = AgentApiError(
        "quota",
        NOW - timedelta(minutes=3),
        429,
        "The usage limit has been reached",
        datetime(2026, 12, 1, 8, 0, tzinfo=UTC),
        "k",
    )
    activity = AgentActivity(
        "Bash  ls", "API Error: Request rejected (429) {raw}", 0, 0, api_error=error
    )

    text = aa.describe(_summary(state="error:quota", activity=activity), NOW)

    assert text is not None
    assert text.lines() == (
        "stopped on an API error (quota) 3m ago · resets 2026-12-01 08:00 UTC",
        "“The usage limit has been reached”",
    )


def test_live_claude_session_counts_appended_usage(tmp_path: Path) -> None:
    import json

    sid = "00000101-0000-4000-8000-000000000101"
    directory = tmp_path / "projects" / "repo"
    directory.mkdir(parents=True)
    transcript = directory / f"{sid}.jsonl"

    def record(mid: str, output: int) -> str:
        return (
            json.dumps(
                {
                    "type": "assistant",
                    "message": {
                        "id": mid,
                        "usage": {
                            "input_tokens": 10,
                            "cache_creation_input_tokens": 2,
                            "output_tokens": output,
                            "cache_read_input_tokens": 100,
                        },
                    },
                }
            )
            + "\n"
        )

    transcript.write_text(record("a", 3))
    reader = aa.ActivityReader()
    lookup = reader.lookup_for({("c", "claude"): tmp_path}, lambda _: {})
    first = lookup("c", _session(sid), 1)
    assert first is not None and (first.fresh_tokens, first.cache_read_tokens) == (15, 100)
    with transcript.open("a") as stream:
        stream.write(record("a", 3) + record("b", 5))
    second = lookup("c", _session(sid), 1)
    assert second is not None and (second.fresh_tokens, second.cache_read_tokens) == (32, 200)


def test_context_survives_large_tool_results_and_still_tracks_compaction(tmp_path: Path) -> None:
    import json

    sid = "00000101-0000-4000-8000-000000000101"
    directory = tmp_path / "projects" / "repo"
    directory.mkdir(parents=True)
    transcript = directory / f"{sid}.jsonl"

    def record(tokens: int, **extra: object) -> str:
        return (
            json.dumps(
                {
                    "type": "assistant",
                    "message": {
                        "id": str(tokens),
                        "usage": {
                            "input_tokens": tokens,
                            "cache_creation_input_tokens": 20,
                            "cache_read_input_tokens": 30,
                            "output_tokens": 1,
                        },
                    },
                    **extra,
                }
            )
            + "\n"
        )

    tool = (
        json.dumps(
            {
                "type": "user",
                "message": {
                    "content": [
                        {
                            "type": "tool_result",
                            "content": "x" * (100 * 1024),
                        }
                    ]
                },
            }
        )
        + "\n"
    )
    transcript.write_text(record(150000) + tool)
    reader = aa.ActivityReader()
    lookup = reader.lookup_for({("c", "claude"): tmp_path}, lambda _: {}, cmdline=lambda _: ())
    first = lookup("c", _session(sid), 1)
    assert first is not None and first.context_tokens == 150050
    assert first.context_window == 200000
    with transcript.open("a") as stream:
        stream.write(record(0, isApiErrorMessage=True) + tool)
    second = lookup("c", _session(sid), 1)
    assert second is not None and second.context_tokens == 150050
    with transcript.open("a") as stream:
        stream.write(record(10000) + record(900000, isSidechain=True) + tool)
    third = lookup("c", _session(sid), 1)
    assert third is not None and third.context_tokens == 10050
    transcript.write_text(record(20000) + tool)
    reset = lookup("c", _session(sid), 1)
    assert reset is not None and reset.context_tokens == 20050


def test_usage_partial_subagents_rotation_and_untrusted_files(tmp_path: Path) -> None:
    import json
    import os

    sid = "00000101-0000-4000-8000-000000000101"
    directory = tmp_path / "projects" / "repo"
    directory.mkdir(parents=True)
    transcript = directory / f"{sid}.jsonl"
    sub = directory / sid / "subagents"
    sub.mkdir(parents=True)

    def line(mid: str, count: int, **extra: object) -> str:
        return (
            json.dumps(
                {
                    "type": "assistant",
                    "message": {
                        "id": mid,
                        "usage": {
                            "input_tokens": count,
                            "cache_creation_input_tokens": 0,
                            "output_tokens": 0,
                            "cache_read_input_tokens": count,
                        },
                    },
                    **extra,
                }
            )
            + "\n"
        )

    transcript.write_text(
        line("a", 10) + line("ignored", 400, isSidechain=True) + line("partial", 20)[:-1]
    )
    (sub / "agent-one.jsonl").write_text(line("sub", 5))
    (sub / "agent-link.jsonl").symlink_to(transcript)
    os.mkfifo(sub / "agent-fifo.jsonl")
    reader = aa.ActivityReader()
    lookup = reader.lookup_for({("c", "claude"): tmp_path}, lambda _: {})

    def total() -> tuple[int | None, int | None]:
        result = lookup("c", _session(sid), 1)
        assert result is not None
        return result.fresh_tokens, result.cache_read_tokens

    assert total() == (15, 15)
    assert total() == (15, 15)
    with transcript.open("a") as stream:
        stream.write("\n")
    assert total() == (35, 35)
    replacement = directory / "replacement"
    replacement.write_text(line("a", 3))
    replacement.replace(transcript)
    assert total() == (8, 8)
    transcript.write_text(line("a", 0))
    assert total() == (5, 5)
    reader.begin()
    reader.finish()
    assert total() == (5, 5)


def test_subagent_sidechain_usage_and_repeated_message_updates(tmp_path: Path) -> None:
    import json

    sid = "00000101-0000-4000-8000-000000000101"
    directory = tmp_path / "projects" / "repo"
    sub = directory / sid / "subagents"
    sub.mkdir(parents=True)

    def line(mid: str, output: object, side: bool = False) -> str:
        return (
            json.dumps(
                {
                    "type": "assistant",
                    "isSidechain": side,
                    "message": {
                        "id": mid,
                        "usage": {
                            "input_tokens": 10,
                            "cache_creation_input_tokens": 0,
                            "output_tokens": output,
                            "cache_read_input_tokens": 20,
                        },
                    },
                }
            )
            + "\n"
        )

    (directory / f"{sid}.jsonl").write_text(
        line("main", 1) + line("main", 7) + line("ignored", 90, True)
    )
    (sub / "agent-x.jsonl").write_text(line("sub", 3, True) + line("bad", -1) + line("bad2", True))
    reader = aa.ActivityReader()
    lookup = reader.lookup_for({("c", "claude"): tmp_path}, lambda _: {})
    result = lookup("c", _session(sid), 1)
    assert result is not None
    assert (result.fresh_tokens, result.cache_read_tokens) == (30, 40)


def test_unchanged_usage_reads_do_not_enumerate_message_totals(tmp_path: Path) -> None:
    import sys

    from jailbee.accounts.adapters.claude_tokens import TokenReader
    from jailbee.accounts.models import ActivityPaths

    transcript = tmp_path / "session.jsonl"
    transcript.write_text(
        '{"type":"assistant","message":{"id":"message-one","usage":'
        '{"input_tokens":10,"cache_creation_input_tokens":2,"output_tokens":3,'
        '"cache_read_input_tokens":100}}}\n'
    )
    paths = ActivityPaths(transcript, tmp_path / "subagents")
    reader = TokenReader()
    assert reader.read(paths) == (15, 100)
    enumerations = []

    def observe(frame, event, function):
        if event == "c_call" and getattr(function, "__name__", None) in ("values", "items"):
            owner = getattr(function, "__self__", None)
            if isinstance(owner, dict) and "message-one" in owner:
                enumerations.append(function.__name__)

    previous = sys.getprofile()
    sys.setprofile(observe)
    try:
        for _ in range(3):
            assert reader.read(paths) == (15, 100)
    finally:
        sys.setprofile(previous)
    assert enumerations == []
    with transcript.open("a") as stream:
        stream.write(
            '{"type":"assistant","message":{"id":"message-one","usage":'
            '{"input_tokens":1,"cache_creation_input_tokens":0,"output_tokens":1,'
            '"cache_read_input_tokens":5}}}\n'
        )
    assert reader.read(paths) == (2, 5)


def test_usage_recovers_oversized_real_order_lines_across_appends(tmp_path: Path) -> None:
    import json
    import tracemalloc

    from jailbee.accounts.adapters.claude_tokens import TokenReader
    from jailbee.accounts.models import ActivityPaths

    transcript = tmp_path / "session.jsonl"
    usage = {
        "input_tokens": 10,
        "cache_creation_input_tokens": 2,
        "output_tokens": 3,
        "cache_read_input_tokens": 100,
    }

    def record(kind: str, mid: str, content: str = "", *, side: bool = False) -> str:
        # Claude places type after the potentially huge message, not before it.
        return json.dumps(
            {
                "parentUuid": None,
                "isSidechain": side,
                "message": {
                    "id": mid,
                    "content": [
                        {"type": "tool_result", "content": content}
                        if kind == "user"
                        else {"type": "text", "text": content}
                    ],
                    "usage": usage,
                },
                "type": kind,
                "uuid": mid,
            }
        )

    line = record("assistant", "one")
    oversized_user = record("user", "tool", "x" * (3 * 1024 * 1024))
    transcript.write_text(line + "\n" + oversized_user[:-100])
    reader = TokenReader()
    paths = ActivityPaths(transcript, tmp_path / "subagents")
    tracemalloc.start()
    try:
        assert reader.read(paths) == (15, 100)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 2 * 1024 * 1024
    with transcript.open("a") as stream:
        stream.write(oversized_user[-100:] + "\n" + record("assistant", "two") + "\n")
    assert reader.read(paths) == (30, 200)
    assert reader.read(paths) == (30, 200)
    oversized = record("assistant", "huge", "x" * (3 * 1024 * 1024)) + "\n"
    replacement = tmp_path / "replacement.jsonl"
    replacement.write_text(oversized + oversized + line + "\n")
    replacement.replace(transcript)
    assert reader.read(paths) == (30, 200)
    replacement.write_text(line + "\n")
    replacement.replace(transcript)
    assert reader.read(paths) == (15, 100)
    paths.subagents.mkdir()
    subagent = paths.subagents / "agent-one.jsonl"
    subagent.write_text(record("assistant", "sub", side=True) + "\n" + oversized_user + "\n")
    assert reader.read(paths) == (30, 200)
    # The initial scan is complete even when normal history exceeds one chunk.
    subagent.unlink()
    transcript.write_text("".join(line.replace('"one"', f'"m{i}"') + "\n" for i in range(5000)))
    assert TokenReader().read(paths) == (75000, 500000)


def test_oversized_tool_blocks_deduplicate_by_message_not_tool_id(tmp_path: Path) -> None:
    import json

    from jailbee.accounts.adapters.claude_tokens import TokenReader
    from jailbee.accounts.models import ActivityPaths

    transcript = tmp_path / "session.jsonl"

    def record(tool: str) -> str:
        return (
            json.dumps(
                {
                    "parentUuid": None,
                    "isSidechain": False,
                    "message": {
                        "id": "same-message",
                        "content": [
                            {"type": "tool_use", "id": tool, "input": {"text": "x" * (300 * 1024)}}
                        ],
                        "usage": {
                            "input_tokens": 10,
                            "cache_creation_input_tokens": 2,
                            "output_tokens": 3,
                            "cache_read_input_tokens": 100,
                        },
                    },
                    "type": "assistant",
                }
            )
            + "\n"
        )

    transcript.write_text(record("tool-a") + record("tool-b"))
    assert TokenReader().read(ActivityPaths(transcript, tmp_path / "subagents")) == (15, 100)


@pytest.mark.parametrize("kind", ["user", "assistant"])
def test_oversized_nested_types_never_override_record_type(tmp_path: Path, kind: str) -> None:
    import json

    from jailbee.accounts.adapters.claude_tokens import TokenReader
    from jailbee.accounts.models import ActivityPaths

    usage = {
        "input_tokens": 10,
        "cache_creation_input_tokens": 2,
        "output_tokens": 3,
        "cache_read_input_tokens": 100,
    }
    normal = {"type": "assistant", "message": {"id": "one", "usage": usage}}
    huge = {
        "parentUuid": None,
        "isSidechain": False,
        "message": {
            "id": "two",
            "content": [
                {
                    "type": "tool_use",
                    "input": {
                        "payload": "x" * 300000,
                        "type": "text",
                    },
                }
            ],
            "usage": usage,
        },
        "type": kind,
        "toolUseResult": {"type": "assistant"},
    }
    if kind == "assistant":
        huge = {"parentUuid": None, "isSidechain": False, "type": kind, "message": huge["message"]}
    transcript = tmp_path / "session.jsonl"
    transcript.write_text(json.dumps(normal) + "\n" + json.dumps(huge) + "\n")
    assert TokenReader().read(ActivityPaths(transcript, tmp_path / "subagents")) == (
        (30, 200) if kind == "assistant" else (15, 100)
    )


def test_oversized_assistant_without_recoverable_usage_stays_unknown(tmp_path: Path) -> None:
    import json

    from jailbee.accounts.adapters.claude_tokens import TokenReader
    from jailbee.accounts.models import ActivityPaths

    transcript = tmp_path / "session.jsonl"
    good = {
        "input_tokens": 10,
        "cache_creation_input_tokens": 2,
        "output_tokens": 3,
        "cache_read_input_tokens": 100,
    }
    transcript.write_text(
        json.dumps(
            {
                "type": "assistant",
                "message": {
                    "id": "good",
                    "usage": good,
                },
            }
        )
        + "\n"
        + json.dumps(
            {
                "parentUuid": None,
                "isSidechain": False,
                "message": {
                    "id": "bad",
                    "usage": good,
                    "content": [{"type": "text", "text": "x" * (300 * 1024)}],
                },
                "type": "assistant",
            }
        )
        + "\n"
    )
    assert TokenReader().read(ActivityPaths(transcript, tmp_path / "subagents")) == (None, None)


def test_unreadable_or_invalid_usage_is_unknown_and_links_are_not_followed(tmp_path: Path) -> None:
    import json
    import os

    sid = "00000101-0000-4000-8000-000000000101"
    directory = tmp_path / "projects" / "repo"
    directory.mkdir(parents=True)
    transcript = directory / f"{sid}.jsonl"

    def line(usage: object) -> str:
        return json.dumps({"type": "assistant", "message": {"id": "x", "usage": usage}}) + "\n"

    valid = {
        "input_tokens": 0,
        "cache_creation_input_tokens": 0,
        "output_tokens": 0,
        "cache_read_input_tokens": 0,
    }
    transcript.write_text(
        "broken\n"
        + line({**valid, "input_tokens": -1})
        + line({**valid, "output_tokens": True})
        + line({})
    )
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "agent-out.jsonl").write_text(line({**valid, "input_tokens": 999}))
    (directory / sid).symlink_to(outside, target_is_directory=True)
    reader = aa.ActivityReader()
    lookup = reader.lookup_for({("c", "claude"): tmp_path}, lambda _: {})

    def total() -> tuple[int | None, int | None]:
        result = lookup("c", _session(sid), 1)
        assert result is not None
        return result.fresh_tokens, result.cache_read_tokens

    assert total() == (None, None)
    with transcript.open("a") as stream:
        stream.write(line(valid))
    assert total() == (0, 0)
    transcript.unlink()
    os.mkfifo(transcript)
    assert lookup("c", _session(sid), 1) is None
