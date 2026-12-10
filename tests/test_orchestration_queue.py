from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

from jailbee import lifecycle
from jailbee.forking import ForkSource
from jailbee.global_config import GlobalConfig
from jailbee.orchestration import actions, labels, state
from jailbee.orchestration.actions import ActionContext, Node, Outcome
from jailbee.orchestration.grant import ChildRights, Grant
from jailbee.orchestration.protocol import SpawnManifest
from jailbee.orchestration.state import QueuedRequest, load_queue, save_queue
from tests.conftest import make_config
from tests.load_env import scaled

if TYPE_CHECKING:
    from pathlib import Path


class Rig:
    def __init__(self, tmp_path: Path, limit: int = 1, running: int = 0) -> None:
        self.cfg = make_config(tmp_path).model_copy(update={"container_prefix": "proj"})
        self.sender = Node(
            full="proj-orch",
            short="orch",
            running=True,
            config={labels.GRANT: Grant.model_validate({"max_running_children": limit}).to_label()},
        )
        self.children = [
            Node(
                full=f"proj-c{i}",
                short=f"c{i}",
                running=True,
                config={labels.SPAWNED_BY: "proj-orch"},
            )
            for i in range(running)
        ]
        self.incus = MagicMock()
        self.incus.exists.return_value = False
        self.incus.config_get.return_value = ""
        self.incus.config_get_checked.side_effect = lambda full, key: self.sender.config.get(key)
        self.root = tmp_path

    def ctx(self) -> ActionContext:
        return ActionContext(
            cfg=self.cfg,
            gcfg=GlobalConfig(),
            incus=self.incus,
            root=self.root,
            sender=self.sender,
            nodes={n.full: n for n in [self.sender, *self.children]},
            now=datetime(2026, 10, 25, tzinfo=UTC),
        )


def _m(branch: str = "fix/1", kind: str = "fork", mid: str = "a1") -> SpawnManifest:
    return SpawnManifest.model_validate(
        {
            "version": 1,
            "id": mid,
            "type": "spawn",
            "kind": kind,
            "branch": branch,
            "prompt": "do it",
            "rights": ChildRights().model_dump(mode="json"),
        }
    )


@pytest.fixture
def seams(monkeypatch: pytest.MonkeyPatch) -> dict[str, MagicMock]:
    fork = ForkSource("proj-orch", "main", "c0ffee", None)
    m = {
        "jobs": MagicMock(return_value=set()),
        "prepare": MagicMock(return_value=fork),
        "pin": MagicMock(return_value="ref"),
        "start": MagicMock(return_value=Outcome("started", "ok")),
    }
    monkeypatch.setattr(actions, "live_create_jobs", m["jobs"])
    monkeypatch.setattr(actions.forking, "prepare_fork", m["prepare"])
    monkeypatch.setattr(actions.forking, "pin_fork_commit", m["pin"])
    monkeypatch.setattr(actions, "start_child", m["start"])
    return m


def _full(rig: Rig, branch: str) -> str:
    return str(lifecycle.derive_container_name(rig.cfg, branch))


def test_limit_holds_when_job_row_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jailbee.create_flow import CreateStarted

    rig = Rig(tmp_path, limit=2)
    monkeypatch.setattr(actions, "live_create_jobs", lambda prefix: set())
    pids = iter(range(777, 782))
    monkeypatch.setattr(
        actions,
        "start_create",
        lambda *a, **kw: CreateStarted("proj-x", next(pids), tmp_path / "log"),
    )
    monkeypatch.setattr(actions, "reservation_alive", lambda pid: True, raising=False)
    states = [
        actions.handle_spawn(rig.ctx(), _m(f"fix/{i}", kind="new", mid=f"s{i}")).state
        for i in range(5)
    ]
    assert states == ["started", "started", "queued", "queued", "queued"]


def test_finished_create_holds_slot_until_next_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jailbee.create_flow import CreateStarted

    rig = Rig(tmp_path, limit=1)
    monkeypatch.setattr(actions, "live_create_jobs", lambda prefix: set())
    monkeypatch.setattr(
        actions, "start_create", lambda *a, **kw: CreateStarted("proj-a", 777, tmp_path / "log")
    )
    monkeypatch.setattr(actions, "reservation_alive", lambda pid: True)
    assert actions.handle_spawn(rig.ctx(), _m("a", kind="new")).state == "started"
    # Worker succeeds, but this tick's nodes still predate its container.
    monkeypatch.setattr(actions, "reservation_alive", lambda pid: False)
    assert actions.handle_spawn(rig.ctx(), _m("b", kind="new", mid="b1")).state == "queued"
    actions.prune_reservations(tmp_path)
    rig.children = [Node("proj-a", "a", True, {labels.SPAWNED_BY: "proj-orch"})]
    assert actions.drain_queue(rig.ctx()) == []
    rig.children = []  # later stopped/destroyed
    assert [out.state for _, out in actions.drain_queue(rig.ctx())] == ["started"]


def test_duplicate_spawn_cannot_replace_reservation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jailbee.create_flow import CreateStarted

    rig = Rig(tmp_path, limit=2)
    monkeypatch.setattr(actions, "live_create_jobs", lambda prefix: set())
    launch = MagicMock(return_value=CreateStarted("proj-a", 777, tmp_path / "log"))
    monkeypatch.setattr(actions, "start_create", launch)
    monkeypatch.setattr(actions, "reservation_alive", lambda pid: True)
    assert actions.handle_spawn(rig.ctx(), _m("a", kind="new")).state == "started"
    assert actions.handle_spawn(rig.ctx(), _m("a", kind="new", mid="a2")) == Outcome(
        "refused",
        "container `a` is already being created",
    )
    assert launch.call_count == 1
    assert state.load_reservations(tmp_path)["proj-orch"][0].pid == 777


