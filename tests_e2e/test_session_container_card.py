"""The optional container card in the conversation's right gutter (#269)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Page, expect

from jailbee.agent_status import AgentSummary, SessionMark
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.server import E2EServer
from tests_e2e.test_session_reading import SESSION, open_transcript

CARD = "[data-session-container-card]"


def open_with_container(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    *,
    width: int = 1800,
    setting: bool = True,
    content_width: str | None = None,
) -> E2EServer:
    page.set_viewport_size({"width": width, "height": 800})
    server, _ = open_transcript(page, make_server, tmp_path)
    since = server.deps.clock()
    summary = AgentSummary(
        "claude",
        "busy",
        since,
        None,
        1,
        session_ids=(SESSION,),
        sessions=(SessionMark("busy", since=since, session_id=SESSION),),
    )
    server.push(snapshot_of(repo_group("work", container("work-1", agent_status=(summary,)))))
    page.evaluate(
        "([on, cw]) => { localStorage.setItem('jailbee.sessionContainerCard', on ? '1' : '0');"
        " if (cw) localStorage.setItem('jailbee.contentWidth', cw) }",
        [setting, content_width],
    )
    page.reload()
    expect(page.locator(".page")).to_be_visible()
    return server


def test_card_sits_sticky_beside_the_transcript_and_opens_the_container(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    open_with_container(page, make_server, tmp_path)
    card = page.locator(CARD)
    expect(card).to_be_visible()
    box = card.bounding_box()
    page_box = page.locator(".page").bounding_box()
    assert box and page_box
    assert box["x"] >= page_box["x"] + page_box["width"] - 1
    assert box["x"] + box["width"] <= 1800
    top = box["y"]
    page.mouse.wheel(0, 1500)
    page.wait_for_timeout(300)  # timing-policy: observe that the sticky card does not move
    moved = card.bounding_box()
    assert moved and abs(moved["y"] - top) < 2
    expect(card).to_be_visible()
    url = page.url
    card.get_by_role("button", name="Collapse container card").click()
    expect(card.get_by_role("button", name="Restore container card", exact=False)).to_be_visible()
    assert page.url == url
    page.reload()
    expect(card.get_by_role("button", name="Restore container card", exact=False)).to_be_visible()
    card.get_by_role("button", name="Restore container card", exact=False).click()
    expect(card.get_by_role("button", name="Collapse container card")).to_be_visible()


def test_card_is_absent_on_a_phone_with_the_setting_off_and_at_full_width(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    open_with_container(page, make_server, tmp_path, width=390)
    expect(page.locator(CARD).get_by_role("button", name="Restore container card", exact=False)).to_be_visible()
    page.set_viewport_size({"width": 1800, "height": 800})
    expect(page.locator(CARD)).to_be_visible()
    page.evaluate("localStorage.setItem('jailbee.sessionContainerCard', '0')")
    page.reload()
    expect(page.locator(".page")).to_be_visible()
    expect(page.locator(CARD)).to_have_count(0)
    page.evaluate(
        "localStorage.setItem('jailbee.sessionContainerCard', '1');"
        " localStorage.setItem('jailbee.contentWidth', 'full')"
    )
    page.reload()
    expect(page.locator(".page")).to_be_visible()
    expect(page.locator(CARD)).to_be_visible()
