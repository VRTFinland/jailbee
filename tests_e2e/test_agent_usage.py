"""Context usage on desktop and the touch details sheet."""

from dataclasses import replace
from datetime import timedelta

import pytest
from playwright.sync_api import Browser, expect

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.web.card_settings import save
from tests.web_fakes import START, container, repo_group, snapshot_of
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


@pytest.mark.parametrize("touch", [False, True])
def test_timeline_card_and_details(server: E2EServer, browser: Browser, touch: bool) -> None:
    save(server.engine, ["agent_timeline"], ["agent_timeline"])
    context = browser.new_context(
        has_touch=touch, viewport={"width": 390 if touch else 1280, "height": 844}
    )
    try:
        page = context.new_page()
        log_in_with_pin(page, server.url, server.pin.current)
        for index, state in enumerate(("busy", "waiting", "idle")):
            summary = AgentSummary("agent", state, None, None, 1, sessions=(SessionMark(state),))
            server.push(
                replace(
                    snapshot_of(
                        repo_group("work", container("work-main", "work", agent_status=(summary,)))
                    ),
                    gathered_at=START + timedelta(seconds=index * 10),
                )
            )
            expect(page.locator('[data-container="work-main"]')).to_be_visible()
            expect(
                page.get_by_role("button", name="Show details for main", exact=True)
            ).to_be_visible()
            expect(page.locator('[data-container="work-main"] .ring')).to_have_attribute(
                "data-ring-status", state
            )
        card = page.locator('[data-container="work-main"]')
        band = card.get_by_role(
            "button",
            name="Agent timeline: Working, Waiting, Idle. Use arrow keys to inspect. "
            "Press Enter to show samples.",
        )
        expect(band).to_be_visible()
        assert band.locator("rect").count() == 2
        box = band.bounding_box()
        card_box = card.bounding_box()
        assert (
            box
            and card_box
            and abs(box["y"] + box["height"] - (card_box["y"] + card_box["height"])) < 3
        )
        band.focus()
        page.keyboard.press("ArrowRight")
        expect(card.locator("output")).to_contain_text("Waiting")
        page.keyboard.press("Enter")
        expect(card.get_by_role("table", name="Agent timeline history")).to_contain_text("Idle")
        page.keyboard.press("Escape")
        ring = page.get_by_role("button", name="Show details for main", exact=True)
        ring.tap() if touch else ring.click()
        panel = page.get_by_role("dialog", name="main", exact=True)
        expect(
            panel.get_by_role(
                "img", name="Agent timeline: Working, Waiting, Idle. Use arrow keys to inspect."
            )
        ).to_be_visible()
        panel.get_by_text("Agent timeline samples").click()
        expect(panel.get_by_role("table", name="Agent timeline history")).to_contain_text("Waiting")
    finally:
        context.close()


@pytest.mark.parametrize("touch", [False, True])
def test_token_totals_on_card_and_details(server: E2EServer, browser: Browser, touch: bool) -> None:
    save(server.engine, ["tokens"], ["tokens"])
    sessions = (
        SessionMark("busy", fresh_tokens=700000, cache_read_tokens=200000),
        SessionMark("idle", fresh_tokens=500000, cache_read_tokens=150000),
    )
    summary = AgentSummary("claude", "busy", None, None, 2, sessions=sessions)
    server.push(
        snapshot_of(repo_group("work", container("work-main", "work", agent_status=(summary,))))
    )
    context = browser.new_context(
        has_touch=touch, viewport={"width": 390 if touch else 1280, "height": 844}
    )
    try:
        page = context.new_page()
        log_in_with_pin(page, server.url, server.pin.current)
        expect(page.get_by_label("Fresh tokens 1200000")).to_contain_text("1.2M tok")
        ring = page.get_by_role("button", name="Show details for main", exact=True)
        ring.tap() if touch else ring.click()
        panel = page.get_by_role("dialog", name="main", exact=True)
        expect(panel.get_by_label("Fresh tokens 1200000, cache-read tokens 350000")).to_be_visible()
        chart = panel.get_by_role("img", name="Token rate history, 1 samples. Use arrow keys to inspect.")
        expect(chart).to_be_visible()
        panel.get_by_text("Token rate samples").click()
        expect(panel.get_by_role("table", name="Token rate history")).to_contain_text("unknown")
    finally:
        context.close()
