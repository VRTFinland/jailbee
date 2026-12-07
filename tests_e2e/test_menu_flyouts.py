"""The shared submenu's real Chrome layout and pointer interactions."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect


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
    trigger = panel.get_by_role("button", name="Container actions", exact=True)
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
