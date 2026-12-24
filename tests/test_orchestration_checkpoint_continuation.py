"""After a submitted `/compact`: which continuation is typed, when, and what is reported instead.

Everything is counted at the agent's pane, its inbox and the orchestrator's events. The
sessions are recorded ones (docs/manual-testing.md, "Background work across /compact").
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from jailbee import agent_input
from jailbee.incus import IncusError
from jailbee.orchestration import checkpoint_compact, labels
from tests.test_orchestration_broker import Rig
from tests.test_orchestration_compact_background import SAFE, ReplayWatch, _at_second_probe
from tests.test_orchestration_socket_send import _advance, _checkpoint_policy, _new_work, _orch
from tests.transcript_turns import Record, append

both_roles = pytest.mark.parametrize("self_target", [False, True])
DURING = ["bash-during", "race", "subagent-during", "both-during"]
NOTE = "Run the last test."


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    monkeypatch.setattr("jailbee.transcripts.claude.BACKGROUND_STALE_AFTER", timedelta.max)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    return Rig(tmp_path, monkeypatch)


def _submitted(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, case: str = "bash-after", *, self_target: bool
) -> ReplayWatch:
    """An agent whose `/compact` has just been typed; it has 45 seconds to complete."""
    watch = ReplayWatch(rig, monkeypatch, case, self_target=self_target)
    if case == "queued-input":
        watch.shells = []  # Recorded without background work.
    watch.checkpoint(NOTE)
    watch.rest(watch.seen[SAFE]["status"])
    _advance(watch)
    assert watch.turns == ["/compact"]
    watch.events()
    return watch


def _said(watch: ReplayWatch) -> list[str]:
    """What the broker wrote to the agent's inbox besides its request."""
    bodies = [str(alert["body"]) for alert in watch.alerts()]
    return [body for body in bodies if "Answer request" not in body]


def _events(watch: ReplayWatch) -> list[dict[str, object]]:
    return [e for e in watch.events() if str(e["kind"]).startswith("checkpoint")]


def _settle(watch: ReplayWatch) -> None:
    """Long after every deadline, with rounds and checks: nothing more may be typed."""
    for _ in range(4):
        _advance(watch, 20)
        watch.sample()


def _continued(watch: ReplayWatch) -> bool:
    typed = watch.turns[1:]
    assert len(typed) <= 1 and watch.calls.count("submit") == len(watch.turns)
    return bool(typed) and f"«{NOTE}»" in typed[0] and "branch feature/test" in typed[0]


# -- the continuation ------------------------------------------------------------


