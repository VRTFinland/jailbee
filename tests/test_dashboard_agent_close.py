"""The terminal dashboard's "Close an agent session…" container entry."""

from __future__ import annotations

import pytest

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteSSHConfig
from jailbee.dashboard.tui import menu_state as tmenu
from jailbee.dashboard.tui import session as tsession
from tests.dashboard_pilot import bare_session
from tests.test_dashboard_agent_choice import _running


def _verbs(menu):
    return {v for _, v in menu.actions} if menu else set()


def test_entry_runs_agent_close_for_the_container(mocker, tmp_path):
    group = _running(tmp_path)
    mocker.patch.object(tsession.subprocess, "run").return_value.returncode = 0
    session, terminal = bare_session(mocker, [group])
    session.open_container_entry("alpha-x", "agent-close")
    # No session id: the command's own picker and confirmation ask for it.
    assert [r.argv[:3] for r in terminal.ran] == [["agent", "close", "alpha-x"]]
    assert "agent-close" in _verbs(tmenu.open_menu([group], "alpha-x"))


@pytest.mark.parametrize("state", ["Stopped", "—"])
def test_entry_needs_a_running_container(tmp_path, state):
    assert "agent-close" not in _verbs(
        tmenu.open_menu([_running(tmp_path, state=state)], "alpha-x")
    )


def test_entry_is_gated_by_agent_close(tmp_path):
    def found(allow):
        policy = RemoteSSHConfig(commands=RemoteCommandPolicy(mode="allowlist", allow=allow))
        return _verbs(
            tmenu.open_menu([_running(tmp_path)], "alpha-x", ssh_policy=policy, transport="ssh")
        )

    assert "agent-close" in found(["agent close"])
    assert "agent-close" not in found(["agent open"])


def test_restart_entry_runs_through_shared_action_runner(mocker, tmp_path):
    group = _running(tmp_path)
    mocker.patch.object(tsession.subprocess, "run").return_value.returncode = 0
    session, terminal = bare_session(mocker, [group])
    session.open_container_entry("alpha-x", "agent-restart")
    assert [r.argv[:3] for r in terminal.ran] == [["agent", "restart", "alpha-x"]]


def test_restart_menu_requires_live_session_and_restart_permission(tmp_path):
    from jailbee.agent_status import AgentSummary

    live = AgentSummary("claude", "idle", None, None, 1, session_ids=("live",))
    empty = AgentSummary("claude", "idle", None, None, 1, session_ids=())

    def offered(status, allow):
        group = _running(tmp_path, agent_status=status)
        policy = RemoteSSHConfig(commands=RemoteCommandPolicy(mode="allowlist", allow=allow))
        return "agent-restart" in _verbs(
            tmenu.open_menu([group], "alpha-x", ssh_policy=policy, transport="ssh")
        )

    assert offered((empty, live), ["agent restart"])
    assert not offered((empty,), ["agent restart"])
    assert not offered((live,), ["agent close"])
