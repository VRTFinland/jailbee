"""Tests for the TUI dashboard's settings overlay data: rows, toggles, tabs."""

from __future__ import annotations

import pytest

import jailbee.dashboard.settings as ds

FIELDS = ("name", "state", "network", "pr", "ip")
REPOS = ("alpha", "beta")
VISIBILITY_REPOS = ("alpha", "beta", "gamma")


def _state(**over):  # type: ignore[no-untyped-def]
    kwargs = dict(
        field_names=FIELDS,
        enabled=("name", "state"),
        repo_prefixes=REPOS,
        folded=frozenset({"beta"}),
        visibility_repo_prefixes=VISIBILITY_REPOS,
        show_empty_repos=True,
        hidden_repos=frozenset(),
    )
    kwargs.update(over)
    return ds.open_settings(**kwargs)


def test_setting_rows_per_tab():
    state = _state(hidden_repos=frozenset({"alpha"}), visibility_repo_prefixes=REPOS)
    assert ds.setting_rows(state, "fields") == (
        ds.SettingRow("name", "name (always first)", True),
        ds.SettingRow("state", "state", True),
        ds.SettingRow("ip", "ip", False),
        ds.SettingRow("network", "network", False),
        ds.SettingRow("pr", "pr", False),
    )
    assert ds.setting_rows(state, "repos") == (
        ds.SettingRow("alpha", "alpha", True),
        ds.SettingRow("beta", "beta", False),
    )
    assert ds.setting_rows(state, "visibility") == (
        ds.SettingRow(ds.SHOW_SYSTEM, "Show system status", True),
        ds.SettingRow(ds.SHOW_EMPTY, "Show empty repos", True),
        ds.SettingRow("alpha", "alpha", False),
        ds.SettingRow("beta", "beta", True),
    )


def test_toggle_setting_flips_one_row_per_tab():
    state = _state(hidden_repos=frozenset({"alpha"}))
    assert ds.toggle_setting(state, "fields", "pr").enabled == ("name", "state", "pr")
    assert ds.toggle_setting(state, "repos", "beta").folded == frozenset()
    assert ds.toggle_setting(state, "visibility", ds.SHOW_EMPTY).show_empty_repos is False
    assert ds.toggle_setting(state, "visibility", "alpha").hidden_repos == frozenset()


def test_remote_notification_rows_allow_only_the_remote_switch():
    state = _state(notifications_editable=False)
    rows = ds.setting_rows(state, "notifications")
    assert ds.SettingRow("remote.enabled", "Desktop notifications (remote SSH)", False) in rows
    changed = ds.toggle_setting(state, "notifications", "remote.enabled")
    assert changed.notifications.remote.enabled
    assert not state.notifications.remote.enabled
    for row in rows:
        if row.key != "remote.enabled":
            assert ds.toggle_setting(changed, "notifications", row.key) == changed


def test_the_last_column_cannot_be_turned_off():
    state = _state(enabled=("name",))
    assert ds.toggle_setting(state, "fields", "name") == state


def test_an_unknown_key_changes_nothing():
    state = _state()
    assert ds.toggle_setting(state, "fields", "nope") == state
    assert ds.toggle_setting(state, "repos", ds.SHOW_EMPTY) == state
    assert ds.toggle_setting(state, "visibility", "nope") == state


def test_next_tab_cycles():
    assert [ds.next_tab(t) for t, _ in ds.TABS] == [
        "repos",
        "visibility",
        "notifications",
        "fields",
    ]


def test_show_empty_can_never_be_a_repo_prefix():
    assert ds.SHOW_EMPTY.startswith("\x00")


def test_toggle_flips_the_field_both_ways():
    state = _state()
    flipped = ds.toggle_setting(state, "fields", "state")
    assert "state" not in flipped.enabled
    assert "state" in ds.toggle_setting(flipped, "fields", "state").enabled


def test_toggle_flips_the_repo_and_leaves_the_others():
    flipped = ds.toggle_setting(_state(), "repos", "alpha")  # alpha was unfolded
    assert flipped.folded == frozenset({"alpha", "beta"})


