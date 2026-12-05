"""The recording clock waits for server work without spending scene time."""

import asyncio
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from playwright.sync_api import Browser, Error, Page

from jailbee.web.protocol import PROTOCOL_VERSION
from jailbee.web.routes.ws_routes import _Outbox
from tests_e2e.browser_errors import BrowserErrors
from website.shots.fixture import load_world
from website.webshots.clock import FrameClock
from website.webshots.fixture import parse_web
from website.webshots.recording import FrameRecorder
from website.webshots.runner import RunOptions, run


@pytest.mark.parametrize("reply", ["card_settings", "container_details_error", "action_menus"])
def test_ready_waits_for_delayed_server_replies(
    tmp_path: Path, browser: Browser, monkeypatch: pytest.MonkeyPatch, reply: str
) -> None:
    delivered = threading.Event()
    deliveries = 0
    send = _Outbox.send

    async def delayed(self: Any, message: Any, *, exclude_none: bool = False) -> None:
        nonlocal deliveries
        if message.type == reply:
            if reply == "container_details_error" and message.request_id == "superseded":
                await asyncio.sleep(1)
            await asyncio.sleep(0.3)
        await send(self, message, exclude_none=exclude_none)
        if message.type == reply:
            deliveries += 1
            delivered.set()

    monkeypatch.setattr(_Outbox, "send", delayed)
    fixture = Path("website/shots/fixtures/web-home.yaml")
    web = replace(
        parse_web(yaml.safe_load(fixture.read_text())["web"]),
        viewport=(320, 200),
        scale=1,
        cursor=[],
        steps=[
            ("goto", "/"),
            ("record_start", None),
            ("mark", "ready"),
            ("wait", 0.1),
            ("record_stop", None),
        ],
    )

    class Observe(FrameRecorder):
        def step(self, page: Page, kind: str) -> None:
            if kind == "goto" and reply in {"card_settings", "action_menus"}:
                assert delivered.is_set(), f"ready returned before {reply}"
                if reply == "action_menus":
                    assert deliveries == 1
                    assert page.evaluate("__webshotsClock.ready(1)") is True
            if kind == "record_start" and reply == "container_details_error":
                page.evaluate(
                    """version => {
                    const socket = new WebSocket(location.origin.replace('http', 'ws') + '/api/ws');
                    socket.onopen = () => socket.send(JSON.stringify({type:'auth', v:version,
                        token:localStorage.getItem('jailbee.token')}));
                    socket.onmessage = event => {
                        const m = JSON.parse(event.data);
                        if (m.type === 'hello') {
                            socket.send(JSON.stringify({type:'container_details', v:m.v,
                                request_id:'superseded', name:'missing'}));
                            socket.send(JSON.stringify({type:'container_details', v:m.v,
                                request_id:'probe', name:'missing'}));
                        }
                    };
                    window.replySocket = socket;
                }""",
                    PROTOCOL_VERSION,
                )
                page.wait_for_function("replySocket.readyState === WebSocket.OPEN", polling=10)
            if kind == "mark":
                assert delivered.is_set(), "ready returned before details error"

    run(
        load_world(fixture),
        RunOptions(web, tmp_path, browser=browser),
        Observe(tmp_path / "clip.mp4", fps=10),
    )


def test_closed_socket_cannot_satisfy_snapshot_readiness(tmp_path: Path, browser: Browser) -> None:
    fixture = Path("website/shots/fixtures/web-home.yaml")
    web = replace(
        parse_web(yaml.safe_load(fixture.read_text())["web"]),
        viewport=(320, 200),
        scale=1,
        cursor=[],
        steps=[("goto", "/"), ("record_start", None), ("wait", 0.1), ("record_stop", None)],
    )

    class Observe(FrameRecorder):
        def ready(self, page: Page) -> None:
            super().ready(page)
            page.add_init_script("""(() => {
                const Socket = WebSocket;
                window.WebSocket = class extends Socket {
                    constructor(...args) {super(...args); window.activeSocket = this;}
                };
            })()""")

        def step(self, page: Page, kind: str) -> None:
            if kind == "record_start":
                page.evaluate("activeSocket.close()")
                page.wait_for_function("activeSocket.readyState === WebSocket.CLOSED", polling=10)
                assert page.evaluate("__webshotsClock.ready(1)") is False

    # No further frame is allowed to use the closed connection's cached sequence.
    with pytest.raises(RuntimeError, match="I/O did not settle"):
        run(
            load_world(fixture),
            RunOptions(web, tmp_path, browser=browser),
            Observe(tmp_path / "clip.mp4", fps=10),
        )


