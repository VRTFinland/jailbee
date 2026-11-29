"""Front-page snapshots and reconnects through the real server and browser."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

import pytest
from playwright.sync_api import Browser, Locator, Page, WebSocketRoute, expect

from tests.follower_fixture import CLAUDE, FOLLOWER, WRAPPER, gather
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.browser_errors import BrowserErrors
from tests_e2e.flows import log_in_with_pin, open_settings, open_settings_overlay
from tests_e2e.server import E2EServer

if TYPE_CHECKING:
    from pathlib import Path


def expect_refused_reconnect(server: E2EServer, errors: BrowserErrors) -> re.Pattern[str]:
    refused = re.compile(
        rf"WebSocket connection to 'ws://127\.0\.0\.1:{server.port}/api/ws' failed: "
        r"Error in connection establishment: net::ERR_CONNECTION_REFUSED"
    )
    errors.expect("console", refused, at_least=1)
    return refused


@pytest.mark.parametrize("theme", ["light", "dark", "eink"])
def test_front_page_rows_match_gallery_primitives(
    server: E2EServer, logged_in: Page, theme: str
) -> None:
    page = logged_in
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    page.evaluate("t => localStorage.setItem('jailbee.theme', t)", theme)
    page.reload()
    row = page.get_by_role("listitem").filter(has=page.get_by_role("link", name="main", exact=True))
    expect(row).to_be_visible()
    row_look = row.evaluate(
        "el => { const s = getComputedStyle(el); return [s.borderRadius, "
        "s.backgroundColor, s.borderColor] }"
    )
    page.goto(f"{server.url}/#/ui")
    label = {"light": "Light", "dark": "Dark", "eink": "E-ink"}[theme]
    panel = page.get_by_role(
        "region", name=f"JailBee palette, {label} theme, normal profile", exact=True
    )
    reference_row = panel.get_by_role("listitem").filter(has_text="fix-issue-165").first
    assert row_look == reference_row.evaluate(
        "el => { const s = getComputedStyle(el); return [s.borderRadius, "
        "s.backgroundColor, s.borderColor] }"
    )


def test_front_page_card_columns_and_phone_overflow(server: E2EServer, logged_in: Page) -> None:
    server.push(
        snapshot_of(
            repo_group("work", *(container(f"work-{n}", "work") for n in ("one", "two", "three")))
        )
    )
    rows = logged_in.get_by_role("listitem")
    expect(rows).to_have_count(3)
    logged_in.set_viewport_size({"width": 1280, "height": 844})
    first, second = rows.nth(0).bounding_box(), rows.nth(1).bounding_box()
    assert first and second
    assert second["x"] > first["x"] and second["y"] == first["y"]
    logged_in.set_viewport_size({"width": 390, "height": 844})
    first, second = rows.nth(0).bounding_box(), rows.nth(1).bounding_box()
    assert first and second
    assert second["y"] > first["y"]
    assert logged_in.evaluate("document.documentElement.scrollWidth <= innerWidth")


@pytest.mark.parametrize("width", [360, 390, 1280])
@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_card_sparklines_are_inspectable_without_navigation(
    server: E2EServer, logged_in: Page, width: int, profile: str
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.evaluate("p => document.documentElement.dataset.profile = p", profile)
    server.push(
        snapshot_of(
            repo_group(
                "work", container("work-main", "work", cpu_percent=980, memory_usage=12 * 1024**3)
            )
        )
    )
    row = page.locator('[data-container="work-main"]')
    cpu = row.get_by_role("button", name=re.compile("CPU history"))
    mem = row.get_by_role("button", name=re.compile("MEM history"))
    expect(cpu).to_be_visible()
    expect(mem).to_be_visible()
    # Server action menus can arrive between two separate measurements and move
    # the card, so read both plots in one layout pass.
    box, mem_box = cpu.evaluate(
        """(el, other) => [el, other].map(node => {
            const r = node.getBoundingClientRect();
            return {x: r.x, y: r.y, width: r.width, height: r.height};
        })""",
        mem.element_handle(),
    )
    scale = page.evaluate("parseFloat(getComputedStyle(document.documentElement).zoom)")
    assert box and mem_box and box["height"] >= 44 * scale - 0.1
    assert box["width"] >= 44 * scale - 0.1
    assert abs(box["y"] - mem_box["y"]) < 2
    url = page.url
    cpu.hover(position={"x": 10, "y": 22})
    expect(row.locator("output").first).to_contain_text("980 %")
    cpu.focus()
    page.keyboard.press("ArrowRight")
    expect(row.locator("output").first).to_contain_text("980 %")
    page.keyboard.press("Enter")
    expect(row.get_by_role("table", name="CPU history")).to_be_visible()
    assert page.url == url
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    bounds = row.get_by_role("table", name="CPU history").bounding_box()
    assert bounds and bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= width
    page.keyboard.press("Escape")
    expect(row.get_by_role("table", name="CPU history")).to_have_count(0)
    expect(cpu).to_be_focused()
    cpu.click()
    page.mouse.click(width - 5, 800)
    expect(row.get_by_role("table", name="CPU history")).to_have_count(0)


def test_dark_eink_gallery_indicators_have_accessible_background(
    server: E2EServer, logged_in: Page
) -> None:
    logged_in.goto(f"{server.url}/#/ui")
    panel = logged_in.get_by_role(
        "region", name="Blue palette, Dark theme, e-ink profile", exact=True
    )
    for selector in (
        '[data-load="ok"]',
        '[data-load="mid"]',
        '[data-load="hi"]',
        ".git-ahead",
        ".git-behind",
        ".fact-pill.pr",
        ".metric.network",
    ):
        indicator = panel.locator(selector).first
        expect(indicator).to_be_visible()
        assert indicator.evaluate("""el => {
        const c = getComputedStyle(el); const parse = s => s.match(/\\d+/g).slice(0, 3).map(Number);
        const lum = s => {
            const x = parse(s).map(v => {
                v /= 255; return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4
            });
            return .2126*x[0]+.7152*x[1]+.0722*x[2];
        };
        const a = lum(c.color), b = lum(c.backgroundColor);
        return (Math.max(a,b)+.05)/(Math.min(a,b)+.05) >= 4.5;
    }""")


def test_quiet_repository_footer_shows_all_and_changes_filter(
    server: E2EServer, logged_in: Page
) -> None:
    server.push(snapshot_of(repo_group("work", container("work-sleep", "work", state="Stopped"))))
    logged_in.evaluate("localStorage.setItem('jailbee.containerFilter', 'active')")
    logged_in.reload()
    footer = logged_in.locator("footer")
    expect(footer).to_contain_text("1 repository hidden · 1 quiet container · 1 stopped")
    expect(logged_in.get_by_role("link", name="sleep", exact=True)).to_have_count(0)
    footer.get_by_role("button", name="show all").click()
    expect(logged_in.get_by_role("link", name="sleep", exact=True)).to_be_visible()
    expect(footer).to_have_count(0)


def test_desktop_details_hover_focus_pin_and_dismiss(server: E2EServer, logged_in: Page) -> None:
    from jailbee.agent_status import AgentSummary, SessionMark
    from tests.web_fakes import START

    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 844})
    info = container(
        "work-main",
        "work",
        cpu_percent=380,
        cpu_limit="4",
        memory_usage=1048576,
        memory_limit="2GiB",
        base_image="Ubuntu test image",
        mode="clone",
        agent_status=(
            AgentSummary(
                "agent",
                "waiting",
                START,
                None,
                2,
                sessions=(
                    SessionMark("waiting", START, "one", "Review migration"),
                    SessionMark("busy", START, "two", "Run focused tests"),
                ),
            ),
        ),
    )
    server.push(snapshot_of(repo_group("work", info)))
    ring = page.get_by_role("button", name="Show details for main", exact=True)
    expect(ring).to_be_visible()
    page.mouse.move(1200, 800)
    page.get_by_role("link", name="main", exact=True).focus()
    page.wait_for_timeout(850)
    expect(page.get_by_role("dialog", name="main", exact=True)).to_have_count(0)
    page.keyboard.press("Shift+Tab")
    expect(ring).to_be_focused()
    expect(ring).to_have_css("outline-style", "solid")
    page.keyboard.press("Escape")
    assert ring.evaluate("el => el.closest('a') === null")
    row = page.locator('[data-container="work-main"]')
    row.hover()
    panel = page.get_by_role("dialog", name="main", exact=True)
    expect(panel).to_be_visible()
    expect(panel.get_by_text("Review migration", exact=True)).to_be_visible()
    expect(panel.get_by_text("Run focused tests", exact=True)).to_be_visible()
    expect(panel.get_by_text("CPU: 380 % · limit 400 %", exact=True)).to_be_visible()
    expect(
        panel.get_by_text("Uptime: unknown age · Base image: Ubuntu test image", exact=True)
    ).to_be_visible()
    cpu_graph = panel.get_by_role("img", name=re.compile("CPU history"))
    mem_graph = panel.get_by_role("img", name=re.compile("MEM history"))
    cpu_box, mem_box = cpu_graph.bounding_box(), mem_graph.bounding_box()
    assert cpu_box and mem_box
    assert abs(cpu_box["y"] - mem_box["y"]) < 2
    assert cpu_box["x"] + cpu_box["width"] <= mem_box["x"]
    # Keep the hover-open panel alive while the viewport moves under the pointer.
    panel.get_by_role("button", name="Close container details").focus()
    page.clock.install()
    page.set_viewport_size({"width": 250, "height": 844})
    page.clock.run_for(500)
    page.clock.resume()
    cpu_box, mem_box = cpu_graph.bounding_box(), mem_graph.bounding_box()
    assert cpu_box and mem_box
    assert mem_box["y"] > cpu_box["y"] + cpu_box["height"]
    page.set_viewport_size({"width": 1280, "height": 844})
    page.keyboard.press("Escape")
    page.mouse.move(1200, 800)
    row.hover()
    expect(panel).to_be_visible()
    panel.hover()
    page.wait_for_timeout(450)
    expect(panel).to_be_visible()
    page.mouse.move(1200, 800)
    expect(panel).to_have_count(0)
    row.hover()
    expect(panel).to_be_visible()
    ring.click()
    expect(ring).to_have_attribute("aria-pressed", "true")
    expect(panel.get_by_role("img", name="Pinned")).to_be_visible()
    page.mouse.move(1200, 800)
    page.wait_for_timeout(450)
    expect(panel).to_be_visible()
    page.keyboard.press("Escape")
    expect(panel).to_have_count(0)
    page.keyboard.press("Tab")
    page.keyboard.press("Shift+Tab")
    expect(panel).to_be_visible()
    page.keyboard.press("Tab")
    expect(panel.get_by_role("button", name="Maximize container details")).to_be_focused()
    page.keyboard.press("Tab")
    expect(panel.get_by_role("button", name="Close container details")).to_be_focused()
    # Reopening issues a fresh query: wait for its keyboard target, not only
    # the popover shell (which is visible while details are still loading).
    cpu_history = panel.get_by_role("img", name=re.compile("CPU history"))
    expect(cpu_history).to_be_visible()
    page.keyboard.press("Tab")
    expect(cpu_history).to_be_focused()
    page.wait_for_timeout(450)
    expect(panel).to_be_visible()
    # The heading's name also carries its repository actions menu when commands are on.
    page.get_by_role("heading", name=re.compile(r"^work 1 waiting")).click()
    expect(panel).to_have_count(0)
    ring.focus()
    expect(panel).to_be_visible()
    expect(panel.get_by_role("link", name="Open container")).to_have_attribute(
        "href", "#/containers/work-main"
    )
    page.keyboard.press("Escape")


@pytest.mark.parametrize("width", [390, 1024])
def test_touch_ring_opens_a_bottom_sheet_even_on_wide_tablets(
    server: E2EServer, browser: Browser, width: int
) -> None:
    server.push(
        snapshot_of(repo_group("work", container("work-main", "work", base_image="Touch image")))
    )
    context = browser.new_context(has_touch=True, viewport={"width": width, "height": 844})
    try:
        page = context.new_page()
        log_in_with_pin(page, server.url, server.pin.current)
        assert page.evaluate("matchMedia('(pointer: coarse)').matches")
        ring = page.get_by_role("button", name="Show details for main", exact=True)
        box = ring.bounding_box()
        assert box and box["width"] >= 44 and box["height"] >= 44
        drawn = ring.evaluate(
            "el => { const s = getComputedStyle(el, '::before'); "
            "return [parseFloat(s.width), parseFloat(s.height)]; }"
        )
        assert 26 <= drawn[0] <= 30 and 26 <= drawn[1] <= 30
        assert ring.evaluate("el => !el.closest('a')")
        ring.tap()
        panel = page.get_by_role("dialog", name="main", exact=True)
        expect(panel).to_have_attribute("aria-modal", "true")
        expect(
            panel.get_by_text("Uptime: unknown age · Base image: Touch image", exact=True)
        ).to_be_visible()
        # Wait for the actual primitive's entry motion before checking its edge.
        expect(panel).to_have_css("transform", "none")
        bounds = panel.bounding_box()
        assert bounds and abs(bounds["y"] + bounds["height"] - 844) < 2
        assert bounds["width"] == width and bounds["y"] > 0
        expect(page.get_by_role("dialog")).to_have_count(1)
        page.keyboard.press("Tab")
        assert panel.evaluate("el => el.contains(document.activeElement)")
        page.keyboard.press("Escape")
        expect(panel).to_have_count(0)
        expect(ring).to_be_focused()
        page.wait_for_timeout(450)
        expect(panel).to_have_count(0)
        ring.tap()
        expect(panel).to_be_visible()
        panel.get_by_role("button", name="Close container details").tap()
        expect(panel).to_have_count(0)
        expect(ring).to_be_focused()
        expect(page.locator("body")).not_to_have_css("pointer-events", "none")
        expect(page.locator("body")).not_to_have_css("overflow", "hidden")
        row = page.locator('[data-container="work-main"]')
        value = row.get_by_label(re.compile(r"^CPU (?:unknown|[0-9])")).bounding_box()
        assert value
        page.touchscreen.tap(value["x"] + value["width"] / 2, value["y"] + value["height"] / 2)
        expect(page).to_have_url(re.compile(r"#/containers/work-main$"))
    finally:
        context.close()


def test_card_fields_persist_across_reload_and_devices_and_update_open_details(
    server: E2EServer, logged_in: Page, browser: Browser
) -> None:
    from jailbee.agent_status import AgentSummary, SessionMark
    from tests.web_fakes import START

    server.push(
        snapshot_of(
            repo_group(
                "work",
                container(
                    "work-main",
                    "work",
                    cpu_percent=380,
                    cpu_limit="4",
                    base_image="Shared image",
                    agent_status=(
                        AgentSummary(
                            "agent",
                            "waiting",
                            START,
                            None,
                            1,
                            sessions=(SessionMark("waiting", START, "one", "Full task payload"),),
                        ),
                    ),
                ),
            )
        )
    )
    desktop = logged_in
    desktop.set_viewport_size({"width": 1280, "height": 844})
    context = browser.new_context(has_touch=True, viewport={"width": 390, "height": 844})
    try:
        phone = context.new_page()
        details_frames: list[dict[str, object]] = []

        def observe_details(route: WebSocketRoute) -> None:
            upstream = route.connect_to_server()

            def receive(message: str | bytes) -> None:
                payload = json.loads(message)
                if payload.get("type") == "container_details":
                    details_frames.append(payload)
                route.send(message)

            upstream.on_message(receive)

        phone.route_web_socket("**/api/ws", observe_details)
        log_in_with_pin(phone, server.url, server.pin.current)
        phone.get_by_role("button", name="Show details for main", exact=True).tap()
        sheet = phone.get_by_role("dialog", name="main", exact=True)
        expect(sheet.get_by_text("Full task payload", exact=True)).to_be_visible()
        open_settings(desktop)
        desktop.get_by_role("switch", name="CPU on Card", exact=True).click()
        for field in ("Agent activity", "CPU", "Metadata"):
            control = desktop.get_by_role("switch", name=f"{field} in Popup", exact=True)
            expect(control).to_be_enabled()
            control.click()
            expect(control).to_have_attribute("aria-checked", "false")
        expect(sheet.get_by_text("Full task payload", exact=True)).to_have_count(0)
        expect(sheet.get_by_role("img", name=re.compile("CPU history"))).to_have_count(0)
        expect(sheet.get_by_text(re.compile("Base image:"))).to_have_count(0)
        expect(sheet.get_by_role("img", name=re.compile("MEM history"))).to_be_visible()
        desktop.reload()
        expect(desktop.get_by_role("switch", name="CPU on Card", exact=True)).to_have_attribute(
            "aria-checked", "false"
        )
        expect(
            desktop.get_by_role("switch", name="Metadata in Popup", exact=True)
        ).to_have_attribute("aria-checked", "false")
        desktop.goto(f"{server.url}/#/")
        row = desktop.locator('[data-container="work-main"]')
        expect(row.get_by_label(re.compile("^CPU "))).to_have_count(0)
        desktop.get_by_role("button", name="Show details for main", exact=True).click()
        popup = desktop.get_by_role("dialog", name="main", exact=True)
        expect(popup).to_have_attribute("aria-modal", "false")
        expect(popup.get_by_role("img", name=re.compile("MEM history"))).to_be_visible()
        expect(popup.get_by_role("img", name=re.compile("CPU history"))).to_have_count(0)
        expect(popup.get_by_text("Full task payload", exact=True)).to_have_count(0)
        expect(popup.get_by_text(re.compile("Base image:"))).to_have_count(0)
        # A new document in the second browser reads server preferences, not localStorage.
        phone.reload()
        expect(
            phone.locator('[data-container="work-main"]').get_by_label(re.compile("^CPU "))
        ).to_have_count(0)
        phone.get_by_role("button", name="Show details for main", exact=True).tap()
        expect(sheet.get_by_text("Full task payload", exact=True)).to_have_count(0)
        expect(sheet.get_by_role("img", name=re.compile("CPU history"))).to_have_count(0)
        expect(sheet.get_by_text(re.compile("Base image:"))).to_have_count(0)
        # Inspect the real response: hidden fields still arrive, and settings
        # changes below cannot be satisfied by a stale details response.
        expect(sheet.get_by_role("img", name=re.compile("MEM history"))).to_be_visible()
        assert details_frames
        assert "Full task payload" in json.dumps(details_frames[-1])
        assert "Shared image" in json.dumps(details_frames[-1])
        before_reset = len(details_frames)
        # Reset in the first device updates the already-open sheet without a details refetch.
        open_settings(desktop)
        desktop.get_by_role("button", name="Reset to defaults", exact=True).click()
        expect(sheet.get_by_text("Full task payload", exact=True)).to_be_visible()
        expect(sheet.get_by_role("img", name=re.compile("CPU history"))).to_be_visible()
        expect(
            sheet.get_by_text("Uptime: unknown age · Base image: Shared image", exact=True)
        ).to_be_visible()
        assert len(details_frames) == before_reset
        sheet.get_by_role("button", name="Close container details").tap()
        expect(
            phone.locator('[data-container="work-main"]').get_by_label(
                re.compile(r"^CPU (?:unknown|[0-9])")
            )
        ).to_be_visible()
        desktop.goto(f"{server.url}/#/")
        desktop.get_by_role("button", name="Show details for main", exact=True).click()
        expect(popup.get_by_text("Full task payload", exact=True)).to_be_visible()
        expect(popup.get_by_role("img", name=re.compile("CPU history"))).to_be_visible()
    finally:
        context.close()


def test_card_renders_waiting_and_optional_facts(server: E2EServer, logged_in: Page) -> None:
    from datetime import timedelta

    from jailbee.agent_status import AgentSummary
    from jailbee.git_status import GitStatus
    from tests.web_fakes import START

    info = container(
        "work-main",
        "work",
        network="loose",
        pr_number=42,
        pr_state="draft",
        git_status=GitStatus("clean", "clean", "0", "conflict", unread_inbox=2),
        agent_status=(
            AgentSummary(
                agent="claude",
                state="waiting",
                since=START - timedelta(minutes=1),
                waiting_for=None,
                count=1,
            ),
        ),
    )
    server.push(snapshot_of(repo_group("work", info)))
    row = logged_in.get_by_role("listitem").filter(
        has=logged_in.get_by_role("link", name="main", exact=True)
    )
    expect(row.get_by_label("Pull request 42: draft")).to_be_visible()
    expect(row.get_by_label("2 unread inbox messages")).to_be_visible()
    expect(row.get_by_label("Conflict")).to_be_visible()
    expect(row.get_by_label("Network: loose")).to_be_visible()
    assert row.evaluate("el => getComputedStyle(el).backgroundColor") == row.evaluate(
        "el => { const s = getComputedStyle(el); const probe = document.createElement('span'); "
        "probe.style.backgroundColor = s.getPropertyValue('--md-surface-container-lowest'); "
        "el.append(probe); const color = getComputedStyle(probe).backgroundColor; "
        "probe.remove(); return color; }"
    )


def test_row_header_stays_above_cells_and_long_names_remain_readable(
    server: E2EServer, logged_in: Page
) -> None:
    name = "a-very-long-container-name-" * 6
    server.push(snapshot_of(repo_group("work", container(f"work-{name}", "work", state="Stopped"))))
    row = logged_in.get_by_role("listitem")
    for width in (1280, 390):
        logged_in.set_viewport_size({"width": width, "height": 844})
        link = row.get_by_role("link", name=name, exact=True)
        expect(link).to_be_visible()
        title = row.locator(".list-row-title")
        assert title.evaluate("el => el.scrollWidth <= el.clientWidth")
        assert title.evaluate("el => getComputedStyle(el).whiteSpace") != "nowrap"
        heading, cells = (
            row.locator(".heading").bounding_box(),
            row.locator(".metrics").bounding_box(),
        )
        assert heading and cells
        assert heading["y"] + heading["height"] <= cells["y"]
        assert logged_in.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_container_opens_from_row_metadata_not_only_its_name(
    server: E2EServer, logged_in: Page
) -> None:
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    row = logged_in.get_by_role("listitem").filter(
        has=logged_in.get_by_role("link", name="main", exact=True)
    )
    expect(row).to_be_visible()
    value = row.get_by_label(re.compile(r"^CPU (?:unknown|[0-9])")).bounding_box()
    assert value
    logged_in.mouse.click(value["x"] + value["width"] / 2, value["y"] + value["height"] / 2)
    expect(logged_in).to_have_url(re.compile(r"#/containers/work-main$"))


def test_snapshots_add_change_and_remove_containers_without_reloading(
    server: E2EServer, logged_in: Page
) -> None:
    navigations: list[str] = []
    logged_in.on("framenavigated", lambda frame: navigations.append(frame.url))
    expect(logged_in.get_by_text("No repositories.")).to_be_visible()

    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    main = logged_in.get_by_role("listitem").filter(
        has=logged_in.get_by_role("link", name="main", exact=True)
    )
    expect(main).to_be_visible()

    server.push(
        snapshot_of(
            repo_group(
                "work",
                container("work-main", "work", state="Stopped"),
                container("work-next", "work"),
            )
        )
    )
    expect(main.locator(".state-word")).to_have_text("stopped")
    expect(logged_in.get_by_role("link", name="next", exact=True)).to_be_visible()

    server.push(snapshot_of(repo_group("work", container("work-next", "work"))))
    expect(main).to_have_count(0)
    expect(logged_in.get_by_role("listitem")).to_have_count(1)

    server.push(snapshot_of(repo_group("work")))
    expect(logged_in.get_by_text("No containers.")).to_be_visible()
    expect(logged_in.get_by_role("listitem")).to_have_count(0)
    assert navigations == [], "snapshot updates must not navigate or reload the page"


def test_row_phases_have_distinct_icons_and_labels_in_the_eink_theme(
    server: E2EServer, logged_in: Page
) -> None:
    server.push(
        snapshot_of(
            repo_group(
                "work",
                container("work-boot", "work", job_kind="boot", job_phase="starting", job_pid=1),
                container(
                    "work-auto", "work", job_kind="autostart", job_phase="starting", job_pid=1
                ),
                container("work-build", "work", job_kind="create", job_phase="creating", job_pid=1),
                container("work-broken", "work", job_kind="create", job_phase="failed"),
                container("work-off", "work", state="Stopped"),
                container("work-running", "work"),
            )
        )
    )
    open_settings(logged_in)
    logged_in.get_by_role("radio", name="E-ink", exact=True).check()
    logged_in.get_by_role("link", name="JailBee").click()

    running = logged_in.get_by_role("listitem").filter(
        has=logged_in.get_by_role("link", name="running", exact=True)
    )
    expect(running).to_be_visible()
    expect(running.locator(".status-chip")).to_have_count(0)
    icons: set[str] = set()
    # The ring's distinct vector and visible state word remain legible without colour.
    for name, label in (
        ("boot", "booting"),
        ("auto", "autostart"),
        ("build", "job"),
        ("broken", "failed"),
        ("off", "stopped"),
    ):
        row = logged_in.get_by_role("listitem").filter(
            has=logged_in.get_by_role("link", name=name, exact=True)
        )
        expect(row).to_be_visible()
        expect(row.locator(".state-word")).to_have_text(label)
        ring = row.locator(".ring")
        expect(ring).to_be_visible()
        expect(ring).to_have_css("color", "rgb(0, 0, 0)")
        assert (
            ring.evaluate("el => getComputedStyle(el, '::before').borderTopColor") == "rgb(0, 0, 0)"
        )
        path = ring.locator("svg path")
        assert path.evaluate("el => el.getBBox().width > 0")
        icons.add(path.get_attribute("d") or "")
        expect(row).to_have_css("opacity", "1")
    assert len(icons) == 5


def test_connection_loss_shows_connecting_while_the_last_snapshot_stays_visible(
    server: E2EServer, logged_in: Page, browser_errors: BrowserErrors
) -> None:
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    main = logged_in.get_by_role("link", name="main", exact=True)
    expect(main).to_be_visible()
    expect(logged_in.get_by_text("Connecting…", exact=True)).to_have_count(0)
    refused = expect_refused_reconnect(server, browser_errors)

    with logged_in.expect_console_message(
        predicate=lambda message: refused.fullmatch(message.text) is not None
    ):
        server.stop()
    expect(logged_in.get_by_text("Connecting…", exact=True)).to_be_visible()
    expect(main).to_be_visible()
    server.start()
    expect(logged_in.get_by_text("Connecting…", exact=True)).to_have_count(0)


def test_server_restart_reconnects_to_current_state_without_reloading(
    server: E2EServer, logged_in: Page, browser_errors: BrowserErrors
) -> None:
    server.push(snapshot_of(repo_group("work", container("work-before", "work"))))
    expect(logged_in.get_by_role("link", name="before", exact=True)).to_be_visible()
    navigations: list[str] = []
    logged_in.on("framenavigated", lambda frame: navigations.append(frame.url))
    refused = expect_refused_reconnect(server, browser_errors)

    with logged_in.expect_console_message(
        predicate=lambda message: refused.fullmatch(message.text) is not None
    ):
        server.stop()
    # Change state while no browser is connected: the reconnect must fetch
    # the current snapshot, not just resume updates from the old socket.
    server.push(snapshot_of(repo_group("work", container("work-after", "work"))))
    server.start()

    expect(logged_in.get_by_role("link", name="after", exact=True)).to_be_visible()
    expect(logged_in.get_by_role("link", name="before", exact=True)).to_have_count(0)
    expect(logged_in.get_by_text("Connecting…", exact=True)).to_have_count(0)
    server.push(snapshot_of(repo_group("work", container("work-live-again", "work"))))
    expect(logged_in.get_by_role("link", name="live-again", exact=True)).to_be_visible()
    expect(logged_in.get_by_role("link", name="after", exact=True)).to_have_count(0)
    assert navigations == [], "an ordinary reconnect must not reload the page"


def test_protocol_mismatch_on_reconnect_reloads_the_page(server: E2EServer, page: Page) -> None:
    """Simulate a stale app without faking the server's upgrade handling.

    Forward every connection to the real server; only the reconnect's auth
    version is rewritten to -1. The actual 4002 close and browser reload stay
    real, and the reloaded document sends its normal current version again.
    """
    sockets: list[WebSocketRoute] = []
    closes: list[int | None] = []
    navigations: list[str] = []

    def connect(route: WebSocketRoute) -> None:
        upstream = route.connect_to_server()
        sockets.append(route)
        if len(sockets) != 2:
            return

        # Only the reconnect speaks an obsolete version. The real server
        # rejects it with 4002; after a document reload the client is current.
        def stale_auth(message: str | bytes) -> None:
            payload = json.loads(message)
            if payload["type"] == "auth":
                payload["v"] = -1
            upstream.send(json.dumps(payload))

        def closed(code: int | None, reason: str | None) -> None:
            closes.append(code)
            route.close(code=code, reason=reason)

        route.on_message(stale_auth)
        upstream.on_close(closed)

    page.route_web_socket("**/api/ws", connect)
    server.push(snapshot_of(repo_group("work", container("work-before", "work"))))
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.get_by_role("link", name="before", exact=True)).to_be_visible()
    page.on(
        "request",
        lambda request: (
            navigations.append(request.url) if request.resource_type == "document" else None
        ),
    )

    with page.expect_navigation(wait_until="load", timeout=10_000):
        sockets[0].close(code=1012, reason="Service restart")

    expect(page.get_by_role("link", name="before", exact=True)).to_be_visible()
    expect(page.get_by_text("Connecting…", exact=True)).to_have_count(0)
    open_settings_overlay(page)
    expect(page.get_by_label("Name shown in Settings")).to_have_value(re.compile(r"^Chrome on "))
    page.keyboard.press("Escape")
    server.push(snapshot_of(repo_group("work", container("work-live-after-reload", "work"))))
    expect(page.get_by_role("link", name="live-after-reload", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="before", exact=True)).to_have_count(0)
    assert closes[0] == 4002, "the real server must reject the stale protocol"
    assert len(sockets) == 3, "the reloaded document must establish a fresh connection"
    assert navigations == [f"{server.url}/"], "exactly one automatic document reload is needed"


def test_an_idle_agent_with_only_the_inbox_follower_reads_idle(
    server: E2EServer, logged_in: Page, tmp_path: Path
) -> None:
    """#146 ticket 38: the follower is not a background job, so not `shell`."""
    idle_root, busy_root = tmp_path / "idle", tmp_path / "busy"
    follower_only = [(1011, CLAUDE, "bash", WRAPPER), (1012, 1011, "python", FOLLOWER)]
    _, idle = gather(idle_root, "shell", follower_only, name="work-quiet", prefix="work")
    _, shell = gather(
        busy_root,
        "shell",
        [
            *follower_only,
            (
                1013,
                CLAUDE,
                "bash",
                (*WRAPPER[:2], WRAPPER[2].replace("jailbee inbox follow", "npm run dev")),
            ),
            (1014, 1013, "npm", ("npm", "run", "dev")),
        ],
        name="work-dev",
        prefix="work",
    )
    server.push(snapshot_of(repo_group("work", *idle.containers, *shell.containers)))

    def row(name: str) -> Locator:
        return logged_in.get_by_role("listitem").filter(
            has=logged_in.get_by_role("link", name=name, exact=True)
        )

    expect(row("quiet").locator(".state-word")).to_have_text("idle")
    expect(row("quiet")).not_to_contain_text("shell")
    expect(row("quiet")).not_to_contain_text("working")
    expect(row("dev").locator(".state-word")).to_have_text("shell")
