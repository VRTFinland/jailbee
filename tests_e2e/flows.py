"""User-level steps shared by e2e tests: what a person does, not how the app does it."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from playwright.sync_api import expect

from tests.load_env import scaled

if TYPE_CHECKING:
    from playwright.sync_api import Locator, Page, Position


def outbox_plan(proposal: str, revision: str = "r1", *, notes: list[str] | None = None) -> str:
    """A complete dry-run response for browser publication tests."""
    return json.dumps(
        {
            "schema": 1,
            "proposal": proposal,
            "kind": "pr",
            "revision": revision,
            "login": "octo",
            "foreign": False,
            "draftable": True,
            "total": 1,
            "total_draft": 1,
            "warnings": [],
            "refusals": [],
            "notes": notes or [],
            "actions": [
                {
                    "index": 0,
                    "kind": "review",
                    "target": "example/repo#42",
                    "will": "publish",
                    "will_draft": "draft",
                }
            ],
        }
    )


DERIVED_DEVICE = "Chrome on"
"""The e2e browser's session name, derived from its User-Agent."""


def wait_for_browser_event(
    page: Page, ready: Callable[[], bool], description: str, *, seconds: float = 5
) -> None:
    """Pump Playwright callbacks until one has delivered the expected event."""
    deadline = time.monotonic() + scaled(seconds)
    while not ready():
        assert time.monotonic() < deadline, f"Timed out: {description}"
        page.wait_for_timeout(20)  # timing-policy: Pump Playwright callbacks at a fixed cadence.


@contextmanager
def hold_reader_frames(page: Page) -> Iterator[None]:
    """Keep animation time paused except when the test advances browser frames."""
    now = datetime.now(UTC)
    page.clock.install(time=now)
    page.clock.pause_at(now + timedelta(seconds=1))
    try:
        yield
    finally:
        page.clock.resume()


def wait_for_scroll_settled(page: Page) -> None:
    page.evaluate("""async () => {
        let previous = window.scrollY;
        let stable = 0;
        while (stable < 4) {
            await new Promise(resolve => requestAnimationFrame(resolve));
            stable = previous === window.scrollY ? stable + 1 : 0;
            previous = window.scrollY;
        }
    }""")


def wait_for_animations(surface: Locator) -> None:
    """Let the surface and its content finish moving and fading; endless animations go on.

    A click inside a frame of a surface that still moves can miss its target:
    only the frame's own content is checked for being stable.
    """
    surface.evaluate("""el => Promise.all(el.getAnimations({subtree: true})
        .filter(animation => Number.isFinite(animation.effect.getComputedTiming().endTime))
        .map(animation => animation.finished.catch(() => undefined)))""")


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


def gallery_group(panel: Locator, title: str) -> Locator:
    return panel.locator(".group").filter(
        has=panel.page.get_by_role("heading", name=title, exact=True)
    )


def show_container_cards(page: Page) -> None:
    """Use cards explicitly in scenarios that exercise the card layout."""
    show_cards = page.get_by_role("button", name="Show cards", exact=True)
    show_list = page.get_by_role("button", name="Show list", exact=True)
    expect(show_cards.or_(show_list)).to_be_visible()
    if show_list.is_visible():
        show_list.click()
    show_cards.click()
    expect(show_list).to_be_visible()


def card_body(card: Locator) -> Position:
    """The card's own edge: its body, which no cell or footer title can take."""
    box = card.bounding_box()
    assert box is not None
    return {"x": 4, "y": box["height"] / 2}


def tab_to(control: Locator) -> None:
    """Focus a control from the keyboard: only visible focus explains it."""
    control.focus()
    control.press("Shift+Tab")
    control.page.keyboard.press("Tab")
    expect(control).to_be_focused()


def long_press_card(page: Page, name: str) -> None:
    """Mark a card by long press: a modifier click on its covering link stays native."""
    card = page.locator(f'[data-container="{name}"]')
    card.hover(position=card_body(card))
    page.mouse.down()
    page.wait_for_timeout(800)  # timing-policy: Hold past the long-press marking threshold.
    page.mouse.up()


def pause_reader_follow(page: Page, *, title_visible: bool = True, from_end: bool = True) -> None:
    """Read from the top with real input; question navigation may already have left the end."""
    if from_end:
        page.wait_for_function("""() => {
            const bottom = document.querySelector('.transcript')?.getBoundingClientRect().bottom;
            const composer = document.querySelector('.agent-composer');
            const boundary = Math.min(composer?.getBoundingClientRect().top ?? innerHeight,
                innerHeight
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


def open_notifications(page: Page) -> Locator:
    """Open the quick-settings menu and return its notifications (#239: no separate panel)."""
    open_quick_settings(page)
    panel = page.get_by_role("dialog", name="Quick settings")
    notifications = panel.get_by_role("group", name="Notifications", exact=True)
    expect(notifications).to_be_visible()
    return notifications


def choose_row_action(sheet: Locator, title: str, item: str) -> None:
    """Run a direct notification action or pick it from a multi-action menu.

    The row's own click carries the same name as its sole action button, so the
    direct action is looked up among the row controls.
    """
    direct = sheet.locator(".row-controls").get_by_role(
        "button", name=f"{item}: {title}", exact=True
    )
    if direct.count():
        direct.click()
        return
    sheet.get_by_role("button", name=f"Actions for {title}", exact=True).click()
    sheet.page.get_by_role("menuitem", name=item, exact=True).click()


def reveal_setting(page: Page, role: str, name: str) -> None:
    """Reveal a Settings control or a title-bar container filter choice."""
    if name in {"All", "Running", "Active"}:
        page.get_by_role("button", name="Container filter:", exact=False).click()
        expect(page.get_by_role("menuitem", name=name, exact=True)).to_be_visible()
        return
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
