"""Pilot harness for the Textual dashboard: one call per scripted session.

`drive()` starts a real `DashboardApp` headless against a `FakeStateClient`,
applies ``steps`` one by one, and records the session's view after each — the
same indexing the old `render` call list had (state before the first key,
then after every key that did not quit).
"""

from __future__ import annotations

import asyncio
import itertools
import subprocess
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from rich.style import Style
from textual import _wait as textual_wait
from textual import events
from textual.app import App, ComposeResult
from textual.pilot import Pilot
from textual.widget import Widget

from jailbee.dashboard import model as dmodel
from jailbee.dashboard import runner as drunner
from jailbee.dashboard.commands import Transport
from jailbee.dashboard.hit import Hit
from jailbee.dashboard.jobs import JobResult, JobRunner
from jailbee.dashboard.runner import RunResult
from jailbee.dashboard.settings import CURSOR_STYLE
from jailbee.dashboard.tui import app as tapp
from jailbee.dashboard.tui import menu_state as tmenu
from jailbee.dashboard.tui import session as tsession
from jailbee.dashboard.tui.frame import DashboardView
from jailbee.dashboard.tui.overlay import NativeState
from jailbee.db.view_prefs import ViewState
from jailbee.global_config import DashboardConfig, GlobalConfig
from jailbee.state_service.protocol import (
    ActionEntry,
    ActionQuestion,
    ActionQuestionResolved,
    RunAction,
    Snapshot,
)
from tests.conftest import memory_engine
from tests.load_env import scaled

_MAX_PADDING = 5  # trailing Ctrl-Cs before a run that will not quit fails
_MAX_CALLBACK_PAUSES = 50  # pauses after a key or callable step before the run moves on regardless
# Pilot's wait_for_idle sleeps this long per poll (20 ms by default, twice per
# key press); the session is synchronous, so a poll of 1 ms is as deterministic.
_SLEEP_GRANULARITY = 0.001


class SyncJobs(JobRunner):
    """`JobRunner` that runs the child through the (mocked) `subprocess.run`.

    The real runner spawns a `Popen` and waits on a thread; patching `Popen`
    is process-wide and breaks every other `subprocess.run`, so the tests
    assert on the one `subprocess.run` mock and get the result on the next
    `poll()`, exactly as the real runner delivers it.
    """

    def start(self, key, label, argv, cwd, on_done, *, capture_stdout=False, on_progress=None):  # type: ignore[no-untyped-def]  # test double
        proc = subprocess.run(argv, check=False, cwd=cwd)
        self._labels[key] = label
        stderr = proc.stderr if isinstance(proc.stderr, str) else ""
        stdout = proc.stdout if capture_stdout and isinstance(proc.stdout, str) else ""
        self._finished.append((key, on_done, JobResult(proc.returncode, stderr, stdout)))

    def call(self, key, label, fn, on_done):  # type: ignore[no-untyped-def]  # test double
        """Run ``fn`` now; its value reaches ``on_done`` on the next `poll()`."""
        value = fn()
        self._labels[key] = label
        self._finished.append((key, on_done, value))


def subprocess_runner(argv, *, cwd, on_output=None, **_unused):  # type: ignore[no-untyped-def]  # test double
    """Stands in for `runner.run_action`: the child is the mocked `subprocess.run`."""
    try:
        if not Path(cwd).is_dir():  # what `Popen` raises for a vanished cwd
            raise FileNotFoundError(f"{cwd}: no such directory")
        proc = subprocess.run(["jailbee", *argv], check=False, cwd=cwd)
    except OSError as exc:
        return RunResult(error=str(exc))
    if on_output is not None:
        on_output(f"output of jailbee {' '.join(argv)}\n")
    return RunResult(status=proc.returncode)


class FakeNotifications:
    """`StateClient`'s notification interface; nothing until a replay arrives."""

    _notices: dict[str, Any] = {}  # noqa: RUF012 - replaced, never mutated
    _notices_generation: int | None = None
    events: list[tuple[Any, ...]]

    def publish_notifications(self, entries):  # type: ignore[no-untyped-def]
        """Simulate an authoritative `Notifications` message from the service."""
        self._notices = dict(entries)
        if self._notices_generation is None:
            self._notices_generation = 1

    def notifications(self):  # type: ignore[no-untyped-def]
        return dict(self._notices)

    def notification_connection(self):  # type: ignore[no-untyped-def]
        return self._notices_generation

    def resolve_notification(self, key):  # type: ignore[no-untyped-def]
        self.events.append(("resolve_notification", key))


