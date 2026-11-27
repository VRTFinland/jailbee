"""The inline ``!`` command line on Pilot: what it runs, and what it refuses before spawning."""

from __future__ import annotations

import pytest

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteSSHConfig
from jailbee.dashboard import model as dmodel
from jailbee.dashboard.tui import session as tsession
from tests.dashboard_fixtures import ci
from tests.dashboard_pilot import drive, keys

pytestmark = pytest.mark.usefixtures("no_real_branch_listing")


def test_inline_command_on_repo_header_leaves_merge_source_for_cli(mocker, tmp_path):
    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-x", "alpha")])
    child = mocker.patch.object(tsession.subprocess, "run")
    child.return_value.returncode = 0

    run = drive(mocker, ["!", *keys("merge"), "enter"], groups=[group])

    assert run.rc == 0
    child.assert_called_once_with(["jailbee", "merge"], cwd=tmp_path, check=False)
    # Run through the action runner: what it printed is its queue entry.
    assert [command for command, _text, _failed in run.entries] == ["jailbee merge"]
    assert run.app.outputs == []  # merge output stays in the queue


@pytest.mark.parametrize("command", ["--help", "--version", "unknown-command"])
def test_inline_command_leaves_root_options_and_unknown_commands_to_cli(mocker, tmp_path, command):
    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-x", "alpha")])
    child = mocker.patch.object(tsession.subprocess, "run")
    child.return_value.returncode = 0

    run = drive(mocker, ["!", *keys(command), "enter"], groups=[group])

    assert run.rc == 0
    child.assert_called_once_with(["jailbee", command], cwd=tmp_path, check=False)
    assert [o[0] for o in run.app.outputs] == [f"jailbee {command}"]


@pytest.mark.parametrize(
    "verb",
    [
        "merge",
        "git merge",
        "git pull",
        "git push --merge",
        "pr push",
        "shell",
        "tmux",
        "ide",
        "apps run chrome",
    ],
)
@pytest.mark.parametrize("help_option", ["--help", "-h"])
def test_inline_command_help_opens_output(mocker, tmp_path, verb, help_option):
    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-x", "alpha")])
    child = mocker.patch.object(tsession.subprocess, "run")
    child.return_value.returncode = 0
    command = f"{verb} {help_option}"

    run = drive(mocker, ["!", *keys(command), "enter"], groups=[group])

    child.assert_called_once_with(["jailbee", *command.split()], cwd=tmp_path, check=False)
    assert [output[0] for output in run.app.outputs] == [f"jailbee {command}"]


@pytest.mark.parametrize("argument", ["--help", "-h"])
def test_inline_command_help_word_after_separator_stays_in_queue(mocker, tmp_path, argument):
    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-x", "alpha")])
    child = mocker.patch.object(tsession.subprocess, "run")
    child.return_value.returncode = 0

    run = drive(mocker, ["!", *keys(f"pr push -- {argument}"), "enter"], groups=[group])

    child.assert_called_once_with(
        ["jailbee", "pr", "push", "--", argument], cwd=tmp_path, check=False
    )
    assert run.app.outputs == []


def test_inline_command_on_container_uses_selected_source(mocker, tmp_path):
    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-x", "alpha")])
    child = mocker.patch.object(tsession.subprocess, "run")
    child.return_value.returncode = 0

    run = drive(mocker, ["j", "!", *keys("merge"), "enter"], groups=[group])

    assert run.rc == 0
    child.assert_called_once_with(["jailbee", "merge", "alpha-x"], cwd=tmp_path, check=False)


def test_inline_command_malformed_quote_notifies_without_spawning(mocker, tmp_path):
    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-x", "alpha")])
    child = mocker.patch.object(tsession.subprocess, "run")

    run = drive(mocker, ["j", "!", *keys("merge '"), "enter"], groups=[group])

    child.assert_not_called()
    assert any("cannot parse command" in str(notice) for notice in run.notices())


def test_inline_command_refuses_orphan_before_spawning(mocker):
    group = dmodel.RepoGroup("alpha", None, None, [ci("alpha-x", "alpha")])
    child = mocker.patch.object(tsession.subprocess, "run")

    run = drive(mocker, ["j", "!", *keys("merge"), "enter"], groups=[group])

    child.assert_not_called()
    assert any("view-only" in str(notice) for notice in run.notices())


def test_inline_command_refuses_without_selection_before_spawning(mocker):
    child = mocker.patch.object(tsession.subprocess, "run")

    run = drive(mocker, ["!", *keys("merge"), "enter"])

    child.assert_not_called()
    assert any("Select a repo or a container" in str(notice) for notice in run.notices())


def test_inline_command_refuses_ssh_policy_before_foreground_or_spawn(mocker, tmp_path):
    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-x", "alpha")])
    child = mocker.patch.object(tsession.subprocess, "run")
    policy = RemoteSSHConfig(
        exec=True, commands=RemoteCommandPolicy(mode="allowlist", allow=["git pull"])
    )

    run = drive(
        mocker,
        ["j", "!", *keys("merge"), "enter", "ctrl+c"],
        [group],
        remote=True,
        transport="ssh",
        ssh_policy=policy,
    )

    child.assert_not_called()
    assert run.entries == []
    assert any("not allowed" in str(notice) for notice in run.notices())


def test_inline_command_reports_vanished_repo_and_returns_to_loop(mocker, tmp_path):
    gone = tmp_path / "gone"  # the repo directory vanished after the last refresh
    group = dmodel.RepoGroup("alpha", str(gone), None, [ci("alpha-x", "alpha")])
    mocker.patch.object(tsession.subprocess, "run")

    run = drive(mocker, ["j", "!", *keys("merge"), "enter"], groups=[group])

    assert run.rc == 0
    assert any(str(gone) in str(notice) for notice in run.notices())


def test_q_inside_inline_editor_is_text_and_does_not_quit(mocker):
    run = drive(mocker, ["!", "q", "escape", "q"])

    assert any(n is not None and n.kind == "command" and n.text == "q" for n in run.natives)
