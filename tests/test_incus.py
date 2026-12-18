"""Tests for the Incus CLI wrapper. Uses pytest-mock to fake subprocess calls."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from types import SimpleNamespace

import pytest

from jailbee.incus import (
    RUNNING_INSTANCE_SCRIPT,
    Incus,
    IncusError,
    IncusTimeoutError,
    RunningInstance,
    parse_running_instance,
)


@pytest.fixture
def incus(mocker):
    return Incus()


def _mock_run(mocker, stdout: str = "", stderr: str = "", returncode: int = 0):
    return mocker.patch(
        "jailbee.incus.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=[],
            returncode=returncode,
            stdout=stdout,
            stderr=stderr,
        ),
    )


def test_current_project(incus, mocker):
    run = _mock_run(mocker, stdout="default\n")
    assert incus.current_project() == "default"
    assert run.call_args.args[0] == ["incus", "project", "get-current"]


def test_list_returns_parsed_json(incus, mocker):
    payload = json.dumps(
        [
            {
                "name": "feat-foo",
                "status": "Running",
                "state": {
                    "network": {"eth0": {"addresses": [{"address": "10.0.0.5", "family": "inet"}]}}
                },
            },
        ]
    )
    _mock_run(mocker, stdout=payload)
    result = incus.list_containers()
    assert len(result) == 1
    assert result[0]["name"] == "feat-foo"


def test_exists_true_when_in_list(incus, mocker):
    payload = json.dumps([{"name": "feat-foo", "status": "Running"}])
    _mock_run(mocker, stdout=payload)
    assert incus.exists("feat-foo") is True


def test_exists_false_when_not_in_list(incus, mocker):
    _mock_run(mocker, stdout="[]")
    assert incus.exists("missing") is False


def test_init_calls_incus_init(incus, mocker):
    run = _mock_run(mocker)
    incus.init("gisgro-base", "feat-foo")
    args = run.call_args[0][0]
    assert args[:3] == ["incus", "init", "gisgro-base"]
    assert "feat-foo" in args


def test_init_passes_storage_pool_when_given(incus, mocker):
    run = _mock_run(mocker)
    incus.init("gisgro-base", "feat-foo", storage_pool="cow")
    args = run.call_args[0][0]
    assert args[:5] == ["incus", "init", "gisgro-base", "feat-foo", "-s"]
    assert args[5] == "cow"


def test_init_without_storage_pool_leaves_the_profile_to_decide(incus, mocker):
    run = _mock_run(mocker)
    incus.init("gisgro-base", "feat-foo")
    assert "-s" not in run.call_args[0][0]


def test_init_and_copy_pass_config_as_c_options(incus, mocker):
    run = _mock_run(mocker)
    incus.init("img", "c", config={"user.a": "1", "user.b": "x y"})
    assert run.call_args[0][0] == [
        "incus",
        "init",
        "img",
        "c",
        "-c",
        "user.a=1",
        "-c",
        "user.b=x y",
    ]
    incus.copy("g", "c", config={"user.a": "1"})
    assert run.call_args_list[1][0][0] == ["incus", "copy", "g", "c", "-c", "user.a=1"]


def test_copy_calls_incus_copy(incus, mocker):
    run = _mock_run(mocker)
    incus.copy("source", "dest")
    args = run.call_args_list[0][0][0]
    assert args[:3] == ["incus", "copy", "source"]
    assert "dest" in args


def test_copy_defaults_unchanged(incus, mocker):
    run = _mock_run(mocker)
    incus.copy("g", "c")
    assert run.call_args_list[0][0][0] == ["incus", "copy", "g", "c"]


def test_copy_instance_only_onto_pool(incus, mocker):
    run = _mock_run(mocker)
    incus.copy("g", "c", storage_pool="cow", instance_only=True)
    args = run.call_args_list[0][0][0]
    assert args[:4] == ["incus", "copy", "g", "c"]
    assert "--instance-only" in args
    assert args[args.index("-s") + 1] == "cow"


def test_copy_strips_orchestration_device_from_dest_after_copy(incus, mocker):
    """A copy inherits the source's per-instance broker device, which would
    make a started copy talk to the broker as the source. It must go."""
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=[_cp(), _cp_out("eth0\njailbee-orchestration\n"), _cp()],
    )
    incus.copy("g", "c")
    calls = [c[0][0] for c in run.call_args_list]
    assert calls == [
        ["incus", "copy", "g", "c"],
        ["incus", "config", "device", "list", "c"],
        ["incus", "config", "device", "remove", "c", "jailbee-orchestration"],
    ]


def test_copy_without_orchestration_device_removes_nothing(incus, mocker):
    """Most sources have no broker device: only the probe runs, no removal."""
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=[_cp(), _cp_out("eth0\n")],
    )
    incus.copy("g", "c")
    calls = [c[0][0] for c in run.call_args_list]
    assert [c[2:4] for c in calls] == [["g", "c"], ["device", "list"]]


def test_copy_fails_closed_when_the_device_probe_fails(incus, mocker):
    """A transient API error must not leave a copy that may carry the device."""
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=[_cp(), _cp(returncode=1, stderr="Error: connection reset"), _cp()],
    )
    with pytest.raises(IncusError, match="connection reset"):
        incus.copy("g", "c")
    assert run.call_args_list[-1][0][0] == ["incus", "delete", "c", "--force"]


def test_copy_fails_when_the_orchestration_device_cannot_be_removed(incus, mocker):
    """The copy must not survive carrying the source's broker device."""
    mocker.patch("jailbee.incus.time.sleep")
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=[
            _cp(),
            _cp_out("jailbee-orchestration\n"),
            *[_cp(returncode=1, stderr="Error: permission denied")] * 10,
        ],
    )
    with pytest.raises(IncusError, match="permission denied"):
        incus.copy("g", "c")
    assert run.call_args_list[-1][0][0] == ["incus", "delete", "c", "--force"]


def test_rename_calls_incus_rename(incus, mocker):
    run = _mock_run(mocker)
    incus.rename("a", "b")
    assert run.call_args[0][0][:2] == ["incus", "rename"]
    assert run.call_args[0][0][2:] == ["a", "b"]


def test_start_calls_incus_start(incus, mocker):
    run = _mock_run(mocker)
    incus.start("feat-foo")
    args = run.call_args[0][0]
    assert args == ["incus", "start", "feat-foo"]


def test_stop_calls_incus_stop_with_force(incus, mocker):
    run = _mock_run(mocker)
    incus.stop("feat-foo", force=True)
    args = run.call_args[0][0]
    assert "incus" in args[0]
    assert "stop" in args
    assert "--force" in args


def test_stop_passes_an_explicit_clean_shutdown_timeout(incus, mocker):
    """Without `--timeout`, incusd waits 600s before failing the stop."""
    run = _mock_run(mocker)
    incus.stop("feat-foo", timeout=120)
    args = run.call_args[0][0]
    assert args == ["incus", "stop", "feat-foo", "--timeout", "120"]


def test_stop_force_never_sends_a_timeout(incus, mocker):
    """A forced stop is a zero-timeout stop server-side; both is contradictory."""
    run = _mock_run(mocker)
    incus.stop("feat-foo", force=True, timeout=120)
    args = run.call_args[0][0]
    assert "--timeout" not in args
    assert "--force" in args


def test_console_log_returns_the_console_ring_buffer(incus, mocker):
    run = _mock_run(mocker, stdout="A stop job is running for Daily apt upgrade\n")
    out = incus.console_log("feat-foo")
    assert run.call_args[0][0] == ["incus", "console", "feat-foo", "--show-log"]
    assert "stop job" in out


def test_delete_calls_incus_delete(incus, mocker):
    run = _mock_run(mocker)
    incus.delete("feat-foo", force=True)
    args = run.call_args[0][0]
    assert "delete" in args
    assert "--force" in args


def test_exec_runs_command_in_container(incus, mocker):
    _mock_run(mocker, stdout="hello\n")
    out = incus.exec("feat-foo", ["echo", "hello"])
    assert out.strip() == "hello"


@pytest.mark.parametrize("secret", ["sk-jb-secret\n", ""])
def test_exec_with_input_uses_private_stdin_not_argv_or_terminal(incus, mocker, secret):
    run = _mock_run(mocker, stdout="done\n")

    assert incus.exec_with_input("feat-foo", ["bash", "-s"], secret, timeout=30) == "done\n"

    args = run.call_args.args[0]
    assert args == ["incus", "exec", "feat-foo", "--", "bash", "-s"]
    assert secret not in args
    assert run.call_args.kwargs["input"] == secret
    assert "stdin" not in run.call_args.kwargs  # input= creates a pipe; no terminal inherit
    assert run.call_args.kwargs["timeout"] == 30


@pytest.mark.parametrize("failure", ["exit", "timeout"])
def test_exec_with_input_error_never_renders_secret(incus, mocker, failure):
    secret = "sk-jb-private-master-key"
    if failure == "exit":
        run = _mock_run(mocker, returncode=1, stderr="permission denied")
    else:
        run = mocker.patch(
            "jailbee.incus.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["incus", "exec"], timeout=30),
        )

    with pytest.raises(IncusError) as exc:
        incus.exec_with_input("feat-foo", ["bash", "-s"], secret, timeout=30)

    assert secret not in str(exc.value)
    assert secret not in " ".join(run.call_args.args[0])
    assert run.call_args.kwargs["input"] == secret


@pytest.mark.parametrize("init_groups", [False, True])
def test_exec_with_input_user_options(incus, mocker, init_groups):
    run = _mock_run(mocker, stdout="result")
    builder = mocker.spy(incus, "_exec_args")
    assert (
        incus.exec_with_input(
            "c",
            ["bash", "-s"],
            "private",
            timeout=30,
            uid=1000,
            gid=1001,
            cwd="/work",
            env={"KEY": "value"},
            init_groups=init_groups,
        )
        == "result"
    )
    builder.assert_called_once_with(
        "c",
        ["bash", "-s"],
        uid=1000,
        gid=1001,
        cwd="/work",
        env={"KEY": "value"},
        init_groups=init_groups,
    )
    assert run.call_args.kwargs["input"] == "private"
    assert "private" not in run.call_args.args[0]
    assert "--cwd" in run.call_args.args[0]
    assert "KEY=value" in run.call_args.args[0]
    assert ("setpriv" if init_groups else "--user") in run.call_args.args[0]


def test_litellm_sync_key_never_in_incus_argv_or_error(tmp_path, mocker):
    from jailbee.litellm import sync_container

    secret = "sk-jb-very-private"
    key = tmp_path / "master.key"
    key.write_text(secret + "\n")
    run = _mock_run(mocker, returncode=1, stderr="permission denied")

    with pytest.raises(IncusError) as exc:
        sync_container(Incus(), "feat-foo", {"json": {"version": 1}, "keys": {"default": str(key)}})

    assert secret not in repr(run.call_args.args[0])
    assert secret not in str(exc.value)
    assert secret in run.call_args.kwargs["input"]


