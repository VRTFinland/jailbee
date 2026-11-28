"""Device-scale frame recording and deterministic output helpers."""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.sync_api import CDPSession, Page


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


class FrameRecorder:
    """Capture every output frame once on the runner's logical frame clock."""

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
        self._frames: list[Path] = []
        self._bytes = 0
        self._started = 0.0
        self.marks: dict[str, float] = {}
        self._viewport: tuple[int, int, float] | None = None
        self._wall_started = 0.0
        self._capture_count = 0
        self._finished = False

    def ready(self, page: Page) -> None:
        self.page = page

    def step(self, page: Page, kind: str) -> None:
        if page is not self.page:
            raise ValueError("recorder attached to a different page")

    def start(self, logical_time: float = 0.0) -> None:
        if self.page is None or self.session is not None:
            raise RuntimeError("recorder is not ready or is already recording")
        if not math.isfinite(logical_time):
            raise ValueError("logical time must be finite")
        self.output.parent.mkdir(parents=True, exist_ok=True)
        self.output.unlink(missing_ok=True)
        self._finished = False
        self._spool = tempfile.TemporaryDirectory(prefix="webshots-")
        self._frames = []
        self._bytes = self._capture_count = 0
        self.marks = {}
        dimensions = self.page.evaluate("() => [innerWidth, innerHeight, devicePixelRatio]")
        self._viewport = (int(dimensions[0]), int(dimensions[1]), float(dimensions[2]))
        self._started = logical_time
        self._wall_started = time.monotonic()
        self.session = self.page.context.new_cdp_session(self.page)

    def _store(self, timestamp: float, data: bytes) -> None:
        if self._spool is None:
            raise RuntimeError("recording is not active")
        if self._bytes + len(data) > self.max_spool_bytes:
            raise RuntimeError("frame spool limit exceeded")
        path = Path(self._spool.name) / f"{len(self._frames):08d}.jpg"
        path.write_bytes(data)
        self._bytes += len(data)
        self._frames.append(path)

    @property
    def next_frame(self) -> float:
        return self._started + len(self._frames) / self.fps

    def capture(self) -> None:
        """Capture the next output frame without advancing time."""
        if self.session is None or self._viewport is None:
            raise RuntimeError("recording is not active")
        assert self.page is not None
        # Playwright's CDP screenshot handles the current visual viewport and
        # suppresses the native wall-clock caret blink for this capture only.
        data = self.page.screenshot(type="jpeg", quality=90, caret="hide", scale="device")
        self._store(self.next_frame, data)
        self._capture_count += 1

    def mark(self, name: str, logical_time: float) -> float:
        if self.session is None:
            raise RuntimeError("recording is not active")
        if name in self.marks:
            raise ValueError(f"duplicate marker: {name}")
        # Events between frame boundaries first appear at the next output frame.
        value = len(self._frames) / self.fps
        self.marks[name] = value
        return value

    def stop(self, logical_time: float) -> dict[str, float]:
        if self.session is None:
            raise RuntimeError("recording is not active")
        try:
            if self.needs_endpoint:
                self.capture()
            wall_duration = time.monotonic() - self._wall_started
            with tempfile.TemporaryFile() as errors:
                process = subprocess.Popen(
                    [
                        "ffmpeg",
                        "-y",
                        "-loglevel",
                        "error",
                        "-threads",
                        "2",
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
                        "scale=out_color_matrix=bt709",
                        "-colorspace",
                        "bt709",
                        "-color_primaries",
                        "bt709",
                        "-color_trc",
                        "bt709",
                        "-c:v",
                        "libx264",
                        "-threads",
                        "2",
                        "-g",
                        "1",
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
                    for path in self._frames:
                        process.stdin.write(path.read_bytes())
                    process.stdin.close()
                    if process.wait() != 0:
                        errors.seek(0)
                        raise RuntimeError(
                            "ffmpeg failed: " + errors.read().decode(errors="replace")
                        )
                except BaseException:
                    if process.poll() is None:
                        process.kill()
                    process.wait()
                    raise
            render_duration = time.monotonic() - self._wall_started
            (self.output.parent / "recording.json").write_text(
                json.dumps(
                    {
                        "wall_duration": wall_duration,
                        "render_duration": render_duration,
                        "logical_duration": logical_time - self._started,
                        "playback_duration": len(self._frames) / self.fps,
                        "capture_count": self._capture_count,
                        "capture_rate": self._capture_count / wall_duration,
                        "render_rate": self._capture_count / render_duration,
                        "target_fps": self.fps,
                    },
                    indent=2,
                )
                + "\n"
            )
            (self.output.parent / "markers.json").write_text(
                json.dumps(self.marks, indent=2) + "\n"
            )
            self._finished = True
            return dict(self.marks)
        except BaseException:
            self.output.unlink(missing_ok=True)
            raise
        finally:
            self.close()

    @property
    def needs_endpoint(self) -> bool:
        return (
            not self._frames or max(self.marks.values(), default=-1) >= len(self._frames) / self.fps
        )

    def close(self) -> None:
        if self._spool is not None and not self._finished:
            for name in (self.output.name, "markers.json", "recording.json"):
                (self.output.parent / name).unlink(missing_ok=True)
        try:
            if self.session is not None:
                self.session.detach()
        finally:
            self.session = None
            if self._spool is not None:
                self._spool.cleanup()
                self._spool = None
