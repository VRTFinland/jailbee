"""Shell activity of a Claude main transcript, through `ClaudeSource.shell_activity`.

The fixtures copy record shapes from real Claude Code sessions: background Bash
results with ``backgroundTaskId``, Monitor results with ``taskId``,
``<task-notification>`` completions written both as a typed user record and an
untyped ``queue-operation`` enqueue, TaskStop results and Agent notifications.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from jailbee.transcripts import claude
from jailbee.transcripts.base import ShellActivity, ShellActivitySource
from jailbee.transcripts.claude import ClaudeSource

FIXTURES = Path(__file__).parent / "fixtures" / "transcripts" / "claude" / "follow-shells"
SESSION = "44444444-4444-4444-8444-444444444444"


def at(clock: str) -> datetime:
    return datetime.fromisoformat(f"2026-11-01T{clock}+00:00")


@pytest.fixture(autouse=True)
def frozen_clock(mocker: Any) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return datetime(2026, 11, 1, 10, 5, tzinfo=UTC)

    mocker.patch.object(claude, "datetime", Clock)


@pytest.fixture
def transcript(tmp_path: Path) -> Path:
    # No `<session>/subagents/` directory: shells never depend on it.
    path = tmp_path / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text((FIXTURES / "current-turn.jsonl").read_text())
    return path


def append(path: Path, text: str) -> None:
    with path.open("a") as f:
        f.write(text)


def summary(rows: tuple[ShellActivity, ...]) -> list[tuple[object, ...]]:
    return [
        (row.task_id, row.kind, row.outcome, row.exit_code, row.ended_at is not None)
        for row in rows
    ]


def test_claude_source_offers_shell_activity() -> None:
    assert isinstance(ClaudeSource(), ShellActivitySource)


def test_current_turn_lists_running_shells_then_those_finished_this_turn(
    transcript: Path,
) -> None:
    rows = ClaudeSource().shell_activity(transcript)
    assert summary(rows) == [
        ("bzzwbt02g", "background", None, None, False),
        # Monitor events do not end a monitor.
        ("bkmo0qz1r", "monitor", None, None, False),
        # A foreground command moved to the background on timeout keeps running.
        ("brkn39jd0", "background", None, None, False),
        ("toolu_tests", "foreground", None, None, False),
        # One row for the notification written twice.
        ("b7fail001", "background", "failed", 2, True),
        ("bjmjyq882", "background", "killed", None, True),
        ("toolu_status", "foreground", "completed", None, True),
    ]


def test_rows_carry_description_command_and_times(transcript: Path) -> None:
    rows = {row.task_id: row for row in ClaudeSource().shell_activity(transcript)}
    suite = rows["bzzwbt02g"]
    assert suite.tool_use_id == "toolu_suite"
    assert suite.description == "Run the full Python suite"
    assert suite.command == "cd /work/repo; uv run pytest -q 2>&1 | tail -20"
    assert suite.started_at == at("10:00:01")
    assert rows["bkmo0qz1r"].description == "wait for suite output"
    assert rows["brkn39jd0"].started_at == at("10:00:43")
    # The untyped enqueue is not trusted; the typed record ends it.
    assert rows["b7fail001"].ended_at == at("10:00:20.050")
    # TaskStop's own result ends it, not the later killed notification.
    assert rows["bjmjyq882"].ended_at == at("10:00:31")
    status = rows["toolu_status"]
    assert (status.description, status.command) == ("", "git status --short")
    assert status.ended_at == at("10:00:42")


def test_agent_notifications_and_previous_turns_never_become_shells(transcript: Path) -> None:
    ids = {row.task_id for row in ClaudeSource().shell_activity(transcript)}
    assert "ab00000000000009" not in ids
    assert "toolu_agent" not in ids
    assert not ids & {"bold00001", "toolu_old_bg", "toolu_old_fg", "toolu_stop"}


def test_completions_end_background_monitor_and_foreground_shells(transcript: Path) -> None:
    source = ClaudeSource()
    source.shell_activity(transcript)
    append(transcript, (FIXTURES / "finished.jsonl").read_text())
    rows = {row.task_id: row for row in source.shell_activity(transcript)}
    assert (rows["bzzwbt02g"].outcome, rows["bzzwbt02g"].exit_code) == ("completed", 0)
    assert rows["bzzwbt02g"].ended_at == at("10:01:00.050")
    assert rows["bkmo0qz1r"].outcome == "ended"
    assert rows["bkmo0qz1r"].ended_at == at("10:01:01.050")
    assert (rows["toolu_tests"].outcome, rows["toolu_tests"].exit_code) == ("failed", 1)
    assert rows["brkn39jd0"].ended_at is None
    # A fresh source reading the whole file agrees with the incremental scan.
    assert ClaudeSource().shell_activity(transcript) == source.shell_activity(transcript)


def test_monitor_expiry_notification_ends_the_monitor(transcript: Path) -> None:
    # Claude Code reports expiry as a status-less Monitor event: an untyped
    # enqueue, its removal and the typed queued_command attachment.
    source = ClaudeSource()
    assert {row.task_id: row for row in source.shell_activity(transcript)}[
        "bkmo0qz1r"
    ].ended_at is None
    append(transcript, (FIXTURES / "monitor-timeout.jsonl").read_text())
    rows = {row.task_id: row for row in source.shell_activity(transcript)}
    monitor = rows["bkmo0qz1r"]
    assert (monitor.kind, monitor.outcome, monitor.exit_code) == ("monitor", "ended", None)
    # The attachment ends it; the enqueue without an origin is not trusted.
    assert monitor.ended_at == at("10:01:01.050")
    assert rows["bzzwbt02g"].ended_at is None


def test_expiry_text_ends_only_a_monitor(transcript: Path) -> None:
    expiry = (FIXTURES / "monitor-timeout.jsonl").read_text().replace("bkmo0qz1r", "bzzwbt02g")
    append(transcript, expiry)
    rows = {row.task_id: row for row in ClaudeSource().shell_activity(transcript)}
    assert rows["bzzwbt02g"].ended_at is None
    assert rows["bkmo0qz1r"].ended_at is None


def freeze(mocker: Any, clock: str) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return at(clock)

    mocker.patch.object(claude, "datetime", Clock)


def test_monitor_past_its_timeout_is_reported_ended_at_the_deadline(
    transcript: Path, mocker: Any
) -> None:
    # Its result carries timeoutMs 1500000: started 10:00:03, due 10:25:03.
    source = ClaudeSource()
    freeze(mocker, "10:25:02")
    assert {row.task_id: row for row in source.shell_activity(transcript)}[
        "bkmo0qz1r"
    ].ended_at is None
    freeze(mocker, "10:25:04")
    rows = {row.task_id: row for row in source.shell_activity(transcript)}
    assert (rows["bkmo0qz1r"].outcome, rows["bkmo0qz1r"].ended_at) == ("ended", at("10:25:03"))
    assert rows["bzzwbt02g"].ended_at is None
    # A prompt after the deadline drops it like any shell finished before it.
    append(
        transcript,
        json.dumps(
            {
                "type": "user",
                "timestamp": "2026-11-01T10:25:03.500Z",
                "message": {"role": "user", "content": "Next step"},
                "origin": {"kind": "human"},
            }
        )
        + "\n",
    )
    assert "bkmo0qz1r" not in {row.task_id for row in source.shell_activity(transcript)}


def test_persistent_monitor_has_no_deadline(transcript: Path, mocker: Any) -> None:
    text = transcript.read_text().replace('"persistent": false', '"persistent": true')
    assert text != transcript.read_text()
    transcript.write_text(text)
    freeze(mocker, "11:00:00")
    rows = {row.task_id: row for row in ClaudeSource().shell_activity(transcript)}
    assert rows["bkmo0qz1r"].ended_at is None


def test_resume_orphan_notice_stops_every_named_shell(transcript: Path) -> None:
    append(transcript, (FIXTURES / "orphaned.jsonl").read_text())
    rows = {row.task_id: row for row in ClaudeSource().shell_activity(transcript)}
    for task in ("bzzwbt02g", "brkn39jd0"):
        assert (rows[task].outcome, rows[task].ended_at) == ("killed", at("10:02:00.300"))
    # The internal scan marker is no task, and unnamed shells keep running.
    assert rows["bkmo0qz1r"].ended_at is None


def _typed(payload: str, when: str) -> str:
    record = {
        "type": "user",
        "timestamp": f"2026-11-01T{when}.000Z",
        "message": {
            "role": "user",
            "content": f"<task-notification>\n{payload}\n</task-notification>",
        },
        "origin": {"kind": "task-notification", "producer": "session-task"},
    }
    return json.dumps(record) + "\n"


def test_orphan_marker_spelled_differently_does_not_discard_the_notice(transcript: Path) -> None:
    # Claude Code treats every id beginning with `__orphan_summary` as a marker.
    payload = (
        "<task-id>__orphan_summary__agents</task-id>\n<task-id>bzzwbt02g</task-id>\n"
        "<status>killed</status>\n<summary>orphaned</summary>"
    )
    append(transcript, _typed(payload, "10:02:00"))
    rows = {row.task_id: row for row in ClaudeSource().shell_activity(transcript)}
    assert rows["bzzwbt02g"].outcome == "killed"
    assert not any(task.startswith("__orphan") for task in rows)


def test_unknown_tag_before_status_does_not_hide_the_completion(transcript: Path) -> None:
    payload = (
        "<task-id>bzzwbt02g</task-id>\n<future-tag>anything</future-tag>\n"
        "<status>completed</status>\n<summary>done (exit code 0)</summary>"
    )
    append(transcript, _typed(payload, "10:02:00"))
    rows = {row.task_id: row for row in ClaudeSource().shell_activity(transcript)}
    assert (rows["bzzwbt02g"].outcome, rows["bzzwbt02g"].ended_at) == ("completed", at("10:02:00"))


def test_monitor_deadline_end_wins_over_a_later_expiry_notice(
    transcript: Path, mocker: Any
) -> None:
    source = ClaudeSource()
    freeze(mocker, "10:25:04")
    assert {r.task_id: r for r in source.shell_activity(transcript)}["bkmo0qz1r"].ended_at == at(
        "10:25:03"
    )
    payload = (
        "<task-id>bkmo0qz1r</task-id>\n<summary>Monitor event</summary>\n"
        "<event>[Monitor expired after 25m]</event>"
    )
    append(transcript, _typed(payload, "10:26:00"))
    rows = {r.task_id: r for r in source.shell_activity(transcript)}
    assert (rows["bkmo0qz1r"].outcome, rows["bkmo0qz1r"].ended_at) == ("ended", at("10:25:03"))


def test_trailing_partial_line_waits_until_complete(transcript: Path) -> None:
    source = ClaudeSource()
    line = json.dumps(
        {
            "type": "assistant",
            "timestamp": "2026-11-01T10:00:58.000Z",
            "sessionId": SESSION,
            "message": {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_late",
                        "name": "Bash",
                        "input": {"command": "sleep 5", "run_in_background": True},
                    }
                ],
            },
        }
    )
    append(transcript, line[:80])
    assert "toolu_late" not in {row.tool_use_id for row in source.shell_activity(transcript)}
    append(transcript, line[80:] + "\n")
    assert "toolu_late" in {row.tool_use_id for row in source.shell_activity(transcript)}


def test_untyped_notification_alone_does_not_end_a_shell(transcript: Path) -> None:
    payload = (
        "<task-notification>\n<task-id>bzzwbt02g</task-id>\n<status>completed</status>\n"
        '<summary>Background command "Run the full Python suite" completed (exit code 0)'
        "</summary>\n</task-notification>"
    )
    append(
        transcript,
        json.dumps(
            {
                "type": "user",
                "timestamp": "2026-11-01T10:01:00.000Z",
                "message": {"role": "user", "content": payload},
                "origin": {"kind": "human"},
            }
        )
        + "\n",
    )
    rows = {row.task_id: row for row in ClaudeSource().shell_activity(transcript)}
    assert rows["bzzwbt02g"].ended_at is None


def test_legacy_kill_shell_marks_the_shell_killed(transcript: Path) -> None:
    for record in (
        {
            "type": "assistant",
            "timestamp": "2026-11-01T10:01:00.000Z",
            "message": {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_kill",
                        "name": "KillShell",
                        "input": {"shell_id": "bzzwbt02g"},
                    }
                ],
            },
        },
        {
            "type": "user",
            "timestamp": "2026-11-01T10:01:01.000Z",
            "message": {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_kill",
                        "content": "Successfully killed shell: bzzwbt02g",
                    }
                ],
            },
        },
    ):
        append(transcript, json.dumps(record) + "\n")
    rows = {row.task_id: row for row in ClaudeSource().shell_activity(transcript)}
    assert (rows["bzzwbt02g"].outcome, rows["bzzwbt02g"].ended_at) == ("killed", at("10:01:01"))


def test_failed_task_stop_leaves_the_shell_running(transcript: Path) -> None:
    for record in (
        {
            "type": "assistant",
            "timestamp": "2026-11-01T10:01:00.000Z",
            "message": {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_stop2",
                        "name": "TaskStop",
                        "input": {"task_id": "bzzwbt02g"},
                    }
                ],
            },
        },
        {
            "type": "user",
            "timestamp": "2026-11-01T10:01:01.000Z",
            "message": {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_stop2",
                        "content": (
                            "<tool_use_error>No task found with ID: bzzwbt02g</tool_use_error>"
                        ),
                        "is_error": True,
                    }
                ],
            },
        },
    ):
        append(transcript, json.dumps(record) + "\n")
    rows = {row.task_id: row for row in ClaudeSource().shell_activity(transcript)}
    assert rows["bzzwbt02g"].ended_at is None


def test_monitor_script_failure_and_session_end_stop(transcript: Path) -> None:
    for task, call, status, text, when in (
        (
            "bkmo0qz1r",
            "toolu_monitor",
            "failed",
            'Monitor "wait" script failed (exit 144)',
            "10:01:00",
        ),
        (
            "bzzwbt02g",
            "toolu_suite",
            "stopped",
            "Background shell command didn't finish before the previous session ended",
            "10:01:01",
        ),
    ):
        payload = (
            f"<task-notification>\n<task-id>{task}</task-id>\n<tool-use-id>{call}</tool-use-id>\n"
            f"<status>{status}</status>\n<summary>{text}</summary>\n</task-notification>"
        )
        append(
            transcript,
            json.dumps(
                {
                    "type": "user",
                    "timestamp": f"2026-11-01T{when}.000Z",
                    "message": {"role": "user", "content": payload},
                    "origin": {"kind": "task-notification", "producer": "session-task"},
                }
            )
            + "\n",
        )
    rows = {row.task_id: row for row in ClaudeSource().shell_activity(transcript)}
    assert (rows["bkmo0qz1r"].outcome, rows["bkmo0qz1r"].exit_code) == ("failed", 144)
    assert rows["bzzwbt02g"].outcome == "killed"


def test_new_prompt_drops_shells_finished_in_the_previous_turn(transcript: Path) -> None:
    append(
        transcript,
        json.dumps(
            {
                "type": "user",
                "timestamp": "2026-11-01T10:02:00.000Z",
                "message": {"role": "user", "content": "Next step"},
                "origin": {"kind": "human"},
            }
        )
        + "\n",
    )
    rows = ClaudeSource().shell_activity(transcript)
    # Running background work survives the prompt; the foreground call does not.
    assert [row.task_id for row in rows] == ["bzzwbt02g", "bkmo0qz1r", "brkn39jd0"]


def test_stale_background_shells_are_dropped(transcript: Path, mocker: Any) -> None:
    class Later(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return datetime(2026, 11, 2, 11, tzinfo=UTC)

    mocker.patch.object(claude, "datetime", Later)
    rows = ClaudeSource().shell_activity(transcript)
    # The monitor is not stale but over its timeout: it ended at its deadline.
    assert [row.task_id for row in rows] == [
        "bkmo0qz1r",
        "b7fail001",
        "bjmjyq882",
        "toolu_status",
    ]
    assert rows[0].outcome == "ended"


def test_missing_or_unreadable_transcript_has_no_shells(tmp_path: Path) -> None:
    assert ClaudeSource().shell_activity(tmp_path / "missing.jsonl") == ()


def _notice(task: str, call: str, when: str) -> str:
    payload = (
        f"<task-notification>\n<task-id>{task}</task-id>\n<tool-use-id>{call}</tool-use-id>\n"
        f'<status>completed</status>\n<summary>Background command "x" completed (exit code 0)'
        "</summary>\n</task-notification>"
    )
    record = {
        "type": "user",
        "timestamp": f"2026-11-01T{when}.000Z",
        "message": {"role": "user", "content": payload},
        "origin": {"kind": "task-notification", "producer": "session-task"},
    }
    return json.dumps(record) + "\n"


def test_tool_use_id_matches_only_a_shell_without_another_task_id(transcript: Path) -> None:
    # The suite's task is bzzwbt02g: another task naming its call does not end it.
    append(transcript, _notice("bother0001", "toolu_suite", "10:01:00"))
    rows = {row.task_id: row for row in ClaudeSource().shell_activity(transcript)}
    assert rows["bzzwbt02g"].ended_at is None
    # A start whose result has not arrived yet is ended through its call id.
    late = {
        "type": "assistant",
        "timestamp": "2026-11-01T10:01:02.000Z",
        "message": {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_quick",
                    "name": "Bash",
                    "input": {"command": "true", "run_in_background": True},
                }
            ],
        },
    }
    append(transcript, json.dumps(late) + "\n" + _notice("bquick001", "toolu_quick", "10:01:03"))
    rows = {row.task_id: row for row in ClaudeSource().shell_activity(transcript)}
    assert rows["toolu_quick"].outcome == "completed"


def test_sidechain_records_are_skipped(transcript: Path) -> None:
    sidechain = {"isSidechain": True, "agentId": "ab00000000000009", "sessionId": SESSION}
    for record in (
        {
            "type": "assistant",
            "timestamp": "2026-11-01T10:01:00.000Z",
            "message": {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_side",
                        "name": "Bash",
                        "input": {"command": "uv run pytest -q", "run_in_background": True},
                    }
                ],
            },
        },
        {
            "type": "user",
            "timestamp": "2026-11-01T10:01:01.000Z",
            "message": {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_side",
                        "content": "Command running in background with ID: bside0001.",
                    }
                ],
            },
            "toolUseResult": {"backgroundTaskId": "bside0001"},
        },
    ):
        append(transcript, json.dumps({**record, **sidechain}) + "\n")
    completion = json.loads(_notice("bzzwbt02g", "toolu_suite", "10:01:02"))
    append(transcript, json.dumps({**completion, **sidechain}) + "\n")
    rows = {row.task_id: row for row in ClaudeSource().shell_activity(transcript)}
    assert not {"toolu_side", "bside0001"} & set(rows)
    assert rows["bzzwbt02g"].ended_at is None
