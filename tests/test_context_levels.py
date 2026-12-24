"""The shared judgment of a measured context: level, urgency and the limit that fired."""

from __future__ import annotations

import pytest

from jailbee.context_levels import (
    ContextLevelRule,
    ContextThreshold,
    context_level,
    judge_context,
    usage_text,
)

PERCENT_90 = ContextThreshold("percent", 90)
TOKENS_300K = ContextThreshold("tokens", 300_000)


@pytest.mark.parametrize(
    ("tokens", "window", "level", "urgency", "threshold"),
    [
        (149_999, 1_000_000, "ok", "normal", None),
        (150_000, 1_000_000, "warn", "warning", ContextThreshold("tokens", 150_000)),
        (140_000, 200_000, "warn", "warning", ContextThreshold("percent", 70)),
        # Both warnings are reached: the share of the window is named.
        (150_000, 200_000, "warn", "warning", ContextThreshold("percent", 70)),
        (299_999, 1_000_000, "warn", "warning", ContextThreshold("tokens", 150_000)),
        (300_000, 1_000_000, "high", "optimize", TOKENS_300K),
        (899_999, 1_000_000, "high", "optimize", TOKENS_300K),
        # Both high limits are reached: the nearly full window wins.
        (900_000, 1_000_000, "high", "pressure", PERCENT_90),
        (180_000, 200_000, "high", "pressure", PERCENT_90),
        # Without a usable window only token counts apply.
        (900_000, None, "high", "optimize", TOKENS_300K),
        (900_000, 0, "high", "optimize", TOKENS_300K),
        (900_000, -1, "high", "optimize", TOKENS_300K),
        (149_999, 0, "ok", "normal", None),
    ],
)
def test_default_judgment(
    tokens: int,
    window: int | None,
    level: str,
    urgency: str,
    threshold: ContextThreshold | None,
) -> None:
    judgment = judge_context(tokens, window)
    assert judgment is not None
    assert (judgment.level, judgment.urgency, judgment.threshold) == (level, urgency, threshold)
    assert judgment.tokens == tokens
    assert judgment.window == (window if window and window > 0 else None)
    assert context_level(tokens, window) == level


def test_missing_usage_stays_unknown() -> None:
    assert judge_context(None, 200_000) is None


def test_first_matching_rule_decides_the_threshold() -> None:
    rules = (
        ContextLevelRule(model="claude-opus-*", warn=["200k", "95%"], high=["500k", "95%"]),
        ContextLevelRule(model="claude-*", warn="10%", high="20%"),
        ContextLevelRule(model="*", warn="1k", high="2k"),
    )

    def fired(model: str | None) -> tuple[str, str | None]:
        judgment = judge_context(400_000, 1_000_000, model, rules)
        assert judgment is not None
        return judgment.urgency, judgment.threshold.label if judgment.threshold else None

    assert fired("claude-opus-5-5") == ("warning", "200k tokens")
    assert fired("claude-sonnet-5-5") == ("pressure", "20%")
    assert fired("Claude-sonnet-5-5") == ("optimize", "2k tokens")
    assert fired(None) == ("optimize", "2k tokens")


@pytest.mark.parametrize(
    ("limit", "label"),
    [(1_000_000, "1M tokens"), (1_500_000, "1500k tokens"), (1_234, "1,234 tokens")],
)
def test_token_threshold_label(limit: int, label: str) -> None:
    assert ContextThreshold("tokens", limit).label == label


def test_usage_text_never_rounds_up_to_a_limit() -> None:
    assert usage_text(899_999, 1_000_000) == "899,999 of 1,000,000 tokens (89%)"
    assert usage_text(300_000, None) == "300,000 tokens (window size unknown)"
    assert usage_text(None, 200_000) == "token usage unknown"
    judgment = judge_context(300_000, 1_000_000)
    assert judgment is not None
    assert (judgment.percent, judgment.usage) == (30, "300,000 of 1,000,000 tokens (30%)")
