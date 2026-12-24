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
SID = "00000001-0000-4000-8000-000000000001"
NOW = datetime(2027, 1, 1, tzinfo=UTC)
QUIET = ["idle", "bash-after", "subagent-after", "both-after", "subagent-steps", "both-stream"]
DURING = ["bash-during", "subagent-during", "both-during", "race"]


def _records(case: str) -> list[dict[str, Any]]:
    lines = (FIXTURES / f"{case}.jsonl").read_text(encoding="utf-8").splitlines()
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
    tmp_path: Path, records: list[dict[str, Any]], at: datetime, command: str = "/compact"
) -> SubmittedCompaction:
    transcript = tmp_path / "session.jsonl"
    transcript.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    paths = ActivityPaths(transcript, tmp_path / "subagents")
    return submitted_compaction(paths, SID, command, at=at, now=NOW.timestamp(), window=200_000)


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


@pytest.mark.parametrize("content", [None, "/compact"])
def test_a_queued_compact_command_is_not_newer_work(tmp_path: Path, content: str | None) -> None:
    record = TURN.queue(AT, "enqueue", content)
    found = _read(tmp_path, _during(record, before=True), _typed(_records("idle")))
    assert found.newer_work is None and found.unclear is not None


@pytest.mark.parametrize("change", ["automatic", "earlier command", "arguments"])
def test_a_compaction_by_someone_else_is_foreign(tmp_path: Path, change: str) -> None:
    records = _records("idle")
    boundary = records[_index(records, subtype="compact_boundary")]
    command = _command(records)
    at = _typed(records)
    if change == "automatic":
        boundary["compactMetadata"]["trigger"] = "auto"
    elif change == "earlier command":
        at += timedelta(seconds=1)
        assert at < datetime.fromisoformat(boundary["timestamp"])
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


def test_the_first_compaction_counts_and_the_next_one_is_newer_work(tmp_path: Path) -> None:
    records = _records("idle")
    boundary = _index(records, subtype="compact_boundary")
    first = datetime.fromisoformat(records[boundary]["timestamp"])
    again = [
        {
            **r,
            "timestamp": (datetime.fromisoformat(r["timestamp"]) + timedelta(hours=1)).isoformat(),
        }
        for r in records[boundary : boundary + 5]
    ]
    found = _read(tmp_path, [*records[: boundary + 5], *again], _typed(records))
    assert found.compaction is not None and found.compaction.at == first
    assert found.newer_work is not None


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