def test_visibility_global_toggle_only_changes_show_empty_repos():
    """A missing first-row branch would toggle a made-up repo instead."""
    state = _state(hidden_repos=frozenset({"beta"}))
    toggled = ds.toggle_setting(state, "visibility", ds.SHOW_EMPTY)
    assert not toggled.show_empty_repos
    assert toggled.hidden_repos == frozenset({"beta"})


def test_visibility_repo_toggle_only_changes_the_selected_hidden_prefix():
    """A prefix toggle must not alter the independent global empty setting."""
    toggled = ds.toggle_setting(_state(show_empty_repos=False), "visibility", "alpha")
    assert toggled.show_empty_repos is False
    assert toggled.hidden_repos == frozenset({"alpha"})


def test_visibility_toggles_do_not_change_folded_repos():
    """Visibility and folding remain distinct preference families."""
    toggled = ds.toggle_setting(_state(), "visibility", "alpha")
    assert toggled.folded == frozenset({"beta"})


def test_visibility_keeps_hidden_repos_listed_when_empty_repos_are_off():
    """Turning off empty groups must not remove their restoration control."""
    state = _state(show_empty_repos=False, hidden_repos=frozenset({"gamma"}))
    assert ds.SettingRow("gamma", "gamma", False) in ds.setting_rows(state, "visibility")


def test_visibility_rows_follow_the_checkbox_polarity():
    """Checked means shown: a hidden repo and a disabled "show empty" are unchecked."""
    state = _state(show_empty_repos=False, hidden_repos=frozenset({"beta"}))
    checked = {row.label: row.checked for row in ds.setting_rows(state, "visibility")}
    assert checked == {
        "Show system status": True,
        "Show empty repos": False,
        "alpha": True,
        "beta": False,
        "gamma": True,
    }


def test_repos_rows_follow_the_checkbox_polarity():
    """Folded means unchecked; checking only that both names appear would pass inverted."""
    checked = {row.label: row.checked for row in ds.setting_rows(_state(), "repos")}
    assert checked == {"alpha": True, "beta": False}


def test_enabling_a_field_appends_it():
    state = _state(enabled=("name",))
    state = ds.toggle_setting(state, "fields", "ip")
    state = ds.toggle_setting(state, "fields", "state")
    assert ds.enabled_names(state) == ("name", "ip", "state")


def test_name_cannot_be_turned_off():
    state = _state(enabled=("name", "state"))
    assert ds.toggle_setting(state, "fields", "name") == state


def test_move_field_reorders_enabled_fields():
    state = _state(enabled=("name", "state", "network", "pr"))
    assert ds.enabled_names(ds.move_field(state, "pr", -1)) == ("name", "state", "pr", "network")
    assert ds.enabled_names(ds.move_field(state, "state", 1)) == ("name", "network", "state", "pr")


def test_move_field_never_crosses_name_or_the_disabled_block():
    state = _state(enabled=("name", "state", "network"))
    assert ds.move_field(state, "state", -1) == state  # would pass name
    assert ds.move_field(state, "network", 1) == state  # would enter the disabled block
    assert ds.move_field(state, "name", 1) == state  # name is locked
    assert ds.move_field(state, "ip", -1) == state  # disabled fields do not move


def test_open_settings_rejects_an_empty_field_vocabulary():
    """A guard against a caller that resolved its field list wrongly: an
    empty overlay is indistinguishable from a broken one."""
    with pytest.raises(ValueError):
        ds.open_settings(field_names=(), enabled=(), repo_prefixes=REPOS, folded=frozenset())


def test_visibility_tab_lists_show_system_first():
    rows = ds.setting_rows(_state(show_system=False), "visibility")
    assert rows[0] == ds.SettingRow(ds.SHOW_SYSTEM, "Show system status", False)
    assert rows[1].key == ds.SHOW_EMPTY


def test_toggle_show_system():
    state = _state()
    assert state.show_system is True
    off = ds.toggle_setting(state, "visibility", ds.SHOW_SYSTEM)
    assert off.show_system is False
    assert off.show_empty_repos is True and off.hidden_repos == frozenset()
    assert ds.toggle_setting(off, "visibility", ds.SHOW_SYSTEM).show_system is True
    assert ds.toggle_setting(state, "repos", ds.SHOW_SYSTEM) == state
