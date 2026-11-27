"""Exercise the unified answer and message card in the reader."""

from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_open_answers_allow_message_and_keep_reader_geometry(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    width: int,
    profile: str,
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    _, _, incus = open_questions(page, make_server, tmp_path, monkeypatch, profile=profile)
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("button", name="Expand answers").click()
    panel.get_by_role("textbox", name="Answer", exact=True).fill("Saved answer")
    composer = page.get_by_role("textbox", name="Message agent")
    composer.fill("Independent message")
    page.get_by_role("button", name="Send message").click()
    expect(page.locator(".composer-status")).to_have_text("Waiting for transcript")
    assert incus.exec_with_input.call_args.args[2] == "Independent message"
    expect(panel.get_by_role("textbox", name="Answer", exact=True)).to_have_value("Saved answer")

    page.wait_for_function("""() => {
        const card = document.querySelector('.agent-composer').getBoundingClientRect();
        const panel = document.querySelector('.answer-panel').getBoundingClientRect();
        const article = document.querySelector('.transcript').getBoundingClientRect();
        const guard = document.querySelector('.bottom-guard').getBoundingClientRect();
        const nav = document.querySelector('.page-nav')?.getBoundingClientRect();
        const bottom = document.documentElement.dataset.profile === 'eink' && nav
            ? nav.top : guard.top;
        return Math.abs(card.bottom - bottom) <= 2 && panel.top >= card.top &&
            panel.bottom <= card.bottom && article.left >= card.left - 2 &&
            article.right <= card.right + 2;
    }""")
    page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
    page.wait_for_function("""() => {
        const last = document.querySelector('.entry.assistant:last-child').getBoundingClientRect();
        const card = document.querySelector('.agent-composer').getBoundingClientRect();
        return last.bottom <= card.top + 2;
    }""")
    page.get_by_role("button", name="Hide composer").click()
    button = page.get_by_role("button", name="Message agent, 2 pending questions")
    expect(button).to_be_visible()
    page.evaluate("window.scrollTo(0, 0)")
    jump = page.locator(".jump-latest")
    expect(jump).to_be_visible()
    assert button.evaluate("""el => {
        const a = el.getBoundingClientRect();
        const b = document.querySelector('.jump-latest').getBoundingClientRect();
        return a.bottom <= b.top || b.bottom <= a.top ||
            a.right <= b.left || b.right <= a.left;
    }""")
