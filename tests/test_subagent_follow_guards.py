"""Public follow behavior for Claude subagent identity guards."""

from __future__ import annotations

import json
from pathlib import Path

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
