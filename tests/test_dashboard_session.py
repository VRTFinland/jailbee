"""DashboardSession without any frontend: the Terminal seam and the view."""

from __future__ import annotations

import dataclasses
import json

import pytest

from jailbee import memory_limit
from jailbee.dashboard import columns as dcolumns
from jailbee.dashboard import model as dmodel
from jailbee.dashboard.overlays import Picker, PickerEntry, TextPrompt, validate_answer
from jailbee.dashboard.system import SystemStatus
from jailbee.dashboard.tui import menu_state as tmenu
from jailbee.dashboard.tui import session as tsession
from jailbee.dashboard.tui.menu_state import MenuState
from jailbee.sysstat import MemoryStatus
from tests.dashboard_fixtures import ci, wide_group
from tests.dashboard_pilot import SyncJobs, bare_session, make_app


@pytest.mark.parametrize(
    "open_overlay",
    [
        pytest.param(lambda s: tsession.OutboxState("Outbox", ()), id="outbox"),
        pytest.param(lambda s: "help", id="help"),
        pytest.param(lambda s: s.open_settings_overlay(), id="settings"),
        pytest.param(lambda s: tsession.CommandState(), id="command"),
        pytest.param(lambda s: TextPrompt("example", "Prompt", "Answer"), id="prompt"),
        pytest.param(lambda s: Picker("example", "Picker", ()), id="picker"),
        pytest.param(lambda s: tsession.EgressState("alpha", None, ()), id="egress"),
        pytest.param(lambda s: tsession.da.AccountsState((), prefix="alpha"), id="accounts"),
        pytest.param(lambda s: MenuState("alpha-x", []), id="container-menu"),
        pytest.param(lambda s: tmenu.RepoMenuState("alpha", []), id="repo-menu"),
        pytest.param(lambda s: tmenu.GlobalMenuState([]), id="global-menu"),
    ],
)
def test_notifications_can_open_over_each_overlay_and_escape_back(mocker, tmp_path, open_overlay):
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    parent = session.overlay = open_overlay(session)

    session.overlay_global_key("queue")
    assert isinstance(session.view().overlay, Picker)
    assert session.view().overlay.title == "Notifications"

    session.queue_changed()
    session.overlay_global_key("queue")  # reopening never makes the queue its own parent
    session.overlay_cancel()
    assert tsession.overlay_key(session.view().overlay) == tsession.overlay_key(parent)


def test_attention_notifications_toast_once_and_not_in_queue(mocker):
    from datetime import UTC, datetime

    from jailbee.state_service.protocol import UserNotification

    session, _ = bare_session(mocker, [])
    shown = []
    session.toast = shown.append
    session.client.publish_notifications({})
    session.tick()

    def notice(key, kind):
        return UserNotification(key, kind, "alpha-one", None, key, None, datetime.now(UTC))

    entries = [
        notice(k, k)
        for k in ("questions", "waiting", "action_failed", "action_succeeded", "agent", "child")
    ]
    session.client.publish_notifications({n.key: n for n in entries})
    session.tick()
    assert shown == ["questions", "waiting", "action_failed", "agent"]
    session.tick()
    assert len(shown) == 4
    session.overlay = session.queue_picker()
    hidden = notice("hidden", "agent")
    session.client.publish_notifications({hidden.key: hidden})
    session.tick()
    session.overlay = None
    session.tick()
    assert len(shown) == 4


def test_attention_toast_shortens_identity_without_rewriting_paths_or_aliases(mocker):
    from datetime import UTC, datetime

    from jailbee.state_service.protocol import UserNotification

    one = dataclasses.replace(ci("alpha-one", "alpha"), alias="alpha-two")
    two = ci("alpha-two", "alpha")
    session, _ = bare_session(mocker, [dmodel.RepoGroup("alpha", "/repo", None, [one, two])])
    shown = []
    session.toast = shown.append
    session.client.publish_notifications({})
    session.tick()
    title = "alpha-one needs attention; alpha-two is ready; /tmp/alpha-one/log; alpha-one-long"
    notice = UserNotification("q", "questions", "alpha-one", "s", title, None, datetime.now(UTC))
    session.client.publish_notifications({notice.key: notice})
    session.tick()
    assert shown == [
        "alpha-two (one) needs attention; two is ready; /tmp/alpha-one/log; alpha-one-long"
    ]
    session.set_notice(title)
    assert session.view().notice == shown[0]


def test_attention_toast_qualifies_colliding_names(mocker):
    from datetime import UTC, datetime

    from jailbee.state_service.protocol import UserNotification

    groups = [
        dmodel.RepoGroup(repo, f"/{repo}", None, [ci(f"{repo}-main", repo)])
        for repo in ("alpha", "beta")
    ]
    session, _ = bare_session(mocker, groups)
    shown = []
    session.toast = shown.append
    session.client.publish_notifications({})
    session.tick()
    notice = UserNotification(
        "q", "questions", "alpha-main", None, "alpha-main and beta-main", None, datetime.now(UTC)
    )
    session.client.publish_notifications({notice.key: notice})
    session.tick()
    assert shown == ["alpha/main and beta/main"]


def test_notice_preserves_quoted_commands(mocker):
    one = dataclasses.replace(ci("alpha-one", "alpha"), alias="work")
    session, _ = bare_session(mocker, [dmodel.RepoGroup("alpha", "/repo", None, [one])])
    session.set_notice("'jailbee destroy alpha-one' failed for alpha-one")
    assert session.view().notice == "'jailbee destroy alpha-one' failed for work (one)"


def test_queue_display_preserves_command_paths_and_raw_output(mocker):
    from jailbee.dashboard.notifications import QueueEntry

    session, _ = bare_session(
        mocker, [dmodel.RepoGroup("alpha", "/repo", None, [ci("alpha-one", "alpha")])]
    )
    session.queue.sync_shared(
        [
            QueueEntry(
                7,
                "exec alpha-one /tmp/alpha-one/log",
                "alpha-one",
                output="alpha-one /tmp/alpha-one/log",
            )
        ]
    )
    label = session.queue_picker().entries[0].label
    assert "one: exec one /tmp/alpha-one/log" in label
    assert label.endswith("alpha-one /tmp/alpha-one/log")
    detail = session.queue_entry_picker(7)
    assert detail.title == "exec one /tmp/alpha-one/log"
    assert detail.detail[-1] == "alpha-one /tmp/alpha-one/log"


def test_keys_move_and_open_a_menu_without_any_terminal(mocker, tmp_path):
    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-one", "alpha")])
    session, _ = bare_session(mocker, [group])
    assert session.selected == dmodel.Row("repo", "alpha")
    session.handle_key("down")
    session.tick()
    assert session.selected == dmodel.Row("container", "alpha-one")
    session.handle_key("enter")
    assert isinstance(session.overlay, MenuState)


def test_quit_is_returned_not_raised(mocker, tmp_path):
    session, _ = bare_session(mocker, [])
    assert session.handle_key("quit") == "quit"
    assert session.handle_key("interrupt") == "quit"


def test_the_view_carries_the_render_arguments_and_whole_seconds(mocker, tmp_path):
    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-one", "alpha")])
    session, _ = bare_session(mocker, [group])
    view = session.view()
    assert view.groups == [group] and view.now.microsecond == 0
    assert session.view() == session.view()


def test_a_dispatch_goes_through_the_terminal_hand_off(mocker, tmp_path):
    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-one", "alpha")])
    child = mocker.patch.object(tsession.subprocess, "run")
    child.return_value.returncode = 0
    mocker.patch("jailbee.dashboard.dispatch._wait_for_return")
    session, terminal = bare_session(mocker, [group])
    session.handle_key("down")
    session.tick()
    assert session.open_menu_for_letter("t")  # tmux: a foreground dispatch
    session.menu_chosen("tmux", None, 0)
    assert len(terminal.handed) == 1
    child.assert_called_once()


@pytest.mark.parametrize("state", ["Running", "Stopped"])
def test_table_letters_match_root_menu(mocker, tmp_path, state):
    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-one", "alpha", state=state)])
    session, _ = bare_session(mocker, [group])
    session.handle_key("down")
    session.handle_key("enter")
    root = session.overlay
    assert isinstance(root, MenuState)
    nodes = tmenu.menu_nodes(root)
    for char in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ":
        node = next((node for node in nodes if node.key == char), None)
        session.close_overlay()
        opened = session.open_menu_for_letter(char)
        assert opened == (node is not None and not node.reason), char
        if opened:
            menu = session.overlay
            assert isinstance(menu, MenuState)
            if node.children:
                assert menu.start_group == node.label
                assert menu.start_index == 0
            else:
                assert menu.start_group is None
                assert tmenu.menu_nodes(menu)[menu.start_index] == node
            assert menu.direct


def test_table_i_opens_agent_submenu_without_dispatch(mocker, tmp_path):
    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-one", "alpha")])
    session, terminal = bare_session(mocker, [group])
    run = mocker.spy(session, "run_dashboard_command")
    session.handle_key("down")
    assert session.open_menu_for_letter("i")
    assert isinstance(session.overlay, MenuState)
    assert session.overlay.start_group == "Agent →"
    run.assert_not_called()
    assert not terminal.handed


def test_table_accelerator_does_not_open_a_disabled_leaf(mocker, tmp_path):
    from jailbee.config.models_remote import RemoteSSHConfig

    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-one", "alpha")])
    session, _ = bare_session(mocker, [group])
    session.transport = "ssh"
    session.ssh_policy = RemoteSSHConfig(commands={"mode": "disabled"})
    session.handle_key("down")
    assert not session.open_menu_for_letter("f")
    assert session.overlay is None


def test_the_offset_clamp_uses_the_tables_own_width(mocker, tmp_path):
    clamp = mocker.spy(tsession, "clamp_column_offset")
    session, terminal = bare_session(mocker, [wide_group(tmp_path)])
    terminal.table_width = 40
    session.scroll_columns(1)
    assert clamp.call_args.kwargs["available"] == 40


def test_the_session_module_imports_without_textual():
    import subprocess
    import sys

    code = "import sys, jailbee.dashboard.tui.session; sys.exit('textual' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


def _optimized(session):  # type: ignore[no-untyped-def]
    return dcolumns.optimize_column_widths(
        session.groups, now=tsession._now(), enabled=session.enabled, folded=session.folded
    )


def test_column_widths_are_optimized_at_startup(mocker, tmp_path):
    session, _ = bare_session(mocker, [wide_group(tmp_path)])
    assert session.column_widths is not None
    assert session.column_widths == _optimized(session)


def test_the_first_new_snapshot_reoptimizes_once(mocker, tmp_path):
    session, _ = bare_session(mocker, [wide_group(tmp_path)])
    client = session.client
    longer = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-" + "x" * 40, "alpha")])
    client.groups = [longer]
    client.seq = 2
    session.tick()
    assert session.column_widths == _optimized(session)
    first = session.column_widths
    client.groups = [dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("a", "alpha")])]
    client.seq = 3
    session.tick()
    assert session.column_widths == first


def test_a_manual_optimize_cancels_the_pending_reoptimize(mocker, tmp_path):
    session, _ = bare_session(mocker, [wide_group(tmp_path)])
    session.handle_key("optimize")
    manual = session.column_widths
    client = session.client
    client.groups = [dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("a" * 50, "alpha")])]
    client.seq = 2
    session.tick()
    assert session.column_widths == manual


def test_the_app_starts_with_optimized_widths(mocker, tmp_path):
    app = make_app(mocker, [wide_group(tmp_path)], auto_optimize=True)
    assert app.session.column_widths == _optimized(app.session)


def _memory_session(mocker, tmp_path, usage=None):
    info = ci("alpha-one", "alpha")
    info.memory_limit, info.memory_override, info.memory_usage = "24GiB", True, usage
    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [info], memory_default="16GiB")
    session, _ = bare_session(mocker, [group])
    session.incus.config_show.return_value = "profiles: [base]"
    session.incus.profile_show.return_value = "config: {limits.memory: 16GiB}"
    return session, mocker.patch.object(session, "run_quiet_cli", return_value=True)


@pytest.mark.parametrize("host_total", [None, 20 * 1024**3])
def test_memory_picker_shared_rows(mocker, tmp_path, host_total):
    session, _ = _memory_session(mocker, tmp_path)
    session.system = (
        None
        if host_total is None
        else SystemStatus(
            memory=MemoryStatus(total=host_total, available=0, cache=0), pools=(), root=None
        )
    )
    session.selected = dmodel.Row("container", "alpha-one")
    session.handle_key("enter")
    session.menu_chosen("mem", None, 0)
    picker = session.overlay
    assert isinstance(picker, Picker) and picker.purpose == "container-memory"
    options = memory_limit.size_options(
        current="24GiB", override=True, default="16GiB", host_total=host_total
    )
    assert [(e.label, e.value) for e in picker.entries] == [
        (o.label + (" *" if o.current else ""), o.value) for o in options
    ]


@pytest.mark.parametrize("size", ["8GiB", "default"])
def test_memory_selection(mocker, tmp_path, size):
    session, quiet = _memory_session(mocker, tmp_path)
    assert (
        session.submit_picker(session.open_memory_picker("alpha-one"), PickerEntry(size, size))
        is None
    )
    assert quiet.call_args.args[1] == ["mem", "--", "alpha-one", size]


def test_memory_other(mocker, tmp_path):
    session, quiet = _memory_session(mocker, tmp_path)
    prompt = session.submit_picker(
        session.open_memory_picker("alpha-one"), PickerEntry("Other", memory_limit.OTHER_VALUE)
    )
    assert isinstance(prompt, TextPrompt) and prompt.purpose == "container-memory-other"
    assert validate_answer(prompt, "garbage") == memory_limit.validate_size("garbage")
    assert validate_answer(prompt, "12GiB") is None
    session.submit_prompt(prompt, " 12GiB ")
    assert quiet.call_args.args[1] == ["mem", "--", "alpha-one", "12GiB"]


@pytest.mark.parametrize("size", ["8GiB", "default"])
@pytest.mark.parametrize("answer", ["yes", "no"])
def test_memory_below_usage(mocker, tmp_path, size, answer):
    session, quiet = _memory_session(mocker, tmp_path, 20 * 1024**3)
    confirm = session.submit_picker(
        session.open_memory_picker("alpha-one"), PickerEntry(size, size)
    )
    assert isinstance(confirm, Picker) and confirm.purpose == "container-memory-confirm"
    quiet.assert_not_called()
    session.submit_picker(confirm, PickerEntry(answer, answer))
    if answer == "yes":
        assert quiet.call_args.args[1] == [
            "mem",
            "--confirmed-target",
            "16GiB" if size == "default" else size,
            "--force",
            "--",
            "alpha-one",
            size,
        ]
    else:
        quiet.assert_not_called()
        assert session.notice == "Cancelled"


