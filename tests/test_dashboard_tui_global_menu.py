"""Host-wide actions through the shared menu and the terminal dashboard pilot."""

from __future__ import annotations

import pytest

from jailbee.config.models_remote import RemoteSSHConfig
from jailbee.dashboard import menus
from jailbee.dashboard.hit import Hit
from jailbee.dashboard.tui.menu_state import GlobalMenuState
from tests.dashboard_pilot import Click, drive


def test_help_advertises_only_f10_and_click_for_the_global_menu(mocker):
    run = drive(mocker, ["h"], [], screens=True, size=(200, 200))
    help_text = run.screens[1]
    assert "F10" in help_text and "open the global menu (also ☰)" in help_text
    assert "Global menu (F10 or ☰)" in help_text
    assert "g/F10" not in help_text and "g / F10" not in help_text
    assert "g opens Git (repo: Agent)" in help_text


@pytest.mark.parametrize("opener", ["f10", Click(Hit("global-menu"))])
def test_global_menu_opens_without_a_selection_and_closes_on_escape(mocker, opener):
    run = drive(mocker, [opener, "escape"], [])
    assert isinstance(run.trace[1].overlay, GlobalMenuState)
    assert run.natives[1].kind == "menu"
    assert run.trace[2].overlay is None


def test_global_menu_outside_click_closes_it(mocker, tmp_path):
    from jailbee.dashboard.model import RepoGroup, Row
    from tests.dashboard_fixtures import ci

    group = RepoGroup("alpha", str(tmp_path), None, [ci("alpha-x", "alpha")])
    run = drive(mocker, ["f10", Click(Hit("row", ("alpha-x",)))], [group])
    assert run.last.overlay is None
    assert run.last.selected == Row("container", "alpha-x")


def test_i_on_container_row_opens_agent_submenu_without_dispatch(mocker, tmp_path):
    from jailbee.dashboard.model import RepoGroup
    from jailbee.dashboard.tui import session as tsession
    from tests.dashboard_fixtures import ci

    child = mocker.patch.object(tsession.subprocess, "run", return_value=mocker.Mock(returncode=0))
    group = RepoGroup("alpha", str(tmp_path), None, [ci("alpha-x", "alpha")])
    run = drive(mocker, ["j", "i"], [group])
    assert run.natives[2] is not None
    assert run.natives[2].level == "Agent →"
    assert run.app.session.client.action_requests == []
    child.assert_not_called()


def test_restart_as_from_agent_submenu_runs_the_choose_command(mocker, tmp_path):
    from dataclasses import replace

    from jailbee.agent_status import AgentSummary
    from jailbee.dashboard.model import RepoGroup
    from tests.dashboard_fixtures import ci

    live = AgentSummary("claude", "idle", None, None, 1, session_ids=("live",))
    row = replace(ci("alpha-x", "alpha"), agent_status=(live,))
    group = RepoGroup("alpha", str(tmp_path), None, [row])
    child = mocker.patch(
        "jailbee.dashboard.tui.session.subprocess.run", return_value=mocker.Mock(returncode=0)
    )
    run = drive(mocker, ["j", "i", "down", "down", "enter"], [group])
    [request] = run.app.session.client.action_requests
    assert request.argv == ["agent", "restart", "alpha-x", "--choose"]
    child.assert_called_once()


def test_g_on_container_row_opens_git_submenu(mocker, tmp_path):
    from jailbee.dashboard.model import RepoGroup, Row
    from tests.dashboard_fixtures import ci

    group = RepoGroup("alpha", str(tmp_path), None, [ci("alpha-x", "alpha")])
    run = drive(mocker, ["j", "g"], [group])
    assert run.last.selected == Row("container", "alpha-x")
    assert run.natives[2].level == "Git & PR →"


def test_g_on_repo_row_runs_the_agent_picker(mocker, tmp_path):
    from jailbee.dashboard.tui import session as tsession
    from tests.dashboard_fixtures import cfg_group

    group = cfg_group(tmp_path)
    child = mocker.patch.object(tsession.subprocess, "run", return_value=mocker.Mock(returncode=0))
    run = drive(mocker, ["g"], [group])
    assert run.last.overlay is None
    child.assert_called_once_with(
        ["jailbee", "agent", "use", "--config", str(group.config_path)], check=False, cwd=tmp_path
    )


def test_git_accelerator_still_works_inside_container_menu(mocker, tmp_path):
    from jailbee.dashboard.model import RepoGroup
    from tests.dashboard_fixtures import ci

    group = RepoGroup("alpha", str(tmp_path), None, [ci("alpha-x", "alpha")])
    run = drive(mocker, ["j", "enter", "g"], [group])
    assert run.natives[3].level == "Git & PR →"


