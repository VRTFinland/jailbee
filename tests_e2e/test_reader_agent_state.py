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
def test_activity_led_gives_state_age_without_a_title_bar_button(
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
    led = page.locator(".context-strip").get_by_role("img", name="working · 3m", exact=True)
    expect(led).to_be_visible()
    expect(led).to_have_attribute("title", "working · 3m")
    details = page.locator(".context-strip .context-bar")
    if width == 390:
        details.click()
    else:
        details.focus()
    expect(page.get_by_role("tooltip")).to_contain_text("Agent: working · 3m")
    expect(page.get_by_role("banner").get_by_role("button", name="● working · 3m")).to_have_count(0)


def test_reader_state_changes_without_new_transcript_entries(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
) -> None:
    server, _ = open_transcript(page, make_server, tmp_path)
    page.evaluate("localStorage.setItem('jailbee.displayProfile', 'normal')")
    page.reload()
    strip = page.locator(".context-strip")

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
    led = strip.get_by_role("img", name="working", exact=True)
    expect(led).to_be_visible()
    animation = "el => getComputedStyle(el).animationName"
    assert led.evaluate(animation) != "none"
    page.emulate_media(reduced_motion="reduce")
    assert led.evaluate(animation) == "none"
    page.emulate_media(reduced_motion="no-preference")
    page.evaluate("localStorage.setItem('jailbee.einkMode', '1')")
    page.reload()
    push_state("busy")
    expect(led).to_have_css("animation-name", "none")
    expect(led).to_have_css("mix-blend-mode", "difference")
    expect(led).not_to_have_css("border-radius", "0px")
    push_state("error:rate limit")
    error = strip.get_by_role("img", name="API error: rate limit", exact=True)
    expect(error).to_have_css("border-radius", "0px")
    expect(error).to_have_css("mix-blend-mode", "difference")
    page.emulate_media(forced_colors="active")
    expect(error).to_have_css("border-radius", "0px")
    expect(error).to_have_css("mix-blend-mode", "normal")

    push_state("waiting")
    expect(strip.get_by_role("img", name="waiting for you", exact=True)).to_be_visible()
    expect(led).to_have_count(0)
    push_state("idle")
    idle = strip.get_by_role("img", name="idle", exact=True)
    expect(idle).to_be_visible()
    push_state("busy", "44444444-4444-4444-8444-444444444444")
    expect(idle).to_have_count(0)
    expect(led).to_have_count(0)
