"""Checkpoints with background work alive: what the broker types, restarts and says.

Each test replays a recorded Claude Code session (docs/manual-testing.md, "Background
work across /compact") around a checkpoint, and counts the actual pane input and restarts.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.test_orchestration_broker import Rig
from tests.test_orchestration_socket_send import (
    CompactWatch,
    _advance,
    _checkpoint_policy,
    _notes,
)
from tests.transcript_turns import Record, append

FIXTURES = Path(__file__).parent / "fixtures" / "transcripts" / "claude-compact-survival"
OBSERVATIONS = json.loads((FIXTURES / "observations.json").read_text(encoding="utf-8"))
SAFE, BOUNDARY = "safe prompt", "boundary observed"
RESUMED = "before continuation, work still running"
STEPS = ["subagent-steps", "both-steps", "subagent-stream", "both-stream"]

both_roles = pytest.mark.parametrize("self_target", [False, True])


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    # The recorded work is older, by the real clock, than the age at which it is presumed gone.
    monkeypatch.setattr("jailbee.transcripts.claude.BACKGROUND_STALE_AFTER", timedelta.max)
    return Rig(tmp_path, monkeypatch)


class ReplayWatch(CompactWatch):
    """A recorded session whose agent sends a checkpoint once its background work runs."""

    def __init__(
        self,
        rig: Rig,
        monkeypatch: pytest.MonkeyPatch,
        case: str,
        *,
        self_target: bool,
        version: str = "2.1.357",
        action: str = "compact",
    ) -> None:
        super().__init__(rig, monkeypatch, self_target=self_target)
        both = {"action": "off", "self_action": action} if self_target else {"action": action}
        _checkpoint_policy(rig, timeout="45s", **both)
        self.version = version
        lines = (FIXTURES / f"{case}.jsonl").read_text(encoding="utf-8").splitlines()
        records = [json.loads(line) for line in lines]
        self.seen = {o["label"]: o for o in OBSERVATIONS[case]}
        safe = self.seen[SAFE]["records"]
        # With a snapshot that a working subagent may add before the continuation.
        compacted = self.seen.get(RESUMED, self.seen[BOUNDARY])
        self.compaction = records[safe : compacted["records"]]
        end = max(i for i, r in enumerate(records[:safe]) if r.get("subtype") == "turn_duration")
        self.pending = {k: v for k, v in records[end].items() if k.startswith("pending")}
        # What was written at rest comes after the turn that sends the checkpoint.
        self.at_rest = records[end + 1 : safe]
        self.transcript.write_text("")
        self.write(records[: end + 1])
        self.subagents = self.transcript.with_suffix("") / "subagents"
        launches = [r.get("toolUseResult") for r in records[:safe]]
        self.agent_id = next((x["agentId"] for x in launches if x and "agentId" in x), None)
        for log in self.subagents.iterdir():
            log.unlink()
        # The process tree besides the inbox monitor: command shells, and anything else.
        self.bash = [] if case.startswith("subagent") else [["b00000000", False]]
        self.shells: list[list[object]] | None = self.bash + self.agent_calls(case, SAFE)
        self.foreign: list[object] | None = None
        self.mono += 1

    def agent_calls(self, case: str, label: str) -> list[list[object]]:
        """Write the subagent's own transcript; the shells of the commands it waits for."""
        if self.agent_id is None:
            return []
        source = FIXTURES / f"{case}.agent.jsonl"
        if source.exists():
            lines = source.read_text(encoding="utf-8").splitlines()
            records = [json.loads(line) for line in lines[: self.seen[label]["agent_records"]]]
        else:  # Not retained: the recipe has it wait in a single command.
            records = [self.turn.bash(self.now, "bash hold.sh S", "toolu_S")]
        self.log = log = self.subagents / f"agent-{self.agent_id}.jsonl"
        log.write_text("")
        append(log, records)
        blocks = [
            block
            for r in records
            if isinstance((r.get("message") or {}).get("content"), list)
            for block in r["message"]["content"]
        ]
        calls = {b["id"] for b in blocks if b["type"] == "tool_use" and b["name"] == "Bash"}
        calls -= {b["tool_use_id"] for b in blocks if b["type"] == "tool_result"}
        return [[f"bforeground{n}", False] for n in range(len(calls))]

    def write(self, records: list[Record]) -> None:
        """Append recorded records as if the last of them were written now."""
        times = [datetime.fromisoformat(r["timestamp"]) for r in records if "timestamp" in r]
        shift = self.now - max(times)
        moved = [dict(record) for record in records]
        for record in moved:
            if "timestamp" in record:
                at = datetime.fromisoformat(record["timestamp"]) + shift
                record["timestamp"] = at.isoformat()
            if "version" in record:
                record["version"] = self.version
        append(self.transcript, moved)

    def end_turn(self) -> None:
        """End the checkpoint's turn as recorded: the count of subagents, then records at rest."""
        if not self.in_turn:
            return
        self.in_turn = False
        records = self.turn.end(self.now)
        self.end = next(r for r in records if r.get("subtype") == "turn_duration")
        self.end.update(self.pending)
        self.write([*records, *self.at_rest])

    def compact(self) -> None:
        """Claude Code carries out `/compact`, exactly as recorded, in the recorded time."""
        times = [r["timestamp"] for r in self.compaction if "timestamp" in r]
        echo = next(r for r in self.compaction if "<command-name>" in str(r.get("message")))
        took = datetime.fromisoformat(max(times)) - datetime.fromisoformat(echo["timestamp"])
        self.mono += took.total_seconds() + 1
        for record in self.compaction:
            if record.get("subtype") == "compact_boundary":
                record["logicalParentUuid"] = self.end["uuid"]
        self.write(self.compaction)

    def execute(self, container: str, cmd: list[str], **kwargs: object) -> str:
        reply = super().execute(container, cmd, **kwargs)
        if container != self.target or not reply.startswith("{"):
            return reply
        alone = self.shells == []
        blocker = None if alone else ["opaque Claude command wrapper", "bash", 77]
        return json.dumps(
            {
                **json.loads(reply),
                "waiters_only": alone,
                "processes_clear": False,
                "process_snapshot": "[]" if alone else None,
                "process_blocker": self.foreign or blocker,
                "commands": self.shells,
                "foreign_process": self.foreign,
            }
        )

    def rest(self, state: str = "shell") -> None:
        self.end_turn()
        self.state(state)


