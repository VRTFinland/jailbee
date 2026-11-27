"""Assistant record identity, not rendered text-block boundaries, defines a question set."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions
from tests_e2e.test_session_reading import record


def test_question_sets_group_real_assistant_content_blocks(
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
        blocks=[
            {"type": "text", "text": "❓ **Q40** - **First**: First question?"},
            {"type": "text", "text": "a) First option\nb) Second option\n➡️ a: Safer choice"},
            {"type": "text", "text": "❓ **Q41** - **Second**: Second question?"},
            {"type": "text", "text": "A closing note with no questions."},
        ],
    )
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("button", name=re.compile(r"^Question 40(?:,|$)")).click()
    panel.get_by_role("button", name="Show in conversation").click()
    expect(page.locator(".question-highlight").first).to_contain_text("First question?")
    assert (
        page.locator(".question-highlight").first.evaluate("el => el.closest('.entry').id")
        == "entry-entry-2:0"
    )
    expect(page.locator(".question-highlight").last).to_contain_text("Safer choice")
    panel.get_by_role("button", name=re.compile(r"^Question 41(?:,|$)")).click()
    panel.get_by_role("button", name="Show in conversation").click()
    expect(page.locator(".question-highlight").first).to_contain_text("Second question?")
    assert (
        page.locator(".question-highlight").first.evaluate("el => el.closest('.entry').id")
        == "entry-entry-2:2"
    )


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_tool_only_assistant_record_keeps_edited_source_current(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
) -> None:
    server, transcript, _ = open_questions(
        page, make_server, tmp_path, monkeypatch, profile=profile
    )
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("button", name="Optional note").click()
    panel.get_by_role("textbox", name="Optional note").fill("Keep this edited draft")
    tool = json.loads(record(3, "assistant", ""))
    tool["message"]["content"] = [
        {
            "type": "tool_use",
            "id": "call-1",
            "name": "Read",
            "input": {"file_path": "/work/example"},
        }
    ]
    with transcript.open("a") as stream:
        stream.write(json.dumps(tool) + "\n")
    server.watches.open[-1].fire()
    expect(panel.get_by_text("A newer message arrived", exact=False)).to_have_count(0)
    expect(panel.get_by_role("textbox", name="Optional note")).to_have_value(
        "Keep this edited draft"
    )
    expect(panel.get_by_role("button", name="Question 1, latest message")).to_be_visible()


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_questionless_followup_keeps_untouched_questions(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
) -> None:
    server, transcript, _ = open_questions(
        page, make_server, tmp_path, monkeypatch, profile=profile
    )
    panel = page.get_by_role("complementary", name="Answer questions")
    with transcript.open("a") as stream:
        stream.write(record(3, "assistant", "Still working on this."))
    server.watches.open[-1].fire()
    if profile == "normal":
        expect(page.get_by_text("Still working on this.")).to_be_attached()
    else:
        page.get_by_role("button", name=re.compile("Jump to end")).click()
        expect(page.get_by_text("Still working on this.")).to_be_attached()
    expect(panel.get_by_role("button", name="Question 1, latest message")).to_be_visible()
    expect(panel.get_by_text("A newer message arrived", exact=False)).to_have_count(0)


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_discard_confirms_and_dismisses_the_whole_merged_sequence(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
) -> None:
    server, transcript, incus = open_questions(
        page, make_server, tmp_path, monkeypatch, profile=profile
    )
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("textbox", name="Answer", exact=True).fill("Keep old owner")
    with transcript.open("a") as stream:
        stream.write(record(3, "assistant", "❓ **Q20** - **New owner**: Name a team."))
    server.watches.open[-1].fire()
    expect(panel.get_by_role("status")).to_contain_text("A newer message arrived")
    expect(panel.get_by_role("textbox", name="Answer", exact=True)).to_be_focused()
    panel.get_by_role("button", name="Discard answers", exact=True).click()
    panel.get_by_role("button", name="Keep answers", exact=True).click()
    expect(panel.get_by_role("textbox", name="Answer", exact=True)).to_have_value("Keep old owner")
    expect(
        panel.get_by_role("navigation", name="Answer steps").get_by_role("button")
    ).to_have_count(3)
    panel.get_by_role("button", name="Discard answers", exact=True).click()
    panel.get_by_role("button", name="Confirm discard answers", exact=True).click()
    expect(panel).to_have_count(0)
    assert incus.exec_with_input.call_count == 0
    page.reload()
    expect(page.get_by_role("textbox", name="Message agent")).to_be_enabled()
    expect(panel).to_have_count(0)


def test_reused_question_numbers_keep_source_order_and_qualified_send_after_reload(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, transcript, incus = open_questions(
        page, make_server, tmp_path, monkeypatch, latest="❓ **Q1** - **First owner**: Who?"
    )
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("textbox", name="Answer", exact=True).fill("First team")
    with transcript.open("a") as stream:
        stream.write(record(3, "assistant", "❓ **Q1** - **Second owner**: Who?"))
    server.watches.open[-1].fire()
    earlier = panel.get_by_role("button", name="Question 1, earlier message 1", exact=True)
    latest = panel.get_by_role("button", name="Question 1, latest message", exact=True)
    expect(earlier).to_have_attribute("aria-current", "step")
    latest.click()
    panel.get_by_role("textbox", name="Answer", exact=True).fill("Second team")
    earlier.click()
    panel.get_by_role("button", name="Optional note").click()
    panel.get_by_role("textbox", name="Optional note").fill("Revised last")
    page.reload()
    expect(panel.get_by_role("textbox", name="Answer", exact=True)).to_have_value("First team")
    latest.click()
    panel.get_by_role("button", name="Next (Enter)").click()
    message = (
        "Q1 (earlier message 1): First team – Revised last\n"  # noqa: RUF001 - Spec separator.
        "Q1 (latest message): Second team"
    )
    expect(page.get_by_role("textbox", name="Message agent")).to_have_value(message)
    page.get_by_role("button", name="Send message").click()
    expect(page.locator(".agent-composer .composer-status")).to_have_text("Waiting for transcript")
    expect(panel).to_have_count(0)
    assert incus.exec_with_input.call_args.args[2] == message


def test_eink_long_question_and_summary_turn_pages_without_swipe_scrolling(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page.set_viewport_size({"width": 390, "height": 800})
    long = (
        "❓ **Q50** - **Long question**: "
        + "Read the full reasoning carefully. " * 60
        + "\na) Canary\nb) All\n➡️ a: Safe"
    )
    open_questions(page, make_server, tmp_path, monkeypatch, profile="eink", latest=long)
    panel = page.get_by_role("complementary", name="Answer questions")
    expect(panel.locator(".question-title")).to_have_attribute(
        "title", re.compile("Read the full reasoning carefully")
    )
    expect(panel.get_by_role("navigation", name="Answer pages")).to_have_count(0)
    panel.get_by_role("button", name="Optional note").click()
    panel.get_by_role("textbox", name="Optional note").fill("An exact note.")
    panel.get_by_role("button", name="Next (Enter)").click()
    expect(page.get_by_role("textbox", name="Message agent")).to_have_value(
        "Q50: a – An exact note."  # noqa: RUF001
    )
    page.get_by_role("button", name="Send message").click()
    expect(page.locator(".agent-composer .composer-status")).to_have_text("Waiting for transcript")
    expect(panel).to_have_count(0)
