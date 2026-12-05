"""Container view navigation and browser history."""

import re

from playwright.sync_api import Page, expect

from jailbee.web.card_settings import save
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
    details = page.get_by_role("button", name=re.compile(r"^Details"))
    expect(details).to_have_attribute("aria-expanded", "false")
    chart = page.get_by_role("img", name="CPU history", exact=False)
    expect(chart).to_have_count(0)
    details.click()
    expect(chart).to_be_visible()
    expect(page.locator("[data-container-panel]")).to_have_count(0)
    page.reload()
    expect(details).to_have_attribute("aria-expanded", "false")
    details.click()
    expect(chart).to_be_visible()
    page.go_back()
    expect(page).to_have_url(f"{server.url}/#/")
    expect(page.get_by_role("link", name="main", exact=True)).to_be_visible()
    page.go_forward()
    expect(details).to_have_attribute("aria-expanded", "false")
    details.click()
    expect(chart).to_be_visible()


def test_loose_network_link_keeps_attention_visible_with_details_closed(
    logged_in: Page, server: E2EServer
) -> None:
    save(server.engine, None, [])
    server.push(snapshot_of(repo_group("work", container("work-main", "work", network="loose"))))
    page = logged_in
    page.reload()
    page.get_by_role("link", name="Network loose, no expiry", exact=True).click()
    expect(page).to_have_url(f"{server.url}/#/containers/work-main?section=attention")
    expect(page.get_by_role("button", name=re.compile(r"^Details"))).to_have_attribute(
        "aria-expanded", "false"
    )
    expect(page.get_by_role("region", name="Needs attention")).to_contain_text(
        "Network: loose, no expiry"
    )
    expect(page.locator('[data-section="exceptions"]')).to_have_count(0)
