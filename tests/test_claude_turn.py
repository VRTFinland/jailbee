"""Whether the turn that offered a checkpoint has ended with nothing newer behind it."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from jailbee.accounts.adapters.claude_turn import TAKEN_BACK, compacted_since, offered_turn
from jailbee.accounts.models import ActivityPaths, OfferedTurn
from tests.transcript_turns import Record, Turn, append

SID = "00000101-0000-4000-8000-000000000101"
REQUEST = "ck-0123456789ab"
CALL = "toolu_offer"
AT = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)
ACCEPTED = AT + timedelta(seconds=1)
LATER = AT + timedelta(seconds=3)
turn = Turn(SID)


@pytest.fixture
def paths(tmp_path: Path) -> ActivityPaths:
    transcript = tmp_path / f"{SID}.jsonl"
    transcript.write_text("")
    return ActivityPaths(transcript, tmp_path / SID / "subagents")


def read(paths: ActivityPaths) -> OfferedTurn:
    now = (AT + timedelta(minutes=5)).timestamp()
    return offered_turn(paths, REQUEST, accepted_at=ACCEPTED, now=now)


def offer(paths: ActivityPaths, *, ended: bool = True) -> None:
    append(paths.transcript, [turn.user(AT - timedelta(minutes=1), "Build it.")])
    append(paths.transcript, turn.offering(AT, REQUEST, CALL))
    append(paths.transcript, turn.answered(LATER, CALL))
    if ended:
        append(paths.transcript, turn.end(LATER))


def test_turn_is_open_until_its_end_is_recorded(paths: ActivityPaths) -> None:
    append(paths.transcript, turn.offering(AT, REQUEST, CALL))
    assert read(paths).state == "open"
    append(paths.transcript, turn.answered(LATER, CALL))
    assert read(paths).state == "open"
    append(paths.transcript, turn.end(LATER))
    assert read(paths) == OfferedTurn("ended", may_compact=True)


NEWER: dict[str, Callable[[], list[Record]]] = {
    "typed message": lambda: [turn.user(LATER, "Do this instead.")],
    "queued input": lambda: [turn.queue(LATER, "enqueue", "Do this instead.")],
    # Queued during the turn, taken just before or after its end: only the removal shows.
    "dequeued input": lambda: [turn.queue(LATER, "dequeue")],
    "background completion": lambda: [
        turn.queue(LATER, "enqueue", "<task-notification>\n<status>completed</status>"),
        turn.queue(LATER, "remove"),
        turn.attachment(LATER, "queued_command", prompt="<task-notification>"),
    ],
    "input delivered in the turn": lambda: [turn.attachment(LATER, "queued_command", prompt="x")],
    "task status": lambda: [turn.attachment(LATER, "task_status", status="completed")],
    "another command": lambda: [turn.bash(LATER, "git status", "toolu_other")],
    "another command's start": lambda: [turn.started(LATER, "git status", "toolu_other")],
    "another command's result": lambda: [turn.result(LATER, "toolu_other")],
    "scheduled task": lambda: [turn.system(LATER, "scheduled_task_fire", taskId="1")],
}


@pytest.mark.parametrize("ended", [False, True])
@pytest.mark.parametrize("newer", NEWER)
def test_newer_work_supersedes_the_turn_for_good(
    paths: ActivityPaths, ended: bool, newer: str
) -> None:
    offer(paths, ended=ended)
    append(paths.transcript, NEWER[newer]())
    assert read(paths).state == "superseded"
    # Being idle again later does not bring the permission back.
    append(paths.transcript, turn.end(LATER))
    assert read(paths).state == "superseded"


def _snapshot(message: object, *, untracked: bool | None = None) -> Record:
    marks = {} if untracked is None else {"hasUntrackedChanges": untracked}
    return {
        "type": "file-history-snapshot",
        "messageId": message,
        "snapshot": {"messageId": message, "trackedFileBackups": {}, **marks},
        "isSnapshotUpdate": False,
    }


@pytest.mark.parametrize("subagents", [0, 1])
@pytest.mark.parametrize("ended", [False, True])
def test_a_repeated_snapshot_is_no_new_work_where_something_explains_it(
    paths: ActivityPaths, ended: bool, subagents: int
) -> None:
    prompt = turn.user(AT, "Build it.")
    append(paths.transcript, [_snapshot(prompt["uuid"]), prompt])
    append(paths.transcript, turn.offering(AT, REQUEST, CALL))
    repeat = _snapshot(prompt["uuid"], untracked=True)
    end = turn.end(LATER)
    if subagents:
        next(r for r in end if r.get("subtype") == "turn_duration")[
            "pendingBackgroundAgentCount"
        ] = subagents
    records = [*turn.answered(LATER, CALL), *end]
    # In the turn its own first command writes one; at rest only a subagent's can.
    append(paths.transcript, [*records, repeat] if ended else [repeat, *records])
    assert read(paths).state == ("unproven" if ended and not subagents else "ended")


def test_a_later_checkpoint_forgets_the_subagent_of_an_earlier_turn(paths: ActivityPaths) -> None:
    prompt = turn.user(AT, "Build it.")
    append(paths.transcript, [_snapshot(prompt["uuid"]), prompt])
    append(paths.transcript, turn.offering(AT, REQUEST, "toolu_first"))
    end = turn.end(AT)
    next(r for r in end if r.get("subtype") == "turn_duration")["pendingBackgroundAgentCount"] = 1
    append(paths.transcript, [*turn.answered(AT, "toolu_first"), *end])
    append(paths.transcript, [*turn.offering(AT, REQUEST, CALL), *turn.answered(LATER, CALL)])
    append(paths.transcript, [*turn.end(LATER), _snapshot(prompt["uuid"], untracked=True)])
    assert read(paths).state == "unproven"


@pytest.mark.parametrize("ended", [False, True])
def test_a_snapshot_that_opens_a_message_proves_nothing(paths: ActivityPaths, ended: bool) -> None:
    prompt = turn.user(AT, "Build it.")
    append(paths.transcript, [_snapshot(prompt["uuid"]), prompt])
    append(paths.transcript, turn.offering(AT, REQUEST, CALL))
    end = turn.end(LATER)
    next(r for r in end if r.get("subtype") == "turn_duration")["pendingBackgroundAgentCount"] = 1
    opening = _snapshot("not-written-yet", untracked=True)
    append(paths.transcript, [*end, opening] if ended else [opening, *end])
    assert read(paths).state == "unproven"


def test_reply_after_the_turn_end_is_a_new_turn(paths: ActivityPaths) -> None:
    offer(paths)
    append(paths.transcript, turn.end(LATER))
    assert read(paths).state == "superseded"


@pytest.mark.parametrize("operation", ["dequeue", "remove", "popAll"])
def test_input_waiting_when_the_checkpoint_was_sent_supersedes(
    paths: ActivityPaths, operation: str
) -> None:
    before = AT - timedelta(seconds=5)
    append(paths.transcript, [turn.queue(before, "enqueue", "And then this.")])
    offer(paths)
    assert read(paths).state == "superseded"

    paths.transcript.write_text("")
    append(paths.transcript, [turn.queue(before, "enqueue", "And then this.")])
    append(paths.transcript, [turn.queue(before, operation)])
    offer(paths)
    assert read(paths).state == "ended"


def test_queue_records_of_earlier_turns_do_not_count(paths: ActivityPaths) -> None:
    before = AT - timedelta(minutes=9)
    append(paths.transcript, [turn.queue(before, "enqueue", "Lost."), *turn.end(before)])
    offer(paths)
    assert read(paths).state == "ended"


@pytest.mark.parametrize(
    "record",
    [
        {"type": "file-history-snapshot", "messageId": "m", "isSnapshotUpdate": False},
        {"type": "brand-new-record", "sessionId": SID},
        turn.attachment(LATER, "brand_new_attachment"),
        turn.system(LATER, "brand_new_subtype"),
        turn.assistant(LATER, {"type": "brand_new_block"}),
        {**turn.user(LATER, ""), "message": {"role": "user", "content": 7}},
        {**turn.assistant(LATER), "message": {"role": "assistant", "content": None}},
    ],
)
@pytest.mark.parametrize("ended", [False, True])
def test_unknown_records_prove_nothing(paths: ActivityPaths, ended: bool, record: Record) -> None:
    offer(paths, ended=ended)
    append(paths.transcript, [record])
    if not ended:
        append(paths.transcript, turn.end(LATER))
    assert read(paths).state in ("unproven", "superseded")
    assert read(paths).state == "unproven" or record["type"] == "assistant"


@pytest.mark.parametrize("name", ["environment", "total_tokens_reminder", "edited_text_file"])
def test_context_added_by_the_harness_is_not_new_work(paths: ActivityPaths, name: str) -> None:
    offer(paths, ended=False)
    append(paths.transcript, [turn.attachment(LATER, name), *turn.end(LATER)])
    assert read(paths).state == "ended"


@pytest.mark.parametrize("record", [*turn.request(LATER), turn.attachment(LATER, "environment")])
def test_the_start_of_a_model_call_after_the_end_is_not_a_safe_prompt(
    paths: ActivityPaths, record: Record
) -> None:
    offer(paths)
    append(paths.transcript, [record])
    assert read(paths).state == "unproven"


def test_half_written_record_is_read_again(paths: ActivityPaths) -> None:
    offer(paths)
    whole = json.dumps(turn.user(LATER, "New task."))
    with paths.transcript.open("a") as stream:
        stream.write(whole[:40])
    assert read(paths).state == "unproven"
    with paths.transcript.open("a") as stream:
        stream.write(whole[40:] + "\n")
    assert read(paths).state == "superseded"


@pytest.mark.parametrize("trigger", ["manual", "auto"])
def test_compaction_by_anyone_ends_the_permission(paths: ActivityPaths, trigger: str) -> None:
    offer(paths)
    boundary = turn.system(LATER, "compact_boundary", compactMetadata={"trigger": trigger})
    append(paths.transcript, [boundary, turn.user(LATER, "Summary of the conversation.")])
    assert read(paths).state == "compacted"


@pytest.mark.parametrize("content", ["/compact ", "/compact keep the plan", None])
@pytest.mark.parametrize("taken", ["not yet", "before the end", "after the end"])
@pytest.mark.parametrize("operation", ["dequeue", "remove"])
def test_queued_compact_command_waits_for_its_boundary(
    paths: ActivityPaths, content: str | None, taken: str, operation: str
) -> None:
    offer(paths, ended=False)
    append(paths.transcript, [turn.queue(LATER, "enqueue", content)])
    if taken == "before the end":
        append(paths.transcript, [turn.queue(LATER, operation)])
    append(paths.transcript, turn.end(LATER))
    if taken == "after the end":
        append(paths.transcript, [turn.queue(LATER, operation)])
    assert read(paths).state == "unproven"
    assert read(paths).may_compact
    append(paths.transcript, [turn.system(LATER, "compact_boundary")])
    assert read(paths).state == "compacted"


def test_compact_command_recorded_before_its_boundary_waits_too(paths: ActivityPaths) -> None:
    offer(paths)
    append(paths.transcript, [turn.queue(LATER, "enqueue", "/compact ")])
    append(paths.transcript, [turn.queue(LATER, "dequeue"), turn.user(LATER, "/compact")])
    assert (read(paths).state, read(paths).may_compact) == ("unproven", True)


BEFORE = AT - timedelta(seconds=5)
NOT_THE_USER: dict[str, list[Record]] = {
    "nothing": [],
    "notification": [turn.queue(BEFORE, "enqueue", "<task-notification>")],
    "woken turn": [{**turn.user(BEFORE, "x"), "origin": {"kind": "task-notification"}}],
    "meta": [{**turn.user(BEFORE, "x"), "isMeta": True}],
    "summary": [{**turn.user(BEFORE, "x"), "isCompactSummary": True}],
    "tool result": [turn.result(BEFORE, "toolu_other")],
    "folded notification": [
        turn.attachment(BEFORE, "queued_command", origin={"kind": "task-notification"})
    ],
    "turn end": turn.end(BEFORE),
    "compaction": turn.local_command(BEFORE, "/compact"),
}


@pytest.mark.parametrize("after", NOT_THE_USER)
def test_input_taken_back_before_the_checkpoint_may_still_be_in_the_box(
    paths: ActivityPaths, after: str
) -> None:
    append(paths.transcript, [turn.queue(BEFORE, "enqueue", "And this.")])
    append(paths.transcript, [turn.queue(BEFORE, "popAll"), *NOT_THE_USER[after]])
    if after == "notification":
        append(paths.transcript, [turn.queue(BEFORE, "remove")])
    append(paths.transcript, turn.offering(AT, REQUEST, CALL))
    append(paths.transcript, [*turn.answered(LATER, CALL), *turn.end(LATER)])
    assert read(paths) == OfferedTurn("unproven", TAKEN_BACK, may_compact=True)


@pytest.mark.parametrize(
    "sent",
    [
        turn.user(BEFORE, "And this, edited."),
        {**turn.user(BEFORE, "And this."), "origin": {"kind": "human"}},
        turn.attachment(BEFORE, "queued_command", prompt="And this.", origin={"kind": "human"}),
    ],
    ids=["message", "marked message", "folded message"],
)
def test_the_users_next_message_settles_what_they_took_back(
    paths: ActivityPaths, sent: Record
) -> None:
    append(paths.transcript, [turn.queue(BEFORE, "popAll"), sent])
    append(paths.transcript, turn.offering(AT, REQUEST, CALL))
    append(paths.transcript, [*turn.answered(LATER, CALL), *turn.end(LATER)])
    assert read(paths).state == "ended"


@pytest.mark.parametrize("content", ["/compact", None])
@pytest.mark.parametrize(
    "newer",
    [
        [turn.queue(LATER, "dequeue"), turn.user(LATER, "Do this instead.")],
        [turn.queue(LATER, "dequeue"), turn.queue(LATER, "dequeue")],
        [turn.queue(LATER, "enqueue", "Do this instead.")],
        [turn.queue(LATER, "remove"), turn.attachment(LATER, "queued_command", prompt="x")],
        [turn.queue(LATER, "popAll")],
    ],
    ids=["message", "second removal", "more input", "absorbed", "taken back"],
)
def test_input_beside_a_queued_compaction_is_new_work(
    paths: ActivityPaths, content: str | None, newer: list[Record]
) -> None:
    offer(paths, ended=False)
    append(paths.transcript, [turn.queue(LATER, "enqueue", content), *newer])
    assert read(paths).state == "superseded"
    assert not read(paths).may_compact


def test_real_compaction_queued_into_the_turn_is_never_new_work(paths: ActivityPaths) -> None:
    """The recorded order: enqueue, dequeue, turn end, metadata, and only then the boundary."""
    fixtures = Path(__file__).parent / "fixtures" / "transcripts" / "claude-compact-survival"
    records = [
        json.loads(line) for line in (fixtures / "compact-in-turn.jsonl").read_text().splitlines()
    ]
    queued = next(i for i, r in enumerate(records) if r.get("operation") == "enqueue")
    boundary = next(i for i, r in enumerate(records) if r.get("subtype") == "compact_boundary")
    call = records[queued + 1]["message"]["content"][0]["tool_use_id"]
    append(paths.transcript, turn.offering(AT, REQUEST, call))
    seen = []
    for record in records[queued : boundary + 1]:
        append(paths.transcript, [record])
        seen.append((read(paths).state, read(paths).may_compact))
    assert set(seen[:-1]) == {("unproven", True)}
    assert seen[-1] == ("compacted", False)


@pytest.mark.parametrize("agents", [0, 1])
def test_a_running_subagent_explains_a_busy_session(paths: ActivityPaths, agents: int) -> None:
    offer(paths, ended=False)
    assert not read(paths).may_compact  # The turn itself explains it.
    records = turn.end(LATER)
    end = next(record for record in records if record.get("subtype") == "turn_duration")
    end["pendingBackgroundAgentCount"] = agents
    append(paths.transcript, records)
    assert read(paths) == OfferedTurn("ended", may_compact=not agents)


@pytest.mark.parametrize(
    "reason",
    ["never", "other request", "too late", "no time", "sidechain", "defer", "other tool"],
)
def test_missing_command_proves_nothing(paths: ActivityPaths, reason: str) -> None:
    request = "ck-ffffffffffff" if reason == "other request" else REQUEST
    at = ACCEPTED + timedelta(seconds=1) if reason == "too late" else AT
    records = turn.offering(at, request, CALL)
    if reason == "sidechain":
        records = [{**record, "isSidechain": True} for record in records]
    if reason == "defer":
        reply = json.dumps(records).replace("--kind checkpoint", "--kind defer")
        records = json.loads(reply.replace("Resume here.", "A checkpoint follows after the tests."))
    if reason == "other tool":
        records = json.loads(json.dumps(records).replace('"name": "Bash"', '"name": "Write"'))
    if reason == "no time":
        records = [{k: v for k, v in record.items() if k != "timestamp"} for record in records]
    append(paths.transcript, [] if reason == "never" else records)
    append(paths.transcript, [*turn.answered(LATER, CALL), *turn.end(LATER)])
    assert read(paths).state == "unproven"


@pytest.mark.parametrize("kind", ["--kind=checkpoint", '--kind "checkpoint"', "--kind  checkpoint"])
def test_command_may_be_written_in_other_ways(paths: ActivityPaths, kind: str) -> None:
    command = f"jailbee inbox send message {kind} --request {REQUEST} --text x"
    append(paths.transcript, [turn.bash(AT, command, CALL), *turn.answered(LATER, CALL)])
    assert read(paths).state == "open"


def test_last_command_for_the_request_is_the_offer(paths: ActivityPaths) -> None:
    append(paths.transcript, turn.offering(AT - timedelta(seconds=9), REQUEST, "toolu_refused"))
    append(paths.transcript, turn.answered(AT - timedelta(seconds=8), "toolu_refused"))
    offer(paths)
    assert read(paths).state == "ended"


def test_command_sent_together_with_another_is_superseded(paths: ActivityPaths) -> None:
    offering = turn.offering(AT, REQUEST, CALL)
    sent = next(
        record
        for record in offering
        if record["type"] == "assistant" and "id" in record["message"]["content"][0]
    )
    sent["message"]["content"].append(
        {"type": "tool_use", "id": "toolu_2", "name": "Read", "input": {"file_path": "x"}}
    )
    append(paths.transcript, [*offering, *turn.answered(LATER, CALL)])
    assert read(paths).state == "superseded"


def test_unreadable_transcript_proves_nothing(tmp_path: Path) -> None:
    assert read(ActivityPaths(tmp_path / "gone.jsonl", tmp_path)).state == "unproven"


def test_compacted_since_reports_only_later_boundaries(paths: ActivityPaths) -> None:
    now = (AT + timedelta(minutes=5)).timestamp()
    assert compacted_since(paths, AT, now=now) is None
    sidechain = turn.system(LATER, "compact_boundary", compactMetadata={"trigger": "auto"})
    append(paths.transcript, [{**sidechain, "isSidechain": True}])
    assert compacted_since(paths, AT, now=now) is None
    boundary = turn.system(LATER, "compact_boundary", compactMetadata={"trigger": "auto"})
    append(paths.transcript, [boundary, *turn.end(LATER)])
    assert compacted_since(paths, AT, now=now) == LATER
    assert compacted_since(paths, LATER, now=now) is None
    quoted = turn.text(LATER, 'The record says "compact_boundary".')
    append(paths.transcript, [quoted])
    assert compacted_since(paths, AT, now=now) == LATER
