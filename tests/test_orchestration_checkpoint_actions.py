"""The guards around a checkpoint's action, and what happens when one cannot be read."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from jailbee import agent_input
from jailbee.incus import IncusError, IncusTimeoutError
from jailbee.orchestration import agent_session, executor, labels, outbox
from jailbee.orchestration.broker_state import StopFlag
from jailbee.orchestration.listener import RequestEvent
from jailbee.orchestration.watch import WatchEntry, load_watch, register
from jailbee.orchestration.wire import Request
from tests.test_orchestration_broker import Rig, _child
from tests.test_orchestration_socket_send import (
    CompactWatch,
    ContextWatch,
    _advance,
    _checkpoint_message,
    _checkpoint_policy,
    _fresh_child,
    _message,
    _new_work,
    _notes,
    _requests,
)
from tests.transcript_turns import append

both_roles = pytest.mark.parametrize("self_target", [False, True])


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    return Rig(tmp_path, monkeypatch)


def _fail_reads(rig: Rig, key: str, times: float = 1) -> list[float]:
    """The next `times` live reads of this label fail; what is left of them is returned."""
    real = rig.incus.config_get_checked.side_effect
    left = [times]

    def read(name: str, field: str) -> object:
        if field == key and left[0]:
            left[0] -= 1
            raise IncusError("daemon busy")
        return real(name, field)

    rig.incus.config_get_checked.side_effect = read
    return left


def _watched(watch: CompactWatch) -> WatchEntry:
    entry = WatchEntry("first", "proj-kid", "spawn", watch.now.isoformat(), supervise=True)
    register(watch.rig.root, "proj-orch", entry)
    return entry


def _self_fresh(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> tuple[CompactWatch, list[object]]:
    """An idle orchestrator with an accepted `fresh`; its restart stops at `before_restart`."""
    watch = CompactWatch(rig, monkeypatch, self_target=True)
    _checkpoint_policy(rig, action="off", self_action="fresh", timeout="45s")
    done: list[object] = []

    def restart(*args: object, before_restart: Callable[[], Any], **kwargs: object) -> object:
        try:
            refusal = before_restart()
        except IncusError as exc:
            return agent_input.RestartOutcome("restart_error", f"Could not restart: {exc}")
        if refusal is not None:
            return refusal
        done.append("restart")
        return agent_input.RestartOutcome("restarted", "restarted")

    monkeypatch.setattr(agent_input, "restart_session", restart)
    watch.checkpoint()
    watch.state("idle")
    return watch, done


# -- the start limit -------------------------------------------------------------


def test_child_restart_does_not_begin_after_the_limit(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch, done, late = _fresh_child(rig, monkeypatch)
    late.append(lambda: setattr(watch, "mono", watch.mono + 300))
    _advance(watch)
    assert late == [] and done == []
    _advance(watch, 600)
    assert done == []
    (note,) = _notes(watch)
    assert "took longer than the start limit" in note


def test_self_restart_does_not_begin_after_the_limit(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch, done = _self_fresh(rig, monkeypatch)
    restart = agent_input.restart_session

    def slow(*args: Any, **kwargs: Any) -> object:
        watch.mono += 300
        return restart(*args, **kwargs)

    monkeypatch.setattr(agent_input, "restart_session", slow)
    _advance(watch)
    _advance(watch, 900)
    assert done == []
    assert "took longer than the start limit" in _notes(watch)[0]


# -- failed reads ----------------------------------------------------------------

LIVE_LABELS = [
    labels.GRANT,
    labels.STATE,
    labels.PENDING_DESTROY,
    labels.CHECKPOINT,
    labels.SPAWNED_BY,
    "volatile.uuid",
]


@pytest.mark.parametrize("times", [1, 2, 3])
@pytest.mark.parametrize("key", LIVE_LABELS)
def test_child_restart_survives_failed_reads(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, key: str, times: int
) -> None:
    watch, done, _ = _fresh_child(rig, monkeypatch)
    entry = _watched(watch)
    left = _fail_reads(rig, key, times)
    for _ in range(times):
        _advance(watch, 5)
        assert done == [] and load_watch(rig.root)["proj-orch"] == [entry]
    assert left == [0]
    _advance(watch, 5)
    assert done == ["kill", "launch"], _notes(watch)
    assert load_watch(rig.root)["proj-orch"][0].kind == "restart"


@pytest.mark.parametrize(
    ("self_target", "key"),
    [
        *((False, key) for key in LIVE_LABELS),
        *((True, key) for key in (labels.GRANT, labels.SPAWNED_BY, "volatile.uuid")),
    ],
)
def test_compaction_survives_failed_reads(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, key: str
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    watch.state("idle")
    left = _fail_reads(rig, key)
    _advance(watch)
    assert left == [0] and watch.turns == []
    _advance(watch, 5)
    assert watch.turns == ["/compact"], _notes(watch)


@pytest.mark.parametrize("times", [1, 2])
def test_self_restart_survives_failed_reads(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, times: int
) -> None:
    watch, done = _self_fresh(rig, monkeypatch)
    _fail_reads(rig, labels.GRANT, times)
    for _ in range(times):
        _advance(watch, 5)
        assert done == []
    _advance(watch, 5)
    assert done == ["restart"], _notes(watch)


def test_self_restart_reads_the_grant_again_at_the_last_moment(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch, done = _self_fresh(rig, monkeypatch)
    restart = agent_input.restart_session
    left: list[list[float]] = []

    def failing(*args: Any, **kwargs: Any) -> object:
        if not left:
            left.append(_fail_reads(rig, labels.GRANT))
        return restart(*args, **kwargs)

    monkeypatch.setattr(agent_input, "restart_session", failing)
    _advance(watch)
    assert left == [[0]] and done == []
    _advance(watch, 5)
    assert done == ["restart"]


@pytest.mark.parametrize("action", ["compact", "fresh"])
def test_reads_that_keep_failing_end_with_the_true_reason(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    done: list[str] = []
    if action == "fresh":
        watch, done, _ = _fresh_child(rig, monkeypatch)
    else:
        watch = CompactWatch(rig, monkeypatch)
        watch.checkpoint()
        watch.state("idle")
    entry = _watched(watch)
    _fail_reads(rig, labels.GRANT, float("inf"))
    for _ in range(14):
        _advance(watch, 5)
    assert (done, watch.turns) == ([], [])
    (note,) = _notes(watch)
    assert "the container could not be checked" in note
    assert "not in the current grant" not in note
    (failed,) = [e for e in watch.events() if e["kind"] == "checkpoint-failed"]
    assert "daemon busy" in str(failed["detail"])
    assert load_watch(rig.root)["proj-orch"] == [entry]


@pytest.mark.parametrize("step", ["repository", "labels", "pane"])
def test_error_before_the_old_agent_is_closed_keeps_its_watch(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    watch, done, _ = _fresh_child(rig, monkeypatch)
    entry = _watched(watch)
    owner, name = {
        "repository": (agent_session.lifecycle, "container_repo_dir"),
        "labels": (rig.incus, "config_unset_checked"),
        "pane": (agent_input, "_pane_of"),
    }[step]
    real = getattr(owner, name)

    def fail(*args: object) -> None:
        raise IncusError("timed out")

    monkeypatch.setattr(owner, name, fail)
    _advance(watch)
    assert done == [] and load_watch(rig.root)["proj-orch"] == [entry]
    monkeypatch.setattr(owner, name, real)
    _advance(watch, 5)
    assert done == ["kill", "launch"]


def test_error_while_the_old_agent_is_closed_is_final(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It may be gone, so its watch is dropped and nothing is tried twice."""
    watch, done, _ = _fresh_child(rig, monkeypatch)
    _watched(watch)
    kills: list[str] = []

    def kill(*args: object, **kwargs: object) -> None:
        kills.append("kill")
        raise IncusError("connection lost")

    monkeypatch.setattr(agent_session.tmux, "kill_window", kill)
    for _ in range(5):
        _advance(watch, 5)
    assert kills == ["kill"] and done == []
    assert load_watch(rig.root).get("proj-orch", []) == []
    assert _notes(watch) == [] and len(_requests(rig, "kid-uuid")) == 1
    assert "not known whether" in str(watch.alerts()[-1]["body"])


