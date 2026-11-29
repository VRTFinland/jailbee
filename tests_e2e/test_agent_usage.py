"""Context usage on desktop and the touch details sheet."""

import json
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from playwright.sync_api import Browser, expect

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.web.card_settings import save
from tests.web_fakes import START, container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin
from tests_e2e.server import E2EServer


@pytest.mark.parametrize("touch", [False, True])
def test_context_on_card_and_details(server: E2EServer, browser: Browser, touch: bool) -> None:
    session = SessionMark("busy", session_id="one", context_tokens=143000, context_window=200000)
    summary = AgentSummary("claude", "busy", None, None, 1, sessions=(session,))
    server.push(
        snapshot_of(repo_group("work", container("work-main", "work", agent_status=(summary,))))
    )
    context = browser.new_context(
        has_touch=touch, viewport={"width": 390 if touch else 1280, "height": 844}
    )
    try:
        page = context.new_page()
        log_in_with_pin(page, server.url, server.pin.current)
        expect(page.get_by_label("Context 143k, 72 percent, warn")).to_be_visible()
        ring = page.get_by_role("button", name="Show details for main", exact=True)
        if touch:
            ring.tap()
        else:
            ring.click()
        panel = page.get_by_role("dialog", name="main", exact=True)
        expect(panel.get_by_role("img", name="Context 143k, 72 percent, warn")).to_be_visible()
        expect(panel.get_by_text("143k / 200k")).to_be_visible()
        expect(
            panel.get_by_role("img", name="Agent timeline: Working. Use arrow keys to inspect.")
        ).to_be_visible()
    finally:
        context.close()


@pytest.mark.parametrize("touch", [False, True])
def test_timeline_card_and_details(
    server: E2EServer, browser: Browser, touch: bool, tmp_path: Path
) -> None:
    save(server.engine, ["agent_timeline", "network", "git"], ["agent_timeline"])
    context = browser.new_context(
        has_touch=touch, viewport={"width": 390 if touch else 1280, "height": 844}
    )
    try:
        page = context.new_page()
        page.add_init_script("localStorage.setItem('jailbee.interfaceScale', '100')")
        log_in_with_pin(page, server.url, server.pin.current)
        for index, state in enumerate(("busy", "waiting", "idle")):
            summary = AgentSummary("agent", state, None, None, 1, sessions=(SessionMark(state),))
            server.push(
                replace(
                    snapshot_of(
                        repo_group("work", container("work-main", "work", agent_status=(summary,)))
                    ),
                    gathered_at=START + timedelta(seconds=index * 10),
                )
            )
            expect(page.locator('[data-container="work-main"]')).to_be_visible()
            expect(
                page.get_by_role("button", name="Show details for main", exact=True)
            ).to_be_visible()
            expect(page.locator('[data-container="work-main"] .ring')).to_have_attribute(
                "data-ring-status", state
            )
        card = page.locator('[data-container="work-main"]')
        band = card.get_by_role(
            "button",
            name="Agent timeline: Working, Waiting, Idle. Use arrow keys to inspect. "
            "Press Enter to show samples.",
        )
        expect(band).to_be_visible()
        assert band.locator("rect").count() == 2
        box = band.bounding_box()
        card_box = card.bounding_box()
        assert box and box["height"] >= 44
        assert (
            box
            and card_box
            and abs(box["y"] + box["height"] - (card_box["y"] + card_box["height"])) < 3
        )
        for metric in (
            card.locator('[data-slot="attention"]'),
            card.get_by_label("Git", exact=False),
        ):
            metric_box = metric.bounding_box()
            assert box and metric_box and metric_box["y"] + metric_box["height"] <= box["y"]
        card.screenshot(path=tmp_path / "timeline-card.png")
        band.focus()
        page.keyboard.press("ArrowRight")
        expect(card.locator("output")).to_contain_text("Waiting")
        page.keyboard.press("Enter")
        expect(card.get_by_role("table", name="Agent timeline history")).to_contain_text("Idle")
        page.keyboard.press("Escape")
        ring = page.get_by_role("button", name="Show details for main", exact=True)
        ring.tap() if touch else ring.click()
        panel = page.get_by_role("dialog", name="main", exact=True)
        expect(
            panel.get_by_role(
                "img", name="Agent timeline: Working, Waiting, Idle. Use arrow keys to inspect."
            )
        ).to_be_visible()
        timeline = panel.get_by_role(
            "img", name="Agent timeline: Working, Waiting, Idle. Use arrow keys to inspect."
        )
        # Rounded: a fractional offset reads the 44 px box as 43.9999.
        assert timeline.evaluate("el => Math.round(el.getBoundingClientRect().height)") >= 44
        panel.screenshot(path=tmp_path / "timeline-details.png")
        panel.get_by_text("Agent timeline samples").click()
        expect(panel.get_by_role("table", name="Agent timeline history")).to_contain_text("Waiting")
        page.keyboard.press("Escape")
        expect(panel).not_to_be_visible()
        # Strict egress leaves the attention slot empty; its dash still navigates.
        network_box = card.locator('[data-slot="attention"]').bounding_box()
        assert network_box
        x, y = (
            network_box["x"] + network_box["width"] / 2,
            network_box["y"] + network_box["height"] / 2,
        )
        page.touchscreen.tap(x, y) if touch else page.mouse.click(x, y)
        expect(page).to_have_url(f"{server.url}/#/containers/work-main")
        expect(page.get_by_role("table", name="Agent timeline history")).not_to_be_visible()
    finally:
        context.close()


