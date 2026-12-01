"""Prompt-cache TTLs per model and the cache state a session shows."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from jailbee.agent_status import SessionMark
from jailbee.dashboard.prompt_cache import session_cache, ttl_seconds


@pytest.mark.parametrize(
    ("model", "minutes"),
    [
        ("claude-opus-4-1", 5),
        ("gpt-5", 30),
        ("o1", 30),
        ("o3-mini", 30),
        ("o4-mini-high", 30),
        # Not OpenAI o-series: provider-prefixed or unrelated ids fall back.
        ("openrouter/anthropic/claude-sonnet-4", 5),
        ("ollama/llama3", 5),
        ("opus", 5),
        (None, 5),
    ],
)
def test_builtin_ttl_rules(model: str | None, minutes: float) -> None:
    assert ttl_seconds(model) == minutes * 60


def test_a_busy_session_has_no_cache_state() -> None:
    # The marker means "answer soon"; a session that is working needs no answer.
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    old = now - timedelta(minutes=10)
    assert session_cache(SessionMark("busy", old, last_event_at=old), now) is None
    waiting = session_cache(SessionMark("waiting", old, last_event_at=old), now)
    assert waiting is not None
    assert waiting.state == "cold"
