"""Tests for `gie doctor`."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from jailbee.config import load_config
from jailbee.doctor import CheckResult, _check_pool_roots, run_checks
from jailbee.global_config import DockerRegistryMirror, GlobalConfig
from jailbee.litellm_inputs import load_host_inputs as _real_load_host_inputs
from jailbee.registry import MirrorStatus
from tests.conftest import with_agent

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def incus_on_path():
    """Default every doctor test to a host that has the `incus` binary.

    doctor gates its Incus-dependent checks on `shutil.which("incus")`, so
    without this the suite's verdict would depend on whether the machine
    running it happens to have Incus installed — a real host dependency in
    an otherwise fully-mocked suite. Tests about a *missing* binary, or
    about `docker` being present, patch `which` themselves and win: their
    patch is applied after this one.
    """

    def which_stub(name):
        return "/usr/bin/incus" if name == "incus" else None

    with patch("jailbee.doctor.shutil.which", side_effect=which_stub):
        yield


@pytest.fixture(autouse=True)
def litellm_inputs_ok(mocker):
    """Keep the host's own LiteLLM secrets and config out of every doctor test."""
    return mocker.patch("jailbee.litellm_inputs.load_host_inputs")


@pytest.fixture(autouse=True)
def _mirror_locked():
    """Doctor's lockdown probe opens sockets. Tests that care patch it again
    inside; the inner `patch` wins."""
    with patch("jailbee.doctor.lockdown_report", return_value=(True, "locked")):
        yield


def _cfg(tmp_path):
    cfg = load_config(FIXTURES / "full_config.yaml")
    return cfg.model_copy(update={"shared_dir": tmp_path / "shared"})


def _baseline_incus():
    """Return a MagicMock that makes every other doctor check pass.

    The bridge-check tests only care about `network_exists`; the other
    checks must not flip the assertion target by accident.
    """
    incus = MagicMock()
    incus.profile_exists.return_value = True
    incus.network_acl_exists.return_value = True
    incus.client_version.return_value = (7, 3)
    return incus


def test_doctor_warns_for_remote_managed_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    cfg = with_agent(_cfg(tmp_path), "claude", enabled=True).model_copy(
        update={"credential_group": "team"}
    )
    holder = tmp_path / "data" / "jailbee" / "claude-credentials" / "team"
    holder.mkdir(parents=True)
    (holder / "remote-settings.json").write_text('{"channelsEnabled": false}')
    result = next(
        r for r in run_checks(cfg, _baseline_incus()) if r.name == "claude remote settings"
    )
    assert not result.ok
    for text in ("IDE", "allowedChannelPlugins", "hooks", "plugins", "delete", "toggling", "last"):
        assert text in result.detail


@pytest.mark.parametrize("content", [None, "", "  \n", "{}", " { } "])
def test_doctor_remote_settings_empty_is_ok(tmp_path, content):
    cfg = with_agent(_cfg(tmp_path), "claude", enabled=True)
    holder = tmp_path / "shared" / "claude"
    holder.mkdir(parents=True)
    if content is not None:
        (holder / "remote-settings.json").write_text(content)
    result = next(
        r for r in run_checks(cfg, _baseline_incus()) if r.name == "claude remote settings"
    )
    assert result.ok and not result.skipped


def test_doctor_remote_settings_skipped_when_disabled(tmp_path):
    cfg = with_agent(_cfg(tmp_path), "claude", enabled=False)
    result = next(
        r for r in run_checks(cfg, _baseline_incus()) if r.name == "claude remote settings"
    )
    assert result.skipped


@pytest.mark.parametrize("content", ["{broken", "[]", "null", "\\udcff"])
def test_doctor_remote_settings_invalid_is_unknown(tmp_path, content):
    cfg = with_agent(_cfg(tmp_path), "claude", enabled=True)
    holder = tmp_path / "shared" / "claude"
    holder.mkdir(parents=True)
    (holder / "remote-settings.json").write_bytes(content.encode("utf-8", errors="surrogateescape"))
    result = next(
        r for r in run_checks(cfg, _baseline_incus()) if r.name == "claude remote settings"
    )
    assert not result.ok and "unknown" in result.detail


def test_doctor_remote_settings_unreadable_is_unknown(tmp_path):
    cfg = with_agent(_cfg(tmp_path), "claude", enabled=True)
    path = tmp_path / "shared" / "claude" / "remote-settings.json"
    path.mkdir(parents=True)
    result = next(
        r for r in run_checks(cfg, _baseline_incus()) if r.name == "claude remote settings"
    )
    assert not result.ok and "unknown" in result.detail


@pytest.mark.parametrize(
    "state,expected",
    [("missing", "status: missing"), ("stopped", "status: stopped")],
)
def test_litellm_doctor_reports_absent_proxy(mocker, state, expected):
    from jailbee import litellm
    from jailbee.doctor import _check_litellm

    gcfg = GlobalConfig.model_validate({"litellm": {"enabled": True}})
    status = litellm.LiteLLMStatus(litellm.ContainerState(state), None, None, [])
    mocker.patch("jailbee.litellm.litellm_status", return_value=status)
    rows = _check_litellm(_baseline_incus(), gcfg)
    assert len(rows) == 1 and not rows[0].ok
    assert expected in rows[0].detail and "jailbee litellm up" in rows[0].detail


def test_litellm_doctor_disabled_does_not_probe(mocker):
    from jailbee.doctor import _check_litellm

    status = mocker.patch("jailbee.litellm.litellm_status")
    assert _check_litellm(_baseline_incus(), GlobalConfig())[0].detail == "not enabled"
    status.assert_not_called()


@pytest.mark.parametrize(
    "healthy,version,login,reachable,expected",
    [
        (True, "1.106.0", "present", True, "running on 10.79.115.3:4100"),
        (False, "1.106.0", "present", True, "unhealthy"),
        (True, "0.1.0", "present", True, "installed 0.1.0"),
        (True, "1.106.0", "missing", True, "not logged in"),
        (True, "1.106.0", "present", False, "cannot reach auth.openai.com:443"),
    ],
)
def test_litellm_doctor_running_branches(mocker, healthy, version, login, reachable, expected):
    from jailbee import litellm
    from jailbee.doctor import _check_litellm

    gcfg = GlobalConfig.model_validate({"litellm": {"enabled": True}})
    status = litellm.LiteLLMStatus(
        litellm.ContainerState.RUNNING,
        "10.79.115.3",
        version,
        [litellm.InstanceStatus("default", 4100, True, healthy, login)],
    )
    mocker.patch("jailbee.litellm.litellm_status", return_value=status)
    probe = mocker.patch("jailbee.litellm.upstream_reachable", return_value=reachable)
    rows = _check_litellm(_baseline_incus(), gcfg)
    assert any(expected in r.detail for r in rows)
    if expected == "running on 10.79.115.3:4100":
        assert all(r.ok for r in rows)
    else:
        assert any(not r.ok and expected in r.detail for r in rows)
    assert probe.call_args_list[0].args[1:] == ("auth.openai.com", 443)


def test_litellm_doctor_flags_an_account_without_an_instance(mocker):
    from jailbee import litellm
    from jailbee.doctor import _check_litellm

    gcfg = GlobalConfig.model_validate({"litellm": {"enabled": True}})
    status = litellm.LiteLLMStatus(
        litellm.ContainerState.RUNNING,
        "10.79.115.3",
        "1.106.0",
        [litellm.InstanceStatus("default", None, False, False, "unknown")],
    )
    mocker.patch("jailbee.litellm.litellm_status", return_value=status)
    mocker.patch("jailbee.litellm.upstream_reachable", return_value=True)
    rows = _check_litellm(_baseline_incus(), gcfg)
    assert any(not r.ok and "not set up" in r.detail for r in rows)
    assert not any("None" in r.detail for r in rows)


def test_litellm_doctor_flags_a_bridge_without_the_services_acl(mocker):
    from jailbee import litellm
    from jailbee.doctor import _check_litellm

    gcfg = GlobalConfig.model_validate({"litellm": {"enabled": True}})
    status = litellm.LiteLLMStatus(
        litellm.ContainerState.RUNNING,
        "10.79.115.3",
        "1.106.0",
        [litellm.InstanceStatus("default", 4100, True, True, "present")],
    )
    mocker.patch("jailbee.litellm.litellm_status", return_value=status)
    mocker.patch("jailbee.litellm.upstream_reachable", return_value=True)
    mocker.patch("jailbee.litellm.bridges_missing_services_acl", return_value=["jailbee-work"])
    rows = _check_litellm(_baseline_incus(), gcfg)
    bad = [r for r in rows if not r.ok]
    assert len(bad) == 1
    assert "jailbee-work" in bad[0].detail and "jailbee apply" in bad[0].detail


def _litellm_up(mocker, instances, **litellm):
    from jailbee import litellm as ll

    gcfg = GlobalConfig.model_validate({"litellm": {"enabled": True, **litellm}})
    status = ll.LiteLLMStatus(ll.ContainerState.RUNNING, "10.79.115.3", "1.106.0", instances)
    mocker.patch("jailbee.litellm.litellm_status", return_value=status)
    mocker.patch("jailbee.litellm.bridges_missing_services_acl", return_value=[])
    mocker.patch("jailbee.litellm_inputs.load_host_inputs")
    return gcfg


def _rows(gcfg):
    from jailbee.doctor import _check_litellm

    return {r.name: r for r in _check_litellm(_baseline_incus(), gcfg)}


def test_litellm_doctor_reports_an_input_problem(mocker):
    from jailbee import litellm as ll
    from jailbee.litellm_inputs import LiteLLMInputError

    gcfg = _litellm_up(mocker, [ll.InstanceStatus("default", 4100, True, True, "present")])
    mocker.patch(
        "jailbee.litellm_inputs.load_host_inputs",
        side_effect=LiteLLMInputError("secrets.env does not define OPENROUTER_API_KEY"),
    )
    mocker.patch("jailbee.litellm.upstream_reachable", return_value=True)
    row = _rows(gcfg)["litellm inputs"]
    assert not row.ok and "OPENROUTER_API_KEY" in row.detail and "jailbee litellm up" in row.detail


def test_litellm_doctor_names_the_repo_file_behind_a_missing_secret(mocker, monkeypatch, tmp_path):
    from jailbee import litellm as ll
    from jailbee.config.models_litellm import LiteLLMRepoOverlay

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    gcfg = _litellm_up(mocker, [ll.InstanceStatus("default", 4100, True, True, "present")])
    scope = gcfg.litellm.with_overlay(
        LiteLLMRepoOverlay.model_validate(
            {
                "routes": {
                    "mine": {
                        "model": "openrouter/x/y",
                        "context_window": 1000,
                        "api_key": "MINE_KEY",
                    }
                }
            }
        )
    )
    mocker.patch(
        "jailbee.config.local_layer.local_litellm_scopes", return_value=({"app": scope}, [])
    )
    mocker.patch("jailbee.config.local_layer.scope_files", return_value=["/h/repos/app.yaml"])
    mocker.patch("jailbee.litellm_inputs.load_host_inputs", _real_load_host_inputs)
    mocker.patch("jailbee.litellm.upstream_reachable", return_value=True)
    row = _rows(gcfg)["litellm inputs"]
    assert not row.ok and "MINE_KEY" in row.detail and "named by /h/repos/app.yaml" in row.detail


@pytest.mark.parametrize("which", ["secrets", "extra"])
def test_litellm_doctor_reports_an_unreadable_input_instead_of_raising(
    mocker, monkeypatch, tmp_path, which
):
    """A real non-UTF-8 file, read by the real loader: a row, not a traceback."""
    from jailbee import litellm as ll
    from jailbee.litellm_inputs import secrets_path

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    kimi = {
        "model": "openrouter/moonshotai/kimi-k3",
        "context_window": 262144,
        "api_key": "OPENROUTER_API_KEY",
    }
    extra = tmp_path / "extra.yaml"
    extra.write_text("router_settings: {num_retries: 2}\n")
    target = secrets_path() if which == "secrets" else extra
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"OPENROUTER_API_KEY=sk-or-\xff-tail\n")
    target.chmod(0o600)
    gcfg = _litellm_up(
        mocker,
        [ll.InstanceStatus("default", 4100, True, True, "present")],
        routes={"kimi": kimi},
        extra=str(extra),
    )
    # Over the autouse stub and `_litellm_up`'s: the real loader, reading the file.
    mocker.patch("jailbee.litellm_inputs.load_host_inputs", _real_load_host_inputs)
    mocker.patch("jailbee.litellm.upstream_reachable", return_value=True)
    row = _rows(gcfg)["litellm inputs"]
    assert not row.ok and "not UTF-8" in row.detail and str(target) in row.detail
    assert "sk-or" not in row.detail and "0xff" not in row.detail


def test_missing_login_blocks_only_the_default_profiles_account(mocker):
    from jailbee import litellm as ll

    gcfg = _litellm_up(
        mocker,
        [
            ll.InstanceStatus("personal", 4100, True, True, "missing"),
            ll.InstanceStatus("work", 4101, True, True, "missing"),
        ],
        accounts=["personal", "work"],
        routes={"sol-low": {"model": "chatgpt/gpt-6.1-sol", "effort": "low", "account": "work"}},
        profiles={"w": {"opus": "sol-low"}},
    )
    mocker.patch("jailbee.litellm.upstream_reachable", return_value=True)
    rows = _rows(gcfg)
    assert not rows["litellm personal login"].ok
    assert "jailbee litellm login personal" in rows["litellm personal login"].detail
    assert rows["litellm work login"].ok and "w" in rows["litellm work login"].detail


def test_an_api_key_only_user_is_not_asked_to_log_in(mocker):
    from jailbee import litellm as ll

    gcfg = _litellm_up(
        mocker,
        [ll.InstanceStatus("default", 4100, True, True, "missing")],
        default_profile="kimi",
        routes={"kimi": {"model": "openrouter/k", "context_window": 1000, "api_key": "OR_KEY"}},
        profiles={"kimi": {"opus": "kimi"}},
    )
    mocker.patch("jailbee.litellm.upstream_reachable", return_value=True)
    assert "litellm default login" not in _rows(gcfg) or _rows(gcfg)["litellm default login"].ok


def test_an_unreadable_login_fails(mocker):
    from jailbee import litellm as ll

    gcfg = _litellm_up(mocker, [ll.InstanceStatus("default", 4100, True, True, "unknown")])
    mocker.patch("jailbee.litellm.upstream_reachable", return_value=True)
    assert not _rows(gcfg)["litellm default login"].ok


_GROK_DOCTOR = {
    "routes": {"grok": {"model": "xai/grok-4.3", "oauth": True, "context_window": 256_000}},
    "profiles": {"g": {"opus": "grok"}},
}


def test_litellm_doctor_fails_a_missing_xai_login_the_default_profile_needs(mocker):
    from jailbee import litellm as ll

    gcfg = _litellm_up(
        mocker,
        [ll.InstanceStatus("default", 4100, True, True, "present", xai_login="missing")],
        **_GROK_DOCTOR,
        default_profile="g",
    )
    mocker.patch("jailbee.litellm.upstream_reachable", return_value=True)
    rows = _rows(gcfg)
    row = rows["litellm default login (xai)"]
    assert not row.ok and "--provider xai" in row.detail
    assert "litellm default login" not in rows  # the ChatGPT login is present


def test_litellm_doctor_passes_a_missing_xai_login_no_default_profile_needs(mocker):
    from jailbee import litellm as ll

    gcfg = _litellm_up(
        mocker,
        [ll.InstanceStatus("default", 4100, True, True, "present", xai_login="missing")],
        **_GROK_DOCTOR,
    )
    mocker.patch("jailbee.litellm.upstream_reachable", return_value=True)
    row = _rows(gcfg)["litellm default login (xai)"]
    assert row.ok and "only profiles g need it" in row.detail


def test_litellm_doctor_does_not_count_an_xai_route_as_needing_chatgpt(mocker):
    from jailbee import litellm as ll

    gcfg = _litellm_up(
        mocker,
        [ll.InstanceStatus("default", 4100, True, True, "missing", xai_login="present")],
        routes=_GROK_DOCTOR["routes"],
        profiles={"codex": {"fable": None, "opus": None, "sonnet": None, "haiku": "grok"}},
    )
    mocker.patch("jailbee.litellm.upstream_reachable", return_value=True)
    rows = _rows(gcfg)
    assert all(r.ok for n, r in rows.items() if n.startswith("litellm default login"))


def test_the_version_row_appears_once_for_several_instances(mocker):
    from jailbee import litellm as ll
    from jailbee.doctor import _check_litellm

    gcfg = _litellm_up(
        mocker,
        [
            ll.InstanceStatus("personal", 4100, True, True, "present"),
            ll.InstanceStatus("work", 4101, True, True, "present"),
        ],
        accounts=["personal", "work"],
        version="1.103.1",
    )
    mocker.patch("jailbee.litellm.upstream_reachable", return_value=True)
    names = [r.name for r in _check_litellm(_baseline_incus(), gcfg)]
    assert names.count("litellm version") == 1


def test_every_unreachable_upstream_is_named(mocker):
    from jailbee import litellm as ll

    gcfg = _litellm_up(
        mocker,
        [ll.InstanceStatus("default", 4100, True, True, "present")],
        egress=["10.0.0.5:11434"],
    )
    mocker.patch(
        "jailbee.litellm.upstream_reachable",
        side_effect=lambda _incus, host, port: host != "10.0.0.5",
    )
    row = _rows(gcfg)["litellm upstream"]
    assert not row.ok and "10.0.0.5:11434" in row.detail and "chatgpt.com" not in row.detail


def test_an_instance_never_brought_up_says_so(mocker):
    from jailbee import litellm as ll

    gcfg = _litellm_up(
        mocker,
        [
            ll.InstanceStatus("default", 4100, True, True, "present"),
            ll.InstanceStatus("spare", None, False, False, "unknown"),
        ],
        accounts=["default", "spare"],
    )
    mocker.patch("jailbee.litellm.upstream_reachable", return_value=True)
    row = _rows(gcfg)["litellm spare"]
    assert not row.ok and "jailbee litellm up" in row.detail


def test_run_checks_includes_litellm_diagnostics(tmp_path, mocker):
    from jailbee.doctor import CheckResult

    check = mocker.patch(
        "jailbee.doctor._check_litellm", return_value=[CheckResult("litellm", True, "ok")]
    )
    run_checks(_cfg(tmp_path), _baseline_incus())
    check.assert_called_once()


def test_doctor_reports_loose_bridge_present_when_exists(tmp_path):
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.return_value = True

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    bridge = [r for r in results if r.name == "network jailbee-loose"]
    assert len(bridge) == 1
    assert bridge[0].ok is True
    assert bridge[0].detail == "present"


def test_doctor_reports_loose_bridge_missing_when_absent(tmp_path):
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.return_value = False

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    bridge = [r for r in results if r.name == "network jailbee-loose"]
    assert len(bridge) == 1
    assert bridge[0].ok is False
    assert "missing" in bridge[0].detail
    assert "jailbee init" in bridge[0].detail


def test_doctor_reports_incus_client_version(tmp_path):
    """The client version drives the `profile assign` syntax — surface it."""
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.return_value = True
    incus.client_version.return_value = (6, 0, 5)

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    binary = next(r for r in results if r.name == "incus binary")
    assert binary.ok is True
    assert binary.detail == "found (client 6.0.5)"


def test_doctor_reports_unknown_incus_client_version(tmp_path):
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.return_value = True
    incus.client_version.return_value = None

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    binary = next(r for r in results if r.name == "incus binary")
    assert binary.ok is True
    assert binary.detail == "found (client version unknown)"


def test_doctor_reports_registry_running(tmp_path):
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.return_value = True
    gcfg = GlobalConfig(docker_registry_mirror=DockerRegistryMirror(enabled=True))

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus, gcfg=gcfg)

    mirror = next(r for r in results if r.name == "registry mirror")
    assert mirror.ok is True
    assert "running" in mirror.detail


def test_doctor_reports_registry_degraded(tmp_path):
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.return_value = True
    gcfg = GlobalConfig(docker_registry_mirror=DockerRegistryMirror(enabled=True))

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.DEGRADED):
        results = run_checks(cfg, incus, gcfg=gcfg)

    mirror = next(r for r in results if r.name == "registry mirror")
    assert mirror.ok is False
    assert "degraded" in mirror.detail.lower()
    # Inline remediation hint per the spec
    assert "jailbee registry up" in mirror.detail


def test_doctor_reports_registry_stopped(tmp_path):
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.return_value = True
    gcfg = GlobalConfig(docker_registry_mirror=DockerRegistryMirror(enabled=True))

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.STOPPED):
        results = run_checks(cfg, incus, gcfg=gcfg)

    mirror = next(r for r in results if r.name == "registry mirror")
    assert mirror.ok is False
    assert "stopped" in mirror.detail
    assert "jailbee registry up" in mirror.detail


def test_doctor_reports_registry_missing(tmp_path):
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.return_value = True
    gcfg = GlobalConfig(docker_registry_mirror=DockerRegistryMirror(enabled=True))

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.MISSING):
        results = run_checks(cfg, incus, gcfg=gcfg)

    mirror = next(r for r in results if r.name == "registry mirror")
    assert mirror.ok is False
    assert "missing" in mirror.detail
    assert "jailbee registry up" in mirror.detail


