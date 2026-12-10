"""`GET /api/repos/{prefix}/sessions/{agent}/{session_id}`: one session, rendered.

Through the REST seam with a temporary config home holding a hand-written
transcript; the home resolver is injected, so no host config is read.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("markdown")

from fastapi.testclient import TestClient

from jailbee.db import get_engine
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.transcripts.base import AssistantText, UserMessage
from jailbee.transcripts.claude import ClaudeSource
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from jailbee.web.protocol import RenderedAssistant, RenderedUser
from jailbee.web.transcript_render import RenderCache, render_entries
from tests.load_env import scaled
from tests.web_fakes import FakeClock, FakeSourceFactory, pin_sequence

SESSION = "33333333-3333-4333-8333-333333333333"
AGENT_ID = "a0123456789abcdef"


def _record(n: int, kind: str, content: object, **extra: object) -> dict[str, object]:
    message: dict[str, object] = {"role": kind, "content": content}
    if kind == "assistant":
        message["model"] = extra.pop("model", "claude-opus-5-5")
    return {
        "uuid": f"r{n:07d}-0000-4000-8000-000000000000",
        "timestamp": f"2026-11-02T10:00:{n:02d}.000Z",
        "sessionId": SESSION,
        "type": kind,
        "message": message,
        **extra,
    }


ANSWER = """\
## Plan

- first <b>step</b>
- second

| col | other |
| --- | ----- |
| a   | b     |

```python
def hello():
    return "<tag>"
```

<img src=x onerror="alert(1)">

