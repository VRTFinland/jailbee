"""Session identity and foreground ownership gate terminal writes."""

import json
from unittest.mock import Mock

import pytest

from jailbee import agent_input
from jailbee.accounts.adapters.base import get_adapter
from jailbee.incus import IncusError
from tests.claude_screens import CASES, EMPTY
from tests.load_env import scaled


@pytest.fixture
def setup_session(tmp_path, monkeypatch):
    adapter = get_adapter("claude")
    monkeypatch.setattr(type(adapter), "session_home", lambda self, cfg, name: tmp_path)
    monkeypatch.setattr(agent_input, "wired_adapters", lambda cfg: [adapter])
    directory = tmp_path / "sessions"
    directory.mkdir()
    incus = Mock()
    incus.list_containers.return_value = [{"name": "box", "status": "Running"}]
    return directory, incus


def record(directory, filename, **extra):
    data = {"pid": 42, "procStart": 123, "status": "idle", "sessionId": "old", "updatedAt": 1}
    data.update(extra)
    (directory / filename).write_text(json.dumps(data))


@pytest.mark.parametrize("process", ["42 10 123 T 42 10 34816", "42 10 123 S 42 10 34816"])
def test_suspended_or_background_session_never_receives_input(setup_session, process):
    directory, incus = setup_session
    record(directory, "one.json")
    incus.exec.side_effect = [
        process + "\n10 1 22 S 10 10 34816",
        "%1 10",
    ]
    assert agent_input.send(Mock(), incus, "box", "old", "text").code != "delivered"
    incus.exec_with_input.assert_not_called()


def test_latest_session_record_wins_before_session_id_lookup(setup_session):
    directory, incus = setup_session
    record(directory, "old.json")
    record(
        directory,
        "new.json",
        sessionId="new",
        status="waiting",
        waitingFor="permission",
        updatedAt=2,
    )
    incus.exec.return_value = "42 10 123 S 42 42 34816\n10 1 22 S 10 42 34816"
    assert agent_input.send(Mock(), incus, "box", "old", "text").code == "no_live_session"
    assert agent_input.send(Mock(), incus, "box", "new", "text").code == "waiting_at_dialog"
    incus.exec_with_input.assert_not_called()


@pytest.mark.parametrize(("session_id", "pane"), [("old", "%1"), ("second", "%2")])
def test_multiple_sessions_route_to_their_nested_pane(setup_session, session_id, pane):
    directory, incus = setup_session
    record(directory, "first.json")
    record(directory, "second.json", pid=52, procStart=456, sessionId="second")
    tree = (
        "42 30 123 S 10 10 34816\n30 10 88 S 10 10 34816\n"
        "10 1 22 S 10 10 34816\n52 20 456 S 20 20 34817\n"
        "20 1 33 S 20 20 34817\n"
    )
    incus.exec.side_effect = [tree, "%1 10\n%2 20\n"] * 2 + ["", "", ""]
    text = "hello\nmaailma ä"
    assert agent_input.send(Mock(), incus, "box", session_id, text).code == "delivered"
    assert incus.exec_with_input.call_args.args[2].encode("utf-8") == text.encode("utf-8")
    commands = [call.args[1][-1] for call in incus.exec.call_args_list]
    assert "tmux paste-buffer -pr -b " in commands[4]
    assert f" -t {pane} " in commands[4]
    assert commands[5] == f"tmux send-keys -t {pane} Enter"
    assert commands[6].startswith("tmux delete-buffer -b jailbee-")


def test_send_strips_terminal_control_sequences(setup_session):
    directory, incus = setup_session
    record(directory, "one.json")
    incus.exec.side_effect = [
        "42 10 123 S 42 42 34816\n10 1 22 S 10 42 34816",
        "%1 10",
    ] * 2 + ["", "", ""]
    assert (
        agent_input.send(
            Mock(), incus, "box", "old", "x\x1b[201~\r\x03\x1b[200~\n\tok\x7f\x85"
        ).code
        == "delivered"
    )
    assert incus.exec_with_input.call_args.args[2] == "x[201~[200~\n\tok"


