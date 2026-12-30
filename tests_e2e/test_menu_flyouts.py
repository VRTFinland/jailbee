"""The shared submenu's real Chrome layout and pointer interactions."""

from __future__ import annotations

import re
from typing import Literal

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.flows import gallery_group


@pytest.mark.parametrize(
    "profile,motion",
    [("normal", "no-preference"), ("normal", "reduce"), ("e-ink", "no-preference")],
)
def test_subagent_ring_stays_static_while_working_core_obeys_motion(
    logged_in: Page, profile: str, motion: Literal["no-preference", "reduce"]
) -> None:
    page = logged_in
    page.emulate_media(reduced_motion=motion)
    page.goto(f"{page.url.split('#')[0]}#/ui")
    theme = "Dark" if profile == "e-ink" else "Light"
    panel = page.get_by_role(
        "region",
        name=f"JailBee palette, {theme} theme, {profile} profile",
        exact=True,
    )
    subagents_only = panel.locator(
        '.activity-led[data-activity="busy"]:has(.subagent-ring):not(:has(.shell-ring))'
    )
    with_shells = panel.locator(
        '.activity-led[data-activity="busy"]:has(.subagent-ring):has(.shell-ring)'
    )
    for led in (subagents_only, with_shells):
        expect(led).to_be_visible()
        for ring in led.locator(".subagent-ring, .shell-ring").all():
            expect(ring).to_have_css("animation-name", "none")
            expect(ring).to_have_css("transition-duration", "0s")
        core = led.locator(".activity-dot")
        if profile == "normal" and motion == "no-preference":
            expect(core).to_have_css("animation-name", re.compile(r"^activity-pulse"))
        else:
            expect(core).to_have_css("animation-name", "none")


@pytest.mark.parametrize("width,height", [(390, 600), (390, 844), (1280, 844)])
def test_pinned_card_submenu_keeps_actions_and_card_accessible(
    logged_in: Page, width: int, height: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": height})
    page.emulate_media(reduced_motion="reduce")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    panel = page.get_by_role(
        "region", name="JailBee palette, Light theme, normal profile", exact=True
    )
    trigger = panel.get_by_role("button", name="Container breadcrumb", exact=True)
    trigger.scroll_into_view_if_needed()
    trigger.click()
    popup = page.get_by_role("dialog", name="Container breadcrumb", exact=True)
    origin = popup.locator('[data-container="sample-reader"]').get_by_role(
        "button", name="dev-plan-2", exact=True
    )
    origin.click()
    header = popup.locator(".ui-menu-card-header")
    expect(header.locator('[data-container="sample-reader"]')).to_be_visible()
    level = header.locator("xpath=..")
    if width == 1280:
        expect(level).to_have_class(re.compile("ui-submenu-flyout"))
        expect(origin).to_be_visible()
    else:
        expect(level).to_have_class(re.compile("ui-submenu-root"))
        expect(popup.get_by_role("button", name="Back", exact=True)).to_be_visible()
    assert header.evaluate("el => getComputedStyle(el).position") == "sticky"
    focused = page.locator(":focus")
    assert focused.count() == 1
    assert not focused.evaluate("el => !!el.closest('.ui-menu-card-header')")
    first_box, header_box, level_box = (
        focused.bounding_box(),
        header.bounding_box(),
        level.bounding_box(),
    )
    assert first_box and header_box and level_box
    assert first_box["y"] >= header_box["y"] + header_box["height"] - 1
    assert (
        first_box["y"] + first_box["height"]
        <= min(height, level_box["y"] + level_box["height"]) + 1
    )
    focused.evaluate("el => el.setAttribute('data-test-first-action', '')")
    page.keyboard.press("Shift+Tab")
    assert page.locator(":focus").evaluate("el => !!el.closest('.ui-menu-card-header')")
    page.keyboard.press("Tab")
    expect(page.locator("[data-test-first-action]")).to_be_focused()
    link = header.get_by_role("link", name="dev-plan-2", exact=True)
    page.keyboard.press("ArrowUp")
    expect(link).to_be_focused()
    page.keyboard.press("ArrowDown")
    page.keyboard.press("End")
    page.keyboard.press("ArrowUp")
    visible_row = page.locator(":focus")
    row_box, header_box = visible_row.bounding_box(), header.bounding_box()
    assert row_box and header_box
    assert row_box["y"] >= header_box["y"] + header_box["height"] - 1
    assert row_box["y"] + row_box["height"] <= min(height, level_box["y"] + level_box["height"]) + 1
    page.keyboard.press("Escape")
    expect(header).to_have_count(0)
    expect(origin).to_be_focused()


def test_escape_leaves_a_submenu_while_a_resting_pointer_shows_a_hint(logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 390, "height": 600})
    page.emulate_media(reduced_motion="reduce")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    panel = page.get_by_role(
        "region", name="JailBee palette, Light theme, normal profile", exact=True
    )
    panel.get_by_role("button", name="Container breadcrumb", exact=True).click()
    popup = page.get_by_role("dialog", name="Container breadcrumb", exact=True)
    popup.locator('[data-container="sample-reader"]').get_by_role(
        "button", name="dev-plan-2", exact=True
    ).click()
    header = popup.locator(".ui-menu-card-header")
    expect(header).to_be_visible()
    # The menu keeps the focus; the pointer only rests on the card.
    header.locator("[data-context-meter]").hover()
    expect(page.get_by_role("tooltip")).to_be_visible()
    assert page.locator(":focus").evaluate("el => !el.closest('.ui-menu-card-header')")
    page.keyboard.press("Escape")
    expect(header).to_have_count(0)
    expect(page.get_by_role("tooltip")).to_have_count(0)
    expect(popup).to_be_visible()


