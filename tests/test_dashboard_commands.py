"""Tests for dashboard command input parsing and completion."""

from __future__ import annotations

import pytest

from jailbee.config.models_remote import RemoteCommandPolicy, RemotePolicy, RemoteSSHConfig
from jailbee.dashboard.commands import (
    apply_completion,
    check_dashboard_command,
    command_argv,
    completion_candidates,
    insert_options_before_separator,
    permitted,
)
from jailbee.remote_ssh.router import RemoteUnlocks, RouteError
from jailbee.remote_ssh.session import REMOTE_EXCLUDED_REPOS_ENV, REMOTE_TRANSPORT_ENV


def test_completion_respects_default_and_disabled_remote_policy() -> None:
    from jailbee.remote_ssh.router import allowed_command_paths

    full = RemoteSSHConfig()
    disabled = RemoteSSHConfig(commands=RemoteCommandPolicy(mode="disabled"))

    full_paths = allowed_command_paths(full.commands, restrict_host=full.restrict_host)
    disabled_paths = allowed_command_paths(disabled.commands, restrict_host=disabled.restrict_host)

    assert "merge" in completion_candidates("m", (), full_paths)
    assert completion_candidates("m", (), disabled_paths) == ()


@pytest.mark.parametrize(
    ("argv", "policy"),
    [
        (["merge", "alpha"], RemoteSSHConfig(commands=RemoteCommandPolicy(mode="disabled"))),
        (["merge", "alpha"], RemoteSSHConfig(commands=RemoteCommandPolicy(mode="disabled"))),
        (
            ["merge", "alpha"],
            RemoteSSHConfig(
                exec=True,
                commands=RemoteCommandPolicy(mode="allowlist", allow=["git pull"]),
            ),
        ),
        (["config", "edit"], RemoteSSHConfig(exec=True, commands=RemoteCommandPolicy(mode="full"))),
        (
            ["pr", "push", "--yes"],
            RemoteSSHConfig(exec=True, commands=RemoteCommandPolicy(mode="full")),
        ),
        (
            ["merge", "--config", "/tmp/host.yaml", "alpha"],
            RemoteSSHConfig(exec=True, commands=RemoteCommandPolicy(mode="full")),
        ),
    ],
)
def test_ssh_dashboard_command_refuses_commands_outside_policy(
    argv: list[str], policy: RemoteSSHConfig
) -> None:
    with pytest.raises(RouteError):
        check_dashboard_command(argv, policy, transport="ssh")


def test_ssh_dashboard_merge_alias_uses_canonical_allowlist() -> None:
    policy = RemoteSSHConfig(
        exec=True, commands=RemoteCommandPolicy(mode="allowlist", allow=["git merge"])
    )
    check_dashboard_command(["merge", "alpha"], policy, transport="ssh")


@pytest.mark.parametrize("snapshot", [None, "not-json"])
def test_ssh_dashboard_fails_closed_without_valid_scope_snapshot(
    monkeypatch, snapshot: str | None
) -> None:
    monkeypatch.setenv(REMOTE_TRANSPORT_ENV, "ssh")
    if snapshot is None:
        monkeypatch.delenv(REMOTE_EXCLUDED_REPOS_ENV, raising=False)
    else:
        monkeypatch.setenv(REMOTE_EXCLUDED_REPOS_ENV, snapshot)
    policy = RemoteSSHConfig(commands=RemoteCommandPolicy(mode="full"))

    with pytest.raises(ValueError, match="Invalid SSH repository policy snapshot"):
        check_dashboard_command(["git", "pull"], policy, transport="ssh")


def test_ssh_dashboard_exclusions_gate_aggregate_option(monkeypatch) -> None:
    monkeypatch.setenv(REMOTE_TRANSPORT_ENV, "ssh")
    monkeypatch.setenv(REMOTE_EXCLUDED_REPOS_ENV, '["secret"]')
    policy = RemoteSSHConfig(commands=RemoteCommandPolicy(mode="full"))

    check_dashboard_command(["ls", "--all"], policy, transport="ssh")
    # Canonical/hidden aliases are classified through the same remote policy.
    check_dashboard_command(["merge", "--into=main"], policy, transport="ssh")
    # Value-form path options are parsed by Click and rejected by host policy.
    with pytest.raises(RouteError, match="--config"):
        check_dashboard_command(["ls", "--config=/etc/passwd"], policy, transport="ssh")