@pytest.fixture
def restarts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every agent restart that got past its checks, of a child or of the orchestrator."""
    from jailbee import agent_input
    from jailbee.orchestration import agent_session

    done: list[str] = []

    def relaunch(*args: object, **kwargs: object) -> None:
        done.append("child")

    def restart(*args: object, before_restart: Callable[[], Any], **kwargs: object) -> object:
        if (refusal := before_restart()) is not None:
            return refusal
        done.append("self")
        return agent_input.RestartOutcome("restarted", "restarted")

    monkeypatch.setattr(agent_session, "relaunch", relaunch)
    monkeypatch.setattr(agent_input, "restart_session", restart)
    monkeypatch.setattr("jailbee.initial_prompt.prompt_problem", lambda *a: None)
    monkeypatch.setattr("jailbee.orchestration.actions.live_job_kind", lambda name: None)
    return done


def _expire(watch: ReplayWatch) -> str:
    """Let the start limit pass; what the agent is then told."""
    for _ in range(4):
        _advance(watch, 20)
    notes = _notes(watch)
    assert len(notes) == 1, watch.turns
    return notes[0]


@both_roles
@pytest.mark.parametrize("case", ["bash-after", "subagent-after", "both-after", *STEPS])
def test_compaction_and_continuation_go_on_beside_running_work(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, restarts: list[str], self_target: bool, case: str
) -> None:
    watch = ReplayWatch(rig, monkeypatch, case, self_target=self_target)
    watch.checkpoint("Wait for the build.")
    _advance(watch)
    assert watch.turns == []  # The turn that sent it is still open.
    watch.rest(watch.seen[SAFE]["status"])
    _advance(watch)
    assert watch.turns == ["/compact"]
    watch.compact()
    watch.shells = watch.bash + watch.agent_calls(case, RESUMED)
    watch.state(watch.seen[RESUMED]["status"])
    _advance(watch)
    assert len(watch.turns) == 2 and "«Wait for the build.»" in watch.turns[1]
    assert watch.calls.count("submit") == 2
    assert restarts == [] and _notes(watch) == []
    for _ in range(5):
        _advance(watch, 20)
    assert len(watch.turns) == 2


@both_roles
@pytest.mark.parametrize("submitted", [False, True])
@pytest.mark.parametrize("case", ["subagent-after", "both-stream"])
def test_a_subagent_about_to_report_back_holds_the_input(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    restarts: list[str],
    self_target: bool,
    submitted: bool,
    case: str,
) -> None:
    watch = ReplayWatch(rig, monkeypatch, case, self_target=self_target)
    watch.checkpoint()
    watch.rest("busy")
    if submitted:
        _advance(watch)
        watch.compact()
    typed = list(watch.turns)
    # Its last turn end still counts the subagent, but the session no longer waits for it.
    watch.state("shell")
    for _ in range(3):
        _advance(watch)
    assert watch.turns == typed == (["/compact"] if submitted else [])
    if submitted:
        watch.state("busy")
        _advance(watch, 5)
        assert len(watch.turns) == 2  # Nothing else was in the way.
    else:
        assert "about to report back" in _expire(watch)
        assert watch.turns == []
    assert restarts == []


def _shell(watch: ReplayWatch, task: str | None) -> None:
    assert watch.shells is not None
    watch.shells = [*watch.shells, [task, False]]


def _monitor(watch: ReplayWatch, command: str = "tail -F app.log") -> None:
    """The agent starts a Monitor of its own before it sends the checkpoint."""
    tool = {"type": "tool_use", "id": "toolu_mon", "name": "Monitor"}
    start = watch.turn.assistant(watch.now, {**tool, "input": {"command": command}})
    result = watch.turn.result(watch.now, "toolu_mon", "started")
    result["toolUseResult"] = {"taskId": "bmonitor1", "timeoutMs": 0, "persistent": True}
    append(watch.transcript, [start, result])
    _shell(watch, None)


def _launch(watch: ReplayWatch, tool: str, result: Record, text: str = "started") -> None:
    """A tool call that leaves something running, answered with `result`."""
    call = {"type": "tool_use", "id": "toolu_other", "name": tool, "input": {}}
    answer = watch.turn.result(watch.now, "toolu_other", text)
    answer["toolUseResult"] = result
    append(watch.transcript, [watch.turn.assistant(watch.now, call), answer])


def _ended(watch: ReplayWatch, task: str) -> None:
    text = f"<task-notification>\n<task-id>{task}</task-id>\n<status>completed</status>"
    append(
        watch.transcript,
        [{**watch.turn.user(watch.now, text), "origin": {"kind": "task-notification"}}],
    )


def _socket_monitor(watch: ReplayWatch) -> None:
    """A Monitor without any process: Claude Code itself holds the WebSocket."""
    tool = {"type": "tool_use", "id": "toolu_ws", "name": "Monitor"}
    start = watch.turn.assistant(watch.now, {**tool, "input": {"ws": {"url": "wss://x"}}})
    result = watch.turn.result(watch.now, "toolu_ws", "started")
    result["toolUseResult"] = {"taskId": "bsocket01", "timeoutMs": 0, "persistent": True}
    append(watch.transcript, [start, result])


BLOCKERS: dict[str, tuple[Callable[[ReplayWatch], object], str]] = {
    "workflow": (lambda w: w.pending.update(pendingWorkflowCount=2), "workflow still running (2)"),
    "remote": (
        lambda w: w.pending.update(pendingRemoteTaskCount=1),
        "unrecognised background work (pendingRemoteTaskCount) still running (1)",
    ),
    "remote agent": (
        lambda w: _launch(w, "Agent", {"status": "remote_launched", "taskId": "r1"}),
        "remote task still running",
    ),
    "teammate": (
        lambda w: _launch(w, "Agent", {"status": "teammate_spawned", "agent_id": "t@x"}),
        "unrecognised task (teammate_spawned) still running",
    ),
    "async skill": (
        lambda w: _launch(w, "Skill", {"status": "async_launched", "agentId": "s1"}),
        "unrecognised task (async_launched) still running",
    ),
    "mcp": (
        lambda w: _launch(
            w, "mcp__db__dump", {}, 'MCP tool "dump" was moved to the background as task m1. Go on.'
        ),
        "MCP task still running",
    ),
    "socket": (_socket_monitor, "a Monitor that is not the inbox monitor is running"),
    "count": (lambda w: w.pending.update(pendingWorkflowCount="?"), "unreadable"),
    "monitor": (_monitor, "a Monitor that is not the inbox monitor is running"),
    "shell": (
        lambda w: _shell(w, None),
        "not a known background Bash command",
    ),
    "process": (
        lambda w: (
            setattr(w, "shells", None),
            setattr(w, "foreign", ["unrecognised process", "node", 78]),
        ),
        "busy: unrecognised process `node` (pid 78)",
    ),
    "unknown": (lambda w: setattr(w, "shells", None), "process state unknown"),
}


@both_roles
@pytest.mark.parametrize("case", ["bash-after", "both-after"])
@pytest.mark.parametrize("blocker", BLOCKERS)
def test_work_that_is_neither_bash_nor_subagent_stops_the_compaction(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    restarts: list[str],
    self_target: bool,
    case: str,
    blocker: str,
) -> None:
    watch = ReplayWatch(rig, monkeypatch, case, self_target=self_target)
    arrange, reason = BLOCKERS[blocker]
    arrange(watch)
    watch.checkpoint()
    watch.rest(watch.seen[SAFE]["status"])
    assert reason in _expire(watch)
    assert (watch.turns, restarts) == ([], [])


def test_a_command_without_a_record_stops_the_compaction(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = ReplayWatch(rig, monkeypatch, "bash-after", self_target=False)
    watch.shells = [["bunknown0", False]]  # As many as are on record, but another one.
    watch.checkpoint()
    watch.rest()
    assert "not a known background Bash command" in _expire(watch)
    assert watch.turns == []


def test_no_shell_is_needed_to_refuse_a_monitor_or_a_remote_task(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = ReplayWatch(rig, monkeypatch, "subagent-steps", self_target=False)
    _socket_monitor(watch)
    watch.shells = []
    watch.checkpoint()
    watch.rest("busy")
    assert "a Monitor that is not the inbox monitor is running" in _expire(watch)
    assert watch.turns == []


@pytest.mark.parametrize("tool", ["Agent", "mcp__db__dump"])
def test_a_finished_remote_or_mcp_task_blocks_nothing(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    watch = ReplayWatch(rig, monkeypatch, "bash-after", self_target=False)
    text = 'MCP tool "dump" started server-side task r1. It was moved to the background as task r1.'
    _launch(watch, tool, {"status": "remote_launched", "taskId": "r1"}, text)
    _ended(watch, "r1")
    watch.checkpoint()
    watch.rest()
    _advance(watch)
    assert watch.turns == ["/compact"]


def _bash(watch: ReplayWatch, call: str, **fields: object) -> Record:
    tool = {"type": "tool_use", "id": call, "name": "Bash"}
    return watch.turn.assistant(watch.now, {**tool, "input": {"command": "serve", **fields}})


def _in_background(watch: ReplayWatch, task: str) -> list[Record]:
    call = f"toolu_{task}"
    started = watch.turn.result(watch.now, call, "started")
    started["toolUseResult"] = {"backgroundTaskId": task}
    return [_bash(watch, call, run_in_background=True), started]


def _stale_main_bash(watch: ReplayWatch) -> None:
    """The end of an earlier command was never recorded; an unknown shell runs."""
    append(watch.transcript, _in_background(watch, "bstale000"))
    _shell(watch, "bunknown0")


def _command_of_a_working_subagent(watch: ReplayWatch) -> None:
    append(watch.log, _in_background(watch, "bserver00"))
    _shell(watch, "bserver00")


def _the_same_beside_a_stopped_one(watch: ReplayWatch) -> None:
    """A subagent stopped in the middle of a command leaves its call open for good."""
    append(watch.subagents / "agent-adead.jsonl", [_bash(watch, "toolu_dead")])
    _command_of_a_working_subagent(watch)


def _command_of_a_finished_subagent(watch: ReplayWatch) -> None:
    """It takes the place of the command that the working subagent waits for."""
    append(watch.subagents / "agent-adone.jsonl", _in_background(watch, "bserver00"))
    watch.shells = [*watch.bash, ["bserver00", False]]


def _command_just_put_in_the_background(watch: ReplayWatch) -> None:
    append(watch.log, [_bash(watch, "toolu_new", run_in_background=True)])
    _shell(watch, "bserver00")


def _monitor_of_a_subagent(watch: ReplayWatch) -> None:
    _shell(watch, None)


def _finished_main_bash(watch: ReplayWatch) -> None:
    """On record as finished, yet its shell runs where the subagent's command should."""
    append(watch.transcript, _in_background(watch, "bended000"))
    _ended(watch, "bended000")
    watch.shells = [*watch.bash, ["bended000", False]]