[bad](javascript:alert(1)) [worse](JaVaScRiPt:alert(2)) [data](data:text/html,x)
[good](https://example.com/page) ![pic](javascript:alert(3))
"""

RECORDS = [
    _record(1, "user", "Fix <script>alert(1)</script> the **login**"),
    _record(
        2,
        "assistant",
        [
            {"type": "thinking", "thinking": "Consider <i>auth</i> first"},
            {"type": "text", "text": ANSWER},
        ],
    ),
    _record(
        3,
        "assistant",
        [
            {
                "type": "tool_use",
                "id": "toolu_bash",
                "name": "Bash",
                "input": {"command": "echo '<b>hi</b>'", "description": "Say hi"},
            }
        ],
    ),
    _record(
        4,
        "user",
        [
            {
                "type": "tool_result",
                "tool_use_id": "toolu_bash",
                "content": "<script>steal()</script>\nmore output",
            }
        ],
    ),
    _record(5, "user", "<command-name>/clear</command-name>\n<command-args></command-args>"),
    _record(
        6,
        "assistant",
        [
            {
                "type": "tool_use",
                "id": "toolu_agent",
                "name": "Agent",
                "input": {"description": "Review it", "prompt": "Look", "subagent_type": "x"},
            }
        ],
    ),
    _record(
        7,
        "user",
        [{"type": "tool_result", "tool_use_id": "toolu_agent", "content": "Looks fine."}],
        toolUseResult={"agentId": AGENT_ID, "agentType": "general-purpose"},
    ),
    _record(8, "assistant", [{"type": "text", "text": "Done."}], model="claude-sonnet-5"),
]


class Homes:
    def __init__(self, table: dict[str, Sequence[tuple[str, Path]]]) -> None:
        self.table = table
        self.calls: list[str] = []

    def __call__(self, prefix: str) -> Sequence[tuple[str, Path]] | None:
        self.calls.append(prefix)
        return self.table.get(prefix)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    project = tmp_path / "claude-home" / "projects" / "-work-repo"
    project.mkdir(parents=True)
    lines = "".join(json.dumps(r) + "\n" for r in RECORDS)
    (project / f"{SESSION}.jsonl").write_text(lines)
    return tmp_path / "claude-home"


@pytest.fixture
def homes(home: Path) -> Homes:
    return Homes({"alpha": [("claude", home)], "secret": [("claude", home)]})


@pytest.fixture
def client(homes: Homes) -> Iterator[TestClient]:
    clock = FakeClock()
    pin = PinHolder(generate=pin_sequence())
    deps = WebDeps(
        snapshot_source=FakeSourceFactory(),
        engine=get_engine(),
        clock=clock,
        monotonic=clock.monotonic,
        pin=pin,
        repo_scope=RemoteRepoScope(frozenset({"secret"})),
        agent_chat=True,
        agent_homes=homes,
    )
    with TestClient(create_app(deps)) as client:
        body = {"method": "pin", "pin": pin.current, "device_name": "boox"}
        token = client.post("/api/auth", json=body).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        yield client


URL = f"/api/repos/alpha/sessions/claude/{SESSION}"


def entries(client: TestClient) -> list[dict[str, object]]:
    res = client.get(URL, params={"meta": "shown"})
    assert res.status_code == 200, res.text
    got: list[dict[str, object]] = res.json()["entries"]
    return got


def of_kind(client: TestClient, kind: str) -> list[dict[str, object]]:
    return [e for e in entries(client) if e["kind"] == kind]


def test_absorbed_human_queue_message_at_web_seam(client: TestClient, home: Path) -> None:
    def attachment(n: int, prompt: str, origin: str, **extra: object) -> dict[str, object]:
        return {
            "type": "attachment",
            "uuid": f"attachment-{n}",
            "timestamp": f"2026-11-02T10:00:{n:02d}.000Z",
            "sessionId": SESSION,
            "attachment": {
                "type": "queued_command",
                "prompt": prompt,
                "source_uuid": f"source-{n}",
                "commandMode": "prompt",
                "origin": {"kind": origin},
                **extra,
            },
        }

    records = [
        _record(1, "user", "First"),
        _record(2, "assistant", [{"type": "text", "text": "Working"}]),
        {"type": "queue-operation", "operation": "enqueue", "content": "Mid turn"},
        {"type": "unknown", "content": "Ignored"},
        attachment(3, "Mid turn", "human", humanTurn=True),
        {
            "type": "queue-operation",
            "operation": "remove",
            "reason": "absorbed_mid_turn",
            "commandUuid": "source-3",
            "content": "Mid turn",
        },
        attachment(4, "Peer", "peer", isMeta=True),
        attachment(5, "Task", "task-notification", isMeta=True),
        attachment(6, "Meta human", "human", isMeta=True),
        {"type": "queue-operation", "operation": "enqueue", "content": "Idle"},
        {"type": "queue-operation", "operation": "dequeue"},
        _record(7, "user", "Idle"),
        _record(8, "assistant", [{"type": "text", "text": "Done"}]),
    ]
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    path.write_text("".join(json.dumps(record) + "\n" for record in records))
    result = entries(client)
    assert [(entry["kind"], entry["html"]) for entry in result] == [
        ("user", "<p>First</p>"),
        ("assistant", "<p>Working</p>"),
        ("user", "<p>Mid turn</p>"),
        ("user", "<p>Idle</p>"),
        ("assistant", "<p>Done</p>"),
    ]
    assert result[2]["timestamp"] == "2026-11-02T10:00:03Z"


@pytest.mark.parametrize("first", ["attachment", "remove"])
def test_mid_turn_image_prompt_keeps_text_and_settles_queue(
    client: TestClient, home: Path, first: str
) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    text = "Tässä screenshot"
    attachment = {
        "type": "attachment",
        "uuid": "image-prompt",
        "attachment": {
            "type": "queued_command",
            "commandMode": "prompt",
            "origin": {"kind": "human"},
            "source_uuid": "image-command",
            "prompt": [
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="},
                },
                {"type": "text", "text": text},
            ],
        },
    }
    removal = {
        "type": "queue-operation",
        "operation": "remove",
        "content": text,
        "reason": "absorbed_mid_turn",
        "commandUuid": "image-command",
    }
    records = [
        {"type": "queue-operation", "operation": "enqueue", "content": text},
        *([attachment, removal] if first == "attachment" else [removal, attachment]),
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    result = entries(client)
    assert [(e["kind"], e["html"]) for e in result] == [("user", f"<p>{text}</p>")]


@pytest.mark.parametrize("body", ["one\ntwo\nthree\nfour", "Q1: a"])
def test_queued_paste_uses_user_presentation(client: TestClient, home: Path, body: str) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    prompt = f'<pasted_content id="ab12">\n{body}\n</pasted_content id="ab12">'
    path.write_text(
        json.dumps({"type": "queue-operation", "operation": "enqueue", "content": prompt}) + "\n"
    )
    [entry] = entries(client)
    assert entry["kind"] == "queued"
    assert "pasted_content" not in json.dumps(entry)
    if body.startswith("Q1"):
        assert entry["answers"] == [{"number": "1", "source": None, "value": "a", "note": None}]
    else:
        assert entry["pasted"] == ['<pre class="pasted-raw">one\ntwo\nthree\nfour</pre>']


def test_pending_queue_growth_and_settlement(client: TestClient, home: Path) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"

    def append(*records: dict[str, object]) -> None:
        with path.open("a") as stream:
            for record in records:
                stream.write(json.dumps(record) + "\n")

    path.write_text("")
    append(
        {"type": "queue-operation", "operation": "enqueue", "content": "Hello"},
        {"type": "queue-operation", "operation": "enqueue", "content": "Hello"},
    )
    pending = entries(client)
    assert [e["kind"] for e in pending] == ["queued", "queued"]
    assert pending[0]["id"] != pending[1]["id"]
    append(
        {
            "type": "attachment",
            "uuid": "a",
            "attachment": {
                "type": "queued_command",
                "commandMode": "prompt",
                "origin": {"kind": "human"},
                "prompt": "Hello",
                "source_uuid": "cmd",
            },
        },
        {
            "type": "queue-operation",
            "operation": "remove",
            "content": "Hello",
            "reason": "absorbed_mid_turn",
            "commandUuid": "cmd",
        },
    )
    result = entries(client)
    assert [e["kind"] for e in result] == ["user", "queued"]
    assert result[1]["id"] == pending[1]["id"]
    append({"type": "queue-operation", "operation": "dequeue"}, _record(1, "user", "Hello"))
    assert [e["kind"] for e in entries(client)] == ["user", "user"]


def test_queue_remove_before_attachment_does_not_consume_identical_next(
    client: TestClient, home: Path
) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    records = [
        {"type": "queue-operation", "operation": "enqueue", "content": "same"},
        {"type": "queue-operation", "operation": "enqueue", "content": "same"},
        {
            "type": "queue-operation",
            "operation": "remove",
            "content": "same",
            "commandUuid": "cmd",
            "reason": "absorbed_mid_turn",
        },
        {
            "type": "attachment",
            "attachment": {
                "type": "queued_command",
                "commandMode": "prompt",
                "origin": {"kind": "human"},
                "prompt": "same",
                "source_uuid": "cmd",
            },
        },
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    assert [e["kind"] for e in entries(client)] == ["user", "queued"]


def test_remove_before_human_attachment_settles_incrementally(
    client: TestClient, home: Path
) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    path.write_text(
        json.dumps({"type": "queue-operation", "operation": "enqueue", "content": "same"}) + "\n"
    )
    assert [entry["kind"] for entry in entries(client)] == ["queued"]
    with path.open("a") as stream:
        stream.write(
            json.dumps(
                {
                    "type": "queue-operation",
                    "operation": "remove",
                    "content": "same",
                    "commandUuid": "cmd",
                    "reason": "absorbed_mid_turn",
                }
            )
            + "\n"
        )
    assert entries(client) == []
    with path.open("a") as stream:
        stream.write(
            json.dumps(
                {
                    "type": "attachment",
                    "attachment": {
                        "type": "queued_command",
                        "commandMode": "prompt",
                        "origin": {"kind": "human"},
                        "prompt": "same",
                        "source_uuid": "cmd",
                    },
                }
            )
            + "\n"
        )
    assert [entry["kind"] for entry in entries(client)] == ["user"]


def test_peer_attachment_matches_origin_kind_before_fifo_dequeue(
    client: TestClient, home: Path
) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    records = [
        {
            "type": "queue-operation",
            "operation": "enqueue",
            "content": "same",
        },
        {"type": "queue-operation", "operation": "enqueue", "content": "human"},
        {
            "type": "attachment",
            "attachment": {
                "type": "queued_command",
                "origin": {"kind": "peer", "agentId": "peer-1"},
                "prompt": "same",
                "source_uuid": "cmd",
            },
        },
        {"type": "queue-operation", "operation": "dequeue"},
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    assert entries(client) == []


@pytest.mark.parametrize("first", ["attachment", "remove"])
def test_originless_internal_enqueue_settles_before_human_dequeue(
    client: TestClient, home: Path, first: str
) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    text = "<task-notification>peer text</task-notification>"
    attachment = {
        "type": "attachment",
        "attachment": {
            "type": "queued_command",
            "commandMode": "task-notification",
            "prompt": text,
        },
    }
    removal = {
        "type": "queue-operation",
        "operation": "remove",
        "content": text,
        "reason": "absorbed_mid_turn",
    }
    events = [attachment, removal] if first == "attachment" else [removal, attachment]
    records = [
        {"type": "queue-operation", "operation": "enqueue", "content": text},
        *events,
        {"type": "queue-operation", "operation": "enqueue", "content": "ok!"},
        {"type": "queue-operation", "operation": "dequeue"},
        _record(1, "user", "ok!"),
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    assert [(e["kind"], e["html"]) for e in entries(client)] == [("user", "<p>ok!</p>")]


def test_absorbed_remove_without_attachment_does_not_leave_stale_queue(
    client: TestClient, home: Path
) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    text = "<task-notification>missing attachment</task-notification>"
    records = [
        {"type": "queue-operation", "operation": "enqueue", "content": text},
        {
            "type": "queue-operation",
            "operation": "remove",
            "content": text,
            "reason": "absorbed_mid_turn",
            "commandUuid": "missing-command",
        },
        {"type": "queue-operation", "operation": "enqueue", "content": "ok!"},
        {"type": "queue-operation", "operation": "dequeue"},
        _record(1, "user", "ok!"),
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    assert [(e["kind"], e["html"]) for e in entries(client)] == [("user", "<p>ok!</p>")]


@pytest.mark.parametrize("with_dequeue", [True, False])
def test_ordinary_user_settles_matching_queue_without_consuming_hidden_front(
    client: TestClient, home: Path, with_dequeue: bool
) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    records = [
        {
            "type": "queue-operation",
            "operation": "enqueue",
            "content": "<task-notification>pending</task-notification>",
        },
        {"type": "queue-operation", "operation": "enqueue", "content": "ok!"},
        *([{"type": "queue-operation", "operation": "dequeue"}] if with_dequeue else []),
        _record(1, "user", "ok!"),
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    assert [(e["kind"], e["html"]) for e in entries(client)] == [("user", "<p>ok!</p>")]


@pytest.mark.parametrize("split_delivery", [False, True])
def test_dequeue_targets_following_user_across_read_boundaries(
    tmp_path: Path, split_delivery: bool
) -> None:
    path = tmp_path / "session.jsonl"
    records = [
        {"type": "queue-operation", "operation": "enqueue", "content": "still pending"},
        {"type": "queue-operation", "operation": "enqueue", "content": "delivered"},
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    source = ClaudeSource()
    result = source.read_from(path, 0)
    visible = {entry.id: entry.text for entry in result.entries}
    batches = [
        [{"type": "queue-operation", "operation": "dequeue"}],
        [_record(1, "user", "delivered")],
    ]
    if not split_delivery:
        batches = [batches[0] + batches[1]]
    for batch in batches:
        with path.open("a") as stream:
            stream.write("".join(json.dumps(r) + "\n" for r in batch))
        result = source.read_from(path, result.offset)
        for entry in result.entries:
            if entry.kind == "queued":
                if entry.removed:
                    visible.pop(entry.id, None)
                else:
                    visible[entry.id] = entry.text
    assert list(visible.values()) == ["still pending"]
    whole = ClaudeSource().read_from(path, 0)
    assert [entry.text for entry in whole.entries if entry.kind == "queued"] == ["still pending"]


@pytest.mark.parametrize("first", ["attachment", "remove"])
def test_peer_absorption_preserves_identical_human_queue(
    client: TestClient, home: Path, first: str
) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    attachment = {
        "type": "attachment",
        "attachment": {
            "type": "queued_command",
            "commandMode": "prompt",
            "origin": {"kind": "peer", "agentId": "peer-1"},
            "prompt": "same",
            "source_uuid": "peer-command",
        },
    }
    removal = {
        "type": "queue-operation",
        "operation": "remove",
        "content": "same",
        "commandUuid": "peer-command",
        "reason": "absorbed_mid_turn",
    }
    events = [attachment, removal] if first == "attachment" else [removal, attachment]
    records = [
        {"type": "queue-operation", "operation": "enqueue", "content": "same"},
        {"type": "queue-operation", "operation": "enqueue", "content": "same"},
        events[0],
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    assert [(e["kind"], e["html"]) for e in entries(client)] == [("queued", "<p>same</p>")]
    with path.open("a") as stream:
        stream.write(json.dumps(events[1]) + "\n")
    result = entries(client)
    assert [(e["kind"], e["html"]) for e in result] == [("queued", "<p>same</p>")]
    with path.open("a") as stream:
        stream.write(json.dumps({"type": "queue-operation", "operation": "dequeue"}) + "\n")
    assert entries(client) == []


def test_incremental_queue_snapshot_does_not_follow_replaced_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "session.jsonl"
    original = (
        json.dumps({"type": "queue-operation", "operation": "enqueue", "content": "safe"}) + "\n"
    )
    path.write_text(original)
    offset = len(original.encode())
    with path.open("a") as stream:
        stream.write(json.dumps({"type": "queue-operation", "operation": "dequeue"}) + "\n")
    secret = tmp_path / "secret"
    secret.write_text(
        json.dumps({"type": "queue-operation", "operation": "enqueue", "content": "secret"}) + "\n"
    )
    real_open = os.open

    def swap_after_open(name: object, flags: int, *args: object, **kwargs: object) -> int:
        fd = real_open(name, flags, *args, **kwargs)
        if name == path:
            path.unlink()
            path.symlink_to(secret)
        return fd

    monkeypatch.setattr(os, "open", swap_after_open)
    result = ClaudeSource().read_from(path, offset)
    assert [(entry.text, entry.removed) for entry in result.entries] == [("safe", True)]


def test_ordinary_incremental_append_does_not_read_queue_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "session.jsonl"
    path.write_text(
        json.dumps({"type": "queue-operation", "operation": "enqueue", "content": "pending"}) + "\n"
    )
    offset = path.stat().st_size
    appended = (
        json.dumps(_record(1, "assistant", [{"type": "text", "text": "working"}])) + "\n"
    ).encode()
    with path.open("ab") as stream:
        stream.write(appended)
    real_read = os.read
    read_sizes: list[int] = []

    def tracked_read(fd: int, size: int) -> bytes:
        data = real_read(fd, size)
        read_sizes.append(len(data))
        return data

    monkeypatch.setattr(os, "read", tracked_read)
    result = ClaudeSource().read_from(path, offset)
    assert sum(read_sizes) == len(appended)
    assert len(result.entries) == 1
    assert isinstance(result.entries[0], AssistantText)


def test_incremental_queue_reads_only_appended_bytes_after_warmup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "session.jsonl"
    path.write_text(
        json.dumps({"type": "queue-operation", "operation": "enqueue", "content": "first"}) + "\n"
    )
    source = ClaudeSource()
    initial = source.read_from(path, 0)
    with path.open("a") as stream:
        stream.write(
            json.dumps({"type": "queue-operation", "operation": "enqueue", "content": "second"})
            + "\n"
        )
    warm = source.read_from(path, initial.offset)
    appended = (
        json.dumps(
            {
                "type": "queue-operation",
                "operation": "remove",
                "content": "first",
                "reason": "cancelled",
            }
        )
        + "\n"
    ).encode()
    with path.open("ab") as stream:
        stream.write(appended)
    real_read = os.read
    read_sizes: list[int] = []

    def tracked_read(fd: int, size: int) -> bytes:
        data = real_read(fd, size)
        read_sizes.append(len(data))
        return data

    monkeypatch.setattr(os, "read", tracked_read)
    result = source.read_from(path, warm.offset)
    assert sum(read_sizes) == len(appended)
    assert [(entry.text, entry.removed) for entry in result.entries] == [
        ("first", True),
        ("second", False),
    ]


def test_queue_removal_and_internal_fifo(client: TestClient, home: Path) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    records = [
        {
            "type": "queue-operation",
            "operation": "enqueue",
            "content": "<task-notification>done</task-notification>",
        },
        {
            "type": "queue-operation",
            "operation": "enqueue",
            "content": "<agent-message>peer</agent-message>",
        },
        {
            "type": "queue-operation",
            "operation": "enqueue",
            "content": "<agent-message>private</agent-message>",
        },
        {"type": "queue-operation", "operation": "enqueue", "content": "cancel me"},
        {"type": "unknown", "content": "ignored"},
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    assert [e["html"] for e in entries(client)] == ["<p>cancel me</p>"]
    with path.open("a") as stream:
        stream.write(json.dumps({"type": "queue-operation", "operation": "dequeue"}) + "\n")
        stream.write(
            json.dumps(
                {
                    "type": "queue-operation",
                    "operation": "remove",
                    "content": "cancel me",
                    "reason": "cancelled",
                }
            )
            + "\n"
        )
        stream.write('{"type": "queue-operation"')
    assert entries(client) == []


def test_human_turn_fallback_rejects_explicit_peer(client: TestClient, home: Path) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"

    def attachment(prompt: str, **extra: object) -> dict[str, object]:
        return {
            "type": "attachment",
            "attachment": {
                "type": "queued_command",
                "commandMode": "prompt",
                "humanTurn": True,
                "prompt": prompt,
                **extra,
            },
        }

    path.write_text(
        "".join(
            json.dumps(r) + "\n"
            for r in [attachment("human"), attachment("peer", origin={"kind": "peer"})]
        )
    )
    assert [e["html"] for e in entries(client)] == ["<p>human</p>"]


def test_question_markdown_payload_is_rendered_safely(client: TestClient) -> None:
    response = client.post(
        "/api/questions/render",
        json={
            "questions": [
                {
                    "title": "Pick `one`",
                    "body": (
                        "**Bold**\n\n- item\n\n```\ncode\n```\n\n"
                        "<script>x</script> [bad](javascript:alert(1))"
                    ),
                    "options": ["Use `code`", "- not a list"],
                }
            ]
        },
    )
    assert response.status_code == 200
    question = response.json()["questions"][0]
    assert "<code>one</code>" in question["title_html"]
    assert "<strong>Bold</strong>" in question["body_html"]
    assert "<ul>" in question["body_html"] and "<pre>" in question["body_html"]
    assert (
        "<script>" not in question["body_html"] and 'href="javascript:' not in question["body_html"]
    )
    assert "<code>code</code>" in question["option_html"][0]
    assert "<ul>" not in question["option_html"][1]


def test_question_inline_markdown_never_emits_block_or_image_tags(client: TestClient) -> None:
    response = client.post(
        "/api/questions/render",
        json={
            "questions": [
                {
                    "title": "# heading",
                    "body": "",
                    "options": [
                        "* list",
                        "```\ncode\n```",
                        "![image](https://example.com/a.png)",
                        "<script>x</script> [bad](javascript:alert(1))",
                        "**bold** `code`",
                    ],
                }
            ]
        },
    )
    assert response.status_code == 200
    result = response.json()["questions"][0]
    for value in [result["title_html"], *result["option_html"]]:
        assert not re.search(r"<(?:h[1-6]|ul|li|pre|div|p|img|script)\b", value)
        assert 'href="javascript:' not in value
    assert "# heading" in result["title_html"]
    assert "```" in result["option_html"][1]
    assert "<a" not in result["option_html"][2]
    assert "<strong>bold</strong>" in result["option_html"][4]
    assert "<code>code</code>" in result["option_html"][4]


def test_question_title_links_render_as_text_inside_the_title_button(
    client: TestClient,
) -> None:
    # The title is drawn inside a button; a link there is invalid and would
    # fire both the link and the button.
    response = client.post(
        "/api/questions/render",
        json={
            "questions": [
                {
                    "title": "See [docs](https://example.com/d) and **this**",
                    "body": "[docs](https://example.com/d)",
                    "options": ["[docs](https://example.com/d)"],
                }
            ]
        },
    )
    question = response.json()["questions"][0]
    assert "<a" not in question["title_html"]
    assert "docs" in question["title_html"] and "<strong>this</strong>" in question["title_html"]
    assert 'href="https://example.com/d"' in question["body_html"]
    assert 'href="https://example.com/d"' in question["option_html"][0]


@pytest.mark.parametrize(
    "payload",
    [
        {"questions": [{"title": "x" * 4097, "body": "", "options": []}]},
        {"questions": [{"title": "x", "body": "x" * 65537, "options": []}]},
        {"questions": [{"title": "x", "body": "", "options": ["x" * 4097]}]},
        {"questions": [{"title": "x", "body": "", "options": ["x"] * 27}]},
        {"questions": [{"title": "x", "body": "", "options": []}] * 101},
    ],
)
def test_question_markdown_rejects_oversized_payloads(client: TestClient, payload: object) -> None:
    assert client.post("/api/questions/render", json=payload).status_code == 422


def test_user_prompt_html_is_escaped_and_markdown_rendered(client: TestClient) -> None:
    first = of_kind(client, "user")[0]
    html = str(first["html"])
    assert "<script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<strong>login</strong>" in html
    assert first["meta"] is False


def test_assistant_answer_renders_markdown_structures_with_its_model(client: TestClient) -> None:
    answer = of_kind(client, "assistant")[0]
    html = str(answer["html"])
    assert answer["model"] == "claude-opus-5-5"
    assert answer["text"] == ANSWER
    assert "<h2>Plan</h2>" in html
    assert re.search(r"<ul>\s*<li>first", html)
    assert "<table>" in html and "<td>a</td>" in html
    # Fenced code is highlighted with classes, not inline styles.
    assert '<div class="highlight">' in html
    assert 'class="k">def</span>' in html
    assert "style=" not in html


def test_raw_html_in_an_answer_is_escaped(client: TestClient) -> None:
    html = str(of_kind(client, "assistant")[0]["html"])
    assert "<img" not in html and "<b>" not in html
    assert "&lt;img src=x onerror=" in html
    assert "first &lt;b&gt;step&lt;/b&gt;" in html
    assert "&lt;tag&gt;" in html  # inside the code block too


def test_unsafe_link_schemes_lose_their_url(client: TestClient) -> None:
    html = str(of_kind(client, "assistant")[0]["html"]).lower()
    assert "javascript:" not in html
    assert "data:" not in html
    good = re.search(r'<a href="https://example.com/page"[^>]*>good</a>', html)
    assert good and 'target="_blank"' in good.group(0) and "noopener" in good.group(0)
    assert "<a>bad</a>" in html


def test_long_paste_is_complete_on_transcript_endpoint(client: TestClient, home: Path) -> None:
    lines = "\n".join(f"line {i}" for i in range(100))
    record = _record(1, "user", f'<pasted_content id="ab12">\n{lines}\n</pasted_content id="ab12">')
    transcript = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    transcript.write_text(json.dumps(record) + "\n")
    [body] = of_kind(client, "user")[0]["pasted"]
    assert "line 99" in body
    assert "80 more lines" not in body


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_bare_url_in_an_answer_is_a_safe_link(client: TestClient, home: Path, scheme: str) -> None:
    url = f"{scheme}://example.com/artifact/view?one=1&two=2"
    record = _record(1, "assistant", [{"type": "text", "text": f"See {url} for details."}])
    transcript = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    transcript.write_text(json.dumps(record) + "\n")

    html = str(of_kind(client, "assistant")[0]["html"])

    escaped = f"{scheme}://example.com/artifact/view?one=1&amp;two=2"
    assert (
        f'<a href="{escaped}" rel="noopener noreferrer nofollow" target="_blank">{escaped}</a>'
    ) in html


@pytest.mark.timeout(scaled(3))
@pytest.mark.parametrize(
    "fragment", [" https://example.com", "(https://example.com ", " **see https://example.com**"]
)
def test_bare_urls_after_long_prose_render_without_stalling(fragment: str) -> None:
    text = "a" * 16000 + fragment * 200
    entry = AssistantText(id="answer", timestamp=None, text=text, model=None)

    rendered = render_entries([entry], RenderCache())[0]

    assert isinstance(rendered, RenderedAssistant)
    assert rendered.html.count('href="https://example.com"') == 200


@pytest.mark.parametrize("punctuation", [".", ",", ")", ":", ";", "!", "?", "'", ").", "]", "}"])
def test_bare_url_excludes_sentence_punctuation(punctuation: str) -> None:
    url = "https://example.com/wiki/An_(example_(nested))"
    entry = AssistantText(id="answer", timestamp=None, text=f"See {url}{punctuation}", model=None)

    rendered = render_entries([entry], RenderCache())[0]
    assert isinstance(rendered, RenderedAssistant)
    html = rendered.html

    assert f'href="{url}"' in html
    assert f">{url}</a>{punctuation}" in html


@pytest.mark.parametrize(
    "text, expected",
    [
        ("`https://example.com/code`", "<code>https://example.com/code</code>"),
        ("```\nhttps://example.com/code\n```", "https://example.com/code"),
        ("    https://example.com/code", "https://example.com/code"),
        (
            "[https://example.com/label](https://example.com/target)",
            'href="https://example.com/target"',
        ),
        ("<https://example.com/autolink>", 'href="https://example.com/autolink"'),
        ("javascript:alert(1) data:text/html,hello", "javascript:alert(1) data:text/html,hello"),
        ("javascript:(https://example.com/code)", "javascript:(https://example.com/code)"),
    ],
)
def test_linkification_preserves_code_links_and_disallowed_schemes(
    text: str, expected: str
) -> None:
    entry = AssistantText(
        id="answer", timestamp=None, text=f"{text}\n\nhttps://example.com/plain", model=None
    )

    rendered = render_entries([entry], RenderCache())[0]
    assert isinstance(rendered, RenderedAssistant)
    html = rendered.html

    assert expected in html
    assert 'href="https://example.com/plain"' in html
    assert 'href="https://example.com/code"' not in html
    assert 'href="https://example.com/label"' not in html
    assert 'href="javascript:' not in html and 'href="data:' not in html
    assert html.count("<a ") == (2 if "target" in expected or "autolink" in expected else 1)
    if text.startswith(("```", "    ")):
        assert "<pre>" in html and "<code>" in html


@pytest.mark.parametrize(
    "marker, tag", [("**", "strong"), ("__", "strong"), ("*", "em"), ("_", "em")]
)
@pytest.mark.parametrize("prefix, punctuation", [("", ""), ("see ", ""), ("", ".")])
def test_bare_url_keeps_surrounding_markdown_emphasis(
    marker: str, tag: str, prefix: str, punctuation: str
) -> None:
    entry = AssistantText(
        id="answer",
        timestamp=None,
        text=f"{marker}{prefix}https://example.com/bold{marker}{punctuation}",
        model=None,
    )

    rendered = render_entries([entry], RenderCache())[0]
    assert isinstance(rendered, RenderedAssistant)
    assert f'<{tag}>{prefix}<a href="https://example.com/bold"' in rendered.html
    assert f">https://example.com/bold</a></{tag}>{punctuation}" in rendered.html


@pytest.mark.parametrize("prose", ["foo_bar", "(word_)", "*closed*", "**closed**"])
@pytest.mark.parametrize("suffix", ["_", "*", "**"])
def test_bare_url_keeps_literal_marker_suffix_after_unrelated_prose(
    prose: str, suffix: str
) -> None:
    url = f"https://a.com/path{suffix}"
    entry = AssistantText(id="answer", timestamp=None, text=f"{prose} {url}", model=None)

    rendered = render_entries([entry], RenderCache())[0]

    assert isinstance(rendered, RenderedAssistant)
    assert f'href="{url}"' in rendered.html
    assert f">{url}</a>" in rendered.html


def test_bare_url_keeps_nested_markdown_emphasis() -> None:
    entry = AssistantText(
        id="answer", timestamp=None, text="**bold *see https://a.com***", model=None
    )

    rendered = render_entries([entry], RenderCache())[0]

    assert isinstance(rendered, RenderedAssistant)
    assert '<strong>bold <em>see <a href="https://a.com"' in rendered.html
    assert ">https://a.com</a></em></strong>" in rendered.html


@pytest.mark.parametrize(
    "text",
    [
        "https://[broken",
        "javascript:https://example.com",
        "data:text/html,https://example.com",
        "javascript:(https://example.com)",
        "data:text/html,(https://example.com)",
        "vbscript:(https://example.com)",
    ],
)
def test_invalid_or_disallowed_url_text_cannot_break_an_answer(text: str) -> None:
    entry = AssistantText(
        id="answer", timestamp=None, text=f"{text}\n\nhttps://example.com/safe", model=None
    )

    rendered = render_entries([entry], RenderCache())[0]
    assert isinstance(rendered, RenderedAssistant)
    assert text in rendered.html
    assert rendered.html.count("href=") == 1
    assert 'href="https://example.com/safe"' in rendered.html


def test_last_answer_has_its_own_model(client: TestClient) -> None:
    assert [a["model"] for a in of_kind(client, "assistant")] == [
        "claude-opus-5-5",
        "claude-sonnet-5",
    ]


def test_tool_call_has_a_summary_and_escaped_highlighted_input(client: TestClient) -> None:
    call = of_kind(client, "tool_call")[0]
    assert call["name"] == "Bash"
    assert call["call_id"] == "toolu_bash"
    assert "Say hi" in str(call["summary"]) or "echo" in str(call["summary"])
    assert "input_html" not in call
    html = client.get(f"{URL}/entries/{call['id']}").json()["html"]
    assert "<b>" not in html
    assert "&lt;b&gt;hi&lt;/b&gt;" in html
    assert 'class="highlight"' in html and "style=" not in html


def test_tool_result_is_escaped_and_linked_to_its_call(client: TestClient) -> None:
    result = of_kind(client, "tool_result")[0]
    assert result["call_id"] == "toolu_bash"
    html = str(result["html"])
    assert "<script>" not in html
    assert "&lt;script&gt;steal()&lt;/script&gt;" in html
    assert result["truncated"] is False and result["is_error"] is False


def test_thinking_is_rendered_and_escaped(client: TestClient) -> None:
    thought = of_kind(client, "thinking")[0]
    html = client.get(f"{URL}/entries/{thought['id']}").json()["html"]
    assert "&lt;i&gt;auth&lt;/i&gt;" in html
    assert thought["model"] == "claude-opus-5-5"


def test_an_agent_wrapper_prompt_is_meta_and_shown_verbatim(client: TestClient) -> None:
    wrapper = of_kind(client, "user")[1]
    assert wrapper["meta"] is True
    html = str(wrapper["html"])
    assert "<command-name>" not in html
    assert "&lt;command-name&gt;/clear&lt;/command-name&gt;" in html


@pytest.mark.parametrize(
    "text",
    [
        "<command-name>/model</command-name> <command-message>model</command-message>",
        "<local-command-caveat>Local only</local-command-caveat>",
        "<local-command-stdout>Model changed</local-command-stdout>",
        "  <system-reminder>Injected\ncontext</system-reminder>",
        "<bash-stdout>/work/repo</bash-stdout>",
        "<bash-stderr>No such file</bash-stderr>",
        "<user-prompt-submit-hook>Hook context</user-prompt-submit-hook>",
        "<local-command-stderr>Command failed</local-command-stderr>",
        "<command-extra>Command context</command-extra>",
        '<teammate-message teammate_id="reviewer">Review finished</teammate-message>',
        "<ide_selection>Selected code</ide_selection>",
        '<terminal name="build">Build output</terminal>',
        '<coordinator-task nonce="abc">Task context</coordinator-task>',
        "<task_notification>Monitor event</task_notification>",
        "<webhook-payload>Event context</webhook-payload>",
    ],
)
def test_agent_preambles_are_meta_in_the_rendered_transcript(
    client: TestClient, home: Path, text: str
) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    path.write_text(json.dumps(_record(1, "user", text)) + "\n")

    (entry,) = of_kind(client, "user")

    assert entry["meta"] is True
    assert '<pre class="meta">' in str(entry["html"])
    assert "&lt;" in str(entry["html"])


@pytest.mark.parametrize("wrapper", ["task-notification", "bash-input"])
def test_injected_user_records_are_meta_and_cannot_supply_session_titles(
    client: TestClient, home: Path, wrapper: str
) -> None:
    if wrapper == "task-notification":
        corpus = (
            Path(__file__).parent
            / "fixtures/transcripts/claude-corpus/projects/-work-toy"
            / "00000003-0000-4000-8000-000000000003.jsonl"
        )
        record = json.loads(corpus.read_text().splitlines()[6])
    else:
        record = _record(1, "user", "<bash-input>pwd</bash-input>")
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    path.write_text(
        json.dumps(record) + "\n" + json.dumps(_record(2, "user", "Fix the title")) + "\n"
    )

    response = client.get(URL, params={"meta": "shown"})

    assert response.status_code == 200
    body = response.json()
    assert (body["entries"][0]["meta"], body["title"]) == (True, "Fix the title")


def _compacted_session(home: Path) -> None:
    """A recorded compaction summary followed by a typed prompt."""
    corpus = (
        Path(__file__).parent
        / "fixtures/transcripts/claude-corpus/projects/-work-toy"
        / "00000001-0000-4000-8000-000000000001.jsonl"
    )
    (summary,) = [
        record
        for line in corpus.read_text().splitlines()
        if (record := json.loads(line)).get("isCompactSummary") is True
    ]
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    path.write_text(
        json.dumps(summary) + "\n" + json.dumps(_record(2, "user", "Fix the title")) + "\n"
    )


def test_a_compaction_summary_cannot_be_fetched_through_the_entries_endpoint(
    client: TestClient, home: Path
) -> None:
    _compacted_session(home)
    summary_id = f"{_compaction_summary()['uuid']}:0"

    res = client.get(f"{URL}/entries/{summary_id}")

    assert res.status_code == 404


@pytest.mark.parametrize("mode", ["hidden", "collapsed", "shown"])
def test_a_compaction_summary_cannot_supply_the_session_title(
    client: TestClient, home: Path, mode: str
) -> None:
    _compacted_session(home)

    body = client.get(URL, params={"meta": mode}).json()

    assert body["title"] == "Fix the title"
    (typed,) = body["entries"]
    assert typed["meta"] is False
    assert "Fix the title" in typed["html"]


@pytest.mark.parametrize(
    "notice", ["[Request interrupted by user]", "[Request interrupted by user for tool use]"]
)
def test_an_interruption_notice_is_meta_and_cannot_supply_the_session_title(
    client: TestClient, home: Path, notice: str
) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    path.write_text(
        json.dumps(_record(1, "user", [{"type": "text", "text": notice}]))
        + "\n"
        + json.dumps(_record(2, "user", "Fix the title"))
        + "\n"
    )

    body = client.get(URL, params={"meta": "shown"}).json()

    assert body["title"] == "Fix the title"
    interrupted, typed = body["entries"]
    assert interrupted["meta"] is True
    assert "Request interrupted by user" in interrupted["html"]
    assert typed["meta"] is False


def test_a_typed_prompt_resembling_an_interruption_notice_stays_a_prompt(
    client: TestClient, home: Path
) -> None:
    """Only Claude Code's bracketed notice is context, not the same words typed."""
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    path.write_text(json.dumps(_record(1, "user", "Request interrupted by user")) + "\n")

    body = client.get(URL).json()

    assert body["title"] == "Request interrupted by user"
    (typed,) = body["entries"]
    assert typed["meta"] is False


@pytest.mark.parametrize(
    "context",
    ["Injected context", "Injected <system-reminder>nested</system-reminder> context"],
)
def test_a_mixed_user_record_separates_injected_context_from_the_typed_prompt(
    client: TestClient, home: Path, context: str
) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    path.write_text(
        json.dumps(
            _record(1, "user", f"<system-reminder>{context}</system-reminder>\nFix **titles**")
        )
        + "\n"
        + json.dumps(_record(2, "user", "A later prompt"))
        + "\n"
    )

    body = client.get(URL, params={"meta": "shown"}).json()

    assert body["title"] == "Fix **titles**"
    injected, typed, later = body["entries"]
    assert injected["meta"] is True
    assert "Injected" in injected["html"] and "Fix" not in injected["html"]
    assert typed["meta"] is False
    assert typed["html"] == "<p>Fix <strong>titles</strong></p>"
    assert len({injected["id"], typed["id"], later["id"]}) == 3


def test_an_unknown_xml_tag_stays_typed_text_in_both_title_and_transcript(
    client: TestClient, home: Path
) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    path.write_text(json.dumps(_record(1, "user", "<example>broken</example>")) + "\n")

    body = client.get(URL).json()

    assert body["title"] == "<example>broken</example>"
    (entry,) = body["entries"]
    assert entry["meta"] is False
    assert "&lt;example&gt;broken&lt;/example&gt;" in entry["html"]


def _meta_session(client: TestClient, home: Path) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    lines = [
        _record(1, "user", "<task-notification>Job done</task-notification>"),
        _record(
            2,
            "user",
            "<command-name>/model</command-name><command-args>opus</command-args>"
            "<command-message>model</command-message>",
        ),
        _record(3, "user", "<system-reminder>Be brief</system-reminder>\nFix **titles**"),
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in lines))


