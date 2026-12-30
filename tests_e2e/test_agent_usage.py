"""Context usage on desktop and the touch container view."""

import json
import re
from dataclasses import replace
from datetime import timedelta

import pytest
from playwright.sync_api import Browser, expect

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.web.card_settings import save
from tests.web_fakes import START, container, repo_group, snapshot_of
from tests_e2e.flows import log_in_with_pin, show_container_cards
from tests_e2e.server import E2EServer


@pytest.mark.parametrize("touch", [False, True])
def test_timeline_card_and_details(server: E2EServer, browser: Browser, touch: bool) -> None:
    save(server.engine, ["agent_timeline", "network", "git"], ["agent_timeline"])
    context = browser.new_context(
        has_touch=touch, viewport={"width": 390 if touch else 1280, "height": 844}
    )
    try:
        page = context.new_page()
        page.add_init_script("localStorage.setItem('jailbee.interfaceScale', '100')")
        log_in_with_pin(page, server.url, server.pin.current)
        show_container_cards(page)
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
            expect(page.locator('[data-container="work-main"]')).to_have_attribute(
                "data-agent", state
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
            card.get_by_role("group", name="Git", exact=True),
        ):
            metric_box = metric.bounding_box()
            assert box and metric_box and metric_box["y"] + metric_box["height"] <= box["y"]
        band.focus()
        page.keyboard.press("ArrowRight")
        expect(card.locator("output")).to_have_count(0)
        page.keyboard.press("Enter")
        expect(card.get_by_role("table", name="Agent timeline history")).to_contain_text("Idle")
        page.keyboard.press("ArrowRight")
        expect(card.locator("output")).to_contain_text("Waiting")
        page.keyboard.press("Escape")
        link = page.get_by_role("link", name="main", exact=True)
        link.tap() if touch else link.click()
        expect(page).to_have_url(f"{server.url}/#/containers/work-main")
        page.get_by_role("button", name=re.compile(r"^Details")).click()
        panel = page.locator(".page")
        expect(
            panel.get_by_role(
                "img", name="Agent timeline: Working, Waiting, Idle. Use arrow keys to inspect."
            )
        ).to_be_visible()
        timeline = panel.get_by_role(
            "img", name="Agent timeline: Working, Waiting, Idle. Use arrow keys to inspect."
        )
        # Slack: a fractional offset reads the 44 px box as 43.9999.
        assert timeline.evaluate("el => el.getBoundingClientRect().height") >= 44 - 0.01
        panel.get_by_text("Agent timeline samples").click()
        expect(panel.get_by_role("table", name="Agent timeline history")).to_contain_text("Waiting")
        page.goto(f"{server.url}/#/")
        # Strict egress leaves the attention slot empty; its dash still opens the view.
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


# Light and dark differ only in token values; the e-ink theme and profile each
# have their own rules.
@pytest.mark.parametrize(
    "theme,profile", [("light", "normal"), ("eink", "normal"), ("dark", "eink")]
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
            show_container_cards(page)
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
            if theme == "eink" or profile == "eink":
                page.get_by_role("button", name="Refresh", exact=True).click()
            expect(page.locator('[data-container="work-main"] .session-pill')).to_have_attribute(
                "data-state", "shell"
            )
        card = page.locator('[data-container="work-main"]')
        mark = card.locator('.session-pill[data-state="shell"] .session-pill-glyph')
        segment = card.locator('rect[data-state="shell"]')
        expect(segment).to_have_count(1)
        assert segment.evaluate("el => getComputedStyle(el).fill") == mark.evaluate(
            "el => getComputedStyle(el).color"
        )
    finally:
        context.close()


# Each level maps to its own token; light and dark differ only in token values,
# while the e-ink theme and profile each override them.
@pytest.mark.parametrize(
    "tokens,urgency,theme,profile",
    [
        (160000, "warning", "light", "normal"),
        (320000, "optimize", "light", "normal"),
        (320000, "optimize", "eink", "normal"),
        (160000, "warning", "dark", "eink"),
    ],
)
def test_unknown_window_context_severity(
    server: E2EServer, browser: Browser, tokens: int, urgency: str, theme: str, profile: str
) -> None:
    word, token = {
        "warning": ("Warn", "--md-indicator-caution"),
        "optimize": ("Optimize", "--md-indicator-load-mid"),
    }[urgency]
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
        page.goto(f"{server.url}/#/containers/work-main")
        page.get_by_role("button", name=re.compile(r"^Details")).click()
        panel = page.locator(".page")
        meter = panel.get_by_role("img", name=f"Context {tokens // 1000}k, {word}:")
        expect(meter).to_be_visible()
        assert meter.locator(".track").count() == 0
        severity = meter.get_by_text(word, exact=True)
        expect(severity).to_be_visible()
        color = severity.evaluate("el => getComputedStyle(el).color")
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


@pytest.mark.parametrize(
    "tokens,percent,word,token",
    [
        (300_000, 30, "Optimize", "--md-indicator-load-mid"),
        (900_000, 90, "Pressure", "--md-indicator-load-hi"),
    ],
)
@pytest.mark.parametrize("theme", ["light", "dark", "eink"])
def test_optimization_and_pressure_look_different_on_a_1m_window(
    server: E2EServer,
    browser: Browser,
    tokens: int,
    percent: int,
    word: str,
    token: str,
    theme: str,
) -> None:
    session = SessionMark("busy", session_id="one", context_tokens=tokens, context_window=1_000_000)
    summary = AgentSummary("claude", "busy", None, None, 1, sessions=(session,))
    server.push(
        snapshot_of(repo_group("work", container("work-main", "work", agent_status=(summary,))))
    )
    context = browser.new_context()
    try:
        page = context.new_page()
        page.add_init_script(f"localStorage.setItem('jailbee.theme', '{theme}')")
        log_in_with_pin(page, server.url, server.pin.current)
        show_container_cards(page)
        metric = page.locator('[data-container="work-main"] .metric.context')
        expect(metric).to_have_text(re.compile(rf"{tokens // 1000}k {percent}%\s*{word}"))
        expect(metric.get_by_text(word, exact=True)).to_be_visible()
        # A narrow card moves the word below the figure as a whole; neither one breaks.
        lines = metric.evaluate(
            "el => [...el.childNodes].filter(n => n.textContent.trim()).map(n => {"
            " const r = document.createRange(); r.selectNodeContents(n);"
            " return new Set([...r.getClientRects()].map(b => Math.round(b.top))).size })"
        )
        assert lines == [1, 1]
        color, expected = metric.evaluate(
            "(el, token) => { const probe = document.createElement('span'); "
            "probe.style.color = `var(${token})`; el.append(probe); "
            "const colors = [el, probe].map(e => getComputedStyle(e).color); "
            "probe.remove(); return colors }",
            token,
        )
        assert color == expected
        assert (color == "rgb(0, 0, 0)") == (theme == "eink")
    finally:
        context.close()