def test_doctor_reports_the_mirror_as_not_needed_without_docker(tmp_path):
    """A user who does not use Docker must not see a red mirror line for a
    container they were never supposed to create."""
    from jailbee.config import DockerRegistryMirrorRepoConfig

    # The fixture declares `extra_registries`, which is itself mirror intent —
    # clear it so this test exercises the "no signal at all" repo.
    cfg = _cfg(tmp_path).model_copy(
        update={"docker_registry_mirror": DockerRegistryMirrorRepoConfig()}
    )
    incus = _baseline_incus()
    incus.network_exists.return_value = True

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.MISSING) as status:
        results = run_checks(cfg, incus)

    mirror = next(r for r in results if r.name == "registry mirror")
    assert mirror.ok is True
    assert "not needed" in mirror.detail
    assert "no docker detected" in mirror.detail
    # The `auto` gate is overridable, so the line has to say how.
    assert "docker_registry_mirror.enabled: true" in mirror.detail
    status.assert_not_called()


def test_doctor_names_the_explicit_opt_out_rather_than_blaming_the_stack(tmp_path):
    """`enabled: false` never consults the repo at all, so telling that user
    they have "no docker stack" reports a fact the gate never checked."""
    cfg = _cfg(tmp_path)  # full_config declares extra_registries → mirror wanted
    incus = _baseline_incus()
    incus.network_exists.return_value = True
    gcfg = GlobalConfig(docker_registry_mirror=DockerRegistryMirror(enabled=False))

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.MISSING) as status:
        results = run_checks(cfg, incus, gcfg=gcfg)

    mirror = next(r for r in results if r.name == "registry mirror")
    assert mirror.ok is True
    assert "docker_registry_mirror.enabled: false" in mirror.detail
    assert "no docker" not in mirror.detail
    status.assert_not_called()


def test_doctor_cmd_passes_the_loaded_global_config(tmp_path, mocker):
    """The default gcfg=None is the absent-file default; the command itself
    must hand over the user's real global config."""
    from typer.testing import CliRunner

    from jailbee.cli import app

    gcfg = GlobalConfig(
        docker_registry_mirror=DockerRegistryMirror(enabled=True, data_dir=tmp_path),
    )
    mocker.patch("jailbee.cli._load_or_exit", return_value=_cfg(tmp_path))
    mocker.patch("jailbee.cli._load_global", return_value=gcfg)
    mocker.patch("jailbee.incus.Incus")
    run = mocker.patch("jailbee.doctor.run_checks", return_value=[])

    result = CliRunner().invoke(app, ["doctor"])

    assert result.exit_code == 0, result.stdout
    assert run.call_args.kwargs["gcfg"] is gcfg


def test_doctor_renders_a_bracketed_detail_verbatim(tmp_path, mocker):
    """The STATUS cell is markup, so the whole row renders with markup on.

    Details are arbitrary text — SQLAlchemy appends `[SQL: ...] [parameters:
    (...)]` to any DBAPI error, and paths get bracketed by hand. Unescaped,
    the first shape is silently swallowed as a style tag and the second
    raises MarkupError, which would take `doctor` itself down.
    """
    from typer.testing import CliRunner

    from jailbee.cli import app
    from jailbee.doctor import CheckResult

    detail = "boom [parameters: ('x',)] [/tmp/p]"
    mocker.patch("jailbee.cli._load_or_exit", return_value=_cfg(tmp_path))
    mocker.patch("jailbee.cli._load_global", return_value=GlobalConfig())
    mocker.patch("jailbee.incus.Incus")
    mocker.patch("jailbee.doctor.run_checks", return_value=[CheckResult("db", True, detail)])

    result = CliRunner().invoke(app, ["doctor"])

    assert result.exit_code == 0, result.output
    assert result.exception is None
    assert detail in result.stdout


def test_doctor_warns_on_legacy_host_docker_mirror(tmp_path):
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.return_value = True

    # Simulate `docker` installed + the old mirror container present.
    def which_stub(name):
        return f"/usr/bin/{name}" if name in ("incus", "docker") else None

    with (
        patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING),
        patch("jailbee.doctor.shutil.which", side_effect=which_stub),
        patch(
            "jailbee.doctor.subprocess.run",
            return_value=MagicMock(returncode=0, stdout="jailbee-registry-mirror\n", stderr=""),
        ),
    ):
        results = run_checks(cfg, incus)

    legacy = next((r for r in results if r.name == "legacy host-Docker mirror"), None)
    assert legacy is not None
    assert legacy.ok is False
    assert "docker rm" in legacy.detail


def test_doctor_skips_legacy_check_when_docker_absent(tmp_path):
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.return_value = True

    def which_stub(name):
        return "/usr/bin/incus" if name == "incus" else None

    with (
        patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING),
        patch("jailbee.doctor.shutil.which", side_effect=which_stub),
    ):
        results = run_checks(cfg, incus)

    legacy = [r for r in results if r.name == "legacy host-Docker mirror"]
    assert legacy == []


def test_doctor_skips_gpg_check_when_gpg_disabled(tmp_path):
    cfg = _cfg(tmp_path).model_copy(
        update={
            "gpg": load_config(FIXTURES / "full_config.yaml").gpg.model_copy(
                update={"enabled": False}
            )
        }
    )
    incus = _baseline_incus()
    incus.network_exists.return_value = True

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    gpg_results = [r for r in results if "gpg-agent" in r.name.lower()]
    assert gpg_results == []


def test_doctor_runs_gpg_check_when_gpg_enabled(tmp_path):
    cfg = _cfg(tmp_path)  # default gpg.enabled = True
    incus = _baseline_incus()
    incus.network_exists.return_value = True

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    gpg_results = [r for r in results if "gpg-agent" in r.name.lower()]
    assert len(gpg_results) == 1


def test_run_checks_notes_missing_git_repo(make_cfg, tmp_path):
    """When repo_root has no .git, doctor emits an info note pointing to --mount."""
    repo = tmp_path / "plain"
    repo.mkdir()  # no .git inside
    cfg = make_cfg(repo)
    incus = _baseline_incus()
    incus.network_exists.return_value = True
    incus.list_containers.return_value = []

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    git_checks = [r for r in results if r.name == "host git repo"]
    assert len(git_checks) == 1
    assert git_checks[0].ok is True
    assert "--mount" in git_checks[0].detail


def test_run_checks_omits_git_note_when_repo_is_git(make_cfg, tmp_path):
    """When repo_root has .git, no `host git repo` note is emitted."""
    repo = tmp_path / "with-git"
    repo.mkdir()
    (repo / ".git").mkdir()
    cfg = make_cfg(repo)
    incus = _baseline_incus()
    incus.network_exists.return_value = True
    incus.list_containers.return_value = []

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    assert not any(r.name == "host git repo" for r in results)


def test_doctor_does_not_flag_missing_claude_when_disabled(tmp_path):
    """When claude.enabled is false, doctor does not list claude as a
    missing subdir even if <shared_dir>/claude does not exist."""
    cfg = _cfg(tmp_path)
    cfg = with_agent(cfg, "claude", enabled=False)
    # Create only the non-claude expected subdirs.
    for sub in (
        "caches/pnpm-store",
        "caches/gradle",
        "chrome-pool/slots",
        "chrome-pool/by-container",
        "jetbrains-config",
        "jetbrains-idea",
    ):
        (tmp_path / "shared" / sub).mkdir(parents=True, exist_ok=True)
    incus = _baseline_incus()
    incus.network_exists.return_value = True

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    tree = next(r for r in results if r.name == "shared_dir tree")
    assert tree.ok is True, tree.detail
    # When claude is disabled it must not be reported missing. Assert on
    # the missing-list semantics (the check passed, so nothing is missing)
    # rather than a substring of the success detail — that detail embeds
    # <shared_dir>, whose path may legitimately contain the word "claude"
    # (e.g. a checkout under /tmp/claude-*). The old `"claude" not in
    # tree.detail` false-failed in exactly that case.
    assert "missing" not in tree.detail


def test_doctor_flags_missing_claude_when_enabled(tmp_path):
    """When claude.enabled is true, doctor flags missing <shared_dir>/claude."""
    cfg = _cfg(tmp_path)  # fixture has claude.enabled: true after Task 3
    # Create only the non-claude expected subdirs.
    for sub in (
        "caches/pnpm-store",
        "caches/gradle",
        "chrome-pool/slots",
        "chrome-pool/by-container",
        "jetbrains-config",
        "jetbrains-idea",
    ):
        (tmp_path / "shared" / sub).mkdir(parents=True, exist_ok=True)
    incus = _baseline_incus()
    incus.network_exists.return_value = True

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    tree = next(r for r in results if r.name == "shared_dir tree")
    assert tree.ok is False
    assert "claude" in tree.detail


def test_doctor_flags_missing_claude_install_when_enabled(tmp_path):
    """claude.enabled and <shared_dir>/claude-install absent → flagged."""
    cfg = _cfg(tmp_path)  # fixture has claude.enabled: true
    # Create every expected subdir EXCEPT claude-install.
    for sub in (
        "caches/pnpm-store",
        "caches/gradle",
        "chrome-pool/slots",
        "chrome-pool/by-container",
        "jetbrains-config",
        "jetbrains-idea",
        "claude",
    ):
        (tmp_path / "shared" / sub).mkdir(parents=True, exist_ok=True)
    incus = _baseline_incus()
    incus.network_exists.return_value = True

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    tree = next(r for r in results if r.name == "shared_dir tree")
    assert tree.ok is False
    assert "claude-install" in tree.detail


def test_doctor_flags_missing_agent_dir(tmp_path):
    """An enabled agent's missing shared dir is reported by the tree check.

    `with_agent` does not apply presets (see its docstring), so `command`
    and `shared` must be supplied explicitly here rather than relying on
    the `codex` preset's mounts.
    """
    cfg = with_agent(
        _cfg(tmp_path),
        "codex",
        enabled=True,
        command="codex",
        shared=[{"subpath": "codex", "path": "~/.codex"}],
    )
    for sub in (
        "caches/pnpm-store",
        "caches/gradle",
        "chrome-pool/slots",
        "chrome-pool/by-container",
        "jetbrains-config",
        "jetbrains-idea",
        "claude",
        "claude-install",
    ):
        (tmp_path / "shared" / sub).mkdir(parents=True, exist_ok=True)
    incus = _baseline_incus()
    incus.network_exists.return_value = True

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    tree = next(r for r in results if r.name == "shared_dir tree")
    assert tree.ok is False
    assert "codex" in tree.detail


def test_doctor_does_not_flag_missing_jetbrains_when_disabled(tmp_path):
    """When jetbrains.enabled is false, doctor does not list jetbrains-config
    as a missing subdir even if <shared_dir>/jetbrains-config does not exist."""
    cfg = _cfg(tmp_path)
    cfg = cfg.model_copy(update={"jetbrains": cfg.jetbrains.model_copy(update={"enabled": False})})
    # Create only the non-jetbrains expected subdirs (+ claude and claude-install,
    # which the fixture has enabled, so doctor expects them too).
    for sub in (
        "caches/pnpm-store",
        "caches/gradle",
        "chrome-pool/slots",
        "chrome-pool/by-container",
        "claude",
        "claude-install",
    ):
        (tmp_path / "shared" / sub).mkdir(parents=True, exist_ok=True)
    incus = _baseline_incus()
    incus.network_exists.return_value = True

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    tree = next(r for r in results if r.name == "shared_dir tree")
    assert tree.ok is True, tree.detail
    assert "jetbrains-config" not in tree.detail


def test_doctor_flags_missing_jetbrains_when_enabled(tmp_path):
    """When jetbrains.enabled is true, doctor flags missing
    <shared_dir>/jetbrains-config."""
    cfg = _cfg(tmp_path)  # fixture has jetbrains.enabled: true
    # Create only the non-jetbrains expected subdirs.
    for sub in (
        "caches/pnpm-store",
        "caches/gradle",
        "chrome-pool/slots",
        "chrome-pool/by-container",
        "claude",
        "claude-install",
    ):
        (tmp_path / "shared" / sub).mkdir(parents=True, exist_ok=True)
    incus = _baseline_incus()
    incus.network_exists.return_value = True

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    tree = next(r for r in results if r.name == "shared_dir tree")
    assert tree.ok is False
    assert "jetbrains-config" in tree.detail


def test_doctor_flags_missing_jetbrains_idea_when_share_idea_on(tmp_path):
    """jetbrains.enabled + share_idea (default) → doctor expects
    <shared_dir>/jetbrains-idea to exist."""
    cfg = _cfg(tmp_path)  # fixture has jetbrains.enabled: true; share_idea defaults True
    # Create the other expected subdirs but NOT jetbrains-idea.
    for sub in (
        "caches/pnpm-store",
        "caches/gradle",
        "chrome-pool/slots",
        "chrome-pool/by-container",
        "jetbrains-config",
        "claude",
        "claude-install",
    ):
        (tmp_path / "shared" / sub).mkdir(parents=True, exist_ok=True)
    incus = _baseline_incus()
    incus.network_exists.return_value = True

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    tree = next(r for r in results if r.name == "shared_dir tree")
    assert tree.ok is False
    assert "jetbrains-idea" in tree.detail


def test_doctor_does_not_flag_missing_jetbrains_idea_when_share_idea_off(tmp_path):
    """share_idea=False → doctor does not expect the .idea subdir."""
    cfg = _cfg(tmp_path)
    cfg = cfg.model_copy(
        update={"jetbrains": cfg.jetbrains.model_copy(update={"share_idea": False})}
    )
    # Everything except jetbrains-idea.
    for sub in (
        "caches/pnpm-store",
        "caches/gradle",
        "chrome-pool/slots",
        "chrome-pool/by-container",
        "jetbrains-config",
        "claude",
        "claude-install",
    ):
        (tmp_path / "shared" / sub).mkdir(parents=True, exist_ok=True)
    incus = _baseline_incus()
    incus.network_exists.return_value = True

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    tree = next(r for r in results if r.name == "shared_dir tree")
    assert tree.ok is True, tree.detail
    assert "jetbrains-idea" not in tree.detail


def test_doctor_does_not_flag_missing_jetbrains_idea_when_jetbrains_disabled(tmp_path):
    """jetbrains.enabled=False → doctor does not expect any jetbrains subdir."""
    cfg = _cfg(tmp_path)
    cfg = cfg.model_copy(update={"jetbrains": cfg.jetbrains.model_copy(update={"enabled": False})})
    # Skip every jetbrains subdir.
    for sub in (
        "caches/pnpm-store",
        "caches/gradle",
        "chrome-pool/slots",
        "chrome-pool/by-container",
        "claude",
        "claude-install",
    ):
        (tmp_path / "shared" / sub).mkdir(parents=True, exist_ok=True)
    incus = _baseline_incus()
    incus.network_exists.return_value = True

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    tree = next(r for r in results if r.name == "shared_dir tree")
    assert tree.ok is True, tree.detail
    assert "jetbrains-idea" not in tree.detail


def _cfg_with_gradle_pool(tmp_path):
    """`_cfg` loads full_config.yaml, which has no `golden.stacks` and so no
    gradle cache — the pool-root tests need a config that actually pools one."""
    from jailbee.config import load_config_from_text

    return load_config_from_text(
        "golden:\n  stacks:\n    java: corretto-21\n", tmp_path / "c.yaml"
    ).model_copy(update={"shared_dir": tmp_path / "shared"})


def _pool_row(results):
    return next(r for r in results if r.name == "cache pool roots")


def test_doctor_reports_unmigrated_pool_root(tmp_path):
    cfg = _cfg_with_gradle_pool(tmp_path)
    (cfg.shared_dir / "caches" / "gradle" / "caches").mkdir(parents=True)

    results = _check_pool_roots(cfg)

    row = _pool_row(results)
    assert row.ok is False
    assert "pre-pooling cache" in row.detail
    assert "gradle" in row.detail
    assert "jailbee apply" in row.detail


def test_doctor_advises_apply_not_init_for_an_uncreated_pool_root(tmp_path):
    """A pool root that does not exist yet, or exists but is empty, is not
    "unmigrated" — and folding its `slots` subdir into the generic
    `shared_dir tree` row advised `jailbee init`, which errors once profiles
    exist. On every upgrade path the fix is `jailbee apply`."""
    cfg = _cfg_with_gradle_pool(tmp_path)
    (cfg.shared_dir / "caches" / "gradle").mkdir(parents=True)  # empty root

    results = _check_pool_roots(cfg)

    row = _pool_row(results)
    assert row.ok is False
    assert "layout not created" in row.detail
    assert "jailbee apply" in row.detail
    assert "jailbee init" not in row.detail


def test_doctor_pool_row_is_ok_once_the_layout_exists(tmp_path):
    from jailbee.pool import ensure_pools

    cfg = _cfg_with_gradle_pool(tmp_path)
    ensure_pools(cfg)

    row = _pool_row(_check_pool_roots(cfg))
    assert row.ok is True
    assert "gradle" in row.detail
    # ...and `run_checks` actually emits it, so the row is wired in.
    assert _pool_row(run_checks(cfg, _baseline_incus())).ok is True


def test_doctor_pool_row_absent_when_nothing_is_pooled(tmp_path):
    from tests.conftest import make_cfg

    cfg = make_cfg(tmp_path, shared_dir=tmp_path / "shared", chrome={"enabled": False})
    assert _check_pool_roots(cfg) == []


def test_doctor_pool_reserved_entries_match_the_migrator(tmp_path):
    """doctor classifies a pool root by `pool.RESERVED_ENTRIES` — the same
    set `ensure_pool_dirs` migrates by. Re-spelling it inline let the two
    drift, and doctor's report would then contradict what `apply` does."""
    import jailbee.pool as pool_mod

    cfg = _cfg_with_gradle_pool(tmp_path)
    pool_mod.ensure_pools(cfg)
    for entry in pool_mod.RESERVED_ENTRIES:
        assert (cfg.shared_dir / "caches" / "gradle" / entry).exists()
    assert _pool_row(_check_pool_roots(cfg)).ok is True


# ---------- github integration


def test_check_github_skipped_when_disabled(tmp_path):
    from jailbee.doctor import _check_github
    from tests.conftest import make_cfg

    cfg = make_cfg(tmp_path, github={"enabled": False})
    assert _check_github(cfg) == []


def test_check_github_info_when_prefix_absent_from_map(tmp_path):
    from jailbee.doctor import _check_github
    from tests.conftest import make_cfg

    cfg = make_cfg(
        tmp_path,
        container_prefix="some-other-repo",
        github={"enabled": True, "api_tokens": {"sampleapp": "github_pat_xxx"}},
    )
    results = _check_github(cfg)
    assert len(results) == 1
    assert results[0].ok is True
    assert "no token configured" in results[0].detail
    assert "github_pat_xxx" not in results[0].detail


def _set_global_yaml_perms(monkeypatch, tmp_path, mode: int) -> Path:
    fake_home = tmp_path / "fakehome"
    (fake_home / ".config" / "jailbee").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    gy = fake_home / ".config" / "jailbee" / "global.yaml"
    gy.write_text("# placeholder")
    gy.chmod(mode)
    return gy


def test_check_github_fine_grained_token_ok(tmp_path, monkeypatch):
    from jailbee.doctor import _check_github
    from tests.conftest import make_cfg

    _set_global_yaml_perms(monkeypatch, tmp_path, 0o600)
    cfg = make_cfg(
        tmp_path,
        container_prefix="sampleapp",
        github={
            "enabled": True,
            "api_tokens": {"sampleapp": "github_pat_xxx"},
        },
    )
    results = _check_github(cfg)
    names = {r.name: r for r in results}
    assert names["github global.yaml perms"].ok is True
    assert names["github global.yaml perms"].detail == "0600"
    assert names["github token non-empty"].ok is True
    assert names["github token shape"].ok is True
    assert names["github token shape"].detail == "fine-grained PAT"
    permissions = names["github token permissions"]
    assert permissions.ok is True
    assert "read-only" in permissions.detail
    assert "cannot verify" in permissions.detail
    assert "github_pat_xxx" not in permissions.detail


def test_check_github_permissions_info_shown_for_any_nonempty_token(tmp_path, monkeypatch):
    from jailbee.doctor import _check_github
    from tests.conftest import make_cfg

    _set_global_yaml_perms(monkeypatch, tmp_path, 0o600)
    cfg = make_cfg(
        tmp_path,
        container_prefix="sampleapp",
        github={
            "enabled": True,
            "api_tokens": {"sampleapp": "ghp_classic_token_value"},
        },
    )
    results = _check_github(cfg)
    names = {r.name: r for r in results}
    permissions = names["github token permissions"]
    assert permissions.ok is True
    assert "read-only" in permissions.detail
    assert "cannot verify" in permissions.detail
    assert "ghp_classic_token_value" not in permissions.detail