def _summary(client: TestClient, mode: str | None) -> list[tuple[object, ...]]:
    res = client.get(URL, params={"meta": mode} if mode else None)
    assert res.status_code == 200, res.text
    return [
        (e["meta"], e["label"], e["html"] != "", e["expandable"]) for e in res.json()["entries"]
    ]


def test_agent_context_is_hidden_by_default_but_slash_commands_keep_a_label(
    client: TestClient, home: Path
) -> None:
    _meta_session(client, home)
    rows = _summary(client, None)
    assert rows == [
        (True, "Command: /model opus", False, False),
        (False, None, True, False),
    ]
    assert rows == _summary(client, "hidden")
    assert "Job done" not in client.get(URL).text and "Be brief" not in client.get(URL).text


def test_collapsed_agent_context_sends_labels_without_content(
    client: TestClient, home: Path
) -> None:
    _meta_session(client, home)
    assert _summary(client, "collapsed") == [
        (True, "Task notification", False, True),
        (True, "Command: /model opus", False, True),
        (True, "System reminder", False, True),
        (False, None, True, False),
    ]
    text = client.get(URL, params={"meta": "collapsed"}).text
    assert "Job done" not in text and "Be brief" not in text


def test_shown_agent_context_sends_labels_and_content(client: TestClient, home: Path) -> None:
    _meta_session(client, home)
    assert _summary(client, "shown") == [
        (True, "Task notification", True, False),
        (True, "Command: /model opus", True, False),
        (True, "System reminder", True, False),
        (False, None, True, False),
    ]


