"""The details panel's side: `L` cycles it, the view state keeps it, the frame draws it."""

from __future__ import annotations

import pytest

from jailbee.dashboard.tui import keys as tkeys
from jailbee.db.view_prefs import ViewState
from tests.dashboard_fixtures import named_rows_group
from tests.dashboard_pilot import Resize, bare_session, drive


def test_capital_l_parses_to_the_side_key():
    assert tkeys.parse_key("L") == "details-side"
    assert tkeys.parse_key("l") != "details-side"  # lowercase stays a menu letter


def test_l_is_no_menu_letter_the_table_would_shadow(mocker, tmp_path):
    from jailbee.dashboard import model as dmodel
    from tests.dashboard_fixtures import ci

    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-one", "alpha")])
    session, _ = bare_session(mocker, [group])
    assert not session.open_menu_for_letter("L")  # the repo heading's menu
    session.handle_key("down")
    assert not session.open_menu_for_letter("L")  # the container's menu


def test_the_help_lists_the_side_key():
    from jailbee.dashboard.tui.frame import help_lines

    text = "\n".join(help_lines())
    assert "cycle the details panel side: bottom, right, auto" in text
    assert "make the details panel bigger/smaller" in text


def _panels(app):
    """Which details panel is drawn: ``bottom``, ``right`` or None."""
    bottom = app.query_one("#details")
    right = app.query_one("#side-details")
    assert not (bottom.display and right.display), "both panels drawn"
    return "bottom" if bottom.display else "right" if right.display else None


def _run(mocker, tmp_path, keys, *, size=(200, 50), view_state=None, extra=()):
    from jailbee.dashboard.tui import session as tsession

    saved = mocker.patch.object(tsession, "save_view_state")
    seen: list[tuple[str, str | None, str | None]] = []

    def note(app):
        seen.append((app.session.details_side, _panels(app), app.session.notice))

    steps: list[object] = ["j", note]
    for key in keys:
        steps += [key, note]
    steps += list(extra)
    run = drive(
        mocker,
        steps,
        [named_rows_group(tmp_path, 3)],
        view_state=view_state or ViewState(show_details=True),
        size=size,
    )
    run.seen = seen
    run.saved = [call.args[2].details_side for call in saved.call_args_list]
    return run


def test_l_cycles_bottom_right_auto_and_saves_each(mocker, tmp_path):
    run = _run(mocker, tmp_path, ["L", "L", "L"])

    assert [side for side, _, _ in run.seen] == ["bottom", "right", "auto", "bottom"]
    assert run.saved == ["right", "auto", "bottom"]


def test_the_notice_names_the_side_and_what_auto_chose(mocker, tmp_path):
    wide = _run(mocker, tmp_path, ["L", "L", "L"])
    assert [notice for _, _, notice in wide.seen[1:]] == [
        "Details: right",
        "Details: right (auto)",
        "Details: bottom",
    ]
    narrow = _run(mocker, tmp_path, ["L", "L"], size=(60, 50))
    assert narrow.seen[-1][2] == "Details: bottom (auto)"


def test_the_panel_moves_to_the_side_in_effect(mocker, tmp_path):
    run = _run(mocker, tmp_path, ["L", "L", "L"])
    assert [panel for _, panel, _ in run.seen] == ["bottom", "right", "right", "bottom"]


def test_right_puts_the_panel_beside_the_table(mocker, tmp_path):
    from jailbee.dashboard.tui.widgets import FleetTable

    regions = []

    def measure(app):
        table = app.query_one(FleetTable).region
        panel = app.query_one("#side-details").region
        regions.append((table, panel))

    _run(mocker, tmp_path, [], view_state=ViewState(details_side="right"), extra=[measure])
    table, panel = regions[0]
    assert panel.x >= table.right  # beside, not below
    assert panel.y == table.y
    assert panel.width == 196 // 3 == 65  # a third of the inner width


def test_auto_follows_a_terminal_resize(mocker, tmp_path):
    shown = []
    run = _run(
        mocker,
        tmp_path,
        [],
        view_state=ViewState(details_side="auto"),
        extra=[
            lambda app: shown.append(_panels(app)),
            Resize(60, 50),
            lambda app: shown.append(_panels(app)),
            Resize(200, 50),
            lambda app: shown.append(_panels(app)),
        ],
    )
    assert run.seen[0][1] == "right"
    assert shown == ["right", "bottom", "right"]


def test_v_hides_the_right_panel_and_gives_the_table_the_width_back(mocker, tmp_path):
    from jailbee.dashboard.tui.widgets import FleetTable

    widths = []
    run = _run(
        mocker,
        tmp_path,
        ["v"],
        view_state=ViewState(details_side="right"),
        extra=[lambda app: widths.append(app.query_one(FleetTable).region.width)],
    )
    assert [panel for _, panel, _ in run.seen] == ["right", None]
    assert widths == [196]  # the whole inner width


@pytest.mark.parametrize("side", ["bottom", "right", "auto"])
def test_a_stored_side_is_used_on_the_next_start(mocker, tmp_path, side):
    run = _run(mocker, tmp_path, [], view_state=ViewState(details_side=side))
    assert run.seen[0][0] == side