class FakeStateClient(FakeNotifications):
    """Stands in for `StateClient`: `latest()` serves the *same* groups list
    every time, so a test that mutates it changes what the next tick sees."""

    def __init__(
        self,
        groups,
        *,
        git_enabled=False,
        status=None,
        fail=None,
        update=None,
        system=None,
        excluded_prefixes=(),
    ):  # type: ignore[no-untyped-def]
        self.groups = groups
        self.update = update
        self.system = system
        self.resumable_repos: list[str | None] = []
        self.git_enabled = git_enabled
        self._status = status
        self.fail = fail
        self.events: list[tuple[Any, ...]] = []
        self.closed = False
        self.seq = 1  # a test bumps it to serve a "new" snapshot
        self.dashboard_id = "pilot-dashboard"
        self.excluded_prefixes = tuple(excluded_prefixes)
        self.action_requests: list[RunAction] = []
        self._action_entries: dict[int, ActionEntry] = {}
        self._action_questions: dict[int, ActionQuestion] = {}
        self._question_resolutions: list[ActionQuestionResolved] = []
        self._question_waiters: dict[int, tuple[threading.Event, list[Any]]] = {}
        self._question_serial = 0
        self.question_disconnected = threading.Event()
        self.action_runner = subprocess_runner
        self.action_spawn = None
        self.app: tapp.DashboardApp | None = None

    def _register_action(self, request):  # type: ignore[no-untyped-def]
        self.action_requests.append(request)
        entry = ActionEntry(
            request.entry_id,
            request.argv,
            request.cwd,
            request.target,
            request.origin,
            request.transport,
            request.repo_root,
            request.prefix,
        )
        self._action_entries[entry.entry_id] = entry
        return entry

    def run_action(self, request, *, registered=False, synchronous=False):  # type: ignore[no-untyped-def]
        """Simulate the action-host boundary, including the requester prompt seam."""
        entry = (
            self._action_entries[request.entry_id] if registered else self._register_action(request)
        )
        app = self.app

        def output(chunk):  # type: ignore[no-untyped-def]
            current = self._action_entries[entry.entry_id]
            self._action_entries[entry.entry_id] = replace(current, output=current.output + chunk)

        def prompt(question):  # type: ignore[no-untyped-def]
            self._question_serial += 1
            event = threading.Event()
            answer: list[Any] = []
            self._question_waiters[entry.entry_id] = (event, answer)
            self._action_questions[entry.entry_id] = ActionQuestion(
                entry.entry_id, self._question_serial, question
            )
            if app is not None:
                app._on_app_thread(app.refresh_frame)
            event.wait(30)
            return answer[0] if answer else None

        def disconnect():  # type: ignore[no-untyped-def]
            self.question_disconnected.set()
            question = self._action_questions.pop(entry.entry_id, None)
            if question is not None:
                waiter = self._question_waiters.pop(entry.entry_id, None)
                if waiter is not None:
                    waiter[1].append(None)
                    waiter[0].set()
                self._question_resolutions.append(
                    ActionQuestionResolved(entry.entry_id, question.question_id, None)
                )
                if app is not None:
                    app._on_app_thread(app.refresh_frame)

        def run():  # type: ignore[no-untyped-def]
            extra = {} if self.action_spawn is None else {"spawn": self.action_spawn}
            try:
                result = self.action_runner(
                    request.argv,
                    cwd=Path(request.cwd),
                    transport=request.transport,
                    policy=None,
                    client=app.remote_client if app else None,
                    on_prompt=prompt,
                    on_output=output,
                    on_disconnect=disconnect,
                    **extra,
                )
            except Exception as exc:
                result = RunResult(error=str(exc))
            if result.error:
                output(f"\n{result.error}\n")
            current = self._action_entries[entry.entry_id]
            self._action_entries[entry.entry_id] = replace(
                current,
                finished=True,
                state=(
                    "cancelled"
                    if result.cancelled
                    else "done"
                    if result.status == 0
                    and not (result.error or result.refused or result.cancelled or result.declined)
                    else "failed"
                ),
                status=result.status,
                refused=result.refused,
                error=result.error,
                cancelled=result.cancelled,
                declined=result.declined,
            )
            disconnect()

        if not synchronous and app is not None and app.threaded_actions:
            threading.Thread(target=run, daemon=True).start()
        else:
            run()

    def action_rejection(self, entry_id):  # type: ignore[no-untyped-def]
        return None

    def dismiss_action(self, entry_id):  # type: ignore[no-untyped-def]
        entry = self._action_entries.get(entry_id)
        if entry is not None and entry.finished:
            del self._action_entries[entry_id]

    def action_entries(self):  # type: ignore[no-untyped-def]
        return self._action_entries.copy()

    def run_action_batch(self, batch):  # type: ignore[no-untyped-def]
        for request in batch.requests:
            self._register_action(request)

        def run():
            for index, request in enumerate(batch.requests):
                self.run_action(request, registered=True, synchronous=True)
                entry = self._action_entries[request.entry_id]
                if entry.refused is not None or entry.error is not None:
                    for remaining in batch.requests[index + 1 :]:
                        entry = self._action_entries[remaining.entry_id]
                        self._action_entries[remaining.entry_id] = replace(
                            entry, finished=True, state="interrupted", error="batch stopped"
                        )
                    break

        if self.app is None or self.app.threaded_actions:
            threading.Thread(target=run, daemon=True).start()
        else:
            run()

    def release_test_questions(self):  # type: ignore[no-untyped-def]
        for event, answer in list(self._question_waiters.values()):
            answer.append(None)
            event.set()

    def action_questions(self):  # type: ignore[no-untyped-def]
        return self._action_questions.copy()

    def drain_question_resolutions(self):  # type: ignore[no-untyped-def]
        result, self._question_resolutions = self._question_resolutions, []
        return result

    def answer_action_question(self, entry_id, question_id, value):  # type: ignore[no-untyped-def]
        question = self._action_questions.get(entry_id)
        if question is None or question.question_id != question_id:
            return
        del self._action_questions[entry_id]
        self._question_resolutions.append(
            ActionQuestionResolved(entry_id, question_id, self.dashboard_id)
        )
        event, answer = self._question_waiters.pop(entry_id)
        answer.append(value)
        event.set()

    def action_connection(self):  # type: ignore[no-untyped-def]
        return 1

    def wait_first_snapshot(self, timeout):  # type: ignore[no-untyped-def]
        self.events.append(("wait",))
        if self.fail is not None:
            raise self.fail
        return self.latest()

    def latest(self):  # type: ignore[no-untyped-def]
        return Snapshot(
            self.seq,
            datetime(2026, 10, 4, tzinfo=UTC),
            self.git_enabled,
            self.groups,
            self.update,
            self.system,
            self.resumable_repos,
        )

    def status(self):  # type: ignore[no-untyped-def]
        return "dashboard detached" if self.closed else self._status

    def refresh(self):  # type: ignore[no-untyped-def]
        self.events.append(("refresh",))

    def set_active(self, value):  # type: ignore[no-untyped-def]
        self.events.append(("active", value))

    def visit(self, prefix, container=None):  # type: ignore[no-untyped-def]
        self.events.append(("visit", prefix, container))

    def close(self):  # type: ignore[no-untyped-def]
        self.closed = True


