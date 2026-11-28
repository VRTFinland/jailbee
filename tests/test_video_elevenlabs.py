from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "website/video"))
import pipeline


def test_recorded_synthesis_returns_audio_and_words() -> None:
    import elevenlabs

    fixture = json.loads((ROOT / "tests/fixtures/elevenlabs/fixture-tts-tags-numbers.json").read_text())
    response = fixture["response"]
    response["audio_base64"] = "aGVsbG8="
    calls = []

    def post(url, headers, body):
        calls.append((url, headers, body))
        return response

    text = fixture["request"]["text"]
    audio, words = elevenlabs.synthesize(text, pipeline.TTS(), "secret", "hook", post=post)
    assert audio == b"hello"
    assert calls[0][1]["xi-api-key"] == "secret"
    assert calls[0][2]["text"] == text
    assert calls[0][0].endswith("/with-timestamps?output_format=mp3_44100_128")
    assert all("[" not in word.text and "]" not in word.text for word in words)
    assert any("1.8" in word.text for word in words)


def test_cache_and_preview_synthesis_use_one_response(tmp_path: Path, monkeypatch) -> None:
    import render

    monkeypatch.setattr(render.urllib.request, "urlopen", lambda *a, **kw: pytest.fail("network forbidden"))
    monkeypatch.setattr(render, "CACHE", tmp_path)
    monkeypatch.setattr(render, "api_key", lambda: "secret")
    calls = []
    def fake(text, settings, key, scene_id):
        calls.append(scene_id)
        return b"audio", [pipeline.Word("Hello", 0.0, 0.5)]
    monkeypatch.setattr(render, "synthesize_elevenlabs", fake, raising=False)
    scene = pipeline.Scene("a", tmp_path / "page.html", "Hello", ("main",))
    episode = pipeline.Episode("test", pipeline.TTS(), (scene,))
    render.ensure_clips(episode, [scene], dry_run=False)
    assert render.clip_path(episode, scene).suffix == ".mp3"
    assert render.clip_path(episode, scene).read_bytes() == b"audio"
    assert render.load_words(episode, scene)[0].text == "Hello"
    render.ensure_clips(episode, [scene], dry_run=False)
    assert calls == ["a"]


def test_new_cache_key_tracks_each_setting() -> None:
    from dataclasses import replace

    settings = pipeline.TTS()
    original = pipeline.cache_key(settings, "Hello")
    variants = [replace(settings, model="eleven_other"), replace(settings, voice_id="other"),
                replace(settings, stability=0.2), replace(settings, similarity=0.2),
                replace(settings, seed=43), replace(settings, output_format="mp3_22050_32")]
    assert all(pipeline.cache_key(item, "Hello") != original for item in variants)
    assert pipeline.cache_key(settings, "Hello!") != original


def test_api_error_names_scene_and_detail() -> None:
    import io
    import urllib.error
    import elevenlabs

    def post(url, headers, body):
        raise urllib.error.HTTPError(url, 400, "bad", {}, io.BytesIO(b'{"detail":"bad voice"}'))

    with pytest.raises(ValueError, match="hook.*bad voice"):
        elevenlabs.synthesize("Hello", pipeline.TTS(), "secret", "hook", post=post)


def test_new_schema_defaults_and_rejects_old_fields(tmp_path: Path) -> None:
    (tmp_path / "page.html").write_text("")
    path = tmp_path / "script.yaml"
    path.write_text("tts: {}\nscenes:\n  - id: a\n    page: page.html\n    narration: Hello\n    formats: [main]\n")
    episode = pipeline.load_episode(path)
    assert episode.tts.model == "eleven_v4"
    assert episode.tts.voice_id == "8GmsjNWRZ3Rk8VmRpvBZ"
    path.write_text(path.read_text().replace("tts: {}", "tts: {voice: marin}"))
    with pytest.raises(ValueError, match="voice_id"):
        pipeline.load_episode(path)
