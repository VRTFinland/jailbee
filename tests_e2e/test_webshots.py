"""Every web fixture runs against the real authenticated dashboard."""

from pathlib import Path

import pytest
import yaml
from PIL import Image
from playwright.sync_api import Browser, Page, expect

from website.shots.fixture import load_world
from website.webshots.fixture import parse_web
from website.webshots.runner import NullRecorder, RunOptions, run

FIXTURES = Path(__file__).resolve().parents[1] / "website/shots/fixtures"
WEB_FIXTURES = [
    p for p in sorted(FIXTURES.glob("*.yaml")) if "web" in yaml.safe_load(p.read_text())
]


@pytest.mark.parametrize("fixture", WEB_FIXTURES, ids=lambda p: p.stem)
def test_web_fixture_runs(fixture: Path, tmp_path: Path, browser: Browser) -> None:
    raw = yaml.safe_load(fixture.read_text())
    web = parse_web(raw["web"])

    class AssertSignedIn(NullRecorder):
        def step(self, page: Page, kind: str) -> None:
            if kind == "goto":
                expect(page.get_by_role("banner")).to_be_visible()
                expect(page.get_by_label("PIN")).to_have_count(0)
                if fixture.stem == "web-home":
                    expect(page.get_by_text("harbor", exact=False).first).to_be_visible()
                    assert page.evaluate("Date.now()") == 1795348800000
            if kind == "wait" and fixture.stem == "web-home":
                assert page.evaluate("Date.now()") == 1795348800200

    result = run(load_world(fixture), RunOptions(web, tmp_path, browser=browser), AssertSignedIn())
    assert result.completed == len(web.steps)
    assert len(result.stills) == sum(kind == "shot" for kind, _ in web.steps)
    for path in result.stills:
        with Image.open(path) as image:
            assert image.format == "PNG"
            assert image.size == tuple(int(v * web.scale) for v in web.viewport)