def test_memory_default_uses_actual_profile_and_rechecks_vanished_target(mocker, tmp_path):
    session, quiet = _memory_session(mocker, tmp_path, 12 * 1024**3)
    session.groups[0].memory_default = "32GiB"
    session.incus.profile_show.return_value = "config: {limits.memory: 8GiB}"
    picker = session.open_memory_picker("alpha-one")
    confirm = session.submit_picker(picker, PickerEntry("Default", "default"))
    assert isinstance(confirm, Picker)
    assert "8GiB" in confirm.title
    session.groups[0].containers.clear()
    session.submit_picker(confirm, PickerEntry("Yes", "yes"))
    quiet.assert_not_called()


def test_memory_invalid_submit_and_escape_never_dispatch(mocker, tmp_path):
    session, quiet = _memory_session(mocker, tmp_path)
    prompt = session.submit_picker(
        session.open_memory_picker("alpha-one"), PickerEntry("Other", "other")
    )
    session.submit_prompt(prompt, "invalid")
    assert "positive Incus memory size" in session.notice
    session.overlay = prompt
    session.overlay_cancel()
    assert session.overlay is None
    quiet.assert_not_called()


def test_memory_ssh_denial_never_opens_picker(mocker, tmp_path):
    from jailbee.config.models_remote import RemoteCommandPolicy, RemoteSSHConfig

    session, quiet = _memory_session(mocker, tmp_path)
    session.transport = "ssh"
    session.ssh_policy = RemoteSSHConfig(
        commands=RemoteCommandPolicy(mode="allowlist", allow=["shell"])
    )
    assert session.open_memory_picker("alpha-one") is None
    quiet.assert_not_called()


def test_memory_confirmation_cannot_force_different_inherited_target(mocker, tmp_path):
    session, quiet = _memory_session(mocker, tmp_path, 20 * 1024**3)
    confirm = session.change_memory("alpha-one", "default")
    assert isinstance(confirm, Picker)
    session.incus.profile_show.return_value = "config: {limits.memory: 8GiB}"
    session.submit_picker(confirm, PickerEntry("Yes", "yes"))
    quiet.assert_not_called()
    assert "changed" in session.notice


def test_memory_default_refuses_uncapped_target(mocker, tmp_path):
    session, quiet = _memory_session(mocker, tmp_path)
    session.incus.profile_show.return_value = "config: {}"
    assert session.change_memory("alpha-one", "default") is None
    quiet.assert_not_called()
    assert "apply" in session.notice


# --- The Outbox box -----------------------------------------------------------


class _HeldJobs:
    """A job runner whose jobs finish only when the test says so."""

    def __init__(self) -> None:
        self.started: list[tuple[str, list[str], object]] = []
        self.calls: list[object] = []

    def start(self, key, label, argv, cwd, on_done, *, capture_stdout=False, on_progress=None):  # type: ignore[no-untyped-def]  # test double
        assert capture_stdout
        self.started.append((key, list(argv), on_done))

    def call(self, key, label, fn, on_done):  # type: ignore[no-untyped-def]  # test double
        """A listing: run now, delivered by the next `poll` (only calls are delivered)."""
        value = fn()
        if label.startswith("Checking"):
            from tests.test_dashboard_outbox_flow import _plan

            value = tsession.da.CliResult(True, "", _plan())
        self.calls.append(lambda: on_done(value))

    def poll(self) -> None:
        calls, self.calls = self.calls, []
        for deliver in calls:
            deliver()

    def busy(self, key: str) -> bool:
        return False

    def running(self) -> dict[str, str]:
        return {}


def _outbox_group(tmp_path):  # type: ignore[no-untyped-def]
    from tests.dashboard_fixtures import cfg_group

    return cfg_group(tmp_path, (ci("alpha-x", "alpha"),))


def _outbox_json(**container: object) -> str:
    from tests.test_dashboard_outbox import _action, _container, _listing, _proposal

    return _listing(_container(_proposal(actions=[_action(0)]), **container))


def _quiet(mocker, stdout: str | None = None, ok: bool = True):  # type: ignore[no-untyped-def]
    return mocker.patch.object(
        tsession.da,
        "run_cli_quiet",
        return_value=tsession.da.CliResult(
            ok, "done" if ok else "exit 2", stdout or _outbox_json()
        ),
    )


def _open_box(session) -> None:  # type: ignore[no-untyped-def]
    session.handle_key("down")
    session.tick()
    session.handle_key("enter")
    assert isinstance(session.overlay, MenuState)
    session.menu_chosen("outbox browse", None, 0)
    _settle(session)


def _settle(session) -> None:  # type: ignore[no-untyped-def]
    """Tick until the box's background listing has arrived."""
    import time

    deadline = time.monotonic() + 5
    while isinstance(session.overlay, tsession.OutboxState) and session.overlay.busy:
        assert time.monotonic() < deadline, "the outbox listing never arrived"
        time.sleep(0.005)
        session.tick()


_PLAN = (
    '{"schema": 1, "proposal": "pr/a.json", "revision": "r1", "actions": [{"index": 0, '
    '"kind": "comment", "target": "o/r#42", "will": "publish"}], "warnings": [], "notes": [], '
    '"login": "me", "total": 1, "foreign": false, "draftable": false, "refusals": []}'
)


def test_outbox_menu_opens_box(mocker, tmp_path):
    group = _outbox_group(tmp_path)
    quiet = _quiet(mocker)
    session, _ = bare_session(mocker, [group])

    _open_box(session)

    assert isinstance(session.overlay, tsession.OutboxState)
    assert session.overlay.scope_name == "alpha-x"
    quiet.assert_called_once_with(
        ["outbox", "ls", "alpha-x", "-o", "json", "--config", str(group.config_path)],
        cwd=tmp_path,
    )


def test_outbox_box_opens_before_its_listing_arrives(mocker, tmp_path):
    quiet = _quiet(mocker)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    session.jobs = _HeldJobs()  # type: ignore[assignment]  # test double
    session.handle_key("down")
    session.tick()
    session.handle_key("enter")
    session.menu_chosen("outbox browse", None, 0)

    state = session.overlay
    assert isinstance(state, tsession.OutboxState)
    assert state.busy == "reading the outbox…" and state.containers == ()
    assert len(session.jobs.calls) == 1 and quiet.call_count == 1

    session.tick()  # delivers the listing
    state = session.overlay
    assert isinstance(state, tsession.OutboxState)
    assert state.busy is None and state.containers


def test_open_outbox_unavailable_shows_box_error(mocker, tmp_path):
    from jailbee.dashboard import outbox as dob

    _quiet(mocker, _outbox_json(available=False, error="container is stopped"), ok=False)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])

    _open_box(session)

    state = session.overlay
    assert isinstance(state, tsession.OutboxState)
    header = dob.visible_rows(state, 100)[0]
    assert header.role == "header" and "container is stopped" in header.text.plain
    assert state.abilities.delete is False
    assert state.abilities.publish is False


def test_open_outbox_route_error_is_a_notice(mocker, tmp_path):
    from jailbee.config.models_remote import RemoteSSHConfig

    quiet = _quiet(mocker)
    policy = RemoteSSHConfig.model_validate({"commands": {"mode": "allowlist", "allow": ["shell"]}})
    session, _ = bare_session(
        mocker, [_outbox_group(tmp_path)], transport="ssh", remote=True, ssh_policy=policy
    )

    assert session.open_outbox("alpha-x") is None

    assert session.notice is not None and session.notice.startswith("could not list the outbox")
    quiet.assert_not_called()


def test_outbox_runner_checks_policy_before_spawn(mocker, tmp_path):
    from jailbee.config.models_remote import RemoteSSHConfig
    from jailbee.dashboard.tui.outbox_wiring import SessionOutboxRunner

    run = mocker.patch.object(
        tsession.da.subprocess,
        "run",
        return_value=mocker.Mock(returncode=0, stdout=_outbox_json(), stderr=""),
    )
    policy = RemoteSSHConfig.model_validate(
        {"commands": {"mode": "allowlist", "allow": ["outbox browse", "outbox ls"]}}
    )
    session, _ = bare_session(
        mocker, [_outbox_group(tmp_path)], transport="ssh", remote=True, ssh_policy=policy
    )
    session.jobs = _HeldJobs()  # type: ignore[assignment]  # test double

    _open_box(session)
    assert isinstance(session.overlay, tsession.OutboxState)
    assert session.overlay.abilities.delete is False
    assert run.call_count == 1  # the listing

    runner = SessionOutboxRunner(session, "alpha-x")
    drop = ["outbox", "drop", "alpha-x", "pr/a.json", "--yes", "--revision", "r1"]
    result = runner.run_quiet(drop)
    assert not result.ok
    with pytest.raises(ValueError):
        runner.start("k", "label", drop, lambda _result: None)
    assert run.call_count == 1  # neither reached a child
    assert session.jobs.started == []


def test_outbox_publish_over_ssh_uses_questions_without_yes(mocker, tmp_path):
    from jailbee.config.models_remote import RemoteSSHConfig

    _quiet(mocker)
    session, terminal = bare_session(
        mocker,
        [_outbox_group(tmp_path)],
        transport="ssh",
        remote=True,
        ssh_policy=RemoteSSHConfig(),
    )
    pending = mocker.patch.object(terminal, "run_actions")
    _open_box(session)
    session.outbox_intent("publish", ("alpha-x", "pr/a.json", None, None))
    runs = pending.call_args.args[0]
    assert runs[0].argv[:6] == ["outbox", "apply", "alpha-x", "pr/a.json", "--revision", "r1"]
    assert "-y" not in runs[0].argv
    assert terminal.handed == []


def test_outbox_pre_spawn_refusal_stays_in_notification_queue(mocker, tmp_path):
    from jailbee.dashboard.tui.outbox_wiring import SessionOutboxRunner

    _quiet(mocker)
    session, terminal = bare_session(mocker, [_outbox_group(tmp_path)])
    pending = mocker.patch.object(terminal, "run_actions")
    completed = []
    SessionOutboxRunner(session, "gone").publish(["pr", "push", "gone"], completed.append)
    (entry,) = session.queue
    assert entry.state == "failed" and "gone" in entry.output
    assert completed[0].returncode != 0
    pending.assert_not_called()


def approve_outbox_plan(session, jobs) -> None:
    assert not jobs.started
    assert len(jobs.calls) == 1
    jobs.poll()
    assert session.outbox.state.question.title == "Publish pr/a.json?"
    session.outbox_intent("answer", None, "publish")


def test_late_job_result_after_close_is_a_notice(mocker, tmp_path):
    from jailbee.dashboard.runner import ActionOutcome, RunResult

    _quiet(mocker)
    session, terminal = bare_session(mocker, [_outbox_group(tmp_path)])
    pending = mocker.patch.object(terminal, "run_actions")
    jobs = _HeldJobs()
    session.jobs = jobs
    _open_box(session)
    session.outbox_intent("publish", ("alpha-x", "pr/a.json", None, None))
    approve_outbox_plan(session, jobs)
    session.overlay_cancel()
    menu = session.overlay
    pending.call_args.args[1](ActionOutcome([RunResult(status=0)], "Published 1 action\n"))
    jobs.poll()
    assert session.overlay is menu
    assert session.notice == "published"
    (entry,) = session.queue
    assert entry.state == "done" and "Published 1 action" in entry.output


def test_late_job_result_does_not_overwrite_a_reopened_box(mocker, tmp_path):
    from jailbee.dashboard.runner import ActionOutcome, RunResult

    _quiet(mocker)
    session, terminal = bare_session(mocker, [_outbox_group(tmp_path)])
    pending = mocker.patch.object(terminal, "run_actions")
    jobs = _HeldJobs()
    session.jobs = jobs
    _open_box(session)
    session.outbox_intent("publish", ("alpha-x", "pr/a.json", None, None))
    approve_outbox_plan(session, jobs)
    session.overlay_cancel()
    session.menu_chosen("outbox browse", None, 0)
    reopened = session.overlay
    pending.call_args.args[1](ActionOutcome([RunResult(status=0)], "Published 1 action\n"))
    jobs.poll()
    assert isinstance(session.overlay, tsession.OutboxState)
    assert session.overlay.question is None
    assert reopened.question is None
    assert terminal.handed == []


def test_reopening_outbox_cannot_start_a_concurrent_delete(mocker, tmp_path):
    quiet = _quiet(mocker)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    jobs = _HeldJobs()
    session.jobs = jobs  # type: ignore[assignment]  # test double
    _open_box(session)
    key = ("alpha-x", "pr/a.json", None, None)
    session.outbox_intent("delete", key)
    session.outbox_intent("answer", None, "yes")
    controller = session.outbox
    session.overlay_cancel()
    session.menu_chosen("outbox browse", None, 0)
    assert session.overlay.busy == "Deleting 1/1… · Esc leaves; deletion continues"
    session.outbox_intent("delete", key)
    assert session.overlay.question is None
    while jobs.calls:
        jobs.poll()
    assert session.outbox is controller
    assert sum(c.args[0][:2] == ["outbox", "drop"] for c in quiet.call_args_list) == 1
    assert session.overlay.status == ("Deleted 1 from the outbox.",)


def test_outbox_mutation_refreshes_client(mocker, tmp_path):
    quiet = _quiet(mocker)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    _open_box(session)
    session.client.events.clear()
    key = ("alpha-x", "pr/a.json", None, None)

    session.outbox_intent("delete", key)
    state = session.overlay
    assert isinstance(state, tsession.OutboxState) and state.question is not None
    assert session.client.events == []
    session.outbox_intent("answer", None, "yes")
    _settle(session)

    assert any(c.args[0][:2] == ["outbox", "drop"] for c in quiet.call_args_list)
    assert ("refresh",) in session.client.events


def test_tick_never_reloads_an_open_question(mocker, tmp_path):
    quiet = _quiet(mocker)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    _open_box(session)
    session.outbox_intent("delete", ("alpha-x", "pr/a.json", None, None))
    calls = quiet.call_count

    session.tick()
    session.tick()

    state = session.overlay
    assert isinstance(state, tsession.OutboxState) and state.question is not None
    assert quiet.call_count == calls


def test_outbox_cancel_without_question_goes_back_to_the_menu(mocker, tmp_path):
    _quiet(mocker)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    _open_box(session)

    session.outbox_intent("cancel", None)

    assert isinstance(session.overlay, MenuState)


