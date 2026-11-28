"""Video webshot cache behavior without starting the browser harness."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "website" / "video"))
import webshots


def test_resolve_builds_missing_assets(tmp_path: Path) -> None:
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    (fixtures / "story.yaml").write_text("web: {}")
    assets = tmp_path / "assets"
    calls = []

    def build() -> None:
        calls.append("build")
        assets.mkdir()
        (assets / "index.html").write_text("built")

    def regenerate(source: Path, root: Path) -> None:
        out = root / source.stem
        out.mkdir(parents=True)
        (out / "clip.mp4").write_bytes(b"clip")
        (out / "markers.json").write_text("{}")

    webshots.resolve(
        "story",
        fixtures=fixtures,
        assets=assets,
        root=tmp_path / "cache",
        build=build,
        regenerate=regenerate,
    )
    assert calls == ["build"]


def test_resolve_regenerates_only_for_missing_or_changed_inputs(tmp_path: Path) -> None:
    fixtures = tmp_path / "fixtures"
    assets = tmp_path / "assets"
    fixtures.mkdir()
    assets.mkdir()
    fixture = fixtures / "story.yaml"
    fixture.write_text("web: {}")
    (assets / "index.html").write_text("app")
    asset = assets / "app.js"
    asset.write_text("one")
    calls = []

    def regenerate(source: Path, root: Path) -> None:
        calls.append(source)
        out = root / source.stem
        out.mkdir(parents=True, exist_ok=True)
        (out / "clip.mp4").write_bytes(b"clip")
        (out / "markers.json").write_text('{"ask": 1.5}')

    def resolve():
        return webshots.resolve(
            "story",
            fixtures=fixtures,
            assets=assets,
            root=tmp_path / "cache",
            regenerate=regenerate,
        )

    assert resolve()["markers"] == {"ask": 1.5}
    resolve()
    assert len(calls) == 1
    asset.write_text("two")
    resolve()
    fixture.write_text("web: {theme: light}")
    resolve()
    assert len(calls) == 3
    (tmp_path / "cache/story/markers.json").write_text('{"ask": NaN}')
    with pytest.raises(ValueError, match=r"story.*invalid markers"):
        resolve()
    with pytest.raises(ValueError, match="missing"):
        webshots.resolve(
            "missing",
            fixtures=fixtures,
            assets=assets,
            root=tmp_path / "cache",
            regenerate=regenerate,
        )
