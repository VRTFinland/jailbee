"""Resolve video scene webshots without importing the browser harness."""

from __future__ import annotations

import importlib.util
import json
import math
import subprocess
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "website/shots/fixtures"
ASSETS = ROOT / "src/jailbee/web/static"
CACHE = ROOT / ".local/webshots"


def _recording():
    # This module has no runtime Playwright dependency; load it independently of
    # the project package when render.py runs with its inline dependencies.
    spec = importlib.util.spec_from_file_location(
        "webshot_recording", ROOT / "website/webshots/recording.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def regenerate(fixture: Path, root: Path) -> None:
    subprocess.run(
        [
            "uv",
            "run",
            "--group",
            "e2e",
            "python",
            "-m",
            "website.webshots",
            "--out",
            str(root),
            str(fixture),
        ],
        cwd=ROOT,
        check=True,
    )


def build_assets() -> None:
    subprocess.run(["make", "web"], cwd=ROOT, check=True)


def resolve(
    name: str,
    *,
    fixtures: Path = FIXTURES,
    assets: Path = ASSETS,
    root: Path = CACHE,
    regenerate: Callable[[Path, Path], None] = regenerate,
    build: Callable[[], None] = build_assets,
) -> dict:
    recording = _recording()
    out = recording.output_directory(root, name)
    fixture = fixtures / f"{name}.yaml"
    if not fixture.is_file():
        raise ValueError(f"webshot fixture '{name}' not found: {fixture}")
    if not (assets / "index.html").is_file():
        build()
        if not (assets / "index.html").is_file():
            raise ValueError(
                f"webshot '{name}': browser build did not produce {assets / 'index.html'}"
            )
    key = recording.cache_key(fixture, assets)
    clip, markers, stamp = out / "clip.mp4", out / "markers.json", out / "cache-key"
    if (
        not clip.is_file()
        or not markers.is_file()
        or not stamp.is_file()
        or stamp.read_text().strip() != key
    ):
        stamp.unlink(missing_ok=True)
        regenerate(fixture, root)
        if not clip.is_file() or not markers.is_file():
            raise ValueError(
                f"webshot '{name}': recording did not produce clip.mp4 and markers.json"
            )
        stamp.write_text(key + "\n")
    try:
        marks = json.loads(markers.read_text())
        if not isinstance(marks, dict) or any(
            not isinstance(k, str)
            or isinstance(v, bool)
            or not isinstance(v, (int, float))
            or not math.isfinite(v)
            or v < 0
            for k, v in marks.items()
        ):
            raise ValueError("expected marker names and numeric times")
    except (ValueError, OSError) as exc:
        raise ValueError(f"webshot '{name}': invalid markers.json: {exc}") from exc
    return {"src": clip.resolve().as_uri(), "markers": marks, "fixture": name, "key": key}


def resolve_params(value):
    if isinstance(value, str) and value.startswith("webshot:"):
        return resolve(value.removeprefix("webshot:"))
    if isinstance(value, dict):
        return {k: resolve_params(v) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve_params(v) for v in value]
    return value
