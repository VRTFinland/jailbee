"""Timeline fidelity over real HTTP, file watch, WebSocket and browser layout."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Page, expect

from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


def test_queued_message_becomes_a_user_bubble_beside_compaction_and_full_paste(
    make_server: Callable[..., E2EServer], tmp_path: Path, page: Page
) -> None:
    session = "33333333-3333-4333-8333-333333333333"
    project = tmp_path / "claude" / "projects" / "-work"
    project.mkdir(parents=True)
    path = project / f"{session}.jsonl"
    paste = "\n".join(f"Pasted line {n}" for n in range(1, 26))
    records: list[dict[str, object]] = [
        {
            "type": "user",
            "uuid": "start",
            "message": {
                "role": "user",
                "content": (
                    f'Inspect this\n<pasted_content id="a1b2c3d4">{paste}'
                    '</pasted_content id="a1b2c3d4">'
                ),
            },
        },
        {
            "type": "system",
            "subtype": "compact_boundary",
            "uuid": "boundary",
            "compactMetadata": {"trigger": "auto", "preTokens": 218000, "postTokens": 20000},
        },
        {
            "type": "user",
            "uuid": "summary",
            "isCompactSummary": True,
            "message": {"role": "user", "content": "Hidden summary"},
        },
        {
            "type": "queue-operation",
            "operation": "enqueue",
            "timestamp": "2026-12-05T10:00:00Z",
            "sessionId": session,
            "content": (
                'Check phone layout too\n<pasted_content id="abcd">one\ntwo\nthree\nfour'
                '</pasted_content id="abcd">'
            ),
        },
    ]
    path.write_text("".join(json.dumps(record) + "\n" for record in records))
    server = make_server(agent_homes={"work": [("claude", tmp_path / "claude")]}.get)
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{session}")
    expect(page.locator(".entry.queued")).to_contain_text("Check phone layout too")
    expect(page.get_by_role("separator")).to_have_text(
        "Context compacted · auto · 218k → 20k tokens"
    )
    expect(page.get_by_text("Hidden summary", exact=True)).to_have_count(0)
    queued_paste = page.locator(".entry.queued .pasted-text")
    expect(queued_paste.locator("pre")).to_have_text("one\ntwo\nthree")
    expect(page.locator(".entry.queued")).not_to_contain_text("pasted_content")
    queued_paste.get_by_role("button", name="Show 1 more line").click()
    expect(queued_paste.locator("pre")).to_have_text("one\ntwo\nthree\nfour")
    paste_block = page.locator(".entry.user .pasted-text")
    expect(paste_block.locator("pre")).to_have_text("Pasted line 1\nPasted line 2\nPasted line 3")
    toggle = paste_block.get_by_role("button", name="Show 22 more lines")
    toggle.click()
    expect(paste_block.locator("pre")).to_have_text(paste)
    expect(paste_block.get_by_role("button", name="Show less")).to_be_visible()
    with path.open("a") as stream:
        for record in [
            {
                "type": "attachment",
                "uuid": "absorbed",
                "timestamp": "2026-12-05T10:00:01Z",
                "attachment": {
                    "type": "queued_command",
                    "commandMode": "prompt",
                    "origin": {"kind": "human"},
                    "humanTurn": True,
                    "source_uuid": "command-1",
                    "prompt": (
                        'Check phone layout too\n<pasted_content id="abcd">one\ntwo\nthree\nfour'
                        '</pasted_content id="abcd">'
                    ),
                },
            },
            {
                "type": "queue-operation",
                "operation": "remove",
                "reason": "absorbed_mid_turn",
                "commandUuid": "command-1",
                "content": (
                    'Check phone layout too\n<pasted_content id="abcd">one\ntwo\nthree\nfour'
                    '</pasted_content id="abcd">'
                ),
            },
        ]:
            stream.write(json.dumps(record) + "\n")
    assert len(server.watches.open) == 1
    server.watches.open[0].fire()
    expect(page.locator(".entry.queued")).to_have_count(0)
    expect(page.locator(".entry.user").filter(has_text="Check phone layout too")).to_have_count(1)
