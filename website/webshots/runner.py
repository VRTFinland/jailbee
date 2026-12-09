"""Run web shots against the real dashboard with an isolated seeded world."""

from __future__ import annotations

import json
import random
import re
import shutil
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any, Protocol

from sqlalchemy import create_engine

from jailbee.db import _ensure_schema
from jailbee.state_service.protocol import Snapshot
from jailbee.web import assets
from jailbee.web.auth import SessionStore
from tests.web_fakes import START, FakeClock
from tests_e2e.server import E2EServer
from website.shots.fixture import World
from website.webshots.clock import FrameClock
from website.webshots.cursor import Cursor
from website.webshots.fixture import WebFixture
from website.webshots.life import AmbientLife
from website.webshots.recording import FrameRecorder
from website.webshots.transcripts import Session, TranscriptWorld

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Locator, Page


@dataclass(frozen=True)
class RunOptions:
    web: WebFixture
    output: Path
    serve: bool = False
    browser: Browser | None = None


@dataclass(frozen=True)
class RunResult:
    completed: int
    stills: list[Path]
    marks: dict[str, float]


class Recorder(Protocol):
    def ready(self, page: Page) -> None: ...
    def step(self, page: Page, kind: str) -> None: ...
    def start(self, logical_time: float) -> None: ...
    def mark(self, name: str, logical_time: float) -> float: ...
    def stop(self, logical_time: float) -> dict[str, float]: ...
    def close(self) -> None: ...


class NullRecorder:
    _start_time: float = 0.0

    def ready(self, page: Page) -> None:
        pass

    def step(self, page: Page, kind: str) -> None:
        pass

    def start(self, logical_time: float) -> None:
        self._start_time = logical_time

    def mark(self, name: str, logical_time: float) -> float:
        return logical_time - self._start_time

    def stop(self, logical_time: float) -> dict[str, float]:
        return {}

    def close(self) -> None:
        pass


@dataclass
class Environment:
    server: E2EServer
    page: Page
    clock: FakeClock
    life: AmbientLife
    login_url: str
    transcripts: TranscriptWorld
    update_external_clock: Callable[[], None]


def _prepare_index(index: Path) -> None:
    content = index.read_text(encoding="utf-8").replace(
        "</head>", '<script src="/webshots-clock.js"></script></head>'
    )
    index.write_text(content, encoding="utf-8")
    identifier = assets.build_id(index.parent)
    if identifier is not None:
        content = re.sub(
            r'(<meta name="jailbee-build" content=")[0-9a-f]{64}("\s*/?>)',
            lambda match: match.group(1) + identifier + match.group(2),
            content,
        )
        index.write_text(content, encoding="utf-8")


