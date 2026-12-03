"""Breadcrumb destinations use the live browser snapshot, at desktop and phone width."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from jailbee.agent_status import AgentSummary, SessionMark
from tests.web_fakes import START, container, repo_group, snapshot_of
from tests_e2e.server import E2EServer
from tests_e2e.sessions import SESSION_ID, SESSION_TITLE


@pytest.mark.parametrize(
    "theme,profile", [("Light", "normal"), ("Dark", "normal"), ("E-ink", "e-ink")]
)
def test_gallery_breadcrumb_popups_keep_their_panel_theme(
    logged_in: Page, theme: str, profile: str
) -> None:
    page = logged_in
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{page.url.split('#')[0]}#/ui")
    panel = page.get_by_role(
        "region", name=f"JailBee palette, {theme} theme, {profile} profile", exact=True
    )
    group = panel.locator(".group").filter(
        has=page.get_by_role("heading", name="Breadcrumb popups", exact=True)
    )
    for label, cards, links in [("Repository breadcrumb", 3, 4), ("Container breadcrumb", 1, 3)]:
        trigger = group.get_by_role("button", name=label, exact=True)
        expect(trigger).to_be_visible()
        trigger.click()
        popup = page.get_by_role("dialog", name=label, exact=True)
        expect(popup).to_be_visible()
        expect(popup.locator("[data-container]")).to_have_count(cards)
        expect(popup.get_by_role("link")).to_have_count(links)
        scope = popup.locator("..")
        expect(scope).to_have_attribute(
            "data-theme", {"Light": "light", "Dark": "dark", "E-ink": "eink"}[theme]
        )
        expect(scope).to_have_attribute("data-profile", "eink" if profile == "e-ink" else "normal")
        page.keyboard.press("Escape")
        expect(popup).not_to_be_visible()


FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "transcripts" / "claude"
OTHER_ID = "22222222-2222-4222-8222-222222222222"


@pytest.fixture
def server(make_server: Callable[..., E2EServer], tmp_path: Path) -> E2EServer:
    home = tmp_path / "claude"
    shutil.copytree(FIXTURES, home)
    server = make_server(agent_homes={"work": [("claude", home)]}.get, clock=lambda: START)
    summary = AgentSummary(
        "claude",
        "busy",
        START,
        None,
        3,
        session_ids=(SESSION_ID, OTHER_ID),
        sessions=(
            SessionMark("idle", START - timedelta(hours=2), OTHER_ID, "hello there"),
            SessionMark("busy", START - timedelta(minutes=2), SESSION_ID, SESSION_TITLE),
            SessionMark("waiting", START, latest_task="No session id"),
        ),
    )
    server.push(
        snapshot_of(
            repo_group(
                "work",
                container("work-stopped", "work", state="Stopped"),
                container("work-main", "work", agent_status=(summary,)),
                container("work-two", "work"),
            ),
            repo_group("other", container("other-main", "other")),
        )
    )
    return server


@pytest.mark.parametrize("width", [390, 1280])
def test_repository_popup_lists_only_its_cards_and_navigates(
    server: E2EServer, logged_in: Page, width: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.goto(f"{server.url}/#/containers/work-main")
    breadcrumb = page.get_by_role("navigation", name="Breadcrumb")
    trigger = breadcrumb.get_by_role("button", name="work", exact=True)
    trigger.click()
    popup = page.get_by_role("dialog", name="work", exact=True)
    expect(popup).to_be_visible()
    expect(popup.get_by_role("link")).to_have_text(["Repository view", "main", "two", "stopped"])
    expect(popup.locator("[data-container]")).to_have_count(3)
    expect(popup.get_by_role("button")).to_have_count(0)
    expect(popup.get_by_role("link", name="Repository view")).to_be_focused()
    box = popup.bounding_box()
    assert box is not None and 0 <= box["x"] and box["x"] + box["width"] <= width
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.keyboard.press("Escape")
    expect(popup).not_to_be_visible()
    expect(trigger).to_be_focused()
    trigger.click()
    expect(popup).to_be_visible()
    scrim = page.locator('.ui-dialog-scrim')
    expect(scrim).to_be_visible()
    scrim.click(position={"x": width - 8, "y": 820})
    expect(popup).not_to_be_visible()
    trigger.click()
    popup.get_by_role("link", name="Repository view").click()
    expect(page).to_have_url(f"{server.url}/#/repos/work")
    expect(popup).not_to_be_visible()
    # The same crumb is available in the reader; navigation closes its overlay.
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION_ID}")
    trigger.click()
    popup.get_by_role("link", name="two", exact=True).click()
    expect(page).to_have_url(f"{server.url}/#/containers/work-two")
    expect(popup).not_to_be_visible()


@pytest.mark.parametrize("width", [390, 1280])
def test_container_popup_lists_sessions_and_supports_dismissal_and_keyboard_navigation(
    server: E2EServer, logged_in: Page, width: int
) -> None:
    page = logged_in
    page.set_viewport_size({"width": width, "height": 844})
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION_ID}")
    expect(page.get_by_role("heading", name=SESSION_TITLE, exact=True)).to_be_visible()
    trigger = page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "button", name="work-main", exact=True
    )
    trigger.click()
    popup = page.get_by_role("dialog", name="work-main", exact=True)
    expect(popup).to_be_visible()
    expect(popup.get_by_role("link")).to_have_count(3)
    expect(popup.get_by_role("link", name="main", exact=True)).to_have_attribute(
        "href", "#/containers/work-main"
    )
    current = popup.get_by_role("link", name=SESSION_TITLE + " claude: working, 2m")
    expect(current).to_have_attribute("aria-current", "true")
    expect(current.get_by_role("img", name="claude: working, 2m")).to_be_visible()
    sibling = popup.get_by_role("link", name="hello there claude: idle, 2h")
    expect(sibling).to_be_visible()
    expect(popup.get_by_text("No session id", exact=True)).to_have_count(0)
    expect(popup.get_by_role("button")).to_have_count(0)
    box = popup.bounding_box()
    assert box is not None and 0 <= box["x"] and box["x"] + box["width"] <= width
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.keyboard.press("Escape")
    expect(popup).not_to_be_visible()
    expect(trigger).to_be_focused()
    trigger.click()
    expect(popup).to_be_visible()
    scrim = page.locator('.ui-dialog-scrim')
    expect(scrim).to_be_visible()
    scrim.click(position={"x": width - 8, "y": 820})
    expect(popup).not_to_be_visible()
    trigger.click()
    page.keyboard.press("End")
    expect(sibling).to_be_focused()
    page.keyboard.press("Enter")
    expect(page).to_have_url(f"{server.url}/#/repos/work/sessions/claude/{OTHER_ID}")
    expect(page.get_by_role("heading", name="hello there", exact=True)).to_be_visible()
    expect(popup).not_to_be_visible()
    trigger.click()
    popup.get_by_role("link", name="main", exact=True).click()
    expect(page).to_have_url(f"{server.url}/#/containers/work-main")
    expect(popup).not_to_be_visible()
