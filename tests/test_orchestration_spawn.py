from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal
from unittest.mock import MagicMock

import pytest

from jailbee import lifecycle
from jailbee.global_config import GlobalConfig
from jailbee.orchestration import actions, labels
from jailbee.orchestration.actions import ActionContext, Node, Outcome, plan_spawn
from jailbee.orchestration.grant import ChildRights, Grant, RepoCap
from jailbee.orchestration.protocol import SpawnManifest
from tests.conftest import make_config

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def _no_jobs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions, "live_create_jobs", lambda prefix: set())


def _ctx(
    tmp_path: Path,
    grant: dict[str, object] | None = None,
    extra: list[Node] | None = None,
    exists: bool = False,
) -> ActionContext:
    cfg = make_config(tmp_path)
    cfg = cfg.model_copy(
        update={"optional_mounts": {"data": MagicMock()}, "container_prefix": "proj"}
    )
    sender = Node(
        full=f"{cfg.container_prefix}-orch",
        short="orch",
        running=True,
        config={labels.GRANT: Grant.model_validate(grant or {}).to_label()},
    )
    incus = MagicMock()
    incus.exists.return_value = exists
    incus.config_get_checked.side_effect = lambda full, key: sender.config.get(key)
    return ActionContext(
        cfg=cfg,
        gcfg=GlobalConfig(),
        incus=incus,
        root=tmp_path,
        sender=sender,
        nodes={n.full: n for n in [sender, *(extra or [])]},
        now=datetime(2026, 10, 25, tzinfo=UTC),
    )


def _m(branch: str = "fix/1", **rights: object) -> SpawnManifest:
    return SpawnManifest(
        version=1,
        id="a1",
        type="spawn",
        kind="fork",
        branch=branch,
        prompt="do it",
        rights=ChildRights.model_validate(rights),
    )


