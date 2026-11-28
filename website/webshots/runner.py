"""Run web shots against the real dashboard with an isolated seeded world."""

from __future__ import annotations

import json
import random
import shutil
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any, Protocol

from playwright.sync_api import sync_playwright
from sqlalchemy import create_engine

from jailbee.db import _ensure_schema
from jailbee.state_service.protocol import Snapshot
from jailbee.web import assets
from jailbee.web.auth import SessionStore
from tests.web_fakes import FakeClock, START
from tests_e2e.server import E2EServer
from website.shots.fixture import World
from website.webshots.fixture import WebFixture
from website.webshots.life import AmbientLife
from website.webshots.transcripts import Session, TranscriptWorld

if TYPE_CHECKING:
    from playwright.sync_api import Locator, Page


@dataclass(frozen=True)
class RunOptions:
    web: WebFixture
    output: Path
    serve: bool = False


@dataclass(frozen=True)
class RunResult:
    completed: int
    stills: list[Path]
    marks: dict[str, float]


class Recorder(Protocol):
    def ready(self, page: Page) -> None: ...
    def step(self, page: Page, kind: str) -> None: ...


class NullRecorder:
    def ready(self, page: Page) -> None:
        pass

    def step(self, page: Page, kind: str) -> None:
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


@contextmanager
def environment(world: World, options: RunOptions) -> Iterator[Environment]:
    """Own the throwaway database, server and browser for one fixture run."""
    now = world.now or START
    clock = FakeClock(now)
    initial = Snapshot(seq=1, gathered_at=now, git_enabled=False, groups=world.groups)
    names = {c.name for g in world.groups for c in g.containers}
    short_names = {c.name.removeprefix(f"{g.prefix}-") for g in world.groups for c in g.containers}
    for name in options.web.history:
        if name not in names and name not in short_names:
            raise ValueError(f"unknown web.history.{name}")
    life = AmbientLife(initial, clock=clock, spikes=options.web.history, **options.web.ambient)
    with TemporaryDirectory(prefix="jailbee-webshots-") as temporary:
        root = Path(temporary)
        engine = create_engine(f"sqlite:///{root / 'state.sqlite'}", connect_args={"check_same_thread": False})
        _ensure_schema(engine)
        static = root / "static"
        shutil.copytree(assets.default_static_dir(), static)
        # Bootstrap is same-origin and contains no token: the URL fragment supplies it.
        (static / "webshots-login.html").write_text('<!doctype html><script src="/webshots-login.js"></script>', encoding="utf-8")
        (static / "webshots-login.js").write_text('localStorage.setItem("jailbee.token", location.hash.slice(1)); localStorage.setItem("webshots.external", "1"); location.replace("/");', encoding="utf-8")
        # Serve-mode visitors also see fictional time, without changing the app source.
        (static / "webshots-clock.js").write_text(
            'const RealDate=Date; const fixed=' + json.dumps(int(now.timestamp() * 1000)) + ';'
            'const start=performance.now(); const now=()=>fixed+performance.now()-start;'
            'if(localStorage.getItem("webshots.external")) window.Date=class extends RealDate { constructor(...a){super(...(a.length?a:[now()]));} static now(){return now();} };', encoding="utf-8")
        def update_external_clock() -> None:
            (static / 'webshots-clock.js').write_text(
                'const RealDate=Date; const fixed=' + json.dumps(int(clock.now.timestamp() * 1000)) + ';'
                'const start=performance.now(); const now=()=>fixed+performance.now()-start;'
                'if(localStorage.getItem("webshots.external")) window.Date=class extends RealDate { constructor(...a){super(...(a.length?a:[now()]));} static now(){return now();} };', encoding='utf-8')
        index = static / "index.html"
        index.write_text(index.read_text(encoding="utf-8").replace("</head>", '<script src="/webshots-clock.js"></script></head>'), encoding="utf-8")
        def update_session(session: Session) -> None:
            groups = []
            found = False
            for group in life.base.groups:
                containers = []
                for container in group.containers:
                    if group.prefix == session.repo and container.name == session.container:
                        sessions = [s for s in transcripts.sessions.values() if s.container == session.container and s.repo == session.repo]
                        summaries = [transcripts.summary(s.session_id) for s in sessions]
                        if summaries:
                            first = summaries[0]
                            state = 'busy' if any(s.state == 'busy' for s in summaries) else 'idle'
                            summary = replace(first, state=state, count=len(summaries), session_ids=tuple(s.session_ids[0] for s in summaries), sessions=tuple(s.sessions[0] for s in summaries))
                            container = replace(container, agent_status=tuple(a for a in container.agent_status if a.agent != 'claude') + (summary,))
                        found = True
                    containers.append(container)
                groups.append(replace(group, containers=containers))
            if not found:
                raise ValueError(f'unknown transcript container: {session.repo}/{session.container}')
            life.push(replace(life.base, groups=groups))

        transcripts = TranscriptWorld(root / 'transcripts', now=now, on_state=update_session)
        for home in options.web.homes:
            session = transcripts.add_session(home['repo'], home['container'], home['session'], home['state'])
            if home['messages']:
                transcripts.append(session.session_id, home['messages'])
        server = E2EServer(engine, static, overrides={"clock": clock, "monotonic": clock.monotonic, "snapshot_source": life.source, "agent_chat": True, "agent_homes": transcripts.homes, "incus_factory": transcripts.incus_factory})
        transcripts.notify = lambda path: [watch.fire() for watch in server.watches.open if watch.path == path]
        patches = transcripts.patches()
        try:
            server.start()
            token = SessionStore(engine, clock).create("Web shots")
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel="chrome", headless=True)
                try:
                    context = browser.new_context(
                        viewport={"width": options.web.viewport[0], "height": options.web.viewport[1]},
                        device_scale_factor=options.web.scale, has_touch=options.web.touch,
                        storage_state={"cookies": [], "origins": [{"origin": server.url, "localStorage": [
                            {"name": "jailbee.token", "value": token},
                            {"name": "jailbee.theme", "value": options.web.theme},
                        ]}]},
                    )
                    try:
                        page = context.new_page()
                        page.clock.set_fixed_time(now)
                        yield Environment(server, page, clock, life, f"{server.url}/webshots-login.html#{token}", transcripts, update_external_clock)
                    finally:
                        context.close()
                finally:
                    browser.close()
        finally:
            server.stop()
            patches.close()
            engine.dispose()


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
            if container.name == arg["container"] or container.name == f"{group.prefix}-{arg['container']}":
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

    def wait(self, seconds: float) -> None:
        self.env.life.wait(self.env.page, seconds)
        self.elapsed += seconds

    def dispatch(self, kind: str, arg: Any) -> None:
        page = self.env.page
        if kind == "goto":
            page.goto(self.env.server.url + "/#" + arg)
            page.get_by_role("banner").wait_for()
        elif kind == "wait":
            self.wait(arg)
        elif kind == "shot":
            path = self.options.output / f"{arg}.png"
            page.screenshot(path=str(path))
            self.stills.append(path)
        elif kind == "mark":
            if arg in self.marks:
                raise ValueError(f"duplicate mark: {arg}")
            self.marks[arg] = self.elapsed
        elif kind == "set":
            self.env.life.push(_patch(self.env.life.base, arg))
        elif kind == "click":
            _locator(page, arg).click()
        elif kind == "type":
            target = _locator(page, arg["target"])
            target.click()
            rng = random.Random(arg.get("seed", 0))
            for character in arg["text"]:
                target.press_sequentially(character)
                self.wait(rng.uniform(0.045, 0.12))
        elif kind == "append":
            path = self.env.transcripts.sessions[arg['session']].transcript
            if f"/sessions/claude/{arg['session']}" in page.url:
                for _ in range(100):
                    if any(w.path == path for w in self.env.server.watches.open):
                        break
                    page.wait_for_timeout(10)
                else:
                    raise RuntimeError('transcript watch did not open')
            self.env.transcripts.append(arg['session'], arg['messages'])
        elif kind == "replay":
            self.env.transcripts.replay(arg['session'], arg['corpus'], arg['speed'], self.wait)
        elif kind == "send":
            with page.expect_response(lambda response: response.request.method == 'POST' and response.url.endswith('/messages')) as pending:
                page.get_by_role('button', name='Send message', exact=True).click()
            if not pending.value.ok:
                raise RuntimeError(f'agent send failed: {pending.value.status}')
            page.get_by_text('Waiting for transcript', exact=True).wait_for()
            self.env.transcripts.flush_deliveries()
        elif kind == "reply":
            self.env.transcripts.reply(arg['session'], arg['messages'], arg['delay'], self.wait, arg['state'])
        elif kind == "scroll":
            target = _locator(page, arg["target"])
            target.evaluate("""(el, duration) => {
                const start = performance.now(); const r = el.getBoundingClientRect();
                let parent = el.parentElement;
                while (parent && parent.scrollHeight <= parent.clientHeight) parent = parent.parentElement;
                const scroller = parent || document.scrollingElement;
                const from = scroller.scrollTop;
                const dest = from + r.top - (parent ? parent.getBoundingClientRect().top : 0);
                function tick(now) { const p = Math.min(1, (now-start)/duration); scroller.scrollTop = from + (dest-from)*(p*p*(3-2*p)); if (p < 1) requestAnimationFrame(tick); }
                requestAnimationFrame(tick);
            }""", arg["duration"] * 1000)
            self.wait(arg["duration"])
        else:
            raise ValueError(f"unsupported step: {kind}")


def run(world: World, options: RunOptions, recorder: Recorder) -> RunResult:
    """Execute steps and return outputs; serve keeps the world alive until interrupted."""
    options.output.mkdir(parents=True, exist_ok=True)
    with environment(world, options) as env:
        state = _Steps(env, options, [], {})
        recorder.ready(env.page)
        for kind, argument in options.web.steps:
            state.dispatch(kind, argument)
            recorder.step(env.page, kind)
        if options.serve:
            env.update_external_clock()
            print(env.login_url, flush=True)
            try:
                while True:
                    env.life.wait(env.page, 1)
            except KeyboardInterrupt:
                pass
        return RunResult(len(options.web.steps), state.stills, state.marks)
