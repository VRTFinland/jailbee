"""Detached runs of dashboard-built ``jailbee`` commands.

Some dashboard actions (an egress change, ``jailbee new``) take a while and
need nothing from the terminal. Running them through the dashboard's
``foreground`` helper blanks the screen and holds the operator until Enter;
here they run as a child with no stdin and a captured stderr instead, and the
dashboard is told when they end.

The child is started in its own session, so closing the dashboard mid-run
leaves a half-applied change to finish rather than killing it; only the
result is lost.
"""

from __future__ import annotations

import codecs
import os
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, TypeVar

from jailbee.publish_progress import PROGRESS_ENV, parse_progress

_T = TypeVar("_T")

# How long a finished command's pipes are still read once it has exited: what
# it wrote is in the pipe by then, and anything still holding the write end
# is a daemon it left behind, not the command.
PIPE_DRAIN_SECONDS = 2.0

# What `jailbee new` says when it needed an answer a detached run cannot give:
# the branch-reuse confirmation (`prompting.NonInteractiveBackend`) and the
# privilege-widening gate (`create_flow.preflight_background`). Real CLI
# stream/exit tests pin the former, not just the marker's presence in source.
NEEDS_TERMINAL_MARKERS: tuple[str, ...] = (
    "no terminal to ask on",
    "confirmation needed",
)


@dataclass(frozen=True)
class JobResult:
    returncode: int
    stderr: str
    stdout: str = ""

    def failure_line(self) -> str:
        """The last error reason, condensed for a one-line notice."""
        lines = [line.strip() for line in self.stderr.splitlines() if line.strip()]
        reasons: list[str] = []
        box: list[str] | None = None
        for line in lines:
            if line.startswith("╭─ Error "):
                box = []
            elif box is not None and line.startswith("╰"):
                reason = " ".join(box).strip()
                if reason:
                    reasons.append(reason)
                box = None
            elif box is not None and line.startswith("│") and line.endswith("│"):
                text = line[1:-1].strip()
                if text:
                    box.append(text)
            elif any(not ("─" <= char <= "╿" or char.isspace()) for char in line):
                reasons.append(line)
        return reasons[-1] if reasons else ""


def needs_terminal(result: JobResult) -> bool:
    """Whether a failed detached run stopped because it wanted to ask something."""
    return result.returncode != 0 and any(
        m in result.stderr or m in result.stdout for m in NEEDS_TERMINAL_MARKERS
    )


class JobRunner:
    """Runs commands detached; delivers each result to the polling thread.

    ``start`` is called from the dashboard's main thread, the waiting happens
    on a daemon thread per job, and ``poll`` — also main thread — invokes the
    callbacks. A callback therefore touches dashboard state without a lock.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._labels: dict[str, str] = {}
        # Each finished job: its key, its callback and what the callback gets
        # (a `JobResult` from `start`, the function's value from `call`).
        self._finished: list[tuple[str, Callable[[Any], None], Any]] = []
        self._progress: dict[str, tuple[Callable[[int, int], None], int, int]] = {}

    def busy(self, key: str) -> bool:
        """Whether ``key`` has a job that has not been delivered by ``poll`` yet."""
        with self._lock:
            return key in self._labels

    def reserve(self, key: str, label: str) -> None:
        """Keep an action busy while it continues outside this runner (a UI question)."""
        with self._lock:
            if key in self._labels:
                raise ValueError(f"job '{key}' is already running")
            self._labels[key] = label

    def release(self, key: str) -> None:
        """End a reservation made by :meth:`reserve`."""
        with self._lock:
            self._labels.pop(key, None)

    def active(self) -> list[str]:
        """Labels of the jobs not yet delivered, oldest first."""
        with self._lock:
            return list(self._labels.values())

    def start(
        self,
        key: str,
        label: str,
        argv: list[str],
        cwd: Path,
        on_done: Callable[[JobResult], None],
        *,
        capture_stdout: bool = False,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> None:
        """Spawn ``argv``; ``on_done`` gets the result from a later ``poll``.

        Raises ``OSError`` if the child cannot start (its ``cwd`` vanished, the
        binary is missing) and ``ValueError`` if ``key`` is already running.
        """
        with self._lock:
            if key in self._labels:
                raise ValueError(f"job '{key}' is already running")
            self._labels[key] = label
        try:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE if capture_stdout else subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                errors="replace",
                cwd=cwd,
                start_new_session=True,
                env={**os.environ, PROGRESS_ENV: "1"} if on_progress is not None else None,
            )
        except OSError:
            with self._lock:
                del self._labels[key]
            raise

        def wait() -> None:
            # Readers on their own threads, and the verdict on the child's
            # exit: a daemon the command leaves behind (an ssh ControlPersist
            # master, a credential cache) inherits the pipes and holds them
            # open for its whole life, so EOF would come hours late (#210).
            output: list[str] = []
            lines: list[str] = []
            partial = [""]  # stderr after its last newline

            def chunks(stream: IO[str]) -> Iterator[str]:
                # `os.read`, not the text wrapper: its `read(n)` and line
                # iteration hold text back until more arrives or EOF does.
                decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
                with stream:
                    while chunk := os.read(stream.fileno(), 4096):
                        yield decoder.decode(chunk)
                    yield decoder.decode(b"", final=True)

            def read_stdout() -> None:
                assert proc.stdout is not None
                output.extend(chunks(proc.stdout))

            def read_stderr() -> None:
                assert proc.stderr is not None
                for chunk in chunks(proc.stderr):
                    *complete, partial[0] = (partial[0] + chunk).split("\n")
                    for text in complete:
                        line = text + "\n"
                        progress = parse_progress(line) if on_progress is not None else None
                        if progress is None:
                            lines.append(line)
                        else:
                            with self._lock:
                                self._progress[key] = (on_progress, *progress)  # type: ignore[assignment]  # parsed only when on_progress is set

            readers = [threading.Thread(target=read_stderr, daemon=True)]
            if proc.stdout is not None:
                readers.append(threading.Thread(target=read_stdout, daemon=True))
            for reader in readers:
                reader.start()
            proc.wait()
            deadline = time.monotonic() + PIPE_DRAIN_SECONDS
            for reader in readers:
                reader.join(timeout=max(0.0, deadline - time.monotonic()))
            stdout, stderr = "".join(list(output)), "".join([*lines, partial[0]])
            result = JobResult(proc.returncode, stderr or "", stdout or "")
            with self._lock:
                self._finished.append((key, on_done, result))

        threading.Thread(target=wait, name=f"jailbee-dashboard-job-{key}", daemon=True).start()

    def call(
        self, key: str, label: str, fn: Callable[[], _T], on_done: Callable[[_T], None]
    ) -> None:
        """Run ``fn`` on a daemon thread; ``on_done`` gets its return value from a later ``poll``.

        For a blocking call that already captures a child's output (`run_cli_quiet`).
        ``fn`` must not raise. Raises ``ValueError`` if ``key`` is already running.
        """
        with self._lock:
            if key in self._labels:
                raise ValueError(f"job '{key}' is already running")
            self._labels[key] = label

        def run() -> None:
            value = fn()
            with self._lock:
                self._finished.append((key, on_done, value))

        threading.Thread(target=run, name=f"jailbee-dashboard-call-{key}", daemon=True).start()

    def poll(self) -> None:
        """Deliver every finished job's result to its callback."""
        with self._lock:
            finished, self._finished = self._finished, []
            progress, self._progress = self._progress, {}
        for callback, n, total in progress.values():
            callback(n, total)
        for key, on_done, result in finished:
            with self._lock:
                self._labels.pop(key, None)
            on_done(result)
