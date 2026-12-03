"""User-level steps shared by e2e tests: what a person does, not how the app does it."""

from __future__ import annotations

from typing import TYPE_CHECKING

from playwright.sync_api import expect

if TYPE_CHECKING:
    from playwright.sync_api import Locator, Page


DERIVED_DEVICE = "Chrome on"
"""The e2e browser's session name, derived from its User-Agent."""


def log_in_with_pin(page: Page, url: str, pin: str) -> None:
    """Open the dashboard at ``url``, land on the login page and log in with ``pin``."""
    # Start at the hash router's canonical URL, avoiding its startup rewrite.
    page.goto(f"{url}/#/")
    page.get_by_label("PIN").fill(pin)
    page.get_by_role("button", name="Log in").click()
    expect(page).to_have_url(f"{url}/#/")
    # Login also has a JailBee heading; wait for the signed-in title bar.
    expect(
        page.get_by_role("banner").get_by_role("heading", name="JailBee", exact=True)
    ).to_be_visible()


def pause_reader_follow(page: Page, *, title_visible: bool = True, from_end: bool = True) -> None:
    """Read from the top with real input; question navigation may already have left the end."""
    if from_end:
        page.wait_for_function("""() => {
            const bottom = document.querySelector('.transcript')?.getBoundingClientRect().bottom;
            const composer = document.querySelector('.agent-composer');
            const boundary = Math.min(composer?.getBoundingClientRect().top ?? innerHeight,
                document.querySelector('.bottom-guard')?.getBoundingClientRect().top ?? innerHeight
            );
            return bottom !== undefined && Math.abs(bottom - boundary) <= 2;
        }""")
    page.mouse.wheel(0, -100000)
    if title_visible:
        expect(
            page.get_by_role("button", name="Jump to end, following paused", exact=True)
        ).to_have_attribute("data-variant", "tonal")
    else:
        expect(
            page.get_by_role("button", name="Quick settings, following paused", exact=True)
        ).to_be_visible()
    page.wait_for_function("() => window.scrollY === 0")


def open_quick_settings(page: Page) -> None:
    """Open the menu unless it is already open."""
    panel = page.get_by_role("dialog", name="Quick settings")
    if not panel.is_visible():
        # Its name grows with notification state ("Quick settings, 1 running").
        page.locator("button.quick-trigger").click()
    expect(panel).to_be_visible()


def open_context_submenu(page: Page, name: str) -> Locator:
    """Enter a context submenu, paging to it on short e-ink screens."""
    open_quick_settings(page)
    panel = page.get_by_role("dialog", name="Quick settings")
    target = panel.get_by_role("button", name=name, exact=True)
    _page_to(panel, target)
    target.click()
    return panel


def open_notifications(page: Page, summary: str = "activity") -> Locator:
    """Open the notification sheet from a summary row ("activity" or "questions")."""
    open_quick_settings(page)
    page.get_by_role("dialog", name="Quick settings").locator(f'[data-summary="{summary}"]').click()
    sheet = page.get_by_role("dialog", name="Notifications", exact=True)
    expect(sheet).to_be_visible()
    return sheet


def choose_row_action(sheet: Locator, title: str, item: str) -> None:
    """Run a direct notification action or pick it from a multi-action menu."""
    direct = sheet.get_by_role("button", name=f"{item}: {title}", exact=True)
    if direct.count():
        direct.click()
        return
    sheet.get_by_role("button", name=f"Actions for {title}", exact=True).click()
    sheet.page.get_by_role("menuitem", name=item, exact=True).click()


# The container filter choices, behind the global menu's "Show: …" row.
FILTER_CHOICES = {("button", "All"), ("button", "Running"), ("button", "Active")}


def reveal_setting(page: Page, role: str, name: str) -> None:
    """Reveal a settings drawer control or page through the quick menu."""
    if (role, name) == ("button", "Log out"):
        drawer = page.get_by_role("dialog", name="Settings", exact=True)
        if not drawer.is_visible():
            open_settings_overlay(page)
        target = drawer.get_by_role(role, name=name, exact=True)  # type: ignore[arg-type]  # Shared role-based step.
        expect(target).to_be_visible()
        return
    open_quick_settings(page)
    panel = page.get_by_role("dialog", name="Quick settings")
    target = panel.get_by_role(role, name=name, exact=True)  # type: ignore[arg-type]  # Shared role-based step.
    if (role, name) == ("button", "Settings"):
        global_menu = panel.locator('[data-submenu="Global"]')
        target.or_(global_menu).first.wait_for(state="attached")
        if global_menu.count():
            _page_to(panel, global_menu)
            global_menu.click()
    if (role, name) in FILTER_CHOICES and not target.is_visible():
        # The filter choices sit behind the global menu's "Show: …" row.
        show = panel.locator('[data-action="filter"]')
        _page_to(panel, show)
        show.click()
    _page_to(panel, target)


def _page_to(panel: Locator, target: Locator) -> None:
    """Turn the quick menu's e-ink pages from the first until ``target`` shows."""
    previous = panel.get_by_role("button", name="Previous settings page")
    while previous.is_visible() and previous.is_enabled():
        previous.click()
    while not target.is_visible():
        next_page = panel.get_by_role("button", name="Next settings page")
        if not next_page.is_visible():
            # A freshly reloaded route may still be mounting its contextual rows.
            break
        expect(next_page).to_be_enabled()
        next_page.click()
    expect(target).to_be_visible()


def open_settings(page: Page) -> None:
    """Open the bookmarkable settings page for page-oriented tests."""
    page.goto(f"{page.url.split('#')[0]}#/settings")
    expect(page.get_by_role("heading", name="Settings", exact=True)).to_be_visible()


def open_settings_overlay(page: Page) -> None:
    """Open settings over the current view through quick settings."""
    reveal_setting(page, "button", "Settings")
    page.get_by_role("button", name="Settings", exact=True).click()
