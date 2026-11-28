"""Keyboard regressions at the transcript reader's answer controls."""

from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.flows import pause_reader_follow
from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions
from tests_e2e.test_session_reading import record

QUESTION = "❓ **Q1** - **Deploy**: Choose.\na) Canary\nb) Stable"


def test_note_enter_does_not_send_message_during_discard_confirmation(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, incus = open_questions(page, make_server, tmp_path, monkeypatch, latest=QUESTION)
    message = page.get_by_role("textbox", name="Message agent")
    page.get_by_role("button", name="Write message").click()
    message.fill("Free message draft")
    page.get_by_role("button", name="Back to questions (1)").click()
    page.get_by_role("button", name="Optional note").click()
    page.get_by_role("button", name="Discard answers").click()
    page.get_by_role("textbox", name="Optional note").press("Enter")
    expect(page.get_by_role("button", name="Confirm discard answers")).to_be_visible()
    page.get_by_role("button", name="Write message").click()
    expect(message).to_have_value("Free message draft")
    page.get_by_role("button", name="Back to questions (1)").click()
    page.get_by_role("textbox", name="Optional note").press("Escape")
    expect(page.get_by_role("button", name="Confirm discard answers")).to_have_count(0)
    expect(page.get_by_role("radio", name="a) Canary")).to_be_focused()
    assert incus.exec_with_input.call_count == 0


def test_radio_shortcuts_and_focus_handoffs(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, transcript, _ = open_questions(
        page, make_server, tmp_path, monkeypatch, latest=QUESTION
    )
    page.get_by_role("button", name="Hide composer").click()
    expect(page.get_by_role("button", name="Message agent, 1 pending question")).to_be_focused()
    page.keyboard.press(".")
    radio = page.get_by_role("radio", name="a) Canary")
    expect(radio).to_be_focused()
    # Finnish/German Shift+7 produces slash, not the US layout's question mark.
    radio.dispatch_event("keydown", {"key": "/", "shiftKey": True, "bubbles": True})
    message = page.get_by_role("textbox", name="Message agent")
    expect(message).to_be_focused()
    page.keyboard.press("Escape")
    expect(page.get_by_role("button", name="Hide composer")).to_be_focused()
    page.keyboard.press(".")
    expect(radio).to_be_focused()
    page.keyboard.press("?")
    dialog = page.get_by_role("dialog", name="Keyboard shortcuts")
    expect(dialog).to_be_visible()
    page.keyboard.press("Escape")
    expect(radio).to_be_focused()
    page.keyboard.press("a")
    page.keyboard.press("Enter")
    page.keyboard.press("Enter")
    expect(message).to_be_focused()
    expect(message).not_to_be_editable()
    with transcript.open("a") as stream:
        stream.write(record(3, "user", "Q1: a"))
    server.watches.open[-1].fire()
    expect(message).to_be_editable()
    expect(message).to_be_focused()


def test_eink_page_letters_with_focused_radio(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_questions(page, make_server, tmp_path, monkeypatch, latest=QUESTION, profile="eink")
    page.keyboard.press(".")
    radio = page.get_by_role("radio", name="a) Canary")
    expect(radio).to_be_focused()
    pause_reader_follow(page, from_end=False)
    before = page.evaluate("window.scrollY")
    page.keyboard.press("m")
    page.wait_for_function("before => window.scrollY > before", arg=before)
    previous = page.evaluate("window.scrollY")
    page.keyboard.press("n")
    page.wait_for_function("previous => window.scrollY < previous", arg=previous)
    expect(radio).to_be_focused()
    expect(radio).not_to_be_checked()


def test_free_answer_note_escape_and_newlines(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_questions(
        page,
        make_server,
        tmp_path,
        monkeypatch,
        latest="❓ **Q1** - **Owner**: Who?",
    )
    page.keyboard.press(".")
    answer = page.get_by_role("textbox", name="Answer", exact=True)
    answer.fill("First")
    answer.press("Shift+Enter")
    page.keyboard.type("Second")
    expect(answer).to_have_value("First\nSecond")
    page.get_by_role("button", name="Optional note").click()
    expect(page.get_by_role("textbox", name="Optional note")).to_be_focused()
    page.keyboard.press("Escape")
    expect(answer).to_be_focused()
    page.keyboard.press("Escape")
    page.keyboard.press("Enter")
    expect(page.get_by_role("textbox", name="Message agent")).to_be_focused()
    page.get_by_role("button", name="Back to questions (1)").click()
    expect(answer).to_be_focused()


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
    expect(page.get_by_role("textbox", name="Message agent")).to_have_count(0)
    page.keyboard.press("Shift+Enter")
    expect(page.get_by_role("radio", name="a) Canary")).to_be_focused()
    assert incus.exec_with_input.call_count == 0