def test_check_github_classic_pat_warns(tmp_path, monkeypatch):
    from jailbee.doctor import _check_github
    from tests.conftest import make_cfg

    _set_global_yaml_perms(monkeypatch, tmp_path, 0o600)
    cfg = make_cfg(
        tmp_path,
        container_prefix="sampleapp",
        github={
            "enabled": True,
            "api_tokens": {"sampleapp": "ghp_classic_token_value"},
        },
    )
    results = _check_github(cfg)
    shape = next(r for r in results if r.name == "github token shape")
    assert shape.ok is False
    assert "classic PAT" in shape.detail
    assert "ghp_classic_token_value" not in shape.detail


def test_check_github_unknown_shape_warns(tmp_path, monkeypatch):
    from jailbee.doctor import _check_github
    from tests.conftest import make_cfg

    _set_global_yaml_perms(monkeypatch, tmp_path, 0o600)
    cfg = make_cfg(
        tmp_path,
        container_prefix="sampleapp",
        github={
            "enabled": True,
            "api_tokens": {"sampleapp": "weird_prefix_token"},
        },
    )
    results = _check_github(cfg)
    shape = next(r for r in results if r.name == "github token shape")
    assert shape.ok is False
    assert "unknown token format" in shape.detail
    assert "weird_prefix_token" not in shape.detail


def test_check_github_insecure_global_perms(tmp_path, monkeypatch):
    from jailbee.doctor import _check_github
    from tests.conftest import make_cfg

    _set_global_yaml_perms(monkeypatch, tmp_path, 0o644)
    cfg = make_cfg(
        tmp_path,
        container_prefix="sampleapp",
        github={
            "enabled": True,
            "api_tokens": {"sampleapp": "github_pat_xxx"},
        },
    )
    results = _check_github(cfg)
    perms = next(r for r in results if r.name == "github global.yaml perms")
    assert perms.ok is False
    assert "insecure perms" in perms.detail


def test_check_github_reports_the_local_file_perms(tmp_path, monkeypatch):
    from pydantic import SecretStr

    from jailbee.config.local_layer import local_config_path
    from jailbee.config.models_agents import GithubConfig
    from jailbee.doctor import _check_github
    from tests.conftest import make_cfg

    _set_global_yaml_perms(monkeypatch, tmp_path, 0o600)
    cfg = make_cfg(tmp_path, container_prefix="sampleapp").model_copy(
        update={"github": GithubConfig(enabled=True, token=SecretStr("ghp_local"))}
    )
    path = local_config_path(cfg.container_prefix)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("github:\n  token: ghp_local\n")
    path.chmod(0o644)

    results = _check_github(cfg)
    perms = next(r for r in results if r.name == "github local config perms")
    assert not perms.ok
    assert f"chmod 600 {path}" in perms.detail
    assert all("ghp_local" not in r.detail for r in results)


# ---- egress pool checks ----


def test_doctor_pool_check_timer_inactive(tmp_path: Path, mocker) -> None:
    from jailbee.doctor import _check_egress_pool

    cfg = _cfg(tmp_path)
    mocker.patch(
        "jailbee.doctor.subprocess.run",
        return_value=mocker.Mock(stdout="inactive\n", returncode=3),
    )
    fake_session = mocker.MagicMock()
    fake_session.__enter__.return_value = fake_session
    fake_session.get.return_value = None
    fake_session.exec.return_value.all.return_value = []
    mocker.patch("jailbee.doctor.Session", return_value=fake_session)
    mocker.patch("jailbee.doctor.get_engine")

    results = _check_egress_pool(cfg)
    timer_check = next(r for r in results if "timer" in r.name)
    assert timer_check.ok is False
    assert "inactive" in timer_check.detail


def _pool_session(mocker) -> None:
    """Stub out the DB half of `_check_egress_pool` — the unit checks run first
    and are all this file's timer/binary tests care about."""
    fake_session = mocker.MagicMock()
    fake_session.__enter__.return_value = fake_session
    fake_session.get.return_value = None
    fake_session.exec.return_value.all.return_value = []
    mocker.patch("jailbee.doctor.Session", return_value=fake_session)
    mocker.patch("jailbee.doctor.get_engine")


def _systemctl(mocker, *, active: str = "active", exec_start: str = "") -> None:
    """Answer `is-active` and `show --property=ExecStart` separately."""

    def run(cmd, *a, **k):
        if "show" in cmd:
            return mocker.Mock(stdout=exec_start, returncode=0)
        return mocker.Mock(stdout=f"{active}\n", returncode=0 if active == "active" else 3)

    mocker.patch("jailbee.doctor.subprocess.run", side_effect=run)


def _jailbee_on_path(path: str | None):
    """Patch `which` as a context manager, never through `mocker`.

    `jailbee.doctor.shutil` is the global shutil module, so this is a
    process-wide patch, and the autouse `incus_on_path` fixture holds one of
    its own. A `mocker.patch` here would be undone *after* that fixture's
    context exits — wrong order, leaving `which` patched for the rest of the
    session and breaking tests that shell out later (see the same note at the
    bottom of this file).
    """
    return patch("jailbee.doctor.shutil.which", return_value=path)


def test_doctor_flags_a_timer_unit_running_a_different_jailbee(tmp_path: Path, mocker) -> None:
    """The unit freezes `which jailbee` at install time and is only rewritten
    when its content changes, so a stale path keeps running old code every
    minute — unprompted, and with the TTL auto-revert riding along."""
    from jailbee.doctor import _check_egress_pool

    cfg = _cfg(tmp_path)
    _systemctl(
        mocker,
        exec_start="{ path=/old/venv/bin/jailbee ; argv[]=/old/venv/bin/jailbee net refresh }",
    )
    _pool_session(mocker)

    with _jailbee_on_path("/home/u/.local/bin/jailbee"):
        results = _check_egress_pool(cfg)

    check = next(r for r in results if r.name == "net refresh binary")
    assert check.ok is False
    assert "/old/venv/bin/jailbee" in check.detail
    assert "/home/u/.local/bin/jailbee" in check.detail
    assert "jailbee init" in check.detail


def test_doctor_accepts_a_timer_unit_running_the_jailbee_on_path(tmp_path: Path, mocker) -> None:
    from jailbee.doctor import _check_egress_pool

    cfg = _cfg(tmp_path)
    bin_path = str(tmp_path / "bin" / "jailbee")
    _systemctl(mocker, exec_start=f"{{ path={bin_path} ; argv[]={bin_path} net refresh }}")
    _pool_session(mocker)

    with _jailbee_on_path(bin_path):
        results = _check_egress_pool(cfg)

    check = next(r for r in results if r.name == "net refresh binary")
    assert check.ok is True
    assert bin_path in check.detail


def test_doctor_omits_the_binary_check_when_the_unit_is_absent(tmp_path: Path, mocker) -> None:
    """No unit, no second failure: the timer check above already reports it
    and names the same fix, and doctor's exit code should not be argued twice
    from one cause."""
    from jailbee.doctor import _check_egress_pool

    cfg = _cfg(tmp_path)
    _systemctl(mocker, active="inactive", exec_start="")
    _pool_session(mocker)

    with _jailbee_on_path("/home/u/.local/bin/jailbee"):
        results = _check_egress_pool(cfg)

    assert [r for r in results if r.name == "net refresh binary"] == []
    assert next(r for r in results if "timer" in r.name).ok is False


def test_doctor_omits_the_binary_check_when_jailbee_is_not_on_path(tmp_path: Path, mocker) -> None:
    """Nothing to compare against — a `uv run` dev invocation with no global
    install must not be reported as a broken unit."""
    from jailbee.doctor import _check_egress_pool

    cfg = _cfg(tmp_path)
    _systemctl(
        mocker,
        exec_start="{ path=/home/u/.local/bin/jailbee ; argv[]=/home/u/.local/bin/jailbee }",
    )
    _pool_session(mocker)

    with _jailbee_on_path(None):
        results = _check_egress_pool(cfg)

    assert [r for r in results if r.name == "net refresh binary"] == []


# ---- kernel keyring quota check ----


def _write_keyring_proc(
    tmp_path: Path,
    maxkeys: int,
    uid_line: str | None,
) -> tuple[Path, Path]:
    """Fabricate /proc/sys/kernel/keys/maxkeys and /proc/key-users files."""
    mk = tmp_path / "maxkeys"
    mk.write_text(f"{maxkeys}\n")
    ku = tmp_path / "key-users"
    body = "    0:   773 772/772 253/1000000 5610/25000000\n"
    if uid_line is not None:
        body += uid_line + "\n"
    ku.write_text(body)
    return mk, ku


def test_keyring_check_returns_empty_when_proc_missing(tmp_path: Path) -> None:
    from jailbee.doctor import _check_kernel_keyring

    results = _check_kernel_keyring(
        maxkeys_path=tmp_path / "nope_maxkeys",
        key_users_path=tmp_path / "nope_key_users",
    )
    assert results == []


def test_keyring_check_flags_low_maxkeys(tmp_path: Path) -> None:
    from jailbee.doctor import _check_kernel_keyring

    mk, ku = _write_keyring_proc(
        tmp_path,
        maxkeys=200,
        uid_line="1000000:    50 50/50 50/200 500/20000",
    )
    results = _check_kernel_keyring(maxkeys_path=mk, key_users_path=ku)
    assert len(results) == 1
    assert results[0].ok is False
    assert "maxkeys=200" in results[0].detail
    assert "disk quota exceeded" in results[0].detail
    assert "/etc/sysctl.d/99-jailbee-keys.conf" in results[0].detail
    assert "kernel.keys.maxkeys=2000" in results[0].detail


def test_keyring_check_flags_high_uid_usage(tmp_path: Path) -> None:
    """maxkeys is fine, but uid 1000000 already at 199/200 → warn."""
    from jailbee.doctor import _check_kernel_keyring

    mk, ku = _write_keyring_proc(
        tmp_path,
        maxkeys=2000,
        uid_line="1000000:   199 199/199 199/200 6151/20000",
    )
    results = _check_kernel_keyring(maxkeys_path=mk, key_users_path=ku)
    assert len(results) == 1
    assert results[0].ok is False
    assert "199/200" in results[0].detail
    assert "1000000" in results[0].detail
    assert "/etc/sysctl.d/99-jailbee-keys.conf" in results[0].detail


def test_keyring_check_passes_when_usage_low(tmp_path: Path) -> None:
    from jailbee.doctor import _check_kernel_keyring

    mk, ku = _write_keyring_proc(
        tmp_path,
        maxkeys=2000,
        uid_line="1000000:    30 30/30 30/2000 500/200000",
    )
    results = _check_kernel_keyring(maxkeys_path=mk, key_users_path=ku)
    assert len(results) == 1
    assert results[0].ok is True
    assert "30/2000" in results[0].detail


def test_keyring_check_passes_when_no_mapped_root_entry(tmp_path: Path) -> None:
    """No uid 1000000 line (no containers started yet) is fine if maxkeys is high enough."""
    from jailbee.doctor import _check_kernel_keyring

    mk, ku = _write_keyring_proc(tmp_path, maxkeys=2000, uid_line=None)
    results = _check_kernel_keyring(maxkeys_path=mk, key_users_path=ku)
    assert len(results) == 1
    assert results[0].ok is True
    assert "no uid 1000000 entry" in results[0].detail


def test_keyring_check_tolerates_malformed_lines(tmp_path: Path) -> None:
    """Garbage lines in /proc/key-users do not crash the parser."""
    from jailbee.doctor import _check_kernel_keyring

    mk = tmp_path / "maxkeys"
    mk.write_text("2000\n")
    ku = tmp_path / "key-users"
    ku.write_text(
        "garbage line without colon\n"
        "notanumber:  1 1/1 1/200 9/20000\n"
        "1000000:   50 50/50 50/2000 500/200000\n"
    )
    results = _check_kernel_keyring(maxkeys_path=mk, key_users_path=ku)
    assert len(results) == 1
    assert results[0].ok is True
    assert "50/2000" in results[0].detail


def test_keyring_check_handles_unparseable_maxkeys(tmp_path: Path) -> None:
    """A corrupt /proc/sys/kernel/keys/maxkeys is silently skipped."""
    from jailbee.doctor import _check_kernel_keyring

    mk = tmp_path / "maxkeys"
    mk.write_text("not a number\n")
    ku = tmp_path / "key-users"
    ku.write_text("1000000:   50 50/50 50/2000 500/200000\n")
    results = _check_kernel_keyring(maxkeys_path=mk, key_users_path=ku)
    assert results == []


def test_run_checks_includes_keyring_when_proc_available(tmp_path: Path, monkeypatch) -> None:
    """run_checks wires _check_kernel_keyring in and reports its result."""
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.return_value = True
    incus.list_containers.return_value = []

    mk, ku = _write_keyring_proc(
        tmp_path,
        maxkeys=2000,
        uid_line="1000000:    30 30/30 30/2000 500/200000",
    )
    monkeypatch.setattr("jailbee.doctor._KERNEL_KEYS_MAXKEYS", mk)
    monkeypatch.setattr("jailbee.doctor._KERNEL_KEY_USERS", ku)

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    keyring = [r for r in results if r.name == "kernel keyring quota"]
    assert len(keyring) == 1
    assert keyring[0].ok is True


def test_run_checks_omits_keyring_when_proc_unavailable(tmp_path: Path, monkeypatch) -> None:
    """When /proc keyring files are missing, the check is silently skipped."""
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.return_value = True
    incus.list_containers.return_value = []

    monkeypatch.setattr("jailbee.doctor._KERNEL_KEYS_MAXKEYS", tmp_path / "missing_mk")
    monkeypatch.setattr("jailbee.doctor._KERNEL_KEY_USERS", tmp_path / "missing_ku")

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    assert not any(r.name == "kernel keyring quota" for r in results)


def test_doctor_pool_check_recent_refresh_ok(tmp_path: Path, mocker) -> None:
    from datetime import UTC, datetime, timedelta

    from jailbee.db.models import PoolIP, RefreshState
    from jailbee.doctor import _check_egress_pool

    cfg = _cfg(tmp_path)
    mocker.patch(
        "jailbee.doctor.subprocess.run",
        return_value=mocker.Mock(stdout="active\n", returncode=0),
    )

    now = datetime.now(UTC)
    fake_session = mocker.MagicMock()
    fake_session.__enter__.return_value = fake_session
    fake_session.get.return_value = RefreshState(
        container_prefix=cfg.container_prefix,
        last_refresh_at=now - timedelta(seconds=30),
        last_refresh_status="ok",
    )
    fake_session.exec.return_value.all.return_value = [
        PoolIP(
            container_prefix=cfg.container_prefix,
            hostname="github.com",
            ip="1.1.1.1",
            first_seen=now,
            last_seen=now,
        ),
    ]
    mocker.patch("jailbee.doctor.Session", return_value=fake_session)
    mocker.patch("jailbee.doctor.get_engine")

    results = _check_egress_pool(cfg)
    refresh_check = next(r for r in results if "last refresh" in r.name)
    assert refresh_check.ok is True


# ---- legacy repo config: the one pre-1.0 compatibility left after 1.1.0 ----


def _legacy_config(results):
    return next(r for r in results if r.name == "legacy repo config")


def test_doctor_flags_a_repo_still_reading_dot_gie(tmp_path, mocker, make_cfg):
    from jailbee.doctor import run_checks

    repo = tmp_path / "repo"
    (repo / ".gie").mkdir(parents=True)
    (repo / ".gie" / "config.yaml").write_text("# legacy config\n")

    check = _legacy_config(run_checks(make_cfg(repo), mocker.MagicMock()))

    assert check.ok is False
    # The fix is a `git mv` the user runs, and the deadline is the only
    # reason to run it now rather than later — both belong in the detail.
    assert "git mv .gie .jailbee" in check.detail
    assert "2.0.0" in check.detail


def test_doctor_is_happy_when_the_repo_uses_dot_jailbee(tmp_path, mocker, make_cfg):
    from jailbee.doctor import run_checks

    assert _legacy_config(run_checks(make_cfg(tmp_path / "repo"), mocker.MagicMock())).ok is True


def test_doctor_checks_the_legacy_config_without_incus(tmp_path, mocker, make_cfg):
    """The check must not sit behind the `incus` gate.

    Its predecessor inspected pre-1.0 *host* state and so needed the binary.
    What is left is a file test on the repo, and a host without Incus is
    exactly where a stale `.gie/` is most likely to go unnoticed — doctor
    reports plenty of red there already, and this line must still be one of
    them rather than silently vanishing.
    """
    from jailbee.doctor import run_checks

    repo = tmp_path / "repo"
    (repo / ".gie").mkdir(parents=True)
    (repo / ".gie" / "config.yaml").write_text("# legacy config\n")

    # A `with` block, not `mocker.patch`: `jailbee.doctor.shutil` is the global
    # shutil module, so this patches `shutil.which` process-wide, and mocker
    # would undo it at fixture teardown — after the autouse `incus_on_path`
    # context exits, i.e. in the wrong order, leaving `which` patched for the
    # rest of the session. That broke two unrelated tests in
    # tests/test_maintenance.py, which run later and shell out to `du`.
    with patch("jailbee.doctor.shutil.which", return_value=None):
        check = _legacy_config(run_checks(make_cfg(repo), mocker.MagicMock()))

    assert check.ok is False
    assert "git mv .gie .jailbee" in check.detail


# ---- graphical session: Wayland is the only session GUI passthrough works on ----


def _graphical_session(results):
    return next(r for r in results if r.name == "graphical session")


def test_doctor_passes_the_graphical_check_on_wayland(tmp_path, monkeypatch, make_cfg, mocker):
    from jailbee.doctor import run_checks

    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("DISPLAY", ":0")  # a Wayland session may set both

    check = _graphical_session(run_checks(make_cfg(tmp_path / "repo"), mocker.MagicMock()))
    assert check.ok is True
    assert check.detail == "Wayland"


def test_doctor_fails_the_graphical_check_on_a_bare_x11_session(
    tmp_path, monkeypatch, make_cfg, mocker
):
    """The regression this guards: an X11 session used to report a green
    'graphical session: X11'. Only the compositor's own socket is passed
    into containers, so `jailbee ide` starts and never opens a window —
    the check must say so instead of implying it will work."""
    from jailbee.doctor import run_checks

    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("DISPLAY", ":0")

    check = _graphical_session(run_checks(make_cfg(tmp_path / "repo"), mocker.MagicMock()))
    assert check.ok is False
    assert "X11" in check.detail
    assert "will not display" in check.detail


def test_doctor_fails_the_graphical_check_with_no_session_at_all(
    tmp_path, monkeypatch, make_cfg, mocker
):
    from jailbee.doctor import run_checks

    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("DISPLAY", raising=False)

    check = _graphical_session(run_checks(make_cfg(tmp_path / "repo"), mocker.MagicMock()))
    assert check.ok is False
    assert "WAYLAND_DISPLAY" in check.detail


# ---- loose bridge: present is not the same as carrying traffic ----


def _bridge_check(results, bridge="jailbee-loose"):
    return next((r for r in results if r.name == f"network {bridge} reachability"), None)


def _healthy_bridge(incus, gateway="10.165.192.1/24"):
    """Point a mock daemon at a bridge whose probes all succeed."""
    incus.network_get.return_value = gateway
    incus.network_acl_show.return_value = ""
    incus.exec.return_value = "0\n"
    return incus


def _running(name, profiles, ipv4=None):
    addresses = [{"family": "inet", "scope": "global", "address": ipv4}] if ipv4 else []
    return {
        "name": name,
        "status": "Running",
        "profiles": profiles,
        "state": {"network": {"eth0": {"addresses": addresses}}},
    }


def test_doctor_flags_a_loose_bridge_that_hands_out_no_addresses(tmp_path, make_cfg, mocker):
    """The gap this closes: `doctor` called the bridge "present" while a host
    firewall dropped DHCP to it, so containers had IPv6 and no IPv4 and the
    only visible symptom was apt failing to resolve, ten minutes later."""
    from jailbee.doctor import run_checks

    cfg = make_cfg(tmp_path / "repo")
    incus = mocker.MagicMock()
    incus.list_containers.return_value = [
        _running("jailbee-registry-mirror", ["default", "jailbee-registry-mirror-profile"]),
        _running("app-feat", [f"{cfg.container_prefix}-net-loose"]),
    ]

    check = _bridge_check(run_checks(cfg, incus))

    assert check is not None
    assert check.ok is False
    assert "jailbee-registry-mirror" in check.detail and "app-feat" in check.detail
    assert "firewall" in check.detail
    assert "udp --dport 67" in check.detail


def test_doctor_passes_when_the_loose_bridge_addresses_a_container(tmp_path, make_cfg, mocker):
    from jailbee.doctor import run_checks

    cfg = make_cfg(tmp_path / "repo")
    incus = mocker.MagicMock()
    incus.list_containers.return_value = [
        _running("jailbee-registry-mirror", ["default"], ipv4="10.165.192.2"),
    ]
    _healthy_bridge(incus)

    check = _bridge_check(run_checks(cfg, incus))

    assert check is not None
    assert check.ok is True
    # The detail has to name what was actually proven, not just "ok": the
    # three openings fail independently and pass for different reasons.
    assert "IPv4 on 1/1" in check.detail
    assert "tcp/53 to 10.165.192.1 ok" in check.detail