@pytest.mark.parametrize(
    ("index", "shortcut"), [(4, "A"), (5, "Q"), (8, "E"), (9, "f2"), (10, "h")]
)
def test_global_entries_do_what_their_existing_shortcuts_do(mocker, tmp_path, index, shortcut):
    from jailbee.dashboard.model import RepoGroup
    from jailbee.dashboard.tui import session as tsession
    from tests.dashboard_fixtures import ci, fake_accounts_cli
    from tests.dashboard_pilot import Pick

    group = RepoGroup("alpha", str(tmp_path), None, [ci("alpha-x", "alpha")])
    fake_accounts_cli(mocker)
    child = mocker.patch.object(tsession.subprocess, "run", return_value=mocker.Mock(returncode=0))
    direct = drive(mocker, [shortcut], [group])
    direct_calls = child.call_args_list[:]
    child.reset_mock()
    menu = drive(mocker, ["f10", Pick(index)], [group])
    assert menu.trace[2].overlay == direct.trace[1].overlay
    assert child.call_args_list == direct_calls


def test_quit_entry_exits_instead_of_only_closing_the_menu(mocker):
    from tests.dashboard_pilot import Pick

    run = drive(mocker, ["f10", Pick(11)], [])
    assert run.steps_taken == 2
    assert run.app.quit_requested


@pytest.mark.parametrize("key", ["A", "Q", "E", "f2", "S", "h", "question_mark"])
def test_existing_shortcuts_select_global_entries(mocker, tmp_path, key):
    from jailbee.dashboard.model import RepoGroup
    from jailbee.dashboard.tui import session as tsession
    from tests.dashboard_fixtures import fake_accounts_cli

    group = RepoGroup("alpha", str(tmp_path), None, [])
    fake_accounts_cli(mocker)
    child = mocker.patch.object(tsession.subprocess, "run", return_value=mocker.Mock(returncode=0))
    run = drive(mocker, ["f10", key], [group])
    overlay = run.trace[2].overlay
    if key == "A":
        assert isinstance(overlay, tsession.da.AccountsState)
    elif key == "Q":
        assert isinstance(overlay, tsession.Picker) and overlay.purpose == "queue"
    elif key in ("f2", "S"):
        assert isinstance(overlay, tsession.SettingsState)
    elif key in ("h", "question_mark"):
        assert overlay == "help"
    else:
        assert overlay is None
        child.assert_called_once_with(
            ["jailbee", "config", "edit", "--global"], check=False, cwd=tmp_path
        )


def test_restrictive_ssh_menu_disables_disallowed_commands_on_the_pilot(mocker):
    policy = RemoteSSHConfig(commands={"mode": "allowlist", "allow": ["version"]})
    run = drive(mocker, ["f10"], [], transport="ssh", remote=True, ssh_policy=policy, screens=True)
    assert [item[0] for item in run.trace[1].overlay.actions] == [
        "Stop all…",
        "Accounts",
        "Notifications",
        "Desktop notifications: off",
        "Settings",
        "Help",
        "Quit",
    ]
    assert all(n.reason for n in run.trace[1].overlay.tree[:2])
    assert [
        (n.label, n.key)
        for n in run.trace[1].overlay.tree
        if n.label in {"Notifications", "Settings"}
    ] == [("Notifications", "Q"), ("Settings", "F2")]


def test_ssh_menu_omits_terminal_config_editor_even_when_command_policy_allows_it(mocker):
    from tests.dashboard_pilot import FakeStateClient

    policy = RemoteSSHConfig(restrict_host=False, commands={"mode": "full"})
    client = FakeStateClient([])
    client.resumable_repos = ["public"]
    run = drive(mocker, ["f10"], [], remote=True, transport="ssh", ssh_policy=policy, client=client)
    verbs = [item[1] for item in run.trace[1].overlay.actions]
    assert "global-stop-all" in verbs
    assert "global-resume" in verbs
    assert "global-config-edit-global" not in verbs


def test_remote_terminal_without_ssh_transport_hides_and_refuses_config_editor(mocker):
    from jailbee.dashboard.tui.session import REMOTE_CONFIG_EDIT_NOTE

    run = drive(mocker, ["f10", "escape", "E"], [], remote=True)
    assert "global-config-edit-global" not in [item[1] for item in run.trace[1].overlay.actions]
    assert run.last.notice == REMOTE_CONFIG_EDIT_NOTE


def test_web_global_actions_omit_terminal_only_entries_and_top_level_settings():
    from jailbee.config.models_remote import RemoteWebConfig

    policy = RemoteWebConfig(commands={"mode": "full"})
    assert menus.global_menu_actions(policy, transport="web", frontend="web") == [
        ("Stop all…", "global-stop-all"),
        ("Accounts", "global-accounts"),
        ("Help", "global-help"),
    ]
    restrictive = RemoteWebConfig(commands={"mode": "allowlist", "allow": ["version"]})
    assert menus.global_menu_actions(restrictive, transport="web", frontend="web") == [
        ("Help", "global-help"),
    ]


