"""The state service bounds Outbox reads and deletion before running a child."""

import json
from unittest.mock import Mock

import pytest

from jailbee.dashboard.accounts import CliResult
from jailbee.state_service.action_views import outbox_rows
from tests.web_fakes import container, repo_group


def test_repository_outbox_reads_each_authorized_container_before_filtering(mocker):
    group = repo_group("alpha", container("alpha-one"), container("alpha-two"))
    run = mocker.patch(
        "jailbee.dashboard.accounts.run_cli_quiet",
        side_effect=lambda argv, **kwargs: CliResult(
            True, "", json.dumps({"schema": 1, "containers": [{"name": argv[2], "proposals": []}]})
        ),
    )
    mocker.patch("jailbee.dashboard.outbox.read_sent", return_value=())
    check = Mock()
    result = outbox_rows([group], "alpha", ["outbox", "ls", "-o", "json"], check)
    assert [call.args[0] for call in run.call_args_list] == [
        ["outbox", "ls", "alpha-one", "-o", "json"],
        ["outbox", "ls", "alpha-two", "-o", "json"],
    ]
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
    assert outbox_rows([group], "alpha-one", command, Mock())[0]["ok"]
    assert run.call_args.args[0] == command
