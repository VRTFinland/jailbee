"""Claude timeline events through the authenticated transcript REST boundary."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.test_web_transcript import SESSION, URL, _record
from tests.test_web_transcript import client as client
from tests.test_web_transcript import home as home
from tests.test_web_transcript import homes as homes


@pytest.mark.parametrize(
    ("trigger", "metadata", "expected"),
    [
        ("auto", {"preTokens": 218000, "postTokens": 20000}, (218000, 20000)),
        ("manual", {"preTokens": 180000}, (180000, None)),
        ("manual", {}, (None, None)),
    ],
)
def test_compaction_boundary_is_a_timeline_event_not_a_synthetic_prompt(
    client: TestClient,
    home: Path,
    trigger: str,
    metadata: dict[str, int],
    expected: tuple[int | None, int | None],
) -> None:
    path = home / "projects" / "-work-repo" / f"{SESSION}.jsonl"
    records = [
        _record(1, "user", "Keep the reader faithful"),
        {"type": "progress", "data": {"type": "unknown-progress"}},
        {
            "type": "system",
            "subtype": "compact_boundary",
            "uuid": "boundary",
            "timestamp": "2026-11-02T10:00:02.000Z",
            "compactMetadata": {"trigger": trigger, **metadata},
        },
        _record(3, "user", "Huge synthetic summary", isCompactSummary=True),
        _record(4, "assistant", [{"type": "text", "text": "Continuing"}]),
        {"type": "future-record", "payload": "ignored"},
    ]
    # A partly written trailing record must not become an event yet.
    path.write_text("".join(json.dumps(record) + "\n" for record in records) + '{"type":')
    response = client.get(URL, params={"meta": "shown"})
    assert response.status_code == 200
    entries = response.json()["entries"]
    assert [entry["kind"] for entry in entries] == ["user", "compaction", "assistant"]
    event = entries[1]
    assert event["id"] == "boundary:compact"
    assert event["timestamp"] == "2026-11-02T10:00:02Z"
    assert (event["trigger"], event["pre_tokens"], event["post_tokens"]) == (
        trigger, *expected
    )
    assert "Huge synthetic summary" not in response.text
