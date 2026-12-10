"""CLI tests for multi-select `gie git pull`."""

from __future__ import annotations

import pytest
import typer
from typer.testing import CliRunner

from jailbee.cli import _resolve_ff_policy, app
from jailbee.lifecycle import ContainerInfo, ResolvedContainer
from tests.conftest import panel_text


def _info(name: str, mode: str = "clone", state: str = "Running") -> ContainerInfo:
    return ContainerInfo(
        name=name,
        state=state,
        network=None,
        ip=None,
        memory_limit=None,
        repo="myrepo",
        mode=mode,
    )


def _wire(mocker, tmp_path, *, containers, picked):
    """Common wiring: cfg, list_containers, picker, short_name, TTY."""
    cfg_mock = mocker.MagicMock()
    cfg_mock.repo_root = tmp_path
    cfg_mock.container_prefix = "myrepo"
    cfg_mock.pull.destroy_container = "never"
    cfg_mock.pull.delete_branch = "never"
    mocker.patch("jailbee.cli._load_or_exit", return_value=cfg_mock)
    mocker.patch("jailbee.incus.Incus")
    mocker.patch(
        "jailbee.lifecycle.list_containers",
        return_value=containers,
    )
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    # The batch question is `test_*_asks_before_*`'s subject; everywhere else it is answered yes.
    mocker.patch("jailbee.cli.default_confirm", return_value=True)
    mocker.patch(
        "jailbee.tui.pick_containers_multi",
        return_value=picked,
    )

    def _short(_cfg, full: str) -> str:
        return full.removeprefix("myrepo-")

    mocker.patch("jailbee.lifecycle.short_name", side_effect=_short)
    return cfg_mock


def test_pull_multi_fail_fast_does_not_attempt_remaining(mocker, tmp_path):
    from jailbee.sync import SyncError

    _wire(
        mocker,
        tmp_path,
        containers=[_info("myrepo-feat-a"), _info("myrepo-feat-b"), _info("myrepo-feat-c")],
        picked=["myrepo-feat-a", "myrepo-feat-b", "myrepo-feat-c"],
    )
    do_pull = mocker.patch(
        "jailbee.cli._do_single_pull",
        side_effect=[None, SyncError("boom on b"), None],
    )

    result = CliRunner().invoke(app, ["git", "pull"])

    assert result.exit_code == 1
    shorts_called = [c.args[2] for c in do_pull.call_args_list]
    assert shorts_called == ["feat-a", "feat-b"]
    combined = result.stdout + (result.stderr or "")
    assert "boom on b" in combined
    assert "feat-c" in combined
    assert "not attempted" in combined.lower()


def test_pull_multi_all_succeed(mocker, tmp_path):
    _wire(
        mocker,
        tmp_path,
        containers=[_info("myrepo-feat-a"), _info("myrepo-feat-b")],
        picked=["myrepo-feat-a", "myrepo-feat-b"],
    )
    do_pull = mocker.patch("jailbee.cli._do_single_pull")

    result = CliRunner().invoke(app, ["git", "pull"])

    assert result.exit_code == 0, result.output
    shorts = [c.args[2] for c in do_pull.call_args_list]
    assert shorts == ["feat-a", "feat-b"]


def test_pull_multi_empty_selection_exits_zero(mocker, tmp_path):
    _wire(
        mocker,
        tmp_path,
        containers=[_info("myrepo-feat-a"), _info("myrepo-feat-b")],
        picked=[],
    )
    do_pull = mocker.patch("jailbee.cli._do_single_pull")

    result = CliRunner().invoke(app, ["git", "pull"])

    assert result.exit_code == 0, result.output
    assert "Nothing selected" in result.output
    do_pull.assert_not_called()


