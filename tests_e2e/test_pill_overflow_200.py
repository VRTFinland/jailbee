"""Session pills fold into a "+N" chip when they crowd the title row (#200)."""

from __future__ import annotations

from playwright.sync_api import Locator, Page, expect

from jailbee.agent_status import AgentSummary, SessionMark
from tests.web_fakes import START, container, repo_group, snapshot_of
from tests_e2e.flows import (
    show_container_cards,
    tab_to,
)
from tests_e2e.server import E2EServer

STATES = ("busy", "idle", "waiting", "shell")


def _push(server: E2EServer, count: int) -> None:
    info = container("work-" + "long-name-" * 8, repo="work")
    info.agent_status = (
        AgentSummary(
            "claude",
            "waiting",
            START,
            None,
            count,
            sessions=tuple(SessionMark(state, START) for state in STATES[:count]),
        ),
    )
    server.push(snapshot_of(repo_group("work", info)))


def _card_at(page: Page, server: E2EServer, count: int, width: int) -> Locator:
    _push(server, count)
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(server.url)
    show_container_cards(page)
    card = page.locator('[data-container^="work-long-name"]')
    expect(card).to_be_visible()
    _resize(page, width)
    return card


def _resize(page: Page, width: int) -> None:
    """Pin every card to `width` px, whatever the grid would give it."""
    page.evaluate(
        """width => {
            // A constructed sheet: the page's CSP refuses an inline <style>.
            const sheet = window.__pinCardWidth ??= new CSSStyleSheet()
            sheet.replaceSync(`li[data-container] {
                box-sizing: border-box; width: ${width}px !important; max-width: none !important;
            }`)
            if (!document.adoptedStyleSheets.includes(sheet)) {
                document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet]
            }
        }""",
        width,
    )


def _shown(card: Locator) -> Locator:
    return card.locator(".session-target:not([data-folded]) .session-pill")


def test_four_sessions_on_a_300px_card_fold_within_half_the_row(
    server: E2EServer, logged_in: Page
) -> None:
    card = _card_at(logged_in, server, 4, 300)
    more = card.locator("[data-pill-more]")
    expect(more).to_be_visible()
    shown = _shown(card).count()
    assert 1 <= shown < 4
    expect(more).to_have_text(f"+{4 - shown}")
    # The most urgent session (waiting) is the one that stays.
    expect(_shown(card).first).to_have_attribute("data-state", "waiting")
    # offsetWidth is in CSS px, unaffected by the interface scale.
    row = {"width": card.evaluate("el => el.offsetWidth")}
    name = {"width": card.locator(".name").evaluate("el => el.offsetWidth")}
    assert row["width"] == 300
    # The pills, chip and menu together stay within half of the content box
    # (300 - 2 x 8 padding - 2 border), so the title keeps the rest.
    assert card.locator(".header-end").evaluate("el => el.offsetWidth") <= (300 - 18) / 2
    assert name["width"] >= 60


def test_a_wide_card_keeps_every_pill_and_hides_the_chip(
    server: E2EServer, logged_in: Page
) -> None:
    card = _card_at(logged_in, server, 4, 900)
    expect(_shown(card)).to_have_count(4)
    expect(card.locator("[data-pill-more]")).to_be_hidden()


def test_a_narrow_card_shows_one_pill_and_the_chip(server: E2EServer, logged_in: Page) -> None:
    card = _card_at(logged_in, server, 3, 280)
    expect(_shown(card)).to_have_count(1)
    expect(_shown(card).first).to_have_attribute("data-state", "waiting")
    expect(card.locator("[data-pill-more]")).to_have_text("+2")


def test_the_fit_follows_a_resize(server: E2EServer, logged_in: Page) -> None:
    card = _card_at(logged_in, server, 4, 900)
    expect(_shown(card)).to_have_count(4)
    _resize(logged_in, 280)
    expect(_shown(card)).to_have_count(1)
    _resize(logged_in, 900)
    expect(_shown(card)).to_have_count(4)


def test_the_chip_is_focusable_and_its_tooltip_lists_every_session(
    server: E2EServer, logged_in: Page
) -> None:
    card = _card_at(logged_in, server, 4, 300)
    more = card.locator("[data-pill-more]")
    tab_to(more)
    description = more.get_attribute("aria-description") or ""
    assert len(description.splitlines()) == 4
    tooltip = logged_in.get_by_role("tooltip")
    for word in ("waiting for you", "working", "shell", "idle"):
        assert word in description
        expect(tooltip).to_contain_text(word)


def test_status_strip_scrolls_at_narrow_width(server: E2EServer, logged_in: Page) -> None:
    card = _card_at(logged_in, server, 4, 180)
    strip = card.locator(".pills")
    expect(strip).to_have_css("overflow-x", "auto")
    assert strip.evaluate("el => el.scrollWidth > el.clientWidth")
    expect(strip).to_have_attribute("data-scroll-right", "true")
    assert "linear-gradient" in strip.evaluate("el => getComputedStyle(el).maskImage")
    strip.evaluate("el => { el.scrollLeft = el.scrollWidth }")
    assert strip.evaluate("el => el.scrollLeft") > 0
    expect(strip).not_to_have_attribute("data-scroll-right", "true")
    expect(strip).to_have_attribute("data-scroll-left", "true")
    strip.evaluate("el => { el.scrollLeft = 0 }")
    expect(strip).to_have_attribute("data-scroll-right", "true")
    expect(strip).not_to_have_attribute("data-scroll-left", "true")


def test_a_phone_card_wider_than_300px_still_shows_one_pill_and_the_chip(
    server: E2EServer, logged_in: Page
) -> None:
    _push(server, 2)
    logged_in.set_viewport_size({"width": 390, "height": 800})
    logged_in.goto(server.url)
    card = logged_in.locator('[data-container^="work-long-name"]')
    expect(card).to_be_visible()
    assert card.evaluate("el => el.offsetWidth") > 300
    expect(_shown(card)).to_have_count(1)
    expect(_shown(card).first).to_have_attribute("data-state", "busy")
    expect(card.locator("[data-pill-more]")).to_have_text("+1")