@dataclass(frozen=True)
class Resize:
    width: int
    height: int


@dataclass(frozen=True)
class Click:
    hit: Hit
    times: int = 1
    button: int = 1
    ctrl: bool = False


@dataclass(frozen=True)
class Wheel:
    step: int
    shift: bool = False
    horizontal: bool = False
    at: str = "#fleet"
    ctrl: bool = False


@dataclass(frozen=True)
class Paste:
    """A bracketed paste: the terminal's one chunk, delivered as Textual's `events.Paste`."""

    text: str


def burst(*items: tuple[str, str | None] | Paste) -> Callable[[tapp.DashboardApp], None]:
    """Keys and pastes posted in one go, as one terminal read delivers them.

    `pilot.press` waits after every key, so it can never show a key arriving before
    the box an earlier key opened; a burst can. Items are ``(key, character)``
    pairs (``("enter", "\\r")``, ``("j", "j")``) or `Paste`.
    """

    def step(app: tapp.DashboardApp) -> None:
        for item in items:
            app.post_message(
                events.Paste(item.text) if isinstance(item, Paste) else events.Key(*item)
            )

    return step


NATIVE_LIST = "#native-list"


@dataclass(frozen=True)
class Pick:
    """A click on option ``index`` of the open native overlay list."""

    index: int
    times: int = 1
    button: int = 1


@dataclass(frozen=True)
class PickTab:
    """A click on a settings tab."""

    tab: str


@dataclass(frozen=True)
class HoverOption:
    """The pointer comes to rest on option ``index`` of the open native list."""

    index: int


