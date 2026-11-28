from __future__ import annotations

import importlib
import json
import socket
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "website/video"))
pipeline = importlib.import_module("pipeline")


@pytest.fixture(autouse=True)
def deny_network(monkeypatch):
    def deny(*args, **kwargs):
        pytest.fail("network forbidden")

    monkeypatch.setattr(urllib.request, "urlopen", deny)
    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(socket.socket, "connect_ex", deny)


def test_tagged_srt_and_rendered_words_exclude_directions(tmp_path: Path, monkeypatch) -> None:
    import render

    monkeypatch.setattr(render, "CACHE", tmp_path)
    scene = pipeline.Scene(
        "a", tmp_path / "page.html", "[excited]Hello[not a tag]world.", ("short",)
    )
    episode = pipeline.Episode("test", pipeline.TTS(), (scene,))
    path = render.words_path(episode, scene)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps([["Hello", 0.1, 0.4], ["world.", 0.8, 1.2]]))
    slots = pipeline.timeline([scene], {"a": 1.5}, pad=0, fade=0)
    assert "Hello world." in pipeline.captions(slots, {"a": 1.5})
    words = render.load_words(episode, scene)
    query = parse_qs(urlparse(render.scene_url(slots[0], 1.5, "short", words)).query)
    assert json.loads(query["words"][0]) == [["Hello", 0.1, 0.4], ["world.", 0.8, 1.2]]
    assert json.loads(query["groups"][0]) == [[["Hello", 0.1, 0.4], ["world.", 0.8, 1.2]]]


def test_bracket_rule_keeps_unmatched_and_outer_nested_brackets() -> None:
    heard = [
        pipeline.Word("Keep", 0, 1),
        pipeline.Word("[outer", 1, 2),
        pipeline.Word("end]", 2, 3),
        pipeline.Word("[open", 3, 4),
    ]
    words = pipeline.align_words("Keep [outer [inner] end] [open", heard)
    assert [word.text for word in words] == ["Keep", "[outer", "end]", "[open"]


def test_alignment_preserves_unmatched_brackets_and_original_times() -> None:
    import elevenlabs

    text = "Hi [aside] there [unfinished"
    chars = list(text)
    response = {
        "audio_base64": "",
        "alignment": {
            "characters": chars,
            "character_start_times_seconds": [i / 10 for i in range(len(chars))],
            "character_end_times_seconds": [(i + 1) / 10 for i in range(len(chars))],
        },
    }
    _, words = elevenlabs.synthesize(text, pipeline.TTS(), "key", "a", post=lambda *args: response)
    assert [(w.text, w.start, w.end) for w in words] == [
        ("Hi", 0.0, 0.2),
        ("there", 1.1, 1.6),
        ("[unfinished", 1.7, 2.8),
    ]


def test_recorded_synthesis_returns_audio_and_words() -> None:
    import elevenlabs

    fixture = json.loads(
        (ROOT / "tests/fixtures/elevenlabs/fixture-tts-tags-numbers.json").read_text()
    )
    response = fixture["response"]
    response["audio_base64"] = "aGVsbG8="
    calls = []

    def post(url, headers, body):
        calls.append((url, headers, body))
        return response

    text = fixture["request"]["text"]
    settings = pipeline.TTS(
        model="eleven_v3",
        voice_id="voice/id",
        stability=0.2,
        similarity=0.3,
        seed=99,
        output_format="mp3_22050_32",
    )
    audio, words = elevenlabs.synthesize(text, settings, "secret", "hook", post=post)
    assert (
        calls[0][0]
        == "https://api.elevenlabs.io/v1/text-to-speech/voice%2Fid/with-timestamps?output_format=mp3_22050_32"
    )
    assert calls[0][2] == {
        "text": text,
        "model_id": "eleven_v3",
        "seed": 99,
        "voice_settings": {"stability": 0.2, "similarity_boost": 0.3},
    }
    assert audio == b"hello"
    assert calls[0][1]["xi-api-key"] == "secret"
    assert calls[0][2]["text"] == text
    assert all("[" not in word.text and "]" not in word.text for word in words)
    assert any("1.8" in word.text for word in words)
    assert (words[0].text, words[0].start, words[0].end) == ("JailBee", 0.08, 0.56)
    assert (words[6].text, words[6].start, words[6].end) == ("Version", 2.4, 2.72)