def test_spawn_records_checkpoint_override(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    plan = plan_spawn(ctx, _m().model_copy(update={"checkpoint": "none"}), queued_names=())
    assert isinstance(plan, actions.SpawnPlan)
    options = actions.child_options(ctx.cfg, plan, orchestrator_full=ctx.sender.full, fork=None)
    assert options.checkpoint == "none"


def test_spawn_records_on_done_destroy_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _ctx(tmp_path)
    plan = plan_spawn(ctx, _m(), queued_names=())
    assert isinstance(plan, actions.SpawnPlan)
    from jailbee.create_flow import CreateStarted

    create = MagicMock(return_value=CreateStarted(plan.child_full, 777, tmp_path / "log"))
    monkeypatch.setattr(actions, "start_create", create)
    out = actions.start_child(ctx, plan, fork=None)
    assert create.call_args.args[3].on_done == "destroy"
    assert out.detail.endswith("on done: destroy")


def test_spawn_registers_actual_child_before_launch_and_refuses_on_persistence_failure(
    tmp_path, monkeypatch
) -> None:
    from jailbee.orchestration import watch

    ctx = _ctx(tmp_path)
    plan = plan_spawn(ctx, _m(), queued_names=())
    from jailbee.create_flow import CreateStarted

    create = MagicMock(return_value=CreateStarted(plan.child_full, 777, tmp_path / "log"))
    monkeypatch.setattr(actions, "start_create", create)
    save = MagicMock(side_effect=OSError("disk unavailable"))
    monkeypatch.setattr(watch, "save_watch", save)
    with pytest.raises(OSError, match="disk unavailable"):
        actions.start_child(ctx, plan, fork=None)
    create.assert_not_called()
    assert save.call_args.args[1][ctx.sender.full][0].child_full == plan.child_full
    assert save.call_args.args[1][ctx.sender.full][0].ref == "a1"


def test_spawn_without_destroy_operation_defaults_to_keep(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, {"operations": ["spawn", "message", "import"]})
    plan = plan_spawn(ctx, _m(), queued_names=())
    assert isinstance(plan, actions.SpawnPlan)
    assert (
        actions.child_options(ctx.cfg, plan, orchestrator_full=ctx.sender.full, fork=None).on_done
        == "keep"
    )


def test_spawn_explicit_destroy_without_destroy_operation_refused(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, {"operations": ["spawn", "message"]})
    out = plan_spawn(ctx, _m().model_copy(update={"on_done": "destroy"}), queued_names=())
    assert isinstance(out, Outcome) and out.state == "refused"
    assert "destroy` operation" in out.detail


def test_child_instance_config_writes_on_done(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    plan = plan_spawn(ctx, _m(), queued_names=())
    assert isinstance(plan, actions.SpawnPlan)
    opts = actions.child_options(ctx.cfg, plan, orchestrator_full=ctx.sender.full, fork=None)
    assert lifecycle._child_instance_config(opts)[labels.ON_DONE] == "destroy"


def test_explicit_ref_is_forwarded_to_fork_preparation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.forking import ForkSource

    ctx = _ctx(tmp_path)
    ref = "refs/heads/feature"
    prepare = MagicMock(return_value=ForkSource(ctx.sender.full, "orch", "a" * 40, None, True, {}))
    monkeypatch.setattr(actions.forking, "prepare_fork", prepare)
    monkeypatch.setattr(actions.forking, "pin_fork_commit", MagicMock())
    started = MagicMock(return_value=Outcome("started", "ok"))
    monkeypatch.setattr(actions, "start_child", started)
    manifest = _m().model_copy(update={"version": 2, "ref": ref})
    assert actions.handle_spawn(ctx, manifest).state == "started"
    assert prepare.call_args.kwargs["ref"] == ref
    fork = started.call_args.kwargs["fork"]
    opts = actions.child_options(
        ctx.cfg, started.call_args.args[1], orchestrator_full=ctx.sender.full, fork=fork
    )
    assert opts.clone_commit == "a" * 40
    assert opts.inherited_labels is None


def test_queued_explicit_ref_does_not_inherit_pr_labels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.forking import ForkSource
    from jailbee.orchestration.state import load_queue

    ctx = _ctx(tmp_path, {"max_running_children": 1})
    monkeypatch.setattr(actions, "count_breakdown", lambda ctx: (0, 0, 1))
    monkeypatch.setattr(
        actions.forking, "inherited_pr_labels", lambda *args: {"user.jailbee.pr": "12"}
    )
    monkeypatch.setattr(
        actions.forking,
        "prepare_fork",
        MagicMock(return_value=ForkSource(ctx.sender.full, "orch", "b" * 40, "original", True, {})),
    )
    monkeypatch.setattr(actions.forking, "pin_fork_commit", MagicMock())
    started = MagicMock(return_value=Outcome("started", "ok"))
    monkeypatch.setattr(actions, "start_child", started)
    manifest = _m().model_copy(update={"version": 2, "ref": "refs/heads/topic"})
    assert actions.handle_spawn(ctx, manifest).state == "queued"
    req = load_queue(ctx.root)[ctx.sender.full][0]
    assert actions._start_spawn(ctx, req).state == "started"
    fork = started.call_args.kwargs["fork"]
    assert fork.commit == "b" * 40
    opts = actions.child_options(
        ctx.cfg, started.call_args.args[1], orchestrator_full=ctx.sender.full, fork=fork
    )
    assert opts.inherited_labels is None
    assert opts.clone_commit == "b" * 40
    assert opts.base_branch_label == "original"


def test_unresolved_ref_refuses_without_starting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.forking import ForkError

    ctx = _ctx(tmp_path)
    prepare = MagicMock(side_effect=ForkError("cannot resolve refs/heads/missing"))
    monkeypatch.setattr(actions.forking, "prepare_fork", prepare)
    started = MagicMock()
    monkeypatch.setattr(actions, "start_child", started)
    manifest = _m().model_copy(update={"version": 2, "ref": "refs/heads/missing"})
    result = actions.handle_spawn(ctx, manifest)
    assert result.state == "refused"
    assert "refs/heads/missing" in result.detail
    started.assert_not_called()


def test_pr_watch_uses_resolved_name_through_broker_tracking(tmp_path, monkeypatch) -> None:
    from jailbee import pr
    from jailbee.create_flow import CreateStarted
    from jailbee.orchestration import broker_replies, watch

    ctx = _ctx(tmp_path, {"max_running_children": 2})
    prepared = pr.PreparedPr(pr.PrInfo(12, "real-head", "a" * 40, "OPEN", "target"), "a" * 40)
    monkeypatch.setattr(pr, "prepare_pr", lambda *a, **k: prepared)
    monkeypatch.setattr(actions.forking, "pin_fork_commit", MagicMock())
    monkeypatch.setattr(actions, "count_breakdown", lambda ctx: (0, 0, 0, 0))
    monkeypatch.setattr(
        actions,
        "start_create",
        lambda *a, **k: CreateStarted("proj-real-head", 777, tmp_path / "log"),
    )
    manifest = _m().model_copy(update={"version": 2, "kind": "pr", "pr": 12})
    outcome = actions.handle_spawn(ctx, manifest)
    assert outcome.state == "started"
    broker_replies.watch_manifest(ctx, manifest, manifest.id, outcome)
    entries = watch.load_watch(ctx.root)[ctx.sender.full]
    assert [(e.ref, e.child_full) for e in entries] == [(manifest.id, "proj-real-head")]


@pytest.mark.parametrize("queued", [False, True])
def test_pr_spawn_preserves_prepared_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, queued: bool
) -> None:
    from jailbee import pr
    from jailbee.orchestration.state import load_queue

    ctx = _ctx(tmp_path, {"max_running_children": 1})
    prepared = pr.PreparedPr(pr.PrInfo(12, "real-head", "a" * 40, "OPEN", "target"), "a" * 40)
    monkeypatch.setattr(pr, "prepare_pr", MagicMock(return_value=prepared))
    pin = MagicMock()
    monkeypatch.setattr(actions.forking, "pin_fork_commit", pin)
    monkeypatch.setattr(actions, "count_breakdown", lambda ctx: (0, 0, int(queued)))
    captured = []

    def start(ctx, plan, *, fork):
        captured.append(
            actions.child_options(ctx.cfg, plan, orchestrator_full=ctx.sender.full, fork=fork)
        )
        return Outcome("started", "ok")

    monkeypatch.setattr(actions, "start_child", start)
    manifest = _m().model_copy(update={"version": 2, "kind": "pr", "pr": 12})
    result = actions.handle_spawn(ctx, manifest)
    if queued:
        assert result.state == "queued"
        assert load_queue(ctx.root)[ctx.sender.full][0].kind == "pr"
        monkeypatch.setattr(actions, "count_breakdown", lambda ctx: (0, 0, 0, 0))
        results = actions.drain_queue(ctx)
        assert len(results) == 1 and results[0][1].state == "started"
        assert not load_queue(ctx.root).get(ctx.sender.full)
    else:
        assert result.state == "started"
    opts = captured[0]
    assert opts.container_branch == "real-head"
    assert opts.name == "proj-real-head"
    assert opts.pr == 12 and opts.clone_commit == "a" * 40
    assert opts.base_branch_label == "target" and opts.untrusted_head
    pin.assert_called_once_with(ctx.cfg, "proj-real-head", "a" * 40)


def test_pr_derived_name_is_checked_against_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee import pr

    prepared = pr.PreparedPr(pr.PrInfo(12, "actual", "a" * 40, "OPEN", "main"), "a" * 40)
    monkeypatch.setattr(pr, "prepare_pr", MagicMock(return_value=prepared))
    manifest = _m().model_copy(update={"version": 2, "kind": "pr", "pr": 12})
    outcome = plan_spawn(_ctx(tmp_path), manifest, queued_names={"proj-actual"})
    assert isinstance(outcome, Outcome) and outcome.state == "refused"
    assert "already queued" in outcome.detail


def test_plan_spawn_prepends_preamble(tmp_path: Path) -> None:
    plan = plan_spawn(_ctx(tmp_path), _m(), queued_names=())
    assert not isinstance(plan, Outcome)
    assert plan.prompt == actions.child_preamble("orch") + "\n\ndo it"
    assert plan.kind == "fork"
    assert plan.base is None


def test_child_full_from_branch(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    plan = plan_spawn(ctx, _m("fix/1"), queued_names=())
    assert not isinstance(plan, Outcome)
    assert plan.child_full == lifecycle.derive_container_name(ctx.cfg, "fix/1")
    assert plan.branch == "fix/1"


def test_mount_not_grantable_refused(tmp_path: Path) -> None:
    out = plan_spawn(_ctx(tmp_path), _m(mounts=["secrets"]), queued_names=())
    assert isinstance(out, Outcome)
    assert out.state == "refused"
    assert "mount 'secrets' is not grantable" in out.detail


def test_loose_not_grantable_refused(tmp_path: Path) -> None:
    out = plan_spawn(_ctx(tmp_path), _m(loose=True), queued_names=())
    assert isinstance(out, Outcome)
    assert "loose network mode is not grantable" in out.detail


def test_egress_not_grantable_refused(tmp_path: Path) -> None:
    out = plan_spawn(_ctx(tmp_path), _m(egress=["example.com"]), queued_names=())
    assert isinstance(out, Outcome)
    assert "egress 'example.com' is not covered by the grant" in out.detail


def test_multiple_problems_joined(tmp_path: Path) -> None:
    out = plan_spawn(_ctx(tmp_path), _m(loose=True, mounts=["secrets"]), queued_names=())
    assert isinstance(out, Outcome)
    assert "; " in out.detail


def test_grantable_rights_accepted(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, {"grantable": {"mounts": ["data"], "loose": True}})
    plan = plan_spawn(ctx, _m(mounts=["data"], loose=True), queued_names=())
    assert not isinstance(plan, Outcome)
    assert plan.rights.mounts == ("data",)


def test_rights_capped_by_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions.profiles, "repo_cap", lambda cfg: RepoCap(mounts=()))
    ctx = _ctx(tmp_path, {"grantable": {"mounts": ["data"]}})
    out = plan_spawn(ctx, _m(mounts=["data"]), queued_names=())
    assert isinstance(out, Outcome)
    assert out.state == "refused"
    assert "mount 'data'" in out.detail


def test_loose_capped_by_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions.profiles, "repo_cap", lambda cfg: RepoCap(loose=False))
    ctx = _ctx(tmp_path, {"grantable": {"loose": True}})
    out = plan_spawn(ctx, _m(loose=True), queued_names=())
    assert isinstance(out, Outcome)
    assert "loose" in out.detail


