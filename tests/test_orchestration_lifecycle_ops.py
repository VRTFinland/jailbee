from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

from jailbee.global_config import GlobalConfig
from jailbee.incus import IncusError
from jailbee.orchestration import actions, labels
from jailbee.orchestration.actions import ActionContext, Node, Outcome
from jailbee.orchestration.grant import Grant
from jailbee.orchestration.protocol import DestroyManifest, RestartManifest, StopManifest
from jailbee.orchestration.state import load_queue
from jailbee.stopping import stop_container as _real_stop_container
from tests.conftest import make_config

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("JAILBEE_ROLE", raising=False)


class Rig:
    def __init__(
        self,
        tmp_path: Path,
        *,
        running: bool = False,
        limit: int = 1,
        config: dict[str, str] | None = None,
    ) -> None:
        self.cfg = make_config(tmp_path).model_copy(update={"container_prefix": "proj"})
        self.sender = Node(
            "proj-orch",
            "orch",
            True,
            {labels.GRANT: Grant.model_validate({"max_running_children": limit}).to_label()},
        )
        self.child = Node(
            "proj-c1", "c1", running, {labels.SPAWNED_BY: "proj-orch", **(config or {})}
        )
        self.stranger = Node("proj-x", "x", True, {})
        self.incus = MagicMock()
        self.incus.config_get.return_value = ""
        self.incus.config_get_checked.side_effect = lambda full, key: self.sender.config.get(key)
        self.root = tmp_path

    def ctx(self) -> ActionContext:
        nodes = {n.full: n for n in [self.sender, self.child, self.stranger]}
        return ActionContext(
            self.cfg, GlobalConfig(), self.incus, self.root, self.sender, nodes,
            datetime(2026, 10, 25, tzinfo=UTC),
        )  # fmt: skip


@pytest.fixture
def seams(monkeypatch: pytest.MonkeyPatch) -> dict[str, MagicMock]:
    m = {
        "jobs": MagicMock(return_value=set()),
        "stop": MagicMock(return_value=False),
        "boot": MagicMock(
            return_value=__import__("types").SimpleNamespace(pid=12345, log_path="/tmp/boot.log")
        ),
        "destroy": MagicMock(),
        "head": MagicMock(return_value="aaa"),
    }
    from jailbee.orchestration.child_outbox import PendingGithub

    monkeypatch.setattr(
        "jailbee.orchestration.child_outbox.probe",
        MagicMock(return_value=PendingGithub((), (), ())),
    )
    monkeypatch.setattr(actions, "live_create_jobs", m["jobs"])
    monkeypatch.setattr(actions.stopping, "stop_container", m["stop"])
    monkeypatch.setattr("jailbee.create_flow.launch_boot_background", m["boot"])
    monkeypatch.setattr(actions.lifecycle, "destroy_container", m["destroy"])
    monkeypatch.setattr(actions.sync, "_container_head_oid", m["head"])
    monkeypatch.setattr(actions.sync, "_container_status_dirty", MagicMock(return_value=False))
    monkeypatch.setattr(actions.lifecycle, "container_repo_dir", MagicMock(return_value="/r"))
    return m


@pytest.mark.parametrize("running", [True, False])
@pytest.mark.parametrize("count", [0, 1])
def test_destroy_guard_counts_the_child_outbox_in_the_store(
    tmp_path, seams, monkeypatch, count, running
):
    from jailbee.orchestration import child_outbox

    config = {labels.LAST_IMPORT: "aaa", "volatile.uuid": "uuid-c1"}
    if not running:
        config[labels.STOPPED_HEAD] = "aaa"
    rig = Rig(tmp_path, running=running, config=config)
    pending = child_outbox.PendingGithub(("a.json",) if count else (), (), ())
    probe = MagicMock(return_value=pending)
    monkeypatch.setattr(child_outbox, "probe", probe)
    reason = actions.destroy_guard(rig.ctx(), rig.child)
    if count:
        assert reason == child_outbox.describe("c1", pending)
    else:
        assert reason is None
    probe.assert_called_once_with("uuid-c1")


def test_destroy_guard_keeps_unknown_outbox(tmp_path, seams, monkeypatch):
    from jailbee.orchestration import child_outbox

    rig = Rig(tmp_path, running=True, config={labels.LAST_IMPORT: "aaa"})
    monkeypatch.setattr(
        child_outbox, "probe", MagicMock(side_effect=child_outbox.ChildOutboxError("read"))
    )
    reason = actions.destroy_guard(rig.ctx(), rig.child)
    assert reason and "outbox could not be checked" in reason and "force: true" in reason


def test_destroy_guard_ignores_a_legacy_stopped_outbox_record(tmp_path, seams):
    rig = Rig(
        tmp_path,
        config={
            labels.LAST_IMPORT: "aaa",
            labels.STOPPED_HEAD: "aaa",
            labels.STOPPED_OUTBOX: "2",
        },
    )
    assert actions.destroy_guard(rig.ctx(), rig.child) is None


def test_stop_no_longer_records_an_outbox_count(tmp_path, seams, monkeypatch):
    from jailbee.orchestration import child_outbox

    rig = Rig(tmp_path, running=True)
    store = Labels(rig)
    probe = MagicMock()
    monkeypatch.setattr(child_outbox, "probe", probe)
    assert actions.handle_stop(rig.ctx(), _stop()).state == "done"
    assert labels.STOPPED_OUTBOX not in store.store
    probe.assert_not_called()
    seams["stop"].assert_called_once()