def test_cache_and_preview_synthesis_use_one_response(tmp_path: Path, monkeypatch) -> None:
    import render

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


def test_continuity_uses_episode_neighbours_even_for_single_scene(
    tmp_path: Path, monkeypatch
) -> None:
    import elevenlabs
    import render

    monkeypatch.setattr(render, "CACHE", tmp_path)
    monkeypatch.setattr(render, "api_key", lambda: "secret")
    bodies = []

    def post(url, headers, body):
        bodies.append(body)
        return {
            "audio_base64": "",
            "alignment": {
                "characters": [],
                "character_start_times_seconds": [],
                "character_end_times_seconds": [],
            },
        }

    monkeypatch.setattr(
        render, "synthesize_elevenlabs", lambda *a, **kw: elevenlabs.synthesize(*a, **kw, post=post)
    )
    scenes = tuple(
        pipeline.Scene(str(i), tmp_path / "page", text, ("main",))
        for i, text in enumerate(
            ("a" * 55 + "[tag]" + "a" * 55, "middle", "b" * 55 + "[tag]" + "b" * 55)
        )
    )
    episode = pipeline.Episode("test", pipeline.TTS(), scenes)
    render.ensure_clips(episode, [scenes[1]], dry_run=False)
    assert bodies[0]["previous_text"] == "a" * 44 + " " + "a" * 55
    assert bodies[0]["next_text"] == "b" * 55 + " " + "b" * 44
    render.ensure_clips(episode, [scenes[0], scenes[2]], dry_run=False)
    assert "previous_text" not in bodies[1]
    assert "next_text" not in bodies[2]


def test_preview_synthesizes_only_selected_scene_with_context(tmp_path, monkeypatch):
    import argparse
    import types

    import elevenlabs
    import render

    monkeypatch.setattr(render, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(render, "OUT", tmp_path / "out")
    monkeypatch.setattr(render, "api_key", lambda: "secret")
    monkeypatch.setattr(render, "probe_duration", lambda path: 1.0)
    monkeypatch.setattr(render, "chrome", lambda: "fake")
    page = types.SimpleNamespace(evaluate=lambda *a: None, screenshot=lambda **kw: None)
    monkeypatch.setattr(render, "open_scene", lambda *a: page)
    browser = types.SimpleNamespace(close=lambda: None)
    playwright = types.SimpleNamespace(chromium=types.SimpleNamespace(launch=lambda **kw: browser))

    class Context:
        def __enter__(self):
            return playwright

        def __exit__(self, *args):
            pass

    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    api = types.ModuleType("playwright.sync_api")
    api.sync_playwright = lambda: Context()
    monkeypatch.setitem(sys.modules, "playwright.sync_api", api)
    calls = []

    def post(url, headers, body):
        calls.append(body)
        return {
            "audio_base64": "YQ==",
            "alignment": {
                "characters": list("middle"),
                "character_start_times_seconds": [0] * 6,
                "character_end_times_seconds": [1] * 6,
            },
        }

    monkeypatch.setattr(
        render, "synthesize_elevenlabs", lambda *a, **kw: elevenlabs.synthesize(*a, **kw, post=post)
    )
    scenes = tuple(
        pipeline.Scene(str(i), tmp_path / "page", text, ("main",))
        for i, text in enumerate(("[tag]previous", "middle", "next[tag]"))
    )
    episode = pipeline.Episode("test", pipeline.TTS(), scenes)
    render.command_preview(
        episode, argparse.Namespace(scene="1", format="main", at=0.0, scale=1, fps=30)
    )
    assert len(calls) == 1
    assert (calls[0]["text"], calls[0]["previous_text"], calls[0]["next_text"]) == (
        "middle",
        "previous",
        "next",
    )
    assert render.clip_path(episode, scenes[1]).read_bytes() == b"a"
    assert not render.clip_path(episode, scenes[0]).exists()
    assert not render.clip_path(episode, scenes[2]).exists()


def test_interrupted_regeneration_never_commits_words_before_audio(tmp_path, monkeypatch):
    import render

    monkeypatch.setattr(render, "CACHE", tmp_path)
    monkeypatch.setattr(render, "api_key", lambda: "secret")
    monkeypatch.setattr(
        render, "synthesize_elevenlabs", lambda *a, **kw: (b"new", [pipeline.Word("Hello", 0, 1)])
    )
    scene = pipeline.Scene("a", tmp_path / "page", "Hello", ("main",))
    episode = pipeline.Episode("test", pipeline.TTS(), (scene,))
    audio = render.clip_path(episode, scene)
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"old")
    original_replace = Path.replace

    def interrupt(path, target):
        if target == audio:
            raise OSError("interrupted")
        return original_replace(path, target)

    monkeypatch.setattr(Path, "replace", interrupt)
    with pytest.raises(OSError, match="interrupted"):
        render.ensure_clips(episode, [scene], dry_run=False)
    assert audio.read_bytes() == b"old"
    assert not render.words_path(episode, scene).exists()


