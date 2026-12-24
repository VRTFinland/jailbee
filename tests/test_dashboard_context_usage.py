"""The four context meanings, as both dashboards show them."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from rich.text import Text

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.context_levels import ContextLevelRule
from jailbee.dashboard.columns import visible_fields
from jailbee.dashboard.details import container_panel
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.state_service.protocol import decode, encode
from jailbee.web.view import front_page_view
from tests.web_fakes import container, repo_group, snapshot_of

NOW = datetime(2026, 12, 24, tzinfo=UTC)
CUSTOM = (ContextLevelRule(model="claude-opus-*", warn=["400k", "50%"], high=["800k", "95%"]),)


def _received(*marks, rules=()):
    """One container as a dashboard client receives it from the state service."""
    summary = AgentSummary("claude", "busy", None, None, len(marks), sessions=marks)
    snapshot = snapshot_of(
        repo_group("alpha", container("alpha-one", agent_status=(summary,))),
        context_levels=rules,
    )
    return decode(encode(snapshot))


def _terminal_cell(snapshot) -> Text:
    info = snapshot.groups[0].containers[0]
    return Text.from_markup(visible_fields(NOW, [info], ["context"])[0].cell(info))


def _web_row(snapshot):
    from jailbee.db.view_prefs import ViewState

    prefs = ViewState(columns=("name", "context"))
    return (
        front_page_view(snapshot, RemoteRepoScope(frozenset()), NOW, prefs).repos[0].containers[0]
    )


@pytest.mark.parametrize(
    ("tokens", "window", "rules", "cell", "colour", "urgency", "reason"),
    [
        (149_999, 1_000_000, (), "14%", None, "normal", None),
        (150_000, 1_000_000, (), "15% Warn", "yellow", "warning", "150k tokens"),
        (140_000, 200_000, (), "70% Warn", "yellow", "warning", "70%"),
        (299_999, 1_000_000, (), "29% Warn", "yellow", "warning", "150k tokens"),
        (300_000, 1_000_000, (), "30% Optimize", "dark_orange", "optimize", "300k tokens"),
        (899_999, 1_000_000, (), "89% Optimize", "dark_orange", "optimize", "300k tokens"),
        (900_000, 1_000_000, (), "90% Pressure", "red", "pressure", "90%"),
        (299_999, None, (), "299k Warn", "yellow", "warning", "150k tokens"),
        (300_000, None, (), "300k Optimize", "dark_orange", "optimize", "300k tokens"),
        (300_000, 1_000_000, CUSTOM, "30%", None, "normal", None),
        (500_000, 1_000_000, CUSTOM, "50% Warn", "yellow", "warning", "50%"),
        (900_000, 1_000_000, CUSTOM, "90% Optimize", "dark_orange", "optimize", "800k tokens"),
        (950_000, 1_000_000, CUSTOM, "95% Pressure", "red", "pressure", "95%"),
    ],
)
def test_both_dashboards_read_the_same_urgency(
    tokens, window, rules, cell, colour, urgency, reason
):
    snapshot = _received(
        SessionMark("busy", context_tokens=tokens, context_window=window, model="claude-opus-5-6"),
        rules=rules,
    )

    terminal = _terminal_cell(snapshot)
    assert terminal.plain == cell
    assert [str(span.style) for span in terminal.spans] == ([colour] if colour else [])

    row = _web_row(snapshot)
    assert row.cells[1] == cell
    for context in (row.card.context, row.card.sessions[0].context):
        assert (context.context_tokens, context.context_window) == (tokens, window)
        assert context.context_urgency == urgency
        assert context.context_percent == (None if window is None else tokens * 100 // window)
        if reason is None:
            assert (context.context_label, context.context_reason) == ("Normal", None)
        else:
            assert cell.endswith(context.context_label)
            assert reason in context.context_reason


def test_missing_usage_is_unknown_in_both_dashboards():
    snapshot = _received(SessionMark("busy"))

    assert _terminal_cell(snapshot).plain == "—"
    row = _web_row(snapshot)
    assert row.cells[1] == "—"
    assert row.card.context is None
    assert row.card.sessions[0].context is None
    panel = container_panel(snapshot.groups[0].containers[0], NOW)
    assert "context usage unknown" in " ".join(
        Text.from_markup(part).plain for part in panel.summary
    )


@pytest.mark.parametrize(
    ("tokens", "colour", "expected"),
    [
        (
            300_000,
            "dark_orange",
            "context 300,000 of 1,000,000 tokens (30%) · Optimize: reached 300k tokens; "
            "a smaller context would be faster and cheaper",
        ),
        (
            900_000,
            "red",
            "context 900,000 of 1,000,000 tokens (90%) · Pressure: reached the 90% limit; "
            "the window is nearly full",
        ),
        (
            150_000,
            "yellow",
            "context 150,000 of 1,000,000 tokens (15%) · Warn: reached the 150k tokens "
            "warning limit",
        ),
        (10_000, "dim", "context 10,000 of 1,000,000 tokens (1%)"),
    ],
)
def test_terminal_details_show_the_usage_and_the_reason(tokens, colour, expected):
    snapshot = _received(SessionMark("busy", context_tokens=tokens, context_window=1_000_000))

    panel = container_panel(snapshot.groups[0].containers[0], NOW)

    (line,) = [t for part in panel.summary if "context" in (t := Text.from_markup(part)).plain]
    assert line.plain == expected
    assert [str(span.style) for span in line.spans] == [colour]


def test_the_terminal_adds_nothing_when_no_agent_runs():
    panel = container_panel(replace(container("alpha-one"), agent_status=()), NOW)

    assert not any("context" in part for part in panel.summary)


def test_a_dashboard_shows_the_carried_judgment_not_its_own():
    """The rules in the snapshot are not applied again by a client."""
    snapshot = _received(SessionMark("busy", context_tokens=300_000, context_window=1_000_000))
    changed = replace(
        snapshot, context_levels=(ContextLevelRule(model="*", warn="900k", high="950k"),)
    )

    assert _web_row(changed).card.context.context_urgency == "optimize"