@contextmanager
def environment(
    world: World, options: RunOptions, *, frame_stepped: bool = False
) -> Iterator[Environment]:
    """Own the throwaway database, server and browser for one fixture run."""
    built = assets.default_static_dir()
    if not assets.frontend_built(built):
        raise ValueError(f"browser app is not built ({built}); run make web first")
    now = world.now or START
    clock = FakeClock(now)
    initial = Snapshot(seq=1, gathered_at=now, git_enabled=False, groups=world.groups)
    names = {c.name for g in world.groups for c in g.containers}
    short_names = {c.name.removeprefix(f"{g.prefix}-") for g in world.groups for c in g.containers}
    for name in options.web.history:
        if name not in names and name not in short_names:
            raise ValueError(f"unknown web.history.{name}")
    spikes = {}
    for name, hint in options.web.history.items():
        matches = [
            c.name
            for g in world.groups
            for c in g.containers
            if c.name == name or c.name.removeprefix(f"{g.prefix}-") == name
        ]
        if len(matches) != 1 or matches[0] in spikes:
            raise ValueError(f"ambiguous web.history.{name}")
        spikes[matches[0]] = hint
    life = AmbientLife(initial, clock=clock, spikes=spikes, **options.web.ambient)
    with TemporaryDirectory(prefix="jailbee-webshots-") as temporary:
        root = Path(temporary)
        engine = create_engine(
            f"sqlite:///{root / 'state.sqlite'}", connect_args={"check_same_thread": False}
        )
        _ensure_schema(engine)
        static = root / "static"
        shutil.copytree(built, static)
        # Login and clock scripts rely on CSP script-src 'self', not inline-script access.
        # Bootstrap contains no token: the URL fragment supplies it.
        (static / "webshots-login.html").write_text(
            '<!doctype html><script src="/webshots-login.js"></script>', encoding="utf-8"
        )
        (static / "webshots-login.js").write_text(
            'localStorage.setItem("jailbee.token", location.hash.slice(1)); '
            'localStorage.setItem("webshots.external", "1"); location.replace("/");',
            encoding="utf-8",
        )
        # Serve-mode visitors also see fictional time, without changing the app source.
        (static / "webshots-clock.js").write_text(
            "const RealDate=Date; const fixed=" + json.dumps(int(now.timestamp() * 1000)) + ";"
            "const start=performance.now(); const now=()=>fixed+performance.now()-start;"
            'if(localStorage.getItem("webshots.external")) window.Date=class extends RealDate { '
            "constructor(...a){super(...(a.length?a:[now()]));} static now(){return now();} };",
            encoding="utf-8",
        )

        def update_external_clock() -> None:
            (static / "webshots-clock.js").write_text(
                "const RealDate=Date; const fixed="
                + json.dumps(int(clock.now.timestamp() * 1000))
                + ";"
                "const start=performance.now(); const now=()=>fixed+performance.now()-start;"
                'if(localStorage.getItem("webshots.external")) '
                "window.Date=class extends RealDate { "
                "constructor(...a){super(...(a.length?a:[now()]));} static now(){return now();} };",
                encoding="utf-8",
            )

        _prepare_index(static / "index.html")

        def update_session(session: Session) -> None:
            groups = []
            found = False
            for group in life.base.groups:
                containers = []
                for container in group.containers:
                    if group.prefix == session.repo and container.name == session.container:
                        sessions = [
                            s
                            for s in transcripts.sessions.values()
                            if s.container == session.container and s.repo == session.repo
                        ]
                        summaries = [transcripts.summary(s.session_id) for s in sessions]
                        if summaries:
                            first = summaries[0]
                            state = "busy" if any(s.state == "busy" for s in summaries) else "idle"
                            summary = replace(
                                first,
                                state=state,
                                count=len(summaries),
                                session_ids=tuple(s.session_ids[0] for s in summaries),
                                sessions=tuple(s.sessions[0] for s in summaries),
                            )
                            container = replace(
                                container,
                                agent_status=(
                                    *tuple(
                                        a for a in container.agent_status if a.agent != "claude"
                                    ),
                                    summary,
                                ),
                            )
                        found = True
                    containers.append(container)
                groups.append(replace(group, containers=containers))
            if not found:
                raise ValueError(
                    f"unknown transcript container: {session.repo}/{session.container}"
                )
            life.push(replace(life.base, groups=groups))

        transcripts = TranscriptWorld(root / "transcripts", now=now, on_state=update_session)
        for home in options.web.homes:
            session = transcripts.add_session(
                home["repo"], home["container"], home["session"], home["state"]
            )
            if home["messages"]:
                transcripts.append(session.session_id, home["messages"])
        server = E2EServer(
            engine,
            static,
            overrides={
                "clock": clock,
                "monotonic": clock.monotonic,
                "snapshot_source": life.source,
                "agent_chat": True,
                "agent_homes": transcripts.homes,
                "incus_factory": transcripts.incus_factory,
                # Source pushes and transcript file watches drive recording updates;
                # wall-clock polling must not add untagged messages between frames.
                "front_page_refresh_seconds": None if frame_stepped else 10.0,
                "chat_poll_seconds": None if frame_stepped else 2.0,
            },
        )

        def notify_transcript(path: Path) -> None:
            for watch in server.watches.open:
                if watch.path == path:
                    watch.fire()

        transcripts.notify = notify_transcript
        patches = transcripts.patches()
        try:
            server.start()
            token = SessionStore(engine, clock).create("Web shots")
            with ExitStack() as stack:
                browser = options.browser
                if browser is None:
                    from playwright.sync_api import sync_playwright

                    playwright = stack.enter_context(sync_playwright())
                    browser = playwright.chromium.launch(channel="chrome", headless=True)
                    stack.callback(browser.close)
                context = browser.new_context(
                    viewport={
                        "width": options.web.viewport[0],
                        "height": options.web.viewport[1],
                    },
                    device_scale_factor=options.web.scale,
                    has_touch=options.web.touch,
                    storage_state={
                        "cookies": [],
                        "origins": [
                            {
                                "origin": server.url,
                                "localStorage": [
                                    {"name": "jailbee.token", "value": token},
                                    {"name": "jailbee.theme", "value": options.web.theme},
                                ],
                            }
                        ],
                    },
                )
                try:
                    page = context.new_page()
                    if not frame_stepped:
                        page.clock.set_fixed_time(now)
                    yield Environment(
                        server,
                        page,
                        clock,
                        life,
                        f"{server.url}/webshots-login.html#{token}",
                        transcripts,
                        update_external_clock,
                    )
                finally:
                    context.close()
        finally:
            server.stop()
            patches.close()
            engine.dispose()