def test_concurrent_sends_do_not_interleave(setup_session):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    directory, incus = setup_session
    record(directory, "one.json")
    entered, release, second_pasted = Event(), Event(), Event()
    operations = []

    def execute(_container, command):
        cmd = command[-1]
        if cmd.startswith("import os"):
            return "42 10 123 S 42 42 34816\n10 1 22 S 10 42 34816"
        if "list-panes" in cmd:
            return "%1 10"
        if "paste-buffer" in cmd:
            operations.append("paste")
            if len(operations) == 1:
                entered.set()
                assert release.wait(5)
            else:
                second_pasted.set()
        elif "send-keys" in cmd:
            operations.append("enter")
        return ""

    incus.exec.side_effect = execute
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(agent_input.send, Mock(), incus, "box", "old", "one")
        assert entered.wait(5)
        second = pool.submit(agent_input.send, Mock(), incus, "box", "old", "two")
        second_pasted.wait(scaled(0.5))
        release.set()
        assert first.result().code == second.result().code == "delivered"
    assert operations == ["paste", "enter", "paste", "enter"]


def test_send_retries_when_pane_changes_under_lock(setup_session):
    directory, incus = setup_session
    record(directory, "one.json")
    tree = "42 10 123 S 42 42 34816\n10 1 22 S 10 42 34816"
    incus.exec.side_effect = [
        tree,
        "%1 10",
        tree,
        "%2 10",
        tree,
        "%2 10",
        "",
        "",
        "",
    ]
    assert agent_input.send(Mock(), incus, "box", "old", "hello").code == "delivered"
    commands = [call.args[1][-1] for call in incus.exec.call_args_list]
    assert any("paste-buffer" in command and " -t %2 " in command for command in commands)
    assert not any("paste-buffer" in command and " -t %1 " in command for command in commands)


def test_lock_storage_is_bounded_across_many_panes(setup_session, monkeypatch, tmp_path):
    directory, incus = setup_session
    record(directory, "one.json")
    monkeypatch.setattr("jailbee.state_service.paths.ensure_runtime_dir", lambda: tmp_path)
    pane = [0]

    def execute(_container, command):
        cmd = command[-1]
        if cmd.startswith("import os"):
            return "42 10 123 S 42 42 34816\n10 1 22 S 10 42 34816"
        if "list-panes" in cmd:
            return f"%{pane[0]} 10"
        return ""

    incus.exec.side_effect = execute
    for pane[0] in range(300):
        assert agent_input.send(Mock(), incus, "box", "old", "text").code == "delivered"
    assert len(list(tmp_path.rglob("*.lock"))) <= 256


@pytest.mark.parametrize(
    "waiting_for",
    [
        "permission prompt",
        "dialog open",
        "input needed",
        "worker request",
        "sandbox request",
        "goal proposal",
    ],
)
def test_dialog_refuses_availability_and_send_without_tmux_writes(setup_session, waiting_for):
    directory, incus = setup_session
    record(directory, "dialog.json", status="waiting", waitingFor=waiting_for)
    incus.exec.return_value = "42 10 123 S 42 42 34816\n10 1 22 S 10 42 34816"
    message = "The agent is waiting at a dialog in the terminal; answer it there first."
    assert agent_input.availability(Mock(), incus, "box", "old") == agent_input.Outcome(
        "waiting_at_dialog", message
    )
    assert agent_input.send(Mock(), incus, "box", "old", "text") == agent_input.Outcome(
        "waiting_at_dialog", message
    )
    incus.exec_with_input.assert_not_called()
    assert not any(
        "paste-buffer" in str(call) or "send-keys" in str(call)
        for call in incus.exec.call_args_list
    )


def test_dialog_opening_under_lock_refuses_without_tmux_writes(setup_session):
    directory, incus = setup_session
    record(directory, "one.json")
    tree = "42 10 123 S 42 42 34816\n10 1 22 S 10 42 34816"

    def execute(_container, command):
        if "list-panes" in command[-1]:
            record(directory, "one.json", status="waiting", waitingFor="permission")
            return "%1 10"
        return tree

    incus.exec.side_effect = execute
    result = agent_input.send(Mock(), incus, "box", "old", "text")
    assert result.code == "waiting_at_dialog"
    incus.exec_with_input.assert_not_called()
    assert not any(
        "paste-buffer" in str(call) or "send-keys" in str(call)
        for call in incus.exec.call_args_list
    )


