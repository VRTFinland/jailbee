"""Overlapping e-ink page turns, readable geometry and the previous-page guide."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TypedDict, cast

import pytest
from playwright.sync_api import Page, expect

from jailbee.orchestration.view import ChildView
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import pause_reader_follow
from tests_e2e.server import E2EServer
from tests_e2e.test_session_reading import TITLE, open_transcript, wait_for_scroll_settled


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


@pytest.mark.parametrize("step", [100, 90, 75, 66, 50])
@pytest.mark.parametrize("size", [(390, 800), (640, 320)], ids=["phone", "landscape"])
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


@pytest.mark.parametrize("visible", [True, False], ids=["title", "hidden-title"])
@pytest.mark.parametrize("view", ["front", "repo", "container"])
def test_list_page_turns_reserve_the_visible_title_boundary(
    server: E2EServer, logged_in: Page, view: str, visible: bool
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
    page.evaluate(
        """visible => {
        localStorage.setItem('jailbee.displayProfile', 'eink');
        localStorage.setItem('jailbee.showTitleBar', visible ? '1' : '0');
        localStorage.setItem('jailbee.pageStep', '100');
    }""",
        visible,
    )
    path = {"front": "/", "repo": "/repos/work", "container": "/containers/work-orch"}[view]
    page.goto(f"{server.url}/#{path}")
    page.reload()
    expect(page.get_by_role("button", name="Quick settings", exact=True)).to_be_visible()
    expect(page.locator('a[href="#/containers/work-task-59"]').first).to_be_attached()
    page.evaluate("window.scrollTo(0, 0)")
    wait_for_scroll_settled(page)
    # The first turn consumes the top padding too. Subsequent turns are full
    # readable pages with the title already in its sticky position.
    page.keyboard.press("m")
    page.wait_for_function("scrollY > 0")
    wait_for_scroll_settled(page)
    for turn in range(4):
        before = page.evaluate("""() => ({y: scrollY,
            top: document.querySelector('.title-bar')?.getBoundingClientRect().bottom ?? 0,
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


def test_hidden_session_title_keeps_page_turns_contiguous(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    open_paged_transcript(page, make_server, tmp_path, 100)
    page.add_init_script("localStorage.removeItem('jailbee.readingPositions')")
    page.evaluate("localStorage.setItem('jailbee.showTitleBar', '0')")
    page.reload()
    expect(page.locator(".title-bar")).to_have_count(0)
    expect(page.locator(".entry.assistant")).to_have_count(24)
    pause_reader_follow(page, title_visible=False)
    wait_for_scroll_settled(page)
    before = reading_area(page)
    assert before["top"] == 0
    page.keyboard.press("m")
    page.wait_for_function("y => scrollY > y", arg=before["y"])
    wait_for_scroll_settled(page)
    after = reading_area(page)
    assert after["y"] - before["y"] == pytest.approx(int(before["bottom"]), abs=1)
    assert after["y"] <= before["y"] + before["bottom"] + 1


@pytest.mark.parametrize("step", [90, 75, 66, 50])
def test_guide_marks_every_previous_bottom_then_disappears_on_backward_turn_or_scroll(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, step: int
) -> None:
    page.set_viewport_size({"width": 390, "height": 800})
    open_paged_transcript(page, make_server, tmp_path, step)
    before = reading_area(page)
    page.keyboard.press("m")
    wait_for_scroll_settled(page)
    guide = page.locator(".page-guide")
    expect(guide).to_be_visible()
    after = reading_area(page)
    assert guide.evaluate("el => el.getBoundingClientRect().top") == pytest.approx(
        before["y"] + before["bottom"] - after["y"], abs=1
    )
    assert guide.evaluate("el => el.getBoundingClientRect().height") == pytest.approx(0.9, abs=0.05)
    expect(guide).to_have_css("background-color", "rgb(0, 0, 0)")
    expect(guide).to_have_css("pointer-events", "none")
    for _ in range(3):
        before = reading_area(page)
        page.keyboard.press("m")
        wait_for_scroll_settled(page)
        expect(guide).to_be_visible()
        after = reading_area(page)
        assert guide.evaluate("el => el.getBoundingClientRect().top") == pytest.approx(
            before["y"] + before["bottom"] - after["y"], abs=1
        )
    page.mouse.wheel(0, 10)
    expect(guide).to_have_count(0)
    page.keyboard.press("m")
    wait_for_scroll_settled(page)
    expect(guide).to_be_visible()
    page.keyboard.press("n")
    expect(guide).to_have_count(0)
