from website.webshots.recording import (
    cache_key,
    logical_timestamps,
    output_directory,
    resample_indices,
)


def test_irregular_and_static_capture_resamples_at_cfr():
    assert resample_indices([0.0], duration=1, fps=4) == [0, 0, 0, 0]
    assert resample_indices([0.0, 0.24, 0.81], duration=1, fps=4) == [0, 1, 1, 1]


def test_capture_timestamps_follow_explicit_step_timeline():
    assert logical_timestamps([100, 101, 102, 103], [(100, 0), (102, 1), (103, 1)]) == [
        0,
        0.5,
        1,
        1,
    ]


def test_cache_tracks_content_and_theme_directories(tmp_path):
    fixture = tmp_path / "fixture.yaml"
    fixture.write_text("one")
    assets = tmp_path / "assets"
    assets.mkdir()
    asset = assets / "app.js"
    asset.write_text("first")
    original = cache_key(fixture, assets)
    asset.write_text("second")
    assert cache_key(fixture, assets) != original
    assert output_directory(tmp_path, "story") != output_directory(tmp_path, "story", "dark")


def test_cache_tracks_capture_sources_and_fps(tmp_path):
    fixture = tmp_path / "fixture.yaml"
    fixture.write_text("fixture")
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "index.html").write_text("app")
    sources = tmp_path / "sources"
    for name in (
        "website/webshots/runner.py",
        "website/webshots/cursor.js",
        "website/shots/fixture.py",
        "src/jailbee/web/nested/server.py",
    ):
        path = sources / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("initial")
    original = cache_key(fixture, assets, source_root=sources, fps=30)
    assert cache_key(fixture, assets, source_root=sources, fps=24) != original
    for path in sources.rglob("*"):
        if path.is_file():
            path.write_text("changed")
            assert cache_key(fixture, assets, source_root=sources, fps=30) != original
            path.write_text("initial")


def test_resampling_holds_first_and_last_frames():
    assert resample_indices([0.2, 0.7], duration=1.0, fps=4) == [0, 0, 0, 1]
