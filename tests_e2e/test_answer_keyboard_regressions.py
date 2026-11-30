"""Keyboard regressions at the transcript reader's answer controls."""

from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions

QUESTION = "❓ **Q1** - **Deploy**: Choose.\na) Canary\nb) Stable"


def test_unanswered_question_cannot_send_and_shift_enter_keeps_focus(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, incus = open_questions(page, make_server, tmp_path, monkeypatch, latest=QUESTION)
    page.get_by_role("button", name="Hide composer").click()
    page.keyboard.press(".")
    page.keyboard.press("Enter")
    expect(page.get_by_role("textbox", name="Message agent")).to_have_count(0)
    page.keyboard.press("Shift+Enter")
    expect(page.get_by_role("radio", name="a) Canary")).to_be_focused()
    assert incus.exec_with_input.call_count == 0