Step = (
    str
    | Resize
    | Click
    | Wheel
    | Paste
    | Pick
    | PickTab
    | HoverOption
    | Callable[["tapp.DashboardApp"], object]
)


def hit_offset(app: tapp.DashboardApp, hit: Hit) -> tuple[int, int]:
    """The first screen cell whose style carries ``hit``."""
    width, height = app.size
    for y in range(height):
        for x in range(width):
            if Hit.of(app.screen.get_style_at(x, y).meta) == hit:
                return x, y
    raise AssertionError(f"{hit} is not on screen")


def option_offset(app: tapp.DashboardApp, index: int) -> tuple[int, int]:
    """The first screen cell of the open native box whose style carries option ``index``."""
    box = app.frame.native_box
    assert box is not None, "no native overlay is open"
    region = box.region
    for y in range(region.y, region.bottom):
        for x in range(region.x, region.right):
            if app.screen.get_style_at(x, y).meta.get("option") == index:
                return x, y
    raise AssertionError(f"option {index} is not on screen")


def _option_target(app: tapp.DashboardApp, index: int) -> tuple[Widget, tuple[int, int]]:
    """The open box's list and option ``index``'s cell relative to it.

    A pilot event aimed at the widget carries it as `event.widget`, as a real
    mouse event does; one given only a screen offset names the Screen instead.
    """
    box = app.frame.native_box
    assert box is not None, "no native overlay is open"
    target = box.query_one(NATIVE_LIST)
    x, y = option_offset(app, index)
    return target, (x - target.region.x, y - target.region.y)


CURSOR_BACKGROUND = str(Style.parse(CURSOR_STYLE).bgcolor.name)  # type: ignore[union-attr]
"""The one background the cursor band paints; the only one any native box may show."""


def option_style(app: tapp.DashboardApp, index: int) -> Style:
    """The style, as composited, of the first cell of option ``index`` of the open box."""
    x, y = option_offset(app, index)
    at = 0
    for segment in app.screen._compositor.render_strips()[y]:
        at += segment.cell_length
        if at > x:
            return segment.style or Style()
    raise AssertionError("cell is off screen")


def backgrounds(app: App) -> set[str]:
    """Every background colour on screen, by Rich name ("default" for none)."""
    found: set[str] = set()
    for strip in app.screen._compositor.render_strips():
        for segment in strip:
            if segment.style is not None and segment.style.bgcolor is not None:
                found.add(segment.style.bgcolor.name)
    return found


@dataclass
class Run:
    app: tapp.DashboardApp
    client: FakeStateClient
    trace: list[DashboardView] = field(default_factory=list)
    natives: list[NativeState | None] = field(default_factory=list)
    screens: list[str] = field(default_factory=list)
    steps_taken: int = 0
    rc: int | None = None

    @property
    def last(self) -> DashboardView:
        return self.trace[-1]

    def overlays(self) -> list[object]:
        return [view.overlay for view in self.trace]

    def notices(self) -> list[str | None]:
        return [view.notice for view in self.trace]

    def prompts(self) -> list[NativeState]:
        """The text prompt's box state after each step it was open (text, cursor, error)."""
        return [n for n in self.natives if n is not None and n.kind == "prompt"]

    def of_type(self, kind: type) -> list[Any]:
        return [view.overlay for view in self.trace if isinstance(view.overlay, kind)]

    @property
    def entries(self) -> list[tuple[str, str, bool]]:
        """The notification queue's entries now: (command, output, failed)."""
        return [(e.command, e.output, e.state == "failed") for e in self.app.session.queue]


def _patch_startup(mocker, view_state=None, mouse=True, jobs=SyncJobs):  # type: ignore[no-untyped-def]
    """Patch everything `open_dashboard` touches except the state client."""
    mocker.patch.object(
        tsession,
        "global_config_or_defaults",
        return_value=GlobalConfig(dashboard=DashboardConfig(mouse=mouse)),
    )
    mocker.patch.object(tsession, "_interactive", return_value=True)
    mocker.patch.object(tsession, "collect_repo_roots", return_value=[Path("/x")])
    mocker.patch("jailbee.db.get_engine", return_value=memory_engine())
    mocker.patch.object(tsession, "seed_view_state", return_value=view_state or ViewState())
    mocker.patch.object(tsession, "JobRunner", jobs)


