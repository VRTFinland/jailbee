from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from jailbee.dashboard.model import RepoGroup
from jailbee.db import get_engine
from jailbee.git_status import GitStatus
from jailbee.global_config import DashboardRefresh
from jailbee.lifecycle import ContainerInfo
from jailbee.outbox.sent import SentCounts
from jailbee.state_service.gatherer import UPDATE_INTERVAL, Cadence, Gatherer, refresh_due
from jailbee.state_service.protocol import GatherError, Snapshot
from jailbee.update_check import UpdateNotice
from tests.load_env import scaled

CAD = Cadence(interval=3.0, git_interval=10.0, git=True)


def due(**kw):
    args = {
        "now": 100.0,
        "last_base": 99.0,
        "last_full": 95.0,
        "cadence": CAD,
        "active": True,
        "refresh": False,
        "fast": False,
    }
    return refresh_due(**(args | kw))


def test_cadence_floors_interval_and_git_interval():
    assert Cadence.from_config(DashboardRefresh(interval=0.1, git_interval=0.2, git=False)) == (
        Cadence(0.5, 0.5, False)
    )


def test_nothing_is_gathered_for_nobody():
    assert due(active=False, last_base=None) == (False, False)
    assert due(active=False, now=1000.0) == (False, False)


def test_a_refresh_gets_through_without_an_active_client():
    assert due(active=False, refresh=True) == (True, True)


def test_the_first_gather_is_base_only():
    assert due(last_base=None, last_full=None) == (True, False)


def test_git_follows_immediately_after_the_first_base_gather():
    assert due(last_full=None) == (True, True)


def test_base_and_git_on_their_own_intervals():
    assert due() == (False, False)
    assert due(now=102.0) == (True, False)
    assert due(now=105.0, last_base=104.0) == (True, True)


def test_git_disabled_never_probes():
    no_git = Cadence(3.0, 10.0, False)
    assert due(cadence=no_git, last_full=None) == (False, False)
    assert due(cadence=no_git, refresh=True) == (True, False)


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _ci(name, git=None):
    return ContainerInfo(name, "Running", "strict", None, None, repo="alpha", git_status=git)


def _gatherer(mocker, gather, clock, sent_counts=lambda: SentCounts(), wall_clock=None, incus=None):
    mocker.patch("jailbee.state_service.gatherer.sample_activity")
    return Gatherer(
        incus if incus is not None else mocker.Mock(),
        CAD,
        sent_counts=sent_counts,
        gather=gather,
        clock=clock,
        sleep=lambda _s: None,
        wall_clock=wall_clock or (lambda: datetime(2026, 10, 4, tzinfo=UTC)),
    )


def test_tick_returns_numbered_snapshots_with_the_git_setting(mocker):
    clock = _Clock()
    gather = mocker.Mock(side_effect=lambda *a, **k: [RepoGroup("alpha", "/a", None, [_ci("x")])])
    g = _gatherer(mocker, gather, clock)

    first = g.tick(active=True, refresh=False, roots=[Path("/a")])
    second = g.tick(active=True, refresh=False, roots=[Path("/a")])

    assert isinstance(first, Snapshot) and isinstance(second, Snapshot)
    assert (first.seq, second.seq) == (1, 2)
    assert first.git_enabled is True
    assert first.repository_activity_order == ["alpha"]
    assert gather.call_args_list[0].kwargs == {"with_git": False, "parent_heads": {}}
    assert gather.call_args_list[1].kwargs == {"with_git": True, "parent_heads": {}}
    assert gather.call_args_list[0].args[1] == [Path("/a")]
    assert g.tick(active=True, refresh=False, roots=[]) is None  # nothing due yet


def test_failed_gather_leaves_sequence_gap_after_recovery(mocker):
    gather = mocker.Mock(side_effect=[[], RuntimeError("unavailable"), []])
    g = _gatherer(mocker, gather, _Clock())
    first = g.tick(active=True, refresh=True, roots=[])
    error = g.tick(active=True, refresh=True, roots=[])
    recovered = g.tick(active=True, refresh=True, roots=[])
    assert isinstance(first, Snapshot) and isinstance(error, GatherError)
    assert isinstance(recovered, Snapshot)
    assert (first.seq, recovered.seq) == (1, 3)


def test_snapshot_carries_only_existing_resumable_repositories(mocker):
    import json

    from jailbee.db import state_dir
    from jailbee.state_service.protocol import decode, encode

    path = state_dir() / "resume-set.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    groups = [
        RepoGroup("alpha", "/a", None, [dataclasses.replace(_ci("alpha-x"), state="Stopped")]),
        RepoGroup(
            "beta", "/b", None, [dataclasses.replace(_ci("beta-x"), repo="beta", state="Stopped")]
        ),
        RepoGroup(
            "lost", None, None, [dataclasses.replace(_ci("lost-x"), repo="lost", state="Stopped")]
        ),
    ]
    g = _gatherer(mocker, lambda *a, **k: groups, _Clock())
    first = g.tick(active=True, refresh=True, roots=[])
    assert isinstance(first, Snapshot)
    assert first.resumable_repos == []

    path.write_text(
        json.dumps(
            {"version": 1, "containers": {"alpha-x": "/a", "lost-x": "/lost", "gone-x": "/gone"}}
        )
    )
    saved = g.tick(active=True, refresh=True, roots=[])
    assert isinstance(saved, Snapshot)
    assert saved.resumable_repos == ["alpha"]
    assert decode(encode(saved)) == saved

    path.write_text(json.dumps({"version": 1, "containers": {}}))
    empty = g.tick(active=True, refresh=True, roots=[])
    assert isinstance(empty, Snapshot)
    assert empty.resumable_repos == []