def test_pull_multi_user_cancels(mocker, tmp_path):
    _wire(
        mocker,
        tmp_path,
        containers=[_info("myrepo-feat-a"), _info("myrepo-feat-b")],
        picked=None,
    )
    do_pull = mocker.patch("jailbee.cli._do_single_pull")

    result = CliRunner().invoke(app, ["git", "pull"])

    assert result.exit_code == 1
    assert "cancelled" in panel_text(result.stdout + (result.stderr or ""))
    do_pull.assert_not_called()


def test_pull_multi_single_container_auto_selects(mocker, tmp_path):
    """One eligible container -> skip the picker, pull from it directly.

    Confirmation is disabled here: this test is about the auto-select
    mechanic, not the confirmation prompt added on top of it (see
    test_pull_confirms_when_the_single_container_was_auto_selected).
    """
    cfg_mock = _wire(
        mocker,
        tmp_path,
        containers=[_info("myrepo-feat-a")],
        picked=None,  # picker must NOT be called
    )
    cfg_mock.confirm.auto_target = False
    picker = mocker.patch(
        "jailbee.tui.pick_containers_multi",
        return_value=None,
    )
    do_pull = mocker.patch("jailbee.cli._do_single_pull")

    result = CliRunner().invoke(app, ["git", "pull"])

    assert result.exit_code == 0, result.output
    picker.assert_not_called()
    shorts = [c.args[2] for c in do_pull.call_args_list]
    assert shorts == ["feat-a"]
    assert "Only one eligible container" in result.output


def test_pull_multi_filters_out_mount_mode(mocker, tmp_path):
    cfg_mock = _wire(
        mocker,
        tmp_path,
        containers=[
            _info("myrepo-feat-a", mode="clone"),
            _info("myrepo-mount", mode="mount"),
        ],
        picked=["myrepo-feat-a"],
    )
    cfg_mock.confirm.auto_target = False
    do_pull = mocker.patch("jailbee.cli._do_single_pull")

    CliRunner().invoke(app, ["git", "pull"])

    # Single pullable container after mount filter -> auto-selected.
    shorts = [c.args[2] for c in do_pull.call_args_list]
    assert shorts == ["feat-a"]


def test_pull_multi_empty_pullable_list_errors(mocker, tmp_path):
    _wire(
        mocker,
        tmp_path,
        containers=[_info("myrepo-mount", mode="mount")],
        picked=None,
    )
    do_pull = mocker.patch("jailbee.cli._do_single_pull")

    result = CliRunner().invoke(app, ["git", "pull"])

    assert result.exit_code == 2
    combined = panel_text(result.stdout + (result.stderr or ""))
    assert "No containers eligible for pull" in combined
    do_pull.assert_not_called()


def test_pull_multi_current_applies_to_all(mocker, tmp_path):
    _wire(
        mocker,
        tmp_path,
        containers=[_info("myrepo-feat-a"), _info("myrepo-feat-b")],
        picked=["myrepo-feat-a", "myrepo-feat-b"],
    )
    mocker.patch("jailbee.git.get_current_branch", return_value="dev")
    do_pull = mocker.patch("jailbee.cli._do_single_pull")

    result = CliRunner().invoke(app, ["git", "pull", "--current"])

    assert result.exit_code == 0, result.output
    intos = [c.kwargs["into"] for c in do_pull.call_args_list]
    assert intos == ["dev", "dev"]


def _fake_pull_plan():
    from jailbee.sync import BridgePlan, RefSummary

    return BridgePlan(
        direction="pull",
        container_short="feat-only",
        container_full="myrepo-feat-only",
        container_state="Running",
        source=RefSummary(label="feat/foo", oid="a" * 40, subject="WIP parser"),
        target=RefSummary(label="main", oid="b" * 40, subject="Release 1.2"),
        action="merge",
        incoming=3,
        notes=(),
    )