def start_session(
    mocker,
    groups=None,
    *,
    view_state=None,
    git_enabled=False,
    status=None,
    fail=None,
    mouse=True,
    jobs=SyncJobs,
):  # type: ignore[no-untyped-def]
    """Patch everything `open_dashboard` touches; return its `Startup` and the fake client."""
    _patch_startup(mocker, view_state, mouse, jobs)
    client = FakeStateClient(
        groups if groups is not None else [], git_enabled=git_enabled, status=status, fail=fail
    )
    mocker.patch.object(tsession, "open_state_client", return_value=client)
    startup = tsession.open_dashboard(None)
    return startup, client


def keys(text: str) -> list[str]:
    """One key press per character — how a typist feeds a prompt."""
    return ["space" if ch == " " else ch for ch in text]


def _in_flight(app: App) -> bool:
    """Whether a resize, layout, message or after-refresh callback is still pending."""
    screen = app.screen
    return bool(
        app._resize_event is not None
        or screen._layout_required
        or screen._callbacks
        or any(
            node.message_queue_size or node._next_callbacks
            for node in (app, *screen.walk_children(with_self=True))
        )
    )


async def pause_until(
    pilot: Pilot[Any],
    condition: Callable[[], object],
    *,
    refresh: tapp.DashboardApp | None = None,
    seconds: float = 5,
) -> bool:
    """Pause until ``condition()`` holds or ``seconds`` (load-scaled) pass.

    Returns whether it held, for the caller to assert with its own message:
    a broken behaviour then fails by assertion, not by a timeout. ``refresh``
    re-reads the shared state on each poll, as the dashboard's timer does.
    """
    deadline = asyncio.get_running_loop().time() + scaled(seconds)
    while not condition():
        if asyncio.get_running_loop().time() >= deadline:
            return bool(condition())
        if refresh is not None:
            refresh.refresh_frame()
        await pilot.pause(0.01)
    return True


async def settle_resize(pilot: Pilot[Any], app: App) -> None:
    """Lay the resized screen out before the next step, as a person sees it.

    Textual 8.2.8 debounces a resize: `App._on_resize` only arms a 1/120 s
    timer whose `_check_resize` hands the Resize to the screen, and Pilot's
    pause waits for messages, never timers. With the 1 ms idle poll the next
    key could reach the session before the table was laid out at the new
    width. Hand the Resize over now (the timer then finds nothing to do), then
    pause until nothing is in flight: the layout, the widgets' Resize
    messages, and the reclamps they trigger.
    """
    app._check_resize()
    try:
        async with asyncio.timeout(scaled(5)):
            while True:
                await pilot.pause()
                if not _in_flight(app):
                    return
    except TimeoutError:
        raise AssertionError("the resized layout did not settle") from None


async def _settle(pilot, app: tapp.DashboardApp) -> None:  # type: ignore[no-untyped-def]
    """Pause (bounded) until nothing is pending, then let the run move on regardless.

    Under load one pause is not enough for a key to be handled and a box it
    opens to mount and lay out: `j` in a help box not yet laid out has no
    scroll range, and the scroll clamps to 0.
    """
    for _ in range(_MAX_CALLBACK_PAUSES):
        await pilot.pause()
        if not _in_flight(app):
            return


async def _apply(pilot, app: tapp.DashboardApp, step: Step) -> None:  # type: ignore[no-untyped-def]
    if isinstance(step, bytes):
        raise TypeError(f"ported tests press key names, not legacy bytes: {step!r}")
    if isinstance(step, str):
        await pilot.press(step)
        await _settle(pilot, app)
    elif isinstance(step, Resize):
        await pilot.resize_terminal(step.width, step.height)
        await settle_resize(pilot, app)
    elif isinstance(step, Paste):
        app.post_message(events.Paste(step.text))
        await pilot.pause()
    elif isinstance(step, Click):
        await pilot.click(
            offset=hit_offset(app, step.hit),
            times=step.times,
            button=step.button,
            control=step.ctrl,
        )
    elif isinstance(step, Wheel):
        if step.horizontal:
            event = events.MouseScrollRight if step.step > 0 else events.MouseScrollLeft
        else:
            event = events.MouseScrollDown if step.step > 0 else events.MouseScrollUp
        # Pilot has no public wheel helper in Textual 8.2.8.
        await pilot._post_mouse_events(
            [event], widget=step.at, offset=(1, 1), shift=step.shift, control=step.ctrl
        )
        await pilot.pause()
    elif isinstance(step, Pick):
        widget, offset = _option_target(app, step.index)
        await pilot.click(widget, offset=offset, times=step.times, button=step.button)
    elif isinstance(step, PickTab):
        await pilot.click(f"Tab#{step.tab}")
    elif isinstance(step, HoverOption):
        widget, offset = _option_target(app, step.index)
        await pilot.hover(widget, offset=offset)
        await pilot.pause()
    else:
        step(app)
        app.refresh_frame()
        await _settle(pilot, app)


