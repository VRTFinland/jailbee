"""Replay real Claude Code 2.1.357 compactions with background work alive.

The fixtures are sanitized excerpts of live sessions (recipe and verdicts:
docs/manual-testing.md, "Background work across /compact"). `observations.json`
says how many records were on disk, and which session status Claude reported,
at each moment. The tests pin what today's parsers and guards make of them.

Sanitizing cut most records down to the fields the parsers read. The fixtures
prove which records come in which order, not that full payloads are tolerated.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from jailbee.accounts.adapters import claude_activity as ca
from jailbee.accounts.adapters.claude import ClaudeAdapter
from jailbee.accounts.adapters.claude_compact import NO_TURN_END, latest_compaction
from jailbee.accounts.models import ActivityPaths, CommandShell, Compaction
from jailbee.orchestration.agent_watch import (
    AgentStatus,
    RestartIdleEvidence,
    compact_idle_evidence,
    restart_idle_evidence,
)
from jailbee.transcripts.claude import ClaudeSource
from tests.conftest import make_config
from tests.transcript_turns import Turn

FIXTURES = Path(__file__).parent / "fixtures" / "transcripts" / "claude-compact-survival"
OBSERVATIONS: dict[str, list[dict[str, Any]]] = json.loads(
    (FIXTURES / "observations.json").read_text(encoding="utf-8")
)
SID = "00000001-0000-4000-8000-000000000001"
NOW = datetime(2027, 1, 1, tzinfo=UTC)

SAFE, COMPACTING, BOUNDARY = "safe prompt", "compacting", "boundary observed"
MANUAL = [case for case in OBSERVATIONS if case != "automatic"]
STEPS = ["subagent-steps", "both-steps", "subagent-stream", "both-stream"]
"""The subagent made separate tool calls before and after the boundary.

Its own transcript is `<case>.agent.jsonl`. In the `stream` cases it never paused:
calls went on through the compaction and the continuation."""
QUIET = ["idle", "bash-after", "subagent-after", "both-after", "compact-in-turn", *STEPS]
"""Nothing was queued during these compactions, so the session came to rest."""
DURING = ["bash-during", "subagent-during", "both-during", "race"]
"""Work finished during these compactions; its notification waited in the queue."""
BASH_RUNS = "opaque Claude command wrapper `bash` (pid 9)"
WITH_SUBAGENT = ["subagent-after", "subagent-during", "both-after", "both-during"]


def _seen(case: str, label: str) -> tuple[list[dict[str, Any]], str]:
    """The records on disk and the session status at one observed moment."""
    seen = next(o for o in OBSERVATIONS[case] if o["label"] == label)
    lines = (FIXTURES / f"{case}.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines[: seen["records"]]], seen["status"]


def _raw(records: list[dict[str, Any]]) -> bytes:
    return "".join(json.dumps(record) + "\n" for record in records).encode()


def _compaction(tmp_path: Path, records: list[dict[str, Any]]) -> Compaction | None:
    transcript = tmp_path / "session.jsonl"
    transcript.write_bytes(_raw(records))
    paths = ActivityPaths(transcript, tmp_path / "subagents")
    return latest_compaction(paths, SID, now=NOW.timestamp(), window=None)


def _boundary(records: list[dict[str, Any]]) -> dict[str, Any]:
    return next(r for r in records if r.get("subtype") == "compact_boundary")


def _guard(
    tmp_path: Path,
    mocker,
    records: list[dict[str, Any]],
    state: str,
    *,
    waiters_only: bool,
    commands: tuple[CommandShell, ...] | None = None,
    check=restart_idle_evidence,
    logs: dict[str, list[dict[str, Any]]] | None = None,
) -> RestartIdleEvidence | str:
    """The idle guard's answer for these records and this session status."""
    cfg = make_config(tmp_path)
    adapter = ClaudeAdapter()
    sessions = adapter.session_home(cfg, "kid") / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)
    (sessions / "123.json").write_text(
        json.dumps({"pid": 123, "procStart": "42", "status": state, "sessionId": SID})
    )
    subagents = adapter.config_home(cfg) / "projects" / "-work-repo" / SID / "subagents"
    subagents.mkdir(parents=True, exist_ok=True)
    # Any earlier subagent leaves its transcript behind, as in a long-lived session.
    (subagents / "agent-a0000000000000000.jsonl").write_text("{}\n")
    for agent_id, log in (logs or {}).items():
        (subagents / f"agent-{agent_id}.jsonl").write_bytes(_raw(log))
    (subagents.parent.parent / f"{SID}.jsonl").write_bytes(_raw(records))
    mocker.patch("jailbee.accounts.adapters.base.get_adapter", return_value=adapter)
    status = AgentStatus(
        True,
        "claude",
        pid=123,
        proc_start=42,
        waiters_only=waiters_only,
        processes_clear=False,
        process_snapshot="stable" if waiters_only else None,
        process_blocker=None if waiters_only else BASH_RUNS,
        commands=commands,
    )
    return check(cfg, "kid", status, now=NOW)


