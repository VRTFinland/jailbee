"""Frame-clock adapter for Chrome, independent of capture and network latency."""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.sync_api import Page


class FrameClock:
    """Sample page timers/rAF and freeze CSS through CDP's Animation domain.

    Chrome 157 cannot reliably rasterize successive captures under CDP virtual
    time pause. The injected scene clock therefore owns all observable time;
    native browser I/O and rasterization remain free to settle.
    """

    def __init__(self, page: Page, epoch_ms: float) -> None:
        self.page = page
        self.session = page.context.new_cdp_session(page)
        self.session.send("Page.enable")
        self.session.send("Animation.enable")
        self.session.send("Animation.setPlaybackRate", {"playbackRate": 0})
        script = Path(__file__).with_suffix(".js").read_text()
        self._script = script
        self.time = 0.0
        self.epoch_ms = epoch_ms
        self._bootstrap_id = ""
        page.evaluate(self._bootstrap())

    def _bootstrap(self) -> str:
        if self._bootstrap_id:
            self.session.send(
                "Page.removeScriptToEvaluateOnNewDocument", {"identifier": self._bootstrap_id}
            )
        script = self._script + (
            f"\nlet initial = {self.time * 1000!r}; try {{ "
            "const saved = sessionStorage.getItem('webshots.time'); "
            "if (saved !== null) initial = Number(saved); } catch {}"
            f"\nwindow.__webshotsClock.initialize(initial, {self.epoch_ms!r} + initial);"
        )
        self._bootstrap_id = self.session.send(
            "Page.addScriptToEvaluateOnNewDocument", {"source": script}
        )["identifier"]
        return script

    def navigating(self) -> None:
        # The fallback also covers the first navigation from originless about:blank.
        self._bootstrap()
        self.page.evaluate(
            "t => { try { sessionStorage.setItem('webshots.time', String(t)); } catch {} }",
            self.time * 1000,
        )

    def navigated(self) -> None:
        self.page.evaluate(
            "([t, epoch]) => window.__webshotsClock.initialize(t, epoch + t)",
            [self.time * 1000, self.epoch_ms],
        )
        self.page.evaluate("async () => await document.fonts.ready.then(() => undefined)")
        self.sample()

    def sample(self) -> None:
        self.page.evaluate("t => window.__webshotsClock.sample(t)", self.time * 1000)

    def advance(self, seconds: float, *, callbacks: bool = True) -> None:
        if seconds <= 0:
            return
        self.time += seconds
        self.page.evaluate(
            "([t, callbacks]) => window.__webshotsClock.sample(t, callbacks)",
            [self.time * 1000, callbacks],
        )

    def callbacks(self) -> None:
        self.page.evaluate("t => window.__webshotsClock.sample(t, true)", self.time * 1000)

    def expect_transcript(self, prefix: str, session_id: str, offset: int) -> None:
        self.page.evaluate(
            "([key, offset]) => window.__webshotsClock.expectTranscript(key, offset)",
            [{"prefix": prefix, "agent": "claude", "session_id": session_id}, offset],
        )

    def settle(self, seq: int) -> None:
        """Wait for actual socket/fetch delivery, never spend a scene-time budget."""
        deadline = time.monotonic() + 10
        while True:
            self.sample()
            ready = self.page.evaluate("seq => window.__webshotsClock.ready(seq)", seq)
            if ready:
                # Flush framework microtasks and layout after the message handlers.
                self.page.evaluate("async () => { await Promise.resolve(); }")
                self.page.evaluate("() => window.__webshotsClock.renderReady()")
                self.sample()
                if self.page.evaluate("seq => window.__webshotsClock.ready(seq)", seq):
                    return
            if time.monotonic() >= deadline:
                raise RuntimeError("webshots browser I/O did not settle")
            self.page.wait_for_timeout(5)

    def close(self) -> None:
        self.page.evaluate("() => window.__webshotsClock.close()")
        self.session.detach()
