"""A session opens at its tail: older pages by cursor, details fetched on expand.

Through the REST seam with a realistic multi-record Claude transcript (typed
prompts, thinking, tool use and results, injected context, records the reader
does not know); the home resolver is injected, so no host config is read.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("markdown")

from fastapi.testclient import TestClient

from jailbee.db import get_engine
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.web.app import WebDeps, create_app
from jailbee.web.auth import PinHolder
from tests.web_fakes import FakeClock, FakeSourceFactory, pin_sequence

SESSION = "55555555-5555-4555-8555-555555555555"
URL = f"/api/repos/alpha/sessions/claude/{SESSION}"
TURNS = 6


def _uuid(n: int) -> str:
    return f"p{n:07d}-0000-4000-8000-000000000000"


def _record(n: int, kind: str, content: object, **extra: object) -> dict[str, object]:
    message: dict[str, object] = {"role": kind, "content": content}
    if kind == "assistant":
        message["model"] = "claude-opus-5-5"
        message["id"] = f"msg_{n:05d}"
    return {
        "uuid": _uuid(n),
        "parentUuid": _uuid(n - 1) if n else None,
        "timestamp": f"2026-11-02T10:{n // 60:02d}:{n % 60:02d}.000Z",
        "sessionId": SESSION,
        "cwd": "/work/repo",
        "gitBranch": "main",
        "type": kind,
        "message": message,
        **extra,
    }


def _turn(turn: int) -> list[dict[str, object]]:
    """One prompt and the agent's work on it: 5 entries plus unknown records."""
    n = turn * 10
    prompt = f"Prompt {turn}: fix **part {turn}**"
    if turn == 2:
        # Injected context ahead of the typed text: a separate meta entry.
        prompt = f"<system-reminder>Be brief</system-reminder>\n{prompt}"
    return [
        {"type": "file-history-snapshot", "messageId": _uuid(n), "snapshot": {}},
        _record(n, "user", prompt),
        _record(
            n + 1,
            "assistant",
            [{"type": "thinking", "thinking": f"Think <i>{turn}</i>", "signature": "sig"}],
        ),
        _record(
            n + 2,
            "assistant",
            [
                {
                    "type": "tool_use",
                    "id": f"toolu_{turn}",
                    "name": "Bash",
                    "input": {"command": f"echo '<b>{turn}</b>'", "description": f"Echo {turn}"},
                }
            ],
        ),
        _record(
            n + 3,
            "user",
            [{"type": "tool_result", "tool_use_id": f"toolu_{turn}", "content": f"out {turn}"}],
        ),
        {"type": "system", "subtype": "turn_duration", "durationMs": 12, "uuid": _uuid(n + 4)},
        _record(n + 5, "assistant", [{"type": "text", "text": f"Answer **{turn}**"}]),
        {"type": "summary", "summary": "Unrelated", "leafUuid": _uuid(n + 5)},
    ]


def _records() -> list[dict[str, object]]:
    records = [r for turn in range(TURNS) for r in _turn(turn)]
    # A redacted thinking block: no text to fetch.
    records.append(
        _record(
            TURNS * 10,
            "assistant",
            [
                {"type": "thinking", "thinking": "", "signature": "opaque"},
                {"type": "text", "text": "Last"},
            ],
        )
    )
    return records


class Homes:
    def __init__(self, table: dict[str, Sequence[tuple[str, Path]]]) -> None:
        self.table = table

    def __call__(self, prefix: str) -> Sequence[tuple[str, Path]] | None:
        return self.table.get(prefix)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    project = tmp_path / "claude-home" / "projects" / "-work-repo"
    project.mkdir(parents=True)
    lines = "".join(json.dumps(r) + "\n" for r in _records())
    (project / f"{SESSION}.jsonl").write_text(lines)
    return tmp_path / "claude-home"


@pytest.fixture
def client(home: Path) -> Iterator[TestClient]:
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
        agent_homes=Homes({"alpha": [("claude", home)], "secret": [("claude", home)]}),
    )
    with TestClient(create_app(deps)) as client:
        body = {"method": "pin", "pin": pin.current, "device_name": "boox"}
        token = client.post("/api/auth", json=body).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        yield client


def _get(client: TestClient, **params: object) -> dict[str, Any]:
    res = client.get(URL, params={"meta": "collapsed", **params})
    assert res.status_code == 200, res.text
    body: dict[str, Any] = res.json()
    return body


def _ids(body: dict[str, Any]) -> list[str]:
    return [str(e["id"]) for e in body["entries"]]


# Source entries: 5 per turn, plus the final redacted thinking and its text.
TOTAL = TURNS * 5 + 2


def test_a_session_opens_at_its_tail_with_a_cursor_for_older_entries(client: TestClient) -> None:
    whole = _get(client, limit=10_000)
    assert whole["start"] == 0
    tail = _get(client, limit=7)

    assert tail["start"] == TOTAL - 7
    assert _ids(tail) == _ids(whole)[-7:]
    # The tail still carries the follow offset of the whole read.
    assert tail["offset"] == whole["offset"] > 0