def test_handled_running_boot_does_not_offer_resume(mocker):
    import json

    from jailbee.db import state_dir

    path = state_dir() / "resume-set.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "containers": {},
                "handled": {"alpha-x": "2026-11-25T09:00:00Z"},
            }
        )
    )
    container = dataclasses.replace(_ci("alpha-x"), start_identity="2026-11-25T09:00:00Z")
    groups = [RepoGroup("alpha", "/a", None, [container])]
    g = _gatherer(mocker, lambda *a, **k: groups, _Clock())
    snapshot = g.tick(active=True, refresh=True, roots=[])

    assert isinstance(snapshot, Snapshot)
    assert snapshot.resumable_repos == []


def test_reboot_without_saved_set_offers_resume_without_container_probes(mocker):
    from jailbee.dashboard.menus import global_menu_actions

    container = dataclasses.replace(_ci("alpha-x"), start_identity="2099-11-25T09:00:00Z")
    groups = [RepoGroup("alpha", "/a", None, [container])]
    incus = mocker.Mock()
    g = _gatherer(mocker, lambda *a, **k: groups, _Clock(), incus=incus)
    snapshot = g.tick(active=True, refresh=True, roots=[])

    assert isinstance(snapshot, Snapshot)
    assert snapshot.resumable_repos == ["alpha"]
    assert ("Resume…", "global-resume") in global_menu_actions(
        resumable_repos=snapshot.resumable_repos
    )
    incus.exec.assert_not_called()


def test_running_orphan_without_a_record_never_offers_resume(mocker):
    container = dataclasses.replace(
        _ci("lost-x"), repo="lost", start_identity="2026-11-25T09:00:00Z"
    )
    g = _gatherer(mocker, lambda *a, **k: [RepoGroup("lost", None, None, [container])], _Clock())
    snapshot = g.tick(active=True, refresh=True, roots=[])

    assert isinstance(snapshot, Snapshot)
    assert snapshot.resumable_repos == []


@pytest.mark.parametrize("registered", [True, False])
@pytest.mark.parametrize("saved", [False, True])
@pytest.mark.parametrize("healthy_repo", [False, True])
def test_broken_config_resume_is_local_only_and_requires_registration(
    tmp_path, mocker, make_cfg, db_session, registered, saved, healthy_repo
):
    from jailbee.dashboard.menus import global_menu_actions
    from jailbee.dashboard.model import RepoTarget, gather_live
    from jailbee.db.models import RegisteredRepo
    from jailbee.state_service.protocol import decode, encode

    root = tmp_path / "broken"
    (root / ".jailbee").mkdir(parents=True)
    (root / ".jailbee" / "config.yaml").write_text("invalid: [")
    if registered:
        db_session.add(
            RegisteredRepo(
                container_prefix="alpha", repo_root=str(root), registered_at=datetime.now(UTC)
            )
        )
    db_session.commit()
    mocker.patch("jailbee.db.get_engine", return_value=db_session.get_bind())
    mocker.patch("jailbee.remote_ssh.repo_scope.get_engine", return_value=db_session.get_bind())
    mocker.patch("jailbee.config.load_orphan_base_config", return_value=make_cfg(tmp_path / "base"))
    container = dataclasses.replace(
        _ci("alpha-x"),
        state="Stopped" if saved else "Running",
        start_identity="2026-11-25T09:00:00Z",
    )
    if saved:
        from jailbee.db import state_dir

        path = state_dir() / "resume-set.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version": 1, "containers": {"alpha-x": str(root)}}))
    roots = [root]
    if healthy_repo:
        from jailbee.config import load_repo_config

        healthy_root = tmp_path / "healthy"
        cfg = make_cfg(healthy_root)
        mocker.patch(
            "jailbee.dashboard.model.load_repo_config",
            side_effect=lambda path: cfg if path == healthy_root else load_repo_config(path),
        )
        roots.append(healthy_root)
    mocker.patch(
        "jailbee.dashboard.model.list_containers",
        side_effect=lambda *a, **kw: [container] if kw["all_repos"] else [],
    )
    g = _gatherer(mocker, gather_live, _Clock())

    snapshot = g.tick(active=True, refresh=True, roots=roots)

    assert isinstance(snapshot, Snapshot)
    assert snapshot.resumable_repos == ([None] if registered else [])
    assert (
        ("Resume…", "global-resume")
        in global_menu_actions(resumable_repos=snapshot.resumable_repos)
    ) is registered
    for transport in ("ssh", "web"):
        assert ("Resume…", "global-resume") not in global_menu_actions(
            transport=transport, resumable_repos=snapshot.resumable_repos
        )
    # A failed config must not enable ordinary repository actions.
    assert all(RepoTarget.of(group) is None for group in snapshot.groups if group.prefix == "alpha")
    assert decode(encode(snapshot)) == snapshot


def test_orphan_placeholder_never_becomes_a_resume_repository(mocker):
    from jailbee.config import ORPHAN_BASE_PREFIX

    container = dataclasses.replace(_ci("placeholder-x"), start_identity="2099-11-25T09:00:00Z")
    g = _gatherer(
        mocker, lambda *a, **k: [RepoGroup(ORPHAN_BASE_PREFIX, "/a", None, [container])], _Clock()
    )
    snapshot = g.tick(active=True, refresh=True, roots=[])
    assert isinstance(snapshot, Snapshot)
    assert snapshot.resumable_repos == []


def test_unreadable_resume_journal_offers_local_recovery_only(mocker):
    from jailbee.dashboard.menus import global_menu_actions
    from jailbee.db import state_dir

    path = state_dir() / "resume-set.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("broken json")
    g = _gatherer(mocker, lambda *a, **k: [], _Clock())
    snapshot = g.tick(active=True, refresh=True, roots=[])

    assert isinstance(snapshot, Snapshot)
    assert ("Resume…", "global-resume") in global_menu_actions(
        resumable_repos=snapshot.resumable_repos
    )
    assert ("Resume…", "global-resume") not in global_menu_actions(
        transport="ssh", resumable_repos=snapshot.resumable_repos
    )