def test_run_tolerates_non_utf8_output(incus):
    """`_run` must not crash when a subprocess emits non-UTF-8 bytes.

    `git diff` streams raw file bytes, so a latin-1 text file (or a
    mislabeled binary) puts stray bytes like 0xf6 (ö) into stdout. With
    strict UTF-8 decoding this raised UnicodeDecodeError and took down
    `gie diff` entirely. Uses a real subprocess — no incus, no network —
    to exercise the actual decode path the mocks skip over.
    """
    sh = Incus(binary="/bin/sh")
    # printf '\366' emits the single byte 0xf6, invalid as UTF-8.
    result = sh._run(["-c", r"printf '\366'"])
    assert result.stdout == "�"


def test_exec_passes_numeric_uid_and_gid(incus, mocker):
    run = _mock_run(mocker)
    incus.exec("feat-foo", ["whoami"], uid=53023, gid=53023)
    args = run.call_args[0][0]
    assert "--user" in args
    assert args[args.index("--user") + 1] == "53023"
    assert "--group" in args
    assert args[args.index("--group") + 1] == "53023"


def test_exec_init_groups_uses_setpriv_not_user_flags(incus, mocker):
    run = _mock_run(mocker)
    incus.exec("feat-foo", ["id"], uid=53023, gid=53023, init_groups=True)
    args = run.call_args[0][0]
    # init_groups routes through setpriv (which DOES initgroups) instead of
    # incus exec --user/--group (which does not).
    assert "--user" not in args
    assert "--group" not in args
    assert "setpriv" in args
    assert args[args.index("--reuid") + 1] == "53023"
    assert args[args.index("--regid") + 1] == "53023"
    assert "--init-groups" in args
    assert args[-1] == "id"


def test_exec_init_groups_ignored_for_root(incus, mocker):
    run = _mock_run(mocker)
    incus.exec("feat-foo", ["id"], uid=0, gid=0, init_groups=True)
    args = run.call_args[0][0]
    # root needs no group init; keep the plain --user/--group path.
    assert "setpriv" not in args
    assert "--user" in args


def test_profile_assign_uses_separate_args_on_incus_7_3(incus, mocker):
    mocker.patch.object(incus, "client_version", return_value=(7, 3))
    run = _mock_run(mocker)
    incus.profile_assign("feat-foo", ["default", "jailbee-base", "jailbee-binds"])
    # incus 7.3+: profile assign <container> <profile>...
    assert run.call_args[0][0] == [
        "incus",
        "profile",
        "assign",
        "feat-foo",
        "default",
        "jailbee-base",
        "jailbee-binds",
    ]


def test_profile_assign_uses_comma_list_on_incus_6(incus, mocker):
    mocker.patch.object(incus, "client_version", return_value=(6, 0, 5))
    run = _mock_run(mocker)
    incus.profile_assign("feat-foo", ["default", "jailbee-base", "jailbee-binds"])
    # incus <= 7.2: profile assign <container> <comma-list>
    assert run.call_args[0][0] == [
        "incus",
        "profile",
        "assign",
        "feat-foo",
        "default,jailbee-base,jailbee-binds",
    ]


def test_profile_assign_uses_comma_list_on_last_legacy_release(incus, mocker):
    mocker.patch.object(incus, "client_version", return_value=(7, 2))
    run = _mock_run(mocker)
    incus.profile_assign("feat-foo", ["default", "jailbee-x"])
    assert run.call_args[0][0][-1] == "default,jailbee-x"


def test_profile_assign_falls_back_to_lts_syntax_when_version_unknown(incus, mocker):
    mocker.patch.object(incus, "client_version", return_value=None)
    run = _mock_run(mocker)
    incus.profile_assign("feat-foo", ["default", "jailbee-x"])
    # Unknown version → the comma-joined form: correct on the documented
    # 6.0 LTS floor and on everything up to 7.2, i.e. the widest support.
    assert run.call_args[0][0][-1] == "default,jailbee-x"


def test_profile_assign_skips_version_probe_for_single_profile(incus, mocker):
    version = mocker.patch.object(incus, "client_version")
    run = _mock_run(mocker)
    incus.profile_assign("feat-foo", ["default"])
    # A lone profile is spelled the same in both syntaxes.
    version.assert_not_called()
    assert run.call_args[0][0] == ["incus", "profile", "assign", "feat-foo", "default"]


def test_client_version_parses_bare_version(incus, mocker):
    _mock_run(mocker, stdout="7.3\n")
    assert incus.client_version() == (7, 3)


def test_client_version_probe_uses_daemon_free_flag_and_a_timeout(incus, mocker):
    run = _mock_run(mocker, stdout="6.0.5\n")
    assert incus.client_version() == (6, 0, 5)
    # `--version`, not the `version` subcommand: the latter dials the daemon
    # socket, so a wedged daemon could hang every profile assignment.
    assert run.call_args[0][0] == ["incus", "--version"]
    assert run.call_args[1]["timeout"] == Incus._VERSION_PROBE_TIMEOUT


def test_client_version_tolerates_surrounding_lines(incus, mocker):
    _mock_run(mocker, stdout="warning: something\n6.0.5\n")
    assert incus.client_version() == (6, 0, 5)


def test_client_version_parses_despite_nonzero_exit(incus, mocker):
    _mock_run(mocker, stdout="7.3\n", stderr="Error: something later", returncode=1)
    assert incus.client_version() == (7, 3)


def test_client_version_none_when_unparsable(incus, mocker):
    _mock_run(mocker, stdout="something else entirely\n")
    assert incus.client_version() is None


def test_client_version_none_when_probe_times_out(incus, mocker):
    mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd=["incus", "--version"], timeout=5),
    )
    assert incus.client_version() is None


def test_client_version_none_when_binary_unusable(incus, mocker):
    # A binary that lost its executable bit must not take down `jailbee doctor`.
    mocker.patch("jailbee.incus.subprocess.run", side_effect=PermissionError)
    assert incus.client_version() is None


def test_client_version_probed_once(incus, mocker):
    run = _mock_run(mocker, stdout="7.3\n")
    assert incus.client_version() == (7, 3)
    assert incus.client_version() == (7, 3)
    assert run.call_count == 1


def test_client_version_unknown_probed_once(incus, mocker):
    run = _mock_run(mocker, stdout="")
    assert incus.client_version() is None
    assert incus.client_version() is None
    assert run.call_count == 1


def test_profile_list_returns_names_from_json(incus, mocker):
    run = _mock_run(mocker, stdout='[{"name":"default"},{"name":"jailbee-base"}]')

    assert incus.profile_list() == ["default", "jailbee-base"]
    assert run.call_args.args[0] == ["incus", "profile", "list", "--format", "json"]


def test_profile_show_returns_stdout(incus, mocker):
    _mock_run(mocker, stdout="name: foo\nconfig: {}\n")
    assert incus.profile_show("foo") == "name: foo\nconfig: {}\n"


def test_profile_show_invokes_incus_profile_show(incus, mocker):
    run = _mock_run(mocker, stdout="name: foo\n")
    incus.profile_show("foo")
    args = run.call_args[0][0]
    assert args == ["incus", "profile", "show", "foo"]


def test_profile_config_get_returns_the_key(incus, mocker):
    _mock_run(
        mocker,
        stdout="name: foo\nconfig:\n  environment.CLAUDE_CONFIG_DIR: /home/dev/.claude\n",
    )
    assert incus.profile_config_get("foo", "environment.CLAUDE_CONFIG_DIR") == "/home/dev/.claude"


def test_profile_config_get_returns_none_for_an_unset_key(incus, mocker):
    _mock_run(mocker, stdout='name: foo\nconfig:\n  security.nesting: "true"\n')
    assert incus.profile_config_get("foo", "environment.CLAUDE_CONFIG_DIR") is None


def test_profile_config_get_returns_none_without_a_config_block(incus, mocker):
    """A profile with no `config:` at all — Incus renders it as `config: {}`,
    but an empty mapping round-trips to None through yaml, so the `or {}`
    fallbacks must hold."""
    _mock_run(mocker, stdout="name: foo\nconfig: {}\ndevices: {}\n")
    assert incus.profile_config_get("foo", "environment.CLAUDE_CONFIG_DIR") is None


def test_profile_config_get_distinguishes_an_empty_value_from_unset(incus, mocker):
    """`incus profile get` cannot tell these apart; this wrapper must, because
    callers treat "set to something" as authoritative."""
    _mock_run(mocker, stdout='name: foo\nconfig:\n  environment.CLAUDE_CONFIG_DIR: ""\n')
    assert incus.profile_config_get("foo", "environment.CLAUDE_CONFIG_DIR") == ""


def test_profile_config_set_invokes_incus_profile_set(incus, mocker):
    run = _mock_run(mocker)
    incus.profile_config_set("foo", "environment.CLAUDE_CONFIG_DIR", "/home/dev/.claude")
    args = run.call_args[0][0]
    assert args == [
        "incus",
        "profile",
        "set",
        "foo",
        "environment.CLAUDE_CONFIG_DIR",
        "/home/dev/.claude",
    ]


def test_launch_without_config(incus, mocker):
    run = _mock_run(mocker)
    incus.launch("images:ubuntu/26.04", "feat-foo")
    args = run.call_args[0][0]
    assert args[:4] == ["incus", "launch", "images:ubuntu/26.04", "feat-foo"]
    assert "-c" not in args


def test_launch_with_config_emits_c_flags(incus, mocker):
    run = _mock_run(mocker)
    incus.launch(
        "images:ubuntu/26.04",
        "feat-foo",
        config={"security.nesting": "true", "limits.cpu": "4"},
    )
    args = run.call_args[0][0]
    assert "-c" in args
    assert "security.nesting=true" in args
    assert "limits.cpu=4" in args


def test_launch_passes_storage_pool_when_given(incus, mocker):
    run = _mock_run(mocker)
    incus.launch("img", "c", storage_pool="cow")
    args = run.call_args[0][0]
    assert args[args.index("-s") + 1] == "cow"


def test_launch_without_storage_pool_has_no_s_flag(incus, mocker):
    run = _mock_run(mocker)
    incus.launch("img", "c")
    assert "-s" not in run.call_args[0][0]


def test_failed_command_raises_incus_error(incus, mocker):
    _mock_run(mocker, returncode=1, stderr="something broke")
    with pytest.raises(IncusError) as exc:
        incus.start("feat-foo")
    assert "something broke" in str(exc.value)