def make_app(  # type: ignore[no-untyped-def]
    mocker,
    groups=None,
    *,
    remote=False,
    transport: Transport = "none",
    ssh_policy=None,
    view_state=None,
    git_enabled=False,
    status=None,
    scope=None,
    cwd_root=None,
    client: FakeStateClient | None = None,
    mouse: bool = True,
    jobs: type[JobRunner] = SyncJobs,
    auto_optimize: bool = False,
    remote_client: str | None = None,
) -> tapp.DashboardApp:
    """Build the real app with the same isolated startup for pilots and snapshots.

    Startup width optimisation is off by default: most pilots exercise the
    unoptimised layout (column scrolling, the stored snapshots).
    """
    # Read at call time by `wait_for_idle(0)`, which `pilot.press`/`pause` use.
    mocker.patch.object(textual_wait, "SLEEP_GRANULARITY", _SLEEP_GRANULARITY)
    if client is None:
        startup, client = start_session(
            mocker,
            groups,
            view_state=view_state,
            git_enabled=git_enabled,
            status=status,
            mouse=mouse,
            jobs=jobs,
        )
    else:
        _patch_startup(mocker, view_state, mouse, jobs)
        mocker.patch.object(tsession, "open_state_client", return_value=client)
        startup = tsession.open_dashboard(None)
    assert not isinstance(startup, int), "startup failed; use tapp.run for startup tests"
    app = tapp.DashboardApp(
        startup,
        incus=mocker.Mock(),
        cwd_root=cwd_root,
        remote=remote,
        transport=transport,
        ssh_policy=ssh_policy,
        scope=scope,
        tick_seconds=None,
        auto_optimize=auto_optimize,
        remote_client=remote_client,
    )
    # Actions run inline through the one (mocked) `subprocess.run`, so a test
    # asserts on `["jailbee", *argv]` as it always did; real runner behaviour
    # (prompts, threads) is covered by tests/test_dashboard_tui_runner.py.
    app.threaded_actions = False
    # Pilots press keys the moment a question opens; the key guard has its own
    # tests (`tests/test_shared_question_ui.py`), which turn it back on.
    app.question_key_guard_seconds = 0.0
    client.app = app
    # Detach the test client on shutdown; the fake host and its prompts survive.
    exit_app = app.exit

    def detach(*args, **kwargs):  # type: ignore[no-untyped-def]
        client.close()
        return exit_app(*args, **kwargs)

    app.exit = detach  # type: ignore[method-assign]
    client.action_runner = subprocess_runner
    # The output screens an action asked for: (title, text, failed).
    app.outputs = []  # type: ignore[attr-defined]
    show = app.show_output

    def record(title, text, *, failed, live=False, **buttons):  # type: ignore[no-untyped-def]
        app.outputs.append((title, text, failed))  # type: ignore[attr-defined]
        show(title, text, failed=failed, live=live, **buttons)

    app.show_output = record  # type: ignore[method-assign]
    return app


def drive(  # type: ignore[no-untyped-def]
    mocker,
    steps: Iterable[Step],
    groups=None,
    *,
    remote=False,
    transport: Transport = "none",
    ssh_policy=None,
    view_state=None,
    git_enabled=False,
    status=None,
    size=(80, 25),
    scope=None,
    cwd_root=None,
    client: FakeStateClient | None = None,
    mouse: bool = True,
    jobs: type[JobRunner] = SyncJobs,
    screens: bool = False,
) -> Run:
    """Run a real `DashboardApp` headless through ``steps``; see the module docstring.

    Steps are key names (``"j"``, ``"enter"``, ``"ctrl+c"``), ``Resize``, or
    callables run with the app between keys (followed by a tick). After the
    steps, Ctrl-C is pressed until the app quits, as the old harness padded
    its input.
    """
    app = make_app(
        mocker,
        groups,
        remote=remote,
        transport=transport,
        ssh_policy=ssh_policy,
        view_state=view_state,
        git_enabled=git_enabled,
        status=status,
        scope=scope,
        cwd_root=cwd_root,
        client=client,
        mouse=mouse,
        jobs=jobs,
    )
    client = app.session.client
    result = Run(app, client)

    async def script() -> None:
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            result.trace.append(app.session.view(app.hover))
            result.natives.append(app.frame.native_state())
            if screens:
                result.screens.append(screen_text(app))
            padding = itertools.repeat("ctrl+c", _MAX_PADDING)
            for step in itertools.chain(steps, padding):
                await _apply(pilot, app, step)
                result.steps_taken += 1
                if app.quit_requested:
                    return
                result.trace.append(app.session.view(app.hover))
                result.natives.append(app.frame.native_state())
                if screens:
                    result.screens.append(screen_text(app))
            raise AssertionError("the dashboard did not quit on Ctrl-C")

    asyncio.run(script())
    result.rc = app.return_value
    return result