def test_old_outbox_pickers_are_gone():
    from pathlib import Path

    from jailbee.dashboard import outbox as dob

    source = Path(tsession.__file__).read_text()
    for purpose in ("container-outbox", "container-outbox-proposal", "container-outbox-confirm"):
        assert f'"{purpose}"' not in source
    assert "submit_outbox_picker" not in source
    for name in (
        "outbox_picker",
        "proposal_picker",
        "outbox_delete_confirm_picker",
        "ProposalRow",
        "OutboxListing",
        "legacy_parse_outbox_listing",
        "legacy_outbox_ls_argv",
        "legacy_outbox_apply_argv",
        "legacy_outbox_drop_argv",
        "outbox_browse_argv",
        "outbox_show_argv",
    ):
        assert not hasattr(dob, name), name


def _orchestration_session(
    mocker,
    tmp_path,
    *,
    grant=False,
    profiles=("bugfixer",),
    ops=("spawn",),
    mounts=(),
    kinds=(),
    egress=(),
    loose=False,
    publish=None,
):
    from jailbee.orchestration.view import GrantView

    info = ci("alpha-one", "alpha")
    if grant:
        info = dataclasses.replace(
            info,
            configured_mounts=tuple(kinds),
            grant=GrantView(
                limit=2,
                operations=ops,
                mounts=mounts,
                loose=loose,
                egress=egress,
                **(publish or {}),
            ),
        )
    group = dmodel.RepoGroup(
        "alpha", str(tmp_path), None, [info], orchestration_profiles=tuple(profiles)
    )
    session, _ = bare_session(mocker, [group])
    return session, _grant_cli(mocker, session)


def _grant_cli(mocker, session):  # type: ignore[no-untyped-def]
    """Mock the grant command; it finishes at once with the mock's return_value (True: ok)."""
    quiet = mocker.patch.object(session, "run_grant_cli", return_value=True)

    def run(repo, argv, target, done):  # type: ignore[no-untyped-def]
        done(bool(quiet.return_value))

    quiet.side_effect = run
    return quiet


def test_project_grants_show_in_orchestration_menu(mocker, tmp_path):
    session, _ = _orchestration_session(
        mocker,
        tmp_path,
        grant=True,
        publish={"publish_projects": (("org/3", ("set", "remove")),)},
    )
    menu = session.open_orchestration("alpha-one")
    row = next(e for e in menu.entries if e.value == "publish-projects")
    assert "org/3" in row.label
    assert "set" in row.label and "remove" in row.label
    picker = session.submit_picker(menu, row)
    assert any("org/3" in e.label for e in picker.entries)
    assert any("Add board" in e.label for e in picker.entries)


def test_project_board_add_toggle_and_remove(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    menu = session.open_orchestration("alpha-one")
    boards = session.submit_picker(
        menu, next(e for e in menu.entries if e.value == "publish-projects")
    )
    prompt = session.submit_picker(boards, next(e for e in boards.entries if e.value == "add"))
    boards = session.submit_prompt(prompt, "org/3")
    assert quiet.call_args.args[1] == [
        "orchestrate",
        "grant",
        "--publish-project",
        "org/3=set",
        "--",
        "alpha-one",
    ]
    board = session.submit_picker(boards, next(e for e in boards.entries if e.value == "org/3"))
    add = next(e for e in board.entries if e.value == "add")
    assert "on (via set)" in add.label
    session.submit_picker(board, add)
    assert "turn set off first" in session.notice
    board = session.submit_picker(board, next(e for e in board.entries if e.value == "remove"))
    assert quiet.call_args.args[1] == [
        "orchestrate",
        "grant",
        "--publish-project",
        "org/3=remove,set",
        "--",
        "alpha-one",
    ]
    boards = session.submit_picker(board, next(e for e in board.entries if e.value == "delete"))
    assert quiet.call_args.args[1] == [
        "orchestrate",
        "grant",
        "--publish-project",
        "org/3=none",
        "--",
        "alpha-one",
    ]
    assert not any(e.value == "org/3" for e in boards.entries)


@pytest.mark.parametrize("existing,expected", [(False, "Org/3"), (True, "")])
def test_project_add_prefills_only_ungranted_default(mocker, tmp_path, existing, expected):
    projects = (("org/3", ("set",)),) if existing else ()
    session, _ = _orchestration_session(
        mocker, tmp_path, grant=True, publish={"publish_projects": projects}
    )
    session.groups[0].default_project = "Org/3"
    menu = session.open_orchestration("alpha-one")
    boards = session.submit_picker(
        menu, next(e for e in menu.entries if e.value == "publish-projects")
    )
    prompt = session.submit_picker(boards, next(e for e in boards.entries if e.value == "add"))
    assert prompt.initial == expected


@pytest.mark.parametrize("answer", ["org/0", "org/not-a-number", "ORG/3"])
def test_project_add_refuses_invalid_or_duplicate_board(mocker, tmp_path, answer):
    session, quiet = _orchestration_session(
        mocker, tmp_path, grant=True, publish={"publish_projects": (("org/3", ("set",)),)}
    )
    menu = session.open_orchestration("alpha-one")
    boards = session.submit_picker(
        menu, next(e for e in menu.entries if e.value == "publish-projects")
    )
    prompt = session.submit_picker(boards, next(e for e in boards.entries if e.value == "add"))
    session.submit_prompt(prompt, answer)
    quiet.assert_not_called()
    assert "valid owner/number" in session.notice or "already granted" in session.notice


def test_project_rights_remote_can_narrow_but_not_widen_or_raise_rate(mocker, tmp_path):
    from jailbee.config.models_remote import RemoteSSHConfig

    session = _ssh_orchestration_session(
        mocker,
        tmp_path,
        level="ssh",
        grant_kw={"publish_projects": (("org/3", ("set",)),)},
    )
    session.ssh_policy = RemoteSSHConfig.model_validate(
        {"commands": {"mode": "allowlist", "allow": ["orchestrate grant"]}}
    )
    quiet = _grant_cli(mocker, session)
    menu = session.open_orchestration("alpha-one")
    boards = session.submit_picker(
        menu, next(e for e in menu.entries if e.value == "publish-projects")
    )
    assert not any(e.value == "add" for e in boards.entries)
    board = session.submit_picker(boards, boards.entries[0])
    assert [e.value for e in board.entries] == ["add", "set", "delete"]
    rate = session.submit_picker(menu, next(e for e in menu.entries if e.value == "publish-rate"))
    session.submit_prompt(rate, "31")
    quiet.assert_not_called()
    assert "needs manual publish permission" in session.notice
    session.submit_picker(board, next(e for e in board.entries if e.value == "delete"))
    assert "org/3=none" in quiet.call_args.args[1]


def test_save_profile_entry_only_with_grant(mocker, tmp_path):
    session, _ = _orchestration_session(mocker, tmp_path)
    assert "save-profile" not in [e.value for e in session.open_orchestration("alpha-one").entries]
    session, _ = _orchestration_session(mocker, tmp_path, grant=True)
    values = [e.value for e in session.open_orchestration("alpha-one").entries]
    assert values.index("save-profile") == values.index("revoke") - 1


def _save_profile_prompt(session):
    return session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "save-profile")
    )


@pytest.mark.parametrize("existing", [False, True])
def test_save_profile_over_ssh_without_grant_or_revoke_permission(mocker, tmp_path, existing):
    from jailbee.config.models_remote import RemoteSSHConfig

    session = _ssh_orchestration_session(mocker, tmp_path, level="ssh")
    session.ssh_policy = RemoteSSHConfig.model_validate(
        {"commands": {"mode": "allowlist", "allow": ["orchestrate profile save"]}}
    )
    quiet = _grant_cli(mocker, session)
    menu = session.open_orchestration("alpha-one")
    assert menu is not None
    assert [e.value for e in menu.entries] == ["grant-unavailable", "save-profile"]
    prompt = session.submit_picker(menu, menu.entries[1])
    name = "bugfixer" if existing else "reviewer"
    result = session.submit_prompt(prompt, name)
    if existing:
        assert result.purpose == "container-orchestration-overwrite-profile"
        result = session.submit_picker(result, result.entries[1])
    assert result.purpose == "container-orchestration"
    assert quiet.call_args.args[1] == [
        "orchestrate",
        "profile",
        "save",
        *(["--force"] if existing else []),
        "--",
        "alpha-one",
        name,
    ]