def test_stale_stopping_entry_for_running_container_does_not_offer_resume(mocker):
    import json

    from jailbee.db import state_dir

    path = state_dir() / "resume-set.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "containers": {}, "stopping": {"alpha-x": "/a"}}))
    groups = [RepoGroup("alpha", "/a", None, [_ci("alpha-x")])]
    g = _gatherer(mocker, lambda *a, **k: groups, _Clock())
    snapshot = g.tick(active=True, refresh=True, roots=[])

    assert isinstance(snapshot, Snapshot)
    assert snapshot.resumable_repos == []


def test_a_base_gather_carries_the_last_git_status_forward(mocker):
    clock = _Clock()
    status = GitStatus("+1 -0", "clean", "0", "ok")
    rounds = iter([[_ci("x")], [_ci("x", status)], [_ci("x")]])
    g = _gatherer(mocker, lambda *a, **k: [RepoGroup("alpha", "/a", None, next(rounds))], clock)

    g.tick(active=True, refresh=False, roots=[])  # base
    g.tick(active=True, refresh=False, roots=[])  # git
    clock.t = 3.0
    third = g.tick(active=True, refresh=False, roots=[])  # base again

    assert third.groups[0].containers[0].git_status == status


def test_the_next_gather_gets_the_heads_the_last_git_pass_saw(mocker):
    """Children compare with their parent's HEAD from the previous pass; a
    stopped container's head is not offered, and base passes keep the heads."""
    from jailbee.host_target import ParentHead

    clock = _Clock()
    seen = GitStatus("", "clean", "0", "ok", head_sha="abc")
    stopped = dataclasses.replace(_ci("y", GitStatus("", "clean", "0", "ok", head_sha="old")))
    stopped.state = "Stopped"
    rounds = iter([[_ci("x")], [_ci("x", seen), stopped], [_ci("x")], [_ci("x")]])
    gather = mocker.Mock(side_effect=lambda *a, **k: [RepoGroup("alpha", "/a", None, next(rounds))])
    g = _gatherer(mocker, gather, clock)

    g.tick(active=True, refresh=False, roots=[])  # base
    g.tick(active=True, refresh=False, roots=[])  # git
    clock.t = 3.0
    g.tick(active=True, refresh=False, roots=[])  # base
    clock.t = 11.0
    g.tick(active=True, refresh=False, roots=[])  # git

    expected = {"x": ParentHead("abc", datetime(2026, 10, 4, tzinfo=UTC).timestamp())}
    assert [c.kwargs["parent_heads"] for c in gather.call_args_list] == [
        {},
        {},
        expected,
        expected,
    ]


def test_a_base_pass_keeps_the_head_stamp_of_the_last_git_pass(mocker):
    """The card's "seen Nm ago" must not claim a fresher head than a git pass saw."""
    from jailbee.host_target import ParentHead

    clock = _Clock()
    wall = [datetime(2026, 10, 4, tzinfo=UTC)]
    seen = GitStatus("", "clean", "0", "ok", head_sha="abc")
    rounds = iter([[_ci("x")], [_ci("x", seen)], [_ci("x", seen)], [_ci("x", seen)]])
    gather = mocker.Mock(side_effect=lambda *a, **k: [RepoGroup("alpha", "/a", None, next(rounds))])
    g = _gatherer(mocker, gather, clock, wall_clock=lambda: wall[0])

    g.tick(active=True, refresh=False, roots=[])  # base
    g.tick(active=True, refresh=False, roots=[])  # git, stamps the heads
    stamp = wall[0].timestamp()
    clock.t = 3.0
    wall[0] += timedelta(minutes=5)
    g.tick(active=True, refresh=False, roots=[])  # base only
    clock.t = 6.5
    wall[0] += timedelta(minutes=5)
    g.tick(active=True, refresh=False, roots=[])  # base only

    assert [c.kwargs["parent_heads"] for c in gather.call_args_list][2:] == [
        {"x": ParentHead("abc", stamp)},
        {"x": ParentHead("abc", stamp)},
    ]


def test_a_failed_probe_of_a_running_parent_keeps_its_previous_head(mocker):
    from jailbee.host_target import ParentHead

    clock = _Clock()
    wall = [datetime(2026, 10, 4, tzinfo=UTC)]
    seen = GitStatus("", "clean", "0", "ok", head_sha="abc")
    rounds = iter(
        [[_ci("x")], [_ci("x", seen)], [_ci("x", GitStatus("?", "?", "?", "?"))], [_ci("x")]]
    )
    gather = mocker.Mock(side_effect=lambda *a, **k: [RepoGroup("alpha", "/a", None, next(rounds))])
    g = _gatherer(mocker, gather, clock, wall_clock=lambda: wall[0])

    g.tick(active=True, refresh=False, roots=[])  # base
    g.tick(active=True, refresh=False, roots=[])  # git ok
    stamp = wall[0].timestamp()
    clock.t = 20.0
    wall[0] += timedelta(minutes=1)
    g.tick(active=True, refresh=False, roots=[])  # git, probe failed
    clock.t = 40.0
    g.tick(active=True, refresh=False, roots=[])  # git again

    heads = [c.kwargs["parent_heads"] for c in gather.call_args_list]
    assert heads[2] == {"x": ParentHead("abc", stamp)}
    assert heads[3] == {"x": ParentHead("abc", stamp)}  # kept, stamp not refreshed


def test_the_sampler_is_primed_once(mocker):
    clock = _Clock()
    sample = mocker.patch("jailbee.state_service.gatherer.sample_activity")
    sleeps: list[float] = []
    g = Gatherer(mocker.Mock(), CAD, gather=lambda *a, **k: [], clock=clock, sleep=sleeps.append)

    g.tick(active=True, refresh=False, roots=[])
    g.tick(active=True, refresh=False, roots=[])

    assert sample.call_count == 3  # prime + reading, then one reading
    assert len(sleeps) == 1


def test_a_failed_gather_is_reported_and_retried_on_the_cadence(mocker):
    clock = _Clock()
    gather = mocker.Mock(side_effect=OSError("incus is down"))
    g = _gatherer(mocker, gather, clock)

    result = g.tick(active=True, refresh=False, roots=[])
    assert result == GatherError("incus is down", 1)
    assert g.tick(active=True, refresh=False, roots=[]) is None  # not a hot loop
    clock.t = 3.0
    assert isinstance(g.tick(active=True, refresh=False, roots=[]), GatherError)


