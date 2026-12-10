"""Private member boundaries on the action runner's combined output pipe.

Boundaries and output use the same pipe so subprocess output cannot overtake
an event sent over the separate prompt socket. A per-run marker keeps ordinary
stdout/stderr inert; the CLI removes its marker from the child environment.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from typing import Literal

MemberState = Literal["running", "done", "failed"]

MARKER_ENV = "_JAILBEE_MEMBER_OUTPUT"


@dataclass(frozen=True)
class MemberEvent:
    name: str
    state: MemberState | None = None
    output: str = ""


@dataclass
class MemberOutput:
    failed: bool = False

    def fail(self) -> None:
        self.failed = True


def _prefix(marker: str) -> str:
    return f"\x00jb-member:{marker}:"


def _boundary(prefix: str, kind: str, name: str) -> None:
    # Flush the command's own buffered output before writing the boundary.
    with suppress(OSError):
        sys.stdout.flush()
        sys.stderr.flush()
        os.write(1, f"{prefix}{kind}:{name}\x00".encode())


@contextmanager
def member_output(name: str, *, deferred: bool = False) -> Iterator[MemberOutput]:
    from jailbee.prompting import member_output_marker

    marker = member_output_marker()
    prefix = _prefix(marker) if marker else ""
    outcome = MemberOutput()
    if prefix:
        _boundary(prefix, "start", name)
    try:
        yield outcome
    except BaseException:
        outcome.fail()
        raise
    finally:
        if prefix:
            kind = "pause" if deferred else "failed" if outcome.failed else "done"
            _boundary(prefix, kind, name)


def member_result(name: str, *, failed: bool) -> None:
    """Settle a member whose output was collected in several spans."""
    from jailbee.prompting import member_output_marker

    if marker := member_output_marker():
        _boundary(_prefix(marker), "result-failed" if failed else "result-done", name)


class MemberStream:
    """Strip private frames, forwarding all other bytes as ordinary output."""

    def __init__(
        self,
        marker: str,
        members: tuple[str, ...],
        output: Callable[[str], None],
        member: Callable[[MemberEvent], None],
    ) -> None:
        prefix = _prefix(marker)
        self._frames = {
            f"{prefix}{kind}:{name}\x00": (name, kind)
            for name in members
            for kind in ("start", "pause", "done", "failed", "result-done", "result-failed")
        }
        self._prefix = prefix
        self._limit = max(map(len, self._frames), default=len(prefix))
        self._discarding = False
        self._output = output
        self._member = member
        self._active: str | None = None
        self._pending = ""
        self._running: dict[str, None] = {}

    def _emit(self, text: str) -> None:
        if text:
            self._output(text)
            if self._active is not None:
                self._member(MemberEvent(self._active, output=text))

    def _settle(self, name: str, state: Literal["done", "failed"]) -> None:
        if name in self._running:
            del self._running[name]
            self._member(MemberEvent(name, state))

    def _event(self, name: str, kind: str) -> None:
        if kind == "start":
            if self._active is not None:
                self._settle(self._active, "failed")
            self._active = name
            if name not in self._running:
                self._running[name] = None
                self._member(MemberEvent(name, "running"))
        elif kind in ("result-done", "result-failed"):
            self._settle(name, "done" if kind == "result-done" else "failed")
        elif self._active == name:
            self._active = None
            if kind != "pause":
                self._settle(name, "done" if kind == "done" else "failed")

    def feed(self, chunk: str, *, final: bool = False) -> None:
        text = self._pending + chunk
        self._pending = ""
        while text:
            if self._discarding:
                _, delimiter, text = text.partition("\x00")
                if not delimiter:
                    break
                self._discarding = False
                continue
            before, start, after = text.partition("\x00")
            self._emit(before)
            if not start:
                break
            candidate = start + after
            if candidate.startswith(self._prefix):
                end = candidate.find("\x00", len(self._prefix))
                if end >= 0:
                    event = self._frames.get(candidate[: end + 1])
                    if event is not None:
                        self._event(*event)
                    text = candidate[end + 1 :]
                elif final:
                    break
                elif len(candidate) > self._limit:
                    self._discarding = True
                    break
                else:
                    self._pending = candidate
                    break
            elif not final and self._prefix.startswith(candidate):
                self._pending = candidate
                break
            else:
                self._emit(start)
                text = after
        if final:
            for name in tuple(self._running):
                self._settle(name, "failed")
            self._active = None
