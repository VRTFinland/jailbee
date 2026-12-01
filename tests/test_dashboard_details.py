"""Tests for the dashboard details panel's content and rendering."""

from __future__ import annotations

import io
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pytest_mock import MockerFixture
from rich.console import Console
from rich.segment import Segment
from rich.text import Text

from jailbee.accounts.models import ActivityEvent, AgentActivity
from jailbee.agent_status import AgentSummary
from jailbee.dashboard import details as dd
from jailbee.dashboard import model as dmodel
from jailbee.git_status import GitStatus, SubmoduleChange
from jailbee.host_target import SyncTarget
from jailbee.lifecycle import ContainerInfo, ls_field_specs
from jailbee.procstat import ProcessActivity, ProcessMemory

NOW = datetime(2026, 10, 3, 12, 0, tzinfo=UTC)


def _c(**kw: Any) -> ContainerInfo:
    base: dict[str, Any] = {
        "name": "alpha-feat",
        "state": "Running",
        "network": "strict",
        "ip": None,
        "memory_limit": None,
        "repo": "alpha",
    }
    base.update(kw)
    return ContainerInfo(**base)


def _value(items: list[dd.DetailItem], label: str) -> str:
    return next(i.value for i in items if i.label == label)


def _plain(markup: str) -> str:
    return Text.from_markup(markup).plain


def _text(renderable: Any, width: int) -> str:
    console = Console(record=True, width=width)
    console.print(renderable)
    return console.export_text()


def test_repo_summary(tmp_path: Path) -> None:
    g = dmodel.RepoGroup(
        "alpha",
        "/repos/alpha",
        tmp_path / "config.yaml",
        [_c(), _c(name="alpha-b", state="Stopped")],
        loose_ttl_default="30m",
        optional_mounts=("adb",),
    )
    items = dd.repo_details(g)
    assert [i.label for i in items] == ["root", "config", "containers", "loose ttl", "mounts"]
    assert _plain(_value(items, "root")) == "/repos/alpha"
    assert _plain(_value(items, "config")) == str(tmp_path / "config.yaml")
    assert _plain(_value(items, "containers")) == "1 running / 2"
    assert _plain(_value(items, "loose ttl")) == "30m"
    assert _plain(_value(items, "mounts")) == "adb"


def test_orphan_and_synthesized_repo_summaries() -> None:
    orphan = dd.repo_details(dmodel.RepoGroup("ghost", None, None, []))
    assert _plain(_value(orphan, "root")) == "orphan"
    assert _plain(_value(orphan, "config")) == "—"
    synthesized = dd.repo_details(dmodel.RepoGroup("beta", "/repos/beta", None, []))
    assert _plain(_value(synthesized, "config")) == "synthesized"
    assert _plain(_value(synthesized, "loose ttl")) == "no auto-revert"


def test_details_for_resolves_rows_and_tolerates_a_vanished_container() -> None:
    g = dmodel.RepoGroup("alpha", "/repos/alpha", None, [_c()])
    view = dd.details_for([g], dmodel.Row("container", "alpha-feat"), NOW)
    assert view is not None and view.title == "feat"
    repo_view = dd.details_for([g], dmodel.Row("repo", "alpha"), NOW)
    assert repo_view is not None and repo_view.title == "alpha"
    assert dd.details_for([g], dmodel.Row("container", "alpha-gone"), NOW) is None
    assert dd.details_for([g], dmodel.Row("repo", "gone"), NOW) is None
    assert dd.details_for([g], None, NOW) is None


def test_orphan_container_title_is_the_full_name() -> None:
    """A container with no repo or mismatched prefix shows its full name."""
    orphan = _c(name="orphan-container", repo=None)
    g = dmodel.RepoGroup("ghost", None, None, [orphan])
    view = dd.details_for([g], dmodel.Row("container", "orphan-container"), NOW)
    assert view is not None and view.title == "orphan-container"


def test_render_keeps_each_group_in_one_column_at_two_and_three_columns() -> None:
    groups = ((0, 1), (2, 3, 4, 5, 6), (7, 8, 9, 10))
    items = tuple(
        dd.DetailItem(f"k{i}:", f"v{i}", group=f"g{group_index}")
        for group_index, group in enumerate(groups)
        for i in group
    )
    view = dd.DetailsView("alpha", items)

    for width in (40, 80, 120):
        lines = _text(dd.render_details(view, None), width=width).splitlines()[1:-1]
        positions = {
            i: next(
                (row, line.index(f"k{i}:")) for row, line in enumerate(lines) if f"k{i}:" in line
            )
            for group in groups
            for i in group
        }
        for group in groups:
            assert len({positions[i][1] for i in group}) == 1
            assert [positions[i][0] for i in group] == list(
                range(positions[group[0]][0], positions[group[0]][0] + len(group))
            )


def test_a_taller_panel_scrolls_instead_of_cutting() -> None:
    items = tuple(dd.DetailItem(f"k{i}", f"v{i}", group=f"g{i}") for i in range(12))
    view = dd.DetailsView("alpha", items)  # four rows at 120 columns

    top, bar = _scrolled(view, 3)
    assert "k0" in top[0] and "k9" not in " ".join(top)
    assert "…" not in " ".join(top)
    assert bar == "┃┃│"
    end, bar = _scrolled(replace(view, scroll=99), 3)  # past the end: kept in range
    assert "k3" in end[0] and "k9" in end[-1]
    assert bar == "│┃┃"


def test_render_flows_pairs_by_width_and_scrolls_past_its_rows() -> None:
    view = dd.DetailsView("alpha-feat", tuple(dd.DetailItem(f"k{i}", f"v{i}") for i in range(12)))
    wide = _text(dd.render_details(view, None), width=120).splitlines()
    narrow = _text(dd.render_details(view, None), width=40).splitlines()
    assert "alpha-feat" in wide[0]
    assert len(wide) == 4 + 2  # 3 pairs per line at 120 columns, plus the border
    assert len(narrow) == 12 + 2  # 1 pair per line at 40 columns
    capped, bar = _scrolled(view, 4, width=40)
    assert len(capped) == 4 and "┃" in bar
    assert "k11" not in "\n".join(capped)
    assert "k11" in _scrolled(replace(view, scroll=8), 4, width=40)[0][-1]


def test_a_scrollbar_render_that_narrows_to_exactly_its_rows_does_not_divide_by_zero(
    mocker: MockerFixture,
) -> None:
    """The scrollbar is drawn from lines recomputed one column narrower than the
    check that decided to draw it; if that recompute lands on exactly ``rows``
    lines (instead of more), ``_with_scrollbar`` must not divide by zero."""
    rows = 11

    def fake_natural_lines(
        self: dd._DetailsBody, console: Console, options: Any
    ) -> list[list[Segment]]:
        count = rows if options.max_width < 40 else rows + 1
        return [[Segment("x")] for _ in range(count)]

    mocker.patch.object(dd._DetailsBody, "natural_lines", fake_natural_lines)
    body = dd._DetailsBody(dd.DetailsView("alpha", ()), rows, fixed=False)

    console = Console(record=True, width=40)
    console.print(body)  # must not raise ZeroDivisionError


def _with_activity(**kw: Any) -> ContainerInfo:
    activity = AgentActivity(
        "Bash  uv run pytest -x",
        "all [red]green[/red] <b>",
        2,
        1,
        last_event_at=NOW - timedelta(minutes=1),
    )
    summary = AgentSummary(
        "claude", "busy", NOW - timedelta(minutes=2), None, 1, activity=activity, **kw
    )
    return _c(agent_status=(summary,))


def test_activity_block_is_escaped_and_keeps_the_message_raw_for_markdown() -> None:
    block = dd.activity_block(_with_activity(), NOW)

    assert [_plain(line) for line in block.lines] == [
        "active 1m ago (busy for 2m) · ~2 subagents · 1 shell",
        "↳ Bash  uv run pytest -x",
    ]
    # Raw: the panel renders it as Markdown, never as Rich markup.
    assert block.message == dd.ActivityMessage("all [red]green[/red] <b>", "")


def test_tool_markup_colours_the_name_by_kind_and_dims_unknown_tools() -> None:
    assert dd.tool_markup("Edit  /a.py", dim_args=False) == "[yellow]Edit[/yellow]  /a.py"
    assert dd.tool_markup("Grep  x", dim_args=True) == "[cyan]Grep[/cyan]  [dim]x[/dim]"
    assert dd.tool_markup("mcp__x__y", dim_args=True) == "[dim]mcp__x__y[/dim]"
    assert dd.tool_markup("Bash  [red]", dim_args=False) == "[magenta]Bash[/magenta]  \\[red]"