@pytest.mark.parametrize(
    "theme,profile", [("light", "normal"), ("dark", "normal"), ("eink", "normal"), ("dark", "eink")]
)
def test_shell_timeline_matches_card_mark(
    server: E2EServer, browser: Browser, theme: str, profile: str
) -> None:
    save(server.engine, ["agent", "agent_timeline"], ["agent_timeline"])
    context = browser.new_context()
    try:
        page = context.new_page()
        page.add_init_script(
            f"localStorage.setItem('jailbee.theme', '{theme}'); "
            f"localStorage.setItem('jailbee.displayProfile', '{profile}')"
        )
        with page.expect_websocket() as socket_info:
            log_in_with_pin(page, server.url, server.pin.current)
        socket = socket_info.value
        previous_seq = 0
        for index in range(2):
            summary = AgentSummary(
                "agent", "shell", None, None, 1, sessions=(SessionMark("shell"),)
            )
            timestamp = (START + timedelta(seconds=index * 10)).isoformat()[:19]
            with socket.expect_event(
                "framereceived",
                predicate=lambda frame, seq=previous_seq, timestamp=timestamp: (
                    json.loads(frame).get("type") == "front_page"
                    and json.loads(frame)["view"]["seq"] > seq
                    and json.loads(frame)["view"]["gathered_at"].startswith(timestamp)
                ),
            ) as received:
                server.push(
                    replace(
                        snapshot_of(
                            repo_group(
                                "work", container("work-main", "work", agent_status=(summary,))
                            )
                        ),
                        gathered_at=START + timedelta(seconds=index * 10),
                    )
                )
            previous_seq = json.loads(received.value)["view"]["seq"]
            if profile == "eink":
                page.get_by_role("button", name="Refresh", exact=True).click()
            expect(page.locator('[data-container="work-main"] .ring')).to_have_attribute(
                "data-ring-status", "shell"
            )
        card = page.locator('[data-container="work-main"]')
        mark = card.locator('[data-session-status="shell"]')
        segment = card.locator('rect[data-state="shell"]')
        expect(segment).to_have_count(1)
        assert segment.evaluate("el => getComputedStyle(el).fill") == mark.evaluate(
            "el => getComputedStyle(el).color"
        )
    finally:
        context.close()


@pytest.mark.parametrize("tokens,level", [(160000, "warn"), (320000, "high")])
@pytest.mark.parametrize(
    "theme,profile", [("light", "normal"), ("dark", "normal"), ("eink", "normal"), ("dark", "eink")]
)
def test_unknown_window_context_severity(
    server: E2EServer, browser: Browser, tokens: int, level: str, theme: str, profile: str
) -> None:
    session = SessionMark("busy", session_id="one", context_tokens=tokens)
    summary = AgentSummary("claude", "busy", None, None, 1, sessions=(session,))
    server.push(
        snapshot_of(repo_group("work", container("work-main", "work", agent_status=(summary,))))
    )
    context = browser.new_context()
    try:
        page = context.new_page()
        page.add_init_script(
            f"localStorage.setItem('jailbee.theme', '{theme}'); "
            f"localStorage.setItem('jailbee.displayProfile', '{profile}')"
        )
        log_in_with_pin(page, server.url, server.pin.current)
        page.get_by_role("button", name="Show details for main", exact=True).click()
        panel = page.get_by_role("dialog", name="main", exact=True)
        meter = panel.get_by_role("img", name=f"Context {tokens // 1000}k, {level}")
        expect(meter).to_be_visible()
        assert meter.locator(".track").count() == 0
        severity = meter.get_by_text(level.capitalize(), exact=True)
        expect(severity).to_be_visible()
        color = severity.evaluate("el => getComputedStyle(el).color")
        token = "--md-indicator-load-mid" if level == "warn" else "--md-indicator-load-hi"
        assert color == meter.evaluate(
            "(el, token) => { const probe = document.createElement('span'); "
            "probe.style.color = `var(${token})`; el.append(probe); "
            "const color = getComputedStyle(probe).color; probe.remove(); return color }",
            token,
        )
        if theme == "eink" or profile == "eink":
            assert color == "rgb(0, 0, 0)"
    finally:
        context.close()


@pytest.mark.parametrize("touch", [False, True])
def test_token_totals_on_card_and_details(server: E2EServer, browser: Browser, touch: bool) -> None:
    save(server.engine, ["tokens"], ["tokens"])
    sessions = (
        SessionMark("busy", fresh_tokens=700000, cache_read_tokens=200000),
        SessionMark("idle", fresh_tokens=500000, cache_read_tokens=150000),
    )
    summary = AgentSummary("claude", "busy", None, None, 2, sessions=sessions)
    server.push(
        snapshot_of(repo_group("work", container("work-main", "work", agent_status=(summary,))))
    )
    context = browser.new_context(
        has_touch=touch, viewport={"width": 390 if touch else 1280, "height": 844}
    )
    try:
        page = context.new_page()
        log_in_with_pin(page, server.url, server.pin.current)
        expect(page.get_by_label("Fresh tokens 1200000")).to_contain_text("1.2M tok")
        ring = page.get_by_role("button", name="Show details for main", exact=True)
        ring.tap() if touch else ring.click()
        panel = page.get_by_role("dialog", name="main", exact=True)
        expect(panel.get_by_label("Fresh tokens 1200000, cache-read tokens 350000")).to_be_visible()
        chart = panel.get_by_role(
            "img", name="Token rate history, 1 samples. Use arrow keys to inspect."
        )
        expect(chart).to_be_visible()
        panel.get_by_text("Token rate samples").click()
        expect(panel.get_by_role("table", name="Token rate history")).to_contain_text("unknown")
    finally:
        context.close()
