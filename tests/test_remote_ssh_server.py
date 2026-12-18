"""Authentication, channel policy, dispatch, and listener lifecycle without sockets."""

from __future__ import annotations

import asyncio
import io
import logging
import signal
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import asyncssh
import pytest
from sqlmodel import Session

from jailbee.config import ConfigError
from jailbee.config.models_remote import (
    RemoteCommandPolicy,
    RemoteConfig,
    RemoteMountRoot,
    RemoteSSHConfig,
)
from jailbee.db.models import RegisteredRepo
from jailbee.global_config import GlobalConfig, default_global_config_path
from jailbee.remote_ssh import overrides as overrides_module
from jailbee.remote_ssh import server
from jailbee.remote_ssh.keys import ssh_paths
from jailbee.remote_ssh.pty import ChildSpec, PTYError
from jailbee.remote_ssh.router import help_text
from jailbee.remote_ssh.session import WaypipeSession

PUBLIC_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBsz47IcK4hPdHS7xOXNGafb/Uw3epmEsD7xIJn434n6"
FINGERPRINT = "SHA256:qLBHzrI/tje39Belv8gH7aaz1iprjQMjKh4sbnQnFT4"
SOURCE = ("192.0.2.10", 43123)


@pytest.fixture
def tmp_path(short_tmp_path: Path) -> Path:
    """`short_tmp_path`: the waypipe link and gpg forward sockets this module
    creates live under it, and the server refuses a forward whose socket path
    exceeds the AF_UNIX limit."""
    return short_tmp_path


