"""Exercise the unified answer and message card in the reader."""

import re
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.web_fakes import wait_until
from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions


@pytest.mark.parametrize("theme", ["light", "dark", "eink"])
def test_attachment_chip_theme_and_error_styles(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    theme: str,
) -> None:
    open_questions(page, make_server, tmp_path, monkeypatch, max_file_mib=1)
    page.evaluate("theme => document.documentElement.dataset.theme = theme", theme)
    page.get_by_role("button", name="Write message").click()
    page.locator('input[type="file"]').set_input_files(
        {"name": "large.txt", "mimeType": "text/plain", "buffer": b"x" * (2 * 1048576)}
    )
    chip = page.locator(".attachment-chip").filter(has_text="large.txt")
    expect(chip.get_by_role("alert")).to_have_text("File exceeds upload size limit")
    assert chip.get_by_role("alert").evaluate("el => getComputedStyle(el).color") == chip.evaluate(
        """el => {
            const probe = document.createElement('span');
            probe.style.color = 'var(--md-error)';
            el.append(probe);
            const color = getComputedStyle(probe).color;
            probe.remove();
            return color;
        }"""
    )
    if theme == "eink":
        style = chip.evaluate(
            "el => { const s = getComputedStyle(el); "
            "return [s.backgroundColor, s.borderTopColor, s.borderTopWidth] }"
        )
        assert style[:2] == ["rgba(0, 0, 0, 0)", "rgb(0, 0, 0)"]
        assert float(style[2].removesuffix("px")) > 0


@pytest.mark.parametrize(("width", "profile"), [(390, "normal"), (1280, "eink")])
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
    back = page.get_by_role("button", name="Back to questions (2)")
    expect(back).to_be_visible()
    back_box = back.bounding_box()
    assert back_box is not None and back_box["width"] < 70
    back.click()
    expect(panel.get_by_role("textbox", name="Answer", exact=True)).to_have_value("Saved answer")
    panel.get_by_role("button", name="Write message").click()
    expect(composer).to_have_value("Independent message")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.get_by_role("button", name="Send message").click()
    expect(composer).not_to_be_editable()
    # No second send while delivering; a fast delivery may already have hidden it.
    expect(page.locator('button[aria-label="Send message"]:enabled')).to_have_count(0)
    expect(page.locator(".composer-status")).to_have_count(0)
    wait_until(lambda: incus.exec_with_input.call_args is not None)
    assert incus.exec_with_input.call_args.args[2] == "Q1: Saved answer\n\nIndependent message"
    page.get_by_role("button", name="Back to questions (1)").click()
    expect(panel.get_by_role("button", name=re.compile("Show Q12 in conversation"))).to_be_visible()
