"""Public follow behavior for Claude subagent identity guards."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from pytest_mock import MockerFixture

from jailbee.transcripts.claude import ClaudeSource

SESSION = "11111111-1111-4111-8111-111111111111"
CALL_ID = "toolu_agent"
AGENT_A = "ab00000000000001"
AGENT_B = "ab00000000000002"


def _record(kind: str, *, timestamp: str, **fields: object) -> str:
    return json.dumps({"type": kind, "timestamp": timestamp, "sessionId": SESSION, **fields}) + "\n"


def _launch(*, sidechain: bool = False) -> str:
    return _record(
        "assistant",
        timestamp="2026-11-01T10:06:01Z",
        isSidechain=sidechain,
        message={
            "id": "msg_agents",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": [
                {
                    "type": "tool_use",
                    "id": CALL_ID,
                    "name": "Agent",
                    "input": {"description": "Inspect the tests", "subagent_type": "Explore"},
                }
            ],
        },
    ) + _record(
        "user",
        timestamp="2026-11-01T10:06:02Z",
        toolUseResult={"status": "async_launched", "agentId": AGENT_A},
        message={
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": CALL_ID,
                    "content": f"Async agent launched. agentId: {AGENT_A}",
                }
            ],
        },
    )


def _agent(directory: Path, agent_id: str) -> None:
    (directory / f"agent-{agent_id}.jsonl").write_text(
        _record("user", timestamp="2026-11-01T10:06:03Z", isSidechain=True, agentId=agent_id)
    )
    (directory / f"agent-{agent_id}.meta.json").write_text(
        json.dumps({"agentType": "Explore", "toolUseId": CALL_ID})
    )


def _setup(
    tmp_path: Path, *, sidechain: bool = False, transcript_result: bool = True
) -> tuple[Path, Path]:
    transcript = tmp_path / f"{SESSION}.jsonl"
    transcript.write_text(_launch(sidechain=sidechain))
    directory = transcript.with_suffix("") / "subagents"
    directory.mkdir(parents=True)
    if transcript_result:
        return transcript, directory
    (directory / f"agent-{AGENT_A}.meta.json").write_text(
        json.dumps({"agentType": "Explore", "toolUseId": CALL_ID})
    )
    return transcript, directory


def test_ambiguous_call_to_agent_identity_is_not_followed(tmp_path: Path) -> None:
    transcript, directory = _setup(tmp_path)
    _agent(directory, AGENT_A)
    _agent(directory, AGENT_B)
    transcript.write_text(_launch().splitlines()[0] + "\n")

    assert ClaudeSource().subagent_activity(transcript) == ()


def test_launched_agent_without_a_transcript_is_not_followed(tmp_path: Path) -> None:
    transcript, _ = _setup(tmp_path, transcript_result=False)

    assert ClaudeSource().subagent_activity(transcript) == ()


def test_sidechain_agent_calls_do_not_appear_in_follow_rows(tmp_path: Path) -> None:
    transcript, directory = _setup(tmp_path, sidechain=True)
    _agent(directory, AGENT_A)

    assert ClaudeSource().subagent_activity(transcript) == ()


def _orphan_notice(*agent_ids: str, timestamp: str) -> str:
    # Written on resume for background agents with no completion record.
    ids = "".join(f"<task-id>{agent_id}</task-id>\n" for agent_id in agent_ids)
    content = (
        f"<task-notification>\n{ids}<status>stopped</status>\n"
        f"<summary>{len(agent_ids)} background agents didn't finish before the previous "
        f'session ended: "Inspect the tests" ({agent_ids[0]}).</summary>\n'
        "<note>No completion record was found for them in the previous session. Resume any "
        "of them by sending a message to its id with SendMessage.</note>\n"
        "</task-notification>"
    )
    return _record(
        "queue-operation", timestamp=timestamp, operation="enqueue", content=content
    ) + _record(
        "user",
        timestamp=timestamp,
        isSidechain=False,
        promptSource="system",
        origin={"kind": "task-notification"},
        queueSkipAttachments=True,
        message={"role": "user", "content": content},
    )


def test_resume_orphan_notice_ends_every_named_background_agent(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    from jailbee.transcripts import claude

    class Clock(datetime):
        @classmethod
        def now(cls, tz: object = None) -> datetime:
            return datetime(2026, 11, 1, 10, 10, tzinfo=UTC)

    mocker.patch.object(claude, "datetime", Clock)
    transcript, directory = _setup(tmp_path)
    _agent(directory, AGENT_A)
    [running] = ClaudeSource().subagent_activity(transcript)
    assert running.ended_at is None

    with transcript.open("a") as f:
        f.write(_orphan_notice("ab00000000000099", AGENT_A, timestamp="2026-11-01T10:07:00Z"))
    [stopped] = ClaudeSource().subagent_activity(transcript)
    assert stopped.agent_id == AGENT_A
    assert stopped.ended_at == datetime(2026, 11, 1, 10, 7, tzinfo=UTC)
