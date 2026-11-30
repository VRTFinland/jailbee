"""Maximized container details retain navigation and chart geometry.

The touch sheet's maximize/restore round trip and a card laid out under a
resting pointer are ContainerCard.test.ts cases.
"""

from playwright.sync_api import Page, expect

from tests.web_fakes import container, repo_group, snapshot_of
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
