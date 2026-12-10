"""Interaction steps publish their effects to real dashboard clients."""

from pathlib import Path

import yaml
from playwright.sync_api import Browser, Page, expect

from website.shots.fixture import load_world
from website.webshots.fixture import parse_web
from website.webshots.recording import FrameRecorder
from website.webshots.runner import NullRecorder, RunOptions, run

FIXTURE = Path(__file__).resolve().parents[1] / "website/shots/fixtures/web-interactions.yaml"


def test_interactions_visible_to_multiple_pages(tmp_path: Path, browser: Browser) -> None:
    raw = yaml.safe_load(FIXTURE.read_text())
    web = parse_web(raw["web"])

    class Observer(NullRecorder):
        other: Page

        def ready(self, page: Page) -> None:
            self.other = page.context.new_page()
            self.other.goto(
                page.context.pages[0].url if page.url != "about:blank" else "about:blank"
            )

        def step(self, page: Page, kind: str) -> None:
            if kind == "goto" and self.other.url == "about:blank":
                self.other.goto(page.url)
                expect(self.other.get_by_role("banner")).to_be_visible()
            if kind == "set":
                expect(
                    self.other.locator('[data-container="harbor-studio"]').get_by_role(
                        "button", name="running, lifecycle of studio", exact=True
                    )
                ).to_be_visible()
            if kind == "type":
                expect(page.locator('input[type="search"]')).to_have_value("demo")

    result = run(load_world(FIXTURE), RunOptions(web, tmp_path, browser=browser), Observer())
    assert result.completed == len(web.steps)
    assert result.marks["start"] == 0
    assert result.marks["end"] > 0.2


def test_seeded_typing_has_reproducible_logical_duration(tmp_path: Path, browser: Browser) -> None:
    raw = yaml.safe_load(FIXTURE.read_text())
    world = load_world(FIXTURE)
    web = parse_web(raw["web"])
    first = run(world, RunOptions(web, tmp_path, browser=browser), NullRecorder())
    second = run(world, RunOptions(web, tmp_path, browser=browser), NullRecorder())
    assert first.marks == second.marks
    raw["web"]["steps"][-2]["type"]["seed"] = 8
    changed = run(
        world, RunOptions(parse_web(raw["web"]), tmp_path, browser=browser), NullRecorder()
    )
    assert changed.marks["end"] != first.marks["end"]


def test_scroll_moves_through_intermediate_positions(tmp_path: Path, browser: Browser) -> None:
    raw = yaml.safe_load(FIXTURE.read_text())
    raw["web"]["steps"] = [
        {"goto": "/"},
        {"record_start": None},
        {"scroll": {"target": {"css": "#scroll-destination"}, "duration": 0.3}},
        {"record_stop": None},
    ]

    class ObserveScroll(FrameRecorder):
        def step(self, page: Page, kind: str) -> None:
            if kind == "goto":
                page.evaluate("""() => {
                    const box = document.createElement('div');
                    box.style.cssText = 'height:100px;overflow:auto;position:fixed;top:0;left:0';
                    const spacer = document.createElement('div');
                spacer.style.height = '500px';
                const end = document.createElement('div');
                end.id = 'scroll-destination'; end.textContent = 'end';
                box.append(spacer, end);
                    document.body.append(box);
                    window.scrollSamples = [];
                    box.addEventListener('scroll', () => window.scrollSamples.push(box.scrollTop));
                }""")
            if kind == "scroll":
                samples = page.evaluate("window.scrollSamples")
                assert len(set(samples)) >= 3
                assert samples[0] < samples[-1]

    run(
        load_world(FIXTURE),
        RunOptions(parse_web(raw["web"]), tmp_path, browser=browser),
        ObserveScroll(tmp_path / "scroll.mp4"),
    )