def test_ssh_dashboard_commands_policy_is_independent_of_exec_flag() -> None:
    policy = RemoteSSHConfig(
        exec=False,
        commands=RemoteCommandPolicy(mode="allowlist", allow=["git merge"]),
    )
    check_dashboard_command(["merge", "alpha"], policy, transport="ssh")


def test_ssh_nested_dashboard_cannot_supply_server_policy_transport() -> None:
    policy = RemoteSSHConfig(
        exec=True,
        restrict_host=False,
        commands=RemoteCommandPolicy(mode="full"),
    )
    with pytest.raises(RouteError):
        check_dashboard_command(
            ["dashboard", "--remote-policy-json", '{"exec":true,"commands":{"mode":"full"}}'],
            policy,
            transport="ssh",
        )


def test_local_dashboard_command_does_not_apply_ssh_policy() -> None:
    check_dashboard_command(["config", "edit"], None, transport="none")


def test_merge_alias_gets_selected_source() -> None:
    assert command_argv("merge --into beta", "alpha") == ["merge", "--into", "beta", "alpha"]


def test_canonical_merge_gets_selected_source() -> None:
    assert command_argv("git merge beta", "alpha") == ["git", "merge", "beta"]


@pytest.mark.parametrize("verb", ["pr bind", "pr unbind"])
def test_pr_binding_commands_get_selected_container(verb: str) -> None:
    assert command_argv(verb, "alpha") == [*verb.split(), "alpha"]


def test_shell_gets_selected_container() -> None:
    assert command_argv("shell", "alpha") == ["shell", "alpha"]


def test_explicit_shell_target_wins() -> None:
    assert command_argv("shell beta", "alpha") == ["shell", "beta"]


def test_new_does_not_get_container_inserted() -> None:
    assert command_argv("new branch", "alpha") == ["new", "branch"]


def test_multiword_command_gets_selected_container() -> None:
    assert command_argv("git diff", "alpha") == ["git", "diff", "alpha"]


def test_quoted_arguments_are_argv_not_shell() -> None:
    assert command_argv("merge --branch 'feat/my branch'", "alpha") == [
        "merge",
        "--branch",
        "feat/my branch",
        "alpha",
    ]


@pytest.mark.parametrize("text", ["", "   ", "merge 'unterminated"])
def test_empty_or_malformed_input_is_rejected(text: str) -> None:
    with pytest.raises(ValueError):
        command_argv(text, "alpha")


def test_completion_includes_commands_options_and_repo_containers() -> None:
    paths = completion_candidates("gi", ("alpha", "beta"))
    assert "git" in paths
    assert "git diff" in completion_candidates("git d", ("alpha", "beta"))
    assert "--into" in completion_candidates("merge --in", ("alpha", "beta"))
    assert "alpha" in completion_candidates("merge al", ("alpha", "beta"))
    assert "elsewhere" not in completion_candidates("merge e", ("alpha", "beta"))


def test_completion_tolerates_unfinished_quote() -> None:
    assert "feature branch" in completion_candidates("shell 'feature", ("feature branch",))


def test_completion_tolerates_unfinished_quote_containing_space() -> None:
    assert "feature branch" in completion_candidates("shell 'feature br", ("feature branch",))


def test_editor_completion_preserves_command_prefix_and_quote() -> None:
    assert apply_completion("merge --in", "--into") == "merge --into"
    assert apply_completion("shell 'feature", "feature branch") == "shell 'feature branch'"
    assert apply_completion("shell 'feature'", "feature branch") == "shell 'feature branch'"


def test_completion_for_repo_header_uses_header_containers_without_default() -> None:
    assert "alpha" in completion_candidates("shell al", ("alpha", "beta"))
    assert command_argv("shell", None) == ["shell"]


def test_restricted_completion_filters_host_and_argument_options() -> None:
    allowed = frozenset({"new", "shell"})
    candidates = completion_candidates("co", ("alpha",), allowed)
    assert "config edit" not in candidates
    assert "config" not in candidates
    assert "--mount" not in completion_candidates("new --m", (), allowed, restrict_host=True)


