"""Run web shots against the real dashboard with an isolated seeded world."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Protocol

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

if TYPE_CHECKING:
    from playwright.sync_api import Page


@dataclass(frozen=True)
class RunOptions:
    web: WebFixture
    output: Path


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


@contextmanager
def environment(world: World, options: RunOptions) -> Iterator[Environment]:
    """Own the throwaway database, server and browser for one fixture run."""
    now = world.now or START
    clock = FakeClock(now)
    with TemporaryDirectory(prefix="jailbee-webshots-") as temporary:
        engine = create_engine(
            f"sqlite:///{Path(temporary) / 'state.sqlite'}",
            connect_args={"check_same_thread": False},
        )
        _ensure_schema(engine)
        server = E2EServer(engine, assets.default_static_dir(), overrides={"clock": clock, "monotonic": clock.monotonic})
        server.push(Snapshot(seq=1, gathered_at=now, git_enabled=False, groups=world.groups))
        try:
            server.start()
            token = SessionStore(engine, clock).create("Web shots")
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel="chrome", headless=True)
                try:
                    context = browser.new_context(
                        viewport={"width": options.web.viewport[0], "height": options.web.viewport[1]},
                        device_scale_factor=options.web.scale,
                        storage_state={"cookies": [], "origins": [{"origin": server.url, "localStorage": [
                            {"name": "jailbee.token", "value": token},
                            {"name": "jailbee.theme", "value": options.web.theme},
                        ]}]},
                    )
                    try:
                        page = context.new_page()
                        page.clock.set_fixed_time(now)
                        yield Environment(server, page, clock)
                    finally:
                        context.close()
                finally:
                    browser.close()
        finally:
            server.stop()
            engine.dispose()


def run(world: World, options: RunOptions, recorder: Recorder) -> RunResult:
    """Execute the initial still-producing steps and return their outputs."""
    options.output.mkdir(parents=True, exist_ok=True)
    stills: list[Path] = []
    completed = 0
    with environment(world, options) as env:
        recorder.ready(env.page)
        for kind, argument in options.web.steps:
            if kind == "goto":
                env.page.goto(env.server.url + "/#" + argument)
                env.page.get_by_role("banner").wait_for()
            elif kind == "wait":
                env.clock.advance(timedelta(seconds=argument))
                env.page.clock.set_fixed_time(env.clock.now)
                env.page.wait_for_timeout(argument * 1000)
            elif kind == "shot":
                path = options.output / f"{argument}.png"
                env.page.screenshot(path=str(path))
                stills.append(path)
            else:
                raise ValueError(f"unsupported step: {kind}")
            completed += 1
            recorder.step(env.page, kind)
    return RunResult(completed, stills, {})