@pytest.fixture(autouse=True)
def _short_state_home(monkeypatch, tmp_path):
    """Point XDG_STATE_HOME (the waypipe link dir's root) at the short dir."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))


@pytest.fixture
def connection():
    extra = {"peername": SOURCE}
    conn = Mock(spec=asyncssh.SSHServerConnection)
    conn.get_extra_info.side_effect = extra.get
    conn.set_extra_info.side_effect = lambda **values: extra.update(values)
    return conn


@pytest.fixture
def ssh_server(connection):
    instance = server.JailbeeSSHServer()
    instance.connection_made(connection)
    return instance


@pytest.fixture
def authorized_file():
    path = ssh_paths().authorized_keys
    path.parent.mkdir(parents=True)
    path.write_text(PUBLIC_KEY + " owner-comment-must-not-be-logged\n")
    return path


@pytest.fixture
def public_key():
    return asyncssh.import_public_key(PUBLIC_KEY)


@pytest.mark.parametrize("username", ["root", "", "Jailbee", "jailbee "])
def test_only_fixed_username_can_authenticate(ssh_server, authorized_file, public_key, username):
    assert ssh_server.begin_auth(username) is True
    assert ssh_server.validate_public_key(username, public_key) is False


def test_known_key_stores_sha256_fingerprint(ssh_server, connection, authorized_file, public_key):
    assert ssh_server.begin_auth("jailbee") is True
    assert ssh_server.public_key_auth_supported() is True
    assert ssh_server.validate_public_key("jailbee", public_key) is True
    assert connection.get_extra_info("jailbee_key_fingerprint") == FINGERPRINT


def test_incoming_key_requests_sha256_explicitly(ssh_server, authorized_file):
    key = Mock(spec=asyncssh.SSHKey)
    key.get_fingerprint.return_value = FINGERPRINT
    ssh_server.begin_auth("jailbee")
    assert ssh_server.validate_public_key("jailbee", key) is True
    key.get_fingerprint.assert_called_once_with("sha256")


def test_unknown_key_is_rejected(ssh_server, connection, authorized_file):
    ssh_server.begin_auth("jailbee")
    key = asyncssh.generate_private_key("ssh-ed25519")
    assert ssh_server.validate_public_key("jailbee", key) is False
    assert connection.get_extra_info("jailbee_key_fingerprint") is None


def test_each_auth_reads_added_and_removed_keys(
    ssh_server, connection, authorized_file, public_key
):
    replacement = asyncssh.generate_private_key("ssh-ed25519")
    ssh_server.begin_auth("jailbee")
    assert ssh_server.validate_public_key("jailbee", public_key) is True
    authorized_file.write_bytes(replacement.export_public_key())
    ssh_server.begin_auth("jailbee")
    assert connection.get_extra_info("jailbee_key_fingerprint") is None
    assert ssh_server.validate_public_key("jailbee", public_key) is False
    assert ssh_server.validate_public_key("jailbee", replacement) is True


def test_missing_key_file_requires_auth_and_rejects_key(ssh_server, public_key):
    assert ssh_server.begin_auth("jailbee") is True
    assert ssh_server.validate_public_key("jailbee", public_key) is False


@pytest.mark.parametrize(
    "entry",
    [
        'command="secret-command" ' + PUBLIC_KEY,
        'environment="SECRET=value" ' + PUBLIC_KEY,
        'from="127.0.0.1" ' + PUBLIC_KEY,
        "no-pty " + PUBLIC_KEY,
        "restrict " + PUBLIC_KEY,
        "cert-authority " + PUBLIC_KEY,
        "@cert-authority " + PUBLIC_KEY,
        "ssh-ed25519 invalid-base64",
        PUBLIC_KEY.replace("ssh-ed25519", "ssh-rsa"),
        PUBLIC_KEY.replace("ssh-ed25519", "ssh-ed25519-cert-v01@openssh.com"),
    ],
)
def test_manual_invalid_entries_fail_closed_after_previous_auth(
    ssh_server, authorized_file, public_key, connection, entry, caplog
):
    ssh_server.begin_auth("jailbee")
    assert ssh_server.validate_public_key("jailbee", public_key) is True
    authorized_file.write_text(entry + "\n")
    with caplog.at_level(logging.INFO):
        assert ssh_server.begin_auth("jailbee") is True
        assert ssh_server.validate_public_key("jailbee", public_key) is False
    assert connection.get_extra_info("jailbee_key_fingerprint") is None
    assert PUBLIC_KEY not in caplog.text
    assert "secret-command" not in caplog.text
    assert "SECRET=value" not in caplog.text


def test_key_read_error_does_not_reuse_previous_authorization(
    ssh_server, authorized_file, public_key, mocker
):
    ssh_server.begin_auth("jailbee")
    mocker.patch.object(server, "read_authorized_keys", side_effect=PermissionError("private path"))
    assert ssh_server.begin_auth("jailbee") is True
    assert ssh_server.validate_public_key("jailbee", public_key) is False


def test_authentication_state_is_per_connection(ssh_server, authorized_file, public_key):
    ssh_server.begin_auth("jailbee")
    other = server.JailbeeSSHServer()
    other.connection_made(Mock(spec=asyncssh.SSHServerConnection))
    authorized_file.write_text("")
    other.begin_auth("jailbee")
    assert ssh_server.validate_public_key("jailbee", public_key) is True
    assert other.validate_public_key("jailbee", public_key) is False


def test_default_password_keyboard_and_host_auth_remain_unavailable(ssh_server):
    # AsyncSSH's keyboard-interactive default is NotImplemented and delegates
    # to password support. Exercise its actual resolution without a socket.
    conn = SimpleNamespace(_owner=ssh_server, _password_auth=True, _kbdint_auth=True)
    assert asyncssh.SSHServerConnection.password_auth_supported(conn) is False
    assert asyncssh.SSHServerConnection.kbdint_auth_supported(conn) is False
    assert ssh_server.host_based_auth_supported() is False


@pytest.mark.parametrize(
    ("callback", "arguments"),
    [
        ("connection_requested", ("target.example", 80, "192.0.2.10", 43123)),
        ("server_requested", ("0.0.0.0", 8080)),
        ("unix_connection_requested", ("/tmp/target.sock",)),
        ("unix_server_requested", ("/tmp/listen.sock",)),
    ],
)
def test_forwarding_is_explicitly_refused_even_if_upstream_default_changes(
    ssh_server, monkeypatch, callback, arguments
):
    monkeypatch.setattr(asyncssh.SSHServer, callback, lambda *args: True)
    assert getattr(ssh_server, callback)(*arguments) is False


@pytest.mark.parametrize("callback", ["tun_requested", "tap_requested"])
def test_tunnel_requests_remain_refused(ssh_server, callback):
    assert getattr(ssh_server, callback)(None) is False


@pytest.mark.parametrize("failure", [None, ConnectionResetError("private disconnect message")])
def test_connection_audit_identifies_source_key_and_safe_disconnect_reason(
    ssh_server, authorized_file, public_key, caplog, failure
):
    with caplog.at_level(logging.INFO):
        ssh_server.begin_auth("jailbee")
        assert ssh_server.validate_public_key("jailbee", public_key) is True
        ssh_server.connection_lost(failure)
    assert "192.0.2.10" in caplog.text
    assert FINGERPRINT in caplog.text
    assert ("closed" if failure is None else "ConnectionResetError") in caplog.text
    assert PUBLIC_KEY not in caplog.text
    assert "owner-comment-must-not-be-logged" not in caplog.text
    assert "private disconnect message" not in caplog.text


def actual_process(command=None, *, term=None, env=None, raw_env=None, subsystem=None, extra=None):
    """Keep AsyncSSH process/stream APIs real and mock only the transport channel."""
    channel = Mock(spec=asyncssh.SSHServerChannel)
    channel.get_encoding.return_value = (None, "strict")
    channel.get_loop.return_value = asyncio.get_running_loop()
    channel.get_recv_window.return_value = 2097152
    channel.get_read_datatypes.return_value = [None]
    channel.get_write_datatypes.return_value = [None, 1]
    channel.get_terminal_type.return_value = term
    channel.get_terminal_size.return_value = (80, 24, 0, 0)
    channel.get_command.return_value = command
    channel.get_environment.return_value = env or {}
    channel.get_environment_bytes.return_value = raw_env or {}
    channel.get_subsystem.return_value = subsystem
    channel.get_extra_info.side_effect = {
        "peername": SOURCE,
        "jailbee_key_fingerprint": FINGERPRINT,
        **(extra or {}),
    }.get
    process = asyncssh.SSHServerProcess(lambda _: None, None, 3, False)
    process.connection_made(channel)
    process._start_process(
        asyncssh.SSHReader(process, channel),
        asyncssh.SSHWriter(process, channel),
        asyncssh.SSHWriter(process, channel, 1),
    )
    return process, channel


def session(command=None, overrides=None, **kwargs):
    async def run():
        process, channel = actual_process(command, **kwargs)
        original_exit, original_signal = process.exit, process.exit_with_signal
        await server.handle_process(process, overrides)
        assert process.exit == original_exit
        assert process.exit_with_signal == original_signal
        return process, channel

    return asyncio.run(run())


def output(channel, datatype=None):
    return b"".join(
        data
        for data, stream in (item.args for item in channel.write.call_args_list)
        if stream == datatype
    )


@pytest.fixture
def child(mocker):
    async def completed(process, spec):
        process.exit(7)

    return mocker.patch.object(server, "run_child", side_effect=completed)


@pytest.fixture
def configured(mocker):
    ssh = RemoteSSHConfig(console=True, exec=True, commands=RemoteCommandPolicy(mode="full"))
    config = GlobalConfig(remote=RemoteConfig(ssh=ssh))
    return mocker.patch.object(server, "load_global_config", return_value=(config, []))


@pytest.fixture
def repo(tmp_path, db_engine, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    with Session(db_engine) as db:
        db.add(
            RegisteredRepo(
                container_prefix="project",
                repo_root=str(root),
                registered_at=datetime(2026, 9, 18, tzinfo=UTC),
            )
        )
        db.commit()
    monkeypatch.setattr("jailbee.remote_ssh.router.get_engine", lambda: db_engine)
    monkeypatch.setattr("jailbee.remote_ssh.repo_scope.get_engine", lambda: db_engine)
    return root


@pytest.mark.parametrize("command", [None, "", "  "])
def test_missing_command_prints_enabled_binary_help_and_succeeds(command, child):
    _, channel = session(command)
    assert output(channel) == help_text(RemoteSSHConfig()).encode()
    assert output(channel).startswith(
        b"Available remote commands:\n  help\n  dashboard\n  console [--repo PREFIX]\n"
        b"  repos\n  COMMAND [ARGS...] [--repo PREFIX]\n\nCommands this session may run:\n"
    )
    assert output(channel, 1) == b""
    channel.exit.assert_called_once_with(0)
    child.assert_not_awaited()


def test_commandless_help_uses_crlf_when_a_pty_was_negotiated(child):
    """Regression: a raw client terminal has no kernel pty to expand ONLCR.

    `ssh -t ...` (or a plain `ssh ...` login, which OpenSSH auto-requests a
    PTY for) left every line of the server's own help text with no carriage
    return, stacking output diagonally. Only server-written text needs this;
    child process output goes through a real pty in `pty.py` and already
    gets CRLF for free.
    """
    _, channel = session(None, term="xterm")
    assert output(channel) == help_text(RemoteSSHConfig()).replace("\n", "\r\n").encode()
    channel.exit.assert_called_once_with(0)


def test_commandless_help_stays_bare_lf_without_a_pty(child):
    """`ssh -T ...` (no PTY at all): output must remain byte-exact."""
    _, channel = session(None)
    assert output(channel) == help_text(RemoteSSHConfig()).encode()
    assert b"\r\n" not in output(channel)


def test_each_process_loads_fresh_config_for_help_and_policy(child, repo):
    path = default_global_config_path()
    path.parent.mkdir(parents=True)
    path.write_text("remote:\n  ssh:\n    exec: true\n    commands:\n      mode: full\n")
    _, first = session("--repo project ls")
    first.exit.assert_called_once_with(7)
    path.write_text(
        "remote:\n  ssh:\n    dashboard: false\n    console: true\n    exec: false\n"
        "    commands:\n      mode: full\n"
    )
    _, help_channel = session()
    assert output(help_channel) == (
        b"Available remote commands:\n  help\n  console [--repo PREFIX]\n"
    )
    _, last = session("--repo project ls")
    last.exit.assert_called_once_with(2)
    assert b"execution is disabled" in output(last, 1)
    assert child.await_count == 1


def test_commandless_login_uses_configured_dashboard_and_explicit_help(child, mocker):
    ssh = RemoteSSHConfig(default_entrypoint="dashboard")
    mocker.patch.object(
        server, "load_global_config", return_value=(GlobalConfig(remote=RemoteConfig(ssh=ssh)), [])
    )
    _, dashboard = session(term="xterm")
    assert child.await_args.args[1].argv[:4] == (sys.executable, "-m", "jailbee", "dashboard")
    dashboard.exit.assert_called_once_with(7)

    _, help_channel = session("help")
    assert output(help_channel) == help_text(ssh).encode()
    help_channel.exit.assert_called_once_with(0)
    assert child.await_count == 1


def test_commandless_dashboard_without_pty_is_rejected(child, mocker):
    ssh = RemoteSSHConfig(default_entrypoint="dashboard")
    mocker.patch.object(
        server, "load_global_config", return_value=(GlobalConfig(remote=RemoteConfig(ssh=ssh)), [])
    )
    _, channel = session()
    assert b"retry with ssh -t" in output(channel, 1)
    channel.exit.assert_called_once_with(2)
    child.assert_not_awaited()


@pytest.mark.parametrize("command", ["dashboard", "console", "console --repo project"])
def test_interactive_routes_require_pty(command, child, configured, repo):
    _, channel = session(command)
    assert output(channel, 1) == b"This entry point requires a PTY; retry with ssh -t.\n"
    assert output(channel) == b""
    channel.exit.assert_called_once_with(2)
    child.assert_not_awaited()


@pytest.mark.parametrize(
    ("command", "arguments", "requires_pty", "has_repo"),
    [
        ("dashboard", ("dashboard",), True, False),
        ("console", ("_remote-console",), True, False),
        ("console --repo project", ("_remote-console", "--repo", "project"), True, True),
        ("--repo project ls --all", ("ls", "--all"), False, True),
        ('--repo project new "literal ; $(value)"', ("new", "literal ; $(value)"), False, True),
    ],
)
def test_dispatch_uses_current_python_literal_argv_and_selected_cwd(
    command, arguments, requires_pty, has_repo, child, configured, repo, tmp_path, mocker
):
    fallback = tmp_path / "state"
    mocker.patch.object(server, "state_dir", return_value=fallback)
    process, channel = session(command, term="xterm" if requires_pty else None)
    expected_argv = (sys.executable, "-m", "jailbee", *arguments)
    if arguments[0] == "_remote-console":
        # `configured`'s own ssh policy, serialized: see
        # test_console_receives_the_session_effective_policy for the
        # dedicated regression test on this argument's *content*.
        policy = RemoteSSHConfig(console=True, exec=True, commands=RemoteCommandPolicy(mode="full"))
        expected_argv = (*expected_argv, "--policy-json", policy.model_dump_json())
    elif arguments[0] == "dashboard":
        expected_argv = (
            *expected_argv,
            "--remote-policy-json",
            configured.return_value[0].remote.ssh.model_dump_json(),
        )
    child.assert_awaited_once_with(
        process,
        ChildSpec(
            argv=expected_argv,
            cwd=repo if has_repo else fallback,
            requires_pty=requires_pty,
            client=FINGERPRINT,
        ),
    )
    configured.assert_called_once_with(default_global_config_path())
    channel.exit.assert_called_once_with(7)


def test_trailing_repo_dispatches_like_the_leading_form(child, configured, repo):
    process, channel = session("ls --all --repo project")
    child.assert_awaited_once_with(
        process,
        ChildSpec(
            argv=(sys.executable, "-m", "jailbee", "ls", "--all"),
            cwd=repo,
            requires_pty=False,
            client=FINGERPRINT,
        ),
    )
    channel.exit.assert_called_once_with(7)


@pytest.mark.parametrize("term", [None, "xterm"])
@pytest.mark.parametrize("arguments, excluded", [("chrome feat", []), ("ls", ["secret"])])
def test_missing_repo_spawns_a_picking_child_in_the_state_dir(
    child, configured, tmp_path, mocker, term, arguments, excluded
):
    fallback = tmp_path / "state"
    mocker.patch.object(server, "state_dir", return_value=fallback)
    configured.return_value[0].remote.ssh = configured.return_value[0].remote.ssh.model_copy(
        update={"rdp": True, "excluded_repos": excluded, "restrict_host": False}
    )
    process, channel = session(arguments, term=term, env={"LD_PRELOAD": "client-secret"})
    child.assert_awaited_once_with(
        process,
        ChildSpec(
            argv=(sys.executable, "-m", "jailbee", "--pick-repo", *arguments.split()),
            cwd=fallback,
            requires_pty=False,
            restrict_host=False,
            excluded_repos=tuple(excluded),
            gui_port=8022,
            client=FINGERPRINT,
        ),
    )
    assert fallback.is_dir()
    channel.exit.assert_called_once_with(7)


@pytest.mark.parametrize("term, newline", [(None, "\n"), ("xterm", "\r\n")])
def test_repos_is_written_by_the_server(child, configured, repo, term, newline, caplog):
    with caplog.at_level(logging.INFO):
        _, channel = session("repos", term=term)
    assert output(channel) == f"project\t{repo}{newline}".encode()
    assert output(channel, 1) == b""
    channel.exit.assert_called_once_with(0)
    child.assert_not_awaited()
    assert "route=repos repo=None command='repos' decision=allowed" in caplog.text


@pytest.mark.parametrize("command", ["ls --repo project", "ls", "git pull --repo project"])
def test_audit_names_commands_without_a_leading_repo(child, configured, repo, caplog, command):
    path = "git pull" if command.startswith("git") else "ls"
    prefix = "'project'" if "--repo" in command else "None"
    with caplog.at_level(logging.INFO):
        session(command)
    assert f"route=command repo={prefix} command='{path}'" in caplog.text


@pytest.mark.parametrize(
    "command, expected",
    [
        ("console", ("console", None, "console")),
        ("console --repo project", ("console", "project", "console")),
        ("shell", ("command", None, "shell")),
        ("shell --repo project", ("command", "project", "shell")),
        ("shell feat --repo project", ("command", "project", "shell")),
        ("--repo project shell feat", ("command", "project", "shell")),
        ("ls --repo", ("unknown", None, None)),
        ("ls --repo project --repo other", ("unknown", None, None)),
        ("secret-unknown-command", ("unknown", None, None)),
    ],
)
def test_request_audit_matches_legacy_shell_shapes_and_invalid_repo_options(command, expected):
    assert server._request_fields(command) == expected


@pytest.mark.parametrize("command", ["ls --help", "git --help"])
def test_help_child_does_not_pick_a_repo(child, configured, command):
    session(command)
    assert child.await_args.args[1].argv == (sys.executable, "-m", "jailbee", *command.split())


def test_console_receives_the_session_effective_policy_including_overrides(child, mocker):
    """Regression for the bug where the console reloaded `global.yaml` itself.

    The console child must be handed the session's EFFECTIVE policy — after
    `jb remote ssh serve` overrides are merged onto `global.yaml` — not the
    raw `global.yaml` policy. Here `global.yaml` alone would keep
    `commands.mode: disabled`; only the override, carried into the spawned
    console's `--policy-json`, allows commands at all. If `handle_process`
    stopped passing `config` (the merged one) and passed the raw reload
    instead, this would observe `commands.mode == "disabled"` and fail.
    """
    from jailbee.remote_ssh.overrides import ServeOverrides

    raw = RemoteSSHConfig(
        dashboard=True, console=False, commands=RemoteCommandPolicy(mode="disabled")
    )
    mocker.patch.object(
        server,
        "load_global_config",
        return_value=(GlobalConfig(remote=RemoteConfig(ssh=raw)), []),
    )
    overrides = ServeOverrides(console=True, commands_mode="full")

    session("console", term="xterm", overrides=overrides)

    argv = child.await_args.args[1].argv
    assert argv[:4] == (sys.executable, "-m", "jailbee", "_remote-console")
    assert argv[4] == "--policy-json"
    sent = RemoteSSHConfig.model_validate_json(argv[5])
    assert sent.console is True
    assert sent.commands.mode == "full"


def test_server_child_spec_carries_effective_exclusion_snapshot(child, mocker, repo):
    configured = RemoteSSHConfig(excluded_repos=["secret"])
    mocker.patch.object(
        server,
        "load_global_config",
        return_value=(GlobalConfig(remote=RemoteConfig(ssh=configured)), []),
    )
    session("--repo project ls")
    assert child.await_args.args[1].excluded_repos == ("secret",)


def test_optional_pty_remains_available_to_one_shot_child(child, configured, repo):
    process, channel = session("--repo project ls", term="xterm")
    assert child.await_args.args[0] is process
    assert process.term_type == "xterm"
    assert child.await_args.args[1].requires_pty is False
    channel.exit.assert_called_once_with(7)


@pytest.mark.parametrize("command", ["dashboard", "console"])
def test_fallback_state_cwd_exists_before_interactive_child_starts(
    command, child, configured, tmp_path, mocker
):
    fallback = tmp_path / "new-state" / "jailbee"
    mocker.patch.object(server, "state_dir", return_value=fallback)
    observed = []

    async def completed(process, spec):
        observed.append(spec.cwd.is_dir())
        process.exit(0)

    child.side_effect = completed
    _, channel = session(command, term="xterm")
    assert observed == [True]
    assert fallback.is_dir()
    channel.exit.assert_called_once_with(0)


def test_missing_registered_repo_is_not_recreated(child, configured, repo):
    repo.rmdir()
    _, channel = session("console --repo project", term="xterm")
    assert not repo.exists()
    assert b"directory is missing" in output(channel, 1)
    channel.exit.assert_called_once_with(2)
    child.assert_not_awaited()


def test_route_rejection_uses_crlf_when_a_pty_was_negotiated(child, configured):
    """Same CRLF fix, exercised on a rejection message rather than help text."""
    _, channel = session("console --repo missing", term="xterm")
    assert output(channel, 1) == b"unknown registered repo: missing\r\n"
    channel.exit.assert_called_once_with(2)


def test_route_rejection_stays_bare_lf_without_a_pty(child, configured, repo):
    """A hidden internal command (no public alias twin) is still rejected."""
    _, channel = session("--repo project _remote-console")
    err = output(channel, 1)
    assert err == b"unknown Jailbee command\n"
    assert b"\r\n" not in err


def test_unknown_command_is_rejected_by_router(child, configured, repo):
    """Unknown names fail closed before spawning the child."""
    _, channel = session("--repo project no-such-command")
    child.assert_not_awaited()
    assert b"unknown Jailbee command" in output(channel, 1)


@pytest.mark.parametrize(
    ("command", "settings", "message"),
    [
        ("dashboard", {"dashboard": False, "console": True}, b"dashboard is disabled"),
        ("console", {"console": False}, b"console is disabled"),
        ("--repo project ls", {"exec": False}, b"execution is disabled"),
    ],
)
def test_disabled_entrypoint_cannot_spawn(command, settings, message, child, mocker):
    config = RemoteSSHConfig(**settings, commands=RemoteCommandPolicy(mode="full"))
    mocker.patch.object(
        server,
        "load_global_config",
        return_value=(
            GlobalConfig(remote=RemoteConfig(ssh=config)),
            [],
        ),
    )
    _, channel = session(command, term="xterm")
    assert message in output(channel, 1)
    channel.exit.assert_called_once_with(2)
    child.assert_not_awaited()


def test_overrides_are_reapplied_after_a_per_session_global_config_reload(child, mocker):
    """`jb remote ssh serve` overrides must survive a `global.yaml` edit mid-run.

    Each session reloads `global.yaml` fresh (see `handle_process`); an
    override given on the command line must keep winning on every one of
    those reloads, not just the first. Session two's raw reloaded config
    alone disables `dashboard` — only the override, reapplied, keeps the
    route working.
    """
    from jailbee.remote_ssh.overrides import ServeOverrides

    overrides = ServeOverrides(dashboard=True)
    first_raw = RemoteSSHConfig(
        dashboard=True, console=True, commands=RemoteCommandPolicy(mode="full")
    )
    second_raw = RemoteSSHConfig(
        dashboard=False, console=True, commands=RemoteCommandPolicy(mode="full")
    )
    load = mocker.patch.object(
        server,
        "load_global_config",
        side_effect=[
            (GlobalConfig(remote=RemoteConfig(ssh=first_raw)), []),
            (GlobalConfig(remote=RemoteConfig(ssh=second_raw)), []),
        ],
    )

    _, first_channel = session("dashboard", term="xterm", overrides=overrides)
    _, second_channel = session("dashboard", term="xterm", overrides=overrides)

    assert load.call_count == 2
    first_channel.exit.assert_called_once_with(7)
    second_channel.exit.assert_called_once_with(7)
    assert child.await_count == 2


def test_dashboard_child_receives_effective_serve_policy_not_global_policy(child, mocker):
    from jailbee.remote_ssh.overrides import ServeOverrides

    raw = RemoteSSHConfig(
        console=True,
        commands=RemoteCommandPolicy(mode="allowlist", allow=["ls"]),
    )
    mocker.patch.object(
        server,
        "load_global_config",
        return_value=(GlobalConfig(remote=RemoteConfig(ssh=raw)), []),
    )
    overrides = ServeOverrides(commands_mode="full", restrict_host=False)
    _process, _ = session("dashboard", term="xterm", overrides=overrides)

    child.assert_awaited_once()
    child_argv = child.await_args.args[1].argv
    assert child_argv[-2] == "--remote-policy-json"
    effective = RemoteSSHConfig.model_validate_json(child_argv[-1])
    assert effective.commands.mode == "full"
    assert effective.restrict_host is False
    assert raw.commands.mode == "allowlist"


@pytest.mark.parametrize("command", [None, "dashboard"])
def test_default_dashboard_preserves_orchestration_policy_through_cli(
    child, mocker, monkeypatch, tmp_path, command
):
    from typer.testing import CliRunner

    from jailbee import cli
    from jailbee.dashboard.tui import app as dashboard_app
    from jailbee.remote_ssh.session import child_environment
    from jailbee.state_service.protocol import Snapshot, decode, encode
    from tests.test_dashboard_session import _orchestration_session

    config = GlobalConfig.model_validate(
        {
            "remote": {
                "ssh": {
                    "gpg": True,
                    "files": True,
                    "mounts": True,
                    "waypipe": True,
                    "rdp": False,
                    "network": True,
                    "default_entrypoint": "dashboard",
                }
            }
        }
    )
    mocker.patch.object(server, "load_global_config", return_value=(config, []))
    _, channel = session(command, term="xterm")
    channel.exit.assert_called_once_with(7)
    spec = child.await_args.args[1]
    assert spec.argv[3:5] == ("dashboard", "--remote-policy-json")
    for key, value in child_environment({}, transport="ssh", restricted=spec.restrict_host).items():
        monkeypatch.setenv(key, value)

    dashboard, _ = _orchestration_session(mocker, tmp_path, grant=True)
    snapshot = decode(encode(Snapshot(1, datetime.now(UTC), False, dashboard.groups)))
    assert isinstance(snapshot, Snapshot)
    dashboard.client.groups = snapshot.groups
    dashboard.tick()

    def run_dashboard(incus, **kwargs):
        dashboard.remote = kwargs["remote"]
        dashboard.transport = kwargs["transport"]
        dashboard.ssh_policy = kwargs["ssh_policy"]
        assert dashboard.remote and dashboard.transport == "ssh"
        assert dashboard.ssh_policy.orchestration == "ssh"
        assert dashboard.ssh_policy.commands.mode == "full"
        values = {e.value for e in dashboard.open_orchestration("alpha-one").entries}
        assert {"limit", "op:destroy", "egress", "revoke"} <= values
        return 0

    mocker.patch.object(dashboard_app, "run", side_effect=run_dashboard)
    result = CliRunner().invoke(cli.app, list(spec.argv[3:]))
    assert result.exit_code == 0, result.output


def test_without_overrides_a_reloaded_config_change_takes_effect_immediately(child, mocker):
    """The `overrides=None` default must not change today's reload behaviour."""
    first_raw = RemoteSSHConfig(
        dashboard=True, console=True, commands=RemoteCommandPolicy(mode="full")
    )
    second_raw = RemoteSSHConfig(
        dashboard=False, console=True, commands=RemoteCommandPolicy(mode="full")
    )
    mocker.patch.object(
        server,
        "load_global_config",
        side_effect=[
            (GlobalConfig(remote=RemoteConfig(ssh=first_raw)), []),
            (GlobalConfig(remote=RemoteConfig(ssh=second_raw)), []),
        ],
    )

    _, first_channel = session("dashboard", term="xterm")
    _, second_channel = session("dashboard", term="xterm")

    first_channel.exit.assert_called_once_with(7)
    assert b"remote dashboard is disabled" in output(second_channel, 1)
    second_channel.exit.assert_called_once_with(2)
    child.assert_awaited_once()