class BareClient(FakeNotifications):
    """A state client for a session with no frontend at all."""

    def __init__(self, groups):  # type: ignore[no-untyped-def]
        self.groups = groups
        self.seq = 1
        self.events: list[tuple[Any, ...]] = []

    def latest(self):  # type: ignore[no-untyped-def]
        return Snapshot(self.seq, datetime(2026, 10, 7, tzinfo=UTC), False, self.groups)

    def status(self):  # type: ignore[no-untyped-def]
        return None

    def refresh(self):  # type: ignore[no-untyped-def]
        self.events.append(("refresh",))

    def set_active(self, value):  # type: ignore[no-untyped-def]
        self.events.append(("active", value))

    def visit(self, prefix, container=None):  # type: ignore[no-untyped-def]
        self.events.append(("visit", prefix, container))


class BareTerminal:
    table_width = 116

    def __init__(self) -> None:
        self.handed: list[object] = []
        # With `defer`, actions wait in `pending` until `finish_pending()`:
        # a test then sees them while they run.
        self.defer = False
        self.pending: list[tuple[Any, Any]] = []

    def hand_off(self, fn):  # type: ignore[no-untyped-def]
        self.handed.append(fn)
        return fn()

    def run_actions(self, runs, done, progress=None):  # type: ignore[no-untyped-def]
        self.ran = [*getattr(self, "ran", []), *runs]
        self.progress = progress
        if self.defer:
            self.pending.append((runs, done))
            return
        done(drunner.run_actions(runs, run=subprocess_runner, progress=progress))

    def finish_pending(self) -> None:
        pending, self.pending = self.pending, []
        for runs, done in pending:
            done(drunner.run_actions(runs, run=subprocess_runner))

    def show_output(  # type: ignore[no-untyped-def]
        self, title, text, *, failed, live=False, on_close=None
    ):
        self.shown = [*getattr(self, "shown", []), (title, text, failed)]
        # Closing the latest output screen.
        self.modal = on_close

    def show_question(self, entry_id):  # type: ignore[no-untyped-def]
        self.questions = [*getattr(self, "questions", []), entry_id]

    def update_output(self, text, failed=False):  # type: ignore[no-untyped-def]
        self.updated = [*getattr(self, "updated", []), text]
        self.updated_failed = [*getattr(self, "updated_failed", []), failed]


def bare_session(mocker, groups, **kw):  # type: ignore[no-untyped-def]
    """A `DashboardSession` over a `BareClient` and `BareTerminal`, ticked once."""
    mocker.patch.object(tsession, "save_view_state")
    startup = tsession.Startup(mocker.Mock(), BareClient(groups), ViewState(), None)  # type: ignore[arg-type]  # duck-typed client
    terminal = BareTerminal()
    session = tsession.DashboardSession(
        startup, incus=mocker.Mock(), cwd_root=None, terminal=terminal, **kw
    )
    session.tick()
    return session, terminal


def patch_pause(mocker):  # type: ignore[no-untyped-def]
    """One mock for "press Enter to return", looked up by both dispatch and the session."""
    from jailbee.dashboard import dispatch as ddispatch

    return patch_in(mocker, "_wait_for_return", ddispatch, tsession)


def patch_in(mocker, name: str, *modules: object, **kwargs: Any):  # type: ignore[no-untyped-def]
    """Patch ``name`` in each of ``modules`` with one shared mock."""
    mock = mocker.patch.object(modules[0], name, **kwargs)
    for module in modules[1:]:
        mocker.patch.object(module, name, mock)
    return mock


def container_egress_keys(group: dmodel.RepoGroup, **menu_kwargs: Any) -> list[str]:
    """Keys that open the first container's Egress panel from the dashboard.

    ``menu_kwargs`` (``remote``/``transport``/``ssh_policy``) must match the
    ``drive()`` call: the menu an SSH session sees has other entries.
    """
    menu = tmenu.open_menu([group], group.containers[0].name, **menu_kwargs)
    assert menu is not None
    return ["j", "enter", "w", "e"]


