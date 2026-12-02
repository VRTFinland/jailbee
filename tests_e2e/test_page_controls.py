"""E-ink page jumps go through the quick menu; the reader has no page indicator.

The title-bar page indicator was removed from the reading view, e-ink included
(web UI batch A). Margin taps and the m/n keys (usePager.test.ts), the absent
page chrome on other pages (FrontPage.test.ts, RepoView.test.ts), the normal
profile's missing taps (usePager.test.ts) and the removed page-controls setting
(settings.test.ts, SettingsView.test.ts) are Vitest cases.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.flows import open_context_submenu
from tests_e2e.server import E2EServer
from tests_e2e.test_session_reading import TITLE, open_transcript


def use_eink(page: Page) -> None:
    page.evaluate("localStorage.setItem('jailbee.displayProfile', 'eink')")
    page.reload()
    expect(page.get_by_role("heading", name=TITLE, exact=True)).to_be_visible()


# The old indicator appeared from `min-width: 600px`; check both sides of it.
@pytest.mark.parametrize("width", [599, 600])
def test_eink_reader_jumps_through_the_quick_menu_without_a_title_indicator(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, width: int
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    open_transcript(page, make_server, tmp_path)
    use_eink(page)
    expect(page.locator("article.transcript")).to_be_visible()
    expect(page.get_by_role("button", name="Jump to page")).to_have_count(0)
    open_context_submenu(page, "Session")
    page.get_by_role("button", name="Jump to…").click()
    expect(page.get_by_role("dialog", name="Quick settings")).to_be_visible()
