"""Overlapping e-ink page turns, readable geometry and fixed page guides."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TypedDict, cast

import pytest
from playwright.sync_api import Page, expect

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.orchestration.view import ChildView
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import pause_reader_follow
from tests_e2e.server import E2EServer
from tests_e2e.test_session_reading import TITLE, open_transcript, wait_for_scroll_settled


@pytest.fixture
def server(make_server: Callable[..., E2EServer]) -> E2EServer:
    """No command menus: resolving them for the 121-container list takes
    seconds of server CPU. View-only menu items still arrive, at once. (A late
    menu must not shift the list; test_front_page_live checks the heading.)"""
    fresh = make_server(
        action_policy=RemoteWebConfig(commands=RemoteCommandPolicy(mode="disabled"))
    )
    fresh.push(snapshot_of())
    return fresh


class ReadingArea(TypedDict):
    top: float
    bottom: float
    y: float


def reading_area(page: Page) -> ReadingArea:
    return cast(
        ReadingArea,
        page.evaluate("""() => ({
        top: Number.parseFloat(getComputedStyle(document.querySelector('.page'))
            .getPropertyValue('--session-readable-top')) *
            Number.parseFloat(getComputedStyle(document.documentElement).zoom),
        bottom: document.querySelector('.agent-composer').getBoundingClientRect().top,
        y: window.scrollY,
    })"""),
    )


def open_paged_transcript(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, step: int
) -> None:
    open_transcript(page, make_server, tmp_path)
    page.evaluate(
        """step => {
            localStorage.setItem('jailbee.displayProfile', 'eink');
            localStorage.setItem('jailbee.theme', 'eink');
            localStorage.setItem('jailbee.pageStep', String(step));
        }""",
        step,
    )
    page.reload()
    expect(page.get_by_role("heading", name=TITLE, exact=True)).to_be_visible()
    pause_reader_follow(page)
    wait_for_scroll_settled(page)


# The step arithmetic and rounding for every step are usePager.test.ts cases;
# here one overlapping and one full step check the real session geometry
# (composer top, sticky title, interface zoom) at both widths.
@pytest.mark.parametrize(
    ("size", "step"),
    [((390, 800), 66), ((640, 320), 100)],
    ids=["phone-66", "landscape-100"],
)
def test_each_step_overlaps_without_skipping_readable_text(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    step: int,
    size: tuple[int, int],
) -> None:
    page.set_viewport_size({"width": size[0], "height": size[1]})
    open_paged_transcript(page, make_server, tmp_path, step)
    # A large safe-area inset exercises the short landscape readable area too.
    page.evaluate("document.documentElement.style.setProperty('--guard-bottom', '60px')")
    wait_for_scroll_settled(page)
    for _ in range(4):
        before = reading_area(page)
        page.keyboard.press("m")
        page.wait_for_function("y => window.scrollY > y", arg=before["y"])
        wait_for_scroll_settled(page)
        after = reading_area(page)
        moved = after["y"] - before["y"]
        readable = before["bottom"] - before["top"]
        assert moved == pytest.approx(int(readable * step / 100), abs=1)
        assert after["y"] + after["top"] <= before["y"] + before["bottom"] + 1
        if step == 100:
            expect(page.locator(".page-guide")).to_have_count(0)


# The hidden-title boundary is a FrontPage.test.ts case (title visible or
# not); each list keeps this real-geometry check with its title.
@pytest.mark.parametrize("view", ["front", "repo", "container"])
def test_list_page_turns_reserve_the_visible_title_boundary(
    server: E2EServer, logged_in: Page, view: str
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 800, "height": 600})
    parent = container("work-orch", repo="work")
    children = [
        container(
            f"work-task-{i:02}", repo="work", child=ChildView(parent.name, "working", (), False, ())
        )
        for i in range(120)
    ]
    server.push(snapshot_of(repo_group("work", parent, *children)))
    page.evaluate("""() => {
        localStorage.setItem('jailbee.displayProfile', 'eink');
        localStorage.setItem('jailbee.showTitleBar', '1');
        localStorage.setItem('jailbee.pageStep', '100');
    }""")
    path = {"front": "/", "repo": "/repos/work", "container": "/containers/work-orch"}[view]
    page.goto(f"{server.url}/#{path}")
    page.reload()
    expect(page.get_by_role("button", name="Quick settings", exact=True)).to_be_visible()
    expect(page.locator('a[href$="work-task-59"]').first).to_be_attached()
    page.evaluate("window.scrollTo(0, 0)")
    wait_for_scroll_settled(page)
    # The first turn consumes the top padding too. Subsequent turns are full
    # readable pages with the title already in its sticky position.
    page.keyboard.press("m")
    page.wait_for_function("scrollY > 0")
    wait_for_scroll_settled(page)
    for turn in range(4):
        before = page.evaluate("""() => ({y: scrollY,
            top: document.querySelector('.title-bar').getBoundingClientRect().bottom,
            bottom: document.querySelector('.bottom-guard').getBoundingClientRect().top})""")
        page.keyboard.press("m")
        page.wait_for_function("y => scrollY > y", arg=before["y"])
        wait_for_scroll_settled(page)
        after = page.evaluate("window.scrollY")
        moved = after - before["y"]
        readable = int(before["bottom"] - before["top"])
        # Sticking the title removes the page's initial top padding, rebuilding
        # the grid. Its first turn may finish that shortened page; later turns
        # must cover a full readable page, and no turn may skip any text.
        if turn == 0:
            assert 0 < moved <= readable + 1
        else:
            assert moved == pytest.approx(readable, abs=1)
        assert after + before["top"] <= before["y"] + before["bottom"] + 1


@pytest.mark.parametrize("step", [50, 66, 75, 100])
def test_fixed_guides_match_turns_in_both_directions(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, step: int
) -> None:
    page.set_viewport_size({"width": 390, "height": 800})
    open_paged_transcript(page, make_server, tmp_path, step)
    guides = page.locator(".page-guide")
    expect(guides).to_have_count(0 if step == 100 else 1 if step == 50 else 2)
    before = reading_area(page)
    readable = before["bottom"] - before["top"]
    expected = [] if step == 100 else sorted({1 - step / 100, step / 100})
    positions = guides.evaluate_all("els => els.map(el => el.getBoundingClientRect().top)")
    for position, fraction in zip(positions, expected, strict=True):
        assert position == pytest.approx(before["top"] + readable * fraction, abs=1)
    if positions:
        assert guides.first.evaluate("el => el.getBoundingClientRect().height") == pytest.approx(
            0.9, abs=0.05
        )
        expect(guides.first).to_have_css("background-color", "rgb(0, 0, 0)")
        expect(guides.first).to_have_css("pointer-events", "none")

    page.keyboard.press("m")
    wait_for_scroll_settled(page)
    after = reading_area(page)
    moved = after["y"] - before["y"]
    assert moved == pytest.approx(int(readable * step / 100), abs=1)
    if positions:
        # Text at the lower guide lands at the readable top on PageDown.
        assert positions[-1] - moved == pytest.approx(after["top"], abs=1)
    page.keyboard.press("n")
    wait_for_scroll_settled(page)
    back = reading_area(page)
    assert after["y"] - back["y"] == pytest.approx(moved, abs=1)
    if positions:
        # Text at the upper guide lands at the readable bottom on PageUp.
        assert positions[0] + moved == pytest.approx(back["bottom"], abs=1)
    assert guides.evaluate_all(
        "els => els.map(el => el.getBoundingClientRect().top)"
    ) == pytest.approx(positions)
    page.mouse.wheel(0, 10)
    page.wait_for_function("y => scrollY > y", arg=back["y"])
    wait_for_scroll_settled(page)
    assert guides.evaluate_all(
        "els => els.map(el => el.getBoundingClientRect().top)"
    ) == pytest.approx(positions)