def _failures(caplog):
    return [r for r in caplog.records if r.getMessage() == "gather failed"]


def test_a_repeated_failure_is_logged_once_and_a_new_one_again(mocker, caplog):
    clock = _Clock()
    errors = [OSError("down"), OSError("down"), OSError("down"), OSError("other")]
    g = _gatherer(mocker, mocker.Mock(side_effect=errors), clock)
    with caplog.at_level("WARNING", logger="jailbee.state_service.gatherer"):
        for _ in errors:
            g.tick(active=True, refresh=False, roots=[])
            clock.t += 3.0
    messages = [r.exc_info[1].args[0] for r in _failures(caplog)]
    assert messages == ["down", "other"]


def test_a_failure_after_a_recovery_is_logged_again(mocker, caplog):
    clock = _Clock()
    outcomes = [OSError("down"), [], OSError("down")]
    g = _gatherer(mocker, mocker.Mock(side_effect=outcomes), clock)
    with caplog.at_level("WARNING", logger="jailbee.state_service.gatherer"):
        for _ in outcomes:
            g.tick(active=True, refresh=False, roots=[])
            clock.t += 3.0
    assert len(_failures(caplog)) == 2
    assert sum("gather recovered" in r.getMessage() for r in caplog.records) == 1


def test_cadence_carries_the_activity_setting():
    assert Cadence.from_config(DashboardRefresh(agent_activity=False)).activity is False
    assert Cadence.from_config(DashboardRefresh()).activity is True


def test_the_gatherer_reads_activity_only_when_the_setting_is_on(mocker):
    sample = mocker.patch("jailbee.state_service.gatherer.sample_activity")
    on = Gatherer(mocker.Mock(), CAD, gather=lambda *a, **k: [], sleep=lambda _s: None)
    off = Gatherer(
        mocker.Mock(),
        Cadence(3.0, 10.0, True, activity=False),
        gather=lambda *a, **k: [],
        sleep=lambda _s: None,
    )

    on.tick(active=True, refresh=False, roots=[])
    off.tick(active=True, refresh=False, roots=[])

    readers = [c.args[2] if len(c.args) > 2 else None for c in sample.call_args_list]
    assert readers[0] is not None  # `on`
    assert readers[-1] is None  # `off`


# --- the update notice -------------------------------------------------------

NOTICE = UpdateNotice(current="1.4.0", latest="1.5.0", command="uv tool upgrade jailbee")


def _with_update(mocker, update, clock):
    mocker.patch("jailbee.state_service.gatherer.sample_activity")
    return Gatherer(
        mocker.Mock(),
        CAD,
        gather=lambda *a, **k: [],
        clock=clock,
        sleep=lambda _s: None,
        update=update,
    )


def test_a_snapshot_carries_the_update_notice(mocker):
    g = _with_update(mocker, lambda: NOTICE, _Clock())

    snapshot = g.tick(active=True, refresh=False, roots=[])

    assert snapshot.update == NOTICE


def test_the_notice_is_read_once_a_minute_not_every_gather(mocker):
    clock = _Clock()
    update = mocker.Mock(return_value=NOTICE)
    g = _with_update(mocker, update, clock)

    for _ in range(4):  # 0 s, 3 s, 6 s, 9 s
        g.tick(active=True, refresh=False, roots=[])
        clock.t += 3.0
    assert update.call_count == 1

    clock.t = UPDATE_INTERVAL
    g.tick(active=True, refresh=False, roots=[])
    assert update.call_count == 2


def test_the_notice_between_reads_is_the_last_one_read(mocker):
    clock = _Clock()
    update = mocker.Mock(side_effect=[NOTICE, None])
    g = _with_update(mocker, update, clock)

    first = g.tick(active=True, refresh=False, roots=[])
    clock.t = 3.0
    second = g.tick(active=True, refresh=False, roots=[])

    assert first.update == second.update == NOTICE


def test_a_refresh_reads_the_notice_again(mocker):
    """The dashboard asks for one right after a dismissal; the row must be
    gone from the very next snapshot, not a minute later."""
    clock = _Clock()
    update = mocker.Mock(side_effect=[NOTICE, None])
    g = _with_update(mocker, update, clock)

    g.tick(active=True, refresh=False, roots=[])
    clock.t = 1.0
    after = g.tick(active=True, refresh=True, roots=[])

    assert after.update is None


def test_a_failing_notice_read_cannot_fail_the_gather(mocker):
    g = _with_update(mocker, mocker.Mock(side_effect=RuntimeError("locked")), _Clock())

    snapshot = g.tick(active=True, refresh=False, roots=[])

    assert isinstance(snapshot, Snapshot)
    assert snapshot.update is None


def test_snapshot_with_advisories_round_trips():
    from jailbee.dashboard.model import RepoAdvisory
    from jailbee.state_service.protocol import decode, encode

    advisory = RepoAdvisory("apply", "alpha", ("a", "b"), "1.7.3", "`jb apply` owed", "apply")
    notice = RepoAdvisory("legacy-chrome-block", "/r/c.yaml", ("x",), "", "x")
    group = RepoGroup("alpha", "/r", None, [], advisories=(advisory, notice))
    snap = Snapshot(1, datetime(2026, 1, 1, tzinfo=UTC), True, [group])

    assert decode(encode(snap)) == snap


def _with_system(mocker, reader, containers=None):
    mocker.patch("jailbee.state_service.gatherer.sample_activity")
    groups = [RepoGroup("alpha", "/a", None, containers or [_ci("x")])]
    gather = mocker.Mock(side_effect=lambda *a, **k: groups)
    return Gatherer(
        mocker.Mock(),
        CAD,
        gather=gather,
        clock=_Clock(),
        sleep=lambda _s: None,
        wall_clock=lambda: datetime(2026, 10, 4, tzinfo=UTC),
        system=reader,
    )


