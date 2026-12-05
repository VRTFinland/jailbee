"""Visible delivery phases through the real composer and message route."""

from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, Route, expect

from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions
from tests_e2e.test_session_reading import record


@pytest.mark.parametrize("mode", ["message", "answer"])
@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_send_feedback_covers_paste_and_transcript_confirmation(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    profile: str,
) -> None:
    server, transcript, incus = open_questions(
        page,
        make_server,
        tmp_path,
        monkeypatch,
        latest="❓ **Q1** - **Deploy**: Choose.\n\na) Canary\n➡️ a: Safe",
        profile=profile,
    )
    held: list[Route] = []
    page.route("**/messages", lambda route: held.append(route))
    panel = page.get_by_role("complementary", name="Answer questions")
    if mode == "message":
        panel.get_by_role("button", name="Write message").click()
        page.get_by_role("textbox", name="Message agent").fill("Context")
        page.get_by_role("button", name="Send message", exact=True).click()
    else:
        panel.get_by_role("button", name="Send (Enter)", exact=True).click()
        panel.get_by_role("button", name="Press Enter again to send", exact=True).click()
    sending = page.get_by_role(
        "button",
        name="Send message: Sending…" if mode == "message" else "Send answers: Sending…",
        exact=True,
    )
    expect(sending).to_be_disabled()
    expect(sending.locator(".spinner")).to_be_visible()
    expect(sending.locator("svg")).to_have_count(0)
    control = page.locator(".send-control").filter(has=sending)
    box = control.bounding_box()
    assert box is not None
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    expect(control.get_by_role("tooltip")).to_have_text("Sending…")
    expect(control.get_by_role("tooltip")).to_be_visible()
    assert len(held) == 1
    held.pop().continue_()
    waiting = page.get_by_role("button", name="Send message: Waiting for transcript", exact=True)
    expect(waiting).to_be_disabled()
    expect(waiting.locator(".spinner")).to_be_visible()
    if profile == "eink":
        assert (
            waiting.locator(".spinner").evaluate("el => getComputedStyle(el).borderTopStyle")
            == "dashed"
        )
        assert waiting.evaluate("el => getComputedStyle(el).backgroundColor") != waiting.locator(
            ".spinner"
        ).evaluate("el => getComputedStyle(el).borderTopColor")
    assert incus.exec_with_input.call_count == 1
    with transcript.open("a") as stream:
        stream.write(record(3, "user", incus.exec_with_input.call_args.args[2]))
    server.watches.open[-1].fire()
    expect(page.get_by_role("button", name="Send message", exact=True)).to_be_visible()
    expect(page.locator(".composer-controls .spinner")).to_have_count(0)