def test_pull_confirms_when_the_single_container_was_auto_selected(
    mocker, tmp_path, typed_confirmations
):
    cfg_mock = _wire(mocker, tmp_path, containers=[_info("myrepo-feat-only")], picked=None)
    cfg_mock.confirm.auto_target = True
    mocker.patch("jailbee.sync.plan_pull", return_value=_fake_pull_plan())
    do_pull = mocker.patch("jailbee.cli._do_single_pull")

    result = CliRunner().invoke(app, ["git", "pull"], input="y\n")

    assert result.exit_code == 0
    combined = result.stdout + (result.stderr or "")
    assert "Pull  container ──▶ host" in combined
    assert "feat/foo" in combined
    assert "main" in combined
    do_pull.assert_called_once()


def test_pull_declined_confirmation_does_not_merge(mocker, tmp_path):
    cfg_mock = _wire(mocker, tmp_path, containers=[_info("myrepo-feat-only")], picked=None)
    cfg_mock.confirm.auto_target = True
    mocker.patch("jailbee.sync.plan_pull", return_value=_fake_pull_plan())
    do_pull = mocker.patch("jailbee.cli._do_single_pull")

    result = CliRunner().invoke(app, ["git", "pull"], input="n\n")

    assert result.exit_code != 0
    do_pull.assert_not_called()


def test_pull_no_confirm_flag_skips_the_plan(mocker, tmp_path):
    cfg_mock = _wire(mocker, tmp_path, containers=[_info("myrepo-feat-only")], picked=None)
    cfg_mock.confirm.auto_target = True
    plan_pull = mocker.patch("jailbee.sync.plan_pull")
    do_pull = mocker.patch("jailbee.cli._do_single_pull")

    result = CliRunner().invoke(app, ["git", "pull", "--no-confirm"])

    assert result.exit_code == 0
    plan_pull.assert_not_called()
    do_pull.assert_called_once()


def test_pull_picker_selection_is_not_confirmed(mocker, tmp_path):
    cfg_mock = _wire(
        mocker,
        tmp_path,
        containers=[_info("myrepo-feat-a"), _info("myrepo-feat-b")],
        picked=["myrepo-feat-a", "myrepo-feat-b"],
    )
    cfg_mock.confirm.auto_target = True
    plan_pull = mocker.patch("jailbee.sync.plan_pull")
    mocker.patch("jailbee.cli._do_single_pull")

    result = CliRunner().invoke(app, ["git", "pull"])

    assert result.exit_code == 0
    plan_pull.assert_not_called()


def test_pull_off_tty_prints_the_plan_and_proceeds(mocker, tmp_path):
    """No prompt is possible; the block still lands in the log."""
    cfg_mock = _wire(mocker, tmp_path, containers=[_info("myrepo-feat-only")], picked=None)
    cfg_mock.confirm.auto_target = True
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)
    mocker.patch(
        "jailbee.lifecycle.resolve_container_for_interactive_detailed",
        return_value=ResolvedContainer(name="myrepo-feat-only", auto_selected=True),
    )
    mocker.patch("jailbee.sync.plan_pull", return_value=_fake_pull_plan())
    do_pull = mocker.patch("jailbee.cli._do_single_pull")

    result = CliRunner().invoke(app, ["git", "pull"])

    assert result.exit_code == 0
    assert "Pull  container ──▶ host" in (result.stdout + (result.stderr or ""))
    do_pull.assert_called_once()


def test_pull_off_tty_mount_mode_auto_selected_skips_the_confirmation(mocker, tmp_path):
    """M5: off a TTY, pull's fall-through resolves via
    resolve_container_for_interactive_detailed, which — unlike the TTY
    multi-select path just above — does not filter mount mode out. A lone
    mount-mode container must not get a plan block for an operation mount
    mode can't do.
    """
    cfg_mock = _wire(
        mocker, tmp_path, containers=[_info("myrepo-mount", mode="mount")], picked=None
    )
    cfg_mock.confirm.auto_target = True
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)
    incus_cls = mocker.patch("jailbee.incus.Incus")
    incus_cls.return_value.config_get.return_value = "mount"
    mocker.patch(
        "jailbee.lifecycle.resolve_container_for_interactive_detailed",
        return_value=ResolvedContainer(name="myrepo-mount", auto_selected=True),
    )
    plan_pull = mocker.patch("jailbee.sync.plan_pull")
    do_pull = mocker.patch("jailbee.cli._do_single_pull")

    result = CliRunner().invoke(app, ["git", "pull"])

    assert result.exit_code == 0
    plan_pull.assert_not_called()
    do_pull.assert_called_once()


