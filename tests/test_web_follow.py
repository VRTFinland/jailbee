"""Live transcript follow over `/api/ws`: subscribe, append, unsubscribe.

Through the WebSocket seam with a temporary config home holding a growing
transcript; the file watcher is a fake the test fires, so no timing is involved.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("markdown")

from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from jailbee.db import get_engine
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.protocol import CLOSE_UNAUTHORIZED, PROTOCOL_VERSION
from jailbee.web.ws_follow import MAX_SUBSCRIPTIONS, TOO_MANY_SUBSCRIPTIONS
from tests.load_env import scaled
from tests.web_fakes import (
    FakeClock,
    FakeSourceFactory,
    FakeWatchFactory,
    commands_disabled_web_config,
    pin_sequence,
    wait_until,
)


@pytest.fixture(autouse=True)
def freeze_subagent_clock(mocker: Any) -> None:
    from datetime import UTC, datetime

    from jailbee.transcripts import claude

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return datetime(2026, 11, 1, tzinfo=UTC)

    mocker.patch.object(claude, "datetime", Clock)


FIXTURES = Path(__file__).parent / "fixtures" / "transcripts" / "claude"
SESSION = "33333333-3333-4333-8333-333333333333"
FIXTURE_SESSION = "11111111-1111-4111-8111-111111111111"
SUBAGENT = "a1b2c3d4e5f6a7b8c"


def record(n: int, kind: str, text: str) -> str:
    message: dict[str, object] = {"role": kind, "content": text}
    if kind == "assistant":
        message["model"] = "claude-opus-5-5"
        message["content"] = [{"type": "text", "text": text}]
    return (
        json.dumps(
            {
                "uuid": f"r{n:07d}-0000-4000-8000-000000000000",
                "timestamp": f"2026-11-02T10:00:{n:02d}.000Z",
                "sessionId": SESSION,
                "type": kind,
                "message": message,
            }
        )
        + "\n"
    )


@pytest.fixture
def home(tmp_path: Path) -> Path:
    target = tmp_path / "claude-home"
    shutil.copytree(FIXTURES, target)
    (target / "projects" / "-work-repo" / f"{SESSION}.jsonl").write_text(
        record(1, "user", "Fix the login")
    )
    return target


@pytest.fixture
def transcript(home: Path) -> Path:
    return home / "projects" / "-work-repo" / f"{SESSION}.jsonl"


@pytest.fixture
def watches() -> FakeWatchFactory:
    return FakeWatchFactory()


@pytest.fixture
def started(home: Path, watches: FakeWatchFactory) -> Iterator[tuple[TestClient, str]]:
    clock = FakeClock()
    pin = PinHolder(generate=pin_sequence())
    homes = {"alpha": [("claude", home)], "secret": [("claude", home)]}
    deps = WebDeps(
        action_policy=commands_disabled_web_config(),
        snapshot_source=FakeSourceFactory(),
        engine=get_engine(),
        clock=clock,
        monotonic=clock.monotonic,
        pin=pin,
        repo_scope=RemoteRepoScope(frozenset({"secret"})),
        agent_homes=homes.get,
        file_watch=watches,
        agent_chat=False,
        front_page_refresh_seconds=None,
    )
    with TestClient(create_app(deps)) as client:
        body = {"method": "pin", "pin": pin.current, "device_name": "boox"}
        token = client.post("/api/auth", json=body).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        yield client, token


@contextmanager
def connect(client: TestClient, token: str) -> Iterator[WebSocketTestSession]:
    with client.websocket_connect("/api/ws") as ws:
        ws.send_text(json.dumps({"type": "auth", "v": PROTOCOL_VERSION, "token": token}))
        assert ws.receive_json()["type"] == "hello"
        yield ws


def follow_key(**key: str | None) -> dict[str, str | None]:
    return {"prefix": "alpha", "agent": "claude", "session_id": SESSION, **key}


def subscribe(
    ws: WebSocketTestSession, offset: int, meta: str | None = None, **key: str | None
) -> None:
    message = {"type": "subscribe", "v": PROTOCOL_VERSION, "key": follow_key(**key)}
    extra = {"meta": meta} if meta else {}
    ws.send_text(json.dumps({**message, "offset": offset, **extra}))


def unsubscribe(ws: WebSocketTestSession, **key: str | None) -> None:
    message = {"type": "unsubscribe", "v": PROTOCOL_VERSION, "key": follow_key(**key)}
    ws.send_text(json.dumps(message))


def rest_offset(
    client: TestClient, url: str = f"/api/repos/alpha/sessions/claude/{SESSION}"
) -> int:
    res = client.get(url)
    assert res.status_code == 200, res.text
    offset: int = res.json()["offset"]
    return offset


def append(path: Path, text: str) -> None:
    with path.open("a") as f:
        f.write(text)


def expect_no_append(ws: WebSocketTestSession) -> None:
    """Prove nothing is queued: an excluded subscribe answers with an error
    that must be the very next message."""
    subscribe(ws, 0, prefix="secret")
    message = ws.receive_json()
    assert message["type"] == "subscribe_error", message


@pytest.fixture
def subagent_turn(home: Path) -> Path:
    path = home / "projects" / "-work-repo" / f"{FIXTURE_SESSION}.jsonl"
    records = (home / "follow-subagents" / "current-turn.jsonl").read_text().splitlines()
    append(path, "\n".join(line for line in records if '"turn_duration"' not in line) + "\n")
    directory = path.with_suffix("") / "subagents"
    for agent_id, tool_id in (
        ("ab00000000000001", None),  # the launch result identifies this agent
        ("ab00000000000002", "toolu_reviewer"),
        ("ab00000000000003", "toolu_finished"),
        ("ab00000000000004", None),  # a file without a reliable link to a call
    ):
        (directory / f"agent-{agent_id}.jsonl").write_text(
            json.dumps(
                {
                    "type": "user",
                    "isSidechain": True,
                    "agentId": agent_id,
                    "sessionId": FIXTURE_SESSION,
                    "timestamp": "2026-11-01T10:06:03.200Z",
                    "message": {"role": "user", "content": "Inspect the tests."},
                }
            )
            + "\n"
        )
        if tool_id:
            (directory / f"agent-{agent_id}.meta.json").write_text(
                json.dumps({"agentType": "Explore", "toolUseId": tool_id, "isBuiltIn": True})
            )
    return path


# Focused guard cases are in test_subagent_follow_guards.py, separate from
# _subagent_rows and the existing integration-flow tests in this module.
def test_follow_lists_only_identified_subagents_running_or_finished_this_turn(
    started: tuple[TestClient, str], subagent_turn: Path
) -> None:
    client, token = started
    with connect(client, token) as ws:
        subscribe(ws, subagent_turn.stat().st_size, session_id=FIXTURE_SESSION)
        message = ws.receive_json()
        assert message["type"] == "append"
        assert message["subagents"] == [
            {
                "agent_id": "ab00000000000002",
                "agent_type": "Explore",
                "description": "Review the fixtures",
                "started_at": "2026-11-01T10:06:01Z",
                "status": "running",
            },
            {
                "agent_id": "ab00000000000001",
                "agent_type": "general-purpose",
                "description": "Build test fixtures",
                "started_at": "2026-11-01T10:06:01Z",
                "status": "running",
            },
            {
                "agent_id": "ab00000000000003",
                "agent_type": "Explore",
                "description": "Check old tests",
                "started_at": "2026-11-01T10:06:03Z",
                "status": "finished",
                "ended_at": "2026-11-01T10:06:04Z",
            },
        ]


def test_follow_pushes_background_completion_and_omits_unchanged_subagents(
    started: tuple[TestClient, str], subagent_turn: Path, watches: FakeWatchFactory, home: Path
) -> None:
    client, token = started
    with connect(client, token) as ws:
        subscribe(ws, subagent_turn.stat().st_size, session_id=FIXTURE_SESSION)
        initial = ws.receive_json()
        assert initial["type"] == "append"
        assert initial["subagents"][1]["status"] == "running"

        append(subagent_turn, (home / "follow-subagents" / "background-finished.jsonl").read_text())
        watches.open[0].fire()
        completed = ws.receive_json()
        assert completed["type"] == "append"
        assert completed["offset"] == subagent_turn.stat().st_size
        assert completed["entries"] == []
        assert completed["subagents"] == [
            initial["subagents"][0],
            {**initial["subagents"][1], "status": "finished", "ended_at": "2026-11-01T10:06:07Z"},
            initial["subagents"][2],
        ]

        append(subagent_turn, '{"type":"last-prompt","lastPrompt":"Check again"}\n')
        watches.open[0].fire()
        unchanged = ws.receive_json()
        assert unchanged["type"] == "append"
        assert unchanged["offset"] == subagent_turn.stat().st_size
        assert "subagents" not in unchanged


@pytest.mark.parametrize("envelope", ["enqueue", "system-user", "queued-command"])
def test_follow_completes_corpus_task_only_from_a_typed_notification(
    started: tuple[TestClient, str], home: Path, watches: FakeWatchFactory, envelope: str
) -> None:
    session_id = "00000003-0000-4000-8000-000000000003"
    corpus = FIXTURES.with_name("claude-corpus") / "projects" / "-work-toy"
    path = home / "projects" / "-work-repo" / f"{session_id}.jsonl"
    shutil.copytree(corpus / session_id, path.with_suffix(""))
    lines = (corpus / path.name).read_text().splitlines(keepends=True)
    path.write_text("".join(lines[:6]))
    notice = json.loads(lines[6])
    payload = notice["message"]["content"]
    client, token = started
    with connect(client, token) as ws:
        subscribe(ws, path.stat().st_size, session_id=session_id)
        running = ws.receive_json()["subagents"]
        assert running == [
            {
                "agent_id": "a0000000000000001",
                "agent_type": "general-purpose",
                "description": "Read README marker word",
                "started_at": "2026-11-23T13:48:59.930000Z",
                "status": "running",
            }
        ]

        for row in (
            notice,
            {"type": "queue-operation", "operation": "enqueue", "content": payload},
            {
                "type": "queue-operation",
                "operation": "remove",
                "content": payload,
                "origin": {"kind": "task-notification"},
            },
            {
                "type": "attachment",
                "attachment": {
                    "type": "queued_command",
                    "prompt": payload,
                    "commandMode": "prompt",
                    "origin": {"kind": "human"},
                },
            },
        ):
            append(path, json.dumps({**row, "timestamp": "2026-11-23T13:49:01.780Z"}) + "\n")
        watches.open[0].fire()
        spoofed = ws.receive_json()
        assert spoofed["offset"] == path.stat().st_size
        assert "subagents" not in spoofed

        if envelope == "enqueue":
            trusted = {
                "type": "queue-operation",
                "operation": "enqueue",
                "content": payload,
                "origin": {"kind": "task-notification", "producer": "session-task"},
            }
        elif envelope == "system-user":
            trusted = {**notice, "promptSource": "system", "turnOrigin": "task_notification"}
        else:
            trusted = {
                "type": "attachment",
                "attachment": {
                    "type": "queued_command",
                    "commandMode": "task-notification",
                    "prompt": payload,
                },
            }
        append(path, json.dumps({**trusted, "timestamp": "2026-11-23T13:49:02.000Z"}) + "\n")
        watches.open[0].fire()
        finished = ws.receive_json()
        assert finished["offset"] == path.stat().st_size
        assert finished.get("subagents") == [
            {**running[0], "status": "finished", "ended_at": "2026-11-23T13:49:02Z"}
        ]

        next_prompt = {
            "type": "user",
            "timestamp": "2026-11-23T13:49:03Z",
            "sessionId": session_id,
            "message": {"role": "user", "content": "Next turn"},
        }
        append(path, json.dumps(next_prompt) + "\n")
        watches.open[0].fire()
        cleared = ws.receive_json()
        assert cleared["offset"] == path.stat().st_size
        assert cleared["subagents"] == []


@pytest.mark.parametrize("resumed", [False, True], ids=["b7755807", "57226ffa"])
def test_follow_passively_ages_incident_shape(started, subagent_turn, mocker, resumed):
    from datetime import UTC, datetime, timedelta

    from jailbee.transcripts import claude
    from tests.web_fakes import container, repo_group, snapshot_of

    class Clock(datetime):
        current = datetime(2026, 11, 2, 10, 6, 3, 200000, tzinfo=UTC)

        @classmethod
        def now(cls, tz=None):
            return cls.current

    mocker.patch.object(claude, "datetime", Clock)
    directory = subagent_turn.with_suffix("") / "subagents"
    old_id = "ab00000000000001"
    agent_id = "a1bbb4ead6" if resumed else "a9cd064a8"
    lines = subagent_turn.read_text().replace(old_id, agent_id).splitlines()
    subagent_turn.write_text(
        "\n".join(line for line in lines if '"turn_duration"' not in line) + "\n"
    )
    (directory / f"agent-{old_id}.jsonl").rename(directory / f"agent-{agent_id}.jsonl")
    if resumed:
        append(
            subagent_turn,
            json.dumps(
                {
                    "type": "assistant",
                    "timestamp": "2026-11-01T10:06:03.200Z",
                    "message": {
                        "role": "assistant",
                        "content": [
                            {
                                "type": "tool_use",
                                "id": "send_incident",
                                "name": "SendMessage",
                                "input": {"to": agent_id, "message": "Continue"},
                            }
                        ],
                    },
                }
            )
            + "\n",
        )
        append(
            subagent_turn,
            json.dumps(
                {
                    "type": "user",
                    "timestamp": "2026-11-01T10:06:03.200Z",
                    "toolUseResult": {"success": True, "resumedAgentId": agent_id},
                    "message": {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": "send_incident",
                                "content": "Message sent",
                            }
                        ],
                    },
                }
            )
            + "\n",
        )
    assert '"turn_duration"' not in subagent_turn.read_text()
    client, token = started
    factory = client.app.state.web.deps.snapshot_source
    with connect(client, token) as ws:
        subscribe(ws, subagent_turn.stat().st_size, session_id=FIXTURE_SESSION)
        initial = ws.receive_json()
        assert any(row["agent_id"] == agent_id for row in initial["subagents"])
        Clock.current += timedelta(seconds=1)
        factory.only.push(snapshot_of(repo_group("alpha", container("alpha-one")), seq=2))
        for _ in range(6):
            message = ws.receive_json()
            if message.get("type") == "append" and message.get("subagents") is not None:
                assert all(row["agent_id"] != agent_id for row in message["subagents"])
                break
            if message.get("type") == "front_page":
                subscribe(ws, 0, prefix="secret")
            if message.get("type") == "subscribe_error":
                pytest.fail("passive aging did not update the follow")
        else:
            pytest.fail("passive aging did not update the follow")


def test_stale_background_subagent_disappears(subagent_turn: Path, mocker: Any) -> None:
    from datetime import UTC, datetime

    from jailbee.transcripts import claude

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return datetime(2026, 11, 3, tzinfo=UTC)

    mocker.patch.object(claude, "datetime", Clock)
    rows = claude.ClaudeSource().subagent_activity(subagent_turn)
    assert all(row.agent_id != "ab00000000000001" for row in rows)
    assert any(row.agent_id == "ab00000000000002" for row in rows)


@pytest.mark.parametrize(
    "child_timestamp,expected",
    [
        ("2026-11-02T00:00:00Z", True),
        ("2026-11-01T23:59:59Z", False),
        (None, False),
        ("2026-11-03T00:00:00Z", True),
    ],
)
def test_background_age_uses_child_then_parent(
    subagent_turn: Path, mocker: Any, child_timestamp: str | None, expected: bool
) -> None:
    from datetime import UTC, datetime

    from jailbee.transcripts import claude

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return datetime(2026, 11, 3, tzinfo=UTC)

    mocker.patch.object(claude, "datetime", Clock)
    child = subagent_turn.with_suffix("") / "subagents" / "agent-ab00000000000001.jsonl"
    child.write_text(json.dumps({"type": "assistant", "timestamp": child_timestamp}) + "\n")
    rows = claude.ClaudeSource().subagent_activity(subagent_turn)
    assert any(row.agent_id == "ab00000000000001" for row in rows) is expected


def test_large_child_record_is_not_treated_as_missing(subagent_turn: Path, mocker: Any) -> None:
    from datetime import UTC, datetime

    from jailbee.transcripts import claude

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return datetime(2026, 11, 3, tzinfo=UTC)

    mocker.patch.object(claude, "datetime", Clock)
    child = subagent_turn.with_suffix("") / "subagents" / "agent-ab00000000000001.jsonl"
    child.write_text(
        json.dumps(
            {
                "type": "assistant",
                "timestamp": "2026-11-02T12:00:00Z",
                "message": {"content": "x" * (1024 * 1024 + 1)},
            }
        )
        + "\n"
    )
    rows = claude.ClaudeSource().subagent_activity(subagent_turn)
    assert any(row.agent_id == "ab00000000000001" for row in rows)


def test_metadata_reads_only_changed_files(subagent_turn: Path, mocker: Any) -> None:
    from jailbee.transcripts import claude

    source = claude.ClaudeSource()
    mocker.patch.object(claude, "_last_transcript_time", return_value=None)
    reader = mocker.spy(claude, "read_tail")
    first = source.subagent_activity(subagent_turn)
    assert len(first) == 3
    initial_reads = reader.call_count
    assert initial_reads >= 2
    source.subagent_activity(subagent_turn)
    assert reader.call_count == initial_reads
    meta = subagent_turn.with_suffix("") / "subagents" / "agent-ab00000000000002.meta.json"
    meta.write_text(json.dumps({"toolUseId": "toolu_reviewer", "agentType": "Changed"}))
    rows = source.subagent_activity(subagent_turn)
    assert reader.call_count == initial_reads + 1
    assert rows[0].agent_type == "Explore"  # tool call takes precedence over metadata


def test_later_user_clears_unfinished_foreground_agent(
    started: tuple[TestClient, str], subagent_turn: Path, watches: FakeWatchFactory
) -> None:
    client, token = started
    with connect(client, token) as ws:
        subscribe(ws, subagent_turn.stat().st_size, session_id=FIXTURE_SESSION)
        initial = ws.receive_json()
        assert initial["subagents"][0]["agent_id"] == "ab00000000000002"
        append(
            subagent_turn,
            json.dumps(
                {
                    "type": "user",
                    "timestamp": "2026-11-01T10:06:09Z",
                    "message": {"role": "user", "content": "Try again"},
                }
            )
            + "\n",
        )
        watches.open[0].fire()
        updated = ws.receive_json()
        assert [row["agent_id"] for row in updated["subagents"]] == ["ab00000000000001"]


def test_turn_end_with_pending_background_clears_foreground_only(
    started: tuple[TestClient, str], subagent_turn: Path, watches: FakeWatchFactory
) -> None:
    client, token = started
    with connect(client, token) as ws:
        subscribe(ws, subagent_turn.stat().st_size, session_id=FIXTURE_SESSION)
        ws.receive_json()
        append(
            subagent_turn,
            '{"type":"system","subtype":"turn_duration",'
            '"version":"2.1.346","timestamp":"2026-11-01T10:06:08Z",'
            '"pendingBackgroundAgentCount":1}\n',
        )
        watches.open[0].fire()
        rows = ws.receive_json()["subagents"]
        assert [row["agent_id"] for row in rows] == ["ab00000000000001", "ab00000000000003"]


def test_workflow_pending_does_not_keep_a_background_agent_running(
    started: tuple[TestClient, str], subagent_turn: Path, watches: FakeWatchFactory
) -> None:
    client, token = started
    with connect(client, token) as ws:
        subscribe(ws, subagent_turn.stat().st_size, session_id=FIXTURE_SESSION)
        initial = ws.receive_json()
        assert initial["subagents"][1]["status"] == "running"

        append(
            subagent_turn,
            '{"type":"system","subtype":"turn_duration","version":"2.1.346",'
            '"timestamp":"2026-11-01T10:06:08.000Z","pendingWorkflowCount":1}\n',
        )
        watches.open[0].fire()
        updated = ws.receive_json()
        assert updated["type"] == "append"
        assert updated["subagents"] == [initial["subagents"][2]]


def test_follow_handles_async_results_without_structured_tool_metadata(
    started: tuple[TestClient, str], subagent_turn: Path, watches: FakeWatchFactory
) -> None:
    directory = subagent_turn.with_suffix("") / "subagents"
    (directory / "agent-ab00000000000002.meta.json").unlink()
    (directory / "agent-ab00000000000004.meta.json").write_text(
        json.dumps({"agentType": "Explore", "toolUseId": "toolu_unidentified"})
    )
    client, token = started
    with connect(client, token) as ws:
        subscribe(ws, subagent_turn.stat().st_size, session_id=FIXTURE_SESSION)
        initial = ws.receive_json()["subagents"]
        assert [(row["agent_id"], row["status"]) for row in initial] == [
            ("ab00000000000001", "running"),
            ("ab00000000000004", "running"),
            ("ab00000000000003", "finished"),
        ]
        append(
            subagent_turn,
            json.dumps(
                {
                    "type": "user",
                    "timestamp": "2026-11-01T10:06:06Z",
                    "message": {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": "toolu_reviewer",
                                "content": [
                                    {
                                        "type": "text",
                                        "text": "Async agent launched in the background.\n\n"
                                        "agentId: ab00000000000002\nUse SendMessage to reach it.",
                                    }
                                ],
                            },
                            {
                                "type": "tool_result",
                                "tool_use_id": "toolu_unidentified",
                                "content": "The tool was interrupted.",
                                "is_error": True,
                            },
                        ],
                    },
                }
            )
            + "\n",
        )
        watches.open[0].fire()
        message = ws.receive_json()
        assert message["type"] == "append"
        assert [(row["agent_id"], row["status"]) for row in message["subagents"]] == [
            ("ab00000000000002", "running"),
            ("ab00000000000001", "running"),
            ("ab00000000000003", "finished"),
        ]


def test_follow_restores_a_resumed_background_agent_after_a_zero_count(
    started: tuple[TestClient, str], subagent_turn: Path, watches: FakeWatchFactory
) -> None:
    client, token = started
    with connect(client, token) as ws:
        subscribe(ws, subagent_turn.stat().st_size, session_id=FIXTURE_SESSION)
        initial = ws.receive_json()
        original = initial["subagents"][1]
        assert original["status"] == "running"
        append(
            subagent_turn,
            '{"type":"system","subtype":"turn_duration","version":"2.1.346",'
            '"timestamp":"2026-11-01T10:06:08Z"}\n',
        )
        watches.open[0].fire()
        paused = ws.receive_json()
        assert paused["subagents"] == [initial["subagents"][2]]

        rows = (
            {
                "type": "user",
                "timestamp": "2026-11-01T10:06:09Z",
                "message": {"role": "user", "content": "Resume the builder"},
            },
            {
                "type": "assistant",
                "timestamp": "2026-11-01T10:06:10Z",
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "toolu_resume",
                            "name": "SendMessage",
                            "input": {"to": "ab00000000000001", "message": "Continue work"},
                        }
                    ],
                },
            },
            {
                "type": "user",
                "timestamp": "2026-11-01T10:06:11Z",
                "toolUseResult": {"success": True, "resumedAgentId": "ab00000000000001"},
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "toolu_resume",
                            "content": "Resumed.",
                        }
                    ],
                },
            },
            {
                "type": "system",
                "subtype": "turn_duration",
                "version": "2.1.346",
                "timestamp": "2026-11-01T10:06:12Z",
                "pendingBackgroundAgentCount": 1,
            },
        )
        append(subagent_turn, "".join(json.dumps(row) + "\n" for row in rows))
        watches.open[0].fire()
        resumed = ws.receive_json()
        assert resumed["subagents"] == [
            {**original, "started_at": "2026-11-01T10:06:11Z"},
        ]


def test_the_rest_view_carries_the_offset_to_follow_from(
    started: tuple[TestClient, str], transcript: Path
) -> None:
    client, _ = started
    assert rest_offset(client) == transcript.stat().st_size


def test_an_appended_entry_arrives_rendered(
    started: tuple[TestClient, str], transcript: Path, watches: FakeWatchFactory
) -> None:
    client, token = started
    offset = rest_offset(client)
    with connect(client, token) as ws:
        subscribe(ws, offset)
        assert ws.receive_json()["offset"] == offset
        wait_until(lambda: len(watches.open) == 1)
        assert watches.open[0].path == transcript

        append(transcript, record(2, "assistant", "Done **now**."))
        watches.open[0].fire()

        message = ws.receive_json()
        assert message["type"] == "append"
        assert message["chat"]["code"] == "permission_denied"
        assert message["v"] == PROTOCOL_VERSION
        assert message["key"] == {
            "prefix": "alpha",
            "agent": "claude",
            "session_id": SESSION,
            "subagent_id": None,
        }
        assert [e["kind"] for e in message["entries"]] == ["assistant"]
        assert "<strong>now</strong>" in message["entries"][0]["html"]
        assert message["offset"] == transcript.stat().st_size


def test_follow_queued_then_absorbed(
    started: tuple[TestClient, str], transcript: Path, watches: FakeWatchFactory
) -> None:
    client, token = started
    offset = rest_offset(client)
    with connect(client, token) as ws:
        subscribe(ws, offset)
        assert ws.receive_json()["offset"] == offset
        wait_until(lambda: len(watches.open) == 1)
        append(
            transcript,
            json.dumps({"type": "queue-operation", "operation": "enqueue", "content": "Mid turn"})
            + "\n",
        )
        watches.open[0].fire()
        queued = ws.receive_json()["entries"]
        assert len(queued) == 1
        assert queued[0]["kind"] == "queued"
        assert queued[0]["removed"] is False
        append(
            transcript,
            json.dumps(
                {
                    "type": "attachment",
                    "uuid": "a",
                    "attachment": {
                        "type": "queued_command",
                        "commandMode": "prompt",
                        "origin": {"kind": "human"},
                        "prompt": "Mid turn",
                        "source_uuid": "cmd",
                    },
                }
            )
            + "\n",
        )
        append(
            transcript,
            json.dumps(
                {
                    "type": "queue-operation",
                    "operation": "remove",
                    "content": "Mid turn",
                    "commandUuid": "cmd",
                    "reason": "absorbed_mid_turn",
                }
            )
            + "\n",
        )
        watches.open[0].fire()
        result = ws.receive_json()["entries"]
        assert [e["kind"] for e in result] == ["user", "queued"]
        assert result[1]["id"] == queued[0]["id"]
        assert result[1]["removed"] is True


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (None, [("assistant", None)]),
        ("hidden", [("assistant", None)]),
        ("collapsed", [("user", ""), ("assistant", None)]),
        ("shown", [("user", "Job done"), ("assistant", None)]),
    ],
)
def test_live_appends_follow_the_agent_context_setting(
    started: tuple[TestClient, str],
    transcript: Path,
    watches: FakeWatchFactory,
    mode: str | None,
    expected: list[tuple[str, str | None]],
) -> None:
    client, token = started
    offset = rest_offset(client)
    with connect(client, token) as ws:
        subscribe(ws, offset, meta=mode)
        assert ws.receive_json()["offset"] == offset
        wait_until(lambda: len(watches.open) == 1)

        append(transcript, record(2, "user", "<task-notification>Job done</task-notification>"))
        append(transcript, record(3, "assistant", "Done."))
        watches.open[0].fire()

        message = ws.receive_json()
        got = [
            (
                e["kind"],
                None if e["kind"] != "user" else ("Job done" if "Job done" in e["html"] else ""),
            )
            for e in message["entries"]
        ]
        assert got == expected
        if mode == "collapsed":
            assert message["entries"][0]["label"] == "Task notification"
            assert message["entries"][0]["expandable"] is True
        assert message["offset"] == transcript.stat().st_size


def test_a_partial_line_is_delivered_only_once_complete(
    started: tuple[TestClient, str], transcript: Path, watches: FakeWatchFactory
) -> None:
    client, token = started
    offset = rest_offset(client)
    with connect(client, token) as ws:
        subscribe(ws, offset)
        assert ws.receive_json()["offset"] == offset
        wait_until(lambda: len(watches.open) == 1)
        line = record(2, "assistant", "Half and half")
        append(transcript, line[:20])
        watches.open[0].fire()
        append(transcript, line[20:])
        watches.open[0].fire()

        message = ws.receive_json()
        assert message["type"] == "append"
        assert len(message["entries"]) == 1
        assert "Half and half" in message["entries"][0]["html"]
        expect_no_append(ws)


def test_entries_written_before_the_subscribe_are_caught_up(
    started: tuple[TestClient, str], transcript: Path
) -> None:
    client, token = started
    offset = rest_offset(client)
    append(transcript, record(2, "assistant", "Written meanwhile"))
    with connect(client, token) as ws:
        subscribe(ws, offset)
        message = ws.receive_json()
        assert message["type"] == "append"
        assert "Written meanwhile" in message["entries"][0]["html"]


def test_after_unsubscribe_nothing_is_sent_and_the_watch_is_gone(
    started: tuple[TestClient, str], transcript: Path, watches: FakeWatchFactory
) -> None:
    client, token = started
    offset = rest_offset(client)
    with connect(client, token) as ws:
        subscribe(ws, offset)
        assert ws.receive_json()["offset"] == offset
        wait_until(lambda: len(watches.open) == 1)
        watch = watches.open[0]

        unsubscribe(ws)
        wait_until(lambda: watch.closed)
        append(transcript, record(2, "assistant", "Nobody listens"))
        watch.on_change()  # a late event from the closed watch's thread
        expect_no_append(ws)
        assert watches.open == []


def test_a_disconnect_removes_the_watch(
    started: tuple[TestClient, str], watches: FakeWatchFactory
) -> None:
    client, token = started
    offset = rest_offset(client)
    with connect(client, token) as ws:
        subscribe(ws, offset)
        assert ws.receive_json()["offset"] == offset
        wait_until(lambda: len(watches.open) == 1)
    wait_until(lambda: watches.open == [])


def test_two_browsers_share_one_watch_until_the_last_leaves(
    started: tuple[TestClient, str], transcript: Path, watches: FakeWatchFactory
) -> None:
    client, token = started
    offset = rest_offset(client)
    with connect(client, token) as ws_b:
        with connect(client, token) as ws_a:
            subscribe(ws_a, offset)
            subscribe(ws_b, offset)
            assert ws_a.receive_json()["offset"] == offset
            assert ws_b.receive_json()["offset"] == offset
            expect_no_append(ws_a)
            expect_no_append(ws_b)
            assert len(watches.open) == 1

            append(transcript, record(2, "assistant", "For both"))
            watches.open[0].fire()
            assert "For both" in ws_a.receive_json()["entries"][0]["html"]
            assert "For both" in ws_b.receive_json()["entries"][0]["html"]

        expect_no_append(ws_b)
        assert len(watches.open) == 1
    wait_until(lambda: watches.open == [])


@pytest.mark.parametrize(
    "key",
    [
        {"prefix": "secret"},
        {"prefix": "nowhere"},
        {"agent": "codex"},
        {"session_id": "44444444-4444-4444-8444-444444444444"},
        {"session_id": "../../etc/passwd"},
        {"subagent_id": "../x"},
    ],
)
def test_an_unknown_or_hidden_session_is_refused_and_not_watched(
    started: tuple[TestClient, str], watches: FakeWatchFactory, key: dict[str, str]
) -> None:
    client, token = started
    with connect(client, token) as ws:
        subscribe(ws, 0, **key)
        message = ws.receive_json()
        assert message["type"] == "subscribe_error"
        assert message["message"] == "Unknown session"
        assert "entries" not in message
        assert watches.made == []


def test_a_subagent_transcript_can_be_followed(
    started: tuple[TestClient, str], home: Path, watches: FakeWatchFactory
) -> None:
    client, token = started
    url = f"/api/repos/alpha/sessions/claude/{FIXTURE_SESSION}/subagents/{SUBAGENT}"
    offset = rest_offset(client, url)
    with connect(client, token) as ws:
        subscribe(ws, offset, session_id=FIXTURE_SESSION, subagent_id=SUBAGENT)
        initial = ws.receive_json()
        assert initial["offset"] == offset
        assert "subagents" not in initial
        wait_until(lambda: len(watches.open) == 1)
        path = watches.open[0].path
        assert path.name == f"agent-{SUBAGENT}.jsonl"

        append(path, record(9, "assistant", "Subagent speaks"))
        watches.open[0].fire()
        message = ws.receive_json()
        assert message["key"]["subagent_id"] == SUBAGENT
        assert "Subagent speaks" in message["entries"][0]["html"]


def test_subscribe_as_first_message_is_still_a_bad_handshake(
    started: tuple[TestClient, str],
) -> None:
    client, _ = started
    with client.websocket_connect("/api/ws") as ws:
        subscribe(ws, 0)
        from starlette.websockets import WebSocketDisconnect

        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4400


def test_a_revoked_session_gets_no_more_appends_and_is_closed(
    started: tuple[TestClient, str], transcript: Path, watches: FakeWatchFactory
) -> None:
    client, token = started
    offset = rest_offset(client)
    with connect(client, token) as ws:
        subscribe(ws, offset)
        assert ws.receive_json()["offset"] == offset
        wait_until(lambda: len(watches.open) == 1)
        assert client.post("/api/logout").status_code == 200

        append(transcript, record(2, "assistant", "Secret reply"))
        watches.open[0].fire()

        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == CLOSE_UNAUTHORIZED


def test_subscriptions_per_socket_are_capped(
    started: tuple[TestClient, str], transcript: Path, watches: FakeWatchFactory
) -> None:
    client, token = started
    ids = [f"{SESSION[:-12]}{n:012d}" for n in range(MAX_SUBSCRIPTIONS + 1)]
    for session_id in ids:
        (transcript.parent / f"{session_id}.jsonl").write_text(record(1, "user", "hi"))
    with connect(client, token) as ws:
        for session_id in ids[:MAX_SUBSCRIPTIONS]:
            subscribe(ws, 0, session_id=session_id)
            assert ws.receive_json()["type"] == "append"

        subscribe(ws, 0, session_id=ids[-1])

        refusal = ws.receive_json()
        assert refusal["type"] == "subscribe_error"
        assert refusal["message"] == TOO_MANY_SUBSCRIPTIONS
        assert len(watches.open) == MAX_SUBSCRIPTIONS
        # Re-subscribing an existing key is not a new subscription.
        subscribe(ws, 0, session_id=ids[0])
        assert ws.receive_json()["type"] == "append"


@pytest.mark.timeout(scaled(3))
def test_caught_up_subagent_subscription_acknowledges_offset(started):
    client, token = started
    url = f"/api/repos/alpha/sessions/claude/{FIXTURE_SESSION}/subagents/{SUBAGENT}"
    offset = rest_offset(client, url)
    with connect(client, token) as ws:
        subscribe(ws, offset, session_id=FIXTURE_SESSION, subagent_id=SUBAGENT)
        message = ws.receive_json()
        assert message["type"] == "append"
        assert message["entries"] == []
        assert message["offset"] == offset
        assert message["chat"]["code"] == "unsupported_agent"


def test_chat_polling_can_be_disabled(started, monkeypatch):
    import time

    from jailbee.web.protocol import ChatAvailability

    client, token = started
    deps = client.app.state.web.deps
    object.__setattr__(deps, "agent_chat", True)
    object.__setattr__(deps, "chat_poll_seconds", None)
    offset = rest_offset(client)
    calls = []

    def availability(*args):
        calls.append(1)
        return ChatAvailability(available=True, code="available", message="Available")

    monkeypatch.setattr("jailbee.web.chat.availability", availability)
    with connect(client, token) as ws:
        subscribe(ws, offset)
        while (ws.receive_json().get("chat") or {}).get("code") != "available":
            pass
        time.sleep(0.1)
        assert len(calls) == 1


@pytest.mark.timeout(10)
@pytest.mark.parametrize("reconnect", [False, True])
def test_chat_availability_survives_resubscribe_and_reconnect(started, monkeypatch, reconnect):
    import threading

    from jailbee.web.protocol import ChatAvailability

    client, token = started
    object.__setattr__(client.app.state.web.deps, "agent_chat", True)
    object.__setattr__(client.app.state.web.deps, "chat_poll_seconds", None)
    release = threading.Event()
    calls = []

    def availability(*args):
        calls.append(1)
        assert release.wait(5), "availability probe was not released"
        return ChatAvailability(available=True, code="available", message="Available")

    offset = rest_offset(client)
    monkeypatch.setattr("jailbee.web.chat.availability", availability)
    try:
        with connect(client, token) as ws:
            subscribe(ws, offset)
            assert ws.receive_json()["chat"]["code"] == "checking"
            release.set()
            assert ws.receive_json()["chat"]["code"] == "available"
            release.clear()
            if not reconnect:
                unsubscribe(ws)
                subscribe(ws, offset)
                assert ws.receive_json()["chat"]["code"] == "available"
                release.set()
        if reconnect:
            with connect(client, token) as ws:
                subscribe(ws, offset)
                assert ws.receive_json()["chat"]["code"] == "available"
                release.set()
    finally:
        release.set()


def test_a_failing_read_is_logged_not_lost(
    tmp_path: Path, watches: FakeWatchFactory, caplog: pytest.LogCaptureFixture
) -> None:
    import asyncio

    from jailbee.web.protocol import FollowKey
    from jailbee.web.transcript_follow import TranscriptFollows

    class Broken:
        def read_from(self, path: Path, offset: int) -> object:
            raise OSError("disk on fire")

    async def run() -> None:
        follows = TranscriptFollows(watches, lambda entries, meta: [])

        async def deliver(entries: object, offset: int) -> None:
            raise AssertionError("nothing to deliver")

        key = FollowKey(prefix="alpha", agent="claude", session_id=SESSION)
        broken: Any = Broken()  # a source that only fails
        follower = follows.follow(key, broken, tmp_path / "t.jsonl", 0, deliver)
        try:
            async with asyncio.timeout(scaled(0.5)):
                while not caplog.records:
                    await asyncio.sleep(0.01)
        finally:
            follows.unfollow(follower)

    with caplog.at_level("ERROR", logger="jailbee.web.transcript_follow"):
        asyncio.run(run())

    assert any(r.exc_info and "disk on fire" in str(r.exc_info[1]) for r in caplog.records)


@pytest.mark.timeout(10)
def test_a_batch_of_only_hidden_records_still_advances_the_offset(
    started: tuple[TestClient, str], transcript: Path, watches: FakeWatchFactory
) -> None:
    """Hidden mode renders nothing for it, but the browser must learn the new
    offset, or a reconnect re-reads the batch."""
    client, token = started
    offset = rest_offset(client)
    with connect(client, token) as ws:
        subscribe(ws, offset, meta="hidden")
        assert ws.receive_json()["offset"] == offset
        wait_until(lambda: len(watches.open) == 1)

        append(transcript, record(2, "user", "<task-notification>Job done</task-notification>"))
        watches.open[0].fire()

        message = ws.receive_json()
        assert message["type"] == "append"
        assert message["entries"] == []
        assert message["offset"] == transcript.stat().st_size


def _receive_until(ws: WebSocketTestSession, predicate: Any) -> dict[str, Any]:
    import time

    from tests.test_web_drafts import _receive_within

    deadline = time.monotonic() + scaled(5)
    while True:
        raw = ws.portal.call(_receive_within, ws._send_rx, max(0, deadline - time.monotonic()))
        assert raw is not None, "timed out waiting for WebSocket message"
        assert raw["type"] == "websocket.send", raw
        message = json.loads(raw["text"])
        if predicate(message):
            return message


def test_exit_requires_consecutive_snapshots(started, subagent_turn, watches, home) -> None:
    from tests.web_fakes import container, repo_group, snapshot_of

    client, token = started
    factory = client.app.state.web.deps.snapshot_source
    group = repo_group("alpha", container("alpha-one"))
    group.agent_state_complete = True
    group.agent_homes = (("alpha-one", "claude", Path("/sessions")),)
    with connect(client, token) as ws:
        factory.only.push(snapshot_of(group, seq=1))
        _receive_until(ws, lambda m: m["type"] == "front_page")
        subscribe(ws, subagent_turn.stat().st_size, session_id=FIXTURE_SESSION)
        first = _receive_until(ws, lambda m: m["type"] == "append")
        assert [row["status"] for row in first["subagents"]] == ["running", "running", "finished"]
        for seq, seconds in ((1, 0), (3, 10), (4, 10.5), (5, 14.5)):
            marker = repo_group(f"marker-{seq}", container(f"marker-{seq}"))
            factory.only.push(snapshot_of(group, marker, seq=seq, seconds=seconds))

            def observed(message: dict[str, Any], marker_seq: int = seq) -> bool:
                assert message.get("subagents") is None
                return message["type"] == "front_page" and f"marker-{marker_seq}" in json.dumps(
                    message
                )

            _receive_until(ws, observed)
        marker = repo_group("final", container("final"))
        factory.only.push(snapshot_of(group, marker, seq=6, seconds=15))
        seen = []

        def final(message: dict[str, Any]) -> bool:
            if message.get("subagents") is not None:
                seen.append([row["status"] for row in message["subagents"]])
            return message["type"] == "front_page" and "final" in json.dumps(message)

        _receive_until(ws, final)
        assert seen == [["finished"]]
        # A later change to the subagents is delivered without the live rows.
        append(subagent_turn, (home / "follow-subagents" / "background-finished.jsonl").read_text())
        watches.open[0].fire()
        changed = _receive_until(ws, lambda m: m.get("subagents") is not None)
        assert [row["status"] for row in changed["subagents"]] == ["finished", "finished"]


def test_coalesced_gather_error_interrupts_absence(started, subagent_turn, mocker) -> None:
    from dataclasses import replace

    from jailbee.state_service.protocol import GatherError, Snapshot
    from tests.test_state_gatherer import _Clock, _gatherer
    from tests.web_fakes import container, repo_group, snapshot_of

    client, token = started
    factory = client.app.state.web.deps.snapshot_source
    group = repo_group("alpha", container("alpha-one"))
    group.agent_state_complete = True
    group.agent_homes = (("alpha-one", "claude", Path("/sessions")),)
    gather = mocker.Mock(side_effect=[[], RuntimeError("unavailable"), []])
    source = _gatherer(mocker, gather, _Clock())
    first = source.tick(active=True, refresh=True, roots=[])
    error = source.tick(active=True, refresh=True, roots=[])
    recovery = source.tick(active=True, refresh=True, roots=[])
    assert isinstance(first, Snapshot) and isinstance(error, GatherError)
    assert isinstance(recovery, Snapshot)
    with connect(client, token) as ws:
        factory.only.push(replace(snapshot_of(group, seconds=0), seq=first.seq))
        _receive_until(ws, lambda m: m["type"] == "front_page")
        subscribe(ws, subagent_turn.stat().st_size, session_id=FIXTURE_SESSION)
        initial = _receive_until(ws, lambda m: m["type"] == "append")
        assert [row["status"] for row in initial["subagents"]] == ["running", "running", "finished"]
        marker = repo_group("recovered", container("recovered"))
        # The error and recovery coalesce before the hub sees either update.
        factory.only.push(replace(snapshot_of(group, marker, seconds=10), seq=recovery.seq))

        def recovered(message: dict[str, Any]) -> bool:
            assert message.get("subagents") is None
            return message["type"] == "front_page" and "recovered" in json.dumps(message)

        _receive_until(ws, recovered)


def test_hub_error_resets_absence(started, subagent_turn, watches) -> None:
    from tests.web_fakes import container, repo_group, snapshot_of

    client, token = started
    factory = client.app.state.web.deps.snapshot_source
    group = repo_group("alpha", container("alpha-one"))
    group.agent_state_complete = True
    group.agent_homes = (("alpha-one", "claude", Path("/sessions")),)
    with connect(client, token) as ws:
        factory.only.push(snapshot_of(group, seq=1))
        _receive_until(ws, lambda m: m["type"] == "front_page")
        subscribe(ws, subagent_turn.stat().st_size, session_id=FIXTURE_SESSION)
        first = _receive_until(ws, lambda m: m["type"] == "append")
        assert [row["status"] for row in first["subagents"]] == ["running", "running", "finished"]
        factory.only._status = "unavailable"
        factory.only.push(snapshot_of(group, seq=1, seconds=1))
        _receive_until(ws, lambda m: m["type"] == "status" and m.get("message") == "unavailable")
        factory.only._status = None
        marker = repo_group("recovered", container("recovered"))
        factory.only.push(snapshot_of(group, marker, seq=2, seconds=10))

        def recovered(message: dict[str, Any]) -> bool:
            assert message.get("subagents") is None
            return message["type"] == "front_page" and "recovered" in json.dumps(message)

        _receive_until(ws, recovered)


def test_old_timestamp_beyond_tail_uses_session_fallback(subagent_turn: Path, mocker: Any) -> None:
    from datetime import UTC, datetime

    from jailbee.transcripts import claude

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return datetime(2026, 11, 1, 12, tzinfo=UTC)

    mocker.patch.object(claude, "datetime", Clock)
    child = subagent_turn.with_suffix("") / "subagents" / "agent-ab00000000000001.jsonl"
    child.write_text(
        json.dumps({"type": "assistant", "timestamp": "2020-01-01T00:00:00Z"})
        + "\n"
        + (json.dumps({"type": "progress", "data": "x" * 1024}) + "\n") * 4200
    )
    rows = claude.ClaudeSource().subagent_activity(subagent_turn)
    assert any(row.agent_id == "ab00000000000001" for row in rows)


def test_activity_reads_record_at_exact_tail_boundary(subagent_turn: Path, mocker: Any) -> None:
    from datetime import UTC, datetime

    from jailbee.transcripts import claude

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return datetime(2026, 11, 3, 12, tzinfo=UTC)

    mocker.patch.object(claude, "datetime", Clock)
    child = subagent_turn.with_suffix("") / "subagents" / "agent-ab00000000000001.jsonl"
    recent = json.dumps({"type": "assistant", "timestamp": "2026-11-03T11:00:00Z"}) + "\n"
    tail = recent + " " * (4 * 1024 * 1024 - len(recent))
    child.write_text('{"type":"progress"}\n' + tail)
    rows = claude.ClaudeSource().subagent_activity(subagent_turn)
    assert any(row.agent_id == "ab00000000000001" for row in rows)


def test_resume_keeps_stale_child_active(subagent_turn: Path, mocker: Any) -> None:
    from datetime import UTC, datetime

    from jailbee.transcripts import claude

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return datetime(2026, 11, 3, tzinfo=UTC)

    mocker.patch.object(claude, "datetime", Clock)
    child = subagent_turn.with_suffix("") / "subagents" / "agent-ab00000000000001.jsonl"
    child.write_text(json.dumps({"type": "assistant", "timestamp": "2026-11-01T10:00:00Z"}) + "\n")
    append(
        subagent_turn,
        json.dumps(
            {
                "type": "assistant",
                "timestamp": "2026-11-03T00:00:00Z",
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "send1",
                            "name": "SendMessage",
                            "input": {"to": "ab00000000000001", "message": "Continue"},
                        }
                    ],
                },
            }
        )
        + "\n",
    )
    append(
        subagent_turn,
        json.dumps(
            {
                "type": "user",
                "timestamp": "2026-11-03T00:00:01Z",
                "toolUseResult": {"success": True, "resumedAgentId": "ab00000000000001"},
                "message": {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": "send1", "content": "Message sent"}
                    ],
                },
            }
        )
        + "\n",
    )
    rows = claude.ClaudeSource().subagent_activity(subagent_turn)
    assert any(row.agent_id == "ab00000000000001" for row in rows)


@pytest.mark.parametrize("resumed", [False, True])
@pytest.mark.parametrize("recorded", [False, True])
def test_follow_fresh_connection_clears_group_confirmed_exited_session(
    started, subagent_turn, watches, resumed, recorded
):
    from jailbee.agent_status import AgentSummary
    from jailbee.state_service.session_log import SessionRecorder
    from tests.web_fakes import container, repo_group, snapshot_of

    if resumed:
        append(
            subagent_turn,
            json.dumps(
                {
                    "type": "assistant",
                    "uuid": "a3000001-0000-4000-8000-000000000000",
                    "sessionId": FIXTURE_SESSION,
                    "timestamp": "2026-11-01T10:06:06Z",
                    "message": {
                        "role": "assistant",
                        "id": "msg_resume",
                        "model": "claude-opus-5-5",
                        "content": [
                            {
                                "type": "tool_use",
                                "id": "toolu_send",
                                "name": "SendMessage",
                                "input": {"to": "ab00000000000002", "message": "Continue"},
                            }
                        ],
                    },
                }
            )
            + "\n",
        )
        append(
            subagent_turn,
            json.dumps(
                {
                    "type": "user",
                    "uuid": "a3000002-0000-4000-8000-000000000000",
                    "sessionId": FIXTURE_SESSION,
                    "timestamp": "2026-11-01T10:06:07Z",
                    "message": {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": "toolu_send",
                                "content": "Message sent",
                            }
                        ],
                    },
                }
            )
            + "\n",
        )
    client, token = started
    observed = container(
        "alpha-one",
        agent_status=(
            AgentSummary("claude", "busy", None, None, 1, session_ids=(FIXTURE_SESSION,)),
        ),
    )
    if recorded:
        SessionRecorder(client.app.state.web.deps.engine).record([repo_group("alpha", observed)])
    factory = client.app.state.web.deps.snapshot_source
    group = repo_group("alpha", container("alpha-one"))
    group.agent_state_complete = True
    group.agent_homes = (("alpha-one", "claude", Path("/sessions")),)
    with connect(client, token) as ws:
        factory.only.push(snapshot_of(group))
        _receive_until(ws, lambda m: m["type"] == "front_page")
        subscribe(ws, subagent_turn.stat().st_size, session_id=FIXTURE_SESSION)
        first = _receive_until(ws, lambda m: m["type"] == "append")
        assert [row["status"] for row in first["subagents"]] == [
            "running",
            "running",
            "finished",
        ]
        factory.only.push(snapshot_of(group, seq=2, seconds=5))
        message = _receive_until(ws, lambda m: m.get("subagents") is not None)
        assert [row["status"] for row in message["subagents"]] == ["finished"]
        append(
            subagent_turn,
            (
                subagent_turn.parents[2] / "follow-subagents" / "background-finished.jsonl"
            ).read_text(),
        )
        watches.open[0].fire()
        message = _receive_until(ws, lambda m: m.get("subagents") is not None)
        assert [row["status"] for row in message["subagents"]] == ["finished", "finished"]


@pytest.mark.parametrize("case", ["unrecorded", "stale", "stopped", "wrong_owner"])
def test_fresh_follow_initially_keeps_subagents_for_various_owners(started, subagent_turn, case):
    from jailbee.agent_status import AgentSummary
    from jailbee.state_service.session_log import SessionRecorder
    from tests.web_fakes import container, repo_group, snapshot_of

    client, token = started
    factory = client.app.state.web.deps.snapshot_source
    owner = "alpha-two" if case == "wrong_owner" else "alpha-one"
    if case != "unrecorded":
        summary = AgentSummary("claude", "busy", None, None, 1, session_ids=(FIXTURE_SESSION,))
        SessionRecorder(client.app.state.web.deps.engine).record(
            [repo_group("alpha", container(owner, agent_status=(summary,)))]
        )
    primary = container("alpha-one", state="Stopped" if case == "stopped" else "Running")
    group = repo_group("alpha", primary, container("alpha-two"))
    group.agent_state_complete = True
    group.agent_homes = (("alpha-one", "claude", Path("/sessions")),)
    with connect(client, token) as ws:
        factory.only.push(snapshot_of(group))
        while ws.receive_json()["type"] != "front_page":
            pass
        if case == "stale":
            factory.only._status = "refresh failed: unavailable"
        subscribe(ws, subagent_turn.stat().st_size, session_id=FIXTURE_SESSION)
        for _ in range(5):
            message = ws.receive_json()
            if message.get("type") == "append":
                assert [row["status"] for row in message["subagents"]] == [
                    "running",
                    "running",
                    "finished",
                ]
                break
        else:
            pytest.fail("initial follow was not sent")


def test_follow_clears_rows_when_observed_live_session_disappears(started, subagent_turn, watches):
    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.state_service.session_log import SessionRecorder
    from tests.web_fakes import container, repo_group, snapshot_of

    client, token = started
    factory = client.app.state.web.deps.snapshot_source
    recorded = AgentSummary("claude", "busy", None, None, 1, session_ids=(FIXTURE_SESSION,))
    SessionRecorder(client.app.state.web.deps.engine).record(
        [repo_group("alpha", container("alpha-one", agent_status=(recorded,)))]
    )
    with connect(client, token) as ws:
        summary = AgentSummary(
            "claude",
            "busy",
            None,
            None,
            1,
            sessions=(SessionMark("busy", session_id=FIXTURE_SESSION),),
        )
        factory.only.push(
            snapshot_of(repo_group("alpha", container("alpha-one", agent_status=(summary,))))
        )
        while ws.receive_json()["type"] != "front_page":
            pass
        subscribe(ws, subagent_turn.stat().st_size, session_id=FIXTURE_SESSION)
        assert len(ws.receive_json()["subagents"]) == 3
        failed = repo_group("alpha", container("alpha-one"))
        factory.only.push(snapshot_of(failed, seq=2))
        for _ in range(5):
            message = ws.receive_json()
            if message.get("type") == "append":
                assert message.get("subagents") is None
                break
        else:
            pytest.fail("failed reading update was not sent")
        duplicate = repo_group(
            "alpha",
            container("alpha-one", agent_status=(summary,)),
            container("alpha-two", agent_status=(summary,)),
        )
        duplicate.agent_state_complete = True
        factory.only.push(snapshot_of(duplicate, seq=3))
        subscribe(ws, subagent_turn.stat().st_size, session_id=FIXTURE_SESSION)
        for _ in range(5):
            message = ws.receive_json()
            if message.get("type") == "append" and message.get("subagents") is not None:
                assert [row["status"] for row in message["subagents"]] == [
                    "running",
                    "running",
                    "finished",
                ]
                break
        else:
            pytest.fail("ambiguous reading follow was not sent")
        factory.only.push(
            snapshot_of(repo_group("alpha", container("alpha-one", agent_status=(summary,))), seq=4)
        )
        gone = repo_group("alpha", container("alpha-one"))
        gone.agent_state_complete = True
        gone.agent_homes = (("alpha-one", "claude", Path("/sessions")),)
        factory.only.push(snapshot_of(gone, seq=5))
        while ws.receive_json()["type"] != "front_page":
            pass
        factory.only.push(snapshot_of(gone, seq=6, seconds=5))
        for _ in range(5):
            message = ws.receive_json()
            if message.get("type") == "append" and message.get("subagents") is not None:
                assert [row["status"] for row in message["subagents"]] == ["finished"]
                break
        else:
            pytest.fail("disappearance update was not sent")
        append(
            subagent_turn,
            (
                subagent_turn.parents[2] / "follow-subagents" / "background-finished.jsonl"
            ).read_text(),
        )
        watches.open[0].fire()
        message = ws.receive_json()
        while message["type"] != "append":
            message = ws.receive_json()
        assert message["subagents"]
        assert all(row["status"] == "finished" for row in message["subagents"])
        factory.only.push(
            snapshot_of(repo_group("alpha", container("alpha-one", agent_status=(summary,))))
        )
        for _ in range(5):
            message = ws.receive_json()
            if message.get("type") == "append" and message.get("agent_state") == "busy":
                assert [row["status"] for row in message["subagents"]] == [
                    "running",
                    "finished",
                    "finished",
                ]
                break
        else:
            pytest.fail("revived session update was not sent")


@pytest.mark.parametrize("state", ["busy", None])
def test_chat_disabled_follow_sends_current_state_before_next_snapshot(started, watches, state):
    from jailbee.agent_status import AgentSummary, SessionMark
    from tests.web_fakes import container, repo_group, snapshot_of

    client, token = started
    offset = rest_offset(client)
    factory = client.app.state.web.deps.snapshot_source
    with connect(client, token) as ws:
        summary = AgentSummary(
            "claude",
            "busy",
            None,
            None,
            1,
            session_ids=(SESSION,),
            sessions=(SessionMark("busy", session_id=SESSION),),
        )
        factory.only.push(
            snapshot_of(
                repo_group(
                    "alpha", container("alpha-one", agent_status=(summary,) if state else ())
                )
            )
        )
        while ws.receive_json()["type"] != "front_page":
            pass
        subscribe(ws, offset)
        message = ws.receive_json()
        assert message["type"] == "append", message
        assert message["offset"] == offset
        assert message["entries"] == []
        assert message["agent_state"] == state
        assert message["chat"]["code"] == "permission_denied"


@pytest.mark.parametrize("configured", [False, True])
def test_follow_sends_matching_session_context_and_updates(started, configured):
    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.context_levels import ContextLevelRule
    from tests.web_fakes import container, repo_group, snapshot_of

    rules = (
        (ContextLevelRule(model="claude-opus-*", warn="125k", high="160k"),) if configured else ()
    )

    client, token = started
    factory = client.app.state.web.deps.snapshot_source

    def push(tokens):
        summary = AgentSummary(
            "claude",
            "busy",
            None,
            None,
            2,
            sessions=(
                SessionMark(
                    "busy",
                    session_id=SESSION,
                    context_tokens=tokens,
                    context_window=200_000,
                    model="claude-opus-5-5",
                ),
                SessionMark(
                    "busy",
                    session_id=FIXTURE_SESSION,
                    context_tokens=180_000,
                    context_window=200_000,
                ),
            ),
        )
        group = repo_group("alpha", container("alpha-one", agent_status=(summary,)))
        factory.only.push(snapshot_of(group, context_levels=rules))

    with connect(client, token) as ws:
        push(124_000)
        while ws.receive_json()["type"] != "front_page":
            pass
        subscribe(ws, rest_offset(client))
        assert ws.receive_json()["context"] == {
            "context_tokens": 124_000,
            "context_window": 200_000,
            "context_percent": 62,
            "context_urgency": "normal",
            "context_label": "Normal",
            "context_reason": None,
        }
        push(160_000)
        while True:
            message = ws.receive_json()
            if message["type"] == "append":
                break
        assert message["context"]["context_tokens"] == 160_000
        context = message["context"]
        assert (context["context_urgency"], context["context_label"]) == (
            ("optimize", "Optimize") if configured else ("warning", "Warn")
        )
        assert context["context_reason"] == (
            "reached 160k tokens; a smaller context would be faster and cheaper"
            if configured
            else "reached the 70% warning limit"
        )


def test_follow_older_session_never_uses_another_sessions_context(started):
    from jailbee.agent_status import AgentSummary, SessionMark
    from tests.web_fakes import container, repo_group, snapshot_of

    client, token = started
    factory = client.app.state.web.deps.snapshot_source
    summary = AgentSummary(
        "claude",
        "busy",
        None,
        None,
        2,
        sessions=(
            SessionMark(
                "idle", session_id=FIXTURE_SESSION, context_tokens=24_000, context_window=200_000
            ),
            SessionMark("busy", session_id=SESSION, context_tokens=180_000, context_window=200_000),
        ),
    )
    with connect(client, token) as ws:
        factory.only.push(
            snapshot_of(repo_group("alpha", container("alpha-one", agent_status=(summary,))))
        )
        while ws.receive_json()["type"] != "front_page":
            pass
        subscribe(
            ws,
            rest_offset(client, f"/api/repos/alpha/sessions/claude/{FIXTURE_SESSION}"),
            session_id=FIXTURE_SESSION,
        )
        assert ws.receive_json()["context"] == {
            "context_tokens": 24_000,
            "context_window": 200_000,
            "context_percent": 12,
            "context_urgency": "normal",
            "context_label": "Normal",
            "context_reason": None,
        }


def test_follow_sends_no_context_when_two_live_sessions_share_the_id(started):
    from jailbee.agent_status import AgentSummary, SessionMark
    from tests.web_fakes import container, repo_group, snapshot_of

    client, token = started

    def live(name, tokens):
        mark = SessionMark(
            "busy", session_id=SESSION, context_tokens=tokens, context_window=200_000
        )
        summary = AgentSummary("claude", "busy", None, None, 1, sessions=(mark,))
        return container(name, agent_status=(summary,))

    def push(*containers):
        client.app.state.web.deps.snapshot_source.only.push(
            snapshot_of(repo_group("alpha", *containers))
        )

    with connect(client, token) as ws:
        push(live("alpha-one", 24_000))
        while ws.receive_json()["type"] != "front_page":
            pass
        subscribe(ws, rest_offset(client))
        assert ws.receive_json()["context"]["context_tokens"] == 24_000
        push(live("alpha-one", 25_000), live("alpha-two", 180_000))
        while (message := ws.receive_json())["type"] != "append":
            pass
        assert message["context"] is None


@pytest.mark.parametrize("subagent", [False, True])
def test_follow_without_chat_does_not_start_a_polling_task(started, watches, subagent):
    import asyncio

    client, token = started
    object.__setattr__(client.app.state.web.deps, "agent_chat", subagent)

    async def pollers() -> int:
        return sum(
            task.get_coro().__qualname__ == "ConnectionFollows._watch_chat"
            for task in asyncio.all_tasks()
        )

    with connect(client, token) as ws:
        subscribe(
            ws, 0, **({"session_id": FIXTURE_SESSION, "subagent_id": SUBAGENT} if subagent else {})
        )
        wait_until(lambda: len(watches.open) == 1)
        assert client.portal is not None
        assert client.portal.call(pollers) == 0


def test_follow_reports_chat_changes_without_transcript_writes(started, monkeypatch):
    from jailbee.web.protocol import ChatAvailability

    client, token = started
    object.__setattr__(client.app.state.web.deps, "agent_chat", True)
    status = [ChatAvailability(available=True, code="available", message="Available")]
    monkeypatch.setattr("jailbee.web.chat.availability", lambda *args: status[0])
    offset = rest_offset(client)
    with connect(client, token) as ws:
        subscribe(ws, offset)
        while (message := ws.receive_json()).get("chat", {}).get("code") != "available":
            pass
        assert message["chat"]["available"] is True
        status[0] = ChatAvailability(
            available=False, code="no_live_session", message="No live session"
        )
        while (message := ws.receive_json()).get("chat", {}).get("code") != "no_live_session":
            pass
        assert message["entries"] == []
        assert message["chat"]["code"] == "no_live_session"


def test_user_raw_text_matches_in_rest_and_live_follow(started, transcript, watches):
    client, token = started
    text = "**Bold** line\nsecond line  \nthird & <literal>"
    offset = rest_offset(client)
    with connect(client, token) as ws:
        subscribe(ws, offset)
        assert ws.receive_json()["offset"] == offset
        wait_until(lambda: len(watches.open) == 1)
        append(transcript, record(2, "user", text))
        watches.open[0].fire()
        while (message := ws.receive_json())["type"] != "append":
            pass
        assert message["entries"][0]["text"] == text
    response = client.get(f"/api/repos/alpha/sessions/claude/{SESSION}")
    assert response.json()["entries"][-1]["text"] == text


def test_the_availability_cache_keeps_the_512_most_recent_sessions():
    """Finding 226/08-9c: bounded, oldest first; a re-insert refreshes recency."""
    from jailbee.web.protocol import ChatAvailability
    from jailbee.web.ws_follow import CHAT_CACHE_LIMIT, SessionRef, cached_chat, remember_chat

    status = ChatAvailability(available=True, code="available", message="Available")
    cache: dict = {}
    sessions = [SessionRef("alpha", "claude", f"s-{i}") for i in range(CHAT_CACHE_LIMIT + 1)]
    for session in sessions[:CHAT_CACHE_LIMIT]:
        remember_chat(cache, session, status, now=0.0)
    remember_chat(cache, sessions[0], status, now=0.0)  # the oldest, seen again
    remember_chat(cache, sessions[-1], status, now=0.0)
    assert CHAT_CACHE_LIMIT == 512
    assert len(cache) == CHAT_CACHE_LIMIT
    assert cached_chat(cache, sessions[0], now=0.0, max_age=10.0) == status
    assert cached_chat(cache, sessions[1], now=0.0, max_age=10.0) is None
    assert cached_chat(cache, sessions[-1], now=0.0, max_age=10.0) == status


def test_an_old_availability_observation_is_not_reported_as_current():
    """Finding 226/08-16: past the bound, the cache answers nothing ("checking")."""
    from jailbee.web.protocol import ChatAvailability
    from jailbee.web.ws_follow import SessionRef, cached_chat, remember_chat

    status = ChatAvailability(available=True, code="available", message="Available")
    cache: dict = {}
    session = SessionRef("alpha", "claude", "s-1")
    remember_chat(cache, session, status, now=100.0)
    assert cached_chat(cache, session, now=109.0, max_age=10.0) == status
    assert cached_chat(cache, session, now=111.0, max_age=10.0) is None


@pytest.mark.timeout(10)
def test_a_stale_cached_availability_resubscribes_as_checking(started, monkeypatch):
    import threading
    from datetime import timedelta

    from jailbee.web.protocol import ChatAvailability

    client, token = started
    deps = client.app.state.web.deps
    object.__setattr__(deps, "agent_chat", True)
    object.__setattr__(deps, "chat_poll_seconds", None)
    release = threading.Event()
    release.set()

    def availability(*args):
        assert release.wait(5), "availability probe was not released"
        return ChatAvailability(available=True, code="available", message="Available")

    offset = rest_offset(client)
    monkeypatch.setattr("jailbee.web.chat.availability", availability)
    try:
        with connect(client, token) as ws:
            subscribe(ws, offset)
            # Both the initial transcript ack and the first probe can report
            # available. Drain both before testing the next subscription.
            initial = [ws.receive_json(), ws.receive_json()]
            assert all(message["type"] == "append" for message in initial)
            assert any(message["chat"]["code"] == "available" for message in initial)
            release.clear()
            unsubscribe(ws)
            deps.clock.advance(timedelta(hours=2))
            subscribe(ws, offset)
            assert ws.receive_json()["chat"]["code"] == "checking"
            release.set()
    finally:
        release.set()


SHELL_SESSION = "55555555-5555-4555-8555-555555555555"


@pytest.fixture
def shell_turn(home: Path) -> Path:
    path = home / "projects" / "-work-repo" / f"{SHELL_SESSION}.jsonl"
    path.write_text((home / "follow-shells" / "current-turn.jsonl").read_text())
    return path


def test_follow_sends_shells_and_resends_them_only_on_change(
    started: tuple[TestClient, str], shell_turn: Path, watches: FakeWatchFactory, home: Path
) -> None:
    client, token = started
    with connect(client, token) as ws:
        subscribe(ws, shell_turn.stat().st_size, session_id=SHELL_SESSION)
        initial = ws.receive_json()
        assert initial["type"] == "append"
        # Shells need no subagent directory.
        assert initial["subagents"] == []
        shells = initial["shells"]
        assert shells[0] == {
            "task_id": "bzzwbt02g",
            "call_id": "toolu_suite",
            "kind": "background",
            "description": "Run the full Python suite",
            "command": "cd /work/repo; uv run pytest -q 2>&1 | tail -20",
            "started_at": "2026-11-01T10:00:01Z",
            "status": "running",
        }
        assert shells[4] == {
            "task_id": "b7fail001",
            "call_id": "toolu_chrome",
            "kind": "background",
            "description": "Run the Chrome acceptance suite",
            "command": "make web-e2e",
            "started_at": "2026-11-01T10:00:11Z",
            "status": "finished",
            "ended_at": "2026-11-01T10:00:20.050000Z",
            "outcome": "failed",
            "exit_code": 2,
        }
        assert [(row["task_id"], row["status"]) for row in shells] == [
            ("bzzwbt02g", "running"),
            ("bkmo0qz1r", "running"),
            ("brkn39jd0", "running"),
            ("toolu_tests", "running"),
            ("b7fail001", "finished"),
            ("bjmjyq882", "finished"),
            ("toolu_status", "finished"),
        ]

        append(shell_turn, '{"type":"last-prompt","lastPrompt":"Run the checks"}\n')
        watches.open[0].fire()
        unchanged = ws.receive_json()
        assert unchanged["offset"] == shell_turn.stat().st_size
        assert "shells" not in unchanged

        append(shell_turn, (home / "follow-shells" / "finished.jsonl").read_text())
        watches.open[0].fire()
        finished = ws.receive_json()
        statuses = {row["task_id"]: row.get("outcome") for row in finished["shells"]}
        assert statuses["bzzwbt02g"] == "completed"
        assert statuses["bkmo0qz1r"] == "ended"
        assert statuses["toolu_tests"] == "failed"


def test_follow_sends_shells_that_change_without_new_bytes(
    shell_turn: Path, watches: FakeWatchFactory, mocker: Any
) -> None:
    import asyncio
    from datetime import UTC, datetime

    from jailbee.transcripts import claude
    from jailbee.transcripts.claude import ClaudeSource
    from jailbee.web.protocol import FollowKey
    from jailbee.web.transcript_follow import TranscriptFollows

    def freeze(second: int) -> None:
        class Clock(datetime):
            @classmethod
            def now(cls, tz: Any = None) -> datetime:
                return datetime(2026, 11, 1, 10, 25, second, tzinfo=UTC)

        mocker.patch.object(claude, "datetime", Clock)

    size = shell_turn.stat().st_size
    delivered: list[tuple[Any, int, Any]] = []

    async def wait_for(count: int) -> None:
        try:
            async with asyncio.timeout(scaled(2)):
                while len(delivered) < count:
                    await asyncio.sleep(0.01)
        except TimeoutError:
            pass

    async def run() -> None:
        follows = TranscriptFollows(watches, lambda entries, meta: [])

        async def deliver(entries: object, offset: int, subagents: object, shells: object) -> None:
            delivered.append((entries, offset, shells))

        key = FollowKey(prefix="alpha", agent="claude", session_id=SHELL_SESSION)
        follower = follows.follow(key, ClaudeSource(), shell_turn, size, deliver)
        try:
            await wait_for(1)
            # The monitor (timeoutMs 1500000) is due at 10:25:03. No entry
            # arrives and the offset stays: only the shell rows change.
            freeze(4)
            watches.open[0].fire()
            await wait_for(2)
        finally:
            follows.unfollow(follower)

    freeze(2)
    asyncio.run(run())
    assert len(delivered) == 2, "a change in shells alone was not sent"
    [(_, _, first), (entries, offset, shells)] = delivered
    assert {row.task_id: row.ended_at for row in first}["bkmo0qz1r"] is None
    assert (entries, offset) == ([], size)
    monitor = {row.task_id: row for row in shells}["bkmo0qz1r"]
    assert monitor.outcome == "ended"


def test_follow_truncates_long_shell_commands(
    started: tuple[TestClient, str], shell_turn: Path
) -> None:
    long = "echo " + "x" * 2000
    append(
        shell_turn,
        json.dumps(
            {
                "type": "assistant",
                "timestamp": "2026-11-01T10:00:57Z",
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "toolu_long",
                            "name": "Bash",
                            "input": {"command": long, "run_in_background": True},
                        }
                    ],
                },
            }
        )
        + "\n",
    )
    client, token = started
    with connect(client, token) as ws:
        subscribe(ws, shell_turn.stat().st_size, session_id=SHELL_SESSION)
        rows = {row["task_id"]: row for row in ws.receive_json()["shells"]}
        command = rows["toolu_long"]["command"]
        assert 0 < len(command) <= 300
        assert command.startswith("echo xxx")
        assert command.endswith("…")


def test_follow_of_an_exited_session_keeps_only_finished_shells(
    started: tuple[TestClient, str], shell_turn: Path, watches: FakeWatchFactory
) -> None:
    from tests.web_fakes import container, repo_group, snapshot_of

    client, token = started
    factory = client.app.state.web.deps.snapshot_source
    group = repo_group("alpha", container("alpha-one"))
    group.agent_state_complete = True
    group.agent_homes = (("alpha-one", "claude", Path("/sessions")),)
    with connect(client, token) as ws:
        factory.only.push(snapshot_of(group))
        _receive_until(ws, lambda m: m["type"] == "front_page")
        subscribe(ws, shell_turn.stat().st_size, session_id=SHELL_SESSION)
        first = _receive_until(ws, lambda m: m["type"] == "append")
        assert "running" in {row["status"] for row in first["shells"]}
        factory.only.push(snapshot_of(group, seq=2, seconds=5))
        message = _receive_until(ws, lambda m: m.get("shells") is not None)
        assert [row["task_id"] for row in message["shells"]] == [
            "b7fail001",
            "bjmjyq882",
            "toolu_status",
        ]
        append(shell_turn, '{"type":"last-prompt","lastPrompt":"x"}\n')
        watches.open[0].fire()
        later = _receive_until(ws, lambda m: m["type"] == "append")
        assert "shells" not in later
        # A new running shell changes the rows: the exited session still shows none live.
        late = {
            "type": "assistant",
            "timestamp": "2026-11-01T10:00:58.000Z",
            "sessionId": SHELL_SESSION,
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
        append(shell_turn, json.dumps(late) + "\n")
        watches.open[0].fire()
        changed = _receive_until(ws, lambda m: m.get("shells") is not None)
        assert [row["task_id"] for row in changed["shells"]] == [
            "b7fail001",
            "bjmjyq882",
            "toolu_status",
        ]


def test_a_source_without_shell_activity_sends_no_shells(
    tmp_path: Path, watches: FakeWatchFactory
) -> None:
    import asyncio

    from jailbee.transcripts.base import ReadResult
    from jailbee.web.protocol import FollowKey
    from jailbee.web.transcript_follow import TranscriptFollows

    class Plain:
        def read_from(self, path: Path, offset: int) -> ReadResult:
            return ReadResult(entries=(), offset=offset)

    delivered: list[object] = []

    async def run() -> None:
        follows = TranscriptFollows(watches, lambda entries, meta: [])

        async def deliver(entries: object, offset: int, subagents: object, shells: object) -> None:
            delivered.append((subagents, shells))

        key = FollowKey(prefix="alpha", agent="codex", session_id=SESSION)
        plain: Any = Plain()
        follower = follows.follow(key, plain, tmp_path / "t.jsonl", 0, deliver)
        try:
            async with asyncio.timeout(scaled(2)):
                while not delivered:
                    await asyncio.sleep(0.01)
        finally:
            follows.unfollow(follower)

    asyncio.run(run())
    assert delivered == [(None, None)]


def test_a_subagent_transcript_follow_sends_no_shells(
    started: tuple[TestClient, str], home: Path
) -> None:
    client, token = started
    url = f"/api/repos/alpha/sessions/claude/{FIXTURE_SESSION}/subagents/{SUBAGENT}"
    offset = rest_offset(client, url)
    with connect(client, token) as ws:
        subscribe(ws, offset, session_id=FIXTURE_SESSION, subagent_id=SUBAGENT)
        assert "shells" not in ws.receive_json()
