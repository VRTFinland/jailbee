"""The `pr:` block, the retired `ai_pr_*` keys, and the `headless` agent field."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from jailbee.agent_presets import AGENT_PRESETS, claude_preset
from jailbee.config import AgentConfig, ClaudeAgentConfig, PrConfig
from tests.conftest import make_cfg

# --- PrConfig ----------------------------------------------------------------


def test_pr_ai_generation_is_opt_in():
    pr = PrConfig()
    assert pr.agent == "auto"
    assert pr.ai_description is False
    assert pr.ai_branch is False
    assert pr.prompt is None
    assert pr.model is None
    assert pr.timeout == 600


@pytest.mark.parametrize("name", ["auto", "claude", "claude-jb", "codex", "my-agent2"])
def test_pr_agent_accepts_names(name):
    assert PrConfig(agent=name).agent == name


@pytest.mark.parametrize("bad", ["", "Claude", "a b", "a;b", "../x"])
def test_pr_agent_rejects_non_names(bad):
    with pytest.raises(ValidationError, match="agent"):
        PrConfig(agent=bad)


@pytest.mark.parametrize("bad", [0, -1])
def test_pr_timeout_rejects_non_positive(bad):
    with pytest.raises(ValidationError, match="timeout"):
        PrConfig(timeout=bad)


def test_pr_prompt_is_capped():
    with pytest.raises(ValidationError, match="prompt"):
        PrConfig(prompt="x" * 20_001)


@pytest.mark.parametrize("bad", ["sonnet --dangerously-skip-permissions", "   "])
def test_pr_model_must_be_a_single_token(bad):
    with pytest.raises(ValidationError, match="model"):
        PrConfig(model=bad)


def test_pr_model_null_is_distinct_from_unset():
    """Unset means "the agent's own PR default"; an explicit null means "inherit"."""
    assert "model" not in PrConfig().model_fields_set
    assert "model" in PrConfig(model=None).model_fields_set


def test_pr_rejects_unknown_keys():
    with pytest.raises(ValidationError):
        PrConfig.model_validate({"nonsense": 1})


def test_config_carries_a_pr_block(tmp_path):
    cfg = make_cfg(tmp_path, pr={"agent": "codex", "timeout": 900})
    assert cfg.pr.agent == "codex"
    assert cfg.pr.timeout == 900


def test_config_pr_defaults_when_absent(tmp_path):
    assert make_cfg(tmp_path).pr == PrConfig()


# --- the retired PR keys -----------------------------------------------------------


LEGACY = {
    "ai_pr_description": False,
    "ai_pr_branch": False,
    "ai_pr_model": "haiku",
    "ai_pr_timeout": 900,
    "pr_prompt": "Mention the ticket.",
}


def test_claude_agent_no_longer_declares_the_pr_fields():
    for legacy in LEGACY:
        assert legacy not in ClaudeAgentConfig.model_fields


# --- `headless` -----------------------------------------------------------------


def test_headless_defaults_to_none():
    assert AgentConfig().headless is None


def test_headless_must_not_be_blank():
    with pytest.raises(ValidationError, match="headless"):
        AgentConfig(headless="   ")


@pytest.mark.parametrize("name", ["codex", "gemini", "opencode"])
def test_presets_with_a_headless_command_read_the_prompt_from_the_environment(name):
    headless = AGENT_PRESETS[name]["headless"]
    assert isinstance(headless, str)
    assert '"$JAILBEE_PR_PROMPT"' in headless


@pytest.mark.parametrize("name", ["aider", "grok"])
def test_presets_without_a_known_headless_mode_declare_none(name):
    assert "headless" not in AGENT_PRESETS[name]


def test_claude_headless_preserves_the_established_command():
    headless = claude_preset()["headless"]
    assert isinstance(headless, str)
    assert '--session-id "$JAILBEE_PR_SESSION"' in headless
    assert '-p "$JAILBEE_PR_PROMPT"' in headless
    assert "--output-format json" in headless
    assert "--dangerously-skip-permissions" in headless
    assert '${JAILBEE_PR_MODEL:+--model "$JAILBEE_PR_MODEL"}' in headless
    assert headless.startswith("claude ")


# --- the load path ----------------------------------------------------------------


def _unwrapped_stderr(capsys) -> str:
    """Captured stderr with Rich's soft wrapping undone (see test_config_browsers)."""
    return capsys.readouterr().err.replace("\n", "")


def _load(global_raw, repo_raw, tmp_path, **kwargs):
    from jailbee.config.loader import load_config_from_layers

    path = tmp_path / ".jailbee" / "config.yaml"
    return load_config_from_layers(
        global_raw, {"container_prefix": "myrepo", **repo_raw}, path, origin=str(path), **kwargs
    )


def test_global_yaml_can_pick_the_agent(tmp_path):
    cfg = _load({"pr": {"agent": "codex"}}, {}, tmp_path)
    assert cfg.pr.agent == "codex"


def test_no_notice_without_old_keys(tmp_path, capsys):
    _load({"pr": {"agent": "codex"}}, {}, tmp_path)
    assert "pr:" not in capsys.readouterr().err