def test_remote_full_completion_hides_host_commands_and_denied_parameters() -> None:
    paths = completion_candidates(
        "", (), frozenset({"config edit", "new", "shell"}), restrict_host=True
    )
    assert "config" not in paths
    assert "--mount" not in completion_candidates(
        "new --m", (), frozenset({"new"}), restrict_host=True
    )


def test_unknown_local_command_is_not_rejected_by_preflight() -> None:
    assert command_argv("unknown-command --mystery", None) == [
        "unknown-command",
        "--mystery",
    ]
    with pytest.raises(RouteError):
        check_dashboard_command(["unknown-command"], None, transport="ssh")


def test_local_options_are_inserted_before_exec_separator() -> None:
    assert insert_options_before_separator(
        ["exec", "alpha", "--", "echo", "hi"], ["--config", "/repo/config.yaml"]
    ) == ["exec", "alpha", "--config", "/repo/config.yaml", "--", "echo", "hi"]


def test_remote_completion_maps_alias_only_when_canonical_path_allowed() -> None:
    assert "merge" in completion_candidates("me", (), frozenset({"git merge"}))
    assert "merge" not in completion_candidates("me", (), frozenset({"git pull"}))


def test_remote_completion_hides_options_and_containers_for_disallowed_leaf() -> None:
    allowed = frozenset({"git pull"})
    assert "--into" not in completion_candidates("merge --in", ("alpha",), allowed)
    assert "alpha" not in completion_candidates("merge al", ("alpha",), allowed)


@pytest.mark.parametrize(
    ("argv", "over_ssh", "policy", "expected"),
    [
        (["apply"], False, None, True),
        (["apply"], True, RemoteSSHConfig(), False),
        (["doctor"], True, RemoteSSHConfig(), True),
        (
            ["doctor"],
            True,
            RemoteSSHConfig(commands=RemoteCommandPolicy(mode="allowlist", allow=["shell"])),
            False,
        ),
        (["doctor"], True, None, False),
    ],
    ids=[
        "local",
        "ssh-host-command",
        "ssh-container-command",
        "ssh-allowlist-without",
        "no-policy",
    ],
)
def test_permitted_mirrors_check_dashboard_command(argv, over_ssh, policy, expected) -> None:
    assert permitted(argv, policy, transport=("ssh" if over_ssh else "none")) is expected


def test_ssh_dashboard_gui_launchers_follow_the_gui_flag() -> None:
    full = RemoteCommandPolicy(mode="full")
    off = RemoteSSHConfig(exec=True, commands=full)
    on = RemoteSSHConfig(exec=True, commands=full, rdp=True)

    with pytest.raises(RouteError, match="opens a window"):
        check_dashboard_command(["chrome", "feat-1", "--force"], off, transport="ssh")
    check_dashboard_command(["chrome", "feat-1", "--force"], on, transport="ssh")
    with pytest.raises(RouteError, match="manages the host"):
        check_dashboard_command(["init"], on, transport="ssh")


def test_gui_flag_adds_the_launchers_to_the_allowed_and_offered_paths() -> None:
    from jailbee.remote_ssh.router import allowed_command_paths

    full = RemoteCommandPolicy(mode="full")

    assert "chrome" not in allowed_command_paths(full)
    on = allowed_command_paths(full, unlocks=RemoteUnlocks(gui=True))
    assert {"chrome", "ide", "apps run"} <= on
    assert "init" not in on
    assert "chrome" not in completion_candidates("chr", (), on, restrict_host=True)
    assert "chrome" in completion_candidates(
        "chr", (), on, restrict_host=True, unlocks=RemoteUnlocks(gui=True)
    )


def _web_policy(**commands: object) -> RemotePolicy:
    return RemotePolicy(commands=RemoteCommandPolicy(**commands)) if commands else RemotePolicy()


@pytest.mark.parametrize("argv", [["doctor"], ["ls"], ["shell", "alpha"], ["merge", "alpha"]])
def test_web_disabled_policy_offers_no_command(argv) -> None:
    policy = RemotePolicy(commands={"mode": "disabled"})

    assert permitted(argv, policy, transport="web") is False
    with pytest.raises(RouteError):
        check_dashboard_command(argv, policy, transport="web")