def test_reserved_name_blocks_queued_spawn_and_restart(
    tmp_path: Path,
    seams: dict[str, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jailbee.orchestration.protocol import RestartManifest

    rig = Rig(tmp_path, limit=3)
    state.save_reservations(tmp_path, {"proj-orch": [state.Reservation("proj-fix-1", 777, "t")]})
    monkeypatch.setattr(actions, "reservation_alive", lambda pid: True)
    _queue(rig, ["fix/1"], kind="new")
    assert [out.state for _, out in actions.drain_queue(rig.ctx())] == ["refused"]
    rig.children = [Node("proj-fix-1", "fix-1", False, {labels.SPAWNED_BY: "proj-orch"})]
    m = RestartManifest(version=1, id="r1", type="restart", child="fix-1", prompt="go")
    assert actions.handle_restart(rig.ctx(), m) == Outcome(
        "refused", "child `fix-1` is still being created"
    )
    _queue(rig, ["fix/1"], kind="restart")
    assert [out.state for _, out in actions.drain_queue(rig.ctx())] == ["refused"]


def test_start_child_records_reservation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from jailbee.create_flow import CreateStarted

    rig = Rig(tmp_path, limit=2)
    monkeypatch.setattr(actions, "live_create_jobs", lambda prefix: set())
    monkeypatch.setattr(
        actions, "start_create", lambda *a, **kw: CreateStarted("proj-fix-1", 777, tmp_path / "log")
    )
    assert actions.handle_spawn(rig.ctx(), _m(kind="new")).state == "started"
    assert state.load_reservations(tmp_path) == {
        "proj-orch": [state.Reservation("proj-fix-1", 777, "2026-10-25T00:00:00+00:00")],
    }


@pytest.mark.parametrize("operation", ["load", "save"])
def test_started_child_remains_watched_when_reservation_store_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    operation: str,
) -> None:
    from jailbee.create_flow import CreateStarted
    from jailbee.orchestration.store import StoreError
    from jailbee.orchestration.watch import load_watch

    rig = Rig(tmp_path, limit=2)
    monkeypatch.setattr(actions, "live_create_jobs", lambda prefix: set())
    launch = MagicMock(return_value=CreateStarted("proj-fix-1", 777, tmp_path / "log"))
    monkeypatch.setattr(actions, "start_create", launch)
    original_load = actions.load_reservations

    def load(root: Path) -> dict[str, list[state.Reservation]]:
        if operation == "load" and launch.called:
            raise StoreError("disk full")
        return original_load(root)

    monkeypatch.setattr(actions, "load_reservations", load)
    if operation == "save":
        monkeypatch.setattr(
            actions, "save_reservations", MagicMock(side_effect=StoreError("disk full"))
        )

    assert actions.handle_spawn(rig.ctx(), _m(kind="new")).state == "started"
    launch.assert_called_once()
    assert "could not reserve creating child" in caplog.text
    assert load_watch(tmp_path)["proj-orch"][0].child_full == "proj-fix-1"


def test_dead_reservation_does_not_count(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    state.save_reservations(tmp_path, {"proj-orch": [state.Reservation("proj-x", 777, "t")]})
    monkeypatch.setattr(actions, "reservation_alive", lambda pid: False, raising=False)
    actions.prune_reservations(tmp_path)
    assert actions.running_children(rig.ctx()) == 0


def test_reservation_and_running_child_deduplicated(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path, running=1)
    state.save_reservations(tmp_path, {"proj-orch": [state.Reservation("proj-c0", 777, "t")]})
    monkeypatch.setattr(actions, "reservation_alive", lambda pid: True, raising=False)
    assert actions.running_children(rig.ctx()) == 1


@pytest.mark.parametrize("job_live", [False, True])
def test_reserved_not_running_child_counts(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch, job_live: bool
) -> None:
    rig = Rig(tmp_path)
    rig.children = [Node("proj-c0", "c0", False, {labels.SPAWNED_BY: "proj-orch"})]
    seams["jobs"].return_value = {"proj-c0"} if job_live else set()
    state.save_reservations(tmp_path, {"proj-orch": [state.Reservation("proj-c0", 777, "t")]})
    monkeypatch.setattr(actions, "reservation_alive", lambda pid: True, raising=False)
    assert actions.handle_spawn(rig.ctx(), _m(kind="new")).state == "queued"


def test_prune_drops_dead_keeps_live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    live = state.Reservation("proj-b", 2, "t")
    state.save_reservations(
        tmp_path, {"proj-orch": [state.Reservation("proj-a", 1, "t")], "proj-other": [live]}
    )
    monkeypatch.setattr(actions, "reservation_alive", lambda pid: pid == 2)
    actions.prune_reservations(tmp_path)
    assert state.load_reservations(tmp_path) == {"proj-other": [live]}
    monkeypatch.setattr(state, "save_reservations", MagicMock())
    actions.prune_reservations(tmp_path)
    state.save_reservations.assert_not_called()


def test_failed_create_frees_slot_on_next_drain(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    state.save_reservations(tmp_path, {"proj-orch": [state.Reservation("proj-failed", 777, "t")]})
    alive = {777}
    monkeypatch.setattr(actions, "reservation_alive", lambda pid: pid in alive)
    _queue(rig, ["fix/1"], kind="new")
    assert actions.drain_queue(rig.ctx()) == []
    alive.clear()
    actions.prune_reservations(tmp_path)
    assert state.load_reservations(tmp_path) == {}
    assert [out.state for _, out in actions.drain_queue(rig.ctx())] == ["started"]
    assert load_queue(tmp_path) == {}


@pytest.mark.parametrize("running, expected", [(0, "started"), (2, "queued")])
def test_spawn_logs_limit_breakdown(
    tmp_path: Path,
    seams: dict[str, MagicMock],
    caplog: pytest.LogCaptureFixture,
    running: int,
    expected: str,
) -> None:
    rig = Rig(tmp_path, limit=2, running=running)
    with caplog.at_level(logging.INFO, logger=actions.__name__):
        assert actions.handle_spawn(rig.ctx(), _m(kind="new")).state == expected
    messages = [r.getMessage() for r in caplog.records]
    assert messages == [
        f"spawn proj-fix-1 for proj-orch: running={running} creating(jobs)=0 "
        f"reserved=0 total={running} limit=2 -> {expected}"
    ]


def test_drain_logs_limit_breakdown(
    tmp_path: Path, seams: dict[str, MagicMock], caplog: pytest.LogCaptureFixture
) -> None:
    rig = Rig(tmp_path, limit=1)
    _queue(rig, ["fix/1", "fix/2"], kind="new")
    with caplog.at_level(logging.INFO, logger=actions.__name__):
        actions.drain_queue(rig.ctx())
    assert [r.getMessage() for r in caplog.records] == [
        "spawn proj-fix-1 for proj-orch: running=0 creating(jobs)=0 "
        "reserved=0 total=0 limit=1 -> started",
        "spawn proj-fix-2 for proj-orch: running=0 creating(jobs)=0 "
        "reserved=0 total=1 limit=1 -> queued",
    ]


def test_queued_spawn_keeps_on_done(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, running=1)
    m = _m().model_copy(update={"on_done": "keep"})
    assert actions.handle_spawn(rig.ctx(), m).state == "queued"
    assert load_queue(tmp_path)["proj-orch"][0].on_done == "keep"
    rig.children = []
    actions.drain_queue(rig.ctx())
    assert seams["start"].call_args.args[1].on_done == "keep"


def test_queued_spawn_downgrades_destroy_when_grant_changes(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    rig = Rig(tmp_path, running=1)
    actions.handle_spawn(rig.ctx(), _m())
    rig.children = []
    rig.sender = Node(
        "proj-orch", "orch", True, {labels.GRANT: Grant(operations=("spawn", "message")).to_label()}
    )
    actions.drain_queue(rig.ctx())
    assert seams["start"].call_args.args[1].on_done == "keep"


def test_spawn_under_limit_starts(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, limit=2, running=1)
    out = actions.handle_spawn(rig.ctx(), _m())
    assert out.state == "started"
    seams["start"].assert_called_once()
    assert load_queue(tmp_path) == {}


def test_spawn_at_limit_queues_with_position(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, limit=1, running=1)
    first = actions.handle_spawn(rig.ctx(), _m("fix/1", mid="a1"))
    second = actions.handle_spawn(rig.ctx(), _m("fix/2", mid="a2"))
    assert first == Outcome("queued", "queued at position 1")
    assert second == Outcome("queued", "queued at position 2")
    seams["start"].assert_not_called()
    q = load_queue(tmp_path)["proj-orch"]
    assert [r.manifest_id for r in q] == ["a1", "a2"]
    assert q[0].commit == "c0ffee"


def test_fork_commit_pinned_at_queue_time(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, limit=1, running=1)
    actions.handle_spawn(rig.ctx(), _m("fix/1"))
    seams["prepare"].assert_called_once_with(rig.cfg, rig.incus, "orch")
    seams["pin"].assert_called_once_with(rig.cfg, _full(rig, "fix/1"), "c0ffee")


def test_new_kind_does_not_fork(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, limit=2)
    actions.handle_spawn(rig.ctx(), _m(kind="new"))
    seams["prepare"].assert_not_called()
    assert seams["start"].call_args.kwargs["fork"] is None


def _queue(rig: Rig, branches: list[str], kind: str = "fork") -> None:
    reqs = [
        QueuedRequest(
            manifest_id=f"m{i}",
            child_full=_full(rig, b),
            kind=kind,
            commit="c0ffee" if kind == "fork" else None,
            queued_at="t",
            branch=b,
            base=None,
            prompt="p",
            rights=ChildRights().model_dump(mode="json"),
        )
        for i, b in enumerate(branches)
    ]
    save_queue(rig.root, {"proj-orch": reqs})


def test_drain_starts_fifo_when_slot_frees(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, limit=2, running=1)
    _queue(rig, ["fix/1", "fix/2", "fix/3"])
    results = actions.drain_queue(rig.ctx())
    assert [r.manifest_id for r, _ in results] == ["m0"]
    assert [o.state for _, o in results] == ["started"]
    plan = seams["start"].call_args.args[1]
    assert plan.child_full == _full(rig, "fix/1")
    fork = seams["start"].call_args.kwargs["fork"]
    assert fork.commit == "c0ffee"
    assert [r.manifest_id for r in load_queue(tmp_path)["proj-orch"]] == ["m1", "m2"]


def test_creating_child_counts_as_running(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, limit=3)
    seams["jobs"].return_value = {_full(rig, "fix/9")}
    assert actions.running_children(rig.ctx()) == 1


def test_running_and_creating_deduplicated(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, limit=3, running=1)
    seams["jobs"].return_value = {"proj-c0", "proj-new"}
    assert actions.running_children(rig.ctx()) == 2


def test_lowered_limit_starts_nothing(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, limit=1, running=3)
    _queue(rig, ["fix/1"])
    assert actions.drain_queue(rig.ctx()) == []
    seams["start"].assert_not_called()
    rig.incus.stop.assert_not_called()
    assert len(load_queue(tmp_path)["proj-orch"]) == 1


def test_name_taken_at_dequeue_refused(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, limit=2)
    _queue(rig, ["fix/1"])
    rig.incus.exists.return_value = True
    ((req, out),) = actions.drain_queue(rig.ctx())
    assert out.state == "refused"
    assert (
        out.detail == f"container `{lifecycle.short_name(rig.cfg, req.child_full)}` already exists"
    )
    seams["start"].assert_not_called()
    assert load_queue(tmp_path) == {}


def test_refused_entry_does_not_use_a_slot(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, limit=1)
    _queue(rig, ["fix/1", "fix/2"])
    seams["start"].side_effect = [Outcome("refused", "no"), Outcome("started", "ok")]
    results = actions.drain_queue(rig.ctx())
    assert [o.state for _, o in results] == ["refused", "started"]


def test_unknown_kind_refused(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, limit=1)
    _queue(rig, ["fix/1"], kind="bogus")
    ((_, out),) = actions.drain_queue(rig.ctx())
    assert out.state == "refused"


def test_starter_seam_dispatches_restart(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path, limit=1)
    _queue(rig, ["fix/1"], kind="restart")
    starter = MagicMock(return_value=Outcome("started", "restarted"))
    monkeypatch.setitem(actions.STARTERS, "restart", starter)
    ((_, out),) = actions.drain_queue(rig.ctx())
    assert out.detail == "restarted"
    starter.assert_called_once()


def test_revoked_grant_drops_queue_with_status(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, limit=1)
    _queue(rig, ["fix/1", "fix/2"])
    rig.sender = Node(full="proj-orch", short="orch", running=True, config={})
    dropped = actions.drop_queue(rig.ctx(), actions.GRANT_REVOKED)
    assert [r.manifest_id for r in dropped] == ["m0", "m1"]
    assert actions.GRANT_REVOKED == "orchestration grant revoked"
    assert load_queue(tmp_path) == {}
    assert actions.drain_queue(rig.ctx()) == []


@pytest.mark.parametrize("kind", ["fork", "new", "pr", "restart"])
@pytest.mark.parametrize("selector", [{"request": "m0"}, {"child": "fix-1"}])
def test_cancel_removes_only_selected_request_and_replies(
    tmp_path: Path,
    seams: dict[str, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    selector: dict[str, str],
) -> None:
    from jailbee.orchestration.protocol import CancelManifest

    rig = Rig(tmp_path, running=1)
    _queue(rig, ["fix/1", "fix/2"], kind=kind)
    deliver = MagicMock()
    monkeypatch.setattr("jailbee.orchestration.broker_replies.deliver", deliver)
    unpin = MagicMock()
    monkeypatch.setattr("jailbee.git.delete_ref_checked", unpin)
    outcome = actions.dispatch(
        rig.ctx(), CancelManifest(version=1, id="cancel-1", type="cancel", **selector)
    )
    assert outcome is not None and outcome.state == "done"
    assert [r.manifest_id for r in load_queue(tmp_path)["proj-orch"]] == ["m1"]
    status = deliver.call_args.args[3]
    assert (status.ref, status.state, status.detail) == (
        "m0",
        "refused",
        "cancelled by orchestrator (cancel request cancel-1)",
    )
    assert unpin.call_count == (1 if kind in {"fork", "pr"} else 0)
    # The cancelled name can be reused even while the other request stays queued.
    assert actions.handle_spawn(rig.ctx(), _m("fix/1", kind="new", mid="again")).state == "queued"
    seams["start"].assert_not_called()


@pytest.mark.parametrize("selector", [{"request": "m0"}, {"child": "fix-1"}])
def test_cancel_cannot_touch_another_orchestrators_queue(tmp_path: Path, seams, selector):
    from jailbee.orchestration.protocol import CancelManifest

    rig = Rig(tmp_path)
    _queue(rig, ["fix/1"])
    original = load_queue(tmp_path)["proj-orch"]
    save_queue(tmp_path, {"proj-other": original})
    out = actions.dispatch(
        rig.ctx(), CancelManifest(version=1, id="cancel-1", type="cancel", **selector)
    )
    assert out.state == "refused"
    assert "not queued for this orchestrator" in out.detail
    assert load_queue(tmp_path) == {"proj-other": original}


def test_cancel_works_with_spawn_only_grant(tmp_path: Path, seams, monkeypatch):
    from jailbee.orchestration.protocol import CancelManifest

    rig = Rig(tmp_path)
    _queue(rig, ["fix/1"])
    _granted(rig, operations=["spawn", "message"])
    monkeypatch.setattr("jailbee.orchestration.broker_replies.deliver", MagicMock())
    monkeypatch.setattr("jailbee.git.delete_ref_checked", MagicMock())
    out = actions.dispatch(
        rig.ctx(), CancelManifest(version=1, id="cancel-1", type="cancel", request="m0")
    )
    assert out.state == "done"
    assert load_queue(tmp_path) == {}


@pytest.mark.parametrize("selector", [{"request": "m0"}, {"child": "fix-1"}])
def test_cancel_after_drain_pop_is_refused(tmp_path: Path, seams, selector):
    from jailbee.orchestration.protocol import CancelManifest

    rig = Rig(tmp_path)
    _queue(rig, ["fix/1"], kind="new")
    assert [o.state for _, o in actions.drain_queue(rig.ctx())] == ["started"]
    out = actions.dispatch(
        rig.ctx(), CancelManifest(version=1, id="cancel-1", type="cancel", **selector)
    )
    assert out.state == "refused"
    assert "stop" in out.detail and "destroy" in out.detail
    assert load_queue(tmp_path) == {}
    seams["start"].assert_called_once()


@pytest.mark.parametrize("operation", ["destroy", "restart"])
def test_queued_spawn_lifecycle_refusal_points_to_cancel(tmp_path: Path, seams, operation):
    from jailbee.orchestration.protocol import DestroyManifest, RestartManifest

    rig = Rig(tmp_path)
    _queue(rig, ["fix/1"])
    manifest = (
        DestroyManifest(version=1, id="d1", type="destroy", child="fix-1")
        if operation == "destroy"
        else RestartManifest(version=1, id="r1", type="restart", child="fix-1", prompt="go")
    )
    out = actions.dispatch(rig.ctx(), manifest)
    assert out.state == "refused"
    assert "send cancel --request m0" in out.detail
    assert len(load_queue(tmp_path)["proj-orch"]) == 1


def test_cancel_serializes_with_drain(tmp_path: Path, seams):
    from concurrent.futures import ThreadPoolExecutor
    from concurrent.futures import TimeoutError as FutureTimeout
    from threading import Event

    from jailbee.orchestration.protocol import CancelManifest

    rig = Rig(tmp_path)
    _queue(rig, ["fix/1"], kind="new")
    entered, release, cancelling = Event(), Event(), Event()

    def start(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return Outcome("started", "ok")

    def cancel():
        cancelling.set()
        return actions.dispatch(
            rig.ctx(), CancelManifest(version=1, id="cancel-1", type="cancel", request="m0")
        )

    seams["start"].side_effect = start
    with ThreadPoolExecutor(max_workers=2) as pool:
        draining = pool.submit(actions.drain_queue, rig.ctx())
        assert entered.wait(5)
        cancellation = pool.submit(cancel)
        try:
            assert cancelling.wait(5)
            with pytest.raises(FutureTimeout):
                cancellation.result(timeout=scaled(0.2))
        finally:
            release.set()
        assert [out.state for _, out in draining.result(5)] == ["started"]
        assert cancellation.result(5).state == "refused"
    assert load_queue(tmp_path) == {}


def test_cancel_retries_original_reply_after_delivery_failure(tmp_path: Path, seams, monkeypatch):
    from jailbee.orchestration import manifests
    from jailbee.orchestration.broker_state import BrokerMemory
    from jailbee.orchestration.protocol import CancelManifest
    from jailbee.orchestration.store import BrokerStore, store_path

    rig = Rig(tmp_path, running=1)
    rig.sender = Node(
        "proj-orch", "orch", True, {**rig.sender.config, "volatile.uuid": "orch-uuid"}
    )
    _queue(rig, ["fix/1"], kind="new")
    reply = actions.handle_cancel
    from jailbee.orchestration import broker_replies

    original_reply = broker_replies.reply
    monkeypatch.setattr(broker_replies, "reply", MagicMock(side_effect=OSError("disk full")))
    reply(rig.ctx(), CancelManifest(version=1, id="cancel-1", type="cancel", request="m0"))
    assert load_queue(tmp_path) == {}
    # A later round (also after a broker restart) owes the cancelled request a final reply.
    monkeypatch.setattr(broker_replies, "reply", original_reply)
    manifests.settle_queue(rig.ctx(), BrokerMemory())
    terminal = BrokerStore(store_path(tmp_path)).terminal_status("orch-uuid", "m0")
    assert terminal is not None
    assert terminal.item["state"] == "refused"
    assert terminal.item["detail"] == "cancelled by orchestrator (cancel request cancel-1)"
    seams["start"].assert_not_called()


def test_failed_pin_cleanup_retries_before_name_reuse(tmp_path: Path, seams, monkeypatch):
    from jailbee.git import GitError
    from jailbee.orchestration.protocol import CancelManifest

    rig = Rig(tmp_path, running=1)
    _queue(rig, ["fix/1"])
    unpin = MagicMock(side_effect=GitError("locked"))
    monkeypatch.setattr("jailbee.git.delete_ref_checked", unpin)
    deliver = MagicMock()
    monkeypatch.setattr("jailbee.orchestration.broker_replies.deliver", deliver)
    out = actions.dispatch(
        rig.ctx(), CancelManifest(version=1, id="cancel-1", type="cancel", request="m0")
    )
    assert out.state == "done"
    assert load_queue(tmp_path) == {}
    assert actions.handle_spawn(rig.ctx(), _m(kind="new", mid="again")).state == "refused"
    deliver.assert_not_called()
    unpin.side_effect = None
    assert actions.handle_spawn(rig.ctx(), _m(kind="new", mid="retry")).state == "queued"
    assert deliver.call_args.args[3].state == "refused"
    unpin.assert_called_with(rig.cfg.repo_root, "refs/jailbee/fix-1/HEAD")


def test_bad_cancel_recipient_does_not_block_other_settlements(tmp_path: Path, seams, monkeypatch):
    from jailbee.orchestration import manifests
    from jailbee.orchestration.broker_state import BrokerMemory

    rig = Rig(tmp_path)
    _queue(rig, ["fix/1", "fix/2"], kind="new")
    for i, req in enumerate(load_queue(tmp_path)["proj-orch"]):
        state.cancel_queued(
            tmp_path,
            "proj-orch",
            state.CancelledRequest(req, f"cancel-{i}", rig.sender.key, f"status-{i}"),
        )
    deliver = MagicMock(side_effect=[ValueError("missing volatile.uuid"), None])
    monkeypatch.setattr("jailbee.orchestration.broker_replies.deliver", deliver)

    manifests.settle_queue(rig.ctx(), BrokerMemory())

    assert deliver.call_count == 2
    assert [e.request.manifest_id for e in state.load_cancellations(tmp_path)] == ["m0"]
    deliver.side_effect = None
    manifests.settle_queue(rig.ctx(), BrokerMemory())
    assert state.load_cancellations(tmp_path) == []


@pytest.mark.parametrize("kind", ["fork", "pr"])
def test_cancel_for_replaced_orchestrator_releases_pin(tmp_path: Path, seams, monkeypatch, kind):
    from jailbee.orchestration import manifests
    from jailbee.orchestration.broker_state import BrokerMemory

    rig = Rig(tmp_path)
    _queue(rig, ["fix/1"], kind=kind)
    req = load_queue(tmp_path)["proj-orch"][0]
    state.cancel_queued(
        tmp_path, "proj-orch", state.CancelledRequest(req, "cancel-1", "old-uuid", "status-1")
    )
    unpin = MagicMock()
    monkeypatch.setattr("jailbee.git.delete_ref_checked", unpin)
    deliver = MagicMock()
    monkeypatch.setattr("jailbee.orchestration.broker_replies.deliver", deliver)

    manifests.settle_queue(rig.ctx(), BrokerMemory())

    unpin.assert_called_once_with(rig.cfg.repo_root, "refs/jailbee/fix-1/HEAD")
    assert state.load_cancellations(tmp_path) == []
    deliver.assert_not_called()


def test_pending_cancel_protects_name_from_another_orchestrator(tmp_path: Path, seams, monkeypatch):
    from jailbee.git import GitError
    from jailbee.orchestration.protocol import CancelManifest

    rig = Rig(tmp_path, running=1)
    _queue(rig, ["fix/1"])
    monkeypatch.setattr("jailbee.git.delete_ref_checked", MagicMock(side_effect=GitError("locked")))
    actions.handle_cancel(
        rig.ctx(), CancelManifest(version=1, id="cancel-1", type="cancel", request="m0")
    )
    rig.children.append(rig.sender)
    rig.sender = Node("proj-other", "other", True, rig.sender.config)
    assert actions.handle_spawn(rig.ctx(), _m(mid="other")) == Outcome(
        "refused", "a request for `fix-1` is already queued"
    )
    seams["pin"].assert_not_called()


def test_vanished_cancel_owner_does_not_reserve_name(tmp_path: Path, seams, monkeypatch):
    from jailbee.git import GitError
    from jailbee.orchestration.protocol import CancelManifest

    rig = Rig(tmp_path, running=1)
    _queue(rig, ["fix/1"])
    monkeypatch.setattr("jailbee.git.delete_ref_checked", MagicMock(side_effect=GitError("locked")))
    actions.handle_cancel(
        rig.ctx(), CancelManifest(version=1, id="cancel-1", type="cancel", request="m0")
    )
    assert state.load_cancellations(tmp_path)
    rig.sender = Node("proj-other", "other", True, rig.sender.config)

    assert actions.handle_spawn(rig.ctx(), _m(mid="other")).state == "started"
    seams["pin"].assert_called_once()
    # A later namesake of the old owner must not delete this new spawn's pin.
    rig.sender = Node("proj-orch", "orch", True, rig.sender.config)
    unpin = MagicMock()
    monkeypatch.setattr("jailbee.git.delete_ref_checked", unpin)
    actions.settle_cancellations(rig.ctx())
    unpin.assert_not_called()
    assert state.load_cancellations(tmp_path) == []


def test_cancel_reply_retry_uses_same_status_id(tmp_path: Path, seams, monkeypatch):
    from jailbee.orchestration.protocol import CancelManifest
    from jailbee.orchestration.store import BrokerStore, store_path

    rig = Rig(tmp_path, running=1)
    rig.sender = Node(
        "proj-orch", "orch", True, {**rig.sender.config, "volatile.uuid": "orch-uuid"}
    )
    _queue(rig, ["fix/1"], kind="new")
    original = actions.settle_cancellations
    from jailbee.orchestration import state as queue_state

    finish = queue_state.finish_cancellation
    monkeypatch.setattr(
        queue_state, "finish_cancellation", MagicMock(side_effect=OSError("crash after reply"))
    )
    actions.handle_cancel(
        rig.ctx(), CancelManifest(version=1, id="cancel-1", type="cancel", request="m0")
    )
    monkeypatch.setattr(queue_state, "finish_cancellation", finish)
    original(rig.ctx())
    statuses = BrokerStore(store_path(tmp_path)).unacked("orch-uuid")
    assert len(statuses) == 1
    assert statuses[0].item["state"] == "refused"


def test_queued_name_cannot_be_pinned_by_another_orchestrator(tmp_path: Path, seams):
    rig = Rig(tmp_path, running=1)
    assert actions.handle_spawn(rig.ctx(), _m()).state == "queued"
    rig.sender = Node("proj-other", "other", True, rig.sender.config)
    assert actions.handle_spawn(rig.ctx(), _m(mid="other")) == Outcome(
        "refused", "a request for `fix-1` is already queued"
    )
    assert seams["pin"].call_count == 1
    assert list(load_queue(tmp_path)) == ["proj-orch"]


def test_handler_registered() -> None:
    assert actions.HANDLERS["spawn"] is actions.handle_spawn


def test_new_spawn_queues_behind_nonempty_queue(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    rig = Rig(tmp_path, limit=3)
    _queue(rig, ["fix/1"])
    out = actions.handle_spawn(rig.ctx(), _m("fix/2", mid="a2"))
    assert out == Outcome("queued", "queued at position 2")
    seams["start"].assert_not_called()


def test_drain_without_grant_does_nothing(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, limit=2)
    _queue(rig, ["fix/1"])
    rig.sender = Node(full="proj-orch", short="orch", running=True, config={})
    assert actions.drain_queue(rig.ctx()) == []
    seams["start"].assert_not_called()
    assert len(load_queue(tmp_path)["proj-orch"]) == 1


def test_drain_dequeues_new_kind_without_fork(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, limit=2)
    _queue(rig, ["fix/1"], kind="new")
    ((_, out),) = actions.drain_queue(rig.ctx())
    assert out.state == "started"
    assert seams["start"].call_args.kwargs["fork"] is None


def _jobs(monkeypatch: pytest.MonkeyPatch, rows: dict[str, MagicMock]) -> None:
    monkeypatch.setattr("sqlmodel.Session", MagicMock())
    monkeypatch.setattr("jailbee.db.get_engine", MagicMock())
    monkeypatch.setattr("jailbee.background.list_all_jobs", lambda _s: rows)


def _job(pid: int, phase: str = "cloning") -> MagicMock:
    return MagicMock(op_kind="create", container_prefix="proj", pid=pid, phase=phase)


def test_live_jobs_counts_alive_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    _jobs(monkeypatch, {"proj-x": _job(4242)})
    monkeypatch.setattr("jailbee.background.worker_alive", lambda _p, **_kw: True)
    assert actions.live_create_jobs("proj") == {"proj-x"}


def test_live_jobs_skips_terminal_phase(monkeypatch: pytest.MonkeyPatch) -> None:
    from jailbee.background import TERMINAL_PHASES

    phase = sorted(TERMINAL_PHASES)[0]
    _jobs(monkeypatch, {"proj-x": _job(4242, phase)})
    monkeypatch.setattr("jailbee.background.worker_alive", lambda _p, **_kw: True)
    assert actions.live_create_jobs("proj") == set()


def test_live_jobs_skips_pid_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    _jobs(monkeypatch, {"proj-x": _job(0)})
    monkeypatch.setattr("jailbee.background.worker_alive", lambda _p, **_kw: True)
    assert actions.live_create_jobs("proj") == set()


def _granted(rig: Rig, **grant: object) -> None:
    rig.sender = Node(
        full="proj-orch",
        short="orch",
        running=True,
        config={labels.GRANT: Grant.model_validate(grant).to_label()},
    )


def _queue_rights(rig: Rig, kind: str = "new", **rights: object) -> None:
    req = QueuedRequest(
        manifest_id="m0",
        child_full=_full(rig, "fix/1"),
        kind=kind,
        commit=None,
        queued_at="t",
        branch="fix/1" if kind != "restart" else "",
        base=None,
        prompt="p",
        rights=ChildRights.model_validate(rights).model_dump(mode="json")
        if kind != "restart"
        else {},
    )
    save_queue(rig.root, {"proj-orch": [req]})


def test_queued_spawn_rechecked_when_grant_narrowed(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    """Rights valid at queue time, mount removed from the grant before dequeue."""
    rig = Rig(tmp_path)
    rig.cfg = rig.cfg.model_copy(update={"optional_mounts": {"data": MagicMock()}})
    _queue_rights(rig, mounts=["data"])
    _granted(rig, max_running_children=1)  # grantable mounts now empty
    ((_, out),) = actions.drain_queue(rig.ctx())
    assert out == Outcome("refused", "mount 'data' is not grantable")
    seams["start"].assert_not_called()


def test_queued_spawn_rechecked_against_repo_cap(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.orchestration.grant import RepoCap

    rig = Rig(tmp_path)
    _granted(rig, max_running_children=1, grantable={"loose": True})
    _queue_rights(rig, loose=True)
    monkeypatch.setattr(actions.profiles, "repo_cap", lambda cfg: RepoCap(loose=False))
    ((_, out),) = actions.drain_queue(rig.ctx())
    assert out == Outcome("refused", "loose network mode is not grantable")
    seams["start"].assert_not_called()


def test_queued_spawn_with_valid_rights_still_starts(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    rig = Rig(tmp_path)
    rig.cfg = rig.cfg.model_copy(update={"optional_mounts": {"data": MagicMock()}})
    _granted(rig, max_running_children=1, grantable={"mounts": ["data"]})
    _queue_rights(rig, mounts=["data"])
    ((_, out),) = actions.drain_queue(rig.ctx())
    assert out.state == "started"


def test_queued_restart_refused_when_restart_revoked(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    _granted(rig, max_running_children=1, operations=["spawn", "message", "stop"])
    child = Node(
        full=_full(rig, "fix/1"),
        short="fix-1",
        running=False,
        config={labels.SPAWNED_BY: "proj-orch"},
    )
    rig.children = [child]
    _queue_rights(rig, kind="restart")
    boot = MagicMock()
    monkeypatch.setattr(actions.lifecycle, "boot_container", boot)
    ((_, out),) = actions.drain_queue(rig.ctx())
    assert out == Outcome("refused", "operation `restart` is not in this container's grant")
    boot.assert_not_called()


def test_spawn_refused_while_same_child_is_being_created(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    """A second spawn for the branch before the worker's `incus init` must not start twice."""
    rig = Rig(tmp_path, limit=3)
    seams["jobs"].return_value = {_full(rig, "fix/1")}
    out = actions.handle_spawn(rig.ctx(), _m("fix/1", mid="a2"))
    assert out == Outcome("refused", "container `fix-1` is already being created")
    seams["start"].assert_not_called()


def test_queued_spawn_refused_while_same_child_is_being_created(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    rig = Rig(tmp_path, limit=3)
    _queue(rig, ["fix/1"], kind="new")
    seams["jobs"].return_value = {_full(rig, "fix/1")}
    ((_, out),) = actions.drain_queue(rig.ctx())
    assert out == Outcome("refused", "container `fix-1` is already being created")
    seams["start"].assert_not_called()


def test_restart_refused_while_child_is_being_created(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.orchestration.protocol import RestartManifest

    rig = Rig(tmp_path, limit=3)
    full = _full(rig, "fix/1")
    rig.children = [
        Node(full=full, short="fix-1", running=False, config={labels.SPAWNED_BY: "proj-orch"})
    ]
    seams["jobs"].return_value = {full}
    boot = MagicMock()
    monkeypatch.setattr(actions.lifecycle, "boot_container", boot)
    m = RestartManifest(version=1, id="r1", type="restart", child="fix-1", prompt="again")
    out = actions.handle_restart(rig.ctx(), m)
    assert out == Outcome("refused", "child `fix-1` is still being created")
    _queue_rights(rig, kind="restart")
    ((_, queued_out),) = actions.drain_queue(rig.ctx())
    assert queued_out == Outcome("refused", "child `fix-1` is still being created")
    boot.assert_not_called()


def test_drain_persists_each_pop_before_starting(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    """At most once: a crash inside the starter must not start the request again."""
    rig = Rig(tmp_path, limit=3)
    _queue(rig, ["fix/1", "fix/2"])
    seen: list[list[str]] = []

    def start(ctx: object, plan: object, *, fork: object) -> Outcome:
        seen.append([r.manifest_id for r in load_queue(tmp_path).get("proj-orch", [])])
        raise RuntimeError("broker crashed mid-start")

    seams["start"].side_effect = start
    with pytest.raises(RuntimeError):
        actions.drain_queue(rig.ctx())
    assert seen == [["m1"]]
    assert [r.manifest_id for r in load_queue(tmp_path)["proj-orch"]] == ["m1"]


def test_handle_spawn_queues_the_runner(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.orchestration.runner import Runner

    monkeypatch.setattr(actions, "runner_problems", lambda *a, **k: [])
    rig = Rig(tmp_path, running=1)
    runner = Runner(agent="claude-jb", profile="grok")
    m = _m().model_copy(update={"runner": runner})
    assert actions.handle_spawn(rig.ctx(), m).state == "queued"
    (req,) = load_queue(rig.root)["proj-orch"]
    assert req.runner == {"agent": "claude-jb", "profile": "grok", "model": None}
    assert req.runner_set is True


def _queue_runner(rig: Rig, runner: dict[str, object] | None) -> None:
    req = QueuedRequest(
        manifest_id="m0",
        child_full=_full(rig, "fix/1"),
        kind="new",
        commit=None,
        queued_at="t",
        branch="fix/1",
        base=None,
        prompt="p",
        rights=ChildRights().model_dump(mode="json"),
        runner=runner,
        runner_set=runner is not None,
    )
    save_queue(rig.root, {"proj-orch": [req]})


def test_queued_spawn_rechecks_runner(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    """The runner was fine at queue time; its LiteLLM profile is gone at dequeue."""
    rig = Rig(tmp_path)
    _queue_runner(rig, {"agent": "claude-jb", "profile": "gone", "model": None})
    ((_, out),) = actions.drain_queue(rig.ctx())
    assert out.state == "refused"
    assert "agent `claude` is not enabled in this repo" in out.detail
    seams["start"].assert_not_called()


def test_queued_spawn_with_valid_runner_carries_it(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.orchestration.runner import Runner

    monkeypatch.setattr(actions, "runner_problems", lambda *a, **k: [])
    rig = Rig(tmp_path)
    _queue_runner(rig, {"agent": "claude-jb", "profile": "grok", "model": None})
    ((_, out),) = actions.drain_queue(rig.ctx())
    assert out.state == "started"
    plan = seams["start"].call_args.args[1]
    assert plan.runner == Runner(agent="claude-jb", profile="grok")


def test_old_queue_entries_load_without_runner(tmp_path: Path) -> None:
    import json

    entry = {
        "manifest_id": "m0",
        "child_full": "proj-fix-1",
        "kind": "new",
        "commit": None,
        "queued_at": "t",
        "branch": "fix/1",
        "base": None,
        "prompt": "p",
        "rights": {},
    }
    (tmp_path / "queue.json").write_text(
        json.dumps({"version": 1, "queues": {"proj-orch": [entry]}})
    )
    (req,) = load_queue(tmp_path)["proj-orch"]
    assert req.runner is None and req.runner_set is False


def test_queued_restart_carries_runner_and_rechecks_it(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Queued with a runner whose LiteLLM profile is served; gone at dequeue."""
    from jailbee.config.models_litellm import LiteLLMConfig, LiteLLMRepoView
    from jailbee.orchestration.protocol import RestartManifest
    from tests.conftest import with_agent

    rig = Rig(tmp_path, running=1)
    cfg = make_config(tmp_path, agents={"claude": {"enabled": True}})
    cfg = with_agent(cfg, "claude", prompt_args="-p")
    cfg._litellm_view = LiteLLMRepoView(config=LiteLLMConfig(enabled=True))
    rig.cfg = cfg.model_copy(update={"container_prefix": "proj"})
    served = {"json": {"default_profile": "grok", "profiles": {"grok": {}}}}
    payload = MagicMock(return_value=served)
    monkeypatch.setattr("jailbee.orchestration.runner.litellm.container_sync_payload", payload)
    child = Node("proj-c1", "c1", False, {labels.SPAWNED_BY: "proj-orch"})
    rig.children.append(child)
    m = RestartManifest.model_validate(
        {
            "version": 1,
            "id": "r1",
            "type": "restart",
            "child": "c1",
            "prompt": "go",
            "runner": {"agent": "claude-jb", "profile": "grok"},
        }
    )
    assert actions.handle_restart(rig.ctx(), m).state == "queued"
    (req,) = load_queue(rig.root)["proj-orch"]
    assert req.runner == {"agent": "claude-jb", "profile": "grok", "model": None}
    assert req.runner_set is True
    # A null runner is queued as "set to nothing", distinct from absent.
    save_queue(rig.root, {})
    null = RestartManifest.model_validate({**m.model_dump(exclude={"runner"}), "runner": None})
    assert actions.handle_restart(rig.ctx(), null).state == "queued"
    (req2,) = load_queue(rig.root)["proj-orch"]
    assert req2.runner is None and req2.runner_set is True
    save_queue(rig.root, {"proj-orch": [req]})
    # At dequeue the profile is gone: refused, labels untouched, no boot.
    payload.return_value = {"json": {"default_profile": None, "profiles": {}}}
    rig.children[0] = Node("proj-c0", "c0", False, {labels.SPAWNED_BY: "proj-orch"})
    ((_, out),) = actions.drain_queue(rig.ctx())
    assert out.state == "refused"
    assert "LiteLLM profile `grok` is not served" in out.detail
    rig.incus.config_set.assert_not_called()
    rig.incus.config_unset_checked.assert_not_called()


@pytest.mark.parametrize("initial", ["haiku", None])
def test_queued_spawn_pins_default(tmp_path, seams, monkeypatch, initial):
    from jailbee.config.models_orchestration import OrchestrationView
    from jailbee.orchestration.runner_model import Runner

    rig = Rig(tmp_path, running=1)
    runner = Runner(agent="claude", model=initial) if initial else None
    rig.cfg._orchestration_view = OrchestrationView(
        default_runner=runner, default_runner_source="repo" if runner else None
    )
    monkeypatch.setattr(actions, "runner_problems", lambda *args: [])
    assert actions.handle_spawn(rig.ctx(), _m(kind="new")).state == "queued"
    rig.cfg._orchestration_view = OrchestrationView(
        default_runner=Runner(agent="claude", model="opus"), default_runner_source="repo"
    )
    rig.children.clear()
    actions.drain_queue(rig.ctx())
    assert seams["start"].call_args.args[1].runner == runner


@pytest.mark.parametrize("initial", ["haiku", None])
def test_queued_null_restart_pins_default(tmp_path, seams, monkeypatch, initial):
    from jailbee.config.models_orchestration import OrchestrationView
    from jailbee.orchestration.protocol import RestartManifest
    from jailbee.orchestration.runner_model import Runner

    rig = Rig(tmp_path, running=1)
    child = Node("proj-c1", "c1", False, {labels.SPAWNED_BY: "proj-orch"})
    rig.children.append(child)
    runner = Runner(agent="claude", model=initial) if initial else None
    rig.cfg._orchestration_view = OrchestrationView(
        default_runner=runner, default_runner_source="repo" if runner else None
    )
    monkeypatch.setattr(actions, "runner_problems", lambda *args: [])
    boot = MagicMock(return_value=Outcome("started", "ok"))
    monkeypatch.setattr(actions, "_boot", boot)
    m = RestartManifest.model_validate(
        {"version": 1, "id": "r1", "type": "restart", "child": "c1", "prompt": "go", "runner": None}
    )
    assert actions.handle_restart(rig.ctx(), m).state == "queued"
    rig.cfg._orchestration_view = OrchestrationView(
        default_runner=Runner(agent="claude", model="opus"), default_runner_source="repo"
    )
    rig.children = [child]
    actions.drain_queue(rig.ctx())
    assert boot.call_args.kwargs["runner"] == runner
    assert boot.call_args.kwargs["set_runner"] is True


def _block_reservations_import(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from pathlib import Path as _Path

    source = tmp_path / state.RESERVATIONS_FILE
    source.write_text('{"reservations": {}}')
    original = _Path.read_text

    def unreadable(self: _Path, *args: object, **kwargs: object) -> str:
        if self == source:
            raise PermissionError("denied")
        return original(self, *args, **kwargs)  # type: ignore[arg-type]  # pass-through wrapper

    monkeypatch.setattr(_Path, "read_text", unreadable)


def test_spawn_is_refused_retryably_while_reservations_import_is_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seams: dict[str, MagicMock]
) -> None:
    rig = Rig(tmp_path, limit=1)
    _block_reservations_import(tmp_path, monkeypatch)
    outcome = actions.dispatch(rig.ctx(), _m())
    assert outcome is not None and outcome.state == "refused"
    assert "try again" in outcome.detail
    seams["start"].assert_not_called()


def test_drain_and_prune_leave_queue_alone_while_reservations_import_is_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seams: dict[str, MagicMock]
) -> None:
    rig = Rig(tmp_path, limit=3)
    entry = QueuedRequest(
        manifest_id="q1",
        child_full="proj-q1",
        kind="fork",
        commit="c0ffee",
        queued_at="t",
        branch="fix/q1",
        base=None,
        prompt="p",
        rights={},
        runner=None,
        runner_set=False,
        on_done="report",
    )
    save_queue(tmp_path, {"proj-orch": [entry]})
    _block_reservations_import(tmp_path, monkeypatch)
    assert actions.drain_queue(rig.ctx()) == []
    actions.prune_reservations(tmp_path)
    assert load_queue(tmp_path) == {"proj-orch": [entry]}
    seams["start"].assert_not_called()


def _base_rig(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    autofetch: bool,
    remotes: list[str],
    local: set[str],
) -> Rig:
    """A full rig whose git probes answer from `remotes` and the local branch set."""
    rig = Rig(tmp_path, limit=1, running=1)  # at the limit: an accepted spawn queues
    rig.cfg = rig.cfg.model_copy(
        update={"new": rig.cfg.new.model_copy(update={"autofetch": autofetch})}
    )
    monkeypatch.setattr("jailbee.git.list_remotes", lambda root: remotes)
    monkeypatch.setattr(lifecycle, "list_remotes", lambda root: remotes)
    monkeypatch.setattr(lifecycle, "branch_exists_in_source", lambda root, remote, b: False)
    monkeypatch.setattr(lifecycle, "branch_exists_locally", lambda root, b: b in local)
    monkeypatch.setattr(lifecycle, "rev_parse_remote", lambda root, remote, b: None)
    return rig


def _new_with_base(base: str) -> SpawnManifest:
    m = _m("fix/1", kind="new")
    return m.model_copy(update={"base": base})


def test_missing_base_without_remote_refused_before_queueing(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = _base_rig(tmp_path, monkeypatch, autofetch=True, remotes=[], local=set())
    out = actions.handle_spawn(rig.ctx(), _new_with_base("no-such-branch"))
    assert out.state == "refused"
    assert "branch 'no-such-branch' not found" in out.detail
    assert load_queue(tmp_path) == {}
    seams["start"].assert_not_called()


def test_missing_base_refusal_is_one_line(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The creation error spans lines; the reply detail renders control chars as `?`."""
    rig = _base_rig(tmp_path, monkeypatch, autofetch=True, remotes=[], local=set())
    out = actions.handle_spawn(rig.ctx(), _new_with_base("no-such-branch"))
    assert "\n" not in out.detail
    assert "  " not in out.detail


def test_missing_base_with_autofetch_off_refused(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = _base_rig(tmp_path, monkeypatch, autofetch=False, remotes=["origin"], local=set())
    out = actions.handle_spawn(rig.ctx(), _new_with_base("no-such-branch"))
    assert out.state == "refused"
    assert "no-such-branch" in out.detail
    assert load_queue(tmp_path) == {}


def test_missing_base_with_autofetch_and_remote_refused(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = _base_rig(tmp_path, monkeypatch, autofetch=True, remotes=["origin"], local=set())
    monkeypatch.setattr("jailbee.git.list_remotes", lambda root: [rig.cfg.upstream_remote])
    monkeypatch.setattr(lifecycle, "list_remotes", lambda root: [rig.cfg.upstream_remote])
    out = actions.handle_spawn(rig.ctx(), _new_with_base("nowhere"))
    assert out.state == "refused"
    assert "nowhere" in out.detail
    assert load_queue(tmp_path) == {}


def test_base_only_as_remote_ref_queues(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = _base_rig(tmp_path, monkeypatch, autofetch=False, remotes=["origin"], local=set())
    monkeypatch.setattr(lifecycle, "list_remotes", lambda root: [rig.cfg.upstream_remote])
    monkeypatch.setattr(lifecycle, "rev_parse_remote", lambda root, remote, b: "abc123")
    out = actions.handle_spawn(rig.ctx(), _new_with_base("upstream-only"))
    assert out == Outcome("queued", "queued at position 1")


def test_existing_container_branch_makes_base_an_anchor(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = _base_rig(tmp_path, monkeypatch, autofetch=False, remotes=[], local={"fix/1"})
    monkeypatch.setattr(lifecycle, "branch_exists_in_source", lambda root, remote, b: True)
    out = actions.handle_spawn(rig.ctx(), _new_with_base("bogus"))
    assert out == Outcome("queued", "queued at position 1")


def test_existing_local_base_queues_as_before(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = _base_rig(tmp_path, monkeypatch, autofetch=False, remotes=[], local={"develop"})
    out = actions.handle_spawn(rig.ctx(), _new_with_base("develop"))
    assert out == Outcome("queued", "queued at position 1")
