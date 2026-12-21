"""Verified progress remains prose on initial load and live follow."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.web_fakes import wait_until
from tests_e2e.flows import log_in_with_pin, open_quick_settings
from tests_e2e.server import E2EServer


@pytest.mark.parametrize(
    ("show_thinking", "compact"), [(False, False), (True, False), (True, True)]
)
def test_progress_survives_reload_and_live_follow(
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    page: Page,
    show_thinking: bool,
    compact: bool,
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

    def assistant(uid: str, block: dict[str, object]) -> dict[str, object]:
        return {
            "type": "assistant",
            "uuid": uid,
            "message": {"id": "shared", "type": "message", "role": "assistant", "content": [block]},
        }

    records = [
        {"type": "user", "uuid": "start", "message": {"role": "user", "content": "Start"}},
        assistant("ordinary", {"type": "thinking", "thinking": "Ordinary thinking."}),
        progress("first", "Initial progress."),
        assistant(
            "tool",
            {
                "type": "tool_use",
                "name": "Bash",
                "id": "toolu_test",
                "input": {"command": "echo check"},
            },
        ),
        assistant("after", {"type": "text", "text": "After the call."}),
    ]
    path.write_text("".join(json.dumps(record) + "\n" for record in records))
    server = make_server(agent_homes={"work": [("claude", tmp_path / "claude")]}.get)
    if show_thinking:
        page.add_init_script("localStorage.setItem('jailbee.showThinking', '1')")
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{session}")
    ordinary = page.get_by_text("Ordinary thinking.", exact=True)
    paragraph = page.locator(".entry.assistant p")
    expect(paragraph).to_have_text(["Initial progress.", "After the call."])
    if show_thinking:
        expect(ordinary).to_be_visible()
    else:
        expect(ordinary).to_have_count(0)
        expect(page.get_by_role("button", name="Thinking", exact=True)).to_have_count(0)
    if compact:
        open_quick_settings(page)
        page.get_by_role("button", name="Compact transcript", exact=True).click()
        page.keyboard.press("Escape")
        expect(ordinary).to_have_count(0)
    call = page.get_by_role("button", name="Bash echo check", exact=True)
    expect(call).to_be_visible()
    assert paragraph.first.evaluate(
        "(el, call) => !!(el.compareDocumentPosition(call) & Node.DOCUMENT_POSITION_FOLLOWING)",
        call.element_handle(),
    )
    assert paragraph.last.evaluate(
        "(el, call) => !!(call.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING)",
        call.element_handle(),
    )
    wait_until(lambda: len(server.watches.open) == 1)
    with path.open("a") as stream:
        stream.write(json.dumps(progress("second", "Live progress.")) + "\n")
    server.watches.open[0].fire()
    expected = ["Initial progress.", "After the call.", "Live progress."]
    expect(paragraph).to_have_text(expected)
    page.reload()
    expect(paragraph).to_have_text(expected)