def test_invalid_override_combination_rejects_the_session_like_a_broken_config(child):
    """An override that fails validation is handled like a broken `global.yaml`."""
    from jailbee.remote_ssh.overrides import ServeOverrides

    _, channel = session("dashboard", overrides=ServeOverrides(commands_mode="allowlist"))

    assert b"commands" in output(channel, 1).lower()
    channel.exit.assert_called_once_with(2)
    child.assert_not_awaited()


@pytest.mark.parametrize("subsystem", ["sftp", ""])
def test_subsystems_are_rejected_before_dispatch(subsystem, child):
    _, channel = session("dashboard", term="xterm", subsystem=subsystem)
    assert b"subsystem" in output(channel, 1).lower()
    channel.exit.assert_called_once_with(2)
    child.assert_not_awaited()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"env": {"LD_PRELOAD": "client-secret"}},
        {"env": {"TERM": "xterm"}},
        {"env": {"LANG": ""}},
        {"raw_env": {b"INVALID": b"\xff"}},
    ],
)
def test_client_environment_requests_are_ignored_not_rejected(kwargs, child, configured, repo):
    # Regression for finding C1: stock OpenSSH clients send `SendEnv` values
    # (typically LANG/LC_*) on every connection. Rejecting the session over
    # them broke the service for every default client; the session must
    # dispatch normally instead, with the client's environment never reaching
    # the child (pty.py/run_child build the child's env from os.environ only).
    _, channel = session("--repo project ls", **kwargs)
    channel.exit.assert_called_once_with(7)
    child.assert_awaited_once()
    spec = child.await_args.args[1]
    assert spec.argv == (sys.executable, "-m", "jailbee", "ls")


def test_client_terminal_identity_reaches_the_child_spec(child, configured, repo):
    # iTerm2 sends LC_TERMINAL over SSH so the remote side can tell which
    # terminal it is; without it Textual turns on iTerm2's broken pixel mouse.
    _, channel = session(
        "--repo project ls",
        env={"LC_TERMINAL": "iTerm2", "LD_PRELOAD": "client-secret", "LANG": "C"},
    )
    channel.exit.assert_called_once_with(7)
    spec = child.await_args.args[1]
    assert spec.terminal == (("LC_TERMINAL", "iTerm2"),)


def test_the_clients_key_fingerprint_reaches_the_child_spec(child, configured, repo):
    session("--repo project ls")
    assert child.await_args.args[1].client == FINGERPRINT


def test_client_environment_requests_do_not_block_commandless_help(child):
    _, channel = session(None, env={"LANG": "C.UTF-8"})
    assert output(channel) == help_text(RemoteSSHConfig()).encode()
    channel.exit.assert_called_once_with(0)
    child.assert_not_awaited()


@pytest.mark.parametrize(
    ("command", "message"),
    [
        ("arbitrary-host-shell", b"unknown Jailbee command"),
        ("--repo project _new-worker", b"unknown Jailbee command"),
        ('--repo project ls "unterminated', b"cannot parse"),
        ("--repo project ls\n", b"control character"),
        ("--repo absent ls", b"unknown registered repo"),
    ],
)
def test_route_errors_use_stderr_and_nonzero_exit(command, message, child, configured, repo):
    _, channel = session(command)
    assert output(channel) == b""
    assert message in output(channel, 1)
    channel.exit.assert_called_once_with(2)
    child.assert_not_awaited()


def test_child_binary_streams_and_exit_status_pass_through(child, configured, repo):
    async def completed(process, spec):
        process.stdout.write(b"\x00\xffoutput\r\n")
        process.stderr.write(b"\xfeerror\n")
        process.exit(19)

    child.side_effect = completed
    _, channel = session("--repo project ls")
    assert output(channel) == b"\x00\xffoutput\r\n"
    assert output(channel, 1) == b"\xfeerror\n"
    channel.exit.assert_called_once_with(19)