def test_dry_run_lists_missing_scenes_and_estimates_cost(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    import render

    monkeypatch.setattr(render, "CACHE", tmp_path)
    monkeypatch.setattr(render, "api_key", lambda: pytest.fail("key must not be read"))
    scenes = tuple(
        pipeline.Scene(str(i), tmp_path / "page", text, ("main",))
        for i, text in enumerate(("cached", "[happy] Hello", "world"))
    )
    episode = pipeline.Episode("test", pipeline.TTS(), scenes)
    for path in (render.clip_path(episode, scenes[0]), render.words_path(episode, scenes[0])):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("cached")
    render.command_tts(episode, __import__("argparse").Namespace(dry_run=True))
    output = capsys.readouterr().out
    assert output.splitlines()[1:3] == ["tts: 1", "tts: 2"]
    assert "18 characters" in output
    assert "7.38" in output and "approx" in output.lower()


@pytest.mark.parametrize(
    "model,limit",
    [
        ("eleven_v3", 5000),
        ("eleven_multilingual_v2", 10000),
        ("eleven_flash_v2_5", 40000),
        ("eleven_flash_v2", 30000),
        ("eleven_multilingual_v1", 10000),
        ("eleven_english_sts_v2", 10000),
        ("eleven_english_sts_v1", 10000),
    ],
)
def test_model_limits_reject_overlong_text_before_post(model, limit) -> None:
    import elevenlabs

    def forbidden(*args):
        pytest.fail("paid request forbidden")

    settings = pipeline.TTS(model=model)
    elevenlabs.validate_length("x" * limit, settings, "hook")
    with pytest.raises(ValueError, match=f"hook.*{limit:,}.*{model}"):
        elevenlabs.synthesize("x" * (limit + 1), settings, "key", "hook", post=forbidden)


def test_overlong_scene_rejected_before_any_synthesis(tmp_path: Path, monkeypatch) -> None:
    import elevenlabs
    import render

    def forbidden(*args, **kwargs):
        pytest.fail("paid request forbidden")

    with pytest.raises(ValueError, match=r"long.*100,000"):
        elevenlabs.synthesize("x" * 100001, pipeline.TTS(), "key", "long", post=forbidden)
    monkeypatch.setattr(render, "CACHE", tmp_path)
    monkeypatch.setattr(render, "api_key", lambda: "key")
    monkeypatch.setattr(render, "synthesize_elevenlabs", forbidden)
    scenes = (
        pipeline.Scene("short", tmp_path / "page", "Hi", ("main",)),
        pipeline.Scene("long", tmp_path / "page", "x" * 100001, ("main",)),
    )
    episode = pipeline.Episode("test", pipeline.TTS(), scenes)
    with pytest.raises(SystemExit, match=r"long.*100,000"):
        render.ensure_clips(episode, scenes, dry_run=False)


@pytest.mark.parametrize("field", ["stability", "similarity"])
def test_cache_key_normalizes_numeric_settings(field) -> None:
    integer = pipeline.TTS(**{field: 1})
    decimal = pipeline.TTS(**{field: 1.0})
    assert pipeline.cache_key(integer, "Hello") == pipeline.cache_key(decimal, "Hello")


def test_new_cache_key_tracks_each_setting() -> None:
    from dataclasses import replace

    settings = pipeline.TTS()
    original = pipeline.cache_key(settings, "Hello")
    variants = [
        replace(settings, model="eleven_other"),
        replace(settings, voice_id="other"),
        replace(settings, stability=0.2),
        replace(settings, similarity=0.2),
        replace(settings, seed=43),
        replace(settings, output_format="mp3_22050_32"),
    ]
    assert all(pipeline.cache_key(item, "Hello") != original for item in variants)
    assert pipeline.cache_key(settings, "Hello!") != original


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError("DNS failed for secret"),
        TimeoutError("timed out: secret"),
        ConnectionResetError("connection reset: secret"),
    ],
)
def test_transport_error_names_scene_without_key(error) -> None:
    import elevenlabs

    def post(*args):
        raise error

    with pytest.raises(ValueError, match="TTS for hook failed:") as caught:
        elevenlabs.synthesize("Hello", pipeline.TTS(), "secret", "hook", post=post)
    assert "secret" not in str(caught.value)


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        {"alignment": None},
        {
            "alignment": {
                "characters": ["x"],
                "character_start_times_seconds": [],
                "character_end_times_seconds": [1],
            }
        },
        {
            "alignment": {
                "characters": [],
                "character_start_times_seconds": [],
                "character_end_times_seconds": [],
            },
            "audio_base64": "not base64!",
        },
    ],
)
def test_malformed_response_names_scene(payload) -> None:
    import elevenlabs

    with pytest.raises(ValueError, match="TTS for hook failed:"):
        elevenlabs.synthesize("Hello", pipeline.TTS(), "secret", "hook", post=lambda *a: payload)