def test_timeout_is_normalized_to_incus_error(incus, mocker):
    """`subprocess.TimeoutExpired` must surface as `IncusError`.

    `incus.py` is the sole subprocess boundary, so callers only ever
    handle `IncusError` — a raw `TimeoutExpired` would crash paths like
    the git-status probe that document timeouts as a handled failure.
    """
    mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=subprocess.TimeoutExpired(  # timing-policy: fixed timeout under test
            cmd=["incus", "exec"], timeout=3
        ),
    )
    with pytest.raises(IncusError) as exc:
        incus.exec(  # timing-policy: fixed timeout under test
            "feat-foo", ["bash", "-c", "true"], timeout=3
        )
    assert "timed out" in str(exc.value)
    assert "feat-foo" in str(exc.value)


def test_timeout_is_an_incus_error_subclass_callers_can_single_out(incus, mocker):
    """`IncusTimeoutError` must stay catchable as `IncusError`.

    Every other caller catches the base class and must keep catching expiries
    unchanged; only code with something specific to say about running out of
    budget — `pr_ai`, which points at the transcript Claude left behind —
    catches the subclass first.
    """
    from jailbee.incus import IncusTimeoutError

    mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=subprocess.TimeoutExpired(  # timing-policy: fixed timeout under test
            cmd=["incus", "exec"], timeout=3
        ),
    )
    with pytest.raises(IncusTimeoutError):
        incus.exec(  # timing-policy: fixed timeout under test
            "feat-foo", ["bash", "-c", "true"], timeout=3
        )
    assert issubclass(IncusTimeoutError, IncusError)


def test_non_timeout_failure_is_not_an_incus_timeout(incus, mocker):
    """A non-zero exit must not be mistaken for an expiry.

    `pr_ai` decides whether a resumable transcript exists from the exception
    type alone, so a plain failure has to stay a plain `IncusError`.
    """
    from jailbee.incus import IncusTimeoutError

    mocker.patch(
        "jailbee.incus.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=["incus", "exec"], returncode=127, stdout="", stderr="claude: not found"
        ),
    )
    with pytest.raises(IncusError) as exc:
        incus.exec("feat-foo", ["bash", "-c", "claude"])
    assert not isinstance(exc.value, IncusTimeoutError)


def test_dry_run_does_not_call_subprocess(mocker):
    incus = Incus(dry_run=True)
    run = _mock_run(mocker)
    incus.start("feat-foo")
    run.assert_not_called()


def test_image_alias_rename(incus, mocker):
    run = _mock_run(mocker)
    incus.image_alias_rename("gisgro-base", "gisgro-base-2026-05-07")
    args = run.call_args[0][0]
    assert args == [
        "incus",
        "image",
        "alias",
        "rename",
        "gisgro-base",
        "gisgro-base-2026-05-07",
    ]


def test_network_get_returns_stripped_stdout(incus, mocker):
    _mock_run(mocker, stdout=" acl1,acl2 \n")
    result = incus.network_get("incusbr0", "security.acls")
    assert result == "acl1,acl2"


def test_network_get_returns_empty_string_when_unset(incus, mocker):
    _mock_run(mocker, stdout="\n")
    result = incus.network_get("incusbr0", "security.acls")
    assert result == ""


def test_network_leases_returns_json_objects(incus, mocker):
    _mock_run(mocker, stdout='[{"address":"10.0.0.2"}]')
    assert incus.network_leases("jailbee-work") == [{"address": "10.0.0.2"}]


def test_network_set_invokes_cli(incus, mocker):
    run = _mock_run(mocker)
    incus.network_set("incusbr0", "security.acls", "myrepo-allowlist")
    args = run.call_args[0][0]
    assert args == [
        "incus",
        "network",
        "set",
        "incusbr0",
        "security.acls",
        "myrepo-allowlist",
    ]


def test_network_acl_used_by_returns_referencing_objects(incus, mocker):
    run = _mock_run(
        mocker,
        stdout=(
            "name: myrepo-allowlist\nused_by:\n"
            "- /1.0/networks/incusbr0\n- /1.0/networks/jailbee-work\n"
        ),
    )

    assert incus.network_acl_used_by("myrepo-allowlist") == [
        "/1.0/networks/incusbr0",
        "/1.0/networks/jailbee-work",
    ]
    assert run.call_args.args[0] == [
        "incus",
        "network",
        "acl",
        "show",
        "myrepo-allowlist",
    ]


def test_network_acl_used_by_returns_empty_when_unused(incus, mocker):
    _mock_run(mocker, stdout="name: myrepo-allowlist\nused_by: []\n")

    assert incus.network_acl_used_by("myrepo-allowlist") == []


def test_network_acl_show_returns_stdout(incus, mocker):
    yaml_out = "name: myrepo-allowlist\negress:\n- action: allow\n"
    _mock_run(mocker, stdout=yaml_out)
    result = incus.network_acl_show("myrepo-allowlist")
    assert result == yaml_out


def test_network_acl_show_invokes_cli(incus, mocker):
    run = _mock_run(mocker, stdout="name: myrepo-allowlist\n")
    incus.network_acl_show("myrepo-allowlist")
    args = run.call_args[0][0]
    assert args == ["incus", "network", "acl", "show", "myrepo-allowlist"]


def test_network_exists_returns_true_when_listed(incus, mocker):
    payload = json.dumps(
        [
            {"name": "incusbr0", "type": "bridge", "managed": True},
            {"name": "jailbee-loose", "type": "bridge", "managed": True},
        ]
    )
    _mock_run(mocker, stdout=payload)
    assert incus.network_exists("jailbee-loose") is True


def test_network_exists_returns_false_when_not_listed(incus, mocker):
    payload = json.dumps([{"name": "incusbr0", "type": "bridge", "managed": True}])
    _mock_run(mocker, stdout=payload)
    assert incus.network_exists("jailbee-loose") is False


def test_network_create_invokes_cli_with_bridge_type(incus, mocker):
    run = _mock_run(mocker)
    incus.network_create("jailbee-loose")
    args = run.call_args[0][0]
    assert args == [
        "incus",
        "network",
        "create",
        "jailbee-loose",
        "--type=bridge",
    ]


def test_network_rename_shells_out(incus, mocker):
    run = _mock_run(mocker)
    incus.network_rename("gie-loose", "jailbee-loose")
    args = run.call_args[0][0]
    assert args[:3] == ["incus", "network", "rename"]
    assert args[3:5] == ["gie-loose", "jailbee-loose"]


def test_network_delete_shells_out(incus, mocker):
    run = _mock_run(mocker)
    incus.network_delete("gie-loose")
    args = run.call_args[0][0]
    assert args == ["incus", "network", "delete", "gie-loose"]


def test_network_used_by_returns_the_referencing_objects(incus, mocker):
    payload = json.dumps(
        [
            {"name": "incusbr0", "used_by": ["/1.0/instances/other"]},
            {
                "name": "gie-loose",
                "used_by": ["/1.0/profiles/app-net-loose", "/1.0/instances/app-feat"],
            },
        ]
    )
    _mock_run(mocker, stdout=payload)
    assert incus.network_used_by("gie-loose") == [
        "/1.0/profiles/app-net-loose",
        "/1.0/instances/app-feat",
    ]


def test_network_used_by_is_empty_for_an_unused_or_missing_network(incus, mocker):
    payload = json.dumps(
        [
            {"name": "gie-loose", "used_by": []},
            {"name": "jailbee-loose"},
        ]
    )
    _mock_run(mocker, stdout=payload)
    assert incus.network_used_by("gie-loose") == []
    assert incus.network_used_by("jailbee-loose") == []
    assert incus.network_used_by("nonexistent") == []


def test_config_get_returns_value(incus, mocker):
    _mock_run(mocker, stdout="feat/foo\n")
    assert incus.config_get("feat-foo", "user.jailbee.branch") == "feat/foo"


def test_config_get_returns_none_on_empty(incus, mocker):
    _mock_run(mocker, stdout="\n")
    assert incus.config_get("feat-foo", "user.jailbee.branch") is None


def test_config_get_returns_none_on_nonzero(incus, mocker):
    _mock_run(mocker, returncode=1, stderr="not found")
    assert incus.config_get("feat-foo", "user.jailbee.branch") is None


def test_config_get_invokes_cli(incus, mocker):
    run = _mock_run(mocker, stdout="x\n")
    incus.config_get("feat-foo", "user.jailbee.branch")
    args = run.call_args[0][0]
    assert args == ["incus", "config", "get", "feat-foo", "user.jailbee.branch"]


def test_config_device_get_returns_the_value(incus, mocker):
    run = _mock_run(mocker, stdout="/run/user/1000/wayland-0\n")

    assert incus.config_device_get("c", "wayland-socket", "source") == "/run/user/1000/wayland-0"
    assert run.call_args.args[0][-5:] == ["device", "get", "c", "wayland-socket", "source"]


def test_config_device_get_is_none_without_the_device(incus, mocker):
    _mock_run(mocker, stderr="Error: Device doesn't exist", returncode=1)

    assert incus.config_device_get("c", "wayland-socket", "source") is None


def test_config_device_get_is_none_for_an_empty_value(incus, mocker):
    _mock_run(mocker, stdout="\n")

    assert incus.config_device_get("c", "wayland-socket", "source") is None


def test_config_show_expanded_includes_effective_profile_devices(incus, mocker):
    run = _mock_run(mocker, stdout="devices: {}\n")

    assert incus.config_show("feat-foo", expanded=True) == "devices: {}\n"
    assert run.call_args[0][0] == ["incus", "config", "show", "feat-foo", "--expanded"]


def test_run_passes_devnull_stdin_so_terminal_input_is_not_eaten(incus, mocker):
    # Regression: `incus exec` (and other non-interactive incus commands)
    # used to inherit the parent's stdin, so `incus exec` forwarded
    # whatever the user typed at the terminal into the container. Bytes
    # the user intended for the next shell command (e.g. typing
    # `gie tmux` while `gie new` was still running) were consumed and
    # lost. Every non-interactive `_run` must pass stdin=DEVNULL.
    run = _mock_run(mocker)
    incus.start("feat-foo")
    assert run.call_args.kwargs.get("stdin") is subprocess.DEVNULL


def test_exec_passes_devnull_stdin(incus, mocker):
    # `incus exec` is the worst offender — by default it forwards stdin
    # into the container. Going through `_run` must DEVNULL stdin.
    run = _mock_run(mocker, stdout="ok\n")
    incus.exec("feat-foo", ["true"])
    assert run.call_args.kwargs.get("stdin") is subprocess.DEVNULL


def test_exec_interactive_inherits_stdin(incus, mocker):
    # The interactive path (gie shell / gie tmux / gie exec) MUST inherit
    # stdin — that's how the user's keypresses reach the shell/tmux.
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        return_value=subprocess.CompletedProcess(args=[], returncode=0),
    )
    incus.exec_interactive("feat-foo", ["bash"])
    # Either stdin is not passed, or it is None (inherit). Crucially, it
    # must NOT be DEVNULL — that would break interactive shells.
    assert run.call_args.kwargs.get("stdin") is not subprocess.DEVNULL


