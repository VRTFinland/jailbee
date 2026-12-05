"""Recording output is a playable CFR clip on the logical step timeline."""

import asyncio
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
from PIL import Image, ImageChops, ImageFilter, ImageStat
from playwright.sync_api import Browser, Page

from jailbee.web.routes.ws_routes import _Outbox
from website.shots.fixture import load_world
from website.webshots.fixture import parse_web
from website.webshots.recording import FrameRecorder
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

    class TimedRecorder(FrameRecorder):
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
    assert float(info["duration"]) == pytest.approx(1.0)
    assert result.marks == {"middle": 0.5}
    assert stats["capture_count"] == 10
    assert stats["logical_duration"] == 1.0
    assert stats["capture_count"] > 0
    assert len(recorder.sizes) > 1
    assert all(size == (1280, 720) for size in recorder.sizes)
    assert (info["width"], info["height"]) == (1280, 720)
    assert (
        0.5
        <= json.loads((tmp_path / "markers.json").read_text())["middle"]
        < stats["playback_duration"]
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

    class ChangeRecorder(FrameRecorder):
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

    class RingRecorder(FrameRecorder):
        def _store(self, timestamp: float, data: bytes) -> None:
            self.latest = data
            super()._store(timestamp, data)

        def capture(self) -> None:
            assert self.page is not None
            overlay = self.page.locator("[data-webshots-ring]")
            ring = overlay.bounding_box() if overlay.count() else None
            super().capture()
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
    assert checked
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

    class ObserveRecorder(FrameRecorder):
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


@pytest.mark.parametrize("viewport", [(390, 844), (1920, 1080)])
def test_capture_and_encode_delay_cannot_change_scene_frames(
    tmp_path: Path,
    browser: Browser,
    monkeypatch: pytest.MonkeyPatch,
    viewport: tuple[int, int],
) -> None:
    fixture = Path(__file__).resolve().parents[1] / "website/shots/fixtures/web-home.yaml"
    web = replace(
        parse_web(yaml.safe_load(fixture.read_text())["web"]),
        viewport=viewport,
        scale=2,
        cursor=[],
        steps=[
            ("goto", "/"),
            ("record_start", None),
            ("mark", "first"),
            ("wait", 0.3),
            ("mark", "middle"),
            ("wait", 0.3),
            ("mark", "last"),
            ("record_stop", None),
        ],
    )
    samples: list[list[Any]] = []
    delay = 0.0

    class Observe(FrameRecorder):
        def step(self, page: Page, kind: str) -> None:
            if kind == "record_start":
                page.evaluate("""() => {
                    window.frameSamples = []; window.ticks = 0;
                    setInterval(() => ticks++, 100);
                    const style = document.createElement('style');
                    // The probe has its own permitted CSS, not an application style change.
                    const box = document.createElement('div'); box.id = 'clock-probe';
                    Object.assign(box.style, {position:'fixed', top:'0', left:'0',
                        width:'40px', height:'40px', background:'red', zIndex:'999999'});
                    document.body.append(box);
                    box.animate([{transform:'translateX(0)'}, {transform:'translateX(120px)'}],
                        {duration:600, fill:'both'});
                    function frame(t) { frameSamples.push(t); requestAnimationFrame(frame); }
                    requestAnimationFrame(frame);
                }""")

        def capture(self) -> None:
            assert self.page is not None
            samples[-1].append(
                self.page.evaluate("""() => ({
                time:performance.now(), date:Date.now(), ticks,
                raf:[...frameSamples],
                // Viewport pixels under the default interface scale (root zoom);
                // the probe's own CSS pixels are the scene clock's units.
                x:document.querySelector('#clock-probe').getBoundingClientRect().x
                    / (parseFloat(getComputedStyle(document.documentElement).zoom) || 1)
            })""")
            )
            time.sleep(delay)
            super().capture()

    original_popen = subprocess.Popen

    def slow_encoder(*args: Any, **kwargs: Any) -> Any:
        time.sleep(delay * 3)
        return original_popen(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", slow_encoder)
    original_send = _Outbox.send

    async def slow_send(self: Any, message: Any, *, exclude_none: bool = False) -> None:
        await asyncio.sleep(delay * 4)
        await original_send(self, message, exclude_none=exclude_none)

    monkeypatch.setattr(_Outbox, "send", slow_send)
    results = []
    decoded = []
    for index in range(2):
        delay = index * 0.08
        output = tmp_path / str(index)
        samples.append([])
        results.append(
            run(
                load_world(fixture),
                RunOptions(web, output, browser=browser),
                Observe(output / "clip.mp4", fps=10),
            )
        )
        decoded.append(
            subprocess.check_output(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-i",
                    str(output / "clip.mp4"),
                    "-f",
                    "rawvideo",
                    "-pix_fmt",
                    "rgb24",
                    "-",
                ]
            )
        )
    assert results[0].marks == results[1].marks == {"first": 0, "middle": 0.3, "last": 0.6}
    assert samples[0] == samples[1]
    assert [s["ticks"] for s in samples[0]] == [0, 1, 2, 3, 4, 5, 6]
    assert [s["x"] for s in samples[0]] == pytest.approx([0, 20, 40, 60, 80, 100, 120])
    assert len(samples[0]) == 7  # Endpoint marker owns a real final frame.
    assert decoded[0] == decoded[1]


def test_question_marker_decodes_at_narrated_word(tmp_path: Path, browser: Browser) -> None:
    from urllib.parse import urlencode

    fixture = Path(__file__).resolve().parents[1] / "website/shots/fixtures/web-phone-story.yaml"
    web = parse_web(yaml.safe_load(fixture.read_text())["web"])
    web = replace(
        web,
        cursor=[],
        steps=[
            ("goto", "/repos/harbor/sessions/claude/33333333-3333-4333-8333-333333333333"),
            ("record_start", None),
            ("wait", 0.2),
            next(step for step in web.steps if step[0] == "append"),
            ("mark", "asks"),
            ("shot", "question"),
            ("wait", 0.3),
            ("record_stop", None),
        ],
    )
    clip = tmp_path / "clip.mp4"

    class QuestionRecorder(FrameRecorder):
        def step(self, page: Page, kind: str) -> None:
            if kind == "mark":
                assert (
                    page.locator("article.transcript")
                    .get_by_text("How should we handle duplicate email addresses?", exact=False)
                    .is_visible()
                )
                assert page.get_by_role(
                    "button", name="Message agent, 1 pending question"
                ).is_visible()

    result = run(
        load_world(fixture),
        RunOptions(web, tmp_path, browser=browser),
        QuestionRecorder(clip, fps=10),
    )
    assert result.marks == {"asks": 0.2}
    frame = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            "0.2",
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
    expected = Image.open(tmp_path / "question.png").convert("RGB")
    actual = Image.open(BytesIO(frame)).convert("RGB")
    assert actual.size == expected.size == (780, 1688)
    assert max(ImageStat.Stat(ImageChops.difference(actual, expected)).mean) < 4

    runtime = (Path(__file__).resolve().parents[1] / "website/video/lib/runtime.js").as_uri()
    scene = tmp_path / "scene.html"
    scene.write_text(f'''<style>body{{margin:0}}video{{width:390px;height:844px}}</style>
<video id="v" muted></video><script src="{runtime}"></script>
<script>JB.scene(({{webclip, word}}) => webclip('#v', {{src: '{clip.as_uri()}',
markers: {{asks: 0.2}}, fixture: 'question'}}, {{marker: 'asks', at: word('asks')}}));</script>''')
    page = browser.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2)
    try:
        page.goto(scene.as_uri() + "?" + urlencode({"speech": "0", "words": '[["asks",2,2.3]]'}))
        page.wait_for_function("JB.isReady")
        for t, clip_time in [(2.0, 0.2), (0.0, 0), (2.0, 0.2)]:
            page.evaluate("async t => await JB.seek(t)", t)
            assert page.locator("video").evaluate("v => v.currentTime") == pytest.approx(clip_time)
        image = Image.open(
            BytesIO(page.locator("video").screenshot(path=str(tmp_path / "narrated.png")))
        ).convert("RGB")
        # Browser video color management differs from PNG. Question glyph edges
        # distinguish the delivered question frame without testing decoder primaries.
        crop = (0, 470, 780, 760)
        edges = [
            im.crop(crop).convert("L").filter(ImageFilter.FIND_EDGES) for im in (image, expected)
        ]
        assert ImageStat.Stat(ImageChops.difference(*edges)).mean[0] < 3
    finally:
        page.close()