UNMATCHED: dict[str, tuple[Callable[[ReplayWatch], object], str]] = {
    "stale main bash": (_stale_main_bash, "the transcripts do not tell which commands"),
    "finished main bash": (_finished_main_bash, "not a known background Bash command"),
    "subagent's own": (_command_of_a_working_subagent, "a subagent's own background command"),
    "stopped subagent": (_the_same_beside_a_stopped_one, "a subagent's own background command"),
    "finished subagent": (_command_of_a_finished_subagent, "a subagent's own background command"),
    "just started": (_command_just_put_in_the_background, "do not tell which commands"),
    "subagent's monitor": (_monitor_of_a_subagent, "not a known background Bash command"),
}


@pytest.mark.parametrize("case", ["subagent-after", "both-after"])
@pytest.mark.parametrize("unmatched", UNMATCHED)
def test_a_shell_is_matched_to_its_own_record_and_not_counted(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, case: str, unmatched: str
) -> None:
    watch = ReplayWatch(rig, monkeypatch, case, self_target=False)
    arrange, reason = UNMATCHED[unmatched]
    arrange(watch)
    watch.checkpoint()
    watch.rest("busy")
    assert reason in _expire(watch)
    assert watch.turns == []


@pytest.mark.parametrize("recorded", [True, False])
def test_an_inbox_monitor_in_an_opaque_shell_is_known_by_its_record(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, recorded: bool
) -> None:
    watch = ReplayWatch(rig, monkeypatch, "bash-after", self_target=False)
    if recorded:
        _monitor(watch, "jailbee inbox follow")
    watch.shells = [*watch.bash, [None, True]]  # A waiter is all that runs in it.
    watch.checkpoint()
    watch.rest()
    _advance(watch)
    assert watch.turns == (["/compact"] if recorded else [])


