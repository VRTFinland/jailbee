"""Exercise reader shortcuts through the browser."""

from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions


def test_keyboard_answer_round_and_shortcut_help(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    questions = "❓ **Q1** - **Deploy**: Choose.\na) Canary\nb) Stable"
    _, _, incus = open_questions(page, make_server, tmp_path, monkeypatch, latest=questions)
    page.get_by_role("button", name="Hide composer").click()
    page.keyboard.press("/")
    expect(page.get_by_role("textbox", name="Message agent")).to_be_focused()
    page.get_by_role("button", name="Hide composer").click()
    page.keyboard.press(".")
    expect(page.get_by_role("button", name="Fold answers")).to_be_visible()
    page.keyboard.press("b")
    page.keyboard.press("Enter")
    page.keyboard.press("Enter")
    expect(page.locator(".composer-status")).to_have_text("Waiting for transcript")
    assert "Q1: b" in incus.exec_with_input.call_args.args[2]
    page.locator("body").click(position={"x": 1, "y": 100})
    page.keyboard.press("?")
    dialog = page.get_by_role("dialog", name="Keyboard shortcuts")
    expect(dialog).to_contain_text("Open jump panel")
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
