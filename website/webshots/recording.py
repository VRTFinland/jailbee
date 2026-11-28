"""CDP screencast recording and deterministic output helpers."""

from __future__ import annotations

import base64
import hashlib
import itertools
import json
import math
import subprocess
import tempfile
import time
from bisect import bisect_right
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from playwright.sync_api import CDPSession, Page


def resample_indices(timestamps: list[float], *, duration: float, fps: int) -> list[int]:
    """Choose the last available frame at each CFR sample, holding the edges."""
    if not timestamps or fps <= 0 or duration <= 0:
        raise ValueError("frames, positive duration and positive fps are required")
    if any(b < a for a, b in itertools.pairwise(timestamps)):
        raise ValueError("frame timestamps must be ordered")
    return [
        max(0, bisect_right(timestamps, n / fps) - 1)
        for n in range(max(1, math.ceil(duration * fps)))
    ]


def logical_timestamps(timestamps: list[float], anchors: list[tuple[float, float]]) -> list[float]:
    """Map CDP wall timestamps onto the runner's piecewise-linear timeline."""
    if not anchors or any(b[0] < a[0] or b[1] < a[1] for a, b in itertools.pairwise(anchors)):
        raise ValueError("timeline anchors must be ordered")
    walls = [anchor[0] for anchor in anchors]
    result = []
    for timestamp in timestamps:
        i = bisect_right(walls, timestamp) - 1
        if i < 0:
            result.append(anchors[0][1])
        elif i >= len(anchors) - 1:
            result.append(anchors[-1][1])
        else:
            wall, logical = anchors[i]
            next_wall, next_logical = anchors[i + 1]
            result.append(
                logical + (next_logical - logical) * (timestamp - wall) / (next_wall - wall)
            )
    return result


def cache_key(
    fixture: Path, assets: Path, *, source_root: Path | None = None, fps: int = 30
) -> str:
    """Hash file names and contents, not timestamps, including the fixture."""
    digest = hashlib.sha256()

    def add(name: str, data: bytes) -> None:
        encoded = name.encode()
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)

    add("fixture", fixture.read_bytes())
    add("fps", str(fps).encode())
    for path in sorted(p for p in assets.rglob("*") if p.is_file()):
        add("assets/" + path.relative_to(assets).as_posix(), path.read_bytes())
    source_root = source_root or Path(__file__).resolve().parents[2]
    paths = [source_root / "website/shots/fixture.py"]
    paths.extend((source_root / "website/webshots").glob("*.py"))
    paths.extend((source_root / "website/webshots").glob("*.js"))
    paths.extend((source_root / "src/jailbee/web").rglob("*.py"))
    for path in sorted(p for p in paths if p.is_file()):
        add(path.relative_to(source_root).as_posix(), path.read_bytes())
    return digest.hexdigest()


def output_directory(root: Path, fixture: str, theme: str | None = None) -> Path:
    """Return the default directory or an isolated theme override directory."""
    for value in (fixture, theme):
        if value is not None and (
            not value or value in (".", "..") or "/" in value or "\\" in value
        ):
            raise ValueError("invalid output name")
    return root / (fixture if theme is None else f"{fixture}-{theme}")