def test_pull_confirm_flag_overrides_a_disabled_config(mocker, tmp_path, typed_confirmations):
    cfg_mock = _wire(mocker, tmp_path, containers=[_info("myrepo-feat-only")], picked=None)
    cfg_mock.confirm.auto_target = False
    mocker.patch("jailbee.sync.plan_pull", return_value=_fake_pull_plan())
    do_pull = mocker.patch("jailbee.cli._do_single_pull")

    result = CliRunner().invoke(app, ["git", "pull", "--confirm"], input="y\n")

    assert result.exit_code == 0
    assert "Pull  container ──▶ host" in (result.stdout + (result.stderr or ""))
    do_pull.assert_called_once()


def test_pull_unbuildable_plan_skips_the_prompt_and_still_pulls(mocker, tmp_path):
    """A plan is a preview: an IncusError while building one must not fail
    the command — the pull proceeds and produces its own precise error.
    """
    from jailbee.incus import IncusError

    cfg_mock = _wire(mocker, tmp_path, containers=[_info("myrepo-feat-only")], picked=None)
    cfg_mock.confirm.auto_target = True
    mocker.patch("jailbee.sync.plan_pull", side_effect=IncusError("incus list failed"))
    do_pull = mocker.patch("jailbee.cli._do_single_pull")

    result = CliRunner().invoke(app, ["git", "pull"])

    assert result.exit_code == 0
    assert "Pull  container ──▶ host" not in (result.stdout + (result.stderr or ""))
    do_pull.assert_called_once()


def test_pull_unbuildable_plan_value_error_skips_the_prompt_and_still_pulls(mocker, tmp_path):
    """Same tolerance, the other caught exception: resolve_container_name
    raises ValueError for a container that vanished between listing and now.
    """
    cfg_mock = _wire(mocker, tmp_path, containers=[_info("myrepo-feat-only")], picked=None)
    cfg_mock.confirm.auto_target = True
    mocker.patch("jailbee.sync.plan_pull", side_effect=ValueError("no such container"))
    do_pull = mocker.patch("jailbee.cli._do_single_pull")

    result = CliRunner().invoke(app, ["git", "pull"])

    assert result.exit_code == 0
    assert "Pull  container ──▶ host" not in (result.stdout + (result.stderr or ""))
    do_pull.assert_called_once()


# --- _resolve_ff_policy and the outcome-derived summary suffix -------------


@pytest.mark.parametrize(
    ("cfg_value", "flag", "expected"),
    [
        ("auto", None, "auto"),
        ("never", None, "never"),
        ("always", None, "always"),
        ("never", True, "always"),
        ("always", False, "never"),
    ],
)
def test_resolve_ff_policy(cfg_value, flag, expected):
    assert _resolve_ff_policy(cfg_value, flag) == expected


def _merge_result(*, head_oid: str, fetched_oid: str):
    from jailbee.sync import FetchResult, MergeResult

    return MergeResult(
        fetch=FetchResult(
            branch="feat/a",
            old_oid=None,
            new_oid=fetched_oid,
            base_oid="base000",
            commits_added=1,
        ),
        branch="feat/a",
        head_oid=head_oid,
        into_branch="dev",
        pre_merge_head="old0000",
    )