@pytest.mark.parametrize("automatic", [False, True])
@pytest.mark.parametrize("fails", [False, True])
def test_destroy_settles_only_its_childs_idle_notices(tmp_path, seams, automatic, fails):
    from jailbee.orchestration import finishing
    from jailbee.orchestration.store import BrokerStore, store_path

    rig = Rig(
        tmp_path,
        config={
            labels.LAST_IMPORT: "aaa",
            labels.STOPPED_HEAD: "aaa",
            labels.PENDING_DESTROY: "aaa",
        },
    )
    rig.sender.config["volatile.uuid"] = "orch-uuid"
    rig.incus.list_containers.return_value = [{"name": rig.child.full, "config": rig.child.config}]
    st = BrokerStore(store_path(tmp_path))
    for kind in ("idle", "note", "blocked", "done", "question"):
        item = {"id": kind, "type": "message", "kind": kind, "from": "c1"}
        if kind != "idle":
            item["origin_id"] = f"{kind}-20261025T000000Z-ab12"  # relayed from the child
        st.insert_item("orch-uuid", rig.sender.full, item, now=1)
    # Broker-written agent-exit notices: marked, and a pre-marker (legacy) row.
    for ident, marker in (("agent-exit", {"broker_generated": True}), ("legacy-exit", {})):
        st.insert_item(
            "orch-uuid",
            rig.sender.full,
            {
                "id": ident,
                "type": "message",
                "kind": "blocked",
                "from": "c1",
                "body": "the agent `claude` exited with status 0 without accepted done",
                "in_reply_to": "r1",
                **marker,
            },
            now=1,
        )
    st.insert_item(
        "orch-uuid",
        rig.sender.full,
        {
            "id": "other-child-exit",
            "type": "message",
            "kind": "blocked",
            "from": "c2",
            "body": "the agent `claude` exited",
            "broker_generated": True,
        },
        now=1,
    )
    st.insert_item(
        "orch-uuid",
        rig.sender.full,
        {
            "id": "other-child",
            "type": "message",
            "kind": "idle",
            "from": "c2",
        },
        now=1,
    )
    st.insert_item(
        "other-uuid",
        "proj-other",
        {
            "id": "idle",
            "type": "message",
            "kind": "idle",
            "from": "c1",
        },
        now=1,
    )
    st.insert_item(
        "orch-uuid",
        rig.sender.full,
        {
            "id": "status",
            "type": "status",
            "state": "done",
            "from": "c1",
        },
        now=1,
    )
    st.insert_item(
        "orch-uuid",
        rig.sender.full,
        {
            "id": "already-read",
            "type": "message",
            "kind": "idle",
            "from": "c1",
        },
        now=1,
    )
    st.ack("orch-uuid", "already-read", now=2)
    if fails:
        seams["destroy"].side_effect = RuntimeError("busy")
    if automatic:
        finishing.settle_destroys(rig.ctx())
    else:
        outcome = actions.handle_destroy(rig.ctx(), _destroy())
        assert outcome.state == ("refused" if fails else "done")
    expected = ["note", "blocked", "done", "question", "other-child-exit", "other-child", "status"]
    unread = st.unacked("orch-uuid")
    if automatic and fails:
        assert unread[-1].item["kind"] == "note"
        assert "could not be destroyed: busy" in unread[-1].item["body"]
        unread = unread[:-1]
    stale = ["idle", "agent-exit", "legacy-exit"]
    if fails:
        expected = [*stale[:1], *expected[:4], *stale[1:], *expected[4:]]
    assert [item.id for item in unread] == expected
    assert [item.id for item in st.unacked("other-uuid")] == ["idle"]
    assert st.get("orch-uuid", "already-read").acked_at == 2
    assert st.get("orch-uuid", "idle").acked_at == (None if fails else rig.ctx().now.timestamp())
    # Only a successful destroy is recorded, so only then may a notice read "destroyed".
    from jailbee.orchestration import idle_cleanup

    assert idle_cleanup.destroyed_children(st, "orch-uuid") == (
        {} if fails else {"c1": rig.ctx().now.timestamp()}
    )


@pytest.mark.parametrize("failure", ["store", "snapshot"])
def test_automatic_destroy_preparation_failure_does_not_block_other_children(
    tmp_path, seams, monkeypatch, caplog, failure
):
    from dataclasses import replace

    from jailbee.orchestration import finishing
    from jailbee.orchestration.store import BrokerStore, StoreError, store_path

    rig = Rig(
        tmp_path,
        config={
            labels.LAST_IMPORT: "aaa",
            labels.STOPPED_HEAD: "aaa",
            labels.PENDING_DESTROY: "aaa",
            "volatile.uuid": "child-uuid",
        },
    )
    rig.sender.config["volatile.uuid"] = "orch-uuid"
    other = replace(rig.child, full="proj-c2", short="c2")
    ctx = rig.ctx()
    ctx.nodes[other.full] = other
    rig.incus.list_containers.return_value = [
        {"name": child.full, "config": child.config} for child in (rig.child, other)
    ]
    st = BrokerStore(store_path(tmp_path))
    for child in (rig.child, other):
        st.insert_item(
            "orch-uuid",
            rig.sender.full,
            {"id": child.short, "type": "message", "kind": "idle", "from": child.short},
            now=1,
        )
    if failure == "store":
        real_unacked = BrokerStore.unacked

        def unacked(self, *args, **kwargs):
            if not getattr(unacked, "failed", False):
                unacked.failed = True
                raise StoreError("locked")
            return real_unacked(self, *args, **kwargs)

        monkeypatch.setattr(BrokerStore, "unacked", unacked)
    else:
        from jailbee.orchestration import idle_cleanup

        real_write = idle_cleanup.atomic_write_text
        writes = []

        def write(path, text):
            writes.append(path)
            if len(writes) == 1:
                raise OSError("disk full")
            real_write(path, text)

        monkeypatch.setattr(idle_cleanup, "atomic_write_text", write)

    finishing.settle_destroys(ctx)

    seams["destroy"].assert_called_once_with(rig.cfg, rig.incus, other.full, force=True)
    assert [item.id for item in st.unacked("orch-uuid")] == ["c1"]
    assert ctx.nodes.get(rig.child.full) == rig.child
    assert "idle cleanup" in caplog.text
    rig.incus.config_unset_checked.assert_not_called()


@pytest.mark.parametrize("automatic,failure", [(False, "store"), (False, "spool"), (True, "store")])
def test_destroy_retries_idle_cleanup_after_io_failure(
    tmp_path, seams, monkeypatch, automatic, failure
):
    from jailbee.orchestration import broker, broker_state, finishing, outbox
    from jailbee.orchestration.journal import Journal
    from jailbee.orchestration.state import pending_dir
    from jailbee.orchestration.store import BrokerStore, StoreError, store_path

    rig = Rig(
        tmp_path,
        config={
            labels.LAST_IMPORT: "aaa",
            labels.STOPPED_HEAD: "aaa",
            labels.PENDING_DESTROY: "aaa",
            "volatile.uuid": "child-uuid",
        },
    )
    rig.sender.config["volatile.uuid"] = "orch-uuid"
    rig.incus.list_containers.return_value = [{"name": rig.child.full, "config": rig.child.config}]
    st = BrokerStore(store_path(tmp_path))
    st.insert_item(
        "orch-uuid",
        rig.sender.full,
        {
            "id": "idle",
            "type": "message",
            "kind": "idle",
            "from": "c1",
        },
        now=rig.ctx().now.timestamp() + 0.5,
    )
    directory = pending_dir(tmp_path, rig.sender.full)
    directory.mkdir(parents=True)
    path = directory / "idle.json"
    real_ack = BrokerStore.ack_child_idle
    real_save = outbox.save_pending

    if not automatic:
        real_save(
            path,
            {
                "id": "parked-idle",
                "type": "message",
                "kind": "idle",
                "from": "c1",
            },
            recipient_uuid="orch-uuid",
        )

    def unavailable(*args, **kwargs):
        raise StoreError("locked")

    monkeypatch.setattr(
        BrokerStore if failure == "store" else outbox,
        "ack_child_idle" if failure == "store" else "save_pending",
        unavailable,
    )
    if automatic:
        finishing.settle_destroys(rig.ctx())
    else:
        assert actions.handle_destroy(rig.ctx(), _destroy()).state == "done"
    assert [item.id for item in st.unacked("orch-uuid")] == (["idle"] if failure == "store" else [])
    if not automatic:
        assert not outbox.load_pending(path).acked
    monkeypatch.setattr(BrokerStore, "ack_child_idle", real_ack)
    monkeypatch.setattr(outbox, "save_pending", real_save)
    if not automatic:
        assert (
            outbox.flush_pending(
                rig.incus, tmp_path, rig.sender.full, uid=None, recipient_uuid="orch-uuid"
            )
            == 1
        )
    # A later namesake's notices must survive a delayed cleanup retry.
    st.insert_item(
        "orch-uuid",
        rig.sender.full,
        {
            "id": "new-idle",
            "type": "message",
            "kind": "idle",
            "from": "c1",
        },
        now=rig.ctx().now.timestamp() + 1,
    )
    # A new broker memory simulates a broker restart with the child already gone.
    rig.incus.list_containers.return_value = [
        {
            "name": rig.sender.full,
            "config": {"volatile.uuid": "orch-uuid"},
            "status": "Stopped",
        }
    ]
    broker.tick(
        rig.incus,
        root=tmp_path,
        journal=Journal(tmp_path),
        now=rig.ctx().now,
        memory=broker_state.BrokerMemory(),
    )
    assert [item.id for item in st.unacked("orch-uuid")] == ["new-idle"]
    if not automatic:
        assert st.get("orch-uuid", "parked-idle").acked_at is not None
    seams["destroy"].assert_called_once()