def test_config_unset_invokes_cli(incus, mocker):
    run = _mock_run(mocker)
    incus.config_unset("feat-foo", "user.jailbee.loose_until")
    args = run.call_args[0][0]
    assert args == ["incus", "config", "unset", "feat-foo", "user.jailbee.loose_until"]


def test_config_unset_swallows_unknown_key(incus, mocker):
    """`incus config unset` exits non-zero when the key was never set —
    treat that as success so callers can be unconditionally idempotent."""
    _mock_run(mocker, returncode=1, stderr="Error: Config option not found")
    # Should not raise.
    incus.config_unset("feat-foo", "user.jailbee.loose_until")


# ---- ETag-race retry on config read-modify-write ---------------------------
#
# `incus config device add/remove`, `config set`, and `profile assign` are
# optimistic-concurrency read-modify-writes against the instance config. A
# freshly-started container churns `volatile.*` keys asynchronously, bumping the
# config ETag mid-operation, so the PUT can fail with
# `Error: ETag doesn't match: <old> vs <new>`. The op is idempotent, so we retry.

_ETAG_ERROR = (
    "Error: ETag doesn't match: "
    "7f9e605efdd7c0dd24d3b57f5a5c3da77577b0887dce23b975924dc7e65ddb09 vs "
    "41d56c299e1e9f3312aa24812cf29f6701b6f0b225c26322593ddb16c4465047"
)


def _cp_out(stdout: str) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")


def _cp(returncode: int = 0, stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout="", stderr=stderr)


def test_config_device_add_retries_on_etag_mismatch(incus, mocker):
    """A transient ETag race must be retried, not surfaced as a failure."""
    sleep = mocker.patch("jailbee.incus.time.sleep")
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=[_cp(returncode=1, stderr=_ETAG_ERROR), _cp(returncode=0)],
    )
    incus.config_device_add("feat-foo", "shared-x", "disk", {"source": "/a", "path": "/b"})
    assert run.call_count == 2
    sleep.assert_called_once()  # backed off between the two attempts


def test_config_device_add_raises_after_exhausting_etag_retries(incus, mocker):
    """Persistent ETag failures eventually surface as IncusError."""
    mocker.patch("jailbee.incus.time.sleep")
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=[_cp(returncode=1, stderr=_ETAG_ERROR)] * 10,
    )
    with pytest.raises(IncusError) as exc:
        incus.config_device_add("feat-foo", "shared-x", "disk", {"source": "/a"})
    assert "ETag doesn't match" in str(exc.value)
    assert run.call_count == incus._ETAG_RETRIES


def test_config_device_add_does_not_retry_on_other_errors(incus, mocker):
    """Non-ETag failures must fail fast — retrying would mask real errors."""
    sleep = mocker.patch("jailbee.incus.time.sleep")
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=[_cp(returncode=1, stderr="Error: device already exists")],
    )
    with pytest.raises(IncusError):
        incus.config_device_add("feat-foo", "shared-x", "disk", {"source": "/a"})
    assert run.call_count == 1
    sleep.assert_not_called()


def test_config_set_retries_on_etag_mismatch(incus, mocker):
    mocker.patch("jailbee.incus.time.sleep")
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=[_cp(returncode=1, stderr=_ETAG_ERROR), _cp(returncode=0)],
    )
    incus.config_set("feat-foo", "user.jailbee.branch", "feat/x")
    assert run.call_count == 2


@pytest.mark.parametrize("operation", ["remove", "add", "start", "stop"])
def test_instance_changes_retry_a_busy_operation(incus, mocker, operation):
    sleep = mocker.patch("jailbee.incus.time.sleep")
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=[
            _cp(1, 'Error: Instance is busy running a "stop" operation'),
            _cp(),
        ],
    )
    if operation == "remove":
        incus.config_device_remove("feat-foo", "shared-x")
    elif operation == "add":
        incus.config_device_add("feat-foo", "shared-x", "disk", {"source": "/a"})
    elif operation == "start":
        incus.start("feat-foo")
    else:
        incus.stop("feat-foo", timeout=120)
    assert run.call_count == 2
    sleep.assert_called_once()


def test_busy_device_remove_has_a_bounded_wait(incus, mocker):
    clock = mocker.patch("jailbee.incus.time.monotonic", return_value=0.0)

    def sleep(seconds):
        clock.return_value += seconds

    mocker.patch("jailbee.incus.time.sleep", side_effect=sleep)
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        return_value=_cp(1, 'Error: Instance is busy running a "stop" operation'),
    )
    with pytest.raises(IncusError, match="still busy after waiting up to 120s"):
        incus.config_device_remove("feat-foo", "shared-x")
    assert clock.return_value == 120
    assert run.call_count <= 121


def test_missing_ok_does_not_swallow_an_unfinished_busy_operation(incus, mocker):
    clock = mocker.patch("jailbee.incus.time.monotonic", return_value=0.0)
    mocker.patch(
        "jailbee.incus.time.sleep", side_effect=lambda _: setattr(clock, "return_value", 120.0)
    )
    mocker.patch(
        "jailbee.incus.subprocess.run",
        return_value=_cp(1, 'Error: Instance is busy running a "stop" operation'),
    )
    with pytest.raises(IncusError, match="still busy"):
        incus.config_device_remove("feat-foo", "shared-x", missing_ok=True)


def test_busy_deadline_expiring_before_sleep_preserves_the_busy_error(incus, mocker):
    mocker.patch("jailbee.incus.time.monotonic", side_effect=[0.0, 119.0, 120.0])
    mocker.patch(
        "jailbee.incus.subprocess.run",
        return_value=_cp(1, 'Error: Instance is busy running a "stop" operation'),
    )
    with pytest.raises(IncusError, match='Instance is busy running a "stop" operation'):
        incus.config_device_remove("feat-foo", "shared-x", missing_ok=True)


def test_busy_stop_uses_only_the_remaining_shutdown_budget(incus, mocker):
    clock = mocker.patch("jailbee.incus.time.monotonic", return_value=0.0)
    mocker.patch(
        "jailbee.incus.time.sleep", side_effect=lambda _: setattr(clock, "return_value", 3.0)
    )
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=[_cp(1, 'Error: Instance is busy running a "stop" operation'), _cp()],
    )
    incus.stop("feat-foo", timeout=5)
    assert run.call_args.kwargs["timeout"] == 2.0


def test_stop_accepts_a_shutdown_finishing_before_the_first_attempt(incus, mocker):
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        return_value=_cp(1, "Error: The instance is already stopped"),
    )
    incus.stop("feat-foo", timeout=120)
    assert run.call_count == 1


def test_stop_accepts_an_existing_stop_finishing_during_busy_wait(incus, mocker):
    mocker.patch("jailbee.incus.time.sleep")
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=[
            _cp(1, 'Error: Instance is busy running a "stop" operation'),
            _cp(1, "Error: The instance is already stopped"),
        ],
    )
    incus.stop("feat-foo", timeout=120)
    assert run.call_count == 2


def test_config_device_remove_retries_on_etag_mismatch(incus, mocker):
    mocker.patch("jailbee.incus.time.sleep")
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=[_cp(returncode=1, stderr=_ETAG_ERROR), _cp(returncode=0)],
    )
    incus.config_device_remove("feat-foo", "shared-x")
    assert run.call_count == 2


def test_profile_assign_retries_on_etag_mismatch(incus, mocker):
    mocker.patch("jailbee.incus.time.sleep")
    # Pinned so the version probe doesn't consume a scripted subprocess result.
    mocker.patch.object(incus, "client_version", return_value=(7, 3))
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=[_cp(returncode=1, stderr=_ETAG_ERROR), _cp(returncode=0)],
    )
    incus.profile_assign("feat-foo", ["default", "gie-x"])
    assert run.call_count == 2


def test_list_images_returns_parsed_json(incus, mocker):
    payload = json.dumps(
        [
            {
                "fingerprint": "abc123",
                "size": 500,
                "aliases": [{"name": "gisgro-base", "description": ""}],
            }
        ]
    )
    _mock_run(mocker, stdout=payload)
    result = incus.list_images()
    assert len(result) == 1
    assert result[0]["aliases"][0]["name"] == "gisgro-base"


def test_list_images_empty_when_no_output(incus, mocker):
    _mock_run(mocker, stdout="")
    assert incus.list_images() == []


def test_image_delete_shells_incus_image_delete(incus, mocker):
    run = _mock_run(mocker)
    incus.image_delete("gisgro-base-2026-07-20")
    assert run.call_args.args[0] == [
        "incus",
        "image",
        "delete",
        "gisgro-base-2026-07-20",
    ]


def test_image_delete_raises_on_in_use(incus, mocker):
    _mock_run(mocker, stderr="Image is currently in use", returncode=1)
    with pytest.raises(IncusError):
        incus.image_delete("gisgro-base-2026-07-20")


def test_list_containers_fast_adds_flag_and_timeout(incus, mocker):
    """Completion queries pass --fast and a timeout; both are opt-in."""
    mock_run = _mock_run(mocker, stdout="[]")
    incus.list_containers(  # timing-policy: fixed timeout under test
        fast=True, timeout=2
    )
    assert mock_run.call_args.args[0] == [
        "incus",
        "list",
        "--format",
        "json",
        "--fast",
    ]
    assert mock_run.call_args.kwargs["timeout"] == 2


def test_list_containers_default_is_unchanged(incus, mocker):
    """Existing callers must keep the full, untimed query."""
    mock_run = _mock_run(mocker, stdout="[]")
    incus.list_containers()
    assert mock_run.call_args.args[0] == ["incus", "list", "--format", "json"]
    assert mock_run.call_args.kwargs["timeout"] is None


def test_list_containers_all_projects_adds_flag(incus, mocker):
    """The broker's copy/twin check must see raw copies in every project."""
    mock_run = _mock_run(mocker, stdout="[]")
    incus.list_containers(all_projects=True)
    assert mock_run.call_args.args[0] == ["incus", "list", "--format", "json", "--all-projects"]


def test_config_device_remove_in_another_project(incus, mocker):
    run = mocker.patch("jailbee.incus.subprocess.run", return_value=_cp(returncode=0))
    incus.config_device_remove("copy", "dev", missing_ok=True, project="other")
    assert run.call_args.args[0] == [
        "incus",
        "config",
        "device",
        "remove",
        "copy",
        "dev",
        "--project",
        "other",
    ]