def test_replay_waits_for_every_delayed_append(
    tmp_path: Path, browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from website.webshots import transcripts

    corpus = tmp_path / "corpus"
    project = corpus / "projects" / "-work-toy"
    project.mkdir(parents=True)
    (corpus / "corpus.json").write_text(
        json.dumps({"sessions": [{"name": "probe", "session_id": "probe"}]})
    )
    (project / "probe.jsonl").write_text(
        "\n".join(
            json.dumps(
                {
                    "type": "assistant",
                    "timestamp": f"2026-11-22T12:00:0{i}Z",
                    "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
                }
            )
            for i, text in enumerate(["First replay row", "Final replay row"])
        )
        + "\n"
    )
    monkeypatch.setattr(transcripts, "CORPUS", corpus)
    send = _Outbox.send

    async def delayed(self: Any, message: Any, *, exclude_none: bool = False) -> None:
        if message.type == "append":
            await asyncio.sleep(0.2)
        await send(self, message, exclude_none=exclude_none)

    monkeypatch.setattr(_Outbox, "send", delayed)
    fixture = Path("website/shots/fixtures/web-agent-tracer.yaml")
    web = parse_web(yaml.safe_load(fixture.read_text())["web"])
    web = replace(
        web,
        viewport=(320, 200),
        scale=1,
        cursor=[],
        steps=[
            web.steps[0],
            ("record_start", None),
            ("replay", {"session": web.homes[0]["session"], "corpus": "probe", "speed": 10}),
            ("mark", "replayed"),
            ("record_stop", None),
        ],
    )

    class Observe(FrameRecorder):
        def step(self, page: Page, kind: str) -> None:
            if kind == "mark":
                assert page.get_by_text("Final replay row", exact=True).count() == 1

    run(
        load_world(fixture),
        RunOptions(web, tmp_path / "out", browser=browser),
        Observe(tmp_path / "out" / "clip.mp4", fps=10),
    )


def test_frame_callbacks_observe_delayed_server_state_at_frame_time(
    tmp_path: Path, browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    send = _Outbox.send

    async def delayed(self: Any, message: Any, *, exclude_none: bool = False) -> None:
        if message.type == "front_page":
            await asyncio.sleep(0.15)
        await send(self, message, exclude_none=exclude_none)

    monkeypatch.setattr(_Outbox, "send", delayed)
    fixture = Path("website/shots/fixtures/web-home.yaml")
    web = replace(
        parse_web(yaml.safe_load(fixture.read_text())["web"]),
        viewport=(320, 200),
        scale=1,
        cursor=[],
        ambient={"enabled": True, "interval": 0.1},
        steps=[
            ("goto", "/"),
            ("record_start", None),
            ("wait", 0.2),
            ("mark", "observed"),
            ("record_stop", None),
        ],
    )

    class Observe(FrameRecorder):
        def ready(self, page: Page) -> None:
            super().ready(page)
            page.add_init_script("""(() => {
                const Socket = WebSocket;
                window.WebSocket = class extends Socket {
                    constructor(...args) {super(...args); this.addEventListener('message', e => {
                        const m = JSON.parse(e.data);
                        if (m.type === 'front_page') window.lastSeq = m.view.seq;
                    });}
                };
            })()""")

        def step(self, page: Page, kind: str) -> None:
            if kind == "record_start":
                page.evaluate("""() => {window.seen = []; window.startSeq = lastSeq;
                    setInterval(() => seen.push([performance.now(), lastSeq-startSeq]), 100);
                }""")
            if kind == "mark":
                assert page.evaluate("seen") == [[100, 1], [200, 2]]

    run(
        load_world(fixture),
        RunOptions(web, tmp_path, browser=browser),
        Observe(tmp_path / "clip.mp4", fps=10),
    )


def test_readiness_waits_for_delayed_chat_availability(
    tmp_path: Path, browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.web import chat

    availability = chat.availability
    checked = threading.Event()

    def delayed(*args: Any) -> Any:
        time.sleep(3)
        result = availability(*args)
        checked.set()
        return result

    monkeypatch.setattr(chat, "availability", delayed)
    send = _Outbox.send

    async def observe(self: Any, message: Any, *, exclude_none: bool = False) -> None:
        if message.type == "append" and message.chat is not None:
            if message.chat.code == "checking":
                checked.clear()
            else:
                checked.set()
        await send(self, message, exclude_none=exclude_none)

    monkeypatch.setattr(_Outbox, "send", observe)
    fixture = Path("website/shots/fixtures/web-agent-tracer.yaml")
    web = parse_web(yaml.safe_load(fixture.read_text())["web"])
    web = replace(
        web,
        viewport=(320, 200),
        scale=1,
        cursor=[],
        steps=[web.steps[0], ("record_start", None), ("mark", "ready"), ("record_stop", None)],
    )

    class Observe(FrameRecorder):
        def step(self, page: Page, kind: str) -> None:
            if kind == "mark":
                assert checked.is_set(), "chat availability is still checking"

    run(
        load_world(fixture),
        RunOptions(web, tmp_path, browser=browser),
        Observe(tmp_path / "clip.mp4", fps=10),
    )


def test_reload_restores_logical_time_before_application_boot(
    tmp_path: Path, browser: Browser
) -> None:
    fixture = Path("website/shots/fixtures/web-home.yaml")
    web = replace(
        parse_web(yaml.safe_load(fixture.read_text())["web"]),
        viewport=(320, 200),
        scale=1,
        cursor=[],
        steps=[
            ("wait", 0.1),
            ("goto", "/"),
            ("record_start", None),
            ("wait", 0.2),
            ("mark", "reload"),
            ("record_stop", None),
        ],
    )

    class Observe(FrameRecorder):
        def ready(self, page: Page) -> None:
            super().ready(page)
            page.add_init_script(
                "document.addEventListener('DOMContentLoaded', "
                "() => {window.bootTime = performance.now()})"
            )

        def step(self, page: Page, kind: str) -> None:
            if kind == "goto":
                assert page.evaluate("bootTime") == pytest.approx(100)
            if kind == "mark":
                page.reload()
                page.get_by_role("banner").wait_for()
                assert page.evaluate("bootTime") == pytest.approx(300)

    run(
        load_world(fixture),
        RunOptions(web, tmp_path, browser=browser),
        Observe(tmp_path / "clip.mp4", fps=10),
    )


def test_failed_capture_keeps_original_error_when_clock_close_fails(
    tmp_path: Path, browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    close = FrameClock.close

    def broken_close(self: FrameClock) -> None:
        close(self)
        raise RuntimeError("secondary close failure")

    monkeypatch.setattr(FrameClock, "close", broken_close)
    fixture = Path("website/shots/fixtures/web-home.yaml")
    web = replace(
        parse_web(yaml.safe_load(fixture.read_text())["web"]),
        viewport=(320, 200),
        scale=1,
        cursor=[],
        steps=[("goto", "/"), ("record_start", None), ("wait", 0.1), ("record_stop", None)],
    )

    class Failure(FrameRecorder):
        def capture(self) -> None:
            raise RuntimeError("original capture failure")

    with pytest.raises(RuntimeError, match="original capture failure"):
        run(
            load_world(fixture),
            RunOptions(web, tmp_path, browser=browser),
            Failure(tmp_path / "clip.mp4", fps=10),
        )
    assert browser.contexts == []


def test_clock_waits_for_coalesced_menu_reply(browser: Browser) -> None:
    page = browser.new_page()
    try:
        page.evaluate("""() => {
            window.WebSocket = class extends EventTarget { send() {} };
        }""")
        clock = FrameClock(page, 1000)
        page.evaluate("""() => {
            window.menuSocket = new WebSocket();
            menuSocket.dispatchEvent(new MessageEvent('message', {
                data: JSON.stringify({type: 'hello'})
            }));
            for (let i = 0; i < 2; i++) menuSocket.send(JSON.stringify({
                type: 'get_action_menus', context_container: null
            }));
        }""")
        assert page.evaluate("__webshotsClock.ready(-1)") is False
        page.evaluate("""() => menuSocket.dispatchEvent(new MessageEvent('message', {
            data: JSON.stringify({type: 'action_menus'})
        }))""")
        assert page.evaluate("__webshotsClock.ready(-1)") is True
    finally:
        clock.close()
        page.close()


def test_clock_can_settle_before_dashboard_navigation(browser: Browser) -> None:
    page = browser.new_page()
    try:
        clock = FrameClock(page, 1000)
        clock.advance(0.1)
        clock.settle(-1)
        assert page.evaluate("performance.now()") == 100
    finally:
        clock.close()
        page.close()


@pytest.mark.parametrize("stuck", ["animation", "render"])
def test_stuck_animation_or_native_frame_fails_within_deadline(
    browser: Browser, stuck: str
) -> None:
    page = browser.new_page()
    try:
        if stuck == "render":
            page.evaluate("window.requestAnimationFrame = () => 0")
        clock = FrameClock(page, 1000)
        if stuck == "animation":
            page.evaluate("""() => {document.getAnimations = () => [{
                pause() {}, ready: new Promise(() => {})}];}""")
        start = time.monotonic()
        with pytest.raises(Error, match="did not settle"):
            clock.settle(-1)
        assert time.monotonic() - start < 3
    finally:
        clock.close()
        page.close()


def test_date_function_and_throwing_callbacks_keep_browser_semantics(
    browser: Browser, browser_errors: BrowserErrors
) -> None:
    browser_errors.expect("console", "timer probe")
    browser_errors.expect("console", "raf probe")
    page = browser.new_page()
    try:
        clock = FrameClock(page, 1000)
        page.evaluate("""() => {
            window.calls = [];
            setTimeout(() => {throw new Error('timer probe')}, 0);
            setTimeout(() => calls.push('timer'), 0);
            requestAnimationFrame(() => {throw new Error('raf probe')});
            requestAnimationFrame(() => calls.push('raf'));
        }""")
        clock.advance(0.1)
        assert page.evaluate("calls") == ["timer", "raf"]
        assert page.evaluate("Date()") == page.evaluate("new Date().toString()")
        assert page.evaluate("new Date() instanceof Date")
    finally:
        clock.close()
        page.close()
