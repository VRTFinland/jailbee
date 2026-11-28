"""Exercise the unified answer and message card in the reader."""

from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions


def test_attachment_chip_retains_file_after_failed_send(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_questions(page, make_server, tmp_path, monkeypatch)
    page.get_by_role("button", name="Write message").click()
    page.locator('input[type="file"]').set_input_files({"name": "notes.txt", "mimeType": "text/plain", "buffer": b"abc"})
    expect(page.get_by_text("notes.txt (3 bytes)")).to_be_visible()
    page.route("**/messages", lambda route: route.fulfill(status=500))
    page.get_by_role("button", name="Send message").click()
    expect(page.get_by_text("notes.txt (3 bytes)")).to_be_visible()
    page.get_by_role("button", name="Remove attachment").click()
    expect(page.get_by_text("notes.txt (3 bytes)")).to_have_count(0)


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_open_answers_allow_message_and_keep_reader_geometry(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    width: int,
    profile: str,
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    _, _, incus = open_questions(page, make_server, tmp_path, monkeypatch, profile=profile)
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("textbox", name="Answer", exact=True).fill("Saved answer")
    expect(page.get_by_role("textbox", name="Message agent")).to_have_count(0)
    panel.get_by_role("button", name="Write message").click()
    composer = page.get_by_role("textbox", name="Message agent")
    composer.fill("Independent message")
    expect(panel).to_be_hidden()
    page.get_by_role("button", name="2 questions").click()
    expect(panel.get_by_role("textbox", name="Answer", exact=True)).to_have_value("Saved answer")
    panel.get_by_role("button", name="Write message").click()
    expect(composer).to_have_value("Independent message")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.get_by_role("button", name="Send message").click()
    expect(page.locator(".composer-status")).to_have_text("Waiting for transcript")
    assert incus.exec_with_input.call_args.args[2] == "Independent message"
    expect(panel).to_have_count(0)