@pytest.mark.parametrize("case", ["bash-after", "bash-during", "race", *WITH_SUBAGENT])
def test_the_turn_end_counts_running_subagents_but_not_background_bash(case: str) -> None:
    records, _ = _seen(case, SAFE)

    # A running background Bash leaves no trace here: only the process tree knows it.
    assert ca.turn_end_background(_raw(records)) is (case not in WITH_SUBAGENT)


@pytest.mark.parametrize("case", MANUAL)
def test_a_running_compaction_is_neither_idle_nor_complete(
    tmp_path: Path, mocker, case: str
) -> None:
    records, state = _seen(case, COMPACTING)

    assert ca.turn_end_background(_raw(records)) is None
    assert _compaction(tmp_path, records) is None
    evidence = _guard(tmp_path, mocker, records, state, waiters_only=True)
    assert evidence == "session state is busy"


@pytest.mark.parametrize("label", ["active turn", "input queued in turn"])
@pytest.mark.parametrize("case", ["queued-input", "compact-in-turn"])
def test_an_active_turn_is_neither_idle_nor_complete(
    tmp_path: Path, mocker, case: str, label: str
) -> None:
    records, state = _seen(case, label)
    assert state == "busy"

    assert _compaction(tmp_path, records) is None
    # Refused on the transcript alone, even if the status file lagged behind.
    evidence = _guard(tmp_path, mocker, records, "idle", waiters_only=True)
    assert evidence == "subagents running or background activity unknown"


def test_a_queued_compaction_about_to_start_is_not_idle(tmp_path: Path, mocker) -> None:
    # Really observed: the turn has ended and the status says so, but the
    # `/compact` typed during that turn is already taken from the queue. Only the
    # trailing file-history-snapshot refuses it after the turn end; the next test drops it.
    records, state = _seen("compact-in-turn", "queued compaction starting")
    assert state == "shell"
    assert [r.get("subtype", r["type"]) for r in records[-2:]] == [
        "turn_duration",
        "file-history-snapshot",
    ]

    evidence = _guard(tmp_path, mocker, records, state, waiters_only=True)

    assert evidence == "subagents running or background activity unknown"


@pytest.mark.parametrize("check", [restart_idle_evidence, compact_idle_evidence])
def test_a_dequeued_compaction_is_not_idle_at_the_bare_turn_end(
    tmp_path: Path, mocker, check: Any
) -> None:
    # One record earlier than above. Whether the disk ever held exactly this
    # while the status said `shell` was not observed.
    records, state = _seen("compact-in-turn", "queued compaction starting")

    evidence = _guard(
        tmp_path, mocker, records[:-1], state, waiters_only=True, commands=(), check=check
    )

    assert not isinstance(evidence, RestartIdleEvidence)


COMPACT: dict[str, Any] = {"commands": (), "check": compact_idle_evidence}


def _agent_log(case: str, label: str, records: list[dict[str, Any]]) -> Any:
    """The subagent's own transcript at one moment, and the shells of its commands."""
    launches = [r.get("toolUseResult") for r in records]
    agent = next((x["agentId"] for x in launches if x and "agentId" in x), None)
    if agent is None:
        return {}, ()
    source = FIXTURES / f"{case}.agent.jsonl"
    if source.exists():
        seen = next(o for o in OBSERVATIONS[case] if o["label"] == label)
        lines = source.read_text(encoding="utf-8").splitlines()[: seen["agent_records"]]
        log = [json.loads(line) for line in lines]
    else:  # Not retained: the recipe has it wait in a single command.
        log = [Turn(SID).bash(NOW, "bash hold.sh S", "toolu_S")]
    blocks = [b for r in log for b in (r.get("message") or {}).get("content") or () if "type" in b]
    calls = {b["id"] for b in blocks if b["type"] == "tool_use" and b["name"] == "Bash"}
    calls -= {b["tool_use_id"] for b in blocks if b["type"] == "tool_result"}
    return {agent: log}, tuple(CommandShell(f"bforeground{n}") for n in range(len(calls)))


