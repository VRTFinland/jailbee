"""Recording output is a playable CFR clip on the logical step timeline."""

import json
import subprocess
import sys
import time
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
import yaml
from PIL import Image
from playwright.sync_api import Browser, Page

from website.shots.fixture import load_world
from website.webshots.fixture import parse_web
from website.webshots.recording import ScreencastRecorder
from website.webshots.runner import RunOptions, run


def test_real_recording_has_cfr_and_clip_relative_marks(tmp_path: Path, browser: Browser) -> None:
    fixture = Path(__file__).resolve().parents[1] / "website/shots/fixtures/web-home.yaml"
    web = parse_web(yaml.safe_load(fixture.read_text())["web"])
    web = replace(
        web,
        viewport=(640, 360),
        scale=2,
        cursor=[],
        steps=[
            ("goto", "/"),
            ("mark", "setup"),
            ("wait", 0.2),
            ("record_start", None),
            ("wait", 0.5),
            ("mark", "middle"),
            ("wait", 0.5),
            ("record_stop", None),
            ("mark", "teardown"),
            ("wait", 0.2),
        ],
    )
    clip = tmp_path / "clip.mp4"

    class TimedRecorder(ScreencastRecorder):
        def __init__(self, output: Path, *, fps: int) -> None:
            super().__init__(output, fps=fps)
            self.sizes: list[tuple[int, int]] = []

        def _store(self, timestamp: float, data: bytes) -> None:
            self.sizes.append(Image.open(BytesIO(data)).size)
            super()._store(timestamp, data)

        def step(self, page: Page, kind: str) -> None:
            super().step(page, kind)
            if kind == "record_start":
                page.evaluate("document.body.style.backgroundColor = 'rgb(10, 220, 10)'")

        def start(self, logical_time: float = 0.0) -> None:
            self.before_start = time.monotonic()
            super().start(logical_time)
            self.wall_start = time.monotonic()

        def stop(self, logical_time: float) -> dict[str, float]:
            self.wall_end = time.monotonic()
            return super().stop(logical_time)

    recorder = TimedRecorder(clip, fps=10)
    result = run(load_world(fixture), RunOptions(web, tmp_path, browser=browser), recorder)
    assert result.marks == json.loads((tmp_path / "markers.json").read_text())
    assert set(result.marks) == {"middle"}
    info = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=r_frame_rate,duration,codec_name,width,height",
                "-of",
                "json",
                str(clip),
            ]
        )
    )["streams"][0]
    assert info["codec_name"] == "h264"
    assert info["r_frame_rate"] == "10/1"
    stats = json.loads((tmp_path / "recording.json").read_text())
    assert recorder.wall_end - recorder.wall_start <= stats["wall_duration"]
    assert stats["wall_duration"] <= recorder.wall_end - recorder.before_start + 0.05
    assert 0 <= float(info["duration"]) - stats["wall_duration"] <= 0.11
    assert stats["logical_duration"] == 1.0
    assert stats["capture_count"] > 0
    assert len(recorder.sizes) > 1
    assert all(size == (1280, 720) for size in recorder.sizes)
    assert (info["width"], info["height"]) == (1280, 720)
    assert (
        0.5
        <= json.loads((tmp_path / "markers.json").read_text())["middle"]
        < stats["wall_duration"]
    )


def test_marker_frame_contains_delivered_change(tmp_path: Path, browser: Browser) -> None:
    fixture = Path(__file__).resolve().parents[1] / "website/shots/fixtures/web-home.yaml"
    web = replace(
        parse_web(yaml.safe_load(fixture.read_text())["web"]),
        viewport=(320, 200),
        scale=2,
        steps=[
            ("goto", "/"),
            ("record_start", None),
            ("mark", "changed"),
            ("wait", 0.3),
            ("record_stop", None),
        ],
        cursor=[],
    )

    class ChangeRecorder(ScreencastRecorder):
        def step(self, page: Page, kind: str) -> None:
            super().step(page, kind)
            if kind == "record_start":
                page.evaluate("""() => {
                    const el = document.createElement('div');
                    Object.assign(el.style, {
                        position: 'fixed', inset: '0', background: 'red', zIndex: '999999'
                    });
                    document.body.appendChild(el);
                }""")

    clip = tmp_path / "clip.mp4"
    result = run(
        load_world(fixture),
        RunOptions(web, tmp_path, browser=browser),
        ChangeRecorder(clip, fps=10),
    )
    marker = json.loads((tmp_path / "markers.json").read_text())["changed"]
    assert result.marks["changed"] == marker
    import math

    frame = subprocess.check_output(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-ss",
            str(math.ceil(marker * 10) / 10),
            "-i",
            str(clip),
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "-",
        ]
    )
    pixel = Image.open(BytesIO(frame)).convert("RGB").getpixel((10, 10))
    assert isinstance(pixel, tuple) and len(pixel) == 3
    red, green, blue = pixel
    assert red > 200 and green < 40 and blue < 40


