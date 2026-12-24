"""Matching what runs beside Claude Code's prompt to the records of it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from jailbee.accounts.adapters import claude_running as running
from jailbee.accounts.adapters.claude_compact import NO_TURN_END, compact_prompt
from jailbee.accounts.models import ActivityPaths, CommandShell, CompactPrompt
from jailbee.transcripts import claude as claude_transcripts
from tests.transcript_turns import Record, Turn, append

SID = "00000101-0000-4000-8000-000000000101"
AT = datetime.now(UTC) - timedelta(minutes=5)
turn = Turn(SID)


@pytest.fixture
def paths(tmp_path: Path) -> ActivityPaths:
    subagents = tmp_path / SID / "subagents"
    subagents.mkdir(parents=True)
    return ActivityPaths(tmp_path / f"{SID}.jsonl", subagents)


def call(tool: str, name: str, **tool_input: object) -> Record:
    block = {"type": "tool_use", "id": name, "name": tool, "input": tool_input}
    record = turn.assistant(AT, block)
    record["message"]["stop_reason"] = "tool_use"
    return record


def answered(name: str, **outcome: object) -> Record:
    return {**turn.result(AT, name), "toolUseResult": outcome}


def subagent(paths: ActivityPaths, agent: str, *log: Record) -> None:
    launch = {"status": "async_launched", "agentId": agent, "isAsync": True}
    name = f"toolu_{agent}"
    result = turn.result(AT, name, f"Async agent launched.\nagentId: {agent}")
    append(paths.transcript, [call("Agent", name), {**result, "toolUseResult": launch}])
    append(paths.subagents / f"agent-{agent}.jsonl", log)


BACKGROUND = {"command": "make", "run_in_background": True}
SHELL = [CommandShell("b1")]


@pytest.mark.parametrize(
    ("records", "expected"),
    [
        ([call("Bash", "t", **BACKGROUND), answered("t", backgroundTaskId="b1")], None),
        # Moved to the background on its timeout.
        ([call("Bash", "t", command="make"), answered("t", backgroundTaskId="b1")], None),
        ([call("Bash", "t", **BACKGROUND)], running.UNKNOWN_COMMAND),
        ([call("Bash", "t", command="make"), answered("t")], running.UNKNOWN_COMMAND),
        (
            [
                call("Monitor", "t", command="tail -F x"),
                answered("t", taskId="b1", persistent=True),
            ],
            running.UNKNOWN_COMMAND,
        ),
        (
            [
                call("Bash", "t", **BACKGROUND),
                answered("t", backgroundTaskId="b1"),
                call("TaskStop", "s", task_id="b1"),
                answered("s", task_id="b1"),
            ],
            running.UNKNOWN_COMMAND,
        ),
    ],
)
def test_a_shell_is_known_by_the_task_of_a_running_background_bash(
    paths: ActivityPaths, records: list[Record], expected: str | None
) -> None:
    append(paths.transcript, records)
    assert running.unknown_work(paths, SHELL, subagents=0) == expected


@pytest.mark.parametrize(
    ("log", "expected"),
    [
        ([call("Bash", "t", command="make")], None),
        ([call("Bash", "t", command="make"), answered("t")], running.UNKNOWN_COMMAND),
        ([call("Monitor", "t", command="tail -F x")], running.UNKNOWN_COMMAND),
        ([call("Write", "t", file_path="x")], running.UNKNOWN_COMMAND),
        (
            [call("Bash", "t", command="make"), call("Bash", "u", command="make test")],
            running.AMBIGUOUS_COMMANDS,
        ),
    ],
)
def test_an_unrecorded_task_is_only_the_command_that_a_subagent_waits_for(
    paths: ActivityPaths, log: list[Record], expected: str | None
) -> None:
    subagent(paths, "a1", *log)
    assert running.unknown_work(paths, SHELL, subagents=1) == expected


def test_without_a_running_subagent_no_open_call_explains_a_shell(paths: ActivityPaths) -> None:
    append(paths.transcript, [turn.user(AT, "x")])
    append(paths.subagents / "agent-a1.jsonl", [call("Bash", "t", command="make")])
    assert running.unknown_work(paths, SHELL, subagents=0) == running.UNKNOWN_COMMAND


def test_unknown_processes_are_left_to_the_caller(paths: ActivityPaths) -> None:
    subagent(paths, "a1", call("Bash", "t", command="make"))
    assert running.unknown_work(paths, None, subagents=1) is None


@pytest.mark.parametrize(
    ("block", "stop", "expected"),
    [
        ({"type": "text", "text": "Done."}, "end_turn", running.FINISHING),
        ({"type": "text", "text": "Done."}, "stop_sequence", running.FINISHING),
        ({"type": "text", "text": "Done."}, None, running.FINISHING),  # As older versions end.
        ({"type": "text", "text": "Next:"}, "tool_use", None),
        ({"type": "thinking", "thinking": ""}, None, None),
    ],
)
def test_a_subagent_whose_last_record_is_an_answer_may_have_finished(
    paths: ActivityPaths, block: Record, stop: str | None, expected: str | None
) -> None:
    last = turn.assistant(AT, block)
    last["message"]["stop_reason"] = stop
    subagent(paths, "a1", turn.user(AT, "Do it."), last)
    assert running.unknown_work(paths, [], subagents=1) == expected


def _at(records: list[Record], version: str) -> list[Record]:
    return [{**r, "version": version} if "version" in r else r for r in records]


@pytest.mark.parametrize(
    ("before", "last", "verified"),
    [("2.1.350", "2.1.357", True), ("2.1.357", "2.1.350", False)],
)
def test_the_version_that_wrote_last_decides(
    paths: ActivityPaths, before: str, last: str, verified: bool
) -> None:
    append(paths.transcript, _at([turn.user(AT, "x"), *turn.end(AT)], before))
    append(paths.transcript, _at([turn.user(AT, "y"), *turn.end(AT)], last))
    prompt = compact_prompt(paths, shells=())
    assert prompt == (CompactPrompt(None) if verified else None)


def test_a_turn_that_is_too_long_to_read_refuses(
    paths: ActivityPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.accounts.adapters import claude_activity, claude_compact

    monkeypatch.setattr(claude_activity, "COMPACTION_TAIL_BYTES", 4096)
    monkeypatch.setattr(claude_activity, "TURN_TAIL_BYTES", 32768)
    first = [turn.user(AT, "x"), *turn.end(AT), turn.user(AT, "y")]

    def prompt(size: int) -> CompactPrompt | None:
        paths.transcript.write_text("")
        long = [call("Read", "t"), {**turn.result(AT, "t", "x" * size)}, *turn.end(AT)]
        append(paths.transcript, _at([*first, turn.queue(AT, "enqueue"), *long], "2.1.357"))
        return compact_prompt(paths, shells=())

    # The first turn of a session has none before it, and is read to its start all the same.
    append(paths.transcript, _at([turn.user(AT, "x"), *turn.end(AT)], "2.1.357"))
    assert compact_prompt(paths, shells=()) == CompactPrompt(None)
    assert prompt(8192) == CompactPrompt(claude_compact.INPUT_PENDING)
    assert prompt(65536) == CompactPrompt(claude_compact.TURN_TOO_LONG)
    append(paths.transcript, _at([turn.user(AT, "z")], "2.1.357"))
    assert compact_prompt(paths, shells=()) == CompactPrompt(NO_TURN_END)


@pytest.mark.parametrize("failing", [0, 1, 3], ids=["shells", "other tasks", "task ids"])
def test_a_scan_that_fails_is_unknown_work_not_no_work(
    paths: ActivityPaths, mocker, failing: int
) -> None:
    subagent(paths, "a1", call("Bash", "t", command="make"))
    assert running.unknown_work(paths, SHELL, subagents=1) is None
    calls = 0

    def scan(path, scans, fresh):
        nonlocal calls
        calls += 1
        return None if calls - 1 == failing else real(path, scans, fresh)

    real = claude_transcripts._scan
    mocker.patch.object(claude_transcripts, "_scan", scan)

    assert running.unknown_work(paths, SHELL, subagents=1) == running.UNREADABLE_WORK
