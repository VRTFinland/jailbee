"""Every web fixture runs against the real authenticated dashboard."""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
import yaml
from PIL import Image
from playwright.sync_api import Browser, Page, expect

from jailbee.agent_status import SessionMark
from website.shots.fixture import load_world
from website.webshots.fixture import parse_web
from website.webshots.runner import NullRecorder, RunOptions, run

FIXTURES = Path(__file__).resolve().parents[1] / "website/shots/fixtures"
WEB_FIXTURES = [
    p for p in sorted(FIXTURES.glob("*.yaml")) if "web" in yaml.safe_load(p.read_text())
]


def test_relative_activity_uses_fixture_now(tmp_path: Path, browser: Browser) -> None:
    fixture = FIXTURES / "web-home.yaml"
    world = load_world(fixture)
    assert world.now is not None
    group = world.groups[0]
    container = group.containers[0]
    summary = container.agent_status[0]
    summary = replace(
        summary,
        sessions=(
            SessionMark(
                state="idle",
                since=world.now - timedelta(minutes=3),
            ),
        ),
    )
    world = replace(
        world,
        groups=[
            replace(
                group,
                containers=[
                    replace(
                        container,
                        agent_status=(summary,),
                    )
                ],
            )
        ],
    )
    web = parse_web({"steps": [{"goto": "/"}, {"wait": 60}, {"goto": "/"}]})

    class AssertAge(NullRecorder):
        opened = 0

        def step(self, page: Page, kind: str) -> None:
            if kind == "goto":
                age = 3 + self.opened
                expect(
                    page.get_by_role(
                        "img",
                        name=(
                            f"claude: idle, {age}m · Model unknown · Context unknown"
                            " · Cache unknown"
                        ),
                        exact=True,
                    )
                ).to_be_visible()
                self.opened += 1

    # Advance the logical clock without a one-minute real sleep.
    from website.webshots.life import AmbientLife

    original = AmbientLife.wait
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            AmbientLife,
            "wait",
            lambda self, page, seconds: original(self, page, seconds, sleep=False),
        )
        run(world, RunOptions(web, tmp_path, browser=browser), AssertAge())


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
            if fixture.stem in {"web-phone-story", "web-desktop-story"}:
                if kind == "send":
                    card = page.locator("section.entry.user").last.get_by_label("Sent answers")
                    expect(card.locator(".answer-row").first).to_contain_text("Q1: a")
                    expect(card.locator(".answer-note")).to_have_text("Keep it friendly.")
                    expect(
                        page.locator(".context-strip").get_by_role(
                            "img", name="working", exact=True
                        )
                    ).to_be_visible()
                if kind == "reply":
                    expect(page.locator("section.entry.assistant").last).to_contain_text(
                        "I'll add a friendly sign-in link for returning members."
                    )
                    expect(
                        page.locator(".context-strip").get_by_role("img", name="idle", exact=True)
                    ).to_be_visible()

    result = run(load_world(fixture), RunOptions(web, tmp_path, browser=browser), AssertSignedIn())
    assert result.completed == len(web.steps)
    assert len(result.stills) == sum(kind == "shot" for kind, _ in web.steps)
    for path in result.stills:
        with Image.open(path) as image:
            assert image.format == "PNG"
            assert image.size == tuple(int(v * web.scale) for v in web.viewport)
