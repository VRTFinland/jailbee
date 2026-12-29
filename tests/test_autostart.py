"""Tests for autostart step iteration."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from jailbee.autostart import (
    AutostartStepError,
    AutostartTrigger,
    has_graphical_session,
    run_autostart,
)
from jailbee.config import Autostart, AutostartStage, AutostartStep, Config
from jailbee.tmux import TmuxStepError

SETTINGS = (
    "$(test ! -f /etc/claude-code/managed-settings.d/50-jailbee.json "
    "|| printf '%s\\n' --settings /etc/claude-code/managed-settings.d/50-jailbee.json)"
)


def _cfg(steps_on_create=None, steps_on_start=None, **autostart_kwargs):
    """Construct a Config with autostart steps for testing."""
    auto = Autostart(
        on_create=steps_on_create or [],
        on_start=steps_on_start or [],
        **autostart_kwargs,
    )
    cfg = Config(autostart=auto)
    object.__setattr__(cfg, "repo_root", Path("/tmp"))
    object.__setattr__(cfg, "default_branch", "main")
    object.__setattr__(cfg, "container_prefix", "test")
    object.__setattr__(cfg, "shared_dir", Path("/tmp/shared"))
    return cfg


def _patch_tmux(mocker):
    """Patch tmux.ensure_session + tmux.run_step. Returns (ensure, run_step)."""
    ensure = mocker.patch("jailbee.autostart.tmux.ensure_session")
    run_step = mocker.patch("jailbee.autostart.tmux.run_step")
    return ensure, run_step


def test_no_steps_no_exec(mocker):
    ensure, run_step = _patch_tmux(mocker)
    cfg = _cfg()
    incus = MagicMock()
    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/home/dev/repo")
    ensure.assert_not_called()
    run_step.assert_not_called()


def test_run_autostart_calls_ensure_session_when_steps_exist(mocker):
    """ensure_session is called once before steps run."""
    ensure, _ = _patch_tmux(mocker)
    step = AutostartStep(name="s", run="echo hi")
    cfg = _cfg(steps_on_create=[step])
    incus = MagicMock()
    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")
    ensure.assert_called_once_with(incus, "c1", start_dir="/r")


def test_single_step_runs_with_repo_dir_env(mocker):
    _, run_step = _patch_tmux(mocker)
    step = AutostartStep(name="echo", run="echo hello")
    cfg = _cfg(steps_on_create=[step])
    incus = MagicMock()
    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/home/dev/repo")

    run_step.assert_called_once()
    kwargs = run_step.call_args.kwargs
    assert kwargs["command"] == "echo hello"
    assert kwargs["cwd"] == "/home/dev/repo"
    assert kwargs["env"]["REPO_DIR"] == "/home/dev/repo"
    assert kwargs["background"] is False


def test_step_env_overrides_global_env(mocker):
    _, run_step = _patch_tmux(mocker)
    step = AutostartStep(name="x", run="env", env={"FOO": "step", "BAR": "step"})
    cfg = _cfg(steps_on_create=[step], env={"FOO": "global", "GLOBAL_ONLY": "yes"})
    incus = MagicMock()
    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")
    env = run_step.call_args.kwargs["env"]
    assert env["FOO"] == "step"
    assert env["BAR"] == "step"
    assert env["GLOBAL_ONLY"] == "yes"


def test_step_working_dir_appended_to_repo_dir(mocker):
    _, run_step = _patch_tmux(mocker)
    step = AutostartStep(name="x", run="pwd", working_dir="frontend")
    cfg = _cfg(steps_on_create=[step])
    incus = MagicMock()
    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/home/dev/repo")
    assert run_step.call_args.kwargs["cwd"] == "/home/dev/repo/frontend"


def test_step_timeout_passed_through(mocker):
    _, run_step = _patch_tmux(mocker)
    step = AutostartStep(name="x", run="sleep 9999", timeout=5)
    cfg = _cfg(steps_on_create=[step])
    incus = MagicMock()
    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")
    assert run_step.call_args.kwargs["timeout"] == 5


def test_step_default_timeout_is_step_timeout(mocker):
    _, run_step = _patch_tmux(mocker)
    step = AutostartStep(name="x", run="echo")
    cfg = _cfg(steps_on_create=[step], step_timeout=600)
    incus = MagicMock()
    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")
    assert run_step.call_args.kwargs["timeout"] == 600


def test_failing_step_aborts_remaining(mocker):
    _, run_step = _patch_tmux(mocker)
    run_step.side_effect = RuntimeError("step failed")
    step1 = AutostartStep(name="bad", run="false")
    step2 = AutostartStep(name="never", run="echo never")
    cfg = _cfg(steps_on_create=[step1, step2])
    incus = MagicMock()

    with pytest.raises(RuntimeError):
        run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")
    # Only first step attempted
    assert run_step.call_count == 1


def test_continue_on_error_lets_next_step_run(mocker):
    _, run_step = _patch_tmux(mocker)
    calls = {"n": 0}

    def _run_step(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("first failed")
        return None

    run_step.side_effect = _run_step

    step1 = AutostartStep(name="bad", run="false", continue_on_error=True)
    step2 = AutostartStep(name="ok", run="echo ok")
    cfg = _cfg(steps_on_create=[step1, step2])
    incus = MagicMock()

    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")
    assert run_step.call_count == 2


def test_background_step_runs_in_tmux_window(mocker):
    """Background step delegates to tmux.run_step with background=True."""
    _, run_step = _patch_tmux(mocker)
    step = AutostartStep(name="bg", run="pnpm dev", background=True)
    cfg = _cfg(steps_on_create=[step])
    incus = MagicMock()
    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")

    run_step.assert_called_once()
    kwargs = run_step.call_args.kwargs
    assert kwargs["name"] == "bg"
    assert kwargs["command"] == "pnpm dev"
    assert kwargs["background"] is True
    assert kwargs["cwd"] == "/r"


def test_step_with_mounts_added_then_removed(tmp_path, mocker):
    from jailbee.config import OptionalMount

    _, run_step = _patch_tmux(mocker)
    mocker.patch("jailbee.autostart.is_attached", return_value=False)
    (tmp_path / "aws").mkdir()
    step = AutostartStep(name="pull", run="docker pull x")
    stage = AutostartStage(stage="s", mounts=["aws"], steps=[step])
    cfg = _cfg(steps_on_create=[stage])
    cfg = cfg.model_copy(
        update={
            "optional_mounts": {
                "aws": OptionalMount(
                    host=tmp_path / "aws",
                    container="/home/user/.aws",
                    readonly=True,
                ),
            },
        }
    )
    incus = MagicMock()

    # Track ordering of mount add/remove relative to run_step
    call_order: list[str] = []
    incus.config_device_add.side_effect = lambda *a, **kw: call_order.append("add")
    incus.config_device_remove.side_effect = lambda *a, **kw: call_order.append("remove")
    run_step.side_effect = lambda *a, **kw: call_order.append("step")

    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")
    assert call_order == ["add", "step", "remove"]


def test_mount_removed_even_if_step_fails(tmp_path, mocker):
    from jailbee.config import OptionalMount

    _, run_step = _patch_tmux(mocker)
    mocker.patch("jailbee.autostart.is_attached", return_value=False)
    run_step.side_effect = RuntimeError("step failed")
    (tmp_path / "aws").mkdir()
    step = AutostartStep(name="pull", run="false")
    stage = AutostartStage(stage="s", mounts=["aws"], steps=[step])
    cfg = _cfg(steps_on_create=[stage])
    cfg = cfg.model_copy(
        update={
            "optional_mounts": {
                "aws": OptionalMount(
                    host=tmp_path / "aws",
                    container="/home/user/.aws",
                    readonly=True,
                ),
            },
        }
    )
    incus = MagicMock()

    with pytest.raises(RuntimeError):
        run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")
    methods = [c[0] for c in incus.method_calls]
    assert "config_device_remove" in methods


def test_stage_with_network_swaps_and_restores(mocker):
    _patch_tmux(mocker)
    step = AutostartStep(name="pull", run="docker pull foo")
    stage = AutostartStage(stage="s", network="loose", steps=[step])
    cfg = _cfg(steps_on_create=[stage])
    incus = MagicMock()

    sw = mocker.patch("jailbee.lifecycle.switch_network")
    mocker.patch(
        "jailbee.lifecycle.current_network_mode",
        return_value="strict",
    )

    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")

    # Two swap calls: pre-step (strict→loose) and post-step (loose→strict)
    assert sw.call_count == 2
    first_target = sw.call_args_list[0].args[3]
    second_target = sw.call_args_list[1].args[3]
    assert first_target == "loose"
    assert second_target == "strict"


def test_stage_network_swap_forwards_mirror_endpoint(mocker):
    """The strict-mode `jailbee-registry-mirror.incus` pin must survive a
    `strict → loose → strict` round-trip — `run_autostart` forwards the
    caller-supplied `mirror_endpoint` to both `switch_network` calls so
    the restore step re-pins the mirror IP in /etc/hosts (the autostart
    edge of that fix)."""
    _patch_tmux(mocker)
    step = AutostartStep(name="pull", run="docker pull foo")
    stage = AutostartStage(stage="s", network="loose", steps=[step])
    cfg = _cfg(steps_on_create=[stage])
    incus = MagicMock()

    sw = mocker.patch("jailbee.lifecycle.switch_network")
    mocker.patch(
        "jailbee.lifecycle.current_network_mode",
        return_value="strict",
    )

    run_autostart(
        cfg,
        incus,
        "c1",
        AutostartTrigger.ON_CREATE,
        repo_dir="/r",
        mirror_endpoint=("10.42.0.7", 3128),
    )

    assert sw.call_count == 2
    assert sw.call_args_list[0].kwargs.get("mirror_endpoint") == ("10.42.0.7", 3128)
    assert sw.call_args_list[1].kwargs.get("mirror_endpoint") == ("10.42.0.7", 3128)


def test_stage_no_network_swap_when_already_in_target(mocker):
    _patch_tmux(mocker)
    step = AutostartStep(name="pull", run="docker pull foo")
    stage = AutostartStage(stage="s", network="loose", steps=[step])
    cfg = _cfg(steps_on_create=[stage])
    incus = MagicMock()

    sw = mocker.patch("jailbee.lifecycle.switch_network")
    mocker.patch(
        "jailbee.lifecycle.current_network_mode",
        return_value="loose",
    )

    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")

    assert sw.call_count == 0


def test_stage_network_restored_even_if_step_fails(mocker):
    _, run_step = _patch_tmux(mocker)
    run_step.side_effect = RuntimeError("step failed")
    step = AutostartStep(name="pull", run="docker pull foo")
    stage = AutostartStage(stage="s", network="loose", steps=[step])
    cfg = _cfg(steps_on_create=[stage])
    incus = MagicMock()

    sw = mocker.patch("jailbee.lifecycle.switch_network")
    mocker.patch(
        "jailbee.lifecycle.current_network_mode",
        return_value="strict",
    )

    with pytest.raises(RuntimeError):
        run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")

    # Restore must still happen
    assert sw.call_count == 2


def test_step_log_includes_network_profile(capsys, mocker):
    """Step start log must include the network profile."""
    _patch_tmux(mocker)
    mocker.patch(
        "jailbee.lifecycle.current_network_mode",
        return_value="strict",
    )
    step = AutostartStep(name="checkout", run="git pull")
    cfg = _cfg(steps_on_create=[step])
    incus = MagicMock()

    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")

    out = capsys.readouterr().out
    assert "checkout" in out
    assert "strict" in out


def test_stage_log_uses_stage_network(capsys, mocker):
    """When stage.network is set, log it (not the current network)."""
    _patch_tmux(mocker)
    mocker.patch("jailbee.lifecycle.switch_network")
    mocker.patch(
        "jailbee.lifecycle.current_network_mode",
        return_value="strict",
    )
    step = AutostartStep(name="pull", run="docker pull foo")
    stage = AutostartStage(stage="s", network="loose", steps=[step])
    cfg = _cfg(steps_on_create=[stage])
    incus = MagicMock()

    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")

    out = capsys.readouterr().out
    assert "net: loose" in out


def test_step_log_includes_elapsed_time(capsys, mocker):
    """After each step, log the elapsed duration."""
    _patch_tmux(mocker)
    mocker.patch(
        "jailbee.lifecycle.current_network_mode",
        return_value="loose",
    )
    step = AutostartStep(name="build", run="make")
    cfg = _cfg(steps_on_create=[step])
    incus = MagicMock()

    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")

    out = capsys.readouterr().out
    # Format: "    ↳ build: 0.0s" — we just assert name + 's' on the same line.
    assert "build:" in out
    assert "s" in out  # seconds suffix


def test_step_elapsed_logged_even_on_failure(capsys, mocker):
    """Elapsed log must fire even if the step raises (useful for slow failures)."""
    _, run_step = _patch_tmux(mocker)
    run_step.side_effect = RuntimeError("boom")
    mocker.patch(
        "jailbee.lifecycle.current_network_mode",
        return_value="loose",
    )
    step = AutostartStep(name="bad", run="false")
    cfg = _cfg(steps_on_create=[step])
    incus = MagicMock()

    with pytest.raises(RuntimeError):
        run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")

    out = capsys.readouterr().out
    assert "bad:" in out


def test_tmux_step_error_wrapped_as_autostart_step_error(mocker):
    """A failing step surfaces as AutostartStepError with structured fields
    (container, step name, exit code) — so the CLI can render a friendly
    one-liner without a Python traceback. Regression guard against the
    raw stack trace we used to print when a user's autostart step's
    command was missing from PATH."""
    _, run_step = _patch_tmux(mocker)
    run_step.side_effect = TmuxStepError(
        "step 'backend-warmup' exit code 127",
        step_name="backend-warmup",
        reason="exit",
        exit_code=127,
    )
    step = AutostartStep(name="backend-warmup", run="bin/warmup")
    cfg = _cfg(steps_on_create=[step])
    incus = MagicMock()

    with pytest.raises(AutostartStepError) as exc_info:
        run_autostart(cfg, incus, "gisgro-part4-fixes", AutostartTrigger.ON_CREATE, repo_dir="/r")

    err = exc_info.value
    assert err.container == "gisgro-part4-fixes"
    assert err.step_name == "backend-warmup"
    assert err.exit_code == 127
    assert err.reason == "exit"

    msg = str(err)
    # Human-readable cause: 127 is mapped to "command not found"
    assert "command not found" in msg
    # Names the failed step and container, and points at jailbee tmux for inspection
    assert "backend-warmup" in msg
    assert "gisgro-part4-fixes" in msg
    assert "jailbee tmux gisgro-part4-fixes" in msg


def test_autostart_error_hint_is_a_plain_attach():
    """The inspection hint is a bare `jailbee tmux <name>`.

    It renders for foreground failures too, where no background job row
    exists and `--force` would be cargo-culted noise; the attach guard now
    offers the failed container itself, so no flag is needed either way.
    """
    err = AutostartStepError(
        container="gisgro-feat-x",
        step_name="backend-warmup",
        reason="exit",
        exit_code=1,
    )
    rendered = str(err)
    assert "jailbee tmux gisgro-feat-x" in rendered
    assert "--force" not in rendered


def test_autostart_step_error_timeout_message(mocker):
    _, run_step = _patch_tmux(mocker)
    tick = [100.0]
    mocker.patch("jailbee.autostart.time.monotonic", side_effect=lambda: tick[0])

    def time_out(*args, **kwargs):
        tick[0] += 18.5
        raise TmuxStepError("step 'slow' timed out", step_name="slow", reason="timeout")

    run_step.side_effect = time_out
    step = AutostartStep(name="slow", run="sleep 999", timeout=17)
    cfg = _cfg(steps_on_create=[step])
    incus = MagicMock()

    with pytest.raises(AutostartStepError) as exc_info:
        run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")

    message = str(exc_info.value)
    assert "timed out after 18.5s (limit: 17s)" in message
    assert "autostart.step_timeout" in message
    assert "step's `timeout`" in message


def test_has_graphical_session_true_with_wayland(monkeypatch):
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.delenv("DISPLAY", raising=False)
    assert has_graphical_session() is True


def test_has_graphical_session_true_with_display(monkeypatch):
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("DISPLAY", ":0")
    assert has_graphical_session() is True


def test_has_graphical_session_false(monkeypatch):
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("DISPLAY", raising=False)
    assert has_graphical_session() is False


def test_no_gui_warning_names_apps_not_two_products(tmp_path, capsys, mocker):
    """The message must generalise: any registry app can autostart now, not
    just the IDE and Chrome (see `apps.launch_autostart_apps`).

    `warn()` prints through `tui.console`, which is stdout (`err_console` is
    the stderr one, used by `error()`) — so this reads `.out`, not `.err`.
    """
    from jailbee.autostart import maybe_warn_no_gui

    mocker.patch("jailbee.autostart.has_graphical_session", return_value=False)
    maybe_warn_no_gui()
    out = capsys.readouterr().out
    assert "Chrome" not in out
    assert "GUI app" in out


# ---------- github token (written by inject_github_token)


def test_github_token_returns_none_when_disabled(tmp_path):
    from jailbee.autostart import _github_token
    from tests.conftest import make_cfg

    cfg = make_cfg(
        tmp_path,
        container_prefix="sampleapp",
        github={"enabled": False, "token": "github_pat_xxx"},
    )
    assert _github_token(cfg) is None


def test_github_token_returns_none_without_a_token(tmp_path):
    from jailbee.autostart import _github_token
    from tests.conftest import make_cfg

    cfg = make_cfg(tmp_path, container_prefix="sampleapp", github={"enabled": True})
    assert _github_token(cfg) is None


def test_github_token_returns_none_for_whitespace_only_token(tmp_path):
    from jailbee.autostart import _github_token
    from tests.conftest import make_cfg

    cfg = make_cfg(
        tmp_path,
        container_prefix="sampleapp",
        github={"enabled": True, "token": "   "},
    )
    assert _github_token(cfg) is None


def test_github_token_strips_the_configured_token(tmp_path):
    from jailbee.autostart import _github_token
    from tests.conftest import make_cfg

    cfg = make_cfg(
        tmp_path,
        container_prefix="sampleapp",
        github={"enabled": True, "token": " github_pat_x\n"},
    )
    assert _github_token(cfg) == "github_pat_x"


def test_github_token_is_the_local_token(tmp_path):
    from pydantic import SecretStr

    from jailbee.autostart import _github_token
    from jailbee.config.models_agents import GithubConfig
    from tests.conftest import make_cfg

    cfg = make_cfg(tmp_path, container_prefix="sampleapp").model_copy(
        update={
            "github": GithubConfig(
                enabled=True,
                token=SecretStr("ghp_local"),
            )
        }
    )
    assert _github_token(cfg) == "ghp_local"


def test_github_token_not_part_of_run_autostart(tmp_path):
    """The github-token step is injected by ``inject_github_token`` (infra),
    NOT by ``run_autostart`` — so --no-autostart can skip user steps without
    dropping GH_TOKEN."""
    from jailbee.autostart import AutostartTrigger, run_autostart
    from tests.conftest import make_cfg

    user_step = AutostartStep(name="user-step", run="echo hi")
    cfg = make_cfg(
        tmp_path,
        container_prefix="sampleapp",
        github={"enabled": True, "token": "github_pat_xxx"},
        autostart={"on_start": [user_step.model_dump()]},
    )

    incus = MagicMock()
    applied: list[str] = []

    def fake_apply(_cfg, _incus, _container, step, _repo_dir, **_kwargs):
        applied.append(step.name)

    import jailbee.autostart as autostart_mod

    original = autostart_mod._apply_step
    autostart_mod._apply_step = fake_apply
    try:
        run_autostart(cfg, incus, "c1", AutostartTrigger.ON_START, repo_dir="/r")
    finally:
        autostart_mod._apply_step = original

    assert applied == ["user-step"]


def test_inject_github_token_writes_profile_without_a_tmux_session(tmp_path, mocker):
    """The token file is written by one root `incus exec`, and no tmux session
    is created for it: window 0 inherits the server's environment, so the file
    has to exist before the first `ensure_session` (see `agents.ensure_agents`).
    The token travels on stdin, never in argv."""
    from jailbee.autostart import inject_github_token
    from tests.conftest import make_cfg

    cfg = make_cfg(
        tmp_path,
        container_prefix="sampleapp",
        github={"enabled": True, "token": "github_pat_x'y"},
    )
    incus = MagicMock()
    ensure = mocker.patch("jailbee.autostart.tmux.ensure_session")
    apply_step = mocker.patch("jailbee.autostart._apply_step")

    inject_github_token(cfg, incus, "c1")

    ensure.assert_not_called()
    apply_step.assert_not_called()
    incus.exec.assert_not_called()
    incus.exec_with_input.assert_called_once()
    name, cmd, stdin = incus.exec_with_input.call_args.args
    assert name == "c1"
    assert incus.exec_with_input.call_args.kwargs.get("uid") is None
    assert "/etc/profile.d/jailbee-github.sh" in cmd[-1]
    assert "github_pat_x" not in " ".join(cmd)
    assert stdin == "github_pat_x'y\n"


def test_inject_github_token_script_round_trips_the_token(tmp_path):
    """The stdin-fed script writes exactly `export GH_TOKEN=<token>`."""
    import subprocess

    from jailbee.autostart import _WRITE_GITHUB_PROFILE

    target = tmp_path / "out.sh"
    script = (
        _WRITE_GITHUB_PROFILE.replace("sudo tee", "tee")
        .replace("sudo chmod", "chmod")
        .replace("/etc/profile.d/jailbee-github.sh", str(target))
    )
    subprocess.run(["bash", "-c", script], input="tok'en\n", text=True, check=True)
    assert target.read_text() == "export GH_TOKEN=tok'en\n"


@pytest.mark.parametrize(
    "github",
    [
        {"enabled": False},
        {"enabled": True},
        {"enabled": True, "token": "   "},
    ],
)
def test_inject_github_token_removes_stale_file_when_no_token(tmp_path, mocker, github):
    """No token applies (disabled, removed, empty) -> the old file goes away."""
    from jailbee.autostart import inject_github_token
    from tests.conftest import make_cfg

    cfg = make_cfg(tmp_path, container_prefix="sampleapp", github=github)
    incus = MagicMock()
    ensure = mocker.patch("jailbee.autostart.tmux.ensure_session")

    inject_github_token(cfg, incus, "c1")

    incus.exec_with_input.assert_not_called()
    incus.exec.assert_called_once()
    name, cmd = incus.exec.call_args.args
    assert name == "c1"
    assert cmd[-1] == "rm -f /etc/profile.d/jailbee-github.sh"
    ensure.assert_not_called()


def test_on_start_unchanged_when_no_github_token(tmp_path):
    from jailbee.autostart import AutostartTrigger, run_autostart
    from tests.conftest import make_cfg

    user_step = AutostartStep(name="user-step", run="echo hi")
    cfg = make_cfg(
        tmp_path,
        container_prefix="sampleapp",
        github={"enabled": False},
        autostart={"on_start": [user_step.model_dump()]},
    )

    incus = MagicMock()
    applied: list[str] = []

    def fake_apply(_cfg, _incus, _container, step, _repo_dir, **_kwargs):
        applied.append(step.name)

    import jailbee.autostart as autostart_mod

    original = autostart_mod._apply_step
    autostart_mod._apply_step = fake_apply
    try:
        run_autostart(cfg, incus, "c1", AutostartTrigger.ON_START, repo_dir="/r")
    finally:
        autostart_mod._apply_step = original

    assert applied == ["user-step"]


def test_on_create_does_not_get_github_token_step(tmp_path):
    """github-token is only injected into on_start (rotation friendliness),
    not on_create."""
    from jailbee.autostart import AutostartTrigger, run_autostart
    from tests.conftest import make_cfg

    user_step = AutostartStep(name="user-step", run="echo hi")
    cfg = make_cfg(
        tmp_path,
        container_prefix="sampleapp",
        github={"enabled": True, "token": "github_pat_xxx"},
        autostart={"on_create": [user_step.model_dump()]},
    )

    incus = MagicMock()
    applied: list[str] = []

    def fake_apply(_cfg, _incus, _container, step, _repo_dir, **_kwargs):
        applied.append(step.name)

    import jailbee.autostart as autostart_mod

    original = autostart_mod._apply_step
    autostart_mod._apply_step = fake_apply
    try:
        run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")
    finally:
        autostart_mod._apply_step = original

    assert applied == ["user-step"]


# ---------- agent autostart steps (`agent_autostart_steps`)


def test_agent_autostart_steps_empty_when_autostart_off(tmp_path):
    from jailbee.autostart import agent_autostart_steps
    from tests.conftest import make_cfg

    cfg = make_cfg(tmp_path, claude={"enabled": True, "autostart": False})
    assert agent_autostart_steps(cfg) == []


def test_agent_autostart_step_shape(tmp_path):
    from jailbee.autostart import agent_autostart_steps
    from tests.conftest import make_cfg

    cfg = make_cfg(tmp_path, claude={"enabled": True, "autostart": True})
    (step,) = agent_autostart_steps(cfg)
    assert step.name == "claude"
    assert step.background is True
    assert step.run == f"exec claude {SETTINGS}"


def test_agent_autostart_step_is_continue_on_error(tmp_path):
    """The claude step is an *optional* integration. If `claude` fails to
    launch (e.g. the binary never installed), `gie new` must degrade with a
    warning rather than hard-failing the whole provisioning — the dev
    container is still usable. So the synthetic step carries
    continue_on_error=True."""
    from jailbee.autostart import agent_autostart_steps
    from tests.conftest import make_cfg

    cfg = make_cfg(tmp_path, claude={"enabled": True, "autostart": True})
    (step,) = agent_autostart_steps(cfg)
    assert step.continue_on_error is True


def test_agent_autostart_step_uses_custom_command(tmp_path):
    from jailbee.autostart import agent_autostart_steps
    from tests.conftest import make_cfg

    cfg = make_cfg(
        tmp_path,
        claude={
            "enabled": True,
            "autostart": True,
            "command": "claude --dangerously-skip-permissions",
        },
    )
    (step,) = agent_autostart_steps(cfg)
    assert step.run == f"exec claude {SETTINGS} --dangerously-skip-permissions"


def test_claude_step_appended_to_on_start(tmp_path):
    """Claude runs last so its tmux window is the most recently
    created — `jailbee tmux` lands in it by default."""
    from jailbee.autostart import AutostartTrigger, run_autostart
    from tests.conftest import make_cfg

    user_step = AutostartStep(name="user-step", run="echo hi")
    cfg = make_cfg(
        tmp_path,
        claude={"enabled": True, "autostart": True},
        autostart={"on_start": [user_step.model_dump()]},
    )

    incus = MagicMock()
    incus.config_get.return_value = None
    applied: list[str] = []

    def fake_apply(_cfg, _incus, _container, step, _repo_dir, **_kwargs):
        applied.append(step.name)

    import jailbee.autostart as autostart_mod

    original = autostart_mod._apply_step
    autostart_mod._apply_step = fake_apply
    try:
        run_autostart(cfg, incus, "c1", AutostartTrigger.ON_START, repo_dir="/r")
    finally:
        autostart_mod._apply_step = original

    assert applied == ["user-step", "claude"]


def test_claude_step_appended_even_with_github_enabled(tmp_path):
    """github-token is no longer injected by run_autostart; claude still
    appends after the user step even when the github integration is on."""
    from jailbee.autostart import AutostartTrigger, run_autostart
    from tests.conftest import make_cfg

    user_step = AutostartStep(name="user-step", run="echo hi")
    cfg = make_cfg(
        tmp_path,
        container_prefix="sampleapp",
        github={"enabled": True, "token": "github_pat_xxx"},
        claude={"enabled": True, "autostart": True},
        autostart={"on_start": [user_step.model_dump()]},
    )

    incus = MagicMock()
    incus.config_get.return_value = None
    applied: list[str] = []

    def fake_apply(_cfg, _incus, _container, step, _repo_dir, **_kwargs):
        applied.append(step.name)

    import jailbee.autostart as autostart_mod

    original = autostart_mod._apply_step
    autostart_mod._apply_step = fake_apply
    try:
        run_autostart(cfg, incus, "c1", AutostartTrigger.ON_START, repo_dir="/r")
    finally:
        autostart_mod._apply_step = original

    assert applied == ["user-step", "claude"]


def test_on_create_does_not_get_claude_step(tmp_path):
    """claude.autostart triggers only on_start, not on_create — so the
    first `gie new` reaches it via the explicit ON_START call in
    lifecycle.create_container, not via ON_CREATE."""
    from jailbee.autostart import AutostartTrigger, run_autostart
    from tests.conftest import make_cfg

    user_step = AutostartStep(name="user-step", run="echo hi")
    cfg = make_cfg(
        tmp_path,
        claude={"enabled": True, "autostart": True},
        autostart={"on_create": [user_step.model_dump()]},
    )

    incus = MagicMock()
    applied: list[str] = []

    def fake_apply(_cfg, _incus, _container, step, _repo_dir, **_kwargs):
        applied.append(step.name)

    import jailbee.autostart as autostart_mod

    original = autostart_mod._apply_step
    autostart_mod._apply_step = fake_apply
    try:
        run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")
    finally:
        autostart_mod._apply_step = original

    assert applied == ["user-step"]


# --- autostart_in_progress flag ---------------------------------------------


def test_run_autostart_sets_and_clears_progress_flag(mocker):
    """The flag is set before steps run and cleared after they complete."""
    _patch_tmux(mocker)
    step = AutostartStep(name="noop", run="true")
    cfg = _cfg(steps_on_start=[step])
    incus = MagicMock()
    mocker.patch("jailbee.autostart._apply_step")

    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_START, repo_dir="/r")

    set_calls = [(c.args[1], c.args[2]) for c in incus.config_set.call_args_list]
    unset_keys = [c.args[1] for c in incus.config_unset.call_args_list]
    assert ("user.jailbee.autostart_in_progress", "1") in set_calls
    assert "user.jailbee.autostart_in_progress" in unset_keys


def test_run_autostart_clears_progress_flag_on_exception(mocker):
    """An exception in a step still clears the flag via try/finally."""
    _patch_tmux(mocker)
    step = AutostartStep(name="boom", run="false")
    cfg = _cfg(steps_on_start=[step])
    incus = MagicMock()
    mocker.patch(
        "jailbee.autostart._apply_step",
        side_effect=RuntimeError("boom"),
    )

    with pytest.raises(RuntimeError):
        run_autostart(cfg, incus, "c1", AutostartTrigger.ON_START, repo_dir="/r")

    unset_keys = [c.args[1] for c in incus.config_unset.call_args_list]
    assert "user.jailbee.autostart_in_progress" in unset_keys


def test_run_autostart_no_steps_does_not_set_progress_flag(mocker):
    """Empty step list returns before setting the flag — nothing to skip."""
    _patch_tmux(mocker)
    cfg = _cfg()  # no steps
    incus = MagicMock()
    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, repo_dir="/r")
    assert incus.config_set.call_count == 0
    assert incus.config_unset.call_count == 0


# ---------- agent_autostart_steps (spec-driven)


def test_one_window_per_autostart_agent_claude_last(tmp_path):
    from jailbee.autostart import agent_autostart_steps
    from tests.conftest import make_cfg

    cfg = make_cfg(
        tmp_path,
        agents={
            "codex": {"enabled": True, "autostart": True},
            "claude": {"enabled": True, "autostart": True},
        },
    )
    steps = agent_autostart_steps(cfg)
    assert [s.name for s in steps] == ["codex", "claude"]
    assert steps[0].run == "exec codex"
    assert all(s.background and s.continue_on_error for s in steps)


def test_enabled_but_not_autostart_gets_no_window(tmp_path):
    from jailbee.autostart import agent_autostart_steps
    from tests.conftest import make_cfg

    cfg = make_cfg(tmp_path, agents={"codex": {"enabled": True}})
    assert agent_autostart_steps(cfg) == []


def test_empty_command_agent_skipped_even_when_autostart(tmp_path):
    """Defense-in-depth: an agent with a blank `command` must not emit a
    bare `exec ` step, which would fail opaquely inside the tmux window.
    `validate_runtime` already flags this config as an issue; this guard
    only prevents a broken autostart step from reaching tmux."""
    from jailbee.autostart import agent_autostart_steps
    from tests.conftest import make_cfg, with_agent

    cfg = make_cfg(tmp_path, agents={"codex": {"enabled": True, "autostart": True}})
    cfg = with_agent(cfg, "codex", command="   ")
    assert agent_autostart_steps(cfg) == []


def test_agent_env_reaches_the_autostart_step(tmp_path):
    """`agents.<name>.env` must land on the emitted step.

    `agent_autostart_steps` passes `env=dict(spec.env)`; deleting that kwarg
    left the whole suite green, so the field the function's new signature
    added had no coverage at all. Without it a configured `env` silently
    never reaches the launched binary — the step's tmux window gets only
    `autostart.env`.
    """
    from jailbee.autostart import agent_autostart_steps
    from tests.conftest import make_cfg, with_agent

    cfg = make_cfg(tmp_path, agents={"codex": {"enabled": True, "autostart": True}})
    cfg = with_agent(cfg, "codex", env={"CODEX_MODEL": "o4-mini"})

    (step,) = agent_autostart_steps(cfg)

    assert step.env == {"CODEX_MODEL": "o4-mini"}


def test_claude_auto_update_env_reaches_the_autostart_step(tmp_path):
    """The same wiring for the one env value `agents.py` synthesises rather
    than reading from config, so the generic path above can't be satisfied by
    a claude-only special case."""
    from jailbee.autostart import agent_autostart_steps
    from tests.conftest import make_cfg

    cfg = make_cfg(tmp_path, agents={"claude": {"enabled": True, "autostart": True}})

    (step,) = agent_autostart_steps(cfg)

    assert step.env["JAILBEE_CLAUDE_AUTO_UPDATE"] == "true"


def _with_litellm(cfg, *, enabled=True, autostart=True):
    from jailbee.config.models_litellm import LiteLLMConfig, LiteLLMRepoView

    cfg._litellm_view = LiteLLMRepoView(config=LiteLLMConfig(enabled=enabled, autostart=autostart))
    return cfg


def _claude_cfg(tmp_path, command=None):
    from tests.conftest import make_cfg, with_agent

    cfg = make_cfg(tmp_path, agents={"claude": {"enabled": True, "autostart": True}})
    if command is not None:
        cfg = with_agent(cfg, "claude", command=command)
    return cfg


@pytest.mark.parametrize(
    "command,expected",
    [
        ("claude", f"exec claude-jb {SETTINGS}"),
        (
            "claude --dangerously-skip-permissions",
            f"exec claude-jb {SETTINGS} --dangerously-skip-permissions",
        ),
        ("/home/dev/.local/bin/claude --resume", f"exec claude-jb {SETTINGS} --resume"),
        ("env FOO=1 claude", "exec env FOO=1 claude"),
        ("claude-wrapper", "exec claude-wrapper"),
        ("/opt/bin/claude-wrapper --x", "exec /opt/bin/claude-wrapper --x"),
    ],
)
def test_litellm_autostart_rewrites_only_a_leading_claude(tmp_path, command, expected):
    from jailbee.autostart import agent_autostart_steps

    cfg = _with_litellm(_claude_cfg(tmp_path, command))
    (step,) = agent_autostart_steps(cfg)
    assert step.run == expected
    assert step.name == "claude"


@pytest.mark.parametrize("enabled,autostart", [(False, True), (True, False), (False, False)])
def test_litellm_autostart_needs_both_switches(tmp_path, enabled, autostart):
    from jailbee.autostart import agent_autostart_steps

    cfg = _with_litellm(
        _claude_cfg(tmp_path, "claude --flag"), enabled=enabled, autostart=autostart
    )
    (step,) = agent_autostart_steps(cfg)
    assert step.run == f"exec claude {SETTINGS} --flag"


def test_litellm_autostart_leaves_other_agents_alone(tmp_path):
    from jailbee.autostart import agent_autostart_steps
    from tests.conftest import with_agent

    cfg = with_agent(_claude_cfg(tmp_path), "codex", enabled=True, autostart=True, command="claude")
    cfg = _with_litellm(cfg)
    runs = {s.name: s.run for s in agent_autostart_steps(cfg)}
    assert runs["codex"] == "exec claude"
    assert runs["claude"] == f"exec claude-jb {SETTINGS}"


def test_litellm_autostart_keeps_the_install_check_on_claude(tmp_path):
    from jailbee.agents import enabled_agent_specs

    cfg = _with_litellm(_claude_cfg(tmp_path))
    (spec,) = [s for s in enabled_agent_specs(cfg) if s.name == "claude"]
    assert spec.install_check == "command -v claude"


# ---------- prompted primary-agent step (`initial_prompt=True`)


def _prompt_cfg(tmp_path, **agents):
    from tests.conftest import make_cfg

    return make_cfg(tmp_path, agents=agents)


def test_prompted_step_for_primary_agent_keeps_flags(tmp_path):
    from jailbee.autostart import agent_autostart_steps
    from jailbee.initial_prompt import CONSUMED_PATH, PROMPT_ENV, prompted_run

    cfg = _prompt_cfg(
        tmp_path, claude={"enabled": True, "autostart": True, "command": "claude --model x"}
    )
    [step] = agent_autostart_steps(cfg, initial_prompt=True)
    assert step.run == prompted_run(
        f"claude {SETTINGS} --model x", cfg.agents["claude"].prompt_args
    )
    assert "--model x" in step.run
    assert step.env[PROMPT_ENV] == CONSUMED_PATH


def test_unprompted_steps_unchanged(tmp_path):
    from jailbee.autostart import agent_autostart_steps
    from jailbee.initial_prompt import PROMPT_ENV

    cfg = _prompt_cfg(
        tmp_path, claude={"enabled": True, "autostart": True, "command": "claude --model x"}
    )
    [step] = agent_autostart_steps(cfg)
    assert step.run == f"exec claude {SETTINGS} --model x"
    assert PROMPT_ENV not in step.env


def test_prompt_launches_primary_even_without_autostart(tmp_path):
    from jailbee.autostart import agent_autostart_steps
    from jailbee.initial_prompt import PROMPT_ENV
    from tests.conftest import make_cfg

    cfg = make_cfg(
        tmp_path,
        agents={"claude": {"enabled": True}, "codex": {"enabled": True, "autostart": True}},
        primary_agent="claude",
    )
    steps = agent_autostart_steps(cfg, initial_prompt=True)
    assert [s.name for s in steps] == ["codex", "claude"]
    assert steps[0].run == "exec codex" and PROMPT_ENV not in steps[0].env
    assert PROMPT_ENV in steps[1].env
    assert [s.name for s in agent_autostart_steps(cfg)] == ["codex"]


def test_agent_steps_report_exit_only_for_child(tmp_path):
    from jailbee.autostart import agent_autostart_steps

    cfg = _prompt_cfg(tmp_path, claude={"enabled": True, "autostart": True})
    [child] = agent_autostart_steps(
        cfg, initial_prompt=True, extra_env={"JAILBEE_ROLE": "child", "X": "1"}
    )
    from jailbee.initial_prompt import AGENT_EXIT_PATH, AGENT_PID_PATH

    assert AGENT_PID_PATH in child.run and AGENT_EXIT_PATH in child.run
    assert "jailbee inbox send" not in child.run
    [plain] = agent_autostart_steps(cfg, initial_prompt=True, extra_env={"X": "1"})
    assert AGENT_PID_PATH not in plain.run
    [none] = agent_autostart_steps(cfg, initial_prompt=True)
    assert AGENT_PID_PATH not in none.run


def test_prompt_with_claude_jb(tmp_path):
    from jailbee.autostart import agent_autostart_steps
    from jailbee.initial_prompt import prompted_run

    cfg = _with_litellm(_claude_cfg(tmp_path, "claude --model x"))
    [step] = agent_autostart_steps(cfg, initial_prompt=True)
    assert step.run == prompted_run(
        f"claude-jb {SETTINGS} --model x", cfg.agents["claude"].prompt_args
    )


def test_prompted_step_run_never_contains_prompt_text(tmp_path):
    from jailbee.autostart import agent_autostart_steps
    from jailbee.initial_prompt import PROMPT_ENV

    cfg = _claude_cfg(tmp_path)
    [step] = agent_autostart_steps(cfg, initial_prompt=True)
    assert "initial-prompt" in step.run  # only the file path is referenced
    assert PROMPT_ENV in step.run  # the text is read from the file at launch
    # Negative sentinel check; the end-to-end one is in test_lifecycle_initial_prompt.
    for piece in [step.run, *step.env.values()]:
        assert "rm -rf" not in piece and "line2" not in piece and "$(rm" not in piece


def test_extra_env_reaches_every_agent_step(tmp_path):
    from jailbee.autostart import agent_autostart_steps

    cfg = _prompt_cfg(
        tmp_path,
        claude={"enabled": True, "autostart": True},
        codex={"enabled": True, "autostart": True},
    )
    steps = agent_autostart_steps(cfg, extra_env={"JAILBEE_ROLE": "child"})
    assert len(steps) == 2
    assert all(s.env["JAILBEE_ROLE"] == "child" for s in steps)


def test_extra_env_loses_to_agent_env(tmp_path):
    from jailbee.autostart import agent_autostart_steps

    cfg = _prompt_cfg(
        tmp_path, codex={"enabled": True, "autostart": True, "env": {"JAILBEE_ROLE": "own"}}
    )
    [step] = agent_autostart_steps(cfg, extra_env={"JAILBEE_ROLE": "child", "OTHER": "1"})
    assert step.env["JAILBEE_ROLE"] == "own"
    assert step.env["OTHER"] == "1"


def test_primary_without_prompt_args_gets_plain_command(tmp_path):
    from jailbee.autostart import agent_autostart_steps
    from jailbee.initial_prompt import PROMPT_ENV

    cfg = _prompt_cfg(
        tmp_path,
        aider={"enabled": True, "autostart": True, "command": "aider"},
    )
    [step] = agent_autostart_steps(cfg, initial_prompt=True)
    assert step.run == "exec aider"
    assert PROMPT_ENV not in step.env


def test_run_autostart_asks_prompt_pending_on_start_only(mocker, tmp_path):
    from jailbee.autostart import AutostartTrigger, run_autostart

    cfg = _claude_cfg(tmp_path)
    incus = MagicMock()
    pending = mocker.patch("jailbee.initial_prompt.prompt_pending", return_value=True)
    incus.config_get.return_value = None
    steps = mocker.patch("jailbee.autostart.agent_autostart_steps", return_value=[])
    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_START, "/repo")
    steps.assert_called_once_with(
        cfg, initial_prompt=True, extra_env={}, runner=None, default_runner=None, resume=None
    )
    pending.assert_called_once()
    pending.reset_mock()
    steps.reset_mock()
    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_CREATE, "/repo")
    pending.assert_not_called()
    steps.assert_not_called()


def test_run_autostart_passes_child_env(mocker, tmp_path):
    from jailbee.autostart import AutostartTrigger, run_autostart

    cfg = _claude_cfg(tmp_path)
    incus = MagicMock()
    incus.config_get.side_effect = lambda _n, key: (
        f"{cfg.container_prefix}-orch" if key == "user.jailbee.spawned_by" else None
    )
    mocker.patch("jailbee.initial_prompt.prompt_pending", return_value=False)
    steps = mocker.patch("jailbee.autostart.agent_autostart_steps", return_value=[])
    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_START, "/repo")
    steps.assert_called_once_with(
        cfg,
        initial_prompt=False,
        extra_env={"JAILBEE_ROLE": "child", "JAILBEE_ORCHESTRATOR": "orch"},
        runner=None,
        default_runner=None,
        resume=None,
    )


# ---------- runner (orchestration child)

from jailbee.autostart import agent_autostart_steps  # noqa: E402


def _runner_cfg(tmp_path, *, claude_autostart=False, **extra):
    from tests.conftest import make_cfg

    return make_cfg(
        tmp_path,
        primary_agent="codex",
        agents={
            "codex": {"enabled": True, "autostart": False},
            "claude": {"enabled": True, "autostart": claude_autostart},
        },
        **extra,
    )


def test_runner_prompts_claude_when_primary_is_codex(tmp_path):
    from jailbee.initial_prompt import prompted_run
    from jailbee.orchestration.runner import Runner

    cfg = _runner_cfg(tmp_path)
    steps = agent_autostart_steps(
        cfg, initial_prompt=True, runner=Runner(agent="claude", model="opus")
    )
    assert [s.name for s in steps] == ["claude"]
    assert steps[0].run == prompted_run(
        f"claude {SETTINGS} --model opus", cfg.agents["claude"].prompt_args
    )


def test_runner_with_autostarting_codex_primary_keeps_codex_unprompted(tmp_path):
    from jailbee.initial_prompt import PROMPT_ENV, prompted_run
    from jailbee.orchestration.runner import Runner
    from tests.conftest import make_cfg

    cfg = make_cfg(
        tmp_path,
        primary_agent="codex",
        agents={
            "codex": {"enabled": True, "autostart": True},
            "claude": {"enabled": True, "autostart": False},
        },
    )
    steps = agent_autostart_steps(
        cfg, initial_prompt=True, runner=Runner(agent="claude", model="opus")
    )
    assert [s.name for s in steps] == ["codex", "claude"]
    assert steps[0].run == "exec codex" and PROMPT_ENV not in steps[0].env
    assert PROMPT_ENV in steps[1].env
    assert steps[1].run == prompted_run(
        f"claude {SETTINGS} --model opus", cfg.agents["claude"].prompt_args
    )


def test_native_runner_overrides_litellm_autostart(tmp_path):
    from jailbee.orchestration.runner import Runner

    cfg = _with_litellm(_claude_cfg(tmp_path))
    [step] = agent_autostart_steps(cfg, initial_prompt=True, runner=Runner(agent="claude"))
    assert step.run.startswith("if [ -f")
    assert "exec claude " in step.run
    assert "claude-jb" not in step.run


def test_runner_applies_without_pending_prompt(tmp_path):
    from jailbee.orchestration.runner import Runner

    cfg = _claude_cfg(tmp_path)
    runner = Runner(agent="claude-jb", profile="grok", model="haiku")
    [step] = agent_autostart_steps(cfg, initial_prompt=False, runner=runner)
    assert step.run == f"exec claude-jb {SETTINGS} -P grok --model haiku"


def test_runner_falls_back_and_warns_when_command_is_not_claude(tmp_path, caplog):
    from jailbee.orchestration.runner import Runner

    cfg = _claude_cfg(tmp_path, "env X=1 claude")
    with caplog.at_level("WARNING"):
        [step] = agent_autostart_steps(cfg, runner=Runner(agent="claude"))
    assert step.run == "exec env X=1 claude"
    assert "runner" in caplog.text


@pytest.mark.parametrize("prompt", [False, True])
def test_no_runner_unchanged(tmp_path, prompt):
    from jailbee.initial_prompt import prompted_run

    cfg = _claude_cfg(tmp_path, "claude --model x")
    [step] = agent_autostart_steps(cfg, initial_prompt=prompt)
    if prompt:
        assert step.run == prompted_run(
            f"claude {SETTINGS} --model x", cfg.agents["claude"].prompt_args
        )
    else:
        assert step.run == f"exec claude {SETTINGS} --model x"


def test_on_start_reads_runner_label(mocker, tmp_path):
    from jailbee.autostart import AutostartTrigger, run_autostart
    from jailbee.orchestration import labels
    from jailbee.orchestration.runner import Runner

    cfg = _claude_cfg(tmp_path)
    incus = MagicMock()
    incus.config_get.side_effect = lambda _n, key: (
        Runner(agent="claude", model="opus").to_label() if key == labels.RUNNER else None
    )
    mocker.patch("jailbee.initial_prompt.prompt_pending", return_value=False)
    steps = mocker.patch("jailbee.autostart.agent_autostart_steps", return_value=[])
    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_START, "/repo")
    assert steps.call_args.kwargs["runner"] == Runner(agent="claude", model="opus")


def test_on_start_steps_carry_default_agent(mocker, tmp_path):
    from jailbee.autostart import AutostartTrigger, run_autostart
    from jailbee.orchestration import labels

    cfg = _claude_cfg(tmp_path)
    incus = MagicMock()
    incus.config_get.side_effect = lambda _n, key: "g1" if key == labels.GRANT else None
    mocker.patch("jailbee.initial_prompt.prompt_pending", return_value=False)
    steps = mocker.patch("jailbee.autostart.agent_autostart_steps", return_value=[])
    run_autostart(cfg, incus, "c1", AutostartTrigger.ON_START, "/repo")
    assert steps.call_args.kwargs["extra_env"] == {"JAILBEE_DEFAULT_AGENT": "claude"}


def test_run_autostart_with_pending_prompt_puts_the_agent_after_detached_stages(mocker, tmp_path):
    """A prompted agent starts on its task, so it waits for every stage."""
    from jailbee.autostart import AutostartTrigger, run_autostart
    from jailbee.config import Autostart, AutostartStep

    block = Autostart.model_validate(
        {
            "on_start": [
                {"stage": "db", "steps": [{"name": "db", "run": "true"}]},
                {"stage": "seed", "detach": True, "steps": [{"name": "s", "run": "true"}]},
            ]
        }
    )
    cfg = _claude_cfg(tmp_path).model_copy(update={"autostart": block})
    incus = MagicMock()
    incus.config_get.return_value = None
    mocker.patch("jailbee.autostart.run_stages")
    agent = AutostartStep(name="claude", run="exec claude", background=True)
    mocker.patch("jailbee.autostart.agent_autostart_steps", return_value=[agent])

    mocker.patch("jailbee.initial_prompt.prompt_pending", return_value=True)
    plan = run_autostart(cfg, incus, "c1", AutostartTrigger.ON_START, "/repo")
    assert [s.stage for s in plan.blocking] == ["db"]
    assert [s.stage for s in plan.detached] == ["seed", "agents"]

    mocker.patch("jailbee.initial_prompt.prompt_pending", return_value=False)
    plan = run_autostart(cfg, incus, "c1", AutostartTrigger.ON_START, "/repo")
    assert [s.stage for s in plan.blocking] == ["db", "agents"]
    assert [s.stage for s in plan.detached] == ["seed"]


@pytest.mark.parametrize("pending", [True, False])
def test_agent_steps_resume_only_on_prompted_primary(tmp_path, pending):
    cfg = _prompt_cfg(
        tmp_path,
        claude={"enabled": True, "autostart": True},
        codex={"enabled": True, "autostart": True},
    )
    session = "12345678-1234-1234-1234-123456789abc"
    steps = agent_autostart_steps(cfg, initial_prompt=pending, resume=session)
    runs = {step.name: step.run for step in steps}
    assert (f"--resume {session}" in runs["claude"]) == pending
    assert "--resume" not in runs["codex"]


def test_resume_uses_runner_effective_primary(tmp_path):
    from jailbee.orchestration.runner import Runner
    from tests.conftest import make_cfg

    cfg = make_cfg(
        tmp_path,
        agents={"claude": {"enabled": True}, "codex": {"enabled": True}},
        primary_agent="codex",
    )
    session = "12345678-1234-1234-1234-123456789abc"
    steps = agent_autostart_steps(
        cfg, initial_prompt=True, runner=Runner(agent="claude"), resume=session
    )
    assert f"--resume {session}" in next(s.run for s in steps if s.name == "claude")


@pytest.mark.parametrize(
    "value,expected",
    [
        ("12345678-1234-1234-1234-123456789abc", "12345678-1234-1234-1234-123456789abc"),
        ("garbage", None),
        ("ABCDEF78-1234-1234-1234-123456789abc", None),
    ],
)
def test_on_start_agent_steps_reads_resume_label(tmp_path, mocker, value, expected):
    from jailbee.autostart import _on_start_agent_steps
    from jailbee.orchestration import labels

    cfg = _prompt_cfg(tmp_path, claude={"enabled": True})
    incus = mocker.Mock()
    incus.config_get.side_effect = lambda name, key: value if key == labels.RESUME else None
    incus.exec_capped.return_value = ""
    mocker.patch("jailbee.initial_prompt.prompt_pending", return_value=True)
    steps, _ = _on_start_agent_steps(cfg, incus, "child", AutostartTrigger.ON_START, "/work")
    assert (f"--resume {value}" in steps[0].run) == (expected is not None)


@pytest.mark.parametrize(
    "session,adapter_result",
    [("bad; touch /tmp/x", "--resume unsafe"), ("12345678-1234-1234-1234-123456789abc", None)],
)
def test_resume_unavailable_warns_and_launches_plain(
    tmp_path, mocker, caplog, session, adapter_result
):
    cfg = _prompt_cfg(tmp_path, claude={"enabled": True})
    adapter = mocker.Mock()
    adapter.resume_args.return_value = adapter_result
    mocker.patch("jailbee.accounts.adapters.base.get_adapter", return_value=adapter)
    [step] = agent_autostart_steps(cfg, initial_prompt=True, resume=session)
    assert "--resume" not in step.run
    assert "cannot resume" in caplog.text
    if session.startswith("bad"):
        adapter.resume_args.assert_not_called()


@pytest.mark.parametrize("enabled", [False, True])
def test_on_start_retains_snapshot_only_when_resume_enabled(tmp_path, mocker, enabled):
    from jailbee.agent_resume import ResumeEntry, resume_run
    from jailbee.autostart import _on_start_agent_steps

    cfg = _prompt_cfg(tmp_path, claude={"enabled": True, "autostart": True})
    cfg = cfg.model_copy(
        update={"autostart": cfg.autostart.model_copy(update={"resume_agent_sessions": enabled})}
    )
    incus = mocker.Mock()
    mocker.patch("jailbee.initial_prompt.prompt_pending", return_value=False)
    mocker.patch("jailbee.orchestration.labels.child_env", return_value={})
    mocker.patch("jailbee.orchestration.labels.orchestrator_env", return_value={})
    mocker.patch("jailbee.orchestration.runner.read_runner", return_value=None)
    mocker.patch("jailbee.orchestration.runner.read_resume", return_value=None)
    entry = ResumeEntry("12345678-abcd-1234-abcd-1234567890ab", "/work", ("claude",), "claude")
    boot = mocker.patch("jailbee.agent_resume.boot_entries", return_value=[entry])
    steps, pending = _on_start_agent_steps(cfg, incus, "box", AutostartTrigger.ON_START, "/work")
    boot.assert_called_once_with(cfg, incus, "box", "/work", retain=enabled)
    assert pending is False
    assert (steps[0].run == resume_run(entry)) is enabled


@pytest.mark.parametrize("source", ["snapshot", "registry", "stale"])
@pytest.mark.parametrize("failure", ["prepare", "claude"])
@pytest.mark.parametrize("detached", [False, True])
@pytest.mark.parametrize("recovery", ["retry", "ended", "live"])
def test_failed_pre_agent_stage_keeps_sessions_for_retry(
    tmp_path, mocker, source, failure, detached, recovery
):
    import json

    from jailbee import agent_snapshot as snapshot
    from jailbee.agent_resume import ResumeEntry, resume_run
    from tests.test_agent_snapshot import record

    cfg = _claude_cfg(tmp_path)
    cfg = cfg.model_copy(
        update={
            "shared_dir": tmp_path,
            "autostart": Autostart.model_validate(
                {
                    "on_start": [
                        {
                            "stage": "prepare",
                            "detach": detached,
                            "steps": [{"name": "prepare", "run": "prepare"}],
                        },
                        {"stage": "agents"},
                    ]
                }
            ),
        }
    )
    entry = ResumeEntry("12345678-abcd-1234-abcd-1234567890ab", "/work", ("claude",), "claude")
    if source == "stale":
        record(tmp_path, 1, sessionId=entry.session_id, cwd=entry.cwd)
    else:
        path = tmp_path / (
            snapshot.SNAPSHOT_RELPATH if source == "snapshot" else snapshot.REGISTRY_RELPATH
        )
        path.parent.mkdir(parents=True)
        path.write_text(
            json.dumps(
                {
                    "version": 1,
                    "source": "capture",
                    "sessions": [
                        {
                            "agent": "claude",
                            "session_id": entry.session_id,
                            "cwd": entry.cwd,
                            "launcher": ["claude"],
                            "window": "claude",
                        }
                    ],
                }
            )
        )
    incus = mocker.Mock()
    incus.config_get.return_value = None

    def read_boot(_container, argv, **kwargs):
        return json.dumps(
            snapshot.boot(
                tmp_path, proc=tmp_path / "proc", **({"retain": True} if "--retain" in argv else {})
            )
        )

    def execute(_container, argv, **kwargs):
        if argv[1:2] == ["_agent-snapshot"] and argv[2:3] == ["--ack-boot"]:
            snapshot.acknowledge(tmp_path, argv[3:])
        return ""

    incus.list_containers.return_value = []
    incus.exec_capped.side_effect = read_boot
    incus.exec.side_effect = execute
    mocker.patch("jailbee.initial_prompt.prompt_pending", return_value=False)
    from jailbee.accounts.adapters.claude import ClaudeAdapter

    transcript = (
        ClaudeAdapter().config_home(cfg) / "projects" / "-work" / f"{entry.session_id}.jsonl"
    )
    transcript.parent.mkdir(parents=True)
    transcript.write_text('{"type":"last-prompt","lastPrompt":"Continue the task"}\n')
    _, run_step = _patch_tmux(mocker)

    def fail_step(*args, **kwargs):
        if kwargs["name"] == failure or (failure == "claude" and "--resume" in kwargs["command"]):
            raise RuntimeError(f"{failure} failed")

    def start():
        from jailbee.autostart import run_detached
        from jailbee.background import AutostartJob

        plan = run_autostart(
            cfg,
            incus,
            "box",
            AutostartTrigger.ON_START,
            "/work",
            already_detached=detached,
        )
        if detached:
            assert not plan.blocking
            assert [stage.stage for stage in plan.detached] == ["prepare", "agents"]
            run_detached(
                cfg,
                incus,
                AutostartJob(
                    container_name="box",
                    autostart=cfg.autostart,
                    repo_dir="/work",
                    from_trigger="on_start",
                    mirror_endpoint=None,
                    log_path="/tmp/test.log",
                    progress_path="/tmp/test-progress.json",
                    override=None,
                    agent_steps=plan.agent_steps,
                    agents_last=plan.agents_last,
                ),
            )

    run_step.side_effect = fail_step
    if failure == "prepare":
        with pytest.raises(RuntimeError, match="prepare failed"):
            start()
    else:
        start()  # Agent launch failures are continue_on_error, but not acknowledged.

    if recovery == "ended":
        mocker.patch.object(snapshot, "PROC", tmp_path / "proc")
        snapshot.register_session(tmp_path, {"session_id": entry.session_id}, ended=True)
    elif recovery == "live":
        from tests.test_agent_snapshot import live

        proc = tmp_path / "proc"
        mocker.patch.object(snapshot, "PROC", proc)
        live(proc, 7)
        mocker.patch.object(snapshot.os, "getppid", return_value=7)
        snapshot.register_session(tmp_path, {"session_id": entry.session_id, "cwd": "/work"})
        # Reinsert the pending row to model a lost acknowledgement.
        path = tmp_path / snapshot.BOOT_RELPATH
        path.write_text(
            json.dumps(
                {
                    "version": 1,
                    "source": "capture",
                    "sessions": [
                        {
                            "agent": "claude",
                            "session_id": entry.session_id,
                            "cwd": "/work",
                            "launcher": ["claude"],
                            "window": "claude",
                        }
                    ],
                }
            )
        )

    run_step.side_effect = None
    run_step.reset_mock()
    start()
    assert (resume_run(entry) in [call.kwargs["command"] for call in run_step.call_args_list]) is (
        recovery == "retry"
    )
    assert all(
        "JAILBEE_BOOT_SESSION_ID" not in call.kwargs["env"] for call in run_step.call_args_list
    )

    run_step.reset_mock()
    start()
    assert all("--resume" not in call.kwargs["command"] for call in run_step.call_args_list)


# ---------- repo default runner (agents.default_runner)


def _with_default_runner(cfg, runner):
    from jailbee.config.models_orchestration import OrchestrationView

    cfg._orchestration_view = OrchestrationView(default_runner=runner, default_runner_source="repo")
    return cfg


def test_default_runner_rewrites_the_claude_command_on_any_container(tmp_path):
    from jailbee.orchestration.runner import Runner

    cfg = _with_litellm(_runner_cfg(tmp_path, claude_autostart=True), autostart=False)
    runner = Runner(agent="claude-jb", profile="grok", model="haiku")
    [step] = agent_autostart_steps(cfg, default_runner=runner)
    assert step.run == f"exec claude-jb {SETTINGS} -P grok --model haiku"


def test_default_runner_claude_jb_without_litellm_falls_back_with_warning(tmp_path, caplog):
    from jailbee.orchestration.runner import Runner

    cfg = _with_litellm(_runner_cfg(tmp_path, claude_autostart=True), enabled=False)
    runner = Runner(agent="claude-jb", profile="grok")
    [step] = agent_autostart_steps(cfg, default_runner=runner)
    assert step.run == f"exec claude {SETTINGS}"
    assert "litellm" in caplog.text.lower()


def test_default_runner_beats_litellm_autostart_swap(tmp_path):
    from jailbee.orchestration.runner import Runner

    cfg = _runner_cfg(tmp_path, claude_autostart=True)
    [step] = agent_autostart_steps(cfg, default_runner=Runner(agent="claude", model="opus"))
    assert step.run == f"exec claude {SETTINGS} --model opus"


def test_runner_label_beats_default_runner(tmp_path):
    from jailbee.orchestration.runner import Runner

    cfg = _runner_cfg(tmp_path, claude_autostart=True)
    [step] = agent_autostart_steps(
        cfg,
        runner=Runner(agent="claude", model="sonnet"),
        default_runner=Runner(agent="claude", model="opus"),
    )
    assert step.run == f"exec claude {SETTINGS} --model sonnet"


def test_default_runner_does_not_make_claude_the_prompted_primary(tmp_path):
    from jailbee.orchestration.runner import Runner

    cfg = _runner_cfg(tmp_path)
    steps = agent_autostart_steps(
        cfg, initial_prompt=True, default_runner=Runner(agent="claude", model="opus")
    )
    assert [s.name for s in steps] == ["codex"]


def test_default_runner_refused_command_falls_back_with_warning(tmp_path, caplog):
    from jailbee.orchestration.runner import Runner
    from tests.conftest import with_agent

    cfg = with_agent(
        _runner_cfg(tmp_path, claude_autostart=True), "claude", command="./wrapper.sh --x"
    )
    [step] = agent_autostart_steps(cfg, default_runner=Runner(agent="claude", model="opus"))
    assert step.run == "exec ./wrapper.sh --x"
    assert "not applied" in caplog.text


def test_no_runner_anywhere_keeps_the_legacy_path(tmp_path):
    cfg = _runner_cfg(tmp_path, claude_autostart=True)
    [step] = agent_autostart_steps(cfg)
    assert step.run == f"exec claude {SETTINGS}"


def test_on_start_uses_the_repo_default_when_the_container_has_no_label(tmp_path, mocker):
    from jailbee.autostart import _on_start_agent_steps
    from jailbee.orchestration.runner import Runner

    cfg = _with_default_runner(
        _runner_cfg(tmp_path, claude_autostart=True), Runner(agent="claude", model="opus")
    )
    incus = mocker.Mock()
    incus.config_get.return_value = None
    mocker.patch("jailbee.initial_prompt.prompt_pending", return_value=False)
    mocker.patch("jailbee.orchestration.labels.child_env", return_value={})
    mocker.patch("jailbee.orchestration.labels.orchestrator_env", return_value={})
    mocker.patch("jailbee.agent_resume.boot_entries", return_value=[])
    steps, _ = _on_start_agent_steps(cfg, incus, "box", AutostartTrigger.ON_START, "/work")
    assert [s.run for s in steps if s.name == "claude"] == [f"exec claude {SETTINGS} --model opus"]


def test_on_start_label_beats_the_repo_default(tmp_path, mocker):
    from jailbee.autostart import _on_start_agent_steps
    from jailbee.orchestration import labels
    from jailbee.orchestration.runner import Runner

    cfg = _with_default_runner(
        _runner_cfg(tmp_path, claude_autostart=True), Runner(agent="claude", model="opus")
    )
    incus = mocker.Mock()
    incus.config_get.side_effect = lambda name, key: (
        Runner(agent="claude", model="haiku").to_label() if key == labels.RUNNER else None
    )
    mocker.patch("jailbee.initial_prompt.prompt_pending", return_value=False)
    mocker.patch("jailbee.orchestration.labels.child_env", return_value={})
    mocker.patch("jailbee.orchestration.labels.orchestrator_env", return_value={})
    mocker.patch("jailbee.agent_resume.boot_entries", return_value=[])
    steps, _ = _on_start_agent_steps(cfg, incus, "box", AutostartTrigger.ON_START, "/work")
    assert [s.run for s in steps if s.name == "claude"] == [f"exec claude {SETTINGS} --model haiku"]


@pytest.mark.parametrize("env_bin", ["env", "/usr/bin/env"])
@pytest.mark.parametrize("window", ["claude", "other"])
def test_env_double_dash_restores_one_default_slot(tmp_path, mocker, env_bin, window):
    from jailbee.agent_resume import ResumeEntry
    from jailbee.autostart import AutostartTrigger, run_autostart

    cfg = _claude_cfg(tmp_path, f"{env_bin} -- DEMO=proxy claude-jb")
    incus = mocker.Mock()
    incus.list_containers.return_value = []
    incus.config_get.return_value = None
    mocker.patch("jailbee.initial_prompt.prompt_pending", return_value=False)
    entry = ResumeEntry("12345678-abcd-1234-abcd-1234567890ab", "/work", ("claude-jb",), window)
    mocker.patch("jailbee.agent_resume.boot_entries", return_value=[entry])
    _, run_step = _patch_tmux(mocker)
    run_autostart(cfg, incus, "box", AutostartTrigger.ON_START, "/work")
    calls = run_step.call_args_list
    assert len(calls) == 1
    assert calls[0].kwargs["command"].endswith(f"--resume {entry.session_id}")
    assert calls[0].kwargs["env"]["DEMO"] == "proxy"