def test_snapshot_carries_system_status(mocker):
    from jailbee.dashboard.system import SystemStatus

    status = SystemStatus(memory=None, pools=(), root=None)
    reader = mocker.Mock()
    reader.read.return_value = status
    containers = [dataclasses.replace(_ci("x"), root_pool="fast"), _ci("y")]
    g = _with_system(mocker, reader, containers)

    snap = g.tick(active=True, refresh=False, roots=[])

    assert isinstance(snap, Snapshot)
    assert snap.system == status
    assert reader.read.call_args.args[1] == ("fast",)


def test_system_reader_failure_does_not_fail_gather(mocker):
    reader = mocker.Mock()
    reader.read.side_effect = OSError("boom")
    g = _with_system(mocker, reader)

    snap = g.tick(active=True, refresh=False, roots=[])

    assert isinstance(snap, Snapshot)
    assert snap.system is None


def test_fast_window_caps_both_tier_intervals():
    # Slow cadence: base 3 s and git 10 s are not due 1.5 s / 2.5 s after the last gathers.
    assert due(now=100.0, last_base=98.5, last_full=97.5) == (False, False)
    assert due(now=100.0, last_base=98.5, last_full=97.5, fast=True) == (True, False)
    assert due(now=100.0, last_base=98.5, last_full=96.5, fast=True) == (True, True)


def test_fast_window_never_slows_a_faster_cadence():
    quick = Cadence(interval=0.5, git_interval=0.5, git=True)
    assert due(cadence=quick, now=100.0, last_base=99.4, last_full=99.4, fast=True) == (True, True)


def _sent_groups():
    old = _ci("alpha-x")
    old.uuid = "uuid-x"
    fresh = _ci("alpha-y")
    fresh.uuid = "uuid-y-now"
    return [RepoGroup("alpha", "/a", None, [old, fresh])]


def test_sent_counts_are_set_per_current_incarnation_and_per_repo(mocker):
    counts = SentCounts(
        by_uuid={
            "uuid-x": 3,
            # An earlier incarnation of alpha-y (another uuid): not this container's.
            "uuid-y-before": 5,
        },
        by_prefix={"alpha": 8},
    )
    g = _gatherer(mocker, lambda *a, **k: _sent_groups(), _Clock(), lambda: counts)

    group = g.tick(active=True, refresh=False, roots=[]).groups[0]

    assert group.sent_count == 8
    assert [c.sent_count for c in group.containers] == [3, 0]


def test_a_failing_sent_counts_read_leaves_counts_empty_and_the_gather_alive(mocker):
    def boom():
        raise RuntimeError("database is locked")

    g = _gatherer(mocker, lambda *a, **k: _sent_groups(), _Clock(), boom)

    snapshot = g.tick(active=True, refresh=False, roots=[])

    assert isinstance(snapshot, Snapshot)
    assert snapshot.groups[0].sent_count == 0
    assert [c.sent_count for c in snapshot.groups[0].containers] == [0, 0]


def test_sent_counts_are_read_once_per_round(mocker):
    read = mocker.Mock(return_value=SentCounts())
    g = _gatherer(mocker, lambda *a, **k: _sent_groups(), _Clock(), read)

    g.tick(active=True, refresh=False, roots=[])

    assert read.call_count == 1


# --- recording which container ran which agent session ----------------------


def _agent(*session_ids, agent="claude"):
    from jailbee.agent_status import AgentSummary

    return (AgentSummary(agent, "busy", None, None, len(session_ids), session_ids=session_ids),)


def _ci_live(name, uuid, *session_ids):
    c = _ci(name)
    c.uuid = uuid
    c.agent_status = _agent(*session_ids)
    return c


def _recording_gatherer(mocker, containers, recorder):
    mocker.patch("jailbee.state_service.gatherer.sample_activity")
    return Gatherer(
        mocker.Mock(),
        CAD,
        gather=lambda *a, **k: [RepoGroup("alpha", "/a", None, list(containers))],
        clock=_Clock(),
        sleep=lambda _s: None,
        recorder=recorder,
    )


def test_each_gather_records_the_live_sessions_of_their_containers(mocker):
    from jailbee.state_service.session_log import SessionRecorder, recorded_sessions

    engine = get_engine()
    now = [datetime(2026, 11, 1, 10, tzinfo=UTC)]
    recorder = SessionRecorder(engine, clock=lambda: now[0])
    g = _recording_gatherer(
        mocker, [_ci_live("alpha-1", "u-1", "s-1"), _ci("alpha-idle")], recorder
    )

    g.tick(active=True, refresh=False, roots=[])

    rows = recorded_sessions(engine, "alpha-1", "u-1")
    assert [(r.agent, r.session_id, r.first_seen, r.last_seen) for r in rows] == [
        ("claude", "s-1", now[0], now[0])
    ]
    assert recorded_sessions(engine, "alpha-idle", None) == []


def test_a_later_gather_moves_last_seen_and_keeps_first_seen(mocker):
    from jailbee.state_service.session_log import SessionRecorder, recorded_sessions

    engine = get_engine()
    now = [datetime(2026, 11, 1, 10, tzinfo=UTC)]
    recorder = SessionRecorder(engine, clock=lambda: now[0], write_interval=60.0)
    first = now[0]
    c = _ci_live("alpha-1", "u-1", "s-1")

    recorder.record([RepoGroup("alpha", "/a", None, [c])])
    now[0] = first + timedelta(seconds=10)
    recorder.record([RepoGroup("alpha", "/a", None, [c])])  # too soon: no write
    assert recorded_sessions(engine, "alpha-1", "u-1")[0].last_seen == first
    now[0] = first + timedelta(minutes=5)
    recorder.record([RepoGroup("alpha", "/a", None, [c])])

    (row,) = recorded_sessions(engine, "alpha-1", "u-1")
    assert (row.first_seen, row.last_seen) == (first, now[0])