def test_snapshot_list_accepts_timeout(incus, mocker):
    mock_run = _mock_run(mocker, stdout="[]")
    incus.snapshot_list(  # timing-policy: fixed timeout under test
        "myrepo-feat-foo", timeout=2
    )
    assert mock_run.call_args.kwargs["timeout"] == 2


@pytest.mark.parametrize("verb", ["create", "restore", "delete"])
def test_snapshot_operands_follow_double_dash(incus, mocker, verb):
    """An option-looking tag must not be parsed by incus as a flag."""
    mock_run = _mock_run(mocker)
    getattr(incus, f"snapshot_{verb}")("myrepo-feat", "--help")
    assert mock_run.call_args.args[0] == [
        "incus",
        "snapshot",
        verb,
        "--",
        "myrepo-feat",
        "--help",
    ]


# ---- error messages: readable when a long script is involved ----


def test_timeout_error_carries_the_partial_output(mocker):
    """A timed-out command got *some* way, and how far is the diagnosis.

    Discarding it left a 10-minute provisioning timeout indistinguishable
    from a DNS failure in its first second.
    """
    import subprocess

    from jailbee.incus import Incus, IncusError

    mocker.patch(
        "subprocess.run",
        side_effect=subprocess.TimeoutExpired(
            cmd=["incus", "exec", "c", "--", "bash", "-c", "..."],
            timeout=600,
            output=b"Get:1 http://archive.ubuntu.com noble InRelease\n",
            stderr=b"Temporary failure resolving 'archive.ubuntu.com'\n",
        ),
    )

    with pytest.raises(IncusError) as excinfo:
        Incus().exec("c", ["bash", "-c", "apt-get update"], timeout=600)

    message = str(excinfo.value)
    assert "timed out after 600s" in message
    assert "Temporary failure resolving" in message
    assert "archive.ubuntu.com noble InRelease" in message


def test_error_messages_summarise_a_long_script_argument(mocker):
    """The mirror's provisioning script is ~60 lines passed as one argument.

    Echoing it verbatim buried the reason under a screenful of shell.
    """
    from jailbee.incus import Incus, IncusError

    script = "set -euo pipefail\n" + "\n".join(f"echo step {i}" for i in range(80))
    mocker.patch(
        "subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr="podman: command not found"
        ),
    )

    with pytest.raises(IncusError) as excinfo:
        Incus().exec("jailbee-registry-mirror", ["bash", "-c", script])

    message = str(excinfo.value)
    assert "echo step 42" not in message  # the script body is gone
    assert "-byte script" in message and "81 lines" in message
    assert "jailbee-registry-mirror" in message  # ...but the container is still named
    assert "podman: command not found" in message  # ...and so is the reason


# ---- Missing `incus` binary --------------------------------------------------
#
# A host without Incus installed (or with it outside PATH) makes every
# subprocess call raise FileNotFoundError. Left unwrapped it escapes as a raw
# traceback out of whatever jailbee command the user ran — including `doctor`,
# which is the one command whose entire job is to *report* that state. Every
# caller in the codebase catches IncusError and nothing else, so the wrapper
# has to normalise it here, the same way it already normalises timeouts.


def _mock_binary_missing(mocker):
    return mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=FileNotFoundError(2, "No such file or directory", "incus"),
    )


def test_run_raises_incus_error_when_binary_is_missing(incus, mocker):
    _mock_binary_missing(mocker)

    with pytest.raises(IncusError) as excinfo:
        incus.list_containers()

    message = str(excinfo.value)
    assert "incus" in message
    assert "not found" in message.lower()
    assert "PATH" in message


def test_exec_interactive_raises_incus_error_when_binary_is_missing(incus, mocker):
    _mock_binary_missing(mocker)

    with pytest.raises(IncusError) as excinfo:
        incus.exec_interactive("feat-foo", ["bash"])

    assert "not found" in str(excinfo.value).lower()


def test_profile_set_yaml_raises_incus_error_when_binary_is_missing(incus, mocker):
    _mock_binary_missing(mocker)

    with pytest.raises(IncusError) as excinfo:
        incus.profile_set_yaml("jailbee-base", "config: {}\n")

    assert "not found" in str(excinfo.value).lower()


def test_network_acl_set_yaml_raises_incus_error_when_binary_is_missing(incus, mocker):
    _mock_binary_missing(mocker)

    with pytest.raises(IncusError) as excinfo:
        incus.network_acl_set_yaml("jailbee-egress", "egress: []\n")

    assert "not found" in str(excinfo.value).lower()


def test_missing_binary_error_names_the_configured_binary(mocker):
    """A custom `binary=` must appear in the message, not a hardcoded `incus`."""
    _mock_binary_missing(mocker)

    with pytest.raises(IncusError) as excinfo:
        Incus(binary="/opt/incus/bin/incus").list_containers()

    assert "/opt/incus/bin/incus" in str(excinfo.value)


def test_config_device_override_passes_key_values(mocker):
    from jailbee.incus import Incus

    run = mocker.patch("jailbee.incus.subprocess.run")
    run.return_value = mocker.Mock(returncode=0, stdout="", stderr="")

    Incus().config_device_override("ct", "eth0", {"security.acls": "a,b"})

    args = run.call_args[0][0]
    assert args[1:] == ["config", "device", "override", "ct", "eth0", "security.acls=a,b"]


def test_config_device_set_passes_key_values(mocker):
    """`config_device_set` is the in-place update path for a RUNNING
    container's NIC — the hot path of every `jailbee apply` re-materialising
    a container's egress ACL against an existing local `eth0` device — but
    had no dedicated test in a fully-mocked suite, which is exactly where an
    argv typo would otherwise go uncaught."""
    from jailbee.incus import Incus

    run = mocker.patch("jailbee.incus.subprocess.run")
    run.return_value = mocker.Mock(returncode=0, stdout="", stderr="")

    Incus().config_device_set("ct", "eth0", {"security.acls": "a,b"})

    args = run.call_args[0][0]
    assert args[1:] == ["config", "device", "set", "ct", "eth0", "security.acls=a,b"]


def test_config_device_remove_missing_ok_false_raises(mocker):
    """The six pre-existing `missing_ok=False` (the default) callers depend
    on a genuine removal failure raising — unlike `missing_ok=True`, which
    deliberately swallows it."""
    from jailbee.incus import Incus, IncusError

    run = mocker.patch("jailbee.incus.subprocess.run")
    run.return_value = mocker.Mock(returncode=1, stdout="", stderr="Error: Device not found")

    with pytest.raises(IncusError):
        Incus().config_device_remove("ct", "eth0")


def test_config_device_remove_missing_ok_swallows_failure(mocker):
    from jailbee.incus import Incus

    run = mocker.patch("jailbee.incus.subprocess.run")
    run.return_value = mocker.Mock(returncode=1, stdout="", stderr="Error: Device not found")

    # Must not raise.
    Incus().config_device_remove("ct", "eth0", missing_ok=True)


def test_config_device_remove_missing_ok_retries_a_transient_etag_race(incus, mocker):
    """A container that just booted can bounce a teardown off a transient
    ETag mismatch. `missing_ok=True` must retry that, not swallow it on the
    first attempt — a swallowed ETag failure would leave the device (and the
    strict ACL still attached to it) in place while the caller believes the
    teardown succeeded."""
    sleep = mocker.patch("jailbee.incus.time.sleep")
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=[_cp(returncode=1, stderr=_ETAG_ERROR), _cp(returncode=0)],
    )

    incus.config_device_remove("ct", "eth0", missing_ok=True)

    assert run.call_count == 2
    sleep.assert_called_once()  # backed off between the two attempts


def test_config_device_remove_missing_ok_swallows_persistent_etag_failure(incus, mocker):
    """Even if the ETag race never resolves, `missing_ok=True` must not
    raise — it exhausts the same bounded retries as every other
    read-modify-write, then swallows."""
    mocker.patch("jailbee.incus.time.sleep")
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=[_cp(returncode=1, stderr=_ETAG_ERROR)] * 10,
    )

    # Must not raise.
    incus.config_device_remove("ct", "eth0", missing_ok=True)

    assert run.call_count == incus._ETAG_RETRIES


def test_network_acl_list_returns_names(mocker):
    import json as _json

    from jailbee.incus import Incus

    run = mocker.patch("jailbee.incus.subprocess.run")
    run.return_value = mocker.Mock(
        returncode=0,
        stdout=_json.dumps([{"name": "a-allowlist"}, {"name": "b-extra"}]),
        stderr="",
    )
    assert Incus().network_acl_list() == ["a-allowlist", "b-extra"]


def test_network_acl_exists_asks_for_the_one_acl_not_the_list(incus, mocker):
    # `network acl list` computes every ACL's used-by set and took 1-4 s per
    # call on a 19-instance host; a switch made ~10 of these checks.
    run = _mock_run(mocker, stdout="name: a-allowlist\n")
    assert incus.network_acl_exists("a-allowlist") is True
    assert run.call_args.args[0] == ["incus", "network", "acl", "show", "a-allowlist"]


def test_network_acl_exists_false_when_incus_reports_not_found(incus, mocker):
    # Verbatim Incus 6.0.5 stderr for a missing ACL.
    _mock_run(mocker, returncode=1, stderr="Error: Network ACL not found\n")
    assert incus.network_acl_exists("missing") is False


def test_network_acl_exists_raises_on_other_failures(incus, mocker):
    # A daemon error must not read as "absent": callers would create an ACL
    # that exists, or drop one from the bridge.
    _mock_run(mocker, returncode=1, stderr='Error: Get "http://unix.socket": EOF\n')
    with pytest.raises(IncusError):
        incus.network_acl_exists("a-allowlist")


def _fake_incus(tmp_path):
    """An executable standing in for `incus`: runs whatever follows `--`.

    `exec_lines` builds `exec <name> -- <cmd…>`; the fake drops the first three
    words and execs the rest, so the command runs for real, locally.
    """
    fake = tmp_path / "incus"
    fake.write_text('#!/bin/sh\nshift 3\nexec "$@"\n')
    fake.chmod(0o755)
    return Incus(binary=str(fake))


def test_exec_lines_yields_stdout_lines_in_order(tmp_path):
    incus = _fake_incus(tmp_path)

    lines = list(incus.exec_lines("c", ["sh", "-c", "printf 'one\\ntwo\\n'"]))

    assert lines == ["one", "two"]


def test_exec_lines_yields_a_line_before_the_command_exits(tmp_path):
    """Progress is the point: a line must arrive while the command still runs."""
    incus = _fake_incus(tmp_path)
    gen = incus.exec_lines("c", ["sh", "-c", "echo first; sleep 5; echo second"])

    started = time.monotonic()
    first = next(gen)
    elapsed = time.monotonic() - started
    gen.close()

    assert first == "first"
    assert elapsed < 3


