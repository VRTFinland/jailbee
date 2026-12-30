"""What Claude's transcript says after the broker typed `/compact`, on recorded sessions."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from jailbee.accounts.adapters.claude_submitted import submitted_compaction
from jailbee.accounts.models import ActivityPaths, SubmittedCompaction
from tests.transcript_turns import Turn

FIXTURES = Path(__file__).parent / "fixtures" / "transcripts" / "claude-compact-survival"
COMMANDS = FIXTURES.parent / "claude-compact-commands"
SID = "00000001-0000-4000-8000-000000000001"
NOW = datetime(2027, 1, 1, tzinfo=UTC)
QUIET = ["idle", "bash-after", "subagent-after", "both-after", "subagent-steps", "both-stream"]
DURING = ["bash-during", "subagent-during", "both-during", "race"]


def _records(case: str, fixtures: Path = FIXTURES) -> list[dict[str, Any]]:
    lines = (fixtures / f"{case}.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def _index(records: list[dict[str, Any]], **fields: object) -> int:
    return next(i for i, r in enumerate(records) if fields.items() <= r.items())


def _command(records: list[dict[str, Any]]) -> dict[str, Any]:
    return next(
        r
        for r in records
        if r["type"] == "user" and str(r["message"]["content"]).startswith("<command-name>")
    )


def _typed(records: list[dict[str, Any]]) -> datetime:
    """The moment just before the recorded `/compact` ran."""
    at = datetime.fromisoformat(_command(records)["timestamp"])
    return at - timedelta(milliseconds=50)


def _read(
    tmp_path: Path,
    records: list[dict[str, Any]],
    at: datetime,
    command: str = "/compact",
    sends: int = 1,
) -> SubmittedCompaction:
    transcript = tmp_path / "session.jsonl"
    transcript.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    paths = ActivityPaths(transcript, tmp_path / "subagents")
    return submitted_compaction(
        paths, SID, command, at=at, now=NOW.timestamp(), window=200_000, sends=sends
    )


@pytest.mark.parametrize("case", QUIET)
def test_a_quiet_compaction_completes_with_its_own_echo_and_nothing_newer(
    tmp_path: Path, case: str
) -> None:
    records = _records(case)
    boundary = _index(records, subtype="compact_boundary")
    echo = boundary + 4  # Summary, caveat, command and its output.
    at = _typed(records)
    for size in range(boundary - 1, echo + 1):
        found = _read(tmp_path, records[:size], at)
        assert (found.state, found.newer_work) == ("pending", None), size
    found = _read(tmp_path, records[: echo + 1], at)
    assert (found.state, found.newer_work, found.unclear) == ("completed", None, None)
    assert found.compaction is not None
    boundary_time = datetime.fromisoformat(records[boundary]["timestamp"])
    assert found.compaction.at == boundary_time
    assert found.compaction.post_tokens == records[boundary]["compactMetadata"]["postTokens"]
    assert found.compaction.window == 200_000


@pytest.mark.parametrize("case", DURING)
def test_a_notification_is_newer_work_from_its_queueing_to_long_after_its_turn(
    tmp_path: Path, case: str
) -> None:
    records = _records(case)
    boundary = _index(records, subtype="compact_boundary")
    queued = next(
        i for i, r in enumerate(records) if r.get("operation") == "enqueue" and i < boundary
    )
    at = _typed(records)
    assert _read(tmp_path, records[:queued], at).newer_work is None
    for size in range(queued + 1, len(records) + 1):
        found = _read(tmp_path, records[:size], at)
        assert found.newer_work is not None, size
        assert found.state == ("completed" if size >= boundary + 5 else "pending"), size


def test_input_without_its_text_is_unclear_until_its_own_record(tmp_path: Path) -> None:
    records = _records("queued-input")
    boundary = _index(records, subtype="compact_boundary")
    message = next(i for i, r in enumerate(records) if r.get("promptSource") == "queued")
    at = _typed(records)
    before = _read(tmp_path, records[:message], at)
    assert (before.state, before.newer_work) == ("completed", None)
    assert before.unclear is not None and message > boundary
    assert _read(tmp_path, records[: message + 1], at).newer_work is not None


def _during(record: dict[str, Any], *, before: bool) -> list[dict[str, Any]]:
    records = _records("idle")
    boundary = _index(records, subtype="compact_boundary")
    place = boundary if before else boundary + 5
    return [*records[:place], record, *records[place : boundary + 5]]


TURN = Turn(SID)
AT = _typed(_records("idle")) + timedelta(seconds=1)
NEWER = {
    "message": TURN.user(AT, "Do this instead."),
    "queued": TURN.queue(AT, "enqueue", "Do this instead."),
    "folded": TURN.attachment(AT, "queued_command", prompt="Do this instead."),
    "reply": TURN.text(AT),
    "tool result": TURN.result(AT, "toolu_1"),
    "scheduled": TURN.system(AT, "scheduled_task_fire"),
    "turn end": TURN.system(AT, "turn_duration"),
}
SAME = {
    "metadata": {"type": "last-prompt", "sessionId": SID},
    "snapshot": {"type": "file-history-snapshot", "messageId": "m", "snapshot": {}},
    "listed task": TURN.attachment(AT, "task_status", taskId="b1", status="running"),
    "local command": TURN.user(AT, "<command-name>/status</command-name>"),
    "local output": TURN.user(AT, "<local-command-stdout>ok</local-command-stdout>"),
    "caveat": {**TURN.user(AT, "Caveat."), "isMeta": True},
    "subagent": {**TURN.text(AT), "isSidechain": True},
    "no model": {**TURN.text(AT), "message": {"model": "<synthetic>", "content": []}},
}


@pytest.mark.parametrize("before", [True, False])
@pytest.mark.parametrize("kind", [*NEWER, *SAME])
def test_only_input_and_turns_are_newer_work(tmp_path: Path, kind: str, before: bool) -> None:
    record = {**NEWER, **SAME}[kind]
    found = _read(tmp_path, _during(record, before=before), _typed(_records("idle")))
    assert found.state == "completed"
    assert (found.newer_work is not None) is (kind in NEWER)


def test_a_command_that_joined_a_draft_is_a_message_and_no_compaction(tmp_path: Path) -> None:
    """The text as Claude Code 2.1.358 recorded it."""
    before = _records("idle")
    before = before[: _index(before, subtype="compact_boundary")]
    joined = TURN.user(AT, "please do not del/compact")
    records = [*before, joined, *TURN.request(AT), *TURN.end(AT)]
    found = _read(tmp_path, records, _typed(_records("idle")))
    assert (found.state, found.compaction, found.failure) == ("pending", None, None)
    assert found.newer_work is not None


@pytest.mark.parametrize("content", [None, "/compact"])
def test_a_queued_compact_command_is_not_newer_work(tmp_path: Path, content: str | None) -> None:
    record = TURN.queue(AT, "enqueue", content)
    found = _read(tmp_path, _during(record, before=True), _typed(_records("idle")))
    assert found.newer_work is None and found.unclear is not None


@pytest.mark.parametrize("change", ["automatic", "arguments"])
def test_a_compaction_by_someone_else_is_foreign(tmp_path: Path, change: str) -> None:
    records = _records("idle")
    boundary = records[_index(records, subtype="compact_boundary")]
    command = _command(records)
    at = _typed(records)
    if change == "automatic":
        boundary["compactMetadata"]["trigger"] = "auto"
    else:
        text = command["message"]["content"]
        command["message"]["content"] = text.replace(
            "<command-args></command-args>", "<command-args>keep the plan</command-args>"
        )
    found = _read(tmp_path, records, at)
    assert (found.state, found.compaction) == ("foreign", None)
    if change == "arguments":
        assert _read(tmp_path, records, at, "/compact keep the plan").state == "completed"


def test_an_earlier_compaction_is_no_evidence(tmp_path: Path) -> None:
    records = _records("idle")
    found = _read(tmp_path, records, NOW - timedelta(seconds=1))
    assert (found.state, found.newer_work) == ("pending", None)


@pytest.mark.parametrize("trigger", ["manual", "auto"])
def test_a_compaction_before_the_command_is_not_even_foreign(tmp_path: Path, trigger: str) -> None:
    records = _records("idle")
    boundary = _index(records, subtype="compact_boundary")
    records[boundary]["compactMetadata"]["trigger"] = trigger
    after = datetime.fromisoformat(records[boundary]["timestamp"]) + timedelta(milliseconds=1)
    assert _read(tmp_path, records[: boundary + 5], after).state == "pending"


def _again(records: list[dict[str, Any]], hours: int = 1) -> list[dict[str, Any]]:
    """The same compaction once more, some hours later."""
    boundary = _index(records, subtype="compact_boundary")
    later = timedelta(hours=hours)
    return [
        {**r, "timestamp": (datetime.fromisoformat(r["timestamp"]) + later).isoformat()}
        for r in records[boundary : boundary + 5]
    ]


def test_the_first_compaction_counts_and_the_next_one_is_newer_work(tmp_path: Path) -> None:
    records = _records("idle")
    boundary = _index(records, subtype="compact_boundary")
    first = datetime.fromisoformat(records[boundary]["timestamp"])
    found = _read(tmp_path, [*records[: boundary + 5], *_again(records)], _typed(records))
    assert found.compaction is not None and found.compaction.at == first
    assert found.newer_work is not None


def test_of_a_command_that_was_typed_twice_the_last_compaction_counts(tmp_path: Path) -> None:
    records = _records("idle")
    boundary = _index(records, subtype="compact_boundary")
    one, two, three = records[: boundary + 5], _again(records), _again(records, 2)
    at = _typed(records)

    def read(records: list[dict[str, Any]]) -> SubmittedCompaction:
        return _read(tmp_path, records, at, sends=2)

    assert read(one) == _read(tmp_path, one, at)
    for size in range(1, 5):  # The second one is not completely on disk.
        found = read([*one, *two[:size]])
        assert (found.newer_work, found.unclear) == (None, "a command has not finished"), size
    found = read([*one, *two])
    assert (found.state, found.newer_work, found.unclear) == ("completed", None, None)
    assert found.compaction is not None
    assert found.compaction.at == datetime.fromisoformat(two[0]["timestamp"])
    assert read([*one, *two, *three]).newer_work is not None
    between = [TURN.user(AT, "Do this instead.")]
    assert read([*one, *between, *two]).newer_work is not None
    # A second one that provably is not ours.
    assert read([*one, {**two[0], "compactMetadata": {"trigger": "auto"}}]).newer_work is not None
    text = two[3]["message"]["content"].replace("<command-args>", "<command-args>keep it")
    other = {**two[3], "message": {**two[3]["message"], "content": text}}
    assert read([*one, *two[:3], other, two[4]]).newer_work is not None


def test_a_repetition_that_compacts_after_a_failure_is_ours(tmp_path: Path) -> None:
    records = _records("idle")
    boundary = _index(records, subtype="compact_boundary")
    at = _typed(records)
    failed = TURN.local_command(at, "/compact", "Compaction canceled.", refused=True)
    both = [*records[:boundary], *failed, *records[boundary : boundary + 5]]
    assert _read(tmp_path, both, at, sends=2).state == "completed"


def test_nothing_is_ours_if_the_command_was_never_typed(tmp_path: Path) -> None:
    records = _records("idle")
    at = _typed(records)
    assert _read(tmp_path, records, at, sends=0).state == "foreign"
    failed = _records("canceled", COMMANDS)
    since = datetime.fromisoformat(failed[0]["timestamp"])
    assert _read(tmp_path, failed, since, sends=0).state == "pending"


@pytest.mark.parametrize("transcript", ["", "{}\n", "not json\n"])
def test_an_unusable_transcript_proves_nothing(tmp_path: Path, transcript: str) -> None:
    path = tmp_path / "session.jsonl"
    path.write_text(transcript)
    paths = ActivityPaths(path, tmp_path / "subagents")
    found = submitted_compaction(paths, SID, "/compact", at=AT, now=NOW.timestamp(), window=None)
    assert found == SubmittedCompaction("pending")
    path.unlink()
    found = submitted_compaction(paths, SID, "/compact", at=AT, now=NOW.timestamp(), window=None)
    assert found == SubmittedCompaction("pending")


@pytest.mark.parametrize("size", [2, 17])
def test_a_long_woken_turn_does_not_hide_the_compaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, size: int
) -> None:
    """The boundary scrolls out of the usual tail, then out of any that is read."""
    from jailbee.accounts.adapters import claude_submitted

    monkeypatch.setattr(claude_submitted, "TAILS", (50_000, 500_000))
    records = _records("bash-during")
    more = [TURN.text(NOW, "x" * 29_000) for _ in range(size)]
    found = _read(tmp_path, [*records, *more], _typed(records))
    assert found.newer_work is not None
    assert found.state == ("completed" if size == 2 else "pending")


# -- commands without a model turn -------------------------------------------------


def test_the_usual_tails_reach_a_boundary_behind_a_long_turn() -> None:
    from jailbee.accounts.adapters import claude_submitted

    assert claude_submitted.TAILS == (1024 * 1024, 16 * 1024 * 1024)


@pytest.mark.parametrize(
    ("case", "said"),
    [("canceled", "Compaction canceled"), ("error", "Error during compaction: API Error: ")],
)
def test_a_recorded_failure_is_known_as_soon_as_its_output_is(
    tmp_path: Path, case: str, said: str
) -> None:
    records = _records(case, COMMANDS)
    # The cancelled one had been queued: it ran as soon as the turn was over.
    at = datetime.fromisoformat(records[0]["timestamp"])
    for size in range(1, len(records)):
        assert _read(tmp_path, records[:size], at).state == "pending", size
    found = _read(tmp_path, records, at)
    assert (found.state, found.newer_work, found.unclear) == ("failed", None, None)
    assert found.failure is not None and found.failure.startswith(said)
    # Somebody else's command that failed says nothing about ours.
    later = _typed(records) + timedelta(seconds=2)
    assert _read(tmp_path, records, later).state == "pending"
    assert _read(tmp_path, records, at, "/compact keep the plan").state == "pending"


def _end(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return records[: _index(records, subtype="turn_duration") + 1]


def test_a_success_message_without_its_boundary_is_no_failure(tmp_path: Path) -> None:
    records = _records("idle")
    boundary = _index(records, subtype="compact_boundary")
    at = _typed(records)
    assert _read(tmp_path, [*records[:boundary], *records[boundary + 1 :]], at).state == "pending"


def test_a_compaction_after_our_failed_command_is_foreign(tmp_path: Path) -> None:
    records = _records("idle")
    boundary = _index(records, subtype="compact_boundary")
    at = _typed(records)
    failed = TURN.local_command(at, "/compact", "Compaction canceled.", refused=True)
    found = _read(tmp_path, [*records[:boundary], *failed, *records[boundary : boundary + 5]], at)
    assert (found.state, found.compaction) == ("foreign", None)


def test_a_second_compact_that_fails_is_not_newer_work(tmp_path: Path) -> None:
    records = _records("idle")
    boundary = _index(records, subtype="compact_boundary")
    again = TURN.local_command(AT, "/compact", "Not enough messages to compact.", refused=True)
    found = _read(tmp_path, [*records[: boundary + 5], *again], _typed(records))
    assert (found.state, found.newer_work, found.unclear) == ("completed", None, None)


def _second_compact(records: list[dict[str, Any]]) -> datetime:
    echoes = [r for r in records if "<command-name>/compact<" in str(r.get("message"))]
    assert len(echoes) == 2
    return datetime.fromisoformat(echoes[1]["timestamp"]) - timedelta(milliseconds=50)


def test_recorded_local_commands_after_an_earlier_failure_are_not_newer_work(
    tmp_path: Path,
) -> None:
    """`/context` was queued without its text during the compaction, `/model` came after it."""
    records = _records("context-queued", COMMANDS)
    at = _second_compact(records)
    context = next(i for i, r in enumerate(records) if "/context" in str(r.get("content")))
    before = _read(tmp_path, records[:context], at)
    assert (before.state, before.newer_work) == ("completed", None)
    assert before.unclear is not None
    assert _read(tmp_path, records[: context + 1], at).unclear is not None  # No output yet.
    for size in (context + 2, context + 3, len(records)):
        found = _read(tmp_path, records[:size], at)
        assert (found.state, found.newer_work, found.unclear) == ("completed", None, None), size


@pytest.mark.parametrize("text", ["/context", "/unknown:thing", None])
def test_a_queued_command_is_newer_work_only_if_a_turn_follows(
    tmp_path: Path, text: str | None
) -> None:
    at = _typed(_records("idle"))
    boundary = _index(_records("idle"), subtype="compact_boundary")
    records = _records("idle")[: boundary + 5]
    records.insert(boundary, TURN.queue(AT, "dequeue"))
    records.insert(boundary, TURN.queue(AT, "enqueue", text))
    waiting = _read(tmp_path, records, at)
    assert waiting.newer_work is None and waiting.unclear is not None
    ran = _read(tmp_path, [*records, *TURN.local_command(AT, "/context", queued=True)], at)
    assert (ran.newer_work, ran.unclear) == (None, None)
    # Entered before that input was queued: it says nothing about it.
    old = AT - timedelta(seconds=1)
    other = _read(tmp_path, [*records, *TURN.local_command(old, "/model x")], at)
    assert other.newer_work is None and other.unclear is not None
    prompt = "<command-message>x</command-message>\n<command-name>/unknown:thing</command-name>"
    assert _read(tmp_path, [*records, TURN.user(AT, prompt)], at).newer_work is not None


def test_a_command_that_ran_beside_queued_input_does_not_settle_it(tmp_path: Path) -> None:
    records = _records("idle")
    boundary = _index(records, subtype="compact_boundary")
    at = _typed(records)
    ran = TURN.local_command(AT, "/model x")
    still = [*records[: boundary + 5], TURN.queue(AT, "enqueue"), *ran]
    assert _read(tmp_path, still, at).unclear is not None
    prompt = [
        *records[: boundary + 5],
        TURN.queue(AT, "enqueue", "Do this."),
        TURN.queue(AT, "dequeue"),
        *ran,
    ]
    assert _read(tmp_path, prompt, at).newer_work is not None


def test_a_command_without_its_output_may_still_start_a_turn(tmp_path: Path) -> None:
    records = _records("idle")
    boundary = _index(records, subtype="compact_boundary")
    at = _typed(records)
    ran = TURN.local_command(AT, "/unknown")
    found = _read(tmp_path, [*records[: boundary + 5], *ran[:-1]], at)
    assert found.newer_work is None and found.unclear is not None
    assert _read(tmp_path, [*records[: boundary + 5], *ran], at).unclear is None


def test_input_taken_back_for_editing_is_unclear(tmp_path: Path) -> None:
    records = _records("taken-back", COMMANDS)
    at = _typed(records)
    found = _read(tmp_path, records, at)
    assert (found.state, found.newer_work) == ("completed", None)
    assert "taken back" in str(found.unclear)
    enqueue = _index(records, operation="enqueue")
    records[enqueue]["content"] = "Do this instead."
    assert _read(tmp_path, records[: enqueue + 1], at).newer_work is not None
    assert _read(tmp_path, records, at).newer_work is None


# -- the clock ---------------------------------------------------------------------


def _shift(records: list[dict[str, Any]], seconds: float) -> list[dict[str, Any]]:
    moved = [dict(r) for r in records]
    for r in moved:
        if "timestamp" in r:
            r["timestamp"] = (
                datetime.fromisoformat(r["timestamp"]) - timedelta(seconds=seconds)
            ).isoformat()
    return moved


@pytest.mark.parametrize("step", ["after submission", "before submission"])
@pytest.mark.parametrize("failed", [False, True])
def test_a_clock_set_back_leaves_the_order_of_the_records(
    tmp_path: Path, step: str, failed: bool
) -> None:
    records = _records("canceled", COMMANDS) if failed else _records("idle")
    end = _index(records, subtype="turn_duration")
    if not failed:
        records = records[: _index(records, subtype="compact_boundary") + 5]
    at = _typed(records)
    moved = [*records[: end + 1], *_shift(records[end + 1 :], 3600)]
    if step == "before submission":
        at -= timedelta(hours=1)
    found = _read(tmp_path, moved, at)
    assert (found.state, found.newer_work) == ("failed" if failed else "completed", None)
    # Nor does it make a command ours that we never typed.
    assert _read(tmp_path, moved, at, sends=0).state in ("pending", "foreign")


def test_the_same_command_from_a_moment_before_is_neither_ours_nor_somebody_elses(
    tmp_path: Path,
) -> None:
    """Either the user was faster, or the clock was set back a little: only a later record tells."""
    records = _records("idle")
    boundary = _index(records, subtype="compact_boundary")
    records = records[: boundary + 5]
    at = _typed(records) + timedelta(milliseconds=500)
    assert _read(tmp_path, records, at).state == "pending"
    ours = TURN.local_command(AT, "/compact", "Not enough messages to compact.", refused=True)
    assert _read(tmp_path, [*records, *ours], at).state == "foreign"


def test_the_boundary_of_another_session_proves_nothing(tmp_path: Path) -> None:
    records = _records("idle")
    boundary = _index(records, subtype="compact_boundary")
    at = _typed(records)
    for record in records[boundary : boundary + 5]:
        record["sessionId"] = "00000002-0000-4000-8000-000000000002"
    assert _read(tmp_path, records[: boundary + 5], at).state == "pending"


# -- the prompt behind them ----------------------------------------------------------


@pytest.mark.parametrize("output", [True, False])
def test_local_commands_do_not_hide_a_finished_compaction_or_a_safe_prompt(
    tmp_path: Path, output: bool
) -> None:
    from jailbee.accounts.adapters.claude_compact import (
        NO_TURN_END,
        compact_prompt,
        latest_compaction,
    )

    records = _records("context-queued", COMMANDS)
    # Only the second compact is part of this case: its boundary follows the first one's output.
    first = next(i for i, r in enumerate(records) if "canceled" in str(r.get("content")))
    records = [*_end(records), *records[first + 1 :]]
    boundary = _index(records, subtype="compact_boundary")
    records[boundary]["logicalParentUuid"] = records[0]["uuid"]
    path = tmp_path / "session.jsonl"
    paths = ActivityPaths(path, tmp_path / "subagents")
    if not output:
        records = records[:-1]
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    prompt = compact_prompt(paths, shells=[])
    found = latest_compaction(paths, SID, now=NOW.timestamp(), window=None)
    assert prompt is not None
    assert (prompt.blocker != NO_TURN_END) is output
    assert (found is not None) is output


@pytest.mark.parametrize("extra", ["queued", "taken back", "snapshot", "prompt"])
def test_anything_else_beside_a_local_command_still_hides_them(tmp_path: Path, extra: str) -> None:
    from jailbee.accounts.adapters.claude_activity import find_turn_end
    from jailbee.accounts.adapters.claude_commands import without_local_commands

    records = _records("idle")
    boundary = _index(records, subtype="compact_boundary")
    records = [*records[: boundary + 5], *TURN.local_command(AT, "/model x")]
    more = {
        "queued": [TURN.queue(AT, "enqueue")],
        "taken back": [TURN.queue(AT, "enqueue"), TURN.queue(AT, "popAll")],
        "snapshot": [{"type": "file-history-snapshot", "messageId": "next", "snapshot": {}}],
        "prompt": [TURN.user(AT, "Go on.")],
    }[extra]

    def end(rows: list[dict[str, Any]]) -> object:
        raw = "".join(json.dumps(r) + "\n" for r in rows).encode()
        return find_turn_end(without_local_commands(raw))

    assert end(records) is not None
    assert end([*records, *more]) is None


def test_a_local_command_without_a_compaction_still_hides_the_turn_end() -> None:
    """What may start a checkpoint's action is not relaxed."""
    from jailbee.accounts.adapters.claude_commands import without_local_commands

    records = [*_end(_records("idle")), *TURN.local_command(AT, "/model x")]
    raw = "".join(json.dumps(r) + "\n" for r in records).encode()
    assert without_local_commands(raw) == raw
