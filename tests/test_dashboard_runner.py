"""The dashboard action runner: refusal before spawn, prompt relay, audit."""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

from jailbee.config.models_remote import RemoteCommandPolicy, RemotePolicy
from jailbee.dashboard import runner
from jailbee.prompt_channel import CommandEnd, Prompt


def _policy(*allow: str) -> RemotePolicy:
    if not allow:
        return RemotePolicy()
    return RemotePolicy(commands=RemoteCommandPolicy(mode="allowlist", allow=list(allow)))


class FakeChild:
    """A command on a thread: asks `questions` through the channel, prints, exits."""

    def __init__(self, sock: socket.socket, questions: list[Prompt | None], exit_code: int) -> None:
        read_fd, write_fd = os.pipe()
        self.stdout = os.fdopen(read_fd, "rb")
        self.answers: list[Any] = []
        self.killed = False
        self._code = exit_code
        self._thread = threading.Thread(target=self._run, args=(sock, write_fd, questions))
        self._thread.start()

    def _run(self, sock: socket.socket, write_fd: int, questions: list[Prompt | None]) -> None:
        end = CommandEnd(sock)
        out = os.fdopen(write_fd, "wb")
        try:
            out.write("alku ä\n".encode())
            out.flush()
            for q in questions:
                assert q is not None
                self.answers.append(end.ask(lambda i, q=q: Prompt(**{**q.__dict__, "id": i})))
            out.write(f"vastaukset={len(self.answers)}\n".encode())
        finally:
            out.close()
            end.close()

    def wait(self) -> int:
        self._thread.join(30)
        return self._code

    def kill(self) -> None:
        self.killed = True


class Spawns:
    def __init__(self, questions: list[Prompt | None] | None = None, exit_code: int = 0) -> None:
        self.calls: list[dict[str, Any]] = []
        self.child: FakeChild | None = None
        self._questions = questions or []
        self._exit = exit_code

    def __call__(self, argv: Any, *, cwd: Path, env: Any, prompt_sock: socket.socket) -> FakeChild:
        self.calls.append({"argv": list(argv), "env": dict(env), "cwd": cwd})
        self.child = FakeChild(prompt_sock, self._questions, self._exit)
        return self.child


def _confirm(text: str = "Go?") -> Prompt:
    return Prompt(id=0, kind="confirm", question=text, default=False)


def _run(
    argv: list[str],
    spawn: Spawns,
    tmp_path: Path,
    *,
    transport: Any = "web",
    policy: RemotePolicy | None = None,
    on_prompt: Any = lambda p: True,
    audit: list[dict[str, Any]] | None = None,
    client: str | None = "dev-1",
    environment: dict[str, str] | None = None,
) -> tuple[runner.RunResult, list[str]]:
    out: list[str] = []
    records = audit if audit is not None else []
    result = runner.run_action(
        argv,
        transport=transport,
        policy=policy,
        cwd=tmp_path,
        on_prompt=on_prompt,
        on_output=out.append,
        client=client,
        spawn=spawn,
        audit=records.append,
        environment=environment,
    )
    return result, out


def test_refusal_starts_no_child_and_is_audited(tmp_path: Path) -> None:
    spawn, audit = Spawns(), []
    result, out = _run(["destroy", "x"], spawn, tmp_path, policy=_policy("ls"), audit=audit)
    assert result.refused and result.status is None
    assert spawn.calls == [] and out == []
    assert [(r["transport"], r["client"], r["command"], r["outcome"]) for r in audit] == [
        ("web", "dev-1", "destroy", "refused")
    ]


def test_missing_policy_refuses(tmp_path: Path) -> None:
    spawn = Spawns()
    result, _ = _run(["ls"], spawn, tmp_path, policy=None)
    assert result.refused and spawn.calls == []


