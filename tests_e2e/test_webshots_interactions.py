"""Interaction steps publish their effects to real dashboard clients."""

from pathlib import Path

import yaml
from playwright.sync_api import Page, expect

from website.shots.fixture import load_world
from website.webshots.fixture import parse_web
from website.webshots.runner import NullRecorder, RunOptions, run

FIXTURE = Path(__file__).resolve().parents[1] / "website/shots/fixtures/web-interactions.yaml"


def test_interactions_visible_to_multiple_pages(tmp_path: Path) -> None:
    raw = yaml.safe_load(FIXTURE.read_text())
    web = parse_web(raw["web"])

    class Observer(NullRecorder):
        other: Page

        def ready(self, page: Page) -> None:
            self.other = page.context.new_page()
            self.other.goto(page.context.pages[0].url if page.url != "about:blank" else "about:blank")

        def step(self, page: Page, kind: str) -> None:
            if kind == "goto" and self.other.url == "about:blank":
                self.other.goto(page.url)
                expect(self.other.get_by_role("banner")).to_be_visible()
            if kind == "set":
                expect(self.other.get_by_role("link", name="studio", exact=True)).to_contain_text("running")
            if kind == "type":
                expect(page.locator('input[type="search"]')).to_have_value("demo")

    result = run(load_world(FIXTURE), RunOptions(web, tmp_path), Observer())
    assert result.completed == len(web.steps)
    assert result.marks["start"] == 0
    assert result.marks["end"] > 0.2
