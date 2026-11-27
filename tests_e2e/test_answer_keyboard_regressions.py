"""Keyboard regressions at the transcript reader's answer controls."""

from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions

QUESTION = "❓ **Q1** - **Deploy**: Choose.\na) Canary\nb) Stable"


def test_note_enter_does_not_send_message_during_discard_confirmation(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, incus = open_questions(page, make_server, tmp_path, monkeypatch, latest=QUESTION)
    message = page.get_by_role("textbox", name="Message agent")
    message.fill("Free message draft")
    page.get_by_role("button", name="Expand answers").click()
    page.get_by_role("button", name="Discard answers").click()
    page.get_by_role("textbox", name="Optional note").press("Enter")
    expect(page.get_by_role("button", name="Confirm discard answers")).to_be_visible()
    expect(message).to_have_value("Free message draft")
    assert incus.exec_with_input.call_count == 0


def test_shift_enter_returns_from_unanswered_summary(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, incus = open_questions(page, make_server, tmp_path, monkeypatch, latest=QUESTION)
    page.get_by_role("button", name="Hide composer").click()
    page.keyboard.press(".")
    page.keyboard.press("Enter")
    expect(page.get_by_role("button", name="Send answers")).to_be_disabled()
    page.keyboard.press("Shift+Enter")
    expect(page.get_by_role("radio", name="a) Canary")).to_be_focused()
    assert incus.exec_with_input.call_count == 0
