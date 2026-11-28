"""CDP screencast recording and deterministic output helpers."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import subprocess
import tempfile
import time
from bisect import bisect_right
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.sync_api import CDPSession, Page


def resample_indices(timestamps: list[float], *, duration: float, fps: int) -> list[int]:
    """Choose the last available frame at each CFR sample, holding the edges."""
    if not timestamps or fps <= 0 or duration <= 0:
        raise ValueError("frames, positive duration and positive fps are required")
    if any(b < a for a, b in zip(timestamps, timestamps[1:])):
        raise ValueError("frame timestamps must be ordered")
    return [max(0, bisect_right(timestamps, n / fps) - 1)
            for n in range(max(1, math.ceil(duration * fps)))]


def cache_key(fixture: Path, assets: Path) -> str:
    """Hash file names and contents, not timestamps, including the fixture."""
    digest = hashlib.sha256()
    def add(name: str, data: bytes) -> None:
        encoded = name.encode()
        digest.update(len(encoded).to_bytes(8, 'big'))
        digest.update(encoded)
        digest.update(len(data).to_bytes(8, 'big'))
        digest.update(data)
    add('fixture', fixture.read_bytes())
    for path in sorted(p for p in assets.rglob('*') if p.is_file()):
        add(path.relative_to(assets).as_posix(), path.read_bytes())
    return digest.hexdigest()


def output_directory(root: Path, fixture: str, theme: str | None = None) -> Path:
    """Return the default directory or an isolated theme override directory."""
    for value in (fixture, theme):
        if value is not None and (not value or value in ('.', '..') or '/' in value or '\\' in value):
            raise ValueError('invalid output name')
    return root / (fixture if theme is None else f'{fixture}-{theme}')


class ScreencastRecorder:
    """Record one clip. Call ready before start; stop while the page is alive."""

    def __init__(self, output: Path, *, fps: int = 30, max_spool_bytes: int = 512 * 1024 * 1024):
        if fps <= 0 or max_spool_bytes <= 0:
            raise ValueError('fps and spool limit must be positive')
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
        self.marks: dict[str, float] = {}

    def ready(self, page: Page) -> None:
        self.page = page

    def step(self, page: Page, kind: str) -> None:
        if page is not self.page:
            raise ValueError('recorder attached to a different page')
        if self._error:
            raise RuntimeError('screencast failed') from self._error

    def start(self) -> None:
        if self.page is None or self.session is not None:
            raise RuntimeError('recorder is not ready or is already recording')
        self.output.parent.mkdir(parents=True, exist_ok=True)
        self._spool = tempfile.TemporaryDirectory(prefix='webshots-')
        self._frames = []
        self._bytes = 0
        self._error = None
        self.marks = {}
        self._started = time.time()
        try:
            self._store(self._started, self.page.screenshot(type='jpeg', quality=90))
            self.session = self.page.context.new_cdp_session(self.page)
            self.session.on('Page.screencastFrame', self._on_frame)
            self.session.send('Page.startScreencast', {'format': 'jpeg', 'quality': 90})
        except BaseException:
            self.close()
            raise

    def _store(self, timestamp: float, data: bytes) -> None:
        if self._spool is None:
            raise RuntimeError('recording is not active')
        if self._bytes + len(data) > self.max_spool_bytes:
            raise RuntimeError('screencast spool limit exceeded')
        path = Path(self._spool.name) / f'{len(self._frames):08d}.jpg'
        path.write_bytes(data)
        self._bytes += len(data)
        self._frames.append((max(timestamp, self._frames[-1][0]) if self._frames else timestamp, path))

    def _on_frame(self, event: dict) -> None:
        try:
            if self._error is None:
                self._store(float(event['metadata']['timestamp']), base64.b64decode(event['data']))
        except Exception as exc:
            self._error = exc
        finally:
            try:
                if self.session is not None:
                    self.session.send('Page.screencastFrameAck', {'sessionId': event['sessionId']})
            except Exception as exc:
                self._error = self._error or exc

    def mark(self, name: str) -> float:
        if self.session is None:
            raise RuntimeError('recording is not active')
        if name in self.marks:
            raise ValueError(f'duplicate marker: {name}')
        value = max(0.0, time.time() - self._started)
        self.marks[name] = value
        return value

    def stop(self) -> dict[str, float]:
        if self.session is None:
            raise RuntimeError('recording is not active')
        duration = max(time.time() - self._started, 1 / self.fps)
        try:
            self.session.send('Page.stopScreencast')
            if self._error:
                raise RuntimeError('screencast failed') from self._error
            timestamps = [t - self._started for t, _ in self._frames]
            indices = resample_indices(timestamps, duration=duration, fps=self.fps)
            with tempfile.TemporaryFile() as errors:
                process = subprocess.Popen(
                    ['ffmpeg', '-y', '-loglevel', 'error', '-f', 'image2pipe',
                     '-framerate', str(self.fps), '-vcodec', 'mjpeg', '-i', 'pipe:0',
                     '-an', '-c:v', 'libx264', '-crf', '16', '-pix_fmt', 'yuv420p',
                     '-r', str(self.fps), str(self.output)],
                    stdin=subprocess.PIPE, stderr=errors,
                )
                try:
                    assert process.stdin is not None
                    for index in indices:
                        process.stdin.write(self._frames[index][1].read_bytes())
                    process.stdin.close()
                    if process.wait() != 0:
                        raise RuntimeError('ffmpeg failed')
                except BaseException:
                    process.kill()
                    process.wait()
                    raise
            (self.output.parent / 'markers.json').write_text(json.dumps(self.marks, indent=2) + '\n')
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