def test_history_is_newest_first_escaped_and_tools_dim() -> None:
    recent = (
        ActivityEvent("tool", "Read  /a.py"),
        ActivityEvent("message", "[red]x[/red] \\"),
        ActivityEvent("tool", "Bash  echo [/dim]"),
        ActivityEvent("tool", "Bash  ls"),  # the last tool: shown above, not repeated
    )
    activity = AgentActivity("Bash  ls", None, recent=recent)
    summary = AgentSummary("claude", "busy", None, None, 1, activity=activity)

    history = dd.activity_block(_c(agent_status=(summary,)), NOW).history

    assert [_plain(h) for h in history] == [
        "Bash  echo [/dim]",
        "“[red]x[/red] \\”",
        "Read  /a.py",
    ]
    assert history[0].startswith("[magenta]Bash[/magenta]  [dim]")
    assert history[1].startswith("[white]")
    assert history[2].startswith("[cyan]Read[/cyan]  [dim]")
    assert not history[1].startswith("[dim]")


def test_history_skips_the_tool_and_message_already_shown_above() -> None:
    recent = (
        ActivityEvent("message", "older"),
        ActivityEvent("tool", "Read  /a.py"),
        ActivityEvent("message", "done"),
        ActivityEvent("tool", "Bash  ls"),
    )
    busy = AgentSummary(
        "claude", "busy", None, None, 1, activity=AgentActivity("Bash  ls", "done", recent=recent)
    )
    # Idle shows no tool line, so the last tool stays in the history.
    idle = AgentSummary(
        "claude", "idle", None, None, 1, activity=AgentActivity("Bash  ls", "done", recent=recent)
    )

    on_busy = dd.activity_block(_c(agent_status=(busy,)), NOW).history
    on_idle = dd.activity_block(_c(agent_status=(idle,)), NOW).history

    assert [_plain(h) for h in on_busy] == ["Read  /a.py", "“older”"]
    assert [_plain(h) for h in on_idle] == ["Bash  ls", "Read  /a.py", "“older”"]


def test_no_activity_is_an_empty_block() -> None:
    assert dd.activity_block(_c(), NOW) == dd.ActivityBlock()
    s = AgentSummary("claude", "busy", None, None, 1)
    assert dd.activity_block(_c(agent_status=(s,)), NOW) == dd.ActivityBlock()


def test_the_first_agent_that_has_activity_speaks() -> None:
    quiet = AgentSummary("claude", "waiting", None, None, 1)
    loud = AgentSummary("codex", "busy", None, None, 1, activity=AgentActivity("Edit  x", None))
    block = dd.activity_block(_c(agent_status=(quiet, loud)), NOW)

    assert [_plain(line) for line in block.lines] == ["activity age unknown (busy)", "↳ Edit  x"]
    assert block.message is None and block.history == ()


def _group(*containers: ContainerInfo) -> dmodel.RepoGroup:
    return dmodel.RepoGroup("alpha", "/a", None, list(containers))


def test_rows_are_reserved_for_every_view_once_any_container_has_activity() -> None:
    busy, idle = _with_activity(), _c(name="alpha-idle")
    groups = [_group(busy, idle)]

    on_busy = dd.details_for(groups, dmodel.Row("container", busy.name), NOW)
    on_idle = dd.details_for(groups, dmodel.Row("container", idle.name), NOW)
    on_repo = dd.details_for(groups, dmodel.Row("repo", "alpha"), NOW)

    assert on_busy is not None and on_idle is not None and on_repo is not None
    assert (on_busy.reserve_rows, on_idle.reserve_rows, on_repo.reserve_rows) == (3, 3, 3)
    assert len(on_busy.activity) == 2 and on_busy.message is not None
    assert on_idle.activity == () and on_repo.activity == ()
    assert on_busy.base_rows == dd.DETAILS_MAX_ROWS + 3


def test_nothing_is_reserved_when_no_container_has_activity() -> None:
    plain = _c()
    view = dd.details_for([_group(plain)], dmodel.Row("container", plain.name), NOW)

    assert view is not None
    assert (view.reserve_rows, view.base_rows) == (0, dd.DETAILS_MAX_ROWS)


def _view(activity: tuple[str, ...], reserve: int = 3) -> dd.DetailsView:
    items = tuple(dd.DetailItem(f"k{i}", f"v{i}") for i in range(6))
    return dd.DetailsView("t", items, activity, reserve)


def _body(view: dd.DetailsView, max_rows: int | None, *, fixed: bool = False) -> list[str]:
    """The panel's content lines, borders removed."""
    lines = _text(dd.render_details(view, max_rows, fixed=fixed), width=120).splitlines()
    return [ln[2:-2].rstrip() for ln in lines[1:-1]]


def _scrolled(
    view: dd.DetailsView, rows: int, *, width: int = 120, fixed: bool = False
) -> tuple[list[str], str]:
    """A panel too tall for ``rows``: its content lines and its scrollbar column."""
    lines = _text(dd.render_details(view, rows, fixed=fixed), width=width).splitlines()[1:-1]
    inner = [ln[2:-2] for ln in lines]
    return [ln[:-1].rstrip() for ln in inner], "".join(ln[-1] for ln in inner)


LINES = ("busy 2m", "↳ Bash  ls", "[bold white]“done”[/bold white]")


def test_activity_follows_the_grid_under_the_panel() -> None:
    body = _body(_view(LINES), None)

    assert body[-3:] == ["busy 2m", "↳ Bash  ls", "“done”"]
    assert "k0" in body[0]


def test_a_fixed_panel_is_padded_to_exactly_its_rows_even_without_activity() -> None:
    with_lines = _body(_view(LINES), 11, fixed=True)
    without = _body(_view(()), 11, fixed=True)

    assert len(with_lines) == len(without) == 11
    assert with_lines[-3:] == ["busy 2m", "↳ Bash  ls", "“done”"]  # share kept at the bottom
    assert without[-3:] == ["", "", ""]


def test_a_cramped_panel_scrolls_to_the_message() -> None:
    first, bar = _scrolled(_view(LINES), 4)
    assert first[-2:] == ["busy 2m", "↳ Bash  ls"]
    assert "┃" in bar
    last, _ = _scrolled(replace(_view(LINES), scroll=9), 4)
    assert last[-3:] == ["busy 2m", "↳ Bash  ls", "“done”"]


def test_sparse_and_filled_details_keep_label_and_value_columns_aligned() -> None:
    sparse = dd.DetailsView(
        "t",
        (dd.DetailItem("a", "one"), dd.DetailItem("b", "two")),
    )
    long_text = dd.DetailsView(
        "t",
        (
            dd.DetailItem("long label", "one value that needs truncation"),
            dd.DetailItem("b", "two"),
        ),
    )
    lines = [
        _text(dd.render_details(view, 6, fixed=True), width=80).splitlines()
        for view in (sparse, long_text)
    ]

    assert len(lines[0]) == len(lines[1]) == 8
    assert lines[0][1].index("one") == lines[1][1].index("one")
    assert lines[0][1].index(" b ") == lines[1][1].index(" b ")


def test_a_panel_without_a_reservation_renders_as_before() -> None:
    old = _text(dd.render_details(dd.DetailsView("t", _view(()).items), 8), width=120)
    new = _text(dd.render_details(_view((), reserve=0), 8), width=120)

    assert new == old


HEAD = ("busy 2m", "↳ Bash  ls")
MESSAGE = dd.ActivityMessage("done")


def _full(history: int = 6, message: dd.ActivityMessage | None = MESSAGE) -> dd.DetailsView:
    items = tuple(dd.DetailItem(f"k{i}", f"v{i}") for i in range(6))
    return dd.DetailsView("t", items, HEAD, 3, message, tuple(f"h{i}" for i in range(history)))


def test_uncapped_activity_runs_head_message_then_history() -> None:
    body = _body(_full(), None)

    assert body[-9:] == ["busy 2m", "↳ Bash  ls", "done", "h0", "h1", "h2", "h3", "h4", "h5"]


def test_details_rows_base_is_the_reservation_and_want_is_everything() -> None:
    console = Console(width=120)

    rows = dd.details_rows(_full(), console, 120)

    assert (rows.base, rows.want) == (dd.DETAILS_MAX_ROWS + 3, 8 + 2 + 1 + 6)
    body = _body(_full(), rows.want, fixed=True)
    assert len(body) == rows.want
    assert body[-6:] == ["h0", "h1", "h2", "h3", "h4", "h5"]
    assert "…" not in body


def test_a_view_without_activity_wants_only_its_base() -> None:
    plain = dd.DetailsView("t", _full().items, (), 3)
    rows = dd.details_rows(plain, Console(width=120), 120)
    assert (rows.base, rows.want) == (11, 11)
    bare = dd.DetailsView("t", _full().items)
    rows = dd.details_rows(bare, Console(width=120), 120)
    assert (rows.base, rows.want) == (8, 8)


def test_history_that_does_not_fit_scrolls_into_view() -> None:
    rows = 8 + 2 + 1 + 3
    first, bar = _scrolled(_full(), rows, fixed=True)
    assert first[-3:] == ["h0", "h1", "h2"] and "┃" in bar and "…" not in first
    last, _ = _scrolled(replace(_full(), scroll=9), rows, fixed=True)
    assert last[-1] == "h5" and last[0] == ""