def _background(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, records: list[dict[str, Any]]
) -> list[tuple[str, bool]]:
    """Each background task the transcript reader knows, and whether it completed."""
    # The fixtures are older than the age at which running work is presumed gone.
    monkeypatch.setattr("jailbee.transcripts.claude.BACKGROUND_STALE_AFTER", timedelta.max)
    subagents = tmp_path / SID / "subagents"
    subagents.mkdir(parents=True)
    for record in records:
        launch = record.get("toolUseResult") or {}
        if "agentId" in launch:
            # Claude keeps each subagent's own transcript next to the session's.
            (subagents / f"agent-{launch['agentId']}.jsonl").write_text("{}\n")
    transcript = tmp_path / f"{SID}.jsonl"
    transcript.write_bytes(_raw(records))
    source = ClaudeSource()
    shells = [s for s in source.shell_activity(transcript) if s.kind == "background"]
    agents = source.subagent_activity(transcript)
    return [("bash", s.outcome == "completed") for s in shells] + [
        ("subagent", a.ended_at is not None) for a in agents
    ]


@pytest.mark.parametrize(
    ("case", "work"),
    [
        ("bash-after", ["bash"]),
        ("subagent-after", ["subagent"]),
        ("both-after", ["bash", "subagent"]),
        ("subagent-steps", ["subagent"]),
        ("both-steps", ["bash", "subagent"]),
        ("subagent-stream", ["subagent"]),
        ("both-stream", ["bash", "subagent"]),
        ("bash-during", ["bash"]),
        ("race", ["bash"]),
        ("subagent-during", ["subagent"]),
        ("both-during", ["bash", "subagent"]),
    ],
)
def test_work_is_followed_across_the_compaction_to_its_notification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str, work: list[str]
) -> None:
    before, _ = _seen(case, COMPACTING)
    after, _ = _seen(case, "before continuation after wake-up")

    running = _background(tmp_path / "before", monkeypatch, before)
    assert running == [(kind, False) for kind in work]
    if case not in DURING:
        boundary, _ = _seen(case, "after continuation, work still running")
        assert _background(tmp_path / "compacted", monkeypatch, boundary) == running
    assert _background(tmp_path / "after", monkeypatch, after) == [(kind, True) for kind in work]


@pytest.mark.parametrize("case", WITH_SUBAGENT)
def test_a_running_subagent_keeps_the_status_busy_at_a_safe_prompt(
    tmp_path: Path, mocker, case: str
) -> None:
    # The main turn has ended, yet the session file cannot tell it from an active one.
    records, state = _seen(case, SAFE)

    evidence = _guard(tmp_path, mocker, records, state, waiters_only=True)

    assert evidence == "session state is busy"


@pytest.mark.parametrize("case", WITH_SUBAGENT)
def test_a_running_subagent_is_refused_even_if_the_status_looks_idle(
    tmp_path: Path, mocker, case: str
) -> None:
    # Not observed together: the count must refuse alone if the status ever lags.
    records, _ = _seen(case, SAFE)
    end = next(r for r in reversed(records) if r.get("subtype") == "turn_duration")
    assert end["pendingBackgroundAgentCount"] == 1

    evidence = _guard(tmp_path, mocker, records, "shell", waiters_only=True)
    assert evidence == "subagents running or background activity unknown"

    # Nothing else in these records refuses.
    del end["pendingBackgroundAgentCount"]
    evidence = _guard(tmp_path, mocker, records, "shell", waiters_only=True)
    assert isinstance(evidence, RestartIdleEvidence), evidence


