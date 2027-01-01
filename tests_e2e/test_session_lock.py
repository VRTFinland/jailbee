"""The session screen lock (#206 tickets 01, 02, 05) through the real server and browser app."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import BrowserContext, Page, expect

from tests.web_fakes import FakeClock, repo_group, snapshot_of
from tests_e2e.browser_errors import BrowserErrors
from tests_e2e.flows import log_in_with_pin, open_settings
from tests_e2e.server import E2EServer


class _ShiftedClock:
    """The server's wall clock, moved forward on demand: the test seam for idle time.

    The idle choices stay 1-60 minutes for real users; the test moves time
    instead of waiting for it.
    """

    def __init__(self) -> None:
        self.offset = timedelta()

    def __call__(self) -> datetime:
        return datetime.now(UTC) + self.offset


def _turn_on_lock(page: Page, pin: str = "2468") -> None:
    section = page.get_by_role("group", name="Screen lock")
    section.get_by_label("New PIN").fill(pin)
    section.get_by_label("Repeat PIN").fill(pin)
    section.get_by_label("Lock after").select_option("300")
    section.get_by_role("button", name="Turn on lock").click()
    expect(section.get_by_text("On · locks after 5 minutes idle")).to_be_visible()


def _expect_lock_screen(page: Page) -> None:
    expect(page.get_by_role("heading", name="JailBee is locked", exact=True)).to_be_visible()
    expect(page).to_have_url(page.url.split("#")[0] + "#/locked")
    expect(page.get_by_role("banner")).to_have_count(0)
    expect(page.get_by_role("button", name="Quick settings")).to_have_count(0)


def test_set_pin_lock_now_and_unlock(
    server: E2EServer, page: Page, browser_errors: BrowserErrors
) -> None:
    browser_errors.expect(
        "console", "Failed to load resource: the server responded with a status of 403", times=1
    )
    server.push(snapshot_of())
    log_in_with_pin(page, server.url, server.pin.current)
    open_settings(page)
    _turn_on_lock(page)

    page.get_by_role("group", name="Screen lock").get_by_role("button", name="Lock now").click()

    _expect_lock_screen(page)
    pin = page.get_by_label("PIN", exact=True)
    expect(pin).to_have_attribute("type", "password")
    expect(pin).to_have_attribute("inputmode", "numeric")
    unlock = page.get_by_role("button", name="Unlock", exact=True)
    pin.fill("246")
    expect(unlock).to_be_disabled()
    pin.fill("1357")
    unlock.click()
    expect(page.get_by_role("alert")).to_contain_text("Wrong PIN")
    _expect_lock_screen(page)

    pin.fill("2468")
    unlock.click()

    expect(page).to_have_url(server.url + "/#/settings")
    expect(page.get_by_role("heading", name="Settings", exact=True)).to_be_visible()
    expect(
        page.get_by_role("group", name="Screen lock").get_by_text("On · locks after 5 minutes idle")
    ).to_be_visible()


def test_a_reload_while_locked_shows_the_lock_screen_again(server: E2EServer, page: Page) -> None:
    server.push(snapshot_of())
    log_in_with_pin(page, server.url, server.pin.current)
    open_settings(page)
    _turn_on_lock(page)
    page.get_by_role("group", name="Screen lock").get_by_role("button", name="Lock now").click()
    _expect_lock_screen(page)

    page.goto(server.url + "/#/")
    page.reload()

    _expect_lock_screen(page)
    page.get_by_label("PIN", exact=True).fill("2468")
    page.get_by_role("button", name="Unlock", exact=True).click()
    expect(page).to_have_url(server.url + "/#/")
    expect(
        page.get_by_role("banner").get_by_role("heading", name="JailBee", exact=True)
    ).to_be_visible()


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_lock_text_buttons_follow_the_display_profile(
    server: E2EServer, page: Page, profile: str
) -> None:
    page.add_init_script(f"""
        localStorage.setItem('jailbee.theme', 'light');
        localStorage.setItem('jailbee.displayProfile', '{profile}');
    """)
    server.push(snapshot_of())
    log_in_with_pin(page, server.url, server.pin.current)
    open_settings(page)
    _turn_on_lock(page)
    section = page.get_by_role("group", name="Screen lock")
    decoration = "underline" if profile == "eink" else "none"
    expect(section.get_by_role("button", name="Change…", exact=True)).to_have_css(
        "text-decoration-line", decoration
    )
    expect(section.get_by_role("button", name="Remove lock…", exact=True)).to_have_css(
        "text-decoration-line", decoration
    )
    section.get_by_role("button", name="Change…", exact=True).click()
    expect(section.get_by_role("button", name="Cancel", exact=True)).to_have_css(
        "text-decoration-line", decoration
    )
    section.get_by_role("button", name="Cancel", exact=True).click()
    section.get_by_role("button", name="Lock now", exact=True).click()
    _expect_lock_screen(page)
    expect(page.get_by_role("button", name="Log out", exact=True)).to_have_css(
        "text-decoration-line", decoration
    )


def test_log_out_from_the_lock_screen(server: E2EServer, page: Page) -> None:
    server.push(snapshot_of())
    log_in_with_pin(page, server.url, server.pin.current)
    open_settings(page)
    _turn_on_lock(page)
    page.get_by_role("group", name="Screen lock").get_by_role("button", name="Lock now").click()
    _expect_lock_screen(page)

    page.get_by_role("button", name="Log out", exact=True).click()

    expect(page).to_have_url(server.url + "/#/login")
    expect(page.get_by_role("button", name="Log in", exact=True)).to_be_visible()


def test_no_screen_lock_with_login_off(make_server: Callable[..., E2EServer], page: Page) -> None:
    server = make_server(auth_enabled=False)
    server.push(snapshot_of())
    page.goto(server.url)
    expect(page.get_by_text("No repositories.")).to_be_visible()

    open_settings(page)

    expect(page.get_by_role("group", name="This session")).to_be_visible()
    expect(page.get_by_role("group", name="Screen lock")).to_have_count(0)


def test_five_wrong_pins_land_on_the_login_view_with_the_reason(
    make_server: Callable[..., E2EServer], page: Page, browser_errors: BrowserErrors
) -> None:
    browser_errors.expect(
        "console", "Failed to load resource: the server responded with a status of 403", times=4
    )
    browser_errors.expect(
        "console", "Failed to load resource: the server responded with a status of 401", times=1
    )
    clock = FakeClock()
    server = make_server(clock=clock, monotonic=clock.monotonic)
    server.push(snapshot_of())
    # The browser's clock too, so the Unlock countdown can be run through.
    page.clock.install()
    log_in_with_pin(page, server.url, server.pin.current)
    open_settings(page)
    _turn_on_lock(page)
    page.get_by_role("group", name="Screen lock").get_by_role("button", name="Lock now").click()
    _expect_lock_screen(page)
    pin = page.get_by_label("PIN", exact=True)

    for left in (4, 3, 2, 1):
        pin.fill("1357")
        page.get_by_role("button", name="Unlock", exact=True).click()
        expect(page.get_by_role("alert")).to_have_text(
            f"Wrong PIN. {left} attempt{'s' if left > 1 else ''} left"
            " before this device is logged out."
        )
        if left < 4:
            pin.fill("1357")
            expect(
                page.get_by_role("button", name=re.compile(r"^Try again in \d+ s$"))
            ).to_be_disabled()
        clock.advance(timedelta(seconds=10))
        page.clock.run_for(10_000)

    pin.fill("1357")
    page.get_by_role("button", name="Unlock", exact=True).click()

    expect(page).to_have_url(re.compile(r"#/login\?reason=pin_lockout$"))
    expect(page.get_by_text("This device was logged out after 5 wrong PINs.")).to_be_visible()
    expect(page.get_by_role("button", name="Log in", exact=True)).to_be_visible()


def test_an_idle_dashboard_ends_on_the_lock_screen(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    clock = _ShiftedClock()
    server = make_server(clock=clock)
    server.push(snapshot_of())
    log_in_with_pin(page, server.url, server.pin.current)
    open_settings(page)
    _turn_on_lock(page)
    # Fake the browser's timers too, so the idle check does not take five real minutes.
    page.clock.install()
    page.mouse.move(40, 40)
    page.mouse.move(60, 60)
    page.wait_for_timeout(
        200
    )  # timing-policy: Drive installed fake browser clock before idle check.
    expect(page.get_by_role("heading", name="Settings", exact=True)).to_be_visible()

    clock.offset = timedelta(seconds=301)
    page.clock.fast_forward(302_000)

    _expect_lock_screen(page)
    page.get_by_label("PIN", exact=True).fill("2468")
    page.get_by_role("button", name="Unlock", exact=True).click()
    expect(page.get_by_role("heading", name="Settings", exact=True)).to_be_visible()


def test_tabs_of_one_browser_follow_each_others_lock(
    server: E2EServer, context: BrowserContext, page: Page, browser_errors: BrowserErrors
) -> None:
    server.push(snapshot_of())
    log_in_with_pin(page, server.url, server.pin.current)
    open_settings(page)
    _turn_on_lock(page)
    other = context.new_page()
    other.goto(server.url + "/#/")
    expect(
        other.get_by_role("banner").get_by_role("heading", name="JailBee", exact=True)
    ).to_be_visible()

    page.get_by_role("group", name="Screen lock").get_by_role("button", name="Lock now").click()

    _expect_lock_screen(page)
    _expect_lock_screen(other)

    other.get_by_label("PIN", exact=True).fill("2468")
    other.get_by_role("button", name="Unlock", exact=True).click()

    expect(other.get_by_role("banner")).to_be_visible()
    expect(page.get_by_role("heading", name="JailBee is locked", exact=True)).to_have_count(0)
    expect(page.get_by_role("heading", name="Settings", exact=True)).to_be_visible()
    # Data resumed on the unlocked tab's own connection: a new snapshot reaches it.
    server.push(snapshot_of())
    expect(other.get_by_text("No repositories.")).to_be_visible()


def test_an_unlock_the_server_never_saw_the_lock_of_opens_the_tab(
    make_server: Callable[..., E2EServer], context: BrowserContext, page: Page
) -> None:
    """#289: with no periodic look at the lock, only the test makes the server look."""
    server = make_server(lock_poll_seconds=3600, front_page_refresh_seconds=None)
    server.push(snapshot_of())
    received: list[str] = []
    page.on(
        "websocket",
        lambda ws: ws.on("framereceived", lambda frame: received.append(json.loads(frame)["type"])),
    )
    log_in_with_pin(page, server.url, server.pin.current)
    open_settings(page)
    _turn_on_lock(page)
    token = page.evaluate("localStorage.getItem('jailbee.token')")
    lock_now = page.get_by_role("group", name="Screen lock").get_by_role("button", name="Lock now")
    received.clear()
    with page.expect_response(
        lambda r: r.url.endswith("/api/session/lock") and r.json()["state"] == "locked"
    ):
        lock_now.click()
    _expect_lock_screen(page)

    unlocked = context.request.post(
        server.url + "/api/session/lock/unlock",
        data={"pin": "2468"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert unlocked.ok, unlocked.text()
    server.push(snapshot_of(repo_group("alpha")))

    expect(page.get_by_role("heading", name="Settings", exact=True)).to_be_visible()
    expect(page).to_have_url(server.url + "/#/settings")
    assert "locked" not in received, "the server saw the lock: this was not the quick unlock"
    # What the tab dropped at the lock screen has come afresh.
    page.goto(server.url + "/#/")
    expect(page.get_by_text("alpha", exact=True).first).to_be_visible()


def test_lock_now_stays_in_settings_and_ends_on_the_lock_screen(
    server: E2EServer, page: Page
) -> None:
    server.push(snapshot_of())
    log_in_with_pin(page, server.url, server.pin.current)
    quick = page.get_by_role("button", name="Quick settings")
    panel = page.get_by_role("dialog", name="Quick settings")

    quick.click()
    expect(panel.get_by_role("button", name="Settings", exact=True)).to_be_visible()
    expect(panel.get_by_role("button", name="Lock now")).to_have_count(0)
    page.keyboard.press("1")
    expect(panel).to_be_visible()
    page.keyboard.press("Escape")

    page.get_by_role("button", name="JailBee", exact=True).click()
    global_menu = page.get_by_role("dialog", name="JailBee")
    expect(global_menu.get_by_role("button", name="Keyboard shortcuts")).to_be_visible()
    page.keyboard.press("Escape")

    open_settings(page)
    _turn_on_lock(page)
    quick.click()
    expect(panel.get_by_role("button", name="Lock now")).to_have_count(0)
    page.keyboard.press("Escape")
    lock_now = page.get_by_role("group", name="Screen lock").get_by_role("button", name="Lock now")
    expect(lock_now).to_be_visible()
    lock_now.click()

    _expect_lock_screen(page)
    page.get_by_label("PIN", exact=True).fill("2468")
    page.get_by_role("button", name="Unlock", exact=True).click()
    expect(page).to_have_url(server.url + "/#/settings")


def test_change_the_pin_then_unlock_with_the_new_one(
    server: E2EServer, page: Page, browser_errors: BrowserErrors
) -> None:
    browser_errors.expect(
        "console", "Failed to load resource: the server responded with a status of 403", times=2
    )
    server.push(snapshot_of())
    log_in_with_pin(page, server.url, server.pin.current)
    open_settings(page)
    _turn_on_lock(page)
    section = page.get_by_role("group", name="Screen lock")
    section.get_by_role("button", name="Change…").click()

    section.get_by_label("Current PIN").fill("1357")
    section.get_by_label("New PIN", exact=True).fill("9753")
    section.get_by_label("Repeat new PIN").fill("9753")
    section.get_by_role("button", name="Save").click()
    expect(section.get_by_text("Wrong PIN. 4 attempts left")).to_be_visible()

    section.get_by_label("Current PIN").fill("2468")
    section.get_by_label("New PIN", exact=True).fill("9753")
    section.get_by_label("Repeat new PIN").fill("9753")
    section.get_by_role("button", name="Save").click()
    expect(section.get_by_role("button", name="Lock now")).to_be_visible()
    section.get_by_role("button", name="Lock now").click()
    _expect_lock_screen(page)
    pin = page.get_by_label("PIN", exact=True)
    pin.fill("2468")
    page.get_by_role("button", name="Unlock", exact=True).click()
    expect(page.get_by_role("alert")).to_contain_text("Wrong PIN")

    pin.fill("9753")
    page.get_by_role("button", name="Unlock", exact=True).click()

    expect(page).to_have_url(server.url + "/#/settings")


def test_remove_the_lock_hides_lock_now(
    server: E2EServer, page: Page, browser_errors: BrowserErrors
) -> None:
    server.push(snapshot_of())
    log_in_with_pin(page, server.url, server.pin.current)
    open_settings(page)
    _turn_on_lock(page)
    section = page.get_by_role("group", name="Screen lock")

    section.get_by_role("button", name="Remove lock…").click()
    section.get_by_label("Current PIN").fill("2468")
    section.get_by_role("button", name="Remove lock", exact=True).click()

    expect(section.get_by_role("button", name="Lock now")).to_have_count(0)
    expect(section.get_by_role("button", name="Turn on lock")).to_be_visible()


def test_a_reload_of_an_unlocked_page_with_a_lock_does_not_lock_it(
    server: E2EServer, page: Page
) -> None:
    """Story 12: a reload (a PWA restart, an update) is not a lock."""
    server.push(snapshot_of())
    log_in_with_pin(page, server.url, server.pin.current)
    open_settings(page)
    _turn_on_lock(page)

    page.reload()

    expect(page.get_by_role("heading", name="Settings", exact=True)).to_be_visible()
    expect(
        page.get_by_role("group", name="Screen lock").get_by_text("On · locks after 5 minutes idle")
    ).to_be_visible()
    expect(page.get_by_role("heading", name="JailBee is locked", exact=True)).to_have_count(0)
    expect(page).to_have_url(server.url + "/#/settings")
