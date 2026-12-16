"""Closing a session kills its tmux window and touches nothing else."""

from unittest.mock import Mock

import pytest

from jailbee.agent_input import close_session
from jailbee.incus import IncusError

PROCESSES = "42 10 123 S 42 42 34816\n10 1 22 S 10 42 34816\n"


@pytest.fixture
def rig(tmp_path, monkeypatch):
    from jailbee.accounts.adapters.base import get_adapter

    adapter = get_adapter("claude")
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    record = sessions / "session.json"
    record.write_text('{"pid":42,"procStart":123,"status":"waiting","sessionId":"abc"}')
    transcript = tmp_path / "abc.jsonl"
    transcript.write_text('{"type":"user"}\n')
    monkeypatch.setattr(type(adapter), "session_home", lambda self, cfg, name: tmp_path)
    monkeypatch.setattr("jailbee.agent_input.wired_adapters", lambda cfg: [adapter])
    incus = Mock()
    incus.list_containers.return_value = [{"name": "box", "status": "Running"}]
    commands: list[str] = []

    def execute(_container, command):
        cmd = command[-1]
        commands.append(cmd)
        if cmd.startswith("import os"):
            return PROCESSES
        if "list-panes" in cmd:
            return "%1 10\n"
        return ""

    incus.exec.side_effect = execute
    return incus, commands, record, transcript


def test_close_kills_the_window_of_the_sessions_pane(rig):
    incus, commands, _, _ = rig
    result = close_session(Mock(), incus, "box", "abc")
    assert result.code == "closed"
    assert "tmux kill-window -t %1" in commands


def test_close_leaves_transcript_and_session_record_alone(rig):
    incus, _, record, transcript = rig
    before = (record.read_text(), transcript.read_text())
    close_session(Mock(), incus, "box", "abc")
    assert (record.read_text(), transcript.read_text()) == before
    assert incus.exec_with_input.call_count == 0


def test_close_unknown_session_kills_nothing(rig):
    incus, commands, _, _ = rig
    result = close_session(Mock(), incus, "box", "nope")
    assert result.code == "no_live_session"
    assert not any("kill" in c for c in commands)


def test_close_stopped_container(rig):
    incus, commands, _, _ = rig
    incus.list_containers.return_value = [{"name": "box", "status": "Stopped"}]
    assert close_session(Mock(), incus, "box", "abc").code == "container_not_running"
    assert not any("kill" in c for c in commands)


def test_close_session_in_no_pane(rig):
    incus, commands, _, _ = rig
    incus.exec.side_effect = lambda _c, command: (
        PROCESSES if command[-1].startswith("import os") else ""
    )
    assert close_session(Mock(), incus, "box", "abc").code == "no_pane"
    assert not any("kill" in c for c in commands)


def test_close_refuses_if_the_pane_is_reused_before_close(rig):
    incus, commands, record, _ = rig
    inner = incus.exec.side_effect
    replaced = PROCESSES.replace("42 10 123", "42 10 456")

    def execute(container, command):
        if command[0] == "python3" and commands:
            record.write_text('{"pid":42,"procStart":456,"status":"idle","sessionId":"abc"}')
            return replaced
        return inner(container, command)

    incus.exec.side_effect = execute
    assert close_session(Mock(), incus, "box", "abc").code == "no_live_session"
    assert not any("kill-window" in cmd for cmd in commands)


def test_close_reports_tmux_failure(rig):
    incus, _, _, _ = rig
    inner = incus.exec.side_effect

    def execute(c, command):
        if "kill-window" in command[-1]:
            raise IncusError("boom")
        return inner(c, command)

    incus.exec.side_effect = execute
    assert close_session(Mock(), incus, "box", "abc").code == "close_error"


# --- CLI ---------------------------------------------------------------------


@pytest.fixture
def cli_seams(monkeypatch):
    from jailbee import agent_input, cli
    from jailbee.accounts.models import AgentSession

    monkeypatch.setattr(cli, "_load_or_exit", lambda _: Mock())
    incus = Mock()
    seen: dict[str, object] = {}

    def resolve(cfg, name, **kwargs):
        seen["always_prompt"] = kwargs.get("always_prompt")
        return incus, "box"

    monkeypatch.setattr(cli, "_resolve_existing", resolve)
    sessions = [AgentSession("claude", 42, 10, "idle", None, None, None, "abc")]
    monkeypatch.setattr(agent_input, "live_sessions", lambda *args: sessions)
    closer = Mock(return_value=agent_input.Outcome("closed", "Closed session abc"))
    monkeypatch.setattr(agent_input, "close_session", closer)
    return closer, seen


def test_cli_closes_the_named_session(cli_seams):
    from typer.testing import CliRunner

    from jailbee import cli

    closer, seen = cli_seams
    result = CliRunner().invoke(cli.app, ["agent", "close", "box", "abc"])
    assert result.exit_code == 0, result.output
    assert closer.call_args.args[2:] == ("box", "abc")
    assert seen["always_prompt"] is True


def test_cli_single_session_is_still_picked_and_confirmed(cli_seams, monkeypatch):
    from typer.testing import CliRunner

    from jailbee import cli, prompting

    closer, _ = cli_seams
    asked = {}
    monkeypatch.setattr(prompting, "is_interactive", lambda: True)

    def select(noun, options, **kw):
        asked["select"] = noun
        return options[0].value

    monkeypatch.setattr(prompting, "_select", select)
    monkeypatch.setattr(prompting, "_confirm", lambda question, default: asked.update(c=default))
    result = CliRunner().invoke(cli.app, ["agent", "close", "box"])
    assert asked["select"] == "session"  # the picker shows for one candidate
    assert asked["c"] is False  # a bare Enter does not consent
    assert result.exit_code != 0
    closer.assert_not_called()  # an unanswered confirmation closes nothing


def test_cli_confirmed_pick_closes(cli_seams, monkeypatch):
    from typer.testing import CliRunner

    from jailbee import cli, prompting

    closer, _ = cli_seams
    monkeypatch.setattr(prompting, "is_interactive", lambda: True)
    monkeypatch.setattr(prompting, "_select", lambda noun, options, **kw: options[0].value)
    monkeypatch.setattr(prompting, "_confirm", lambda question, default: True)
    result = CliRunner().invoke(cli.app, ["agent", "close", "box"])
    assert result.exit_code == 0, result.output
    assert closer.call_args.args[2:] == ("box", "abc")


def test_cli_missing_session_noninteractive_names_candidates(cli_seams):
    from typer.testing import CliRunner

    from jailbee import cli

    closer, _ = cli_seams
    result = CliRunner().invoke(cli.app, ["agent", "close", "box"])
    assert result.exit_code == 2
    assert "abc" in result.output
    closer.assert_not_called()


@pytest.mark.parametrize(
    ("code", "exit_code"),
    [("container_not_running", 3), ("no_live_session", 4), ("no_pane", 6), ("close_error", 9)],
)
def test_cli_reports_distinct_refusal(cli_seams, code, exit_code):
    from typer.testing import CliRunner

    from jailbee import agent_input, cli

    closer, _ = cli_seams
    closer.return_value = agent_input.Outcome(code, "refused")
    result = CliRunner().invoke(cli.app, ["agent", "close", "box", "abc"])
    assert result.exit_code == exit_code
    assert "refused" in result.output
