"""Tests for the host-global remote SSH policy."""

import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from jailbee.config import ConfigError
from jailbee.config.models_remote import (
    RemoteCommandPolicy,
    RemoteConfig,
    RemoteMountRoot,
    RemoteSSHConfig,
)
from jailbee.global_config import GlobalConfig, validate_global_raw


def test_gpg_defaults_off() -> None:
    assert RemoteSSHConfig().gpg is False


def test_gpg_parses_true(tmp_path: Path) -> None:
    from jailbee.global_config import load_global_config

    path = tmp_path / "global.yaml"
    path.write_text("remote: {ssh: {gpg: true}}\n")
    config, _ = load_global_config(path)
    assert config.remote.ssh.gpg is True


def test_remote_ssh_defaults_enable_all_routes_with_full_commands() -> None:
    ssh = GlobalConfig().remote.ssh
    assert ssh.listen == "127.0.0.1"
    assert ssh.port == 8022
    assert ssh.dashboard is True
    assert ssh.default_entrypoint == "help"
    assert ssh.console is True
    assert ssh.exec is True
    assert ssh.commands.mode == "full"
    assert ssh.commands.allow == []
    assert ssh.excluded_repos == []


@pytest.mark.parametrize(
    ("mode", "allow"),
    [("allowlist", ["git pull"]), ("full", [])],
)
def test_command_entrypoint_accepts_an_enabled_policy(mode: str, allow: list[str]) -> None:
    ssh = RemoteSSHConfig(
        exec=True,
        commands=RemoteCommandPolicy(mode=mode, allow=allow),
    )

    assert ssh.exec is True
    assert ssh.commands.mode == mode
    assert ssh.commands.allow == allow


def test_disabled_command_policy_does_not_disable_routes() -> None:
    ssh = RemoteSSHConfig(commands=RemoteCommandPolicy(mode="disabled"))
    assert (ssh.dashboard, ssh.console, ssh.exec) == (True, True, True)


def test_allowlist_mode_requires_at_least_one_leaf() -> None:
    with pytest.raises(ValidationError, match="allowlist"):
        RemoteCommandPolicy(mode="allowlist", allow=[])


def test_all_entrypoints_cannot_be_disabled() -> None:
    with pytest.raises(ValidationError, match="at least one"):
        RemoteSSHConfig(dashboard=False, console=False, exec=False)


@pytest.mark.parametrize("entrypoint", ["dashboard", "console"])
def test_default_entrypoint_must_be_enabled(entrypoint: str) -> None:
    with pytest.raises(ValidationError, match="default_entrypoint"):
        RemoteSSHConfig(
            default_entrypoint=entrypoint,
            dashboard=entrypoint != "dashboard",
            console=entrypoint != "console",
            exec=True,
            commands=RemoteCommandPolicy(mode="full"),
        )


def test_default_entrypoint_rejects_one_shot_commands() -> None:
    with pytest.raises(ValidationError, match="default_entrypoint"):
        RemoteSSHConfig(default_entrypoint="ls")


@pytest.mark.parametrize("port", [0, 65536])
def test_port_must_be_in_tcp_range(port: int) -> None:
    with pytest.raises(ValidationError):
        RemoteSSHConfig(port=port)


# --- remote.ssh.mount_roots / mounts ---------------------------------------


def test_mount_roots_default_empty_and_mounts_off() -> None:
    ssh = RemoteSSHConfig()
    assert ssh.mount_roots == []
    assert ssh.mounts is False


def test_mount_root_defaults_to_readonly_all_repos(tmp_path: Path) -> None:
    root = RemoteMountRoot(path=tmp_path.resolve())
    assert root.readonly is True
    assert root.repos == []


def test_mount_root_must_be_absolute() -> None:
    with pytest.raises(ValidationError, match="absolute"):
        RemoteMountRoot(path=Path("data/sets"))


def test_mount_root_must_be_its_own_realpath(tmp_path: Path) -> None:
    real = tmp_path.resolve() / "real"
    real.mkdir()
    link = tmp_path.resolve() / "link"
    link.symlink_to(real)
    with pytest.raises(ValidationError, match=re.escape(str(real))):
        RemoteMountRoot(path=link)
    with pytest.raises(ValidationError, match="resolved"):
        RemoteMountRoot(path=Path(f"{real}/../real"))