def test_a_session_that_comes_back_is_written_again_at_once(mocker):
    # The throttle forgets sessions a gather no longer reports, so its memory
    # stays bounded by the live sessions, not by every session ever seen.
    from jailbee.state_service.session_log import SessionRecorder, recorded_sessions

    engine = get_engine()
    now = [datetime(2026, 11, 1, 10, tzinfo=UTC)]
    recorder = SessionRecorder(engine, clock=lambda: now[0], write_interval=60.0)
    first = now[0]
    live = RepoGroup("alpha", "/a", None, [_ci_live("alpha-1", "u-1", "s-1")])

    recorder.record([live])
    now[0] = first + timedelta(seconds=10)
    recorder.record([RepoGroup("alpha", "/a", None, [_ci("alpha-1")])])
    now[0] = first + timedelta(seconds=20)
    recorder.record([live])

    (row,) = recorded_sessions(engine, "alpha-1", "u-1")
    assert row.last_seen == now[0]


def test_a_recreated_container_has_its_own_recorded_sessions(mocker):
    from jailbee.state_service.session_log import SessionRecorder, recorded_sessions

    engine = get_engine()
    recorder = SessionRecorder(engine)
    recorder.record([RepoGroup("alpha", "/a", None, [_ci_live("alpha-1", "u-old", "s-old")])])
    recorder.record([RepoGroup("alpha", "/a", None, [_ci_live("alpha-1", "u-new", "s-new")])])

    assert [r.session_id for r in recorded_sessions(engine, "alpha-1", "u-new")] == ["s-new"]
    assert [r.session_id for r in recorded_sessions(engine, "alpha-1", "u-old")] == ["s-old"]


def test_a_failing_recorder_cannot_fail_the_gather(mocker):
    def boom(groups):
        raise RuntimeError("database is locked")

    g = _recording_gatherer(mocker, [_ci("x")], boom)

    assert isinstance(g.tick(active=True, refresh=False, roots=[]), Snapshot)


def test_a_base_tick_updates_the_rows_outbox_counts_and_not_the_carried_probe_copy(mocker):
    clock = _Clock()
    probed = GitStatus("+1 -0", "clean", "0", "ok", pending_pr_actions=0, pending_issue_actions=0)

    def row(git, pr, issue):
        c = _ci("x", git)
        c.outbox_pr, c.outbox_issue = pr, issue
        return c

    rounds = iter([[row(None, 0, 0)], [row(probed, 0, 0)], [row(None, 2, 1)]])
    g = _gatherer(mocker, lambda *a, **k: [RepoGroup("alpha", "/a", None, next(rounds))], clock)

    g.tick(active=True, refresh=False, roots=[])  # base
    g.tick(active=True, refresh=False, roots=[])  # git
    clock.t = 3.0
    third = g.tick(active=True, refresh=False, roots=[])  # base, staged since the git tick

    c = third.groups[0].containers[0]
    assert (c.outbox_pr, c.outbox_issue) == (2, 1)
    assert c.git_status == probed  # carried forward, stale by design


def test_a_snapshot_carries_pr_head_fetch_facts_even_on_a_base_gather(mocker):
    from jailbee.host_target import SyncTarget
    from jailbee.pr_autofetch import AutofetchPolicy, PrHeadAutofetcher

    clock = _Clock()
    status = GitStatus(
        "clean", "clean", "0", "ok", sync_target=SyncTarget("pr", "PR #7", "a" * 40, "r")
    )
    rounds = iter([[_ci("x")], [_ci("x", status)], [_ci("x")]])

    def groups(*a, **k):
        batch = next(rounds)
        for c in batch:
            c.pr_number = 7
        return [RepoGroup("alpha", "/a", None, batch)]

    fetches: list[int] = []
    pr_heads = PrHeadAutofetcher(
        policy=lambda root: AutofetchPolicy(root, "origin", True, 300.0),
        fetch=lambda root, n, remote: fetches.append(n),
        wall=lambda: 5.0,
        submit=lambda job: job(),
    )
    mocker.patch("jailbee.state_service.gatherer.sample_activity")
    g = Gatherer(
        mocker.Mock(),
        CAD,
        sent_counts=lambda: SentCounts(),
        gather=groups,
        clock=clock,
        sleep=lambda _s: None,
        pr_heads=pr_heads,
    )
    annotate = mocker.spy(pr_heads, "annotate")

    g.tick(active=True, refresh=False, roots=[])
    g.tick(active=True, refresh=False, roots=[])
    clock.t = 3.0
    third = g.tick(active=True, refresh=False, roots=[])
    assert annotate.call_count == 3  # on the base tick too, not carried over

    target = third.groups[0].containers[0].git_status.sync_target
    assert target.fetched_at == 5.0
    assert fetches == [7]


def test_an_exception_inside_pr_head_annotate_leaves_the_gather_intact(mocker):
    pr_heads = mocker.Mock()
    pr_heads.annotate.side_effect = RuntimeError("boom")
    mocker.patch("jailbee.state_service.gatherer.sample_activity")
    g = Gatherer(
        mocker.Mock(),
        CAD,
        sent_counts=lambda: SentCounts(),
        gather=lambda *a, **k: [RepoGroup("alpha", "/a", None, [_ci("x")])],
        clock=_Clock(),
        sleep=lambda _s: None,
        pr_heads=pr_heads,
    )
    result = g.tick(active=True, refresh=False, roots=[])
    assert pr_heads.annotate.called
    assert not isinstance(result, GatherError)
    assert result.groups[0].containers[0].name == "x"


def test_each_live_session_carries_its_model_cache_ttl_from_the_configured_rows(mocker):
    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.global_config import PromptCacheTtl

    marks = (
        SessionMark("idle", model="claude-opus-4-1"),
        SessionMark("idle", model="gpt-5"),
        SessionMark("busy"),
    )
    info = _ci("x")
    info.agent_status = (AgentSummary("claude", "busy", None, None, 3, sessions=marks),)
    mocker.patch("jailbee.state_service.gatherer.sample_activity")
    g = Gatherer(
        mocker.Mock(),
        CAD,
        gather=lambda *a, **k: [RepoGroup("alpha", "/a", None, [info])],
        clock=_Clock(),
        sleep=lambda _s: None,
        cache_ttl=[PromptCacheTtl(match="claude-opus-*", minutes=60)],
    )

    snap = g.tick(active=True, refresh=False, roots=[])

    assert isinstance(snap, Snapshot)
    (summary,) = snap.groups[0].containers[0].agent_status
    assert [m.cache_ttl_seconds for m in summary.sessions] == [3600, 1800, 300]


