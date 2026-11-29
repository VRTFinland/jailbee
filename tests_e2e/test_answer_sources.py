"""Assistant record identity, not rendered text-block boundaries, defines a question set."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, Route, expect

from tests.web_fakes import wait_until
from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions, select_question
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
    panel.get_by_role("button", name="Show Q40 in conversation").click()
    expect(page.locator(".question-highlight").first).to_contain_text("First question?")
    assert (
        page.locator(".question-highlight").first.evaluate("el => el.closest('.entry').id")
        == "entry-entry-2:0"
    )
    expect(page.locator(".question-highlight").last).to_contain_text("Safer choice")
    select_question(panel, 41)
    panel.get_by_role("button", name="Show Q41 in conversation").click()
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
    expect(panel.get_by_role("button", name="Show Q1 in conversation")).to_be_visible()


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
        # E-ink holds the reply until it is asked for; ask once it has arrived.
        page.get_by_role("button", name=re.compile(r"^Jump to end.*, 1 new message$")).click()
        expect(page.get_by_text("Still working on this.")).to_be_attached()
    expect(panel.get_by_role("button", name="Show Q1 in conversation")).to_be_visible()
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
    expect(panel.get_by_role("navigation", name="Answer steps")).to_have_count(0)
    select_question(panel, 20)
    select_question(panel, 1)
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
    expect(
        panel.get_by_role("button", name=re.compile(r"^Show Q1 in conversation"))
    ).to_contain_text("older")
    panel.get_by_role("button", name="Next (Enter)").click()
    panel.get_by_role("textbox", name="Answer", exact=True).fill("Second team")
    panel.get_by_role("button", name="Previous (Shift+Enter)").click()
    panel.get_by_role("button", name="Optional note").click()
    panel.get_by_role("textbox", name="Optional note").fill("Revised last")
    page.reload()
    expect(panel.get_by_role("textbox", name="Answer", exact=True)).to_have_value("First team")
    panel.get_by_role("button", name="Next (Enter)").click()
    message = (
        "Q1 (earlier message 1): First team – Revised last\n"  # noqa: RUF001 - Spec separator.
        "Q1 (latest message): Second team"
    )
    panel.get_by_role("button", name="Send (Enter)").click()
    wait_until(lambda: incus.exec_with_input.call_count == 1)
    expect(panel).to_have_count(0)
    assert incus.exec_with_input.call_args.args[2] == message


def test_eink_long_question_sends_without_swipe_scrolling(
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
    _, _, incus = open_questions(
        page, make_server, tmp_path, monkeypatch, profile="eink", latest=long
    )
    panel = page.get_by_role("complementary", name="Answer questions")
    expect(panel.locator(".question-title")).to_have_attribute(
        "title", re.compile("Read the full reasoning carefully")
    )
    expect(panel.get_by_role("navigation", name="Answer pages")).to_have_count(0)
    panel.get_by_role("button", name="Optional note").click()
    panel.get_by_role("textbox", name="Optional note").fill("An exact note.")
    panel.get_by_role("button", name="Send (Enter)").click()
    wait_until(lambda: incus.exec_with_input.call_count == 1)
    assert incus.exec_with_input.call_args.args[2] == "Q50: a – An exact note."  # noqa: RUF001
    expect(panel).to_have_count(0)


def test_discard_confirmation_survives_late_question_markdown(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    held: list[Route] = []
    page.route("**/api/questions/render", lambda route: held.append(route))
    open_questions(
        page,
        make_server,
        tmp_path,
        monkeypatch,
        latest="❓ **Q1** - **Owner**: Name the *owning* team.",
    )
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(20)
    assert held, "the question Markdown request was not made"
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("button", name="Discard answers", exact=True).click()
    for route in held:
        route.continue_()
    # Only the applied server render produces emphasis markup in the question body.
    expect(panel.locator(".question-body em")).to_have_text("owning")
    keep = panel.get_by_role("button", name="Keep answers", exact=True)
    expect(keep).to_be_visible()
    keep.click()
    expect(panel.get_by_role("button", name="Discard answers", exact=True)).to_be_visible()
