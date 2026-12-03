"""Container command tree and early startup checks."""

import subprocess
import sys
from pathlib import Path

import pytest
import typer.main
from typer.testing import CliRunner

from jailbee import cli_context


def test_host_commands_snapshot():
    from jailbee.cli import app

    assert (
        cli_context.HOST_COMMANDS
        == set(typer.main.get_command(app).commands) - cli_context.SHARED_COMMANDS
    )


@pytest.mark.parametrize(
    "args",
    [
        ["agent", "use"],
        ["agent", "show"],
        ["agent", "open"],
        ["pr", "push"],
        ["pr", "bind", "dev", "42"],
        ["pr", "unbind"],
        ["pr", "fetch"],
        ["pr", "ls"],
        ["pr", "open"],
        ["issue", "apply"],
        ["issue", "resolve"],
        ["outbox", "apply"],
        ["outbox", "resolve"],
        ["outbox", "browse"],
        ["outbox", "clear"],
        ["config", "edit", "schema"],
        ["config", "show"],
        ["config", "migrate"],
        ["config", "init"],
        ["litellm", "up"],
        ["litellm", "login"],
    ],
)
def test_shared_host_subcommands_get_host_hint(args):
    from jailbee.container_cli import container_app

    result = CliRunner().invoke(container_app, args)
    assert result.exit_code == 2
    assert f"`jailbee {' '.join(args[:2])}` runs on the host" in result.output
    assert "No such command" not in result.output


@pytest.mark.parametrize(
    "args",
    [
        ["agent", "modles"],
        ["pr", "psuh"],
        ["issue", "aply"],
        ["outbox", "aply"],
        ["pr", "review", "aply"],
        ["config", "edti"],
    ],
)
def test_shared_group_typos_stay_unknown_commands(args):
    from jailbee.container_cli import container_app

    result = CliRunner().invoke(container_app, args)
    assert result.exit_code == 2
    assert "No such command" in result.output
    assert "runs on the host" not in result.output


@pytest.mark.parametrize(
    "args",
    [
        ["pr", "review", "add"],
        ["issue", "create"],
        ["outbox", "submit"],
        ["agent", "models"],
        ["service", "refresh"],
        ["config", "validate"],
        ["litellm", "quota"],
    ],
)
def test_shared_container_subcommands_still_resolve(args):
    from jailbee.container_cli import container_app

    result = CliRunner().invoke(container_app, [*args, "--help"])
    assert result.exit_code == 0
    assert "runs on the host" not in result.output


def test_shared_host_subcommands_snapshot():
    from jailbee.cli import app
    from jailbee.container_cli import HOST_SUBCOMMANDS, container_app

    host = typer.main.get_command(app)
    container = typer.main.get_command(container_app)
    actual = {}
    for name in cli_context.SHARED_COMMANDS - {"version", "quota"}:
        commands = set(host.commands[name].commands) - set(container.commands[name].commands)
        if commands:
            actual[name] = frozenset(commands)
    assert HOST_SUBCOMMANDS == actual


def test_container_validate_config_help():
    from jailbee.container_cli import container_app

    result = CliRunner().invoke(container_app, ["config", "validate", "--help"])
    assert result.exit_code == 0
    assert "Path to" in result.output


def test_container_help_lists_only_shared():
    from jailbee.container_cli import container_app

    result = CliRunner().invoke(container_app, ["--help"])
    assert result.exit_code == 0
    assert "config" in result.output and "version" in result.output
    assert all(name not in result.output for name in ("destroy", "orchestrate", "new"))


def test_container_cli_lists_inbox():
    from jailbee.container_cli import container_app

    result = CliRunner().invoke(container_app, ["--help"])
    assert result.exit_code == 0
    assert "inbox" in result.output