@pytest.mark.parametrize("case", ["bash-after", "bash-during"])
def test_a_running_bash_is_refused_by_the_process_check(tmp_path: Path, mocker, case: str) -> None:
    records, state = _seen(case, SAFE)
    assert state == "shell"

    evidence = _guard(tmp_path, mocker, records, state, waiters_only=False)

    assert evidence == f"busy: {BASH_RUNS}"


def _subagent_counted(records: list[dict[str, Any]]) -> bool:
    end = next(r for r in reversed(records) if r.get("subtype") == "turn_duration")
    return "pendingBackgroundAgentCount" in end


READY = {
    "idle": {SAFE, BOUNDARY, "before continuation", "after continuation"},
    "bash-after": {
        SAFE,
        BOUNDARY,
        "before continuation, work still running",
        "after continuation, work still running",
        "before continuation after wake-up",
        "after continuation after wake-up",
    },
    "bash-during": {
        SAFE,
        "before continuation after wake-up",
        "after continuation after wake-up",
    },
    "race": {SAFE, "before continuation after wake-up", "after continuation after wake-up"},
    "subagent-during": {
        SAFE,
        "before continuation after wake-up",
        "after continuation after wake-up",
    },
    "both-during": {SAFE, "before continuation after wake-up", "after continuation after wake-up"},
    **{
        case: {
            SAFE,
            BOUNDARY,
            "before continuation, work still running",
            "after continuation, work still running",
            # Refused as seen, with status `shell`: its last answer was not on disk yet.
            "subagent finishing, not yet notified",
            "before continuation after wake-up",
            "after continuation after wake-up",
        }
        for case in ["subagent-after", "both-after", *STEPS]
    },
    "queued-input": {SAFE},
    "compact-in-turn": {BOUNDARY},
    # Cut at the turn end: the launch of the subagent that it counts is not there.
    "automatic": set(),
}
"""Every observed moment at which the main agent was at rest."""


@pytest.mark.parametrize("state", ["observed", "shell", "busy"])
@pytest.mark.parametrize(
    ("case", "label"), [(case, o["label"]) for case, seen in OBSERVATIONS.items() for o in seen]
)
def test_compaction_is_allowed_only_at_the_verified_prompts(
    tmp_path: Path, mocker, monkeypatch: pytest.MonkeyPatch, case: str, label: str, state: str
) -> None:
    # The other runs give a status that was not seen then: the transcript must refuse alone,
    # and a prompt with a running subagent passes only as busy, any other one never does.
    monkeypatch.setattr("jailbee.transcripts.claude.BACKGROUND_STALE_AFTER", timedelta.max)
    records, observed = _seen(case, label)
    running = [
        kind for kind, done in _background(tmp_path / "work", monkeypatch, records) if not done
    ]
    logs, shells = _agent_log(case, label, records)

    evidence = _guard(
        tmp_path,
        mocker,
        records,
        observed if state == "observed" else state,
        waiters_only=False,
        commands=(
            *(CommandShell("b00000000") for kind in running if kind == "bash"),
            *(shells if "subagent" in running else ()),
        ),
        check=compact_idle_evidence,
        logs=logs,
    )

    status = observed if state == "observed" else state
    ready = label in READY[case] and (status == "busy") is _subagent_counted(records)
    assert isinstance(evidence, RestartIdleEvidence) is ready, evidence
    if label in READY[case] and status == "shell" and not ready:
        assert evidence == "a background subagent has finished and is about to report back"


def test_the_idle_control_is_idle(tmp_path: Path, mocker) -> None:
    records, state = _seen("idle", SAFE)

    evidence = _guard(tmp_path, mocker, records, state, waiters_only=True)

    assert isinstance(evidence, RestartIdleEvidence), evidence


@pytest.mark.parametrize("case", QUIET)
def test_a_finished_compaction_is_confirmed(tmp_path: Path, case: str) -> None:
    records, _ = _seen(case, BOUNDARY)
    boundary = _boundary(records)

    found = _compaction(tmp_path, records)

    assert found is not None
    assert found.at == datetime.fromisoformat(boundary["timestamp"])
    assert found.post_tokens == boundary["compactMetadata"]["postTokens"]