def test_an_unknown_agent_context_mode_is_rejected(client: TestClient) -> None:
    assert client.get(URL, params={"meta": "bogus"}).status_code == 422


def test_a_withheld_meta_record_is_fetched_on_expand(client: TestClient, home: Path) -> None:
    _meta_session(client, home)
    first = client.get(URL, params={"meta": "collapsed"}).json()["entries"][0]
    res = client.get(f"{URL}/entries/{first['id']}")
    assert res.status_code == 200
    assert res.json()["id"] == first["id"]
    assert "Job done" in res.json()["html"]
    mixed = client.get(URL, params={"meta": "collapsed"}).json()["entries"][2]
    assert mixed["id"].endswith(":meta")
    assert "Be brief" in client.get(f"{URL}/entries/{mixed['id']}").json()["html"]


def test_entry_content_is_404_for_a_typed_prompt_or_unknown_id(
    client: TestClient, home: Path
) -> None:
    _meta_session(client, home)
    typed = client.get(URL, params={"meta": "shown"}).json()["entries"][-1]
    assert client.get(f"{URL}/entries/{typed['id']}").status_code == 404
    assert client.get(f"{URL}/entries/nope").status_code == 404


def test_a_subagent_is_referenced_as_data(client: TestClient) -> None:
    ref = of_kind(client, "subagent")[0]
    assert ref["agent_id"] == AGENT_ID
    assert ref["call_id"] == "toolu_agent"
    assert ref["agent_type"] == "general-purpose"


