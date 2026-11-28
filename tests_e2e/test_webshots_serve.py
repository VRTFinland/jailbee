"""The serve URL authenticates a fresh browser context."""

from pathlib import Path

from dataclasses import replace

import pytest
import yaml
from playwright.sync_api import Browser, Page, expect

from website.shots.fixture import load_world
from website.webshots.fixture import parse_web
from website.webshots.runner import NullRecorder, RunOptions, environment, run


def test_login_url_authenticates_new_context(browser: Browser) -> None:
    fixture = Path(__file__).resolve().parents[1] / "website/shots/fixtures/web-home.yaml"
    raw = yaml.safe_load(fixture.read_text())
    world = load_world(fixture)
    assert world.now is not None
    with environment(
        world, RunOptions(parse_web(raw["web"]), Path("."), browser=browser)
    ) as env:
        assert env.page.context.browser == browser
        fresh = browser.new_context()
        try:
            page = fresh.new_page()
            page.goto(env.login_url)
            expect(page.get_by_role("banner")).to_be_visible()
            expect(page.get_by_label("PIN")).to_have_count(0)
            assert abs(page.evaluate("Date.now()") - world.now.timestamp() * 1000) < 2000
            page.reload()
            expect(page.get_by_role("banner")).to_be_visible()
            assert abs(page.evaluate("Date.now()") - world.now.timestamp() * 1000) < 2000
        finally:
            fresh.close()
    assert browser.is_connected()


def test_serve_interrupt_closes_context(
    tmp_path: Path, browser: Browser, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from website.webshots.life import AmbientLife

    fixture = Path(__file__).resolve().parents[1] / "website/shots/fixtures/web-home.yaml"

    def interrupt(self: AmbientLife, page: Page, seconds: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(AmbientLife, "wait", interrupt)

    class ObserveClose(NullRecorder):
        def ready(self, page: Page) -> None:
            self.page = page
            self.closed = False

        def close(self) -> None:
            self.closed = True

    recorder = ObserveClose()
    result = run(load_world(fixture), RunOptions(parse_web({"steps": []}), tmp_path,
                 serve=True, browser=browser), recorder)
    assert result.completed == 0
    assert recorder.closed and recorder.page.is_closed()
    assert "/webshots-login.html#" in capsys.readouterr().out
    assert browser.is_connected()


def test_missing_browser_build_explains_remedy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jailbee.web import assets

    fixture = Path(__file__).resolve().parents[1] / "website/shots/fixtures/web-home.yaml"
    monkeypatch.setattr(assets, "default_static_dir", lambda: tmp_path / "missing")
    with pytest.raises(ValueError, match="run make web"):
        run(load_world(fixture), RunOptions(parse_web({"steps": []}), tmp_path), NullRecorder())
