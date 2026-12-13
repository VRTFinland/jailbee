"""The state service bounds Outbox reads and deletion before running a child."""

from unittest.mock import Mock

import pytest

from jailbee.dashboard.accounts import CliResult
from jailbee.state_service.action_views import outbox_rows
from tests.web_fakes import container, repo_group


def test_repository_outbox_reads_each_authorized_container_before_filtering(mocker):
    group = repo_group("alpha", container("alpha-one"), container("alpha-two"))
    from importlib import import_module

    from jailbee.outbox.models import ContainerView

    # Avoid caching a patched load_container in commands on its first import.
    import_module("jailbee.outbox.commands")
    run = mocker.patch(
        "jailbee.dashboard.accounts.run_cli_quiet",
        return_value=CliResult(True, "", '{"schema":1,"containers":[]}'),
    )
    load = mocker.patch(
        "jailbee.outbox.service.load_container",
        side_effect=lambda cfg, incus, name: ContainerView(None, name, True, None, (), ()),
    )
    mocker.patch("jailbee.config.loader.load_repo_config")
    mocker.patch("jailbee.dashboard.outbox.read_sent", return_value=())
    check = Mock()
    result = outbox_rows([group], "alpha", ["outbox", "ls", "-o", "json"], check)
    run.assert_not_called()
    assert [call.args[2] for call in load.call_args_list] == ["alpha-one", "alpha-two"]
    assert [c["name"] for c in result[0]["listing"]["containers"]] == ["alpha-one", "alpha-two"]
    assert check.call_count == 2


@pytest.mark.parametrize(
    "argv",
    [
        ["outbox", "drop", "alpha-one", "pr/a.json"],
        ["outbox", "drop", "alpha-one", "pr/a.json", "--revision"],
        ["outbox", "drop", "alpha-one", "pr/a.json", "--revision", ""],
        ["outbox", "drop", "alpha-one", "pr/a.json", "--revision", "r1", "--force"],
        ["outbox", "drop", "hidden-secret", "pr/a.json", "--revision", "r1"],
        [
            "outbox",
            "drop",
            "alpha-one",
            "pr/a.json",
            "--yes",
            "--revision",
            "r1",
            "--revision",
            "r2",
        ],
    ],
)
def test_malformed_or_unscoped_deletion_is_refused_before_any_child(mocker, argv):
    run = mocker.patch("jailbee.dashboard.accounts.run_cli_quiet")
    group = repo_group("alpha", container("alpha-one"))
    with pytest.raises(ValueError):
        outbox_rows([group], "alpha-one", argv, Mock())
    run.assert_not_called()


def test_quiet_drop_passes_the_shown_revision_and_dependent_scope(mocker):
    group = repo_group("alpha", container("alpha-one"))
    run = mocker.patch(
        "jailbee.dashboard.accounts.run_cli_quiet", return_value=CliResult(True, "Deleted")
    )
    command = [
        "outbox",
        "drop",
        "alpha-one",
        "issue/a.json",
        "--action",
        "0",
        "--with-dependents",
        "--yes",
        "--revision",
        "r1",
    ]
    check = Mock()
    assert outbox_rows([group], "alpha-one", command, check)[0]["ok"]
    check.assert_called_once_with(command)
    assert run.call_args.args[0] == command


def test_quiet_drop_policy_refusal_prevents_any_child(mocker):
    group = repo_group("alpha", container("alpha-one"))
    run = mocker.patch("jailbee.dashboard.accounts.run_cli_quiet")
    command = ["outbox", "drop", "alpha-one", "pr/a.json", "--yes", "--revision", "r1"]
    check = Mock(side_effect=ValueError("Deletion forbidden"))
    with pytest.raises(ValueError, match="Deletion forbidden"):
        outbox_rows([group], "alpha-one", command, check)
    run.assert_not_called()


def test_container_dialog_refuses_sibling_proposal_deletion(mocker):
    group = repo_group("alpha", container("alpha-one"), container("alpha-two"))
    run = mocker.patch("jailbee.dashboard.accounts.run_cli_quiet")
    command = ["outbox", "drop", "alpha-two", "pr/a.json", "--yes", "--revision", "r1"]
    with pytest.raises(ValueError, match="Invalid Outbox deletion scope"):
        outbox_rows([group], "alpha-one", command, Mock())
    run.assert_not_called()


