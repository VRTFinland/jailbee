"""Frame-stepped webshot runtime smoke test with generated media."""
from pathlib import Path
import subprocess
from urllib.parse import urlencode

import pytest


def test_webshot_preview_shows_the_marker_at_the_spoken_word(tmp_path: Path) -> None:
    playwright = pytest.importorskip("playwright.sync_api")
    clip = tmp_path / "clip.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
        "color=red:s=64x64:r=10:d=1", "-f", "lavfi", "-i",
        "color=blue:s=64x64:r=10:d=1", "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip),
    ], check=True)
    runtime = (Path(__file__).resolve().parents[1] / "website/video/lib/runtime.js").as_uri()
    page_file = tmp_path / "scene.html"
    page_file.write_text(f'''<video id="v" muted></video><script src="{runtime}"></script>
<script>JB.scene(({{webclip, word}}) => webclip('#v', {{src: '{clip.as_uri()}',
markers: {{ask: 1.5}}, fixture: 'story'}}, {{marker: 'ask', at: word('asks')}}));</script>''')
    url = page_file.as_uri() + "?" + urlencode({"speech": "0.5", "words": '[["asks",2,2.3]]'})
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/opt/google/chrome/chrome", args=["--no-sandbox"])
        page = browser.new_page()
        page.goto(url)
        page.wait_for_function("JB.isReady")
        page.evaluate("async () => { await JB.seek(0); await JB.seek(0); await JB.seek(2.5); await JB.seek(0); await JB.seek(2.5); await JB.seek(2.5); }")
        assert page.evaluate("document.querySelector('video').currentTime") == pytest.approx(1.5)
        image = tmp_path / "frame.png"
        page.locator("video").screenshot(path=str(image))
        result = subprocess.run(["ffmpeg", "-v", "error", "-i", str(image), "-f", "rawvideo",
                                 "-pix_fmt", "rgb24", "-"], check=True, capture_output=True)
        red, green, blue = result.stdout[:3]
        assert blue > 200 and red < 40
        browser.close()
