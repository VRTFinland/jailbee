"""Dashboard-wide context chord and card-focus navigation."""

from collections.abc import Callable

from playwright.sync_api import Page, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from tests.web_fakes import snapshot
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


def test_card_keys_context_chord_and_global_help(
    page: Page, make_server: Callable[..., E2EServer]
) -> None:
    server = make_server(action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="full")))
    server.push(snapshot("alpha-one", "alpha-two"))
    log_in_with_pin(page, server.url, server.pin.current)
    page.locator("body").click(position={"x": 1, "y": 100})
    page.keyboard.press("j")
    expect(page.locator('[data-container="alpha-one"]')).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(page.locator('[data-container="alpha-two"]')).to_be_focused()
    page.keyboard.press("k")
    page.keyboard.press("Enter")
    expect(page.get_by_role("menu", name="Actions for alpha-one", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    page.keyboard.press("Control+k")
    expect(page.get_by_role("menu", name="Actions for alpha-one", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_role("menu")).to_have_count(0)
    page.keyboard.press("Escape")
    page.keyboard.press("Control+k")
    expect(page.get_by_role("dialog", name="Quick settings", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    page.keyboard.press("?")
    help_dialog = page.get_by_role("dialog", name="Keyboard shortcuts", exact=True)
    expect(help_dialog).to_contain_text("Ctrl+K / Cmd+K")
    page.keyboard.press("Escape")
    page.goto(f"{server.url}/#/repos/alpha")
    page.keyboard.press("Control+k")
    expect(page.get_by_role("dialog", name="Quick settings", exact=True)).to_be_visible()
