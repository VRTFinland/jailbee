from website.webshots.recording import cache_key, output_directory, resample_indices


def test_cache_tracks_content_and_theme_directories(tmp_path):
    fixture = tmp_path / 'fixture.yaml'
    fixture.write_text('one')
    assets = tmp_path / 'assets'
    assets.mkdir()
    asset = assets / 'app.js'
    asset.write_text('first')
    original = cache_key(fixture, assets)
    asset.write_text('second')
    assert cache_key(fixture, assets) != original
    assert output_directory(tmp_path, 'story') != output_directory(tmp_path, 'story', 'dark')


def test_resampling_holds_first_and_last_frames():
    assert resample_indices([0.2, 0.7], duration=1.0, fps=4) == [0, 0, 0, 1]