def test_older_pages_join_the_tail_into_the_whole_transcript(client: TestClient) -> None:
    whole = _ids(_get(client, limit=10_000))
    page = _get(client, limit=7)
    pages = [_ids(page)]
    while page["start"]:
        page = _get(client, before=page["start"], limit=7)
        pages.insert(0, _ids(page))

    assert [entry for chunk in pages for entry in chunk] == whole
    # Turn 2's injected context is its own meta entry; it stays with its prompt.
    assert len(whole) == TOTAL + 1
    assert len(pages) == -(-TOTAL // 7)


def test_a_cursor_beyond_the_transcript_or_negative_is_handled(client: TestClient) -> None:
    assert _ids(_get(client, before=10_000, limit=3)) == _ids(_get(client, limit=3))
    assert _get(client, before=0, limit=3)["entries"] == []
    assert client.get(URL, params={"before": -1}).status_code == 422
    assert client.get(URL, params={"limit": 0}).status_code == 422


def test_a_page_reaches_back_to_a_requested_entry(client: TestClient) -> None:
    whole = _get(client, limit=10_000)
    first_prompt = next(e for e in whole["entries"] if e["kind"] == "user")
    page = _get(client, limit=3, until=first_prompt["id"])

    assert page["start"] == 0
    assert _ids(page) == _ids(whole)
    older = _get(client, before=TOTAL - 3, limit=2, until="unknown-id")
    assert older["start"] == TOTAL - 5


def test_the_tail_lists_every_typed_prompt_for_jumping(client: TestClient) -> None:
    tail = _get(client, limit=3)

    prompts = tail["prompts"]
    assert [p["text"] for p in prompts] == [
        f"Prompt {turn}: fix **part {turn}**" for turn in range(TURNS)
    ]
    whole = _get(client, limit=10_000)
    typed = [e["id"] for e in whole["entries"] if e["kind"] == "user" and not e["meta"]]
    assert [p["id"] for p in prompts] == typed
    assert _get(client, before=TOTAL - 3, limit=3)["prompts"] == []


def test_thinking_and_tool_inputs_are_left_out_and_fetched_on_expand(client: TestClient) -> None:
    res = client.get(URL, params={"limit": 10_000})
    assert "Think" not in res.text
    entries = res.json()["entries"]
    thinking = [e for e in entries if e["kind"] == "thinking"]
    calls = [e for e in entries if e["kind"] == "tool_call"]
    assert all("html" not in e for e in thinking)
    assert all("input_html" not in e for e in calls)
    assert [e["redacted"] for e in thinking] == [False] * TURNS + [True]
    # The folded line keeps what the call does.
    assert calls[0]["description"] == "Echo 0"

    thought = client.get(f"{URL}/entries/{thinking[1]['id']}")
    assert thought.status_code == 200
    assert "Think &lt;i&gt;1&lt;/i&gt;" in thought.json()["html"]
    call = client.get(f"{URL}/entries/{calls[1]['id']}")
    assert call.status_code == 200
    html = call.json()["html"]
    assert 'class="highlight"' in html and "&lt;b&gt;1&lt;/b&gt;" in html
    assert client.get(f"{URL}/entries/{thinking[-1]['id']}").status_code == 404


def test_an_entry_is_sent_as_html_with_raw_text_only_for_the_latest_turn(
    client: TestClient,
) -> None:
    entries = _get(client, limit=10_000)["entries"]
    users = [e for e in entries if e["kind"] == "user" and not e["meta"]]
    answers = [e for e in entries if e["kind"] == "assistant"]

    assert all(e["html"] for e in users + answers)
    # Answer parsing and send confirmation read the latest prompt and what followed it.
    assert [e.get("text") for e in users[:-1]] == [None] * (TURNS - 1)
    assert users[-1]["text"] == f"Prompt {TURNS - 1}: fix **part {TURNS - 1}**"
    assert [e.get("text") for e in answers[:-2]] == [None] * (TURNS - 1)
    assert [e["text"] for e in answers[-2:]] == [f"Answer **{TURNS - 1}**", "Last"]


def test_a_prompt_with_attachments_keeps_its_raw_text(client: TestClient, home: Path) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    records = _records()
    attached = "See this\n\n[attachment: /tmp/up/a.png]"
    records.insert(1, _record(1000, "user", attached))
    path.write_text("".join(json.dumps(r) + "\n" for r in records))

    entries = _get(client, limit=10_000)["entries"]
    first = next(e for e in entries if e["kind"] == "user")

    assert first["text"] == attached


def test_paging_honours_scope_and_login(client: TestClient) -> None:
    hidden = f"/api/repos/secret/sessions/claude/{SESSION}"
    assert client.get(hidden, params={"before": 5}).status_code == 404
    client.headers.pop("Authorization")
    assert client.get(URL, params={"before": 5}).status_code == 401


def test_an_unchanged_transcript_is_parsed_once_for_its_pages_and_details(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.transcripts.claude import ClaudeSource

    parsed: list[int] = []
    original = ClaudeSource.read_from

    def counting(self: ClaudeSource, path: Path, offset: int) -> object:
        parsed.append(offset)
        return original(self, path, offset)

    monkeypatch.setattr(ClaudeSource, "read_from", counting)
    tail = _get(client, limit=7)
    older = _get(client, before=tail["start"], limit=7)
    thinking = next(e for e in older["entries"] if e["kind"] == "thinking")
    assert client.get(f"{URL}/entries/{thinking['id']}").status_code == 200

    assert parsed == [0]


def test_a_grown_transcript_pages_with_its_new_entries(client: TestClient, home: Path) -> None:
    before = _get(client, limit=3)
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    with path.open("a") as stream:
        stream.write(json.dumps(_record(900, "user", "A newer prompt")) + "\n")

    after = _get(client, limit=3)

    assert after["start"] == before["start"] + 1
    assert after["entries"][-1]["html"] == "<p>A newer prompt</p>"
    assert after["offset"] > before["offset"]
    assert _ids(_get(client, before=after["start"], limit=1)) == _ids(before)[:1]


def test_a_rewritten_transcript_is_read_again(client: TestClient, home: Path) -> None:
    _get(client, limit=3)
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    path.write_text(json.dumps(_record(1, "user", "Only prompt")) + "\n")

    body = _get(client, limit=3)

    assert [e["html"] for e in body["entries"]] == ["<p>Only prompt</p>"]
