"""E-ink page turns use a title-bar jump indicator from tablet width.

Margin taps and the m/n keys (usePager.test.ts), the absent page chrome on
other pages (FrontPage.test.ts, RepoView.test.ts), the normal profile's
missing taps (usePager.test.ts) and the removed page-controls setting
(settings.test.ts, SettingsView.test.ts) are Vitest cases.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.server import E2EServer
from tests_e2e.test_session_reading import TITLE, open_transcript


def use_eink(page: Page) -> None:
    page.evaluate("localStorage.setItem('jailbee.displayProfile', 'eink')")
    page.reload()
    expect(page.get_by_role("heading", name=TITLE, exact=True)).to_be_visible()


# The indicator's one breakpoint is `min-width: 600px` (SessionView.vue).
@pytest.mark.parametrize("width,visible", [(599, False), (600, True)])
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
