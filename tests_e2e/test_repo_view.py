"""Repository sessions use the gallery rows without changing navigation."""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.server import E2EServer
from tests_e2e.sessions import SESSION_TITLE

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "transcripts" / "claude"


@pytest.fixture(autouse=True)
def session_list_preferences(page: Page) -> None:
    """Keep these list/reader regression cases in their explicit all-sessions mode.

    Default live filtering and shortcut navigation are covered in test_live_sessions.
    """
    page.add_init_script(
        "localStorage.setItem('jailbee.liveSessionsOnly', '0'); "
        "localStorage.setItem('jailbee.openOnlyLiveSession', '0')"
    )


@pytest.fixture
def server(make_server: Callable[..., E2EServer], tmp_path: Path) -> E2EServer:
    home = tmp_path / "claude"
    shutil.copytree(FIXTURES, home)
    server = make_server(agent_homes={"work": [("claude", home)]}.get)
    server.push(snapshot_of(repo_group("work", container("work-main", "work"))))
    return server


@pytest.mark.parametrize("width", [390, 1440])
def test_family_cards_match_independent_card_width(
    server: E2EServer, logged_in: Page, width: int
) -> None:
    from jailbee.orchestration.view import ChildView

    server.push(
        snapshot_of(
            repo_group(
                "work",
                container("work-parent"),
                container("work-child-a", child=ChildView("work-parent", "working", (), False, ())),
                container("work-child-b", child=ChildView("work-parent", "working", (), False, ())),
                container("work-independent"),
            )
        )
    )
    logged_in.set_viewport_size({"width": width, "height": 900})
    logged_in.reload()
    cards = logged_in.locator('[data-repo="work"] [data-container]')
    expect(cards).to_have_count(4)
    expect(logged_in.locator("[data-family]")).to_contain_text("2 children")
    boxes = [cards.nth(i).bounding_box() for i in range(4)]
    assert all(box is not None for box in boxes)
    widths = [box["width"] for box in boxes if box]
    assert max(widths) - min(widths) < 1
    if width == 390:
        assert len({round(box["x"]) for box in boxes if box}) == 1


@pytest.mark.parametrize("theme", ["light", "dark", "eink"])
@pytest.mark.parametrize("width", [390, 1280])
def test_repo_sessions_match_gallery_rows_and_metadata_opens_the_transcript(
    server: E2EServer, logged_in: Page, tmp_path: Path, theme: str, width: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.evaluate("t => localStorage.setItem('jailbee.theme', t)", theme)
    page.reload()
    page.get_by_role("link", name="work", exact=True).click()
    link = page.get_by_role(
        "link", name=re.compile(rf"^{re.escape(SESSION_TITLE)} claude unattributed ")
    )
    row = page.get_by_role("listitem").filter(has=link)
    expect(row).to_be_visible()
    expect(row).to_contain_text("claude")
    expect(row).to_contain_text("unattributed")
    expect(row.locator("time")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    look = row.evaluate(
        "el => { const s = getComputedStyle(el); return [s.borderRadius, "
        "s.backgroundColor, s.color, s.borderColor, s.minHeight] }"
    )
    page.screenshot(path=tmp_path / f"repo-{theme}-{width}.png", full_page=True)

    page.goto(f"{server.url}/#/ui")
    label = {"light": "Light", "dark": "Dark", "eink": "E-ink"}[theme]
    panel = page.get_by_role(
        "region", name=f"JailBee palette, {label} theme, normal profile", exact=True
    )
    reference = panel.get_by_role("listitem").filter(has_text="fix-issue-165").first
    assert look == reference.evaluate(
        "el => { const s = getComputedStyle(el); return [s.borderRadius, "
        "s.backgroundColor, s.color, s.borderColor, s.minHeight] }"
    )
    reference.screenshot(path=tmp_path / f"gallery-row-{theme}-{width}.png")

    page.goto(f"{server.url}/#/repos/work")
    expect(row).to_be_visible()
    metadata = row.locator("time").bounding_box()
    box = row.bounding_box()
    assert metadata and box
    row.click(position={"x": metadata["x"] - box["x"] + 4, "y": metadata["y"] - box["y"] + 4})
    expect(page).to_have_url(re.compile(r"#/repos/work/sessions/claude/"))
    expect(page.get_by_text("Done.", exact=True)).to_be_visible()