@both_roles
def test_continuation_follows_in_the_next_check_and_only_once(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    """#279: no round, reply or notification is needed for it."""
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    _advance(watch)
    assert watch.turns == ["/compact"]
    watch.compact()
    _advance(watch)
    assert _continued(watch)
    (applied,) = _events(watch)
    assert (applied["kind"], applied["outcome"]) == ("checkpoint-applied", "done")
    _settle(watch)
    assert len(watch.turns) == 2 and _said(watch) == [] and _events(watch) == []


@both_roles
def test_a_session_at_rest_with_less_context_is_no_completion(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    for _ in range(4):
        _advance(watch, 10)
        watch.sample(10_000)
    assert watch.turns == ["/compact"] and _events(watch) == []
    _advance(watch, 5)
    (failed,) = _events(watch)
    assert (failed["kind"], failed["stage"], failed["uncertain"]) == (
        "checkpoint-failed",
        "completion",
        True,
    )
    assert "timed out waiting for compaction to finish" in str(failed["detail"])
    (note,) = _said(watch)
    assert "If your context was compacted" in note and f"«{NOTE}»" in note
    watch.compact()  # Too late: nobody waits for it any more.
    _settle(watch)
    assert watch.turns == ["/compact"] and len(_said(watch)) == 1


@both_roles
def test_completion_found_by_the_check_at_the_deadline_still_continues(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    watch.compact()
    watch.mono += 60
    _advance(watch)
    assert _continued(watch)
    assert [e["kind"] for e in _events(watch)] == ["checkpoint-applied"]


def _foreign(watch: ReplayWatch, how: str) -> None:
    for record in watch.compaction:
        if how == "automatic" and record.get("subtype") == "compact_boundary":
            record["compactMetadata"] = {**record["compactMetadata"], "trigger": "auto"}
        text = str((record.get("message") or {}).get("content"))
        if how == "manual" and "<command-args>" in text:
            record["message"]["content"] = text.replace(
                "<command-args>", "<command-args>keep the plan"
            )


@both_roles
@pytest.mark.parametrize("how", ["automatic", "manual"])
def test_a_compaction_by_someone_else_ends_it_silently(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, how: str
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    _foreign(watch, how)
    watch.compact()
    _advance(watch)
    _settle(watch)
    assert watch.turns == ["/compact"]
    assert _said(watch) == [] and _events(watch) == []


# -- a command that fails ----------------------------------------------------------


REFUSALS = [
    ("stdout", "Not enough messages to compact."),
    ("stdout", "Compaction canceled."),
    ("stderr", "Error during compaction: API Error: Connection dropped (ECONNRESET)."),
]


def _refuse(watch: ReplayWatch, stream: str = "stdout", said: str = REFUSALS[0][1]) -> None:
    records = watch.turn.local_command(watch.now, "/compact", said, stream=stream, refused=True)
    append(watch.transcript, records)


@both_roles
@pytest.mark.parametrize(("stream", "said"), REFUSALS)
def test_a_failed_compact_ends_at_once_and_hands_over_the_note(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, stream: str, said: str
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    _refuse(watch, stream, said)
    _advance(watch)
    (failed,) = _events(watch)
    assert (failed["kind"], failed["stage"], failed["uncertain"]) == (
        "checkpoint-failed",
        "completion",
        False,
    )
    assert failed["detail"] == said.rstrip(".")
    (note,) = _said(watch)
    assert f"compaction for your checkpoint failed ({said.rstrip('.')})" in note
    assert "was not compacted" in note
    assert f"«{NOTE}»" in note and "branch feature/test" in note
    _settle(watch)
    assert watch.turns == ["/compact"] and len(_said(watch)) == 1 and _events(watch) == []


@both_roles
@pytest.mark.parametrize("kind", ["message", "inbox"])
def test_a_failed_compact_says_nothing_to_an_agent_with_newer_work(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, kind: str
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    _refuse(watch)
    _new_work(watch, kind)
    _advance(watch)
    assert [e["kind"] for e in _events(watch)] == ["checkpoint-failed"]
    _settle(watch)
    assert watch.turns == ["/compact"] and _said(watch) == []


@both_roles
def test_a_failed_compact_is_named_when_the_action_was_turned_off(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    _refuse(watch, *REFUSALS[2])
    _turn_off(watch, "off", self_target)
    watch.sample()
    (note,) = _said(watch)
    assert "compaction for your checkpoint failed (Error during compaction" in note


@both_roles
def test_the_users_compact_after_our_failed_one_is_never_continued(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    _refuse(watch)
    watch.compact()
    _advance(watch)
    _settle(watch)
    assert watch.turns == ["/compact"] and _said(watch) == [] and _events(watch) == []


@both_roles
def test_grant_lost_before_the_confirmation_hands_over_the_note(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    _turn_off(watch, "grant", self_target)
    _settle(watch)
    (note,) = _said(watch)
    assert "If your context was compacted" in note and f"«{NOTE}»" in note
    assert watch.turns == ["/compact"]


@pytest.mark.parametrize("failed", [False, True])
@pytest.mark.parametrize(
    ("key", "value"), [(labels.STATE, labels.STATE_DONE), (labels.SPAWNED_BY, "proj-other")]
)
def test_an_unconfirmed_end_says_nothing_to_a_child_that_is_done_or_has_a_new_owner(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, key: str, value: str, failed: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=False)
    real = rig.incus.config_get_checked.side_effect
    rig.incus.config_get_checked.side_effect = lambda name, field: (
        value if (name, field) == ("proj-kid", key) else real(name, field)
    )
    if failed:
        _refuse(watch)
    else:
        watch.mono += 60
    _advance(watch)
    assert [e["stage"] for e in _events(watch)] == ["completion"]
    assert _said(watch) == []


# -- a clock that is set back --------------------------------------------------------


def _set_back(watch: ReplayWatch, seconds: float) -> None:
    """The compaction's records carry times from before the step."""
    lines = watch.transcript.read_text().splitlines()
    records = [json.loads(line) for line in lines]
    end = max(i for i, r in enumerate(records) if r.get("subtype") == "turn_duration")
    for record in records[end + 1 :]:
        if "timestamp" in record:
            at = datetime.fromisoformat(record["timestamp"]) - timedelta(seconds=seconds)
            record["timestamp"] = at.isoformat()
    watch.transcript.write_text("".join(json.dumps(r) + "\n" for r in records))


@both_roles
def test_a_large_clock_step_does_not_delay_the_continuation(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    watch.compact()
    _set_back(watch, 3600)
    _advance(watch)
    assert _continued(watch) and _said(watch) == []


@both_roles
def test_a_small_clock_step_is_an_uncertain_end_with_a_note(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    """The records cannot tell it from the same command that the user typed a moment before."""
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    watch.compact()
    lines = [json.loads(line) for line in watch.transcript.read_text().splitlines()]
    end = max(
        datetime.fromisoformat(r["timestamp"]) for r in lines if r.get("subtype") == "turn_duration"
    )
    for record in lines:
        if "<command-name>" in str((record.get("message") or {}).get("content")):
            record["timestamp"] = end.isoformat()
    watch.transcript.write_text("".join(json.dumps(r) + "\n" for r in lines))
    _advance(watch)
    assert watch.turns == ["/compact"] and _events(watch) == []
    _settle(watch)
    (failed,) = _events(watch)
    assert (failed["stage"], failed["uncertain"]) == ("completion", True)
    assert watch.turns == ["/compact"] and len(_said(watch)) == 1


# -- newer work ------------------------------------------------------------------


@both_roles
@pytest.mark.parametrize("text", ["/context", "/model opus", None])
def test_a_queued_local_command_does_not_replace_the_continuation(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, text: str | None
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    end = next(i for i, r in enumerate(watch.compaction) if r.get("subtype") == "compact_boundary")
    at = datetime.fromisoformat(watch.compaction[end]["timestamp"])
    queued = [watch.turn.queue(at, "enqueue", text), watch.turn.queue(at, "dequeue")]
    watch.compaction[end:end] = queued
    watch.compact()
    _advance(watch)
    assert watch.turns == ["/compact"] and _events(watch) == []  # Its own record is to come.
    ran = watch.turn.local_command(watch.now, text or "/context", queued=True)
    append(watch.transcript, ran)
    _advance(watch)
    assert _continued(watch)
    assert [e["kind"] for e in _events(watch)] == ["checkpoint-applied"]
    _settle(watch)
    assert len(watch.turns) == 2 and _said(watch) == []


@both_roles
def test_our_own_compact_from_the_queue_does_not_hold_the_continuation(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    queued = [watch.turn.queue(watch.now, "enqueue"), watch.turn.queue(watch.now, "dequeue")]
    append(watch.transcript, queued)
    watch.compact()
    _advance(watch)
    assert _continued(watch) and _said(watch) == []


@both_roles
def test_a_local_command_after_the_compaction_does_not_hold_the_continuation(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    watch.compact()
    append(watch.transcript, watch.turn.local_command(watch.now, "/model opus"))
    _advance(watch)
    assert _continued(watch) and _said(watch) == []


@both_roles
@pytest.mark.parametrize("text", ["Do this instead.", None])
def test_input_taken_back_for_editing_holds_the_continuation_until_the_note(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, text: str | None
) -> None:
    """It is in the input box again: a paste would be sent together with it."""
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    queued = [
        watch.turn.queue(watch.now, "enqueue", text),
        watch.turn.queue(watch.now, "popAll", text),
    ]
    append(watch.transcript, queued)
    watch.compact()
    _advance(watch)
    assert watch.turns == ["/compact"] and _events(watch) == []
    _settle(watch)
    (failed,) = _events(watch)
    assert failed["stage"] == "continuation" and len(_said(watch)) == 1
    assert watch.turns == ["/compact"]


@both_roles
@pytest.mark.parametrize("case", DURING)
def test_a_woken_turn_takes_over_and_counts_as_success(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, case: str
) -> None:
    """The notification was dequeued, but nothing shows the turn that it starts yet."""
    watch = _submitted(rig, monkeypatch, case, self_target=self_target)
    end = next(i for i, r in enumerate(watch.compaction) if r.get("subtype") == "compact_boundary")
    woken = next((i for i, r in enumerate(watch.compaction) if r.get("origin")), None)
    watch.compaction = watch.compaction[:woken]
    assert any(r.get("operation") == "dequeue" for r in watch.compaction[:end])
    watch.compact()
    watch.shells = []
    watch.state("shell")
    _advance(watch)
    (applied,) = _events(watch)
    assert (applied["kind"], applied["outcome"]) == ("checkpoint-applied", "done")
    assert "newer input was queued" in str(applied["detail"])
    append(watch.transcript, watch.turn.end(watch.now))  # That turn is over, too.
    _settle(watch)
    assert watch.turns == ["/compact"] and _said(watch) == [] and _events(watch) == []


@both_roles
@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("kind", ["message", "queued", "background", "tool", "turn", "inbox"])
def test_newer_work_suppresses_the_continuation_for_good(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, when: str, kind: str
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    if when == "before":
        _new_work(watch, kind)
        _advance(watch)
        assert _events(watch) == []  # The compaction itself is still to be confirmed.
    watch.compact()
    if when == "after":
        _new_work(watch, kind)
    if kind != "inbox":  # Nothing but the inbox itself shows that one yet.
        append(watch.transcript, watch.turn.end(watch.now))  # At rest before the next look.
    _advance(watch)
    (applied,) = _events(watch)
    assert (applied["kind"], applied["outcome"]) == ("checkpoint-applied", "done")
    assert "no continuation was sent" in str(applied["detail"])
    _settle(watch)
    assert watch.turns == ["/compact"] and _said(watch) == [] and _events(watch) == []


@both_roles
def test_newer_work_without_a_confirmed_compaction_is_reported(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    _new_work(watch, "message")
    _advance(watch, 46)
    (failed,) = _events(watch)
    assert (failed["kind"], failed["stage"]) == ("checkpoint-failed", "completion")
    _settle(watch)
    assert watch.turns == ["/compact"] and _said(watch) == []


@both_roles
def test_an_agent_at_work_that_is_not_identified_in_time_is_no_failure(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    watch.compact()
    _new_work(watch, "message")
    monkeypatch.setattr(agent_input, "live_sessions", lambda *args: [])
    monkeypatch.setattr("jailbee.orchestration.agent_watch.probe_live_session", lambda *a: None)
    _advance(watch)
    assert _events(watch) == []
    watch.mono += 60
    _advance(watch)
    assert [e["kind"] for e in _events(watch)] == ["checkpoint-applied"]
    assert watch.turns == ["/compact"] and _said(watch) == []


@both_roles
@pytest.mark.parametrize("kind", ["message", "queued", "background", "inbox"])
def test_work_that_arrives_with_the_pane_locked_still_wins(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, kind: str
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    watch.compact()
    look = checkpoint_compact.progress
    looks: list[int] = []

    def late(*args: Any) -> object:
        looks.append(1)
        if len(looks) == 2:  # After every other check, right before the paste.
            _new_work(watch, kind)
        return look(*args)

    monkeypatch.setattr(checkpoint_compact, "progress", late)
    _advance(watch)
    assert len(looks) == 2
    assert watch.turns == ["/compact"]
    (applied,) = _events(watch)
    assert "no continuation was sent" in str(applied.get("detail"))
    _settle(watch)
    assert watch.turns == ["/compact"] and _said(watch) == []


@both_roles
def test_work_that_arrives_during_the_paste_does_not_repeat_it(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    watch.compact()

    def paste(*args: Any, **kwargs: Any) -> str:
        _new_work(watch, "queued")
        return watch.load_buffer(*args, **kwargs)

    rig.incus.exec_with_input.side_effect = paste
    _advance(watch)
    _settle(watch)
    assert _continued(watch)


@both_roles
def test_input_without_its_text_holds_the_continuation_until_it_is_known(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, "queued-input", self_target=self_target)
    message = next(i for i, r in enumerate(watch.compaction) if r.get("promptSource") == "queued")
    rest, watch.compaction = watch.compaction[message:], watch.compaction[:message]
    watch.compact()
    _advance(watch)
    assert watch.turns == ["/compact"] and _events(watch) == []
    watch.write(rest)
    _advance(watch)
    (applied,) = _events(watch)
    assert "a newer turn started" in str(applied["detail"])
    _settle(watch)
    assert watch.turns == ["/compact"] and _said(watch) == []


@both_roles
@pytest.mark.parametrize("sign", ["queue", "snapshot"])
def test_signs_of_a_coming_turn_hold_the_continuation_under_the_strict_check_too(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, sign: str
) -> None:
    """An older version without subagent logs: its idle check reads no turn end at all."""
    watch = ReplayWatch(
        rig, monkeypatch, "queued-input", self_target=self_target, version="2.1.356"
    )
    watch.shells = []
    watch.subagents.rmdir()
    watch.checkpoint(NOTE)
    watch.rest()
    _advance(watch)
    assert watch.turns == ["/compact"]
    message = next(i for i, r in enumerate(watch.compaction) if r.get("promptSource") == "queued")
    assert watch.compaction[message - 1]["type"] == "file-history-snapshot"
    records = watch.compaction[:message]
    if sign == "queue":
        watch.compaction = records[:-1]
    else:
        watch.compaction = [r for r in records if r["type"] != "queue-operation"]
    watch.compact()
    watch.state("shell")
    for _ in range(3):
        _advance(watch, 5)
    assert watch.turns == ["/compact"] and _events(watch) == []


# -- a continuation that fails ---------------------------------------------------


@both_roles
def test_continuation_that_was_not_typed_is_tried_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    watch.compact()
    rig.incus.exec_with_input.side_effect = IncusError("load-buffer failed")
    _advance(watch)
    assert watch.turns == ["/compact"] and _events(watch) == []
    rig.incus.exec_with_input.side_effect = watch.load_buffer
    _advance(watch, 5)
    assert _continued(watch) and _said(watch) == []


@both_roles
def test_continuation_that_is_never_typed_reaches_the_agent_as_a_note(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    watch.compact()
    rig.incus.exec_with_input.side_effect = IncusError("load-buffer failed")
    for _ in range(5):
        _advance(watch, 10)
    (failed,) = _events(watch)
    assert (failed["kind"], failed["stage"], failed["uncertain"]) == (
        "checkpoint-failed",
        "continuation",
        False,
    )
    assert "load-buffer failed" in str(failed["detail"])
    (note,) = _said(watch)
    assert "Your context was compacted" in note
    assert f"«{NOTE}»" in note and "branch feature/test" in note
    rig.incus.exec_with_input.side_effect = watch.load_buffer
    _settle(watch)
    assert watch.turns == ["/compact"] and len(_said(watch)) == 1


@both_roles
@pytest.mark.parametrize("error", [IncusError("no answer"), OSError("no client")])
def test_continuation_that_may_have_arrived_is_uncertain_and_never_repeated(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, error: Exception
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    watch.compact()

    def lose_answer(container: str, cmd: list[str], **kwargs: object) -> str:
        if "paste-buffer" in cmd[-1]:
            raise error
        return watch.execute(container, cmd, **kwargs)

    rig.incus.exec.side_effect = lose_answer
    _advance(watch)
    (failed,) = _events(watch)
    assert (failed["kind"], failed["stage"], failed["uncertain"]) == (
        "checkpoint-failed",
        "continuation",
        True,
    )
    rig.incus.exec.side_effect = watch.execute
    _settle(watch)
    assert len(watch.turns) == 2 and _said(watch) == []


@both_roles
def test_a_replaced_agent_gets_no_continuation(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    watch.compact()
    watch.state("shell", start=456)
    _advance(watch)
    (failed,) = _events(watch)
    assert (failed["stage"], failed["uncertain"]) == ("continuation", False)
    assert "agent session changed" in str(failed["detail"])
    _settle(watch)
    assert watch.turns == ["/compact"] and _said(watch) == []


def test_failures_to_start_name_their_stage(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    watch = ReplayWatch(rig, monkeypatch, "bash-after", self_target=False)
    watch.checkpoint(NOTE)
    for _ in range(4):
        _advance(watch, 20)
    (failed,) = [e for e in _events(watch) if e["kind"] == "checkpoint-failed"]
    assert failed["stage"] == "start"


@both_roles
def test_uncertain_start_hands_over_the_note_in_words_that_fit_both_cases(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = ReplayWatch(rig, monkeypatch, "bash-after", self_target=self_target)
    watch.checkpoint(NOTE)
    watch.rest()
    watch.events()

    def lose_answer(container: str, cmd: list[str], **kwargs: object) -> str:
        if "paste-buffer" in cmd[-1]:
            raise IncusError("no answer")
        return watch.execute(container, cmd, **kwargs)

    rig.incus.exec.side_effect = lose_answer
    _advance(watch)
    (failed,) = _events(watch)
    assert (failed["stage"], failed["uncertain"]) == ("start", True)
    (note,) = _said(watch)
    assert "If your context was compacted" in note and f"«{NOTE}»" in note
    assert "Otherwise continue the work in this session" in note


@both_roles
def test_a_transcript_that_is_gone_after_the_confirmation_still_hands_over_the_note(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    watch.compact()
    rig.incus.exec_with_input.side_effect = IncusError("load-buffer failed")
    _advance(watch)
    watch.transcript.unlink()
    _settle(watch)
    (failed,) = _events(watch)
    assert (failed["stage"], failed["uncertain"]) == ("continuation", False)
    (note,) = _said(watch)
    assert "Your context was compacted" in note


@both_roles
@pytest.mark.parametrize("submitted", [False, True])
def test_an_agent_replaced_right_before_the_paste_gets_no_input(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, submitted: bool
) -> None:
    if submitted:
        watch = _submitted(rig, monkeypatch, self_target=self_target)
        watch.compact()
    else:
        watch = ReplayWatch(rig, monkeypatch, "bash-after", self_target=self_target)
        watch.checkpoint(NOTE)
        watch.rest()
    typed = list(watch.turns)
    send = agent_input.send
    swapped: list[int] = []

    def swap(*args: Any, **kwargs: Any) -> object:
        swapped.append(1)
        watch.state("shell", start=456)
        return send(*args, **kwargs)

    monkeypatch.setattr(agent_input, "send", swap)
    _advance(watch)
    assert swapped and watch.turns == typed


# -- an action that is turned off after the command --------------------------------


def _turn_off(watch: ReplayWatch, change: str, self_target: bool) -> None:
    if change == "grant":
        watch.orch["config"][labels.GRANT] = _orch()["config"][labels.GRANT]
    else:
        key = "self_action" if self_target else "action"
        _checkpoint_policy(watch.rig, **{"action": "off", key: change})


@both_roles
@pytest.mark.parametrize("change", ["off", "none", "fresh"])
@pytest.mark.parametrize("compacted", [False, True])
def test_action_turned_off_after_the_command_hands_over_the_note(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, change: str, compacted: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    _turn_off(watch, change, self_target)
    if compacted:
        watch.compact()
    watch.sample()
    (note,) = _said(watch)
    assert "the checkpoint action changed" in note
    assert f"«{NOTE}»" in note and "branch feature/test" in note
    assert ("Your context was compacted" in note) is compacted
    assert ("If your context was compacted" in note) is not compacted
    if not compacted:
        watch.compact()
    _settle(watch)
    assert watch.turns == ["/compact"] and len(_said(watch)) == 1


@both_roles
def test_grant_lost_after_the_command_hands_over_the_note(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    _turn_off(watch, "grant", self_target)
    watch.compact()
    _advance(watch)
    (degraded,) = _events(watch)
    assert (degraded["outcome"], degraded["stage"]) == ("degraded", "continuation")
    (note,) = _said(watch)
    assert "not in the current grant" in note and f"«{NOTE}»" in note
    _settle(watch)
    assert watch.turns == ["/compact"] and len(_said(watch)) == 1


def _automatic(watch: ReplayWatch) -> None:
    _foreign(watch, "automatic")
    watch.compact()


@both_roles
@pytest.mark.parametrize(
    "arrange", [lambda w: _new_work(w, "message"), lambda w: _new_work(w, "inbox"), _automatic]
)
def test_action_turned_off_says_nothing_to_an_agent_with_newer_work(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    self_target: bool,
    arrange: Callable[[ReplayWatch], None],
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    arrange(watch)
    _turn_off(watch, "off", self_target)
    watch.sample()
    _settle(watch)
    assert watch.turns == ["/compact"] and _said(watch) == []


# -- everything is checked again with the pane locked ------------------------------


@pytest.mark.parametrize(
    ("key", "value", "told"),
    [
        (labels.CHECKPOINT, "none", True),
        (labels.STATE, labels.STATE_DONE, False),
        (labels.PENDING_DESTROY, "1", False),
        (labels.SPAWNED_BY, "proj-other", False),
    ],
)
def test_labels_are_read_again_right_before_the_continuation(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, key: str, value: str, told: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=False)
    watch.compact()
    real = rig.incus.config_get_checked.side_effect
    send = agent_input.send

    def change(*args: Any, **kwargs: Any) -> object:
        rig.incus.config_get_checked.side_effect = lambda name, field: (
            value if (name, field) == ("proj-kid", key) else real(name, field)
        )
        return send(*args, **kwargs)

    monkeypatch.setattr(agent_input, "send", change)
    _advance(watch)
    assert watch.turns == ["/compact"]
    assert [e["kind"] for e in _events(watch)] == ["checkpoint-failed"]
    assert len(_said(watch)) == int(told)


@both_roles
def test_a_prompt_that_opens_with_the_pane_locked_holds_the_continuation(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    watch.compact()
    opening: Record = {
        "type": "file-history-snapshot",
        "messageId": "not-there-yet",
        "snapshot": {},
        "isSnapshotUpdate": False,
    }
    probes = _at_second_probe(watch, lambda: append(watch.transcript, [opening]))
    _advance(watch)
    assert len(probes) == 2 and watch.turns == ["/compact"]
    _new_work(watch, "message")
    _advance(watch, 5)
    _settle(watch)
    assert watch.turns == ["/compact"] and _said(watch) == []


# -- what the next request is measured from ----------------------------------------


@both_roles
@pytest.mark.parametrize("ending", ["delivered", "superseded", "undelivered"])
def test_growth_counts_from_a_reading_taken_after_the_compaction(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, ending: str
) -> None:
    watch = ReplayWatch(rig, monkeypatch, "bash-after", self_target=self_target)

    def sample(tokens: int) -> int:
        watch.observe(tokens, session_id=watch.session_id, window=1_000_000)
        return sum("Answer request" in str(alert["body"]) for alert in watch.alerts())

    assert sample(700_000) == 1
    assert watch.send_checkpoint("compact-1", NOTE)["state"] == "done"
    watch.rest()
    _advance(watch)
    boundary = next(r for r in watch.compaction if r.get("subtype") == "compact_boundary")
    boundary["compactMetadata"] = {**boundary["compactMetadata"], "postTokens": 320_000}
    watch.compact()
    if ending == "superseded":
        _new_work(watch, "message")
    elif ending == "undelivered":
        rig.incus.exec_with_input.side_effect = IncusError("load-buffer failed")
        watch.mono += 60
    _advance(watch)
    assert len(watch.turns) == (2 if ending == "delivered" else 1)
    kinds = [e["kind"] for e in _events(watch)]
    assert ("checkpoint-failed" if ending == "undelivered" else "checkpoint-ineffective") in kinds
    assert sample(760_000) == 1  # Gathered before the action ended.
    watch.mono += 10
    assert [sample(320_000), sample(369_999), sample(370_000)] == [1, 1, 2]