def test_a_long_message_is_wrapped_in_full() -> None:
    words = " ".join(f"w{i:02d}" for i in range(60))
    view = _full(history=0, message=dd.ActivityMessage(words))
    rows = dd.details_rows(view, Console(width=60), 60)

    lines = _text(dd.render_details(view, rows.want, fixed=True), width=60).splitlines()[1:-1]
    shown = " ".join(ln[2:-2] for ln in lines)

    assert rows.want > 8 + 2 + 1  # the message really wrapped
    assert len(lines) == rows.want
    assert all(f"w{i:02d}" in shown for i in range(60))
    assert "…" not in shown


def test_a_message_cut_short_scrolls_instead_of_ending_in_an_ellipsis() -> None:
    words = " ".join(f"w{i:02d}" for i in range(60))
    view = _full(history=0, message=dd.ActivityMessage(words))
    rows = dd.details_rows(view, Console(width=60), 60)

    first, _ = _scrolled(view, rows.want - 1, width=60, fixed=True)
    assert len(first) == rows.want - 1
    assert "…" not in " ".join(first) and "w59" not in " ".join(first)
    last, _ = _scrolled(replace(view, scroll=9), rows.want - 1, width=60, fixed=True)
    assert "w59" in " ".join(last)


def test_hostile_transcript_text_renders_literally() -> None:
    recent = (
        ActivityEvent("tool", "Bash  echo [/dim] \\"),
        ActivityEvent("message", "[red]x[/red] \\"),
        ActivityEvent("message", "last [bold]"),
        ActivityEvent("tool", "Bash  ls"),
    )
    activity = AgentActivity("Bash  ls", "last [bold]", recent=recent)
    summary = AgentSummary("claude", "busy", None, None, 1, activity=activity)
    block = dd.activity_block(_c(agent_status=(summary,)), NOW)
    view = dd.DetailsView("t", _full().items, block.lines, 3, block.message, block.history)

    body = _body(view, None)

    assert "last [bold]" in body
    assert "Bash  echo [/dim] \\" in body
    assert "“[red]x[/red] \\”" in body


def _panel_plain(parts: tuple[str, ...]) -> list[str]:
    return [_plain(p) for p in parts]


def test_state_label_pairs_the_glyph_with_the_name() -> None:
    from jailbee.dashboard import format as dformat

    assert dformat.state_label("Running") == "▶ Running"
    assert dformat.state_label("Stopped") == "■ Stopped"
    assert dformat.state_label("[odd]") == r"\[odd]"


def test_summary_runs_state_network_ip_github_agent_doing_in_order() -> None:
    until = NOW + timedelta(minutes=42)
    agent = AgentSummary("claude", "busy", NOW - timedelta(minutes=3), None, 1)
    c = _c(
        network="loose",
        loose_until=until,
        ip="10.0.3.7",
        pr_number=123,
        pr_author=True,
        agent_status=(agent,),
        activity=(
            ProcessActivity(comm="pytest", percent=90.0, count=3),
            ProcessActivity(comm="node", percent=5.0, count=1),
        ),
    )
    cells = {f.name: f.cell for f in ls_field_specs(now=NOW, all_repos=False)}
    summary = _panel_plain(dd.container_panel(c, NOW).summary)

    assert summary == [
        "▶ Running",
        "10.0.3.7",
        f"PR {_plain(cells['pr'](c))}",
        _plain(cells["agent"](c)),
        "pytest x3, node",
    ]


def test_summary_leaves_out_what_is_absent_and_dims_strict() -> None:
    panel = dd.container_panel(_c(), NOW)
    assert _panel_plain(panel.summary) == ["▶ Running", "strict"]
    assert panel.summary[1] == "[dim]strict[/dim]"
    assert panel.exceptions == ()


def test_loose_is_an_exception_with_its_deadline() -> None:
    until = NOW + timedelta(minutes=42)
    c = _c(network="loose", loose_until=until)
    cells = {f.name: f.cell for f in ls_field_specs(now=NOW, all_repos=False)}
    panel = dd.container_panel(c, NOW)

    assert _panel_plain(panel.exceptions) == [
        f"● loose {_plain(cells['ttl'](c))} →{until.astimezone():%H:%M}"
    ]
    assert panel.exceptions[0].startswith("[red]●[/red]")
    assert not any("loose" in part for part in _panel_plain(panel.summary))


def test_loose_without_a_deadline_reads_infinity() -> None:
    exceptions = _panel_plain(dd.container_panel(_c(network="loose"), NOW).exceptions)
    assert exceptions == ["● loose ∞"]


def test_exceptions_run_loose_mounts_egress_in_order() -> None:
    c = _c(
        network="loose",
        optional_mounts=("aws", "docs"),
        mount_until={"aws": NOW + timedelta(minutes=12)},
        egress_extra=("api.example.com", "*.[x].com"),
    )
    panel = dd.container_panel(c, NOW)

    assert _panel_plain(panel.exceptions) == [
        "● loose ∞",
        "● mounts aws 12m, docs ∞",
        "● egress +2: api.example.com, *.[x].com",
    ]
    assert all(part.startswith("[red]●[/red]") for part in panel.exceptions)
    assert r"\[x]" in panel.exceptions[2]
    assert not any(part.startswith("mounts") for part in _panel_plain(panel.footer))


def test_mounts_exception_lists_every_configured_kind_in_the_dashboard_colours() -> None:
    c = _c(
        configured_mounts=("gh", "aws", "ssh"),
        optional_mounts=("gh", "aws"),
        mount_until={"aws": NOW + timedelta(minutes=30)},
    )
    (part,) = dd.container_panel(c, NOW).exceptions
    assert _panel_plain([part]) == ["● mounts gh ∞, aws 30m, ssh"]
    assert "[bold red]gh ∞[/bold red]" in part
    assert "[bold green]aws 30m[/bold green]" in part
    assert part.endswith("[dim]ssh[/dim]")


def test_mounts_line_shows_the_offered_kinds_even_when_none_is_attached() -> None:
    c = _c(configured_mounts=("gh", "aws"))
    (part,) = dd.container_panel(c, NOW).exceptions
    assert _panel_plain([part]) == ["○ mounts gh, aws"]
    assert part == "[dim]○[/dim] mounts [dim]gh[/dim], [dim]aws[/dim]"
    assert dd.container_panel(_c(), NOW).exceptions == ()


def test_job_and_its_first_error_line_follow_the_state() -> None:
    c = _c(job_phase="failed", job_kind="new", job_error="boom [red]\nsecond line")
    first = dd.container_panel(c, NOW).summary[0]
    assert "boom [red]" in _plain(first)
    assert "second line" not in _plain(first)
    assert r"\[red]" in first


def test_git_root_row_reuses_the_table_cells() -> None:
    gs = GitStatus(
        wt="+12 -3",
        ahead_diff="+245 -18",
        ahead_count="7",
        conflict="ok",
        target_diff="+245 -18",
        behind_count="9",
        local_diff="+1 -0",
        local_count="5",
    )
    c = _c(git_status=gs, base_branch="dev")
    cells = {f.name: f.cell for f in ls_field_specs(now=NOW, all_repos=False)}
    panel = dd.container_panel(c, NOW)

    assert panel.base == "dev"
    assert panel.git is not None and len(panel.git) == 1
    root = panel.git[0]
    assert _plain(root.name) == "feat"
    # Distinct numbers, so a swapped field cannot pass on a coincidence.
    assert (root.ahead, root.behind) == (cells["ahead_count"](c), cells["behind_count"](c))
    assert (root.target, root.working) == (cells["target_diff"](c), cells["wt"](c))
    assert _plain(root.note) == f"merge {_plain(cells['conflict'](c))}"
    assert _plain(root.extra) == "host HEAD ↑5 +1 -0"


def _pr_status(sync: SyncTarget) -> GitStatus:
    return GitStatus(
        wt="clean",
        ahead_diff="+4 -0",
        ahead_count="2",
        conflict="ok",
        target_diff="+4 -0",
        behind_count="0",
        host_ahead_count="5",
        host_behind_count="1",
        base_sha="b" * 40,
        sync_target=sync,
    )


def test_a_pr_bound_card_shows_a_row_per_target_and_marks_the_sync_target() -> None:
    sync = SyncTarget("pr", "PR #7", "a" * 40, "refs/jailbee/pr/7/head")
    c = _c(git_status=_pr_status(sync), base_branch="dev", pr_number=7)

    panel = dd.container_panel(c, NOW)

    assert panel.base == "PR #7"
    assert panel.git is not None
    root, host, pr = panel.git[:3]
    # The `vs PR #7` header already names the target: no marker on the root row.
    assert [_plain(root.ahead), _plain(root.behind), _plain(root.note)] == ["2", "0", "merge ok"]
    assert [_plain(host.name), _plain(pr.name)] == ["↳ dev", "↳ PR #7 head"]
    assert [(_plain(r.ahead), _plain(r.behind)) for r in (host, pr)] == [("5", "1"), ("2", "0")]
    assert [_plain(r.target) for r in (host, pr)] == ["b" * 10, "a" * 10]
    assert [_plain(r.note) for r in (host, pr)] == ["", "sync target"]


