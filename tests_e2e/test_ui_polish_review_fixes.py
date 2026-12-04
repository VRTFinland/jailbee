"""Layout and live-draft regressions from the UI polish review."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, Route, WebSocketRoute, expect

from jailbee.agent_status import AgentSummary, SessionMark
from tests.web_fakes import container, repo_group, snapshot_of
from tests_e2e.flows import open_settings_overlay
from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions, wait_for_chat_ready
from tests_e2e.test_session_reading import SESSION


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


def test_settings_drawer_ends_at_open_answer_composer(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    open_questions(page, make_server, tmp_path, monkeypatch)
    expect(page.get_by_role("complementary", name="Answer questions")).to_be_visible()
    open_settings_overlay(page)
    dialog = page.get_by_role("dialog", name="Settings", exact=True)
    page.wait_for_function(
        "() => document.querySelector('[role=dialog][aria-label=Settings]')"
        ".getAnimations().length === 0"
    )
    composer_top = page.locator(".agent-composer").evaluate("e => e.getBoundingClientRect().top")
    assert abs(dialog.evaluate("e => e.getBoundingClientRect().bottom") - composer_top) <= 1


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
    panel.get_by_role("button", name="Press Enter again to send").click()
    expect(send).to_have_attribute("aria-describedby")
    assert send.bounding_box() == before
    assert panel.bounding_box() == panel_before
    send.hover()
    expect(panel.get_by_role("tooltip")).to_have_text("Agent terminal is busy")
    expect(panel.get_by_role("tooltip")).to_be_visible()
    send.click()
    panel.get_by_role("button", name="Press Enter again to send").click()
    expect(panel).not_to_be_attached()
    assert posts == [{"text": "Q1: b"}, {"text": "Q1: b"}]


@pytest.mark.parametrize("width", [390, 1280])
def test_context_unknown_then_known_keeps_runner_position(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    width: int,
) -> None:
    page.set_viewport_size({"width": width, "height": 844})
    page.add_init_script("localStorage.setItem('jailbee.interfaceScale', '100')")
    server, _, _ = open_questions(page, make_server, tmp_path, monkeypatch)
    summary = AgentSummary(
        "claude",
        "busy",
        None,
        None,
        1,
        sessions=(SessionMark("busy", session_id=SESSION, profile="claude"),),
    )
    server.push(snapshot_of(repo_group("work", container("work-1", agent_status=(summary,)))))
    connections = intercept_socket(page)
    deadline = time.monotonic() + 5
    while not connections or "key" not in connections[-1][1]:
        assert time.monotonic() < deadline, "subscription not received"
        page.wait_for_timeout(50)
    strip = page.locator(".agent-composer .context-strip")
    expect(strip.get_by_label("Context usage unknown")).to_be_visible()
    expect(strip).to_contain_text("—")
    expect(strip).not_to_contain_text("%")
    runner = strip.locator(".runner-label")
    expect(runner).to_be_visible()
    expect(strip.locator(".runner-profile")).to_have_count(1)
    if width < 600:
        expect(strip.locator(".runner-profile")).to_be_hidden()
    else:
        expect(strip.locator(".runner-profile")).to_be_visible()
    before = runner.evaluate("e => e.getBoundingClientRect().x")
    route, subscription = connections[-1]
    route.send(
        json.dumps(
            {
                "type": "append",
                "v": subscription["v"],
                "key": subscription["key"],
                "offset": 0,
                "entries": [],
                "context": {
                    "context_tokens": 124000,
                    "context_window": 200000,
                    "context_level": "ok",
                },
            }
        )
    )
    expect(strip.get_by_role("progressbar", name="Context usage")).to_be_visible()
    assert abs(runner.evaluate("e => e.getBoundingClientRect().x") - before) <= 1


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("titlebar", [True, False])
def test_context_strip_sits_on_the_flush_full_width_bottom_panel(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    width: int,
    titlebar: bool,
) -> None:
    page.set_viewport_size({"width": width, "height": 844})
    page.add_init_script("localStorage.setItem('jailbee.interfaceScale', '100')")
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
    # The title bar no longer carries any context control.
    expect(page.get_by_role("button", name="Context usage details", exact=True)).to_have_count(0)
    bar = page.locator(".agent-composer").get_by_role("progressbar", name="Context usage")
    expect(bar).to_be_visible()
    assert bar.evaluate("el => el.parentElement.offsetHeight") == 12
    assert bar.evaluate("el => el.textContent.trim()") == ""
    bar.hover()
    expect(page.get_by_role("tooltip")).to_contain_text("Context 124k / 200k · 62 % · ok")
    page.mouse.move(0, 0)
    expect(page.get_by_role("tooltip")).not_to_be_attached()
    # One bottom panel: full width, flush with the bottom edge, one panel colour.
    box = page.locator(".agent-composer").bounding_box()
    assert box is not None
    assert box["x"] == 0
    assert abs(box["width"] - width) <= 1
    assert abs(box["y"] + box["height"] - 844) <= 1
    panel = page.get_by_role("complementary", name="Answer questions").bounding_box()
    assert panel is not None
    # The panel's background spans the view, but its inner column follows the
    # content-width setting (the default is narrower than a wide viewport) and is
    # shared by the composer and the answer panel.
    column = page.evaluate(
        "() => { const probe = document.createElement('i'); probe.style.cssText = "
        "'position:absolute;width:var(--content-width, var(--md-layout-content-max))'; "
        "document.body.append(probe); const w = probe.getBoundingClientRect().width; "
        "probe.remove(); return w }"
    )
    inner = page.locator(".agent-composer .composer-input").bounding_box()
    assert inner is not None
    assert abs(inner["width"] - min(width, column)) <= 1
    if width > column:
        assert inner["width"] < width - 100
    assert 0 < inner["width"] - panel["width"] <= 2 * 16
    token = page.evaluate(
        "() => getComputedStyle(document.documentElement).getPropertyValue('--md-panel-bg')"
    ).strip()
    assert page.locator(".agent-composer").evaluate(
        "(el, token) => { const probe = document.createElement('i'); probe.style.color = token; "
        "document.body.append(probe); const want = getComputedStyle(probe).color; probe.remove(); "
        "return getComputedStyle(el).backgroundColor === want }",
        token,
    )
    # The floating trigger appends follow state to its name when the title bar is hidden.
    settings = page.get_by_role("button", name=re.compile(r"^Quick settings"))
    assert settings.evaluate(
        "el => { const r = el.getBoundingClientRect(); "
        "return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)) }"
    )
    settings.click()
    expect(page.get_by_role("dialog", name="Quick settings", exact=True)).to_be_visible()
