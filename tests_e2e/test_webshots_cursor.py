"""Recording cursor against the real dashboard and its CSP."""

from playwright.sync_api import Page

from tests_e2e.server import E2EServer
from website.webshots.cursor import Cursor


def test_cursor_moves_clicks_and_survives_navigation(page: Page, server: E2EServer) -> None:
    page.goto(server.url)
    assert page.locator("[data-webshots-cursor]").count() == 0
    positions: list[tuple[float, float]] = []

    def observe(delay: float) -> None:
        marker = page.locator("[data-webshots-cursor]")
        box = marker.bounding_box()
        assert box is not None
        positions.append((box["x"], box["y"]))
        page.wait_for_timeout(
            delay
        )  # timing-policy: Preserve the cursor animation sampling cadence.

    cursor = Cursor(wait=observe)
    cursor.ready(page)
    page.reload()
    target = page.get_by_label("PIN")
    target.wait_for()
    cursor.before_target(target, "click")
    marker = page.locator("[data-webshots-cursor]")
    assert marker.is_visible()
    assert len(set(positions)) > 5
    target_box = target.bounding_box()
    assert target_box is not None
    assert abs(positions[-1][0] - (target_box["x"] + target_box["width"] / 2)) < 1
    assert abs(positions[-1][1] - (target_box["y"] + target_box["height"] / 2)) < 1
    ring_box = page.locator("[data-webshots-ring]").bounding_box()
    assert ring_box is not None
    assert abs(ring_box["x"] + ring_box["width"] / 2 - positions[-1][0]) < 1
    assert abs(ring_box["y"] + ring_box["height"] / 2 - positions[-1][1]) < 1
    assert marker.evaluate("e => getComputedStyle(e).pointerEvents") == "none"
    assert page.locator("[data-webshots-ring]").is_visible()
    cursor.before_target(target, "type", visible=False)
    assert not marker.is_visible()
    page.reload()
    cursor.before_target(page.get_by_label("PIN"), "type")
    assert marker.is_visible()