@pytest.mark.parametrize("story", ["phone", "desktop"])
def test_production_story_pacing_survives_slow_capture(
    tmp_path: Path,
    browser: Browser,
    story: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = Path(__file__).resolve().parents[1] / f"website/shots/fixtures/web-{story}-story.yaml"
    web = parse_web(yaml.safe_load(fixture.read_text())["web"])
    delay = 0.0
    snapshots: list[list[Any]] = []

    class Observe(FrameRecorder):
        def capture(self) -> None:
            time.sleep(delay)
            super().capture()

        def step(self, page: Page, kind: str) -> None:
            if kind in ("append", "type", "send", "reply"):
                snapshots[-1].append(
                    page.evaluate("""() => ({
                    now: Date.now(), performance: performance.now(),
                    text: document.querySelector('article.transcript')?.textContent,
                    cursor: document.querySelector('[data-webshots-cursor]')?.style.transform,
                    scroll: scrollY,
                    input: document.querySelector('textarea')?.value,
                })""")
                )

    original_send = _Outbox.send

    async def slow_send(self: Any, message: Any, *, exclude_none: bool = False) -> None:
        await asyncio.sleep(delay)
        await original_send(self, message, exclude_none=exclude_none)

    monkeypatch.setattr(_Outbox, "send", slow_send)
    results = []
    frames = []
    for index in range(2):
        delay = index * 0.2
        output = tmp_path / str(index)
        snapshots.append([])
        results.append(
            run(
                load_world(fixture),
                RunOptions(web, output, browser=browser),
                Observe(output / "clip.mp4", fps=5),
            )
        )
        marker = results[-1].marks["asks"]
        frames.append(
            subprocess.check_output(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-ss",
                    str(marker),
                    "-i",
                    str(output / "clip.mp4"),
                    "-frames:v",
                    "1",
                    "-f",
                    "rawvideo",
                    "-pix_fmt",
                    "rgb24",
                    "-",
                ]
            )
        )
        stats = json.loads((output / "recording.json").read_text())
        assert stats["capture_count"] == round(stats["playback_duration"] * 5)
        assert stats["logical_duration"] == pytest.approx(
            # Answer send now has separate arm and confirm clicks, each with
            # one visible cursor move (18 frames of 20 ms).
            9.24826828515032 if story == "phone" else 8.88826828515032
        )
    assert results[0].marks == results[1].marks
    assert snapshots[0] == snapshots[1]
    assert frames[0] == frames[1]
    hashes = [
        subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(tmp_path / str(i) / "clip.mp4"),
                "-f",
                "framemd5",
                "-",
            ]
        )
        for i in (0, 1)
    ]
    assert hashes[0] == hashes[1]


