"""ElevenLabs timestamped synthesis boundary."""

from __future__ import annotations

import base64
import http.client
import json
import math
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from pipeline import TTS, Word, strip_tags

# ElevenLabs model documentation: https://elevenlabs.io/docs/overview/models#character-limits
CHARACTER_LIMITS = {
    "eleven_v4": 100_000,
    "eleven_v3": 5_000,
    "eleven_flash_v2_5": 40_000,
    "eleven_flash_v2": 30_000,
    "eleven_multilingual_v2": 10_000,
    "eleven_multilingual_v1": 10_000,
    "eleven_english_sts_v2": 10_000,
    "eleven_english_sts_v1": 10_000,
}


def estimate_credits(characters: int) -> float:
    """Approximate spike-observed billing, including delivery tags; not a quote."""
    return characters * 0.41


def validate_length(text: str, settings: TTS, scene_id: str) -> None:
    limit = CHARACTER_LIMITS.get(settings.model)
    if limit is None:
        raise ValueError(f"TTS for {scene_id}: unknown model {settings.model}")
    if len(text) > limit:
        raise ValueError(
            f"TTS for {scene_id} exceeds the {limit:,} character limit for {settings.model}"
        )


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
    previous_text: str = "",
    next_text: str = "",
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
    previous = strip_tags(previous_text)[-100:]
    following = strip_tags(next_text)[:100]
    if previous:
        body["previous_text"] = previous
    if following:
        body["next_text"] = following
    try:
        payload = post(url, {"xi-api-key": key, "Content-Type": "application/json"}, body)
    except urllib.error.HTTPError as error:
        try:
            detail = error.read().decode(errors="replace")
        except (OSError, http.client.HTTPException):
            detail = "could not read error response"
        try:
            parsed = json.loads(detail)
        except ValueError:
            pass
        else:
            if isinstance(parsed, dict) and "detail" in parsed:
                value = parsed["detail"]
                detail = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            else:
                detail = "no detail in error response"
        detail = detail.replace(key, "[redacted]") if key else detail
        raise ValueError(f"TTS for {scene_id} failed: HTTP {error.code}: {detail[:500]}") from None
    except (urllib.error.URLError, OSError, http.client.HTTPException) as error:
        detail = str(error).replace(key, "[redacted]") if key else str(error)
        raise ValueError(f"TTS for {scene_id} failed: {detail}") from None
    except ValueError:
        raise ValueError(f"TTS for {scene_id} failed: invalid synthesis response") from None
    try:
        return _decode_response(payload)
    except (KeyError, TypeError, ValueError, OverflowError):
        raise ValueError(f"TTS for {scene_id} failed: invalid synthesis response") from None


def _decode_response(payload: dict[str, Any]) -> tuple[bytes, list[Word]]:
    alignment = payload["alignment"]
    words: list[Word] = []
    letters: list[str] = []
    start = end = 0.0
    chars = alignment["characters"]
    masked = strip_tags("".join(chars), preserve_positions=True)
    offset = 0
    for item, begin, finish in zip(
        chars,
        alignment["character_start_times_seconds"],
        alignment["character_end_times_seconds"],
        strict=True,
    ):
        for timestamp in (begin, finish):
            if (
                isinstance(timestamp, bool)
                or not isinstance(timestamp, (int, float))
                or not math.isfinite(timestamp)
                or timestamp < 0
            ):
                raise ValueError("invalid alignment timestamp")
        if finish < begin:
            raise ValueError("alignment ends before it starts")
        # One alignment item may be a grapheme or a whole span, not one code point.
        item_end = offset + len(item)
        for char in masked[offset:item_end]:
            if char.isspace():
                if letters:
                    words.append(Word("".join(letters), start, end))
                    letters = []
            else:
                if not letters:
                    start = begin
                letters.append(char)
                end = finish
        offset = item_end
    if letters:
        words.append(Word("".join(letters), start, end))
    return base64.b64decode(payload["audio_base64"], validate=True), words
