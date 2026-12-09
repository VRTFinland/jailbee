"""Runner validation as seen by a scripted restart caller."""

import json
from dataclasses import replace
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from jailbee import agent_input, agent_restart_choice, cli, prompting
from jailbee.accounts.models import AgentSession

SID = "11111111-1111-4111-8111-111111111111"


@pytest.fixture
def restart_command(mocker):
    cfg = Mock()
    cfg.litellm_view.return_value.config.enabled = True
    mocker.patch.object(cli, "_load_or_exit", return_value=cfg)
    mocker.patch.object(cli, "_resolve_existing", return_value=(Mock(), "box"))
    mocker.patch.object(cli, "_load_global", return_value=Mock())
    mocker.patch(
        "jailbee.agent_default.catalog", return_value={"claude": ("opus",), "work": ("opus",)}
    )
    mocker.patch("jailbee.agent_default.problems", return_value=[])
    mocker.patch.object(prompting, "is_interactive", return_value=False)
    restarted = mocker.patch.object(
        agent_input,
        "restart_session",
        return_value=agent_input.RestartOutcome("restarted", "ok", SID),
    )
    return cfg, restarted


def invoke(*options):
    return CliRunner().invoke(cli.app, ["agent", "restart", "box", SID, *options])


@pytest.mark.parametrize(
    ("litellm_enabled", "options", "model", "status", "message"),
    [
        (
            False,
            ("--agent", "claude-jb", "--profile", "work"),
            "opus",
            5,
            "claude-jb is unavailable",
        ),
        (True, ("--agent", "claude", "--profile", "work"), "opus", 2, "does not accept a profile"),
        (
            True,
            ("--agent", "claude-jb", "--profile", "nope"),
            "default",
            5,
            "Unknown profile 'nope'",
        ),
        (True, ("--agent", "claude"), "fable", 5, "Unavailable model tier 'fable'"),
    ],
    ids=["disabled-proxy", "native-profile", "unknown-profile", "unavailable-tier"],
)
def test_restart_refuses_unavailable_runner_values(
    restart_command, litellm_enabled, options, model, status, message
):
    cfg, restarted = restart_command
    cfg.litellm_view.return_value.config.enabled = litellm_enabled
    result = invoke(*options, "--model", model, "--fresh", "--yes")
    assert result.exit_code == status, result.output
    assert message in result.stderr
    assert message not in result.stdout
    restarted.assert_not_called()


@pytest.mark.parametrize(("model", "expected"), [("default", None), ("opus[1m]", "opus[1m]")])
def test_scripted_restart_accepts_default_and_extended_context_tiers(
    restart_command, model, expected
):
    _, restarted = restart_command
    result = invoke(
        "--agent", "claude-jb", "--profile", "work", "--model", model, "--fresh", "--yes"
    )
    assert result.exit_code == 0, result.output
    assert restarted.call_args.kwargs["model"] == expected


def test_plain_restart_rejects_noninteractive_confirmation(restart_command, mocker):
    _, restarted = restart_command
    confirm = mocker.patch.object(prompting, "ask_confirm")
    result = invoke("--yes")
    assert result.exit_code == 2, result.output
    assert "--yes requires runner or conversation options" in result.stderr
    confirm.assert_not_called()
    restarted.assert_not_called()


@pytest.mark.parametrize("code", ["unavailable_agent", "unsupported_agent"])
def test_cli_runner_refusals_exit_five(restart_command, code):
    _, restarted = restart_command
    restarted.return_value = agent_input.RestartOutcome(code, "Runner unavailable")
    result = invoke("--agent", "claude", "--model", "opus", "--resume", "--yes")
    assert result.exit_code == 5, result.output
    assert "Runner unavailable" in result.stderr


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