def test_run_action_uses_explicit_environment_base(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ACTION_BASE", "stale")
    spawn = Spawns()
    environment = {"ACTION_BASE": "current", "DISPLAY": ":1"}

    result, _ = _run(["ls"], spawn, tmp_path, transport="none", environment=environment)

    assert result.status == 0
    assert spawn.calls[0]["env"]["ACTION_BASE"] == "current"
    assert "PATH" not in spawn.calls[0]["env"]


@pytest.mark.parametrize("transport", ["none", "web", "ssh"])
def test_action_child_keeps_the_host_environment_and_never_prompts_for_git_credentials(
    tmp_path: Path, transport: Any
) -> None:
    """A dashboard action has no terminal: git must fail at once rather than ask
    for a username, and the base environment (HOME, PATH, the SSH agent) that git
    finds its config and credentials through reaches the child unchanged."""
    spawn = Spawns()
    environment = {
        "HOME": "/home/u",
        "PATH": "/home/u/.local/bin:/usr/bin",
        "SSH_AUTH_SOCK": "/run/agent.sock",
        "GIT_TERMINAL_PROMPT": "1",
    }
    policy = None if transport == "none" else _policy("ls")

    result, _ = _run(
        ["ls"], spawn, tmp_path, transport=transport, policy=policy, environment=environment
    )

    assert result.status == 0
    env = spawn.calls[0]["env"]
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["HOME"] == "/home/u"
    assert env["PATH"] == "/home/u/.local/bin:/usr/bin"
    assert env["SSH_AUTH_SOCK"] == "/run/agent.sock"
    if transport != "none":
        assert env["JAILBEE_REMOTE_SESSION"] == "1"
        assert env["JAILBEE_REMOTE_TRANSPORT"] == transport


@pytest.mark.parametrize(
    "argv",
    [
        ["shell", "a"],
        ["tmux", "a"],
        ["apps", "run", "gimp", "a"],
        ["ide", "a"],
        ["orphan", "tmux", "a"],
        ["orphan", "shell", "a"],
    ],
)
def test_attach_style_is_never_spawned(argv: list[str], tmp_path: Path) -> None:
    spawn = Spawns()
    assert runner.is_attach_style(argv)
    result, _ = _run(argv, spawn, tmp_path, transport="none")
    assert result.refused and spawn.calls == []


def test_ordinary_actions_are_not_attach_style() -> None:
    assert not runner.is_attach_style(["ls", "--all"])
    assert not runner.is_attach_style(["git", "pull", "x"])


def test_prompt_relay_output_and_exit_status(tmp_path: Path) -> None:
    spawn, audit = Spawns([_confirm("Sure?"), _confirm("Really?")], exit_code=3), []
    seen: list[str] = []

    def handler(p: Prompt) -> Any:
        seen.append(p.question)
        return p.question == "Sure?"

    result, out = _run(
        ["ls"], spawn, tmp_path, policy=_policy("ls"), on_prompt=handler, audit=audit
    )
    assert result.status == 3 and not result.ok
    assert seen == ["Sure?", "Really?"]
    assert [a.__dict__["value"] for a in spawn.child.answers] == [True, False]  # type: ignore[union-attr]  # test: child exists after spawn
    assert "".join(out) == "alku ä\nvastaukset=2\n"
    assert audit[0]["outcome"] == "exit:3"


def test_handler_cancel_reaches_the_child_as_cancel(tmp_path: Path) -> None:
    spawn = Spawns([_confirm()])
    result, _ = _run(["ls"], spawn, tmp_path, policy=_policy("ls"), on_prompt=lambda p: None)
    assert result.status == 0
    assert type(spawn.child.answers[0]).__name__ == "Cancel"  # type: ignore[union-attr]  # test: child exists after spawn


def test_handler_exception_kills_child_and_is_audited(tmp_path: Path) -> None:
    spawn, audit = Spawns([_confirm()]), []

    def boom(p: Prompt) -> Any:
        raise RuntimeError("ui died")

    with pytest.raises(RuntimeError):
        _run(["ls"], spawn, tmp_path, policy=_policy("ls"), on_prompt=boom, audit=audit)
    assert spawn.child.killed  # type: ignore[union-attr]  # test: child exists after spawn
    assert audit[0]["outcome"] == "error"


def test_handler_exception_survives_child_already_gone(tmp_path: Path) -> None:
    class GoneChild(FakeChild):
        def kill(self) -> None:
            raise ProcessLookupError()

    def spawn(argv: Any, *, cwd: Path, env: Any, prompt_sock: socket.socket) -> GoneChild:
        return GoneChild(prompt_sock, [_confirm()], 0)

    def boom(p: Prompt) -> Any:
        raise KeyboardInterrupt("original")

    with pytest.raises(KeyboardInterrupt, match="original"):
        runner.run_action(
            ["ls"],
            transport="none",
            policy=None,
            cwd=tmp_path,
            on_prompt=boom,
            on_output=lambda _: None,
            spawn=spawn,
        )


def test_spawn_failure_is_reported(tmp_path: Path) -> None:
    def failing(argv: Any, **kw: Any) -> Any:
        kw["prompt_sock"].close()
        raise FileNotFoundError("nope")

    out: list[str] = []
    result = runner.run_action(
        ["ls"],
        transport="none",
        policy=None,
        cwd=tmp_path,
        on_prompt=lambda p: True,
        on_output=out.append,
        spawn=failing,
    )
    assert result.error == "nope" and result.status is None


def test_local_transport_is_not_audited_and_gets_address_flags(tmp_path: Path) -> None:
    spawn, audit = Spawns(), []
    _run(["ls"], spawn, tmp_path, transport="none", audit=audit)
    assert audit == []
    out: list[str] = []
    runner.run_action(
        ["ls"],
        transport="none",
        policy=None,
        cwd=tmp_path,
        on_prompt=lambda p: True,
        on_output=out.append,
        address_flags=["--config", "/r/c.yaml"],
        spawn=spawn,
    )
    assert spawn.calls[-1]["argv"][-3:] == ["ls", "--config", "/r/c.yaml"]


def test_remote_child_carries_transport_markers(tmp_path: Path) -> None:
    spawn = Spawns()
    _run(["ls"], spawn, tmp_path, policy=_policy("ls"))
    env = spawn.calls[0]["env"]
    assert env["JAILBEE_REMOTE_TRANSPORT"] == "web"
    assert env["JAILBEE_REMOTE_SESSION"] == "1"
    assert env["JAILBEE_REMOTE_RESTRICTED"] == "1"


def test_default_audit_is_jsonl_without_arguments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    out: list[str] = []
    runner.run_action(
        ["destroy", "secret-container", "--force"],
        transport="web",
        policy=_policy("ls"),
        cwd=tmp_path,
        on_prompt=lambda p: True,
        on_output=out.append,
        client="phone",
        spawn=Spawns(),
    )
    path = tmp_path / "state" / "jailbee" / "audit" / "remote-actions.jsonl"
    text = path.read_text()
    (rec,) = [json.loads(line) for line in text.splitlines()]
    assert rec["client"] == "phone" and rec["outcome"] == "refused"
    assert "secret-container" not in text and "--force" not in text
    assert path.stat().st_mode & 0o777 == 0o600


def test_real_child_asks_through_the_channel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real subprocess: JAILBEE_PROMPT_FD reaches it and ask_confirm is relayed."""
    code = (
        "from jailbee.prompting import ask_confirm\n"
        "print('answer', ask_confirm('Proceed?', default=False))\n"
        "raise SystemExit(7)\n"
    )
    real = runner.popen_spawn
    monkeypatch.setattr(runner, "cli_argv", lambda argv: [sys.executable, "-c", code])
    questions: list[str] = []

    def handler(p: Prompt) -> Any:
        questions.append(p.question)
        return True

    out: list[str] = []
    result = runner.run_action(
        ["ls"],
        transport="none",
        policy=None,
        cwd=tmp_path,
        on_prompt=handler,
        on_output=out.append,
        spawn=real,
    )
    assert questions == ["Proceed?"]
    assert result.status == 7
    assert "answer True" in "".join(out)


def test_bulk_child_progress_keeps_output_boundaries_in_pipe_order(tmp_path, monkeypatch):
    code = """
import os
import subprocess
import sys
from jailbee.dashboard.member_progress import member_output
print('plan')
with member_output('alpha-one'):
    print('one before')
    sys.stdout.flush()
    subprocess.run([sys.executable, '-c', 'import os; os.write(2, b"one child")'], check=True)
with member_output('alpha-two') as member:
    os.write(1, 'two café\\n'.encode())
    member.fail()
print('summary')
"""
    monkeypatch.setattr(runner, "cli_argv", lambda argv: [sys.executable, "-c", code])
    output = []
    events = []
    result = runner.run_action(
        ["git", "pull", "alpha-one", "alpha-two"],
        transport="none",
        policy=None,
        cwd=tmp_path,
        on_prompt=lambda prompt: None,
        on_output=output.append,
        on_member=events.append,
        members=("alpha-one", "alpha-two"),
    )
    assert result.status == 0
    assert "".join(output) == "plan\none before\none childtwo café\nsummary\n"
    assert [(event.name, event.state) for event in events if event.state] == [
        ("alpha-one", "running"),
        ("alpha-one", "done"),
        ("alpha-two", "running"),
        ("alpha-two", "failed"),
    ]
    assert (
        "".join(event.output for event in events if event.name == "alpha-one")
        == "one before\none child"
    )
    assert "".join(event.output for event in events if event.name == "alpha-two") == "two café\n"


@pytest.mark.parametrize("answer", [False, True])
@pytest.mark.parametrize("stopped_container", [False, True])
def test_local_repo_removal_confirms_over_the_runner_channel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: bool, stopped_container: bool
) -> None:
    # Use the real CLI and inherited prompt socket. Stub only the host inventory
    # and deletion at the command boundary so the test cannot touch Incus.
    code = """
import os
from pathlib import Path
from jailbee import cli, entry, lifecycle, repo_remove
from jailbee.config import Config

cfg = Config(container_prefix='demo')
containers = ['demo-one'] if os.environ['FIXTURE_STOPPED_CONTAINER'] == '1' else []
plan = repo_remove.RemovalPlan('demo', cfg, containers, [], [], [], [], None, {}, [], [], [])
repo_remove.plan_removal = lambda *args, **kwargs: plan
cli._refuse_if_agent_running_in_repo = lambda *args, **kwargs: []
lifecycle.list_containers = lambda *args, **kwargs: [
    lifecycle.ContainerInfo(name, 'Stopped', None, None, None) for name in containers
]
def remove(*args, **kwargs):
    Path('removed').touch()
    return []
repo_remove.execute_removal = remove
entry.main()
"""
    monkeypatch.setattr(runner, "cli_argv", lambda argv: [sys.executable, "-c", code, *argv])
    monkeypatch.delenv("JAILBEE_NONINTERACTIVE", raising=False)
    monkeypatch.setenv("JAILBEE_CONTEXT", "host")
    monkeypatch.setenv("FIXTURE_STOPPED_CONTAINER", str(int(stopped_container)))
    monkeypatch.setenv("COLUMNS", "88")
    prompts: list[Prompt] = []
    output: list[str] = []

    def reply(prompt: Prompt) -> bool:
        prompts.append(prompt)
        return answer

    result = runner.run_action(
        ["repo", "rm", "demo"],
        transport="none",
        policy=None,
        cwd=tmp_path,
        on_prompt=reply,
        on_output=output.append,
        address_flags=["--config", str(tmp_path / "config.yaml")],
    )
    assert [(p.kind, p.question) for p in prompts] == [("confirm", "Remove repository demo?")], (
        "".join(output)
    )
    assert result.status == (0 if answer else 1), "".join(output)
    assert (tmp_path / "removed").exists() is answer


def test_job_log_follower_exits_if_action_host_disappears(tmp_path):
    import select

    from tests.load_env import scaled

    # Use the runner's inherited socket and the real CLI against a live job row.
    # The marker lets the first poll finish only after the parent socket closes.
    code = """
import os
import time
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from sqlmodel import Session

from jailbee import background, cli, entry, jobs
from jailbee.config import Config
from jailbee.db import get_engine

cli._load_or_exit = lambda _: Config(container_prefix='demo')
Path('worker.log').write_text('worker output\\n')
with Session(get_engine()) as session:
    background.start_job(session, container_name='demo-one', container_prefix='demo',
                         branch=None, pid=os.getpid(), log_path='worker.log', now=datetime.now(UTC))

slept = False
def sleep(_seconds):
    global slept
    assert not slept, 'follower kept polling without its action host'
    slept = True
    Path('following').touch()
    deadline = time.monotonic() + float(os.environ['TEST_WAIT'])
    while not Path('host-gone').exists():
        assert time.monotonic() < deadline, 'test did not disconnect the action host'
        time.sleep(0.01)

jobs.follow_log = partial(jobs.follow_log, sleep=sleep)
entry.main()
"""
    parent, child_sock = socket.socketpair()
    child = runner.popen_spawn(
        [sys.executable, "-c", code, "job", "log", "--follow", "one"],
        cwd=tmp_path,
        env={
            **os.environ,
            "JAILBEE_CONTEXT": "host",
            "XDG_STATE_HOME": str(tmp_path / "state"),
            "TEST_WAIT": str(scaled(10)),
            "COLUMNS": "88",
        },
        prompt_sock=child_sock,
    )
    try:
        from tests.test_state_client import _until

        _until((tmp_path / "following").exists, timeout=scaled(10))
        parent.close()
        (tmp_path / "host-gone").touch()
        assert child.stdout is not None
        poller = select.poll()
        poller.register(child.stdout, 0)  # Wait for the pipe to close, not for log bytes.
        assert poller.poll(int(scaled(10) * 1000)), "log follower did not exit"
        output = child.stdout.read()
        assert child.wait() == 0, output.decode()
        assert output == b"worker output\n"
    finally:
        parent.close()
        try:
            child.kill()
        except ProcessLookupError:
            pass
        child.wait()
        if child.stdout is not None:
            child.stdout.close()


def test_interrupt_runs_python_finally_cleanup(tmp_path):
    import select

    parent, child_sock = socket.socketpair()
    marker = tmp_path / "cleanup"
    code = (
        "import pathlib, sys, time\n"
        "try:\n"
        " print('ready', flush=True)\n"
        " while True: time.sleep(1)\n"
        "finally:\n"
        " pathlib.Path(sys.argv[1]).write_text('cleaned')\n"
    )
    child = runner.popen_spawn(
        [sys.executable, "-c", code, str(marker)],
        cwd=tmp_path,
        env=os.environ,
        prompt_sock=child_sock,
    )
    try:
        assert child.stdout is not None
        assert select.select([child.stdout], [], [], 10)[0]
        assert child.stdout.readline() == b"ready\n"
        child.kill()
        child.wait()
        assert marker.read_text() == "cleaned"
    finally:
        parent.close()
        if child.stdout is not None:
            child.stdout.close()


@pytest.mark.parametrize("ignore", [False, True])
def test_interrupt_gives_child_a_chance_to_exit(tmp_path, ignore):
    import select
    import signal

    parent, child_sock = socket.socketpair()
    handler = "signal.SIG_IGN" if ignore else "lambda *_: sys.exit(0)"
    code = (
        "import signal, sys, time\n"
        f"signal.signal(signal.SIGINT, {handler})\n"
        "print('ready', flush=True)\n"
        "while True: time.sleep(1)\n"
    )
    child = runner.popen_spawn(
        [sys.executable, "-c", code], cwd=tmp_path, env=os.environ, prompt_sock=child_sock
    )
    try:
        assert child.stdout is not None
        assert select.select([child.stdout], [], [], 10)[0]
        assert child.stdout.readline() == b"ready\n"
        child.kill()
        assert child.wait() == (-signal.SIGKILL if ignore else 0)
    finally:
        parent.close()
        if child.stdout is not None:
            child.stdout.close()


def test_cancellation_stops_child_and_descendant(tmp_path):
    import select
    import time

    parent, child_sock = socket.socketpair()
    code = (
        "import subprocess, sys, time\n"
        "p = subprocess.Popen([sys.executable, '-c', "
        "\"import time; print('ready', flush=True); time.sleep(60)\"], "
        "stdout=subprocess.PIPE)\n"
        "assert p.stdout.readline() == b'ready\\n'\n"
        "print(p.pid, flush=True)\n"
        "time.sleep(60)\n"
    )
    child = runner.popen_spawn(
        [sys.executable, "-c", code], cwd=tmp_path, env=os.environ, prompt_sock=child_sock
    )
    descendant = None
    try:
        assert child.stdout is not None
        assert select.select([child.stdout], [], [], 10)[0]
        descendant = int(child.stdout.readline())
        child.kill()
        child.wait()
        assert select.select([child.stdout], [], [], 3)[0]
        child.stdout.read()
        deadline = time.monotonic() + 5
        while True:
            try:
                status = Path(f"/proc/{descendant}/stat").read_text()
            except (FileNotFoundError, ProcessLookupError):
                status = None
            if status is None or status.split(") ", 1)[1][0] == "Z":
                break
            assert time.monotonic() < deadline, "descendant survived interruption"
            time.sleep(0.05)
        descendant = None
    finally:
        if descendant is not None:
            try:
                os.kill(descendant, 9)
            except ProcessLookupError:
                pass
        try:
            child.kill()
        except ProcessLookupError:
            pass
        parent.close()
        if child.stdout is not None:
            child.stdout.close()


def test_run_actions_runs_each_in_order_with_headers_and_stops_at_a_refusal(tmp_path):
    calls: list[list[str]] = []

    def fake(argv, *, cwd, on_output, **common):
        calls.append(list(argv))
        on_output(f"out {argv[-1]}\n")
        if argv[-1] == "b":
            return runner.RunResult(refused="not allowed here")
        return runner.RunResult(status=0)

    runs = [runner.ActionRun(["git", "pull", n], tmp_path) for n in ("a", "b", "c")]
    outcome = runner.run_actions(runs, run=fake, transport="none", policy=None)

    assert calls == [["git", "pull", "a"], ["git", "pull", "b"]]  # "c" never started
    assert [r.refused for r in outcome.results] == [None, "not allowed here"]
    # Headers name the command, never its arguments (container names).
    assert outcome.output == "── jailbee git pull ──\nout a\n── jailbee git pull ──\nout b\n"


def test_run_actions_a_single_run_has_no_header_and_a_failed_exit_does_not_stop_the_rest(tmp_path):
    seen: list[str] = []

    def fake(argv, *, cwd, on_output, **common):
        seen.append(argv[-1])
        return runner.RunResult(status=1)

    one = runner.run_actions([runner.ActionRun(["ls"], tmp_path)], run=fake)
    assert "──" not in one.output
    two = runner.run_actions(
        [runner.ActionRun(["ls", "x"], tmp_path), runner.ActionRun(["ls", "y"], tmp_path)], run=fake
    )
    assert seen[-2:] == ["x", "y"] and len(two.results) == 2


def test_run_actions_keeps_each_runs_own_output_apart(tmp_path):
    def fake(argv, *, cwd, on_output, **common):
        on_output(f"out {argv[-1]}\n")
        on_output("more\n")
        return runner.RunResult(status=0)

    runs = [runner.ActionRun(["git", "pull", n], tmp_path) for n in ("a", "b")]
    outcome = runner.run_actions(runs, run=fake)

    # One text per run, without the batch headers, in run order.
    assert outcome.outputs == ["out a\nmore\n", "out b\nmore\n"]


def test_run_actions_caps_stored_output_to_a_tail_with_a_marker(tmp_path):
    big = "x" * 1000 + "\n"

    def fake(argv, *, cwd, on_output, **common):
        for _ in range(500):
            on_output(big)
        on_output("THE END\n")
        return runner.RunResult(status=0)

    outcome = runner.run_actions([runner.ActionRun(["ls"], tmp_path)], run=fake)

    (own,) = outcome.outputs
    assert len(own) < 200_000 and own.endswith("THE END\n")
    assert "earlier output dropped" in own
    assert len(outcome.output) < 200_000 and "earlier output dropped" in outcome.output


class _Heard:
    def __init__(self) -> None:
        self.events: list[tuple] = []

    def output(self, index: int, chunk: str) -> None:
        self.events.append(("out", index, chunk))

    def question(self, index: int, asking: bool) -> None:
        self.events.append(("ask", index, asking))


def test_run_actions_progress_hears_chunks_and_questions_with_the_run_index(tmp_path):
    def fake(argv, *, cwd, on_output, on_prompt, **common):
        on_output(f"one {argv[-1]}\n")
        on_prompt("question")
        on_output(f"two {argv[-1]}\n")
        return runner.RunResult(status=0)

    heard = _Heard()
    runs = [runner.ActionRun(["merge", n], tmp_path) for n in ("a", "b")]
    runner.run_actions(runs, run=fake, progress=heard, on_prompt=lambda _p: True)

    assert heard.events == [
        ("out", 0, "one a\n"),
        ("ask", 0, True),
        ("ask", 0, False),
        ("out", 0, "two a\n"),
        ("out", 1, "one b\n"),
        ("ask", 1, True),
        ("ask", 1, False),
        ("out", 1, "two b\n"),
    ]


def test_run_actions_progress_sees_a_question_close_when_the_handler_raises(tmp_path):
    def fake(argv, *, cwd, on_output, on_prompt, **common):
        on_prompt("question")
        return runner.RunResult(status=0)

    def boom(_p):
        raise RuntimeError("ui gone")

    heard = _Heard()
    runner.run_actions(
        [runner.ActionRun(["merge"], tmp_path)], run=fake, progress=heard, on_prompt=boom
    )

    assert heard.events == [("ask", 0, True), ("ask", 0, False), ("out", 0, "\nui gone\n")]


def test_a_hosted_run_ends_when_its_command_exits_despite_a_daemon_it_left(tmp_path: Path) -> None:
    """#210 rule-out: the state service's runner does not wait on descendants.

    The command adopts the prompt channel as the CLI entry does, starts a
    detached helper that inherits its stdout (a daemon, or the `_new-worker`
    shape) and exits. The run is over then: the channel fd never reaches the
    helper, and the output pipe is drained for a bounded time only.
    """
    import signal
    import time

    from jailbee.dashboard import runner

    pid_file = tmp_path / "daemon.pid"
    code = (
        "import pathlib, subprocess, sys\n"
        "from jailbee import prompting\n"
        "prompting.adopt_channel()\n"
        "daemon = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],"
        " stdin=subprocess.DEVNULL, start_new_session=True)\n"
        "pathlib.Path(sys.argv[1]).write_text(str(daemon.pid))\n"
        "print('handed over', flush=True)\n"
    )

    def spawn(_argv: Any, *, cwd: Path, env: Any, prompt_sock: socket.socket) -> Any:
        argv = [sys.executable, "-c", code, str(pid_file)]
        return runner.popen_spawn(argv, cwd=cwd, env=env, prompt_sock=prompt_sock)

    output: list[str] = []
    started = time.monotonic()
    try:
        result = runner.run_action(
            ["new", "--background", "--", "feat-x", "dev"],
            transport="none",
            policy=None,
            cwd=tmp_path,
            on_prompt=lambda _p: None,
            on_output=output.append,
            spawn=spawn,
        )
        assert result.status == 0
        assert time.monotonic() - started < 10.0
        assert "handed over" in "".join(output)
    finally:
        if pid_file.exists():
            os.kill(int(pid_file.read_text()), signal.SIGKILL)


def test_non_bulk_runner_removes_stale_member_marker(tmp_path: Path) -> None:
    from jailbee.dashboard.member_progress import MARKER_ENV

    spawn = Spawns()
    result, _ = _run(["ls"], spawn, tmp_path, transport="none", environment={MARKER_ENV: "stale"})
    assert result.status == 0
    assert MARKER_ENV not in spawn.calls[0]["env"]
