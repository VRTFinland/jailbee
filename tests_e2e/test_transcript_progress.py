"""Verified progress remains prose on initial load and live follow."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


@pytest.mark.parametrize("show_thinking", [False, True])
def test_progress_survives_reload_and_live_follow(
    make_server: Callable[..., E2EServer], tmp_path: Path, page: Page, show_thinking: bool
) -> None:
    session = "33333333-3333-4333-8333-333333333333"
    project = tmp_path / "claude" / "projects" / "-work"
    project.mkdir(parents=True)
    path = project / f"{session}.jsonl"

    def progress(uid: str, text: str) -> dict[str, object]:
        return {
            "type": "assistant",
            "uuid": uid,
            "thinkingDisplay": "updates",
            "staysIfReplyIsCut": True,
            "message": {
                "id": "shared",
                "type": "message",
                "role": "assistant",
                "content": [{"type": "thinking", "thinking": text, "signature": "sig"}],
            },
        }

    records = [
        {"type": "user", "uuid": "start", "message": {"role": "user", "content": "Start"}},
        progress("first", "Initial progress."),
    ]
    path.write_text("".join(json.dumps(record) + "\n" for record in records))
    server = make_server(agent_homes={"work": [("claude", tmp_path / "claude")]}.get)
    if show_thinking:
        page.add_init_script("localStorage.setItem('jailbee.showThinking', '1')")
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{session}")
    expect(page.get_by_text("Initial progress.", exact=True)).to_have_count(1)
    with path.open("a") as stream:
        stream.write(json.dumps(progress("second", "Live progress.")) + "\n")
    assert len(server.watches.open) == 1
    server.watches.open[0].fire()
    expect(page.get_by_text("Live progress.", exact=True)).to_have_count(1)
    page.reload()
    expect(page.get_by_text("Initial progress.", exact=True)).to_have_count(1)
    expect(page.get_by_text("Live progress.", exact=True)).to_have_count(1)
