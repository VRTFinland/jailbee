"""Restart choice defaults follow the live session, when still available."""

import json
from unittest.mock import Mock

from jailbee import agent_input, agent_restart_choice, prompting
from jailbee.accounts.models import AgentSession


def test_defaults_follow_live_runner_and_available_model(mocker):
    cfg = Mock()
    cfg.litellm_view.return_value.config.enabled = True
    mocker.patch(
        "jailbee.agent_default.catalog",
        return_value={"claude": ("opus",), "work": ("sonnet", "opus")},
    )
    mocker.patch("jailbee.agent_default.problems", return_value=[])
    picker = mocker.patch.object(
        prompting, "choose_one", side_effect=lambda noun, options, **kw: kw["default"]
    )
    result = agent_restart_choice.select_runner(
        cfg, Mock(), Mock(), None, None, None, None, current=("claude-jb", "work", "sonnet")
    )
    assert result == ("claude-jb", "work", "sonnet", True)
    assert [call.kwargs["default"] for call in picker.call_args_list] == [
        "claude-jb",
        "work",
        "sonnet",
        "resume",
    ]


def test_unavailable_live_defaults_are_not_selected(mocker):
    cfg = Mock()
    cfg.litellm_view.return_value.config.enabled = False
    mocker.patch(
        "jailbee.agent_default.catalog", return_value={"claude": ("opus",), "old": ("sonnet",)}
    )
    mocker.patch("jailbee.agent_default.problems", return_value=[])
    mocker.patch.object(
        prompting, "choose_one", side_effect=lambda noun, options, **kw: kw["default"]
    )
    result = agent_restart_choice.select_runner(
        cfg, Mock(), Mock(), None, None, None, None, current=("claude-jb", "old", "sonnet")
    )
    assert result == ("claude", None, None, True)


def test_live_metadata_falls_back_to_recorded_launcher(mocker):
    sid = "11111111-1111-4111-8111-111111111111"
    session = AgentSession("claude", 42, 123, "idle", None, None, None, sid)
    mocker.patch.object(agent_input, "live_sessions", return_value=[session])
    mocker.patch("jailbee.accounts.adapters.claude.ClaudeAdapter.config_home", return_value=Mock())
    mocker.patch(
        "jailbee.accounts.adapters.claude.ClaudeAdapter.locate_activity", return_value=None
    )
    incus = Mock()
    incus.exec_capped.return_value = json.dumps(
        {
            "version": 1,
            "source": "capture",
            "sessions": [
                {
                    "agent": "claude",
                    "session_id": sid,
                    "cwd": "/repo",
                    "launcher": ["claude-jb", "--profile=work", "--model", "sonnet"],
                    "window": "claude",
                }
            ],
        }
    )
    assert agent_input.restart_defaults(Mock(), incus, "box", sid) == (
        "claude-jb",
        "work",
        "sonnet",
    )
    from dataclasses import replace

    mocker.patch.object(
        agent_input, "live_sessions", return_value=[replace(session, profile="other")]
    )
    mocker.patch(
        "jailbee.accounts.adapters.claude.ClaudeAdapter.locate_activity", return_value=Mock()
    )
    mocker.patch(
        "jailbee.accounts.adapters.claude.ClaudeAdapter.read_activity",
        return_value=Mock(model="claude-opus-4-6"),
    )
    assert agent_input.restart_defaults(Mock(), incus, "box", sid) == ("claude-jb", "other", "opus")
