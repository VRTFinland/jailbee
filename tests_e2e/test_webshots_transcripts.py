"""Exercise scripted agent conversations through the live dashboard."""

from pathlib import Path

import yaml
from playwright.sync_api import Browser, Page, expect

from website.shots.fixture import load_world
from website.webshots.fixture import parse_web
from website.webshots.runner import NullRecorder, RunOptions, run

FIXTURE = Path(__file__).resolve().parents[1] / "website/shots/fixtures/web-agent-tracer.yaml"


def test_question_answer_and_reply(tmp_path: Path, browser: Browser) -> None:
    raw = yaml.safe_load(FIXTURE.read_text())

    class CheckStory(NullRecorder):
        def step(self, page: Page, kind: str) -> None:
            if kind == "append":
                expect(page.get_by_role("complementary", name="Answer questions")).to_be_visible()
            if kind == "send":
                expect(page.get_by_text("Q1: a", exact=False).last).to_be_visible()
                expect(
                    page.locator(".context-strip").get_by_role("img", name="working", exact=True)
                ).to_be_visible()
            if kind == "reply":
                expect(page.get_by_text("The release is ready.", exact=True)).to_be_visible()
                expect(
                    page.locator(".context-strip").get_by_role("img", name="working", exact=True)
                ).to_have_count(0)
                expect(
                    page.locator(".context-strip").get_by_role("img", name="idle", exact=True)
                ).to_be_visible()
            if kind == "goto" and page.url.endswith("/#/"):
                session = page.get_by_role(
                    "link",
                    name="claude: idle · Model unknown · Context unknown · Cache unknown",
                    exact=True,
                )
                expect(session).to_be_visible()
                expect(session).to_have_attribute(
                    "href", "#/repos/harbor/sessions/claude/33333333-3333-4333-8333-333333333333"
                )

    result = run(
        load_world(FIXTURE),
        RunOptions(parse_web(raw["web"]), tmp_path, browser=browser),
        CheckStory(),
    )
    assert result.completed == len(raw["web"]["steps"])


def test_mark_follows_visible_append(tmp_path: Path, browser: Browser) -> None:
    raw = yaml.safe_load(FIXTURE.read_text())
    raw["web"]["steps"] = [
        raw["web"]["steps"][0],
        {"record_start": {}},
        {
            "append": {
                "session": "33333333-3333-4333-8333-333333333333",
                "messages": [{"role": "assistant", "text": "Unique marker text"}],
            },
        },
        {"mark": "visible"},
        {"wait": 0.1},
        {"record_stop": {}},
    ]

    class Observe(NullRecorder):
        def ready(self, page: Page) -> None:
            self.page = page

        def mark(self, name: str, logical_time: float) -> float:
            assert self.page.get_by_text("Unique marker text").count() == 1
            return logical_time

    run(
        load_world(FIXTURE), RunOptions(parse_web(raw["web"]), tmp_path, browser=browser), Observe()
    )


def test_null_recorder_mark_is_clip_relative(tmp_path: Path, browser: Browser) -> None:
    raw = yaml.safe_load(FIXTURE.read_text())
    raw["web"]["steps"] = [
        {"wait": 0.2},
        {"record_start": {}},
        {"wait": 0.1},
        {"mark": "inside"},
        {"record_stop": {}},
    ]
    result = run(
        load_world(FIXTURE),
        RunOptions(parse_web(raw["web"]), tmp_path, browser=browser),
        NullRecorder(),
    )
    assert abs(result.marks["inside"] - 0.1) < 1e-6


def test_replay_advances_clip_time(tmp_path: Path, browser: Browser) -> None:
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
    result = run(
        load_world(FIXTURE),
        RunOptions(parse_web(raw["web"]), tmp_path, browser=browser),
        NullRecorder(),
    )
    assert result.marks["replayed"] > 0
