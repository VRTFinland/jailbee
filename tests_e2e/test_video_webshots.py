"""Frame-stepped video scenes show webshot markers at their spoken anchors."""

from __future__ import annotations

import subprocess
from pathlib import Path
from urllib.parse import urlencode

import pytest
from playwright.sync_api import Page

from tests_e2e.browser_errors import BrowserErrors


def test_video_preview_seeks_forward_and_backward_at_word_anchor(
    tmp_path: Path, page: Page, browser_errors: BrowserErrors
) -> None:
    clip = tmp_path / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=red:s=64x64:r=10:d=1",
            "-f",
            "lavfi",
            "-i",
            "color=blue:s=64x64:r=10:d=1",
            "-f",
            "lavfi",
            "-i",
            "color=green:s=64x64:r=10:d=1",
            "-filter_complex",
            "[0:v][1:v][2:v]concat=n=3:v=1:a=0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(clip),
        ],
        check=True,
    )
    runtime = (Path(__file__).resolve().parents[1] / "website/video/lib/runtime.js").as_uri()
    scene = tmp_path / "scene.html"
    scene.write_text(f'''<video id="v" muted></video><script src="{runtime}"></script>
<script>JB.scene(({{webclip, word}}) => webclip('#v', {{src: '{clip.as_uri()}',
markers: {{ask: 1.5}}, fixture: 'story'}}, {{marker: 'ask', at: word('asks')}}));</script>''')
    page.goto(scene.as_uri() + "?" + urlencode({"speech": "0.5", "words": '[["asks",2,2.3]]'}))
    page.wait_for_function("JB.isReady")

    for scene_time, channel in [(0.0, 0), (0.0, 0), (3.5, 1), (2.5, 2), (2.5, 2), (0.0, 0)]:
        page.evaluate("async t => await JB.seek(t)", scene_time)
        frame = tmp_path / "frame.png"
        page.locator("video").screenshot(path=str(frame))
        pixels = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(frame), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            check=True,
            capture_output=True,
        ).stdout
        assert pixels[channel] > (90 if channel == 1 else 200)
        assert pixels[(channel + 2) % 3] < 40
    assert page.evaluate(
        "async () => { await JB.seek(2.5); return document.querySelector('video').currentTime; }"
    ) == pytest.approx(1.5)
    browser_errors.assert_clean()