def test_equal_age_conflicting_session_records_refuse(setup_session):
    directory, incus = setup_session
    record(directory, "old.json")
    record(directory, "new.json", sessionId="new", status="waiting", waitingFor="permission")
    incus.exec.return_value = "42 10 123 S 42 42 34816\n10 1 22 S 10 42 34816"
    assert agent_input.send(Mock(), incus, "box", "old", "text").code == "no_live_session"
    assert agent_input.send(Mock(), incus, "box", "new", "text").code == "no_live_session"
    incus.exec_with_input.assert_not_called()


def test_a_bounded_send_gives_up_on_a_pane_that_stays_in_use(tmp_path, monkeypatch):
    """``prepare_seconds`` lets it wait for its turn, but not for ever."""
    from concurrent.futures import ThreadPoolExecutor, wait
    from unittest.mock import Mock

    from jailbee import agent_input
    from jailbee.agent_input import Outcome
    from tests.load_env import scaled

    incus = Mock()

    def resolve(_cfg, used, *args, **kwargs):
        assert used is incus.with_deadline.return_value, "finding the pane is not bounded"
        return Outcome("available", ""), "%1"

    monkeypatch.setattr(agent_input, "_resolve", resolve)
    submit = lambda: None  # noqa: E731
    bounded = {"before_submit": submit, "prepare_seconds": 0.2}
    with ThreadPoolExecutor() as pool:
        with agent_input._pane_lock("c", "%1"):
            sending = pool.submit(agent_input.send, Mock(), incus, "c", "s", "hi", **bounded)
            gave_up = bool(wait([sending], timeout=scaled(10)).done)
        assert gave_up, "it still waits for the pane"
        assert sending.result().code == "pane_busy"
    incus.exec_with_input.assert_not_called()
    assert agent_input.send(Mock(), incus, "c", "s", "hi", **bounded).code == "delivered"
    calls = [incus.exec_with_input.call_args, *incus.exec.call_args_list]
    assert [call.kwargs["timeout"] for call in calls] == [15] * 4


@pytest.mark.parametrize(
    ("failing", "timed_out"),
    [
        ("paste-buffer", False),
        ("paste-buffer", True),
        ("send-keys", False),
        ("send-keys", True),
    ],
)
def test_a_paste_that_may_have_happened_is_not_reported_as_unsent(monkeypatch, failing, timed_out):
    """The sender would otherwise send the message a second time."""
    from unittest.mock import Mock

    from jailbee import agent_input
    from jailbee.agent_input import Outcome
    from jailbee.incus import IncusError, IncusTimeoutError

    def run(_container, command, **kwargs):
        if failing in " ".join(command):
            raise (IncusTimeoutError if timed_out else IncusError)("tmux trouble")

    incus = Mock()
    incus.exec.side_effect = run
    monkeypatch.setattr(agent_input, "_resolve", lambda *a, **k: (Outcome("available", ""), "%1"))
    outcome = agent_input.send(Mock(), incus, "c", "s", "hi")
    assert outcome.code == "delivery_error"
    assert outcome.message.startswith("Delivery was not confirmed")


@pytest.mark.parametrize("buffer", [None, "jailbee-mine"])
def test_text_that_did_not_reach_tmux_is_known_to_be_unsent(monkeypatch, buffer):
    from jailbee.agent_input import Outcome
    from jailbee.incus import IncusTimeoutError

    incus = Mock()
    incus.exec_with_input.side_effect = IncusTimeoutError("tmux trouble")
    monkeypatch.setattr(agent_input, "_resolve", lambda *a, **k: (Outcome("available", ""), "%1"))
    outcome = agent_input.send(Mock(), incus, "c", "s", "hi", buffer=buffer)
    assert (outcome.code, outcome.typed) == ("delivery_error", False)
    commands = [call.args[1][-1] for call in incus.exec.call_args_list]
    assert not any("paste-buffer" in command for command in commands)


