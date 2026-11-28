"""Exercise the unified answer and message card in the reader."""

import re
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import FilePayload, Page, expect

from tests.web_fakes import wait_until
from tests_e2e.browser_errors import BrowserErrors
from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions


def test_attachment_chip_retains_file_after_failed_send(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    browser_errors: BrowserErrors,
) -> None:
    open_questions(page, make_server, tmp_path, monkeypatch)
    page.get_by_role("button", name="Write message").click()
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="Attach file").click()
    chooser.value.set_files({"name": "notes.txt", "mimeType": "text/plain", "buffer": b"abc"})
    expect(page.get_by_text("notes.txt (3 bytes)")).to_be_visible()
    browser_errors.expect(
        "console",
        re.compile(
            r"Failed to load resource: the server responded with a status of 500 "
            r"\(Internal Server Error\)"
        ),
        times=1,
    )
    page.route("**/messages", lambda route: route.fulfill(status=500))
    button = page.get_by_role("button", name="Send message")
    footer_before = page.locator(".agent-composer").bounding_box()
    field_before = page.get_by_role("textbox", name="Message agent").bounding_box()
    button.click()
    expect(button).to_have_attribute("data-variant", "error")
    button.hover()
    expect(page.get_by_role("tooltip")).to_have_text("The message could not be sent.")
    assert page.locator(".agent-composer").bounding_box() == footer_before
    assert page.get_by_role("textbox", name="Message agent").bounding_box() == field_before
    expect(page.get_by_text("notes.txt (3 bytes)")).to_be_visible()
    page.get_by_role("button", name="Remove notes.txt").click()
    expect(page.get_by_text("notes.txt (3 bytes)")).to_have_count(0)


@pytest.mark.parametrize("theme", ["light", "dark", "eink"])
def test_attachment_chip_theme_and_error_styles(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    theme: str,
) -> None:
    open_questions(page, make_server, tmp_path, monkeypatch)
    page.evaluate("theme => document.documentElement.dataset.theme = theme", theme)
    page.get_by_role("button", name="Write message").click()
    page.locator('input[type="file"]').set_input_files(
        {"name": "large.txt", "mimeType": "text/plain", "buffer": b"x" * (26 * 1048576)}
    )
    chip = page.locator(".attachment-chip")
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


def test_multiple_attachments_and_drop(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    browser_errors: BrowserErrors,
) -> None:
    open_questions(page, make_server, tmp_path, monkeypatch)
    page.get_by_role("button", name="Write message").click()
    files: list[FilePayload] = [
        {"name": "one.txt", "mimeType": "text/plain", "buffer": b"one"},
        {"name": "two.txt", "mimeType": "text/plain", "buffer": b"two"},
    ]
    page.locator('input[type="file"]').set_input_files(files)
    expect(page.get_by_text("one.txt (3 bytes)")).to_be_visible()
    expect(page.get_by_text("two.txt (3 bytes)")).to_be_visible()
    page.locator(".composer").evaluate("""el => {
        const dt = new DataTransfer();
        dt.items.add(new File(['three'], 'three.txt', {type: 'text/plain'}));
        el.dispatchEvent(new DragEvent('drop', {
            bubbles: true, cancelable: true, dataTransfer: dt
        }));
    }""")
    expect(page.get_by_text("three.txt (5 bytes)")).to_be_visible()
    browser_errors.expect(
        "console",
        re.compile(
            r"Failed to load resource: the server responded with a status of 500 "
            r"\(Internal Server Error\)"
        ),
        times=1,
    )
    page.route("**/messages", lambda route: route.fulfill(status=500))
    page.get_by_role("button", name="Send message").click()
    expect(page.get_by_role("button", name="Send message")).to_have_attribute(
        "data-variant", "error"
    )
    expect(page.get_by_text("three.txt (5 bytes)")).to_be_visible()


def test_image_paste_keeps_text_paste_unblocked(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_questions(page, make_server, tmp_path, monkeypatch)
    page.get_by_role("button", name="Write message").click()
    field = page.get_by_role("textbox", name="Message agent")
    field.evaluate("""el => {
        const dt = new DataTransfer();
        const encoded = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwC' +
            'AAAAC0lEQVR42mP8/x8AAwMCAO+a6r8AAAAASUVORK5CYII=';
        const png = Uint8Array.from(atob(encoded), c => c.charCodeAt(0));
        dt.items.add(new File([png], 'paste.png', {type: 'image/png'}));
        dt.setData('text/plain', 'ordinary text');
        el.dispatchEvent(new ClipboardEvent('paste', {
            bubbles: true, cancelable: true, clipboardData: dt
        }));
    }""")
    expect(page.get_by_text("paste.png", exact=False)).to_be_visible()
    field.fill("ordinary text")
    expect(field).to_have_value("ordinary text")


def test_disabled_uploads_ignore_paste_and_drop(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_questions(page, make_server, tmp_path, monkeypatch, uploads_enabled=False)
    page.get_by_role("button", name="Write message").click()
    expect(page.get_by_role("button", name="Attach file")).to_have_count(0)
    field = page.get_by_role("textbox", name="Message agent")
    field.fill("ordinary text")
    original_url = page.url
    field.evaluate("""el => {
        const dt = new DataTransfer();
        dt.items.add(new File(['x'], 'ignored.png', {type: 'image/png'}));
        dt.setData('text/plain', 'plain text');
        el.dispatchEvent(new ClipboardEvent('paste', {
            bubbles: true, cancelable: true, clipboardData: dt
        }));
        for (const type of ['dragover', 'drop']) {
            el.dispatchEvent(new DragEvent(type, {
                bubbles: true, cancelable: true, dataTransfer: dt
            }));
        }
    }""")
    expect(field).to_have_value("ordinary text")
    expect(page.get_by_text("ignored.png", exact=False)).to_have_count(0)
    assert page.url == original_url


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
    assert incus.exec_with_input.call_args.args[2] == "Independent message"
    expect(panel).to_have_count(0)
