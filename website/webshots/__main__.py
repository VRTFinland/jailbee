"""Render web fixtures from the shared shots directory."""

from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path

import yaml

from website.shots.fixture import load_world
from website.webshots.fixture import parse_web
from website.webshots.recording import ScreencastRecorder, cache_key, output_directory
from website.webshots.runner import NullRecorder, RunOptions, run

ROOT = Path(__file__).resolve().parents[2]


def positive_fps(value: str) -> int:
    try:
        fps = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("fps must be a positive integer") from exc
    if fps <= 0 or str(fps) != value:
        raise argparse.ArgumentTypeError("fps must be a positive integer")
    return fps


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m website.webshots")
    parser.add_argument("fixtures", nargs="*", type=Path)
    parser.add_argument("--out", type=Path, default=ROOT / ".local/webshots")
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--theme", choices=("light", "dark", "eink"))
    parser.add_argument("--fps", type=positive_fps, default=30)
    args = parser.parse_args()
    fixtures = args.fixtures or sorted((ROOT / "website/shots/fixtures").glob("*.yaml"))
    for fixture in fixtures:
        raw = yaml.safe_load(fixture.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or "web" not in raw:
            continue
        web = parse_web(raw["web"])
        if args.theme is not None:
            web = replace(web, theme=args.theme)
        output = output_directory(args.out, fixture.stem, args.theme)
        recording = any(kind == "record_start" for kind, _ in web.steps) and not args.serve
        recorder = (
            ScreencastRecorder(output / "clip.mp4", fps=args.fps) if recording else NullRecorder()
        )
        if recording:
            output.mkdir(parents=True, exist_ok=True)
            for name in ("cache-key", "clip.mp4", "markers.json"):
                (output / name).unlink(missing_ok=True)
        result = run(load_world(fixture), RunOptions(web, output, serve=args.serve), recorder)
        if recording and (output / "clip.mp4").is_file() and (output / "markers.json").is_file():
            from jailbee.web.assets import default_static_dir

            (output / "cache-key").write_text(
                cache_key(fixture, default_static_dir(), fps=args.fps) + "\n"
            )
        for still in result.stills:
            print(still)


if __name__ == "__main__":
    main()