@pytest.mark.parametrize(
    "repos, expected", [((), False), (("secret",), False), (("public",), True)]
)
def test_resume_is_offered_only_for_an_eligible_saved_repo(repos, expected):
    policy = RemoteSSHConfig(commands={"mode": "full"}, excluded_repos=["secret"])
    actions = menus.global_menu_actions(policy, transport="ssh", resumable_repos=repos)
    assert (
        ("Resume…", "global-resume") in actions
        if expected
        else ("Resume…", "global-resume") not in actions
    )
    assert ("Stop all…", "global-stop-all") in actions


@pytest.mark.parametrize("transport, expected", [("none", True), ("ssh", False), ("web", False)])
def test_saved_orphan_is_offered_only_locally(transport, expected):
    policy = RemoteSSHConfig(commands={"mode": "full"})
    actions = menus.global_menu_actions(policy, transport=transport, resumable_repos=[None])
    assert (("Resume…", "global-resume") in actions) == expected


def test_inherited_scope_still_hides_resume_if_new_policy_allows_it(monkeypatch):
    monkeypatch.setenv("JAILBEE_REMOTE_TRANSPORT", "ssh")
    monkeypatch.setenv("JAILBEE_REMOTE_EXCLUDED_REPOS", '["secret"]')
    policy = RemoteSSHConfig(commands={"mode": "full"})
    actions = menus.global_menu_actions(policy, transport="ssh", resumable_repos=["secret"])
    assert ("Resume…", "global-resume") not in actions


def test_web_presentation_filters_terminal_entries_without_a_remote_policy():
    verbs = {verb for _, verb in menus.global_menu_actions(None, frontend="web")}
    assert not verbs & {"global-config-edit-global", "global-settings", "global-quit"}


def test_remote_terminal_refuses_repo_config_editor_key(mocker, tmp_path):
    from jailbee.dashboard.model import RepoGroup
    from jailbee.dashboard.tui.session import REMOTE_CONFIG_EDIT_NOTE

    group = RepoGroup("alpha", str(tmp_path), None, [])
    run = drive(mocker, ["j", "e"], [group], remote=True)
    assert run.last.notice == REMOTE_CONFIG_EDIT_NOTE


@pytest.mark.parametrize("repos, expected", [((), False), (("alpha",), True)])
def test_terminal_menu_uses_resumable_snapshot_fact(mocker, repos, expected):
    from tests.dashboard_pilot import FakeStateClient

    client = FakeStateClient([])
    client.resumable_repos = list(repos)
    run = drive(mocker, ["f10"], [], client=client)
    verbs = {verb for _, verb in run.trace[1].overlay.actions}
    assert ("global-resume" in verbs) == expected


def test_ssh_terminal_menu_uses_only_allowed_resume_candidates(mocker):
    from tests.dashboard_pilot import FakeStateClient

    policy = RemoteSSHConfig(commands={"mode": "full"}, excluded_repos=["secret"])
    client = FakeStateClient([])
    client.resumable_repos = ["secret", "public"]

    def only_excluded(app):
        client.resumable_repos = ["secret"]
        client.seq += 1

    run = drive(
        mocker,
        ["f10", only_excluded],
        [],
        client=client,
        transport="ssh",
        remote=True,
        ssh_policy=policy,
    )
    assert "global-resume" in {v for _, v in run.trace[1].overlay.actions}
    assert "global-resume" not in {v for _, v in run.trace[2].overlay.actions}


def test_open_terminal_menu_tracks_resume_set_changes(mocker):
    from tests.dashboard_pilot import FakeStateClient

    client = FakeStateClient([])

    def saved(app):
        client.resumable_repos = ["alpha"]
        client.seq += 1

    def resumed(app):
        client.resumable_repos = []
        client.seq += 1

    run = drive(mocker, ["f10", saved, resumed], [], client=client)
    assert "global-resume" not in {v for _, v in run.trace[1].overlay.actions}
    assert "global-resume" in {v for _, v in run.trace[2].overlay.actions}
    assert "global-resume" not in {v for _, v in run.trace[3].overlay.actions}


def test_shared_global_menu_filters_commands_with_the_remote_policy():
    assert menus.global_menu_actions(resumable_repos=["alpha"]) == [
        ("Stop all…", "global-stop-all"),
        ("Resume…", "global-resume"),
        ("Accounts", "global-accounts"),
        ("Notifications", "global-queue"),
        ("Global config", "global-config-edit-global"),
        ("Settings", "global-settings"),
        ("Help", "global-help"),
        ("Quit", "global-quit"),
    ]
    policy = RemoteSSHConfig(commands={"mode": "allowlist", "allow": ["version"]})
    assert menus.global_menu_actions(policy, transport="ssh") == [
        ("Notifications", "global-queue"),
        ("Settings", "global-settings"),
        ("Help", "global-help"),
        ("Quit", "global-quit"),
    ]