def test_quiet_plan_is_revision_pinned_scoped_and_policy_checked(mocker):
    from jailbee.dashboard.outbox import outbox_plan_argv

    group = repo_group("alpha", container("alpha-one"), container("alpha-two"))
    run = mocker.patch(
        "jailbee.dashboard.accounts.run_cli_quiet", return_value=CliResult(True, "", "{}")
    )
    check = Mock()
    command = outbox_plan_argv("alpha-one", "pr/a.json", "r1")
    assert (
        outbox_rows(
            [group],
            "alpha-one",
            command,
            check,
            environment={"PATH": "/host/bin"},
            transport="web",
            excluded_prefixes=["private"],
        )[0]["stdout"]
        == "{}"
    )
    check.assert_called_once_with(command)
    from jailbee.remote_ssh.session import REMOTE_EXCLUDED_REPOS_ENV, REMOTE_SESSION_ENV

    assert run.call_args.kwargs["python_cli"] is True
    assert run.call_args.kwargs["environment"] == {
        "PATH": "/host/bin",
        REMOTE_SESSION_ENV: "1",
        REMOTE_EXCLUDED_REPOS_ENV: '["private"]',
    }
    for invalid in (
        command[:-1],
        outbox_plan_argv("alpha-two", "pr/a.json", "r1"),
        [*command, "--force"],
        [
            "outbox",
            "apply",
            "alpha-one",
            "pr/a.json",
            "-y",
            "--foreign",
            "--revision",
            "r1",
            "-o",
            "json",
        ],
    ):
        with pytest.raises(ValueError):
            outbox_rows([group], "alpha-one", invalid, check)
    assert run.call_count == 1
    check.side_effect = ValueError("denied")
    with pytest.raises(ValueError, match="denied"):
        outbox_rows([group], "alpha-one", command, check)
    assert run.call_count == 1


def test_quiet_plan_inherits_environment_when_unspecified(mocker):
    from jailbee.dashboard.outbox import outbox_plan_argv

    run = mocker.patch(
        "jailbee.dashboard.accounts.run_cli_quiet", return_value=CliResult(True, "", "{}")
    )
    group = repo_group("alpha", container("alpha-one"))
    outbox_rows([group], "alpha-one", outbox_plan_argv("alpha-one", "pr/a.json", "r1"), Mock())
    assert run.call_args.kwargs["environment"] is None


def test_web_plan_inherits_host_environment(mocker, monkeypatch):
    from jailbee.dashboard.outbox import outbox_plan_argv
    from jailbee.remote_ssh.session import REMOTE_EXCLUDED_REPOS_ENV, REMOTE_SESSION_ENV

    monkeypatch.setenv("JAILBEE_TEST_INHERITED", "inherited-value")
    run = mocker.patch(
        "jailbee.dashboard.accounts.run_cli_quiet", return_value=CliResult(True, "", "{}")
    )
    group = repo_group("alpha", container("alpha-one"))
    outbox_rows(
        [group],
        "alpha-one",
        outbox_plan_argv("alpha-one", "pr/a.json", "r1"),
        Mock(),
        transport="web",
        excluded_prefixes=["private"],
    )
    environment = run.call_args.kwargs["environment"]
    assert environment.get("JAILBEE_TEST_INHERITED") == "inherited-value"
    assert environment[REMOTE_SESSION_ENV] == "1"
    assert environment[REMOTE_EXCLUDED_REPOS_ENV] == '["private"]'


def test_mount_view_uses_mount_inventory_read_policy():
    from jailbee.config.models_remote import RemotePolicy
    from jailbee.remote_ssh.router import RouteError
    from jailbee.state_service.action_views import check_view_policy

    def allowed(command):
        try:
            check_view_policy(
                RemotePolicy(commands={"mode": "allowlist", "allow": [command]}), "mounts"
            )
        except RouteError:
            return False
        return True

    assert allowed("ls")
    assert not allowed("net egress ls")