@pytest.mark.parametrize("which", ["root", "home", "home_parent"])
def test_root_may_not_be_home_or_an_ancestor(which: str) -> None:
    home = Path.home().resolve()
    path = {"root": Path("/"), "home": home, "home_parent": home.parent}[which]
    with pytest.raises(ValidationError, match="too broad"):
        RemoteMountRoot(path=path)


def test_root_may_not_hold_jailbee_own_dirs(monkeypatch, tmp_path: Path) -> None:
    cfg_home = tmp_path.resolve() / "xdg-config"
    (cfg_home / "jailbee").mkdir(parents=True)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg_home))
    with pytest.raises(ValidationError, match="JailBee"):
        RemoteMountRoot(path=cfg_home)
    with pytest.raises(ValidationError, match="JailBee"):
        RemoteMountRoot(path=cfg_home / "jailbee")


def test_mount_root_repos_are_prefixes(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="prefixes"):
        RemoteMountRoot(path=tmp_path.resolve(), repos=["Not A Prefix"])
    with pytest.raises(ValidationError, match="duplicates"):
        RemoteMountRoot(path=tmp_path.resolve(), repos=["app", "app"])


def test_mount_roots_reject_duplicate_paths(tmp_path: Path) -> None:
    p = tmp_path.resolve()
    with pytest.raises(ValidationError, match="duplicate"):
        RemoteSSHConfig(mount_roots=[RemoteMountRoot(path=p), RemoteMountRoot(path=p)])


def test_mount_roots_require_restrict_host(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="restrict_host"):
        RemoteSSHConfig(restrict_host=False, mount_roots=[RemoteMountRoot(path=tmp_path.resolve())])
    # the trust-everything switch has no such coupling
    assert RemoteSSHConfig(restrict_host=False, mounts=True).mounts is True


def test_mount_roots_load_from_global_yaml(tmp_path: Path) -> None:
    p = tmp_path.resolve()
    gcfg = GlobalConfig.model_validate(
        {"remote": {"ssh": {"mount_roots": [{"path": str(p), "repos": ["app"]}]}}}
    )
    (root,) = gcfg.remote.ssh.mount_roots
    assert root.path == p and root.readonly is True and root.repos == ["app"]


def test_listen_must_be_an_ip_literal() -> None:
    with pytest.raises(ValidationError):
        RemoteSSHConfig(listen="localhost")


@pytest.mark.parametrize("entry", [" git pull", "git pull ", "--help", "git --help"])
def test_allowlist_rejects_non_command_paths(entry: str) -> None:
    with pytest.raises(ValidationError, match="command paths"):
        RemoteCommandPolicy(mode="allowlist", allow=[entry])


def test_allowlist_rejects_duplicates() -> None:
    with pytest.raises(ValidationError, match="duplicates"):
        RemoteCommandPolicy(mode="allowlist", allow=["git pull", "git pull"])


@pytest.mark.parametrize(
    ("model", "kwargs"),
    [
        (RemoteCommandPolicy, {"unknown": True}),
        (RemoteSSHConfig, {"unknown": True}),
        (RemoteConfig, {"unknown": True}),
    ],
)
def test_remote_models_reject_unknown_keys(model, kwargs: dict[str, object]) -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        model(**kwargs)


@pytest.mark.parametrize("mode", ["allowlist", "full"])
def test_global_validation_accepts_public_allowlist_leaves(tmp_path, mode: str) -> None:
    cfg = validate_global_raw(
        {
            "remote": {
                "ssh": {
                    "exec": True,
                    "commands": {"mode": mode, "allow": ["git pull"]},
                }
            }
        },
        tmp_path / "global.yaml",
    )
    assert cfg.remote.ssh.commands.allow == ["git pull"]


@pytest.mark.parametrize("mode", ["allowlist", "full"])
def test_global_validation_rejects_unknown_allowlist_leaves(tmp_path, mode: str) -> None:
    path = tmp_path / "global.yaml"
    with pytest.raises(
        ConfigError,
        match=rf"(?s)Global config validation failed in {path}:.*git explode",
    ):
        validate_global_raw(
            {
                "remote": {
                    "ssh": {
                        "exec": True,
                        "commands": {"mode": mode, "allow": ["git explode"]},
                    }
                }
            },
            path,
        )