def _second_subagent(watch: ReplayWatch, final: Record) -> None:
    """Launched like the recorded one; `final` is the last record it wrote itself."""
    call = {"type": "tool_use", "id": "toolu_two", "name": "Agent", "input": {"prompt": "x"}}
    result = watch.turn.result(watch.now, "toolu_two", "Async agent launched.\nagentId: atwo")
    result["toolUseResult"] = {"status": "async_launched", "agentId": "atwo", "isAsync": True}
    append(watch.transcript, [watch.turn.assistant(watch.now, call), result])
    append(watch.subagents / "agent-atwo.jsonl", [final])
    watch.pending["pendingBackgroundAgentCount"] = 2


def _stopping(record: Record, reason: str | None) -> Record:
    record["message"]["stop_reason"] = reason
    return record


@both_roles
@pytest.mark.parametrize("finished", [False, True])
def test_a_finished_subagent_is_noticed_beside_a_working_one(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, finished: bool
) -> None:
    watch = ReplayWatch(rig, monkeypatch, "subagent-steps", self_target=self_target)
    text = watch.turn.text(watch.now, "Done.")
    _second_subagent(watch, _stopping(text, "end_turn" if finished else "tool_use"))
    watch.checkpoint()
    watch.rest("busy")
    if finished:
        assert "about to report back" in _expire(watch)
        assert watch.turns == []
    else:
        _advance(watch)
        assert watch.turns == ["/compact"]