def test_exec_lines_raises_with_stderr_on_a_failing_command(tmp_path):
    incus = _fake_incus(tmp_path)

    with pytest.raises(IncusError, match=r"exit 3.*boom"):
        list(incus.exec_lines("c", ["sh", "-c", "echo boom >&2; exit 3"]))


def test_exec_lines_kills_the_command_when_the_reader_stops(tmp_path):
    """Ctrl+C in `jailbee doctor` closes the generator; the remote scan must
    not keep hashing gigabytes for nobody."""
    incus = _fake_incus(tmp_path)
    gen = incus.exec_lines("c", ["sh", "-c", "echo $$; exec sleep 30"])
    pid = int(next(gen))

    started = time.monotonic()
    gen.close()
    elapsed = time.monotonic() - started

    # Bounded: without the kill, close() would still reap the process — after
    # waiting out the full `sleep 30`.
    assert elapsed < 5
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_exec_lines_kills_a_command_that_ignores_sigterm(tmp_path, monkeypatch):
    """terminate() comes first so incus can pass it on; a command that ignores
    it must still not outlive the reader."""
    incus = _fake_incus(tmp_path)
    # The wait between SIGTERM and SIGKILL is the whole cost of this test, and
    # its length is not what is under test: the escalation is. Three seconds
    # of real waiting made this the slowest test in the suite.
    monkeypatch.setattr(Incus, "_EXEC_LINES_TERM_GRACE", 0.2)
    gen = incus.exec_lines("c", ["sh", "-c", "trap '' TERM; echo $$; sleep 30 & wait"])
    pid = int(next(gen))

    started = time.monotonic()
    gen.close()

    assert time.monotonic() - started < 10
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_exec_lines_reports_a_missing_binary_as_incus_error(tmp_path):
    incus = Incus(binary=str(tmp_path / "no-such-incus"))

    with pytest.raises(IncusError, match="no-such-incus"):
        list(incus.exec_lines("c", ["true"]))


def test_exec_lines_runs_nothing_in_dry_run():
    assert list(Incus(dry_run=True).exec_lines("c", ["true"])) == []


def test_exec_capped_bytes_preserves_binary_at_exact_limit(tmp_path):
    incus = _fake_incus(tmp_path)
    assert (
        incus.exec_capped_bytes("c", ["sh", "-c", "printf '\\377\\000a'"], max_bytes=3)
        == b"\xff\x00a"
    )


def test_exec_capped_bytes_kills_output_past_limit(tmp_path):
    incus = _fake_incus(tmp_path)
    pidfile = tmp_path / "binary-pid"
    with pytest.raises(IncusError, match="exceeded 10 bytes"):
        incus.exec_capped_bytes(
            "c", ["sh", "-c", f"echo $$ > {pidfile}; exec yes"], max_bytes=10, timeout=5
        )
    with pytest.raises(ProcessLookupError):
        os.kill(int(pidfile.read_text()), 0)


def test_exec_capped_returns_stdout_within_the_cap(tmp_path):
    incus = _fake_incus(tmp_path)

    assert incus.exec_capped("c", ["sh", "-c", "printf abc"], max_bytes=3) == "abc"


def test_exec_capped_kills_a_command_past_the_cap(tmp_path):
    """The host never buffers more than the cap: an endless writer is cut off."""
    incus = _fake_incus(tmp_path)
    pidfile = tmp_path / "pid"
    started = time.monotonic()

    with pytest.raises(IncusError, match="exceeded 1000 bytes"):
        incus.exec_capped(
            "c", ["sh", "-c", f"echo $$ > {pidfile}; exec yes"], max_bytes=1000, timeout=30
        )

    assert time.monotonic() - started < 10
    with pytest.raises(ProcessLookupError):
        os.kill(int(pidfile.read_text()), 0)


def test_exec_capped_times_out(tmp_path):
    incus = _fake_incus(tmp_path)

    with pytest.raises(IncusTimeoutError):
        incus.exec_capped(  # timing-policy: fixed timeout under test
            "c", ["sh", "-c", "exec sleep 30"], max_bytes=10, timeout=1
        )


def test_exec_capped_raises_on_a_failing_command(tmp_path):
    incus = _fake_incus(tmp_path)

    with pytest.raises(IncusError, match=r"exit 3.*boom"):
        incus.exec_capped("c", ["sh", "-c", "echo boom >&2; exit 3"], max_bytes=10)


def test_exec_capped_reports_a_missing_binary_as_incus_error(tmp_path):
    incus = Incus(binary=str(tmp_path / "no-such-incus"))

    with pytest.raises(IncusError, match="no-such-incus"):
        incus.exec_capped("c", ["true"], max_bytes=10)


def test_exec_capped_runs_nothing_in_dry_run():
    assert Incus(dry_run=True).exec_capped("c", ["true"], max_bytes=1) == ""


def test_storage_volume_exists_matches_custom_volumes_only(incus, mocker):
    run = _mock_run(
        mocker,
        stdout=json.dumps(
            [
                {"name": "jailbee-litellm-state", "type": "custom"},
                {"name": "other", "type": "container"},
            ]
        ),
    )
    assert incus.storage_volume_exists("default", "jailbee-litellm-state")
    assert not incus.storage_volume_exists("default", "other")
    assert run.call_args.args[0] == [
        "incus",
        "storage",
        "volume",
        "list",
        "default",
        "--format",
        "json",
    ]


def test_storage_volume_create_and_delete(incus, mocker):
    run = _mock_run(mocker)
    incus.storage_volume_create("default", "jailbee-litellm-state")
    assert run.call_args.args[0] == [
        "incus",
        "storage",
        "volume",
        "create",
        "default",
        "jailbee-litellm-state",
    ]
    incus.storage_volume_delete("default", "jailbee-litellm-state")
    assert run.call_args.args[0] == [
        "incus",
        "storage",
        "volume",
        "delete",
        "default",
        "jailbee-litellm-state",
    ]


def _mock_run_bytes(mocker, stdout: bytes = b"", stderr: bytes = b"", returncode: int = 0):
    return mocker.patch(
        "jailbee.incus.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=[], returncode=returncode, stdout=stdout, stderr=stderr
        ),
    )


def test_exec_bytes_returns_raw_bytes_and_the_exit_status(incus, mocker):
    payload = b"\x00\xff\xfe\r\n\x00"
    run = _mock_run_bytes(mocker, stdout=payload, returncode=4)

    result = incus.exec_bytes("feat-foo", ["sh", "-c", "x"], uid=1000, gid=1000, timeout=30)

    assert (result.returncode, result.stdout, result.stderr) == (4, payload, b"")
    assert run.call_args.args[0] == [
        "incus",
        "exec",
        "feat-foo",
        "--user",
        "1000",
        "--group",
        "1000",
        "--",
        "sh",
        "-c",
        "x",
    ]
    assert run.call_args.kwargs["capture_output"] is True
    assert "text" not in run.call_args.kwargs  # bytes, never decoded
    assert run.call_args.kwargs["timeout"] == 30


def test_exec_bytes_feeds_stdin_through_a_private_pipe(incus, mocker):
    run = _mock_run_bytes(mocker)

    incus.exec_bytes("c", ["dd"], input_bytes=b"\x00data\xff")

    assert run.call_args.kwargs["input"] == b"\x00data\xff"
    assert "stdin" not in run.call_args.kwargs
    assert b"data" not in b" ".join(a.encode() for a in run.call_args.args[0])


def test_exec_bytes_accepts_a_binary_stdin_file(incus, mocker, tmp_path):
    run = _mock_run_bytes(mocker)
    path = tmp_path / "upload"
    path.write_bytes(b"\x00data\xff")
    with path.open("rb") as source:
        incus.exec_bytes("c", ["dd"], input_file=source)
        assert run.call_args.kwargs["stdin"] is source
        assert source.read() == b"\x00data\xff"
    assert "input" not in run.call_args.kwargs


def test_exec_bytes_without_input_uses_devnull(incus, mocker):
    run = _mock_run_bytes(mocker)

    incus.exec_bytes("c", ["true"])

    assert run.call_args.kwargs["stdin"] == subprocess.DEVNULL


def test_exec_bytes_refuses_output_over_the_cap(incus, mocker):
    _mock_run_bytes(mocker, stdout=b"x" * 11)

    with pytest.raises(IncusError, match="exceeded 10 bytes"):
        incus.exec_bytes("c", ["cat"], max_bytes=10)


def test_exec_bytes_timeout_is_an_incus_timeout_error(incus, mocker):
    from jailbee.incus import IncusTimeoutError

    mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd=["incus"], timeout=5),
    )

    with pytest.raises(IncusTimeoutError):
        incus.exec_bytes("c", ["sleep", "9"], timeout=5)


def test_exec_bytes_dry_run_runs_nothing(mocker):
    run = mocker.patch("jailbee.incus.subprocess.run")

    result = Incus(dry_run=True).exec_bytes("c", ["true"])

    assert (result.returncode, result.stdout, result.stderr) == (0, b"", b"")
    run.assert_not_called()