def test_failed_capture_cleans_spool_and_browser(tmp_path: Path, browser: Browser) -> None:
    fixture = Path(__file__).resolve().parents[1] / "website/shots/fixtures/web-home.yaml"
    web = replace(
        parse_web(yaml.safe_load(fixture.read_text())["web"]),
        cursor=[],
        steps=[("goto", "/"), ("record_start", None), ("wait", 0.2), ("record_stop", None)],
    )

    class Failure(FrameRecorder):
        def start(self, logical_time: float = 0) -> None:
            super().start(logical_time)
            assert self._spool is not None
            self.spool_path = Path(self._spool.name)
            self.closed_active = False

        def capture(self) -> None:
            super().capture()
            raise RuntimeError("capture failed after spool write")

        def close(self) -> None:
            if self._spool is not None:
                self.closed_active = True
            super().close()

    (tmp_path / "clip.mp4").write_bytes(b"stale clip")
    recorder = Failure(tmp_path / "clip.mp4")
    with pytest.raises(RuntimeError, match="capture failed"):
        run(load_world(fixture), RunOptions(web, tmp_path, browser=browser), recorder)
    assert not recorder.spool_path.exists()
    assert recorder.closed_active
    assert recorder._spool is None
    assert not (tmp_path / "clip.mp4").exists()
    assert browser.contexts == []


def test_endpoint_quantization_runs_callbacks_at_the_output_frame(
    tmp_path: Path,
    browser: Browser,
) -> None:
    fixture = Path(__file__).resolve().parents[1] / "website/shots/fixtures/web-home.yaml"
    web = replace(
        parse_web(yaml.safe_load(fixture.read_text())["web"]),
        cursor=[],
        viewport=(320, 200),
        scale=1,
        steps=[
            ("goto", "/"),
            ("wait", 0.2),
            ("goto", "/repos/harbor"),
            ("record_start", None),
            ("wait", 0.05),
            ("mark", "last"),
            ("record_stop", None),
        ],
    )

    class End(FrameRecorder):
        def ready(self, page: Page) -> None:
            super().ready(page)
            page.add_init_script(
                "document.addEventListener('DOMContentLoaded', "
                "() => {window.bootTime = Date.now()}); "
                "addEventListener('hashchange', () => {window.bootTime = Date.now()})"
            )

        def step(self, page: Page, kind: str) -> None:
            if kind == "record_start":
                assert page.evaluate("window.bootTime") == 1795348800200
                page.evaluate("""() => {
                    window.order = [];
                    requestAnimationFrame(() => {order.push('first');
                        Promise.resolve().then(() => { order.push('microtask');
                            Promise.resolve().then(() => order.push('nested')); });});
                    requestAnimationFrame(() => order.push('second'));
                }""")

        def capture(self) -> None:
            assert self.page is not None
            if self.next_frame > 0.2:
                assert self.page.evaluate("performance.now()") == pytest.approx(300)
                assert self.page.evaluate("order") == ["first", "microtask", "nested", "second"]
            super().capture()

    result = run(
        load_world(fixture),
        RunOptions(web, tmp_path, browser=browser),
        End(tmp_path / "clip.mp4", fps=10),
    )
    assert result.marks == {"last": 0.1}


