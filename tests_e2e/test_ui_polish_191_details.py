"""The container side panel lives in the route and maximises to the container view."""

import re

from playwright.sync_api import Page, expect

from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.server import E2EServer


def test_side_panel_route_survives_reload_and_maximises_to_the_container_view(
    logged_in: Page, server: E2EServer
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1200, "height": 850})
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    page.get_by_role("link", name="main", exact=True).click()
    dialog = page.get_by_role("dialog", name="main", exact=True)
    chart = dialog.get_by_role("img", name="CPU history", exact=False)
    expect(chart).to_be_visible()
    # An outside press leaves the docked panel open.
    page.evaluate("document.body.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true}))")
    expect(chart).to_be_visible()
    page.reload()
    expect(chart).to_be_visible()
    dialog.get_by_role("button", name="Open container view").click()
    expect(page).to_have_url(re.compile(r"#/containers/work-main$"))
    expect(page.get_by_role("dialog", name="main", exact=True)).to_have_count(0)
    page.go_back()
    expect(chart).to_be_visible()
    # Browser Back after opening from a card click closes the panel, leaving no stale entry.
    dialog.get_by_role("button", name="Close container details").click()
    expect(dialog).to_have_count(0)
    page.get_by_role("link", name="main", exact=True).click()
    expect(chart).to_be_visible()
    page.go_back()
    expect(dialog).to_have_count(0)
    expect(page).to_have_url(re.compile(r"#/$"))