def test_doctor_stays_silent_when_nothing_runs_on_the_loose_bridge(tmp_path, make_cfg, mocker):
    """No evidence must not become a verdict: an empty bridge is the normal
    state on a host that has not switched anything to loose mode."""
    from jailbee.doctor import run_checks

    cfg = make_cfg(tmp_path / "repo")
    incus = mocker.MagicMock()
    incus.list_containers.return_value = [
        {
            "name": "app-feat",
            "status": "Running",
            "profiles": [f"{cfg.container_prefix}-net-strict"],
        },
        {"name": "app-old", "status": "Stopped", "profiles": [f"{cfg.container_prefix}-net-loose"]},
    ]

    assert _bridge_check(run_checks(cfg, incus)) is None


def test_run_checks_reports_the_resolved_upstream_remote(make_cfg, tmp_path):
    """Detection is invisible unless doctor says what it landed on."""
    repo = tmp_path / "with-git"
    repo.mkdir()
    (repo / ".git").mkdir()
    cfg = make_cfg(repo, upstream_remote="public", default_branch="dev")
    incus = _baseline_incus()
    incus.network_exists.return_value = True
    incus.list_containers.return_value = []

    with (
        patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING),
        patch("jailbee.doctor.detect_upstream_remote", return_value="public"),
    ):
        results = run_checks(cfg, incus)

    checks = [r for r in results if r.name == "upstream remote"]
    assert len(checks) == 1
    assert checks[0].ok is True
    assert "public" in checks[0].detail
    assert "dev" in checks[0].detail


def test_run_checks_flags_an_unresolvable_upstream_remote(make_cfg, tmp_path):
    """Several remotes and no signal picking one: jailbee falls back to the
    literal `origin`, which is a guess, so say so rather than look healthy."""
    repo = tmp_path / "with-git"
    repo.mkdir()
    (repo / ".git").mkdir()
    cfg = make_cfg(repo)
    incus = _baseline_incus()
    incus.network_exists.return_value = True
    incus.list_containers.return_value = []

    with (
        patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING),
        patch("jailbee.doctor.detect_upstream_remote", return_value=None),
    ):
        results = run_checks(cfg, incus)

    checks = [r for r in results if r.name == "upstream remote"]
    assert len(checks) == 1
    assert checks[0].ok is False
    assert "remote.pushDefault" in checks[0].detail


def test_run_checks_skips_the_upstream_remote_check_without_a_git_repo(make_cfg, tmp_path):
    """Nothing to resolve, and the missing-.git note already covers it."""
    repo = tmp_path / "plain"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = _baseline_incus()
    incus.network_exists.return_value = True
    incus.list_containers.return_value = []

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    assert not any(r.name == "upstream remote" for r in results)


def test_doctor_reports_missing_incus_binary_instead_of_crashing(tmp_path):
    """No `incus` on PATH is the state doctor exists to report, not to die on.

    Before, the binary check recorded a failure and then the very next check
    called through to the CLI anyway, so `jailbee doctor` on a host that had
    not installed Incus yet ended in a raw FileNotFoundError traceback — the
    recorded failure never reached the user.
    """
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()

    with patch("jailbee.doctor.shutil.which", return_value=None):
        results = run_checks(cfg, incus)

    binary = next(r for r in results if r.name == "incus binary")
    assert binary.ok is False
    assert "PATH" in binary.detail

    # The dependent checks did not merely fail — they never touched Incus.
    incus.profile_exists.assert_not_called()
    incus.network_acl_exists.assert_not_called()
    incus.network_exists.assert_not_called()
    incus.list_containers.assert_not_called()
    assert [r for r in results if r.name.startswith("profile ")] == []

    # ...and the report says so once, not once per check it could not run.
    skipped = [r for r in results if "skipped" in r.detail]
    assert len(skipped) == 1

    # Host-side checks that need no daemon still run, so one missing
    # prerequisite does not blank out the rest of the diagnosis.
    assert any(r.name == "shared_dir tree" for r in results)
    assert any(r.name == "container_user uid/gid" for r in results)


def test_doctor_reports_missing_port_forwards(tmp_path):
    from jailbee.config import HostPort
    from jailbee.lifecycle import ContainerInfo

    cfg = _cfg(tmp_path).model_copy(update={"host_ports": [HostPort(name="adb", port=5037)]})
    incus = _baseline_incus()
    infos = [
        ContainerInfo(
            name="app-a",
            state="Running",
            network="strict",
            ip=None,
            memory_limit=None,
            repo=cfg.container_prefix,
        )
    ]

    with (
        patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING),
        patch("jailbee.lifecycle.list_containers", return_value=infos),
        patch("jailbee.ports.list_forwards", return_value={"app-a": []}),
    ):
        results = run_checks(cfg, incus)

    check = [r for r in results if r.name == "port forwards"]
    assert len(check) == 1
    assert check[0].ok is False
    assert "port-cfg-adb" in check[0].detail
    assert "jailbee apply" in check[0].detail


def test_doctor_is_happy_when_forwards_are_attached(tmp_path):
    from jailbee.config import HostPort
    from jailbee.lifecycle import ContainerInfo
    from jailbee.ports import parse_device

    cfg = _cfg(tmp_path).model_copy(update={"host_ports": [HostPort(name="adb", port=5037)]})
    incus = _baseline_incus()
    infos = [
        ContainerInfo(
            name="app-a",
            state="Running",
            network="strict",
            ip=None,
            memory_limit=None,
            repo=cfg.container_prefix,
        )
    ]
    attached = [
        parse_device(
            "port-cfg-adb",
            {
                "type": "proxy",
                "bind": "instance",
                "listen": "tcp:127.0.0.1:5037",
                "connect": "tcp:127.0.0.1:5037",
            },
        )
    ]

    with (
        patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING),
        patch("jailbee.lifecycle.list_containers", return_value=infos),
        patch("jailbee.ports.list_forwards", return_value={"app-a": attached}),
    ):
        results = run_checks(cfg, incus)

    check = [r for r in results if r.name == "port forwards"]
    assert len(check) == 1
    assert check[0].ok is True


def test_doctor_omits_the_port_check_without_host_ports(tmp_path):
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    assert [r for r in results if r.name == "port forwards"] == []


def test_doctor_skips_the_port_check_without_incus_too(tmp_path):
    """The port-forward check needs the `incus` binary like every other
    daemon-dependent check — it must not run standalone when `incus` is
    missing, nor add a second "skipped" line beyond the one every other
    Incus-dependent check already shares.
    """
    from jailbee.config import HostPort

    cfg = _cfg(tmp_path).model_copy(update={"host_ports": [HostPort(name="adb", port=5037)]})
    incus = _baseline_incus()

    with patch("jailbee.doctor.shutil.which", return_value=None):
        results = run_checks(cfg, incus)

    assert [r for r in results if r.name == "port forwards"] == []
    skipped = [r for r in results if "skipped" in r.detail]
    assert len(skipped) == 1
    assert "port forwards" in skipped[0].detail


# ---- Docker seed state: configured seed health ----


def test_docker_seed_doctor_ignores_unconfigured_seed(make_cfg, tmp_path, mocker):
    from jailbee.doctor import _check_docker_seed

    cfg = make_cfg(tmp_path)
    get_engine = mocker.patch("jailbee.doctor.get_engine")

    assert _check_docker_seed(cfg, _baseline_incus()) is None
    get_engine.assert_not_called()


def test_docker_seed_doctor_disabled_does_not_read_database(make_cfg, tmp_path, mocker):
    from jailbee.config.models_golden import DockerSeed
    from jailbee.doctor import _check_docker_seed

    original = make_cfg(tmp_path)
    cfg = original.model_copy(
        update={
            "golden": original.golden.model_copy(update={"docker_seed": DockerSeed(enabled=False)})
        }
    )
    get_engine = mocker.patch("jailbee.doctor.get_engine")

    assert _check_docker_seed(cfg, _baseline_incus()) is None
    get_engine.assert_not_called()


def test_docker_seed_doctor_warns_when_golden_exists_without_state(make_cfg, tmp_path, mocker):
    from jailbee.config.models_golden import DockerSeed
    from jailbee.doctor import _check_docker_seed

    original = make_cfg(tmp_path)
    cfg = original.model_copy(
        update={"golden": original.golden.model_copy(update={"docker_seed": DockerSeed()})}
    )
    incus = _baseline_incus()
    incus.image_exists.return_value = True
    session = mocker.MagicMock()
    session.__enter__.return_value = session
    session.get.return_value = None
    mocker.patch("jailbee.doctor.Session", return_value=session)
    mocker.patch("jailbee.doctor.get_engine")

    row = _check_docker_seed(cfg, incus)

    assert row is not None and not row.ok
    assert "jailbee base seed" in row.detail


def test_docker_seed_doctor_does_not_warn_without_a_golden(make_cfg, tmp_path, mocker):
    from jailbee.config.models_golden import DockerSeed
    from jailbee.doctor import _check_docker_seed

    original = make_cfg(tmp_path)
    cfg = original.model_copy(
        update={"golden": original.golden.model_copy(update={"docker_seed": DockerSeed()})}
    )
    incus = _baseline_incus()
    incus.image_exists.return_value = False
    incus.exists.return_value = False
    session = mocker.MagicMock()
    session.__enter__.return_value = session
    session.get.return_value = None
    mocker.patch("jailbee.doctor.Session", return_value=session)
    mocker.patch("jailbee.doctor.get_engine")

    assert _check_docker_seed(cfg, incus) is None


@pytest.mark.parametrize(
    "outcome,expected_ok,recommends_seed",
    [("failed", False, True), ("skipped", True, False), ("seeded", True, False)],
)
def test_docker_seed_doctor_reports_stored_outcome(
    make_cfg, tmp_path, mocker, outcome, expected_ok, recommends_seed
):
    from datetime import UTC, datetime

    from jailbee.config.models_golden import DockerSeed
    from jailbee.db.models import GoldenSeedState
    from jailbee.doctor import _check_docker_seed

    original = make_cfg(tmp_path)
    cfg = original.model_copy(
        update={"golden": original.golden.model_copy(update={"docker_seed": DockerSeed()})}
    )
    session = mocker.MagicMock()
    session.__enter__.return_value = session
    session.get.return_value = GoldenSeedState(
        alias=cfg.golden.alias,
        container_prefix=cfg.container_prefix,
        seeded_at=datetime.now(UTC),
        source="seed-container",
        outcome=outcome,
        image_count=0,
        size_bytes=0,
        detail="no images",
    )
    mocker.patch("jailbee.doctor.Session", return_value=session)
    mocker.patch("jailbee.doctor.get_engine")

    row = _check_docker_seed(cfg, _baseline_incus())

    assert row is not None and row.ok is expected_ok
    if outcome != "seeded":
        assert "no images" in row.detail
    assert ("jailbee base seed" in row.detail) is recommends_seed


def test_run_checks_includes_docker_seed_check(make_cfg, tmp_path, mocker):
    from jailbee.doctor import CheckResult, run_checks

    check = mocker.patch(
        "jailbee.doctor._check_docker_seed",
        return_value=CheckResult("Docker golden seed", True, "seeded"),
    )

    results = run_checks(make_cfg(tmp_path), _baseline_incus())

    assert any(row.name == "Docker golden seed" for row in results)
    check.assert_called_once()


def test_docker_seed_doctor_database_failure_is_informational(make_cfg, tmp_path, mocker):
    from jailbee.config.models_golden import DockerSeed
    from jailbee.doctor import _check_docker_seed

    original = make_cfg(tmp_path)
    cfg = original.model_copy(
        update={"golden": original.golden.model_copy(update={"docker_seed": DockerSeed()})}
    )
    mocker.patch("jailbee.doctor.Session", side_effect=RuntimeError("db locked"))
    mocker.patch("jailbee.doctor.get_engine")

    row = _check_docker_seed(cfg, _baseline_incus())

    assert row is not None and row.ok
    assert "could not be read" in row.detail


# ---- upgrade advice: `jb doctor` surfaces an owed base build / apply ----


def test_doctor_reports_pending_upgrade_actions(make_cfg, tmp_path, mocker) -> None:
    from jailbee.doctor import _check_upgrade_advice

    cfg = make_cfg(tmp_path)
    mocker.patch(
        "jailbee.upgrade.doctor_lines",
        return_value=[
            "jailbee 1.4.0 changed what `jb base build` produces:",
            "    - install.sh installs fd",
        ],
    )
    got = _check_upgrade_advice(cfg)

    assert got.ok is False
    assert "jb base build" in got.detail


def test_doctor_is_happy_when_nothing_is_pending(make_cfg, tmp_path, mocker) -> None:
    from jailbee.doctor import _check_upgrade_advice

    cfg = make_cfg(tmp_path)
    mocker.patch("jailbee.upgrade.doctor_lines", return_value=[])
    got = _check_upgrade_advice(cfg)

    assert got.ok is True


def test_doctor_upgrade_check_survives_a_broken_state_db(make_cfg, tmp_path, mocker) -> None:
    """Same rule as the CLI hint: this check may not be the thing that makes
    `jailbee doctor` crash."""
    from jailbee.doctor import _check_upgrade_advice

    cfg = make_cfg(tmp_path)
    mocker.patch("jailbee.upgrade.doctor_lines", side_effect=RuntimeError("db is locked"))
    got = _check_upgrade_advice(cfg)

    assert got.ok is True
    assert "could not be read" in got.detail


def test_doctor_upgrade_detail_preserves_the_structured_block(make_cfg, tmp_path, mocker) -> None:
    """`advice_lines` returns a header line, then indented `    - reason`
    bullets, then a `    Run ...` call-to-action — one such group per owed
    action. Flattening that into a single "; "-joined, per-line-stripped
    run-on destroys the indentation that distinguishes a bullet from a
    header, so the detail must keep the newlines and the raw indentation
    instead."""
    from jailbee.doctor import _check_upgrade_advice

    cfg = make_cfg(tmp_path)
    lines = [
        "jailbee 1.4.0 changed what `jb base build` produces:",
        "    - install.sh installs fd",
        "    - install.sh installs ripgrep",
        "    Run `jb base build` to pick this up.",
    ]
    mocker.patch("jailbee.upgrade.doctor_lines", return_value=lines)

    got = _check_upgrade_advice(cfg)

    rendered = got.detail.split("\n")
    assert rendered[0] == lines[0]
    # The bullet's leading four-space "- " indentation must survive intact,
    # not be stripped and glued onto the header with "; ".
    assert rendered[1] == "    - install.sh installs fd"
    assert rendered[2] == "    - install.sh installs ripgrep"


def test_run_checks_includes_the_upgrade_check(tmp_path, mocker) -> None:
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.return_value = True
    mocker.patch("jailbee.upgrade.doctor_lines", return_value=[])

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    names = {r.name for r in results}
    assert "upgrade actions" in names
    # The dismissal check rides alongside it, so a dismissed advisory always
    # has somewhere to surface — see `_check_dismissed_notices`.
    assert "dismissed notices" in names


# ---- post-install user setup checks (`jailbee setup`) ----


def _step(installed: bool, detail: str):
    from jailbee.setup_command import StepStatus

    return StepStatus(
        key="completions", title="shell completions", installed=installed, detail=detail
    )


def test_doctor_flags_missing_shell_completions(tmp_path: Path, mocker) -> None:
    """The step exists precisely because nothing else tells the user."""
    from jailbee.doctor import _check_user_setup

    mocker.patch("jailbee.setup_command.detect_shell", return_value="bash")
    mocker.patch(
        "jailbee.setup_command.completions_status",
        return_value=_step(False, "missing: /home/u/.local/share/bash-completion/completions/jb"),
    )
    mocker.patch("jailbee.setup_command.skills_status", return_value=_step(True, "2 in /home/u"))

    results = _check_user_setup(GlobalConfig())

    check = next(r for r in results if r.name == "shell completions")
    assert check.ok is False
    assert "jb setup" in check.detail
    assert "/home/u/.local/share/bash-completion/completions/jb" in check.detail


def test_doctor_passes_installed_shell_completions(tmp_path: Path, mocker) -> None:
    from jailbee.doctor import _check_user_setup

    mocker.patch("jailbee.setup_command.detect_shell", return_value="zsh")
    mocker.patch(
        "jailbee.setup_command.completions_status",
        return_value=_step(True, "2 scripts in /home/u/.zfunc"),
    )
    mocker.patch("jailbee.setup_command.skills_status", return_value=_step(True, "2 in /home/u"))

    results = _check_user_setup(GlobalConfig())

    check = next(r for r in results if r.name == "shell completions")
    assert check.ok is True
    assert "jb setup" not in check.detail


def test_doctor_does_not_fail_completions_on_an_unknown_shell(tmp_path: Path, mocker) -> None:
    """An exotic shell is not a misconfiguration; jailbee simply cannot help."""
    from jailbee.doctor import _check_user_setup

    mocker.patch("jailbee.setup_command.detect_shell", return_value=None)
    status = mocker.patch("jailbee.setup_command.completions_status")
    mocker.patch("jailbee.setup_command.skills_status", return_value=_step(True, "2 in /home/u"))

    results = _check_user_setup(GlobalConfig())

    check = next(r for r in results if r.name == "shell completions")
    assert check.ok is True
    assert "not detected" in check.detail
    status.assert_not_called()


def test_doctor_flags_missing_host_agent_skills(tmp_path: Path, mocker) -> None:
    from jailbee.doctor import _check_user_setup

    mocker.patch("jailbee.setup_command.detect_shell", return_value="bash")
    mocker.patch("jailbee.setup_command.completions_status", return_value=_step(True, "ok"))
    mocker.patch(
        "jailbee.setup_command.skills_status",
        return_value=_step(False, "missing in /home/u/.claude/skills: jailbee-usage"),
    )

    results = _check_user_setup(GlobalConfig())

    check = next(r for r in results if r.name == "agent skills (host)")
    assert check.ok is False
    assert "jb setup" in check.detail


def test_doctor_always_reports_the_host_skills_check(tmp_path: Path, mocker) -> None:
    """The check is host-level policy, not repo-level: it appears for every
    config, with no repo config consulted.

    Says nothing about what the probe *answers* — `skills_status` is a mock
    here, so `installed` is a truthy MagicMock either way. The opted-out
    verdict is covered end to end by
    `test_doctor_reports_an_opted_out_host_as_ok` below.
    """
    from jailbee.doctor import _check_user_setup

    mocker.patch("jailbee.setup_command.detect_shell", return_value="bash")
    mocker.patch("jailbee.setup_command.completions_status", return_value=_step(True, "ok"))
    skills = mocker.patch("jailbee.setup_command.skills_status")

    results = _check_user_setup(GlobalConfig())

    names = [r.name for r in results]
    assert "shell completions" in names
    assert "agent skills (host)" in names
    skills.assert_called_once_with(opt_in=False)


def test_doctor_reports_an_opted_out_host_as_ok(tmp_path: Path, monkeypatch, mocker) -> None:
    """End to end, no mock on the probe: an opted-out host is `ok` with a
    detail that explains itself, so `jb doctor` exits 0 and nothing nags."""
    from jailbee.doctor import _check_user_setup

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    mocker.patch("jailbee.setup_command.detect_shell", return_value="bash")
    mocker.patch("jailbee.setup_command.completions_status", return_value=_step(True, "ok"))

    results = _check_user_setup(GlobalConfig())

    check = next(r for r in results if r.name == "agent skills (host)")
    assert check.ok is True
    assert "opt-in: off" in check.detail


def test_doctor_reports_on_the_global_config_it_was_handed(tmp_path: Path, monkeypatch) -> None:
    """The injected `GlobalConfig` is what the skills row answers from — not a
    second read of `global.yaml`, which no test could point elsewhere."""
    from jailbee.doctor import _check_user_setup

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))

    opted_in = _check_user_setup(GlobalConfig(install_host_skills=True))
    opted_out = _check_user_setup(GlobalConfig(install_host_skills=False))

    detail_in = next(r for r in opted_in if r.name == "agent skills (host)").detail
    detail_out = next(r for r in opted_out if r.name == "agent skills (host)").detail
    assert "opt-in: off" in detail_out
    assert "opt-in: off" not in detail_in


def test_run_checks_includes_the_user_setup_checks(tmp_path: Path, mocker) -> None:
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    mocker.patch("jailbee.setup_command.detect_shell", return_value="bash")
    mocker.patch("jailbee.setup_command.completions_status", return_value=_step(True, "ok"))
    mocker.patch("jailbee.setup_command.skills_status", return_value=_step(True, "ok"))

    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        results = run_checks(cfg, incus)

    names = [r.name for r in results]
    assert "shell completions" in names
    assert "agent skills (host)" in names


def test_doctor_points_at_jb_setup_for_an_inactive_timer(tmp_path: Path, mocker) -> None:
    """`jailbee init` also installs it, but it is per repo and refuses to
    re-run; `jb setup` is the command that exists for exactly this."""
    from jailbee.doctor import _check_egress_pool

    _pool_session(mocker)
    _systemctl(mocker, active="inactive")

    with _jailbee_on_path("/usr/local/bin/jailbee"):
        results = _check_egress_pool(_cfg(tmp_path))

    timer = next(r for r in results if r.name == "net refresh timer")
    assert "jb setup" in timer.detail