def test_a_pr_card_without_a_pr_head_ref_marks_the_host_row_as_fallback() -> None:
    sync = SyncTarget("host", "dev", "b" * 40, "refs/heads/dev", fallback=True)
    status = replace(_pr_status(sync), host_ahead_count="2", host_behind_count="0")
    c = _c(git_status=status, base_branch="dev", pr_number=7)

    panel = dd.container_panel(c, NOW)

    assert panel.base == "dev"
    assert panel.git is not None
    host, pr = panel.git[1:3]
    assert _plain(host.note) == "sync target (fallback)"
    assert _plain(pr.name) == "↳ PR #7 head"
    assert (_plain(pr.ahead), _plain(pr.behind), _plain(pr.target)) == ("—", "—", "not fetched")


def test_a_child_card_shows_the_parent_row_with_its_sha_and_pass_age() -> None:
    sync = SyncTarget(
        "parent",
        "orch",
        "c" * 40,
        "",
        parent="orch",
        ahead_sha="d" * 40,
        seen_at=NOW.timestamp() - 90,
    )
    c = _c(git_status=_pr_status(sync), base_branch="dev", pr_number=7)

    panel = dd.container_panel(c, NOW)

    assert panel.base == "⑂ orch"
    assert panel.git is not None
    host, parent = panel.git[1:3]
    assert [_plain(host.name), _plain(parent.name)] == ["↳ dev", "⑂ orch"]
    assert [(_plain(r.ahead), _plain(r.behind)) for r in (host, parent)] == [
        ("5", "1"),
        ("2", "0"),
    ]
    assert [_plain(r.target) for r in (host, parent)] == ["b" * 10, "c" * 10]
    assert [_plain(r.note) for r in (host, parent)] == ["", "sync target · seen 1m ago"]


def test_a_child_card_without_a_parent_head_marks_the_host_row_as_fallback() -> None:
    sync = SyncTarget("host", "dev", "b" * 40, "refs/heads/dev", fallback=True, parent="orch")
    status = replace(_pr_status(sync), host_ahead_count="2", host_behind_count="0")

    panel = dd.container_panel(_c(git_status=status, base_branch="dev"), NOW)

    assert panel.base == "dev"
    assert panel.git is not None
    host, parent = panel.git[1:3]
    assert _plain(host.note) == "sync target (fallback)"
    assert (_plain(parent.name), _plain(parent.target)) == ("⑂ orch", "not seen running")
    assert (_plain(parent.ahead), _plain(parent.behind)) == ("—", "—")


def test_a_plain_card_has_no_target_rows() -> None:
    sync = SyncTarget("host", "dev", "b" * 40, "refs/heads/dev")
    status = replace(_pr_status(sync), host_ahead_count="2", host_behind_count="0")

    panel = dd.container_panel(_c(git_status=status, base_branch="dev"), NOW)

    assert panel.base == "dev"
    assert panel.git is not None and len(panel.git) == 1


def test_submodule_rows_follow_the_root_in_order_and_keep_unknowns() -> None:
    status = GitStatus(
        wt="clean",
        ahead_diff="clean",
        ahead_count="0",
        conflict="ok",
        submodules=(
            SubmoduleChange(
                path="deps/[bold]widget",
                status="modified",
                ahead_commits=2,
                behind_commits=1,
                target_ins=7,
                target_del=3,
                wt_ins=4,
                wt_del=0,
            ),
            SubmoduleChange(
                path="second",
                status="new",
                ahead_commits=None,
                behind_commits=None,
                target_ins=None,
                target_del=None,
                wt_ins=None,
                wt_del=None,
            ),
            SubmoduleChange(path="third", status="removed"),
        ),
    )
    git = dd.container_panel(_c(git_status=status), NOW).git
    assert git is not None
    subs = git[1:]

    assert [_plain(r.name) for r in subs] == ["deps/[bold]widget", "second", "third"]
    assert r"\[bold]" in subs[0].name
    assert [(_plain(r.ahead), _plain(r.behind)) for r in subs] == [
        ("2", "1"),
        ("?", "?"),
        ("0", "0"),
    ]
    assert [_plain(r.target) for r in subs] == ["+7 -3", "?", "clean"]
    assert [_plain(r.working) for r in subs] == ["+4 -0", "?", "clean"]
    assert [_plain(r.note) for r in subs] == ["modified", "new", "removed"]
    assert all(r.extra == "" for r in subs)


def test_footer_is_empty_when_nothing_is_out_of_the_ordinary() -> None:
    c = _c(
        base_branch="dev",
        credential_group="[work]",
        created_at=NOW - timedelta(days=2),
        memory_usage=1_200_000_000,
        memory_limit="4GiB",
        cpu_percent=34.0,
    )

    # Not the base (the git table's "vs" header), the age, the mode or the group
    # (table columns), nor memory and CPU (the summary bar and the process lines).
    assert dd.container_panel(c, NOW).footer == ()


def test_footer_names_a_memory_override() -> None:
    c = _c(memory_limit="4GiB", memory_override=True)

    assert _panel_plain(dd.container_panel(c, NOW).footer) == ["memory 4GiB* (override)"]


def test_footer_names_a_forks_source() -> None:
    footer = _panel_plain(dd.container_panel(_c(base_branch="dev", fork_of="alpha-a"), NOW).footer)

    assert footer == ["⑂ forked from a"]
    assert not any("forked" in p for p in _panel_plain(dd.container_panel(_c(), NOW).footer))


def test_a_bare_container_panel() -> None:
    panel = dd.container_panel(_c(state="Stopped", network=None), NOW)

    assert _panel_plain(panel.summary) == ["■ Stopped"]
    assert panel.exceptions == ()
    assert panel.git is None
    assert panel.base == "base"
    assert panel.footer == ()


def _rich_container(subs: int = 1) -> ContainerInfo:
    status = GitStatus(
        wt="+12 -3",
        ahead_diff="+245 -18",
        ahead_count="3",
        conflict="ok",
        target_diff="+245 -18",
        behind_count="4",
        local_diff="+10 -2",
        local_count="1",
        submodules=tuple(
            SubmoduleChange(
                path=f"deps/module-{i}",
                status="modified",
                ahead_commits=2,
                behind_commits=0,
                target_ins=40,
                target_del=2,
                wt_ins=5,
                wt_del=0,
            )
            for i in range(subs)
        ),
    )
    return _c(
        git_status=status,
        base_branch="dev",
        network="strict",
        ip="10.0.3.7",
        pr_number=123,
        pr_author=True,
        fork_of="alpha-a",
    )


def _loose(c: ContainerInfo) -> ContainerInfo:
    return replace(c, network="loose", loose_until=NOW + timedelta(minutes=42))


def _panel_view(c: ContainerInfo, **kw: Any) -> dd.DetailsView:
    return dd.DetailsView(c.display_name, (), panel=dd.container_panel(c, NOW), **kw)


def _panel_scrolled(
    view: dd.DetailsView, rows: int, width: int, *, fixed: bool = False
) -> tuple[list[str], str]:
    lines = _text(dd.render_details(view, rows, fixed=fixed), width=width).splitlines()[1:-1]
    inner = [ln[2:-2] for ln in lines]
    return [ln[:-1].rstrip() for ln in inner], "".join(ln[-1] for ln in inner)


def _panel_body(
    view: dd.DetailsView, max_rows: int | None, width: int, *, fixed: bool = False
) -> list[str]:
    lines = _text(dd.render_details(view, max_rows, fixed=fixed), width=width).splitlines()
    assert all(len(ln) == width for ln in lines), "every panel line is one terminal row"
    return [ln[2:-2].rstrip() for ln in lines[1:-1]]


def test_the_exceptions_line_sits_under_the_summary_undimmed() -> None:
    c = replace(_loose(_rich_container()), optional_mounts=("aws",), egress_extra=("pypi.org",))
    body = _panel_body(_panel_view(c), None, 120)

    assert body[0].startswith("▶ Running") and "loose" not in body[0]
    assert body[1].startswith("● loose 42m")
    assert "● mounts aws ∞" in body[1] and "● egress +1: pypi.org" in body[1]
    assert body[2] == ""
    assert body[3].startswith("git")
    assert "mounts" not in body[-1]


def test_a_two_row_panel_keeps_summary_and_exceptions() -> None:
    body = _panel_body(_panel_view(_loose(_rich_container(subs=3))), 2, 100, fixed=True)
    assert body[0].startswith("▶ Running")
    assert body[1].startswith("● loose")