def test_title_bar_menu_dismisses_by_escape_and_outside_click(logged_in: Page) -> None:
    page = logged_in
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{page.url.split('#')[0]}#/ui")
    panel = page.get_by_role(
        "region", name="JailBee palette, E-ink theme, normal profile", exact=True
    )
    trigger = panel.get_by_role("button", name="Container actions for dev-plan-2", exact=True)
    trigger.evaluate("el => el.scrollIntoView({block: 'center'})")
    menu = page.get_by_role("menu", name="Actions for dev-plan-2", exact=True)
    trigger.click()
    expect(menu).to_be_visible()
    page.keyboard.press("Escape")
    expect(menu).not_to_be_visible()
    trigger.click()
    expect(menu).to_be_visible()
    page.evaluate("document.activeElement?.blur()")
    page.mouse.click(389, 5)
    expect(menu).not_to_be_visible()


@pytest.mark.parametrize("width", [390, 1280])
def test_column_submenu_escape_and_outside_click(logged_in: Page, width: int) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.goto(f"{page.url.split('#')[0]}#/ui")
    panel = page.get_by_role(
        "region", name="JailBee palette, E-ink theme, normal profile", exact=True
    )
    trigger = panel.get_by_role("button", name="MEM column menu", exact=True)
    trigger.evaluate("el => el.scrollIntoView({block: 'center'})")
    menu = page.get_by_role("menu", name="MEM column menu", exact=True)
    trigger.click()
    menu.get_by_role("menuitem", name="Add column right", exact=True).click()
    expect(menu.get_by_role("menuitem", name="MOUNT", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    expect(menu.get_by_role("menuitem", name="MOUNT", exact=True)).not_to_be_visible()
    expect(menu).to_be_visible()
    page.keyboard.press("Escape")
    expect(menu).not_to_be_visible()
    trigger.click()
    menu.get_by_role("menuitem", name="Add column right", exact=True).click()
    expect(menu.get_by_role("menuitem", name="MOUNT", exact=True)).to_be_visible()
    page.evaluate("document.activeElement?.blur()")
    box = menu.bounding_box()
    assert box is not None
    page.mouse.click(1 if box["x"] > 1 else width - 1, 1)
    expect(menu).not_to_be_visible()


@pytest.mark.parametrize("side", ["right", "left"])
def test_desktop_flyout_aligns_with_its_row_without_overlapping_parent(
    logged_in: Page, side: str
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 844})
    page.emulate_media(reduced_motion="reduce")
    page.evaluate("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    assert page.evaluate("matchMedia('(pointer: fine)').matches")
    panel = page.get_by_role(
        "region", name="JailBee palette, Light theme, normal profile", exact=True
    )
    trigger = gallery_group(panel, "Overlays").get_by_role(
        "button", name="Container actions", exact=True
    )
    trigger.evaluate("el => el.scrollIntoView({block: 'center'})")
    trigger.evaluate(
        "(el, side) => Object.assign(el.style, "
        "{position: 'fixed', top: '12px', zIndex: '100', [side]: '12px'})",
        "left" if side == "right" else "right",
    )
    trigger.focus()
    page.keyboard.press("Enter")
    root = page.get_by_role("menu", name="Container actions", exact=True)
    row = root.get_by_role("menuitem", name="More", exact=True)
    row.hover()
    child = page.get_by_role("menu", name="More", exact=True)
    page.wait_for_timeout(350)  # timing-policy: Observe that hover alone does not open the submenu.
    expect(child).to_have_count(0)
    row.click()
    expect(child).to_be_visible()
    first = child.get_by_role("menuitem", name="Snapshots", exact=True)
    parent_box, child_box = root.bounding_box(), child.bounding_box()
    row_box, first_box = row.bounding_box(), first.bounding_box()
    assert parent_box and child_box and row_box and first_box
    assert abs(first_box["y"] - row_box["y"]) <= 2
    assert 0 <= child_box["x"] < child_box["x"] + child_box["width"] <= 1280
    if side == "left":
        assert child_box["x"] + child_box["width"] <= parent_box["x"]
    else:
        assert child_box["x"] >= parent_box["x"] + parent_box["width"]
    child.get_by_role("menuitem", name="Rename…", exact=True).hover()
    page.keyboard.press("Escape")
    expect(child).to_have_count(0)
    expect(row).to_be_focused()
    page.keyboard.press("Escape")
    expect(root).to_have_count(0)


@pytest.mark.parametrize("width", [390, 1280])
def test_repository_breadcrumb_actions_fly_out_on_desktop_and_replace_on_a_phone(
    logged_in: Page, width: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.emulate_media(reduced_motion="reduce")
    page.evaluate("localStorage.setItem('jailbee.interfaceScale', '100')")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    panel = page.get_by_role(
        "region", name="JailBee palette, Light theme, normal profile", exact=True
    )
    trigger = panel.get_by_role("button", name="Repository breadcrumb", exact=True)
    trigger.evaluate("el => el.scrollIntoView({block: 'center'})")
    trigger.click()
    popup = page.get_by_role("dialog", name="Repository breadcrumb", exact=True)
    row = popup.get_by_role("button", name="Actions", exact=True)
    row.click()
    action = popup.get_by_role("button", name="Session history", exact=True)
    expect(action).to_be_focused()
    if width == 1280:
        flyout = popup.get_by_role("group", name="Actions", exact=True)
        root = popup.locator(".ui-submenu-root")
        root_box, child_box = root.bounding_box(), flyout.bounding_box()
        row_box, first_box = row.bounding_box(), action.bounding_box()
        assert root_box and child_box and row_box and first_box
        assert abs(first_box["y"] - row_box["y"]) <= 2
        assert (
            child_box["x"] >= root_box["x"] + root_box["width"]
            or child_box["x"] + child_box["width"] <= root_box["x"]
        )
        expect(row).to_be_visible()
    else:
        expect(popup.get_by_role("group", name="Actions", exact=True)).to_have_count(0)
        expect(row).to_have_count(0)
        expect(popup.get_by_role("button", name="Back", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    expect(action).to_have_count(0)
    expect(popup.get_by_role("button", name="Actions", exact=True)).to_be_focused()
    page.keyboard.press("Escape")
    expect(popup).to_have_count(0)