def test_doctor_is_silent_for_a_non_group_repo(tmp_path, make_cfg):
    from jailbee.doctor import _check_claude_credentials

    cfg = make_cfg(tmp_path, claude={"enabled": True})

    assert _check_claude_credentials(cfg, GlobalConfig()) == []


def test_doctor_reports_a_shared_credential(tmp_path, make_cfg, monkeypatch):
    from jailbee.accounts import engine
    from jailbee.doctor import _check_claude_credentials

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    creds = engine.group_dir("claude", "work")
    creds.mkdir(parents=True)
    (creds / ".credentials.json").write_text("{}")
    cfg = make_cfg(tmp_path, claude={"enabled": True}, credential_group="work")
    gcfg = GlobalConfig.model_validate({"credentials": {"group": "work"}})

    results = _check_claude_credentials(cfg, gcfg)

    assert len(results) == 1
    assert results[0].ok
    assert "work" in results[0].detail


def test_doctor_flags_a_half_finished_join(tmp_path, make_cfg, monkeypatch):
    """Group dir with no credential while the repo's config home still has one
    means `jailbee apply` has not run since the group was configured."""
    from jailbee.accounts import engine
    from jailbee.doctor import _check_claude_credentials

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    shared = tmp_path / "shared"
    (shared / "claude").mkdir(parents=True)
    (shared / "claude" / ".credentials.json").write_text("{}")
    creds = engine.group_dir("claude", "work")
    creds.mkdir(parents=True)
    cfg = make_cfg(
        tmp_path,
        shared_dir=shared,
        claude={"enabled": True},
        credential_group="work",
    )
    gcfg = GlobalConfig.model_validate({"credentials": {"group": "work"}})

    results = _check_claude_credentials(cfg, gcfg)

    assert not results[0].ok
    assert "jailbee apply" in results[0].detail


def test_doctor_lists_other_group_members_but_not_self_or_outsiders(tmp_path, make_cfg):
    """`_credential_group_members` must exclude the calling repo itself and
    any repo resolving to a different group (or to none), and include a
    genuine other member of the same group.

    Rows are inserted into the real, autouse-isolated state DB
    (`_isolate_state_dir` in tests/conftest.py) rather than mocking
    `get_engine` — that fixture is what makes the query honest.
    """
    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee.db import get_engine
    from jailbee.db.models import RegisteredRepo
    from jailbee.doctor import _credential_group_members

    cfg = make_cfg(tmp_path, credential_group="work")
    gcfg = GlobalConfig.model_validate(
        {"credentials": {"group": "work", "repos": {"solo-repo": None}}}
    )
    when = datetime(2026, 8, 27, tzinfo=UTC)

    with Session(get_engine()) as s:
        # The calling repo itself — must never appear in its own listing.
        s.add(
            RegisteredRepo(
                container_prefix=cfg.container_prefix,
                repo_root=str(tmp_path),
                registered_at=when,
            )
        )
        # A genuine other member of the same group (default group "work").
        s.add(
            RegisteredRepo(
                container_prefix="other-repo",
                repo_root="/repos/other-repo",
                registered_at=when,
            )
        )
        # Opted out of the group entirely — resolves to no group.
        s.add(
            RegisteredRepo(
                container_prefix="solo-repo",
                repo_root="/repos/solo-repo",
                registered_at=when,
            )
        )
        s.commit()

    members = _credential_group_members(gcfg, "work", exclude=cfg.container_prefix)

    assert members == ["other-repo"]


def test_doctor_is_silent_when_the_pool_is_empty(tmp_path, make_cfg, monkeypatch):
    from jailbee.doctor import _check_claude_pool

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    cfg = make_cfg(tmp_path, shared_dir=tmp_path / "shared")
    assert _check_claude_pool(cfg, MagicMock(), GlobalConfig()) == []


def test_doctor_reports_the_pool_and_the_live_account(tmp_path, make_cfg, monkeypatch):
    import json

    from jailbee.accounts import engine
    from jailbee.accounts.adapters.claude import CLAUDE
    from jailbee.doctor import _check_claude_pool

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    cfg = make_cfg(tmp_path, shared_dir=tmp_path / "shared")
    store = engine.store_dir(CLAUDE)
    store.mkdir(parents=True)
    (store / "parked@x.com.json").write_text("{}", encoding="utf-8")
    home = CLAUDE.config_home(cfg)
    home.mkdir(parents=True)
    (home / ".claude.json").write_text(
        json.dumps({"oauthAccount": {"emailAddress": "live@x.com"}}), encoding="utf-8"
    )
    (home / ".credentials.json").write_text("{}", encoding="utf-8")

    results = _check_claude_pool(cfg, MagicMock(), GlobalConfig())

    assert len(results) == 1
    assert results[0].ok is True
    assert "live@x.com" in results[0].detail
    assert "1 parked" in results[0].detail


def test_doctor_flags_a_holder_with_no_live_login(tmp_path, make_cfg, monkeypatch):
    from jailbee.accounts import engine
    from jailbee.accounts.adapters.claude import CLAUDE
    from jailbee.doctor import _check_claude_pool

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    cfg = make_cfg(tmp_path, shared_dir=tmp_path / "shared")
    store = engine.store_dir(CLAUDE)
    store.mkdir(parents=True)
    (store / "parked@x.com.json").write_text("{}", encoding="utf-8")

    results = _check_claude_pool(cfg, MagicMock(), GlobalConfig())

    assert len(results) == 1
    assert results[0].ok is False
    assert "/login" in results[0].detail or "claude use" in results[0].detail


def test_doctor_reports_an_orphaned_staging_file_in_an_empty_store(tmp_path, make_cfg, monkeypatch):
    """A store holding nothing but a staging file is the one case where an
    "empty" pool is not silent: that file is a login nothing else names."""
    from jailbee.accounts import engine
    from jailbee.accounts.adapters.claude import CLAUDE
    from jailbee.doctor import _check_claude_pool

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    cfg = make_cfg(tmp_path, shared_dir=tmp_path / "shared")
    store = engine.store_dir(CLAUDE)
    store.mkdir(parents=True)
    stage = store / "orphan@x.com.json.activating"
    stage.write_text("{}", encoding="utf-8")

    results = _check_claude_pool(cfg, MagicMock(), GlobalConfig())

    assert [r.ok for r in results] == [False]
    assert str(stage) in results[0].detail
    assert "rename it to orphan@x.com.json" in results[0].detail


def test_doctor_reports_an_orphaned_staging_file_alongside_the_pool(
    tmp_path, make_cfg, monkeypatch
):
    """The orphan is reported in addition to the ordinary pool line, not
    instead of it."""
    import json

    from jailbee.accounts import engine
    from jailbee.accounts.adapters.claude import CLAUDE
    from jailbee.doctor import _check_claude_pool

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    cfg = make_cfg(tmp_path, shared_dir=tmp_path / "shared")
    store = engine.store_dir(CLAUDE)
    store.mkdir(parents=True)
    (store / "parked@x.com.json").write_text("{}", encoding="utf-8")
    stage = store / "orphan@x.com.json.activating"
    stage.write_text("{}", encoding="utf-8")
    home = CLAUDE.config_home(cfg)
    home.mkdir(parents=True)
    (home / ".claude.json").write_text(
        json.dumps({"oauthAccount": {"emailAddress": "live@x.com"}}), encoding="utf-8"
    )
    (home / ".credentials.json").write_text("{}", encoding="utf-8")

    results = _check_claude_pool(cfg, MagicMock(), GlobalConfig())

    assert len(results) == 2
    healthy = [r for r in results if r.ok]
    failed = [r for r in results if not r.ok]
    assert len(healthy) == 1
    assert "live@x.com" in healthy[0].detail
    assert len(failed) == 1
    assert str(stage) in failed[0].detail
    assert "rename it to orphan@x.com.json" in failed[0].detail


def test_doctor_reports_an_orphan_when_the_holder_has_no_live_login(
    tmp_path, make_cfg, monkeypatch
):
    """A kill between the park and the write leaves exactly this state: the
    login parked, the holder empty, and a staging file nothing else lists.
    Both facts must be reported — the orphan is not swallowed by the failure."""
    from jailbee.accounts import engine
    from jailbee.accounts.adapters.claude import CLAUDE
    from jailbee.doctor import _check_claude_pool

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    cfg = make_cfg(tmp_path, shared_dir=tmp_path / "shared")
    store = engine.store_dir(CLAUDE)
    store.mkdir(parents=True)
    (store / "parked@x.com.json").write_text("{}", encoding="utf-8")
    (store / "orphan@x.com.json.activating").write_text("{}", encoding="utf-8")

    results = _check_claude_pool(cfg, MagicMock(), GlobalConfig())

    assert any(not r.ok and "orphan@x.com.json.activating" in r.detail for r in results)
    assert any(not r.ok and "no live login" in r.detail for r in results)


def test_doctor_does_not_tell_you_to_rename_over_a_stored_login(tmp_path, make_cfg, monkeypatch):
    """The staging file's own name can be taken by the time anyone reads this:
    park a fresh login of the same account and it lands on exactly that name.
    `mv` would overwrite it silently, so the advice must not be given."""
    from jailbee.accounts import engine
    from jailbee.accounts.adapters.claude import CLAUDE
    from jailbee.doctor import _check_claude_pool

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    cfg = make_cfg(tmp_path, shared_dir=tmp_path / "shared")
    store = engine.store_dir(CLAUDE)
    store.mkdir(parents=True)
    (store / "dup@x.com.json").write_text("{}", encoding="utf-8")
    (store / "dup@x.com.json.activating").write_text("{}", encoding="utf-8")

    results = _check_claude_pool(cfg, MagicMock(), GlobalConfig())
    orphan = next(r for r in results if "activating" in r.detail)

    assert orphan.ok is False
    assert "rename it to" not in orphan.detail
    assert "already taken" in orphan.detail
    assert "dup@x.com.json" in orphan.detail


def _staged_grant(token: str) -> str:
    """A credential whose refresh-token lineage is `token`."""
    import json

    return json.dumps({"claudeAiOauth": {"accessToken": "a", "refreshToken": token}})


def test_doctor_says_a_staged_login_is_already_live_in_this_holder(tmp_path, make_cfg, monkeypatch):
    """The likeliest post-kill state: the switch died between writing the
    credential and unlinking its stage, so the grant is live *here*. Told only
    that it "may be live in another repo's holder", a careful reader checks the
    others, finds nothing, renames, and ends up with one refresh-token lineage
    in two files. Doctor has `cfg`, so it can settle this case for free."""
    from jailbee.accounts import engine
    from jailbee.accounts.adapters.claude import CLAUDE
    from jailbee.doctor import _check_claude_pool

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    cfg = make_cfg(tmp_path, shared_dir=tmp_path / "shared")
    store = engine.store_dir(CLAUDE)
    store.mkdir(parents=True)
    stage = store / "orphan@x.com.json.activating"
    stage.write_text(_staged_grant("one-lineage"), encoding="utf-8")
    home = CLAUDE.config_home(cfg)
    home.mkdir(parents=True)
    (home / ".credentials.json").write_text(_staged_grant("one-lineage"), encoding="utf-8")

    results = _check_claude_pool(cfg, MagicMock(), GlobalConfig())

    assert [r.ok for r in results] == [False]
    detail = results[0].detail
    assert "live in" in detail
    assert "delete it" in detail
    # The advice that would duplicate the lineage must not be given here.
    assert "rename it to" not in detail


def test_doctor_keeps_the_caveat_when_the_stage_is_not_the_live_login(
    tmp_path, make_cfg, monkeypatch
):
    """A different grant is still unknowable from here — but the caveat now
    names both ways it can already exist, not just the other-holder one."""
    from jailbee.accounts import engine
    from jailbee.accounts.adapters.claude import CLAUDE
    from jailbee.doctor import _check_claude_pool

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    cfg = make_cfg(tmp_path, shared_dir=tmp_path / "shared")
    store = engine.store_dir(CLAUDE)
    store.mkdir(parents=True)
    (store / "orphan@x.com.json.activating").write_text(
        _staged_grant("staged-lineage"), encoding="utf-8"
    )
    home = CLAUDE.config_home(cfg)
    home.mkdir(parents=True)
    (home / ".credentials.json").write_text(_staged_grant("other-lineage"), encoding="utf-8")

    detail = next(
        r for r in _check_claude_pool(cfg, MagicMock(), GlobalConfig()) if not r.ok
    ).detail

    assert "rename it to orphan@x.com.json" in detail
    assert "parked under another name" in detail
    assert "another repo's holder" in detail


def test_doctor_will_not_claim_an_unreadable_stage_is_the_live_login(
    tmp_path, make_cfg, monkeypatch
):
    """Unreadable is not the same as "yes". An unreadable file falls back to the caveat
    rather than telling the reader to delete a login."""
    from jailbee.accounts import engine
    from jailbee.accounts.adapters.claude import CLAUDE
    from jailbee.doctor import _check_claude_pool

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    cfg = make_cfg(tmp_path, shared_dir=tmp_path / "shared")
    store = engine.store_dir(CLAUDE)
    store.mkdir(parents=True)
    (store / "orphan@x.com.json.activating").write_text("not json", encoding="utf-8")
    home = CLAUDE.config_home(cfg)
    home.mkdir(parents=True)
    (home / ".credentials.json").write_text("not json", encoding="utf-8")

    detail = next(
        r for r in _check_claude_pool(cfg, MagicMock(), GlobalConfig()) if not r.ok
    ).detail

    assert "delete it" not in detail
    assert "rename it to orphan@x.com.json" in detail


def test_doctor_offers_a_free_name_when_the_stage_name_is_taken(tmp_path, make_cfg, monkeypatch):
    """Deleting one of two logins is a destructive answer to "which do you
    want?". Keeping both is the option that was missing."""
    from jailbee.accounts import engine
    from jailbee.accounts.adapters.claude import CLAUDE
    from jailbee.doctor import _check_claude_pool

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    cfg = make_cfg(tmp_path, shared_dir=tmp_path / "shared")
    store = engine.store_dir(CLAUDE)
    store.mkdir(parents=True)
    (store / "dup@x.com.json").write_text(_staged_grant("stored"), encoding="utf-8")
    (store / "dup@x.com.json.activating").write_text(_staged_grant("staged"), encoding="utf-8")

    detail = next(
        r for r in _check_claude_pool(cfg, MagicMock(), GlobalConfig()) if "activating" in r.detail
    ).detail

    assert "dup@x.com~<label>.json" in detail
    assert "rename it to" not in detail


def test_doctor_never_offers_to_keep_a_staged_login_already_live_here(
    tmp_path, make_cfg, monkeypatch
):
    """The same-holder case must win even when the plain name is also taken:
    telling a reader to park a live grant under a free name would give one
    refresh-token lineage two files, which is exactly the harm the
    same-holder check exists to prevent."""
    from jailbee.accounts import engine
    from jailbee.accounts.adapters.claude import CLAUDE
    from jailbee.doctor import _check_claude_pool

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    cfg = make_cfg(tmp_path, shared_dir=tmp_path / "shared")
    store = engine.store_dir(CLAUDE)
    store.mkdir(parents=True)
    (store / "dup@x.com.json").write_text(_staged_grant("other-stored"), encoding="utf-8")
    stage = store / "dup@x.com.json.activating"
    stage.write_text(_staged_grant("live-lineage"), encoding="utf-8")
    home = CLAUDE.config_home(cfg)
    home.mkdir(parents=True)
    (home / ".credentials.json").write_text(_staged_grant("live-lineage"), encoding="utf-8")

    detail = next(
        r for r in _check_claude_pool(cfg, MagicMock(), GlobalConfig()) if "activating" in r.detail
    ).detail

    assert "delete it" in detail
    assert "dup@x.com~<label>.json" not in detail
    assert "keep both" not in detail


# ---- subuid/subgid delegation for raw.idmap ----


def _write_subid_files(
    tmp_path: Path,
    subuid_lines: list[str],
    subgid_lines: list[str],
) -> tuple[Path, Path]:
    """Fabricate a pair of /etc/sub[ug]id files."""
    subuid = tmp_path / "subuid"
    subuid.write_text("".join(line + "\n" for line in subuid_lines))
    subgid = tmp_path / "subgid"
    subgid.write_text("".join(line + "\n" for line in subgid_lines))
    return subuid, subgid


def test_uid_delegation_flags_a_missing_single_id_hole(tmp_path: Path, make_cfg) -> None:
    """The reported failure: `incus admin init` writes the shifted range and
    never the one-id hole `raw.idmap` needs, so on a fresh host every
    container is created, stays STOPPED, and says so only in the LXC log."""
    from jailbee.doctor import _check_uid_delegation

    cfg = make_cfg(tmp_path / "repo")
    subuid, subgid = _write_subid_files(
        tmp_path,
        ["tuomas:100000:65536", "root:1000000:1000000000"],
        ["tuomas:100000:65536", "root:1000000:1000000000"],
    )

    check = _check_uid_delegation(cfg, subuid_path=subuid, subgid_path=subgid)

    assert check.ok is False
    assert f"does not delegate uid {cfg.container_user.uid}" in check.detail
    assert f"does not delegate gid {cfg.container_user.gid}" in check.detail
    # The symptom the user actually sees has to be in the message, or the
    # check is undiscoverable from the LXC log that sent them looking.
    assert "newuidmap" in check.detail
    assert "sudo systemctl restart incus" in check.detail
    assert f"root:{cfg.container_user.uid}:1" in check.detail


def test_uid_delegation_flags_a_missing_shifted_range(tmp_path: Path, make_cfg) -> None:
    """The hole alone starts nothing: Incus draws the rest of the namespace
    from root's delegation too."""
    from jailbee.doctor import _check_uid_delegation

    cfg = make_cfg(tmp_path / "repo")
    uid, gid = cfg.container_user.uid, cfg.container_user.gid
    subuid, subgid = _write_subid_files(tmp_path, [f"root:{uid}:1"], [f"root:{gid}:1"])

    check = _check_uid_delegation(cfg, subuid_path=subuid, subgid_path=subgid)

    assert check.ok is False
    assert "shifted namespace" in check.detail


def test_uid_delegation_passes_on_a_delegated_host(tmp_path: Path, make_cfg) -> None:
    from jailbee.doctor import _check_uid_delegation

    cfg = make_cfg(tmp_path / "repo")
    uid, gid = cfg.container_user.uid, cfg.container_user.gid
    subuid, subgid = _write_subid_files(
        tmp_path,
        ["root:1000000:1000000000", f"root:{uid}:1"],
        ["root:1000000:1000000000", f"root:{gid}:1"],
    )

    check = _check_uid_delegation(cfg, subuid_path=subuid, subgid_path=subgid)

    assert check.ok is True
    assert f"uid {uid}/gid {gid} delegated to root" in check.detail


def test_uid_delegation_accepts_a_hole_inside_a_wider_root_range(tmp_path: Path, make_cfg) -> None:
    """A separate one-id line is the documented way to get it, not the only
    one: a root range that already spans the host id authorises the same
    mapping, and flagging it would be a false failure."""
    from jailbee.doctor import _check_uid_delegation

    cfg = make_cfg(tmp_path / "repo")
    subuid, subgid = _write_subid_files(tmp_path, ["root:0:2000000"], ["root:0:2000000"])

    check = _check_uid_delegation(cfg, subuid_path=subuid, subgid_path=subgid)

    assert check.ok is True


def test_uid_delegation_flags_absent_files(tmp_path: Path, make_cfg) -> None:
    """An absent /etc/subuid is an empty delegation — decisive, not unknown."""
    from jailbee.doctor import _check_uid_delegation

    cfg = make_cfg(tmp_path / "repo")

    check = _check_uid_delegation(
        cfg,
        subuid_path=tmp_path / "nope_subuid",
        subgid_path=tmp_path / "nope_subgid",
    )

    assert check.ok is False
    assert "does not delegate" in check.detail


def test_uid_delegation_withholds_a_verdict_on_an_unreadable_file(
    tmp_path: Path, make_cfg, mocker
) -> None:
    """No evidence must not become a verdict: an unreadable file says nothing
    about the host, so the check stays green and hands over the one command
    that answers it."""
    from jailbee.doctor import _check_uid_delegation

    cfg = make_cfg(tmp_path / "repo")
    uid, gid = cfg.container_user.uid, cfg.container_user.gid
    subuid, subgid = _write_subid_files(
        tmp_path,
        ["root:1000000:1000000000", f"root:{uid}:1"],
        ["root:1000000:1000000000", f"root:{gid}:1"],
    )
    mocker.patch.object(Path, "read_text", side_effect=PermissionError("nope"))

    check = _check_uid_delegation(cfg, subuid_path=subuid, subgid_path=subgid)

    assert check.ok is True
    assert "could not read" in check.detail
    assert str(subuid) in check.detail and str(subgid) in check.detail