def test_each_live_session_carries_its_context_judged_by_the_configured_rules(mocker):
    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.context_levels import ContextLevelRule

    marks = (
        SessionMark("idle", context_tokens=60_000, model="claude-opus-5-6"),
        SessionMark("idle", context_tokens=900_000, context_window=1_000_000),
        SessionMark("busy"),
    )
    info = _ci("x")

    def sample(groups, *_args):
        # Sampling replaces the statuses, so the judgment has to follow it.
        info.agent_status = (AgentSummary("claude", "busy", None, None, 3, sessions=marks),)

    mocker.patch("jailbee.state_service.gatherer.sample_activity", side_effect=sample)
    g = Gatherer(
        mocker.Mock(),
        CAD,
        gather=lambda *a, **k: [RepoGroup("alpha", "/a", None, [info])],
        clock=_Clock(),
        sleep=lambda _s: None,
        context_levels=[ContextLevelRule(model="claude-opus-*", warn="10k", high="50k")],
    )

    snap = g.tick(active=True, refresh=False, roots=[])

    assert isinstance(snap, Snapshot)
    (summary,) = snap.groups[0].containers[0].agent_status
    assert [m.context and m.context.urgency for m in summary.sessions] == [
        "optimize",
        "pressure",
        None,
    ]


def test_gather_resolves_host_and_scoped_litellm_aliases(mocker, tmp_path, make_cfg):
    from jailbee.agent_status import AgentSummary, SessionMark
    from jailbee.config.models_litellm import LiteLLMConfig, LiteLLMRepoView
    from jailbee.dashboard import model
    from jailbee.global_config import GlobalConfig

    info = _ci("x")
    info.agent_status = (
        AgentSummary(
            "claude",
            "idle",
            None,
            None,
            2,
            sessions=(
                SessionMark("idle", model="jb.codex.capable"),
                SessionMark("idle", model="jb-alpha.codex.capable"),
            ),
        ),
    )
    root = tmp_path / "alpha"
    root.mkdir()
    cfg = make_cfg(root)
    proxy = LiteLLMConfig(enabled=True)
    mocker.patch.object(type(cfg), "litellm_view", return_value=LiteLLMRepoView(proxy, "alpha"))
    mocker.patch.object(model, "load_repo_config", return_value=cfg)
    mocker.patch.object(
        model, "global_config_or_defaults", return_value=GlobalConfig(litellm=proxy)
    )
    mocker.patch.object(
        model,
        "list_containers",
        side_effect=lambda *a, all_repos, **kw: [] if all_repos else [info],
    )
    g = _gatherer(
        mocker, lambda incus, roots, **kw: model.gather_rows(incus, roots, **kw), _Clock()
    )
    snap = g.tick(active=True, refresh=False, roots=[root])
    assert isinstance(snap, Snapshot)
    assert [m.cache_ttl_seconds for m in info.agent_status[0].sessions] == [1800, 1800]


