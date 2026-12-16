"""Exercise reader shortcuts through the browser."""

from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.web_fakes import wait_until
from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions


def test_keyboard_answer_round_and_shortcut_help(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    questions = (
        "❓ **Q1** - **Deploy**: Choose.\na) Canary\nb) Stable\n\n"
        "❓ **Q2** - **Region**: Choose.\na) North\nb) South"
    )
    _, _, incus = open_questions(page, make_server, tmp_path, monkeypatch, latest=questions)
    page.get_by_role("button", name="Hide composer").click()
    page.keyboard.press("/")
    expect(page.get_by_role("textbox", name="Message agent")).to_be_focused()
    page.get_by_role("button", name="Hide composer").click()
    page.keyboard.press(".")
    expect(page.get_by_role("button", name="Hide composer")).to_be_visible()
    page.keyboard.press("b")
    page.keyboard.press("Enter")
    page.keyboard.press("a")
    page.keyboard.press("Enter")
    assert incus.exec_with_input.call_count == 0
    send = page.get_by_role("button", name="Press Enter again to send")
    expect(send).to_be_visible()
    send.focus()
    page.keyboard.press("Escape")
    send = page.get_by_role("button", name="Send (Enter)")
    expect(send).to_be_visible()
    send.click()
    assert incus.exec_with_input.call_count == 0
    page.keyboard.press("Enter")
    wait_until(lambda: incus.exec_with_input.call_count == 1)
    sent = incus.exec_with_input.call_args.args[2]
    assert "Q1: b" in sent and "Q2: a" in sent
    page.locator("body").click(position={"x": 1, "y": 100})
    page.keyboard.press("?")
    dialog = page.get_by_role("dialog", name="Keyboard shortcuts")
    expect(dialog).to_contain_text("Open Jump to menu")
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    menu = page.get_by_role("button", name="Quick settings")
    menu.click()
    quick = page.get_by_role("dialog", name="Quick settings")
    expect(quick.get_by_role("button", name="Settings", exact=True)).to_be_visible()
    expect(quick.get_by_role("button", name="Log out")).to_have_count(0)
    quick.get_by_role("button", name="Settings", exact=True).click()
    expect(page.get_by_role("dialog", name="Settings", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    page.get_by_role("button", name="JailBee", exact=True).click()
    page.get_by_role("dialog", name="JailBee").get_by_role(
        "button", name="Keyboard shortcuts"
    ).click()
    expect(dialog).to_be_visible()
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    menu.focus()
    page.keyboard.press("Control+k")
    expect(page.get_by_role("menu", name="Actions for work-1", exact=True)).to_be_visible()
    expect(quick).to_have_count(0)
