"""Front-page snapshots and reconnects through the real server and browser."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

import pytest
from playwright.sync_api import Browser, Page, WebSocketRoute, expect

from tests.load_env import scaled
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.browser_errors import BrowserErrors
from tests_e2e.flows import (
    log_in_with_pin,
    open_settings,
    open_settings_overlay,
    show_container_cards,
    wait_for_browser_event,
)
from tests_e2e.server import E2EServer

if TYPE_CHECKING:
    pass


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
    show_container_cards(page)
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
    show_container_cards(logged_in)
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


@pytest.mark.parametrize(
    ("width", "gutter", "overhang"), [(1280, 28, 0), (700, 28, 0), (390, 16, 8)]
)
def test_front_page_gutter_and_family_overhang(
    server: E2EServer, logged_in: Page, width: int, gutter: int, overhang: int
) -> None:
    from jailbee.orchestration.view import ChildView

    page = logged_in
    show_container_cards(page)
    parent = container("work-orch", repo="work")
    child = container(
        "work-task", repo="work", child=ChildView(parent.name, "working", (), False, ())
    )
    server.push(snapshot_of(repo_group("work", parent, child)))
    page.set_viewport_size({"width": width, "height": 800})
    family = page.locator('[data-family="work-orch"]')
    expect(family).to_be_visible()
    padding = page.locator(".page").evaluate(
        "el => { const s = getComputedStyle(el);"
        " return [parseFloat(s.paddingLeft), parseFloat(s.paddingRight)] }"
    )
    assert padding == [gutter, gutter]
    box = family.bounding_box()
    assert box
    # Rects are in zoomed pixels (the interface scale zooms the root).
    zoom = page.evaluate("parseFloat(getComputedStyle(document.documentElement).zoom) || 1")
    assert box["x"] / zoom == pytest.approx(gutter - overhang, abs=1)
    right = (box["x"] + box["width"]) / zoom
    available_right = width / zoom - gutter + overhang
    if overhang:
        assert right == pytest.approx(available_right, abs=1)
    else:
        assert right <= available_right + 1
    cards = family.get_by_role("listitem")
    expect(cards).to_have_count(2)
    # The family background overhangs on phones; the cards stay inside the page gutters.
    assert zoom == pytest.approx(0.9)
    card_width = min(377, width - 2 * gutter * zoom)
    for card in cards.all():
        card_box = card.bounding_box()
        assert card_box and card_box["width"] == pytest.approx(card_width, abs=1)


def test_dark_eink_gallery_indicators_have_accessible_background(
    server: E2EServer, logged_in: Page
) -> None:
    logged_in.goto(f"{server.url}/#/ui")
    panel = logged_in.get_by_role(
        "region", name="JailBee palette, Dark theme, e-ink profile", exact=True
    )
    for selector in (
        '[data-load="ok"]',
        '[data-conflict="predicted"] > svg',
        ".git-ahead",
        ".git-behind",
        ".metric.pr",
        ".extra",
        ".added",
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


def test_desktop_card_opens_container_view_with_details(server: E2EServer, logged_in: Page) -> None:
    from jailbee.agent_status import AgentSummary, SessionMark
    from tests.web_fakes import START

    page = logged_in
    show_container_cards(page)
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
    row = page.locator('[data-container="work-main"]')
    expect(row).to_be_visible()
    assert row.locator(".ring").count() == 0
    # Hovering, however long, opens nothing.
    row.hover()
    page.mouse.move(400, 300)
    row.hover()
    page.wait_for_timeout(1200)  # timing-policy: Observe that hover never opens a dialog.
    expect(page.get_by_role("dialog")).to_have_count(0)
    page.get_by_role("link", name="main", exact=True).click()
    expect(page).to_have_url(f"{server.url}/#/containers/work-main")
    expect(page.locator("[data-container-panel]")).to_have_count(0)
    details = page.get_by_role("button", name=re.compile(r"^Details "))
    expect(details).to_have_attribute("aria-expanded", "false")
    details.click()
    expect(page.get_by_text("Review migration", exact=True)).to_be_visible()
    expect(page.get_by_text("Run focused tests", exact=True)).to_be_visible()
    expect(page.get_by_text("CPU: 380 % · limit 400 %", exact=True)).to_be_visible()
    expect(
        page.get_by_text("Uptime: unknown age · Base image: Ubuntu test image", exact=True)
    ).to_be_visible()
    expect(page.get_by_role("img", name=re.compile("CPU history"))).to_be_visible()
    expect(page.get_by_role("img", name=re.compile("MEM history"))).to_be_visible()
    page.reload()
    expect(details).to_have_attribute("aria-expanded", "false")
    details.click()
    expect(page.get_by_text("Review migration", exact=True)).to_be_visible()
    expect(page.get_by_text("Details request timed out")).to_have_count(0)
    page.go_back()
    expect(page).to_have_url(f"{server.url}/#/")
    expect(page.get_by_role("link", name="main", exact=True)).to_be_visible()


def test_phone_tap_opens_container_view(server: E2EServer, browser: Browser) -> None:
    server.push(
        snapshot_of(repo_group("work", container("work-main", "work", base_image="Touch image")))
    )
    context = browser.new_context(has_touch=True, viewport={"width": 390, "height": 844})
    try:
        page = context.new_page()
        log_in_with_pin(page, server.url, server.pin.current)
        page.get_by_role("link", name="main", exact=True).tap()
        expect(page).to_have_url(f"{server.url}/#/containers/work-main")
        expect(page.locator("[data-container-panel]")).to_have_count(0)
        details = page.get_by_role("button", name=re.compile(r"^Details "))
        expect(details).to_have_attribute("aria-expanded", "false")
        details.tap()
        expect(
            page.get_by_text("Uptime: unknown age · Base image: Touch image", exact=True)
        ).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    finally:
        context.close()


def test_panel_fields_persist_across_devices_while_cards_and_reader_settings_stay(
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
    # Choices made on this device for the floating reader card.
    reader = {
        "jailbee.sessionContainerCard": "0",
        "jailbee.readerCardOpacity": "55",
        "jailbee.readerCardCollapsed.large": "1",
        "jailbee.readerCardPosition.large": '{"x":40,"y":60}',
    }
    read_reader = "keys => Object.fromEntries(keys.map(k => [k, localStorage.getItem(k)]))"
    desktop.evaluate(
        "entries => Object.entries(entries).forEach(([k, v]) => localStorage.setItem(k, v))",
        reader,
    )
    desktop.reload()
    show_container_cards(desktop)

    def card_text() -> str:
        """What the card shows: its text plus every accessible name on it."""
        card = desktop.locator('[data-container="work-main"]')
        expect(card.get_by_label(re.compile("^CPU "))).to_be_visible()
        expect(card.locator("[data-row-menu]")).to_be_visible()
        return str(
            card.evaluate(
                """el => el.innerText + [...el.querySelectorAll('[aria-label]')]
                    .map(part => part.getAttribute('aria-label')).join('|')"""
            )
        )

    card_before = card_text()
    assert "CPU" in card_before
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
        phone.get_by_role("link", name="main", exact=True).tap()
        expect(phone).to_have_url(f"{server.url}/#/containers/work-main")
        sheet = phone.locator(".page")
        phone.get_by_role("button", name=re.compile(r"^Details ")).tap()
        expect(sheet.get_by_text("Full task payload", exact=True)).to_be_visible()
        open_settings(desktop)
        expect(desktop.get_by_role("switch", name=re.compile(" on Card$"))).to_have_count(0)
        expect(desktop.get_by_label("Sync slot")).to_have_count(0)
        for field in ("Agent activity", "CPU", "Metadata"):
            control = desktop.get_by_role("switch", name=f"{field} in Panel", exact=True)
            expect(control).to_be_enabled()
            control.click()
            expect(control).to_have_attribute("aria-checked", "false")
        expect(sheet.get_by_text("Full task payload", exact=True)).to_have_count(0)
        expect(sheet.get_by_role("img", name=re.compile("CPU history"))).to_have_count(0)
        expect(sheet.get_by_text(re.compile("Base image:"))).to_have_count(0)
        expect(sheet.get_by_role("img", name=re.compile("MEM history"))).to_be_visible()
        desktop.reload()
        expect(
            desktop.get_by_role("switch", name="Metadata in Panel", exact=True)
        ).to_have_attribute("aria-checked", "false")
        desktop.goto(f"{server.url}/#/")
        assert card_text() == card_before
        desktop.get_by_role("link", name="main", exact=True).click()
        expect(desktop).to_have_url(f"{server.url}/#/containers/work-main")
        popup = desktop.locator(".page")
        desktop.get_by_role("button", name=re.compile(r"^Details ")).click()
        expect(popup.get_by_role("img", name=re.compile("MEM history"))).to_be_visible()
        expect(popup.get_by_role("img", name=re.compile("CPU history"))).to_have_count(0)
        expect(popup.get_by_text("Full task payload", exact=True)).to_have_count(0)
        expect(popup.get_by_text(re.compile("Base image:"))).to_have_count(0)
        # A new document in the second browser reads server preferences, not localStorage.
        # The container view remains open after reload.
        phone.reload()
        phone.get_by_role("button", name=re.compile(r"^Details ")).tap()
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
        phone.goto(f"{server.url}/#/")
        expect(
            phone.locator('[data-container="work-main"]').get_by_label(
                re.compile(r"^CPU (?:unknown|[0-9])")
            )
        ).to_be_visible()
        desktop.goto(f"{server.url}/#/")
        assert card_text() == card_before
        assert desktop.evaluate(read_reader, list(reader)) == reader
        desktop.get_by_role("link", name="main", exact=True).click()
        desktop.get_by_role("button", name=re.compile(r"^Details ")).click()
        expect(popup.get_by_text("Full task payload", exact=True)).to_be_visible()
        expect(popup.get_by_role("img", name=re.compile("CPU history"))).to_be_visible()
    finally:
        context.close()


def test_waiting_card_uses_the_attention_surface_colour(server: E2EServer, logged_in: Page) -> None:
    show_container_cards(logged_in)
    from datetime import timedelta

    from jailbee.agent_status import AgentSummary
    from tests.web_fakes import START

    info = container(
        "work-main",
        "work",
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
    expect(row.locator(".session-pill")).to_have_attribute("data-state", "waiting")
    assert row.evaluate("el => getComputedStyle(el).backgroundColor") == row.evaluate(
        "el => { const s = getComputedStyle(el); const probe = document.createElement('span'); "
        "probe.style.backgroundColor = s.getPropertyValue('--md-surface-container-lowest'); "
        "el.append(probe); const color = getComputedStyle(probe).backgroundColor; "
        "probe.remove(); return color; }"
    )


@pytest.mark.parametrize("card_width", [None, 300])
@pytest.mark.parametrize("width", [1280, 390])
def test_title_row_stays_on_one_line_with_a_long_name_cut_short(
    server: E2EServer, logged_in: Page, width: int, card_width: int | None
) -> None:
    show_container_cards(logged_in)
    from datetime import timedelta

    from jailbee.agent_status import AgentSummary, SessionMark
    from tests.web_fakes import START

    name = "a-very-long-container-name-" * 6
    sessions = (
        SessionMark("waiting", START - timedelta(minutes=6)),
        SessionMark("busy", START - timedelta(minutes=2)),
    )
    summary = AgentSummary("claude", "waiting", START, None, 2, sessions=sessions)
    server.push(
        snapshot_of(repo_group("work", container(f"work-{name}", "work", agent_status=(summary,))))
    )
    logged_in.set_viewport_size({"width": width, "height": 844})
    row = logged_in.get_by_role("listitem")
    expect(row.get_by_role("link", name=name, exact=True)).to_be_visible()
    if card_width:
        row.evaluate("(el, w) => { el.style.width = w + 'px' }", card_width)
    label = row.locator(".name")
    link = row.get_by_role("link", name=name, exact=True)
    assert (link.get_attribute("aria-description") or "").startswith(f"work-{name}\n")
    front = label.locator("span").first
    assert front.evaluate("el => el.scrollWidth > el.clientWidth > 0"), "the name is cut short"
    expect(front).to_have_css("text-overflow", "ellipsis")
    expect(label.locator("span").last).to_have_text(name[-7:])
    title = link.bounding_box()
    menu = row.get_by_role("button", name=re.compile("^Actions for")).bounding_box()
    pill = row.locator(".session-pill").first.bounding_box()
    box = row.bounding_box()
    assert title and menu and pill and box
    # Name, first pill and menu share one line, inside the card.
    centre = title["y"] + title["height"] / 2
    for other in (menu, pill):
        assert abs(other["y"] + other["height"] / 2 - centre) < pill["height"] / 2, (other, title)
    assert menu["x"] + menu["width"] <= box["x"] + box["width"]
    assert pill["x"] > title["x"]
    # The name keeps at least half the row's width for itself.
    trailing = row.locator(".header-end").bounding_box()
    assert trailing and trailing["width"] <= box["width"] / 2
    heights = row.locator(".session-pill").evaluate_all(
        "els => els.map(el => el.getBoundingClientRect().height)"
    )
    assert len(set(heights)) == 1, heights
    metrics = row.get_by_role("group", name="Usage", exact=True).bounding_box()
    assert metrics and title["y"] + title["height"] <= metrics["y"]
    assert logged_in.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_container_view_opens_from_row_metadata_not_only_its_name(
    server: E2EServer, logged_in: Page
) -> None:
    show_container_cards(logged_in)
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    row = logged_in.get_by_role("listitem").filter(
        has=logged_in.get_by_role("link", name="main", exact=True)
    )
    expect(row).to_be_visible()
    value = row.get_by_label(re.compile(r"^CPU (?:unknown|[0-9])")).bounding_box()
    assert value
    logged_in.mouse.click(value["x"] + value["width"] / 2, value["y"] + value["height"] / 2)
    expect(logged_in).to_have_url(f"{server.url}/#/containers/work-main?section=activity")
    expect(logged_in.get_by_role("figure", name=re.compile(r"^CPU:"))).to_be_visible()


def test_row_phases_have_distinct_icons_and_labels_in_the_eink_theme(
    server: E2EServer, logged_in: Page
) -> None:
    show_container_cards(logged_in)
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
    logged_in.get_by_role("switch", name="E-ink mode").click()
    logged_in.goto(f"{server.url}/#/")

    running = logged_in.get_by_role("listitem").filter(
        has=logged_in.get_by_role("link", name="running", exact=True)
    )
    expect(running).to_be_visible()
    # A running card's only chip is the icon-only one that opens its lifecycle actions.
    expect(running.locator(".status-chip")).to_have_count(1)
    expect(running.locator("[data-status-menu] .status-chip")).to_be_visible()
    icons: set[str] = set()
    # The phase's distinct vector and accessible name identify it without colour.
    # Work in progress is a spinner that stands still here, named by the operation.
    for name, operation in (
        ("boot", "Boot · starting"),
        ("auto", "Autostart · starting"),
        ("build", "Create · creating"),
    ):
        place = logged_in.locator(f'[data-container="work-{name}"] [data-phase-target]')
        expect(place).to_have_accessible_name(operation)
        expect(place.locator(".spinner")).to_be_visible()
        expect(place.locator(".spinner")).to_have_css("animation-name", "none")
    for name, label in (
        ("broken", "failed"),
        ("off", "stopped"),
    ):
        row = logged_in.get_by_role("listitem").filter(
            has=logged_in.get_by_role("link", name=name, exact=True)
        )
        expect(row).to_be_visible()
        phase = row.get_by_role("button", name=f"{label}, lifecycle of {name}", exact=True)
        expect(phase).to_be_visible()
        path = phase.locator("svg:visible path")
        assert path.evaluate("el => el.getBBox().width > 0")
        icons.add(path.get_attribute("d") or "")
        expect(row).to_have_css("opacity", "1")
    assert len(icons) == 2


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

    with page.expect_navigation(wait_until="load", timeout=scaled(10_000)):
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


@pytest.mark.parametrize("width", [320, 1280])
def test_repository_heading_keeps_its_height_when_action_menus_arrive(
    server: E2EServer, logged_in: Page, width: int
) -> None:
    # Menus arrive seconds after the snapshot on a large dashboard. A heading
    # that grows when its menu button appears shifts every card under an
    # e-ink page turn already in progress.
    page = logged_in
    show_container_cards(page)
    held: list[tuple[WebSocketRoute, str | bytes]] = []

    def connect(route: WebSocketRoute) -> None:
        upstream = route.connect_to_server()

        def backward(message: str | bytes) -> None:
            if json.loads(message).get("type") == "action_menus":
                held.append((route, message))
            else:
                route.send(message)

        route.on_message(upstream.send)
        upstream.on_message(backward)

    page.route_web_socket("**/api/ws", connect)
    page.set_viewport_size({"width": width, "height": 800})
    # A long name with its counts fills a phone-width heading, so the button
    # would wrap onto a line of its own.
    repo = "observability-pipeline-staging-eu"
    server.push(snapshot_of(repo_group(repo, container(f"{repo}-1", repo=repo))))
    page.reload()
    heading = page.locator(f'[data-repo="{repo}"] .repo-heading')
    expect(page.locator(f'[data-container="{repo}-1"]')).to_be_visible()
    page.wait_for_function("() => document.fonts.status === 'loaded'")
    wait_for_browser_event(page, lambda: bool(held), "action menus")
    assert held, "the action menus never arrived"
    card = page.locator(f'[data-container="{repo}-1"]')
    before, card_before = heading.bounding_box(), card.bounding_box()
    for route, message in held:
        route.send(message)
    menu = page.get_by_role("button", name=f"Actions for repository {repo}", exact=True)
    expect(menu).to_be_visible()
    expect(page.get_by_role("button", name="Actions for 1", exact=True)).to_be_visible()
    after, card_after = heading.bounding_box(), card.bounding_box()
    assert before is not None and after is not None
    assert card_before is not None and card_after is not None
    assert after["height"] == pytest.approx(before["height"], abs=0.5)
    assert card_after["height"] == pytest.approx(card_before["height"], abs=0.5)


def test_parallel_details_requests_share_one_socket(server: E2EServer, page: Page) -> None:
    from jailbee.web.protocol import PROTOCOL_VERSION

    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    responses: list[str] = []

    def connect(route: WebSocketRoute) -> None:
        upstream = route.connect_to_server()

        def outgoing(message: str | bytes) -> None:
            upstream.send(message)
            payload = json.loads(message)
            if payload.get("type") == "container_details" and not responses:
                for request_id in ("parallel-first", "parallel-second"):
                    upstream.send(
                        json.dumps(
                            {
                                "type": "container_details",
                                "v": PROTOCOL_VERSION,
                                "request_id": request_id,
                                "name": "work-main",
                            }
                        )
                    )

        def incoming(message: str | bytes) -> None:
            payload = json.loads(message)
            if payload.get("request_id") in ("parallel-first", "parallel-second"):
                responses.append(payload["request_id"])
            else:
                route.send(message)

        route.on_message(outgoing)
        upstream.on_message(incoming)

    page.route_web_socket("**/api/ws", connect)
    log_in_with_pin(page, server.url, server.pin.current)
    page.get_by_role("link", name="main", exact=True).dblclick()
    expect(page).to_have_url(f"{server.url}/#/containers/work-main")
    page.get_by_role("button", name=re.compile(r"^Details ")).click()
    expect(page.get_by_role("img", name=re.compile("CPU history"))).to_be_visible()
    wait_for_browser_event(page, lambda: len(responses) >= 2, "details replies", seconds=10)
    assert set(responses) == {"parallel-first", "parallel-second"}


def test_concurrent_details_views_remain_open_without_timeout(
    server: E2EServer, logged_in: Page, browser: Browser
) -> None:
    server.push(
        snapshot_of(
            repo_group("work", container("work-main", "work", base_image="Concurrent image"))
        )
    )
    panel_page = logged_in
    panel_page.get_by_role("link", name="main", exact=True).dblclick()
    expect(panel_page).to_have_url(f"{server.url}/#/containers/work-main")
    panel = panel_page.locator(".page")
    panel_page.get_by_role("button", name=re.compile(r"^Details ")).click()
    expect(panel.get_by_text(re.compile("Concurrent image"))).to_be_visible()
    context = browser.new_context()
    try:
        view = context.new_page()
        log_in_with_pin(view, server.url, server.pin.current)
        view.goto(f"{server.url}/#/containers/work-main")
        view.get_by_role("button", name=re.compile(r"^Details ")).click()
        expect(view.get_by_text(re.compile("Concurrent image")).first).to_be_visible()
        panel_page.wait_for_timeout(
            6500
        )  # timing-policy: Observe both requests beyond the former timeout.
        expect(panel.get_by_text(re.compile("Concurrent image"))).to_be_visible()
        expect(view.get_by_text(re.compile("Concurrent image")).first).to_be_visible()
        expect(panel_page.get_by_text("Details request timed out")).to_have_count(0)
        expect(view.get_by_text("Details request timed out")).to_have_count(0)
    finally:
        context.close()
