"""Observable row density and state layers for the shared overlay primitives."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import gallery_group, log_in_with_pin
from tests_e2e.server import E2EServer


@pytest.fixture
def browser_context_args(browser_context_args: dict[str, Any]) -> dict[str, Any]:
    return {**browser_context_args, "is_mobile": True, "has_touch": True}


@pytest.mark.parametrize("width", [320, 360, 390, 1280])
def test_menu_popup_quick_chips_fit_without_clipping(logged_in: Page, width: int) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.add_init_script("try { localStorage.setItem('jailbee.interfaceScale', '100') } catch {}")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    panel = page.get_by_role(
        "region", name="JailBee palette, Light theme, normal profile", exact=True
    )
    gallery_group(panel, "Overlays").get_by_role(
        "button", name="Container actions", exact=True
    ).click()
    menu = page.get_by_role("menu")
    chips = menu.locator(".ui-menu-quick-chip")
    expect(chips).to_have_count(6)
    boxes = [chip.bounding_box() for chip in chips.all()]
    assert all(box is not None for box in boxes)
    if width >= 360:
        assert len({round(box["y"]) for box in boxes if box is not None}) == 1
    assert all(box["width"] >= 44 and box["height"] >= 44 for box in boxes if box is not None)
    titles = chips.locator(".ui-menu-quick-title")
    expect(titles).to_have_count(6)
    assert titles.all_text_contents() == ["Files", "Sessions", "tmux", "Shell", "Outbox", "Mounts"]
    assert all(
        title.evaluate(
            """el => {
                const title = el.getBoundingClientRect();
                const chip = el.parentElement.getBoundingClientRect();
                return title.left >= chip.left - 1 && title.right <= chip.right + 1;
            }"""
        )
        for title in titles.all()
    )
    box = menu.bounding_box()
    assert box is not None and 0 <= box["x"] and box["x"] + box["width"] <= width


@pytest.mark.parametrize("kind", ["menu", "select"])
def test_overlay_rows_use_coarse_targets_and_disabled_rows_have_no_state_layer(
    logged_in: Page, kind: str
) -> None:
    page = logged_in
    page.emulate_media(reduced_motion="reduce")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    assert page.evaluate("matchMedia('(pointer: coarse)').matches")
    panel = page.get_by_role(
        "region", name="JailBee palette, Light theme, normal profile", exact=True
    )
    if kind == "menu":
        gallery_group(panel, "Overlays").get_by_role(
            "button", name="Container actions", exact=True
        ).click()
        row = page.get_by_role("menuitem", name="Destroy", exact=True)
        disabled = page.get_by_role("menuitem", name="Show diff", exact=True)
    else:
        panel.get_by_role("combobox", name="Theme", exact=True).click()
        row = page.get_by_role("option", name="Light", exact=True)
        disabled = page.get_by_role("option", name="System", exact=True)
    expect(row).to_be_visible()
    assert row.evaluate("el => el.getBoundingClientRect().height") >= 56
    disabled.hover(force=True)
    assert disabled.evaluate("el => getComputedStyle(el, '::before').opacity") == "0"


def test_disabled_menu_tap_shows_reason_without_selecting(
    page: Page, make_server: Callable[..., E2EServer]
) -> None:
    server = make_server(
        action_policy=RemoteWebConfig(
            commands=RemoteCommandPolicy(mode="allowlist", allow=["start"])
        )
    )
    server.push(snapshot_of(repo_group("work", container("work-main", "work", state="Stopped"))))
    log_in_with_pin(page, server.url, server.pin.current)
    sent: list[dict[str, Any]] = []
    page.on(
        "websocket", lambda ws: ws.on("framesent", lambda message: sent.append(json.loads(message)))
    )
    page.reload()
    page.get_by_role("button", name="Actions for main", exact=True).click()
    menu = page.get_by_role("menu")
    menu.get_by_role("menuitem", name="Lifecycle", exact=True).click()
    row = menu.get_by_role("menuitem", name="Destroy", exact=True)
    expect(row).to_have_attribute("aria-disabled", "true")
    reason = row.get_attribute("title")
    assert reason
    expect(row.locator("[data-hint]")).to_have_count(0)
    row.scroll_into_view_if_needed()
    box = row.bounding_box()
    assert box is not None
    page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    expect(page.get_by_role("status", name="Action feedback")).to_contain_text(reason)
    expect(menu).to_be_visible()
    assert not [message for message in sent if message["type"] == "run_menu_item"]
    assert not server.snapshots.only.runs


def test_select_checked_and_highlighted_rows_are_distinct(logged_in: Page) -> None:
    page = logged_in
    page.goto(f"{page.url.split('#')[0]}#/ui")
    panel = page.get_by_role(
        "region", name="JailBee palette, Light theme, normal profile", exact=True
    )
    control = panel.get_by_role("combobox", name="Theme", exact=True)
    control.focus()
    page.keyboard.press("Enter")
    page.keyboard.press("ArrowDown")
    checked = page.get_by_role("option", name="Light", exact=True)
    highlighted = page.get_by_role("option", name="Dark", exact=True)
    expect(highlighted).to_be_focused()
    assert checked.evaluate("el => getComputedStyle(el).backgroundColor") != highlighted.evaluate(
        "el => getComputedStyle(el).backgroundColor"
    )


def test_menu_shows_a_leading_icon_and_danger_action(logged_in: Page) -> None:
    page = logged_in
    page.goto(f"{page.url.split('#')[0]}#/ui")
    panel = page.get_by_role(
        "region", name="JailBee palette, Light theme, normal profile", exact=True
    )
    gallery_group(panel, "Overlays").get_by_role(
        "button", name="Container actions", exact=True
    ).click()
    danger = page.get_by_role("menuitem", name="Destroy", exact=True)
    expect(danger).to_be_visible()
    expect(danger.locator("svg")).to_have_count(1)
    assert danger.evaluate("el => getComputedStyle(el).color") == "rgb(179, 38, 30)"