def test_the_panel_reads_summary_git_table_footer() -> None:
    body = _panel_body(_panel_view(_rich_container()), None, 120)

    assert "▶ Running" in body[0] and "10.0.3.7" in body[0] and "PR #123" in body[0]
    assert body[1] == ""
    assert body[2].startswith("git") and "vs dev" in body[2] and "working" in body[2]
    assert body[3].startswith("feat") and "merge" in body[3] and "host HEAD" in body[3]
    assert "deps/module-0" in body[4] and "modified" in body[4]
    assert body[5] == ""
    assert body[6].startswith("⑂ forked from")
    # One column per fact: the diffs sit under "vs dev", the working trees under "working".
    assert body[3].index("+245 -18") == body[2].index("vs dev") == body[4].index("+40 -2")
    assert body[3].index("+12 -3") == body[2].index("working") == body[4].index("+5 -0")


def test_many_submodules_scroll_and_keep_the_footer_at_the_end() -> None:
    view = _panel_view(_rich_container(subs=10))
    body, bar = _panel_scrolled(view, 8, 120, fixed=True)

    assert len(body) == 8 and "┃" in bar
    assert "deps/module-3" in "\n".join(body) and "deps/module-4" not in "\n".join(body)
    last, _ = _panel_scrolled(replace(view, scroll=99), 8, 120, fixed=True)
    assert "deps/module-9" in "\n".join(last)
    assert last[-1].startswith("⑂")
    assert "more submodules" not in "\n".join(body + last)


def test_a_fixed_panel_pins_the_footer_to_the_last_grid_row() -> None:
    body = _panel_body(_panel_view(_rich_container(subs=0)), 8, 120, fixed=True)

    assert len(body) == 8
    assert body[0].startswith("▶ Running")
    assert body[7].startswith("⑂")
    assert body[4:7] == ["", "", ""]


def test_a_narrow_panel_wraps_its_rows_and_drops_host_head() -> None:
    for width in (dd.DETAILS_PAIR_WIDTH, 59):
        body = _panel_body(_panel_view(_rich_container(subs=2)), None, width)
        assert "host HEAD" not in "\n".join(body), width
        assert any(ln.startswith("⑂") for ln in body), width
    wide = _panel_body(_panel_view(_rich_container()), 8, 100, fixed=True)
    assert "host HEAD" in "\n".join(wide)


def test_the_git_table_keeps_every_column_at_every_width() -> None:
    for subs in (2, 10):
        for width in range(36, 121):
            where = f"{subs} submodules, width {width}"
            body = _panel_body(_panel_view(_rich_container(subs=subs)), None, width)
            at = next(i for i, ln in enumerate(body) if ln.startswith("git"))
            header = body[at]
            assert "↑" in header and "↓" in header and "vs dev" in header, where
            assert "working" in header, where
            root = body[at + 1]
            # Distinct ahead/behind, so a swapped or squeezed column cannot pass.
            assert root[header.index("↑")] == "3", where
            assert root[header.index("↓")] == "4", where
            assert "+245 -18" in root and "+12 -3" in root, where
            assert "…" not in root[header.index("↑") :].split("merge")[0], where
            rows = [ln for ln in body[at + 2 : -1] if "+40 -2" in ln or "+5 -0" in ln]
            assert len(rows) == subs, where  # a long name wraps in its column, the row stays whole
            for ln in rows:
                assert "+40 -2" in ln and "+5 -0" in ln, where
                assert ln[header.index("↑")] == "2", where


def test_no_git_status_renders_one_git_line() -> None:
    body = _panel_body(_panel_view(_c()), None, 80)
    assert body == [body[0], "", "git —"]
    assert body[0].startswith("▶ Running")


def test_a_fixed_panel_without_a_footer_keeps_the_grid_height() -> None:
    body = _panel_body(_panel_view(_c()), 8, 80, fixed=True)

    assert len(body) == 8
    assert body[0].startswith("▶ Running") and body[2] == "git —"
    assert body[3:] == [""] * 5


def test_container_written_text_renders_literally() -> None:
    status = GitStatus(
        wt="clean",
        ahead_diff="clean",
        ahead_count="0",
        conflict="ok",
        submodules=(SubmoduleChange(path="deps/[bold]x", status="modified", target_ins=1),),
    )
    c = _c(
        git_status=status,
        job_phase="failed",
        job_kind="new",
        job_error="boom [red]",
        fork_of="alpha-[b]",
        activity=(ProcessActivity(comm="[/dim]", percent=10.0, count=1),),
    )
    text = "\n".join(_panel_body(_panel_view(c), None, 160))

    for literal in ("deps/[bold]x", "boom [red]", "forked from [b]", "[/dim]"):
        assert literal in text, literal


def test_a_cramped_panel_scrolls_from_the_summary_to_the_activity() -> None:
    view = _panel_view(_rich_container(), activity=LINES[:2], reserve_rows=3)
    body, bar = _panel_scrolled(view, 4, 120, fixed=True)

    assert len(body) == 4 and "┃" in bar
    assert body[0].startswith("▶ Running")
    last, _ = _panel_scrolled(replace(view, scroll=99), 4, 120, fixed=True)
    assert last[-2:] == ["busy 2m", "↳ Bash  ls"]


def test_details_for_a_container_carries_its_panel() -> None:
    c = _rich_container()
    view = dd.details_for(
        [dmodel.RepoGroup("alpha", "/a", None, [c])], dmodel.Row("container", c.name), NOW
    )

    assert view is not None and view.items == ()
    assert view.panel == dd.container_panel(c, NOW)


def _behind(**kw: Any) -> ContainerInfo:
    c = _rich_container()
    assert c.git_status is not None
    status = replace(c.git_status, tracking_relation="tracking-ahead", upstream_ref="origin/dev")
    return replace(c, git_status=status, **kw)


def test_a_container_behind_its_fetched_target_warns_in_its_own_panel() -> None:
    panel = dd.container_panel(_behind(), NOW)
    assert _panel_plain(panel.warnings) == ["⚠ local target behind fetched origin/dev"]
    assert dd.container_panel(_rich_container(), NOW).warnings == ()

    body = _panel_body(_panel_view(_behind()), None, 120)
    assert body[0].startswith("▶ Running")
    assert body[1] == "⚠ local target behind fetched origin/dev"


def test_a_repo_heading_draws_its_warnings_full_width_under_the_grid() -> None:
    group = dmodel.RepoGroup(
        "alpha",
        "/a",
        None,
        [_behind(base_branch="release/1.0")],
        column_notice="ls.fields: 'ahead_diff' retired; use 'target_diff'",
    )
    assert [i.label for i in dd.repo_details(group)] == [
        "root",
        "config",
        "containers",
        "loose ttl",
        "mounts",
    ]
    view = dd.details_for([group], dmodel.Row("repo", "alpha"), NOW)
    assert view is not None
    assert [_plain(w) for w in view.warnings] == [
        "⚠ config note: ls.fields: 'ahead_diff' retired; use 'target_diff'",
        "⚠ target: release/1.0: local target behind fetched origin/dev",
    ]
    body = _panel_body(view, None, 80)
    assert body[-1] == "⚠ target: release/1.0: local target behind fetched origin/dev"
    assert (
        dd.details_for([_group(_rich_container())], dmodel.Row("repo", "alpha"), NOW).warnings == ()
    )


def test_a_cap_below_the_top_lines_cuts_from_the_bottom_not_past_the_cap() -> None:
    c = replace(_loose(_behind()), optional_mounts=("aws",))
    body = _panel_body(_panel_view(c), 2, 100, fixed=True)
    assert len(body) == 2
    assert body[0].startswith("▶ Running") and body[1].startswith("● loose")


# --- advisory blocks -------------------------------------------------------

_ALL_LINKS = dd.AdvisoryLinks(True, True, True, True)


def _advisory(
    key: str = "apply", action: Any = "apply", reasons: int = 1, head: str = "Since apply:"
) -> dmodel.RepoAdvisory:
    lines = (head, *(f"    - reason {key} {i}" for i in range(reasons)))
    return dmodel.RepoAdvisory(key, "alpha", lines, "fp", head, action)


def _repo_group(prefix: str, *advisories: dmodel.RepoAdvisory) -> dmodel.RepoGroup:
    group = dmodel.RepoGroup(prefix, "/a", None, [])
    group.advisories = tuple(advisories)
    return group


def _repo_view(
    groups: list[dmodel.RepoGroup], links: dd.AdvisoryLinks = _ALL_LINKS
) -> dd.DetailsView:
    view = dd.details_for(groups, dmodel.Row("repo", groups[0].prefix), NOW, links=links)
    assert view is not None
    return view


def _metas(view: dd.DetailsView, max_rows: int | None = None) -> set[tuple[Any, ...]]:
    console = Console(width=120, file=io.StringIO(), color_system="truecolor")
    found = set()
    for line in console.render_lines(dd.render_details(view, max_rows), pad=False):
        for seg in line:
            if seg.style is not None and "@jb.hit" in seg.style.meta:
                found.add(seg.style.meta["@jb.hit"])
    return found