@pytest.mark.parametrize("signaled", [False, True])
def test_child_exit_audit_preserves_status_signal_and_original_callbacks(
    child, configured, repo, caplog, signaled
):
    async def completed(process, spec):
        if signaled:
            process.exit_with_signal(
                "TERM", core_dumped=True, msg="private signal detail", lang="fi"
            )
        else:
            process.exit(status=23)

    child.side_effect = completed
    with caplog.at_level(logging.INFO):
        _, channel = session('--repo project ls "sensitive-argument"')
    if signaled:
        channel.exit_with_signal.assert_called_once_with(
            "TERM", True, "private signal detail", "fi"
        )
        channel.exit.assert_not_called()
        assert "status=signal:TERM" in caplog.text
    else:
        channel.exit.assert_called_once_with(23)
        assert "status=23" in caplog.text
    assert "192.0.2.10" in caplog.text
    assert FINGERPRINT in caplog.text
    assert "route=command" in caplog.text
    assert "repo='project'" in caplog.text
    assert "command='ls'" in caplog.text
    assert "decision=allowed" in caplog.text
    assert "sensitive-argument" not in caplog.text
    assert "private signal detail" not in caplog.text


def test_rejected_command_audit_records_only_public_path(child, repo, caplog, mocker):
    config = RemoteSSHConfig(
        exec=True, commands=RemoteCommandPolicy(mode="allowlist", allow=["ls"])
    )
    mocker.patch.object(
        server,
        "load_global_config",
        return_value=(
            GlobalConfig(remote=RemoteConfig(ssh=config)),
            [],
        ),
    )
    with caplog.at_level(logging.INFO):
        _, channel = session('--repo project git pull "credential-secret"')
    assert b"not allowed: git pull" in output(channel, 1)
    assert "decision=rejected" in caplog.text
    assert "command='git pull'" in caplog.text
    assert "repo='project'" in caplog.text
    assert "status=2" in caplog.text
    assert "credential-secret" not in caplog.text
    child.assert_not_awaited()


def test_unknown_command_and_environment_values_are_not_audited(child, configured, caplog):
    with caplog.at_level(logging.INFO):
        session("--repo project secret-unknown-command --password secret-value")
        session(env={"SECRET_ENV": "secret-environment"})
    for secret in ("secret-unknown-command", "secret-value", "SECRET_ENV", "secret-environment"):
        assert secret not in caplog.text


@pytest.mark.parametrize(
    ("failure", "status", "message"),
    [
        (PTYError("invalid terminal dimensions"), 2, b"invalid terminal dimensions"),
        (OSError("private child argv"), 1, b"session failed"),
        (RuntimeError("private child argv"), 1, b"session failed"),
    ],
)
def test_child_failures_close_only_channel_and_restore_exit_callbacks(
    child, configured, repo, caplog, failure, status, message
):
    child.side_effect = failure
    with caplog.at_level(logging.INFO):
        _, channel = session("--repo project ls")
    channel.exit.assert_called_once_with(status)
    assert message in output(channel, 1)
    assert type(failure).__name__ in caplog.text
    assert "private child argv" not in caplog.text


def test_config_failure_rejects_channel_without_dispatch(child, mocker):
    mocker.patch.object(
        server, "load_global_config", side_effect=ConfigError("invalid configuration")
    )
    _, channel = session("dashboard", term="xterm")
    assert b"invalid configuration" in output(channel, 1)
    channel.exit.assert_called_once_with(2)
    child.assert_not_awaited()


def test_disconnect_audit_does_not_write_to_closed_channel(child, configured, repo, caplog):
    child.side_effect = ConnectionError("private transport details")
    with caplog.at_level(logging.INFO):
        _, channel = session("--repo project ls")
    channel.write.assert_not_called()
    channel.exit.assert_not_called()
    assert "ConnectionError" in caplog.text
    assert "private transport details" not in caplog.text


def test_cancellation_restores_callbacks_and_does_not_log_terminal_input(
    child, configured, repo, caplog
):
    async def scenario():
        entered = asyncio.Event()

        async def pending(process, spec):
            entered.set()
            await asyncio.Future()

        child.side_effect = pending
        process, channel = actual_process("--repo project ls")
        process.data_received(b"terminal-input-secret", None)
        original_exit, original_signal = process.exit, process.exit_with_signal
        task = asyncio.create_task(server.handle_process(process))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert process.exit == original_exit
        assert process.exit_with_signal == original_signal
        channel.exit.assert_not_called()
        channel.write.assert_not_called()

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    assert "cancelled" in caplog.text
    assert "terminal-input-secret" not in caplog.text


@pytest.fixture
def listener(mocker):
    # waypipe is on by default, so startup would prune against a real incus.
    mocker.patch("jailbee.remote_ssh.waypipe.prune_dead")
    value = SimpleNamespace(wait_closed=AsyncMock(), close=Mock(), get_port=Mock(return_value=8022))
    listen = mocker.patch.object(
        server.asyncssh, "listen", new_callable=AsyncMock, return_value=value
    )
    return value, listen


def test_listener_exposes_only_binary_session_capabilities(listener):
    value, listen = listener
    asyncio.run(server.serve_async(RemoteSSHConfig(listen="127.0.0.2", port=8123, files=False)))
    listen.assert_awaited_once()
    args, kwargs = listen.call_args
    assert args == ("127.0.0.2", 8123)
    # `server_factory` is a per-run closure (it shares a live-connection
    # registry with the SIGTERM handler), not the class directly.
    assert isinstance(kwargs.pop("server_factory")(), server.JailbeeSSHServer)
    # Also a per-run closure: it hands every session the run's UpdateWatch.
    assert callable(kwargs.pop("process_factory"))
    assert kwargs == {
        "server_host_keys": [str(ssh_paths().host_key)],
        "encoding": None,
        "agent_forwarding": False,
        "x11_forwarding": False,
        "sftp_factory": None,
        "allow_scp": False,
        "gss_auth": False,
        "gss_kex": False,
        "gss_host": None,
    }
    value.wait_closed.assert_awaited_once_with()
    value.close.assert_called_once_with()


def test_sigterm_closes_listener_and_hangs_up_every_live_connection(listener, monkeypatch):
    """Regression for final-review finding I2.

    `KillMode=process` in the unit means systemd sends SIGTERM to only this
    process on stop/restart, not the whole cgroup, so `--background` workers
    survive. This process must itself react to that SIGTERM by closing the
    listener and every live connection, driving each session's existing
    pty.py HUP/grace/kill cleanup through the normal disconnect path.
    """
    value, listen = listener

    async def scenario():
        entered, finished = asyncio.Event(), asyncio.Event()

        async def waiting():
            entered.set()
            await finished.wait()

        value.wait_closed.side_effect = waiting

        loop = asyncio.get_running_loop()
        captured: dict[int, tuple] = {}
        monkeypatch.setattr(
            loop, "add_signal_handler", lambda sig, cb, *a: captured.__setitem__(sig, (cb, a))
        )
        monkeypatch.setattr(loop, "remove_signal_handler", lambda sig: captured.pop(sig, None))

        task = asyncio.create_task(server.serve_async(RemoteSSHConfig()))
        await entered.wait()

        assert signal.SIGTERM in captured
        factory = listen.call_args.kwargs["server_factory"]
        instance = factory()
        conn = Mock(spec=asyncssh.SSHServerConnection)
        instance.connection_made(conn)

        callback, args = captured[signal.SIGTERM]
        callback(*args)

        value.close.assert_called_once_with()
        conn.close.assert_called_once_with()

        finished.set()
        await task

    asyncio.run(scenario())


def test_disconnected_connection_is_not_closed_twice_on_sigterm(listener, monkeypatch):
    value, listen = listener

    async def scenario():
        entered, finished = asyncio.Event(), asyncio.Event()

        async def waiting():
            entered.set()
            await finished.wait()

        value.wait_closed.side_effect = waiting

        loop = asyncio.get_running_loop()
        captured: dict[int, tuple] = {}
        monkeypatch.setattr(
            loop, "add_signal_handler", lambda sig, cb, *a: captured.__setitem__(sig, (cb, a))
        )
        monkeypatch.setattr(loop, "remove_signal_handler", lambda sig: captured.pop(sig, None))

        task = asyncio.create_task(server.serve_async(RemoteSSHConfig()))
        await entered.wait()

        factory = listen.call_args.kwargs["server_factory"]
        instance = factory()
        conn = Mock(spec=asyncssh.SSHServerConnection)
        instance.connection_made(conn)
        instance.connection_lost(None)

        callback, args = captured[signal.SIGTERM]
        callback(*args)
        conn.close.assert_not_called()

        finished.set()
        await task

    asyncio.run(scenario())


@pytest.mark.parametrize("failure", [OSError("listener failed"), asyncio.CancelledError()])
def test_listener_closes_when_wait_raises(listener, failure):
    value, _ = listener
    value.wait_closed.side_effect = failure
    with pytest.raises(type(failure)):
        asyncio.run(server.serve_async(RemoteSSHConfig()))
    value.close.assert_called_once_with()


def test_listener_stays_alive_until_closed_then_closes_once(listener):
    value, _ = listener

    async def scenario():
        entered, finished = asyncio.Event(), asyncio.Event()

        async def waiting():
            entered.set()
            await finished.wait()

        value.wait_closed.side_effect = waiting
        task = asyncio.create_task(server.serve_async(RemoteSSHConfig()))
        await entered.wait()
        assert not task.done()
        value.close.assert_not_called()
        finished.set()
        await task

    asyncio.run(scenario())
    value.close.assert_called_once_with()


@pytest.mark.parametrize(
    "failure", [OSError("address already in use"), ValueError("invalid host key")]
)
def test_bind_or_configuration_failure_reaches_sync_caller(listener, failure):
    value, listen = listener
    listen.side_effect = failure
    with pytest.raises(type(failure), match=str(failure)):
        server.serve(RemoteSSHConfig())
    value.wait_closed.assert_not_awaited()
    value.close.assert_not_called()


def test_sync_serve_runs_and_finishes_listener(listener):
    value, listen = listener
    assert server.serve(RemoteSSHConfig()) is None
    listen.assert_awaited_once()
    value.wait_closed.assert_awaited_once()
    value.close.assert_called_once()


@pytest.mark.parametrize("failure", [False, True])
@pytest.mark.parametrize("prior_level", [logging.NOTSET, logging.DEBUG, logging.ERROR])
def test_listener_suppresses_library_command_logs_and_restores_level(
    listener, caplog, failure, prior_level
):
    value, listen = listener
    library_log = logging.getLogger("asyncssh")

    def log_private_details():
        library_log.info("Command: --repo project ls private-argument")
        library_log.debug("Env: TOKEN=private-environment")
        library_log.warning("transport warning")
        library_log.error("transport error")

    async def start(*args, **kwargs):
        log_private_details()
        if failure:
            raise OSError("bind failed")
        return value

    async def wait_closed():
        log_private_details()

    listen.side_effect = start
    value.wait_closed.side_effect = wait_closed
    with caplog.at_level(logging.DEBUG), caplog.at_level(prior_level, logger="asyncssh"):
        if failure:
            with pytest.raises(OSError, match="bind failed"):
                server.serve(RemoteSSHConfig())
        else:
            server.serve(RemoteSSHConfig())
        assert library_log.level == prior_level
    assert "private-argument" not in caplog.text
    assert "private-environment" not in caplog.text
    if prior_level <= logging.WARNING:
        assert "transport warning" in caplog.text
    assert "transport error" in caplog.text


@pytest.mark.parametrize("handler_level", [None, logging.NOTSET, logging.WARNING])
def test_sync_serve_establishes_audit_visibility_without_library_command_logs(
    listener, caplog, capsys, monkeypatch, handler_level
):
    value, listen = listener
    root = logging.getLogger()
    captured = io.StringIO()
    handler = logging.StreamHandler(captured)
    if handler_level is not None:
        handler.setLevel(handler_level)
    initial_handlers = [handler] if handler_level is not None else []

    async def start(*args, **kwargs):
        process, _ = actual_process()
        await server.handle_process(process)
        logging.getLogger("asyncssh").info("Command: full-secret-argv")
        return value

    listen.side_effect = start
    with caplog.at_level(logging.WARNING), caplog.at_level(logging.NOTSET, logger=server.__name__):
        monkeypatch.setattr(root, "handlers", initial_handlers.copy())
        try:
            server.serve(RemoteSSHConfig())
            text = capsys.readouterr().err
            assert text.count("SSH session") == 1
            assert FINGERPRINT in text
            assert "status=0" in text
            assert "full-secret-argv" not in text
            assert captured.getvalue() == ""
            assert root.handlers == initial_handlers
            assert root.level == logging.WARNING
            if handler_level is not None:
                assert handler.level == handler_level
        finally:
            for installed in root.handlers:
                installed.close()


