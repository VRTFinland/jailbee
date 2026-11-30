"""Layout and live-draft regressions from the UI polish review."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, Route, WebSocketRoute, expect

from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions, wait_for_chat_ready


def intercept_socket(
    page: Page, context: dict[str, object] | None = None
) -> list[tuple[WebSocketRoute, dict[str, object]]]:
    """Proxy the live socket; with ``context``, every append carries that usage
    (the fake snapshot has none, so the server would otherwise clear it)."""
    connections: list[tuple[WebSocketRoute, dict[str, object]]] = []

    def connect(route: WebSocketRoute) -> None:
        upstream = route.connect_to_server()
        subscription: dict[str, object] = {}
        connections.append((route, subscription))

        def forward(message: str | bytes) -> None:
            payload = json.loads(message)
            if payload["type"] == "subscribe":
                subscription.update(payload)
            upstream.send(message)

        def backward(message: str | bytes) -> None:
            payload = json.loads(message)
            if context is not None and payload.get("type") == "append":
                payload["context"] = context
                message = json.dumps(payload)
            route.send(message)

        route.on_message(forward)
        upstream.on_message(backward)
        upstream.on_close(lambda code, reason: route.close(code=code, reason=reason))

    page.route_web_socket("**/api/ws", connect)
    page.reload()
    # Closing the socket before chat availability arrives would leave Send disabled.
    wait_for_chat_ready(page)
    return connections


@pytest.mark.parametrize("finish", ["remove", "send"])
def test_protocol_update_preserves_attachment_only_draft(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    finish: str,
) -> None:
    open_questions(page, make_server, tmp_path, monkeypatch)
    connections = intercept_socket(page)
    page.get_by_role("button", name="Write message").click()
    page.locator('input[type="file"]').set_input_files(
        {"name": "draft.txt", "mimeType": "text/plain", "buffer": b"unsent attachment"}
    )
    expect(page.get_by_role("button", name="Remove draft.txt")).to_be_visible()
    page.evaluate("window.reviewPageIdentity = 1")
    connections[-1][0].close(code=4002, reason="protocol updated")
    expect(page.get_by_role("status").filter(has_text="A new version is ready")).to_be_visible()
    assert page.evaluate("window.reviewPageIdentity") == 1
    expect(page.get_by_role("textbox", name="Message agent")).to_have_value("")
    if finish == "remove":
        page.get_by_role("button", name="Remove draft.txt").click()
    else:
        page.route("**/messages", lambda route: route.fulfill(json={"code": "delivered"}))
        page.get_by_role("button", name="Send message", exact=True).click()
    page.wait_for_function("() => typeof window.reviewPageIdentity === 'undefined'")


@pytest.mark.parametrize("width", [390, 1280])
def test_answer_retry_keeps_geometry_and_exposes_reason(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    width: int,
) -> None:
    page.set_viewport_size({"width": width, "height": 844})
    open_questions(
        page,
        make_server,
        tmp_path,
        monkeypatch,
        latest="❓ **Q1** - **Deploy**: Choose.\na) Canary\nb) All\n➡️ a: Safe",
    )
    panel = page.get_by_role("complementary", name="Answer questions")
    panel.get_by_role("radio", name="b) All", exact=True).check()
    posts: list[dict[str, str]] = []

    def deliver(route: Route) -> None:
        payload = route.request.post_data_json
        assert isinstance(payload, dict)
        posts.append(payload)
        route.fulfill(
            json={
                "code": "busy" if len(posts) == 1 else "delivered",
                "message": "Agent terminal is busy" if len(posts) == 1 else "",
            }
        )

    page.route("**/messages", deliver)
    send = panel.get_by_role("button", name="Send (Enter)", exact=True)
    before = send.bounding_box()
    panel_before = panel.bounding_box()
    send.click()
    expect(send).to_have_attribute("aria-describedby")
    assert send.bounding_box() == before
    assert panel.bounding_box() == panel_before
    send.hover()
    expect(panel.get_by_role("tooltip")).to_have_text("Agent terminal is busy")
    expect(panel.get_by_role("tooltip")).to_be_visible()
    send.click()
    expect(panel).not_to_be_attached()
    assert posts == [{"text": "Q1: b"}, {"text": "Q1: b"}]


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("titlebar", [True, False])
def test_context_has_full_target_without_intercepting_neighbour_controls(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    width: int,
    titlebar: bool,
) -> None:
    page.set_viewport_size({"width": width, "height": 844})
    open_questions(page, make_server, tmp_path, monkeypatch)
    page.evaluate(
        "value => localStorage.setItem('jailbee.showTitleBar', value)", "1" if titlebar else "0"
    )
    usage = {"context_tokens": 124000, "context_window": 200000, "context_level": "ok"}
    connections = intercept_socket(page, usage)
    deadline = time.monotonic() + 5
    while not connections or "key" not in connections[-1][1]:
        assert time.monotonic() < deadline, "subscription not received"
        page.wait_for_timeout(50)
    route, subscription = connections[-1]
    route.send(
        json.dumps(
            {
                "type": "append",
                "v": subscription["v"],
                "key": subscription["key"],
                "offset": 0,
                "entries": [],
                "context": usage,
            }
        )
    )
    trigger = page.get_by_role("button", name="Context usage details", exact=True)
    expect(trigger).to_be_visible()
    box = trigger.bounding_box()
    assert box is not None
    # Scale=90% is intentional on desktop; compare the unzoomed design target too.
    assert trigger.evaluate("el => el.offsetWidth >= 44 && el.offsetHeight >= 44")
    # Without a title bar the control sits at the top of the document.
    trigger.scroll_into_view_if_needed()
    assert trigger.evaluate(
        "el => { const r = el.getBoundingClientRect(); "
        "return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)) }"
    )
    trigger.click()
    expect(page.get_by_role("tooltip")).to_have_text("Context 124k / 200k · 62 % · ok")
    trigger.press("Escape")
    expect(page.get_by_role("tooltip")).not_to_be_attached()
    bar = page.get_by_role("progressbar", name="Context usage")
    assert bar.evaluate("el => el.offsetHeight <= 3")
    bar.click()
    expect(page.get_by_role("tooltip")).to_be_visible()
    # The context hit area must not cover existing header or transcript targets.
    # The floating trigger appends follow state to its name when the title bar is hidden.
    settings = page.get_by_role("button", name=re.compile(r"^Quick settings"))
    assert settings.evaluate(
        "el => { const r = el.getBoundingClientRect(); "
        "return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)) }"
    )
    settings.click()
    expect(page.get_by_role("dialog", name="Quick settings", exact=True)).to_be_visible()