def _expect_actionable(target: Locator, *, visible: bool = True) -> None:
    from playwright.sync_api import expect

    if visible:
        expect(target).to_be_visible()
    expect(target).to_be_enabled()


def _locator(page: Page, target: dict[str, str]) -> Locator:
    if "role" in target:
        return page.get_by_role(target["role"], name=target["name"], exact=True)  # type: ignore[arg-type]  # roles are fixture strings
    if "text" in target:
        return page.get_by_text(target["text"], exact=True)
    return page.locator(target["css"])


def _patch(snapshot: Snapshot, arg: dict[str, Any]) -> Snapshot:
    groups = []
    found = False
    for group in snapshot.groups:
        containers = []
        for container in group.containers:
            if (
                container.name == arg["container"]
                or container.name == f"{group.prefix}-{arg['container']}"
            ):
                if "agent" in arg:
                    agents = []
                    for agent in container.agent_status:
                        if agent.agent == arg["agent"]:
                            agent = replace(agent, **arg["patch"])
                            found = True
                        agents.append(agent)
                    container = replace(container, agent_status=tuple(agents))
                else:
                    container = replace(container, **arg["patch"])
                    found = True
            containers.append(container)
        groups.append(replace(group, containers=containers))
    if not found:
        raise ValueError(f"set target not found: {arg}")
    return replace(snapshot, groups=groups)