@pytest.mark.parametrize("timestamp", [None, "0.5", True, float("nan"), float("inf"), -1, 10**400])
def test_invalid_alignment_timestamp_names_scene(timestamp) -> None:
    import elevenlabs

    payload = {
        "audio_base64": "",
        "alignment": {
            "characters": ["x"],
            "character_start_times_seconds": [timestamp],
            "character_end_times_seconds": [1],
        },
    }
    with pytest.raises(ValueError, match="TTS for hook failed:"):
        elevenlabs.synthesize("x", pipeline.TTS(), "key", "hook", post=lambda *a: payload)


@pytest.mark.parametrize("http_error", [False, True])
def test_interrupted_response_names_scene_without_key(http_error, monkeypatch) -> None:
    import http.client
    import io

    import elevenlabs

    class Interrupted(io.BytesIO):
        def read(self, *args):
            raise http.client.IncompleteRead(b"secret", 100)

    def open_response(request, **kwargs):
        if http_error:
            raise urllib.error.HTTPError(request.full_url, 400, "bad", {}, Interrupted())
        return Interrupted()

    monkeypatch.setattr(urllib.request, "urlopen", open_response)
    with pytest.raises(ValueError, match="TTS for hook failed:") as caught:
        elevenlabs.synthesize("Hello", pipeline.TTS(), "secret", "hook")
    assert "secret" not in str(caught.value)


def test_non_json_success_names_scene(monkeypatch) -> None:
    import io

    import elevenlabs

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(b"not JSON"))
    with pytest.raises(ValueError, match="TTS for hook failed:"):
        elevenlabs.synthesize("Hello", pipeline.TTS(), "secret", "hook")


