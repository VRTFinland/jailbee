"""Phone visual viewport placement in real Chrome."""

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.server import E2EServer


@pytest.mark.parametrize("scale", [0.8, 1, 1.2])
@pytest.mark.parametrize("width", [320, 390, 430])
def test_quick_settings_stays_in_zoomed_visual_viewport(
    logged_in: Page, width: int, scale: float
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.goto(page.url.split("#")[0])
    page.locator("html").evaluate("(el, scale) => el.style.zoom = scale", scale)
    page.get_by_role("button", name="Quick settings").click()
    dialog = page.get_by_role("dialog", name="Quick settings")
    expect(dialog).to_be_visible()
    cdp = page.context.new_cdp_session(page)
    cdp.send("Emulation.setPageScaleFactor", {"pageScaleFactor": 2})
    page.wait_for_timeout(200)
    geometry = dialog.evaluate("""el => {
        const r = el.getBoundingClientRect(), v = window.visualViewport;
        return {left:r.left, right:r.right, top:r.top, bottom:r.bottom,
                x:v.offsetLeft, y:v.offsetTop, width:v.width, height:v.height};
    }""")
    assert geometry["left"] >= geometry["x"], geometry
    assert geometry["right"] <= geometry["x"] + geometry["width"], geometry
    assert geometry["top"] >= geometry["y"], geometry
    assert geometry["bottom"] <= geometry["y"] + geometry["height"], geometry


@pytest.mark.parametrize("width", [320, 390, 430])
def test_details_stays_visible_when_zoomed(logged_in: Page, server: E2EServer, width: int) -> None:
    from tests.web_fakes import container, repo_group, snapshot_of

    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    page.get_by_role("button", name="Show details for main", exact=True).click()
    dialog = page.get_by_role("dialog", name="main", exact=True)
    expect(dialog).to_be_visible()
    cdp = page.context.new_cdp_session(page)
    cdp.send("Emulation.setPageScaleFactor", {"pageScaleFactor": 2})
    page.wait_for_timeout(200)
    geometry = dialog.evaluate("""el => {
        const r = el.getBoundingClientRect(), v = window.visualViewport;
        return {left:r.left, right:r.right, top:r.top, bottom:r.bottom,
                x:v.offsetLeft, y:v.offsetTop, width:v.width, height:v.height};
    }""")
    assert geometry["left"] >= geometry["x"], geometry
    assert geometry["right"] <= geometry["x"] + geometry["width"], geometry
    assert geometry["top"] >= geometry["y"], geometry
    assert geometry["bottom"] <= geometry["y"] + geometry["height"], geometry


@pytest.mark.parametrize("width", [320, 390, 430])
def test_quick_settings_fits_simulated_keyboard_viewport(logged_in: Page, width: int) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.goto(page.url.split("#")[0])
    page.get_by_role("button", name="Quick settings").click()
    dialog = page.get_by_role("dialog", name="Quick settings")
    expect(dialog).to_be_visible()
    # Desktop Chrome cannot open an OS keyboard; simulate its visual viewport.
    page.evaluate(
        """width => {
        const v = window.visualViewport;
        for (const [key, value] of Object.entries({width: width - 40, height: 180,
                                                    offsetLeft: 20, offsetTop: 25}))
            Object.defineProperty(v, key, {configurable: true, get: () => value});
        v.dispatchEvent(new Event('resize'));
    }""",
        width,
    )
    page.wait_for_timeout(200)
    box = dialog.bounding_box()
    assert box is not None
    assert box["x"] >= 20
    assert box["x"] + box["width"] <= width - 20
    assert box["y"] >= 25
    assert box["y"] + box["height"] <= 205