@dataclass
class _Steps:
    env: Environment
    options: RunOptions
    stills: list[Path]
    marks: dict[str, float]
    elapsed: float = 0.0
    cursor: Cursor | None = None
    visible: bool = True
    recorder: FrameRecorder | None = None
    frame_clock: FrameClock | None = None

    def settle(self) -> None:
        if self.frame_clock:
            assert self.env.life.source.initial is not None
            seq = (
                self.env.life.source.initial.seq
                if self.env.page.url.startswith(self.env.server.url)
                else -1
            )
            self.frame_clock.settle(seq)

    def advance(self, seconds: float) -> None:
        if self.frame_clock:
            self.frame_clock.advance(seconds, callbacks=False)
            self.env.life.wait(self.env.page, seconds, sleep=False, browser_clock=False)
            self.settle()
            self.frame_clock.callbacks()
            self.settle()
        else:
            self.env.life.wait(self.env.page, seconds)
        self.elapsed += seconds

    def wait(self, seconds: float) -> None:
        if self.recorder is None:
            self.advance(seconds)
            return
        end = self.elapsed + seconds
        while self.recorder.next_frame < end - 1e-9:
            delta = self.recorder.next_frame - self.elapsed
            if delta > 1e-9:
                self.advance(delta)
            self.settle()
            self.recorder.capture()
        if end > self.elapsed:
            self.advance(end - self.elapsed)

    def dispatch(self, kind: str, arg: Any) -> None:
        page = self.env.page
        session_id = arg.get("session") if isinstance(arg, dict) else None
        viewing_session = session_id is not None and f"/sessions/claude/{session_id}" in page.url
        entries = page.locator("section.entry.user, section.entry.assistant")
        previous_entries = 0
        if viewing_session and kind in ("append", "reply"):
            page.locator("article.transcript").wait_for(state="attached")
            previous_entries = entries.count()
        if kind == "goto":
            if self.frame_clock:
                self.frame_clock.navigating()
            page.goto(self.env.server.url + "/#" + arg)
            page.get_by_role("banner").wait_for()
            if self.frame_clock:
                self.frame_clock.navigated()
                self.settle()
        elif kind == "wait":
            self.wait(arg)
        elif kind == "shot":
            path = self.options.output / f"{arg}.png"
            if self.cursor:
                with self.cursor.hidden():
                    page.screenshot(path=str(path))
            else:
                page.screenshot(path=str(path))
            self.stills.append(path)
        elif kind == "mark":
            if arg in self.marks:
                raise ValueError(f"duplicate mark: {arg}")
            self.marks[arg] = self.elapsed
        elif kind == "set":
            self.env.life.push(_patch(self.env.life.base, arg))
        elif kind == "click":
            target = _locator(page, arg)
            if self.cursor:
                self.cursor.before_target(target, "click", self.visible)
            _expect_actionable(target)
            target.click(force=self.frame_clock is not None)
        elif kind == "type":
            target = _locator(page, arg["target"])
            if self.cursor:
                self.cursor.before_target(target, "type", self.visible)
            _expect_actionable(target)
            target.click(force=self.frame_clock is not None)
            rng = random.Random(arg.get("seed", 0))
            for character in arg["text"]:
                target.press_sequentially(character)
                self.wait(rng.uniform(0.045, 0.12))
        elif kind == "append":
            path = self.env.transcripts.sessions[arg["session"]].transcript
            if f"/sessions/claude/{arg['session']}" in page.url:
                for _ in range(100):
                    if any(w.path == path for w in self.env.server.watches.open):
                        break
                    page.wait_for_timeout(10)
                else:
                    raise RuntimeError("transcript watch did not open")
            self.env.transcripts.append(arg["session"], arg["messages"])
            if viewing_session:
                entries.nth(previous_entries + len(arg["messages"]) - 1).wait_for(state="attached")
        elif kind == "replay":

            def delivered() -> None:
                if self.frame_clock:
                    session = self.env.transcripts.sessions[arg["session"]]
                    self.frame_clock.expect_transcript(
                        session.repo, session.session_id, session.transcript.stat().st_size
                    )
                    self.settle()

            self.env.transcripts.replay(
                arg["session"], arg["corpus"], arg["speed"], self.wait, delivered
            )
        elif kind == "send":
            panel = page.get_by_role("complementary", name="Answer questions")
            target = panel.get_by_role("button", name="Send (Enter)", exact=True)
            if target.is_visible():
                if self.cursor:
                    self.cursor.before_target(target, "click", self.visible)
                _expect_actionable(target, visible=False)
                target.click(force=self.frame_clock is not None)
                target = panel.get_by_role("button", name="Press Enter again to send", exact=True)
            else:
                target = page.get_by_role("button", name="Send message", exact=True)
            if self.cursor:
                self.cursor.before_target(target, "click", self.visible)
            entries = page.locator("section.entry.user, section.entry.assistant")
            # Send has no session argument; derive the visible reader from its
            # route so the step also waits for the transcript echo, not just HTTP.
            viewing_session = "/sessions/" in page.url
            previous_entries = entries.count() if viewing_session else 0
            with page.expect_response(
                lambda response: (
                    response.request.method == "POST" and response.url.endswith("/messages")
                )
            ) as pending:
                _expect_actionable(target)
                target.click(force=self.frame_clock is not None)
            if not pending.value.ok:
                raise RuntimeError(f"agent send failed: {pending.value.status}")
            self.env.transcripts.flush_deliveries()
            if viewing_session:
                entries.nth(previous_entries).wait_for(state="attached")
        elif kind == "reply":
            self.env.transcripts.reply(
                arg["session"], arg["messages"], arg["delay"], self.wait, arg["state"]
            )
            if viewing_session:
                entries.nth(previous_entries + len(arg["messages"]) - 1).wait_for(state="attached")
        elif kind == "scroll":
            target = _locator(page, arg["target"])
            target.evaluate(
                """(el, duration) => {
                const start = performance.now(); const r = el.getBoundingClientRect();
                let parent = el.parentElement;
                while (parent && parent.scrollHeight <= parent.clientHeight)
                    parent = parent.parentElement;
                const scroller = parent || document.scrollingElement;
                const from = scroller.scrollTop;
                const dest = from + r.top - (parent ? parent.getBoundingClientRect().top : 0);
                function tick(now) {
                    const p = Math.min(1, (now-start)/duration);
                    scroller.scrollTop = from + (dest-from)*(p*p*(3-2*p));
                    if (p < 1) requestAnimationFrame(tick);
                }
                requestAnimationFrame(tick);
            }""",
                arg["duration"] * 1000,
            )
            self.wait(arg["duration"])
        else:
            raise ValueError(f"unsupported step: {kind}")