def test_uid_delegation_ignores_other_users_and_junk_lines(tmp_path: Path, make_cfg) -> None:
    """Only root's ranges count — incusd is what calls `newuidmap`, and a
    delegation to the host user authorises nothing for it."""
    from jailbee.doctor import _check_uid_delegation

    cfg = make_cfg(tmp_path / "repo")
    uid, gid = cfg.container_user.uid, cfg.container_user.gid
    subuid, subgid = _write_subid_files(
        tmp_path,
        ["# a comment", "", "root:x:y", f"tuomas:{uid}:1", "root:1000000:1000000000"],
        ["# a comment", "", "root:x:y", f"tuomas:{gid}:1", "root:1000000:1000000000"],
    )

    check = _check_uid_delegation(cfg, subuid_path=subuid, subgid_path=subgid)

    assert check.ok is False
    assert "does not delegate" in check.detail


# ---- bridge reachability: the DNS and egress stages ----


_ACL_WITH_ONE_HOST = """\
egress:
- action: allow
  destination_port: '53'
  protocol: udp
  description: DNS
  state: enabled
- action: allow
  destination: 140.82.121.4
  destination_port: '443'
  protocol: tcp
  description: 'allowlisted: github.com:443'
  state: enabled
"""


def _leased(name="app-feat", ipv4="10.165.192.2"):
    return [_running(name, ["some-net-loose"], ipv4=ipv4)]


def test_bridge_reachability_flags_dns_dropped_to_the_gateway(tmp_path, make_cfg, mocker):
    """The lease proves udp/67 got through and says nothing about port 53.
    Missing before.rules DNS lines leave containers holding an address whose
    resolver never answers — every name lookup inside then hangs."""
    from jailbee.doctor import _check_bridge_reachability

    incus = mocker.MagicMock()
    incus.network_get.return_value = "10.165.192.1/24"
    incus.exec.return_value = "124\n"  # `timeout`'s own status: SYN dropped

    check = _check_bridge_reachability(
        make_cfg(tmp_path / "repo"), incus, "jailbee-loose", _leased()
    )

    assert check is not None
    assert check.ok is False
    assert "tcp/53 to the bridge gateway 10.165.192.1 timed out" in check.detail
    assert "app-feat" in check.detail
    assert "--dport 53" in check.detail


def test_bridge_reachability_probe_is_bounded_and_needs_nothing_installed(
    tmp_path, make_cfg, mocker
):
    """Without the `timeout` guard a dropped SYN would hold doctor for the
    kernel's SYN-retry budget (~130s), and any tool that has to be installed
    in the image makes the probe unrunnable in the mirror container."""
    from jailbee.doctor import _check_bridge_reachability

    incus = mocker.MagicMock()
    incus.network_get.return_value = "10.165.192.1/24"
    incus.exec.return_value = "0\n"
    incus.network_acl_show.return_value = ""

    _check_bridge_reachability(make_cfg(tmp_path / "repo"), incus, "jailbee-loose", _leased())

    (container, cmd), kwargs = incus.exec.call_args
    assert container == "app-feat"
    assert cmd[:2] == ["bash", "-c"]
    assert cmd[2].startswith("timeout 3 bash -c ")
    assert "/dev/tcp/10.165.192.1/53" in cmd[2]
    assert kwargs["timeout"] > 3  # the exec must outlive the inner timeout


def test_bridge_reachability_withholds_a_verdict_when_a_probe_is_refused(
    tmp_path, make_cfg, mocker
):
    """Only a timeout accuses the firewall. A refusal means the packet
    arrived and something answered — a different fault, and blaming ufw for
    it would send the user to edit rules that are already correct."""
    from jailbee.doctor import _check_bridge_reachability

    incus = mocker.MagicMock()
    incus.network_get.return_value = "10.165.192.1/24"
    incus.network_acl_show.return_value = ""
    incus.exec.return_value = "1\n"  # bash: connection refused

    check = _check_bridge_reachability(
        make_cfg(tmp_path / "repo"), incus, "jailbee-loose", _leased()
    )

    assert check is not None
    assert check.ok is True
    assert "tcp/53 not verified" in check.detail


def test_bridge_reachability_flags_egress_blocked_past_a_working_bridge(tmp_path, make_cfg, mocker):
    """The third opening: lease and DNS both work (dnsmasq runs on the host,
    reachable through INPUT) and forwarding is still denied."""
    from jailbee.doctor import _check_bridge_reachability

    incus = mocker.MagicMock()
    incus.network_get.return_value = "10.165.192.1/24"
    incus.network_acl_show.return_value = _ACL_WITH_ONE_HOST
    incus.exec.side_effect = ["0\n", "124\n"]  # gateway ok, allowlisted host dropped

    check = _check_bridge_reachability(
        make_cfg(tmp_path / "repo"), incus, "jailbee-loose", _leased()
    )

    assert check is not None
    assert check.ok is False
    assert "140.82.121.4:443" in check.detail
    assert "github.com:443" in check.detail
    assert "ufw route allow in on jailbee-loose" in check.detail
    # The destination may simply be down; the message must not claim
    # certainty it does not have.
    assert "unreachable from the host itself" in check.detail


def test_bridge_reachability_probes_only_an_allowlisted_destination(tmp_path, make_cfg, mocker):
    """On the strict bridge jailbee's own ACL blocks everything else, so a
    freely chosen target would produce a firewall verdict about jailbee's
    filtering rather than the host's."""
    from jailbee.doctor import _check_bridge_reachability

    incus = mocker.MagicMock()
    incus.network_get.return_value = "10.165.192.1/24"
    incus.network_acl_show.return_value = _ACL_WITH_ONE_HOST
    incus.exec.return_value = "0\n"

    _check_bridge_reachability(make_cfg(tmp_path / "repo"), incus, "incusbr0", _leased())

    scripts = [call.args[1][2] for call in incus.exec.call_args_list]
    assert any("/dev/tcp/140.82.121.4/443" in s for s in scripts)


def test_bridge_reachability_skips_the_egress_probe_with_no_usable_acl_entry(
    tmp_path, make_cfg, mocker
):
    """A CIDR names no single host to connect to, and a portless entry no
    port — probing either would invent a target."""
    from jailbee.doctor import _check_bridge_reachability

    incus = mocker.MagicMock()
    incus.network_get.return_value = "10.165.192.1/24"
    incus.network_acl_show.return_value = _ACL_WITH_ONE_HOST.replace(
        "destination: 140.82.121.4", "destination: 10.0.0.0/8"
    )
    incus.exec.return_value = "0\n"

    check = _check_bridge_reachability(
        make_cfg(tmp_path / "repo"), incus, "jailbee-loose", _leased()
    )

    assert incus.exec.call_count == 1  # the gateway probe only
    assert check is not None
    assert check.ok is True
    assert "egress" not in check.detail


def test_doctor_diagnoses_the_strict_bridge_too(tmp_path, make_cfg, mocker):
    """The gap this closes: the check only ever looked at the loose bridge,
    while a fresh firewalled host fails on incusbr0 — where every container
    lands by default."""
    from jailbee.doctor import run_checks

    cfg = make_cfg(tmp_path / "repo")
    incus = mocker.MagicMock()
    incus.list_containers.return_value = [
        _running("app-feat", [f"{cfg.container_prefix}-net-strict"]),
    ]
    _healthy_bridge(incus)

    check = _bridge_check(run_checks(cfg, incus), "incusbr0")

    assert check is not None
    assert check.ok is False
    assert "no IPv4 on app-feat" in check.detail
    assert "incusbr0" in check.detail


def test_unprobed_work_bridge_is_not_called_reachable(tmp_path, mocker):
    """A bridge with no running work container provides no firewall evidence."""
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.side_effect = lambda name: name == "jailbee-work"
    incus.list_containers.return_value = []
    mocker.patch("jailbee.doctor.default_generation", return_value="work")

    results = run_checks(cfg, incus)

    rows = [r for r in results if r.name == "network jailbee-work reachability"]
    assert len(rows) == 1
    assert "not verified" in rows[0].detail
    assert rows[0].skipped


def test_legacy_only_host_does_not_get_migration_pressure(tmp_path, mocker):
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.return_value = True
    mocker.patch("jailbee.doctor.default_generation", return_value="legacy")

    results = run_checks(cfg, incus)

    assert not any("jailbee-work" in row.name for row in results)
    assert not any("net migrate" in row.detail for row in results)


def test_work_bridge_reports_foreign_unfiltered_and_duplicate_occupants(tmp_path, mocker):
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.side_effect = lambda name: name == "jailbee-work"
    profiles = [f"{cfg.container_prefix}-net-work-strict"]
    nic = {
        "network": "jailbee-work",
        "ipv4.address": "10.20.0.8",
        "security.acls": "",
    }
    incus.list_containers.return_value = [
        {"name": "foreign", "status": "Stopped", "profiles": [], "devices": {"eth0": nic}},
        {
            "name": "app-second",
            "status": "Stopped",
            "profiles": profiles,
            "devices": {"eth0": nic},
            "config": {"user.jailbee.loose_until": "2099-01-01T00:00:00+00:00"},
        },
    ]
    mocker.patch("jailbee.doctor.default_generation", return_value="work")

    results = run_checks(cfg, incus)

    policy = next(row for row in results if row.name == "network jailbee-work policy")
    assert not policy.ok
    assert "foreign/unmarked occupant foreign" in policy.detail
    assert "security.ipv4_filtering=true" in policy.detail
    assert "duplicate reservation 10.20.0.8" in policy.detail
    assert "mode marker disagrees with NIC ACL policy" in policy.detail
    assert "loose TTL but its mode marker is strict" in policy.detail


def test_work_bridge_does_not_report_the_egress_proxy_as_foreign(tmp_path, mocker):
    from jailbee.egress_proxy import PROXY_CONTAINER

    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.side_effect = lambda name: name == "jailbee-work"
    incus.list_containers.return_value = [
        {
            "name": PROXY_CONTAINER,
            "status": "Running",
            "profiles": ["default", "jailbee-egress-proxy-profile"],
            "devices": {
                "cl-work": {
                    "type": "nic",
                    "network": "jailbee-work",
                    "name": "eth2",
                    "ipv4.address": "10.20.0.16",
                    "security.ipv4_filtering": "true",
                }
            },
        }
    ]
    # No eth0 in the listed devices makes doctor ask for the expanded config;
    # a MagicMock fed to yaml.safe_load would allocate without bound.
    incus.config_show.return_value = "devices: {}\n"
    mocker.patch("jailbee.doctor.default_generation", return_value="work")

    results = run_checks(cfg, incus)

    policy = next(row for row in results if row.name == "network jailbee-work policy")
    assert PROXY_CONTAINER not in policy.detail, policy.detail


def test_marker_recovers_work_nic_when_list_omits_device_fields(tmp_path, mocker):
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.side_effect = lambda name: name == "jailbee-work"
    incus.network_get.return_value = "10.20.0.1/24"
    incus.network_acl_show.return_value = ""
    incus.network_acl_exists.side_effect = lambda name: name != f"{cfg.container_prefix}-work-loose"
    incus.exec.return_value = "0\n"
    name = f"{cfg.container_prefix}-marked"
    marker = f"{cfg.container_prefix}-net-work-strict"
    incus.list_containers.return_value = [_running(name, [marker], ipv4="10.20.0.9")]
    incus.config_show.return_value = (
        "devices:\n  eth0:\n    type: nic\n    network: jailbee-work\n"
        "    ipv4.address: 10.20.0.9\n    security.ipv4_filtering: 'true'\n"
        f"    security.acls: {cfg.container_prefix}-allowlist\n"
    )
    mocker.patch("jailbee.doctor.default_generation", return_value="work")

    results = run_checks(cfg, incus)

    reachability = _bridge_check(results, "jailbee-work")
    assert reachability is not None and reachability.ok and not reachability.skipped
    assert "not verified" not in reachability.detail
    assert incus.exec.called
    assert not any(row.name == "network jailbee-work policy" for row in results)


def test_work_default_finds_foreign_nic_from_expanded_config(tmp_path, mocker):
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.side_effect = lambda name: name == "jailbee-work"
    incus.list_containers.return_value = [_running("foreign", ["default"], ipv4="10.20.0.8")]
    incus.config_show.return_value = (
        "devices:\n  eth0:\n    type: nic\n    network: jailbee-work\n    ipv4.address: 10.20.0.8\n"
    )
    mocker.patch("jailbee.doctor.default_generation", return_value="work")

    results = run_checks(cfg, incus)

    policy = next(row for row in results if row.name == "network jailbee-work policy")
    assert not policy.ok
    assert "foreign/unmarked occupant foreign" in policy.detail
    reachability = _bridge_check(results, "jailbee-work")
    assert reachability is not None and reachability.skipped
    assert "not verified" in reachability.detail


def test_uninspectable_marked_work_nic_is_not_reported_as_success(tmp_path, mocker):
    from jailbee.incus import IncusError

    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.side_effect = lambda name: name == "jailbee-work"
    name = f"{cfg.container_prefix}-marked"
    incus.list_containers.return_value = [
        _running(name, [f"{cfg.container_prefix}-net-work-strict"])
    ]
    incus.config_show.side_effect = IncusError("cannot inspect expanded config")
    mocker.patch("jailbee.doctor.default_generation", return_value="work")

    results = run_checks(cfg, incus)

    policy = next(row for row in results if row.name == "network jailbee-work policy")
    assert not policy.ok
    assert "NIC details could not be inspected" in policy.detail
    reachability = _bridge_check(results, "jailbee-work")
    assert reachability is not None and reachability.skipped
    assert "not verified" in reachability.detail


def test_doctor_reports_a_group_named_none(tmp_path, mocker):
    """`none` is the CLI's word for "no group", so a group of that name is unaddressable."""
    from jailbee import doctor
    from jailbee.global_config import GlobalConfig
    from tests.conftest import make_cfg

    gcfg = GlobalConfig.model_validate({"credentials": {"group": "none"}})
    cfg = make_cfg(tmp_path / "myrepo", shared_dir=tmp_path / "shared")
    results = doctor._check_reserved_group_name(cfg, gcfg)
    assert results and results[0].ok is False
    assert "none" in results[0].detail


def test_doctor_is_silent_about_an_ordinary_group_name(tmp_path):
    from jailbee import doctor
    from jailbee.global_config import GlobalConfig
    from tests.conftest import make_cfg

    gcfg = GlobalConfig.model_validate({"credentials": {"group": "work"}})
    cfg = make_cfg(tmp_path / "myrepo", shared_dir=tmp_path / "shared")
    assert doctor._check_reserved_group_name(cfg, gcfg) == []


def test_reserved_group_name_is_found_in_a_local_file(tmp_path, monkeypatch):
    from jailbee.config.local_layer import local_config_path
    from jailbee.doctor import _check_reserved_group_name
    from jailbee.global_config import GlobalConfig
    from tests.conftest import make_cfg

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    path = local_config_path("other")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("credentials:\n  group: none\n")

    results = _check_reserved_group_name(make_cfg(tmp_path / "repo"), GlobalConfig())
    assert results and not results[0].ok
    assert "none" in results[0].detail
    assert "repos/" in results[0].detail


def test_doctor_is_silent_without_a_redundant_override(tmp_path, make_cfg, mocker):
    from jailbee.doctor import _check_redundant_credential_overrides

    incus = mocker.MagicMock()
    incus.list_containers.return_value = [
        {"name": f"{tmp_path.name}-a", "status": "Running", "profiles": [], "config": {}}
    ]
    cfg = make_cfg(tmp_path, claude={"enabled": True}, credential_group="work")

    assert _check_redundant_credential_overrides(cfg, incus) == []


def test_doctor_flags_an_override_that_only_repeats_the_repos_group(tmp_path, make_cfg, mocker):
    """Nothing clears these but an `account group use`/`set`/`unset` the user
    runs, and until then the label outranks the profile — so the next
    `account group set` would leave this container behind on the old group."""
    from jailbee.doctor import _check_redundant_credential_overrides

    incus = mocker.MagicMock()
    incus.list_containers.return_value = [
        {
            "name": f"{tmp_path.name}-a",
            "status": "Running",
            "profiles": [],
            "config": {"user.jailbee.credential_group": "work"},
        }
    ]
    cfg = make_cfg(tmp_path, claude={"enabled": True}, credential_group="work")

    results = _check_redundant_credential_overrides(cfg, incus)

    assert len(results) == 1
    assert results[0].name == "credential group overrides"
    assert not results[0].ok
    assert f"{tmp_path.name}-a" in results[0].detail
    assert "jailbee account group reset" in results[0].detail


def test_doctor_still_reads_the_legacy_group_label(tmp_path, make_cfg, mocker):
    """A container labelled before the rename must keep its override — the
    fallback is the whole point of keeping the old label readable."""
    from jailbee.doctor import _check_redundant_credential_overrides

    incus = mocker.MagicMock()
    incus.list_containers.return_value = [
        {
            "name": f"{tmp_path.name}-a",
            "status": "Running",
            "profiles": [],
            "config": {"user.jailbee.claude_group": "work"},
        }
    ]
    cfg = make_cfg(tmp_path, claude={"enabled": True}, credential_group="work")

    results = _check_redundant_credential_overrides(cfg, incus)

    assert len(results) == 1
    assert not results[0].ok
    assert f"{tmp_path.name}-a" in results[0].detail


def test_doctor_stays_quiet_when_the_containers_cannot_be_listed(tmp_path, make_cfg, mocker):
    """A discoverability nicety must not turn an unreachable daemon into a
    failed check — the rule `_check_claude_pool` already follows."""
    from jailbee.doctor import _check_redundant_credential_overrides
    from jailbee.incus import IncusError

    incus = mocker.MagicMock()
    incus.list_containers.side_effect = IncusError("connection refused")
    cfg = make_cfg(tmp_path, claude={"enabled": True}, credential_group="work")

    assert _check_redundant_credential_overrides(cfg, incus) == []


# ---- pending config migrations ----


def _write_global_yaml(monkeypatch, tmp_path, text: str) -> Path:
    """Point the global-config path at a fabricated file for one test."""
    cfg_dir = tmp_path / "xdg-config"
    path = cfg_dir / "jailbee" / "global.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(text)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg_dir))
    return path


def test_doctor_reports_pending_migrations(tmp_path, monkeypatch):
    from jailbee.doctor import _check_pending_migrations

    _write_global_yaml(monkeypatch, tmp_path, "claude_credentials:\n  group: work\n")

    results = _check_pending_migrations()

    assert len(results) == 1
    assert results[0].name == "pending config migrations"
    assert results[0].ok is False
    assert "claude_credentials" in results[0].detail
    assert "jailbee config migrate" in results[0].detail


def test_doctor_is_quiet_with_nothing_pending(tmp_path, monkeypatch):
    from jailbee.doctor import _check_pending_migrations

    _write_global_yaml(monkeypatch, tmp_path, "credentials:\n  group: work\n")

    assert _check_pending_migrations() == []


def test_doctor_is_silent_without_a_global_config(tmp_path, monkeypatch):
    """An absent file is the default host; there is nothing to diagnose."""
    from jailbee.doctor import _check_pending_migrations

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "empty"))

    assert _check_pending_migrations() == []


def test_run_checks_includes_pending_config_migrations(tmp_path, monkeypatch, make_cfg, mocker):
    from jailbee.doctor import run_checks

    _write_global_yaml(monkeypatch, tmp_path, "claude_credentials: {}\n")

    names = {r.name for r in run_checks(make_cfg(tmp_path / "repo"), mocker.MagicMock())}

    assert "pending config migrations" in names


# ---- _subid_fix: the remedy must fit the namespace it is given ----


def test_subid_fix_recommends_the_full_range_on_a_real_host(tmp_path):
    """An identity uid_map is an ordinary host: the documented billion-id
    range fits, so the advice is unchanged."""
    from jailbee.doctor import _subid_fix

    uid_map = tmp_path / "uid_map"
    uid_map.write_text("         0          0 4294967295\n")

    assert "root:1000000:1000000000" in _subid_fix(53023, 53023, uid_map_path=uid_map)


def test_subid_fix_caps_the_range_to_what_a_containerized_host_owns(tmp_path):
    """Applying the billion-id range inside an unprivileged container breaks
    Incus outright — every container then fails to start with `newuidmap:
    write to uid_map failed: Operation not permitted`, because the namespace
    does not own ids that far up. Recommend what actually fits.
    """
    from jailbee.doctor import _subid_fix

    uid_map = tmp_path / "uid_map"
    # A real jailbee container's map: ~1e9 ids, but only up to 999999999.
    uid_map.write_text(
        "         0    1000000      53023\n"
        "     53023      53023          1\n"
        "     53024    1053024  999946976\n"
    )

    fix = _subid_fix(53023, 53023, uid_map_path=uid_map)

    assert "root:1000000:1000000000" not in fix
    assert "root:1000000:999000000" in fix


def test_subid_fix_is_unchanged_when_the_uid_map_cannot_be_read(tmp_path):
    """No map, no verdict: fall back to the documented range rather than
    inventing a narrower one from nothing."""
    from jailbee.doctor import _subid_fix

    fix = _subid_fix(53023, 53023, uid_map_path=tmp_path / "absent")

    assert "root:1000000:1000000000" in fix


