"""Restart preserves the live session's launch, never the container's new defaults."""

import json
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from jailbee import agent_input, cli, prompting
from jailbee.accounts.models import AgentSession
from tests.claude_screens import EMPTY, captured
from tests.test_prompt_channel import channel as channel

SID = "11111111-1111-4111-8111-111111111111"


@pytest.mark.parametrize(
    ("resume", "project"),
    [
        (False, "-repo-with-spaces-frontend"),
        (True, "-repo-with-spaces"),
        (True, "-repo-with-spaces-frontend"),
    ],
)
def test_restart_replays_recorded_runner_from_repo_root(tmp_path, mocker, resume, project):
    cfg = Mock()
    cfg.shared_dir = tmp_path
    cfg.container_user.uid = 1000
    cfg.claude.enabled = False
    cfg.autostart.env = {}
    cfg.agents = {"claude": Mock(env={"API_MODE": "configured"})}
    from jailbee.accounts.adapters.base import get_adapter

    adapter = get_adapter("claude")
    transcript = tmp_path / "claude" / "projects" / project / f"{SID}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text('{"type":"last-prompt","lastPrompt":"Continue the task"}\n')
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    (sessions / "42.json").write_text(
        json.dumps({"pid": 42, "procStart": 123, "status": "idle", "sessionId": SID})
    )
    (sessions / f"jailbee-{SID}.profile").write_bytes(f"123\0{SID}\0work".encode())
    mocker.patch.object(type(adapter), "session_home", return_value=tmp_path)
    mocker.patch("jailbee.agent_input.wired_adapters", return_value=[adapter])
    incus = Mock()
    incus.list_containers.return_value = [{"name": "box", "status": "Running"}]
    incus.config_get.return_value = "/repo with spaces"
    commands = []

    def execute(container, argv, **kwargs):
        commands.append(argv[-1])
        if argv[-1].startswith("import os"):
            return "42 10 123 S 42 42 34816\n10 1 22 S 10 42 34816\n"
        if "list-panes" in argv[-1]:
            return "%1 10\n"
        return ""

    incus.exec.side_effect = execute
    incus.exec_capped.return_value = json.dumps(
        {
            "version": 1,
            "source": "capture",
            "sessions": [
                {
                    "agent": "claude",
                    "session_id": SID,
                    "cwd": "/repo with spaces/.local/superpowers",
                    "launcher": [
                        "claude-jb",
                        "-P",
                        "work",
                        "--model",
                        "sonnet",
                        "--resume",
                        SID,
                        "old prompt",
                    ],
                    "window": "claude",
                }
            ],
        }
    )

    def metadata(*args, **kwargs):
        # A normal busy/idle transition is not a changed session identity.
        (sessions / "42.json").write_text(
            json.dumps(
                {"pid": 42, "procStart": 123, "status": "busy", "updatedAt": 99, "sessionId": SID}
            )
        )
        return incus.exec_capped.return_value

    incus.exec_capped.side_effect = metadata
    mocker.patch("jailbee.orchestration.labels.child_env", return_value={})
    mocker.patch("jailbee.orchestration.labels.orchestrator_env", return_value={})
    result = agent_input.restart_session(cfg, incus, "box", SID, resume=resume)
    if resume and project.endswith("-frontend"):
        assert result.code == "unavailable_agent"
        assert "belongs to another directory; start a fresh session instead" in result.message
        assert not any("respawn-pane" in c or "kill-window" in c for c in commands)
        return

    assert result.code == "restarted"
    run = next(c for c in commands if "respawn-pane" in c)
    assert "respawn-pane -k -t %1" in run
    assert "-c '/repo with spaces'" in run
    assert "-e 'REPO_DIR=/repo with spaces'" in run
    assert ".local/superpowers" not in run
    assert "-e API_MODE=configured" in run
    assert not any("kill-window" in c for c in commands)
    assert "claude-jb -P work --model sonnet" in run
    assert "old prompt" not in run
    if resume:
        assert result.session_id == SID
        assert f"--resume {SID}" in run
        assert "--session-id" not in run
    else:
        assert result.session_id != SID
        assert f"--session-id {result.session_id}" in run
        assert "--resume" not in run
    # Execute the actual host-shipped script, not a canned container response.
    import subprocess
    import sys

    script = incus.exec_capped.call_args.args[1][2]
    bootstrap = """
import os, pwd, sys
from pathlib import Path
from types import SimpleNamespace
home = Path(sys.argv[1])
pwd.getpwuid = lambda uid: SimpleNamespace(pw_dir=str(home))
pid = str(os.getpid())
start = Path('/proc/' + pid + '/stat').read_text().rsplit(')', 1)[1].split()[19]
sys.argv = ['restart', pid, start, sys.argv[2]]
record = home / '.local/state/jailbee/live-agent-sessions.json'
record.parent.mkdir(parents=True, exist_ok=True)
import json
record.write_text(json.dumps({'sessions': [{
    'pid': pid, 'procStart': start, 'session_id': sys.argv[3], 'agent': 'claude',
    'cwd': '/repo', 'launcher': ['claude', '--model', 'sonnet'],
}]}))
"""
    executed = subprocess.run(
        [sys.executable, "-c", bootstrap + script, str(tmp_path), SID],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(executed.stdout)["sessions"][0]["launcher"] == ["claude", "--model", "sonnet"]
    mocker.patch.object(type(adapter), "locate_activity", return_value=Mock())
    mocker.patch.object(type(adapter), "read_activity", return_value=Mock(model="jb.work.opus"))
    result = agent_input.restart_session(cfg, incus, "box", SID)
    assert result.code == "restarted"
    assert "--model jb.work.opus" in commands[-1]
    assert "--model sonnet" not in commands[-1]

    def fail_spawn(container, argv, **kwargs):
        if "respawn-pane" in argv[-1]:
            raise OSError("launch failed")
        return execute(container, argv, **kwargs)

    incus.exec.side_effect = fail_spawn
    failed = agent_input.restart_session(cfg, incus, "box", SID)
    assert failed.code == "restart_error"
    assert failed.session_id is None
    assert "launch failed" in failed.message
    incus.exec.side_effect = execute
    commands.clear()
    # A recorded PID reused by another process is not this session.
    (sessions / "42.json").write_text(
        json.dumps({"pid": 42, "procStart": 999, "status": "idle", "sessionId": SID})
    )
    result = agent_input.restart_session(cfg, incus, "box", SID)
    assert result.code == "no_live_session"
    assert not any("respawn-pane" in c for c in commands)
    assert not any("kill-window" in c for c in commands)


def test_restart_closed_session_refuses_without_launch(mocker):
    incus = Mock()
    incus.list_containers.return_value = [{"name": "box", "status": "Running"}]
    incus.exec.return_value = ""
    mocker.patch("jailbee.agent_input.wired_adapters", return_value=[])
    result = agent_input.restart_session(Mock(), incus, "box", SID)
    assert result.code == "no_live_session"
    assert "closed" in result.message
    incus.exec_capped.assert_not_called()
    assert not any("kill-window" in str(c) for c in incus.exec.call_args_list)


def test_snapshot_restart_reads_recorded_launcher_with_process_identity(tmp_path):
    from jailbee.agent_snapshot import LAUNCHERS_RELPATH, REGISTRY_RELPATH, restart_entry

    proc = tmp_path / "proc"
    (proc / "42").mkdir(parents=True)
    (proc / "42/stat").write_text("42 (claude) " + " ".join(["S"] + ["0"] * 18 + ["123"]))
    path = tmp_path / REGISTRY_RELPATH
    path.parent.mkdir(parents=True)
    row = {
        "agent": "claude",
        "pid": "42",
        "procStart": "123",
        "session_id": SID,
        "cwd": "/repo",
        "launcher": ["claude-jb", "-P", "old-profile", "--model", "opus"],
        "window": "claude",
    }
    path.write_text(json.dumps({"sessions": [row]}))
    assert restart_entry(tmp_path, "42", "123", SID, proc=proc) == row
    assert restart_entry(tmp_path, "42", "124", SID, proc=proc) is None
    assert restart_entry(tmp_path, "42", "123", "other", proc=proc) is None
    # With no registry, the original shell launcher is preferred to execed Claude.
    path.unlink()
    record = tmp_path / ".claude/sessions/42.json"
    record.parent.mkdir(parents=True)
    record.write_text(
        json.dumps(
            {"pid": 42, "procStart": 123, "kind": "interactive", "sessionId": SID, "cwd": "/repo"}
        )
    )
    launcher = tmp_path / LAUNCHERS_RELPATH / "42"
    launcher.parent.mkdir(parents=True)
    launcher.write_bytes(b"123\x00claude-jb\x00-P\x00old-profile\x00--model\x00opus\x00")
    assert restart_entry(tmp_path, "42", "123", SID, proc=proc)["launcher"] == row["launcher"]


def test_restart_cli_passes_explicit_overrides(mocker):
    mocker.patch.object(cli, "_load_or_exit", return_value=Mock())
    mocker.patch.object(cli, "_resolve_existing", return_value=(Mock(), "box"))
    mocker.patch.object(cli, "_load_global", return_value=Mock())
    mocker.patch("jailbee.agent_default.catalog", return_value={"claude": ("opus",)})
    mocker.patch("jailbee.agent_default.problems", return_value=[])
    mocker.patch.object(prompting, "is_interactive", return_value=True)
    mocker.patch.object(prompting, "_confirm", return_value=True)
    restarted = mocker.patch.object(
        agent_input,
        "restart_session",
        return_value=agent_input.RestartOutcome("restarted", "ok", SID),
    )
    result = CliRunner().invoke(
        cli.app,
        ["agent", "restart", "box", SID, "--agent", "claude", "--model", "opus", "--resume"],
    )
    assert result.exit_code == 0, result.output
    assert restarted.call_args.kwargs == {
        "agent": "claude",
        "profile": None,
        "model": "opus",
        "resume": True,
    }


def test_restart_choose_prompts_and_defaults_to_resume(mocker):
    mocker.patch.object(agent_input, "restart_defaults", return_value=(None, None, None))
    mocker.patch("jailbee.agent_default.problems", return_value=[])
    mocker.patch.object(cli, "_load_or_exit", return_value=Mock())
    mocker.patch.object(cli, "_resolve_existing", return_value=(Mock(), "box"))
    mocker.patch.object(cli, "_load_global", return_value=Mock())
    mocker.patch("jailbee.agent_default.catalog", return_value={"claude": ("opus",)})
    mocker.patch.object(prompting, "is_interactive", return_value=True)
    picker = mocker.patch.object(
        prompting, "_select", side_effect=lambda noun, options, **kw: kw["default"]
    )
    mocker.patch.object(prompting, "_confirm", return_value=True)
    restarted = mocker.patch.object(
        agent_input,
        "restart_session",
        return_value=agent_input.RestartOutcome("restarted", "ok", SID),
    )
    result = CliRunner().invoke(cli.app, ["agent", "restart", "box", SID, "--choose"])
    assert result.exit_code == 0, result.output
    assert picker.call_count == 3
    assert picker.call_args.kwargs["default"] == "resume"
    assert restarted.call_args.kwargs["resume"] is True


def test_restart_unavailable_proxy_refused_before_restart(mocker):
    mocker.patch.object(agent_input, "restart_defaults", return_value=(None, None, None))
    mocker.patch.object(cli, "_load_or_exit", return_value=Mock())
    mocker.patch.object(cli, "_resolve_existing", return_value=(Mock(), "box"))
    mocker.patch.object(cli, "_load_global", return_value=Mock())
    mocker.patch("jailbee.agent_default.catalog", return_value={"claude": ("opus",)})
    restarted = mocker.patch.object(agent_input, "restart_session")
    result = CliRunner().invoke(cli.app, ["agent", "restart", "box", SID, "--agent", "claude-jb"])
    assert result.exit_code == 5
    assert "unavailable" in result.output
    restarted.assert_not_called()


def test_restart_choose_requires_agent_noninteractive(mocker):
    mocker.patch.object(agent_input, "restart_defaults", return_value=(None, None, None))
    mocker.patch.object(cli, "_load_or_exit", return_value=Mock())
    mocker.patch.object(cli, "_resolve_existing", return_value=(Mock(), "box"))
    mocker.patch.object(cli, "_load_global", return_value=Mock())
    mocker.patch("jailbee.agent_default.catalog", return_value={"claude": ("opus",)})
    mocker.patch.object(prompting, "is_interactive", return_value=False)
    result = CliRunner().invoke(cli.app, ["agent", "restart", "box", SID, "--choose"])
    assert result.exit_code == 2
    assert "agent" in result.output and "claude" in result.output


def test_named_restart_decline_never_mutates(mocker):
    mocker.patch.object(cli, "_load_or_exit", return_value=Mock())
    mocker.patch.object(cli, "_resolve_existing", return_value=(Mock(), "box"))
    restarted = mocker.patch.object(agent_input, "restart_session", create=True)
    mocker.patch.object(prompting, "is_interactive", return_value=True)
    confirm = mocker.patch.object(prompting, "_confirm", return_value=False)
    result = CliRunner().invoke(cli.app, ["agent", "restart", "box", SID])
    assert result.exit_code == 1, result.output
    assert "Not restarted" in result.output
    assert confirm.call_count == 1
    restarted.assert_not_called()


def test_restart_single_candidate_still_picks_and_confirms(mocker):
    mocker.patch.object(cli, "_load_or_exit", return_value=Mock())
    resolve = mocker.patch.object(cli, "_resolve_existing", return_value=(Mock(), "box"))
    mocker.patch.object(
        agent_input,
        "live_sessions",
        return_value=[AgentSession("claude", 42, 123, "idle", None, None, None, SID)],
    )
    restarted = mocker.patch.object(
        agent_input,
        "restart_session",
        return_value=agent_input.RestartOutcome("restarted", "Restarted", "new"),
    )
    mocker.patch.object(prompting, "is_interactive", return_value=True)
    picker = mocker.patch.object(
        prompting, "_select", side_effect=lambda noun, options, **kw: options[0].value
    )
    confirm = mocker.patch.object(prompting, "_confirm", return_value=True)
    result = CliRunner().invoke(cli.app, ["agent", "restart"])
    assert result.exit_code == 0, result.output
    assert resolve.call_args.kwargs["always_prompt"] is True
    assert picker.call_count == confirm.call_count == 1
    assert restarted.call_args.args[2:] == ("box", SID)
    assert (
        json.loads(result.output.splitlines()[-1])["jailbee_agent_restart"]["session_id"] == "new"
    )


def test_named_restart_decline_on_prompt_channel_changes_nothing(mocker, channel):
    mocker.patch.object(cli, "_load_or_exit", return_value=Mock())
    mocker.patch.object(cli, "_resolve_existing", return_value=(Mock(), "box"))
    restarted = mocker.patch.object(agent_input, "restart_session")
    peer = channel(lambda question: False)
    result = CliRunner().invoke(cli.app, ["agent", "restart", "box", SID])
    assert result.exit_code == 1, result.output
    assert len(peer.prompts) == 1
    assert peer.prompts[0].kind == "confirm"
    assert peer.prompts[0].destructive is True
    assert "Restart session" in peer.prompts[0].question
    restarted.assert_not_called()


def test_restart_picker_excludes_other_agents(mocker):
    mocker.patch.object(cli, "_load_or_exit", return_value=Mock())
    mocker.patch.object(cli, "_resolve_existing", return_value=(Mock(), "box"))
    mocker.patch.object(
        agent_input,
        "live_sessions",
        return_value=[
            AgentSession("other", 1, 1, "idle", None, None, None, "other"),
            AgentSession("claude", 42, 123, "idle", None, None, None, SID),
        ],
    )
    mocker.patch.object(prompting, "is_interactive", return_value=True)
    picker = mocker.patch.object(
        prompting, "_select", side_effect=lambda noun, options, **kw: options[0].value
    )
    mocker.patch.object(prompting, "_confirm", return_value=False)
    CliRunner().invoke(cli.app, ["agent", "restart", "box"])
    assert [o.value for o in picker.call_args.args[1]] == [SID]


def _restart_case(
    mocker,
    launcher,
    model,
    *,
    first_model=None,
    agent="claude",
    profile=None,
    changed=None,
    overrides=None,
    via_cli=False,
    box=EMPTY,
):
    from dataclasses import replace

    cfg = Mock()
    cfg.container_user.uid = 1000
    cfg.claude.enabled = False
    cfg.autostart.env = {}
    cfg.agents = {}
    session = AgentSession(agent, 42, 123, "idle", None, None, None, SID, profile)
    incus = Mock()
    incus.exec.return_value = captured(box)
    mocker.patch.object(agent_input, "_running", return_value=True)
    mocker.patch.object(agent_input, "_processes", return_value={})
    mocker.patch.object(
        agent_input,
        "_sessions",
        side_effect=[[session], [replace(session, **changed)] if changed else [session]],
    )
    mocker.patch.object(agent_input, "_pane_of", return_value="%1")
    incus.exec_capped.return_value = json.dumps(
        {
            "version": 1,
            "source": "capture",
            "sessions": [
                {
                    "agent": "claude",
                    "session_id": SID,
                    "cwd": "/repo",
                    "launcher": launcher,
                    "window": "claude",
                }
            ],
        }
    )
    from jailbee.accounts.adapters.base import get_adapter

    adapter = get_adapter("claude")
    mocker.patch.object(type(adapter), "config_home", return_value=Mock())
    mocker.patch.object(type(adapter), "locate_activity", return_value=Mock() if model else None)
    mocker.patch.object(
        type(adapter), "read_activity", return_value=Mock(model=model, first_model=first_model)
    )
    mocker.patch("jailbee.orchestration.labels.child_env", return_value={})
    mocker.patch("jailbee.orchestration.labels.orchestrator_env", return_value={})
    opened = mocker.patch("jailbee.tmux.respawn_pane")
    if via_cli:
        mocker.patch.object(cli, "_load_or_exit", return_value=cfg)
        mocker.patch.object(cli, "_resolve_existing", return_value=(incus, "box"))
        mocker.patch.object(cli, "_load_global", return_value=Mock())
        mocker.patch("jailbee.agent_default.catalog", return_value={"claude": ("opus",)})
        mocker.patch("jailbee.agent_default.problems", return_value=[])
        mocker.patch.object(prompting, "is_interactive", return_value=False)
        result = CliRunner().invoke(
            cli.app,
            [
                "agent",
                "restart",
                "box",
                SID,
                "--agent",
                "claude",
                "--model",
                "opus",
                "--resume",
                "--yes",
            ],
        )
    else:
        result = agent_input.restart_session(cfg, incus, "box", SID, **(overrides or {}))
    return result, incus, opened


def test_restart_proxy_refuses_an_unrecoverable_profile(mocker):
    result, _, opened = _restart_case(mocker, ["claude"], None, overrides={"agent": "claude-jb"})
    assert result.code == "unavailable_agent"
    opened.assert_not_called()


def test_restart_refuses_when_the_adapter_cannot_resume(mocker):
    from jailbee.accounts.adapters.base import get_adapter

    class WithoutResume(type(get_adapter("claude"))):
        def resume_args(self, session_id):
            return None

    mocker.patch("jailbee.accounts.adapters.base.get_adapter", return_value=WithoutResume())
    result, _, opened = _restart_case(mocker, ["claude"], None, overrides={"resume": True})
    assert result.code == "unsupported_agent"
    opened.assert_not_called()


def test_restart_overrides_runner_and_resumes(mocker):
    result, _, opened = _restart_case(
        mocker,
        ["claude", "--model", "sonnet"],
        None,
        overrides={"agent": "claude-jb", "profile": "work", "model": "opus", "resume": True},
    )
    assert result.session_id == SID
    run = opened.call_args.args[3]
    assert "claude-jb -P work --model opus" in run
    assert f"--resume {SID}" in run
    assert "--session-id" not in run


def test_restart_as_uses_selected_runner_default_model(mocker):
    result, _, opened = _restart_case(
        mocker,
        ["claude-jb", "-P", "old", "--model", "jb.old.opus"],
        None,
        overrides={"agent": "claude", "model": None, "resume": True},
    )
    assert result.code == "restarted"
    run = opened.call_args.args[3]
    assert f"claude --resume {SID}" in run
    assert "--model" not in run


def test_restart_overrides_fresh_session(mocker):
    result, _, opened = _restart_case(
        mocker,
        ["claude-jb", "-P", "old", "--model", "sonnet"],
        None,
        overrides={"agent": "claude", "model": "opus", "resume": False},
    )
    assert result.session_id != SID
    run = opened.call_args.args[3]
    assert "claude --model opus" in run
    assert f"--session-id {result.session_id}" in run
    assert "--resume" not in run and "-P old" not in run


@pytest.mark.parametrize(
    ("launch_model", "model", "first_model", "expected"),
    [
        pytest.param(
            "opus[1m]",
            "claude-opus-4-6",
            "claude-opus-4-6",
            "'opus[1m]'",
            id="equivalent-alias",
        ),
        pytest.param(
            "opus[1m]",
            "claude-opus-4-5",
            "claude-opus-4-6",
            "claude-opus-4-5[1m]",
            id="same-family-switch",
        ),
        pytest.param(
            "claude-opus-4-6[1m]",
            "claude-opus-4-6",
            "claude-opus-4-6",
            "claude-opus-4-6[1m]",
            id="full-launch-id",
        ),
    ],
)
def test_restart_preserves_or_updates_model(mocker, launch_model, model, first_model, expected):
    result, _, opened = _restart_case(
        mocker, ["claude", "--model", launch_model], model, first_model=first_model
    )
    assert result.code == "restarted"
    assert expected in opened.call_args.args[3]


def test_restart_switched_model_keeps_context(mocker):
    result, _, opened = _restart_case(mocker, ["claude", "--model=opus[1m]"], "claude-sonnet-4-6")
    assert result.code == "restarted"
    assert "--model=claude-sonnet-4-6[1m]" in opened.call_args.args[3]


def test_restart_default_model_without_activity(mocker):
    result, _, opened = _restart_case(mocker, ["claude"], None)
    assert result.code == "restarted"
    assert "--model" not in opened.call_args.args[3]


def test_restart_unknown_proxy_profile_refused(mocker):
    result, incus, opened = _restart_case(mocker, ["claude-jb"], None)
    assert result.code == "unknown_launcher"
    incus.exec.assert_not_called()
    opened.assert_not_called()


def test_restart_other_agent_refused(mocker):
    result, incus, opened = _restart_case(mocker, ["claude"], None, agent="other")
    assert result.code == "unsupported_agent"
    incus.exec.assert_not_called()
    opened.assert_not_called()


@pytest.mark.parametrize("changed", [{"pid": 43}, {"proc_start": 124}, {"session_id": "other"}])
def test_restart_identity_change_never_kills(mocker, changed):
    result, incus, opened = _restart_case(
        mocker, ["claude", "--model", "opus"], None, changed=changed
    )
    assert result.code == "no_live_session"
    assert "changed before restart" in result.message
    incus.exec.assert_not_called()
    opened.assert_not_called()


def test_restart_switch_before_first_reply_overrides_different_family_alias(mocker):
    result, _, opened = _restart_case(
        mocker,
        ["claude", "--model", "opus[1m]"],
        "claude-sonnet-4-6",
        first_model="claude-sonnet-4-6",
    )
    assert result.code == "restarted"
    assert "claude-sonnet-4-6[1m]" in opened.call_args.args[3]
    assert "'opus[1m]'" not in opened.call_args.args[3]


def test_restart_switch_before_first_reply_overrides_full_launch_id(mocker):
    result, _, opened = _restart_case(
        mocker,
        ["claude", "--model", "claude-opus-4-6[1m]"],
        "claude-opus-4-5",
        first_model="claude-opus-4-5",
    )
    assert result.code == "restarted"
    assert "claude-opus-4-5[1m]" in opened.call_args.args[3]
    assert "claude-opus-4-6" not in opened.call_args.args[3]


def test_restart_unknown_baseline_uses_latest(mocker):
    result, _, opened = _restart_case(mocker, ["claude", "--model", "opus[1m]"], "claude-opus-4-5")
    assert result.code == "restarted"
    assert "claude-opus-4-5[1m]" in opened.call_args.args[3]


def test_restart_partial_model_override(mocker):
    result, _, opened = _restart_case(
        mocker,
        ["claude", "--model", "sonnet"],
        None,
        overrides={"model": "opus"},
    )
    assert result.code == "restarted"
    assert "--model opus" in opened.call_args.args[3]
    assert "--model sonnet" not in opened.call_args.args[3]


def test_restart_rejects_runner_problems_before_respawn(mocker):
    mocker.patch.object(cli, "_load_or_exit", return_value=Mock())
    mocker.patch.object(cli, "_resolve_existing", return_value=(Mock(), "box"))
    mocker.patch.object(cli, "_load_global", return_value=Mock())
    mocker.patch("jailbee.agent_default.catalog", return_value={"claude": ("opus",)})
    mocker.patch("jailbee.agent_default.problems", return_value=["runner unavailable"])
    restarted = mocker.patch.object(agent_input, "restart_session")
    result = CliRunner().invoke(
        cli.app,
        ["agent", "restart", "box", SID, "--agent", "claude", "--model", "opus", "--resume"],
    )
    assert result.exit_code == 5
    assert "runner unavailable" in result.output
    restarted.assert_not_called()


def test_restart_partial_profile_override(mocker):
    result, _, opened = _restart_case(
        mocker,
        ["claude-jb", "-P", "old", "--model", "sonnet"],
        None,
        profile="old",
        overrides={"profile": "new"},
    )
    assert result.code == "restarted"
    assert "claude-jb -P new" in opened.call_args.args[3]


def test_restart_cli_respawns_selected_runner(mocker):
    result, _, opened = _restart_case(mocker, ["claude", "--model", "sonnet"], None, via_cli=True)
    assert result.exit_code == 0, result.output
    assert "--model opus" in opened.call_args.args[3]
    assert f"--resume {SID}" in opened.call_args.args[3]


def test_guarded_restart_has_a_longer_limit_after_its_last_check(mocker):
    """Cut short like the checks, closing the old agent could leave no new one."""
    mocker.patch("jailbee.agent_input.time.monotonic", return_value=1000.0)
    order = []

    def last_check():
        order.append("checked")

    result, incus, opened = _restart_case(
        mocker, ["claude"], "claude-opus-5-6", overrides={"before_restart": last_check}
    )
    assert result.code == "restarted" and order == ["checked"]
    incus.with_exec_timeout.assert_called_once_with(None)
    lifted = incus.with_exec_timeout.return_value
    lifted.with_deadline.assert_called_once_with(1120.0)
    assert opened.call_args.args[0] is lifted.with_deadline.return_value


@pytest.mark.parametrize("box", ["draft", "stashed", "transcript-view"])
def test_guarded_restart_keeps_a_draft_that_nobody_asked_about(mocker, box):
    checked = []
    result, _, opened = _restart_case(
        mocker,
        ["claude"],
        "claude-opus-5-6",
        overrides={"before_restart": lambda: checked.append("checked")},
        box=box,
    )
    assert result.code == agent_input.INPUT_BLOCKED and "input box" in result.message
    assert checked == []  # Nothing is recorded as begun.
    opened.assert_not_called()


def test_a_restart_that_the_user_asked_for_does_not_look_for_a_draft(mocker):
    result, _, opened = _restart_case(mocker, ["claude"], "claude-opus-5-6", box="draft")
    assert result.code == "restarted"
    opened.assert_called_once()
