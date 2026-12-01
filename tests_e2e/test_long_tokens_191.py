"""Long unbreakable tokens in questions and sent answers stay inside a phone page."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions
from tests_e2e.test_session_reading import record

TOKEN = "https://example.com/" + "a" * 160
CODE = "unbreakable_" + "b" * 160


def test_long_tokens_in_questions_and_answer_cards_do_not_widen_the_phone_page(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page.set_viewport_size({"width": 360, "height": 800})
    page.add_init_script("localStorage.setItem('jailbee.composerExpanded', '1')")
    latest = (
        f"❓ **Q1** - **Link**: Read {TOKEN} and `{CODE}`.\n\n```\n{CODE}\n```\n"
        f"a) Use `{CODE}`\nb) Open {TOKEN}\n➡️ a: safe"
    )
    server, transcript, _ = open_questions(page, make_server, tmp_path, monkeypatch, latest=latest)
    panel = page.get_by_role("complementary", name="Answer questions")
    assert panel.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    panel.get_by_role("button", name="Show question").click()
    expect(panel.locator(".question-body code").first).to_be_visible()
    assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
    assert panel.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    with transcript.open("a") as stream:
        stream.write(record(3, "user", f"Q1: {CODE} \N{EN DASH} {TOKEN}"))
    server.watches.open[-1].fire()
    card = page.get_by_role("region", name="Sent answers")
    expect(card).to_be_attached()
    assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
    assert card.evaluate("el => el.getBoundingClientRect().right <= innerWidth + 1")