def test_repo_card_shows_advisory_block_and_links() -> None:
    view = _repo_view([_repo_group("alpha", _advisory())])
    text = _text(dd.render_details(view, None), 120)
    assert "⚠ Since apply:" in text
    assert "reason apply 0" in text
    assert "[run jb apply]   [dismiss]" in text
    assert _metas(view) == {
        ("advisory-run", "alpha", "apply"),
        ("advisory-dismiss", "alpha", "apply"),
    }


def test_deprecation_block_has_dismiss_only() -> None:
    note = _advisory("chrome", None, head="chrome: is deprecated")
    view = _repo_view([_repo_group("alpha", note)])
    text = _text(dd.render_details(view, None), 120)
    assert "[dismiss]" in text
    assert "[run" not in text
    assert _metas(view) == {("advisory-dismiss", "alpha", "chrome")}


def test_links_hidden_when_not_permitted() -> None:
    view = _repo_view(
        [_repo_group("alpha", _advisory())], dd.AdvisoryLinks(False, False, False, False)
    )
    text = _text(dd.render_details(view, None), 120)
    assert "⚠ Since apply:" in text
    assert "[" not in text
    assert _metas(view) == set()


def test_upgrade_all_link_needs_two_repos() -> None:
    one = [_repo_group("alpha", _advisory()), _repo_group("beta")]
    assert "upgrade-all" not in {m[0] for m in _metas(_repo_view(one))}
    two = [_repo_group("alpha", _advisory()), _repo_group("beta", _advisory())]
    view = _repo_view(two)
    assert ("upgrade-all", "alpha") in _metas(view)
    assert "[run jb upgrade (all repos)]" in _text(dd.render_details(view, None), 120)
    # one repo owing both actions is still one repo
    both = [_repo_group("alpha", _advisory(), _advisory("base-build", "base_build"))]
    assert "upgrade-all" not in {m[0] for m in _metas(_repo_view(both))}
    # not permitted
    assert _metas(_repo_view(two, dd.AdvisoryLinks(True, True, True, False))).isdisjoint(
        {("upgrade-all", "alpha")}
    )


def test_upgrade_all_link_counts_hidden_repos() -> None:
    alpha = _repo_group("alpha", _advisory())
    beta = _repo_group("beta", _advisory())
    selected = dmodel.Row("repo", "alpha")
    only = dd.details_for([alpha], selected, NOW, links=_ALL_LINKS)
    assert only is not None and only.upgrade_all is None
    both = dd.details_for([alpha], selected, NOW, links=_ALL_LINKS, all_groups=[alpha, beta])
    assert both is not None and both.upgrade_all is not None


def test_a_card_taller_than_its_rows_scrolls_through_every_notice() -> None:
    adv = [_advisory("apply", reasons=4), _advisory("base-build", "base_build", reasons=4)]
    view = _repo_view([_repo_group("alpha", *adv)])
    assert sum("[dismiss]" in ln for ln in _body(view, None)) == 2
    first, bar = _scrolled(view, 8)
    assert len(first) == 8 and "┃" in bar
    assert not any("more" in ln for ln in first)
    last, _ = _scrolled(replace(view, scroll=99), 8)
    assert "[dismiss]" in last[-1]


def test_advisory_lines_grow_the_panel_into_free_rows() -> None:
    plain = _repo_view([_repo_group("alpha")])
    owing = _repo_view([_repo_group("alpha", _advisory(reasons=8))])
    console = Console(width=120)
    assert dd.details_rows(owing, console, 120).want > dd.details_rows(plain, console, 120).want
    assert dd.details_rows(owing, console, 120).base == dd.details_rows(plain, console, 120).base


def test_repo_warnings_excludes_advisories() -> None:
    group = _repo_group("alpha", _advisory())
    assert dd.repo_warnings(group) == ()


def test_advisory_links_follow_ssh_state() -> None:
    from jailbee.config.models_remote import RemoteSSHConfig
    from jailbee.dashboard.tui.widgets import _advisory_links
    from tests.dashboard_pilot import view_of

    policy = RemoteSSHConfig.model_validate(
        {"restrict_host": False, "commands": {"mode": "allowlist", "allow": ["upgrade"]}}
    )
    assert _advisory_links(view_of([])) == dd.AdvisoryLinks(True, True, True, True)
    over = view_of([], transport="ssh", ssh_policy=policy)
    assert _advisory_links(over) == dd.AdvisoryLinks(False, False, False, True)
    denied = RemoteSSHConfig.model_validate({"commands": {"mode": "allowlist", "allow": ["ls"]}})
    assert not _advisory_links(view_of([], transport="ssh", ssh_policy=denied)).upgrade_all


def test_advisory_run_links_follow_the_policy_per_action() -> None:
    from jailbee.config.models_remote import RemoteSSHConfig
    from jailbee.dashboard.tui.widgets import _advisory_links
    from tests.dashboard_pilot import view_of

    policy = RemoteSSHConfig.model_validate(
        {"restrict_host": False, "commands": {"mode": "allowlist", "allow": ["base build"]}}
    )
    links = _advisory_links(view_of([], transport="ssh", ssh_policy=policy))
    assert (links.run_base_build, links.run_apply) == (True, False)
    assert not links.dismiss
    assert links.run("base_build") and not links.run("apply") and not links.run(None)


def test_panel_shows_top_cpu_and_mem_lines() -> None:
    c = _c(
        top_cpu=(ProcessActivity("node", 85.4, 1), ProcessActivity("java", 40.0, 2)),
        top_mem=(ProcessMemory("qemu-system-x86", 3_300_000_000, 10),),
    )
    assert dd.container_panel(c, NOW).processes == (
        "[dim]cpu[/dim]  node 85% · java x2 40%",
        "[dim]mem[/dim]  qemu-system-x86 x10 3.1G",
    )


def test_panel_has_no_process_lines_when_stopped_or_empty() -> None:
    top = {
        "top_cpu": (ProcessActivity("node", 85.4, 1),),
        "top_mem": (ProcessMemory("a", 1024, 1),),
    }
    assert dd.container_panel(_c(state="Stopped", **top), NOW).processes == ()
    assert dd.container_panel(_c(), NOW).processes == ()
    only_mem = dd.container_panel(_c(top_mem=top["top_mem"]), NOW)
    assert only_mem.processes == ("[dim]mem[/dim]  a 1.0K",)


def test_process_lines_sit_under_the_summary() -> None:
    c = replace(
        _rich_container(subs=3),
        top_cpu=(ProcessActivity("node", 85.4, 1),),
        top_mem=(ProcessMemory("java", 2048, 1),),
    )
    panel = dd.container_panel(c, NOW)
    assert len(panel.processes) == 2
    body = _panel_body(_panel_view(c), None, 120)
    assert body[1].startswith("cpu  node 85%") and body[2].startswith("mem  java 2.0K")


GIB = 1024**3


def test_panel_memory_is_used_and_limit_of_a_running_container() -> None:
    c = _c(memory_usage=3 * GIB, memory_limit="8GiB")
    assert dd.container_panel(c, NOW).memory == (3 * GIB, 8 * GIB)


@pytest.mark.parametrize(
    "kw",
    [
        {"state": "Stopped", "memory_usage": GIB, "memory_limit": "8GiB"},
        {"memory_usage": GIB, "memory_limit": None},
        {"memory_usage": GIB, "memory_limit": "50%"},
        {"memory_usage": None, "memory_limit": "8GiB"},
    ],
)
def test_panel_has_no_memory_without_a_fixed_limit_or_usage(kw: dict[str, Any]) -> None:
    assert dd.container_panel(_c(**kw), NOW).memory is None


def test_memory_bar_sits_at_the_right_end_of_the_summary_row() -> None:
    c = _c(memory_usage=3 * GIB, memory_limit="8GiB", ip="10.0.0.5")
    summary = _panel_body(_panel_view(c), None, 100)[0]
    assert "Running" in summary
    assert summary.endswith("3.0G/8.0G]")
    assert "[mem|" in summary
    assert len(summary) == 100 - 4  # right-aligned to the panel's inner width


def test_memory_bar_does_not_add_a_row() -> None:
    plain = _c(memory_usage=3 * GIB, memory_limit=None)
    barred = _c(memory_usage=3 * GIB, memory_limit="8GiB")
    assert len(_panel_body(_panel_view(barred), None, 100)) == len(
        _panel_body(_panel_view(plain), None, 100)
    )


def test_memory_bar_is_left_out_when_the_summary_leaves_no_room() -> None:
    c = _c(memory_usage=3 * GIB, memory_limit="8GiB", ip="10.0.0.5")
    narrow = _panel_body(_panel_view(c), None, 36)[0]
    assert "[mem" not in narrow
    assert "Running" in narrow


