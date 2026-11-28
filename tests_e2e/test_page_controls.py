"""E-ink page turns use margins and a title-bar jump indicator."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.flows import pause_reader_follow
from tests_e2e.server import E2EServer
from tests_e2e.test_session_reading import TITLE, open_transcript, wait_for_scroll_settled


def use_eink(page: Page, old_mode: str = "bar") -> None:
    page.evaluate(
        """mode => {
        localStorage.setItem('jailbee.displayProfile', 'eink');
        localStorage.setItem('jailbee.pageControls', mode);
    }""",
        old_mode,
    )
    page.reload()
    expect(page.get_by_role("heading", name=TITLE, exact=True)).to_be_visible()


@pytest.mark.parametrize("old_mode", ["bar", "side", "indicator"])
def test_margin_taps_and_keys_work_without_page_chrome(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, old_mode: str
) -> None:
    page.set_viewport_size({"width": 640, "height": 800})
    open_transcript(page, make_server, tmp_path)
    use_eink(page, old_mode)
    expect(page.get_by_role("navigation", name="Pages")).to_have_count(0)
    pause_reader_follow(page)
    wait_for_scroll_settled(page)
    page.locator(".tap-zone.forward").click(position={"x": 5, "y": 150})
    page.wait_for_function("window.scrollY > 0")
    page.locator(".tap-zone.back").click(position={"x": 5, "y": 150})
    page.wait_for_function("window.scrollY === 0")
    page.keyboard.press("m")
    page.wait_for_function("window.scrollY > 0")
    page.keyboard.press("n")
    page.wait_for_function("window.scrollY === 0")


@pytest.mark.parametrize("width,visible", [(599, False), (600, True), (1280, True)])
def test_title_indicator_opens_jump_at_tablet_width(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, width: int, visible: bool
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    open_transcript(page, make_server, tmp_path)
    use_eink(page)
    indicator = page.get_by_role("button", name="Jump to page")
    if visible:
        expect(indicator).to_be_visible()
        assert indicator.evaluate("el => !!el.closest('header')")
        indicator.click()
    else:
        expect(indicator).to_be_hidden()
        page.get_by_role("button", name="Quick settings").click()
        page.get_by_role("button", name="Jump to…").click()
    expect(page.get_by_role("dialog", name="Quick settings")).to_be_visible()


def test_old_controls_setting_is_not_offered(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    server, _ = open_transcript(page, make_server, tmp_path)
    use_eink(page)
    page.goto(f"{server.url}/#/settings")
    expect(page.get_by_label("Page controls", exact=True)).to_have_count(0)


def test_other_pages_use_margin_taps_without_chrome(server: E2EServer, logged_in: Page) -> None:
    page = logged_in
    page.evaluate("localStorage.setItem('jailbee.displayProfile', 'eink')")
    page.reload()
    expect(page.get_by_role("navigation", name="Pages")).to_have_count(0)
    expect(page.locator(".tap-zone")).to_have_count(2)


def test_normal_profile_has_no_margin_taps(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    open_transcript(page, make_server, tmp_path)
    expect(page.locator(".tap-zone")).to_have_count(0)