@pytest.mark.parametrize("present_uuid", ["child-uuid", "replacement-uuid"])
def test_retry_checks_child_identity_before_settling_snapshot(tmp_path, seams, present_uuid):
    from jailbee.orchestration import idle_cleanup
    from jailbee.orchestration.store import BrokerStore, store_path

    rig = Rig(tmp_path, config={"volatile.uuid": "child-uuid"})
    rig.sender.config["volatile.uuid"] = "orch-uuid"
    st = BrokerStore(store_path(tmp_path))
    st.insert_item(
        "orch-uuid",
        rig.sender.full,
        {"id": "idle", "type": "message", "kind": "idle", "from": "c1"},
        now=1,
    )
    path = idle_cleanup.prepare(rig.ctx(), rig.child)
    assert path is not None
    st.insert_item(
        "orch-uuid",
        rig.sender.full,
        {"id": "later-idle", "type": "message", "kind": "idle", "from": "c1"},
        now=2,
    )
    idle_cleanup.retry(tmp_path, {rig.child.full: present_uuid})
    alive = present_uuid == "child-uuid"
    assert path.exists() == alive
    assert [item.id for item in st.unacked("orch-uuid")] == (
        ["idle", "later-idle"] if alive else ["later-idle"]
    )
    seams["destroy"].assert_not_called()


def test_tick_after_snapshot_crash_does_not_ack_a_living_child(tmp_path, seams):
    from jailbee.orchestration import broker, broker_state, idle_cleanup
    from jailbee.orchestration.journal import Journal
    from jailbee.orchestration.store import BrokerStore, store_path

    rig = Rig(tmp_path, config={"volatile.uuid": "child-uuid"})
    rig.sender.config["volatile.uuid"] = "orch-uuid"
    st = BrokerStore(store_path(tmp_path))
    st.insert_item(
        "orch-uuid",
        rig.sender.full,
        {"id": "idle", "type": "message", "kind": "idle", "from": "c1"},
        now=1,
    )
    path = idle_cleanup.prepare(rig.ctx(), rig.child)
    assert path is not None
    # The process dies after the durable snapshot but before the destroy call.
    rig.incus.list_containers.return_value = [
        {"name": child.full, "config": child.config, "status": "Stopped"}
        for child in (rig.sender, rig.child)
    ]
    broker.tick(
        rig.incus,
        root=tmp_path,
        journal=Journal(tmp_path),
        now=rig.ctx().now,
        memory=broker_state.BrokerMemory(),
    )
    assert path.exists()
    assert [item.id for item in st.unacked("orch-uuid")] == ["idle"]
    seams["destroy"].assert_not_called()