def test_save_profile_prompt_cancel_returns_to_menu(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    session.overlay = _save_profile_prompt(session)
    session.overlay_cancel()
    quiet.assert_not_called()
    assert session.overlay.purpose == "container-orchestration"
    assert session.notice == "Cancelled"


def test_save_profile_empty_answer_reaches_handler():
    from jailbee.dashboard.overlays import TextPrompt, validate_answer

    prompt = TextPrompt("container-orchestration-save-profile", "Title", "Name")
    assert validate_answer(prompt, " ") is None


def test_save_profile_runs_cli_and_reopens(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    prompt = _save_profile_prompt(session)
    assert prompt.purpose == "container-orchestration-save-profile"
    out = session.submit_prompt(prompt, " reviewer ")
    assert quiet.call_args.args[1] == [
        "orchestrate",
        "profile",
        "save",
        "--",
        "alpha-one",
        "reviewer",
    ]
    assert out.purpose == "container-orchestration"
    assert out.entries[out.start_index].value == "save-profile"


@pytest.mark.parametrize("answer", ["Bad Name", "", "ab\nc", "a" * 33])
def test_save_profile_invalid_name_runs_nothing(mocker, tmp_path, answer):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    out = session.submit_prompt(_save_profile_prompt(session), answer)
    quiet.assert_not_called()
    assert "invalid profile name" in session.notice
    assert out.entries[out.start_index].value == "save-profile"


@pytest.mark.parametrize("choice", ["no", "yes:bugfixer"])
def test_save_profile_existing_name_confirmation(mocker, tmp_path, choice):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    ask = session.submit_prompt(_save_profile_prompt(session), "bugfixer")
    assert ask.purpose == "container-orchestration-overwrite-profile"
    assert [e.value for e in ask.entries] == ["no", "yes:bugfixer"]
    assert ask.back.purpose == "container-orchestration"
    quiet.assert_not_called()
    out = session.submit_picker(ask, PickerEntry("", choice))
    if choice == "no":
        quiet.assert_not_called()
        assert session.notice == "Cancelled"
    else:
        assert quiet.call_args.args[1] == [
            "orchestrate",
            "profile",
            "save",
            "--force",
            "--",
            "alpha-one",
            "bugfixer",
        ]
    assert out.entries[out.start_index].value == "save-profile"


@pytest.mark.parametrize("existing", [False, True])
def test_save_profile_failure_closes_menu(mocker, tmp_path, existing):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    quiet.return_value = False
    prompt = _save_profile_prompt(session)
    if existing:
        ask = session.submit_prompt(prompt, "bugfixer")
        out = session.submit_picker(ask, PickerEntry("", "yes:bugfixer"))
    else:
        out = session.submit_prompt(prompt, "reviewer")
    assert out is None
    assert session.overlay is None


@pytest.mark.parametrize("level", ["ssh", "orchestrator", True])
def test_save_profile_over_ssh_follows_unlock_and_allowlist(mocker, tmp_path, level):
    from jailbee.config.models_remote import RemoteCommandPolicy

    session = _ssh_orchestration_session(mocker, tmp_path, level=level)
    assert "save-profile" in [e.value for e in session.open_orchestration("alpha-one").entries]
    session.ssh_policy = session.ssh_policy.model_copy(
        update={"commands": RemoteCommandPolicy(mode="allowlist", allow=["orchestrate grant"])}
    )
    assert "save-profile" not in [e.value for e in session.open_orchestration("alpha-one").entries]
    session.ssh_policy = session.ssh_policy.model_copy(
        update={
            "commands": RemoteCommandPolicy(
                mode="allowlist", allow=["orchestrate grant", "orchestrate profile save"]
            )
        }
    )
    prompt = _save_profile_prompt(session)
    assert prompt.purpose == "container-orchestration-save-profile"


@pytest.mark.parametrize(
    ("action", "child", "argv"),
    [
        ("adopt", False, ["orchestrate", "adopt", "--", "alpha-one", "alpha-two"]),
        ("release", True, ["orchestrate", "release", "--", "alpha-two"]),
    ],
)
def test_orchestration_topology_picker(mocker, tmp_path, action, child, argv):
    from jailbee.orchestration.view import ChildView

    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    row = ci("alpha-two", "alpha")
    if child:
        row = dataclasses.replace(row, child=ChildView("alpha-one", "working", (), False, ()))
    session.groups[0].containers.append(row)
    menu = session.open_orchestration("alpha-one")
    entry = next(e for e in menu.entries if e.value == action)
    picker = session.submit_picker(menu, entry)
    assert picker.purpose == "container-orchestration-" + action
    assert picker.back.purpose == "container-orchestration"
    assert [e.label for e in picker.entries] == [row.display_name]
    result = session.submit_picker(picker, picker.entries[0])
    assert quiet.call_args.args[0].repo_root == tmp_path
    assert quiet.call_args.args[1] == argv
    assert result.purpose == "container-orchestration"


@pytest.mark.parametrize("action", ["adopt", "release"])
def test_ssh_topology_only_opens_container_menu_and_picker(mocker, tmp_path, action):
    from jailbee.config.models_remote import RemoteSSHConfig
    from jailbee.orchestration.view import ChildView

    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    row = ci("alpha-two", "alpha")
    if action == "release":
        row = dataclasses.replace(row, child=ChildView("alpha-one", "working", (), False, ()))
    session.groups[0].containers.append(row)
    session.transport = "ssh"
    session.ssh_policy = RemoteSSHConfig.model_validate(
        {
            "commands": {"mode": "allowlist", "allow": [f"orchestrate {action}"]},
            "restrict_host": False,
            "orchestration": "ssh",
        }
    )
    outer = tmenu.open_menu(
        session.groups, "alpha-one", ssh_policy=session.ssh_policy, transport="ssh"
    )
    assert outer is not None
    assert any(verb == "orchestration" for _, verb in outer.actions)
    menu = session.open_orchestration("alpha-one")
    assert [e.value for e in menu.entries] == ["grant-unavailable", action]
    picker = session.submit_picker(menu, menu.entries[1])
    assert [e.value for e in picker.entries] == ["alpha-two"]
    assert session.submit_picker(picker, picker.entries[0]).purpose == "container-orchestration"
    expected = ["orchestrate", action, "--"]
    if action == "adopt":
        expected.append("alpha-one")
    assert quiet.call_args.args[1] == [*expected, "alpha-two"]


def test_ssh_topology_does_not_offer_other_repo_candidates(mocker, tmp_path):
    from jailbee.config.models_remote import RemoteSSHConfig

    session, _ = _orchestration_session(mocker, tmp_path, grant=True)
    session.groups.append(
        dmodel.RepoGroup("beta", str(tmp_path / "beta"), None, [ci("beta-free", "beta")])
    )
    session.transport = "ssh"
    session.ssh_policy = RemoteSSHConfig.model_validate(
        {
            "commands": {"mode": "allowlist", "allow": ["orchestrate adopt"]},
            "restrict_host": False,
            "orchestration": "ssh",
        }
    )
    outer = tmenu.open_menu(
        session.groups, "alpha-one", ssh_policy=session.ssh_policy, transport="ssh"
    )
    assert outer is not None  # Disabled leaves and ancestor menus remain visible.
    assert outer.actions == []
    orchestration = next(
        node for parent in outer.tree for node in parent.children if node.verb == "orchestration"
    )
    assert orchestration.reason is not None
    assert session.open_orchestration("alpha-one") is None


def test_orchestration_topology_empty_and_ssh_gates(mocker, tmp_path):
    from jailbee.config.models_remote import RemoteSSHConfig
    from jailbee.orchestration.view import ChildView

    session, _ = _orchestration_session(mocker, tmp_path, grant=True)
    assert not {"adopt", "release"} & {
        e.value for e in session.open_orchestration("alpha-one").entries
    }
    session.groups[0].containers.extend(
        [
            ci("alpha-free", "alpha"),
            dataclasses.replace(
                ci("alpha-child", "alpha"), child=ChildView("alpha-one", "working", (), False, ())
            ),
            dataclasses.replace(
                ci("alpha-other", "alpha"),
                child=ChildView("alpha-other-parent", "working", (), False, ()),
            ),
        ]
    )
    menu = session.open_orchestration("alpha-one")
    picker = session.submit_picker(menu, next(e for e in menu.entries if e.value == "release"))
    assert [e.value for e in picker.entries] == ["alpha-child"]
    session.transport = "ssh"
    session.ssh_policy = RemoteSSHConfig.model_validate(
        {
            "commands": {"mode": "allowlist", "allow": ["orchestrate grant"]},
            "restrict_host": False,
            "orchestration": "ssh",
        }
    )
    assert not {"adopt", "release"} & {
        e.value for e in session.open_orchestration("alpha-one").entries
    }


def test_orchestration_edit_keeps_the_container_menu_parent(mocker, tmp_path):
    session, _ = _orchestration_session(mocker, tmp_path)
    menu = tmenu.open_menu(session.groups, "alpha-one")
    assert menu is not None
    session.overlay = menu
    session.menu_chosen("orchestration", "Agent →", 4)
    assert isinstance(session.overlay, Picker)
    session.picker_chosen(next(e for e in session.overlay.entries if e.value == "defaults"))
    session.overlay_cancel()
    assert isinstance(session.overlay, MenuState)
    assert session.overlay.start_group == "Agent →"


def test_orchestration_picker_without_grant_lists_profiles(mocker, tmp_path):
    session, _ = _orchestration_session(mocker, tmp_path)
    picker = session.open_orchestration("alpha-one")
    assert picker.purpose == "container-orchestration"
    assert [e.value for e in picker.entries] == ["profile:bugfixer", "defaults"]
    assert [e.label for e in picker.entries] == [
        "Grant profile 'bugfixer'",
        "Grant with defaults",
    ]
    assert picker.detail == ()


def test_orchestration_picker_with_grant_reapplies_and_revokes(mocker, tmp_path):
    session, _ = _orchestration_session(mocker, tmp_path, grant=True)
    picker = session.open_orchestration("alpha-one")
    assert [e.value for e in picker.entries][-3:] == ["profile:bugfixer", "save-profile", "revoke"]
    assert picker.entries[-3].label == "Re-apply profile 'bugfixer'"
    # card lines, markup stripped (the picker draws plain text)
    assert picker.detail[0].startswith("orchestrator · children 0/2")
    assert all("[dim]" not in line for line in picker.detail)


@pytest.mark.parametrize(
    ("value", "argv"),
    [
        ("profile:bugfixer", ["orchestrate", "grant", "--profile", "bugfixer", "--", "alpha-one"]),
        ("defaults", ["orchestrate", "grant", "--", "alpha-one"]),
    ],
)
def test_orchestration_grant_runs_cli(mocker, tmp_path, value, argv):
    session, quiet = _orchestration_session(mocker, tmp_path)
    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", value))
    assert quiet.call_args.args[1] == argv


def _unmocked_orchestration_session(mocker, tmp_path, **kw):  # type: ignore[no-untyped-def]
    """An orchestration session whose grant edits really reach the terminal's action runner."""
    session, _ = _orchestration_session(mocker, tmp_path, **kw)
    mocker.stopall()
    mocker.patch.object(tsession, "save_view_state")
    quiet_cli = mocker.patch.object(tsession.da, "run_cli_quiet")
    child = mocker.patch.object(tsession.subprocess, "run")
    child.return_value.returncode = 0
    return session, quiet_cli, child


@pytest.mark.parametrize(
    ("grant", "value", "argv"),
    [
        (False, "defaults", ["orchestrate", "grant", "--", "alpha-one"]),
        (True, "op:spawn", ["orchestrate", "grant", "--deny", "spawn", "--", "alpha-one"]),
    ],
)
def test_grant_edits_run_as_shared_dashboard_actions(mocker, tmp_path, grant, value, argv):
    """A grant edit is a queue entry run by the state service, so every dashboard sees it."""
    session, quiet_cli, child = _unmocked_orchestration_session(mocker, tmp_path, grant=grant)
    terminal = session.terminal

    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", value))

    quiet_cli.assert_not_called()
    assert [run.argv for run in terminal.ran] == [argv]
    assert child.call_args.args[0] == ["jailbee", *argv]
    (entry,) = list(session.queue)
    assert entry.target == "alpha-one"
    assert entry.command.startswith("jailbee orchestrate grant")
    assert entry.finished and entry.state == "done"


def test_failed_shared_grant_edit_closes_the_menu_and_keeps_the_grant(mocker, tmp_path):
    session, _, child = _unmocked_orchestration_session(mocker, tmp_path, grant=True)
    child.return_value.returncode = 2

    out = session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "loose"))

    assert out is None
    assert session.groups[0].containers[0].grant.loose is False
    assert "exited 2" in session.notice


def test_grant_edit_finishing_later_reopens_only_an_open_orchestration_menu(mocker, tmp_path):
    session, _, _ = _unmocked_orchestration_session(mocker, tmp_path, grant=True)
    terminal = session.terminal
    terminal.defer = True

    shown = session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "loose"))
    assert shown is not None and shown.purpose == "container-orchestration"
    session.overlay = shown
    # A second edit while the first runs would compute from the stale grant.
    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "loose"))
    assert len(terminal.pending) == 1
    assert "still running" in session.notice

    terminal.finish_pending()
    assert session.groups[0].containers[0].grant.loose is True
    labels = [e.label for e in session.overlay.entries]
    assert "Children may be loose: yes" in labels

    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "loose"))
    session.overlay = None  # the user closes the menu while the edit runs
    terminal.finish_pending()
    assert session.overlay is None  # the user had moved on: nothing pops up
    assert session.groups[0].containers[0].grant.loose is False


@pytest.mark.parametrize("value", ["defaults", "profile:bugfixer"])
def test_grant_keeps_the_orchestration_menu_open(mocker, tmp_path, value):
    session, _ = _orchestration_session(mocker, tmp_path)
    out = session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", value))
    assert out is not None and out.purpose == "container-orchestration"
    assert [e.value for e in out.entries] == ["pending"]
    assert out.entries[0].label == "Granted — waiting for refresh…"


def test_pending_entry_does_not_run_cli(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path)
    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "defaults"))
    quiet.reset_mock()
    out = session.submit_picker(session.overlay, PickerEntry("", "pending"))
    quiet.assert_not_called()
    assert [e.value for e in out.entries] == ["pending"]


def test_tick_shows_the_grant_once_the_snapshot_has_it(mocker, tmp_path):
    from jailbee.orchestration.view import GrantView

    session, _ = _orchestration_session(mocker, tmp_path)
    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "defaults"))
    session.tick()
    assert [e.value for e in session.overlay.entries] == ["pending"]
    assert "alpha-one" in session._grant_pending
    info = session.client.groups[0].containers[0]
    session.client.groups[0].containers[0] = dataclasses.replace(
        info,
        grant=GrantView(
            limit=4, operations=("message", "spawn"), mounts=(), loose=False, egress=()
        ),
    )
    session.tick()
    assert session.overlay.entries[0].value == "limit"
    assert "alpha-one" not in session._grant_pending


def test_pending_mark_expires(mocker, tmp_path):
    session, _ = _orchestration_session(mocker, tmp_path)
    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "defaults"))
    session._grant_pending["alpha-one"] = 0.0
    session.tick()
    assert [e.value for e in session.overlay.entries] == ["profile:bugfixer", "defaults"]
    assert "alpha-one" not in session._grant_pending


def test_pending_mark_removed_with_container(mocker, tmp_path):
    session, _ = _orchestration_session(mocker, tmp_path)
    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "defaults"))
    session.client.groups[0].containers.clear()
    session.tick()
    assert "alpha-one" not in session._grant_pending


def test_revoke_clears_pending_mark(mocker, tmp_path):
    session, _ = _orchestration_session(mocker, tmp_path, grant=True)
    session._grant_pending["alpha-one"] = float("inf")
    confirm = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "revoke")
    )
    session.submit_picker(confirm, PickerEntry("", "yes"))
    assert "alpha-one" not in session._grant_pending


def test_failed_grant_closes_the_menu(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path)
    quiet.return_value = False
    assert (
        session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "defaults"))
        is None
    )
    assert session.overlay is None


def test_orchestration_revoke_asks_first(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    confirm = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("Revoke…", "revoke")
    )
    assert confirm.purpose == "container-orchestration-revoke"
    assert [e.label for e in confirm.entries] == ["No", "Yes, revoke"]
    quiet.assert_not_called()
    session.submit_picker(confirm, PickerEntry("No", "no"))
    quiet.assert_not_called()
    session.submit_picker(confirm, PickerEntry("Yes, revoke", "yes"))
    assert quiet.call_args.args[1] == ["orchestrate", "revoke", "--", "alpha-one"]


def test_orchestration_picker_refused_for_a_child(mocker, tmp_path):
    from jailbee.orchestration.view import ChildView

    session, _ = _orchestration_session(mocker, tmp_path)
    group = session.groups[0]
    group.containers[0] = dataclasses.replace(
        group.containers[0], child=ChildView("alpha-o", "running", (), False, ())
    )
    assert session.open_orchestration("alpha-one") is None
    assert "not available" in session.notice


def _edit(session, quiet, value):
    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", value))
    return quiet.call_args.args[1]


def test_orchestration_edit_entries_labels(mocker, tmp_path):
    session, _ = _orchestration_session(
        mocker,
        tmp_path,
        grant=True,
        ops=("spawn", "restart"),
        mounts=("data",),
        kinds=("data", "docs"),
        egress=("pypi.org",),
    )
    picker = session.open_orchestration("alpha-one")
    assert [(e.label, e.value) for e in picker.entries] == [
        ("Children limit: 2…", "limit"),
        ("Allow import: off", "op:import"),
        ("Allow refresh: off", "op:refresh"),
        ("Allow restart: on", "op:restart"),
        ("Allow stop: off", "op:stop"),
        ("Allow destroy: off", "op:destroy"),
        ("Children may be loose: no", "loose"),
        ("Grant mount data: on", "mount:data"),
        ("Grant mount docs: off", "mount:docs"),
        ("Egress for children: pypi.org…", "egress"),
        ("Default runner: inherit (agent default)…", "runner"),
        ("Checkpoint children: fresh (repo-default)…", "checkpoint:children"),
        ("Checkpoint self: compact (repo-default)…", "checkpoint:self"),
        ("Publish issues: none…", "publish-issues"),
        ("Publish projects: none…", "publish-projects"),
        ("Publish foreign issues: none…", "publish-foreign"),
        ("Publish PRs: off", "publish:prs"),
        ("Publish PR reviews: off", "publish:pr-reviews"),
        ("Publish rate: 30/hour…", "publish-rate"),
        ("Re-apply profile 'bugfixer'", "profile:bugfixer"),
        ("Save as profile…", "save-profile"),
        ("Revoke…", "revoke"),
    ]


@pytest.mark.parametrize(
    "target,flag", [("children", "--checkpoint-action"), ("self", "--checkpoint-self-action")]
)
def test_checkpoint_overlay_sets_and_clears(mocker, tmp_path, target, flag):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    picker = session.open_orchestration("alpha-one")
    row = next(e for e in picker.entries if e.value == f"checkpoint:{target}")
    assert "repo-default" in row.label
    choices = session.submit_picker(picker, row)
    session.submit_picker(choices, PickerEntry("", "off"))
    assert quiet.call_args.args[1] == ["orchestrate", "grant", flag, "off", "--", "alpha-one"]
    picker = session.open_orchestration("alpha-one")
    row = next(e for e in picker.entries if e.value == f"checkpoint:{target}")
    assert "off (override)" in row.label
    choices = session.submit_picker(picker, row)
    session.submit_picker(choices, PickerEntry("", "inherit"))
    assert quiet.call_args.args[1] == ["orchestrate", "grant", flag, "inherit", "--", "alpha-one"]
    row = next(
        e
        for e in session.open_orchestration("alpha-one").entries
        if e.value == f"checkpoint:{target}"
    )
    assert "repo-default" in row.label


def test_orchestration_mount_kinds_fall_back_to_repo(mocker, tmp_path):
    session, _ = _orchestration_session(mocker, tmp_path, grant=True)
    session.groups[0].optional_mounts = ("docs",)
    values = [e.value for e in session.open_orchestration("alpha-one").entries]
    assert "mount:docs" in values


@pytest.mark.parametrize("enabled", [False, True])
def test_toggle_refresh(mocker, tmp_path, enabled):
    ops = ("spawn", "message", "refresh") if enabled else ("spawn", "message")
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True, ops=ops)
    picker = session.open_orchestration("alpha-one")
    entry = next(e for e in picker.entries if e.value == "op:refresh")
    assert entry.label == f"Allow refresh: {'on' if enabled else 'off'}"
    session.submit_picker(picker, entry)
    assert quiet.call_args.args[1] == [
        "orchestrate",
        "grant",
        "--deny" if enabled else "--allow",
        "refresh",
        "--",
        "alpha-one",
    ]