# ---- registry cache (deferred) ----


def _running_mirror_results(tmp_path):
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.return_value = True
    gcfg = GlobalConfig(docker_registry_mirror=DockerRegistryMirror(enabled=True))
    with patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING):
        return run_checks(cfg, incus, gcfg=gcfg)


def _cache_report(corrupt=(), **overrides):
    from jailbee.registry_cache import CacheReport

    fields = {
        "corrupt": tuple(corrupt),
        "checked": 1352,
        "ok": 1352 - len(corrupt),
        "purged": 0,
        "skipped_no_digest": 259,
        "skipped_status": 0,
        "skipped_temp": 0,
        "errors": 0,
        "error_samples": (),
        "bytes_checked": 19_327_352_832,
    }
    return CacheReport(**{**fields, **overrides})


def _corrupt_entry(digest_prefix="0251fc1b2897"):
    from jailbee.registry_cache import CorruptEntry

    digest = digest_prefix + "0" * (64 - len(digest_prefix))
    return CorruptEntry(
        path="2/f7/x",
        key=f"/v2/gisgro/typster/blobs/sha256:{digest}",
        expected=digest,
        actual="1" * 64,
        size=1,
        purged=False,
    )


def test_doctor_defers_a_cache_check_right_after_a_running_mirror(tmp_path):
    results = _running_mirror_results(tmp_path)

    names = [r.name for r in results]
    cache = results[names.index("registry cache")]
    assert names.index("registry cache") == names.index("registry mirror") + 1
    assert cache.deferred is not None
    assert "jailbee registry verify" in cache.detail  # the hint if it gets skipped


@pytest.mark.parametrize(
    "status", [MirrorStatus.STOPPED, MirrorStatus.DEGRADED, MirrorStatus.MISSING]
)
def test_doctor_has_no_cache_check_unless_the_mirror_runs(tmp_path, status):
    """The mirror row already says what is wrong; a second red row for the
    same cause would only bury it."""
    cfg = _cfg(tmp_path)
    incus = _baseline_incus()
    incus.network_exists.return_value = True
    gcfg = GlobalConfig(docker_registry_mirror=DockerRegistryMirror(enabled=True))

    with patch("jailbee.doctor.registry_status", return_value=status):
        results = run_checks(cfg, incus, gcfg=gcfg)

    assert "registry cache" not in [r.name for r in results]


def test_a_sound_cache_passes_the_deferred_check(tmp_path, mocker):
    cache = next(r for r in _running_mirror_results(tmp_path) if r.name == "registry cache")
    mocker.patch("jailbee.registry_cache.verify_cache", return_value=_cache_report())

    result = cache.deferred(lambda _p: None)

    assert result.ok is True
    assert result.deferred is None
    assert result.detail == "1352 entries verified (18.0 GB), none corrupt"


def test_a_corrupt_cache_fails_the_deferred_check_and_names_the_fix(tmp_path, mocker):
    cache = next(r for r in _running_mirror_results(tmp_path) if r.name == "registry cache")
    mocker.patch(
        "jailbee.registry_cache.verify_cache",
        return_value=_cache_report([_corrupt_entry(), _corrupt_entry("aaaaaaaaaaaa")]),
    )

    result = cache.deferred(lambda _p: None)

    assert result.ok is False
    assert "2 corrupt entries" in result.detail
    assert "gisgro/typster sha256:0251fc1b2897" in result.detail
    assert "+1 more" in result.detail
    assert "jailbee registry verify --purge" in result.detail


def test_a_failing_scan_fails_the_deferred_check_without_raising(tmp_path, mocker):
    from jailbee.incus import IncusError

    cache = next(r for r in _running_mirror_results(tmp_path) if r.name == "registry cache")
    mocker.patch("jailbee.registry_cache.verify_cache", side_effect=IncusError("Command not found"))

    result = cache.deferred(lambda _p: None)

    assert result.ok is False
    assert result.detail == "could not verify: Command not found"


def test_the_deferred_check_passes_progress_through(tmp_path, mocker):
    from jailbee.registry_cache import CacheProgress

    cache = next(r for r in _running_mirror_results(tmp_path) if r.name == "registry cache")
    progress = CacheProgress(1, 2, 3, 4)

    def fake_verify(incus, *, on_progress):
        on_progress(progress)
        return _cache_report()

    mocker.patch("jailbee.registry_cache.verify_cache", side_effect=fake_verify)
    seen = []

    cache.deferred(seen.append)

    assert seen == [progress]


# ---- doctor CLI: deferred rows ----


def _invoke_doctor(mocker, tmp_path, results):
    from typer.testing import CliRunner

    from jailbee.cli import app

    mocker.patch("jailbee.cli._load_or_exit", return_value=_cfg(tmp_path))
    mocker.patch("jailbee.cli._load_global", return_value=GlobalConfig())
    mocker.patch("jailbee.incus.Incus")
    mocker.patch("jailbee.doctor.run_checks", return_value=results)
    return CliRunner().invoke(app, ["doctor"])


def test_doctor_shows_the_result_of_a_deferred_check(tmp_path, mocker):
    from jailbee.doctor import CheckResult

    done = CheckResult("registry cache", True, "1352 entries verified (18.0 GB), none corrupt")
    results = [
        CheckResult("incus binary", True, "found"),
        CheckResult(
            "registry cache", True, "run 'jailbee registry verify'", deferred=lambda _p: done
        ),
    ]

    result = _invoke_doctor(mocker, tmp_path, results)

    assert result.exit_code == 0, result.output
    assert "verified" in result.output  # space-free token: table cells wrap at 80 cols
    assert "found" in result.output


def test_a_failing_deferred_check_fails_doctor(tmp_path, mocker):
    from jailbee.doctor import CheckResult

    failed = CheckResult("registry cache", False, "1 corrupt entry")
    results = [CheckResult("registry cache", True, "hint", deferred=lambda _p: failed)]

    result = _invoke_doctor(mocker, tmp_path, results)

    assert result.exit_code == 1
    assert "corrupt" in result.output


def test_ctrl_c_skips_only_the_running_deferred_check(tmp_path, mocker):
    """The other rows are the point of doctor; an impatient Ctrl+C must not
    take them down with the slow one."""
    from jailbee.doctor import CheckResult
    from jailbee.registry_cache import CacheProgress

    def interrupted(on_progress):
        on_progress(CacheProgress(812, 1352, 1, 2))
        raise KeyboardInterrupt

    results = [
        CheckResult("incus binary", True, "found"),
        CheckResult("registry cache", True, "run 'jailbee registry verify'", deferred=interrupted),
    ]

    result = _invoke_doctor(mocker, tmp_path, results)

    assert result.exit_code == 0, result.output
    # Space-free tokens only: the 80-column table wraps the detail cell.
    assert "SKIPPED" in result.output
    assert "interrupted" in result.output
    assert "812/1352" in result.output
    assert "found" in result.output


def test_a_skipped_check_does_not_hide_a_real_failure(tmp_path, mocker):
    from jailbee.doctor import CheckResult

    def interrupted(_on_progress):
        raise KeyboardInterrupt

    results = [
        CheckResult("uid delegation", False, "missing"),
        CheckResult("registry cache", True, "hint", deferred=interrupted),
    ]

    result = _invoke_doctor(mocker, tmp_path, results)

    assert result.exit_code == 1


def test_a_skipped_row_is_neither_a_pass_nor_a_failure(tmp_path, mocker):
    """`skipped` has to carry the exemption on its own: a skipped row built
    with ok=True would make doctor's exit-code guard redundant, and the next
    person writing ok=False would silently turn a skip into a failure."""
    from jailbee.doctor import CheckResult

    def interrupted(_on_progress):
        raise KeyboardInterrupt

    results = [CheckResult("registry cache", True, "hint", deferred=interrupted)]

    result = _invoke_doctor(mocker, tmp_path, results)

    assert result.exit_code == 0, result.output
    assert "SKIPPED" in result.output


def test_a_deferred_check_that_raises_does_not_crash_doctor(tmp_path, mocker):
    """Anything but a KeyboardInterrupt used to escape through the Live display
    and take the command down with a traceback."""
    from jailbee.doctor import CheckResult

    def broken(_on_progress):
        raise OSError("no such file: registry_cache_scan.py")

    results = [
        CheckResult("incus binary", True, "found"),
        CheckResult("registry cache", True, "hint", deferred=broken),
    ]

    result = _invoke_doctor(mocker, tmp_path, results)

    assert result.exit_code == 1
    assert "Traceback" not in result.output
    assert "no such file" in result.output
    assert "found" in result.output


def test_an_interrupt_stops_the_deferred_checks_after_it(tmp_path, mocker):
    """Ctrl+C means "don't spend minutes on this", so a second slow check must
    not start either — it is reported as not run."""
    from jailbee.doctor import CheckResult

    started = []

    def interrupted(_on_progress):
        started.append("first")
        raise KeyboardInterrupt

    def second(_on_progress):
        started.append("second")
        return CheckResult("later check", True, "done")

    results = [
        CheckResult("registry cache", True, "hint", deferred=interrupted),
        CheckResult("later check", True, "run it yourself", deferred=second),
    ]

    result = _invoke_doctor(mocker, tmp_path, results)

    assert started == ["first"]
    assert result.exit_code == 0, result.output
    assert "not run" in result.output


def test_the_running_row_renders_its_spinner_and_progress(tmp_path):
    """CliRunner's console is not a terminal, so Live renders only the final
    table: without this, the live cell is covered by no test at all."""
    from io import StringIO

    from rich.console import Console

    from jailbee.cli import _DeferredDetail, _doctor_table
    from jailbee.doctor import CheckResult
    from jailbee.registry_cache import CacheProgress

    detail = _DeferredDetail()
    detail.progress = CacheProgress(1200, 1352, 12_025_908_428, 19_327_352_832)
    results = [
        CheckResult("registry mirror", True, "status: running"),
        CheckResult("registry cache", True, "hint", deferred=lambda _p: results[1]),
    ]

    console = Console(force_terminal=True, width=100, file=StringIO())
    console.print(_doctor_table(results, running=(1, detail)))
    out = console.file.getvalue()

    assert "1200/1352" in out
    assert "11.2" in out


def _live_view_output(rows: int, height: int, running: int, *, terminal: bool = True) -> str:
    from io import StringIO

    from rich.console import Console

    from jailbee.cli import _DeferredDetail, _DoctorLiveView
    from jailbee.doctor import CheckResult

    results = [CheckResult(f"check-{i}", True, "fine") for i in range(rows)]
    console = Console(force_terminal=terminal, width=80, height=height, file=StringIO())
    console.print(_DoctorLiveView(results, (running, _DeferredDetail())))
    return console.file.getvalue()


def test_live_view_keeps_the_running_row_on_a_short_terminal() -> None:
    out = _live_view_output(rows=40, height=12, running=30)

    assert "check-30" in out
    assert "more above" in out
    assert "more below" in out
    assert "check-0 " not in out
    assert len(out.splitlines()) <= 12


def test_live_view_draws_everything_when_it_fits() -> None:
    out = _live_view_output(rows=3, height=40, running=1)

    assert all(f"check-{i}" in out for i in range(3))
    assert "more" not in out


def test_live_view_does_not_window_off_a_terminal() -> None:
    out = _live_view_output(rows=40, height=12, running=30, terminal=False)

    assert "check-0 " in out
    assert "more above" not in out


def test_doctor_has_no_qt_dashboard_check(mocker) -> None:
    from jailbee.doctor import _check_user_setup

    mocker.patch("jailbee.setup_command.detect_shell", return_value="bash")
    mocker.patch("jailbee.setup_command.completions_status", return_value=_step(True, "ok"))
    mocker.patch("jailbee.setup_command.skills_status", return_value=_step(True, "ok"))

    results = _check_user_setup(GlobalConfig())

    assert not [r for r in results if "qt" in r.name.lower() or r.name == "default_command"]


def test_doctor_warns_about_the_removed_gui_default_command(mocker) -> None:
    """`default_command: gui` still loads (as `dashboard`); doctor names the fix."""
    from jailbee.doctor import _check_user_setup
    from jailbee.global_config import validate_global_raw

    mocker.patch("jailbee.setup_command.detect_shell", return_value="bash")
    mocker.patch("jailbee.setup_command.completions_status", return_value=_step(True, "ok"))
    mocker.patch("jailbee.setup_command.skills_status", return_value=_step(True, "ok"))
    gcfg = validate_global_raw({"default_command": "gui"}, Path("global.yaml"))

    results = _check_user_setup(gcfg)

    check = next(r for r in results if r.name == "default_command")
    assert check.ok is False
    assert "default_command: dashboard" in check.detail


def test_upgrade_check_reports_a_dismissed_action(make_cfg, tmp_path, monkeypatch) -> None:
    """doctor ignores a dismissal by design: it is the place a user can always
    come back to, and that promise is what makes a dismissal that lasts until a
    new reason appears safe to offer.

    `_check_upgrade_advice` opens its own session through `get_engine`, so the
    dismissal is written through the same engine rather than the `db_engine`
    fixture.
    """
    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee import notices
    from jailbee.db import get_engine
    from jailbee.doctor import _check_upgrade_advice
    from jailbee.upgrade import UpgradeNote, load_or_backfill

    notes = (UpgradeNote(version=(1, 2, 0), actions=frozenset({"apply"}), reason="a reason"),)
    monkeypatch.setattr("jailbee.upgrade.UPGRADE_NOTES", notes)
    monkeypatch.setattr("jailbee.__version__", "1.2.0")

    now = datetime(2026, 9, 17, tzinfo=UTC)
    cfg = make_cfg(tmp_path)
    with Session(get_engine()) as session:
        load_or_backfill(session, cfg.container_prefix, "1.1.0", now=now)
        notices.save(
            session,
            "apply",
            cfg.container_prefix,
            fingerprint="1.2.0",
            version="1.2.0",
            now=now,
        )

    result = _check_upgrade_advice(cfg)
    assert result.ok is False
    assert "a reason" in result.detail
    assert "Dismissed at 1.2.0 — still owed." in result.detail


def test_dismissed_notices_check_is_ok_when_nothing_is_dismissed() -> None:
    from jailbee import notices
    from jailbee.doctor import _check_dismissed_notices

    notices.reset_caches()
    results = _check_dismissed_notices()
    assert [r.ok for r in results] == [True]


def test_dismissed_notices_check_reports_a_suppressed_notice(monkeypatch) -> None:
    """A deprecation dismissal never expires, so doctor is the only place it
    stays visible."""
    from datetime import UTC, datetime

    from jailbee import notices
    from jailbee.doctor import _check_dismissed_notices
    from jailbee.notices import Dismissal, Notice

    notices.reset_caches()
    ident = ("legacy-chrome-block", "/g/global.yaml")
    monkeypatch.setattr(
        notices,
        "dismissals",
        lambda: {
            ident: Dismissal(
                key=ident[0],
                scope=ident[1],
                fingerprint="",
                version="1.3.2",
                dismissed_at=datetime(2026, 9, 17, tzinfo=UTC),
            )
        },
    )
    notices.emit(Notice(key=ident[0], scope=ident[1], lines=("`chrome:` is deprecated.",)))
    results = _check_dismissed_notices()
    assert [r.ok for r in results] == [False]
    assert "dismissed 1.3.2" in results[0].detail
    assert "`chrome:` is deprecated." in results[0].detail


def test_doctor_reports_an_available_release(mocker) -> None:
    """`jailbee doctor` is where a user comes back to after scrolling past the
    hint — and where a dismissed advisory must still be visible."""
    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee.db import get_engine
    from jailbee.doctor import _check_update_available
    from jailbee.update_check import Install, record_check

    mocker.patch("jailbee.update_check.detect_install", return_value=Install("uv", "uv tool x"))
    mocker.patch("jailbee.update_check.configured_enabled", return_value=True)
    with Session(get_engine()) as session:
        record_check(session, "9.9.9", now=datetime(2026, 9, 17, tzinfo=UTC))

    got = _check_update_available()

    assert "9.9.9" in got.detail
    assert "uv tool x" in got.detail


def test_doctor_names_the_dismissal_that_hides_the_update_hint(mocker) -> None:
    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee import notices
    from jailbee.db import get_engine
    from jailbee.doctor import _check_update_available
    from jailbee.update_check import NOTICE_KEY, NOTICE_SCOPE, Install, record_check

    mocker.patch("jailbee.update_check.detect_install", return_value=Install("uv", "uv tool x"))
    mocker.patch("jailbee.update_check.configured_enabled", return_value=True)
    with Session(get_engine()) as session:
        record_check(session, "9.9.9", now=datetime(2026, 9, 17, tzinfo=UTC))
        notices.save(
            session,
            NOTICE_KEY,
            NOTICE_SCOPE,
            fingerprint="9.9.9",
            version="1.4.0",
            now=datetime(2026, 9, 17, tzinfo=UTC),
        )

    got = _check_update_available()

    assert "9.9.9" in got.detail
    assert "dismissed" in got.detail


def test_doctor_says_when_the_update_check_is_switched_off(mocker) -> None:
    from jailbee.doctor import _check_update_available

    mocker.patch("jailbee.update_check.configured_enabled", return_value=False)

    got = _check_update_available()

    assert got.ok is True
    assert "disabled" in got.detail


def test_doctor_update_check_survives_a_broken_state_db(mocker) -> None:
    """Same rule as every other bookkeeping read here."""
    from jailbee.doctor import _check_update_available

    mocker.patch("jailbee.update_check.configured_enabled", return_value=True)
    mocker.patch("jailbee.update_check.available", side_effect=RuntimeError("db is locked"))

    got = _check_update_available()

    assert got.ok is True
    assert "could not be read" in got.detail


# ---- sockets in a shared agent mount ----


def _codex_cfg(tmp_path, private):
    from tests.conftest import make_cfg

    return with_agent(
        make_cfg(tmp_path),
        "codex",
        command="codex",
        enabled=True,
        shared=[{"subpath": "codex", "path": "~/.codex", "private": private}],
    )


def _bind_socket(directory):
    """Bind a real AF_UNIX socket in `directory`.

    Binds from inside the directory: pytest's `tmp_path` regularly exceeds the
    108-byte sun_path limit, and a relative bind only has to fit the filename.
    """
    import os
    import socket

    directory.mkdir(parents=True, exist_ok=True)
    s = socket.socket(socket.AF_UNIX)
    cwd = os.getcwd()
    try:
        os.chdir(directory)
        s.bind("app-server-control.sock")
    finally:
        os.chdir(cwd)
    return s


def test_doctor_flags_a_socket_in_a_shared_agent_mount(tmp_path):
    from jailbee.doctor import _check_shared_agent_sockets

    cfg = _codex_cfg(tmp_path, [])
    assert cfg.shared_dir is not None
    sock = _bind_socket(cfg.shared_dir / "codex" / "app-server-control")
    try:
        rows = _check_shared_agent_sockets(cfg)
    finally:
        sock.close()

    assert len(rows) == 1
    assert rows[0].ok is False
    assert "app-server-control" in rows[0].detail
    assert "private" in rows[0].detail


def test_doctor_ignores_a_socket_under_a_private_subpath(tmp_path):
    """Once carved out, the socket lives in a per-container directory — that
    is the fix working, not a finding."""
    from jailbee.doctor import _check_shared_agent_sockets

    cfg = _codex_cfg(tmp_path, ["app-server-control"])
    assert cfg.shared_dir is not None
    sock = _bind_socket(cfg.shared_dir / "codex" / "app-server-control")
    try:
        assert _check_shared_agent_sockets(cfg) == []
    finally:
        sock.close()


def test_doctor_is_quiet_when_a_shared_mount_has_no_socket(tmp_path):
    from jailbee.doctor import _check_shared_agent_sockets

    cfg = _codex_cfg(tmp_path, [])
    assert cfg.shared_dir is not None
    (cfg.shared_dir / "codex" / "sessions").mkdir(parents=True)
    (cfg.shared_dir / "codex" / "config.toml").write_text("")

    assert _check_shared_agent_sockets(cfg) == []


def test_doctor_reports_a_socket_at_the_root_of_a_shared_mount(tmp_path):
    """No containing subdirectory to name — the advice must still say what to
    carve out rather than print an empty quote."""
    from jailbee.doctor import _check_shared_agent_sockets

    cfg = _codex_cfg(tmp_path, [])
    assert cfg.shared_dir is not None
    sock = _bind_socket(cfg.shared_dir / "codex")
    try:
        rows = _check_shared_agent_sockets(cfg)
    finally:
        sock.close()

    assert len(rows) == 1
    assert "app-server-control.sock" in rows[0].detail


def test_litellm_doctor_names_a_broken_repo_override(mocker):
    from jailbee import litellm as ll

    gcfg = _litellm_up(mocker, [ll.InstanceStatus("default", 4100, True, True, "present")])
    mocker.patch(
        "jailbee.config.local_layer.local_litellm_scopes",
        return_value=({}, ["/h/repos/app.yaml is not valid YAML (line 2); skipped"]),
    )
    mocker.patch("jailbee.litellm.upstream_reachable", return_value=True)
    row = _rows(gcfg)["litellm repo override"]
    assert not row.ok and "/h/repos/app.yaml" in row.detail


