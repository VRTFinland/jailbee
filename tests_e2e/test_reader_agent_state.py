"""The reader's live state follows its own session without transcript appends."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Page, expect

from jailbee.agent_status import AgentSummary, SessionMark
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.server import E2EServer
from tests_e2e.test_session_reading import SESSION, open_transcript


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
    chip = header.get_by_label("working", exact=True)
    expect(chip).to_be_visible()
    expect(chip).to_have_text("")
    expect(chip).to_have_attribute("title", "working")
    animation = """el => getComputedStyle(el).animationName"""
    assert chip.locator("svg").evaluate(animation) != "none"
    page.emulate_media(reduced_motion="reduce")
    assert chip.locator("svg").evaluate(animation) == "none"
    # The e-ink profile stills the working spinner even without reduced motion.
    page.emulate_media(reduced_motion="no-preference")
    page.evaluate("localStorage.setItem('jailbee.displayProfile', 'eink')")
    page.reload()
    push_state("busy")
    expect(chip).to_be_visible()
    assert chip.locator("svg").evaluate(animation) == "none"

    push_state("waiting")
    waiting = header.get_by_label("waiting for you", exact=True)
    expect(waiting).to_be_visible()
    expect(waiting).to_have_attribute("title", "waiting for you")
    expect(waiting).to_have_text("")
    expect(chip).to_have_count(0)
    push_state("idle")
    expect(header.get_by_label("idle", exact=True)).to_be_visible()
    push_state("busy", "44444444-4444-4444-8444-444444444444")
    expect(header.get_by_label("idle", exact=True)).to_have_count(0)
    expect(header.get_by_label("working", exact=True)).to_have_count(0)
