"""Render web fixtures from the shared shots directory."""

from __future__ import annotations

import argparse
from pathlib import Path

import yaml

from website.shots.fixture import load_world
from website.webshots.fixture import parse_web
from website.webshots.runner import NullRecorder, RunOptions, run

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m website.webshots")
    parser.add_argument("fixtures", nargs="*", type=Path)
    parser.add_argument("--out", type=Path, default=ROOT / ".local/webshots")
    parser.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    fixtures = args.fixtures or sorted((ROOT / "website/shots/fixtures").glob("*.yaml"))
    for fixture in fixtures:
        raw = yaml.safe_load(fixture.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or "web" not in raw:
            continue
        result = run(load_world(fixture), RunOptions(parse_web(raw["web"]), args.out / fixture.stem, serve=args.serve), NullRecorder())
        for still in result.stills:
            print(still)


if __name__ == "__main__":
    main()