def run(world: World, options: RunOptions, recorder: Recorder) -> RunResult:
    """Execute steps and return outputs; serve keeps the world alive until interrupted."""
    recording_steps = [
        kind for kind, _ in options.web.steps if kind in ("record_start", "record_stop")
    ]
    if recording_steps not in ([], ["record_start", "record_stop"]):
        raise ValueError("recording requires exactly one paired record_start and record_stop")
    options.output.mkdir(parents=True, exist_ok=True)
    with environment(world, options, frame_stepped=isinstance(recorder, FrameRecorder)) as env:
        state = _Steps(env, options, [], {})
        active = False
        started = False
        finished = False
        seen_marks: set[str] = set()
        try:
            recorder.ready(env.page)
            if isinstance(recorder, FrameRecorder):
                state.frame_clock = FrameClock(env.page, env.clock.now.timestamp() * 1000)
            if recording_steps and not isinstance(recorder, NullRecorder):
                state.cursor = Cursor(
                    wait=lambda ms: state.wait(ms / 1000),
                )
                state.cursor.ready(env.page)
            for index, (kind, argument) in enumerate(options.web.steps):
                state.visible = options.web.cursor[index] if options.web.cursor else True
                if state.cursor and not state.visible:
                    state.cursor.hide()
                if kind == "record_start":
                    if started:
                        raise ValueError("only one recording span is allowed")
                    recorder.start(state.elapsed)
                    state.recorder = recorder if isinstance(recorder, FrameRecorder) else None
                    started = active = True
                elif kind == "record_stop":
                    if not active:
                        raise ValueError("record_stop without record_start")
                    logical_end = state.elapsed
                    if isinstance(recorder, FrameRecorder) and recorder.needs_endpoint:
                        delta = recorder.next_frame - state.elapsed
                        if delta > 1e-9:
                            state.advance(delta)
                        state.settle()
                    recorder.stop(logical_end)
                    state.recorder = None
                    active = False
                    finished = True
                elif kind == "mark":
                    if argument in seen_marks:
                        raise ValueError(f"duplicate mark: {argument}")
                    seen_marks.add(argument)
                    if active:
                        state.marks[argument] = recorder.mark(argument, state.elapsed)
                    elif not recording_steps:
                        state.marks[argument] = state.elapsed
                else:
                    state.dispatch(kind, argument)
                state.settle()
                recorder.step(env.page, kind)
            if started and not finished:
                raise ValueError("record_start without record_stop")
            if options.serve:
                env.update_external_clock()
                print(env.login_url, flush=True)
                try:
                    while True:
                        env.life.wait(env.page, 1)
                except KeyboardInterrupt:
                    pass
            return RunResult(len(options.web.steps), state.stills, state.marks)
        finally:
            try:
                recorder.close()
            finally:
                if state.frame_clock:
                    # Context teardown owns the page; restoring it is best effort.
                    with suppress(Exception):
                        state.frame_clock.close()