def test_memory_bar_colour_follows_the_free_share() -> None:
    def styles(used: int) -> set[str]:
        c = _c(memory_usage=used, memory_limit="8GiB")
        panel = dd.container_panel(c, NOW)
        row = dd._summary_row(panel, 80)
        assert isinstance(row, Text)
        return {str(sp.style) for sp in row.spans}

    assert "bold green" in styles(GIB)
    assert "bold yellow" in styles(int(7.2 * GIB))
    assert "bold red" in styles(int(7.8 * GIB))


def test_activity_rows_lead_with_the_local_clock_time_of_their_event() -> None:
    at = datetime(2026, 10, 3, 9, 41, tzinfo=UTC)
    hhmm = lambda minutes: (at + timedelta(minutes=minutes)).astimezone().strftime("%H:%M")  # noqa: E731
    recent = (
        ActivityEvent("tool", "Bash  old", at),
        ActivityEvent("message", "older", at + timedelta(minutes=1)),
        ActivityEvent("tool", "Bash  ls", at + timedelta(minutes=2)),
        ActivityEvent("message", "done", at + timedelta(minutes=3)),
        ActivityEvent("tool", "Bash  undated"),
    )
    activity = AgentActivity("Bash  undated", "done", recent=recent)
    summary = AgentSummary("claude", "busy", None, None, 1, activity=activity)
    block = dd.activity_block(_c(agent_status=(summary,)), NOW)

    assert _plain(block.lines[1]) == "↳ Bash  undated"  # no time recorded: no prefix
    assert block.message is not None and _plain(block.message.clock) == f"{hhmm(3)} "
    assert [_plain(h) for h in block.history] == [
        f"{hhmm(2)} Bash  ls",
        f"{hhmm(1)} “older”",
        f"{hhmm(0)} Bash  old",
    ]


@pytest.mark.parametrize("state", ["Running", "Stopped"])
def test_details_render_memory_override_without_changing_bar_values(state):
    c = _c(state=state, memory_usage=3 * GIB, memory_limit="24GiB")
    c.memory_override = True
    panel = dd.container_panel(c, NOW)
    assert panel.memory == ((3 * GIB, 24 * GIB) if state == "Running" else None)
    assert "24GiB* (override)" in "\n".join(_panel_body(_panel_view(c), None, 120))


def _message_body(text: str, clock: str = "", width: int = 60) -> list[str]:
    view = _full(history=0, message=dd.ActivityMessage(text, clock))
    rows = dd.details_rows(view, Console(width=width), width)
    lines = _text(dd.render_details(view, rows.want, fixed=True), width=width).splitlines()
    return [ln[2:-2].rstrip() for ln in lines[1:-1]][8 + 2 :]


def test_the_message_is_rendered_as_markdown() -> None:
    text = "# Summary\n\nFixed **two** things:\n\n- `a.py` cleaned\n- tests run"

    body = _message_body(text)

    assert body == [
        "Summary",
        "",
        "Fixed two things:",
        "",
        " • a.py cleaned",
        " • tests run",
    ]


def test_markdown_emphasis_reaches_the_rendered_line_as_style() -> None:
    view = dd.DetailsView("t", (), message=dd.ActivityMessage("plain **strong**"))

    (line,) = dd._DetailsBody(view, None, False).message_lines(Console(), 40)

    assert line.plain.rstrip() == "plain strong"
    styled = {line.plain[span.start : span.end] for span in line.spans if "bold" in str(span.style)}
    assert styled == {"strong"}


def test_the_clock_leads_the_message_and_its_other_lines_hang_under_it() -> None:
    body = _message_body("first\n\nsecond", clock="[dim]09:41[/dim] ")

    assert body == ["09:41 first", "", "      second"]


def test_hostile_markdown_shows_html_and_drops_terminal_controls() -> None:
    view = dd.DetailsView(
        "t", (), message=dd.ActivityMessage("<b>x</b> \x1b[31mred [bold]y[/bold] &#x202e;z")
    )

    lines = dd._DetailsBody(view, None, False).message_lines(Console(), 80)

    shown = " ".join(line.plain for line in lines)
    assert "<b>x</b>" in shown and "[bold]y[/bold]" in shown
    assert "\x1b" not in shown and "\u202e" not in shown


def _gs(**kw: Any) -> GitStatus:
    return GitStatus(wt="", ahead_diff="", ahead_count="0", conflict="ok", **kw)


def _orch(**kw: Any) -> ContainerInfo:
    from jailbee.orchestration.view import GrantView

    grant = GrantView(
        limit=kw.pop("limit", 4),
        operations=kw.pop("ops", ("spawn", "stop")),
        mounts=kw.pop("mounts", ("data",)),
        loose=kw.pop("loose", False),
        egress=kw.pop("egress", ()),
        **kw.pop("publish", {}),
    )
    unread = kw.pop("unread", 0)
    gs = _gs(unread_inbox=unread) if unread else None
    return _c(grant=grant, git_status=gs, **kw)


def _child(**kw: Any) -> ContainerInfo:
    from jailbee.orchestration.view import ChildView

    view = ChildView(
        orchestrator=kw.pop("orchestrator", "alpha-orch"),
        state=kw.pop("state", "running"),
        mounts=kw.pop("mounts", ()),
        loose=kw.pop("loose", False),
        egress=kw.pop("egress", ()),
        runner=kw.pop("runner", None),
    )
    unread = kw.pop("unread", 0)
    gs = _gs(unread_inbox=unread) if unread else None
    return _c(child=view, git_status=gs, **kw)


def test_orchestrator_card_lines() -> None:
    p = dd.container_panel(_orch(running_children=2, queued_children=1), NOW)
    assert p.orchestration == (
        "orchestrator · children 2/4 · 1 queued",
        "[dim]may:[/dim] spawn, stop",
        "[dim]may grant:[/dim] mounts data · loose no · egress —",
        "[dim]default runner:[/dim] inherit",
        "[dim]publish:[/dim] none",
    )


def test_orchestrator_card_shows_publish_rights() -> None:
    p = dd.container_panel(
        _orch(
            publish={
                "publish_issues": ("comment", "state"),
                "publish_foreign_repos": ("org/[x]",),
                "publish_foreign_actions": ("comment",),
                "publish_prs": True,
                "publish_pr_reviews": True,
                "publish_rate": 12,
            }
        ),
        NOW,
    )
    assert p.orchestration[4] == (
        r"[dim]publish:[/dim] issues comment, state · foreign org/\[x] (comment)"
        " · PRs · PR reviews · 12/hour"
    )


def test_orchestrator_card_shows_project_only_publish_rights() -> None:
    panel = dd.container_panel(
        _orch(
            publish={
                "publish_projects": (("org/[x]", ("remove", "set")),),
                "publish_rate": 12,
            }
        ),
        NOW,
    )
    assert panel.orchestration[4] == (
        r"[dim]publish:[/dim] project org/\[x] (remove, set) · 12/hour"
    )


def test_orchestrator_card_shows_unread_inbox_and_escapes_values() -> None:
    p = dd.container_panel(_orch(unread=3, egress=("[x]",), loose=True), NOW)
    assert p.orchestration[0].endswith(" · inbox 3 unread")
    assert p.orchestration[2].endswith(r"loose yes · egress \[x]")


def test_child_card_marks_stopped_orchestrator() -> None:
    p = dd.container_panel(_child(orchestrator_running=False, state="done", unread=2), NOW)
    assert p.orchestration[0] == "child of orch [red](not running)[/red] · done · inbox 2 unread"
    assert p.orchestration[1] == "[dim]rights:[/dim] mounts — · loose no · egress —"


def test_child_card_shows_runner() -> None:
    p = dd.container_panel(_child(runner="claude-jb [x] opus"), NOW)
    assert p.orchestration[2] == r"[dim]runner:[/dim] claude-jb \[x] opus"


def test_child_card_shows_runner_default() -> None:
    p = dd.container_panel(_child(), NOW)
    assert p.orchestration[2] == "[dim]runner:[/dim] default"


def test_plain_container_has_no_orchestration_lines() -> None:
    assert dd.container_panel(_c(), NOW).orchestration == ()


def test_panel_lines_draw_orchestration_after_exceptions() -> None:
    c = replace(_orch(), network="loose")
    panel = replace(dd.container_panel(c, NOW), warnings=("[yellow]⚠ behind[/yellow]",))
    view = dd.DetailsView(c.display_name, (), panel=panel)
    body = _panel_body(view, None, 100)
    row = next(i for i, line in enumerate(body) if "loose" in line and "●" in line)
    assert body[row + 1].startswith("orchestrator ·")
    assert "may:" in body[row + 2]
    assert "may grant:" in body[row + 3]
    assert body[row + 4] == "default runner: inherit"
    assert body[row + 5] == "publish: none"
    assert body[row + 6] == "⚠ behind"