def test_startup_announces_real_port_entry_points_mode_fingerprint_and_key_count(
    listener, caplog, tmp_path, monkeypatch
):
    # XDG_DATA_HOME is overridden here (not just XDG_CONFIG_HOME, already
    # test-isolated by an autouse fixture) because it is session-scoped in
    # conftest.py; writing the real host key under it would leak across tests.
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    value, _ = listener
    value.get_port.return_value = 19999
    paths = ssh_paths()
    paths.config_dir.mkdir(parents=True)
    paths.data_dir.mkdir(parents=True)
    other = asyncssh.generate_private_key("ssh-ed25519")
    other_public_line = other.export_public_key().decode("ascii").strip()
    paths.authorized_keys.write_text(PUBLIC_KEY + " one\n" + other_public_line + " two\n")
    host_key = asyncssh.generate_private_key("ssh-ed25519")
    paths.host_key.write_bytes(host_key.export_private_key("openssh"))
    expected_fingerprint = host_key.get_fingerprint("sha256")
    config = RemoteSSHConfig(
        listen="198.51.100.7",
        port=8123,
        dashboard=True,
        console=True,
        exec=True,
        commands=RemoteCommandPolicy(mode="full"),
    )
    with caplog.at_level(logging.INFO, logger=server.__name__):
        asyncio.run(server.serve_async(config))
    text = caplog.text
    assert "198.51.100.7:19999" in text
    assert "198.51.100.7:8123" not in text
    assert "entry points: dashboard, console, exec" in text
    assert "commands: full" in text
    assert f"host key fingerprint: {expected_fingerprint}" in text
    assert "2 authorized client keys" in text
    assert "connect example: ssh -t -p 19999 jailbee@198.51.100.7 dashboard" in text
    assert "overrides (not from global.yaml)" not in text


def test_startup_prints_the_overrides_line_only_when_overrides_are_given(
    listener, caplog, tmp_path, monkeypatch
):
    from jailbee.remote_ssh.overrides import ServeOverrides

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    paths = ssh_paths()
    paths.config_dir.mkdir(parents=True)
    paths.data_dir.mkdir(parents=True)
    host_key = asyncssh.generate_private_key("ssh-ed25519")
    paths.host_key.write_bytes(host_key.export_private_key("openssh"))
    config = RemoteSSHConfig(console=True, commands=RemoteCommandPolicy(mode="full"))
    overrides = ServeOverrides(console=True, commands_mode="allowlist", allow=["ls", "new"])
    with caplog.at_level(logging.INFO, logger=server.__name__):
        asyncio.run(server.serve_async(config, overrides))
    text = caplog.text
    assert "overrides (not from global.yaml): console=on, commands=allowlist [ls, new]" in text


def test_listener_uses_a_closure_process_factory_when_overrides_are_given(listener):
    from jailbee.remote_ssh.overrides import ServeOverrides

    overrides = ServeOverrides(dashboard=False)
    config = RemoteSSHConfig(console=True, commands=RemoteCommandPolicy(mode="full"))
    asyncio.run(server.serve_async(config, overrides))
    _, listen = listener
    factory = listen.call_args.kwargs["process_factory"]
    assert factory is not server.handle_process


def test_startup_brackets_ipv6_listen_address_and_uses_localhost_in_example(
    listener, caplog, tmp_path, monkeypatch
):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    value, _ = listener
    value.get_port.return_value = 8022
    paths = ssh_paths()
    paths.config_dir.mkdir(parents=True)
    paths.data_dir.mkdir(parents=True)
    host_key = asyncssh.generate_private_key("ssh-ed25519")
    paths.host_key.write_bytes(host_key.export_private_key("openssh"))
    config = RemoteSSHConfig(listen="::1", port=8022)
    with caplog.at_level(logging.INFO, logger=server.__name__):
        asyncio.run(server.serve_async(config))
    text = caplog.text
    assert "[::1]:8022" in text
    assert "connect example: ssh -t -p 8022 jailbee@localhost dashboard" in text


