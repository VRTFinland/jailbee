"""Copy transcript code through the real browser clipboard."""

from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Page, expect

from tests_e2e.server import E2EServer
from tests_e2e.test_session_reading import open_transcript, record


def test_copy_code_clipboard(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    server, transcript = open_transcript(page, make_server, tmp_path)
    transcript.write_text(
        record(0, "user", "Copy test") + record(1, "assistant", "```sh\nprintf 'hello'\n```")
    )
    page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=server.url)
    page.reload()
    button = page.get_by_role("button", name="Copy code")
    button.focus()
    expect(button).to_be_visible()
    expect(button.locator("xpath=..")).to_have_css("opacity", "1")
    button.click()
    expect(page.get_by_role("status").filter(has_text="Copied")).to_be_visible()
    assert page.evaluate("navigator.clipboard.readText()") == "printf 'hello'\n"