@both_roles
def test_compact_command_that_was_not_typed_is_tried_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    watch.state("idle")
    rig.incus.exec_with_input.side_effect = IncusError("load-buffer failed")
    _advance(watch)
    assert watch.turns == [] and _notes(watch) == []
    rig.incus.exec_with_input.side_effect = watch.load_buffer
    _advance(watch, 5)
    assert watch.turns == ["/compact"]


@both_roles
@pytest.mark.parametrize("error", [IncusError("no answer"), OSError("no client")])
def test_compact_command_that_may_have_been_typed_is_never_repeated(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, error: Exception
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    watch.state("idle")

    def lose_answer(container: str, cmd: list[str], **kwargs: object) -> str:
        if "tmux paste-buffer" in cmd[-1]:
            raise error
        return watch.execute(container, cmd, **kwargs)

    rig.incus.exec.side_effect = lose_answer
    for _ in range(5):
        _advance(watch, 5)
    assert watch.turns == ["/compact"]
    assert "checkpoint-failed" in [e["kind"] for e in watch.events()]
    assert _notes(watch) == [] and len(_requests(rig, watch.target_uuid)) == 1
    assert "not known whether" in str(watch.alerts()[-1]["body"])


@both_roles
def test_compact_command_is_tried_again_after_an_error_before_the_last_check(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    watch.state("idle")
    lock = agent_input._pane_lock
    monkeypatch.setattr(agent_input, "_pane_lock", MagicMock(side_effect=OSError("disk full")))
    _advance(watch)
    assert watch.turns == [] and _notes(watch) == []
    monkeypatch.setattr(agent_input, "_pane_lock", lock)
    _advance(watch, 5)
    assert watch.turns == ["/compact"]


@pytest.mark.parametrize("closed", [False, True])
def test_self_restart_is_tried_again_only_if_nothing_was_closed(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, closed: bool
) -> None:
    watch, _ = _self_fresh(rig, monkeypatch)
    attempts: list[object] = []

    def restart(*args: object, before_restart: Callable[[], Any], **kwargs: object) -> object:
        attempts.append(before_restart() if closed else None)
        raise RuntimeError("unexpected")

    monkeypatch.setattr(agent_input, "restart_session", restart)
    for _ in range(3):
        _advance(watch, 5)
    assert attempts == ([None] if closed else [None] * 3)
    assert _notes(watch) == [] and len(_requests(rig, "orch-uuid")) == 1
    assert ("not known whether" in str(watch.alerts()[-1]["body"])) is closed


def test_self_restart_waits_for_an_open_dialog_to_close(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch, done = _self_fresh(rig, monkeypatch)
    record = json.loads(watch.record.read_text())
    watch.record.write_text(json.dumps({**record, "waitingFor": "permission"}))
    _advance(watch)
    assert done == [] and _notes(watch) == []
    watch.record.write_text(json.dumps(record))
    _advance(watch, 5)
    assert done == ["restart"]


# -- the last check of a child's restart -----------------------------------------


@pytest.mark.parametrize(
    ("key", "value", "reason"),
    [
        (labels.CHECKPOINT, "compact", "checkpoint action changed"),
        (labels.GRANT, None, "not in the current grant"),
        (labels.SPAWNED_BY, "proj-other", "ownership changed"),
        ("volatile.uuid", "another", "ownership changed"),
        (labels.STATE, labels.STATE_DONE, None),
        (labels.PENDING_DESTROY, "1", None),
    ],
)
def test_child_restart_checks_everything_again_right_before_the_kill(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, key: str, value: str | None, reason: str | None
) -> None:
    watch, done, late = _fresh_child(rig, monkeypatch)
    entry = _watched(watch)
    real = rig.incus.config_get_checked.side_effect
    target = "proj-orch" if key == labels.GRANT else "proj-kid"
    live: dict[tuple[str, str], str | None] = {}
    rig.incus.config_get_checked.side_effect = lambda name, field: (
        live[name, field] if (name, field) in live else real(name, field)
    )
    rig.incus.config_unset_checked.side_effect = lambda name, field: live.pop((name, field), None)
    late.append(lambda: live.update({(target, key): value}))
    _advance(watch)
    assert late == [] and done == []
    assert load_watch(rig.root)["proj-orch"] == [entry]
    for _ in range(13):
        _advance(watch, 5)
    assert done == []
    if reason is None:
        assert _notes(watch) == []  # The child is finished: it waits for nothing.
    else:
        assert reason in _notes(watch)[0]


def test_child_restart_leaves_a_new_pending_destroy_alone(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch, done, _ = _fresh_child(rig, monkeypatch)
    _advance(watch)
    assert done == ["kill", "launch"]
    unset = [call.args[1] for call in rig.incus.config_unset_checked.call_args_list]
    assert labels.STATE in unset and labels.PENDING_DESTROY not in unset


def test_child_restart_holds_the_pane_from_the_last_check_to_the_kill(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.orchestration import checkpoint_actions

    watch, done, _ = _fresh_child(rig, monkeypatch)
    busy: list[str] = []

    def typing(when: str) -> None:
        """Another client that tries to submit a turn into the same pane."""
        try:
            with agent_input._pane_lock("proj-kid", "%1", wait=0.0):
                pass
        except BlockingIOError:
            busy.append(when)

    refusal = checkpoint_actions.child_refusal
    monkeypatch.setattr(
        checkpoint_actions, "child_refusal", lambda *a: typing("check") or refusal(*a)
    )
    monkeypatch.setattr(
        agent_session.tmux, "kill_window", lambda *a, **k: typing("kill") or done.append("kill")
    )
    with agent_input._pane_lock("proj-kid", "%1"):  # A dashboard message is being pasted.
        _advance(watch)
    assert done == [] and _notes(watch) == []
    busy.clear()
    _advance(watch, 5)
    assert done == ["kill", "launch"]
    assert busy == ["check", "kill"]
    typing("after")
    assert busy == ["check", "kill"]


@pytest.mark.parametrize("action", ["compact", "fresh"])
def test_finished_child_is_told_nothing(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    done: list[str] = []
    if action == "fresh":
        watch, done, _ = _fresh_child(rig, monkeypatch)
    else:
        watch = CompactWatch(rig, monkeypatch)
        watch.checkpoint()
        watch.state("idle")
    # Only the live label knows it: the last round's inventory still has the old state.
    real = rig.incus.config_get_checked.side_effect
    rig.incus.config_get_checked.side_effect = lambda name, key: (
        "1" if (name, key) == ("proj-kid", labels.PENDING_DESTROY) else real(name, key)
    )
    for _ in range(3):
        _advance(watch, 40)
    assert (done, watch.turns, _notes(watch)) == ([], [], [])


# -- the inbox -------------------------------------------------------------------


@both_roles
@pytest.mark.parametrize("arrival", ["read", "parked", "parked, unreadable"])
def test_new_inbox_item_cancels_wherever_it_is(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, arrival: str
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    item: dict[str, object] = {**_message("h-task"), "body": "Task."}
    if arrival == "read":
        rig.store.insert_item(watch.target_uuid, watch.target, item, now=time.time() - 1)
        rig.store.ack(watch.target_uuid, "h-task", now=time.time())
    else:
        path = outbox.pending_dir(rig.root, watch.target) / "h-task.json"
        outbox.save_pending(path, item, recipient_uuid=watch.target_uuid)
        if arrival != "parked":
            path.write_text("{")
    watch.state("idle")
    _advance(watch)
    assert watch.turns == []
    _advance(watch, 5)
    # The note itself waits behind a parked item, so the event has to show it.
    (failed,) = [e for e in watch.events() if e["kind"] == "checkpoint-failed"]
    assert "a new inbox message arrived" in str(failed["detail"])


@both_roles
@pytest.mark.parametrize("history", ["stored", "parked", "parked for another"])
def test_history_that_nobody_has_to_read_does_not_cancel(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, history: str
) -> None:
    """Such as a child's decision, which the broker files as already read."""
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    item: dict[str, object] = {**_message("h-decision"), "body": "Declined."}
    if history == "stored":
        rig.store.insert_item(
            watch.target_uuid, watch.target, item, now=time.time() + 1, acked=True
        )
    else:
        outbox.save_pending(
            outbox.pending_dir(rig.root, watch.target) / "h-decision.json",
            item,
            recipient_uuid=watch.target_uuid if history == "parked" else "another",
            acked=history == "parked",
        )
    watch.state("idle")
    _advance(watch)
    assert watch.turns == ["/compact"]


def test_receipt_that_is_read_late_does_not_cancel_its_own_checkpoint(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    monkeypatch.setattr("jailbee.orchestration.socket_ops.acknowledge_delivery", MagicMock())
    watch.checkpoint()
    assert any(row.type == "status" for row in rig.store.unacked("kid-uuid"))
    watch.state("idle")
    _advance(watch)
    assert watch.turns == ["/compact"]


# -- the end of the orchestration ------------------------------------------------


@both_roles
@pytest.mark.parametrize("label", ["removed", "unreadable"])
def test_agent_is_told_once_when_its_owner_stops_orchestrating(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, label: str
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    watch.state("idle")
    if self_target:
        rig.incus.list_containers.return_value = [watch.orch]  # Nothing else needs a round.
    if label == "removed":
        del watch.orch["config"][labels.GRANT]
    else:
        watch.orch["config"][labels.GRANT] = "{"
    for _ in range(3):
        watch.sample()
        _advance(watch, 30)
    assert watch.turns == []
    (note,) = _notes(watch)
    assert "this orchestration has ended" in note
    assert "your orchestrator can restart you" not in note


@both_roles
def test_open_request_ends_quietly_with_the_orchestration(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.sample()
    request = _requests(rig, watch.target_uuid)[-1]
    grant = watch.orch["config"].pop(labels.GRANT)
    watch.sample()
    assert _notes(watch) == []
    watch.orch["config"][labels.GRANT] = grant
    watch.sample()
    refused = watch.send_checkpoint("cp", "Old note.", request=request)
    assert refused["state"] == "refused"


def test_release_from_a_former_orchestrator_is_tried_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    del watch.orch["config"][labels.GRANT]
    deliver = outbox.deliver
    monkeypatch.setattr(outbox, "deliver", MagicMock(side_effect=OSError("disk full")))
    watch.sample()
    assert _notes(watch) == []
    monkeypatch.setattr(outbox, "deliver", deliver)
    watch.sample()
    watch.sample()
    assert len(_notes(watch)) == 1


# -- checks between rounds -------------------------------------------------------


def test_reply_after_an_unseen_compaction_is_refused(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The boundary was written since the last round, which has not closed the request yet."""
    watch = CompactWatch(rig, monkeypatch)
    watch.sample()
    watch.mono += 2
    append(watch.transcript, [watch.turn.system(watch.now, "compact_boundary")])
    watch.mono += 1
    refused = watch.send_checkpoint("cp", "Old note.")
    assert refused["state"] == "refused" and "compacted" in str(refused["detail"])
    watch.state("idle")
    _advance(watch)
    assert watch.turns == []


@pytest.mark.parametrize("change", ["shared uuid", "new run"])
def test_action_waits_for_the_round_if_the_target_is_in_doubt(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    watch.state("idle")
    if change == "shared uuid":
        rig.memory.shared_uuids = {watch.target_uuid}
    else:
        rig.memory.child_contexts.restarted(watch.target_uuid, watch.now.timestamp())
    _advance(watch)
    assert watch.turns == []


@both_roles
def test_action_changed_since_the_round_is_not_carried_out(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    watch.state("idle")
    ctx = rig.memory.contexts["orch-uuid"]
    key = "self_action" if self_target else "action"
    _checkpoint_policy(rig, **{"action": "off", key: "none"})
    ctx.cfg = rig.configs.return_value["proj"]
    _advance(watch)
    assert watch.turns == []
    assert len(_notes(watch)) == 1


@both_roles
def test_agent_is_released_when_its_session_becomes_ambiguous(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.checkpoint()
    monkeypatch.setattr(rig.memory.child_contexts, "ambiguous", lambda node: True)
    monkeypatch.setattr(rig.memory.child_contexts, "snapshot", lambda: None)
    rig.tick(now=watch.now)
    watch.state("idle")
    _advance(watch)
    assert watch.turns == []  # The permission is void before the note goes out.
    for _ in range(3):
        watch.mono += 5
        rig.tick(now=watch.now)
    (note,) = _notes(watch)
    assert "the session is ambiguous" in note


@pytest.mark.parametrize("action", ["compact", "fresh"])
def test_every_look_into_a_container_is_bounded(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    """A wedged container must not block the thread that serves every request."""
    if action == "fresh":
        watch, done, _ = _fresh_child(rig, monkeypatch)
    else:
        watch, done = CompactWatch(rig, monkeypatch), []
        watch.checkpoint()
        watch.state("idle")
    bounded = MagicMock(wraps=rig.incus)
    bounded.config_get_checked.side_effect = rig.incus.config_get_checked.side_effect
    limits: list[int | None] = []
    unlimited: list[str] = []
    after = MagicMock(wraps=rig.incus)
    monkeypatch.setattr(
        agent_session.tmux,
        "ensure_session",
        lambda incus, *a, **k: unlimited.append("start") if incus is after else None,
    )
    kill = agent_session.tmux.kill_window
    monkeypatch.setattr(
        agent_session.tmux,
        "kill_window",
        lambda incus, *a, **k: (
            (unlimited.append("kill") if incus is after else None) or kill(incus, *a, **k)
        ),
    )

    def bound(seconds: int) -> MagicMock:
        limits.append(seconds)
        return bounded

    def lift(seconds: int | None) -> MagicMock:
        """Only a restart lifts the bound, once its last check has passed."""
        if seconds is None:
            assert done == []
            return lifted
        return bounded

    def limit(deadline: float) -> MagicMock:
        totals.append(deadline - time.monotonic())
        return after

    totals: list[float] = []
    lifted = MagicMock()
    lifted.with_deadline.side_effect = limit
    bounded.with_exec_timeout.side_effect = lift

    def unbounded(*args: object, **kwargs: object) -> str:
        raise AssertionError("exec without a time limit")

    execute = watch.execute
    bounded.exec.side_effect = execute
    rig.incus.with_exec_timeout.return_value = None
    rig.incus.with_exec_timeout.side_effect = bound
    rig.incus.exec.side_effect = unbounded
    _advance(watch)
    assert watch.turns == ["/compact"] or done == ["kill", "launch"]
    assert limits == [15]
    # Cut short after the kill, the child could be left without an agent: a longer limit.
    assert unlimited == (["kill", "start"] if action == "fresh" else [])
    assert [round(total) for total in totals] == ([120] if action == "fresh" else [])


@pytest.mark.parametrize("stuck", ["kill_window", "launch_step"])
def test_restart_stuck_after_the_kill_is_uncertain_and_reported(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, stuck: str
) -> None:
    watch, _, _ = _fresh_child(rig, monkeypatch)
    calls: list[int] = []

    def hang(*args: object, **kwargs: object) -> None:
        calls.append(1)
        raise IncusTimeoutError("timed out after 120s")

    monkeypatch.setattr(agent_session.tmux, stuck, hang)
    for _ in range(3):
        _advance(watch, 5)
    assert calls == [1]
    (event,) = [e for e in watch.events() if str(e["kind"]).startswith("checkpoint")]
    assert (event["kind"], event["outcome"]) == ("checkpoint-applied", "uncertain")
    assert "timed out after 120s" in str(event["detail"])
    assert "not known whether" in str(watch.alerts()[-1]["body"])
    assert len(_requests(rig, watch.target_uuid)) == 1


@both_roles
def test_look_at_the_session_for_a_reply_is_bounded(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = CompactWatch(rig, monkeypatch, self_target=self_target)
    watch.sample()
    bounded = MagicMock(wraps=rig.incus)
    rig.incus.with_exec_timeout.side_effect = lambda seconds: bounded if seconds == 15 else None
    looks: list[object] = []
    live = agent_input.live_sessions

    def look(cfg: Any, incus: Any, name: str) -> object:
        looks.append(incus)
        return live(cfg, rig.incus, name)

    monkeypatch.setattr(agent_input, "live_sessions", look)
    assert watch.send_checkpoint("a", "Note.")["state"] == "done"
    assert looks == [bounded]


def test_failed_respawn_that_is_returned_is_final(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`restart_session` turns a respawn error into `restart_error`; it does not raise."""
    watch, _ = _self_fresh(rig, monkeypatch)
    calls: list[object] = []

    def restart(*args: object, before_restart: Callable[[], Any], **kwargs: object) -> object:
        calls.append(before_restart())
        return agent_input.RestartOutcome("restart_error", "respawn-pane failed")

    monkeypatch.setattr(agent_input, "restart_session", restart)
    for _ in range(3):
        _advance(watch, 5)
    assert calls == [None]
    assert "not known whether" in str(watch.alerts()[-1]["body"])


def test_grant_lost_at_the_last_check_stops_a_self_restart(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch, done = _self_fresh(rig, monkeypatch)
    restart = agent_input.restart_session

    def revoked(*args: Any, **kwargs: Any) -> object:
        real = rig.incus.config_get_checked.side_effect
        rig.incus.config_get_checked.side_effect = lambda name, key: (
            None if key == labels.GRANT else real(name, key)
        )
        return restart(*args, **kwargs)

    monkeypatch.setattr(agent_input, "restart_session", revoked)
    for _ in range(3):
        _advance(watch, 5)
    assert done == []
    (note,) = _notes(watch)
    assert "restart is not in the current grant" in note


def test_command_is_not_typed_exactly_at_the_limit(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.orchestration import checkpoint_compact

    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    limit = watch.mono + 60
    watch.state("idle")
    last = checkpoint_compact.not_offered

    def slow(*args: Any) -> object:
        watch.mono = limit
        return last(*args)

    monkeypatch.setattr(checkpoint_compact, "not_offered", slow)
    _advance(watch)
    assert watch.mono == limit and watch.turns == []


# -- the request loop ------------------------------------------------------------


def test_request_loop_carries_checkpoints_on_and_still_serves(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    watch.state("idle")
    order: list[str] = []
    monkeypatch.setattr(
        executor, "handle_event", lambda memory, event, **k: order.append(event.request.op)
    )
    real = watch.load_buffer

    def typed(container: str, cmd: list[str], text: str, **kwargs: object) -> str:
        order.append(text)
        return real(container, cmd, text, **kwargs)

    rig.incus.exec_with_input.side_effect = typed
    for op in ("list", "grant"):
        rig.memory.requests.put(RequestEvent("kid-uuid", 1, Request(op)))
    watch.mono += 1
    executor.serve_requests(
        rig.memory,
        until=watch.mono + 60,
        stop=StopFlag(),
        clock=lambda: watch.mono,
        wake=rig.memory.requests.empty,
    )
    assert order == ["list", "/compact", "grant"]


def _two_children(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> tuple[ContextWatch, list[str], Callable[[str], None]]:
    """Two children with accepted checkpoints; the list names each session looked at."""
    from jailbee.accounts.adapters.claude import ClaudeAdapter
    from jailbee.accounts.models import AgentSession, OfferedTurn
    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.lifecycle import ContainerInfo
    from jailbee.orchestration import actions
    from jailbee.orchestration.grant import Grant
    from jailbee.state_service.protocol import Snapshot

    _checkpoint_policy(rig, action="compact", timeout="10m")
    watch = ContextWatch(rig)
    watch.orch["config"][labels.GRANT] = Grant.model_validate(
        {"max_running_children": 2, "operations": ["message", "spawn", "restart"]}
    ).to_label()
    names = ["proj-kid", "proj-kid2"]
    sessions = {name: f"0000000{i}-0000-4000-8000-00000000000{i}" for i, name in enumerate(names)}
    second = _child("proj-kid2")
    second["config"]["volatile.uuid"] = "kid2-uuid"
    rig.incus.list_containers.return_value = [watch.orch, watch.child, second]
    rows = []
    for name, uuid in zip(names, ["kid-uuid", "kid2-uuid"], strict=True):
        row = ContainerInfo(name, "Running", None, None, None, uuid=uuid)
        mark = SessionMark(
            "busy", None, sessions[name], context_tokens=180_000, context_window=200_000
        )
        row.agent_status = (AgentSummary("claude", "busy", None, None, 1, sessions=(mark,)),)
        rows.append(row)
    watch.groups[0].containers[:] = rows
    rig.memory.child_contexts.snapshot = lambda: Snapshot(
        1, watch.now - timedelta(seconds=2), True, watch.groups
    )
    monkeypatch.setattr(
        agent_input,
        "live_sessions",
        lambda cfg, incus, name: [
            AgentSession("claude", 42, 123, "idle", None, watch.now, None, sessions[name])
        ],
    )
    rig.dispatch.side_effect = actions.dispatch
    looked: list[str] = []
    slow: list[Callable[[str], None]] = []

    def look(self: object, cfg: object, session: str, *args: object, **kwargs: object) -> object:
        name = next(name for name, value in sessions.items() if value == session)
        looked.append(name)
        for hook in slow:
            hook(name)
        return OfferedTurn("open")

    monkeypatch.setattr(ClaudeAdapter, "offered_turn", look)
    rig.tick(now=watch.now)
    from jailbee.orchestration import socket_ops

    for name, uuid in zip(names, ["kid-uuid", "kid2-uuid"], strict=True):
        assert _requests(rig, uuid)
        reply = socket_ops.handle_send(
            rig.memory.contexts[uuid],
            rig.memory,
            rig.store,
            manifest=_checkpoint_message(rig, uuid, f"cp-{name}"),
            body=None,
            wait=True,
            is_connected=lambda: True,
        )
        assert reply["state"] == "done"

    def add(name: str) -> None:
        def delay(seen: str) -> None:
            if seen == name:
                watch.mono += 10

        slow.append(delay)

    return watch, looked, add


def test_checkpoints_take_turns_one_at_a_time(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    watch, looked, _ = _two_children(rig, monkeypatch)
    for count in range(1, 6):
        _advance(watch)  # type: ignore[arg-type]  # needs only its clock and rig
        assert len(looked) == count
    assert looked[:2] in (["proj-kid", "proj-kid2"], ["proj-kid2", "proj-kid"])
    assert looked[2:4] == looked[:2] and looked[4] == looked[0]


def test_action_that_must_start_comes_before_one_that_only_has_to_complete(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch, looked, _ = _two_children(rig, monkeypatch)
    (owner,) = rig.memory.checkpoints._owners.values()
    first, second = owner.cycles.values()
    assert first.pending is not None and second.pending is not None
    first.pending.deadline += 30  # It was accepted later.
    for _ in range(5):
        _advance(watch)  # type: ignore[arg-type]  # needs only its clock and rig
    # The nearest limit first, but nobody is looked at twice in a row.
    assert looked == ["proj-kid2", "proj-kid"] * 2 + ["proj-kid2"]


def test_urgency_puts_start_limits_first() -> None:
    from datetime import UTC, datetime

    from jailbee.orchestration.checkpoint import _urgency
    from jailbee.orchestration.checkpoint_actions import Offer, PendingAction, Submitted
    from jailbee.orchestration.checkpoint_cycle import Cycle
    from jailbee.orchestration.checkpoint_held import shortly

    at = datetime(2026, 12, 24, tzinfo=UTC)
    offer = Offer("ck-1", "claude", at, "m1", 0)

    def acting(deadline: float, submitted: Submitted | None = None) -> Cycle:
        pending = PendingAction("Note.", offer, deadline, 60, submitted)
        return Cycle(None, "compact", "compact", pending=pending)

    late, early = acting(90), acting(70)
    running = acting(20, Submitted((1, 2), "s", at, "/compact"))
    held = Cycle(None, "compact", "compact", held=shortly(offer, "newer work", mono=5))
    assert sorted([running, held, late, early], key=_urgency) == [early, late, held, running]


def test_checks_are_paced_and_a_slow_one_is_followed_by_a_longer_pause(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch, looked, delay = _two_children(rig, monkeypatch)
    _advance(watch)  # type: ignore[arg-type]  # needs only its clock and rig
    _advance(watch, 0.5)  # type: ignore[arg-type]
    assert len(looked) == 1
    delay(next(name for name in ("proj-kid", "proj-kid2") if name != looked[0]))
    _advance(watch, 0.5)  # type: ignore[arg-type]
    assert len(looked) == 2  # This one took ten seconds.
    _advance(watch, 19)  # type: ignore[arg-type]
    assert len(looked) == 2
    _advance(watch, 1)  # type: ignore[arg-type]
    assert len(looked) == 3


def test_waiting_clients_get_a_keepalive_before_each_check(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch, looked, _ = _two_children(rig, monkeypatch)
    pulses: list[int] = []
    monkeypatch.setattr(rig.memory, "pulse", lambda: pulses.append(len(looked)))
    _advance(watch)  # type: ignore[arg-type]  # needs only its clock and rig
    _advance(watch)  # type: ignore[arg-type]
    assert pulses == [0, 1]


def test_newer_work_seen_by_the_round_alone_is_held_too(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    watch.checkpoint()
    _new_work(watch, "inbox")
    watch.sample()
    assert _notes(watch) == []
    watch.mono += 5
    watch.sample()
    assert len(_notes(watch)) == 1