def test_an_attachment_without_a_time_is_not_part_of_the_compaction(tmp_path: Path, mocker) -> None:
    # A next turn's attachment can reach the disk before its user record does, so
    # one that cannot be placed before the boundary proves nothing. A later time
    # is covered by test_manual_compaction_does_not_hide_new_work.
    records = _seen("idle", BOUNDARY)[0]
    last = next(r for r in reversed(records) if r["type"] == "attachment")
    assert _compaction(tmp_path, records) is not None
    evidence = _guard(tmp_path, mocker, records, "shell", waiters_only=True)
    assert isinstance(evidence, RestartIdleEvidence), evidence

    del last["timestamp"]

    assert _compaction(tmp_path, records) is None
    evidence = _guard(tmp_path, mocker, records, "shell", waiters_only=True)
    assert evidence == "subagents running or background activity unknown"


@pytest.mark.parametrize("case", ["subagent-after", "both-after", "both-steps", "both-stream"])
def test_a_subagent_still_counts_as_running_after_the_compaction(case: str) -> None:
    records, _ = _seen(case, BOUNDARY)

    assert ca.turn_end_background(_raw(records)) is False


@pytest.mark.parametrize("case", DURING)
def test_work_finishing_during_compaction_leaves_the_turn_end_unknown(
    tmp_path: Path, mocker, case: str
) -> None:
    # The notification waits in the queue and starts a turn right after the boundary.
    records, _ = _seen(case, BOUNDARY)
    before = records[: records.index(_boundary(records))]
    assert [r["operation"] for r in before if r["type"] == "queue-operation"].count("enqueue")

    # Unknown, not merely "a subagent runs": a new turn is about to begin.
    assert ca.turn_end_background(_raw(records)) is None
    # `shell` was seen here in one case and `busy` in the others; neither may pass.
    evidence = _guard(tmp_path, mocker, records, "shell", waiters_only=True)
    assert evidence == "subagents running or background activity unknown"


def test_the_status_can_look_idle_just_before_a_queued_notification_runs(tmp_path: Path) -> None:
    # Really observed: a confirmed boundary and an idle status, with a turn about to start.
    records, state = _seen("subagent-during", BOUNDARY)

    assert state == "shell"
    assert _compaction(tmp_path, records) is not None


@pytest.mark.parametrize(
    ("case", "label"),
    [
        ("idle", "after continuation"),
        ("bash-after", "after continuation, work still running"),
        ("subagent-after", "after continuation, work still running"),
        ("both-after", "after continuation, work still running"),
        *((case, "after continuation, work still running") for case in STEPS),
        ("bash-during", "before continuation after wake-up"),
        ("subagent-during", "before continuation after wake-up"),
        ("both-during", "before continuation after wake-up"),
        ("queued-input", BOUNDARY),
    ],
)
def test_the_next_turn_hides_the_compaction(tmp_path: Path, case: str, label: str) -> None:
    records, _ = _seen(case, label)
    assert _boundary(records)["compactMetadata"]["trigger"] == "manual"

    assert _compaction(tmp_path, records) is None


@pytest.mark.parametrize("case", DURING)
def test_a_delivered_notification_alone_hides_the_compaction(tmp_path: Path, case: str) -> None:
    # The first record of the woken turn, before the model has answered.
    records, _ = _seen(case, "before continuation after wake-up")
    start = records.index(_boundary(records))
    woken = next(
        i
        for i, r in enumerate(records)
        if i > start and (r.get("origin") or {}).get("kind") == "task-notification"
    )

    assert _compaction(tmp_path, records[: woken + 1]) is None
    assert _compaction(tmp_path, records[:woken]) is not None


def test_an_automatic_compaction_is_neither_idle_nor_a_manual_completion(
    tmp_path: Path, mocker
) -> None:
    # It runs inside a turn: no `/compact` echo, and the turn goes on afterwards.
    records, state = _seen("automatic", BOUNDARY)
    assert _boundary(records)["compactMetadata"]["trigger"] == "auto"
    assert state == "busy"
    summary = next(i for i, r in enumerate(records) if r.get("isCompactSummary"))

    assert _compaction(tmp_path, records[: summary + 1]) is None
    assert ca.turn_end_background(_raw(records)) is None
    # Refused on the transcript alone, even if the status file lagged behind.
    evidence = _guard(tmp_path, mocker, records, "shell", waiters_only=True)
    assert evidence == "subagents running or background activity unknown"