def test_entries_keep_transcript_order_and_session_meta(client: TestClient) -> None:
    body = client.get(URL).json()
    assert body["session_id"] == SESSION
    assert body["agent"] == "claude"
    assert body["title"]
    assert body["models"] == ["claude-opus-5-5", "claude-sonnet-5"]
    assert body["last_activity"].startswith("2026-11-02T10:00:08")
    kinds = [e["kind"] for e in body["entries"]]
    assert kinds == [
        "user",
        "thinking",
        "assistant",
        "tool_call",
        "tool_result",
        "user",
        "tool_call",
        "tool_result",
        "subagent",
        "assistant",
    ]
    assert len({e["id"] for e in body["entries"]}) == len(kinds)


@pytest.mark.parametrize(
    "url",
    [
        f"/api/repos/secret/sessions/claude/{SESSION}",  # excluded repo
        f"/api/repos/nope/sessions/claude/{SESSION}",  # unknown repo
        f"/api/repos/alpha/sessions/codex/{SESSION}",  # agent not in the repo
        f"/api/repos/alpha/sessions/base/{SESSION}",  # a module, not a source
        "/api/repos/alpha/sessions/claude/44444444-4444-4444-8444-444444444444",
        "/api/repos/alpha/sessions/claude/-work-repo",
    ],
)
def test_unknown_or_hidden_sessions_give_the_same_404(client: TestClient, url: str) -> None:
    res = client.get(url)
    assert res.status_code == 404
    assert res.json() == {"detail": "Unknown session"}