def test_startup_reports_zero_keys_with_add_hint(listener, caplog, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    paths = ssh_paths()
    paths.data_dir.mkdir(parents=True)
    host_key = asyncssh.generate_private_key("ssh-ed25519")
    paths.host_key.write_bytes(host_key.export_private_key("openssh"))
    with caplog.at_level(logging.INFO, logger=server.__name__):
        asyncio.run(server.serve_async(RemoteSSHConfig()))
    text = caplog.text
    assert "0 authorized client keys" in text
    assert "jb remote ssh key add" in text


def test_startup_survives_unreadable_authorized_keys(listener, caplog, mocker):
    value, _ = listener
    paths = ssh_paths()
    paths.data_dir.mkdir(parents=True)
    host_key = asyncssh.generate_private_key("ssh-ed25519")
    paths.host_key.write_bytes(host_key.export_private_key("openssh"))
    mocker.patch.object(server, "read_authorized_keys", side_effect=PermissionError("denied"))
    with caplog.at_level(logging.INFO, logger=server.__name__):
        asyncio.run(server.serve_async(RemoteSSHConfig()))
    text = caplog.text
    assert "authorized keys could not be read" in text
    assert "PermissionError" in text
    value.wait_closed.assert_awaited_once()


def test_startup_survives_unreadable_host_key(listener, caplog, mocker):
    mocker.patch.object(
        server.asyncssh, "read_private_key", side_effect=OSError("no such host key")
    )
    with caplog.at_level(logging.INFO, logger=server.__name__):
        asyncio.run(server.serve_async(RemoteSSHConfig()))
    text = caplog.text
    assert "host key fingerprint: could not be read" in text
    assert "OSError" in text


def test_clean_shutdown_logs_stopped_message(listener, caplog):
    with caplog.at_level(logging.INFO, logger=server.__name__):
        asyncio.run(server.serve_async(RemoteSSHConfig()))
    assert "Jailbee SSH server stopped" in caplog.text


def test_ctrl_c_exits_130_closes_listener_and_logs_stopped_without_traceback(listener, capsys):
    value, _ = listener
    value.wait_closed.side_effect = KeyboardInterrupt()
    with pytest.raises(SystemExit) as excinfo:
        server.serve(RemoteSSHConfig())
    assert excinfo.value.code == 130
    value.close.assert_called_once_with()
    err = capsys.readouterr().err
    assert "stopped" in err.lower()
    assert "Traceback" not in err


@pytest.mark.parametrize("outcome", ["closed", "startup_error", "wait_error", "cancelled"])
@pytest.mark.parametrize("prior_level,propagate", [(logging.NOTSET, True), (logging.ERROR, False)])
def test_sync_serve_removes_only_its_audit_handler_and_restores_logger(
    listener, caplog, capsys, monkeypatch, mocker, outcome, prior_level, propagate
):
    value, listen = listener
    existing = logging.StreamHandler(io.StringIO())
    existing.setLevel(logging.WARNING)
    existing_close = mocker.spy(existing, "close")
    installed = []

    async def start(*args, **kwargs):
        added = [handler for handler in server.log.handlers if handler is not existing]
        assert len(added) == 1
        audit_handler = added[0]
        installed.append((audit_handler, mocker.spy(audit_handler, "close")))
        assert audit_handler.level == logging.INFO
        assert server.log.level == logging.INFO
        assert server.log.propagate is False
        process, _ = actual_process()
        await server.handle_process(process)
        if outcome == "startup_error":
            raise OSError("bind failed")
        return value

    async def wait_closed():
        if outcome == "wait_error":
            raise OSError("wait failed")
        if outcome == "cancelled":
            raise asyncio.CancelledError

    listen.side_effect = start
    value.wait_closed.side_effect = wait_closed
    with caplog.at_level(prior_level, logger=server.__name__):
        monkeypatch.setattr(server.log, "handlers", [existing])
        monkeypatch.setattr(server.log, "propagate", propagate)
        try:
            if outcome == "closed":
                server.serve(RemoteSSHConfig())
            else:
                error = asyncio.CancelledError if outcome == "cancelled" else OSError
                with pytest.raises(error):
                    server.serve(RemoteSSHConfig())
            assert capsys.readouterr().err.count("SSH session") == 1
            assert server.log.handlers == [existing]
            assert server.log.level == prior_level
            assert server.log.propagate is propagate
            assert len(installed) == 1
            installed[0][1].assert_called_once_with()
            existing_close.assert_not_called()
            assert existing.level == logging.WARNING
        finally:
            existing.close()


def test_restrict_host_false_reaches_the_child_spec(child, mocker, repo):
    ssh = RemoteSSHConfig(exec=True, commands=RemoteCommandPolicy(mode="full"), restrict_host=False)
    mocker.patch.object(
        server,
        "load_global_config",
        return_value=(GlobalConfig(remote=RemoteConfig(ssh=ssh)), []),
    )

    session("--repo project ls")

    assert child.call_args.args[1].restrict_host is False


def test_restrict_host_override_reaches_the_child_spec(child, configured, repo):
    from jailbee.remote_ssh.overrides import ServeOverrides

    session("--repo project ls", overrides=ServeOverrides(restrict_host=False))

    assert child.call_args.args[1].restrict_host is False


def test_default_child_spec_is_restricted(child, configured, repo):
    session("--repo project ls")

    assert child.call_args.args[1].restrict_host is True


@pytest.mark.parametrize(
    ("restrict_host", "marker", "want"),
    [
        (True, None, "host restrictions: on"),
        (False, None, "host restrictions: OFF"),
        (False, "1", "host restrictions: on"),  # nested in a restricted session
    ],
)
def test_startup_reports_host_restrictions(
    listener, caplog, monkeypatch, restrict_host, marker, want
):
    if marker is None:
        monkeypatch.delenv("JAILBEE_REMOTE_RESTRICTED", raising=False)
    else:
        monkeypatch.setenv("JAILBEE_REMOTE_RESTRICTED", marker)

    with caplog.at_level(logging.INFO, logger=server.__name__):
        asyncio.run(server.serve_async(RemoteSSHConfig(restrict_host=restrict_host)))

    assert want in caplog.text


def test_startup_names_allowlisted_host_commands_that_stay_refused(listener, caplog, monkeypatch):
    monkeypatch.delenv("JAILBEE_REMOTE_RESTRICTED", raising=False)
    config = RemoteSSHConfig(
        exec=True,
        commands=RemoteCommandPolicy(mode="allowlist", allow=["ls", "config edit", "setup"]),
    )

    with caplog.at_level(logging.INFO, logger=server.__name__):
        asyncio.run(server.serve_async(config))

    assert "allowlisted but refused while host restrictions are on: config edit, setup" in (
        caplog.text
    )


def test_startup_says_gui_launchers_are_refused_outside_waypipe_sessions(
    listener, caplog, monkeypatch
):
    monkeypatch.delenv("JAILBEE_REMOTE_RESTRICTED", raising=False)
    config = RemoteSSHConfig(
        exec=True,
        rdp=False,
        waypipe=True,
        commands=RemoteCommandPolicy(mode="allowlist", allow=["ls", "chrome"]),
    )

    with caplog.at_level(logging.INFO, logger=server.__name__):
        asyncio.run(server.serve_async(config))

    assert "allowlisted but refused while host restrictions are on: chrome" in caplog.text
    assert "GUI launchers (chrome) are refused outside waypipe sessions" in caplog.text


def test_startup_does_not_call_a_gui_launcher_refused_when_gui_is_on(listener, caplog, monkeypatch):
    monkeypatch.delenv("JAILBEE_REMOTE_RESTRICTED", raising=False)
    config = RemoteSSHConfig(
        exec=True,
        rdp=True,
        commands=RemoteCommandPolicy(mode="allowlist", allow=["ls", "chrome", "init"]),
    )

    with caplog.at_level(logging.INFO, logger=server.__name__):
        asyncio.run(server.serve_async(config))

    assert "allowlisted but refused while host restrictions are on: init" in caplog.text


def test_startup_reports_network_widening_when_on(listener, caplog, monkeypatch):
    monkeypatch.delenv("JAILBEE_REMOTE_RESTRICTED", raising=False)

    with caplog.at_level(logging.INFO, logger=server.__name__):
        asyncio.run(server.serve_async(RemoteSSHConfig(exec=True, network=True)))

    assert "network widening: on (net loose, net egress add)" in caplog.text


def test_startup_reports_optional_mounts(listener, caplog, monkeypatch, tmp_path):
    monkeypatch.delenv("JAILBEE_REMOTE_RESTRICTED", raising=False)

    # mounts=True
    with caplog.at_level(logging.INFO, logger=server.__name__):
        asyncio.run(server.serve_async(RemoteSSHConfig(exec=True, mounts=True)))
    assert "  optional mounts: all (remote.ssh.mounts)" in caplog.text

    caplog.clear()

    # Two mount_roots
    roots = [
        RemoteMountRoot(path=(tmp_path / "a").resolve()),
        RemoteMountRoot(path=(tmp_path / "b").resolve()),
    ]
    with caplog.at_level(logging.INFO, logger=server.__name__):
        asyncio.run(server.serve_async(RemoteSSHConfig(exec=True, mount_roots=roots)))
    assert "  optional mounts: 2 host directories (remote.ssh.mount_roots)" in caplog.text

    caplog.clear()

    # Neither configured
    with caplog.at_level(logging.INFO, logger=server.__name__):
        asyncio.run(server.serve_async(RemoteSSHConfig(exec=True)))
    assert "optional mounts" not in caplog.text


def test_startup_does_not_call_net_loose_refused_when_network_is_on(listener, caplog, monkeypatch):
    monkeypatch.delenv("JAILBEE_REMOTE_RESTRICTED", raising=False)
    config = RemoteSSHConfig(
        exec=True,
        network=True,
        commands=RemoteCommandPolicy(mode="allowlist", allow=["ls", "net loose", "setup"]),
    )

    with caplog.at_level(logging.INFO, logger=server.__name__):
        asyncio.run(server.serve_async(config))

    assert "allowlisted but refused while host restrictions are on: setup" in caplog.text


def test_process_factory_passes_the_run_update_watch(listener, mocker):
    # A plain Mock: the factory's coroutine is never awaited here.
    handle = mocker.patch.object(server, "handle_process", new=Mock())
    asyncio.run(server.serve_async(RemoteSSHConfig()))
    _, listen = listener
    factory = listen.call_args.kwargs["process_factory"]
    process = object()

    factory(process)

    args, kwargs = handle.call_args
    assert args == (process, None)
    assert isinstance(kwargs["update"], server.UpdateWatch)
    assert kwargs["update"].running == server.__version__


def test_update_watch_reports_the_replacing_version_once_it_differs():
    installed = iter(["1.0.0", "1.1.0", "1.2.0"])
    stop = Mock()
    watch = server.UpdateWatch("1.0.0", stop, installed=lambda: next(installed))

    assert watch.changed() is None
    assert watch.changed() == "1.1.0"
    assert watch.changed() == "1.1.0"  # latched: not re-read once changed
    stop.assert_not_called()
    watch.stop()
    stop.assert_called_once_with()


def test_a_session_on_an_upgraded_server_is_refused_and_stops_the_server(child, configured):
    stop = Mock()
    watch = server.UpdateWatch("1.0.0", stop, installed=lambda: "1.1.0")

    async def run():
        process, channel = actual_process("--repo project ls")
        await server.handle_process(process, None, update=watch)
        return channel

    channel = asyncio.run(run())

    assert b"JailBee was updated to 1.1.0" in output(channel, 1)
    channel.exit.assert_called_once_with(server.SERVICE_UPDATED_EXIT)
    child.assert_not_awaited()
    configured.assert_not_called()
    stop.assert_called_once_with()


def test_a_session_on_a_current_server_runs_normally(child, configured, repo):
    watch = server.UpdateWatch("1.0.0", Mock(), installed=lambda: "1.0.0")

    async def run():
        process, channel = actual_process("--repo project ls")
        await server.handle_process(process, None, update=watch)
        return channel

    channel = asyncio.run(run())

    child.assert_awaited_once()
    channel.exit.assert_called_once_with(7)


def test_serve_async_stops_and_raises_when_the_poll_sees_an_upgrade(listener, mocker):
    value, _ = listener
    closed = asyncio.Event()

    async def wait_closed():
        await closed.wait()

    value.wait_closed.side_effect = wait_closed
    value.close.side_effect = closed.set
    mocker.patch.object(server, "__version__", "1.0.0")
    versions = iter(["1.0.0", "1.0.0"])
    mocker.patch.object(server, "installed_version", side_effect=lambda: next(versions, "1.1.0"))

    with pytest.raises(server.ServiceUpdatedError) as info:
        asyncio.run(server.serve_async(RemoteSSHConfig(), update_poll_seconds=0))

    assert (info.value.running, info.value.installed) == ("1.0.0", "1.1.0")
    value.close.assert_called()


def test_serve_exits_75_after_an_upgrade(mocker):
    mocker.patch.object(
        server, "serve_async", side_effect=server.ServiceUpdatedError("1.0.0", "1.1.0")
    )

    with pytest.raises(SystemExit) as info:
        server.serve(RemoteSSHConfig())

    assert info.value.code == 75


def test_serve_async_records_itself_while_running_and_clears_after(listener, mocker):
    record = mocker.patch.object(server, "record_running")
    clear = mocker.patch.object(server, "clear_running")

    asyncio.run(server.serve_async(RemoteSSHConfig()))

    record.assert_called_once_with(server.__version__)
    clear.assert_called_once_with()


def test_update_watch_ignores_an_unknown_installed_version():
    """Mid-upgrade the metadata can be briefly missing; the watch keeps
    looking and catches the real version once it is there."""
    seen = iter([None, None, "1.1.0"])
    watch = server.UpdateWatch("1.0.0", Mock(), installed=lambda: next(seen))

    assert watch.changed() is None
    assert watch.changed() is None
    assert watch.changed() == "1.1.0"


def test_an_upgrade_drains_live_sessions_before_hanging_up(listener, mocker):
    """The listener closes at once; live sessions get the drain window and
    are hung up only when it runs out."""
    value, _ = listener
    closed = asyncio.Event()

    async def wait_closed():
        await closed.wait()

    value.wait_closed.side_effect = wait_closed
    value.close.side_effect = closed.set
    mocker.patch.object(server, "__version__", "1.0.0")
    mocker.patch.object(server, "installed_version", return_value="1.1.0")
    conn = Mock()
    live_sets: list[set] = []
    real_server = server.JailbeeSSHServer

    def capture(live=None, rdp_enabled=None, waypipe_enabled=None, **kwargs):
        live_sets.append(live)
        return real_server(live, rdp_enabled, waypipe_enabled, **kwargs)

    mocker.patch.object(server, "JailbeeSSHServer", side_effect=capture)

    async def run():
        task = asyncio.create_task(
            server.serve_async(RemoteSSHConfig(), update_poll_seconds=0, update_drain_seconds=0.3)
        )
        await asyncio.sleep(0)
        _, listen = listener
        listen.call_args.kwargs["server_factory"]()  # registers the live set
        live_sets[0].add(conn)
        conn.close.side_effect = lambda: live_sets[0].discard(conn)
        await asyncio.sleep(0.1)
        assert conn.close.call_count == 0  # still draining
        with pytest.raises(server.ServiceUpdatedError):
            await task

    asyncio.run(run())
    conn.close.assert_called_once_with()


def test_gui_session_hands_its_port_to_the_child(child, mocker, repo):
    ssh = RemoteSSHConfig(exec=True, commands=RemoteCommandPolicy(mode="full"), rdp=True, port=8022)
    mocker.patch.object(
        server,
        "load_global_config",
        return_value=(GlobalConfig(remote=RemoteConfig(ssh=ssh)), []),
    )

    session("--repo project ls")

    assert child.call_args.args[1].gui_port == ssh.port


def test_non_gui_session_has_no_gui_port(child, mocker, repo):
    ssh = RemoteSSHConfig(exec=True, commands=RemoteCommandPolicy(mode="full"), rdp=False)
    mocker.patch.object(
        server,
        "load_global_config",
        return_value=(GlobalConfig(remote=RemoteConfig(ssh=ssh)), []),
    )

    session("--repo project ls")

    assert child.call_args.args[1].gui_port is None


def _gui_server(connection, rdp=True, waypipe=True):
    instance = server.JailbeeSSHServer(rdp_enabled=lambda: rdp, waypipe_enabled=lambda: waypipe)
    instance.connection_made(connection)
    return instance


def test_an_authenticated_key_may_forward_to_the_display(connection):
    """No prior launch needed: any key that can log in may open the tunnel."""
    connection.set_extra_info(jailbee_key_fingerprint=FINGERPRINT)

    assert _gui_server(connection).connection_requested("127.0.0.1", 13389, "::1", 50000) is True


@pytest.mark.parametrize(
    ("host", "port"),
    [("127.0.0.1", 13390), ("127.0.0.1", 22), ("localhost", 13389), ("10.0.0.1", 13389)],
)
def test_forwarding_anywhere_but_the_display_is_refused(connection, host, port):
    connection.set_extra_info(jailbee_key_fingerprint=FINGERPRINT)

    assert _gui_server(connection).connection_requested(host, port, "::1", 50000) is False


def test_the_display_forward_needs_rdp_not_waypipe(connection):
    connection.set_extra_info(jailbee_key_fingerprint=FINGERPRINT)

    assert (
        _gui_server(connection, rdp=False, waypipe=True).connection_requested(
            "127.0.0.1", 13389, "::1", 1
        )
        is False
    )
    assert (
        _gui_server(connection, rdp=True, waypipe=False).connection_requested(
            "127.0.0.1", 13389, "::1", 1
        )
        is True
    )


def test_the_waypipe_forward_needs_waypipe_not_rdp(connection):
    connection.set_extra_info(jailbee_key_fingerprint=FINGERPRINT)

    assert _gui_server(connection, rdp=True, waypipe=False).unix_server_requested(WP_SOCK) is False


@pytest.mark.parametrize("reader", ["remote_rdp_enabled", "remote_waypipe_enabled"])
@pytest.mark.parametrize("failure", [ConfigError("bad"), OSError("unreadable"), RuntimeError("x")])
def test_display_flags_fail_closed_when_the_config_cannot_be_read(mocker, failure, reader):
    mocker.patch.object(overrides_module, "load_global_config", side_effect=failure)

    assert getattr(overrides_module, reader)(None) is False


def test_display_flags_follow_the_loaded_config(mocker):
    config = GlobalConfig(remote=RemoteConfig(ssh=RemoteSSHConfig(rdp=True, waypipe=False)))
    mocker.patch.object(overrides_module, "load_global_config", return_value=(config, None))

    assert overrides_module.remote_rdp_enabled(None) is True
    assert overrides_module.remote_waypipe_enabled(None) is False


def test_server_factory_hands_both_live_flags_to_the_server(listener, mocker):
    _, listen = listener
    rdp = mocker.patch.object(server, "remote_rdp_enabled", return_value=False)
    waypipe = mocker.patch.object(server, "remote_waypipe_enabled", return_value=True)
    mocker.patch("jailbee.remote_ssh.waypipe.prune_dead")
    asyncio.run(server.serve_async(RemoteSSHConfig()))
    rdp.reset_mock()
    waypipe.reset_mock()

    instance = listen.call_args.kwargs["server_factory"]()

    assert instance._rdp_enabled() is False
    assert instance._waypipe_enabled() is True
    rdp.assert_called_once_with(None)
    waypipe.assert_called_once_with(None)


def test_waypipe_alone_gives_no_shared_display_port(child, mocker, repo):
    ssh = RemoteSSHConfig(exec=True, commands=RemoteCommandPolicy(mode="full"), waypipe=True)
    mocker.patch.object(
        server,
        "load_global_config",
        return_value=(GlobalConfig(remote=RemoteConfig(ssh=ssh)), []),
    )

    session("--repo project ls")

    assert child.call_args.args[1].gui_port is None


def test_a_connection_without_an_authenticated_key_gets_no_forwarding(connection):
    assert _gui_server(connection).connection_requested("127.0.0.1", 13389, "::1", 1) is False


def test_files_on_hands_asyncssh_the_sftp_factory_and_enables_scp(listener):
    _, listen = listener
    asyncio.run(server.serve_async(RemoteSSHConfig(listen="127.0.0.2", port=8123, files=True)))
    kwargs = listen.call_args.kwargs
    assert callable(kwargs["sftp_factory"])
    assert kwargs["allow_scp"] is True
    # Everything else stays as locked down as before.
    assert kwargs["agent_forwarding"] is False and kwargs["x11_forwarding"] is False


def test_files_off_leaves_sftp_and_scp_refused(listener):
    _, listen = listener
    asyncio.run(server.serve_async(RemoteSSHConfig(listen="127.0.0.2", port=8123, files=False)))
    kwargs = listen.call_args.kwargs
    assert kwargs["sftp_factory"] is None and kwargs["allow_scp"] is False


def _reloaded(excluded=(), files=True, **kwargs):
    return (
        GlobalConfig(
            remote=RemoteConfig(ssh=RemoteSSHConfig(files=files, excluded_repos=excluded, **kwargs))
        ),
        None,
    )


def _sftp_factory(listener, mocker, **kwargs):
    _, listen = listener
    mocker.patch.object(server, "load_global_config", return_value=_reloaded(**kwargs))
    asyncio.run(server.serve_async(RemoteSSHConfig(listen="127.0.0.2", port=8123, files=True)))
    return listen.call_args.kwargs["sftp_factory"]


def test_a_size_limit_change_reaches_new_sftp_channels(listener, mocker, tmp_path):
    from tests.remote_ssh_fakes import LocalIncus, raw_container

    incus = LocalIncus([raw_container("app-feat", repo_dir=str(tmp_path))])
    mocker.patch.object(server, "Incus", return_value=incus)
    factory = _sftp_factory(listener, mocker)

    async def transfer():
        original = factory(Mock())
        mocker.patch.object(
            server, "load_global_config", return_value=_reloaded(max_file_size=10)
        )
        limited = factory(Mock())
        path = b"/app-feat/example"
        h = await limited.open(path, asyncssh.FXF_WRITE | asyncssh.FXF_CREAT, asyncssh.SFTPAttrs())
        with pytest.raises(asyncssh.SFTPFailure, match="file too large"):
            await limited.write(h, 10, b"!")
        await original.setstat(path, asyncssh.SFTPAttrs(size=11))

    asyncio.run(transfer())
    assert (tmp_path / "example").stat().st_size == 11


def test_the_sftp_factory_builds_a_server_that_shares_one_gate(listener, mocker):
    from jailbee.remote_ssh.sftp import JailbeeSFTPServer

    factory = _sftp_factory(listener, mocker, excluded=["priv"])
    first, second = factory(Mock()), factory(Mock())
    assert isinstance(first, JailbeeSFTPServer)
    assert first._service is second._service
    assert first._catalog._scope.excluded == frozenset({"priv"})


def test_an_exclusion_added_after_start_reaches_a_new_channel(listener, mocker):
    factory = _sftp_factory(listener, mocker)
    assert factory(Mock())._catalog._scope.excluded == frozenset()
    mocker.patch.object(server, "load_global_config", return_value=_reloaded(excluded=["later"]))
    assert factory(Mock())._catalog._scope.excluded == frozenset({"later"})


def test_a_policy_reload_error_gives_a_session_that_sees_nothing(listener, mocker):
    factory = _sftp_factory(listener, mocker)
    mocker.patch.object(server, "load_global_config", side_effect=ConfigError("broken"))
    assert factory(Mock())._catalog._scope is None


def test_files_turned_off_after_start_refuses_new_channels(listener, mocker):
    factory = _sftp_factory(listener, mocker)
    mocker.patch.object(server, "load_global_config", return_value=_reloaded(files=False))
    assert factory(Mock())._catalog._scope is None


def test_startup_summary_names_the_file_transfer_scope_only_when_on():
    on = server._startup_summary(
        RemoteSSHConfig(files=True), SimpleNamespace(get_port=lambda: 8022), None
    )
    off = server._startup_summary(
        RemoteSSHConfig(files=False), SimpleNamespace(get_port=lambda: 8022), None
    )
    assert "sftp/scp: on (container repo directories only)" in on
    assert "sftp/scp" not in off


def _gpg_server(connection, registry, *, enabled=True, waypipe=False):
    instance = server.JailbeeSSHServer(
        gpg_enabled=lambda: enabled, gpg_forwards=registry, waypipe_enabled=lambda: waypipe
    )
    instance.connection_made(connection)
    return instance


@pytest.mark.parametrize("setup", ["flag-off", "unauthenticated", "no-registry", "path-too-long"])
def test_gpg_forward_refused(connection, tmp_path, mocker, setup):
    from jailbee.remote_ssh.gpg_forward import GpgForwards

    mocker.patch("jailbee.db.state_dir", return_value=tmp_path)
    if setup != "unauthenticated":
        connection.set_extra_info(jailbee_key_fingerprint=FINGERPRINT)
    if setup == "path-too-long":
        mocker.patch("jailbee.db.state_dir", return_value=tmp_path / ("d" * 120))
    registry = None if setup == "no-registry" else GpgForwards()
    instance = _gpg_server(connection, registry, enabled=setup != "flag-off")
    assert instance.unix_server_requested("/jailbee/gpg-agent") is False


def test_gpg_forward_accepted_once_and_uses_own_path(connection, mocker, tmp_path):
    from jailbee.remote_ssh.gpg_forward import GpgForwards

    mocker.patch("jailbee.db.state_dir", return_value=tmp_path)
    connection.set_extra_info(jailbee_key_fingerprint=FINGERPRINT)
    connection.forward_local_path = AsyncMock(return_value=Mock(spec=asyncssh.SSHListener))
    registry = GpgForwards()
    instance = _gpg_server(connection, registry)
    pending = instance.unix_server_requested("/jailbee/gpg-agent")
    assert instance.unix_server_requested("/jailbee/gpg-agent") is False
    assert isinstance(asyncio.run(pending), asyncssh.SSHListener)
    session_id = connection.get_extra_info("jailbee_gpg")
    connection.forward_local_path.assert_awaited_once_with(
        str(tmp_path / "gpg-remote" / f"{session_id}.sock"), "/jailbee/gpg-agent"
    )
    assert registry.current() == session_id
    assert (tmp_path / "gpg-switch" / "S.gpg-agent").readlink().name == f"{session_id}.sock"


def test_gpg_non_marker_path_keeps_waypipe_policy(connection, mocker, tmp_path):
    from jailbee.remote_ssh.gpg_forward import GpgForwards

    mocker.patch("jailbee.db.state_dir", return_value=tmp_path)
    connection.set_extra_info(jailbee_key_fingerprint=FINGERPRINT)
    connection.forward_local_path = Mock(return_value="listener")
    registry = GpgForwards()
    instance = _gpg_server(connection, registry)
    assert instance.unix_server_requested(WP_SOCK) is False
    assert instance.unix_server_requested("/tmp/random.sock") is False
    instance = _gpg_server(connection, registry, waypipe=True)
    assert instance.unix_server_requested(WP_SOCK) == "listener"
    assert registry.current() is None


def test_connection_lost_removes_gpg_forward(connection, mocker, tmp_path):
    from jailbee.remote_ssh.gpg_forward import GpgForwards

    mocker.patch("jailbee.db.state_dir", return_value=tmp_path)
    connection.set_extra_info(jailbee_key_fingerprint=FINGERPRINT)
    connection.forward_local_path = AsyncMock(return_value=Mock(spec=asyncssh.SSHListener))
    registry = GpgForwards()
    instance = _gpg_server(connection, registry)
    asyncio.run(instance.unix_server_requested("/jailbee/gpg-agent"))
    session_id = registry.current()
    socket = tmp_path / "gpg-remote" / f"{session_id}.sock"
    socket.touch()
    instance.connection_lost(ConnectionResetError())
    assert registry.current() is None
    assert not socket.exists()
    assert (tmp_path / "gpg-switch" / "S.gpg-agent").readlink() == Path(
        "/run/jailbee-gpg/host/S.gpg-agent"
    )


def test_connection_lost_without_gpg_keeps_registry(connection, mocker, tmp_path):
    from jailbee.remote_ssh.gpg_forward import GpgForwards

    mocker.patch("jailbee.db.state_dir", return_value=tmp_path)
    registry = GpgForwards()
    registry.add("other")
    _gpg_server(connection, registry).connection_lost(None)
    assert registry.current() == "other"


def test_serve_async_resets_gpg_switch_on_start(listener, mocker, tmp_path):
    from jailbee.remote_ssh.gpg_forward import GpgForwards

    mocker.patch("jailbee.db.state_dir", return_value=tmp_path)
    GpgForwards().add("stale")
    stale = tmp_path / "gpg-remote" / "stale.sock"
    stale.touch()
    asyncio.run(server.serve_async(RemoteSSHConfig()))
    assert not stale.exists()
    assert (tmp_path / "gpg-switch" / "S.gpg-agent").readlink() == Path(
        "/run/jailbee-gpg/host/S.gpg-agent"
    )
    _, listen = listener
    factory = listen.call_args.kwargs["server_factory"]
    instance = factory()
    assert instance._gpg_forwards.current() is None


def test_failed_listen_preserves_active_gpg(listener, mocker, tmp_path):
    from jailbee.remote_ssh.gpg_forward import GpgForwards

    mocker.patch("jailbee.db.state_dir", return_value=tmp_path)
    GpgForwards().add("active")
    socket = tmp_path / "gpg-remote" / "active.sock"
    socket.touch()
    _, listen = listener
    listen.side_effect = OSError("Address already in use")
    with pytest.raises(OSError):
        asyncio.run(server.serve_async(RemoteSSHConfig()))
    assert socket.exists()
    assert (tmp_path / "gpg-switch" / "S.gpg-agent").readlink().name == "active.sock"


def test_second_server_cannot_reset_or_serve_gpg(listener, mocker, tmp_path):
    import fcntl

    from jailbee.remote_ssh.gpg_forward import GpgForwards

    mocker.patch("jailbee.db.state_dir", return_value=tmp_path)
    GpgForwards().add("active")
    socket = tmp_path / "gpg-remote" / "active.sock"
    socket.touch()
    with (tmp_path / "gpg-forward.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        asyncio.run(server.serve_async(RemoteSSHConfig(port=8023)))
    assert socket.exists()
    assert (tmp_path / "gpg-switch" / "S.gpg-agent").readlink().name == "active.sock"
    _, listen = listener
    assert listen.call_args.kwargs["server_factory"]()._gpg_forwards is None


def test_cancel_gpg_listener_restores_previous_agent(connection, mocker, tmp_path):
    from jailbee.remote_ssh.gpg_forward import GpgForwards

    mocker.patch("jailbee.db.state_dir", return_value=tmp_path)
    connection.set_extra_info(jailbee_key_fingerprint=FINGERPRINT)
    underlying = Mock(spec=asyncssh.SSHListener)
    connection.forward_local_path = AsyncMock(return_value=underlying)
    registry = GpgForwards()
    registry.add("previous")
    instance = _gpg_server(connection, registry)
    forward = asyncio.run(instance.unix_server_requested("/jailbee/gpg-agent"))
    socket = tmp_path / "gpg-remote" / f"{registry.current()}.sock"
    socket.touch()
    # AsyncSSH's cancel-streamlocal-forward handler closes the returned listener.
    forward.close()
    assert registry.current() == "previous"
    assert not socket.exists()
    instance.connection_lost(None)
    assert registry.current() == "previous"


def test_disconnect_while_gpg_listener_is_being_created(connection, mocker, tmp_path):
    from jailbee.remote_ssh.gpg_forward import GpgForwards

    mocker.patch("jailbee.db.state_dir", return_value=tmp_path)
    connection.set_extra_info(jailbee_key_fingerprint=FINGERPRINT)
    registry = GpgForwards()
    instance = _gpg_server(connection, registry)
    underlying = Mock(spec=asyncssh.SSHListener)

    async def create(*args):
        instance.connection_lost(ConnectionResetError())
        socket = tmp_path / "gpg-remote" / f"{connection.get_extra_info('jailbee_gpg')}.sock"
        socket.touch()
        return underlying

    connection.forward_local_path = AsyncMock(side_effect=create)
    asyncio.run(instance.unix_server_requested("/jailbee/gpg-agent"))
    assert registry.current() is None
    assert list((tmp_path / "gpg-remote").glob("*.sock")) == []
    underlying.close.assert_called_once()


WP_SOCK = "/tmp/waypipe-server-6dCPSslHnp.sock"


def test_the_waypipe_forward_listens_at_jailbees_own_path(connection):
    connection.set_extra_info(jailbee_key_fingerprint=FINGERPRINT)
    connection.forward_local_path = Mock(return_value="listener-coro")

    result = _gui_server(connection).unix_server_requested(WP_SOCK)

    assert result == "listener-coro"
    own, dest = connection.forward_local_path.call_args.args
    listen, session_id = connection.get_extra_info("jailbee_waypipe")
    assert dest == listen == WP_SOCK
    from jailbee.remote_ssh.waypipe import links_socket

    assert own == str(links_socket(session_id))
    assert links_socket(session_id).parent.stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize(
    "setup",
    ["feature-off", "unauthenticated", "second-forward", "bad-shape", "path-too-long"],
)
def test_the_waypipe_forward_is_refused(connection, monkeypatch, tmp_path, setup):
    connection.forward_local_path = Mock(return_value="listener-coro")
    waypipe = setup != "feature-off"
    if setup != "unauthenticated":
        connection.set_extra_info(jailbee_key_fingerprint=FINGERPRINT)
    instance = _gui_server(connection, waypipe=waypipe)
    path = WP_SOCK
    if setup == "second-forward":
        assert instance.unix_server_requested(WP_SOCK) == "listener-coro"
        path = "/tmp/waypipe-server-AAAAAAAAAA.sock"
    if setup == "bad-shape":
        path = "/run/user/1000/bus"
    if setup == "path-too-long":
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / ("d" * 120)))

    assert instance.unix_server_requested(path) is False