def test_toggle_destroy_on(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    assert _edit(session, quiet, "op:destroy") == [
        "orchestrate",
        "grant",
        "--allow",
        "destroy",
        "--",
        "alpha-one",
    ]


def test_toggle_restart_off(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True, ops=("spawn", "restart"))
    assert _edit(session, quiet, "op:restart") == [
        "orchestrate",
        "grant",
        "--deny",
        "restart",
        "--",
        "alpha-one",
    ]


def test_loose_toggle(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    assert _edit(session, quiet, "loose") == ["orchestrate", "grant", "--loose", "--", "alpha-one"]


def test_mount_toggle_sends_full_list(mocker, tmp_path):
    session, quiet = _orchestration_session(
        mocker, tmp_path, grant=True, mounts=("data",), kinds=("data", "docs")
    )
    assert _edit(session, quiet, "mount:docs") == [
        "orchestrate",
        "grant",
        "--mount",
        "data",
        "--mount",
        "docs",
        "--",
        "alpha-one",
    ]


def test_turning_off_last_mount_clears(mocker, tmp_path):
    session, quiet = _orchestration_session(
        mocker, tmp_path, grant=True, mounts=("data",), kinds=("data",)
    )
    assert _edit(session, quiet, "mount:data") == [
        "orchestrate",
        "grant",
        "--clear-mounts",
        "--",
        "alpha-one",
    ]


def test_limit_prompt_validates_and_runs(mocker, tmp_path):
    from jailbee.dashboard.overlays import validate_answer

    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    prompt = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "limit")
    )
    assert prompt.purpose == "container-orchestration-limit"
    assert prompt.initial == "2"
    for bad in ("0", "65", "x", "", "-1"):
        assert validate_answer(prompt, bad)
    assert validate_answer(prompt, "5") is None
    assert validate_answer(prompt, " 64 ") is None
    session.submit_prompt(prompt, " 5 ")
    assert quiet.call_args.args[1] == ["orchestrate", "grant", "--children", "5", "--", "alpha-one"]


def test_egress_prompt_parses_list_and_prefills(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True, egress=("a.org", "b.org"))
    prompt = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "egress")
    )
    assert prompt.purpose == "container-orchestration-egress"
    assert prompt.initial == "a.org, b.org"
    session.submit_prompt(prompt, "pypi.org, *.npmjs.org")
    assert quiet.call_args.args[1] == [
        "orchestrate",
        "grant",
        "--egress",
        "pypi.org",
        "--egress",
        "*.npmjs.org",
        "--",
        "alpha-one",
    ]


def test_empty_egress_answer_clears(mocker, tmp_path):
    from jailbee.dashboard.overlays import validate_answer

    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    prompt = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "egress")
    )
    assert validate_answer(prompt, "  ") is None
    session.submit_prompt(prompt, "  ")
    assert quiet.call_args.args[1] == ["orchestrate", "grant", "--clear-egress", "--", "alpha-one"]


def test_edit_reopens_picker(mocker, tmp_path):
    session, _ = _orchestration_session(mocker, tmp_path, grant=True)
    shown = session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "loose"))
    assert session.overlay.purpose == "container-orchestration"
    assert shown is session.overlay


def test_prompt_edit_reopens_picker(mocker, tmp_path):
    session, _ = _orchestration_session(mocker, tmp_path, grant=True)
    prompt = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "limit")
    )
    shown = session.submit_prompt(prompt, "3")
    assert shown.purpose == "container-orchestration"


def test_stale_picker_does_not_run_after_row_loses_eligibility(mocker, tmp_path):
    from jailbee.orchestration.view import ChildView

    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    picker = session.open_orchestration("alpha-one")
    group = session.groups[0]
    group.containers[0] = dataclasses.replace(
        group.containers[0], child=ChildView("alpha-o", "running", (), False, ())
    )
    assert session.submit_picker(picker, PickerEntry("", "loose")) is None
    quiet.assert_not_called()
    assert "not available" in session.notice


def test_revoke_hidden_when_policy_forbids(mocker, tmp_path):
    session, _ = _orchestration_session(mocker, tmp_path, grant=True)
    mocker.patch("jailbee.dashboard.tui.session.permitted", return_value=False)
    # offered() uses actions' own permitted import, so only the revoke entry is gated here
    picker = session.open_orchestration("alpha-one")
    assert "revoke" not in [e.value for e in picker.entries]


def _run_edits(session, quiet, *values):
    """Choose each value in turn from the picker the session itself reopened."""
    argvs = []
    picker = session.open_orchestration("alpha-one")
    for value in values:
        picker = session.submit_picker(picker, PickerEntry("", value))
        argvs.append(quiet.call_args.args[1])
    return argvs


def test_consecutive_mount_toggles_use_the_updated_grant(mocker, tmp_path):
    session, quiet = _orchestration_session(
        mocker, tmp_path, grant=True, mounts=("data",), kinds=("data", "docs")
    )
    first, second = _run_edits(session, quiet, "mount:docs", "mount:data")
    assert first[2:6] == ["--mount", "data", "--mount", "docs"]
    # docs stays: the second edit must not be computed from the stale (data,)
    assert second == ["orchestrate", "grant", "--mount", "docs", "--", "alpha-one"]


def test_consecutive_op_and_loose_toggles_flip_direction(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    argvs = _run_edits(session, quiet, "op:destroy", "op:destroy", "loose", "loose")
    assert [a[2] for a in argvs] == ["--allow", "--deny", "--loose", "--no-loose"]


def test_failed_edit_does_not_patch_the_grant(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    quiet.return_value = False
    for _ in range(2):  # the picker is closed after a failure, so open it afresh each time
        session.submit_picker(
            session.open_orchestration("alpha-one"), PickerEntry("", "op:destroy")
        )
        assert quiet.call_args.args[1][2] == "--allow"


def test_tick_rebuilds_the_orchestration_picker_and_keeps_cursor(mocker, tmp_path):
    session, _ = _orchestration_session(mocker, tmp_path, grant=True)
    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "loose"))
    reopened = session.overlay
    labels = {e.value: e.label for e in reopened.entries}
    assert labels["loose"] == "Children may be loose: yes"  # the local patch
    # the snapshot (loose still off) wins once the patch is gone; the picker follows it
    session._grant_patches.clear()
    session.tick()
    labels = {e.value: e.label for e in session.overlay.entries}
    assert labels["loose"] == "Children may be loose: no"
    assert session.overlay.start_index == reopened.start_index > 0


def test_snapshot_that_is_neither_base_nor_patch_keeps_the_patch(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "loose"))
    info = session.client.groups[0].containers[0]
    # a gather racing a later edit: it matches neither the old grant nor the patch
    session.client.groups[0].containers[0] = dataclasses.replace(
        info, grant=dataclasses.replace(info.grant, limit=7)
    )
    session.tick()
    assert "alpha-one" in session._grant_patches
    assert session.groups[0].containers[0].grant.loose is True
    # the next edit still computes from the patched grant
    session.submit_picker(session.overlay, PickerEntry("", "loose"))
    assert quiet.call_args.args[1][2] == "--no-loose"


def test_snapshot_equal_to_the_patch_drops_it(mocker, tmp_path):
    session, _ = _orchestration_session(mocker, tmp_path, grant=True)
    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "loose"))
    info = session.client.groups[0].containers[0]
    session.client.groups[0].containers[0] = dataclasses.replace(
        info, grant=dataclasses.replace(info.grant, loose=True)
    )
    session.tick()
    assert session._grant_patches == {}
    assert session.groups[0].containers[0].grant.loose is True


def test_failed_edit_closes_the_picker_so_the_notice_shows(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    quiet.return_value = False
    session.overlay = session.open_orchestration("alpha-one")
    assert session.submit_picker(session.overlay, PickerEntry("", "loose")) is None
    assert session.overlay is None
    assert session._grant_patches == {}


def test_failed_text_edit_closes_the_picker(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    quiet.return_value = False
    prompt = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "limit")
    )
    session.overlay = prompt
    assert session.submit_prompt(prompt, "3") is None
    assert session.overlay is None
    assert session._grant_patches == {}


def test_failed_revoke_does_not_patch(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    quiet.return_value = False
    confirm = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("Revoke…", "revoke")
    )
    session.submit_picker(confirm, PickerEntry("Yes, revoke", "yes"))
    assert session._grant_patches == {}
    assert session.groups[0].containers[0].grant is not None


def test_stale_snapshot_keeps_the_patch_for_the_next_edit(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "loose"))
    session.tick()  # the snapshot still shows the pre-edit grant
    labels = {e.value: e.label for e in session.overlay.entries}
    assert labels["loose"] == "Children may be loose: yes"
    session.submit_picker(session.overlay, PickerEntry("", "loose"))
    assert quiet.call_args.args[1][2] == "--no-loose"


def test_patch_expires(mocker, tmp_path):
    import jailbee.dashboard.tui.session as tsession

    session, _ = _orchestration_session(mocker, tmp_path, grant=True)
    clock = mocker.patch.object(tsession.time, "monotonic", return_value=1000.0)
    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "loose"))
    clock.return_value = 1000.0 + tsession.GRANT_PATCH_SECONDS - 1
    session.tick()
    assert session.groups[0].containers[0].grant.loose is True
    clock.return_value = 1000.0 + tsession.GRANT_PATCH_SECONDS + 1
    session.tick()
    assert session.groups[0].containers[0].grant.loose is False
    assert session._grant_patches == {}


def test_patch_survives_a_filtered_out_container(mocker, tmp_path):
    session, _ = _orchestration_session(mocker, tmp_path, grant=True)
    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "loose"))
    session.hidden_repos = frozenset({"alpha"})  # filtered out of session.groups
    session.tick()
    assert session.groups == []
    assert "alpha-one" in session._grant_patches
    session.tick()  # a second tick must not prune it either
    assert "alpha-one" in session._grant_patches


def test_revoke_after_edit_leaves_no_grant(mocker, tmp_path):
    session, _ = _orchestration_session(mocker, tmp_path, grant=True)
    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "loose"))
    confirm = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("Revoke…", "revoke")
    )
    session.submit_picker(confirm, PickerEntry("Yes, revoke", "yes"))
    assert session.groups[0].containers[0].grant is None
    session.tick()  # a stale snapshot still has the grant
    assert session.groups[0].containers[0].grant is None
    # then the real (revoked) snapshot arrives and the patch goes
    session.client.groups[0].containers[0] = dataclasses.replace(
        session.client.groups[0].containers[0], grant=None
    )
    session.tick()
    assert session._grant_patches == {}


def test_reapply_profile_after_edit_drops_the_patch(mocker, tmp_path):
    session, _ = _orchestration_session(mocker, tmp_path, grant=True)
    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "loose"))
    session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "profile:bugfixer")
    )
    assert session._grant_patches == {}
    session.tick()
    assert session.groups[0].containers[0].grant.loose is False  # the snapshot, not the old patch


def test_patched_grant_is_normalised_like_the_cli(mocker, tmp_path):
    from jailbee.orchestration.grant import Grant, Grantable

    session, quiet = _orchestration_session(
        mocker,
        tmp_path,
        grant=True,
        ops=("spawn", "message"),
        mounts=("docs",),
        kinds=("data", "docs"),
    )
    _run_edits(session, quiet, "mount:data", "op:restart", "op:import")
    patched = session.groups[0].containers[0].grant
    real = Grant(
        operations=("spawn", "message", "restart", "import"),
        grantable=Grantable(mounts=("docs", "data", "data")),
    )
    assert patched.operations == real.operations
    assert patched.mounts == real.grantable.mounts
    from jailbee.dashboard.tui.session import _normalised

    ops = _normalised(dataclasses.replace(patched, egress=("b", "a", "a"))).egress
    assert ops == Grantable(egress=("b", "a", "a")).egress


def test_limit_one_is_valid(mocker, tmp_path):
    from jailbee.dashboard.overlays import validate_answer

    session, _ = _orchestration_session(mocker, tmp_path, grant=True)
    prompt = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "limit")
    )
    assert validate_answer(prompt, "1") is None


def test_loose_on_toggles_to_no_loose(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True, loose=True)
    assert _edit(session, quiet, "loose") == [
        "orchestrate",
        "grant",
        "--no-loose",
        "--",
        "alpha-one",
    ]


def test_mount_off_keeps_the_others(mocker, tmp_path):
    session, quiet = _orchestration_session(
        mocker, tmp_path, grant=True, mounts=("data", "docs"), kinds=("data", "docs")
    )
    assert _edit(session, quiet, "mount:docs") == [
        "orchestrate",
        "grant",
        "--mount",
        "data",
        "--",
        "alpha-one",
    ]


def test_text_edit_rechecks_grant_and_eligibility(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    prompt = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "limit")
    )
    group = session.groups[0]
    group.containers[0] = dataclasses.replace(group.containers[0], grant=None)
    assert session.submit_prompt(prompt, "3") is None
    quiet.assert_not_called()
    assert "not available" in session.notice


def _ssh_orchestration_session(mocker, tmp_path, *, level, grant_kw=None, kinds=("data",)):
    from jailbee.config.models_remote import RemoteSSHConfig

    session, _ = _orchestration_session(mocker, tmp_path, grant=True, kinds=kinds)
    group = session.groups[0]
    info = group.containers[0]
    if grant_kw:
        info = dataclasses.replace(info, grant=dataclasses.replace(info.grant, **grant_kw))
        group.containers[0] = info
    session.transport = "ssh"
    session.ssh_policy = RemoteSSHConfig(orchestration=level)
    return session


@pytest.mark.parametrize(
    ("policy", "reason"),
    [
        ({"orchestration": "off"}, "remote.ssh.orchestration is off"),
        (
            {"commands": {"mode": "allowlist", "allow": ["orchestrate revoke"]}},
            "Jailbee command is not allowed: orchestrate grant",
        ),
    ],
)
def test_menu_over_ssh_explains_why_grant_edits_are_unavailable(mocker, tmp_path, policy, reason):
    from jailbee.config.models_remote import RemoteSSHConfig

    session = _ssh_orchestration_session(mocker, tmp_path, level="ssh")
    session.ssh_policy = RemoteSSHConfig.model_validate(policy)
    menu = session.open_orchestration("alpha-one")
    assert [e.value for e in menu.entries] == ["grant-unavailable", "revoke"]
    assert reason in menu.entries[0].label
    quiet = _grant_cli(mocker, session)
    reopened = session.submit_picker(menu, menu.entries[0])
    assert reopened.purpose == "container-orchestration"
    assert reason in reopened.entries[0].label
    quiet.assert_not_called()


