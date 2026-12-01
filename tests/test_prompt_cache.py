"""Prompt-cache TTLs per model and the cache state a session shows."""

from __future__ import annotations

import pytest

from jailbee.dashboard.prompt_cache import ttl_seconds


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
