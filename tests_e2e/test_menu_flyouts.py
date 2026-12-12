"""The shared submenu's real Chrome layout and pointer interactions."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.flows import gallery_group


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
