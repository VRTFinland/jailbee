"""Maximized container details retain navigation and chart geometry."""

from playwright.sync_api import Browser, Page, expect

from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


def test_maximized_details_navigation(logged_in: Page, server: E2EServer) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1200, "height": 850})
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    page.get_by_role("button", name="Show details for main", exact=True).click()
    dialog = page.get_by_role("dialog", name="main", exact=True)
    expect(dialog).to_be_visible()
    chart = dialog.get_by_role("img", name="CPU history", exact=False)
    expect(chart).to_be_visible()
    before = chart.bounding_box()
    dialog.get_by_role("button", name="Maximize container details").click()
    expect(dialog.get_by_role("button", name="Restore container details")).to_be_visible()
    page.evaluate("document.body.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true}))")
    expect(dialog.get_by_role("button", name="Restore container details")).to_be_visible()
    after = chart.bounding_box()
    assert before and after and after["height"] > before["height"]
    page.reload()
    dialog = page.get_by_role("dialog", name="main", exact=True)
    expect(dialog.get_by_role("button", name="Restore container details")).to_be_visible()
    page.keyboard.press("Escape")
    expect(dialog.get_by_role("button", name="Maximize container details")).to_be_visible()
    dialog.get_by_role("button", name="Maximize container details").click()
    page.go_back()
    expect(dialog.get_by_role("button", name="Maximize container details")).to_be_visible()


def test_touch_maximize_restores_sheet(browser: Browser, server: E2EServer) -> None:
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    context = browser.new_context(has_touch=True, viewport={"width": 390, "height": 844})
    try:
        page = context.new_page()
        log_in_with_pin(page, server.url, server.pin.current)
        page.get_by_role("button", name="Show details for main", exact=True).tap()
        dialog = page.get_by_role("dialog", name="main", exact=True)
        dialog.get_by_role("button", name="Maximize container details").tap()
        dialog.get_by_role("button", name="Restore container details").tap()
        expect(dialog).to_have_attribute("aria-modal", "true")
    finally:
        context.close()


def test_card_laid_out_under_resting_pointer_waits_for_movement(
    logged_in: Page, server: E2EServer
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 800, "height": 600})
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    page.get_by_role("link", name="work", exact=True).click()
    first = page.locator("[data-container]").first.bounding_box()
    assert first
    # Rest the pointer where the next card in the grid row will be laid out.
    page.mouse.move(first["x"] + first["width"] * 1.5 + 8, first["y"] + first["height"] / 2)
    hovered = "() => !!document.querySelector('[data-container]:hover')"
    assert not page.evaluate(hovered)
    server.push(
        snapshot_of(
            repo_group("work", container("work-main", "work"), container("work-aux", "work"))
        )
    )
    page.wait_for_function(hovered)
    page.wait_for_timeout(1200)  # Longer than the 800 ms hover-open delay.
    expect(page.locator(".details-popover")).to_have_count(0)
    page.mouse.move(first["x"] + first["width"] * 1.5 + 12, first["y"] + first["height"] / 2)
    expect(page.get_by_role("dialog", name="aux", exact=True)).to_be_visible()