def test_a_traversal_attempt_is_not_found(client: TestClient) -> None:
    res = client.get("/api/repos/alpha/sessions/claude/..%2F..%2Fetc%2Fpasswd")
    assert res.status_code == 404


def test_an_excluded_repo_is_never_resolved(client: TestClient, homes: Homes) -> None:
    client.get(f"/api/repos/secret/sessions/claude/{SESSION}")
    assert "secret" not in homes.calls


def test_requires_login(client: TestClient) -> None:
    client.headers.pop("Authorization")
    assert client.get(URL).status_code == 401


def test_render_cache_reuses_html_and_stays_bounded() -> None:
    from jailbee.web.transcript_render import RenderCache

    calls: list[str] = []

    def render(text: str) -> str:
        calls.append(text)
        return f"<p>{text}</p>"

    cache = RenderCache(limit=2)
    assert cache.get("a", "one", render) == "<p>one</p>"
    assert cache.get("a", "one", render) == "<p>one</p>"
    assert calls == ["one"]
    cache.get("a", "changed", render)  # same id, new text: rendered again
    cache.get("b", "two", render)
    assert len(cache) == 2
    cache.get("a", "one", render)  # evicted as least recently used
    assert calls == ["one", "changed", "two", "one"]


def test_file_source_tokens_have_styles() -> None:
    from jailbee.web.file_content import render_file
    from jailbee.web.highlight import stylesheet

    css = stylesheet()
    for path, content, token in (
        ("app.vue", b"<template><div id='app'></div></template>", "nt"),
        ("app.py", b"def main():\n    return 42\n", "k"),
        ("app.ts", b"const answer = 42;\n", "kd"),
    ):
        rendered = render_file(path, content, "c")
        assert f'class="{token}"' in "".join(rendered["lines"])
        assert f".highlight .{token} {{ color:" in css