def test_menu_over_ssh_default_snapshot_allows_grant_edits(mocker, tmp_path):
    from jailbee.config.models_remote import RemoteSSHConfig

    session = _ssh_orchestration_session(mocker, tmp_path, level="ssh")
    session.ssh_policy = RemoteSSHConfig.model_validate_json(RemoteSSHConfig().model_dump_json())
    values = {e.value for e in session.open_orchestration("alpha-one").entries}
    assert {"limit", "op:destroy", "egress", "save-profile", "revoke"} <= values


def test_menu_over_ssh_ssh_level_hides_widening_toggles(mocker, tmp_path):
    session = _ssh_orchestration_session(mocker, tmp_path, level="ssh")
    values = [e.value for e in session.open_orchestration("alpha-one").entries]
    assert "loose" not in values
    assert "mount:data" not in values
    assert {"limit", "op:destroy", "egress"} <= set(values)


def test_menu_over_ssh_offers_turning_a_wide_field_off(mocker, tmp_path):
    session = _ssh_orchestration_session(
        mocker, tmp_path, level="ssh", grant_kw={"loose": True, "mounts": ("data",)}
    )
    values = [e.value for e in session.open_orchestration("alpha-one").entries]
    assert "loose" in values
    assert "mount:data" in values


def test_menu_locally_unchanged(mocker, tmp_path):
    session, _ = _orchestration_session(mocker, tmp_path, grant=True, kinds=("data",))
    assert [e.value for e in session.open_orchestration("alpha-one").entries] == [
        "limit",
        "op:import",
        "op:refresh",
        "op:restart",
        "op:stop",
        "op:destroy",
        "loose",
        "mount:data",
        "egress",
        "runner",
        "checkpoint:children",
        "checkpoint:self",
        "publish-issues",
        "publish-projects",
        "publish-foreign",
        "publish:prs",
        "publish:pr-reviews",
        "publish-rate",
        "profile:bugfixer",
        "save-profile",
        "revoke",
    ]


def test_default_runner_picker_and_submit(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    group = session.groups[0]
    group.default_runner = "claude haiku"
    group.default_runner_source = "repo"
    group.runner_profiles = ("grok",)
    picker = session.open_orchestration("alpha-one")
    assert ("Default runner: inherit (claude haiku from repo)…", "runner") in [
        (e.label, e.value) for e in picker.entries
    ]
    runner = session.submit_picker(picker, PickerEntry("", "runner"))
    assert "claude-jb:grok:sonnet" in [e.value for e in runner.entries]
    assert "inherit" in [e.value for e in runner.entries]
    result = session.submit_picker(runner, PickerEntry("", "claude::opus"))
    assert quiet.call_args.args[1] == [
        "orchestrate",
        "grant",
        "--runner-agent",
        "claude",
        "--runner-model",
        "opus",
        "--",
        "alpha-one",
    ]
    assert result.entries[result.start_index].value == "runner"
    assert session.groups[0].containers[0].grant.default_runner == "claude opus"
    runner = session.submit_picker(result, PickerEntry("", "runner"))
    session.submit_picker(runner, PickerEntry("", "inherit"))
    assert quiet.call_args.args[1] == ["orchestrate", "grant", "--clear-runner", "--", "alpha-one"]
    assert session.groups[0].containers[0].grant.default_runner is None


def test_runner_picker_escape_returns_to_orchestration(mocker, tmp_path):
    session, _ = _orchestration_session(mocker, tmp_path, grant=True)
    picker = session.open_orchestration("alpha-one")
    session.overlay = session.submit_picker(picker, PickerEntry("", "runner"))
    session.overlay_cancel()
    assert session.overlay.purpose == "container-orchestration"


def test_runner_picker_failure_does_not_patch(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    quiet.return_value = False
    picker = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "runner")
    )
    assert session.submit_picker(picker, PickerEntry("", "claude::opus")) is None
    assert session.groups[0].containers[0].grant.default_runner is None


def test_runner_entry_absent_if_grant_forbidden(mocker, tmp_path):
    session = _ssh_orchestration_session(mocker, tmp_path, level="off")
    assert "runner" not in [e.value for e in session.open_orchestration("alpha-one").entries]


def test_services_flow_and_malformed_notice(mocker, tmp_path):
    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci("alpha-one", "alpha")])
    session, _ = bare_session(mocker, [group])
    result = mocker.patch("jailbee.dashboard.accounts.run_cli_quiet").return_value
    result.ok = True
    result.stdout = '[{"name":"db","state":"ready","window":"svc-db","since":null,"detail":""}]'
    picker = session.open_container_entry("alpha-one", "services")
    assert isinstance(picker, Picker)
    actions = session.submit_picker(picker, picker.entries[0])
    assert isinstance(actions, Picker)
    run = mocker.patch.object(session, "run_dashboard_command")
    back = session.submit_picker(actions, next(e for e in actions.entries if e.value == "refresh"))
    assert back is not None and back.purpose == "container-services"
    assert run.call_args.args == (
        "alpha-one",
        "container",
        ["service", "refresh", "alpha-one", "db"],
    )
    result.stdout = "broken"
    assert session.open_container_entry("alpha-one", "services") is None
    assert "could not list services" in session.notice


def test_services_menu_order_and_ssh_action_gates(mocker, tmp_path):
    from jailbee.config.models_remote import RemoteSSHConfig
    from jailbee.dashboard.menus import MenuGroup

    group = dmodel.RepoGroup(
        "alpha",
        str(tmp_path),
        None,
        [ci("alpha-one", "alpha")],
        optional_mounts=("aws",),
        autostart_services=("db",),
    )
    menu = tmenu.open_menu([group], "alpha-one")
    entries = tmenu.menu_entries(menu)
    labels = [i.label if isinstance(i, MenuGroup) else i[0] for i in entries]
    assert labels.index("Mounts →") < labels.index("Network →") < labels.index("Services →")
    assert next(n.key for n in tmenu.menu_nodes(menu) if n.verb == "services") == "V"
    session, _ = bare_session(mocker, [group])
    session.transport = "ssh"
    session.ssh_policy = RemoteSSHConfig()
    result = mocker.patch("jailbee.dashboard.accounts.run_cli_quiet").return_value
    result.ok = True
    result.stdout = '[{"name":"db","state":"ready","window":null,"since":null,"detail":""}]'
    picker = session.open_services("alpha-one")
    assert picker is not None
    actions = session.submit_picker(picker, picker.entries[0])
    assert isinstance(actions, Picker)
    assert {e.value for e in actions.entries} == {"stop", "restart", "logs"}


def _services_session(mocker, tmp_path, states, containers=("alpha-one",)):
    """A session whose `service ls` answers each call from ``states`` (a list of lists).

    Its job runner is `SyncJobs`: a re-list's result is delivered by `session.jobs.poll()`.
    """
    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [ci(c, "alpha") for c in containers])
    session, _ = bare_session(mocker, [group])
    session.jobs = SyncJobs()
    answers = iter(states)

    def ls(argv, cwd=None):
        rows = [
            {"name": n, "state": st, "window": None, "since": None, "detail": ""}
            for n, st in next(answers)
        ]
        return mocker.Mock(ok=True, stdout=json.dumps(rows))

    mocker.patch("jailbee.dashboard.accounts.run_cli_quiet", side_effect=ls)
    run = mocker.patch.object(session, "run_dashboard_command")
    return session, run


def test_service_operation_returns_to_the_list_then_refreshes_it(mocker, tmp_path):
    session, run = _services_session(
        mocker,
        tmp_path,
        [[("db", "stopped"), ("web", "stopped")], [("db", "ready"), ("web", "stopped")]],
    )
    services = session.open_services("alpha-one")
    actions = session.submit_picker(services, services.entries[1])  # web
    after = session.submit_picker(actions, next(e for e in actions.entries if e.value == "start"))
    # back on the service list at once, cursor on the service just acted on
    assert after.purpose == "container-services"
    assert after.start_index == 1
    argv = run.call_args.args[2]
    assert argv == ["service", "start", "alpha-one", "web"]
    # the operation ends: the open list is re-listed in place
    session.overlay = after
    run.call_args.kwargs["then"](0)
    session.jobs.poll()
    assert session.overlay.purpose == "container-services"
    assert "db  (ready)" in session.overlay.entries[0].label
    assert session.overlay.start_index == 1


def _start_first_service(session, run):
    services = session.open_services("alpha-one")
    actions = session.submit_picker(services, services.entries[0])
    back = session.submit_picker(actions, next(e for e in actions.entries if e.value == "start"))
    return back, run.call_args.kwargs["then"]


def test_service_refresh_never_touches_another_containers_list(mocker, tmp_path):
    session, run = _services_session(
        mocker,
        tmp_path,
        [[("db", "stopped")], [("cache", "ready")], [("db", "ready")]],
        containers=("alpha-one", "alpha-two"),
    )
    _back, then = _start_first_service(session, run)
    other = session.open_services("alpha-two")
    session.overlay = other
    then(0)
    session.jobs.poll()
    assert session.overlay is other


def test_service_refresh_while_the_action_picker_is_open_keeps_it_open(mocker, tmp_path):
    session, run = _services_session(
        mocker, tmp_path, [[("db", "stopped")], [("db", "ready")], [("db", "ready")]]
    )
    back, then = _start_first_service(session, run)
    picker = session.submit_picker(back, back.entries[0])  # the action picker again
    assert picker.purpose == "container-service-action"
    session.overlay = picker
    then(0)
    session.jobs.poll()
    assert session.overlay.purpose == "container-service-action"
    assert session.overlay.back.purpose == "container-services"
    assert "db  (ready)" in session.overlay.back.entries[0].label


def test_service_action_picker_without_a_back_runs_and_closes(mocker, tmp_path):
    session, run = _services_session(mocker, tmp_path, [[("db", "stopped")]])
    services = session.open_services("alpha-one")
    actions = session.submit_picker(services, services.entries[0])
    orphan = dataclasses.replace(actions, back=None)
    result = session.submit_picker(orphan, next(e for e in orphan.entries if e.value == "start"))
    assert result is None
    assert "then" not in run.call_args.kwargs


def test_service_refresh_runs_off_the_ui_thread_and_coalesces(mocker, tmp_path):
    session, run = _services_session(
        mocker, tmp_path, [[("db", "stopped")], [("db", "ready")], [("db", "stopped")]]
    )
    back, then = _start_first_service(session, run)
    session.overlay = back
    quiet = mocker.patch(
        "jailbee.dashboard.accounts.run_cli_quiet",
        side_effect=lambda argv, cwd=None: mocker.Mock(
            ok=True,
            stdout=json.dumps(
                [{"name": "db", "state": "ready", "window": None, "since": None, "detail": ""}]
            ),
        ),
    )
    then(0)
    then(0)
    then(0)
    # one re-list in flight; nothing is applied before the poll delivers it
    assert session.jobs.busy("services:alpha-one")
    assert quiet.call_count == 1
    assert "db  (stopped)" in session.overlay.entries[0].label
    session.jobs.poll()  # delivers it and starts the one queued re-list
    session.jobs.poll()
    assert quiet.call_count == 2
    assert not session.jobs.busy("services:alpha-one")
    assert "db  (ready)" in session.overlay.entries[0].label


def test_a_second_service_can_be_started_while_the_first_runs(mocker, tmp_path):
    session, run = _services_session(mocker, tmp_path, [[("db", "stopped"), ("web", "stopped")]])
    services = session.open_services("alpha-one")
    actions = session.submit_picker(services, services.entries[0])
    again = session.submit_picker(actions, next(e for e in actions.entries if e.value == "start"))
    actions2 = session.submit_picker(again, again.entries[1])
    assert actions2.purpose == "container-service-action"
    assert actions2.carry == ("web",)
    session.submit_picker(actions2, next(e for e in actions2.entries if e.value == "start"))
    assert [c.args[2] for c in run.call_args_list] == [
        ["service", "start", "alpha-one", "db"],
        ["service", "start", "alpha-one", "web"],
    ]


def test_service_refresh_after_the_user_left_the_list_changes_nothing(mocker, tmp_path):
    session, run = _services_session(mocker, tmp_path, [[("db", "stopped")]])
    services = session.open_services("alpha-one")
    actions = session.submit_picker(services, services.entries[0])
    session.submit_picker(actions, next(e for e in actions.entries if e.value == "start"))
    session.overlay = None
    run.call_args.kwargs["then"](0)
    assert session.overlay is None


def test_service_logs_still_leave_the_menu(mocker, tmp_path):
    session, _run = _services_session(mocker, tmp_path, [[("db", "ready")]])
    services = session.open_services("alpha-one")
    actions = session.submit_picker(services, services.entries[0])
    assert (
        session.submit_picker(actions, next(e for e in actions.entries if e.value == "logs"))
        is None
    )


# --- publish rights -------------------------------------------------------


def _publish_issues_picker(session):
    return session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "publish-issues")
    )


def test_publish_labels_summarise_the_grant(mocker, tmp_path):
    session, _ = _orchestration_session(
        mocker,
        tmp_path,
        grant=True,
        publish={
            "publish_issues": ("comment", "state"),
            "publish_foreign_repos": ("org/lib", "org/x"),
            "publish_foreign_actions": ("comment",),
            "publish_prs": True,
            "publish_rate": 12,
        },
    )
    labels = {e.value: e.label for e in session.open_orchestration("alpha-one").entries}
    assert labels["publish-issues"] == "Publish issues: comment, state…"
    assert labels["publish-foreign"] == "Publish foreign issues: org/lib, org/x (comment)…"
    assert labels["publish:prs"] == "Publish PRs: on"
    assert labels["publish:pr-reviews"] == "Publish PR reviews: off"
    assert labels["publish-rate"] == "Publish rate: 12/hour…"


def test_publish_issues_picker_lists_every_kind(mocker, tmp_path):
    session, quiet = _orchestration_session(
        mocker, tmp_path, grant=True, publish={"publish_issues": ("assign", "comment")}
    )
    picker = _publish_issues_picker(session)
    quiet.assert_not_called()
    assert picker.purpose == "container-orchestration-publish-issues"
    assert picker.back.purpose == "container-orchestration"
    assert [(e.label, e.value) for e in picker.entries] == [
        ("create: off", "issue:create"),
        ("edit: off", "issue:edit"),
        ("comment: on", "issue:comment"),
        ("comment_edit: off", "issue:comment_edit"),
        ("labels: off", "issue:labels"),
        ("state: off", "issue:state"),
        ("assign_self: on (via assign)", "issue:assign_self"),
        ("assign: on", "issue:assign"),
        ("sub_issue: off", "issue:sub_issue"),
        ("dependency: off", "issue:dependency"),
    ]