def test_exec_stream_uses_owner_and_binary_pipes_and_reaps_on_timeout(incus, mocker):
    async def stream():
        stdin = mocker.Mock()
        stdout = mocker.Mock(read=mocker.AsyncMock(return_value=b""))
        process = mocker.Mock(stdin=stdin, stdout=stdout, returncode=None)
        process.wait = mocker.AsyncMock(side_effect=[TimeoutError(), 0])
        launch = mocker.patch("jailbee.incus.asyncio.create_subprocess_exec", return_value=process)

        async with incus.exec_stream("branch", ["worker"], uid=1000, gid=1001) as pipes:
            assert pipes == (stdin, stdout)
            process.kill.assert_not_called()

        launch.assert_awaited_once_with(
            "incus",
            "exec",
            "branch",
            "--user",
            "1000",
            "--group",
            "1001",
            "--",
            "worker",
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        stdin.close.assert_called_once()
        process.kill.assert_called_once()
        assert process.wait.await_count == 2

    asyncio.run(stream())


def _fake_proc(root, pid, exe, environ):
    d = root / str(pid)
    d.mkdir(parents=True)
    os.symlink(exe, d / "exe")
    (d / "environ").write_bytes(b"\0".join(e.encode() for e in environ) + b"\0")


def _run_script(lock_glob, proc, exe_names="chrome"):
    # The real script, run locally: this tests its logic, not just its text.
    return subprocess.run(
        ["sh", "-c", RUNNING_INSTANCE_SCRIPT, "sh", lock_glob, str(proc), exe_names],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def test_script_reports_a_live_chrome_and_its_display(tmp_path):
    proc = tmp_path / "proc"
    _fake_proc(
        proc,
        4242,
        "/opt/google/chrome/chrome",
        ["HOME=/home/dev", "WAYLAND_DISPLAY=wayland-1", "DISPLAY=:0"],
    )
    profile = tmp_path / "google-chrome"
    profile.mkdir()
    os.symlink("c1-4242", profile / "SingletonLock")
    out = _run_script(str(profile / "SingletonLock"), proc)
    assert parse_running_instance(out) == RunningInstance(4242, "wayland-1", ":0")


def test_script_finds_a_browser_whose_binary_was_updated_in_place(tmp_path):
    # After an in-place update the kernel reports the replaced file as
    # "<path> (deleted)"; the live browser must still be found.
    proc = tmp_path / "proc"
    _fake_proc(proc, 4242, "/opt/google/chrome/chrome (deleted)", ["WAYLAND_DISPLAY=wayland-1"])
    profile = tmp_path / "google-chrome"
    profile.mkdir()
    os.symlink("c1-4242", profile / "SingletonLock")
    out = _run_script(str(profile / "SingletonLock"), proc)
    assert parse_running_instance(out) == RunningInstance(4242, "wayland-1", None)


def test_script_ignores_a_reused_pid_of_another_program(tmp_path):
    # The stale lock of a crashed Chrome names a PID that a container restart
    # handed to bash. Reporting it would SIGTERM bash.
    proc = tmp_path / "proc"
    _fake_proc(proc, 4242, "/usr/bin/bash", ["WAYLAND_DISPLAY=wayland-1"])
    profile = tmp_path / "google-chrome"
    profile.mkdir()
    os.symlink("c1-4242", profile / "SingletonLock")
    assert parse_running_instance(_run_script(str(profile / "SingletonLock"), proc)) is None


def test_script_ignores_a_dead_pid(tmp_path):
    proc = tmp_path / "proc"
    proc.mkdir()
    profile = tmp_path / "google-chrome"
    profile.mkdir()
    os.symlink("c1-4242", profile / "SingletonLock")
    assert parse_running_instance(_run_script(str(profile / "SingletonLock"), proc)) is None


def test_script_with_no_lock_reports_nothing(tmp_path):
    proc = tmp_path / "proc"
    proc.mkdir()
    out = _run_script(str(tmp_path / "google-chrome" / "SingletonLock"), proc)
    assert parse_running_instance(out) is None


def test_script_finds_the_live_firefox_profile_past_a_stale_one(tmp_path):
    # Firefox's glob matches every profile dir; the first one's lock is stale,
    # the second's is live.
    proc = tmp_path / "proc"
    _fake_proc(proc, 77, "/opt/firefox/firefox", ["WAYLAND_DISPLAY=/run/jailbee-display/wayland-0"])
    root = tmp_path / "firefox"
    (root / "a.default").mkdir(parents=True)
    (root / "b.work").mkdir()
    os.symlink("10.0.0.5:+9999", root / "a.default" / "lock")
    os.symlink("10.0.0.5:+77", root / "b.work" / "lock")
    out = _run_script(str(root / "*" / "lock"), proc, "firefox firefox-bin")
    assert parse_running_instance(out) == RunningInstance(
        77, "/run/jailbee-display/wayland-0", None
    )


def test_script_skips_an_unreadable_environ(tmp_path):
    proc = tmp_path / "proc"
    _fake_proc(proc, 4242, "/opt/google/chrome/chrome", ["WAYLAND_DISPLAY=wayland-1"])
    (proc / "4242" / "environ").chmod(0)
    profile = tmp_path / "google-chrome"
    profile.mkdir()
    os.symlink("c1-4242", profile / "SingletonLock")
    if os.access(proc / "4242" / "environ", os.R_OK):
        pytest.skip("running as root: chmod 0 does not deny reads")
    assert parse_running_instance(_run_script(str(profile / "SingletonLock"), proc)) is None


def test_parse_running_instance_without_display_vars():
    assert parse_running_instance("pid=12\n") == RunningInstance(12, None, None)


def test_parse_running_instance_rejects_garbage():
    assert parse_running_instance("") is None
    assert parse_running_instance("pid=abc\n") is None


def test_running_instance_execs_the_script_as_the_user(incus, mocker):
    run = _mock_run(mocker, stdout="pid=5\nWAYLAND_DISPLAY=wayland-0\n")
    got = incus.running_instance(
        "c1", "/home/dev/.config/google-chrome/SingletonLock", ["chrome"], uid=1000, gid=1000
    )
    assert got == RunningInstance(5, "wayland-0", None)
    argv = run.call_args[0][0]
    assert argv[argv.index("--user") + 1] == "1000"
    tail = argv[argv.index("--") + 1 :]
    assert tail == [
        "sh",
        "-c",
        RUNNING_INSTANCE_SCRIPT,
        "sh",
        "/home/dev/.config/google-chrome/SingletonLock",
        "/proc",
        "chrome",
    ]


@pytest.mark.parametrize("stderr", ["Error: daemon unavailable", _ETAG_ERROR])
def test_config_unset_checked_propagates_real_failures(incus, mocker, stderr):
    mocker.patch("jailbee.incus.time.sleep")
    run = mocker.patch("jailbee.incus.subprocess.run", return_value=_cp(1, stderr))
    with pytest.raises(IncusError):
        incus.config_unset_checked("c", "user.jailbee.mount_until.aws")
    assert run.call_count == (incus._ETAG_RETRIES if "ETag" in stderr else 1)


def test_config_unset_checked_retries_then_tolerates_absence(incus, mocker):
    mocker.patch("jailbee.incus.time.sleep")
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        side_effect=[_cp(1, _ETAG_ERROR), _cp(1, "Error: Config option not found")],
    )
    incus.config_unset_checked("c", "user.jailbee.mount_until.aws")
    assert run.call_count == 2


def test_config_unset_checked_tolerates_incus_6_absence_message(incus, mocker):
    """Incus 6.x reports an absent key as "Can't unset key …, it's not currently set"."""
    mocker.patch(
        "jailbee.incus.subprocess.run",
        return_value=_cp(
            1,
            "Error: Can't unset key 'user.jailbee.mount_until.aws', it's not currently set",
        ),
    )
    incus.config_unset_checked("c", "user.jailbee.mount_until.aws")


def test_storage_pool_resources_runs_query(incus, mocker):
    payload = {"space": {"used": 10, "total": 100}}
    run = _mock_run(mocker, stdout=json.dumps(payload))
    assert incus.storage_pool_resources("fast") == payload
    assert run.call_args.args[0][-2:] == ["query", "/1.0/storage-pools/fast/resources"]


def test_storage_pool_resources_bounds_live_queries(incus, mocker):
    run = _mock_run(mocker, stdout='{"space": {"used": 10, "total": 100}}')
    incus.storage_pool_resources("work", timeout=10)
    assert run.call_args.kwargs["timeout"] == 10


def test_with_exec_timeout_bounds_exec_calls_without_their_own_timeout(incus, mocker):
    run = _mock_run(mocker, stdout="x")
    bounded = incus.with_exec_timeout(60)

    bounded.exec("c", ["true"])
    assert run.call_args.kwargs["timeout"] == 60
    bounded.exec("c", ["true"], timeout=5)
    assert run.call_args.kwargs["timeout"] == 5
    # The original wrapper is untouched.
    incus.exec("c", ["true"])
    assert run.call_args.kwargs["timeout"] is None
    assert bounded.binary == incus.binary


def test_deadline_bounds_lifecycle_and_preserves_original(incus, mocker):
    clock = mocker.patch("jailbee.incus.time.monotonic", return_value=100.0)
    run = _mock_run(mocker)
    bounded = incus.with_deadline(110.5)
    bounded.copy("src", "dst")
    assert run.call_args.kwargs["timeout"] == 10.5
    clock.return_value = 108.0
    bounded.start("dst")
    assert run.call_args.kwargs["timeout"] == 2.5
    bounded.publish("dst", "image")
    assert run.call_args.kwargs["timeout"] == 2.5
    incus.start("dst")
    assert run.call_args.kwargs["timeout"] is None


def test_deadline_composes_with_exec_timeout_and_nested_deadlines(incus, mocker):
    mocker.patch("jailbee.incus.time.monotonic", return_value=100.0)
    run = _mock_run(mocker)
    bounded = incus.with_exec_timeout(8).with_deadline(105).with_deadline(120)
    bounded.exec("c", ["true"])
    assert run.call_args.kwargs["timeout"] == 5
    bounded.exec(  # timing-policy: fixed timeout under test
        "c", ["true"], timeout=2
    )
    assert run.call_args.kwargs["timeout"] == 2
    bounded.start("c")
    assert run.call_args.kwargs["timeout"] == 5


def test_expired_deadline_prevents_run_and_binary_exec(incus, mocker):
    mocker.patch("jailbee.incus.time.monotonic", return_value=100.0)
    run = _mock_run(mocker)
    bounded = incus.with_deadline(100.0)
    with pytest.raises(IncusTimeoutError):
        bounded.start("c")
    with pytest.raises(IncusTimeoutError):
        bounded.exec_bytes("c", ["true"])
    run.assert_not_called()


def test_exec_bytes_deadline_caps_explicit_timeout(incus, mocker):
    mocker.patch("jailbee.incus.time.monotonic", return_value=100.0)
    run = _mock_run_bytes(mocker)
    incus.with_deadline(103.5).exec_bytes("c", ["true"], timeout=10)
    assert run.call_args.kwargs["timeout"] == 3.5


def test_exec_pipe_deadline_and_expiry_between_spawns(incus, mocker):
    source, destination, popen = _pipe_processes(mocker)
    clock = mocker.patch("jailbee.incus.time.monotonic", return_value=100.0)
    incus.with_deadline(105).exec_pipe("src", ["save"], "dst", ["load"])
    destination.communicate.assert_called_once_with(timeout=5)
    popen.reset_mock()
    source.poll.return_value = None
    popen.side_effect = lambda *args, **kwargs: setattr(clock, "return_value", 105.0) or source
    with pytest.raises(IncusTimeoutError):
        incus.with_deadline(105).exec_pipe("src", ["save"], "dst", ["load"])
    assert popen.call_count == 1
    source.kill.assert_called_once()


def test_exec_capped_expired_deadline_does_not_spawn(incus, mocker):
    mocker.patch("jailbee.incus.time.monotonic", return_value=100.0)
    popen = mocker.patch("jailbee.incus.subprocess.Popen")
    with pytest.raises(IncusTimeoutError):
        incus.with_deadline(100).exec_capped("c", ["true"], max_bytes=10)
    popen.assert_not_called()


def test_config_get_checked_distinguishes_missing_and_failure(incus, mocker):
    run = _mock_run(mocker, stdout="\n")
    assert incus.config_get_checked("c", "user.test") is None
    run.return_value = subprocess.CompletedProcess(
        args=[], returncode=1, stdout="", stderr="failed"
    )
    with pytest.raises(IncusError):
        incus.config_get_checked("c", "user.test")


def test_exec_interactive_inherits_all_standard_streams(incus, mocker):
    run = mocker.patch(
        "jailbee.incus.subprocess.run",
        return_value=subprocess.CompletedProcess(args=[], returncode=0),
    )
    incus.exec_interactive("feat-foo", ["jailbee", "service", "logs", "web"])
    kwargs = run.call_args.kwargs
    assert all(kwargs.get(stream) is None for stream in ("stdin", "stdout", "stderr"))
    assert not kwargs.get("capture_output", False)


def _pipe_processes(mocker, src_code=0, dst_code=0):
    source = mocker.Mock(returncode=src_code)
    source.stdout = mocker.Mock()
    source.wait.return_value = src_code
    source.poll.return_value = src_code
    destination = mocker.Mock(returncode=dst_code)
    destination.stdout = mocker.Mock()
    destination.communicate.return_value = (b"loaded\n", None)
    destination.wait.return_value = dst_code
    destination.poll.return_value = dst_code
    # Replace the module reference, not subprocess.Popen process-wide.
    subprocess_mock = SimpleNamespace(
        Popen=mocker.Mock(),
        PIPE=subprocess.PIPE,
        DEVNULL=subprocess.DEVNULL,
        TimeoutExpired=subprocess.TimeoutExpired,
    )
    mocker.patch("jailbee.incus.subprocess", subprocess_mock)
    subprocess_mock.Popen.side_effect = [source, destination]
    return source, destination, subprocess_mock.Popen


def test_exec_pipe_connects_source_stdout_to_destination_stdin(incus, mocker):
    source, destination, popen = _pipe_processes(mocker)
    assert incus.exec_pipe("src", ["save"], "dst", ["load"]) == "loaded\n"
    first, second = popen.call_args_list
    assert first.args[0] == ["incus", "exec", "src", "--", "save"]
    assert first.kwargs["stdin"] == subprocess.DEVNULL
    assert first.kwargs["stdout"] == subprocess.PIPE
    assert second.args[0] == ["incus", "exec", "dst", "--", "load"]
    assert second.kwargs["stdin"] is source.stdout
    assert first.kwargs["stderr"] is not second.kwargs["stderr"]
    assert first.kwargs["stderr"].closed and second.kwargs["stderr"].closed
    source.stdout.close.assert_called()
    destination.communicate.assert_called_once()


@pytest.mark.parametrize("side", ["source", "destination"])
def test_exec_pipe_reports_failure_and_stderr(incus, mocker, side):
    _source, destination, popen = _pipe_processes(
        mocker, int(side == "source"), int(side == "destination")
    )

    def write_stderr(*args, **kwargs):
        popen.call_args_list[0 if side == "source" else 1].kwargs["stderr"].write(b"bad \xff")
        return b"loaded", None

    destination.communicate.side_effect = write_stderr
    with pytest.raises(IncusError, match=side + ".*bad") as exc:
        incus.exec_pipe("src", ["save"], "dst", ["load"])
    assert "\ufffd" in str(exc.value)


def test_exec_pipe_timeout_kills_and_reaps_both(incus, mocker):
    source, destination, _ = _pipe_processes(mocker)
    source.poll.return_value = destination.poll.return_value = None
    destination.communicate.side_effect = subprocess.TimeoutExpired("load", 5)
    with pytest.raises(IncusTimeoutError):
        incus.exec_pipe("src", ["save"], "dst", ["load"], timeout=5)
    for proc in (source, destination):
        proc.kill.assert_called_once()
        proc.wait.assert_called()


def test_exec_pipe_deadline_timeout_has_useful_message_without_none(incus, mocker):
    _source, destination, _ = _pipe_processes(mocker)
    destination.communicate.side_effect = subprocess.TimeoutExpired("load", 5)
    mocker.patch("jailbee.incus.time.monotonic", return_value=100.0)

    with pytest.raises(IncusTimeoutError) as exc:
        incus.with_deadline(110).exec_pipe("src", ["save"], "dst", ["load"])

    assert "deadline" in str(exc.value)
    assert "Nones" not in str(exc.value)


def test_exec_pipe_uses_one_deadline(incus, mocker):
    source, destination, _ = _pipe_processes(mocker)
    mocker.patch("jailbee.incus.time.monotonic", side_effect=[100, 102, 108])
    incus.exec_pipe("src", ["save"], "dst", ["load"], timeout=10)
    destination.communicate.assert_called_once_with(timeout=8)
    assert source.wait.call_args_list[0].kwargs["timeout"] == 2


@pytest.mark.parametrize("error", [FileNotFoundError(), KeyboardInterrupt()])
def test_exec_pipe_start_failure_reaps_source(incus, mocker, error):
    source, _, popen = _pipe_processes(mocker)
    source.poll.return_value = None
    popen.side_effect = [source, error]
    with pytest.raises(IncusError if isinstance(error, FileNotFoundError) else KeyboardInterrupt):
        incus.exec_pipe("src", ["save"], "dst", ["load"])
    source.kill.assert_called_once()
    source.wait.assert_called_once()
    source.stdout.close.assert_called_once()


def test_exec_pipe_interrupt_reaps_both(incus, mocker):
    source, destination, _ = _pipe_processes(mocker)
    source.poll.return_value = destination.poll.return_value = None
    destination.communicate.side_effect = KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        incus.exec_pipe("src", ["save"], "dst", ["load"])
    for proc in (source, destination):
        proc.kill.assert_called_once()
        proc.wait.assert_called()


def test_exec_pipe_dry_run_runs_nothing(mocker):
    subprocess_mock = SimpleNamespace(
        Popen=mocker.Mock(),
        PIPE=subprocess.PIPE,
        DEVNULL=subprocess.DEVNULL,
        TimeoutExpired=subprocess.TimeoutExpired,
    )
    mocker.patch("jailbee.incus.subprocess", subprocess_mock)
    assert Incus(dry_run=True).exec_pipe("src", ["save"], "dst", ["load"]) == ""
    subprocess_mock.Popen.assert_not_called()


def test_exec_pipe_guard_checks_both_instances(incus, mocker):
    incus.guard_instance("dst", "expected")
    mocker.patch.object(incus, "config_get_checked", return_value="changed")
    subprocess_mock = SimpleNamespace(
        Popen=mocker.Mock(),
        PIPE=subprocess.PIPE,
        DEVNULL=subprocess.DEVNULL,
        TimeoutExpired=subprocess.TimeoutExpired,
    )
    mocker.patch("jailbee.incus.subprocess", subprocess_mock)
    with pytest.raises(IncusError, match="identity changed"):
        incus.exec_pipe("src", ["save"], "dst", ["load"])
    subprocess_mock.Popen.assert_not_called()


# ---- instance_snapshot (issue #106) -------------------------------------------


def _list_counting_run(mocker, payload: list[dict]) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        calls.append(cmd[1:])
        stdout = json.dumps(payload) if cmd[1] == "list" else ""
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=stdout, stderr="")

    mocker.patch("jailbee.incus.subprocess.run", side_effect=fake_run)
    return calls


