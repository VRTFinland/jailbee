"""Who hears about a checkpoint: the orchestrator's follower, its history, or the user.

Counted where people and agents look: lines the inbox follower prints, notices the
dashboards' shared state service holds, and messages in the agent's inbox.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest

from jailbee import agent_input
from jailbee.dashboard.model import RepoGroup
from jailbee.inbox.follow_render import render_event
from jailbee.incus import IncusError, IncusTimeoutError
from jailbee.lifecycle import ContainerInfo
from jailbee.notification_spool import SpoolReader, instance_directory, spool_root
from jailbee.orchestration import agent_session, labels, socket_ops
from jailbee.orchestration.checkpoint_actions import DEGRADED
from jailbee.state_service.notifications import NotificationProducer
from jailbee.state_service.protocol import Snapshot
from tests.test_orchestration_broker import Rig
from tests.test_orchestration_checkpoint_actions import _fresh_child
from tests.test_orchestration_checkpoint_attempts import MINUTE, Series
from tests.test_orchestration_checkpoint_continuation import (
    NOTE,
    _said,
    _submitted,
    _turn_off,
)
from tests.test_orchestration_compact_background import ReplayWatch
from tests.test_orchestration_socket_send import (
    CompactWatch,
    ContextWatch,
    _advance,
    _new_work,
    _orch,
)

both_roles = pytest.mark.parametrize("self_target", [False, True])
UUIDS = {"proj-orch": "orch-uuid", "proj-kid": "kid-uuid"}


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    monkeypatch.setattr("jailbee.transcripts.claude.BACKGROUND_STALE_AFTER", timedelta.max)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "user-state"))
    for uuid in UUIDS.values():
        instance_directory(spool_root(), uuid).mkdir(parents=True)
    return Rig(tmp_path, monkeypatch)


class Audience:
    """Everybody who may hear of one watched agent's checkpoint."""

    def __init__(self, watch: ContextWatch) -> None:
        self.watch = watch
        self.raw: list[dict[str, object]] = []
        self.passes = itertools.count(1)
        # Far apart, so that the rate limit of the notification spool folds nothing.
        self.reader = SpoolReader(clock=lambda: next(self.passes) * 3600.0)
        self.producer = NotificationProducer()

    def lines(self) -> list[str]:
        """What the follower announces now; each line wakes the orchestrator."""
        events = [e for e in self.watch.events() if str(e["kind"]).startswith("checkpoint")]
        self.raw += events
        return [line for e in events if (line := render_event(e)) is not None]

    def reconnect(self) -> None:
        self.watch.rig.memory.waiters.drop("orch-uuid", 1)
        self.watch.follow()

    def notices(self) -> list[tuple[str, str]]:
        """Container and text of every notice the state service holds for the dashboards."""
        rows = [
            ContainerInfo(name, "Running", None, None, None, uuid=uuid)
            for name, uuid in UUIDS.items()
        ]
        groups = [RepoGroup("proj", str(self.watch.rig.root), None, rows)]
        snapshot = Snapshot(1, self.watch.now, True, groups)
        for entry in self.reader.read(snapshot):
            self.producer.ingest(entry)
        held = [e for e in self.producer.entries.values() if not e.resolved]
        return [(e.container, f"{e.title} | {e.body}") for e in held]

    def heard(self) -> tuple[list[str], list[tuple[str, str]]]:
        return self.lines(), self.notices()

    def history(self) -> list[str]:
        """The broker's notes the orchestrator can look up, but was never shown."""
        rows = self.watch.rig.store.history("orch-uuid")
        assert all(r.acked_at is not None for r in rows if "Context checkpoint of" in str(r.item))
        bodies = [str(row.item.get("body")) for row in rows]
        return [body for body in bodies if body.startswith("Context checkpoint of")]


REASONS = {
    "miss": "no reply in time",
    "overtake": "newer work took over",
    "stay_busy": "timed out waiting for the agent to become idle",
}


# -- a series that uses up its attempts --------------------------------------------


