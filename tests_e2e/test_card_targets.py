"""The shared card target in a real browser: hit areas, clipping, focus and touch."""

from __future__ import annotations

import pytest
from playwright.sync_api import Locator, Page, expect

from tests_e2e.flows import gallery_group


def _sample(page: Page, theme: str = "Light", profile: str = "normal") -> Locator:
    page.goto(f"{page.url.split('#')[0]}#/ui")
    panel = page.get_by_role(
        "region", name=f"JailBee palette, {theme} theme, {profile} profile", exact=True
    )
    sample = gallery_group(panel, "Card targets").locator(".card-target-sample")
    sample.scroll_into_view_if_needed()
    return sample


def _assert_inside_viewport(page: Page, tip: Locator) -> None:
    box, viewport = tip.bounding_box(), page.viewport_size
    assert box is not None and viewport is not None
    assert box["x"] >= 0 and box["y"] >= 0
    assert box["x"] + box["width"] <= viewport["width"]
    assert box["y"] + box["height"] <= viewport["height"]


def test_whole_cells_are_targets_and_nothing_moves(logged_in: Page) -> None:
    page = logged_in
    sample = _sample(page)
    boxes = """el => [...el.querySelectorAll('[data-card-target]')]
        .map(target => target.getBoundingClientRect().toJSON())"""
    before = sample.evaluate(boxes)
    assert len(before) == 6
    # The middle of every edge, two pixels in, reaches the cell (the card rounds its corners).
    assert sample.evaluate(
        """el => [...el.querySelectorAll('[data-card-target]')].every(target => {
            const r = target.getBoundingClientRect();
            const x = r.left + r.width / 2, y = r.top + r.height / 2;
            return [[r.left + 2, y], [r.right - 2, y], [x, r.top + 2], [x, r.bottom - 2], [x, y]]
                .every(([x, y]) =>
                    target.contains(document.elementFromPoint(x, y)));
        })"""
    )
    # Adjacent cells share an edge: there is no dead strip between them.
    assert abs(before[0]["right"] - before[1]["left"]) < 0.5
    assert abs(before[0]["bottom"] - before[3]["top"]) < 0.5
    target = sample.get_by_role("button", name="Conversation", exact=True)
    target.hover()
    expect(target).not_to_have_css("background-color", "rgba(0, 0, 0, 0)")
    expect(sample).to_have_css("outline-style", "solid")
    assert sample.evaluate(boxes) == before
    tip = page.get_by_role("tooltip")
    expect(tip).to_contain_text("waiting for 14 min")
    _assert_inside_viewport(page, tip)
    # Moving to the next cell replaces the hint.
    sample.get_by_role("img", name="Children", exact=True).hover()
    expect(tip).to_contain_text("2 active of 5")
    expect(tip).to_have_count(1)


@pytest.mark.parametrize("theme,profile", [("Dark", "e-ink"), ("E-ink", "normal")])
def test_a_preview_keeps_its_theme_and_stays_in_a_narrow_viewport(
    logged_in: Page, theme: str, profile: str
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 340, "height": 420})
    sample = _sample(page, theme, profile)
    target = sample.get_by_role("button", name="CPU", exact=True)
    for block in ("start", "end"):
        page.mouse.move(0, 0)
        target.evaluate("(el, block) => el.scrollIntoView({block})", block)
        target.hover()
        tip = page.get_by_role("tooltip")
        expect(tip.locator("figure")).to_be_visible()
        expect(tip).to_have_attribute("data-theme", "eink" if theme == "E-ink" else "dark")
        expect(tip).to_have_attribute("data-profile", "eink" if profile == "e-ink" else "normal")
        _assert_inside_viewport(page, tip)


def test_keyboard_focus_inspects_even_when_it_scrolls_the_target_into_view(
    logged_in: Page,
) -> None:
    page = logged_in
    sample = _sample(page)
    first = sample.get_by_role("link", name="Open billing-session-refresh-api", exact=True)
    first.focus()
    page.mouse.wheel(0, 2500)
    expect(first).not_to_be_in_viewport()
    page.keyboard.press("Tab")
    target = sample.get_by_role("button", name="Conversation", exact=True)
    expect(target).to_be_focused()
    expect(target).to_be_in_viewport()
    # Longer than the scroll that focus itself causes.
    page.wait_for_timeout(300)
    expect(target).to_have_accessible_description("Claude · waiting for 14 min Open the transcript")
    expect(page.get_by_role("tooltip")).to_be_visible()
    expect(target).to_have_css("outline-style", "solid")
    expect(target).to_have_css("outline-color", "rgb(128, 80, 0)")

    page.keyboard.press("Tab")
    mounts = sample.get_by_role("button", name="Mounts", exact=True)
    expect(mounts).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_role("menu", name="Mount actions")).to_be_visible()
    expect(page.get_by_role("tooltip")).to_have_count(0)
    page.keyboard.press("Escape")
    expect(page.get_by_role("menu")).to_have_count(0)
    expect(mounts).to_be_focused()
    expect(page.get_by_role("tooltip")).to_have_count(0)


@pytest.mark.browser_context_args(has_touch=True, is_mobile=True)
def test_a_touch_long_press_inspects_and_a_tap_activates(logged_in: Page) -> None:
    page = logged_in
    sample = _sample(page)
    target = sample.get_by_role("button", name="Mounts", exact=True)
    box = target.bounding_box()
    assert box is not None
    point = {"x": box["x"] + 8, "y": box["y"] + 8}
    session = page.context.new_cdp_session(page)
    session.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [point]})
    tip = page.get_by_role("tooltip")
    expect(tip).to_contain_text("docker, 14 min left")
    session.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    page.wait_for_timeout(200)
    expect(page.get_by_role("menu")).to_have_count(0)
    expect(tip).to_be_visible()
    page.touchscreen.tap(point["x"], point["y"])
    expect(page.get_by_role("menu", name="Mount actions")).to_be_visible()
    expect(tip).to_have_count(0)