def test_tag_between_adjacent_words_is_a_separator() -> None:
    import elevenlabs

    text = "Hello[pause]world"
    payload = {
        "audio_base64": "",
        "alignment": {
            "characters": list(text),
            "character_start_times_seconds": list(range(len(text))),
            "character_end_times_seconds": list(range(1, len(text) + 1)),
        },
    }
    _, words = elevenlabs.synthesize(text, pipeline.TTS(), "key", "hook", post=lambda *a: payload)
    assert words == [pipeline.Word("Hello", 0, 5), pipeline.Word("world", 12, 17)]
    assert pipeline.strip_tags("  Hello[pause]world  ") == "Hello world"


def test_alignment_items_can_contain_multiple_codepoints() -> None:
    import elevenlabs

    payload = {
        "audio_base64": "aGVsbG8=",
        "alignment": {
            "characters": ["é", "x", " ", "[pause]", "y"],
            "character_start_times_seconds": [0, 0.2, 0.4, 0.5, 0.8],
            "character_end_times_seconds": [0.2, 0.4, 0.5, 0.8, 1],
        },
    }
    audio, words = elevenlabs.synthesize(
        "éx [pause]y", pipeline.TTS(), "key", "hook", post=lambda *a: payload
    )
    assert audio == b"hello"
    assert words == [pipeline.Word("éx", 0, 0.4), pipeline.Word("y", 0.8, 1)]


def test_api_error_names_scene_and_detail() -> None:
    import io
    import urllib.error

    import elevenlabs

    def post(url, headers, body):
        raise urllib.error.HTTPError(url, 400, "bad", {}, io.BytesIO(b'{"detail":"bad voice"}'))

    with pytest.raises(ValueError, match=r"hook.*bad voice"):
        elevenlabs.synthesize("Hello", pipeline.TTS(), "secret", "hook", post=post)


@pytest.mark.parametrize(
    "body,expected",
    [
        (
            b'{"detail":{"message":"bad secret voice","status":"invalid"},"noise":"ignored"}',
            '"message": "bad [redacted] voice"',
        ),
        (("secret" + "x" * 2000).encode(), "[redacted]"),
        (b'{"noise":"private"}', "no detail in error response"),
        (b'["private"]', "no detail in error response"),
    ],
)
def test_http_error_detail_is_bounded_and_redacted(body, expected) -> None:
    import io

    import elevenlabs

    def post(url, headers, request_body):
        raise urllib.error.HTTPError(url, 400, "bad", {}, io.BytesIO(body))

    with pytest.raises(ValueError, match="TTS for hook failed: HTTP 400:") as caught:
        elevenlabs.synthesize("Hello", pipeline.TTS(), "secret", "hook", post=post)
    message = str(caught.value)
    assert expected in message
    assert "secret" not in message
    assert "noise" not in message
    assert len(message) <= 550
    assert caught.value.__suppress_context__


def test_null_tts_uses_defaults(tmp_path) -> None:
    (tmp_path / "page.html").write_text("")
    path = tmp_path / "script.yaml"
    path.write_text(
        "tts: null\nscenes:\n  - id: a\n    page: page.html\n"
        "    narration: Hello\n    formats: [main]\n"
    )
    assert pipeline.load_episode(path).tts == pipeline.TTS()


@pytest.mark.parametrize("model", ["eleven-v4", "eleven_v999"])
def test_unknown_elevenlabs_model_names_problem_before_fields(tmp_path, model) -> None:
    path = tmp_path / "script.yaml"
    path.write_text(f"tts: {{model: {model}, voice_id: voice}}\n")
    with pytest.raises(ValueError, match=f"unknown model {model}"):
        pipeline.load_episode(path)


def test_new_schema_defaults_and_rejects_old_fields(tmp_path: Path) -> None:
    (tmp_path / "page.html").write_text("")
    path = tmp_path / "script.yaml"
    path.write_text(
        "tts: {}\nscenes:\n  - id: a\n    page: page.html\n"
        "    narration: Hello\n    formats: [main]\n"
    )
    episode = pipeline.load_episode(path)
    assert episode.tts.model == "eleven_v4"
    assert episode.tts.voice_id == "8GmsjNWRZ3Rk8VmRpvBZ"
    assert (
        episode.tts.stability,
        episode.tts.similarity,
        episode.tts.seed,
        episode.tts.output_format,
    ) == (0.5, 0.75, 42, "mp3_44100_128")
    path.write_text(path.read_text().replace("tts: {}", "tts: {voice: marin}"))
    with pytest.raises(ValueError, match=r"voice_id"):
        pipeline.load_episode(path)