def test_restrict_host_defaults_on_and_accepts_false() -> None:
    from jailbee.config.models_remote import RemoteSSHConfig

    assert RemoteSSHConfig().restrict_host is True
    assert RemoteSSHConfig(restrict_host=False).restrict_host is False


def test_excluded_repos_accepts_valid_unregistered_prefix() -> None:
    assert RemoteSSHConfig(excluded_repos=["future-repo-2"]).excluded_repos == ["future-repo-2"]


@pytest.mark.parametrize("prefixes", [["secret", "secret"], ["Project"]])
def test_excluded_repos_reject_duplicates_and_invalid_prefixes(prefixes: list[str]) -> None:
    with pytest.raises(ValidationError):
        RemoteSSHConfig(excluded_repos=prefixes)


def test_excluded_repos_require_host_restrictions() -> None:
    with pytest.raises(ValidationError, match="restrict_host"):
        RemoteSSHConfig(excluded_repos=["secret"], restrict_host=False)


def test_gui_is_off_by_default():
    from jailbee.config.models_remote import RemoteSSHConfig

    assert RemoteSSHConfig().rdp is False


def test_gui_can_be_turned_on():
    from jailbee.config.models_remote import RemoteSSHConfig

    assert RemoteSSHConfig(rdp=True).rdp is True


def test_files_defaults_off_and_accepts_true() -> None:
    from jailbee.config.models_remote import RemoteSSHConfig

    assert RemoteSSHConfig().files is None
    assert RemoteSSHConfig(files=True).files is True


@pytest.mark.parametrize("value", [0, -1, True, 1.5, "64GiB", 2**63])
def test_ssh_size_limit_requires_positive_integer_bytes(value) -> None:
    with pytest.raises(ValidationError, match="max_file_size"):
        RemoteSSHConfig.model_validate({"max_file_size": value})


def test_network_defaults_off_and_accepts_true() -> None:
    from jailbee.config.models_remote import RemoteSSHConfig

    assert RemoteSSHConfig().network is False
    assert RemoteSSHConfig(network=True).network is True


def test_rdp_off_and_waypipe_on_by_default() -> None:
    ssh = RemoteSSHConfig()
    assert ssh.rdp is False
    assert ssh.waypipe is True


@pytest.mark.parametrize(
    ("mode", "allow", "expected"),
    [("full", [], True), ("allowlist", ["ls"], False), ("disabled", [], False)],
)
def test_files_unset_follows_the_command_policy(mode, allow, expected) -> None:
    ssh = RemoteSSHConfig(
        commands=RemoteCommandPolicy(mode=mode, allow=allow),
        dashboard=True,
        console=mode != "disabled",
        exec=mode != "disabled",
    )
    assert ssh.files is None
    assert ssh.files_enabled() is expected


@pytest.mark.parametrize("explicit", [True, False])
def test_an_explicit_files_value_always_wins(explicit) -> None:
    for mode, allow in (("full", []), ("allowlist", ["ls"])):
        ssh = RemoteSSHConfig(files=explicit, commands=RemoteCommandPolicy(mode=mode, allow=allow))
        assert ssh.files_enabled() is explicit


def test_files_unset_survives_a_dump_round_trip() -> None:
    ssh = RemoteSSHConfig.model_validate_json(RemoteSSHConfig().model_dump_json())
    assert ssh.files is None


def test_orchestration_setting_defaults_ssh() -> None:
    assert RemoteSSHConfig().orchestration == "ssh"


@pytest.mark.parametrize(("value", "level"), [(True, "ssh"), (False, "off")])
def test_orchestration_setting_accepts_booleans(value: bool, level: str) -> None:
    assert RemoteSSHConfig(orchestration=value).orchestration == level


def test_orchestration_boolean_from_yaml(tmp_path) -> None:
    from jailbee.global_config import load_global_config

    path = tmp_path / "global.yaml"
    path.write_text("remote:\n  ssh:\n    orchestration: true\n")
    config, _ = load_global_config(path)
    assert config.remote.ssh.orchestration == "ssh"


def test_orchestration_setting_rejects_unknown_level() -> None:
    with pytest.raises(ValidationError):
        RemoteSSHConfig(orchestration="all")
