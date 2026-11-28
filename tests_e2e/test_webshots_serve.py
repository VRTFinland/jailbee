"""The serve URL authenticates a fresh browser context."""

from pathlib import Path

import yaml
from playwright.sync_api import Browser, expect

from website.shots.fixture import load_world
from website.webshots.fixture import parse_web
from website.webshots.runner import RunOptions, environment


def test_login_url_authenticates_new_context(browser: Browser) -> None:
    fixture = Path(__file__).resolve().parents[1] / "website/shots/fixtures/web-home.yaml"
    raw = yaml.safe_load(fixture.read_text())
    with environment(
        load_world(fixture), RunOptions(parse_web(raw["web"]), Path("."), browser=browser)
    ) as env:
        assert env.page.context.browser == browser
        fresh = browser.new_context()
        try:
            page = fresh.new_page()
            page.goto(env.login_url)
            expect(page.get_by_role("banner")).to_be_visible()
            expect(page.get_by_label("PIN")).to_have_count(0)
            assert page.evaluate("Date.now()") < 1800000000000
        finally:
            fresh.close()
    assert browser.is_connected()