@pytest.mark.parametrize(
    "field,value",
    [
        ("model", None),
        ("model", " "),
        ("voice_id", None),
        ("voice_id", ""),
        ("stability", True),
        ("stability", float("nan")),
        ("stability", 1.1),
        ("similarity", "0.5"),
        ("similarity", -0.1),
        ("seed", True),
        ("seed", -1),
        ("seed", 4294967296),
        ("seed", 1.5),
        ("output_format", "pcm_44100"),
        ("output_format", "mp3_bogus"),
        ("unknown", 1),
    ],
)
def test_invalid_tts_settings_name_field(tmp_path, field, value):
    import yaml

    (tmp_path / "page.html").write_text("")
    path = tmp_path / "script.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "tts": {field: value},
                "scenes": [
                    {"id": "a", "page": "page.html", "narration": "Hello", "formats": ["main"]}
                ],
            }
        )
    )
    with pytest.raises(ValueError, match=field):
        pipeline.load_episode(path)


def test_legacy_rejects_unknown_settings(tmp_path):
    path = tmp_path / "script.yaml"
    path.write_text("tts: {model: tts-1, voice: v, instructions: i, seed: 1}\n")
    with pytest.raises(ValueError, match="seed"):
        pipeline.load_episode(path)


def test_removed_provider_cache_miss_fails_before_key(tmp_path: Path, monkeypatch) -> None:
    import render

    monkeypatch.setattr(render, "CACHE", tmp_path)
    monkeypatch.setattr(render, "api_key", lambda: pytest.fail("key must not be read"))
    scene = pipeline.Scene("hook", tmp_path / "page", "Hello", ("main",))
    for model in ("gpt-legacy", "other-provider"):
        episode = pipeline.Episode("test", pipeline.TTS(model=model), (scene,))
        with pytest.raises(SystemExit, match=r"(?i)hook.*removed"):
            render.ensure_clips(episode, [scene], dry_run=False)


def test_non_gpt_legacy_cache_uses_wav(tmp_path, monkeypatch):
    import render

    monkeypatch.setattr(render, "CACHE", tmp_path)
    monkeypatch.setattr(render, "api_key", lambda: pytest.fail("key must not be read"))
    monkeypatch.setattr(
        render, "synthesize_elevenlabs", lambda *a, **kw: pytest.fail("synthesis forbidden")
    )
    scene = pipeline.Scene("a", tmp_path / "page", "Hello", ("main",))
    episode = pipeline.Episode(
        "test", pipeline.TTS(model="tts-1", voice="v", instructions="i"), (scene,)
    )
    clip = render.clip_path(episode, scene)
    assert clip.suffix == ".wav"
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"legacy")
    render.ensure_clips(episode, [scene], dry_run=False)


def test_legacy_cached_audio_and_words_work_offline(tmp_path: Path, monkeypatch) -> None:
    import render

    monkeypatch.setattr(render, "CACHE", tmp_path)
    scene = pipeline.Scene("hook", tmp_path / "page", "Hello", ("main",))
    episode = pipeline.Episode(
        "test", pipeline.TTS(model="gpt-old", voice="v", instructions="i"), (scene,)
    )
    clip = render.clip_path(episode, scene)
    assert clip.suffix == ".wav"
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"old audio")
    words = render.words_path(episode, scene)
    words.parent.mkdir(parents=True)
    words.write_text(json.dumps([["Hello", 0.1, 0.5]]))
    render.ensure_clips(episode, [scene], dry_run=False)
    assert render.load_words(episode, scene) == [pipeline.Word("Hello", 0.1, 0.5)]
    words.unlink()
    with pytest.raises(SystemExit, match=r"hook.*word timings missing"):
        render.load_words(episode, scene)