def test_click_frame_contains_ring(tmp_path: Path, browser: Browser) -> None:
    fixture = Path(__file__).resolve().parents[1] / "website/shots/fixtures/web-home.yaml"
    web = replace(
        parse_web(yaml.safe_load(fixture.read_text())["web"]),
        viewport=(640, 360),
        scale=1,
        cursor=[],
        steps=[
            ("goto", "/"),
            ("record_start", None),
            ("click", {"role": "button", "name": "Quick settings"}),
            ("wait", 0.1),
            ("record_stop", None),
        ],
    )
    checked = []
    ring_pixel: list[tuple[int, int]] = []

    class RingRecorder(ScreencastRecorder):
        def _store(self, timestamp: float, data: bytes) -> None:
            self.latest = data
            super()._store(timestamp, data)

        def capture(self, *, force: bool = False) -> None:
            assert self.page is not None
            overlay = self.page.locator("[data-webshots-ring]")
            ring = overlay.bounding_box() if force and overlay.count() else None
            super().capture(force=force)
            if ring is not None:
                point = (round(ring["x"] + ring["width"] / 2), round(ring["y"] + 1))
                ring_pixel.append(point)
                pixel = Image.open(BytesIO(self.latest)).convert("RGB").getpixel(point)
                assert isinstance(pixel, tuple) and len(pixel) == 3
                red, green, blue = pixel
                assert red > 160 and 50 < green < 160 and blue < 100
                checked.append(True)

    clip = tmp_path / "clip.mp4"
    run(load_world(fixture), RunOptions(web, tmp_path, browser=browser), RingRecorder(clip, fps=10))
    assert checked == [True]
    # Verify the ring survives CFR sampling and H.264 encoding, not just the JPEG spool.
    frames = subprocess.check_output(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-i",
            str(clip),
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ]
    )
    stride = 640 * 360 * 3
    colors = [
        Image.frombytes("RGB", (640, 360), frames[start : start + stride]).getpixel(ring_pixel[0])
        for start in range(0, len(frames), stride)
    ]
    assert all(isinstance(color, tuple) and len(color) == 3 for color in colors)
    assert any(
        color[0] > 170 and 50 < color[1] < 160 and color[2] < 100
        for color in colors
        if isinstance(color, tuple)
    )


def test_still_during_recording_hides_then_restores_overlay(
    tmp_path: Path,
    browser: Browser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = Path(__file__).resolve().parents[1] / "website/shots/fixtures/web-home.yaml"
    web = replace(
        parse_web(yaml.safe_load(fixture.read_text())["web"]),
        viewport=(640, 360),
        scale=1,
        cursor=[],
        steps=[
            ("goto", "/"),
            ("record_start", None),
            ("click", {"role": "button", "name": "Quick settings"}),
            ("shot", "still"),
            ("record_stop", None),
        ],
    )
    screenshot = Page.screenshot
    observed = []

    def check_still(page: Page, **kwargs: Any) -> bytes:
        if str(kwargs.get("path", "")).endswith("still.png"):
            observed.append(True)
            assert not page.locator("[data-webshots-cursor]").is_visible()
            assert not page.locator("[data-webshots-ring]").is_visible()
        return screenshot(page, **kwargs)

    monkeypatch.setattr(Page, "screenshot", check_still)

    class ObserveRecorder(ScreencastRecorder):
        def step(self, page: Page, kind: str) -> None:
            super().step(page, kind)
            if kind == "shot":
                assert page.locator("[data-webshots-cursor]").is_visible()

    result = run(
        load_world(fixture),
        RunOptions(web, tmp_path, browser=browser),
        ObserveRecorder(tmp_path / "clip.mp4", fps=10),
    )
    assert observed == [True]
    assert result.stills == [tmp_path / "still.png"]


def test_theme_override_keeps_default_output(tmp_path: Path) -> None:
    fixture = Path(__file__).resolve().parents[1] / "website/shots/fixtures/web-home.yaml"
    raw = yaml.safe_load(fixture.read_text())
    raw["web"]["viewport"] = {"width": 640, "height": 360}
    raw["web"]["scale"] = 1
    raw["web"]["steps"] = [
        {"goto": "/"},
        {"record_start": None},
        {"wait": 0.2},
        {"record_stop": None},
    ]
    source = tmp_path / "story.yaml"
    source.write_text(yaml.safe_dump(raw))
    default = tmp_path / "out" / "story"
    default.mkdir(parents=True)
    (default / "clip.mp4").write_bytes(b"default")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "website.webshots",
            "--out",
            str(tmp_path / "out"),
            "--theme",
            "dark",
            "--fps",
            "10",
            str(source),
        ],
        check=True,
    )
    assert (default / "clip.mp4").read_bytes() == b"default"
    themed = tmp_path / "out" / "story-dark"
    assert all((themed / name).is_file() for name in ("clip.mp4", "markers.json", "cache-key"))