def test_unix_connections_stay_refused_even_in_a_waypipe_session(connection):
    connection.set_extra_info(jailbee_key_fingerprint=FINGERPRINT)
    connection.forward_local_path = Mock(return_value="listener-coro")
    instance = _gui_server(connection)
    instance.unix_server_requested(WP_SOCK)

    assert instance.unix_connection_requested(WP_SOCK) is False


WP_CMD = (
    f"waypipe --unlink-socket --threads 0 --compress zstd --socket {WP_SOCK} "
    "--display wayland-x server dashboard"
)
WP_FORWARD = {"jailbee_waypipe": (WP_SOCK, "0a1b2c3d")}


@pytest.fixture
def gui_config(mocker):
    ssh = RemoteSSHConfig(
        console=True,
        exec=True,
        dashboard=True,
        waypipe=True,
        rdp=False,
        commands=RemoteCommandPolicy(mode="full"),
    )
    return mocker.patch.object(
        server, "load_global_config", return_value=(GlobalConfig(remote=RemoteConfig(ssh=ssh)), [])
    )


@pytest.fixture
def waypipe_ops(mocker):
    return {
        "ensure": mocker.patch("jailbee.remote_display.ensure_waypipe_display"),
        "stop": mocker.patch("jailbee.remote_ssh.waypipe.stop_session"),
    }