def _wire_pull(mocker, tmp_path, merge_result):
    cfg_mock = mocker.MagicMock()
    cfg_mock.repo_root = tmp_path
    cfg_mock.container_prefix = "myrepo"
    cfg_mock.pull.destroy_container = "never"
    cfg_mock.pull.delete_branch = "never"
    cfg_mock.pull.ff = "auto"
    cfg_mock.pull.tags = "reachable"
    mocker.patch("jailbee.cli._load_or_exit", return_value=cfg_mock)
    mocker.patch("jailbee.cli._should_show_plan", return_value=False)
    mocker.patch(
        "jailbee.cli._resolve_existing_detailed",
        return_value=(mocker.MagicMock(), ResolvedContainer("myrepo-feat-a", False)),
    )
    mocker.patch("jailbee.lifecycle.short_name", return_value="feat-a")
    mocker.patch("jailbee.sync.merge_from_container", return_value=merge_result)
    mocker.patch("jailbee.cli._print_fetch_summary")
    mocker.patch("jailbee.cli._print_bridge_direction")
    mocker.patch(
        "jailbee.sync.run_post_merge_cleanup",
        return_value=mocker.MagicMock(skipped_reason=None),
    )
    # Unmocked, this reaches git.run_capture and shells out to a real `git
    # diff` against tmp_path (not a repo) — harmless in outcome (it fails and
    # degrades to []), but a real subprocess call all the same. Same pair
    # test_cli.py::test_do_single_pull_prints_direction mocks.
    mocker.patch("jailbee.sync.compute_submodule_moves", return_value=[])
    mocker.patch("jailbee.sync.render_submodule_report", return_value=None)


def test_pull_reports_a_fast_forward_it_actually_did(mocker, tmp_path):
    """The suffix must describe the outcome, not the request."""
    _wire_pull(mocker, tmp_path, _merge_result(head_oid="aaa1111", fetched_oid="aaa1111"))

    result = CliRunner().invoke(app, ["git", "pull", "feat-a"])

    assert result.exit_code == 0, result.output
    assert "(fast-forward)" in result.output


def test_pull_omits_the_suffix_when_it_made_a_merge_commit(mocker, tmp_path):
    _wire_pull(mocker, tmp_path, _merge_result(head_oid="bbb2222", fetched_oid="aaa1111"))

    result = CliRunner().invoke(app, ["git", "pull", "feat-a"])

    assert result.exit_code == 0, result.output
    assert "(fast-forward)" not in result.output


def _wire_named(mocker, tmp_path, *, unknown: str | None = None):
    """`_wire`, plus name resolution: `feat-a` resolves to `myrepo-feat-a`."""
    cfg = _wire(mocker, tmp_path, containers=[], picked=None)

    def resolve(_cfg, typed, **_kw):
        if typed == unknown:
            raise typer.Exit(1)
        return mocker.Mock(), f"myrepo-{typed}"

    mocker.patch("jailbee.cli._resolve_existing", side_effect=resolve)
    return cfg


def test_pull_several_names_pulls_each_in_order_without_a_picker(mocker, tmp_path):
    _wire_named(mocker, tmp_path)
    picker = mocker.patch("jailbee.tui.pick_containers_multi")
    do_pull = mocker.patch("jailbee.cli._do_single_pull")

    result = CliRunner().invoke(app, ["git", "pull", "feat-a", "feat-b"])

    assert result.exit_code == 0, result.output
    assert [c.args[2] for c in do_pull.call_args_list] == ["feat-a", "feat-b"]
    picker.assert_not_called()


def test_pull_several_names_stops_at_the_first_failure(mocker, tmp_path):
    from jailbee.sync import SyncError

    _wire_named(mocker, tmp_path)
    do_pull = mocker.patch(
        "jailbee.cli._do_single_pull", side_effect=[SyncError("boom on a"), None]
    )

    result = CliRunner().invoke(app, ["git", "pull", "feat-a", "feat-b"])

    assert result.exit_code == 1
    assert [c.args[2] for c in do_pull.call_args_list] == ["feat-a"]
    combined = result.stdout + (result.stderr or "")
    assert "boom on a" in combined and "feat-b" in combined
    assert "not attempted" in combined.lower()