def test_committed_highlight_stylesheet_is_current() -> None:
    from jailbee.web.highlight import stylesheet

    committed = Path(__file__).parents[1] / "frontend" / "src" / "styles" / "highlight.css"
    assert committed.read_text() == stylesheet(), (
        "regenerate: uv run python -m jailbee.web.highlight > frontend/src/styles/highlight.css"
    )


def test_highlight_stylesheet_uses_scoped_design_tokens() -> None:
    from jailbee.web.highlight import highlight_json, stylesheet

    html = highlight_json('{"enabled": true, "count": 42, "name": "JailBee"}')
    css = stylesheet()
    for name, role in (
        ("nt", "primary"),
        ("kc", "primary"),
        ("mi", "phase-job"),
        ("s2", "phase-autostart"),
        ("c", "on-surface-variant"),
    ):
        assert f".highlight .{name} {{ color: var(--md-{role});" in css
        if name != "c":
            assert f'class="{name}"' in html
    assert ":root" not in css  # a gallery/theme scope inherits its own colours
    assert "#" not in css
    assert ".highlight .err { color: inherit; background: none; border: none; }" in css


CORPUS = Path(__file__).parent / "fixtures/transcripts/claude-corpus"


def test_no_corpus_user_record_starting_with_a_tag_renders_as_a_typed_prompt() -> None:
    """Guard over every recorded session and subagent: Claude Code's own XML-like
    user records are meta (or split), never typed prompts or session titles.

    The recorder's scripted prompts (corpus.json) never start with ``<``.
    """
    scripted = [
        p
        for s in json.loads((CORPUS / "corpus.json").read_text())["sessions"]
        for p in s["prompts"]
    ]
    assert scripted and not any(p.lstrip().startswith("<") for p in scripted)
    source = ClaudeSource()
    transcripts = sorted((CORPUS / "projects").rglob("*.jsonl"))
    assert any("subagents" in p.parts for p in transcripts)
    tagged = 0
    for path in transcripts:
        for entry in source.read(path).entries:
            if not (isinstance(entry, UserMessage) and re.match(r"\s*<[a-z]", entry.text)):
                continue
            tagged += 1
            first = render_entries([entry], RenderCache())[0]
            assert isinstance(first, RenderedUser) and first.meta, (path.name, entry.text[:80])
    assert tagged
    sessions = source.list_sessions(CORPUS)
    assert sessions
    assert not [s.title for s in sessions if s.title.startswith("<")]


# ---- agent context: review rework (ticket 33) --------------------------------

REMINDER = "<system-reminder>\nWarning: the file is shorter than the offset.\n</system-reminder>"


def _write(home: Path, *records: dict[str, object]) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


def _reminder_session(home: Path, output: str = "line one\nline two") -> None:
    _write(
        home,
        _record(
            1,
            "assistant",
            [{"type": "tool_use", "id": "toolu_read", "name": "Read", "input": {"file_path": "x"}}],
        ),
        _record(
            2,
            "user",
            [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_read",
                    "content": output + "\n\n" + REMINDER,
                }
            ],
        ),
    )


def _kinds(client: TestClient, mode: str) -> list[dict[str, object]]:
    res = client.get(URL, params={"meta": mode})
    assert res.status_code == 200, res.text
    got: list[dict[str, object]] = res.json()["entries"]
    return got