@pytest.mark.parametrize("handshake", [False, True])
def test_container_cli_inbox_publishes_request(monkeypatch, mocker, tmp_path, handshake):
    from jailbee import container_cli

    identity = tmp_path / "VERSION"
    identity.write_text("1.8.1 aaaa\n")
    monkeypatch.setattr(container_cli, "VERSION_FILE", identity)
    sock = tmp_path / "broker.sock"
    sock.touch()
    monkeypatch.setenv("JAILBEE_ORCHESTRATION_SOCKET", str(sock))
    target = mocker.patch("jailbee.inbox.socket_cli.cmd_send", return_value=3)
    prefix = ["--expect-version", "1.8.1 aaaa"] if handshake else []
    result = CliRunner().invoke(
        container_cli.container_app, [*prefix, "inbox", "send", "message", "--text", "x"]
    )
    assert result.exit_code == 3
    target.assert_called_once()
    assert target.call_args.args[0].type == "message"
    assert target.call_args.args[0].text == "x"


def test_container_cli_inbox_help_and_version_gate(monkeypatch, tmp_path):
    from jailbee import container_cli

    identity = tmp_path / "VERSION"
    identity.write_text("1.8.1 aaaa\n")
    monkeypatch.setattr(container_cli, "VERSION_FILE", identity)
    runner = CliRunner()
    result = runner.invoke(
        container_cli.container_app, ["--expect-version", "1.8.1 aaaa", "inbox", "--help"]
    )
    assert result.exit_code == 0
    assert "Usage:" in result.output and "inbox" in result.output
    result = runner.invoke(
        container_cli.container_app, ["--expect-version", "wrong", "inbox", "--help"]
    )
    assert result.exit_code == 86
    assert "version mismatch" in result.output


def test_container_main_dispatches_inbox_through_typer(monkeypatch, mocker, tmp_path):
    from jailbee import container_main

    monkeypatch.setattr(container_main.container_deps, "check", lambda: None)
    monkeypatch.setattr(container_main, "PACKAGE_DIR", tmp_path)
    monkeypatch.setattr(sys, "argv", ["jailbee", "inbox", "--help"])
    target = mocker.patch("jailbee.container_cli.container_app", side_effect=SystemExit(0))
    with pytest.raises(SystemExit) as exc:
        container_main.main()
    assert exc.value.code == 0
    target.assert_called_once_with(prog_name="jailbee")


def test_expect_version_mismatch_exits_86(tmp_path, monkeypatch):
    from jailbee import container_cli

    identity = tmp_path / "VERSION"
    identity.write_text("1.8.1 aaaa\n")
    monkeypatch.setattr(container_cli, "VERSION_FILE", identity)
    runner = CliRunner()
    assert (
        runner.invoke(
            container_cli.container_app, ["--expect-version", "1.8.1 bbbb", "version"]
        ).exit_code
        == 86
    )
    assert (
        runner.invoke(
            container_cli.container_app, ["--expect-version", "1.8.1 aaaa", "version"]
        ).exit_code
        == 0
    )


@pytest.mark.parametrize("option", ["--version", "--help"])
@pytest.mark.parametrize("before", [True, False])
def test_skew_beats_eager_options(tmp_path, monkeypatch, option, before):
    from jailbee import container_cli

    identity = tmp_path / "VERSION"
    identity.write_text("1.8.1 aaaa\n")
    monkeypatch.setattr(container_cli, "VERSION_FILE", identity)
    handshake = ["--expect-version", "1.8.1 bbbb"]
    args = [*handshake, option] if before else [option, *handshake]
    result = CliRunner().invoke(container_cli.container_app, args)
    assert result.exit_code == 86
    assert CliRunner().invoke(container_cli.container_app, [option]).exit_code == 0


