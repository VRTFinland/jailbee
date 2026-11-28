"""ElevenLabs timestamped synthesis boundary."""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from pipeline import TTS, Word, strip_tags

# ElevenLabs model documentation: https://elevenlabs.io/docs/overview/models#character-limits
V4_CHARACTER_LIMIT = 100_000


def validate_length(text: str, settings: TTS, scene_id: str) -> None:
    if settings.model == "eleven_v4" and len(text) > V4_CHARACTER_LIMIT:
        raise ValueError(f"TTS for {scene_id} exceeds the 100,000 character limit for eleven_v4")


def http_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers)
    with urllib.request.urlopen(request, timeout=180) as response:
        return json.load(response)


def synthesize(
    text: str,
    settings: TTS,
    key: str,
    scene_id: str,
    *,
    post: Callable[..., dict[str, Any]] = http_post,
    previous_text: str | None = None,
    next_text: str | None = None,
) -> tuple[bytes, list[Word]]:
    validate_length(text, settings, scene_id)
    url = (
        f"https://api.elevenlabs.io/v1/text-to-speech/{quote(settings.voice_id, safe='')}"
        f"/with-timestamps?output_format={quote(settings.output_format, safe='')}"
    )
    body: dict[str, Any] = {
        "text": text,
        "model_id": settings.model,
        "seed": settings.seed,
        "voice_settings": {
            "stability": settings.stability,
            "similarity_boost": settings.similarity,
        },
    }
    if previous_text is not None:
        body["previous_text"] = previous_text
    if next_text is not None:
        body["next_text"] = next_text
    try:
        payload = post(url, {"xi-api-key": key, "Content-Type": "application/json"}, body)
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")
        raise ValueError(f"TTS for {scene_id} failed: HTTP {error.code}: {detail}") from error
    alignment = payload["alignment"]
    words: list[Word] = []
    letters: list[str] = []
    start = end = 0.0
    chars = alignment["characters"]
    masked = strip_tags("".join(chars), preserve_positions=True)
    for char, begin, finish in zip(
        masked,
        alignment["character_start_times_seconds"],
        alignment["character_end_times_seconds"],
        strict=True,
    ):
        if char == "\0":
            continue
        if char.isspace():
            if letters:
                words.append(Word("".join(letters), start, end))
                letters = []
        else:
            if not letters:
                start = begin
            letters.append(char)
            end = finish
    if letters:
        words.append(Word("".join(letters), start, end))
    return base64.b64decode(payload["audio_base64"], validate=True), words
