"""The reader opens at the latest content; explicit message anchors take precedence.

Following at the end and holding still while reading earlier content are
SessionLive.test.ts cases ("keeps following a burst…", "leaves the scroll
position alone when the reader was further up").
"""

from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.flows import pause_reader_follow
from tests_e2e.server import E2EServer
from tests_e2e.test_session_reading import TITLE, open_transcript, wait_for_scroll_settled


def assert_at_transcript_end(page: Page) -> None:
    page.wait_for_function("""() => {
        const bottom = document.querySelector('.transcript')?.getBoundingClientRect().bottom;
        const composer = document.querySelector('.agent-composer');
        const boundary = Math.min(composer?.getBoundingClientRect().top ?? innerHeight,
            document.querySelector('.bottom-guard')?.getBoundingClientRect().top ?? innerHeight);
        return bottom !== undefined && Math.abs(bottom - boundary) <= 2;
    }""")


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_opens_and_reloads_at_end_even_after_reading_earlier_content(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, profile: str
) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    open_transcript(page, make_server, tmp_path)
    assert_at_transcript_end(page)
    page.evaluate(
        """profile => {
            localStorage.setItem('jailbee.displayProfile', profile);
            localStorage.setItem('jailbee.followNewMessages', '0');
            localStorage.setItem('jailbee.einkFollow', '0');
        }""",
        profile,
    )
    page.reload()
    expect(page.get_by_role("heading", name=TITLE, exact=True)).to_be_visible()
    assert_at_transcript_end(page)
    if profile == "eink":
        page.wait_for_function("""() => {
            const text = document.querySelector('.page-indicator').textContent;
            const [current, total] = text.split('/').map(Number);
            return current > 1 && current === total;
        }""")
    pause_reader_follow(page)
    page.evaluate("window.scrollTo(0, 500)")
    page.wait_for_function("() => window.scrollY === 500")
    wait_for_scroll_settled(page)
    page.evaluate("window.dispatchEvent(new Event('pagehide'))")
    page.reload()
    expect(page.get_by_role("heading", name=TITLE, exact=True)).to_be_visible()
    assert_at_transcript_end(page)


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_explicit_message_anchor_wins_over_initial_end(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, profile: str
) -> None:
    open_transcript(page, make_server, tmp_path)
    page.evaluate("profile => localStorage.setItem('jailbee.displayProfile', profile)", profile)
    target = page.locator(".entry.assistant").nth(8)
    anchor = target.get_attribute("id")
    assert anchor is not None
    page.goto(page.url + "#" + anchor)
    page.reload()
    expect(page.get_by_role("heading", name=TITLE, exact=True)).to_be_visible()
    page.wait_for_function(
        """id => {
        const entry = document.getElementById(id);
        const top = document.querySelector('.title-bar').getBoundingClientRect().bottom;
        return entry && Math.abs(entry.getBoundingClientRect().top - top) <= 2;
    }""",
        arg=anchor,
    )