def test_a_reminder_inside_a_tool_result_is_hidden_by_default(
    client: TestClient, home: Path
) -> None:
    _reminder_session(home)
    res = client.get(URL)
    assert "shorter than the offset" not in res.text
    (result,) = [e for e in res.json()["entries"] if e["kind"] == "tool_result"]
    assert result["html"] == '<pre class="tool-output">line one\nline two</pre>'
    assert [e["kind"] for e in res.json()["entries"]] == ["tool_call", "tool_result"]


def test_a_collapsed_tool_result_reminder_is_a_label_fetched_on_expand(
    client: TestClient, home: Path
) -> None:
    _reminder_session(home)
    entries = _kinds(client, "collapsed")
    result, reminder = entries[1], entries[2]
    assert result["html"] == '<pre class="tool-output">line one\nline two</pre>'
    assert reminder["kind"] == "user"
    assert (reminder["meta"], reminder["label"], reminder["html"], reminder["expandable"]) == (
        True,
        "System reminder",
        "",
        True,
    )
    assert reminder["id"] == f"{result['id']}:meta"
    body = client.get(f"{URL}/entries/{reminder['id']}").json()
    assert "shorter than the offset" in body["html"]
    assert "line one" not in body["html"]


def test_a_hidden_reminder_only_tool_result_says_why_it_is_empty(
    client: TestClient, home: Path
) -> None:
    _reminder_session(home, output="")
    (result,) = [e for e in _kinds(client, "hidden") if e["kind"] == "tool_result"]
    assert result["html"] == '<pre class="tool-output">(output was agent context only)</pre>'
    shown = [e for e in _kinds(client, "shown") if e["kind"] == "tool_result"]
    assert shown[0]["html"] == '<pre class="tool-output"></pre>'


def test_a_shown_tool_result_reminder_is_its_own_meta_entry(client: TestClient, home: Path) -> None:
    _reminder_session(home)
    result, reminder = _kinds(client, "shown")[1:]
    assert "shorter than the offset" not in result["html"]
    assert reminder["label"] == "System reminder"
    assert "shorter than the offset" in reminder["html"]


def test_a_reminder_tag_inside_tool_output_stays_output(client: TestClient, home: Path) -> None:
    """A file that merely mentions the tag is the tool's own output, not context."""
    _write(
        home,
        _record(
            1,
            "user",
            [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_x",
                    "content": "<system-reminder>quoted</system-reminder>\nthen more file text",
                }
            ],
        ),
    )
    (result,) = _kinds(client, "hidden")
    assert "quoted" in result["html"] and "more file text" in result["html"]


def test_expanding_an_entry_does_not_render_the_whole_transcript(
    client: TestClient, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _meta_session(client, home)
    ids = [e["id"] for e in _kinds(client, "collapsed") if e.get("expandable")]
    import jailbee.web.routes.repo_routes as routes
    import jailbee.web.transcript_render as render

    def boom(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("the whole transcript was rendered")

    monkeypatch.setattr(render, "render_entries", boom)
    monkeypatch.setattr(routes, "render_entries", boom)
    monkeypatch.setattr(render, "render_entry", boom)
    monkeypatch.setattr(render, "render_markdown", boom)
    monkeypatch.setattr(render, "highlight_json", boom)
    for entry_id in ids:
        assert client.get(f"{URL}/entries/{entry_id}").status_code == 200


SUBAGENT_URL = f"{URL}/subagents/{AGENT_ID}"


def _subagent_session(home: Path) -> None:
    directory = home / "projects" / "-work-repo" / SESSION / "subagents"
    directory.mkdir(parents=True)
    (directory / f"agent-{AGENT_ID}.jsonl").write_text(
        json.dumps(_record(1, "user", "<task-notification>Sub job</task-notification>"))
        + "\n"
        + json.dumps(_record(2, "assistant", [{"type": "text", "text": "ok"}]))
        + "\n"
    )


def test_a_subagent_meta_record_is_fetched_on_expand(client: TestClient, home: Path) -> None:
    _subagent_session(home)
    res = client.get(SUBAGENT_URL, params={"meta": "collapsed"})
    assert res.status_code == 200, res.text
    first = res.json()["entries"][0]
    assert first["expandable"] is True and "Sub job" not in res.text
    body = client.get(f"{SUBAGENT_URL}/entries/{first['id']}")
    assert body.status_code == 200
    assert "Sub job" in body.json()["html"]
    assert client.get(f"{SUBAGENT_URL}/entries/nope").status_code == 404


@pytest.mark.parametrize("base", [URL, SUBAGENT_URL])
def test_entry_content_requires_login(client: TestClient, home: Path, base: str) -> None:
    _subagent_session(home)
    client.headers.pop("Authorization")
    assert client.get(f"{base}/entries/r0000001-0000-4000-8000-000000000000:0").status_code == 401


@pytest.mark.parametrize("base", [URL, SUBAGENT_URL])
def test_entry_content_of_an_excluded_repo_is_404_and_never_resolved(
    client: TestClient, home: Path, homes: Homes, base: str
) -> None:
    _subagent_session(home)
    _write(home, _record(1, "user", "<task-notification>Job done</task-notification>"))
    entry_id = "r0000001-0000-4000-8000-000000000000:0"
    assert client.get(f"{base}/entries/{entry_id}").status_code == 200
    homes.calls.clear()
    res = client.get(f"{base.replace('/alpha/', '/secret/')}/entries/{entry_id}")
    assert res.status_code == 404
    assert res.json() == {"detail": "Unknown session"}
    assert "secret" not in homes.calls


def _compaction_summary() -> dict[str, object]:
    corpus = (
        Path(__file__).parent
        / "fixtures/transcripts/claude-corpus/projects/-work-toy"
        / "00000001-0000-4000-8000-000000000001.jsonl"
    )
    (summary,) = [
        record
        for line in corpus.read_text().splitlines()
        if (record := json.loads(line)).get("isCompactSummary") is True
    ]
    return summary


@pytest.mark.parametrize("mode", ["hidden", "collapsed", "shown"])
def test_a_compaction_summary_is_hidden_in_every_agent_context_setting(
    client: TestClient, home: Path, mode: str
) -> None:
    _write(home, _compaction_summary(), _record(2, "user", "Fix the title"))
    response = client.get(URL, params={"meta": mode})
    assert response.status_code == 200
    assert "being continued" not in response.text
    (typed,) = response.json()["entries"]
    assert typed["meta"] is False
    assert "Fix the title" in typed["html"]


@pytest.mark.parametrize("mode", ["hidden", "collapsed"])
def test_an_interruption_notice_keeps_its_label_line(
    client: TestClient, home: Path, mode: str
) -> None:
    _write(
        home,
        _record(
            1, "user", [{"type": "text", "text": "[Request interrupted by user for tool use]"}]
        ),
        _record(2, "user", "Go on"),
    )
    notice, typed = _kinds(client, mode)
    assert (notice["meta"], notice["label"], notice["html"], notice["expandable"]) == (
        True,
        "Request interrupted by user for tool use",
        "",
        False,
    )
    assert typed["meta"] is False


def test_subagent_transcript_never_advertises_parent_chat(client, home, monkeypatch):
    from jailbee.web.protocol import ChatAvailability

    _subagent_session(home)
    monkeypatch.setattr(
        "jailbee.web.chat.availability",
        lambda *args: ChatAvailability(available=True, code="available", message="Available"),
    )
    assert client.get(URL).json()["chat"]["available"] is True
    chat = client.get(SUBAGENT_URL).json()["chat"]
    assert chat["available"] is False
    assert chat["code"] == "unsupported_agent"