@both_roles
@pytest.mark.parametrize(
    "order", [("miss", "overtake", "stay_busy"), ("stay_busy", "overtake", "miss")]
)
def test_only_the_last_attempt_is_reported_once_with_every_reason(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, order: tuple[str, ...]
) -> None:
    series = Series(rig, monkeypatch, self_target)
    audience = Audience(series.watch)
    for number, failure in enumerate(order, 1):
        assert audience.heard() == ([], [])
        getattr(series, failure)()
        assert len(audience.history()) == number
        assert (
            f"Attempt {number} of 3, request {series.requests[number - 1]}"
            in (audience.history()[-1])
        )
        assert REASONS[failure] in audience.history()[-1]
    lines, notices = audience.heard()
    assert (len(lines), len(notices)) == ((0, 1) if self_target else (1, 0))
    report = notices[0][1] if self_target else lines[0]
    positions = [report.index(f"({n}) {REASONS[f][:20]}") for n, f in enumerate(order, 1)]
    assert positions == sorted(positions) and "no action after 3 attempts" in report
    if self_target:
        assert notices[0][0] == "proj-orch"
    else:
        assert "for child kid (compact): did not start; " in report
    (final,) = [e for e in audience.raw if e.get("exhausted")]
    assert (final["kind"], final["stage"], final["uncertain"]) == (
        "checkpoint-failed",
        "start",
        False,
    )
    reasons = final["reasons"]
    assert isinstance(reasons, list) and len(reasons) == 3
    assert "continue working" in series.last and "Answer request" not in series.last
    for _ in range(4):  # Rounds, checks and reconnecting followers repeat nothing.
        series.round(MINUTE)
        _advance(series.watch)
        audience.reconnect()
        assert audience.lines() == [] and len(audience.notices()) == int(self_target)
    assert series.counts == (3, 4, 0) and len(audience.history()) == 3


