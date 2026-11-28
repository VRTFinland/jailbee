"""The shared remote checks under `remote.web`: SSH's defaults, host access always off."""

from __future__ import annotations

from pathlib import Path

import pytest

from jailbee.config.models_remote import (
    RemoteMountRoot,
    RemotePolicy,
    RemoteSSHConfig,
    RemoteWebConfig,
)
from jailbee.remote_ssh.mount_policy import grantable_kinds, remote_mount_grant
from jailbee.remote_ssh.orchestration_policy import grant_bound
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.remote_ssh.router import (
    NO_UNLOCKS,
    RemoteUnlocks,
    RouteError,
    allowed_command_paths,
    policy_allows,
)


def _web() -> RemotePolicy:
    return RemoteWebConfig().policy


def test_default_web_policy_allows_the_commands_ssh_allows() -> None:
    policy, ssh = _web(), RemoteSSHConfig().policy
    unlocks = RemoteUnlocks.of(policy, transport="web")
    assert unlocks == RemoteUnlocks(agent_chat=True, orchestration=True, transport="web")
    allowed = allowed_command_paths(
        policy.commands, restrict_host=policy.restrict_host, unlocks=unlocks
    )
    assert "ls" in allowed
    assert "agent say" in allowed
    assert allowed == allowed_command_paths(
        ssh.commands, restrict_host=True, unlocks=RemoteUnlocks.of(ssh, transport="web")
    )
    policy_allows(("ls",), policy.commands, restrict_host=policy.restrict_host, unlocks=unlocks)


def test_disabled_web_policy_refuses_every_command() -> None:
    policy = RemoteWebConfig(commands={"mode": "disabled"}).policy
    unlocks = RemoteUnlocks.of(policy, transport="web")
    assert unlocks == RemoteUnlocks(agent_chat=False, orchestration=True, transport="web")
    assert (
        allowed_command_paths(policy.commands, restrict_host=policy.restrict_host, unlocks=unlocks)
        == frozenset()
    )
    with pytest.raises(RouteError):
        policy_allows(("ls",), policy.commands, restrict_host=policy.restrict_host, unlocks=unlocks)


def test_default_web_policy_refuses_host_access() -> None:
    policy = _web()
    assert policy.restrict_host is True
    for argv in (("config", "edit"), ("mount",), ("orchestrate", "grant")):
        with pytest.raises(RouteError):
            policy_allows(
                argv, policy.commands, restrict_host=policy.restrict_host, unlocks=NO_UNLOCKS
            )


def test_web_refusal_names_the_web_switch() -> None:
    policy = RemotePolicy(commands={"mode": "full"}, orchestration="off")
    unlocks = RemoteUnlocks.of(policy, transport="web")
    with pytest.raises(RouteError, match=r"remote\.web\.orchestration"):
        policy_allows(
            ("orchestrate", "grant"), policy.commands, restrict_host=True, unlocks=unlocks
        )


def test_default_web_policy_refuses_mounts(make_cfg, tmp_path: Path) -> None:
    host = (tmp_path / "t" / "data").resolve()
    host.mkdir(parents=True)
    cfg = make_cfg(tmp_path, optional_mounts={"d": {"host": str(host), "container": "/d"}})
    policy = _web()
    decision = remote_mount_grant(policy, cfg, "d", transport="web")
    assert isinstance(decision, str)
    assert "remote.web.mount_roots" in decision
    assert grantable_kinds(policy, cfg, transport="web") == ()


def test_web_mount_root_grants_only_that_root(make_cfg, tmp_path: Path) -> None:
    host = (tmp_path / "t" / "data").resolve()
    host.mkdir(parents=True)
    cfg = make_cfg(tmp_path, optional_mounts={"d": {"host": str(host), "container": "/d"}})
    policy = RemotePolicy(mount_roots=[RemoteMountRoot(path=host)])
    assert grantable_kinds(policy, cfg, transport="web") == ("d",)


def test_default_web_policy_bounds_grants_like_ssh() -> None:
    bound = grant_bound(_web(), ["data"], None)
    assert bound is not None
    assert bound == grant_bound(RemoteSSHConfig().policy, ["data"], None)


def test_web_orchestration_off_has_no_grant_bound() -> None:
    assert grant_bound(RemoteWebConfig(orchestration="off").policy, ["data"], None) is None


def test_repo_scope_reads_the_policy_excluded_repos() -> None:
    scope = RemoteRepoScope.of(RemotePolicy(excluded_repos=["secret"]))
    assert not scope.allows("secret")
    assert scope.allows("other")


# ---- one transport type, and the session policy lives outside cli.py ----------------


def test_remote_transport_only_names_known_transports():
    from jailbee.remote_ssh import session

    assert session.remote_transport({session.REMOTE_TRANSPORT_ENV: "web"}) == "web"
    assert session.remote_transport({session.REMOTE_TRANSPORT_ENV: "ssh"}) == "ssh"
    assert session.remote_transport({session.REMOTE_TRANSPORT_ENV: "carrier-pigeon"}) is None
    assert session.policy_transport({session.REMOTE_TRANSPORT_ENV: "carrier-pigeon"}) == "ssh"


@pytest.mark.parametrize("transport, expected_files", [("ssh", True), ("web", None)])
def test_remote_session_policy_picks_the_policy_of_the_sessions_transport(
    transport: str, expected_files: bool | None
) -> None:
    from jailbee.config.models_remote import RemoteConfig
    from jailbee.remote_ssh import session

    remote = RemoteConfig.model_validate(
        {
            "ssh": {"files": True, "excluded_repos": ["ssh-only"]},
            "web": {"excluded_repos": ["web-only"], "files": {"enabled": True}},
        }
    )
    environ = {session.REMOTE_RESTRICTED_ENV: "1", session.REMOTE_TRANSPORT_ENV: transport}
    policy = session.remote_session_policy(lambda: remote, environ)
    assert type(policy) is RemotePolicy
    assert policy.excluded_repos == [f"{transport}-only"]
    assert policy.files is expected_files


def test_remote_session_policy_is_none_and_unread_when_unrestricted():
    from jailbee.remote_ssh import session

    def boom():
        raise AssertionError("global.yaml must not be read for a local session")

    assert session.remote_session_policy(boom, {}) is None
