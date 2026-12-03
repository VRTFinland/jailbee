"""The reader's live state follows its own session without transcript appends."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from jailbee.agent_status import AgentSummary, SessionMark
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.server import E2EServer
from tests_e2e.test_session_reading import SESSION, open_transcript


@pytest.mark.parametrize(("profile", "width"), [("normal", 1280), ("eink", 390)])
def test_status_indicator_opens_only_session_items_with_matching_header(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    profile: str,
    width: int,
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    server, _ = open_transcript(page, make_server, tmp_path)
    page.evaluate("profile => localStorage.setItem('jailbee.displayProfile', profile)", profile)
    page.reload()
    since = server.deps.clock() - timedelta(seconds=181)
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
    trigger = page.locator(".title-bar").get_by_role("button", name="● working · 3m", exact=True)
    expect(trigger).to_be_visible()
    expect(trigger).to_have_attribute("title", "● working · 3m")
    # The whole indicator is a touch target, not only its painted chip.
    box = trigger.bounding_box()
    scale = page.locator("html").evaluate("el => parseFloat(getComputedStyle(el).zoom) || 1")
    assert box is not None and box["width"] >= 44 * scale - 1 and box["height"] >= 44 * scale - 1
    trigger.click()
    panel = page.get_by_role("dialog", name="Quick settings")
    expect(panel).to_be_visible()
    expect(panel.get_by_role("heading", name="● working · 3m", exact=True)).to_be_visible()
    expect(panel.get_by_role("button", name="More sessions", exact=False)).to_be_visible()
    expect(panel.get_by_role("button", name="Jump to…", exact=True)).to_be_visible()
    expect(panel.get_by_role("button", name="Close session…", exact=True)).to_be_visible()
    expect(panel.get_by_role("button", name="Repository", exact=True)).to_have_count(0)
    expect(panel.get_by_role("button", name="Global", exact=True)).to_have_count(0)
    expect(panel.get_by_role("group", name="Display shortcuts")).to_have_count(0)
    page.keyboard.press("Escape")
    expect(panel).not_to_be_visible()
    expect(trigger).to_be_focused()


def test_reader_state_changes_without_new_transcript_entries(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
) -> None:
    server, _ = open_transcript(page, make_server, tmp_path)
    page.evaluate("localStorage.setItem('jailbee.displayProfile', 'normal')")
    page.reload()
    header = page.locator(".title-bar")

    def push_state(state: str, session: str = SESSION) -> None:
        summary = AgentSummary(
            "claude",
            state,
            None,
            None,
            1,
            session_ids=(session,),
            sessions=(SessionMark(state, session_id=session),),
        )
        server.push(snapshot_of(repo_group("work", container("work-1", agent_status=(summary,)))))

    push_state("busy")
    chip = header.get_by_role("button", name="● working", exact=True)
    expect(chip).to_be_visible()
    expect(chip).to_have_text("")
    expect(chip).to_have_attribute("title", "● working")
    animation = """el => getComputedStyle(el).animationName"""
    normal_icon = chip.locator(".status-icon-normal")
    eink_icon = chip.locator(".status-icon-eink")
    expect(normal_icon).to_be_visible()
    expect(eink_icon).to_be_hidden()
    assert normal_icon.evaluate(animation) != "none"
    page.emulate_media(reduced_motion="reduce")
    assert normal_icon.evaluate(animation) == "none"
    # The e-ink profile stills the working spinner even without reduced motion.
    page.emulate_media(reduced_motion="no-preference")
    page.evaluate("localStorage.setItem('jailbee.einkMode', '1')")
    page.reload()
    push_state("busy")
    expect(chip).to_be_visible()
    expect(normal_icon).to_be_hidden()
    expect(eink_icon).to_be_visible()
    assert eink_icon.evaluate(animation) == "none"

    push_state("waiting")
    waiting = header.get_by_role("button", name="◆ waiting for you", exact=True)
    expect(waiting).to_be_visible()
    expect(waiting).to_have_attribute("title", "◆ waiting for you")
    expect(waiting).to_have_text("")
    expect(chip).to_have_count(0)
    push_state("idle")
    expect(header.get_by_role("button", name="○ idle", exact=True)).to_be_visible()
    push_state("busy", "44444444-4444-4444-8444-444444444444")
    expect(header.get_by_role("button", name="○ idle", exact=True)).to_have_count(0)
    expect(header.get_by_role("button", name="● working", exact=True)).to_have_count(0)
