"""Exercise scripted agent conversations through the live dashboard."""

from pathlib import Path

import yaml
from playwright.sync_api import Page, expect

from website.shots.fixture import load_world
from website.webshots.fixture import parse_web
from website.webshots.runner import NullRecorder, RunOptions, run

FIXTURE = Path(__file__).resolve().parents[1] / "website/shots/fixtures/web-agent-tracer.yaml"


def test_question_answer_and_reply(tmp_path: Path) -> None:
    raw = yaml.safe_load(FIXTURE.read_text())

    class CheckStory(NullRecorder):
        def step(self, page: Page, kind: str) -> None:
            if kind == "append":
                expect(page.get_by_role("complementary", name="Answer questions")).to_be_visible()
            if kind == "send":
                expect(page.get_by_text("Q1: a", exact=False).last).to_be_visible()
                expect(page.locator("header").get_by_text("working", exact=False)).to_be_visible()
            if kind == "reply":
                expect(page.get_by_text("The release is ready.", exact=True)).to_be_visible()
                expect(page.locator("header").get_by_text("working", exact=False)).to_have_count(0)
            if kind == "goto" and page.url.endswith("/#/"):
                expect(page.locator('[data-session-status="idle"]')).to_be_visible()

    result = run(load_world(FIXTURE), RunOptions(parse_web(raw["web"]), tmp_path), CheckStory())
    assert result.completed == len(raw["web"]["steps"])


def test_replay_advances_clip_time(tmp_path: Path) -> None:
    raw = yaml.safe_load(FIXTURE.read_text())
    raw["web"]["steps"] = [
        {
            "replay": {
                "session": "33333333-3333-4333-8333-333333333333",
                "corpus": "thinking",
                "speed": 10000,
            }
        },
        {"mark": "replayed"},
    ]
    result = run(load_world(FIXTURE), RunOptions(parse_web(raw["web"]), tmp_path), NullRecorder())
    assert result.marks["replayed"] > 0
