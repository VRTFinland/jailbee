"""Automatic question placement in the transcript reader."""

from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions
from tests_e2e.test_session_reading import record


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_questions_follow_answer_steps_and_reply_is_visible(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
) -> None:
    page.set_viewport_size({"width": 390, "height": 800})
    # E-ink deliberately holds new messages by default; exercise the opt-in follow path.
    page.add_init_script("localStorage.setItem('jailbee.einkFollow', '1')")
    server, transcript, _ = open_questions(
        page, make_server, tmp_path, monkeypatch, profile=profile
    )
    panel = page.get_by_role("complementary", name="Answer questions")

    def placed(text: str) -> None:
        expect(page.locator(".question-highlight").first).to_contain_text(text)
        page.wait_for_function("""() => {
            const target = document.querySelector('.question-highlight').getBoundingClientRect();
            const header = document.querySelector('.title-bar').getBoundingClientRect();
            const composer = document.querySelector('.agent-composer').getBoundingClientRect();
            return target.top >= header.bottom - 2 && target.top < composer.top;
        }""")
        expect(page.get_by_role("button", name="Jump to end")).to_have_attribute(
            "data-variant", "tonal"
        )

    placed("Who should own this?")
    panel.get_by_role("textbox", name="Answer").fill("Operations")
    panel.get_by_role("button", name="Next (Enter)").click()
    placed("Choose a deployment.")
    panel.get_by_role("button", name="Previous (Shift+Enter)").click()
    placed("Who should own this?")
    panel.get_by_role("button", name="Question 12").click()
    placed("Choose a deployment.")
    panel.get_by_role("button", name="Next (Enter)").click()
    page.get_by_role("button", name="Send message").click()
    expect(page.locator(".agent-composer").get_by_role("status")).to_have_text(
        "Waiting for transcript"
    )
    with transcript.open("a") as stream:
        stream.write(record(3, "user", "Q1: Operations\nQ12: a"))
        stream.write(record(4, "assistant", "Reply after answers"))
    server.watches.open[-1].fire()
    expect(page.get_by_text("Reply after answers")).to_be_in_viewport()