@pytest.mark.parametrize("buffer", [None, "jailbee-mine"])
@pytest.mark.parametrize(
    ("tmux_exit", "incus_exit", "message"),
    [
        ("exit 1", "", "Delivery failed"),  # tmux refused: nothing was pasted.
        ("exit 0", "exit 1", "Delivery was not confirmed"),  # The connection broke afterwards.
        ("kill -9 $$", "", "Delivery was not confirmed"),
        ("exit 0", "", "Delivered"),
    ],
)
def test_only_tmuxs_own_refusal_proves_that_nothing_was_pasted(
    tmp_path, monkeypatch, tmux_exit, incus_exit, message, buffer
):
    """The real wrapper and command line; `incus` too exits 1 when it loses its connection."""
    from jailbee.agent_input import Outcome
    from jailbee.incus import Incus

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    scripts = {
        bin_dir / "tmux": f'case "$*" in *paste-buffer*) {tmux_exit};; esac',
        tmp_path / "incus": (
            'while [ "$1" != bash ]; do shift; done\n'
            '"$@"; status=$?\n'
            f'case "$*" in *paste-buffer*) {incus_exit or ":"};; esac\n'
            "exit $status"
        ),
    }
    for path, script in scripts.items():
        path.write_text(f"#!/bin/sh\n{script}\n")
        path.chmod(0o755)
    # A login shell sets its own PATH, so the fake tmux comes from its profile.
    (tmp_path / ".bash_profile").write_text(f"PATH={bin_dir}:$PATH\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(agent_input, "_resolve", lambda *a, **k: (Outcome("available", ""), "%1"))
    incus = Incus(binary=str(tmp_path / "incus"))
    outcome = agent_input.send(Mock(), incus, "c", "s", "hi", buffer=buffer)
    assert outcome.message.startswith(message)


FAKE_TMUX = """#!/usr/bin/env python3
import json, os, pathlib, sys
state = pathlib.Path(os.environ["HOME"], "tmux.json")
buffers, pane, *mode = json.loads(state.read_text()) if state.exists() else ({}, "")
commands, rest = [], [arg for arg in sys.argv[1:] if arg != "-u"]
while ";" in rest:
    commands.append(rest[: rest.index(";")])
    rest = rest[rest.index(";") + 1 :]
for command in [*commands, rest]:
    named = command[command.index("-b") + 1] if "-b" in command else ""
    if command[0] == "load-buffer":
        buffers[named] = sys.stdin.read()
    elif command[0] == "paste-buffer":
        if named not in buffers or "%1" not in command:
            sys.exit(1)
        pane += buffers[named]
    elif command[0] == "copy-mode":
        if "%1" not in command:
            sys.exit(1)
        mode = [] if "-q" in command else ["copy-mode"]
    elif command[0] == "send-keys" and not mode:  # A mode takes the key.
        pane += "<" + command[-1] + ">"
    elif command[0] == "set-buffer":
        buffers[named] = command[-1]
    elif command[0] == "delete-buffer":
        if buffers.pop(named, None) is None:
            sys.exit(1)
    elif command[0] == "display-message" and "%1" in command:
        assert command[-1] == "#{cursor_flag} #{cursor_x} #{cursor_y}"
        print(os.environ["CURSOR"])
    elif command[0] == "capture-pane" and "%1" in command and "-e" in command:
        screen = os.environ["SCREEN"]
        # Without -u, a client that has no UTF-8 locale replaces what is not ASCII.
        print(screen if "-u" in sys.argv else screen.encode("ascii", "replace").decode())
    elif command[0] == "list-buffers":
        for name, text in buffers.items():
            print(command[-1].replace("#{buffer_name}", name).replace("#{buffer_sample}", text))
    state.write_text(json.dumps([buffers, pane, *mode]))
"""


@pytest.mark.parametrize("mode", [[], ["copy-mode"]])
@pytest.mark.parametrize("pane", ["%1", "%9"])
def test_named_buffer_submits_in_one_tmux_command_and_tells_that_it_did(
    tmp_path, monkeypatch, pane, mode
):
    """The real command lines against a tmux that runs a command list like the real one."""
    from jailbee.agent_input import Outcome
    from jailbee.incus import Incus

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    scripts = {
        bin_dir / "tmux": FAKE_TMUX,
        tmp_path / "incus": '#!/bin/sh\nwhile [ "$1" != bash ]; do shift; done\nexec "$@"\n',
    }
    for path, script in scripts.items():
        path.write_text(script)
        path.chmod(0o755)
    (tmp_path / ".bash_profile").write_text(f"PATH={bin_dir}:$PATH\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(agent_input, "_resolve", lambda *a, **k: (Outcome("available", ""), pane))
    incus = Incus(binary=str(tmp_path / "incus"))
    calls = []
    run = Incus.exec
    monkeypatch.setattr(Incus, "exec", lambda *a, **k: calls.append(a[2][-1]) or run(*a, **k))

    def state():
        return json.loads((tmp_path / "tmux.json").read_text())

    (tmp_path / "tmux.json").write_text(json.dumps([{}, "", *mode]))
    assert not agent_input.was_typed(incus, "c", "jailbee-a")
    outcome = agent_input.send(Mock(), incus, "c", "s", "/compact", buffer="jailbee-a")
    if pane == "%9":  # tmux refused the paste, and with it everything behind it.
        assert (outcome.code, outcome.typed) == ("delivery_error", False)
        assert state() == [{}, "", *mode]
        return
    assert outcome.code == "delivered"
    assert state() == [{"jailbee-a": "typed"}, "/compact<Enter>"]
    (submit,) = [call for call in calls if "paste-buffer" in call or "send-keys" in call]
    steps = ("copy-mode -q -t", "paste-buffer", "send-keys", "set-buffer")
    assert [step for step in steps if step not in submit] == []
    places = [submit.index(step) for step in steps]
    assert places == sorted(places)
    assert agent_input.was_typed(incus, "c", "jailbee-a")
    assert not agent_input.was_typed(incus, "c", "jailbee-b")
    agent_input.drop_buffer(incus, "c", "jailbee-a")
    agent_input.drop_buffer(incus, "c", "jailbee-a")
    assert state()[0] == {}


@pytest.mark.parametrize("alone", [True, False])
@pytest.mark.parametrize("box", [EMPTY, "no-suggestion", "draft", "typed-lines", "subagent-view"])
def test_input_that_must_stand_alone_is_only_typed_into_an_empty_box(
    tmp_path, monkeypatch, box, alone
):
    """The real command lines: the text joins whatever the box holds."""
    from jailbee.agent_input import Outcome
    from jailbee.incus import Incus

    for name, script in {
        "tmux": FAKE_TMUX,
        "incus": '#!/bin/sh\nwhile [ "$1" != bash ]; do shift; done\nexec "$@"\n',
    }.items():
        (tmp_path / name).write_text(script)
        (tmp_path / name).chmod(0o755)
    (tmp_path / ".bash_profile").write_text(f"PATH={tmp_path}:$PATH\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CURSOR", CASES[box]["cursor"])
    monkeypatch.setenv("SCREEN", CASES[box]["screen"])
    monkeypatch.setattr(agent_input, "_resolve", lambda *a, **k: (Outcome("available", ""), "%1"))
    (tmp_path / "tmux.json").write_text(json.dumps([{}, ""]))
    checked = []

    outcome = agent_input.send(
        Mock(),
        Incus(binary=str(tmp_path / "incus")),
        "c",
        "s",
        "/compact",
        before_submit=lambda: checked.append("checked"),
        buffer="jailbee-a",
        alone=alone,
    )

    _, pane = json.loads((tmp_path / "tmux.json").read_text())
    assert checked == ["checked"]
    if alone and CASES[box]["state"] != "empty":
        assert (outcome.code, outcome.typed) == (agent_input.INPUT_BLOCKED, False)
        assert pane == ""
    else:
        assert (outcome.code, pane) == ("delivered", "/compact<Enter>")


@pytest.mark.parametrize("answer", ["", "1 2\n", "x y z\n?", IncusError("no answer")])
def test_a_screen_that_cannot_be_read_takes_no_input(answer):
    incus = Mock()
    incus.exec.side_effect = [answer]
    blocked = agent_input.input_blocked(incus, "c", "%1")
    assert blocked is not None and "could not be read" in blocked.message