def test_a_waypipe_session_runs_its_command_with_the_session_markers(
    child, gui_config, waypipe_ops
):
    session(WP_CMD, term="xterm", extra=WP_FORWARD)

    spec = child.call_args.args[1]
    assert spec.argv[3] == "dashboard"
    assert spec.waypipe == WaypipeSession("0a1b2c3d", "zstd")
    assert spec.waypipe_attach is False
    waypipe_ops["ensure"].assert_called_once()
    waypipe_ops["stop"].assert_called_once()
    assert waypipe_ops["stop"].call_args.args[1] == "0a1b2c3d"


def test_a_waypipe_session_may_run_a_launcher_without_rdp(child, gui_config, waypipe_ops, repo):
    cmd = WP_CMD.replace("server dashboard", "server --repo project chrome")

    session(cmd, extra=WP_FORWARD)

    child.assert_called_once()


def test_a_direct_gui_command_runs_attached(child, gui_config, waypipe_ops, repo):
    cmd = WP_CMD.replace("server dashboard", "server --repo project chrome c")

    session(cmd, extra=WP_FORWARD)

    assert child.call_args.args[1].waypipe_attach is True


def test_a_gui_command_without_repo_stays_attached_with_picker_transport(
    child, gui_config, waypipe_ops
):
    session(WP_CMD.replace("server dashboard", "server chrome feat"), extra=WP_FORWARD)
    spec = child.await_args.args[1]
    assert spec.argv == (sys.executable, "-m", "jailbee", "--pick-repo", "chrome", "feat")
    assert spec.waypipe_attach is True
    assert spec.waypipe == WaypipeSession("0a1b2c3d", "zstd")


def test_a_direct_non_gui_command_is_not_attached(child, gui_config, waypipe_ops, repo):
    session(WP_CMD.replace("server dashboard", "server --repo project ls"), extra=WP_FORWARD)

    assert child.call_args.args[1].waypipe_attach is False


@pytest.mark.parametrize(
    "extra",
    [{}, {"jailbee_waypipe": ("/tmp/waypipe-server-OTHEROTHER.sock", "0a1b2c3d")}],
)
def test_waypipe_without_its_forward_is_refused_before_anything_runs(
    child, gui_config, waypipe_ops, extra
):
    _, channel = session(WP_CMD, extra=extra)

    child.assert_not_called()
    waypipe_ops["ensure"].assert_not_called()
    assert b"waypipe" in output(channel, 1)


def test_a_display_that_cannot_start_refuses_the_session(child, gui_config, waypipe_ops):
    from jailbee.remote_display import DisplayError

    waypipe_ops["ensure"].side_effect = DisplayError("weston is 'failed'")

    _, channel = session(WP_CMD, term="xterm", extra=WP_FORWARD)

    child.assert_not_called()
    assert b"weston is 'failed'" in output(channel, 1)
    waypipe_ops["stop"].assert_called_once()


def test_the_session_is_stopped_even_when_the_child_fails(child, gui_config, waypipe_ops):
    child.side_effect = ConnectionResetError()

    session(WP_CMD, term="xterm", extra=WP_FORWARD)

    waypipe_ops["stop"].assert_called_once()


def test_an_empty_waypipe_command_takes_the_no_command_route(child, gui_config, waypipe_ops):
    cmd = (
        f"waypipe --login-shell --unlink-socket --compress lz4 --socket {WP_SOCK} "
        "--display w server"
    )

    _, channel = session(cmd, term="xterm", extra=WP_FORWARD)

    # default_entrypoint is "help" in this config: help text, no child.
    child.assert_not_called()
    waypipe_ops["ensure"].assert_not_called()
    assert b"Available remote commands" in output(channel)


@pytest.mark.parametrize("waypipe", [True, False])
def test_serve_async_prunes_dead_waypipe_sessions_only_with_waypipe_on_and_after_listening(
    listener, mocker, waypipe
):
    _, listen = listener
    mocker.patch.object(server, "remote_waypipe_enabled", return_value=waypipe)
    prune = mocker.patch("jailbee.remote_ssh.waypipe.prune_dead")
    listening_at_prune = []
    prune.side_effect = lambda incus: listening_at_prune.append(bool(listen.await_count))

    asyncio.run(server.serve_async(RemoteSSHConfig()))

    assert prune.call_count == (1 if waypipe else 0)
    assert listening_at_prune == ([True] if waypipe else [])


def test_a_failed_listen_prunes_nothing(listener, mocker):
    _, listen = listener
    listen.side_effect = OSError("Address already in use")
    mocker.patch.object(server, "remote_waypipe_enabled", return_value=True)
    prune = mocker.patch("jailbee.remote_ssh.waypipe.prune_dead")

    with pytest.raises(OSError):
        asyncio.run(server.serve_async(RemoteSSHConfig()))

    prune.assert_not_called()


def test_a_waypipe_session_is_refused_with_waypipe_off(child, mocker, waypipe_ops):
    ssh = RemoteSSHConfig(
        console=True,
        exec=True,
        dashboard=True,
        rdp=True,
        waypipe=False,
        commands=RemoteCommandPolicy(mode="full"),
    )
    mocker.patch.object(
        server, "load_global_config", return_value=(GlobalConfig(remote=RemoteConfig(ssh=ssh)), [])
    )

    _, channel = session(WP_CMD, term="xterm", extra=WP_FORWARD)

    child.assert_not_called()
    waypipe_ops["ensure"].assert_not_called()
    assert b"remote.ssh.waypipe" in output(channel, 1)


def test_a_refused_waypipe_command_never_provisions_the_display(child, gui_config, waypipe_ops):
    cmd = WP_CMD.replace("server dashboard", "server definitely-not-a-command")

    session(cmd, extra=WP_FORWARD)

    child.assert_not_called()
    waypipe_ops["ensure"].assert_not_called()


def test_an_allowlist_override_resolves_unset_files_off() -> None:
    from jailbee.remote_ssh.overrides import ServeOverrides, apply_ssh_overrides

    merged = apply_ssh_overrides(
        RemoteSSHConfig(), ServeOverrides(commands_mode="allowlist", allow=["ls"])
    )
    assert merged.files is None
    assert merged.files_enabled() is False


def test_the_files_override_beats_the_command_policy() -> None:
    from jailbee.remote_ssh.overrides import ServeOverrides, apply_ssh_overrides

    merged = apply_ssh_overrides(
        RemoteSSHConfig(commands=RemoteCommandPolicy(mode="allowlist", allow=["ls"])),
        ServeOverrides(files=True),
    )
    assert merged.files_enabled() is True


def test_legacy_shell_request_is_refused_naming_console(child, configured, repo):
    _, channel = session("shell", term="xterm")
    assert b"`shell` was removed in 2.0; use `console`" in output(channel, 1)
    channel.exit.assert_called_once_with(2)
    child.assert_not_awaited()