@pytest.mark.parametrize(
    "damage", ["json", "unreadable", "missing-field", "invalid-date", "invalid-ids"]
)
def test_retry_quarantines_unusable_intents_once(tmp_path, seams, monkeypatch, caplog, damage):
    import json
    from pathlib import Path

    from jailbee.orchestration import idle_cleanup
    from jailbee.orchestration.store import BrokerStore, store_path

    rig = Rig(tmp_path, config={"volatile.uuid": "child-uuid"})
    rig.sender.config["volatile.uuid"] = "orch-uuid"
    st = BrokerStore(store_path(tmp_path))
    st.insert_item(
        "orch-uuid",
        rig.sender.full,
        {"id": "idle", "type": "message", "kind": "idle", "from": "c1"},
        now=1,
    )
    path = idle_cleanup.prepare(rig.ctx(), rig.child)
    assert path is not None
    if damage == "json":
        path.write_text("{")
    elif damage == "unreadable":
        real_read = Path.read_text

        def read(self, *args, **kwargs):
            if self == path:
                raise PermissionError("unreadable intent")
            return real_read(self, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", read)
    else:
        data = json.loads(path.read_text())
        if damage == "missing-field":
            del data["recipient_uuid"]
        elif damage == "invalid-date":
            data["at"] = "not a date"
        else:
            data["ids"] = [None]
        path.write_text(json.dumps(data))

    idle_cleanup.retry(tmp_path, {})
    assert not path.exists()
    assert path.with_name(path.name + ".bad").exists()
    assert [item.id for item in st.unacked("orch-uuid")] == ["idle"]
    assert len(caplog.records) == 1
    idle_cleanup.retry(tmp_path, {})
    assert len(caplog.records) == 1


def test_destroy_settles_parked_idle_before_it_can_reach_the_inbox(tmp_path, seams):
    from jailbee.orchestration import outbox
    from jailbee.orchestration.state import pending_dir
    from jailbee.orchestration.store import BrokerStore, store_path

    rig = Rig(tmp_path)
    rig.sender.config["volatile.uuid"] = "orch-uuid"
    directory = pending_dir(tmp_path, rig.sender.full)
    directory.mkdir(parents=True)
    for ident, kind, sender, uuid, extra in (
        ("idle", "idle", "c1", "orch-uuid", {}),
        ("agent-exit", "blocked", "c1", "orch-uuid", {"broker_generated": True}),
        ("child-blocked", "blocked", "c1", "orch-uuid", {"origin_id": "blocked-1"}),
        ("question", "question", "c1", "orch-uuid", {"origin_id": "question-1"}),
        ("other-child", "idle", "c2", "orch-uuid", {}),
        ("old-orch", "idle", "c1", "old-uuid", {}),
    ):
        outbox.save_pending(
            directory / f"{ident}.json",
            {
                "id": ident,
                "type": "message",
                "kind": kind,
                "from": sender,
                **extra,
            },
            recipient_uuid=uuid,
        )
    assert actions.handle_destroy(rig.ctx(), _destroy(force=True)).state == "done"
    for ident in ("idle", "agent-exit"):
        assert outbox.load_pending(directory / f"{ident}.json").acked
    for ident in ("child-blocked", "question", "other-child", "old-orch"):
        assert not outbox.load_pending(directory / f"{ident}.json").acked
    assert (
        outbox.flush_pending(
            rig.incus, tmp_path, rig.sender.full, uid=None, recipient_uuid="orch-uuid"
        )
        == 5
    )
    st = BrokerStore(store_path(tmp_path))
    assert {item.id for item in st.unacked("orch-uuid")} == {
        "child-blocked",
        "question",
        "other-child",
    }
    assert st.get("orch-uuid", "idle").acked_at is not None
    assert st.get("orch-uuid", "agent-exit").acked_at is not None


def test_force_destroy_skips_pending_outbox_guard(tmp_path, seams, monkeypatch):
    from jailbee.orchestration import child_outbox

    rig = Rig(tmp_path, running=True, config={labels.LAST_IMPORT: "aaa"})
    probe = MagicMock(return_value=child_outbox.PendingGithub(("a.json",), (), ()))
    monkeypatch.setattr(child_outbox, "probe", probe)
    assert actions.handle_destroy(rig.ctx(), _destroy(force=True)).state == "done"
    probe.assert_not_called()
    seams["destroy"].assert_called_once()


def test_restart_invalidates_stopped_outbox_record(tmp_path, seams):
    rig = Rig(tmp_path, config={labels.STOPPED_OUTBOX: "0"})
    store = Labels(rig)
    assert actions.handle_restart(rig.ctx(), _restart()).state == "started"
    assert labels.STOPPED_OUTBOX not in store.store


def test_destroy_refused_when_running_child_tree_dirty(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path, running=True, config={labels.LAST_IMPORT: "aaa"})
    monkeypatch.setattr(actions.sync, "_container_status_dirty", MagicMock(return_value=True))
    out = actions.handle_destroy(rig.ctx(), _destroy())
    assert out.state == "refused" and "uncommitted changes" in out.detail
    seams["destroy"].assert_not_called()


def test_destroy_refused_when_tree_probe_fails(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path, running=True, config={labels.LAST_IMPORT: "aaa"})
    monkeypatch.setattr(
        actions.sync, "_container_status_dirty", MagicMock(side_effect=RuntimeError("probe"))
    )
    out = actions.handle_destroy(rig.ctx(), _destroy())
    assert out.state == "refused" and "could not be checked" in out.detail
    seams["destroy"].assert_not_called()


def test_destroy_force_skips_dirty_guard(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path, running=True)
    probe = MagicMock(side_effect=RuntimeError("must not probe"))
    monkeypatch.setattr(actions.sync, "_container_status_dirty", probe)
    assert actions.handle_destroy(rig.ctx(), _destroy(force=True)).state == "done"
    probe.assert_not_called()


def test_destroy_refused_for_stopped_child_recorded_dirty(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    rig = Rig(
        tmp_path,
        config={labels.LAST_IMPORT: "aaa", labels.STOPPED_HEAD: "aaa", labels.STOPPED_DIRTY: "1"},
    )
    out = actions.handle_destroy(rig.ctx(), _destroy())
    assert out.state == "refused" and "uncommitted changes" in out.detail
    seams["destroy"].assert_not_called()


@pytest.mark.parametrize("dirty", [True, False, None])
def test_stop_records_stopped_dirty(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch, dirty: bool | None
) -> None:
    rig = Rig(tmp_path, running=True)
    monkeypatch.setattr(actions.sync, "_container_dirty_quiet", MagicMock(return_value=dirty))
    m = StopManifest(version=1, id="s1", type="stop", child="c1")
    assert actions.handle_stop(rig.ctx(), m).state == "done"
    if dirty is False:
        rig.incus.config_unset_checked.assert_any_call(rig.child.full, labels.STOPPED_DIRTY)
    else:
        rig.incus.config_set.assert_any_call(rig.child.full, labels.STOPPED_DIRTY, "1")


@pytest.mark.parametrize("refresh_fails", [False, True])
def test_socket_restart_immediately_after_stop_is_accepted(
    tmp_path, seams, monkeypatch, refresh_fails
):
    from jailbee.orchestration import broker_state, executor, inbox_state, wire
    from jailbee.orchestration.listener import RequestEvent
    from jailbee.orchestration.store import BrokerStore, store_path

    rig = Rig(tmp_path, running=True)
    ctx = rig.ctx()
    inventory = [
        {
            "name": node.full,
            "status": "Running" if node.running else "Stopped",
            "config": dict(node.config),
        }
        for node in ctx.nodes.values()
    ]
    rig.incus.list_containers.return_value = inventory
    if refresh_fails:
        rig.incus.list_containers.side_effect = IncusError("inventory unavailable")
    monkeypatch.setattr(broker_state, "repo_configs", lambda memory: {"proj": rig.cfg})
    monkeypatch.setattr(inbox_state, "sync_children", lambda *args: [])

    def stop(*args, **kwargs):
        inventory[1]["status"] = "Stopped"
        return False

    seams["stop"].side_effect = stop
    memory = broker_state.BrokerMemory()
    memory.contexts[rig.sender.key] = ctx
    memory.store = BrokerStore(store_path(rig.root))
    memory.store.set_recipient(rig.sender.full, rig.sender.key, now=1)
    memory.listener = MagicMock()

    for conn_id, manifest in enumerate((_stop(), _restart()), start=1):
        executor.handle_event(
            memory,
            RequestEvent(
                rig.sender.key,
                conn_id,
                wire.Request("send", {"manifest": manifest.model_dump(), "wait": True}),
            ),
        )

    responses = [call.args[1] for call in memory.listener.respond.call_args_list]
    assert responses[0].ok and responses[0].result["state"] == "done"
    assert responses[1].ok and responses[1].result["state"] == "started", responses[1]
    seams["boot"].assert_called_once()


@pytest.mark.parametrize(
    ("head", "dirty", "reason"),
    [
        ("bbb", False, "never imported"),
        ("aaa", True, "uncommitted changes"),
        (None, False, "restart"),
    ],
)
def test_stop_then_destroy_keeps_current_safety_labels(
    tmp_path, seams, monkeypatch, head, dirty, reason
):
    rig = Rig(
        tmp_path,
        running=True,
        config={labels.LAST_IMPORT: "aaa", labels.STOPPED_HEAD: "aaa"},
    )
    seams["head"].return_value = head
    monkeypatch.setattr(actions.sync, "_container_dirty_quiet", lambda *a, **kw: dirty)
    ctx = rig.ctx()
    assert actions.handle_stop(ctx, _stop()).state == "done"
    outcome = actions.handle_destroy(ctx, _destroy())
    assert outcome.state == "refused" and reason in outcome.detail, outcome
    seams["destroy"].assert_not_called()


def _restart(child: str = "c1") -> RestartManifest:
    return RestartManifest.model_validate(
        {"version": 1, "id": "r1", "type": "restart", "child": child, "prompt": "go on"}
    )


def _destroy(force: bool = False, child: str = "c1") -> DestroyManifest:
    return DestroyManifest.model_validate(
        {"version": 1, "id": "d1", "type": "destroy", "child": child, "force": force}
    )


@pytest.mark.parametrize("policy", [None, "keep", "destroy"])
def test_restart_sets_on_done_label_only_when_given(
    tmp_path: Path, seams: dict[str, MagicMock], policy: str | None
) -> None:
    rig = Rig(tmp_path)
    m = _restart().model_copy(update={"on_done": policy})
    assert actions.handle_restart(rig.ctx(), m).state == "started"
    calls = [c.args for c in rig.incus.config_set.call_args_list if c.args[1] == labels.ON_DONE]
    assert calls == ([] if policy is None else [(rig.child.full, labels.ON_DONE, policy)])


@pytest.mark.parametrize("policy", [None, "fresh", "off"])
def test_restart_preserves_or_replaces_checkpoint_label(
    tmp_path: Path, seams: dict[str, MagicMock], policy: str | None
) -> None:
    rig = Rig(tmp_path, config={labels.CHECKPOINT: "none"})
    m = _restart().model_copy(update={"checkpoint": policy})
    assert actions.handle_restart(rig.ctx(), m).state == "started"
    calls = [c.args for c in rig.incus.config_set.call_args_list if c.args[1] == labels.CHECKPOINT]
    assert calls == ([] if policy is None else [(rig.child.full, labels.CHECKPOINT, policy)])


@pytest.mark.parametrize("resume", [None, "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"])
def test_restart_boot_prompt_warns_that_background_processes_are_gone(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch, resume: str | None
) -> None:
    rig = Rig(tmp_path, config={labels.AGENT_SESSIONS: '["aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"]'})
    if resume is not None:
        adapter = MagicMock()
        adapter.resume_args.return_value = "--resume"
        adapter.session_exists.return_value = True
        monkeypatch.setattr("jailbee.accounts.adapters.base.get_adapter", lambda _name: adapter)
        monkeypatch.setattr(
            "jailbee.agents.primary_agent", lambda _cfg: type("Agent", (), {"name": "claude"})()
        )

    assert (
        actions.handle_restart(rig.ctx(), _restart().model_copy(update={"resume": resume})).state
        == "started"
    )

    prompt = seams["boot"].call_args.kwargs["initial_prompt"]
    assert prompt.startswith(
        "You are a child container of orchestrator `orch`. The container has restarted."
    )
    assert "All background processes" in prompt
    assert "inbox waiter" in prompt and "servers" in prompt and "render jobs" in prompt
    assert prompt.endswith("\n\ngo on")


def test_restart_clears_pending_destroy_and_stopped_dirty(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    rig = Rig(tmp_path)
    actions.handle_restart(rig.ctx(), _restart())
    unset = [c.args[1] for c in rig.incus.config_unset_checked.call_args_list]
    assert labels.PENDING_DESTROY in unset and labels.STOPPED_DIRTY in unset


def test_restart_explicit_destroy_needs_grant(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path)
    rig.sender = Node(
        "proj-orch",
        "orch",
        True,
        {labels.GRANT: Grant(operations=("spawn", "message", "restart")).to_label()},
    )
    out = actions.handle_restart(rig.ctx(), _restart().model_copy(update={"on_done": "destroy"}))
    assert out.state == "refused" and "destroy` operation" in out.detail
    seams["boot"].assert_not_called()


@pytest.mark.parametrize("operation", ["stop", "destroy"])
@pytest.mark.parametrize("fails", [False, True])
def test_intentional_shutdown_cancels_watch_only_on_success(
    tmp_path, seams, operation, fails
) -> None:
    from jailbee.orchestration.watch import WatchEntry, load_watch, save_watch

    rig = Rig(tmp_path, running=True)
    entry = WatchEntry(
        "s", rig.child.full, "spawn", rig.ctx().now.isoformat(), supervise=True, confirmed=True
    )
    save_watch(tmp_path, {rig.sender.full: [entry]})
    if fails:
        seams[operation].side_effect = RuntimeError("cannot stop")
    manifest = (
        StopManifest(version=1, id="s1", type="stop", child="c1")
        if operation == "stop"
        else _destroy(force=True)
    )
    outcome = getattr(actions, f"handle_{operation}")(rig.ctx(), manifest)
    assert outcome.state == ("refused" if fails else "done")
    assert load_watch(tmp_path).get(rig.sender.full, []) == ([entry] if fails else [])


def test_stop_running_child(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, running=True)
    m = StopManifest.model_validate({"version": 1, "id": "s1", "type": "stop", "child": "c1"})
    out = actions.handle_stop(rig.ctx(), m)
    assert out == Outcome("done", "child `c1` stopped")
    seams["stop"].assert_called_once_with(
        rig.incus, "proj-c1", show_progress=False, force_fallback=True, disposable=False
    )


def test_stop_reports_a_forced_stop(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    seams["stop"].return_value = True
    rig = Rig(tmp_path, running=True)
    out = actions.handle_stop(rig.ctx(), _stop())
    assert out.state == "done"
    assert "stop was forced" in out.detail
    assert "120s" in out.detail


def test_stop_refused_when_the_forced_stop_fails(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    rig = Rig(tmp_path, running=True)
    seams["stop"].side_effect = IncusError("force failed")
    out = actions.handle_stop(rig.ctx(), _stop())
    assert out.state == "refused"
    assert "could not be stopped" in out.detail


def test_stop_stopped_child_and_stranger(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path)
    m = StopManifest.model_validate({"version": 1, "id": "s1", "type": "stop", "child": "c1"})
    assert actions.handle_stop(rig.ctx(), m) == Outcome("done", "child `c1` stopped")
    seams["stop"].assert_not_called()
    other = StopManifest.model_validate({"version": 1, "id": "s2", "type": "stop", "child": "x"})
    assert actions.handle_stop(rig.ctx(), other).state == "refused"
    seams["stop"].assert_not_called()


def test_restart_refuses_running_child(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, running=True, limit=3)
    out = actions.handle_restart(rig.ctx(), _restart())
    assert out == Outcome("refused", "child `c1` is running; stop it first")
    seams["boot"].assert_not_called()


def test_restart_does_not_launch_without_durable_watch(tmp_path, seams, monkeypatch) -> None:
    monkeypatch.setattr(
        "jailbee.orchestration.watch.save_watch", MagicMock(side_effect=OSError("disk unavailable"))
    )
    rig = Rig(tmp_path, limit=2)
    out = actions.handle_restart(rig.ctx(), _restart())
    assert out.state == "refused" and "disk unavailable" in out.detail
    seams["boot"].assert_not_called()


def test_restart_refused_launch_drops_the_watch(tmp_path, seams, monkeypatch) -> None:
    from jailbee.orchestration.watch import load_watch

    monkeypatch.setattr(
        "jailbee.create_flow.launch_boot_background", MagicMock(side_effect=OSError("no fork"))
    )
    rig = Rig(tmp_path, limit=2)
    out = actions.handle_restart(rig.ctx(), _restart())
    assert out.state == "refused" and "no fork" in out.detail
    assert load_watch(tmp_path).get(rig.sender.full, []) == []


def test_restart_boots_with_preambled_prompt(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch
) -> None:
    from types import SimpleNamespace

    launch = MagicMock(return_value=SimpleNamespace(pid=12345, log_path="/tmp/boot.log"))
    monkeypatch.setattr("jailbee.create_flow.launch_boot_background", launch)
    rig = Rig(tmp_path, limit=2)
    out = actions.handle_restart(rig.ctx(), _restart())
    assert out.state == "started" and "restarting" in out.detail
    assert "/tmp/boot.log" not in out.detail and "log:" not in out.detail
    launch.assert_called_once_with(
        rig.cfg,
        container_name="proj-c1",
        initial_prompt=actions.child_preamble("orch", restarted=True) + "\n\ngo on",
        config_path=None,
    )
    seams["boot"].assert_not_called()


def test_restart_queues_when_full(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, limit=1)
    seams["jobs"].return_value = {"proj-other"}  # a live create fills the only slot
    out = actions.handle_restart(rig.ctx(), _restart())
    assert out == Outcome("queued", "queued at position 1")
    seams["boot"].assert_not_called()
    q = load_queue(tmp_path)["proj-orch"]
    assert [(r.kind, r.child_full) for r in q] == [("restart", "proj-c1")]
    assert q[0].prompt.endswith("\n\ngo on")


def test_drain_starts_queued_restart(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, limit=1)
    seams["jobs"].return_value = {"proj-other"}
    actions.handle_restart(rig.ctx(), _restart())
    seams["jobs"].return_value = set()
    results = actions.drain_queue(rig.ctx())
    assert [o.state for _, o in results] == ["started"]
    seams["boot"].assert_called_once()
    assert load_queue(tmp_path).get("proj-orch", []) == []


def test_restart_queues_behind_nonempty_queue(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, limit=2)
    seams["jobs"].return_value = {"proj-o1", "proj-o2"}
    actions.handle_restart(rig.ctx(), _restart())  # queued: slots full
    seams["jobs"].return_value = set()  # a slot frees, but the queue is not empty
    again = RestartManifest.model_validate(
        {"version": 1, "id": "r2", "type": "restart", "child": "c2", "prompt": "p"}
    )
    ctx = rig.ctx()
    c2 = Node("proj-c2", "c2", False, {labels.SPAWNED_BY: "proj-orch"})
    ctx.nodes = {**ctx.nodes, c2.full: c2}
    out = actions.handle_restart(ctx, again)
    assert out == Outcome("queued", "queued at position 2")
    seams["boot"].assert_not_called()


def test_destroy_refused_without_import(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, running=True)
    out = actions.handle_destroy(rig.ctx(), _destroy())
    assert out == Outcome(
        "refused",
        "child `c1` has commits that were never imported (use force: true to destroy anyway)",
    )
    seams["destroy"].assert_not_called()


def test_destroy_refused_when_head_moved_after_import(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    rig = Rig(tmp_path, running=True, config={labels.LAST_IMPORT: "old"})
    out = actions.handle_destroy(rig.ctx(), _destroy())
    assert out.state == "refused"
    assert "never imported" in out.detail
    seams["destroy"].assert_not_called()


def test_destroy_allowed_when_head_equals_last_import(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    rig = Rig(tmp_path, running=True, config={labels.LAST_IMPORT: "aaa"})
    out = actions.handle_destroy(rig.ctx(), _destroy())
    assert out == Outcome("done", "child `c1` destroyed")
    seams["destroy"].assert_called_once_with(rig.cfg, rig.incus, "proj-c1", force=True)


def test_destroy_force_skips_guard(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, running=True)
    out = actions.handle_destroy(rig.ctx(), _destroy(force=True))
    assert out.state == "done"
    seams["head"].assert_not_called()
    seams["destroy"].assert_called_once()


def test_destroy_stopped_child_without_stopped_head_asks_for_a_restart(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    """Spec 7.3 as amended: a stopped child is judged by STOPPED_HEAD only.
    DONE_SHA is no fallback — the child may have committed after its `done`."""
    for config in (
        {labels.LAST_IMPORT: "bbb", labels.DONE_SHA: "bbb"},
        {labels.LAST_IMPORT: "bbb", labels.DONE_SHA: "ccc"},
        {labels.LAST_IMPORT: "bbb"},
    ):
        rig = Rig(tmp_path, config=config)
        out = actions.handle_destroy(rig.ctx(), _destroy())
        assert out.state == "refused"
        assert "restart" in out.detail
        assert "force: true" in out.detail
    seams["head"].assert_not_called()
    seams["destroy"].assert_not_called()


def test_destroy_force_still_skips_the_guard_for_a_stopped_child(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    rig = Rig(tmp_path, config={labels.LAST_IMPORT: "bbb", labels.DONE_SHA: "bbb"})
    assert actions.handle_destroy(rig.ctx(), _destroy(force=True)).state == "done"
    seams["destroy"].assert_called_once()


def test_commits_after_import_survive_a_stop_outside_the_broker(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    """done at X, import at X, child commits Y, child stops outside the broker
    (reboot, `jb stop`, OOM: no STOPPED_HEAD), destroy: refused."""
    x = "a" * 40
    rig = Rig(tmp_path, config={labels.DONE_SHA: x, labels.LAST_IMPORT: x})
    out = actions.handle_destroy(rig.ctx(), _destroy())
    assert out.state == "refused"
    seams["destroy"].assert_not_called()


def test_destroy_stranger_refused(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path)
    out = actions.handle_destroy(rig.ctx(), _destroy(force=True, child="x"))
    assert out.state == "refused"
    seams["destroy"].assert_not_called()


class Labels:
    """A label store behind `incus.config_set` / `config_unset_checked`."""

    def __init__(self, rig: Rig) -> None:
        self.store: dict[str, str] = dict(rig.child.config)
        rig.incus.config_set.side_effect = lambda _n, k, v: self.store.__setitem__(k, v)
        rig.incus.config_unset_checked.side_effect = lambda _n, k: self.store.pop(k, None)

    def node(self, rig: Rig, running: bool) -> Node:
        return Node(rig.child.full, rig.child.short, running, dict(self.store))


def _stop() -> StopManifest:
    return StopManifest.model_validate({"version": 1, "id": "s1", "type": "stop", "child": "c1"})


def test_stopped_child_commits_after_restart_are_not_lost(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    """done at X, import at X, stop, restart, child commits Y, stop, destroy: refused."""
    x, y = "a" * 40, "b" * 40
    rig = Rig(tmp_path, running=True, limit=2, config={labels.DONE_SHA: x, labels.LAST_IMPORT: x})
    store = Labels(rig)
    seams["head"].return_value = x
    assert actions.handle_stop(rig.ctx(), _stop()).state == "done"
    assert store.store[labels.STOPPED_HEAD] == x
    rig.child = store.node(rig, running=False)
    assert actions.handle_restart(rig.ctx(), _restart()).state == "started"
    assert labels.STOPPED_HEAD not in store.store
    assert labels.DONE_SHA not in store.store
    rig.child = store.node(rig, running=True)
    seams["head"].return_value = y  # the child committed Y
    assert actions.handle_stop(rig.ctx(), _stop()).state == "done"
    rig.child = store.node(rig, running=False)
    out = actions.handle_destroy(rig.ctx(), _destroy())
    assert out.state == "refused"
    assert "never imported" in out.detail
    seams["destroy"].assert_not_called()


def test_stopped_child_prefers_stopped_head_over_done_sha(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    x, y = "a" * 40, "b" * 40
    stale = Rig(
        tmp_path, config={labels.LAST_IMPORT: x, labels.DONE_SHA: x, labels.STOPPED_HEAD: y}
    )
    assert actions.handle_destroy(stale.ctx(), _destroy()).state == "refused"
    clean = Rig(
        tmp_path,
        config={
            labels.LAST_IMPORT: y,
            labels.DONE_SHA: x,
            labels.STOPPED_HEAD: y,
            labels.STOPPED_OUTBOX: "0",
        },
    )
    assert actions.handle_destroy(clean.ctx(), _destroy()).state == "done"
    seams["head"].assert_not_called()


def test_stop_with_unreadable_head_clears_stopped_head(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    rig = Rig(tmp_path, running=True, config={labels.STOPPED_HEAD: "a" * 40})
    store = Labels(rig)
    seams["head"].side_effect = RuntimeError("no repo")
    assert actions.handle_stop(rig.ctx(), _stop()).state == "done"
    assert labels.STOPPED_HEAD not in store.store
    seams["stop"].assert_called_once()


def test_stop_refused_when_head_cannot_be_recorded(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    from jailbee.incus import IncusError

    rig = Rig(tmp_path, running=True)
    rig.incus.config_set.side_effect = IncusError("daemon gone")
    out = actions.handle_stop(rig.ctx(), _stop())
    assert out.state == "refused"
    seams["stop"].assert_not_called()


def test_restart_clears_labels_before_booting(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    from jailbee.incus import IncusError

    rig = Rig(tmp_path, limit=2, config={labels.STOPPED_HEAD: "a" * 40})
    rig.incus.config_unset_checked.side_effect = IncusError("daemon gone")
    out = actions.handle_restart(rig.ctx(), _restart())
    assert out.state == "refused"
    seams["boot"].assert_not_called()


def test_destroy_purges_the_childs_pending_messages(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    from jailbee.orchestration.state import pending_dir

    rig = Rig(tmp_path, running=True)
    parked = pending_dir(rig.root, "proj-c1")
    parked.mkdir(parents=True)
    (parked / "20261025T000000Z-h-1.json").write_text("{}")
    assert actions.handle_destroy(rig.ctx(), _destroy(force=True)).state == "done"
    assert not parked.exists()


def test_failed_destroy_keeps_pending(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    from jailbee.orchestration.state import pending_dir

    rig = Rig(tmp_path, running=True)
    parked = pending_dir(rig.root, "proj-c1")
    parked.mkdir(parents=True)
    seams["destroy"].side_effect = RuntimeError("busy")
    assert actions.handle_destroy(rig.ctx(), _destroy(force=True)).state == "refused"
    assert parked.exists()


def test_restart_clears_state_stopped_head_and_done_sha(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    """A restarted child is `working` again (absent STATE = working)."""
    x = "a" * 40
    rig = Rig(
        tmp_path,
        limit=2,
        config={
            labels.STATE: labels.STATE_IMPORTED,
            labels.DONE_SHA: x,
            labels.STOPPED_HEAD: x,
            labels.LAST_IMPORT: x,
        },
    )
    store = Labels(rig)
    assert actions.handle_restart(rig.ctx(), _restart()).state == "started"
    for key in (labels.STATE, labels.DONE_SHA, labels.STOPPED_HEAD):
        assert key not in store.store
    assert store.store[labels.LAST_IMPORT] == x
    seams["boot"].assert_called_once()


def _restart_with(**extra: object) -> RestartManifest:
    return RestartManifest.model_validate(
        {"version": 1, "id": "r1", "type": "restart", "child": "c1", "prompt": "go on", **extra}
    )


def _runner_calls(rig: Rig) -> list[object]:
    return [
        c
        for c in rig.incus.mock_calls
        if c[0] in ("config_set", "config_unset_checked") and c.args[1] == labels.RUNNER
    ]


def test_restart_without_runner_keeps_label(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(actions, "runner_problems", lambda *a, **k: [])
    rig = Rig(tmp_path, limit=2, config={labels.RUNNER: '{"agent":"claude"}'})
    assert actions.handle_restart(rig.ctx(), _restart()).state == "started"
    assert _runner_calls(rig) == []
    seams["boot"].assert_called_once()


def test_restart_with_runner_replaces_label(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(actions, "runner_problems", lambda *a, **k: [])
    rig = Rig(tmp_path, limit=2)
    order: list[str] = []
    rig.incus.config_set.side_effect = lambda *a, **k: order.append("set")
    rig.incus.config_unset_checked.side_effect = lambda c, k: order.append(k)
    seams["boot"].side_effect = lambda *a, **k: (order.append("boot"), seams["boot"].return_value)[
        1
    ]
    m = _restart_with(runner={"agent": "claude-jb", "profile": "grok"})
    assert actions.handle_restart(rig.ctx(), m).state == "started"
    rig.incus.config_set.assert_called_once_with(
        "proj-c1", labels.RUNNER, '{"agent":"claude-jb","profile":"grok"}'
    )
    assert order == [
        labels.STOPPED_HEAD,
        labels.DONE_SHA,
        labels.STATE,
        labels.PENDING_DESTROY,
        labels.STOPPED_DIRTY,
        labels.STOPPED_OUTBOX,
        "set",
        labels.RESUME,
        "boot",
    ]


def test_restart_with_null_runner_clears_label(tmp_path: Path, seams: dict[str, MagicMock]) -> None:
    rig = Rig(tmp_path, limit=2, config={labels.RUNNER: '{"agent":"claude"}'})
    order: list[str] = []
    seams["boot"].side_effect = lambda *a, **k: (order.append("boot"), seams["boot"].return_value)[
        1
    ]
    rig.incus.config_unset_checked.side_effect = lambda c, k: order.append(k)
    assert actions.handle_restart(rig.ctx(), _restart_with(runner=None)).state == "started"
    assert order[-3:] == [labels.RUNNER, labels.RESUME, "boot"]
    rig.incus.config_set.assert_not_called()


def test_restart_refused_for_bad_runner_leaves_label(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    rig = Rig(tmp_path, limit=2, config={labels.RUNNER: '{"agent":"claude"}'})
    out = actions.handle_restart(rig.ctx(), _restart_with(runner={"agent": "claude"}))
    assert out.state == "refused"
    assert "agent `claude` is not enabled in this repo" in out.detail
    rig.incus.config_set.assert_not_called()
    rig.incus.config_unset_checked.assert_not_called()
    seams["boot"].assert_not_called()
    # Refused before the slot check: nothing was queued either.
    seams["jobs"].return_value = {"proj-other"}
    out = actions.handle_restart(rig.ctx(), _restart_with(runner={"agent": "claude"}))
    assert out.state == "refused"
    assert load_queue(tmp_path).get("proj-orch", []) == []


def test_restart_runner_label_failure_is_a_refusal(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.incus import IncusError

    monkeypatch.setattr(actions, "runner_problems", lambda *a, **k: [])
    rig = Rig(tmp_path, limit=2)
    rig.incus.config_set.side_effect = IncusError("daemon gone")
    out = actions.handle_restart(rig.ctx(), _restart_with(runner={"agent": "claude"}))
    assert out.state == "refused"
    seams["boot"].assert_not_called()


_KEPT = '{"agent":"claude-jb","profile":"grok"}'


def test_restart_rechecks_kept_runner_at_handle(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[object] = []

    def problems(cfg: object, incus: object, gcfg: object, runner: object) -> list[str]:
        seen.append(runner)
        return ["profile `grok` is not served"]

    monkeypatch.setattr(actions, "runner_problems", problems)
    rig = Rig(tmp_path, limit=1, config={labels.RUNNER: _KEPT})
    seams["jobs"].return_value = {"proj-other"}  # would queue if it passed
    out = actions.handle_restart(rig.ctx(), _restart())
    assert out.state == "refused"
    assert "grok" in out.detail
    assert [getattr(r, "profile", None) for r in seen] == ["grok"]
    assert load_queue(tmp_path).get("proj-orch", []) == []
    rig.incus.config_set.assert_not_called()
    rig.incus.config_unset_checked.assert_not_called()
    seams["boot"].assert_not_called()


def test_restart_rechecks_kept_runner_at_dequeue(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(actions, "runner_problems", lambda *a, **k: [])
    rig = Rig(tmp_path, limit=1, config={labels.RUNNER: _KEPT})
    seams["jobs"].return_value = {"proj-other"}
    assert actions.handle_restart(rig.ctx(), _restart()).state == "queued"
    monkeypatch.setattr(actions, "runner_problems", lambda *a, **k: ["grok gone"])
    seams["jobs"].return_value = set()
    results = actions.drain_queue(rig.ctx())
    assert [(o.state, "grok gone" in o.detail) for _, o in results] == [("refused", True)]
    rig.incus.config_set.assert_not_called()
    rig.incus.config_unset_checked.assert_not_called()
    seams["boot"].assert_not_called()


def test_restart_without_label_or_runner_is_not_checked(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    check = MagicMock(return_value=["boom"])
    monkeypatch.setattr(actions, "runner_problems", check)
    rig = Rig(tmp_path, limit=2)
    assert actions.handle_restart(rig.ctx(), _restart()).state == "started"
    check.assert_not_called()


def test_restart_with_null_runner_does_not_check_the_old_label(
    tmp_path: Path, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    check = MagicMock(return_value=["boom"])
    monkeypatch.setattr(actions, "runner_problems", check)
    rig = Rig(tmp_path, limit=2, config={labels.RUNNER: _KEPT})
    assert actions.handle_restart(rig.ctx(), _restart_with(runner=None)).state == "started"
    check.assert_not_called()


def test_restart_null_uses_current_default(tmp_path, seams, monkeypatch):
    from jailbee.config.models_orchestration import OrchestrationView
    from jailbee.orchestration.runner_model import Runner

    runner = Runner(agent="claude", model="haiku")
    rig = Rig(tmp_path, config={labels.RUNNER: Runner(agent="claude", model="opus").to_label()})
    rig.cfg._orchestration_view = OrchestrationView(
        default_runner=runner, default_runner_source="repo"
    )
    monkeypatch.setattr(actions, "runner_problems", lambda *args: [])
    assert actions.handle_restart(rig.ctx(), _restart_with(runner=None)).state == "started"
    rig.incus.config_set.assert_any_call(rig.child.full, labels.RUNNER, runner.to_label())


def test_restart_omitted_runner_keeps_label_despite_different_default(tmp_path, seams, monkeypatch):
    from jailbee.config.models_orchestration import OrchestrationView
    from jailbee.orchestration.runner_model import Runner

    old = Runner(agent="claude", model="opus")
    default = Runner(agent="claude", model="haiku")
    rig = Rig(tmp_path, config={labels.RUNNER: old.to_label()})
    rig.cfg._orchestration_view = OrchestrationView(
        default_runner=default, default_runner_source="repo"
    )
    check = MagicMock(return_value=[])
    monkeypatch.setattr(actions, "runner_problems", check)
    assert actions.handle_restart(rig.ctx(), _restart()).state == "started"
    check.assert_called_once_with(rig.cfg, rig.incus, rig.ctx().gcfg, old)
    assert _runner_calls(rig) == []
    seams["boot"].assert_called_once()


def test_restart_null_refuses_invalid_default(tmp_path, seams, monkeypatch):
    from jailbee.config.models_orchestration import OrchestrationView
    from jailbee.orchestration.runner_model import Runner

    runner = Runner(agent="claude-jb", profile="grok")
    rig = Rig(tmp_path, config={labels.RUNNER: Runner(agent="claude", model="opus").to_label()})
    rig.cfg._orchestration_view = OrchestrationView(
        default_runner=runner, default_runner_source="repo"
    )
    detail = "LiteLLM profile `grok` is not served"
    check = MagicMock(return_value=[detail])
    monkeypatch.setattr(actions, "runner_problems", check)
    out = actions.handle_restart(rig.ctx(), _restart_with(runner=None))
    assert out == Outcome("refused", detail)
    assert check.call_args.args[3] == runner
    assert _runner_calls(rig) == []
    seams["boot"].assert_not_called()
    assert load_queue(tmp_path).get("proj-orch", []) == []


_STUCK = IncusError(
    "`incus stop proj-c1 --timeout 120` failed (exit 1): Error: "
    'Failed shutting down instance, status is "Running": context deadline exceeded'
)


def _real_stop(rig: Rig, seams: dict[str, MagicMock], side_effect: list[object]) -> None:
    seams["stop"].side_effect = _real_stop_container
    rig.incus.stop.side_effect = side_effect
    # Diagnose probes are best-effort; make them fail quietly.
    rig.incus.exec.side_effect = IncusError("no exec")
    rig.incus.console_log.side_effect = IncusError("no console")


def test_stop_end_to_end_forces_after_a_stuck_clean_shutdown(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    rig = Rig(tmp_path, running=True)
    _real_stop(rig, seams, [_STUCK, None])
    out = actions.handle_stop(rig.ctx(), _stop())
    assert out.state == "done"
    assert "stop was forced" in out.detail
    assert rig.incus.stop.call_count == 2
    assert rig.incus.stop.call_args_list[-1].kwargs == {"force": True}


def test_stop_end_to_end_refused_when_the_forced_stop_fails(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    rig = Rig(tmp_path, running=True)
    _real_stop(rig, seams, [_STUCK, IncusError("boom")])
    out = actions.handle_stop(rig.ctx(), _stop())
    assert out.state == "refused"
    assert "boom" in out.detail
    assert rig.incus.stop.call_count == 2


def test_stop_end_to_end_does_not_force_other_errors(
    tmp_path: Path, seams: dict[str, MagicMock]
) -> None:
    rig = Rig(tmp_path, running=True)
    _real_stop(rig, seams, [IncusError("Error: storage failure")])
    out = actions.handle_stop(rig.ctx(), _stop())
    assert out.state == "refused"
    assert "storage failure" in out.detail
    assert rig.incus.stop.call_count == 1


@pytest.mark.parametrize("force", [False, True])
def test_destroy_guard_keeps_a_child_with_open_dangling_gitlinks(
    tmp_path: Path, seams: dict[str, MagicMock], force: bool
) -> None:
    """#194: the child may be the last holder of the old submodule commits."""
    from jailbee.submodules import DANGLING_GITLINKS_LABEL

    rig = Rig(
        tmp_path,
        running=True,
        config={
            labels.LAST_IMPORT: "aaa",
            DANGLING_GITLINKS_LABEL: '[["c","s","sub","g","missing"]]',
        },
    )
    out = actions.handle_destroy(rig.ctx(), _destroy(force=force))
    if force:
        assert out == Outcome("done", "child `c1` destroyed")
        seams["destroy"].assert_called_once()
    else:
        assert out.state == "refused"
        assert "holds submodule commits that imported gitlinks name" in out.detail
        assert "use force: true" in out.detail
        seams["destroy"].assert_not_called()