def test_child_of_unknown_orchestrator_state_is_not_marked_stopped() -> None:
    c = _child()
    assert c.orchestrator_running is None
    assert "not running" not in dd.container_panel(c, NOW).orchestration[0]


def test_orchestration_values_are_escaped() -> None:
    p = dd.container_panel(_orch(ops=("[red]x",), mounts=("[red]m",)), NOW)
    assert p.orchestration[1] == r"[dim]may:[/dim] \[red]x"
    assert r"mounts \[red]m" in p.orchestration[2]
    q = dd.container_panel(_child(orchestrator="alpha-[red]o", state="[b]s"), NOW)
    assert q.orchestration[0] == r"child of \[red]o · \[b]s"


def test_child_short_name_keeps_an_unprefixed_orchestrator_whole() -> None:
    p = dd.container_panel(_child(orchestrator="beta-orch"), NOW)
    assert p.orchestration[0].startswith("child of beta-orch")


def test_unknown_inbox_count_draws_nothing() -> None:
    gs = _gs(unread_inbox=None)
    child = dd.container_panel(replace(_child(), git_status=gs), NOW)
    assert child.orchestration[0] == "child of orch · running"
    orch = dd.container_panel(replace(_orch(), git_status=gs), NOW)
    assert "inbox" not in orch.orchestration[0]


def test_container_title_shows_the_glyph_alias_and_name_uncut() -> None:
    """The NAME cell may be cut at its width cap; the card title never is."""
    from dataclasses import replace

    from jailbee.orchestration.view import GrantView

    long = "a-rather-long-branch-name-that-the-table-cuts"
    c = replace(
        _c(name=f"alpha-{long}"), alias="my alias", grant=GrantView(1, ("spawn",), (), False, ())
    )
    g = dmodel.RepoGroup("alpha", "/repos/alpha", None, [c])
    view = dd.details_for([g], dmodel.Row("container", f"alpha-{long}"), NOW)
    assert view is not None and view.title == f"⎈ my alias ({long})"


def test_a_missing_target_commit_shows_pull_needed_in_the_git_row() -> None:
    gs = GitStatus(
        wt="clean",
        ahead_diff="?",
        ahead_count="?",
        conflict="?",
        target_diff="?",
        behind_count="•",
    )
    panel = dd.container_panel(_c(git_status=gs, base_branch="dev"), NOW)

    assert panel.git is not None
    root = panel.git[0]
    assert _plain(root.behind) == "↓•"
    assert (_plain(root.ahead), _plain(root.target)) == ("?", "?")


def test_git_value_renders_the_missing_target_marker_as_behind_unknown() -> None:
    from jailbee.dashboard.details import _git_value

    assert _git_value("•") == "[yellow]↓•[/yellow]"


def test_summary_says_where_the_agent_runner_comes_from() -> None:
    own = _panel_plain(
        dd.container_panel(_c(agent_runner="grok/sonnet", agent_source="container"), NOW).summary
    )
    assert "agent grok/sonnet (this container)" in own
    repo = _panel_plain(
        dd.container_panel(_c(agent_runner="claude/opus", agent_source="local"), NOW).summary
    )
    assert "agent claude/opus (repo default, local)" in repo
    legacy = _panel_plain(
        dd.container_panel(_c(agent_runner="(claude)", agent_source="legacy"), NOW).summary
    )
    assert "agent (claude) (repo default, legacy)" in legacy
    assert not any("agent" in p for p in _panel_plain(dd.container_panel(_c(), NOW).summary))


def _pr_card_notes(**fetch: object) -> list[str]:
    sync = SyncTarget("pr", "PR #7", "a" * 40, "refs/jailbee/pr/7/head", **fetch)  # type: ignore[arg-type]
    c = _c(git_status=_pr_status(sync), base_branch="dev", pr_number=7)
    panel = dd.container_panel(c, NOW)
    assert panel.git is not None
    return [_plain(r.note) for r in panel.git[1:3]]


def test_the_pr_row_shows_how_long_ago_the_head_was_fetched() -> None:
    notes = _pr_card_notes(fetched_at=NOW.timestamp() - 190)
    assert notes == ["", "sync target · fetched 3m ago"]


def test_the_pr_row_shows_a_failed_fetch_and_its_age() -> None:
    notes = _pr_card_notes(
        fetched_at=NOW.timestamp() - 4000,
        fetch_error="Permission denied",
        fetch_error_at=NOW.timestamp() - 125,
    )
    assert notes[1] == "sync target · fetch failed 2m ago"


def test_the_pr_row_says_when_autofetch_is_off() -> None:
    assert _pr_card_notes(autofetch=False)[1] == "sync target · autofetch off"


def test_a_never_fetched_pr_row_shows_the_fetch_failure_too() -> None:
    sync = SyncTarget(
        "host",
        "dev",
        "b" * 40,
        "refs/heads/dev",
        fallback=True,
        fetch_error="timed out",
        fetch_error_at=NOW.timestamp() - 30,
    )
    c = _c(git_status=_pr_status(sync), base_branch="dev", pr_number=7)
    panel = dd.container_panel(c, NOW)
    assert panel.git is not None
    assert _plain(panel.git[2].note) == "fetch failed 30s ago"


def test_orchestrator_card_shows_comment_edit_right() -> None:
    p = dd.container_panel(
        _orch(
            publish={
                "publish_pr_reviews": True,
                "publish_pr_comment_edits": True,
                "publish_rate": 12,
            }
        ),
        NOW,
    )
    assert "PR comment edits" in p.orchestration[4]


def test_card_lists_branches_with_unimported_commits() -> None:
    from jailbee.git_status import GitStatus, OtherBranch

    status = GitStatus(
        "clean",
        "clean",
        "0",
        "ok",
        other_branches=(OtherBranch("feat/side", "0123456789abcdef"),),
    )
    warnings = _panel_plain(dd.container_panel(_c(git_status=status), NOW).warnings)
    assert any("feat/side" in w and "01234567" in w for w in warnings)

    clean = GitStatus("clean", "clean", "0", "ok", other_branches=())
    assert dd.container_panel(_c(git_status=clean), NOW).warnings == ()


# --- the services line --------------------------------------------------------


def test_a_running_container_lists_its_services_and_states() -> None:
    from jailbee.lifecycle import ServiceState

    c = _c(services=(ServiceState("web", "ready"), ServiceState("db", "failed")))
    panel = dd.container_panel(c, NOW)

    assert _panel_plain(panel.services) == ["services web ready · db failed"]
    assert "db [red]failed[/]" in panel.services[0]


def test_a_running_container_without_services_has_no_services_line() -> None:
    assert dd.container_panel(_c(services=()), NOW).services == ()
    assert dd.container_panel(_c(), NOW).services == ()


def test_a_failed_probe_reads_unknown() -> None:
    panel = dd.container_panel(_c(services_unknown=True), NOW)
    assert _panel_plain(panel.services) == ["services unknown"]


def test_a_stopped_container_shows_no_services() -> None:
    from jailbee.lifecycle import ServiceState

    c = _c(state="Stopped", services=(ServiceState("web", "ready"),), services_unknown=True)
    assert dd.container_panel(c, NOW).services == ()


def test_the_rendered_card_draws_the_services_line() -> None:
    from jailbee.lifecycle import ServiceState

    c = _c(services=(ServiceState("web", "ready"), ServiceState("db", "failed")))
    view = dd.DetailsView(c.display_name, (), panel=dd.container_panel(c, NOW))

    assert "services web ready · db failed" in _panel_body(view, None, 100)


def test_an_api_error_shows_its_kind_and_escaped_detail_not_the_raw_text() -> None:
    from jailbee.accounts.models import AgentApiError

    error = AgentApiError("auth", NOW - timedelta(minutes=2), 401, "bad key [red]x", None, "k")
    summary = AgentSummary(
        "claude",
        "error:auth",
        error.at,
        None,
        1,
        activity=AgentActivity(None, "API Error: 401 {raw}", api_error=error),
    )
    block = dd.activity_block(_c(agent_status=(summary,)), NOW)

    assert [_plain(line) for line in block.lines] == ["stopped on an API error (auth) 2m ago"]
    assert block.message is not None
    assert block.message.text == "bad key [red]x"


def test_orchestration_summary_is_plain_text() -> None:
    child = _child(orchestrator_running=False, state="done", runner="claude-jb [x] opus")
    assert dd.orchestration_summary(child) == (
        "child of orch (not running) · done",
        "rights: mounts — · loose no · egress —",
        "runner: claude-jb [x] opus",
    )
    orch = _orch(
        egress=("[x]",),
        publish={"publish_foreign_repos": ("org/[x]",), "publish_foreign_actions": ("comment",)},
    )
    lines = dd.orchestration_summary(orch)
    assert lines[2].endswith("egress [x]")
    assert lines[4].startswith("publish: foreign org/[x] (comment) · ")
    assert dd.orchestration_summary(_c()) == ()
