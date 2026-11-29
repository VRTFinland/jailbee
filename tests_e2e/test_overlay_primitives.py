"""Overlay behaviour and profile inheritance through real browser portals."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect


@pytest.fixture(autouse=True)
def reference_scale(page: Page) -> None:
    # These primitive contracts use unscaled CSS pixels; zoom has its own suite.
    page.add_init_script("localStorage.setItem('jailbee.interfaceScale', '100')")


@pytest.mark.parametrize(
    "theme,background,outline",
    [
        ("Light", "rgb(231, 232, 238)", "rgb(25, 28, 32)"),
        ("Dark", "rgb(40, 42, 47)", "rgb(226, 226, 233)"),
    ],
)
@pytest.mark.parametrize("profile", ["normal", "e-ink"])
def test_portalled_overlays_keep_the_panel_theme_and_profile(
    logged_in: Page, profile: str, theme: str, background: str, outline: str
) -> None:
    page = logged_in
    page.emulate_media(reduced_motion="no-preference")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    # An inner normal panel must override even an e-ink page profile.
    page.locator("html").evaluate("el => el.dataset.profile = 'eink'")
    panel = page.get_by_role(
        "region", name=f"Blue palette, {theme} theme, {profile} profile", exact=True
    )
    panel.get_by_role("button", name="Open centred dialog", exact=True).click()
    dialog = page.get_by_role("dialog", name="Destroy dev-plan?")
    expect(dialog).to_be_visible()
    styles = dialog.evaluate(
        """el => {
            const s = getComputedStyle(el);
            const scrim = getComputedStyle(document.querySelector('.ui-dialog-scrim'));
            return {background: s.backgroundColor, animation: s.animationDuration,
                border: s.borderTopColor, shadow: s.boxShadow, scrim: scrim.backgroundColor};
        }"""
    )
    assert styles["background"] == background
    box = dialog.bounding_box()
    assert box is not None
    viewport = page.viewport_size
    assert viewport is not None
    assert abs(box["x"] + box["width"] / 2 - viewport["width"] / 2) < 1
    assert abs(box["y"] + box["height"] / 2 - viewport["height"] / 2) < 1
    assert styles["shadow"] == "none"
    if profile == "e-ink":
        assert styles["scrim"] == "rgba(0, 0, 0, 0)"
        assert styles["animation"] == "0s"
        assert styles["border"] == outline
    else:
        assert styles["animation"] == "0.15s"
        assert styles["scrim"] == "rgba(0, 0, 0, 0.32)"
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    expect(panel.get_by_role("button", name="Open centred dialog", exact=True)).to_be_focused()


@pytest.mark.parametrize(
    "theme,profile", [("Dark", "normal"), ("Light", "e-ink"), ("E-ink", "normal")]
)
def test_gallery_details_sheet_keeps_scoped_theme_profile_and_bottom_edge(
    logged_in: Page, theme: str, profile: str
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 844})
    page.goto(f"{page.url.split('#')[0]}#/ui")
    page.locator("html").evaluate(
        "el => { el.dataset.theme = 'light'; el.dataset.profile = 'eink' }"
    )
    panel = page.get_by_role(
        "region", name=f"Blue palette, {theme} theme, {profile} profile", exact=True
    )
    opener = panel.get_by_role("button", name="Open details sheet", exact=True)
    opener.click()
    sheet = page.get_by_role("dialog", name="Container sheet details", exact=True)
    expect(sheet).to_have_attribute("aria-modal", "true")
    scope = sheet.locator("..")
    expect(scope).to_have_attribute(
        "data-theme", {"Dark": "dark", "Light": "light", "E-ink": "eink"}[theme]
    )
    expect(scope).to_have_attribute("data-profile", "eink" if profile == "e-ink" else "normal")
    expect(sheet).to_have_css("transform", "none")
    expect(sheet).to_have_css("box-shadow", "none")
    box = sheet.bounding_box()
    assert box and box["width"] == 1280 and abs(box["y"] + box["height"] - 844) < 2
    if profile == "e-ink":
        expect(sheet).to_have_css("animation-duration", "0s")
        expect(scope.locator(".ui-dialog-scrim")).to_have_css(
            "background-color", "rgba(0, 0, 0, 0)"
        )
    elif theme == "E-ink":
        expect(sheet).to_have_css("background-color", "rgb(255, 255, 255)")
        expect(sheet).to_have_css("border-top-color", "rgb(0, 0, 0)")
    else:
        expect(sheet).to_have_css("animation-duration", "0.28s")
        expect(sheet).to_have_css("background-color", "rgb(40, 42, 47)")
    page.keyboard.press("Escape")
    expect(sheet).to_have_count(0)
    expect(opener).to_be_focused()


@pytest.mark.parametrize("theme,profile", [("E-ink", "normal"), ("Light", "e-ink")])
def test_dialog_size_states_use_eink_hairlines_without_motion_or_shadow(
    logged_in: Page, theme: str, profile: str
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 844})
    page.emulate_media(reduced_motion="no-preference")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    panel = page.get_by_role(
        "region", name=f"Blue palette, {theme} theme, {profile} profile", exact=True
    )
    panel.get_by_role("button", name="Open resizable drawer", exact=True).click()
    for size in ("normal", "maximized", "minimized"):
        dialog = page.get_by_role("dialog", name="Resizable drawer", exact=True)
        expect(dialog).to_have_attribute("data-size", size)
        expect(dialog).to_have_css("animation-name", "none")
        expect(dialog).to_have_css("box-shadow", "none")
        expect(dialog).to_have_css("border-left-width", "1px")
        expect(dialog).to_have_css(
            "border-left-color", "rgb(0, 0, 0)" if theme == "E-ink" else "rgb(25, 28, 32)"
        )
        if size != "minimized":
            dialog.get_by_role(
                "button",
                name="Maximize dialog" if size == "normal" else "Minimize dialog",
                exact=True,
            ).click()


@pytest.mark.parametrize("placement", ["drawer", "sheet"])
@pytest.mark.parametrize("width", [390, 1280])
def test_dialog_size_states_keep_scroll_and_release_the_page(
    logged_in: Page, placement: str, width: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.emulate_media(reduced_motion="reduce")
    page.goto(f"{page.url.split('#')[0]}#/ui")
    panel = page.get_by_role("region", name="Blue palette, Light theme, normal profile", exact=True)
    opener = panel.get_by_role("button", name=f"Open resizable {placement}", exact=True)
    opener.click()
    dialog = page.get_by_role("dialog", name=f"Resizable {placement}", exact=True)
    expect(dialog).to_be_visible()
    normal = dialog.bounding_box()
    assert normal
    dialog.get_by_role("button", name="Maximize dialog", exact=True).click()
    expect(dialog).to_have_attribute("data-size", "maximized")
    maximum = dialog.bounding_box()
    assert maximum
    title_height = page.locator("html").evaluate(
        "el => parseFloat(getComputedStyle(el).getPropertyValue('--title-bar-height'))"
    )
    expected_top = title_height if width >= 768 and placement == "drawer" else 0
    assert abs(maximum["y"] - expected_top) < 2
    assert abs(maximum["height"] - (844 - expected_top)) < 2
    assert abs(maximum["width"] - width) < 2
    dialog.evaluate("el => el.scrollTop = 300")
    scroll = dialog.evaluate("el => el.scrollTop")
    assert scroll >= 300
    # Controls remain on screen while the file itself is scrolled.
    dialog.get_by_role("button", name="Minimize dialog", exact=True).click()
    bar = page.get_by_role("dialog", name=f"Resizable {placement}", exact=True)
    expect(bar).not_to_have_attribute("aria-modal", "true")
    expect(page.locator(".ui-dialog-scrim")).to_have_count(0)
    expect(page.get_by_role("textbox", name="Reader note")).to_have_count(0)
    expect(bar.get_by_role("button", name="Restore dialog", exact=True)).to_be_focused()
    minimum = bar.bounding_box()
    assert minimum
    if width >= 768 and placement == "drawer":
        assert abs(minimum["x"] + minimum["width"] - width) < 2
        assert minimum["width"] < 160 and minimum["height"] < 844
    else:
        assert abs(minimum["y"] + minimum["height"] - 844) < 2
        assert minimum["height"] < 100 and abs(minimum["width"] - width) < 2
    # Use the opener to prove the underlying page is keyboard reachable; it is
    # outside the minimized edge and need not scroll the document to another group.
    opener.focus()
    expect(opener).to_be_focused()
    panel.get_by_role("button", name="Container actions", exact=True).click()
    menu = page.get_by_role("menu", name="Container actions", exact=True)
    expect(menu).to_be_visible()
    page.keyboard.press("Escape")
    expect(bar).to_be_visible()
    bar.get_by_role("button", name="Restore dialog", exact=True).click()
    expect(dialog).to_have_attribute("data-size", "maximized")
    assert dialog.evaluate("el => el.scrollTop") == scroll
    expect(dialog.get_by_role("textbox", name="Reader note")).to_have_value("Keep this note")
    dialog.get_by_role("button", name="Restore dialog size", exact=True).click()
    expect(dialog).to_have_attribute("data-size", "normal")
    restored = dialog.bounding_box()
    assert restored and abs(restored["width"] - normal["width"]) < 2
    page.keyboard.press("Escape")
    expect(opener).to_be_focused()


def test_gallery_overlay_keyboard_and_outside_dismissal(logged_in: Page) -> None:
    page = logged_in
    page.goto(f"{page.url.split('#')[0]}#/ui")
    panel = page.get_by_role("region", name="Blue palette, Light theme, normal profile", exact=True)
    opener = panel.get_by_role("button", name="Open centred dialog", exact=True)
    opener.click()
    dialog = page.get_by_role("dialog", name="Destroy dev-plan?")
    last = dialog.get_by_role("button", name="Destroy", exact=True)
    last.focus()
    page.keyboard.press("Tab")
    expect(dialog.get_by_role("button", name="Close dialog")).to_be_focused()
    page.keyboard.press("Shift+Tab")
    expect(last).to_be_focused()
    page.mouse.click(2, 2)
    expect(dialog).not_to_be_visible()
    expect(opener).to_be_focused()
    menu_trigger = panel.get_by_role("button", name="Container actions", exact=True)
    menu_trigger.focus()
    page.keyboard.press("ArrowDown")
    menu = page.get_by_role("menu", name="Container actions", exact=True)
    expect(menu.get_by_role("menuitem", name="Files", exact=True)).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(menu.get_by_role("menuitem", name="Outbox", exact=True)).to_be_focused()
    page.keyboard.press("Enter")
    expect(menu).not_to_be_visible()
    select = panel.get_by_role("combobox", name="Theme", exact=True)
    select.focus()
    page.keyboard.press("Enter")
    expect(page.get_by_role("listbox")).to_be_visible()
    expect(page.get_by_role("option", name="Light", exact=True)).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(page.get_by_role("option", name="Dark", exact=True)).to_be_focused()
    page.keyboard.press("Enter")
    expect(select).to_have_text("Dark")
    expect(select).to_be_focused()