def test_publish_issue_toggles_send_the_whole_list(mocker, tmp_path):
    session, quiet = _orchestration_session(
        mocker, tmp_path, grant=True, publish={"publish_issues": ("comment",)}
    )
    picker = _publish_issues_picker(session)
    picker = session.submit_picker(picker, PickerEntry("", "issue:create"))
    assert quiet.call_args.args[1] == [
        "orchestrate",
        "grant",
        "--publish-issues",
        "comment,create",
        "--",
        "alpha-one",
    ]
    # the reopened sub-picker sits on the toggled kind and shows the patched grant
    assert picker.purpose == "container-orchestration-publish-issues"
    assert picker.entries[picker.start_index].value == "issue:create"
    assert picker.entries[picker.start_index].label == "create: on"
    picker = session.submit_picker(picker, PickerEntry("", "issue:comment"))
    assert quiet.call_args.args[1][2:4] == ["--publish-issues", "create"]
    session.submit_picker(picker, PickerEntry("", "issue:create"))
    assert quiet.call_args.args[1][2:4] == ["--publish-issues", "none"]
    assert session.groups[0].containers[0].grant.publish_issues == ()


def test_publish_issue_toggle_failure_closes_the_menu(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    quiet.return_value = False
    picker = _publish_issues_picker(session)
    assert session.submit_picker(picker, PickerEntry("", "issue:create")) is None
    assert session.overlay is None
    assert session.groups[0].containers[0].grant.publish_issues == ()


@pytest.mark.parametrize(
    ("value", "on", "flag"),
    [
        ("publish:prs", False, "--publish-prs"),
        ("publish:prs", True, "--no-publish-prs"),
        ("publish:pr-reviews", False, "--publish-pr-reviews"),
        ("publish:pr-reviews", True, "--no-publish-pr-reviews"),
    ],
)
def test_publish_pr_toggles(mocker, tmp_path, value, on, flag):
    field = "publish_prs" if value == "publish:prs" else "publish_pr_reviews"
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True, publish={field: on})
    out = session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", value))
    assert quiet.call_args.args[1] == ["orchestrate", "grant", flag, "--", "alpha-one"]
    assert getattr(session.groups[0].containers[0].grant, field) is (not on)
    assert out.entries[out.start_index].value == value


def test_publish_rate_prompt_validates_and_runs(mocker, tmp_path):
    from jailbee.dashboard.overlays import validate_answer

    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    prompt = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "publish-rate")
    )
    assert prompt.purpose == "container-orchestration-publish-rate"
    assert prompt.initial == "30"
    for bad in ("0", "501", "x", "", "-1", "1.5"):
        assert validate_answer(prompt, bad)
    assert validate_answer(prompt, " 500 ") is None
    out = session.submit_prompt(prompt, " 10 ")
    assert quiet.call_args.args[1] == [
        "orchestrate",
        "grant",
        "--publish-rate",
        "10",
        "--",
        "alpha-one",
    ]
    assert session.groups[0].containers[0].grant.publish_rate == 10
    assert out.entries[out.start_index].value == "publish-rate"


def test_publish_foreign_prompt_prefills_and_runs(mocker, tmp_path):
    session, quiet = _orchestration_session(
        mocker,
        tmp_path,
        grant=True,
        publish={
            "publish_foreign_repos": ("org/lib",),
            "publish_foreign_actions": ("comment", "state"),
        },
    )
    prompt = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "publish-foreign")
    )
    assert prompt.purpose == "container-orchestration-publish-foreign"
    assert prompt.initial == "org/lib: comment, state"
    out = session.submit_prompt(prompt, "Org/Lib, other/x : comment,  edit")
    assert quiet.call_args.args[1] == [
        "orchestrate",
        "grant",
        "--publish-foreign-issues",
        "org/lib:comment,edit",
        "--publish-foreign-issues",
        "other/x:comment,edit",
        "--",
        "alpha-one",
    ]
    grant = session.groups[0].containers[0].grant
    assert grant.publish_foreign_repos == ("org/lib", "other/x")
    assert grant.publish_foreign_actions == ("comment", "edit")
    assert out.entries[out.start_index].value == "publish-foreign"


def test_empty_publish_foreign_answer_clears(mocker, tmp_path):
    from jailbee.dashboard.overlays import validate_answer

    session, quiet = _orchestration_session(
        mocker,
        tmp_path,
        grant=True,
        publish={"publish_foreign_repos": ("org/lib",), "publish_foreign_actions": ("comment",)},
    )
    prompt = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "publish-foreign")
    )
    assert validate_answer(prompt, "  ") is None
    session.submit_prompt(prompt, "  ")
    assert quiet.call_args.args[1] == [
        "orchestrate",
        "grant",
        "--publish-foreign-issues",
        "none",
        "--",
        "alpha-one",
    ]
    grant = session.groups[0].containers[0].grant
    assert (grant.publish_foreign_repos, grant.publish_foreign_actions) == ((), ())


@pytest.mark.parametrize(
    "answer",
    ["org/lib", "org/lib:", ": comment", "org/lib: close", "lib: comment", "*, org/x: comment"],
)
def test_publish_foreign_prompt_rejects_malformed_answers(mocker, tmp_path, answer):
    from jailbee.dashboard.overlays import validate_answer

    session, _ = _orchestration_session(mocker, tmp_path, grant=True)
    prompt = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "publish-foreign")
    )
    assert validate_answer(prompt, answer)


def test_publish_foreign_prompt_accepts_any_repository(mocker, tmp_path):
    from jailbee.dashboard.overlays import validate_answer

    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    prompt = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "publish-foreign")
    )
    assert validate_answer(prompt, "*: comment") is None
    session.submit_prompt(prompt, "*: comment")
    assert quiet.call_args.args[1][2:4] == ["--publish-foreign-issues", "*:comment"]


def _ssh_publish_session(mocker, tmp_path, allow, publish=None):
    from jailbee.config.models_remote import RemoteSSHConfig

    session, quiet = _orchestration_session(mocker, tmp_path, grant=True, publish=publish)
    session.transport = "ssh"
    session.ssh_policy = RemoteSSHConfig.model_validate(
        {
            "commands": {"mode": "allowlist", "allow": ["orchestrate grant", *allow]},
            "restrict_host": False,
            "orchestration": "ssh",
        }
    )
    return session, quiet


def test_ssh_hides_publish_widening_without_manual_publish_permission(mocker, tmp_path):
    session, _ = _ssh_publish_session(mocker, tmp_path, allow=[])
    values = [e.value for e in session.open_orchestration("alpha-one").entries]
    assert not {"publish-issues", "publish-foreign", "publish:prs", "publish:pr-reviews"} & set(
        values
    )
    assert "publish-rate" in values  # lowering the rate always narrows


def test_ssh_offers_publish_widening_the_session_could_do_itself(mocker, tmp_path):
    session, _ = _ssh_publish_session(
        mocker, tmp_path, allow=["issue apply", "pr push", "review apply"]
    )
    values = [e.value for e in session.open_orchestration("alpha-one").entries]
    assert {"publish-issues", "publish-foreign", "publish:prs", "publish:pr-reviews"} <= set(values)
    picker = _publish_issues_picker(session)
    assert len(picker.entries) == 10


def test_ssh_offers_turning_publish_rights_off(mocker, tmp_path):
    session, _ = _ssh_publish_session(
        mocker,
        tmp_path,
        allow=[],
        publish={
            "publish_issues": ("comment",),
            "publish_foreign_repos": ("org/lib",),
            "publish_foreign_actions": ("comment",),
            "publish_prs": True,
            "publish_pr_reviews": True,
        },
    )
    values = [e.value for e in session.open_orchestration("alpha-one").entries]
    assert {"publish-issues", "publish-foreign", "publish:prs", "publish:pr-reviews"} <= set(values)
    picker = _publish_issues_picker(session)
    assert [e.value for e in picker.entries] == ["issue:comment"]


@pytest.mark.parametrize("value", ["publish-rate", "publish-foreign"])
def test_publish_prompt_escape_returns_to_orchestration(mocker, tmp_path, value):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    session.overlay = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", value)
    )
    session.overlay_cancel()
    quiet.assert_not_called()
    assert session.overlay.purpose == "container-orchestration"


def test_ssh_refuses_raising_the_rate_without_manual_publish_permission(mocker, tmp_path):
    session, quiet = _ssh_publish_session(
        mocker, tmp_path, allow=[], publish={"publish_issues": ("comment",), "publish_rate": 30}
    )
    prompt = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "publish-rate")
    )
    out = session.submit_prompt(prompt, "100")
    quiet.assert_not_called()
    assert "manual publish permission" in session.notice
    assert out.entries[out.start_index].value == "publish-rate"
    session.submit_prompt(prompt, "10")
    assert quiet.call_args.args[1][2:4] == ["--publish-rate", "10"]


def test_ssh_allows_raising_the_rate_the_session_could_publish_itself(mocker, tmp_path):
    session, quiet = _ssh_publish_session(
        mocker, tmp_path, allow=["issue apply"], publish={"publish_issues": ("comment",)}
    )
    prompt = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "publish-rate")
    )
    session.submit_prompt(prompt, "100")
    assert quiet.call_args.args[1][2:4] == ["--publish-rate", "100"]


def test_implied_assign_self_toggle_runs_nothing(mocker, tmp_path):
    session, quiet = _orchestration_session(
        mocker, tmp_path, grant=True, publish={"publish_issues": ("assign",)}
    )
    picker = _publish_issues_picker(session)
    out = session.submit_picker(picker, PickerEntry("", "issue:assign_self"))
    quiet.assert_not_called()
    assert "implied by assign" in session.notice
    assert out.entries[out.start_index].value == "issue:assign_self"


def test_publish_foreign_submit_rejects_a_malformed_answer(mocker, tmp_path):
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True)
    prompt = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "publish-foreign")
    )
    out = session.submit_prompt(prompt, "org/lib: close")
    quiet.assert_not_called()
    assert "Unknown issue action" in session.notice
    assert out.entries[out.start_index].value == "publish-foreign"


def _menu_verbs(menu):
    from jailbee.dashboard.tui.menu_state import menu_entries

    return [e[1] for e in menu_entries(menu) if isinstance(e, tuple)]


def test_an_open_menu_gains_the_outbox_entry_when_a_new_snapshot_stages_work(mocker, tmp_path):
    row = ci("alpha-one", "alpha")
    row.outbox_pr, row.outbox_issue = 0, 0  # known empty: no Outbox entry
    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [row])
    session, _ = bare_session(mocker, [group])
    session.handle_key("down")
    session.tick()
    session.handle_key("enter")
    assert isinstance(session.overlay, MenuState)
    assert "outbox browse" not in _menu_verbs(session.overlay)
    session.overlay.start_index = 2

    # A proposal is staged while the menu is open; the next snapshot counts it.
    fresh = ci("alpha-one", "alpha")
    fresh.outbox_pr, fresh.outbox_issue = 1, 0
    session.client.groups = [dmodel.RepoGroup("alpha", str(tmp_path), None, [fresh])]
    session.client.seq += 1
    session.tick()

    assert isinstance(session.overlay, MenuState)
    assert session.overlay.container == "alpha-one"
    assert "outbox browse" in _menu_verbs(session.overlay)
    assert session.overlay.start_index == 2  # the cursor's start is kept


def test_an_open_menu_is_left_alone_when_the_snapshot_changes_nothing_in_it(mocker, tmp_path):
    row = ci("alpha-one", "alpha")
    row.outbox_pr, row.outbox_issue = 0, 0
    group = dmodel.RepoGroup("alpha", str(tmp_path), None, [row])
    session, _ = bare_session(mocker, [group])
    session.handle_key("down")
    session.tick()
    session.handle_key("enter")
    menu = session.overlay
    session.client.seq += 1
    session.tick()
    assert session.overlay is menu


def test_comment_edits_row_needs_reviews_or_the_right(mocker, tmp_path):
    def values(publish):
        session, _ = _orchestration_session(mocker, tmp_path, grant=True, publish=publish)
        return {e.value: e.label for e in session.open_orchestration("alpha-one").entries}

    assert "publish:pr-comment-edits" not in values({})
    assert values({"publish_pr_reviews": True})["publish:pr-comment-edits"] == (
        "Publish PR comment edits: off"
    )
    both = {"publish_pr_reviews": True, "publish_pr_comment_edits": True}
    assert values(both)["publish:pr-comment-edits"] == "Publish PR comment edits: on"


@pytest.mark.parametrize(
    ("on", "flag"),
    [(False, "--publish-pr-comment-edits"), (True, "--no-publish-pr-comment-edits")],
)
def test_publish_pr_comment_edits_toggle(mocker, tmp_path, on, flag):
    publish = {"publish_pr_reviews": True, "publish_pr_comment_edits": on}
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True, publish=publish)
    session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "publish:pr-comment-edits")
    )
    assert quiet.call_args.args[1] == ["orchestrate", "grant", flag, "--", "alpha-one"]
    assert session.groups[0].containers[0].grant.publish_pr_comment_edits is (not on)


def test_turning_reviews_off_clears_comment_edits_in_the_view(mocker, tmp_path):
    publish = {"publish_pr_reviews": True, "publish_pr_comment_edits": True}
    session, quiet = _orchestration_session(mocker, tmp_path, grant=True, publish=publish)
    session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "publish:pr-reviews")
    )
    assert quiet.call_args.args[1] == [
        "orchestrate",
        "grant",
        "--no-publish-pr-reviews",
        "--",
        "alpha-one",
    ]
    grant = session.groups[0].containers[0].grant
    assert (grant.publish_pr_reviews, grant.publish_pr_comment_edits) == (False, False)


# -- the Outbox box is not modal: an outside click closes it like a menu ------------------

_ROW = ("alpha-x", "pr/a.json", None, None)


def test_outside_click_closes_idle_outbox_and_reaches_the_row(mocker, tmp_path):
    from jailbee.dashboard.hit import Hit

    _quiet(mocker)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    _open_box(session)
    session.select(dmodel.Row("repo", "alpha"))

    session.click(Hit("row", ("alpha-x",)))

    assert session.overlay is None
    assert session.selected == dmodel.Row("container", "alpha-x")