def test_readiness_waits_for_response_body_without_advancing_time(
    tmp_path: Path, browser: Browser
) -> None:
    fixture = Path(__file__).resolve().parents[1] / "website/shots/fixtures/web-home.yaml"
    web = replace(
        parse_web(yaml.safe_load(fixture.read_text())["web"]),
        cursor=[],
        viewport=(320, 200),
        scale=1,
        steps=[
            ("goto", "/"),
            ("record_start", None),
            ("mark", "loaded"),
            ("wait", 0.1),
            ("record_stop", None),
        ],
    )

    class SlowBody(FrameRecorder):
        def ready(self, page: Page) -> None:
            super().ready(page)
            page.add_init_script("""(() => {
                const fetch = window.fetch.bind(window), realTimeout = window.setTimeout;
                window.fetch = async (...args) => {
                    if (!String(args[0]).endsWith('/body-probe')) return fetch(...args);
                    return new Response(new ReadableStream({start(controller) {
                        // The original timer remains a real readiness delay.
                        realTimeout(() => {
                            controller.enqueue(new TextEncoder().encode('{"done":true}'));
                            controller.close();}, 150);
                    }}), {headers:{'Content-Type':'application/json'}});
                };
            })()""")

        def step(self, page: Page, kind: str) -> None:
            if kind == "record_start":
                page.evaluate("""() => {
                    window.bodyDone = false;
                    fetch('/body-probe').then(r => r.json()).then(() => {window.bodyDone = true;});
                }""")
            if kind == "mark":
                assert page.evaluate("window.bodyDone") is True
                assert page.evaluate("performance.now()") == 0

    result = run(
        load_world(fixture),
        RunOptions(web, tmp_path, browser=browser),
        SlowBody(tmp_path / "clip.mp4", fps=10),
    )
    assert result.marks == {"loaded": 0}


def test_scroll_frames_follow_visible_viewport(tmp_path: Path, browser: Browser) -> None:
    fixture = Path(__file__).resolve().parents[1] / "website/shots/fixtures/web-home.yaml"
    web = replace(
        parse_web(yaml.safe_load(fixture.read_text())["web"]),
        viewport=(320, 200),
        scale=2,
        cursor=[],
        steps=[
            ("goto", "/"),
            ("record_start", None),
            ("scroll", {"target": {"css": "#destination"}, "duration": 0.5}),
            ("mark", "scrolled"),
            ("record_stop", None),
        ],
    )

    class Scroll(FrameRecorder):
        def step(self, page: Page, kind: str) -> None:
            if kind == "record_start":
                page.evaluate("""() => {
                    const sheet = document.createElement('div');
                    Object.assign(sheet.style, {position:'absolute',top:0,left:0,
                        height:'2000px',width:'320px',background:'red',zIndex:999999});
                    const dest = document.createElement('div'); dest.id='destination';
                    Object.assign(dest.style, {position:'absolute',top:'500px',
                        height:'600px',width:'320px',background:'blue'});
                    sheet.append(dest); document.body.append(sheet);
                }""")

    clip = tmp_path / "clip.mp4"
    result = run(
        load_world(fixture), RunOptions(web, tmp_path, browser=browser), Scroll(clip, fps=10)
    )
    assert result.marks == {"scrolled": 0.5}
    raw = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(clip), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    )
    stride = 640 * 400 * 3
    first = Image.frombytes("RGB", (640, 400), raw[:stride]).getpixel((300, 100))
    last = Image.frombytes("RGB", (640, 400), raw[-stride:]).getpixel((300, 100))
    assert isinstance(first, tuple) and isinstance(last, tuple)
    assert first[0] > 200 and first[2] < 40
    assert last[2] > 200 and last[0] < 40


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