def _menu_key_path(nodes, verb):
    for index, node in enumerate(nodes):
        if node.reason:
            continue
        select = [node.key] if node.key else [*["down"] * index, "enter"]
        if node.verb == verb:
            return select
        if node.children:
            path = _menu_key_path(node.children, verb)
            if path:
                return [*select, *path]
    return None


def repo_menu_keys(group: dmodel.RepoGroup, verb: str, **menu_kwargs: Any) -> list[str]:
    """Select a permitted leaf by its displayed keys, not disabled-row counts."""
    menu = tmenu.open_repo_menu([group], group.prefix, frozenset(), **menu_kwargs)
    assert menu is not None
    path = _menu_key_path(tmenu.menu_nodes(menu), verb)
    assert path is not None, f"Menu does not offer {verb}"
    return ["enter", *path]


def container_menu_keys(group: dmodel.RepoGroup, verb: str, **menu_kwargs: Any) -> list[str]:
    """Select a permitted container leaf by the shared tree's displayed keys."""
    menu = tmenu.open_menu([group], group.containers[0].name, **menu_kwargs)
    assert menu is not None
    path = _menu_key_path(tmenu.menu_nodes(menu), verb)
    assert path is not None, f"Menu does not offer {verb}"
    return ["j", "enter", *path]


# repo header → Enter (menu) → past New container…, New from PR… → Enter
OPEN_REPO_GROUP_PICKER = ["enter", "j", "j", "enter"]

CREDENTIAL_GROUP_LEAF = ("Credential group…", "credential-group")


def open_container_group_picker(group: dmodel.RepoGroup, **menu_kwargs: Any) -> list[str]:
    """Keys that open the first container's credential-group picker.

    ``menu_kwargs`` must match the ``drive()`` call, as in ``container_egress_keys``.
    """
    return container_menu_keys(group, "credential-group", **menu_kwargs)


FROZEN_NOW = datetime(2026, 10, 8, 12, 0, 5, tzinfo=UTC)


def view_of(groups, **overrides: Any) -> DashboardView:  # type: ignore[no-untyped-def]  # test utility
    base: dict[str, Any] = dict(
        groups=groups,
        selected=None,
        now=FROZEN_NOW,
        git_enabled=True,
        enabled=None,
        overlay=None,
        notice=None,
        folded=frozenset(),
        column_offset=0,
        hidden_by_preferences=False,
        show_details=False,
        column_widths=None,
        shown_columns=None,
        hover=None,
    )
    base.update(overrides)
    return DashboardView(**base)


def screen_text(app: App) -> str:
    # Textual 8.2.8's only whole-screen export lives on the private compositor.
    return "\n".join(strip.text for strip in app.screen._compositor.render_strips())


class _FrameHost(App[None]):
    CSS = "Screen { background: ansi_default; }"

    def __init__(self, view: DashboardView) -> None:
        super().__init__(ansi_color=True)
        self.view = view

    def compose(self) -> ComposeResult:
        from jailbee.dashboard.tui.widgets import DashboardFrame

        yield DashboardFrame(id="frame")

    def on_mount(self) -> None:
        from jailbee.dashboard.tui.widgets import DashboardFrame

        self.query_one(DashboardFrame).show(self.view)


def paint(view: DashboardView, size: tuple[int, int] = (80, 25)) -> list[str]:
    """Draw via real widgets without a corrective second show after layout."""
    lines: list[str] = []

    async def main() -> None:
        app = _FrameHost(view)
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            lines.extend(screen_text(app).splitlines())

    asyncio.run(main())
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


class _BoxHost(App[None]):
    CSS = "Screen { background: ansi_default; }"

    def __init__(self, spec: object) -> None:
        super().__init__(ansi_color=True)
        self.spec = spec

    def compose(self) -> ComposeResult:
        from jailbee.dashboard.tui.native import build_box

        yield build_box(self.spec, mouse_enabled=lambda: True)  # type: ignore[arg-type]  # test utility takes any overlay


def box_text(spec: object, size: tuple[int, int] = (80, 25)) -> list[str]:
    """One native box drawn alone; its screen lines without trailing blank ones."""
    lines: list[str] = []

    async def main() -> None:
        app = _BoxHost(spec)
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            lines.extend(screen_text(app).splitlines())

    asyncio.run(main())
    while lines and not lines[-1].strip():
        lines.pop()
    return lines
