"""Card metric popovers: CPU and memory figures open a one-metric history popover."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from typing import Literal

import pytest
from playwright.sync_api import Browser, Page, WebSocketRoute, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from tests.web_fakes import START, container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin, show_container_cards, wait_for_browser_event
from tests_e2e.server import E2EServer


def _push_history(server: E2EServer) -> None:
    for index in range(3):
        info = container(
            "work-main",
            "work",
            cpu_percent=10.0 * (index + 1),
            memory_usage=(100 + index * 50) * 1048576,
        )
        server.push(
            replace(
                snapshot_of(repo_group("work", info)),
                gathered_at=START + timedelta(seconds=index * 10),
            )
        )


def _card(page: Page):  # type: ignore[no-untyped-def]
    card = page.locator('[data-container="work-main"]')
    expect(card).to_be_visible()
    return card


def test_card_metrics_keep_hover_quiet_and_activate_directly(
    server: E2EServer, logged_in: Page
) -> None:
    _push_history(server)
    logged_in.set_viewport_size({"width": 1280, "height": 800})
    logged_in.goto(server.url)
    show_container_cards(logged_in)
    card = _card(logged_in)
    metric = card.locator('[data-resource-action="memory"]')
    metric.hover()
    logged_in.wait_for_timeout(600)  # timing-policy: exceed the old hover delay.
    expect(logged_in.locator('[data-metric-popover]')).to_have_count(0)
    metric.focus()
    expect(logged_in.locator('[data-metric-popover]')).to_have_count(0)
    expect(logged_in.get_by_role('tooltip')).to_have_text('Open resource history')
    logged_in.keyboard.press('Enter')
    expect(logged_in).to_have_url(f'{server.url}/#/containers/work-main?section=activity')


def test_long_press_opens_on_touch(server: E2EServer, browser: Browser) -> None:
    context = browser.new_context(has_touch=True, viewport={"width": 390, "height": 844})
    try:
        page = context.new_page()
        page.add_init_script("localStorage.setItem('jailbee.interfaceScale', '100')")
        log_in_with_pin(page, server.url, server.pin.current)
        _push_history(server)
        trigger = _card(page).locator("[data-metric-trigger]").first
        expect(trigger).to_be_visible()
        box = trigger.bounding_box()
        assert box
        cdp = context.new_cdp_session(page)
        point = {"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2}
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [point]})
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        expect(page.locator("[data-metric-popover]")).to_have_count(0)
        expect(page).to_have_url(f"{server.url}/#/containers/work-main?section=activity")
    finally:
        context.close()


@pytest.mark.parametrize("commands", ["full", "disabled"])
def test_status_long_press_shows_label_without_opening_card(
    make_server: Callable[..., E2EServer], browser: Browser, commands: Literal["full", "disabled"]
) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode=commands)))
    context = browser.new_context(has_touch=True, viewport={"width": 390, "height": 844})
    try:
        page = context.new_page()
        log_in_with_pin(page, server.url, server.pin.current)
        server.push(
            snapshot_of(repo_group("work", container("work-main", "work", state="Stopped")))
        )
        card = _card(page)
        # Snapshot cards precede their asynchronously loaded action menus. Wait
        # for the final trigger before starting a gesture across that render.
        if commands == "full":
            trigger = card.get_by_role("button", name="stopped, lifecycle of main", exact=True)
        else:
            trigger = card.get_by_role("img", name="stopped", exact=True)
        # Even with commands disabled, the separate card menu arrives later
        # and moves the chip. Measure only after its layout is stable.
        expect(card.get_by_role("button", name="Actions for main", exact=True)).to_be_visible()
        trigger.click(trial=True)
        box = trigger.bounding_box()
        assert box
        cdp = context.new_cdp_session(page)
        point = {"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2}
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [point]})
        tooltip = page.get_by_role("tooltip", include_hidden=True)
        expect(tooltip).to_have_text("stopped")
        expect(tooltip).to_be_visible()
        assert tooltip.evaluate("el => el.parentElement === document.body")
        url = page.url
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        page.wait_for_timeout(
            200
        )  # timing-policy: Observe that touch release does not open controls or navigate.
        assert page.url == url
        expect(page.get_by_role("menu")).to_have_count(0)
        expect(page.get_by_role("toolbar", name="Selected containers")).to_have_count(0)
    finally:
        context.close()


def test_status_long_press_survives_action_menus_arriving(
    server: E2EServer, browser: Browser
) -> None:
    context = browser.new_context(has_touch=True, viewport={"width": 390, "height": 844})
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

    try:
        page = context.new_page()
        page.route_web_socket("**/api/ws", connect)
        server.push(
            snapshot_of(repo_group("work", container("work-main", "work", state="Stopped")))
        )
        log_in_with_pin(page, server.url, server.pin.current)
        chip = _card(page).get_by_role("img", name="stopped", exact=True)
        expect(chip).to_be_visible()
        wait_for_browser_event(page, lambda: bool(held), "action menus")
        assert held, "the action menus never arrived"
        box = chip.bounding_box()
        assert box
        cdp = context.new_cdp_session(page)
        point = {"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2}
        assert chip.evaluate("(el, p) => el.contains(document.elementFromPoint(p.x, p.y))", point)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [point]})
        for route, message in held:
            route.send(message)
        expect(page.get_by_role("button", name="Actions for main", exact=True)).to_be_visible()
        tooltip = page.get_by_role("tooltip", include_hidden=True)
        expect(tooltip).to_have_text("stopped")
        expect(tooltip).to_be_visible()
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        expect(page.get_by_role("menu")).to_have_count(0)
        expect(page.get_by_role("toolbar", name="Selected containers")).to_have_count(0)
        expect(page).to_have_url(f"{server.url}/#/")
    finally:
        context.close()


def test_plain_status_keeps_card_click_and_mouse_context_menu(
    make_server: Callable[..., E2EServer], page: Page
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["git diff"])
        )
    )
    server.push(snapshot_of(repo_group("work", container("work-main", "work", state="Stopped"))))
    page.add_init_script("localStorage.setItem('jailbee.hideUnavailableMenuItems', '1')")
    log_in_with_pin(page, server.url, server.pin.current)
    expect(page.get_by_role("button", name="Actions for main", exact=True)).to_be_visible()
    show_container_cards(page)
    chip = _card(page).locator("[data-status-gesture]")
    chip.click(button="right")
    expect(page.get_by_role("menu", name="Actions for main", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    chip.click()
    expect(page).to_have_url(f"{server.url}/#/containers/work-main")


