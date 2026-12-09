"""Reader breadcrumb and settings drawer layout in a real browser."""

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.flows import log_in_with_pin, open_settings_overlay
from tests_e2e.server import E2EServer
from tests_e2e.sessions import SESSION_ID

pytest_plugins = ["tests_e2e.test_title_bar"]


@pytest.mark.parametrize(
    "theme,profile",
    [("light", "normal"), ("dark", "normal"), ("eink", "normal"), ("light", "eink")],
)
def test_settings_drawer_elevation(logged_in: Page, theme: str, profile: str) -> None:
    page = logged_in
    page.set_viewport_size({"width": 1280, "height": 800})
    page.evaluate(
        "([t, p]) => { localStorage.setItem('jailbee.theme', t); "
        "localStorage.setItem('jailbee.displayProfile', p); "
        "localStorage.setItem('jailbee.interfaceScale', '100') }",
        [theme, profile],
    )
    page.reload()
    open_settings_overlay(page)
    drawer = page.get_by_role("dialog", name="Settings", exact=True)
    expect(drawer).to_have_css("border-top-left-radius", "12px")
    expect(drawer).to_have_css("border-left-width", "1px")
    assert drawer.evaluate("el => getComputedStyle(el).borderLeftColor") != "rgba(0, 0, 0, 0)"
    if theme == "eink" or profile == "eink":
        expect(drawer).to_have_css("box-shadow", "none")
        hairline = drawer.evaluate("""el => {
            const probe = document.createElement('span');
            probe.style.color = el.closest('[data-theme="eink"]')
                ? 'var(--md-hairline)' : 'var(--md-on-surface)';
            el.append(probe);
            const color = getComputedStyle(probe).color;
            probe.remove();
            return color;
        }""")
        expect(drawer).to_have_css("border-left-color", hairline)
    else:
        assert drawer.evaluate("el => getComputedStyle(el).boxShadow") != "none"


def test_long_breadcrumb_labels_share_width_in_text_mode(
    page: Page, chrome_server: E2EServer
) -> None:
    page.set_viewport_size({"width": 1280, "height": 844})
    log_in_with_pin(page, chrome_server.url, chrome_server.pin.current)
    page.goto(f"{chrome_server.url}/#/repos/work/sessions/claude/{SESSION_ID}")
    # The reader's heading changes again when the transcript arrives. Finish
    # that render before replacing its labels for the geometry probe.
    expect(page.locator(".transcript")).to_be_visible()
    page.evaluate("document.fonts.ready")
    nav = page.get_by_role("navigation", name="Breadcrumb")
    expect(nav.locator(".logo, .crumb-dialog, h1")).to_have_count(3)
    # The root crumb is the logo: it keeps its own size, and the text crumbs
    # after it share what is left.
    logo = nav.get_by_role("button", name="JailBee", exact=True)
    logo_width = logo.evaluate("el => el.getBoundingClientRect().width")
    image = logo.locator("img").evaluate(
        "el => [el.getBoundingClientRect().width, el.getBoundingClientRect().height]"
    )
    assert image[0] >= 24 and abs(image[0] - image[1]) < 1
    labels = nav.locator(".crumb-dialog, h1")
    expect(labels).to_have_count(2)
    labels.evaluate_all(
        "els => els.forEach(el => el.querySelector('.crumb-label').textContent = "
        "'A very long breadcrumb segment name '.repeat(8).trim())"
    )
    widths = labels.evaluate_all("els => els.map(el => el.getBoundingClientRect().width)")
    assert abs(max(widths) - min(widths)) < 3
    assert min(widths) > 50
    # In text mode, both long labels remain visible but ellipsize inside the bar.
    text = labels.locator(".crumb-label")
    for label in text.all():
        expect(label).to_be_visible()
        expect(label).to_have_css("text-overflow", "ellipsis")
        assert label.evaluate("el => el.scrollWidth > el.clientWidth")
    nav_right = nav.evaluate("el => el.getBoundingClientRect().right")
    assert labels.last.evaluate("el => el.getBoundingClientRect().right") <= nav_right + 0.5
    assert abs(logo.evaluate("el => el.getBoundingClientRect().width") - logo_width) < 1
    text.first.evaluate("el => el.textContent = 'Short'")
    mixed = labels.evaluate_all(
        "els => els.map(el => { const text = el.querySelector('.crumb-label'); "
        "return {width: el.getBoundingClientRect().width, "
        "scroll: text.scrollWidth, client: text.clientWidth} })"
    )
    assert mixed[0]["width"] < mixed[1]["width"]
    assert mixed[1]["width"] > widths[1] + 10
    assert mixed[1]["scroll"] > mixed[1]["client"]