def _list_calls(calls: list[list[str]]) -> int:
    return sum(1 for c in calls if c[0] == "list")


def test_list_containers_lists_every_time_without_a_snapshot(incus, mocker):
    calls = _list_counting_run(mocker, [{"name": "a"}])
    incus.list_containers()
    incus.list_containers()
    assert _list_calls(calls) == 2


def test_instance_snapshot_reuses_one_listing(incus, mocker):
    calls = _list_counting_run(mocker, [{"name": "a"}])
    with incus.instance_snapshot():
        assert incus.list_containers() == [{"name": "a"}]
        assert incus.exists("a")
        incus.list_containers(timeout=5)
    assert _list_calls(calls) == 1


def test_instance_snapshot_ends_with_the_block(incus, mocker):
    calls = _list_counting_run(mocker, [{"name": "a"}])
    with incus.instance_snapshot():
        incus.list_containers()
    incus.list_containers()
    assert _list_calls(calls) == 2


def test_instance_snapshot_hands_out_copies(incus, mocker):
    _list_counting_run(mocker, [{"name": "a", "config": {}}])
    with incus.instance_snapshot():
        incus.list_containers()[0]["config"]["k"] = "v"
        assert incus.list_containers() == [{"name": "a", "config": {}}]


def test_instance_snapshot_keys_on_fast_and_all_projects(incus, mocker):
    calls = _list_counting_run(mocker, [])
    with incus.instance_snapshot():
        incus.list_containers()
        incus.list_containers(fast=True)
        incus.list_containers(all_projects=True)
        incus.list_containers(fast=True)
    assert _list_calls(calls) == 3


@pytest.mark.parametrize(
    "args",
    [
        ["config", "get", "a", "k"],
        ["config", "show", "a"],
        ["config", "device", "get", "a", "eth0", "network"],
        ["exec", "a", "--", "true"],
        ["file", "push", "/x", "a/x"],
        ["info", "a"],
        ["network", "acl", "edit", "acl-x"],
        ["network", "get", "incusbr0", "ipv4.address"],
        ["profile", "show", "p"],
        ["query", "/1.0/instances/a"],
    ],
)
def test_instance_snapshot_survives_commands_that_leave_instances_alone(incus, mocker, args):
    calls = _list_counting_run(mocker, [])
    with incus.instance_snapshot():
        incus.list_containers()
        incus._run(args)
        incus.list_containers()
    assert _list_calls(calls) == 1


@pytest.mark.parametrize(
    "args",
    [
        ["config", "set", "a", "k", "v"],
        ["config", "unset", "a", "k"],
        ["config", "device", "add", "a", "d", "disk"],
        ["config", "device", "set", "a", "eth0", "network", "n"],
        ["start", "a"],
        ["stop", "a"],
        ["delete", "a"],
        ["profile", "edit", "p"],
        ["profile", "set", "p", "k", "v"],
        ["network", "set", "incusbr0", "k", "v"],
        ["query", "-X", "PATCH", "/1.0/instances/a"],
        ["query", "--request=PUT", "/1.0/instances/a"],
        ["snapshot", "create", "a"],
    ],
)
def test_instance_snapshot_drops_on_commands_that_may_change_instances(incus, mocker, args):
    calls = _list_counting_run(mocker, [])
    with incus.instance_snapshot():
        incus.list_containers()
        incus._run(args)
        incus.list_containers()
        incus.list_containers()
    assert _list_calls(calls) == 2


def test_nested_instance_snapshot_keeps_the_outer_one(incus, mocker):
    calls = _list_counting_run(mocker, [])
    with incus.instance_snapshot():
        incus.list_containers()
        with incus.instance_snapshot():
            incus.list_containers()
        incus.list_containers()
    assert _list_calls(calls) == 1