@pytest.mark.parametrize("submitted", [False, True])
@pytest.mark.parametrize("case", ["subagent-stream", "both-stream"])
def test_the_only_subagent_is_known_to_have_finished_while_the_status_lags(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, case: str, submitted: bool
) -> None:
    watch = ReplayWatch(rig, monkeypatch, case, self_target=False)
    watch.checkpoint()
    watch.rest("busy")
    if submitted:
        _advance(watch)
        watch.compact()
    typed = list(watch.turns)
    watch.agent_calls(case, "before continuation after wake-up")  # Through its last answer.
    watch.shells = watch.bash
    for _ in range(3):
        _advance(watch)
    assert watch.turns == typed == (["/compact"] if submitted else [])


@pytest.mark.parametrize("change", ["count", "log"])
def test_a_running_subagent_that_cannot_be_identified_refuses(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    watch = ReplayWatch(rig, monkeypatch, "subagent-after", self_target=False)
    if change == "count":
        watch.pending["pendingBackgroundAgentCount"] = 2
    else:
        watch.log.write_text("{}\n")
    watch.checkpoint()
    watch.rest("busy")
    assert "the running subagents cannot be identified" in _expire(watch)
    assert watch.turns == []


@both_roles
@pytest.mark.parametrize("case", ["bash-after", "both-after"])
@pytest.mark.parametrize("version", ["2.1.356", "2.2.400", "3.1.357", "2.1.357-beta.1"])
def test_another_claude_version_gets_the_strict_check(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    restarts: list[str],
    self_target: bool,
    case: str,
    version: str,
) -> None:
    watch = ReplayWatch(rig, monkeypatch, case, self_target=self_target, version=version)
    watch.checkpoint()
    watch.rest()
    assert "busy: opaque Claude command wrapper `bash` (pid 77)" in _expire(watch)
    assert (watch.turns, restarts) == ([], [])


@both_roles
def test_a_later_patch_release_counts_as_verified(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = ReplayWatch(rig, monkeypatch, "bash-after", self_target=self_target, version="2.1.358")
    watch.checkpoint()
    watch.rest()
    _advance(watch)
    assert watch.turns == ["/compact"]


@both_roles
@pytest.mark.parametrize("state", ["waiting", "busy"])
def test_a_dialog_or_a_busy_session_takes_no_command(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, state: str
) -> None:
    watch = ReplayWatch(rig, monkeypatch, "bash-after", self_target=self_target)
    watch.checkpoint()
    watch.rest(state)
    for _ in range(3):
        _advance(watch)
    assert watch.turns == []
    watch.state("shell")
    _advance(watch)
    assert watch.turns == ["/compact"]


@both_roles
@pytest.mark.parametrize("case", ["bash-after", "subagent-after"])
def test_an_unanswered_dialog_is_named(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, restarts: list[str], self_target: bool, case: str
) -> None:
    watch = ReplayWatch(rig, monkeypatch, case, self_target=self_target)
    watch.checkpoint()
    watch.rest("waiting")
    assert "session state is waiting" in _expire(watch)
    assert (watch.turns, restarts) == ([], [])


@both_roles
def test_a_finished_command_is_new_work_unlike_a_running_one(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, restarts: list[str], self_target: bool
) -> None:
    watch = ReplayWatch(rig, monkeypatch, "bash-during", self_target=self_target)
    watch.checkpoint()
    watch.rest()
    watch.write([r for r in watch.compaction if r.get("operation") == "enqueue"])
    watch.shells = []
    assert "newer work took over" in _expire(watch)
    assert (watch.turns, restarts) == ([], [])


def _at_second_probe(watch: ReplayWatch, change: Callable[[], object]) -> list[int]:
    """Run `change` before the look inside that is made with the pane locked."""
    probes: list[int] = []

    def execute(container: str, cmd: list[str], **kwargs: object) -> str:
        if container == watch.target and cmd[-1] in ("--background", str(watch.start)):
            probes.append(1)
            if len(probes) == 2:
                change()
        return watch.execute(container, cmd, **kwargs)

    watch.rig.incus.exec.side_effect = execute
    return probes


@both_roles
@pytest.mark.parametrize("submitted", [False, True])
@pytest.mark.parametrize("change", ["process", "dialog"])
def test_the_prompt_is_checked_again_with_the_pane_locked(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, submitted: bool, change: str
) -> None:
    watch = ReplayWatch(rig, monkeypatch, "bash-after", self_target=self_target)
    watch.checkpoint()
    watch.rest()
    if submitted:
        _advance(watch)
        watch.compact()
    typed = list(watch.turns)

    def spoil() -> None:
        if change == "dialog":
            watch.state("waiting")
        else:
            watch.shells, watch.foreign = None, ["unrecognised process", "node", 78]

    probes = _at_second_probe(watch, spoil)
    _advance(watch)
    assert len(probes) == 2
    assert watch.turns == typed == (["/compact"] if submitted else [])
    watch.shells, watch.foreign = watch.bash, None
    watch.state("shell")
    _advance(watch, 5)
    assert len(watch.turns) == len(typed) + 1  # Nothing else was in the way.


@both_roles
@pytest.mark.parametrize("case", ["bash-during", "race", "subagent-during", "both-during"])
def test_no_continuation_while_a_notification_is_about_to_start_a_turn(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, restarts: list[str], self_target: bool, case: str
) -> None:
    # At the boundary the queue is already empty and no turn is visible yet.
    watch = ReplayWatch(rig, monkeypatch, case, self_target=self_target)
    watch.checkpoint()
    watch.rest(watch.seen[SAFE]["status"])
    _advance(watch)
    assert watch.turns == ["/compact"]
    records = watch.compaction
    end = next(i for i, r in enumerate(records) if r.get("subtype") == "compact_boundary")
    woken = next((i for i, r in enumerate(records) if r.get("origin")), len(records))
    operations = [r["operation"] for r in records[:end] if "operation" in r]
    assert (operations[0], operations[-1]) == ("enqueue", "dequeue")
    watch.compaction = records[:woken]
    watch.compact()
    watch.shells = []
    for state in ("shell", "busy"):  # Both were seen here.
        watch.state(state)
        for _ in range(3):
            _advance(watch)
    assert (watch.turns, restarts) == (["/compact"], [])


@both_roles
def test_a_fresh_restart_still_waits_for_a_running_bash(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, restarts: list[str], self_target: bool
) -> None:
    watch = ReplayWatch(rig, monkeypatch, "bash-after", self_target=self_target, action="fresh")
    watch.checkpoint()
    watch.rest()
    for _ in range(3):
        _advance(watch)
    assert (watch.turns, restarts) == ([], [])
    watch.shells = []
    _advance(watch, 5)
    assert (watch.turns, restarts) == ([], ["self" if self_target else "child"])


@both_roles
@pytest.mark.parametrize("state", ["busy", "shell"])
@pytest.mark.parametrize("case", ["subagent-after", "subagent-steps"])
def test_a_fresh_restart_still_refuses_a_running_subagent(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    restarts: list[str],
    self_target: bool,
    case: str,
    state: str,
) -> None:
    watch = ReplayWatch(rig, monkeypatch, case, self_target=self_target, action="fresh")
    watch.shells = []  # Between two commands of its own.
    watch.checkpoint()
    watch.rest(state)
    note = _expire(watch)
    assert ("session state is busy" if state == "busy" else "subagents running") in note
    assert (watch.turns, restarts) == ([], [])


@both_roles
def test_a_blocked_fresh_restart_names_the_command_and_never_compacts(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, restarts: list[str], self_target: bool
) -> None:
    watch = ReplayWatch(rig, monkeypatch, "bash-after", self_target=self_target, action="fresh")
    watch.checkpoint()
    watch.rest()
    assert "busy: opaque Claude command wrapper `bash` (pid 77)" in _expire(watch)
    assert (watch.turns, restarts) == ([], [])


@both_roles
@pytest.mark.parametrize("submitted", [False, True])
def test_a_process_that_replaced_the_agent_with_the_pane_locked_is_told_nothing(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, submitted: bool
) -> None:
    """The same session in a new process, after `send` has identified the old one."""
    watch = ReplayWatch(rig, monkeypatch, "bash-after", self_target=self_target)
    watch.checkpoint()
    watch.rest()
    if submitted:
        _advance(watch)
        watch.compact()
    typed = list(watch.turns)

    probes = _at_second_probe(watch, lambda: watch.state("shell", start=456))
    _advance(watch)
    assert len(probes) == 2
    assert watch.turns == typed == (["/compact"] if submitted else [])
