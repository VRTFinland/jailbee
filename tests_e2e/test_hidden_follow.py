"""The existing floating menu keeps follow state when title chrome is hidden."""

from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Page, expect

from tests.web_fakes import wait_until
from tests_e2e.server import E2EServer
from tests_e2e.test_session_reading import open_transcript, record


def test_hidden_title_menu_reveals_held_messages(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    server, transcript = open_transcript(page, make_server, tmp_path)
    page.evaluate("""() => {
        localStorage.setItem('jailbee.showTitleBar', '0');
        localStorage.setItem('jailbee.displayProfile', 'eink');
    }""")
    page.reload()
    expect(page.locator(".title-bar")).to_have_count(0)
    expect(page.get_by_role("button", name="Quick settings", exact=True)).to_be_visible()
    wait_until(lambda: len(server.watches.open) == 1)
    with transcript.open("a") as stream:
        stream.write(record(25, "assistant", "Held with hidden title"))
    server.watches.open[-1].fire()
    trigger = page.get_by_role("button", name="Quick settings, 1 new message", exact=True)
    expect(trigger).to_be_visible()
    expect(page.get_by_text("Held with hidden title", exact=True)).to_have_count(0)
    trigger.click()
    jump = page.get_by_role("button", name="Jump to end, 1 new message", exact=True)
    # Quick settings paginates whole rows on a phone; reach the action without
    # depending on which preceding preference rows fit on this screen.
    while not jump.is_visible():
        page.get_by_role("button", name="Next settings page", exact=True).click()
    jump.click()
    expect(page.get_by_text("Held with hidden title", exact=True)).to_be_in_viewport()
    expect(page.get_by_role("button", name="Quick settings", exact=True)).to_be_visible()
    expect(page.locator(".title-bar")).to_have_count(0)