def test_identity_stays_on_imported_stage_after_symlink_swap(tmp_path):
    import shutil

    from jailbee import container_cli

    first = tmp_path / "app-first"
    second = tmp_path / "app-second"
    first.mkdir()
    second.mkdir()
    shutil.copytree(
        Path(container_cli.__file__).parent,
        first / "jailbee",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    (first / "VERSION").write_text("1.8.1 aaaa\n")
    (first / "jailbee" / "_build_info.json").write_text(
        '{"commit": "abcdef1234567890123456789012345678901234", "dirty": false}'
    )
    (second / "VERSION").write_text("1.8.1 bbbb\n")
    current = tmp_path / "current"
    current.symlink_to(first, target_is_directory=True)
    script = """
import sys
from pathlib import Path
from jailbee.container_cli import container_app
current = Path(sys.argv[1])
current.unlink()
current.symlink_to(sys.argv[2], target_is_directory=True)
sys.argv = ['jailbee', '--expect-version', '1.8.1 aaaa', 'version']
container_app()
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(current), str(second)],
        cwd=tmp_path,
        env={"PYTHONPATH": str(current)},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "(abcdef1)" in result.stdout


def test_staged_version_never_imports_host_dependencies_or_spawns(tmp_path):
    import shutil

    from jailbee import container_cli

    shutil.copytree(
        Path(container_cli.__file__).parent,
        tmp_path / "jailbee",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    (tmp_path / "jailbee" / "_build_info.json").write_text(
        '{"commit": "abcdef1234567890123456789012345678901234", "dirty": true}'
    )
    script = """
import sys
import subprocess
import builtins
original = builtins.__import__
def guarded(name, *args, **kwargs):
    if name in {'jailbee.git', 'jailbee.config', 'pydantic', 'yaml'}:
        raise AssertionError('host import: ' + name)
    return original(name, *args, **kwargs)
def no_spawn(*args, **kwargs):
    raise AssertionError('spawn')
builtins.__import__ = guarded
subprocess.Popen = no_spawn
from jailbee.container_cli import container_app
sys.argv = ['jailbee', '--version']
container_app()
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env={"PYTHONPATH": str(tmp_path)},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "(abcdef1-dirty)" in result.stdout


def test_fresh_import_dependency_gate_blocks_typer():
    script = """
import builtins
original = builtins.__import__
def guarded(name, *args, **kwargs):
    if name == 'typer' or name.startswith('typer.') or name == 'jailbee.container_cli':
        raise AssertionError('early import: ' + name)
    return original(name, *args, **kwargs)
builtins.__import__ = guarded
from jailbee import container_main
container_main.container_deps.check = lambda: 'deps unavailable'
container_main.main()
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
    assert result.returncode == 87, result.stderr
    assert "deps unavailable" in result.stderr


def test_container_host_command_errors(monkeypatch, capsys):
    from jailbee import container_main

    monkeypatch.setattr(container_main.container_deps, "check", lambda: None)
    monkeypatch.setattr(container_main, "PACKAGE_DIR", container_main.Path(__file__).parent)
    monkeypatch.setattr(sys, "argv", ["jailbee", "new"])
    with pytest.raises(SystemExit) as exc:
        container_main.main()
    assert exc.value.code == 2
    assert "`jailbee new` runs on the host" in capsys.readouterr().err


def test_deps_failure_before_typer(monkeypatch, capsys):
    import builtins

    from jailbee import container_main

    original_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        assert name not in {"typer", "jailbee.container_cli"}
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    monkeypatch.setattr(container_main.container_deps, "check", lambda: "deps unavailable")
    with pytest.raises(SystemExit) as exc:
        container_main.main()
    assert exc.value.code == 87
    assert "deps unavailable" in capsys.readouterr().err


def test_missing_mount(monkeypatch, tmp_path, capsys):
    from jailbee import container_main

    monkeypatch.setattr(container_main.container_deps, "check", lambda: None)
    monkeypatch.setattr(container_main, "PACKAGE_DIR", tmp_path / "missing")
    with pytest.raises(SystemExit) as exc:
        container_main.main()
    assert exc.value.code == 88
    assert "run `jb apply` on the host" in capsys.readouterr().err


def test_container_cli_inbox_end_to_end(monkeypatch, tmp_path):
    """The container CLI reports a missing broker instead of falling back to files."""
    from jailbee import container_cli

    monkeypatch.setenv("JAILBEE_ORCHESTRATION_SOCKET", str(tmp_path / "missing.sock"))
    app = container_cli.container_app
    runner = CliRunner()

    missing = runner.invoke(app, ["inbox"])
    assert missing.exit_code == 2
    assert "Missing command" in missing.output

    for alias in (["inbox", "help"], ["inbox", "-h"], ["inbox", "--help"]):
        shown = runner.invoke(app, alias)
        assert shown.exit_code == 0, alias
        assert "send" in shown.output and "wait" in shown.output

    wait_help = runner.invoke(app, ["inbox", "wait", "--help"])
    assert "default 30m" in " ".join(wait_help.output.split())

    sent = runner.invoke(app, ["inbox", "send", "message", "--text", "hello"])
    assert sent.exit_code == 4
    assert "broker socket is missing" in sent.output
    assert not (tmp_path / "outbox").exists()


@pytest.mark.parametrize("argv", [["--help"], ["inbox", "--bogus"], ["service", "--bogus"]])
def test_container_main_names_program_jailbee(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
) -> None:
    from jailbee import container_main

    monkeypatch.setattr(container_main.container_deps, "check", lambda: None)
    monkeypatch.setattr(container_main, "PACKAGE_DIR", tmp_path)
    monkeypatch.setattr(sys, "argv", ["python -m jailbee.container_main", *argv])
    with pytest.raises(SystemExit):
        container_main.main()
    captured = capsys.readouterr()
    out = captured.out + captured.err
    assert "Usage: jailbee" in out
    assert "container_main" not in out


def test_litellm_quota_passes_options(monkeypatch):
    from jailbee import litellm_quota
    from jailbee.container_cli import container_app

    seen = {}

    def fake(**kwargs):
        seen.update(kwargs)
        return 1

    monkeypatch.setattr(litellm_quota, "quota", fake)

    result = CliRunner().invoke(container_app, ["litellm", "quota", "-P", "mix", "--json"])

    assert result.exit_code == 1
    assert seen == {"profile": "mix", "as_json": True}


def test_top_level_quota_only_shows_current_grant(tmp_path, monkeypatch):
    import hashlib
    import json
    from datetime import UTC, datetime, timedelta

    from jailbee.container_cli import container_app

    home = tmp_path / "claude"
    home.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    monkeypatch.setenv("CLAUDE_SECURESTORAGE_CONFIG_DIR", str(home))
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    monkeypatch.delenv("JAILBEE_LITELLM_PROFILE", raising=False)
    (home / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {"refreshToken": "own"}}))
    directory = home / "jailbee" / "quota"
    directory.mkdir(parents=True)
    now = datetime.now(UTC)
    for number, token, percent in [(1, "own", 42), (2, "other", 99)]:
        session = f"00000000-0000-0000-0000-{number:012d}"
        (directory / f"{session}.json").write_text(
            json.dumps(
                {
                    "session_id": session,
                    "observed_at": now.isoformat(),
                    "grant_fingerprint": hashlib.sha256(token.encode()).hexdigest(),
                    "windows": [
                        {
                            "name": "five_hour",
                            "used_percentage": percent,
                            "resets_at": (now + timedelta(hours=1)).isoformat(),
                        }
                    ],
                }
            )
        )
    result = CliRunner().invoke(container_app, ["quota", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == [
        {
            "name": "five_hour",
            "used_percentage": 42,
            "resets_at": (now + timedelta(hours=1)).isoformat(),
        }
    ]
    (home / ".credentials.json").unlink()
    result = CliRunner().invoke(container_app, ["quota", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == []


def test_top_level_quota_proxy_preserves_options(monkeypatch):
    from jailbee import litellm_quota
    from jailbee.container_cli import container_app

    monkeypatch.setenv("JAILBEE_DEFAULT_AGENT", "claude-jb")
    calls = []
    monkeypatch.setattr(litellm_quota, "quota", lambda **kw: calls.append(kw) or 0)
    result = CliRunner().invoke(container_app, ["quota", "-P", "mix", "--json"])
    assert result.exit_code == 0, result.output
    assert calls == [{"profile": "mix", "as_json": True}]
