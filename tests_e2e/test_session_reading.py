"""Read a long, live transcript with its sticky context on desktop and phone."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from playwright.sync_api import Page, Route, WebSocketRoute, expect

from tests.web_fakes import repo_group, snapshot_of, wait_until
from tests_e2e.flows import (
    hold_reader_frames,
    log_in_with_pin,
    open_quick_settings,
    open_settings,
    pause_reader_follow,
    wait_for_browser_event,
)
from tests_e2e.flows import (
    wait_for_scroll_settled as wait_for_scroll_settled,
)
from tests_e2e.server import E2EServer

SESSION = "33333333-3333-4333-8333-333333333333"
TITLE = "Investigate the long session transcript and keep all of this title accessible on a phone"


def record(number: int, kind: str, text: str) -> str:
    return (
        json.dumps(
            {
                "uuid": f"entry-{number}",
                "sessionId": SESSION,
                "timestamp": "2026-11-02T10:00:00.000Z",
                "type": kind,
                "message": {
                    "role": kind,
                    "content": [{"type": "text", "text": text}] if kind == "assistant" else text,
                    "model": "test-model",
                },
            }
        )
        + "\n"
    )


def open_transcript(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, *, first_entries: str = ""
) -> tuple[E2EServer, Path]:
    home = tmp_path / "agent-home"
    project = home / "projects" / "-work-repo"
    project.mkdir(parents=True)
    transcript = project / f"{SESSION}.jsonl"
    transcript.write_text(
        record(0, "user", TITLE)
        + first_entries
        + "".join(
            record(i, "assistant", f"Reply {i}\n\n" + "A readable paragraph.\n\n" * 24)
            for i in range(1, 25)
        )
    )
    homes = {"work": [("claude", home)]}
    server = make_server(agent_homes=homes.get, agent_chat=True)
    server.push(snapshot_of(repo_group("work")))
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION}")
    expect(page.get_by_role("heading", name=TITLE, exact=True)).to_be_visible()
    wait_until(lambda: len(server.watches.open) == 1)
    return server, transcript


def test_timestamp_spacing(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    page.emulate_media(reduced_motion="reduce")
    _, transcript = open_transcript(page, make_server, tmp_path)
    # Exercise spacing with distinct turn times on the same UTC date.
    transcript.write_text(
        record(0, "user", TITLE).replace("2026-11-02T10:00:00.000Z", "2026-11-02T21:30:00.000Z")
        + record(1, "assistant", "Reply")
        + record(2, "user", "Next prompt")
    )
    page.reload()
    expect(page.locator(".entry.user")).to_have_count(2)
    gap = page.locator(".entry.user").last.evaluate("""el => {
        const meta = el.previousElementSibling.getBoundingClientRect();
        const bubble = el.getBoundingClientRect();
        const previous = el.previousElementSibling.previousElementSibling.getBoundingClientRect();
        return {before: meta.top - previous.bottom, after: bubble.top - meta.bottom};
    }""")
    assert gap["after"] <= 8
    assert gap["before"] > gap["after"]


@pytest.mark.parametrize("width", [1280, 390], ids=["desktop", "phone"])
def test_timestamp_right_alignment(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, width: int
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    open_transcript(page, make_server, tmp_path)
    expect(page.locator(".entry.user")).to_have_count(1)
    expect(page.locator(".entry.assistant .entry-time").first).to_be_attached()
    edges = page.evaluate("""() => ({
        column: document.querySelector('.transcript').getBoundingClientRect().right,
        user: document.querySelector('.entry-meta:has(+ .entry.user) time')
            .getBoundingClientRect().right,
        agent: document.querySelector('.entry.assistant .entry-time').getBoundingClientRect().right,
    })""")
    assert abs(edges["user"] - edges["column"]) <= 1, edges
    assert abs(edges["agent"] - edges["column"]) <= 1, edges


def assert_latest_starts_below_header(page: Page) -> None:
    page.wait_for_function("""() => {
        const replies = document.querySelectorAll('.entry.assistant');
        const reply = replies[replies.length - 1].getBoundingClientRect();
        const header = document.querySelector('.title-bar').getBoundingClientRect();
        return Math.abs(reply.top - header.bottom) <= 2;
    }""")


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_jump_panel_prompt_anchor_and_end_follow(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, profile: str
) -> None:
    page.set_viewport_size({"width": 390, "height": 800})
    server, transcript = open_transcript(page, make_server, tmp_path)
    page.evaluate(
        """profile => {
        localStorage.setItem('jailbee.displayProfile', profile);
        localStorage.setItem('jailbee.einkFollow', '1');
    }""",
        profile,
    )
    page.reload()
    expect(page.get_by_role("heading", name=TITLE, exact=True)).to_be_visible()
    page.keyboard.press("j")
    panel = page.get_by_role("dialog", name="Quick settings")
    expect(panel).to_be_visible()
    panel.get_by_role("button", name=TITLE, exact=True).click()
    page.wait_for_function("""() => {
        const prompt = document.querySelector('.entry.user').getBoundingClientRect();
        const header = document.querySelector('.title-bar').getBoundingClientRect();
        return Math.abs(prompt.top - header.bottom) <= 2;
    }""")
    if profile == "eink":
        page.keyboard.press("m")
        page.wait_for_function("() => window.scrollY > 100")
    page.keyboard.press("j")
    panel.get_by_role("button", name="End", exact=True).click()
    wait_for_scroll_settled(page)
    with transcript.open("a") as stream:
        stream.write(record(25, "assistant", "Jump end follows this."))
    server.watches.open[-1].fire()
    expect(page.get_by_text("Jump end follows this.", exact=True)).to_be_in_viewport()


@pytest.mark.parametrize("width", [1280, 390], ids=["desktop", "phone"])
@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_title_bar_follow_indicator(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, width: int, profile: str
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    server, transcript = open_transcript(page, make_server, tmp_path)
    if profile == "eink":
        page.evaluate("localStorage.setItem('jailbee.displayProfile', 'eink')")
        page.reload()
        expect(page.get_by_role("heading", name=TITLE, exact=True)).to_be_visible()
        wait_until(lambda: len(server.watches.open) == 1)
    indicator = page.get_by_role("button", name="Jump to end", exact=True)
    expect(indicator).to_have_attribute("data-variant", "text")
    page.mouse.wheel(0, -100000)
    indicator = page.get_by_role("button", name="Jump to end, following paused", exact=True)
    expect(indicator).to_have_attribute("data-variant", "tonal")
    with transcript.open("a") as stream:
        stream.write(record(25, "assistant", "New while reading."))
    server.watches.open[-1].fire()
    indicator = page.get_by_role("button", name="Jump to end, following paused, 1 new message")
    expect(indicator).to_be_visible()
    expect(page.locator(".follow-count")).to_have_text("1")
    assert indicator.evaluate("el => !!el.closest('header')")
    expect(page.locator(".jump-latest")).to_have_count(0)
    indicator.click()
    expect(page.get_by_text("New while reading.", exact=True)).to_be_in_viewport()
    expect(page.get_by_role("button", name="Jump to end", exact=True)).to_have_attribute(
        "data-variant", "text"
    )


@pytest.mark.parametrize("width", [1280, 390], ids=["desktop", "phone"])
@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_end_follow_and_new_messages_restore_follow(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, width: int, profile: str
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    server, transcript = open_transcript(page, make_server, tmp_path)
    if profile == "eink":
        open_settings(page)
        page.get_by_role("switch", name="E-ink mode").check()
        page.get_by_role("switch", name="Follow new messages on e-ink").check()
        page.go_back()
        expect(page.get_by_role("heading", name=TITLE, exact=True)).to_be_visible()
        # Returning from settings re-subscribes; fire only the new watch.
        wait_until(lambda: len(server.watches.open) == 1)
    # Opening the reader already lands at the transcript end.
    expect(page.locator(".jump-latest")).to_have_count(0)

    with transcript.open("a") as stream:
        stream.write(record(25, "assistant", "Automatically followed answer."))
    server.watches.open[-1].fire()
    reply = page.get_by_text("Automatically followed answer.", exact=True)
    expect(reply).to_be_in_viewport()
    expect(page.locator(".jump-latest")).to_have_count(0)

    page.mouse.wheel(0, -100000)
    expect(
        page.get_by_role("button", name="Jump to end, following paused", exact=True)
    ).to_have_attribute("data-variant", "tonal")
    wait_for_scroll_settled(page)
    position = page.evaluate("window.scrollY")
    # The indicator jumps to the end even when the first unseen entry is a prompt.
    with transcript.open("a") as stream:
        stream.write(record(26, "user", "New prompt while reading earlier replies."))
        stream.write(record(27, "assistant", "Follow is restored."))
    server.watches.open[-1].fire()
    page.get_by_role("button", name="Jump to end,", exact=False).wait_for()
    assert page.evaluate("window.scrollY") == position
    page.get_by_role("button", name="Jump to end,", exact=False).click()
    expect(page.get_by_text("Follow is restored.", exact=True)).to_be_in_viewport()
    expect(page.locator(".jump-latest")).to_have_count(0)
    with transcript.open("a") as stream:
        stream.write(record(28, "assistant", "Still following."))
    server.watches.open[-1].fire()
    expect(page.get_by_text("Still following.", exact=True)).to_be_in_viewport()
    expect(page.locator(".jump-latest")).to_have_count(0)


def test_live_burst_reaches_latest_end_and_wheel_interrupts_follow(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    page.emulate_media(reduced_motion="no-preference")
    server, transcript = open_transcript(page, make_server, tmp_path)
    following = page.get_by_role("button", name="Jump to end", exact=True)
    expect(following).to_have_attribute("data-variant", "text")

    def append(number: int, text: str) -> None:
        with transcript.open("a") as stream:
            stream.write(record(number, "assistant", text))
        server.watches.open[-1].fire()
        expect(page.get_by_text(text.splitlines()[-1], exact=True)).to_be_attached()

    append(25, "First live update.")
    text = "Latest live update."
    append(26, text)
    expect(page.get_by_text(text, exact=True)).to_be_in_viewport()
    expect(following).to_have_attribute("data-variant", "text")
    wait_for_scroll_settled(page)

    # Deliver the next update with animation frames held so real wheel input
    # can interrupt the pending movement regardless of server/browser speed.
    now = datetime.now(UTC)
    page.clock.install(time=now)
    page.clock.pause_at(now + timedelta(seconds=1))
    try:
        position = page.evaluate("window.scrollY")
        append(27, "More streamed text.\n\n" * 4 + "Interrupted update.")
        assert page.evaluate("window.scrollY") == position
        page.evaluate("""() => {
            window.wheelScroll = new Promise(resolve => {
                const signal = AbortSignal.timeout(5000);
                signal.addEventListener('abort', () => resolve(null));
                addEventListener('scroll', () => resolve(window.scrollY), {once: true, signal});
            });
        }""")
        page.mouse.wheel(0, -600)
        manual_position = page.evaluate("window.wheelScroll")
        assert manual_position is not None and manual_position < position
        # Advance virtual frames past the movement's deadline before asserting.
        page.clock.run_for(500)
        assert page.evaluate("window.scrollY") == manual_position
        paused = page.get_by_role("button", name="Jump to end, following paused", exact=True)
        assert paused.is_visible()
    finally:
        page.clock.resume()

    append(28, "Read later.")
    expect(
        page.get_by_role("button", name="Jump to end, following paused, 1 new message")
    ).to_be_visible()
    assert page.evaluate("window.scrollY") == manual_position


def _begin_nearby_reply_jump(page: Page) -> None:
    page.keyboard.press("j")
    page.get_by_role("dialog", name="Quick settings").get_by_role(
        "button", name="Latest answer"
    ).dispatch_event("click")


def _reply_offset(page: Page) -> float:
    return float(
        page.locator(".entry.assistant").last.evaluate(
            "el => el.getBoundingClientRect().top - "
            "document.querySelector('.title-bar').getBoundingClientRect().bottom"
        )
    )


def _open_short_reply(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> tuple[E2EServer, Path]:
    page.emulate_media(reduced_motion="no-preference")
    server, transcript = open_transcript(page, make_server, tmp_path)
    with transcript.open("a") as stream:
        stream.write(record(25, "assistant", "A brief paragraph.\n\n" * 7 + "Short final reply."))
    server.watches.open[-1].fire()
    expect(page.get_by_text("Short final reply.", exact=True)).to_be_in_viewport()
    wait_for_scroll_settled(page)
    page.mouse.wheel(0, -250)
    expect(
        page.get_by_role("button", name="Jump to end, following paused", exact=True)
    ).to_be_visible()
    wait_for_scroll_settled(page)
    return server, transcript


def test_nearby_reply_jump_keeps_focus_and_honors_a_reduced_motion_change(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    _open_short_reply(page, make_server, tmp_path)
    origin = page.get_by_role("button", name="Jump to end, following paused", exact=True)
    origin.focus()
    with hold_reader_frames(page):
        before = _reply_offset(page)
        assert before > 50
        _begin_nearby_reply_jump(page)
        page.clock.run_for(48)
        assert 2 < _reply_offset(page) < before
        expect(page.get_by_role("button", name="Jump to end", exact=True)).to_be_focused()

        page.evaluate("""() => {
            window.motionChanged = new Promise(resolve => {
                matchMedia('(prefers-reduced-motion: reduce)').addEventListener('change',
                    event => resolve(event.matches), {once: true});
            });
        }""")
        page.emulate_media(reduced_motion="reduce")
        assert page.evaluate("window.motionChanged")
        assert abs(_reply_offset(page)) <= 2
        page.clock.run_for(500)
        assert abs(_reply_offset(page)) <= 2


def test_live_append_during_a_nearby_reply_jump_still_follows(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    server, transcript = _open_short_reply(page, make_server, tmp_path)
    with hold_reader_frames(page):
        before = _reply_offset(page)
        _begin_nearby_reply_jump(page)
        page.clock.run_for(48)
        assert 2 < _reply_offset(page) < before
        with transcript.open("a") as stream:
            stream.write(
                record(26, "assistant", "Overlapping live output.\n\n" * 12 + "New live end.")
            )
        server.watches.open[-1].fire()
        tail = page.get_by_text("New live end.", exact=True)
        expect(tail).to_be_attached()
        page.clock.run_for(500)
        assert tail.evaluate(
            "el => el.getBoundingClientRect().bottom <= "
            "document.querySelector('.agent-composer').getBoundingClientRect().top + 1"
        )
        assert page.get_by_role("button", name="Jump to end", exact=True).is_visible()


def test_session_switch_cancels_the_old_reply_movement(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    server, transcript = _open_short_reply(page, make_server, tmp_path)
    other = "55555555-5555-4555-8555-555555555555"
    next_title = "A different session"
    transcript.with_name(f"{other}.jsonl").write_text(
        (record(0, "user", next_title) + record(1, "assistant", "A long reply.\n\n" * 50)).replace(
            SESSION, other
        )
    )
    other_url = f"{server.url}/#/repos/work/sessions/claude/{other}"
    held: list[Route] = []
    page.route(f"**/sessions/claude/{other}?meta=*", lambda route: held.append(route))
    with hold_reader_frames(page):
        before = _reply_offset(page)
        _begin_nearby_reply_jump(page)
        page.clock.run_for(48)
        assert 2 < _reply_offset(page) < before
        page.goto(other_url)
        wait_for_browser_event(page, lambda: bool(held), "new session transcript request")
        held[0].continue_()
        expect(page.get_by_role("heading", name=next_title, exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="Jump to end", exact=True)).to_be_visible()
        # Read partway up the second transcript, where an old scroll write cannot
        # be hidden by clamping to the new document's end.
        position = page.evaluate("() => { scrollTo(0, 300); return scrollY; }")
        assert position == 300
        page.clock.run_for(500)
        assert page.evaluate("scrollY") == position


@pytest.mark.parametrize("width", [1280, 390], ids=["desktop", "phone"])
def test_manual_wheel_to_transcript_end_arms_follow_without_a_jump(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, width: int
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    server, transcript = open_transcript(page, make_server, tmp_path)
    distance = page.locator(".transcript").evaluate(
        "el => Math.ceil(el.getBoundingClientRect().bottom - "
        "(document.querySelector('.agent-composer').getBoundingClientRect().height > 0 ? "
        "document.querySelector('.agent-composer').getBoundingClientRect().top : "
        "innerHeight))"
    )
    page.mouse.wheel(0, distance)
    page.wait_for_function("""() => {
        const composer = document.querySelector('.agent-composer').getBoundingClientRect();
        const bottom = composer.height > 0 ? composer.top
            : innerHeight;
        return document.querySelector('.transcript').getBoundingClientRect().bottom <= bottom + 1;
    }""")
    wait_for_scroll_settled(page)
    # Ordinary reading reserves only the composer, not a full answer-jump viewport.
    assert page.evaluate(
        "document.documentElement.scrollHeight - (window.scrollY + window.innerHeight) < 100"
    )
    with transcript.open("a") as stream:
        stream.write(record(25, "assistant", "Followed from the content end.\n\n" * 16))
    server.watches.open[-1].fire()
    page.wait_for_function("""() => {
        const entries = document.querySelectorAll('.entry.assistant');
        const composer = document.querySelector('.agent-composer').getBoundingClientRect();
        const bottom = composer.height > 0 ? composer.top
            : innerHeight;
        return entries.length === 25 && entries[24].getBoundingClientRect().bottom <= bottom + 1;
    }""")


@pytest.mark.parametrize("width", [1280, 390], ids=["desktop", "phone"])
def test_keyboard_momentum_leaves_follow_off_after_end(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, width: int
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    server, transcript = open_transcript(page, make_server, tmp_path)
    # No jump button: manually reaching an old session's end arms live follow.
    page.keyboard.press("End")
    expect(page.locator(".jump-latest")).to_have_count(0)
    with transcript.open("a") as stream:
        stream.write(record(25, "assistant", "Followed after manual End."))
    server.watches.open[-1].fire()
    expect(page.get_by_text("Followed after manual End.", exact=True)).to_be_in_viewport()
    expect(page.locator(".jump-latest")).to_have_count(0)

    # The measured spacer ends with the transcript clear of the composer.
    # One animated PageUp leaves that end without another key event.
    wait_for_scroll_settled(page)
    page.evaluate("""() => {
        window.scrollFrames = [{y: scrollY, end: true}];
        window.addEventListener('scroll', () => window.scrollFrames.push({
            y: window.scrollY,
            end: document.querySelector('.transcript').getBoundingClientRect().bottom <=
                document.querySelector('.agent-composer').getBoundingClientRect().top + 1,
        }));
    }""")
    page.keyboard.press("PageUp")
    expect(
        page.get_by_role("button", name="Jump to end, following paused", exact=True)
    ).to_have_attribute("data-variant", "tonal")
    page.wait_for_function("""() => {
        const frames = window.scrollFrames;
        return frames.some(frame => frame.end) && frames.some(frame => !frame.end);
    }""")
    wait_for_scroll_settled(page)
    position = page.evaluate("window.scrollY")
    with transcript.open("a") as stream:
        stream.write(record(26, "assistant", "Do not pull the reader back."))
    server.watches.open[-1].fire()
    expect(page.get_by_role("button", name="Jump to end,", exact=False)).to_be_visible()
    assert page.evaluate("window.scrollY") == position


@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_long_answer_jump_does_not_follow_away_from_its_start(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, profile: str
) -> None:
    server, transcript = open_transcript(page, make_server, tmp_path)
    if profile == "eink":
        page.evaluate(
            "localStorage.setItem('jailbee.displayProfile', 'eink'); "
            "localStorage.setItem('jailbee.einkFollow', 'true')"
        )
        page.reload()
        expect(page.get_by_role("heading", name=TITLE, exact=True)).to_be_visible()
    pause_reader_follow(page)
    wait_for_scroll_settled(page)
    page.keyboard.press("j")
    page.get_by_role("dialog", name="Quick settings").get_by_role(
        "button", name="Latest answer"
    ).click()
    assert_latest_starts_below_header(page)
    position = page.evaluate("window.scrollY")
    with transcript.open("a") as stream:
        stream.write(record(25, "assistant", "Arrived while reading the long answer."))
    server.watches.open[-1].fire()
    expect(page.get_by_role("button", name="Jump to end,", exact=False)).to_be_visible()
    assert page.evaluate("window.scrollY") == position


@pytest.mark.parametrize("width", [1280, 390], ids=["desktop", "phone"])
@pytest.mark.parametrize("profile", ["normal", "eink"])
def test_out_of_date_banner_leaves_the_session_title_bar_visible(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path, width: int, profile: str
) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    open_transcript(page, make_server, tmp_path)
    if profile == "eink":
        # Applied by the reload below.
        page.evaluate("localStorage.setItem('jailbee.displayProfile', 'eink')")
    stale = False
    links: list[tuple[WebSocketRoute, WebSocketRoute]] = []
    hellos: list[str] = []

    def connect(route: WebSocketRoute) -> None:
        upstream = route.connect_to_server()
        links.append((route, upstream))

        def stale_auth(message: str | bytes) -> None:
            payload = json.loads(message)
            if stale and payload["type"] == "auth":
                payload["v"] = -1
            upstream.send(json.dumps(payload))

        def from_server(message: str | bytes) -> None:
            if json.loads(message)["type"] == "hello":
                hellos.append("hello")
            route.send(message)

        route.on_message(stale_auth)
        upstream.on_message(from_server)
        upstream.on_close(lambda code, reason: route.close(code=code, reason=reason))

    # Routed only now: Playwright forwards routed frames only while it is
    # called, which open_transcript's plain polling would starve.
    page.route_web_socket("**/api/ws", connect)
    page.reload()
    expect(page.get_by_role("heading", name=TITLE, exact=True)).to_be_visible()
    wait_for_browser_event(page, lambda: bool(hellos), "socket hello", seconds=10)
    assert hellos == ["hello"]
    pause_reader_follow(page)
    page.evaluate("window.scrollTo(0, 3000)")
    page.wait_for_function("window.scrollY > 2000")

    # The server is upgraded while the reader is mid-transcript; this tab just
    # reloaded for an upgrade, so it shows the banner instead of reloading.
    page.evaluate("sessionStorage.setItem('jailbee.protocolReload', String(Date.now()))")
    stale = True
    route, upstream = links[-1]
    upstream.close(code=1012, reason="restart")
    route.close(code=1012, reason="restart")
    # The composer of a non-live session shows its own field error as an
    # alert too, so the banner's alert is picked by its text.
    expect(
        page.get_by_role("alert").filter(has_text="This page is out of date; reload.")
    ).to_be_visible()

    title_bar_clear = """() => {
        const banner = document.querySelector('.outdated').getBoundingClientRect();
        const header = document.querySelector('.title-bar').getBoundingClientRect();
        return header.top >= banner.bottom - 0.5;
    }"""
    page.wait_for_function(title_bar_clear)
    expect(page.get_by_role("heading", name=TITLE, exact=True)).to_be_in_viewport()
    # The readable area now starts below banner and header together.
    page.keyboard.press("j")
    page.get_by_role("dialog", name="Quick settings").get_by_role(
        "button", name="Latest answer"
    ).click()
    assert_latest_starts_below_header(page)
    page.wait_for_function(title_bar_clear)
    if profile == "eink":
        # A page turn back moves by at most the area between header and composer.
        before = page.evaluate("window.scrollY")
        readable = page.locator(".agent-composer").evaluate(
            "el => el.getBoundingClientRect().top - "
            "document.querySelector('.title-bar').getBoundingClientRect().bottom"
        )
        page.locator(".tap-zone.back").click(position={"x": 5, "y": 150})
        page.wait_for_function("previous => window.scrollY < previous", arg=before)
        assert 0 < before - page.evaluate("window.scrollY") <= readable + 1
        page.wait_for_function(title_bar_clear)
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_function(title_bar_clear)


LONG_URL = (
    "https://signup.microsoft.com/createaccount?culture=en-us&scenario=PartnerCenter&origin=pc"
    "&ru=https%3A%2F%2Fpartner.microsoft.com%2Fen-us%2Fdashboard%2Faccount%2Fv3"
    "%2Ftenantmanagement%23developer"
)
LONG_CODE = "`" + "x_" * 80 + "`"
LONG_WORD = "Supercalifragilistic" * 12


def test_long_unbreakable_tokens_do_not_widen_the_phone_page(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    page.set_viewport_size({"width": 360, "height": 800})
    home = tmp_path / "agent-home"
    project = home / "projects" / "-work-repo"
    project.mkdir(parents=True)
    (project / f"{SESSION}.jsonl").write_text(
        record(0, "user", f"Steps:\n\n1. Open <{LONG_URL}>\n2. Run {LONG_CODE}\n")
        + record(
            1,
            "assistant",
            f"Reply {LONG_WORD}\n\n# {LONG_WORD}\n\n- item {LONG_WORD}\n\n"
            f"```\n{LONG_WORD * 3}\n```\n\n| a | b |\n|---|---|\n| {LONG_WORD * 3} | x |\n",
        )
    )
    server = make_server(agent_homes={"work": [("claude", home)]}.get, agent_chat=True)
    log_in_with_pin(page, server.url, server.pin.current)
    page.goto(f"{server.url}/#/repos/work/sessions/claude/{SESSION}")
    expect(page.locator(".entry.assistant")).to_be_visible()
    wait_until(lambda: len(server.watches.open) == 1)
    metrics = page.evaluate("""() => ({
        scroll: document.documentElement.scrollWidth,
        client: document.documentElement.clientWidth,
        bubble: document.querySelector('.entry.user').getBoundingClientRect().right,
        agent: document.querySelector('.entry.assistant').getBoundingClientRect().right,
    })""")
    assert metrics["scroll"] <= metrics["client"], metrics
    assert metrics["bubble"] <= metrics["client"], metrics
    assert metrics["agent"] <= metrics["client"], metrics


def test_content_width_setting_resizes_reading_page_and_composer(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    open_transcript(page, make_server, tmp_path)
    page.set_viewport_size({"width": 1600, "height": 800})
    page_width = "document.querySelector('.page').getBoundingClientRect().width"
    composer_width = (
        "document.querySelector('.agent-composer .composer-input').getBoundingClientRect().width"
    )

    def widths() -> tuple[float, float]:
        return page.evaluate(page_width), page.evaluate(composer_width)

    initial = widths()
    open_quick_settings(page)
    page.get_by_role("dialog", name="Quick settings").get_by_role(
        "button", name="Settings", exact=True
    ).click()
    slider = page.get_by_role("dialog", name="Settings", exact=True).get_by_role(
        "slider", name="Content width"
    )
    slider.fill("120")
    wide = widths()
    assert wide[0] > initial[0] and wide[1] > initial[1]
    slider.fill("125")
    full = widths()
    assert full[0] > wide[0] and full[1] > wide[1]
    page.reload()
    expect(page.locator(".page")).to_be_visible()
    assert page.evaluate("localStorage.getItem('jailbee.contentWidth')") == "full"


def test_horizontal_position_moves_reader_and_composer_without_resizing(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    page.set_viewport_size({"width": 1600, "height": 800})
    open_transcript(page, make_server, tmp_path)
    open_quick_settings(page)
    page.get_by_role("dialog", name="Quick settings").get_by_role(
        "button", name="Settings", exact=True
    ).click()
    dialog = page.get_by_role("dialog", name="Settings", exact=True)
    position = dialog.get_by_role("slider", name="Horizontal position")
    boxes = []
    for value in ("0", "50", "100"):
        position.fill(value)
        boxes.append(
            page.evaluate("""() => {
            const transcript = document.querySelector('.transcript').getBoundingClientRect();
            const composer = document.querySelector('.composer-input').getBoundingClientRect();
            const style = getComputedStyle(document.querySelector('.composer-input'));
            return {left: transcript.left, width: transcript.width,
                    composerLeft: composer.left + parseFloat(style.paddingLeft)};
        }""")
        )
    assert boxes[0]["left"] < boxes[1]["left"] < boxes[2]["left"]
    for box in boxes:
        assert box["width"] == pytest.approx(boxes[0]["width"], abs=1)
        assert box["left"] == pytest.approx(box["composerLeft"], abs=2)
    page.reload()
    expect(page.locator(".transcript")).to_be_visible()
    assert page.evaluate("localStorage.getItem('jailbee.contentPosition')") == "100"
    page.set_viewport_size({"width": 360, "height": 800})
    assert page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )


def test_content_width_slider_widens_transcript_prose(
    page: Page, make_server: Callable[..., E2EServer], tmp_path: Path
) -> None:
    open_transcript(page, make_server, tmp_path)
    page.set_viewport_size({"width": 1600, "height": 800})
    open_quick_settings(page)
    page.get_by_role("dialog", name="Quick settings").get_by_role(
        "button", name="Settings", exact=True
    ).click()
    slider = page.get_by_role("dialog", name="Settings", exact=True).get_by_role(
        "slider", name="Content width"
    )
    widths = []
    for value in ("50", "80", "120", "125"):
        slider.fill(value)
        box = page.evaluate("""() => {
            const prose = document.querySelector('.entry.assistant .prose').getBoundingClientRect();
            return {left: prose.left, right: prose.right, width: prose.width,
                    client: document.documentElement.clientWidth};
        }""")
        assert box["left"] >= 0 and box["right"] <= box["client"], (value, box)
        widths.append(box["width"])
    assert widths[0] < widths[1] < widths[2] < widths[3], widths