def _agent(case: str) -> list[dict[str, Any]]:
    """The subagent's own transcript."""
    lines = (FIXTURES / f"{case}.agent.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def _blocks(records: list[dict[str, Any]], kind: str) -> list[tuple[str, dict[str, Any]]]:
    """Each content block of one kind, with the time of its record."""
    return [
        (r["timestamp"], block)
        for r in records
        if isinstance((r.get("message") or {}).get("content"), list)
        for block in r["message"]["content"]
        if block["type"] == kind
    ]


def _continued(records: list[dict[str, Any]]) -> tuple[str, str]:
    """When the first continuation was sent, and when the turn answering it ended."""
    answer = next(at for at, b in _blocks(records, "text") if b["text"] == "CONTINUED-1")
    sent = [r["timestamp"] for r in records if r.get("promptSource") == "typed"]
    ends = [r["timestamp"] for r in records if r.get("subtype") == "turn_duration"]
    return max(at for at in sent if at < answer), min(at for at in ends if at > answer)


@pytest.mark.parametrize("case", STEPS)
def test_a_subagent_goes_on_making_tool_calls_after_the_boundary(case: str) -> None:
    records, _ = _seen(case, "after continuation after wake-up")
    boundary = _boundary(records)["timestamp"]
    agent = _agent(case)
    calls = _blocks(agent, "tool_use")
    results = {b["tool_use_id"]: at for at, b in _blocks(agent, "tool_result")}

    assert any(at < boundary for at, _ in calls)
    assert sum(at > boundary for at, _ in calls) >= 2
    # Every call was answered, and only then did the subagent finish.
    assert set(results) == {call["id"] for _, call in calls}
    assert agent[-1]["message"]["stop_reason"] == "end_turn"
    assert agent[-1]["timestamp"] > max(results.values())
    sent, ended = _continued(records)
    assert boundary < sent
    assert any(sent < at < ended for at, _ in calls) is case.endswith("stream")


@pytest.mark.parametrize("case", STEPS)
def test_each_task_notifies_the_session_exactly_once(case: str) -> None:
    records, _ = _seen(case, "after continuation after wake-up")
    launched = [
        r["message"]["content"][0]["tool_use_id"]
        for r in records
        if {"agentId", "backgroundTaskId"} & set(r.get("toolUseResult") or {})
    ]
    # Delivered as a turn of its own, or folded into a running one.
    delivered = [
        r["message"]["content"] if r["type"] == "user" else r["attachment"]["prompt"]
        for r in records
        if (r.get("origin") or (r.get("attachment") or {}).get("origin") or {}).get("kind")
        == "task-notification"
    ]

    assert len(launched) == (2 if case.startswith("both") else 1)
    assert sorted(text.split("<tool-use-id>")[1].split("<")[0] for text in delivered) == launched
    assert {r["sessionId"] for r in [*records, *_agent(case)] if "sessionId" in r} == {SID}


def _repeats_a_known_snapshot(records: list[dict[str, Any]]) -> bool:
    """Whether the last snapshot names a message that is already in the transcript."""
    at, last = next(
        (i, r)
        for i, r in reversed(list(enumerate(records)))
        if r["type"] == "file-history-snapshot"
    )
    return last["messageId"] in {r.get("uuid") for r in records[:at]}


@pytest.mark.parametrize("case", STEPS)
def test_a_working_subagent_keeps_the_status_busy_at_a_safe_prompt(
    tmp_path: Path, mocker, case: str
) -> None:
    records, state = _seen(case, SAFE)

    evidence = _guard(tmp_path, mocker, records, state, waiters_only=True)

    assert evidence == "session state is busy"


@pytest.mark.parametrize("case", ["subagent-steps", "subagent-stream"])
def test_a_subagents_tool_call_can_hide_the_turn_end(case: str) -> None:
    # Really observed: the main prompt is at rest, but the subagent's call repeated
    # the snapshot of the prompt that started it.
    records, _ = _seen(case, SAFE)
    snapshot = next(r for r in reversed(records) if r["type"] == "file-history-snapshot")

    assert ca.turn_end_background(_raw(records)) is None
    # It is the only unknown record after the turn end, and still hides it after /compact.
    compacted, _ = _seen(case, BOUNDARY)
    assert ca.turn_end_background(_raw(compacted)) is None
    for seen in (records, compacted):
        seen.remove(snapshot)
        assert ca.turn_end_background(_raw(seen)) is False


@pytest.mark.parametrize("case", ["both-steps", "both-stream"])
def test_a_turn_end_stays_readable_once_the_snapshot_was_repeated_in_the_turn(case: str) -> None:
    records, _ = _seen(case, SAFE)
    assert _repeats_a_known_snapshot(records)

    assert ca.turn_end_background(_raw(records)) is False


@pytest.mark.parametrize("case", ["subagent-steps", "both-steps"])
def test_a_subagents_tool_call_does_not_hide_a_finished_compaction(
    tmp_path: Path, case: str
) -> None:
    records, _ = _seen(case, "before continuation, work still running")
    assert records[-1]["type"] == "file-history-snapshot"

    assert _compaction(tmp_path, records) is not None
    # The restart check reads every record and stays with unknown.
    assert ca.turn_end_background(_raw(records)) is None


def _no_untracked(records: list[dict[str, Any]]) -> None:
    del records[-1]["snapshot"]["hasUntrackedChanges"]


def _names_a_new_message(records: list[dict[str, Any]]) -> None:
    records[-1]["messageId"] = "not-written-yet"


def _first_of_its_message(records: list[dict[str, Any]]) -> None:
    message = records[-1]["messageId"]
    records[:-1] = [r for r in records[:-1] if r.get("messageId") != message]


def _message_not_on_disk(records: list[dict[str, Any]]) -> None:
    message = records[-1]["messageId"]
    next(r for r in records if r.get("uuid") == message)["uuid"] = "other"


def _an_update(records: list[dict[str, Any]]) -> None:
    records[-1]["isSnapshotUpdate"] = True


def _no_subagent(records: list[dict[str, Any]]) -> None:
    end = next(r for r in reversed(records) if r.get("subtype") == "turn_duration")
    del end["pendingBackgroundAgentCount"]


@pytest.mark.parametrize(
    "change",
    [
        _no_untracked,
        _names_a_new_message,
        _first_of_its_message,
        _message_not_on_disk,
        _an_update,
        _no_subagent,
    ],
)
def test_only_a_proven_repeat_of_a_snapshot_is_passed_over(
    tmp_path: Path,
    mocker,
    monkeypatch: pytest.MonkeyPatch,
    change: Callable[[list[dict[str, Any]]], None],
) -> None:
    monkeypatch.setattr("jailbee.transcripts.claude.BACKGROUND_STALE_AFTER", timedelta.max)
    records, _ = _seen("subagent-steps", SAFE)
    logs, shells = _agent_log("subagent-steps", SAFE, records)
    compact: dict[str, Any] = {**COMPACT, "commands": shells, "logs": logs}
    assert records[-1]["type"] == "file-history-snapshot"
    accepted = _guard(tmp_path, mocker, records, "busy", waiters_only=True, **compact)
    assert isinstance(accepted, RestartIdleEvidence), accepted

    change(records)

    for state in ("busy", "shell"):
        evidence = _guard(tmp_path, mocker, records, state, waiters_only=True, **compact)
        assert evidence == NO_TURN_END


def test_a_repeated_snapshot_names_a_message_already_on_disk() -> None:
    # What could tell a subagent's snapshot from the one that opens a compaction.
    for case in ("subagent-steps", "subagent-stream"):
        assert _repeats_a_known_snapshot(_seen(case, SAFE)[0])
    for case in ("subagent-steps", "both-steps"):
        assert _repeats_a_known_snapshot(_seen(case, "before continuation, work still running")[0])
    for case in MANUAL:
        assert not _repeats_a_known_snapshot(_seen(case, COMPACTING)[0]), case


@pytest.mark.parametrize("case", ["subagent-stream", "both-stream"])
def test_the_status_can_look_idle_before_a_finishing_subagent_notifies(
    tmp_path: Path, mocker, case: str
) -> None:
    # Really observed: `shell`, with no trace yet of the notification about to wake it.
    records, state = _seen(case, "subagent finishing, not yet notified")
    assert state == "shell"
    assert records[-1]["pendingBackgroundAgentCount"] == 1

    evidence = _guard(tmp_path, mocker, records, state, waiters_only=True)

    assert evidence == "subagents running or background activity unknown"