def test_existing_container_refused(tmp_path: Path) -> None:
    out = plan_spawn(_ctx(tmp_path, exists=True), _m("fix/1"), queued_names=())
    assert isinstance(out, Outcome)
    assert out.state == "refused"
    assert out.detail.startswith("container `")
    assert out.detail.endswith("` already exists")


def test_existing_node_refused(tmp_path: Path) -> None:
    probe = _ctx(tmp_path)
    full = lifecycle.derive_container_name(probe.cfg, "fix/1")
    node = Node(full=full, short=lifecycle.short_name(probe.cfg, full), running=False, config={})
    out = plan_spawn(_ctx(tmp_path, extra=[node]), _m("fix/1"), queued_names=())
    assert isinstance(out, Outcome)
    assert "already exists" in out.detail


def test_already_queued_refused(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    full = lifecycle.derive_container_name(ctx.cfg, "fix/1")
    out = plan_spawn(ctx, _m("fix/1"), queued_names={full})
    assert isinstance(out, Outcome)
    short = lifecycle.short_name(ctx.cfg, full)
    assert out.detail == f"a request for `{short}` is already queued"


def test_invalid_branch_refused(tmp_path: Path) -> None:
    out = plan_spawn(_ctx(tmp_path), _m("___"), queued_names=())
    assert isinstance(out, Outcome)
    assert out.state == "refused"
    assert "invalid container name" in out.detail


def _plan(tmp_path: Path, kind: Literal["fork", "new"] = "fork", **rights: object):
    ctx = _ctx(tmp_path)
    r = ChildRights.model_validate(rights)
    plan = actions.SpawnPlan("proj-fix-1", kind, "fix/1", "main" if kind == "new" else None, "p", r)
    return ctx, plan


def _verdict(mounts: tuple[str, ...] = (), widening: tuple[str, ...] = ()):
    from jailbee.branch_config import EscalationVerdict

    return EscalationVerdict(
        widening_steps=widening, attached_mounts=mounts, baseline_source="", untrusted=True
    )


@pytest.mark.parametrize(
    ("rights", "verdict", "expected"),
    [
        ({}, _verdict(), True),
        ({"mounts": ["data"]}, _verdict(mounts=("data",)), True),
        ({}, _verdict(mounts=("data",)), False),
        ({"loose": False}, _verdict(widening=("npm",)), False),
        ({"loose": True}, _verdict(widening=("npm",)), True),
    ],
)
def test_escalation_policy(rights: dict[str, object], verdict: object, expected: bool) -> None:
    policy = actions.escalation_policy(ChildRights.model_validate(rights))
    assert policy(verdict) is expected  # type: ignore[arg-type]  # test verdict


@pytest.mark.parametrize("warm, expected", [(None, [".gradle"]), ([], []), (["x"], ["x"])])
def test_child_options_resolve_warm_paths(tmp_path, warm, expected):
    from dataclasses import replace

    from jailbee.config import ForkConfig
    from jailbee.forking import ForkSource

    ctx, plan = _plan(tmp_path)
    cfg = ctx.cfg.model_copy(update={"fork": ForkConfig(warm_paths=[".gradle"])})
    plan = replace(plan, warm_paths=warm)
    fork = ForkSource("proj-src", "src", "a" * 40, "main")
    assert (
        actions.child_options(cfg, plan, orchestrator_full="proj-orch", fork=fork).warm_paths
        == expected
    )
    assert (
        actions.child_options(cfg, plan, orchestrator_full="proj-orch", fork=None).warm_paths
        is None
    )


def test_queued_fork_preserves_warm_paths(tmp_path, monkeypatch):
    from jailbee.forking import ForkSource
    from jailbee.orchestration.state import load_queue

    ctx = _ctx(tmp_path, {"max_running_children": 1})
    monkeypatch.setattr(actions, "count_breakdown", lambda ctx: (0, 0, 1))
    monkeypatch.setattr(
        actions.forking,
        "prepare_fork",
        MagicMock(return_value=ForkSource(ctx.sender.full, "orch", "a" * 40, "main")),
    )
    monkeypatch.setattr(actions.forking, "pin_fork_commit", MagicMock())
    start = MagicMock(return_value=Outcome("started", "ok"))
    monkeypatch.setattr(actions, "start_child", start)
    m = _m().model_copy(update={"version": 2, "warm_paths": ["*/build"]})
    assert actions.handle_spawn(ctx, m).state == "queued"
    req = load_queue(ctx.root)[ctx.sender.full][0]
    assert req.warm_paths == ["*/build"]
    assert actions._start_spawn(ctx, req).state == "started"
    assert start.call_args.args[1].warm_paths == ["*/build"]


def test_child_options_fork_is_untrusted_and_pinned(tmp_path: Path) -> None:
    from jailbee.forking import ForkSource

    ctx, plan = _plan(tmp_path, mounts=["data"])
    fork = ForkSource("proj-src", "src-br", "deadbeef", "dev", False, {"user.jailbee.pr": "4"})
    o = actions.child_options(ctx.cfg, plan, orchestrator_full="proj-orch", fork=fork)
    assert o.inherited_labels == {"user.jailbee.pr": "4"}
    assert o.clone_commit == "deadbeef"
    assert o.fork_of == "proj-src"
    assert o.base_branch_label == "dev"
    assert o.untrusted_head is True
    assert o.base is None
    assert o.spawned_by == "proj-orch"
    assert o.rights == plan.rights
    assert o.name == "proj-fix-1" and o.container_branch == "fix/1"
    assert o.network == "strict"
    assert o.memory is None and o.clone is True and o.assume_yes is False
    assert o.initial_prompt == "p"


def test_child_options_fork_carries_the_base_explicit_marker(tmp_path: Path) -> None:
    from dataclasses import replace

    from jailbee.forking import ForkSource

    ctx, plan = _plan(tmp_path)
    fork = ForkSource("proj-src", "src-br", "deadbeef", "dev", False, {}, "false")
    o = actions.child_options(ctx.cfg, plan, orchestrator_full="proj-orch", fork=fork)
    assert o.base_explicit_label == "false"
    o = actions.child_options(
        ctx.cfg, plan, orchestrator_full="proj-orch", fork=replace(fork, base_explicit=None)
    )
    assert o.base_explicit_label is None


@pytest.mark.parametrize("ref", [None, "v1"])
def test_queued_fork_preserves_the_base_explicit_marker(tmp_path, monkeypatch, ref):
    from jailbee.forking import ForkSource
    from jailbee.orchestration.state import load_queue

    ctx = _ctx(tmp_path, {"max_running_children": 1})
    ctx.incus.config_get.side_effect = lambda name, key: (
        "false" if key == "user.jailbee.base_explicit" else None
    )
    monkeypatch.setattr(actions, "count_breakdown", lambda ctx: (0, 0, 1))
    monkeypatch.setattr(
        actions.forking,
        "prepare_fork",
        MagicMock(
            return_value=ForkSource(ctx.sender.full, "orch", "a" * 40, "dev", False, {}, "false")
        ),
    )
    monkeypatch.setattr(actions.forking, "pin_fork_commit", MagicMock())
    start = MagicMock(return_value=Outcome("started", "ok"))
    monkeypatch.setattr(actions, "start_child", start)
    m = _m().model_copy(update={"version": 2, "ref": ref})
    assert actions.handle_spawn(ctx, m).state == "queued"
    req = load_queue(ctx.root)[ctx.sender.full][0]
    # The source's marker changes while the spawn waits: a ref fork keeps the
    # snapshot taken at enqueue, a HEAD fork reads the live label at start.
    ctx.incus.config_get.side_effect = lambda name, key: (
        "true" if key == "user.jailbee.base_explicit" else None
    )
    assert actions._start_spawn(ctx, req).state == "started"
    expected = "false" if ref is not None else "true"
    assert start.call_args.kwargs["fork"].base_explicit == expected


def test_child_options_new_loose_uses_base(tmp_path: Path) -> None:
    ctx, plan = _plan(tmp_path, "new", loose=True)
    o = actions.child_options(ctx.cfg, plan, orchestrator_full="proj-orch", fork=None)
    assert o.network == "loose"
    assert o.base == "main"
    assert o.clone_commit is None and o.fork_of is None
    assert o.untrusted_head is True


def test_start_child_needs_operator_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jailbee.create_flow import NeedsOperator

    def boom(*a: object, **k: object) -> None:
        raise NeedsOperator("x", reason="autofetch needs a key touch")

    monkeypatch.setattr(actions, "start_create", boom)
    ctx, plan = _plan(tmp_path)
    assert actions.start_child(ctx, plan, fork=None) == Outcome(
        "refused", "autofetch needs a key touch"
    )


def test_start_child_create_error_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from jailbee.create_flow import CreateError

    def boom(*a: object, **k: object) -> None:
        raise CreateError("name taken")

    monkeypatch.setattr(actions, "start_create", boom)
    ctx, plan = _plan(tmp_path)
    assert actions.start_child(ctx, plan, fork=None) == Outcome("refused", "name taken")


@pytest.mark.parametrize("kind", ["needs_operator", "create_error", "value_error"])
def test_start_child_refusal_drops_the_watch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    from jailbee.create_flow import CreateError, NeedsOperator
    from jailbee.orchestration.watch import load_watch

    errors: dict[str, Exception] = {
        "needs_operator": NeedsOperator("x", reason="key touch"),
        "create_error": CreateError("name taken"),
        "value_error": ValueError("bad"),
    }

    def boom(*a: object, **k: object) -> None:
        raise errors[kind]

    monkeypatch.setattr(actions, "start_create", boom)
    ctx, plan = _plan(tmp_path)
    assert actions.start_child(ctx, plan, fork=None).state == "refused"
    assert load_watch(ctx.root).get(ctx.sender.full, []) == []


def test_start_child_passes_policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from jailbee.create_flow import CreateStarted

    seen: dict[str, object] = {}

    def fake(cfg: object, incus: object, gcfg: object, opts: object, **kw: object) -> CreateStarted:
        seen.update(gcfg=gcfg, opts=opts, **kw)
        return CreateStarted("proj-fix-1", 777, tmp_path / "log")

    monkeypatch.setattr(actions, "start_create", fake)
    ctx, plan = _plan(tmp_path)
    out = actions.start_child(ctx, plan, fork=None)
    assert out.state == "started"
    assert out.detail == "creation of child `fix-1` started; on done: destroy"
    inter = seen["interaction"]
    assert inter.accept_escalation is not None  # type: ignore[attr-defined]
    assert inter.confirm is None  # type: ignore[attr-defined]
    assert inter.autofetch is False  # type: ignore[attr-defined]
    assert seen["gcfg"] is ctx.gcfg
    assert seen["config_path"] is None


def test_child_options_never_inherit_loose_repo_default(tmp_path: Path) -> None:
    """Spec §5.3: a child gets exactly its rights; a loose repo default is not one."""
    ctx, plan = _plan(tmp_path, loose=False)
    cfg = ctx.cfg.model_copy(
        update={"defaults": ctx.cfg.defaults.model_copy(update={"network": "loose"})}
    )
    o = actions.child_options(cfg, plan, orchestrator_full="proj-orch", fork=None)
    assert o.network == "strict"


def test_plan_spawn_refuses_a_child_being_created(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _ctx(tmp_path)
    full = lifecycle.derive_container_name(ctx.cfg, "fix/1")
    monkeypatch.setattr(actions, "live_create_jobs", lambda prefix: {full})
    out = plan_spawn(ctx, _m("fix/1"), queued_names=())
    assert isinstance(out, Outcome)
    assert out.detail == "container `fix-1` is already being created"


def _runner_m(runner: object) -> SpawnManifest:
    m = _m()
    return m.model_copy(update={"runner": runner})


def test_spawn_with_runner_sets_label(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from jailbee.orchestration.runner import Runner

    monkeypatch.setattr(actions, "runner_problems", lambda *a, **k: [])
    ctx = _ctx(tmp_path)
    runner = Runner(agent="claude-jb", profile="grok", model="opus")
    plan = plan_spawn(ctx, _runner_m(runner), queued_names=())
    assert not isinstance(plan, Outcome)
    assert plan.runner == runner
    o = actions.child_options(ctx.cfg, plan, orchestrator_full="proj-orch", fork=None)
    assert o.runner == runner
    assert lifecycle._child_instance_config(o)[labels.RUNNER] == runner.to_label()


def test_spawn_without_runner_has_no_label(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    plan = plan_spawn(ctx, _m(), queued_names=())
    assert not isinstance(plan, Outcome)
    assert plan.runner is None
    o = actions.child_options(ctx.cfg, plan, orchestrator_full="proj-orch", fork=None)
    assert o.runner is None
    assert labels.RUNNER not in lifecycle._child_instance_config(o)


def test_spawn_refused_for_bad_runner(tmp_path: Path) -> None:
    from jailbee.orchestration.runner import Runner

    out = plan_spawn(_ctx(tmp_path), _runner_m(Runner(agent="claude-jb")), queued_names=())
    assert isinstance(out, Outcome) and out.state == "refused"
    assert "agent `claude` is not enabled in this repo" in out.detail


def test_spawn_refusal_joins_rights_and_runner_problems(tmp_path: Path) -> None:
    from jailbee.orchestration.runner import Runner

    m = _m(loose=True).model_copy(update={"runner": Runner(agent="claude-jb")})
    out = plan_spawn(_ctx(tmp_path), m, queued_names=())
    assert isinstance(out, Outcome) and out.state == "refused"
    assert "loose network mode is not grantable; agent `claude` is not enabled" in out.detail


@pytest.mark.parametrize(
    "explicit,container,expected",
    [
        (None, None, "haiku"),
        ("opus", None, "opus"),
        (None, "sonnet", "sonnet"),
    ],
)
def test_spawn_resolves_default_runner(tmp_path, monkeypatch, explicit, container, expected):
    from jailbee.config.models_orchestration import OrchestrationView
    from jailbee.orchestration.runner_model import Runner

    grant = {"default_runner": {"agent": "claude", "model": container}} if container else None
    ctx = _ctx(tmp_path, grant)
    ctx.cfg._orchestration_view = OrchestrationView(
        default_runner=Runner(agent="claude", model="haiku"), default_runner_source="repo"
    )
    monkeypatch.setattr(actions, "runner_problems", lambda *args: [])
    m = _runner_m(Runner(agent="claude", model=explicit)) if explicit else _m()
    plan = plan_spawn(ctx, m, queued_names=())
    assert isinstance(plan, actions.SpawnPlan)
    opts = actions.child_options(ctx.cfg, plan, orchestrator_full=ctx.sender.full, fork=None)
    assert opts.runner == Runner(agent="claude", model=expected)


def test_spawn_refuses_unserved_default(tmp_path, monkeypatch):
    from jailbee.config.models_orchestration import OrchestrationView
    from jailbee.orchestration.runner_model import Runner

    ctx = _ctx(tmp_path)
    ctx.cfg._orchestration_view = OrchestrationView(
        default_runner=Runner(agent="claude-jb", profile="grok"), default_runner_source="repo"
    )
    monkeypatch.setattr(actions, "runner_problems", lambda *args: ["profile not served"])
    assert plan_spawn(ctx, _m(), queued_names=()) == Outcome("refused", "profile not served")
