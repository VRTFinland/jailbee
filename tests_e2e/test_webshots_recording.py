"""Recording output is a playable CFR clip on the logical step timeline."""

import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

from playwright.sync_api import Browser

import yaml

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
            ("wait", 0.2),
            ("record_start", None),
            ("wait", 0.5),
            ("mark", "middle"),
            ("wait", 0.5),
            ("record_stop", None),
            ("wait", 0.2),
        ],
    )
    clip = tmp_path / "clip.mp4"
    run(load_world(fixture), RunOptions(web, tmp_path, browser=browser), ScreencastRecorder(clip, fps=10))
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
    assert abs(float(info["duration"]) - 1.0) <= 0.1
    assert (info["width"], info["height"]) == (1280, 720)
    assert abs(json.loads((tmp_path / "markers.json").read_text())["middle"] - 0.5) <= 0.1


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
