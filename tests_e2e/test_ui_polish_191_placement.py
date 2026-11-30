"""Phone visual viewport placement in real Chrome.

Phone widths share one placement path (the dialogs' only breakpoint is 48rem),
so the phone cases use the tightest, 320 px. Root zoom is one division in
`viewportPlacement.ts`; the maximized cases pair each width and placement
with a zoom below and above 1.
"""

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.server import E2EServer


@pytest.mark.parametrize("scale", [0.8, 1, 1.2])
def test_quick_settings_stays_in_zoomed_visual_viewport(logged_in: Page, scale: float) -> None:
    width = 320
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


def test_details_stays_visible_when_zoomed(logged_in: Page, server: E2EServer) -> None:
    width = 320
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


# At 320 px the 22rem menu must be clamped into the 280 px keyboard viewport;
# at 430 px it fits unclamped.
@pytest.mark.parametrize("width", [320, 430])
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


@pytest.mark.parametrize(
    ("width", "placement", "scale"),
    [(390, "drawer", 0.8), (390, "sheet", 1.2), (1280, "drawer", 1.2), (1280, "sheet", 0.8)],
)
def test_maximized_dialog_fills_scaled_viewport(
    logged_in: Page, scale: float, placement: str, width: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 900})
    page.emulate_media(reduced_motion="reduce")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    page.locator("html").evaluate("(el, scale) => el.style.zoom = scale", scale)
    panel = page.get_by_role(
        "region", name="JailBee palette, Light theme, normal profile", exact=True
    )
    panel.get_by_role("button", name=f"Open resizable {placement}", exact=True).click()
    dialog = page.get_by_role("dialog", name=f"Resizable {placement}", exact=True)
    dialog.get_by_role("button", name="Maximize dialog", exact=True).click()
    box = dialog.bounding_box()
    assert box is not None
    assert abs(box["x"]) < 2
    assert abs(box["x"] + box["width"] - width) < 2
    assert abs(box["y"] + box["height"] - 900) < 2
    if placement == "sheet" or width < 768:
        assert abs(box["y"]) < 2


def test_maximized_details_fills_scaled_viewport(logged_in: Page, server: E2EServer) -> None:
    scale = 0.9
    from tests.web_fakes import container, repo_group, snapshot_of

    page = logged_in
    page.set_viewport_size({"width": 390, "height": 900})
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    page.locator("html").evaluate("(el, scale) => el.style.zoom = scale", scale)
    page.get_by_role("button", name="Show details for main", exact=True).click()
    dialog = page.get_by_role("dialog", name="main", exact=True)
    dialog.get_by_role("button", name="Maximize container details").click()
    box = dialog.bounding_box()
    assert box is not None
    assert abs(box["x"]) < 2 and abs(box["y"]) < 2
    assert abs(box["width"] - 390) < 2 and abs(box["height"] - 900) < 2


@pytest.mark.parametrize(("scale", "text"), [(100, 16), (100, 24), (120, 24)])
def test_menu_width_follows_text_size_at_every_scale(
    logged_in: Page, scale: int, text: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 844})
    page.evaluate(
        """([scale, text]) => {
        localStorage.setItem('jailbee.interfaceScale', String(scale));
        localStorage.setItem('jailbee.bodyFontSize', String(text));
    }""",
        [scale, text],
    )
    page.reload()
    page.get_by_role("button", name="Quick settings").click()
    dialog = page.get_by_role("dialog", name="Quick settings")
    expect(dialog).to_be_visible()
    # The menu is 22rem wide; rem follows the body text size, then the scale.
    width = dialog.evaluate("el => el.getBoundingClientRect().width")
    assert width == pytest.approx(22 * text * scale / 100, abs=1)