def test_live_session_quota_follows_a_manual_proxy_relaunch(mocker, monkeypatch, tmp_path):
    from jailbee import agent_snapshot
    from jailbee.procstat import ActivitySampler, ProcSample
    from jailbee.quota import AccountQuota
    from jailbee.quota_records import QuotaWindow, fingerprint_token, proxy_fingerprint
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope
    from jailbee.state_service.protocol import decode, encode
    from jailbee.web.view import front_page_view

    instant = datetime(2026, 12, 21, tzinfo=UTC)
    sid = "00000101-0000-4000-8000-000000000101"
    other = "4b537341-72fc-4431-83f1-12c38299da06"
    info = _ci("alpha-main")  # The configured/default runner stays native.
    overlay = tmp_path / ".claude"
    home = overlay / "sessions"
    home.mkdir(parents=True)
    (overlay / ".credentials.json").write_text('{"claudeAiOauth":{"refreshToken":"native"}}')
    monkeypatch.setattr(agent_snapshot, "PROC", tmp_path / "proc")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(overlay))
    monkeypatch.delenv("CLAUDE_SECURESTORAGE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    sessions = {}

    def launch(pid, start, session_id=sid, *, proxy=False, hook=True):
        (home / f"{pid}.json").write_text(
            json.dumps(
                {
                    "pid": pid,
                    "procStart": start,
                    "status": "idle",
                    "kind": "interactive",
                    "sessionId": session_id,
                    "cwd": "/home/dev/repo",
                }
            )
        )
        if hook:
            if proxy:
                monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://10.0.0.2:4101")
                monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "proxy")
                monkeypatch.setenv("JAILBEE_LITELLM_PROFILE", "codex-alt")
                launcher = ["claude-jb", "-P", "codex-alt"]
            else:
                for name in (
                    "ANTHROPIC_BASE_URL",
                    "ANTHROPIC_AUTH_TOKEN",
                    "JAILBEE_LITELLM_PROFILE",
                ):
                    monkeypatch.delenv(name, raising=False)
                launcher = ["claude"]
            monkeypatch.setattr(
                agent_snapshot,
                "_hook_process",
                lambda *_: (
                    str(pid),
                    str(start),
                    launcher,
                    None,
                ),
            )
            agent_snapshot.register_session(tmp_path, {"session_id": session_id, "cwd": "/work"})
        sessions[1000 + pid] = ProcSample("claude", 0, start)

    native = fingerprint_token("native")
    proxy = proxy_fingerprint("http://10.0.0.2:4101", "proxy")
    launch(21, 100)
    sampler = mocker.Mock(spec=ActivitySampler)
    sampler.sample.return_value = {}
    sampler.processes.return_value = sessions
    sampler.nspid.side_effect = lambda pid: pid - 1000
    sampler.complete.return_value = True
    mocker.patch("jailbee.state_service.gatherer.ActivitySampler", return_value=sampler)
    group = RepoGroup(
        "alpha", None, None, [info], agent_homes=((info.name, "claude", home.parent),)
    )
    windows = (QuotaWindow("seven_day", 62, instant + timedelta(minutes=5)),)
    rows = [
        AccountQuota("claude", "native", None, ("alpha",), (info.name,), instant, windows),
        AccountQuota("codex", "alternate", None, ("alpha",), (), instant, ()),
    ]
    # The quota source proves which account owns each grant; its container-level
    # membership still points only at the configured native runner.
    from dataclasses import replace

    rows = [
        replace(rows[0], session_grants=((info.name, native),)),
        replace(rows[1], session_grants=(("alpha/codex-alt", proxy),)),
    ]
    pending = []
    mocker.patch("jailbee.state_service.gatherer.threading.Thread").side_effect = (
        lambda *, target, args, daemon: mocker.Mock(start=lambda: pending.append((target, args)))
    )
    wall = [instant]
    gather = Gatherer(
        mocker.Mock(),
        CAD,
        gather=lambda *a, **k: [group],
        clock=_Clock(),
        sleep=lambda _: None,
        wall_clock=lambda: wall[0],
        quota_read=lambda _: rows,
    )

    def view():
        snapshot = gather.tick(active=True, refresh=True, roots=[])
        assert isinstance(snapshot, Snapshot)
        wire = encode(snapshot)
        assert native.encode() not in wire and proxy.encode() not in wire
        result = decode(wire)
        assert isinstance(result, Snapshot)
        return front_page_view(result, RemoteRepoScope(frozenset()), wall[0])

    def accounts():
        return [
            (s.session_id, s.quota_account) for s in view().repos[0].containers[0].card.sessions
        ]

    def settle_quota():
        target, args = pending.pop()
        target(*args)

    assert accounts() == [(sid, None)]
    settle_quota()
    assert accounts() == [(sid, ("claude", "native", None))]
    sessions.clear()
    launch(22, 200, hook=False)  # Old marker cannot follow the resumed transcript.
    assert accounts() == [(sid, None)]
    launch(22, 200, proxy=True)
    launch(23, 300, other)
    assert dict(accounts()) == {
        sid: ("codex", "alternate", None),
        other: ("claude", "native", None),
    }
    assert [row.account for row in view().quota] == ["native"]  # Evidence alone is not a reading.
    launch(24, 400, other, hook=False)
    assert [key for session, key in accounts() if session == other] == [None, None]
    del sessions[1024]

    wall[0] += timedelta(minutes=6)
    assert all(not row.windows for row in view().quota)
    refreshed = (QuotaWindow("seven_day", 73, wall[0] + timedelta(days=1)),)
    rows[1] = dataclasses.replace(rows[1], windows=refreshed)
    gather.quota_requested()
    view()
    settle_quota()
    assert dict(accounts())[sid] == ("codex", "alternate", None)
    assert (
        next(row for row in view().quota if row.agent == "codex").windows[0].used_percentage == 73
    )

    rows[1] = dataclasses.replace(rows[1], session_grants=(("alpha/codex-alt", "3" * 64),))
    gather.quota_requested()
    view()
    settle_quota()
    assert dict(accounts())[sid] is None


def test_periodic_quota_collection_never_probes_codex(mocker, tmp_path):
    from jailbee.state_service.gatherer import _collect_quota
    from tests.web_fakes import repo_group

    cfg = mocker.Mock()
    mocker.patch("jailbee.config.load_repo_config", return_value=cfg)
    config = mocker.patch("jailbee.dashboard.model.global_config_or_defaults")
    collect = mocker.patch("jailbee.quota.collect", return_value=[])
    incus = mocker.Mock()
    group = repo_group("alpha")
    group.repo_root = str(tmp_path)
    assert _collect_quota([group], incus) == []
    collect.assert_called_once_with(
        cfg,
        config.return_value,
        incus,
        probe_codex=False,
        prefixes={"alpha"},
        session_evidence=True,
    )


def test_quota_reader_is_nonblocking_cached_and_expires_windows(mocker):
    import threading
    import time

    from jailbee.quota import AccountQuota
    from jailbee.quota_records import QuotaWindow

    clock = _Clock()
    now = datetime(2026, 10, 4, tzinfo=UTC)
    wall = [now]
    entered = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    calls = []
    row = AccountQuota(
        "claude",
        "account",
        None,
        ("alpha",),
        ("x",),
        now,
        (QuotaWindow("five_hour", 99, now + timedelta(seconds=10)),),
    )

    def read(_groups):
        calls.append(1)
        entered.set()
        assert release.wait(5)
        finished.set()
        return [row]

    mocker.patch("jailbee.state_service.gatherer.sample_activity")
    g = Gatherer(
        mocker.Mock(),
        CAD,
        gather=lambda *a, **k: [],
        clock=clock,
        sleep=lambda _: None,
        wall_clock=lambda: wall[0],
        quota_read=read,
    )
    first = g.tick(active=True, refresh=True, roots=[])
    assert first.quota == []
    assert entered.wait(scaled(1))
    second = g.tick(active=True, refresh=True, roots=[])
    assert second.quota == [] and len(calls) == 1
    release.set()
    assert finished.wait(scaled(1))
    # The next tick observes the worker's published cache.
    deadline = time.monotonic() + scaled(1)
    while True:
        result = g.tick(active=True, refresh=True, roots=[])
        if result.quota:
            break
        assert time.monotonic() < deadline, "quota cache was not published"
        time.sleep(0.001)
    assert result.quota == [row]
    wall[0] += timedelta(seconds=11)
    assert g.tick(active=True, refresh=True, roots=[]).quota[0].windows == ()
    assert len(calls) == 1
    finished.clear()
    g.quota_requested()
    g.tick(active=True, refresh=True, roots=[])
    assert finished.wait(scaled(1))
    assert len(calls) == 2
