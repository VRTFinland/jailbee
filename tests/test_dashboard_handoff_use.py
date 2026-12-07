"""Terminal dashboard hand-offs (shell, tmux, ...) count as use of the container (#239)."""

from __future__ import annotations

import pytest

from jailbee.dashboard import model as dmodel
from jailbee.dashboard.tui import session as tsession
from tests.dashboard_fixtures import ci
from tests.dashboard_pilot import bare_session


def _visits(session):  # type: ignore[no-untyped-def]
    return [event for event in session.client.events if event[0] == "visit"]


def _handoff_session(mocker, tmp_path, *, returncode=0):  # type: ignore[no-untyped-def]
    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-one", "alpha")])
    child = mocker.patch.object(tsession.subprocess, "run")
    child.return_value.returncode = returncode
    mocker.patch("jailbee.dashboard.dispatch._wait_for_return")
    mocker.patch("jailbee.dashboard.tui.session._wait_for_return")
    return bare_session(mocker, [group])


@pytest.mark.parametrize("verb", ["shell", "tmux"])
def test_a_menu_hand_off_counts_as_one_use_of_its_container(mocker, tmp_path, verb):
    session, terminal = _handoff_session(mocker, tmp_path)
    session.dispatch("alpha-one", verb)
    assert len(terminal.handed) == 1
    assert _visits(session) == [("visit", "alpha", "alpha-one")]


@pytest.mark.parametrize("verb", ["shell", "tmux"])
def test_a_typed_hand_off_counts_as_use_of_the_container_it_names(mocker, tmp_path, verb):
    session, terminal = _handoff_session(mocker, tmp_path)
    session.run_command(f"{verb} alpha-one")
    assert len(terminal.handed) == 1
    assert _visits(session) == [("visit", "alpha", "alpha-one")]


def test_a_hand_off_ending_with_a_failing_exit_code_still_counts(mocker, tmp_path):
    # A shell's exit code is its last command's: the container was still used.
    session, _ = _handoff_session(mocker, tmp_path, returncode=1)
    session.dispatch("alpha-one", "shell")
    assert _visits(session) == [("visit", "alpha", "alpha-one")]


def test_a_hand_off_that_fails_to_start_is_not_use(mocker, tmp_path):
    session, terminal = _handoff_session(mocker, tmp_path)
    mocker.patch.object(tsession.subprocess, "run", side_effect=FileNotFoundError)
    session.dispatch("alpha-one", "shell")
    session.run_command("tmux alpha-one")
    assert len(terminal.handed) == 2
    assert _visits(session) == []


def test_a_hand_off_the_policy_refuses_is_not_use(mocker, tmp_path):
    from jailbee.config.models_remote import RemoteSSHConfig

    session, terminal = _handoff_session(mocker, tmp_path)
    session.transport = "ssh"
    session.ssh_policy = RemoteSSHConfig(commands={"mode": "disabled"})
    session.dispatch("alpha-one", "shell")
    session.run_command("shell alpha-one")
    assert terminal.handed == []
    assert _visits(session) == []


def test_a_cancelled_hand_off_menu_is_not_use(mocker, tmp_path):
    session, terminal = _handoff_session(mocker, tmp_path)
    session.handle_key("down")
    assert session.open_menu_for_letter("t")
    session.overlay_cancel()
    assert terminal.handed == []
    assert _visits(session) == []


def test_a_foreground_command_that_is_not_a_hand_off_is_not_use(mocker, tmp_path):
    session, terminal = _handoff_session(mocker, tmp_path)
    session.edit_config(global_layer=True)
    assert len(terminal.handed) == 1
    assert _visits(session) == []