def test_report_waits_for_a_follower_and_reaches_each_connection_once(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Quiet events of the next series must not push it out before anybody has read it."""
    series = Series(rig, monkeypatch, attempts=2)
    waiters = rig.memory.waiters
    waiters.drop("orch-uuid", 1)
    series.miss()
    series.stay_busy()
    series.round(5, tokens=550_000)
    series.stay_busy()
    series.watch.follow()
    waiters.add(socket_ops.Waiter("orch-uuid", 2, None, 0, 0, None, follow=True))
    events = [event for _, event in waiters.evaluate(rig.memory, rig.store, now=0, mono=0)]
    lines = [line for e in events if isinstance(e, dict) and (line := render_event(e))]
    (report,) = {line for line in lines if "checkpoint" in line and "attempts" in line}
    assert lines.count(report) == 2  # One for each of the two connections.
    assert "(1) no reply in time" in report
    assert Audience(series.watch).lines() == []


@pytest.mark.parametrize("attempts", [1, 12])
def test_user_sees_a_reason_for_each_attempt_within_the_notice_limit(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, attempts: int
) -> None:
    series = Series(rig, monkeypatch, True, attempts=attempts)
    for _ in range(attempts):
        series.miss()
    ((_, notice),) = Audience(series.watch).notices()
    assert notice.count("no reply") >= min(attempts, 8)
    assert f"no action after {attempts} attempt" in notice


def test_long_reasons_share_the_users_notice(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    series = Series(rig, monkeypatch, True, attempts=5)
    for _ in range(5):
        series.stay_busy()
    ((_, notice),) = Audience(series.watch).notices()
    assert [notice.count(f"({n}) timed out waiting") for n in range(1, 6)] == [1] * 5


@both_roles
def test_restart_refused_on_every_attempt_is_reported_once(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    from jailbee.orchestration.actions import refused

    series = Series(rig, monkeypatch, self_target, action="fresh")
    audience = Audience(series.watch)
    reason = "the launcher is unknown"
    if self_target:
        answer: object = agent_input.RestartOutcome("unknown_launcher", reason)
        monkeypatch.setattr(agent_input, "restart_session", lambda *a, **k: answer)
    else:
        monkeypatch.setattr(
            "jailbee.orchestration.actions.checkpoint_restart", lambda *a, **k: refused(reason)
        )
    for _ in range(3):
        assert audience.heard() == ([], [])
        series.watch.state("busy")
        series.answer()
        series.watch.state("idle")
        _advance(series.watch, 5)
    lines, notices = audience.heard()
    assert (len(lines), len(notices)) == ((0, 1) if self_target else (1, 0))
    assert (notices[0][1] if self_target else lines[0]).count(reason) == 3


# -- the next series after that ----------------------------------------------------


@both_roles
def test_growth_from_the_exhaustion_starts_a_new_series(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    audience = Audience(series.watch)
    series.miss()
    series.miss()
    series.round(2 * MINUTE, tokens=540_000)
    assert series.counts == (3, 4, 0)
    series.round(60 * MINUTE, tokens=589_999)
    assert series.counts == (3, 4, 0)
    series.round(5, tokens=590_000)
    assert series.counts == (4, 5, 0)
    assert "has grown since the last request" in series.last
    for _ in range(4):  # A budget and a report of its own.
        series.miss()
    assert series.counts == (6, 8, 0)
    lines, notices = audience.heard()
    assert len(notices) == (2 if self_target else 0)
    assert len(audience.history()) == 6
    assert lines == [] if self_target else len(lines) == 1


@both_roles
@pytest.mark.parametrize("fresh", [True, False])
def test_drop_after_the_exhaustion_restores_the_ordinary_crossing(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, fresh: bool
) -> None:
    series = Series(rig, monkeypatch, self_target, attempts=1)
    series.miss()
    # A reading from before the end shows no drop, and leaves the growth wait in place.
    series.round(5, tokens=10_000, age=2 if fresh else 6)
    series.round(5, tokens=500_000)
    assert series.counts == ((2, 3, 0) if fresh else (1, 2, 0))


@both_roles
def test_unknown_context_at_the_exhaustion_is_measured_afterwards(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target, attempts=1)
    with monkeypatch.context() as patch:
        patch.setattr(rig.memory.child_contexts, "snapshot", lambda: None)
        series.watch.mono += 2 * MINUTE
        rig.tick(now=series.watch.now)
    assert series.counts == (1, 2, 0)
    series.round(5, tokens=700_000)
    series.round(5, tokens=749_999)
    assert series.counts == (1, 2, 0)
    series.round(5, tokens=750_000)
    assert series.counts == (2, 3, 0)


# -- an action that had begun ------------------------------------------------------


def _lose_paste(watch: CompactWatch) -> Callable[..., str]:
    def lose_answer(container: str, cmd: list[str], **kwargs: object) -> str:
        if "tmux paste-buffer" in cmd[-1]:
            raise IncusError("no answer")
        return watch.execute(container, cmd, **kwargs)

    return lose_answer


def _end_badly(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, how: str, self_target: bool
) -> tuple[ReplayWatch, Audience]:
    if how == "start":
        watch = ReplayWatch(rig, monkeypatch, "bash-after", self_target=self_target)
        watch.checkpoint(NOTE)
        watch.rest()
    else:
        watch = _submitted(rig, monkeypatch, self_target=self_target)
    audience = Audience(watch)
    assert audience.heard() == ([], [])
    if how in ("not sent", "lost", "grant", "replaced"):
        watch.compact()
    if how in ("start", "lost"):
        rig.incus.exec.side_effect = _lose_paste(watch)
    elif how == "not sent":
        rig.incus.exec_with_input.side_effect = IncusError("load-buffer failed")
        watch.mono += 60
    elif how == "grant":
        watch.orch["config"][labels.GRANT] = _orch()["config"][labels.GRANT]
    elif how == "replaced":
        watch.state("shell", start=456)
    elif how == "completion":
        watch.mono += 60
    _advance(watch)
    rig.incus.exec.side_effect = watch.execute
    return watch, audience


ENDINGS = {
    "start": ("start uncertain", ""),
    "completion": ("compaction not confirmed", "timed out waiting for compaction"),
    "not sent": ("compacted, but the continuation was not sent", "load-buffer failed"),
    "lost": ("compacted, but the continuation is uncertain", ""),
    "grant": ("compacted, but the continuation was not sent", DEGRADED),
    "replaced": ("compacted, but the continuation was not sent", "agent session changed"),
}


@both_roles
@pytest.mark.parametrize("how", ENDINGS)
def test_unfinished_action_alerts_the_user_and_a_childs_orchestrator(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, how: str
) -> None:
    watch, audience = _end_badly(rig, monkeypatch, how, self_target)
    typed = list(watch.turns)
    lines, notices = audience.heard()
    assert len(lines) == (0 if self_target else 1)
    ((container, notice),) = notices
    assert container == watch.target
    assert ("Self-checkpoint failed" in notice) is self_target
    for report in (*lines, notice):
        for part in ENDINGS[how]:
            assert part in report
        assert NOTE not in report
    assert len(audience.history()) == 1 and ENDINGS[how][0] in audience.history()[0]
    for _ in range(4):
        _advance(watch, 20)
        watch.sample()
        audience.reconnect()
        assert audience.lines() == [] and len(audience.notices()) == 1
    assert watch.turns == typed


@both_roles
@pytest.mark.parametrize("how", ["start", "completion"])
def test_next_request_after_an_uncertain_action_waits_for_growth(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, how: str
) -> None:
    series = Series(rig, monkeypatch, self_target)
    watch = series.watch
    series.answer()
    watch.state("idle")
    if how == "start":
        rig.incus.exec.side_effect = _lose_paste(watch)
    _advance(watch)
    rig.incus.exec.side_effect = watch.execute
    if how == "completion":
        _advance(watch, 7 * MINUTE)
    assert len(watch.turns) == 1
    told = series.counts[1]
    series.round(10 * MINUTE)
    series.round(10 * MINUTE, tokens=549_999)
    assert series.counts == (1, told, 1)
    series.round(5, tokens=550_000)
    assert series.counts == (2, told + 1, 1)  # A question, never the command itself.
    series.round(5, tokens=560_000)
    assert series.counts == (2, told + 1, 1)


@pytest.mark.parametrize("stuck", ["kill_window", "launch_step"])
def test_restart_that_may_leave_no_agent_alerts_both(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, stuck: str
) -> None:
    watch, _, _ = _fresh_child(rig, monkeypatch)
    audience = Audience(watch)

    def hang(*args: object, **kwargs: object) -> None:
        raise IncusTimeoutError("timed out after 120s")

    monkeypatch.setattr(agent_session.tmux, stuck, hang)
    for _ in range(3):
        _advance(watch, 5)
        watch.sample()
    lines, notices = audience.heard()
    (line,), ((container, notice),) = lines, notices
    assert container == "proj-kid"
    for report in (line, notice):
        assert "start uncertain" in report and "timed out after 120s" in report


@both_roles
@pytest.mark.parametrize("submitted", [True, False])
def test_end_of_the_orchestration_alerts_the_user_only_after_the_command(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, submitted: bool
) -> None:
    if submitted:
        watch = _submitted(rig, monkeypatch, self_target=self_target)
    else:
        watch = ReplayWatch(rig, monkeypatch, "bash-after", self_target=self_target)
        watch.checkpoint(NOTE)
    audience = Audience(watch)
    del watch.orch["config"][labels.GRANT]
    for _ in range(3):
        watch.sample()
    assert len(_said(watch)) == 1
    assert [container for container, _ in audience.notices()] == [watch.target] * submitted
    if submitted:
        assert "this orchestration has ended" in audience.notices()[0][1]


@both_roles
@pytest.mark.parametrize("newer", [False, True])
def test_action_turned_off_after_the_command_alerts_unless_the_agent_works_on(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, newer: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    audience = Audience(watch)
    if newer:
        _new_work(watch, "message")
    _turn_off(watch, "off", self_target)
    for _ in range(3):
        watch.sample()
    lines, notices = audience.heard()
    assert len(lines) == (0 if self_target else 1)
    assert [container for container, _ in notices] == ([] if newer else [watch.target])


@both_roles
def test_session_replaced_after_the_command_alerts_like_a_replaced_agent(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=self_target)
    audience = Audience(watch)
    for _ in range(3):
        watch.observe(180_000, session_id="00000002-0000-4000-8000-000000000002")
    lines, notices = audience.heard()
    assert [container for container, _ in notices] == [watch.target]
    assert len([line for line in lines if "session changed" in line]) == (not self_target)


@both_roles
def test_grant_lost_before_the_action_is_an_ordinary_failure(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    audience = Audience(series.watch)
    series.answer()
    series.watch.state("idle")
    real = rig.incus.config_get_checked.side_effect
    limited = json.dumps({"max_running_children": 2, "operations": ["message", "spawn"]})
    rig.incus.config_get_checked.side_effect = lambda name, key: (
        limited if key == labels.GRANT else real(name, key)
    )
    for _ in range(3):
        _advance(series.watch, 5)
    lines, notices = audience.heard()
    assert (len(lines), len(notices)) == ((0, 1) if self_target else (1, 0))
    assert DEGRADED in (notices[0][1] if self_target else lines[0])


# -- nothing to act on -------------------------------------------------------------


@both_roles
@pytest.mark.parametrize("failed_first", [False, True])
@pytest.mark.parametrize("ending", ["continued", "superseded"])
def test_checkpoint_that_works_out_alerts_nobody(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, failed_first: bool, ending: str
) -> None:
    series = Series(rig, monkeypatch, self_target)
    watch, audience = series.watch, Audience(series.watch)
    if failed_first:
        series.overtake()
        series.miss()
    series.answer()
    watch.state("idle")
    _advance(watch)
    watch.complete(post_tokens=400_000)
    if ending == "superseded":
        _new_work(watch, "message")
    _advance(watch, 5)
    for _ in range(3):
        series.round(5, tokens=400_000)
    assert len(watch.turns) == (2 if ending == "continued" else 1)
    assert audience.heard() == ([], [])
    kinds = [str(e["kind"]) for e in audience.raw]
    assert {"checkpoint-applied", "checkpoint-ineffective"} <= set(kinds)
    assert len(audience.history()) == (3 if failed_first else 1)
    assert "compact: done" in audience.history()[-1]


@both_roles
@pytest.mark.parametrize("kind", ["decline", "defer"])
def test_decision_alerts_nobody(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool, kind: str
) -> None:
    series = Series(rig, monkeypatch, self_target)
    audience = Audience(series.watch)
    series.miss()
    series.answer(kind)
    for _ in range(3):
        series.round(24 * 60 * MINUTE)
    assert audience.heard() == ([], [])


@both_roles
def test_late_and_ambiguous_replies_alert_nobody(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, self_target: bool
) -> None:
    series = Series(rig, monkeypatch, self_target)
    audience = Audience(series.watch)
    series.watch.mono += 2 * MINUTE
    assert series.reply()["state"] == "refused"
    series.round()
    with monkeypatch.context() as patch:
        patch.setattr(agent_input, "live_sessions", lambda *args: [])
        assert "ambiguous" in str(series.reply()["detail"])
    assert audience.heard() == ([], [])
    assert {"checkpoint-late", "checkpoint-not-used"} <= {e["kind"] for e in audience.raw}


def test_checkpoint_nobody_asked_for_is_announced(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = CompactWatch(rig, monkeypatch)
    audience = Audience(watch)
    watch.sample(10_000)
    assert watch.send_checkpoint("early", "Restart me.")["state"] == "refused"
    (line,) = audience.lines()
    assert "no checkpoint window is open" in line


def test_child_that_finished_after_the_command_alerts_nobody(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch = _submitted(rig, monkeypatch, self_target=False)
    audience = Audience(watch)
    watch.compact()
    real = rig.incus.config_get_checked.side_effect
    rig.incus.config_get_checked.side_effect = lambda name, key: (
        labels.STATE_DONE if (name, key) == ("proj-kid", labels.STATE) else real(name, key)
    )
    _advance(watch)
    assert audience.heard() == ([], [])
    assert [e["kind"] for e in audience.raw] == ["checkpoint-failed"]
