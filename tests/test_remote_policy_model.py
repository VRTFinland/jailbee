"""`RemotePolicy`: the transport-agnostic remote permissions, shared by SSH and web."""

from __future__ import annotations

import pytest
import yaml
from pydantic import ValidationError

from jailbee.config.models_remote import (
    RemoteCommandPolicy,
    RemotePolicy,
    RemoteSSHConfig,
    RemoteWebConfig,
)
from jailbee.global_config import GlobalConfig, load_global_config

POLICY_KEYS = {
    "agent_chat",
    "commands",
    "restrict_host",
    "excluded_repos",
    "mount_roots",
    "mounts",
    "credential_groups",
    "repo_remove",
    "orchestration",
    "network",
    "files",
    "rdp",
}


@pytest.mark.parametrize("config_type", [RemoteWebConfig, RemoteSSHConfig])
@pytest.mark.parametrize(
    "mode, expected", [("disabled", False), ("allowlist", True), ("full", True)]
)
@pytest.mark.parametrize("explicit", [None, False, True])
def test_agent_chat_follows_command_mode_unless_explicit(config_type, mode, expected, explicit):
    commands = RemoteCommandPolicy(mode=mode, allow=["ls"] if mode == "allowlist" else [])
    policy = config_type(commands=commands, agent_chat=explicit)
    assert policy.agent_chat_enabled() is (expected if explicit is None else explicit)
    assert policy.policy.agent_chat_enabled() is (expected if explicit is None else explicit)


def test_web_defaults_match_ssh_for_commands_and_orchestration():
    # The web gets the same remote-policy defaults as SSH, so agent chat
    # and file reading are on out of the box; host access stays off.
    web = GlobalConfig().remote.web
    assert web.commands.mode == "full"
    assert web.commands.allow == []
    assert web.orchestration == "ssh"
    assert web.agent_chat_enabled() is True
    assert web.policy.agent_chat_enabled() is True
    assert web.policy.files_enabled() is True
    assert web.files.enabled is True
    assert web.restrict_host is True
    assert web.mounts is False
    assert web.mount_roots == []
    assert web.network is False
    assert web.rdp is False
    assert web.excluded_repos == []


@pytest.mark.parametrize("transport", ["ssh", "web"])
def test_credential_group_unlock_is_host_global_and_survives_policy_projection(tmp_path, transport):
    path = tmp_path / "global.yaml"
    path.write_text(yaml.safe_dump({"remote": {transport: {"credential_groups": True}}}))
    config = getattr(load_global_config(path)[0].remote, transport)
    assert config.credential_groups is True
    assert config.policy.credential_groups is True
    assert getattr(GlobalConfig().remote, transport).credential_groups is False


@pytest.mark.parametrize("transport", ["ssh", "web"])
def test_repo_remove_unlock_defaults_off_and_survives_policy_projection(tmp_path, transport):
    from jailbee.remote_ssh.router import RemoteUnlocks

    default = getattr(GlobalConfig().remote, transport)
    assert default.repo_remove is False
    assert default.policy.repo_remove is False
    path = tmp_path / "global.yaml"
    path.write_text(yaml.safe_dump({"remote": {transport: {"repo_remove": True}}}))
    config = getattr(load_global_config(path)[0].remote, transport)
    assert config.repo_remove is True
    assert config.policy.repo_remove is True
    assert RemoteUnlocks.of(config.policy, transport=transport).repo_remove is True


def test_web_and_ssh_share_the_remote_transport_defaults():
    assert RemoteWebConfig().policy == RemoteSSHConfig().policy


def test_web_restrict_host_cannot_be_turned_off():
    with pytest.raises(ValidationError, match="restrict_host"):
        RemoteWebConfig(restrict_host=False)


WEB_SERVER_KEYS = {"listen", "port", "auth", "uploads"}


def test_web_upload_limits_have_safe_defaults_and_validation():
    uploads = RemoteWebConfig().uploads
    assert (uploads.enabled, uploads.max_file_mib, uploads.max_files, uploads.max_request_mib) == (
        True,
        500,
        10,
        1024,
    )
    for override in (
        {"max_file_mib": 0},
        {"max_files": 0},
        {"max_request_mib": 0},
        {"max_file_mib": 2, "max_request_mib": 1},
    ):
        with pytest.raises(ValidationError):
            RemoteWebConfig.model_validate({"uploads": override})


def test_web_has_policy_fields_plus_server_settings():
    assert set(RemoteWebConfig.model_fields) == POLICY_KEYS | WEB_SERVER_KEYS
    assert set(RemotePolicy.model_fields) == POLICY_KEYS
    with pytest.raises(ValidationError):
        RemoteWebConfig(shell=True)


def test_web_server_defaults_bind_loopback_on_its_own_port_with_auth_on():
    web = GlobalConfig().remote.web
    assert web.listen == "127.0.0.1"
    assert web.port == 8910
    assert web.auth.enabled is True


def test_web_server_settings_round_trip_from_yaml(tmp_path):
    path = tmp_path / "global.yaml"
    path.write_text(
        yaml.safe_dump(
            {"remote": {"web": {"listen": "::", "port": 9000, "auth": {"enabled": False}}}}
        )
    )
    web = load_global_config(path)[0].remote.web
    assert (web.listen, web.port, web.auth.enabled) == ("::", 9000, False)
    # The server settings never leak into the transport-neutral policy.
    assert set(type(web.policy).model_fields) == POLICY_KEYS


