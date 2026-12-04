"""Container view navigation and browser history."""

from playwright.sync_api import Page, expect

from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.server import E2EServer


def test_container_view_route_survives_reload_and_browser_back(
    logged_in: Page, server: E2EServer
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1200, "height": 850})
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    page.get_by_role("link", name="main", exact=True).click()
    expect(page).to_have_url(f"{server.url}/#/containers/work-main")
    chart = page.get_by_role("img", name="CPU history", exact=False)
    expect(chart).to_be_visible()
    expect(page.locator("[data-container-panel]")).to_have_count(0)
    page.reload()
    expect(chart).to_be_visible()
    page.go_back()
    expect(page).to_have_url(f"{server.url}/#/")
    expect(page.get_by_role("link", name="main", exact=True)).to_be_visible()
    page.go_forward()
    expect(chart).to_be_visible()
