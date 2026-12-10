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


def test_the_ttl_recorded_in_the_transcript_beats_the_model_rules() -> None:
    from jailbee.agent_status import AgentSummary
    from jailbee.dashboard.model import ContainerInfo, RepoGroup
    from jailbee.dashboard.prompt_cache import annotate_cache_ttl
    from jailbee.global_config import PromptCacheTtl

    marks = (
        SessionMark("idle", model="claude-opus-4-5", cache_write_ttl_seconds=3600.0),
        SessionMark("idle", model="claude-opus-4-5", cache_write_ttl_seconds=300.0),
        SessionMark("idle", model="claude-opus-4-5"),
        SessionMark("idle", model="gpt-5"),
        SessionMark("idle", model="claude-haiku-4-5", cache_write_ttl_seconds=3600.0),
    )
    info = ContainerInfo("x", "Running", "strict", None, None, repo="a")
    info.agent_status = (AgentSummary("claude", "idle", None, None, 5, sessions=marks),)
    rules = [PromptCacheTtl(match="claude-opus-*", minutes=10)]

    annotate_cache_ttl([RepoGroup("a", "/a", None, [info])], rules)

    (summary,) = info.agent_status
    # Recorded 1h and 5m win; no record falls back to the config row, then the built-ins.
    assert [m.cache_ttl_seconds for m in summary.sessions] == [3600, 300, 600, 1800, 3600]


def test_alias_ttl_uses_routed_model_and_preserves_transcript_priority() -> None:
    from jailbee.agent_status import AgentSummary
    from jailbee.dashboard.model import ContainerInfo, RepoGroup
    from jailbee.dashboard.prompt_cache import annotate_cache_ttl
    from jailbee.global_config import PromptCacheTtl

    info = ContainerInfo("x", "Running", "strict", None, None, repo="a")
    info.agent_status = (
        AgentSummary(
            "claude",
            "idle",
            None,
            None,
            5,
            sessions=(
                SessionMark("idle", model="jb.codex.capable"),
                SessionMark("idle", model="jb.claude.capable"),
                SessionMark("idle", model="jb.unknown.capable"),
                SessionMark("idle", model="jb.codex.capable", cache_write_ttl_seconds=3600),
                SessionMark("idle", model="jb.custom.capable"),
            ),
        ),
    )
    group = RepoGroup("a", "/a", None, [info])
    annotate_cache_ttl(
        [group],
        [PromptCacheTtl(match="gpt-custom", minutes=12)],
        {
            "jb.codex.capable": "chatgpt/gpt-5",
            "jb.claude.capable": "anthropic/claude-sonnet-4",
            "jb.custom.capable": "openai/gpt-custom",
        },
    )
    assert [m.cache_ttl_seconds for m in info.agent_status[0].sessions] == [
        1800,
        300,
        300,
        3600,
        720,
    ]


def test_a_one_hour_session_stays_warm_for_the_hour() -> None:
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    event = now - timedelta(minutes=30)
    mark = SessionMark("idle", event, last_event_at=event, cache_ttl_seconds=3600.0)
    warm = session_cache(mark, now)
    assert warm is not None and warm.state == "warm"
    cooling = session_cache(mark, now + timedelta(minutes=20))
    assert cooling is not None and cooling.state == "cooling"
    cold = session_cache(mark, now + timedelta(minutes=30))
    assert cold is not None and cold.state == "cold"