def test_outside_click_does_nothing_while_a_question_is_open(mocker, tmp_path):
    from dataclasses import replace

    from jailbee.dashboard.hit import Hit
    from jailbee.dashboard.outbox import Question

    _quiet(mocker)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    _open_box(session)
    session.outbox._set(  # type: ignore[union-attr]
        replace(session.outbox.state, question=Question("x", "t", (), (("y", "Yes"),), "y"))  # type: ignore[union-attr]
    )
    box = session.overlay

    session.click(Hit("row", ("alpha-x",)))

    assert session.overlay is box


def test_outside_click_does_nothing_while_a_publish_runs(mocker, tmp_path):
    from dataclasses import replace

    from jailbee.dashboard.hit import Hit

    _quiet(mocker)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    _open_box(session)
    session.outbox._set(replace(session.outbox.state, busy="publishing…"))  # type: ignore[union-attr]
    box = session.overlay

    session.click(Hit("row", ("alpha-x",)))

    assert session.overlay is box


def test_marks_survive_close_and_reopen(mocker, tmp_path):
    from jailbee.dashboard.hit import Hit

    _quiet(mocker)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    _open_box(session)
    session.outbox_intent("mark", _ROW)
    assert _ROW in session.overlay.marks
    session.click(Hit("row", ("alpha-x",)))
    assert session.overlay is None

    session.select(dmodel.Row("container", "alpha-x"))
    session.handle_key("enter")
    session.menu_chosen("outbox browse", None, 0)
    _settle(session)

    assert _ROW in session.overlay.marks


def test_marks_of_changed_or_vanished_proposals_are_dropped_on_reopen(mocker, tmp_path):
    from jailbee.dashboard.hit import Hit
    from tests.test_dashboard_outbox import _action, _container, _listing, _proposal

    quiet = _quiet(mocker)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    _open_box(session)
    session.outbox_intent("mark", _ROW)
    session.click(Hit("row", ("alpha-x",)))

    changed = _listing(_container(_proposal(revision="r2", actions=[_action(0)])))
    quiet.return_value = tsession.da.CliResult(True, "done", changed)
    session.select(dmodel.Row("container", "alpha-x"))
    session.handle_key("enter")
    session.menu_chosen("outbox browse", None, 0)
    _settle(session)

    assert session.overlay.marks == frozenset()


def test_marks_of_a_vanished_proposal_are_dropped_on_reopen(mocker, tmp_path):
    from jailbee.dashboard.hit import Hit
    from tests.test_dashboard_outbox import _container, _listing

    quiet = _quiet(mocker)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    _open_box(session)
    session.outbox_intent("mark", _ROW)
    session.click(Hit("row", ("alpha-x",)))

    quiet.return_value = tsession.da.CliResult(True, "done", _listing(_container()))
    _reopen_box(session)

    assert session.overlay.marks == frozenset()


def test_marks_survive_a_box_closed_before_its_listing_arrived(mocker, tmp_path):
    from jailbee.dashboard.hit import Hit

    _quiet(mocker)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    _open_box(session)
    session.outbox_intent("mark", _ROW)
    session.click(Hit("row", ("alpha-x",)))
    session.jobs = _HeldJobs()  # type: ignore[assignment]  # the listing never arrives
    session.select(dmodel.Row("container", "alpha-x"))
    session.handle_key("enter")
    session.menu_chosen("outbox browse", None, 0)
    session.click(Hit("row", ("alpha-x",)))  # closed again at once

    session._remember_outbox_marks()

    assert _ROW in session._outbox_marks["alpha-x"][0]
    assert session._outbox_marks["alpha-x"][1] == {"pr/a.json": "r1"}


def _reopen_box(session) -> None:  # type: ignore[no-untyped-def]
    session.select(dmodel.Row("container", "alpha-x"))
    session.handle_key("enter")
    session.menu_chosen("outbox browse", None, 0)
    _settle(session)


def test_marks_survive_the_sent_box_opening_in_between(mocker, tmp_path):
    from jailbee.dashboard.hit import Hit

    _quiet(mocker)
    mocker.patch.object(tsession.dob, "read_sent", return_value=())
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    _open_box(session)
    session.outbox_intent("mark", _ROW)
    session.click(Hit("row", ("alpha-x",)))
    # the click closed the box and must have kept its marks itself: the box object is
    # gone before the Sent box opens, so `open_sent` has nothing of it to save
    session.outbox = None
    session.open_sent("alpha")
    session.close_overlay()

    _reopen_box(session)

    assert _ROW in session.overlay.marks


def test_marks_survive_opening_sent_straight_from_a_marked_box(mocker, tmp_path):
    _quiet(mocker)
    mocker.patch.object(tsession.dob, "read_sent", return_value=())
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    _open_box(session)
    session.outbox_intent("mark", _ROW)

    session.open_sent("alpha")
    session.close_overlay()
    _reopen_box(session)

    assert _ROW in session.overlay.marks


def test_marks_survive_esc_closing_the_box(mocker, tmp_path):
    _quiet(mocker)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    _open_box(session)
    session.outbox_intent("mark", _ROW)
    session.overlay_cancel()
    assert not isinstance(session.overlay, tsession.OutboxState)
    session.outbox = None  # the box object is gone

    _reopen_box(session)

    assert _ROW in session.overlay.marks


def test_outside_click_closes_the_box_while_its_listing_is_in_flight(mocker, tmp_path):
    from jailbee.dashboard.hit import Hit

    _quiet(mocker)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    session.jobs = _HeldJobs()  # type: ignore[assignment]  # the listing never arrives
    session.select(dmodel.Row("container", "alpha-x"))
    session.handle_key("enter")
    session.menu_chosen("outbox browse", None, 0)
    assert isinstance(session.overlay, tsession.OutboxState)
    assert session.overlay.busy == tsession.OUTBOX_LOADING

    session.click(Hit("row", ("alpha-x",)))

    assert session.overlay is None


@pytest.mark.parametrize("busy", ["planning…", "deleting…"])
def test_outside_click_does_nothing_while_a_job_other_than_the_listing_runs(mocker, tmp_path, busy):
    from dataclasses import replace

    from jailbee.dashboard.hit import Hit

    _quiet(mocker)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    _open_box(session)
    session.outbox._set(replace(session.outbox.state, busy=busy))  # type: ignore[union-attr]
    box = session.overlay

    session.click(Hit("row", ("alpha-x",)))

    assert session.overlay is box


def test_reopened_box_shows_marks_once_its_listing_arrives_after_an_early_close(mocker, tmp_path):
    from jailbee.dashboard.hit import Hit

    _quiet(mocker)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    _open_box(session)
    session.outbox_intent("mark", _ROW)
    session.click(Hit("row", ("alpha-x",)))
    session.jobs = _HeldJobs()  # type: ignore[assignment]
    session.select(dmodel.Row("container", "alpha-x"))
    session.handle_key("enter")
    session.menu_chosen("outbox browse", None, 0)
    session.click(Hit("row", ("alpha-x",)))  # closed before the listing

    held = _HeldJobs()
    session.jobs = held  # type: ignore[assignment]
    session.select(dmodel.Row("container", "alpha-x"))
    session.handle_key("enter")
    session.menu_chosen("outbox browse", None, 0)
    held.poll()  # the listing arrives
    session.tick()

    assert session.overlay.busy is None
    assert _ROW in session.overlay.marks


def test_marks_of_a_destroyed_container_are_pruned(mocker, tmp_path):
    from jailbee.dashboard.hit import Hit

    _quiet(mocker)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    _open_box(session)
    session.outbox_intent("mark", _ROW)
    session.click(Hit("row", ("alpha-x",)))
    assert "alpha-x" in session._outbox_marks

    session.all_groups = [_outbox_group(tmp_path)]
    session.all_groups[0].containers.clear()  # the container was destroyed
    session._remember_outbox_marks()

    assert "alpha-x" not in session._outbox_marks


def test_marks_of_a_hidden_repo_survive_until_it_is_shown_again(mocker, tmp_path):
    from jailbee.dashboard.hit import Hit

    _quiet(mocker)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    _open_box(session)
    session.outbox_intent("mark", _ROW)
    session.click(Hit("row", ("alpha-x",)))

    # the repo is hidden in settings: `groups` leaves it out, `all_groups` keeps it
    session.groups = [_outbox_group(tmp_path)]
    session.groups[0].containers.clear()
    session._remember_outbox_marks()

    assert "alpha-x" in session._outbox_marks


def test_marks_are_kept_while_the_listing_is_not_loaded_yet(mocker, tmp_path):
    from jailbee.dashboard.hit import Hit

    _quiet(mocker)
    session, _ = bare_session(mocker, [_outbox_group(tmp_path)])
    _open_box(session)
    session.outbox_intent("mark", _ROW)
    session.click(Hit("row", ("alpha-x",)))

    session.groups = []  # not loaded, not destroyed
    session.all_groups = []
    session._remember_outbox_marks()

    assert "alpha-x" in session._outbox_marks


def _rows_json(*pairs):
    return json.dumps(
        [{"name": n, "state": s, "window": None, "since": None, "detail": ""} for n, s in pairs]
    )


def _drain(session, key="services:alpha-one"):
    import time

    deadline = time.monotonic() + 10
    while session.jobs.busy(key) and time.monotonic() < deadline:
        session.jobs.poll()
        time.sleep(0.01)


def test_service_refresh_result_is_dropped_when_the_overlay_closes_meanwhile(mocker, tmp_path):
    session, run = _services_session(mocker, tmp_path, [[("db", "stopped")], [("db", "ready")]])
    back, then = _start_first_service(session, run)
    session.overlay = back
    then(0)
    session.overlay = None  # the user left the menu while the listing ran
    _drain(session)
    assert session.overlay is None


def test_service_refresh_result_is_dropped_when_another_list_opens_meanwhile(mocker, tmp_path):
    session, run = _services_session(
        mocker,
        tmp_path,
        [[("db", "stopped")], [("cache", "ready")], [("db", "ready")], [("x", "ready")]],
        containers=("alpha-one", "alpha-two"),
    )
    back, then = _start_first_service(session, run)
    session.overlay = back
    then(0)
    other = session.open_services("alpha-two")
    session.overlay = other  # another container's list replaces it while listing
    _drain(session)
    assert session.overlay is other


def test_failed_service_refresh_tells_the_user_and_keeps_the_list(mocker, tmp_path):
    session, run = _services_session(mocker, tmp_path, [[("db", "stopped")]])
    back, then = _start_first_service(session, run)
    session.overlay = back
    mocker.patch(
        "jailbee.dashboard.accounts.run_cli_quiet",
        return_value=mocker.Mock(ok=False, message="boom", stdout=""),
    )
    then(0)
    _drain(session)
    assert "could not list services: boom" in session.notice
    assert session.overlay is back


def test_failed_service_refresh_notice_is_not_raised_once_the_user_left(mocker, tmp_path):
    session, run = _services_session(mocker, tmp_path, [[("db", "stopped")]])
    back, then = _start_first_service(session, run)
    session.overlay = back
    mocker.patch(
        "jailbee.dashboard.accounts.run_cli_quiet",
        return_value=mocker.Mock(ok=False, message="boom", stdout=""),
    )
    then(0)
    session.overlay = None
    _drain(session)
    assert "could not list services" not in (session.notice or "")


def test_service_refresh_that_raises_does_not_leave_the_job_busy(mocker, tmp_path):
    session, run = _services_session(mocker, tmp_path, [[("db", "stopped")]])
    back, then = _start_first_service(session, run)
    session.overlay = back
    mocker.patch("jailbee.dashboard.accounts.run_cli_quiet", side_effect=OSError("gone"))
    then(0)
    _drain(session)
    assert not session.jobs.busy("services:alpha-one")
    assert "could not list services" in session.notice


def test_older_service_listing_does_not_overwrite_a_reopened_list(mocker, tmp_path):
    import threading

    session, run = _services_session(mocker, tmp_path, [[("db", "stopped")]])
    back, then = _start_first_service(session, run)
    session.overlay = back
    release = threading.Event()
    main = threading.current_thread()

    def quiet(argv, cwd=None):
        if threading.current_thread() is main:
            return mocker.Mock(ok=True, stdout=_rows_json(("db", "ready")))
        release.wait(10)
        return mocker.Mock(ok=True, stdout=_rows_json(("db", "stopped")))

    mocker.patch("jailbee.dashboard.accounts.run_cli_quiet", side_effect=quiet)
    then(0)  # slow listing in flight
    reopened = session.open_services("alpha-one")  # fresher list shown meanwhile
    session.overlay = reopened
    release.set()
    _drain(session)
    assert session.overlay is reopened
    assert "db  (ready)" in session.overlay.entries[0].label


def test_follow_up_grant_edit_builds_on_a_finished_edit_before_the_snapshot_catches_up(
    mocker, tmp_path
):
    """The second edit is computed from the first one's result, not the stale gathered grant."""
    session, _, _ = _unmocked_orchestration_session(
        mocker, tmp_path, grant=True, kinds=("docs", "cache")
    )
    terminal = session.terminal
    terminal.defer = True

    session.overlay = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "mount:docs")
    )
    terminal.finish_pending()
    session.tick()  # the gathered snapshot still has the pre-edit grant
    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "mount:cache"))
    assert terminal.ran[-1].argv == [
        "orchestrate",
        "grant",
        "--mount",
        "docs",
        "--mount",
        "cache",
        "--",
        "alpha-one",
    ]


def test_edit_after_a_profile_reapply_waits_for_the_profiles_grant(mocker, tmp_path):
    """A re-applied profile's grant is unknown here: no edit computes from the stale one."""
    session, _, _ = _unmocked_orchestration_session(
        mocker, tmp_path, grant=True, kinds=("docs", "cache"), mounts=("docs",)
    )
    terminal = session.terminal
    terminal.defer = True

    session.overlay = session.submit_picker(
        session.open_orchestration("alpha-one"), PickerEntry("", "profile:bugfixer")
    )
    terminal.finish_pending()
    session.tick()  # the gathered snapshot still has the grant from before the profile
    runs = len(terminal.ran)
    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "mount:cache"))
    assert len(terminal.ran) == runs  # nothing ran on the stale grant
    assert "not reached" in session.notice

    # The profile's grant arrives; the next edit builds on it.
    group = session.client.groups[0]
    info = group.containers[0]
    profile_grant = dataclasses.replace(info.grant, mounts=(), loose=True)
    session.client.groups = [
        dataclasses.replace(group, containers=[dataclasses.replace(info, grant=profile_grant)])
    ]
    session.tick()
    session.submit_picker(session.open_orchestration("alpha-one"), PickerEntry("", "mount:cache"))
    assert terminal.ran[-1].argv == ["orchestrate", "grant", "--mount", "cache", "--", "alpha-one"]
