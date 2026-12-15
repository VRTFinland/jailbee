"""Container view navigation and browser history."""

import re

from playwright.sync_api import Page, expect

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.orchestration.view import ChildView
from jailbee.web.card_settings import save
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin, show_container_cards
from tests_e2e.server import E2EServer


def test_phone_details_summary_keeps_large_exception_count_and_tokens_visible(
    logged_in: Page, server: E2EServer
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 390, "height": 844})
    page.evaluate("localStorage.setItem('jailbee.interfaceScale', '125')")
    info = container(
        "work-main",
        "work",
        agent_status=(
            AgentSummary(
                "claude",
                "idle",
                None,
                None,
                1,
                sessions=(SessionMark("idle", fresh_tokens=1200000),),
            ),
        ),
        egress_extra=tuple(f"api-{i}.example.test" for i in range(12)),
    )
    child = container("work-child", "work", child=ChildView("work-main", "working", (), False, ()))
    server.push(snapshot_of(repo_group("work", info, child)))
    page.goto(f"{server.url}/#/containers/work-main")
    page.reload()
    summary = page.locator(".disclosure-detail")
    expect(summary).to_have_text(re.compile(r"^12 exceptions · Uptime .* · Tokens 1\.2M$"))
    expect(summary).to_contain_text("Tokens 1.2M")
    assert summary.evaluate("""el => {
        const range = document.createRange(); range.selectNodeContents(el);
        return range.getBoundingClientRect().width <= el.getBoundingClientRect().width + 1;
    }""")
    assert summary.evaluate(
        "el => el.getBoundingClientRect().right <= "
        "el.closest('button').getBoundingClientRect().right"
    )
    assert summary.evaluate("el => el.scrollHeight <= el.clientHeight")
    details_label = page.get_by_role("button", name=re.compile(r"^Details")).locator(
        ".disclosure-label"
    )
    children_label = page.get_by_role("button", name="Children (1)").locator("span").last
    assert details_label.evaluate(
        "el => getComputedStyle(el).fontFamily"
    ) == children_label.evaluate("el => getComputedStyle(el).fontFamily")


def test_container_view_route_survives_reload_and_browser_back(
    logged_in: Page, server: E2EServer
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1200, "height": 850})
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    page.get_by_role("link", name="main", exact=True).click()
    pane = page.get_by_role("complementary", name="Container details")
    pane.get_by_role("button", name="Open container", exact=True).click()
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
    table = page.get_by_role("table", name="Containers")
    expect(table.get_by_role("link", name="main", exact=True)).to_be_visible()
    page.go_forward()
    expect(details).to_have_attribute("aria-expanded", "false")
    details.click()
    expect(chart).to_be_visible()


def test_loose_network_link_keeps_attention_visible_with_details_closed(
    page: Page, server: E2EServer
) -> None:
    save(server.engine, None, [])
    server.push(snapshot_of(repo_group("work", container("work-main", "work", network="loose"))))
    log_in_with_pin(page, server.url, server.pin.current)
    show_container_cards(page)
    # The card's exceptions live behind the attention slot's icon (#267).
    page.get_by_role("button", name=re.compile(r"^1 exception: network loose")).click()
    page.get_by_role("button", name="Open egress settings", exact=True).click()
    expect(page.get_by_role("dialog", name="Egress for main")).to_be_visible()
    expect(page).to_have_url(f"{server.url}/#/")
    page.get_by_role("button", name="Close Egress").click()
    page.get_by_role("link", name="main", exact=True).click()
    expect(page.get_by_role("button", name=re.compile(r"^Details"))).to_have_attribute(
        "aria-expanded", "false"
    )
    expect(page.get_by_role("region", name="Needs attention")).to_contain_text(
        "Network: loose, no expiry"
    )
    expect(page.locator('[data-section="exceptions"]')).to_have_count(0)