class ScreencastRecorder:
    """Record one clip. Call ready before start; stop while the page is alive."""

    def __init__(
        self, output: Path, *, fps: int = 30, max_spool_bytes: int = 512 * 1024 * 1024
    ) -> None:
        if fps <= 0 or max_spool_bytes <= 0:
            raise ValueError("fps and spool limit must be positive")
        self.output = output
        self.fps = fps
        self.max_spool_bytes = max_spool_bytes
        self.page: Page | None = None
        self.session: CDPSession | None = None
        self._spool: tempfile.TemporaryDirectory[str] | None = None
        self._frames: list[tuple[float, Path]] = []
        self._bytes = 0
        self._error: Exception | None = None
        self._started = 0.0
        self._anchors: list[tuple[float, float]] = []
        self.marks: dict[str, float] = {}
        self._size: tuple[int, int] | None = None
        self._viewport: tuple[int, int, float] | None = None
        self._dirty = False
        self._next_capture = 0.0
        self._capture_count = 0
        self._wall_started = 0.0
        self._pending_acks: list[int] = []

    def ready(self, page: Page) -> None:
        self.page = page

    def step(self, page: Page, kind: str) -> None:
        if page is not self.page:
            raise ValueError("recorder attached to a different page")
        if self._error:
            raise RuntimeError("screencast failed") from self._error

    def start(self, logical_time: float = 0.0) -> None:
        if self.page is None or self.session is not None:
            raise RuntimeError("recorder is not ready or is already recording")
        if not math.isfinite(logical_time):
            raise ValueError("logical time must be finite")
        self.output.parent.mkdir(parents=True, exist_ok=True)
        self._spool = tempfile.TemporaryDirectory(prefix="webshots-")
        self._frames = []
        self._bytes = 0
        self._error = None
        self.marks = {}
        dimensions = self.page.evaluate("() => [innerWidth, innerHeight, devicePixelRatio]")
        self._viewport = (int(dimensions[0]), int(dimensions[1]), float(dimensions[2]))
        self._size = (
            round(self._viewport[0] * self._viewport[2]),
            round(self._viewport[1] * self._viewport[2]),
        )
        self._started = logical_time
        self._anchors = [(time.monotonic(), 0.0)]
        self._wall_started = self._anchors[0][0]
        self._capture_count = 0
        self._dirty = True
        self._next_capture = 0.0
        try:
            self.session = self.page.context.new_cdp_session(self.page)
            self.session.on("Page.screencastFrame", self._on_frame)
            self.session.send("Page.startScreencast", {"format": "jpeg", "quality": 90})
            self.capture(force=True)
            self._wall_started = self._frames[-1][0]
            self._anchors = [(self._wall_started, 0.0)]
            self._capture_count = 0
        except BaseException:
            self.close()
            raise

    def _store(self, timestamp: float, data: bytes) -> None:
        if self._spool is None:
            raise RuntimeError("recording is not active")
        if self._bytes + len(data) > self.max_spool_bytes:
            raise RuntimeError("screencast spool limit exceeded")
        path = Path(self._spool.name) / f"{len(self._frames):08d}.jpg"
        path.write_bytes(data)
        self._bytes += len(data)
        self._frames.append(
            (max(timestamp, self._frames[-1][0]) if self._frames else timestamp, path)
        )

    def _on_frame(self, event: dict[str, Any]) -> None:
        self._dirty = True
        self._pending_acks.append(event["sessionId"])

    def capture(self, *, force: bool = False) -> None:
        """Capture a changed compositor frame outside the CDP event callback."""
        if self.session is None or self._viewport is None:
            return
        while self._pending_acks:
            self.session.send("Page.screencastFrameAck", {"sessionId": self._pending_acks.pop(0)})
        if not force and (not self._dirty or time.monotonic() < self._next_capture):
            return
        started = time.monotonic()
        self._dirty = False
        width, height, scale = self._viewport
        data = self.session.send(
            "Page.captureScreenshot",
            {
                "format": "jpeg",
                "quality": 90,
                "clip": {"x": 0, "y": 0, "width": width, "height": height, "scale": scale},
            },
        )["data"]
        self._store(time.monotonic(), base64.b64decode(data))
        self._capture_count += 1
        self._next_capture = started + 1 / self.fps

    def advance(self, logical_time: float) -> None:
        """Anchor a step boundary in the runner's absolute logical timeline."""
        if self.session is None:
            raise RuntimeError("recording is not active")
        relative = logical_time - self._started
        if not math.isfinite(relative) or relative < self._anchors[-1][1]:
            raise ValueError("logical time must be finite and nondecreasing")
        self._anchors.append((max(time.monotonic(), self._anchors[-1][0]), relative))

    def mark(self, name: str, logical_time: float) -> float:
        if self.session is None:
            raise RuntimeError("recording is not active")
        if name in self.marks:
            raise ValueError(f"duplicate marker: {name}")
        self.capture(force=True)
        value = self._frames[-1][0] - self._wall_started
        self.marks[name] = value
        return value

    def stop(self, logical_time: float) -> dict[str, float]:
        if self.session is None:
            raise RuntimeError("recording is not active")
        try:
            wall_duration = time.monotonic() - self._wall_started
            duration = max(wall_duration, 1 / self.fps)
            self.session.send("Page.stopScreencast")
            if self._error:
                raise RuntimeError("screencast failed") from self._error
            timestamps = [t - self._wall_started for t, _ in self._frames]
            indices = resample_indices(timestamps, duration=duration, fps=self.fps)
            assert self._size is not None
            with tempfile.TemporaryFile() as errors:
                process = subprocess.Popen(
                    [
                        "ffmpeg",
                        "-y",
                        "-loglevel",
                        "error",
                        "-f",
                        "image2pipe",
                        "-framerate",
                        str(self.fps),
                        "-vcodec",
                        "mjpeg",
                        "-i",
                        "pipe:0",
                        "-an",
                        "-vf",
                        f"scale={self._size[0]}:{self._size[1]}",
                        "-c:v",
                        "libx264",
                        "-crf",
                        "16",
                        "-pix_fmt",
                        "yuv420p",
                        "-r",
                        str(self.fps),
                        str(self.output),
                    ],
                    stdin=subprocess.PIPE,
                    stderr=errors,
                )
                try:
                    assert process.stdin is not None
                    for index in indices:
                        process.stdin.write(self._frames[index][1].read_bytes())
                    process.stdin.close()
                    if process.wait() != 0:
                        raise RuntimeError("ffmpeg failed")
                except BaseException:
                    if process.poll() is None:
                        process.kill()
                    process.wait()
                    raise
            (self.output.parent / "recording.json").write_text(
                json.dumps(
                    {
                        "wall_duration": wall_duration,
                        "logical_duration": logical_time - self._started,
                        "capture_count": self._capture_count,
                        "capture_rate": self._capture_count / wall_duration,
                        "target_fps": self.fps,
                    },
                    indent=2,
                )
                + "\n"
            )
            (self.output.parent / "markers.json").write_text(
                json.dumps(self.marks, indent=2) + "\n"
            )
            return dict(self.marks)
        finally:
            self.close()

    def close(self) -> None:
        try:
            if self.session is not None:
                self.session.detach()
        finally:
            self.session = None
            if self._spool is not None:
                self._spool.cleanup()
                self._spool = None
