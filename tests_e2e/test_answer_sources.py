"""Assistant record identity, not rendered text-block boundaries, defines a question set."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.web_fakes import wait_until
from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions, select_question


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