@pytest.mark.parametrize(
    "override",
    [{"listen": "localhost"}, {"port": 0}, {"port": 70000}, {"auth": {"enable": True}}],
)
def test_web_server_settings_reject_bad_values(override):
    with pytest.raises(ValidationError):
        RemoteWebConfig.model_validate(override)


def test_web_file_reader_settings_are_not_the_ssh_transfer_switch():
    full = RemoteWebConfig(commands=RemoteCommandPolicy(mode="full"))
    assert full.files.enabled is True
    assert full.policy.files is None
    disabled = RemoteWebConfig.model_validate({"files": {"enabled": False}})
    assert disabled.files.enabled is False
    assert disabled.policy.files is None


def test_ssh_keeps_its_own_defaults():
    ssh = RemoteSSHConfig()
    assert ssh.agent_chat_enabled() is True
    assert RemoteSSHConfig(agent_chat=False).policy.agent_chat is False
    assert RemoteWebConfig(agent_chat=False).policy.agent_chat is False
    assert ssh.commands.mode == "full"
    assert ssh.orchestration == "ssh"
    assert ssh.restrict_host is True


def test_ssh_yaml_loads_to_the_same_values_and_exposes_its_policy(tmp_path):
    path = tmp_path / "global.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "remote": {
                    "ssh": {
                        "listen": "::1",
                        "port": 2222,
                        "commands": {"mode": "allowlist", "allow": ["ls"]},
                        "excluded_repos": ["secret"],
                        "mounts": True,
                        "network": True,
                        "files": False,
                        "rdp": True,
                        "orchestration": "orchestrator",
                        "waypipe": False,
                    }
                }
            }
        )
    )
    gcfg, _ = load_global_config(path)
    ssh = gcfg.remote.ssh
    assert (ssh.listen, ssh.port, ssh.waypipe) == ("::1", 2222, False)
    assert ssh.commands.allow == ["ls"]

    policy = ssh.policy
    assert type(policy) is RemotePolicy
    assert policy.commands.mode == "allowlist"
    assert policy.excluded_repos == ["secret"]
    assert policy.mounts and policy.network and policy.rdp
    assert policy.files is False
    assert policy.orchestration == "orchestrator"
    assert policy.restrict_host is True


def test_policy_follows_model_copy_updates():
    ssh = RemoteSSHConfig().model_copy(update={"network": True})
    assert ssh.policy.network is True


def test_web_policy_is_a_plain_remote_policy_and_loads_from_yaml(tmp_path):
    path = tmp_path / "global.yaml"
    path.write_text(
        yaml.safe_dump({"remote": {"web": {"commands": {"mode": "full"}, "excluded_repos": ["x"]}}})
    )
    gcfg, _ = load_global_config(path)
    policy = gcfg.remote.web.policy
    assert type(policy) is RemotePolicy
    assert policy.commands.mode == "full"
    assert policy.excluded_repos == ["x"]
    assert policy.restrict_host is True


def test_web_validation_errors_name_remote_web():
    with pytest.raises(ValidationError, match=r"remote\.web\.excluded_repos"):
        RemoteWebConfig(excluded_repos=["a", "a"])


def _load_web(tmp_path, web):
    path = tmp_path / "global.yaml"
    path.write_text(yaml.safe_dump({"remote": {"web": web}}))
    return load_global_config(path)[0].remote.web


def test_web_commands_block_without_mode_loads_as_disabled(tmp_path):
    web = _load_web(tmp_path, {"commands": {"allow": ["ls"]}})
    assert web.commands.mode == "disabled"
    assert web.policy.commands.mode == "disabled"
    assert web.agent_chat_enabled() is False


def test_web_with_login_off_fails_closed_unless_set_explicitly(tmp_path):
    # SSH has no unauthenticated mode, so SSH parity cannot cover anonymous
    # browsers: commands, chat and orchestration default off without a login.
    web = _load_web(tmp_path, {"auth": {"enabled": False}})
    assert web.commands.mode == "disabled"
    assert web.agent_chat_enabled() is False
    assert web.orchestration == "off"
    assert (web.policy.commands.mode, web.policy.orchestration) == ("disabled", "off")
    # Login on keeps the SSH-parity defaults.
    on = _load_web(tmp_path, {"auth": {"enabled": True}})
    assert (on.commands.mode, on.orchestration, on.agent_chat_enabled()) == ("full", "ssh", True)


def test_web_with_login_off_honours_explicit_policy_values(tmp_path):
    web = _load_web(
        tmp_path, {"auth": {"enabled": False}, "commands": {"mode": "full"}, "orchestration": "ssh"}
    )
    assert (web.commands.mode, web.orchestration, web.agent_chat_enabled()) == ("full", "ssh", True)
    chat_only = _load_web(tmp_path, {"auth": {"enabled": False}, "agent_chat": True})
    assert (chat_only.commands.mode, chat_only.agent_chat_enabled()) == ("disabled", True)
    # The fail-closed values are derived, not written: they never read as explicit.
    assert "commands" not in _load_web(tmp_path, {"auth": {"enabled": False}}).model_fields_set
