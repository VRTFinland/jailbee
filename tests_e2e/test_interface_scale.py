"""Interface scale applies to text, controls, and coarse-pointer inputs."""

import pytest
from playwright.sync_api import Page, expect


def test_scale_changes_text_and_icon_together(logged_in: Page) -> None:
    page = logged_in
    page.goto(f"{page.url.split('#')[0]}#/settings")
    select = page.get_by_label("Interface scale")
    text = page.get_by_text("Display choices below are kept on this device unless noted.")
    icon = page.get_by_role("button", name="Quick settings")
    select.select_option("80")
    text80 = text.bounding_box()
    icon80 = icon.bounding_box()
    select.select_option("120")
    text120 = text.bounding_box()
    icon120 = icon.bounding_box()
    assert text80 and icon80 and text120 and icon120
    assert text120["height"] / text80["height"] == pytest.approx(1.5, abs=0.03)
    assert icon120["width"] / icon80["width"] == pytest.approx(1.5, abs=0.03)
    page.reload()
    expect(select).to_have_value("120")


def test_coarse_input_stays_at_least_16px(logged_in: Page) -> None:
    page = logged_in
    cdp = page.context.new_cdp_session(page)
    cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": True})
    page.goto(f"{page.url.split('#')[0]}#/settings")
    select = page.get_by_label("Interface scale")
    field = page.get_by_label("Name shown in Settings and in jailbee remote web auth")
    for scale in (80, 90, 100, 110, 120):
        select.select_option(str(scale))
        page.locator("input.body-size").fill("12")
        effective = field.evaluate("""el => parseFloat(getComputedStyle(el).fontSize) *
            parseFloat(getComputedStyle(document.documentElement).zoom)""")
        assert effective >= 15.99
