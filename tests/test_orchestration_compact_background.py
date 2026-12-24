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
        for log in self.subagents.iterdir():
            log.unlink()
        # The process tree besides the inbox monitor: command shells, and anything else.
        self.commands: int | None = (not case.startswith("subagent")) + self.agent_calls(case, SAFE)
        self.foreign: list[object] | None = None
        self.mono += 1

    def agent_calls(self, case: str, label: str) -> int:
        """Write the subagent's own transcript; how many commands it is waiting for."""
        if not self.pending:
            return 0
        source = FIXTURES / f"{case}.agent.jsonl"
        if source.exists():
            lines = source.read_text(encoding="utf-8").splitlines()
            records = [json.loads(line) for line in lines[: self.seen[label]["agent_records"]]]
        else:  # Not retained: the recipe has it wait in a single command.
            records = [self.turn.bash(self.now, "bash hold.sh S", "toolu_S")]
        log = self.subagents / "agent-a0000000000000001.jsonl"
        log.write_text("")
        append(log, records)
        blocks = [
            block
            for r in records
            if isinstance((r.get("message") or {}).get("content"), list)
            for block in r["message"]["content"]
        ]
        calls = {b["id"] for b in blocks if b["type"] == "tool_use" and b["name"] == "Bash"}
        return len(calls - {b["tool_use_id"] for b in blocks if b["type"] == "tool_result"})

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
        """Claude Code carries out `/compact`, exactly as recorded."""
        self.mono += 2
        for record in self.compaction:
            if record.get("subtype") == "compact_boundary":
                record["logicalParentUuid"] = self.end["uuid"]
        self.write(self.compaction)

    def execute(self, container: str, cmd: list[str], **kwargs: object) -> str:
        reply = super().execute(container, cmd, **kwargs)
        if container != self.target or not reply.startswith("{"):
            return reply
        alone = self.commands == 0
        blocker = None if alone else ["opaque Claude command wrapper", "bash", 77]
        return json.dumps(
            {
                **json.loads(reply),
                "waiters_only": alone,
                "processes_clear": False,
                "process_snapshot": "[]" if alone else None,
                "process_blocker": self.foreign or blocker,
                "commands": self.commands,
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
    (note,) = _notes(watch)
    return note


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
    bash = not case.startswith("subagent")
    watch.commands = bash + watch.agent_calls(case, RESUMED)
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


def _monitor(watch: ReplayWatch) -> None:
    """The agent starts a Monitor of its own before it sends the checkpoint."""
    tool = {"type": "tool_use", "id": "toolu_mon", "name": "Monitor"}
    start = watch.turn.assistant(watch.now, {**tool, "input": {"command": "tail -F app.log"}})
    result = watch.turn.result(watch.now, "toolu_mon", "started")
    result["toolUseResult"] = {"taskId": "bmonitor1", "timeoutMs": 0, "persistent": True}
    append(watch.transcript, [start, result])
    watch.commands = (watch.commands or 0) + 1


BLOCKERS: dict[str, tuple[Callable[[ReplayWatch], object], str]] = {
    "workflow": (lambda w: w.pending.update(pendingWorkflowCount=2), "workflow still running (2)"),
    "remote": (
        lambda w: w.pending.update(pendingRemoteTaskCount=1),
        "unrecognised background work (pendingRemoteTaskCount) still running (1)",
    ),
    "count": (lambda w: w.pending.update(pendingWorkflowCount="?"), "unreadable"),
    "monitor": (_monitor, "a Monitor that is not the inbox monitor is running"),
    "shell": (
        lambda w: setattr(w, "commands", w.commands + 1),
        "not a known background Bash command",
    ),
    "process": (
        lambda w: (
            setattr(w, "commands", None),
            setattr(w, "foreign", ["unrecognised process", "node", 78]),
        ),
        "busy: unrecognised process `node` (pid 78)",
    ),
    "unknown": (lambda w: setattr(w, "commands", None), "process state unknown"),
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
    watch.commands = 0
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
            watch.commands, watch.foreign = None, ["unrecognised process", "node", 78]

    probes = _at_second_probe(watch, spoil)
    _advance(watch)
    assert len(probes) == 2
    assert watch.turns == typed == (["/compact"] if submitted else [])
    watch.commands, watch.foreign = 1, None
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
    watch.commands = 0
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
    watch.commands = 0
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
    watch.commands = 0  # Between two commands of its own.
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