def test_web_without_a_policy_fails_closed_naming_the_transport() -> None:
    with pytest.raises(RouteError, match="remote web dashboard has no server policy"):
        check_dashboard_command(["doctor"], None, transport="web")


def test_web_follows_its_own_policy_when_commands_are_enabled() -> None:
    policy = _web_policy(mode="allowlist", allow=["doctor"])

    assert permitted(["doctor"], policy, transport="web") is True
    assert permitted(["shell", "alpha"], policy, transport="web") is False
    # restrict_host still applies: a host command passes only on the ssh-like gates.
    assert permitted(["apply"], _web_policy(mode="full"), transport="web") is False


def test_the_same_command_is_judged_by_the_policy_passed_not_the_transport_name() -> None:
    open_policy = RemoteSSHConfig()

    assert permitted(["doctor"], open_policy, transport="ssh") is True
    assert permitted(["doctor"], open_policy, transport="web") is True
    closed_policy = RemotePolicy(commands={"mode": "disabled"})
    assert permitted(["doctor"], closed_policy, transport="web") is False


def test_only_server_approved_pinned_web_outbox_apply_can_skip_cli_confirmation() -> None:
    policy = _web_policy(mode="full")
    approved = ["outbox", "apply", "alpha-x", "pr/a.json", "--revision", "r1", "-y", "--draft"]
    check_dashboard_command(approved, policy, transport="web", approved_outbox=True)
    with pytest.raises(RouteError, match="may not set --yes"):
        check_dashboard_command(approved, policy, transport="web")
    with pytest.raises(RouteError, match="may not set --yes"):
        check_dashboard_command(approved, RemoteSSHConfig(), transport="ssh", approved_outbox=True)
    for invalid in (
        [*approved[:4], "-y"],
        [*approved, "--force"],
        [*approved, "--config=/tmp/host"],
    ):
        with pytest.raises(RouteError):
            check_dashboard_command(invalid, policy, transport="web", approved_outbox=True)
    with pytest.raises(RouteError, match="not allowed"):
        check_dashboard_command(
            approved,
            _web_policy(mode="allowlist", allow=["ls"]),
            transport="web",
            approved_outbox=True,
        )


def test_local_transport_ignores_the_policy() -> None:
    assert permitted(["apply"], RemotePolicy(), transport="none") is True


def test_refusal_reason_names_repository_exclusions_not_remote_use() -> None:
    from jailbee.config.models_remote import RemoteWebConfig
    from jailbee.dashboard.commands import refusal_reason

    policy = RemoteWebConfig()
    excluded = frozenset({"hidden"})
    # `doctor` is a full-policy command that repository exclusions refuse.
    assert (
        refusal_reason(["doctor"], policy, transport="web", excluded_prefixes=frozenset()) is None
    )
    reason = refusal_reason(["doctor"], policy, transport="web", excluded_prefixes=excluded)
    assert reason == "unavailable while repositories are hidden from this session"


@pytest.mark.parametrize("transport", ["ssh", "web"])
@pytest.mark.parametrize("command", ["set", "use"])
def test_credential_group_refusal_names_its_own_unlock(transport, command):
    from jailbee.config.models_remote import RemotePolicy
    from jailbee.dashboard.commands import refusal_reason

    argv = ["account", "group", command, "work"]
    assert refusal_reason(argv, RemotePolicy(), transport=transport) == (
        f"disabled for remote use: remote.{transport}.credential_groups is off"
    )
    assert refusal_reason(argv, RemotePolicy(credential_groups=True), transport=transport) is None


def test_refusal_reason_names_the_switch_that_unlocks_a_host_command() -> None:
    from jailbee.config.models_remote import RemoteWebConfig
    from jailbee.dashboard.commands import refusal_reason

    reason = refusal_reason(
        ["net", "loose", "alpha-one"],
        RemoteWebConfig(),
        transport="web",
        excluded_prefixes=frozenset(),
    )
    assert reason == "disabled for remote use: remote.web.network is off"
    unlocked = RemoteWebConfig(network=True)
    assert (
        refusal_reason(
            ["net", "loose", "alpha-one"], unlocked, transport="web", excluded_prefixes=frozenset()
        )
        is None
    )
