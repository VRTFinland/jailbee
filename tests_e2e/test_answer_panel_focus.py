"""Keyboard focus in the reader's answer composer."""

import re
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions
from tests_e2e.test_session_reading import record

LATEST = "❓ **Q1** - **Deploy**: Choose.\n\na) Canary\nb) All at once\n➡️ a: Safe"


def test_tab_reaches_answer_actions(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_questions(page, make_server, tmp_path, monkeypatch, latest=LATEST)
    panel = page.get_by_role("complementary", name="Answer questions")
    expect(panel.get_by_role("radio", name=re.compile("Canary"))).to_be_focused()
    page.keyboard.press("Tab")
    preview = panel.get_by_role("button", name="Preview message")
    expect(preview).to_be_focused()
    expect(preview).to_have_attribute("aria-pressed", "false")
    expect(panel.get_by_role("region", name="Outgoing message preview")).to_have_count(0)
    page.keyboard.press("Space")
    expect(preview).to_have_attribute("aria-pressed", "true")
    expect(panel.get_by_role("region", name="Outgoing message preview")).to_contain_text("Q1: a")
    page.keyboard.press("Space")
    expect(preview).to_have_attribute("aria-pressed", "false")
    page.keyboard.press("Tab")
    expect(panel.get_by_role("button", name="Optional note")).to_be_focused()
    page.keyboard.press("Tab")
    expect(panel.get_by_role("button", name="Discard answers")).to_be_focused()


def test_new_questions_open_after_answer_delivery(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, transcript, incus = open_questions(
        page, make_server, tmp_path, monkeypatch, latest=LATEST
    )
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("button", name="Send (Enter)").click()
    panel.get_by_role("button", name="Press Enter again to send").click()
    composer = page.get_by_role("textbox", name="Message agent")
    expect(composer).to_be_focused()
    assert incus.exec_with_input.call_count == 1
    message = incus.exec_with_input.call_args.args[2]
    with transcript.open("a") as stream:
        stream.write(record(3, "user", message))
    server.watches.open[-1].fire()
    expect(composer).to_be_editable()
    expect(composer).to_have_value("")
    with transcript.open("a") as stream:
        stream.write(record(4, "assistant", "❓ **Q4** - **New**: Choose.\n\na) One\nb) Two"))
    server.watches.open[-1].fire()
    expect(panel).to_be_visible()
    expect(panel).to_contain_text("New")


def test_new_source_focuses_when_body_active(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, transcript, _ = open_questions(page, make_server, tmp_path, monkeypatch, latest=LATEST)
    page.evaluate("document.activeElement.blur()")
    with transcript.open("a") as stream:
        stream.write(record(3, "assistant", "❓ **Q4** - **New**: Choose.\n\na) One\nb) Two"))
    server.watches.open[-1].fire()
    expect(page.get_by_text("New", exact=False).last).to_be_attached()
    expect(
        page.get_by_role("complementary", name="Answer questions").locator("input:focus")
    ).to_have_count(1)


@pytest.mark.parametrize(
    "target", ["input", "textarea", "select", "contenteditable", "button", "dialog"]
)
def test_new_source_does_not_steal_external_focus(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    target: str,
) -> None:
    server, transcript, _ = open_questions(page, make_server, tmp_path, monkeypatch, latest=LATEST)
    page.evaluate(
        """target => {
            const field = document.createElement(target === 'contenteditable' ? 'div' :
                target === 'dialog' ? 'button' : target);
            field.id = 'external-input';
            if (target === 'contenteditable') field.contentEditable = 'true';
            if (target === 'dialog') {
                const dialog = document.createElement('div'); dialog.setAttribute('role', 'dialog');
                dialog.append(field); document.body.append(dialog);
            } else document.body.append(field);
            field.focus();
        }""",
        target,
    )
    with transcript.open("a") as stream:
        stream.write(record(3, "assistant", "❓ **Q4** - **New**: Choose.\n\na) One\nb) Two"))
    server.watches.open[-1].fire()
    expect(page.get_by_text("New", exact=False).last).to_be_attached()
    expect(page.locator("#external-input")).to_be_focused()


def test_tab_to_answers_does_not_place_question(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_questions(page, make_server, tmp_path, monkeypatch, latest=LATEST)
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("button", name="Write message").click()
    page.mouse.move(400, 200)
    page.mouse.wheel(0, -10000)
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    before = page.evaluate("window.scrollY")
    page.keyboard.press("Tab")
    expect(panel.get_by_role("radio", name=re.compile("Canary"))).to_be_focused()
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    assert page.evaluate("window.scrollY") == before


def test_script_focus_has_visible_option_ring(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_questions(page, make_server, tmp_path, monkeypatch, latest=LATEST)
    panel = page.get_by_role("complementary", name="Answer questions")
    radio = panel.get_by_role("radio", name=re.compile("Canary"))
    panel.get_by_role("button", name="Show Q1 in conversation").click()
    radio.evaluate("el => el.focus()")
    assert radio.evaluate("el => getComputedStyle(el.nextElementSibling).outlineStyle") != "none"


def test_shift_tab_from_first_panel_control_switches_to_message(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_questions(page, make_server, tmp_path, monkeypatch, latest=LATEST)
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("button", name="Show Q1 in conversation").focus()
    page.keyboard.press("Shift+Tab")
    expect(page.get_by_role("textbox", name="Message agent")).to_be_focused()