@pytest.fixture
def instruction_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    source = tmp_path / "config" / "jailbee" / "AGENTS.md"
    target = (
        tmp_path
        / "data"
        / "jailbee"
        / "agent-instructions"
        / "claude"
        / "by-file"
        / "CLAUDE.md"
        / "unattended"
        / "CLAUDE.md"
    )
    source.parent.mkdir(parents=True)
    return source, target


@pytest.mark.parametrize("unattended", [False, True])
@pytest.mark.parametrize(
    "case", ["opted_out", "no_agent", "no_source", "synced", "stale", "removed", "wrong_policy"]
)
def test_agent_instructions_check(make_cfg, tmp_path, instruction_paths, case, unattended):
    from jailbee.agent_instructions import sync_global_instructions
    from jailbee.doctor import _check_agent_instructions
    from tests.conftest import with_agent

    source, target = instruction_paths
    target = target.parent.parent / ("unattended" if unattended else "interactive") / "CLAUDE.md"
    cfg = make_cfg(
        tmp_path / "repo",
        agents={"claude": {"enabled": case != "no_agent", "unattended": unattended}},
    )
    if case == "opted_out":
        cfg._agent_instructions = False
    if case in {"synced", "stale", "removed", "wrong_policy"}:
        source.write_bytes(b"policy\n")
    if case in {"synced", "removed", "no_source", "wrong_policy"}:
        sync_global_instructions(cfg)
    if case == "wrong_policy":
        other_cfg = with_agent(cfg, "claude", unattended=not unattended)
        sync_global_instructions(other_cfg)
        other = target.parent.parent / ("interactive" if unattended else "unattended")
        target.write_bytes((other / "CLAUDE.md").read_bytes())
    if case == "removed":
        source.unlink()
    result = _check_agent_instructions(cfg)
    assert result.name == "agent instructions"
    assert result.ok is (case not in {"stale", "removed", "wrong_policy"})
    if case == "opted_out":
        assert "agent_instructions: false" in result.detail
    elif case == "no_agent":
        assert "no enabled agent" in result.detail
    elif case == "no_source":
        assert "no " in result.detail and "AGENTS.md" in result.detail
        assert target.exists()
    elif case == "synced":
        assert "7 bytes" in result.detail
        assert "claude" in result.detail and "/etc/claude-code/CLAUDE.md" in result.detail
    else:
        assert "claude" in result.detail and "jb ls" in result.detail


@pytest.mark.parametrize("unreadable", ["source", "target"])
def test_agent_instructions_check_warns_on_read_error(
    make_cfg, tmp_path, instruction_paths, monkeypatch, unreadable
):
    from jailbee.doctor import _check_agent_instructions

    source, target = instruction_paths
    source.write_bytes(b"policy\n")
    real_read = Path.read_bytes
    broken = source if unreadable == "source" else target

    def read(path):
        if path == broken:
            raise PermissionError("read denied")
        return real_read(path)

    monkeypatch.setattr(Path, "read_bytes", read)
    result = _check_agent_instructions(
        make_cfg(tmp_path / "repo", agents={"claude": {"enabled": True}})
    )
    assert not result.ok
    assert str(broken) in result.detail and "read denied" in result.detail


def test_agent_instructions_check_size_uses_the_read_snapshot(
    make_cfg, tmp_path, instruction_paths, monkeypatch
):
    from jailbee.agent_instructions import sync_global_instructions
    from jailbee.doctor import _check_agent_instructions

    source, _ = instruction_paths
    source.write_bytes(b"policy\n")
    cfg = make_cfg(tmp_path / "repo", agents={"claude": {"enabled": True}})
    sync_global_instructions(cfg)
    real_read = Path.read_bytes

    def read(path):
        content = real_read(path)
        if path == source:
            source.unlink()
        return content

    monkeypatch.setattr(Path, "read_bytes", read)
    result = _check_agent_instructions(cfg)
    assert result.ok and "7 bytes" in result.detail


def test_run_checks_includes_agent_instructions_without_incus(
    make_cfg, tmp_path, instruction_paths, mocker
):
    # Exit before incus_on_path tears down: shutil.which is shared process-wide.
    with patch("jailbee.doctor.shutil.which", return_value=None):
        results = run_checks(make_cfg(tmp_path / "repo"), mocker.MagicMock())
    assert any(r.name == "agent instructions" and r.ok for r in results)


def _proxy_rows(mocker, tmp_path, *, entries=(), extras=(), status=None, missing=()):
    from jailbee import egress_proxy
    from jailbee.doctor import _check_egress_proxy

    cfg = _cfg(tmp_path).model_copy(update={"egress_allow": list(entries)})
    mocker.patch.object(type(cfg), "effective_egress_allow", return_value=list(entries))
    mocker.patch("jailbee.egress_scope.legacy_repo_extras", return_value=[])
    info = MagicMock()
    info.name = "c1"
    mocker.patch("jailbee.lifecycle.list_containers", return_value=[info])
    mocker.patch("jailbee.egress_scope.container_extras", return_value=list(extras))
    if isinstance(status, Exception):
        mocker.patch("jailbee.egress_proxy.proxy_status", side_effect=status)
    elif status is not None:
        mocker.patch("jailbee.egress_proxy.proxy_status", return_value=status)
    mocker.patch("jailbee.litellm.bridges_missing_services_acl", return_value=list(missing))
    return _check_egress_proxy(cfg, _baseline_incus()), egress_proxy


def test_egress_proxy_not_needed_without_wildcards(mocker, tmp_path):
    rows, _ = _proxy_rows(mocker, tmp_path, entries=["github.com"])
    assert [(r.name, r.ok, r.detail) for r in rows] == [
        ("egress proxy", True, "not needed — no wildcard entries or always-on containers")
    ]


def test_proxy_needed_for_an_always_on_container_alone(mocker, tmp_path):
    from jailbee.egress_proxy import ProxyStatus

    mocker.patch("jailbee.egress_proxy.proxy_needed", return_value=True)
    rows, _ = _proxy_rows(mocker, tmp_path, entries=["github.com"], status=ProxyStatus.STOPPED)
    assert rows[0].ok is False
    assert rows[0].detail == "status: stopped — run 'jailbee apply'"


@pytest.mark.parametrize("kwargs", [{"entries": ["*.example.com"]}, {"extras": ["*.example.com"]}])
def test_egress_proxy_running(mocker, tmp_path, kwargs):
    from jailbee.egress_proxy import ProxyStatus

    rows, _ = _proxy_rows(mocker, tmp_path, status=ProxyStatus.RUNNING, **kwargs)
    assert [(r.name, r.ok, r.detail) for r in rows] == [("egress proxy", True, "status: running")]


@pytest.mark.parametrize("name", ["DEGRADED", "STOPPED", "MISSING"])
def test_egress_proxy_not_running_is_a_failure(mocker, tmp_path, name):
    from jailbee.egress_proxy import ProxyStatus

    status = ProxyStatus[name]
    rows, _ = _proxy_rows(mocker, tmp_path, entries=["*.example.com"], status=status)
    assert rows[0].ok is False
    assert rows[0].detail == f"status: {status.value} — run 'jailbee apply'"


def test_egress_proxy_query_error(mocker, tmp_path):
    from jailbee.incus import IncusError

    rows, _ = _proxy_rows(mocker, tmp_path, entries=["*.example.com"], status=IncusError("boom"))
    assert rows[0].ok is False
    assert rows[0].detail.startswith("error querying: ")


def test_egress_proxy_flags_a_bridge_without_the_services_acl(mocker, tmp_path):
    from jailbee.egress_proxy import ProxyStatus

    rows, _ = _proxy_rows(
        mocker,
        tmp_path,
        entries=["*.example.com"],
        status=ProxyStatus.RUNNING,
        missing=["incusbr0"],
    )
    assert rows[0].ok is True
    assert rows[1].ok is False
    assert "incusbr0" in rows[1].detail
    assert "services ACL" in rows[1].detail


def test_egress_proxy_ignores_the_services_acl_when_not_needed(mocker, tmp_path):
    rows, _ = _proxy_rows(mocker, tmp_path, entries=["github.com"], missing=["incusbr0"])
    assert len(rows) == 1


def test_egress_proxy_unexpected_probe_failure_is_not_reported_as_not_needed(mocker, tmp_path):
    _proxy_rows(mocker, tmp_path, entries=["github.com"])
    mocker.patch("jailbee.lifecycle.list_containers", side_effect=RuntimeError("boom"))
    from jailbee.doctor import _check_egress_proxy

    cfg = _cfg(tmp_path)
    mocker.patch("jailbee.egress_scope.effective_repo_entries", return_value=["github.com"])
    out = _check_egress_proxy(cfg, _baseline_incus())
    assert out[0].ok is False
    assert out[0].detail == "error querying: boom"


def test_remote_mount_roots_check_is_silent_without_roots():
    from jailbee.doctor import _check_remote_mount_roots
    from jailbee.global_config import GlobalConfig

    assert _check_remote_mount_roots(GlobalConfig(), roots=lambda: []) == []


def test_remote_mount_roots_check_flags_a_writable_cover_in_another_repo(
    tmp_path, mocker, make_cfg
):
    from jailbee import doctor
    from jailbee.global_config import GlobalConfig

    data = tmp_path.resolve() / "data"
    data.mkdir()
    other = tmp_path / "other-repo"
    cfg = make_cfg(other, host_mounts=[{"host": str(tmp_path.resolve()), "container": "/w"}])
    mocker.patch("jailbee.config.load_repo_config", return_value=cfg)
    gcfg = GlobalConfig.model_validate({"remote": {"ssh": {"mount_roots": [{"path": str(data)}]}}})

    (row,) = doctor._check_remote_mount_roots(gcfg, roots=lambda: [other])

    assert row.ok is False
    assert str(data) in row.detail and cfg.container_prefix in row.detail


def test_remote_mount_roots_check_flags_a_missing_root(tmp_path):
    from jailbee import doctor
    from jailbee.global_config import GlobalConfig

    gone = tmp_path.resolve() / "gone"
    gcfg = GlobalConfig.model_validate({"remote": {"ssh": {"mount_roots": [{"path": str(gone)}]}}})

    (row,) = doctor._check_remote_mount_roots(gcfg, roots=lambda: [])

    assert row.ok is False and "does not exist" in row.detail


def test_remote_mount_roots_check_passes_when_clear(tmp_path):
    from jailbee import doctor
    from jailbee.global_config import GlobalConfig

    data = tmp_path.resolve() / "data"
    data.mkdir()
    gcfg = GlobalConfig.model_validate({"remote": {"ssh": {"mount_roots": [{"path": str(data)}]}}})

    (row,) = doctor._check_remote_mount_roots(gcfg, roots=lambda: [])

    assert row.ok is True and "1" in row.detail


def test_doctor_mirror_lockdown_red_when_probe_leaks(tmp_path):
    """A mirror provisioned before the lockdown and never re-synced: running,
    but leaking. doctor must say so, not show green."""
    with (
        patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING),
        patch(
            "jailbee.doctor.lockdown_report",
            return_value=(False, "leaking: connect — run 'jailbee registry up'"),
        ),
    ):
        results = run_checks(_cfg(tmp_path), _baseline_incus())

    row = next(r for r in results if r.name == "registry lockdown")
    assert row.ok is False
    assert "jailbee registry up" in row.detail


def test_doctor_mirror_lockdown_not_red_when_inconclusive(tmp_path):
    with (
        patch("jailbee.doctor.registry_status", return_value=MirrorStatus.RUNNING),
        patch("jailbee.doctor.lockdown_report", return_value=(None, "not probed — timeout")),
    ):
        results = run_checks(_cfg(tmp_path), _baseline_incus())

    row = next(r for r in results if r.name == "registry lockdown")
    assert row.ok is True
    assert row.detail.startswith("not probed")


def test_doctor_does_not_probe_a_stopped_mirror(tmp_path):
    with (
        patch("jailbee.doctor.registry_status", return_value=MirrorStatus.STOPPED),
        patch("jailbee.doctor.lockdown_report") as probe,
    ):
        run_checks(_cfg(tmp_path), _baseline_incus())

    probe.assert_not_called()


# --- git identity ----------------------------------------------------------


def _git_cfg(tmp_path, *, identity="host", mounts=()):
    from jailbee.config import GitConfig
    from tests.conftest import make_config

    cfg = make_config(tmp_path)
    return cfg.model_copy(update={"git": GitConfig(identity=identity), "host_mounts": list(mounts)})


def _resolved(mocker, **values):
    full = {"user.name": None, "user.email": None, **values}
    return mocker.patch("jailbee.git_identity.resolve", return_value=full)


def test_git_identity_ok(tmp_path, mocker):
    from jailbee.doctor import _check_git_identity

    _resolved(mocker, **{"user.name": "Ann", "user.email": "ann@example.com"})

    rows = _check_git_identity(_git_cfg(tmp_path))

    assert len(rows) == 1
    assert rows[0].name == "git identity"
    assert rows[0].ok
    assert rows[0].detail == "Ann <ann@example.com>"


def test_git_identity_missing_email_fails(tmp_path, mocker):
    from jailbee.doctor import _check_git_identity

    _resolved(mocker, **{"user.name": "Ann"})

    rows = _check_git_identity(_git_cfg(tmp_path))

    assert not rows[0].ok
    assert "user.email" in rows[0].detail
    assert "git.user" in rows[0].detail


def test_git_identity_off_skips(tmp_path, mocker):
    from jailbee.doctor import _check_git_identity

    resolve = _resolved(mocker)

    assert _check_git_identity(_git_cfg(tmp_path, identity="off")) == []
    resolve.assert_not_called()


def test_gitconfig_mount_adds_info_row(tmp_path, mocker):
    from jailbee.config import HostMount
    from jailbee.doctor import _check_git_identity

    _resolved(mocker, **{"user.name": "Ann", "user.email": "ann@example.com"})
    gitconfig = tmp_path / ".gitconfig"
    gitconfig.write_text("")
    mount = HostMount(host=gitconfig, container="/home/dev/.gitconfig", readonly=True)

    rows = _check_git_identity(_git_cfg(tmp_path, mounts=[mount]))

    assert [r.name for r in rows] == ["git identity", "git identity source"]
    assert rows[1].ok
    assert "overrides the per-repo identity" in rows[1].detail


def test_run_checks_includes_git_identity(tmp_path, mocker):
    from jailbee import doctor

    rows = [doctor.CheckResult("git identity", True, "x")]
    check = mocker.patch("jailbee.doctor._check_git_identity", return_value=rows)
    cfg = _git_cfg(tmp_path)

    results = run_checks(cfg, MagicMock())

    check.assert_called_once_with(cfg)
    assert rows[0] in results


def _kernel_rig(
    tmp_path: Path,
    *,
    config: str | None,
    apparmor: str | None = "Y",
    lsm: str | None = "lockdown,capability,landlock,yama,apparmor",
) -> dict[str, Path]:
    """Paths for `_check_kernel_features`; None leaves that file absent."""
    import gzip

    proc = tmp_path / "config.gz"
    if config is not None:
        with gzip.open(proc, "wt") as handle:
            handle.write(config)
    enabled = tmp_path / "apparmor-enabled"
    if apparmor is not None:
        enabled.write_text(apparmor + "\n")
    lsm_path = tmp_path / "lsm"
    if lsm is not None:
        lsm_path.write_text(lsm)
    return {
        "proc_config": proc,
        "boot_config": tmp_path / "no-boot-config",
        "apparmor_enabled": enabled,
        "securityfs_lsm": lsm_path,
    }


def _kernel_rows(results: list[CheckResult]) -> dict[str, CheckResult]:
    return {r.name: r for r in results}


def test_kernel_features_pass_on_a_stock_kernel(tmp_path: Path) -> None:
    from jailbee.doctor import _check_kernel_features

    config = "CONFIG_NF_CONNTRACK_BRIDGE=m\nCONFIG_BTRFS_FS=m\nCONFIG_BTRFS_FS_POSIX_ACL=y\n"
    rows = _kernel_rows(_check_kernel_features(**_kernel_rig(tmp_path, config=config)))
    assert set(rows) == {"kernel bridge conntrack", "apparmor"}
    assert all(r.ok for r in rows.values())


def test_kernel_features_flag_missing_bridge_conntrack(tmp_path: Path) -> None:
    """The Apple container machine's default kernel: strict containers fail to
    start on an nftables 'Protocol error' with no hint of the cause."""
    from jailbee.doctor import _check_kernel_features

    config = "# CONFIG_NF_CONNTRACK_BRIDGE is not set\n"
    rows = _kernel_rows(_check_kernel_features(**_kernel_rig(tmp_path, config=config)))
    row = rows["kernel bridge conntrack"]
    assert row.ok is False
    assert "CONFIG_NF_CONNTRACK_BRIDGE" in row.detail
    assert "Protocol error" in row.detail


def test_kernel_features_flag_btrfs_without_posix_acl(tmp_path: Path) -> None:
    from jailbee.doctor import _check_kernel_features

    config = "CONFIG_NF_CONNTRACK_BRIDGE=y\nCONFIG_BTRFS_FS=y\n"
    rig = _kernel_rig(tmp_path, config=config)
    rows = _kernel_rows(_check_kernel_features(**rig, btrfs_in_use=True))
    assert rows["kernel btrfs ACLs"].ok is False
    assert "CONFIG_BTRFS_FS_POSIX_ACL" in rows["kernel btrfs ACLs"].detail


def test_kernel_features_ignore_btrfs_acls_without_a_btrfs_pool(tmp_path: Path) -> None:
    """A host on a `dir` or ZFS pool never copies through btrfs; flagging the
    kernel option there would turn doctor red for nothing."""
    from jailbee.doctor import _check_kernel_features

    config = "CONFIG_NF_CONNTRACK_BRIDGE=y\nCONFIG_BTRFS_FS=y\n"
    rows = _kernel_rows(_check_kernel_features(**_kernel_rig(tmp_path, config=config)))
    assert "kernel btrfs ACLs" not in rows


def test_btrfs_pool_in_use_reads_the_pool_drivers() -> None:
    from unittest.mock import MagicMock

    from jailbee.doctor import _btrfs_pool_in_use

    incus = MagicMock()
    incus.list_storage_pools.return_value = [{"driver": "dir"}, {"driver": "btrfs"}]
    assert _btrfs_pool_in_use(incus, True) is True
    incus.list_storage_pools.return_value = [{"driver": "zfs"}]
    assert _btrfs_pool_in_use(incus, True) is False
    assert _btrfs_pool_in_use(incus, False) is False


def test_kernel_features_skip_option_checks_without_a_readable_config(tmp_path: Path) -> None:
    from jailbee.doctor import _check_kernel_features

    rows = _kernel_rows(_check_kernel_features(**_kernel_rig(tmp_path, config=None)))
    assert set(rows) == {"apparmor"}


def test_kernel_features_read_the_boot_config_when_proc_has_none(tmp_path: Path) -> None:
    from jailbee.doctor import _check_kernel_features

    paths = _kernel_rig(tmp_path, config=None)
    paths["boot_config"].write_text("# CONFIG_NF_CONNTRACK_BRIDGE is not set\n")
    rows = _kernel_rows(_check_kernel_features(**paths))
    assert rows["kernel bridge conntrack"].ok is False


def test_kernel_features_flag_apparmor_without_securityfs(tmp_path: Path) -> None:
    """AppArmor compiled in and enabled, but nothing mounted securityfs."""
    from jailbee.doctor import _check_kernel_features

    rows = _kernel_rows(_check_kernel_features(**_kernel_rig(tmp_path, config=None, lsm=None)))
    assert rows["apparmor"].ok is False
    assert "securityfs" in rows["apparmor"].detail


def test_kernel_features_flag_apparmor_missing_from_the_lsm_list(tmp_path: Path) -> None:
    from jailbee.doctor import _check_kernel_features

    rig = _kernel_rig(tmp_path, config=None, lsm="lockdown,capability,yama")
    rows = _kernel_rows(_check_kernel_features(**rig))
    assert rows["apparmor"].ok is False
    assert "lsm=" in rows["apparmor"].detail


def test_kernel_features_accept_a_kernel_without_apparmor(tmp_path: Path) -> None:
    """An SELinux host has no AppArmor; that is a fact to report, not a failure."""
    from jailbee.doctor import _check_kernel_features

    rows = _kernel_rows(_check_kernel_features(**_kernel_rig(tmp_path, config=None, apparmor=None)))
    assert rows["apparmor"].ok is True
    assert "not enabled" in rows["apparmor"].detail


def test_doctor_reports_broker_inactive(mocker) -> None:
    from jailbee.doctor import _check_broker

    mocker.patch("jailbee.orchestration.service.status", return_value="inactive")

    check = _check_broker()

    assert check.name == "broker"
    assert check.ok is False
    assert "jb setup" in check.detail


def test_doctor_reports_broker_active(mocker) -> None:
    from jailbee.doctor import _check_broker

    mocker.patch("jailbee.orchestration.service.status", return_value="active")

    check = _check_broker()

    assert check.ok is True
    assert check.detail == "active"