def test_pull_several_names_never_show_the_auto_target_plan(mocker, tmp_path):
    _wire_named(mocker, tmp_path)
    plan = mocker.patch("jailbee.cli._confirm_plan_if_buildable")
    mocker.patch("jailbee.cli._do_single_pull")

    result = CliRunner().invoke(app, ["git", "pull", "feat-a", "feat-b"])

    assert result.exit_code == 0, result.output
    plan.assert_not_called()


def test_pull_a_repeated_name_is_pulled_once(mocker, tmp_path):
    _wire_named(mocker, tmp_path)
    do_pull = mocker.patch("jailbee.cli._do_single_pull")

    result = CliRunner().invoke(app, ["git", "pull", "feat-a", "feat-b", "feat-a"])

    assert result.exit_code == 0, result.output
    assert [c.args[2] for c in do_pull.call_args_list] == ["feat-a", "feat-b"]


def test_pull_an_unknown_name_in_the_list_pulls_nothing(mocker, tmp_path):
    _wire_named(mocker, tmp_path, unknown="nope")
    do_pull = mocker.patch("jailbee.cli._do_single_pull")

    result = CliRunner().invoke(app, ["git", "pull", "feat-a", "nope"])

    assert result.exit_code == 1
    do_pull.assert_not_called()


# -- the batch question ------------------------------------------------------


def _pull_two(mocker, tmp_path):
    _wire(
        mocker,
        tmp_path,
        containers=[_info("myrepo-feat-a"), _info("myrepo-feat-b")],
        picked=["myrepo-feat-a", "myrepo-feat-b"],
    )
    return mocker.patch("jailbee.cli._do_single_pull")


def test_pull_from_several_picked_containers_is_not_asked(mocker, tmp_path):
    # Ticking them in the picker is the decision; only the dashboard asks.
    do_pull = _pull_two(mocker, tmp_path)
    ask = mocker.patch("jailbee.cli.default_confirm", return_value=False)

    result = CliRunner().invoke(app, ["git", "pull"])

    assert result.exit_code == 0, result.output
    ask.assert_not_called()
    assert do_pull.call_count == 2


def test_pull_of_one_picked_container_is_not_asked(mocker, tmp_path):
    _wire(
        mocker,
        tmp_path,
        containers=[_info("myrepo-feat-a"), _info("myrepo-feat-b")],
        picked=["myrepo-feat-a"],
    )
    mocker.patch("jailbee.cli._do_single_pull")
    ask = mocker.patch("jailbee.cli.default_confirm", return_value=False)

    result = CliRunner().invoke(app, ["git", "pull", "--no-confirm"])
    ask.assert_not_called()
    assert result.exit_code == 0, result.output


def test_pull_progress_stops_after_failure(mocker, tmp_path):
    import sys
    from contextlib import contextmanager
    from types import ModuleType

    from jailbee.sync import SyncError

    events = []
    module = ModuleType("jailbee.dashboard.member_progress")

    @contextmanager
    def member_output(name):
        events.append((name, "start"))
        try:
            yield
        except BaseException:
            events.append((name, "failure"))
            raise
        else:
            events.append((name, "success"))

    module.member_output = member_output
    mocker.patch.dict(sys.modules, {module.__name__: module})
    _wire(
        mocker,
        tmp_path,
        containers=[_info("myrepo-a"), _info("myrepo-b"), _info("myrepo-c")],
        picked=["myrepo-a", "myrepo-b", "myrepo-c"],
    )
    mocker.patch("jailbee.cli._do_single_pull", side_effect=[None, SyncError("failed")])

    result = CliRunner().invoke(app, ["git", "pull"])

    assert result.exit_code == 1
    assert events == [
        ("myrepo-a", "start"),
        ("myrepo-a", "success"),
        ("myrepo-b", "start"),
        ("myrepo-b", "failure"),
    ]
