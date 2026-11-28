"""Context usage on desktop and the touch details sheet."""

import pytest
from playwright.sync_api import Browser, expect

from jailbee.agent_status import AgentSummary, SessionMark
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


@pytest.mark.parametrize("touch", [False, True])
def test_context_on_card_and_details(server: E2EServer, browser: Browser, touch: bool) -> None:
    session = SessionMark("busy", session_id="one", context_tokens=143000, context_window=200000)
    summary = AgentSummary("claude", "busy", None, None, 1, sessions=(session,))
    server.push(
        snapshot_of(repo_group("work", container("work-main", "work", agent_status=(summary,))))
    )
    context = browser.new_context(
        has_touch=touch, viewport={"width": 390 if touch else 1280, "height": 844}
    )
    try:
        page = context.new_page()
        log_in_with_pin(page, server.url, server.pin.current)
        expect(page.get_by_label("Context 143k, 72 percent, warn")).to_be_visible()
        ring = page.get_by_role("button", name="Show details for main", exact=True)
        if touch:
            ring.tap()
        else:
            ring.click()
        panel = page.get_by_role("dialog", name="main", exact=True)
        expect(panel.get_by_role("img", name="Context 143k, 72 percent, warn")).to_be_visible()
        expect(panel.get_by_text("143k / 200k")).to_be_visible()
        expect(
            panel.get_by_role("img", name="Agent timeline: Working. Use arrow keys to inspect.")
        ).to_be_visible()
    finally:
        context.close()
