"""Tests for refresh_pool / refresh_all (ACL + hosts side-effects mocked)."""

from __future__ import annotations

import contextlib
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pytest_mock import MockerFixture
from sqlmodel import Session, select

from jailbee.config.loader import _scratch_prefix
from jailbee.db.models import HostNetworkDefault, PoolIP, RefreshState, RegisteredRepo


@pytest.fixture
def cfg(tmp_path: Path, mocker: MockerFixture) -> Any:
    """Mock Config with the bits refresh_pool reads."""
    c = mocker.Mock()
    c.container_prefix = "X"
    c.repo_root = tmp_path
    c.effective_egress_allow.return_value = ["github.com:443"]
    return c


@pytest.fixture
def gcfg(mocker: MockerFixture) -> Any:
    return mocker.Mock()


@pytest.fixture
def incus(mocker: MockerFixture) -> Any:
    """Mock Incus with side-effect targets we'll patch later."""
    i = mocker.Mock()
    i.network_acl_set_yaml.return_value = None
    i.list_containers.return_value = []
    # Real Incus.config_get returns None for an unset key; a bare Mock
    # would return a truthy Mock instance instead, which
    # `egress_scope.container_extras` (now on the `_update_container_hosts`
    # path too) would try to json.loads() and blow up on.
    i.config_get.return_value = None
    i.instance_snapshot.side_effect = contextlib.nullcontext
    return i


def test_refresh_pool_records_ok_status(
    db_session: Session,
    cfg: Any,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    mocker: MockerFixture,
) -> None:
    from jailbee import egress_pool

    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        return_value=({"github.com": ["1.1.1.1"]}, {}),
    )
    mocker.patch.object(egress_pool, "_write_acl", autospec=True)
    mocker.patch.object(egress_pool, "_update_container_hosts", autospec=True)
    mocker.patch.object(egress_pool, "_compute_mirror_endpoint", return_value=None)

    result = egress_pool._refresh_pool_locked(
        cfg,
        gcfg,
        incus,
        db_session,
        now=frozen_now,
    )
    assert result.status == "ok"
    assert result.added == [("github.com", "1.1.1.1")]
    assert result.removed == []
    assert result.error is None

    state = db_session.get(RefreshState, "X")
    assert state is not None
    assert state.last_refresh_status == "ok"
    assert state.last_refresh_at == frozen_now

    pool = db_session.exec(select(PoolIP)).all()
    assert len(pool) == 1
    assert pool[0].ip == "1.1.1.1"


def test_refresh_pool_dns_total_failure_preserves_pool(
    db_session: Session,
    cfg: Any,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    mocker: MockerFixture,
) -> None:
    from jailbee import egress_pool

    # Pre-populate pool with an old IP — must survive a DNS-failure cycle.
    old = frozen_now - timedelta(hours=25)
    db_session.add(
        PoolIP(
            container_prefix="X",
            hostname="github.com",
            ip="ancient.ip",
            first_seen=old,
            last_seen=old,
        )
    )
    db_session.commit()

    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        return_value=({}, {"github.com": "getaddrinfo: -3"}),
    )
    mocker.patch.object(egress_pool, "_write_acl", autospec=True)
    mocker.patch.object(egress_pool, "_update_container_hosts", autospec=True)
    mocker.patch.object(egress_pool, "_compute_mirror_endpoint", return_value=None)

    result = egress_pool._refresh_pool_locked(
        cfg,
        gcfg,
        incus,
        db_session,
        now=frozen_now,
    )
    assert result.status == "dns_error"
    assert "github.com" in (result.error or "")

    state = db_session.get(RefreshState, "X")
    assert state is not None
    assert state.last_refresh_status == "dns_error"

    pool = db_session.exec(select(PoolIP)).all()
    assert {p.ip for p in pool} == {"ancient.ip"}


def test_refresh_pool_partial_dns_failure(
    db_session: Session,
    cfg: Any,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    mocker: MockerFixture,
) -> None:
    from jailbee import egress_pool

    cfg.effective_egress_allow.return_value = ["github.com:443", "api.bad:443"]
    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        return_value=({"github.com": ["1.1.1.1"]}, {"api.bad": "down"}),
    )
    mocker.patch.object(egress_pool, "_write_acl", autospec=True)
    mocker.patch.object(egress_pool, "_update_container_hosts", autospec=True)
    mocker.patch.object(egress_pool, "_compute_mirror_endpoint", return_value=None)

    result = egress_pool._refresh_pool_locked(
        cfg,
        gcfg,
        incus,
        db_session,
        now=frozen_now,
    )
    assert result.status == "partial"
    assert "api.bad" in (result.error or "")
    state = db_session.get(RefreshState, "X")
    assert state is not None
    assert state.last_refresh_status == "partial"


def test_write_acl_uses_pool_union(
    db_session: Session,
    cfg: Any,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    mocker: MockerFixture,
) -> None:
    """ACL is rendered from PoolIP rows, not from a fresh DNS resolution."""
    from jailbee import egress_pool

    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        return_value=({"github.com": ["1.1.1.1"]}, {}),
    )

    # Pre-populate a second IP that DNS no longer returns — it should still
    # appear in the ACL because TTL hasn't elapsed.
    db_session.add(
        PoolIP(
            container_prefix="X",
            hostname="github.com",
            ip="1.1.1.2",
            first_seen=frozen_now - timedelta(hours=10),
            last_seen=frozen_now - timedelta(hours=10),
        )
    )
    db_session.commit()

    captured_entries: list[list[Any]] = []

    def capture_yaml(
        cfg_arg: Any,
        entries: list[Any],
        mirror_endpoint: Any = None,
    ) -> str:
        captured_entries.append(list(entries))
        return "EGRESS_YAML"

    mocker.patch(
        "jailbee.network.allowlist_acl_yaml",
        side_effect=capture_yaml,
    )
    mocker.patch.object(egress_pool, "_compute_mirror_endpoint", return_value=None)
    mocker.patch.object(egress_pool, "_update_container_hosts")

    egress_pool._refresh_pool_locked(cfg, gcfg, incus, db_session, now=frozen_now)

    assert len(captured_entries) == 1
    dests = captured_entries[0][0].destinations
    assert "1.1.1.1" in dests
    assert "1.1.1.2" in dests
    incus.network_acl_set_yaml.assert_called_once()


def test_write_acl_failure_records_acl_error(
    db_session: Session,
    cfg: Any,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    mocker: MockerFixture,
) -> None:
    from jailbee import egress_pool
    from jailbee.incus import IncusError

    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        return_value=({"github.com": ["1.1.1.1"]}, {}),
    )
    mocker.patch.object(egress_pool, "_compute_mirror_endpoint", return_value=None)
    mocker.patch.object(egress_pool, "_update_container_hosts")
    mocker.patch(
        "jailbee.network.allowlist_acl_yaml",
        return_value="EGRESS_YAML",
    )
    incus.network_acl_set_yaml.side_effect = IncusError("some unrelated incus failure")

    result = egress_pool._refresh_pool_locked(
        cfg,
        gcfg,
        incus,
        db_session,
        now=frozen_now,
    )
    assert result.status == "acl_error"
    assert "some unrelated incus failure" in (result.error or "")

    pool = db_session.exec(select(PoolIP)).all()
    assert len(pool) == 1


def test_hosts_updated_for_running_strict_containers_only(
    db_session: Session,
    cfg: Any,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    mocker: MockerFixture,
) -> None:
    from jailbee import egress_pool

    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        return_value=({"github.com": ["1.1.1.1"]}, {}),
    )
    mocker.patch.object(egress_pool, "_compute_mirror_endpoint", return_value=None)
    mocker.patch.object(egress_pool, "_write_acl")

    fake_strict_running = mocker.Mock(state="Running", network="strict")
    fake_strict_running.name = "X-foo"
    fake_loose_running = mocker.Mock(state="Running", network="loose")
    fake_loose_running.name = "X-bar"
    fake_strict_stopped = mocker.Mock(state="Stopped", network="strict")
    fake_strict_stopped.name = "X-baz"

    mocker.patch(
        "jailbee.egress_pool._list_containers",
        return_value=[fake_strict_running, fake_loose_running, fake_strict_stopped],
    )
    apply_hosts_mock = mocker.patch("jailbee.hosts.apply_hosts")

    egress_pool._refresh_pool_locked(cfg, gcfg, incus, db_session, now=frozen_now)

    # Only the running strict container should be touched.
    assert apply_hosts_mock.call_count == 1
    name = apply_hosts_mock.call_args.args[2]
    assert name == "X-foo"


def test_update_hosts_pins_the_mirror_on_running_loose_containers(
    db_session: Session,
    cfg: Any,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    mocker: MockerFixture,
) -> None:
    """Loose containers get the mirror row (and only it) re-pinned too, so a
    recreated mirror's new IP reaches a loose work container."""
    from jailbee import egress_pool

    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        return_value=({"github.com": ["1.1.1.1"]}, {}),
    )
    mocker.patch.object(egress_pool, "_compute_mirror_endpoint", return_value=("10.42.0.7", 3128))
    mocker.patch.object(egress_pool, "_write_acl")
    loose = mocker.Mock(state="Running", network="loose")
    loose.name = "X-bar"
    loose_stopped = mocker.Mock(state="Stopped", network="loose")
    loose_stopped.name = "X-baz"
    mocker.patch("jailbee.egress_pool._list_containers", return_value=[loose, loose_stopped])
    apply_hosts_mock = mocker.patch("jailbee.hosts.apply_hosts")

    egress_pool._refresh_pool_locked(cfg, gcfg, incus, db_session, now=frozen_now)

    apply_hosts_mock.assert_called_once_with(
        cfg, incus, "X-bar", entries=[], mirror_endpoint=("10.42.0.7", 3128)
    )


def test_hosts_update_failure_is_nonfatal(
    db_session: Session,
    cfg: Any,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    mocker: MockerFixture,
) -> None:
    from jailbee import egress_pool
    from jailbee.incus import IncusError

    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        return_value=({"github.com": ["1.1.1.1"]}, {}),
    )
    mocker.patch.object(egress_pool, "_compute_mirror_endpoint", return_value=None)
    mocker.patch.object(egress_pool, "_write_acl")

    c1 = mocker.Mock(state="Running", network="strict")
    c1.name = "X-a"
    c2 = mocker.Mock(state="Running", network="strict")
    c2.name = "X-b"
    mocker.patch(
        "jailbee.egress_pool._list_containers",
        return_value=[c1, c2],
    )

    apply_hosts_mock = mocker.patch(
        "jailbee.hosts.apply_hosts",
        side_effect=[IncusError("c1 timeout"), None],
    )

    result = egress_pool._refresh_pool_locked(
        cfg,
        gcfg,
        incus,
        db_session,
        now=frozen_now,
    )
    assert result.status == "ok"
    assert apply_hosts_mock.call_count == 2


def test_hosts_merges_container_extras_with_repo_entries(
    db_session: Session,
    cfg: Any,
    incus: Any,
    frozen_now: datetime,
    mocker: MockerFixture,
) -> None:
    """The entries= kwarg handed to apply_hosts must be the REPO pool entries
    PLUS that specific container's own extras — not one or the other. This is
    the whole point of the change: a container with its own extras must keep
    seeing the repo's pinned hosts too, and a container with no extras must
    not pick up a sibling's.
    """
    from jailbee import egress_pool

    # Repo-scope pool row, as if a prior resolve had already populated it.
    db_session.add(
        PoolIP(
            container_prefix="X",
            hostname="github.com",
            ip="1.1.1.1",
            first_seen=frozen_now,
            last_seen=frozen_now,
        )
    )
    # Container-scope pool row for X-foo's own extra host only.
    db_session.add(
        PoolIP(
            container_prefix="ct:X-foo",
            hostname="nexus.corp",
            ip="10.0.5.7",
            first_seen=frozen_now,
            last_seen=frozen_now,
        )
    )
    db_session.commit()

    foo = mocker.Mock(state="Running", network="strict")
    foo.name = "X-foo"
    bar = mocker.Mock(state="Running", network="strict")
    bar.name = "X-bar"
    mocker.patch("jailbee.egress_pool._list_containers", return_value=[foo, bar])

    def _config_get(name: str, key: str) -> str | None:
        del key
        if name == "X-foo":
            return '["nexus.corp:443"]'
        return None

    incus.config_get.side_effect = _config_get

    apply_hosts_mock = mocker.patch("jailbee.hosts.apply_hosts")

    egress_pool._update_container_hosts(cfg, db_session, incus, mirror_endpoint=None)

    assert apply_hosts_mock.call_count == 2
    calls = {c.args[2]: c.kwargs["entries"] for c in apply_hosts_mock.call_args_list}

    foo_entries = calls["X-foo"]
    assert {e.description for e in foo_entries} == {"github.com:443", "nexus.corp:443"}
    assert {ip for e in foo_entries for ip in e.destinations} == {"1.1.1.1", "10.0.5.7"}

    bar_entries = calls["X-bar"]
    assert {e.description for e in bar_entries} == {"github.com:443"}
    assert {ip for e in bar_entries for ip in e.destinations} == {"1.1.1.1"}


def test_refresh_all_iterates_registered_repos(
    db_session: Session,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    from jailbee import egress_pool

    repo_a = tmp_path / "a"
    (repo_a / ".jailbee").mkdir(parents=True)
    (repo_a / ".jailbee" / "config.yaml").write_text("# placeholder")
    repo_b = tmp_path / "b"
    (repo_b / ".jailbee").mkdir(parents=True)
    (repo_b / ".jailbee" / "config.yaml").write_text("# placeholder")

    db_session.add(
        RegisteredRepo(
            container_prefix="A",
            repo_root=str(repo_a),
            registered_at=frozen_now,
        )
    )
    db_session.add(
        RegisteredRepo(
            container_prefix="B",
            repo_root=str(repo_b),
            registered_at=frozen_now,
        )
    )
    db_session.commit()

    def fake_load(repo_root: Path) -> Any:
        assert repo_root.name in ("a", "b"), (
            f"load_repo_config must be called with the repo root, got {repo_root}"
        )
        m = mocker.Mock()
        m.container_prefix = repo_root.name.upper()
        m.repo_root = repo_root
        m.effective_egress_allow.return_value = []
        return m

    mocker.patch("jailbee.egress_pool.load_repo_config", side_effect=fake_load)
    mock_refresh = mocker.patch.object(
        egress_pool,
        "_refresh_pool_locked",
        return_value=egress_pool.RefreshResult(
            container_prefix="dummy",
            status="ok",
        ),
    )

    results = egress_pool.refresh_all(db_session, gcfg, incus, now=frozen_now)
    assert set(results.keys()) == {"A", "B"}
    assert mock_refresh.call_count == 2


def test_refresh_all_does_not_unregister_a_repo_migrated_to_jailbee_dir(
    db_session: Session,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    """A repo whose config now lives at .jailbee/config.yaml must survive
    a refresh cycle rather than being pruned as if its config vanished."""
    from jailbee import egress_pool

    repo = tmp_path / "migrated"
    (repo / ".jailbee").mkdir(parents=True)
    (repo / ".jailbee" / "config.yaml").write_text("# placeholder")

    db_session.add(
        RegisteredRepo(
            container_prefix="M",
            repo_root=str(repo),
            registered_at=frozen_now,
        )
    )
    db_session.commit()

    def fake_load(repo_root: Path) -> Any:
        assert repo_root == repo
        m = mocker.Mock()
        m.container_prefix = "M"
        m.repo_root = repo_root
        m.effective_egress_allow.return_value = []
        return m

    mocker.patch("jailbee.egress_pool.load_repo_config", side_effect=fake_load)
    mocker.patch.object(
        egress_pool,
        "_refresh_pool_locked",
        return_value=egress_pool.RefreshResult(
            container_prefix="M",
            status="ok",
        ),
    )
    mocker.patch.object(egress_pool, "check_and_revert_loose")

    results = egress_pool.refresh_all(db_session, gcfg, incus, now=frozen_now)

    assert "M" in results
    rows = db_session.exec(select(RegisteredRepo)).all()
    assert {r.container_prefix for r in rows} == {"M"}


def test_refresh_all_self_prunes_missing_config(
    db_session: Session,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    from jailbee import egress_pool

    db_session.add(
        RegisteredRepo(
            container_prefix="GHOST",
            repo_root=str(tmp_path / "vanished"),
            registered_at=frozen_now,
        )
    )
    db_session.commit()

    egress_pool.refresh_all(db_session, gcfg, incus, now=frozen_now)

    rows = db_session.exec(select(RegisteredRepo)).all()
    assert rows == []


def test_refresh_all_keeps_a_synthetic_row_with_no_config_file(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    """The reason the column exists: pruning here would let a scratch
    container's strict-mode ACL pool go stale, and strict is the default."""
    from datetime import UTC, datetime

    from jailbee.egress_pool import refresh_all
    from jailbee.global_config import GlobalConfig

    xdg = tmp_path / ".config"
    (xdg / "jailbee").mkdir(parents=True)
    (xdg / "jailbee" / "global.yaml").write_text("{}\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    mocker.patch("jailbee.config.loader.detect_default_branch", return_value="main")
    repo = tmp_path / "tutkimus"
    (repo / ".git").mkdir(parents=True)
    # The synthesized prefix is the slug plus a digest of the path, so the row
    # has to carry the derived value — a bare "tutkimus" would take the
    # prefix-changed branch instead (`test_refresh_all_skips_on_prefix_mismatch`).
    prefix = _scratch_prefix(repo)
    db_session.add(
        RegisteredRepo(
            container_prefix=prefix,
            repo_root=str(repo),
            registered_at=datetime.now(UTC),
            synthetic_config=True,
        )
    )
    db_session.commit()
    refresh_pool = mocker.patch("jailbee.egress_pool._refresh_pool_locked")
    mocker.patch("jailbee.egress_pool.check_and_revert_loose")

    refresh_all(db_session, GlobalConfig(), mocker.MagicMock(), now=datetime.now(UTC))

    assert db_session.get(RegisteredRepo, prefix) is not None
    assert refresh_pool.call_count == 1


def test_refresh_all_still_prunes_a_non_synthetic_row_with_no_config(
    db_session: Session, tmp_path: Path, mocker: MockerFixture
) -> None:
    from datetime import UTC, datetime

    from jailbee.egress_pool import refresh_all
    from jailbee.global_config import GlobalConfig

    repo = tmp_path / "myrepo"
    repo.mkdir()
    db_session.add(
        RegisteredRepo(
            container_prefix="myrepo",
            repo_root=str(repo),
            registered_at=datetime.now(UTC),
            synthetic_config=False,
        )
    )
    db_session.commit()

    refresh_all(db_session, GlobalConfig(), mocker.MagicMock(), now=datetime.now(UTC))

    assert db_session.get(RegisteredRepo, "myrepo") is None


def test_refresh_all_prunes_a_row_whose_directory_is_gone(
    db_session: Session, tmp_path: Path, mocker: MockerFixture
) -> None:
    """A vanished directory must be pruned without ever reaching the config
    loader — asserted directly, since this branch would "pass" for the wrong
    reason if it fell through to the (also-pruning) missing-config branch."""
    from datetime import UTC, datetime

    from jailbee.egress_pool import refresh_all
    from jailbee.global_config import GlobalConfig

    db_session.add(
        RegisteredRepo(
            container_prefix="tutkimus",
            repo_root=str(tmp_path / "gone"),
            registered_at=datetime.now(UTC),
            synthetic_config=True,
        )
    )
    db_session.commit()
    load_repo_config = mocker.patch("jailbee.egress_pool.load_repo_config")

    refresh_all(db_session, GlobalConfig(), mocker.MagicMock(), now=datetime.now(UTC))

    assert db_session.get(RegisteredRepo, "tutkimus") is None
    load_repo_config.assert_not_called()


def test_refresh_all_skips_on_prefix_mismatch(
    db_session: Session,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    from jailbee import egress_pool

    repo = tmp_path / "moved"
    (repo / ".jailbee").mkdir(parents=True)
    (repo / ".jailbee" / "config.yaml").write_text("# placeholder")

    db_session.add(
        RegisteredRepo(
            container_prefix="OLD",
            repo_root=str(repo),
            registered_at=frozen_now,
        )
    )
    db_session.commit()

    def fake_load(repo_root: Path) -> Any:
        m = mocker.Mock()
        m.container_prefix = "NEW"  # config says NEW, registry has OLD
        m.repo_root = repo_root
        return m

    mocker.patch("jailbee.egress_pool.load_repo_config", side_effect=fake_load)
    mock_refresh = mocker.patch.object(egress_pool, "refresh_pool")

    egress_pool.refresh_all(db_session, gcfg, incus, now=frozen_now)
    mock_refresh.assert_not_called()

    rows = db_session.exec(select(RegisteredRepo)).all()
    assert {r.container_prefix for r in rows} == {"OLD"}


def test_refresh_all_invokes_loose_revert_per_repo(
    db_session: Session,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    """Each registered repo gets one `check_and_revert_loose` call."""
    from jailbee import egress_pool

    repo_a = tmp_path / "a"
    (repo_a / ".jailbee").mkdir(parents=True)
    (repo_a / ".jailbee" / "config.yaml").write_text("# placeholder")

    db_session.add(
        RegisteredRepo(
            container_prefix="A",
            repo_root=str(repo_a),
            registered_at=frozen_now,
        )
    )
    db_session.commit()

    def fake_load(repo_root: Path) -> Any:
        m = mocker.Mock()
        m.container_prefix = "A"
        m.repo_root = repo_root
        m.effective_egress_allow.return_value = []
        return m

    mocker.patch("jailbee.egress_pool.load_repo_config", side_effect=fake_load)
    mocker.patch.object(
        egress_pool,
        "_refresh_pool_locked",
        return_value=egress_pool.RefreshResult(
            container_prefix="A",
            status="ok",
        ),
    )
    revert = mocker.patch.object(egress_pool, "check_and_revert_loose")
    mocker.patch.object(egress_pool, "check_and_revert_mounts")

    egress_pool.refresh_all(db_session, gcfg, incus, now=frozen_now)

    assert revert.call_count == 1
    args, kwargs = revert.call_args
    # No gcfg: the timer acts on the labels, not on the auto-revert policy.
    assert args[1] is incus
    assert kwargs["now"] == frozen_now


def test_refresh_all_hands_loose_revert_the_mirror_endpoint(
    db_session: Session,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    """A TTL revert re-pins /etc/hosts through `switch_network`; without the
    endpoint that pin drops the mirror row and dockerd's HTTPS_PROXY stops
    resolving until a later cycle restores it."""
    from jailbee import egress_pool

    repo_a = tmp_path / "a"
    (repo_a / ".jailbee").mkdir(parents=True)
    (repo_a / ".jailbee" / "config.yaml").write_text("# placeholder")
    db_session.add(
        RegisteredRepo(container_prefix="A", repo_root=str(repo_a), registered_at=frozen_now)
    )
    db_session.commit()

    def fake_load(repo_root: Path) -> Any:
        m = mocker.Mock()
        m.container_prefix = "A"
        m.repo_root = repo_root
        return m

    mocker.patch("jailbee.egress_pool.load_repo_config", side_effect=fake_load)
    mocker.patch.object(
        egress_pool,
        "_refresh_pool_locked",
        return_value=egress_pool.RefreshResult(container_prefix="A", status="ok"),
    )
    mocker.patch.object(egress_pool, "_compute_mirror_endpoint", return_value=("10.42.0.7", 3128))
    revert = mocker.patch.object(egress_pool, "check_and_revert_loose")
    mocker.patch.object(egress_pool, "check_and_revert_mounts")

    egress_pool.refresh_all(db_session, gcfg, incus, now=frozen_now)

    assert revert.call_args.kwargs["mirror_endpoint"] == ("10.42.0.7", 3128)


def test_refresh_all_continues_when_loose_revert_raises(
    db_session: Session,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    """A failure inside loose_revert must not abort the rest of the cycle."""
    from jailbee import egress_pool

    repo_a = tmp_path / "a"
    (repo_a / ".jailbee").mkdir(parents=True)
    (repo_a / ".jailbee" / "config.yaml").write_text("# placeholder")

    db_session.add(
        RegisteredRepo(
            container_prefix="A",
            repo_root=str(repo_a),
            registered_at=frozen_now,
        )
    )
    db_session.commit()

    def fake_load(repo_root: Path) -> Any:
        m = mocker.Mock()
        m.container_prefix = "A"
        m.repo_root = repo_root
        m.effective_egress_allow.return_value = []
        return m

    mocker.patch("jailbee.egress_pool.load_repo_config", side_effect=fake_load)
    mocker.patch.object(
        egress_pool,
        "_refresh_pool_locked",
        return_value=egress_pool.RefreshResult(
            container_prefix="A",
            status="ok",
        ),
    )
    mocker.patch.object(
        egress_pool,
        "check_and_revert_loose",
        side_effect=RuntimeError("boom"),
    )

    mounts = mocker.patch.object(egress_pool, "check_and_revert_mounts")
    # Should not raise — the loop swallows the error and logs it.
    results = egress_pool.refresh_all(db_session, gcfg, incus, now=frozen_now)
    mounts.assert_called_once()
    assert "A" in results


def _mount_revert_repos(db_session, tmp_path, frozen_now, mocker, prefixes=("A",)):
    for prefix in prefixes:
        repo_root = tmp_path / prefix
        (repo_root / ".jailbee").mkdir(parents=True)
        (repo_root / ".jailbee" / "config.yaml").write_text("# placeholder")
        db_session.add(
            RegisteredRepo(
                container_prefix=prefix, repo_root=str(repo_root), registered_at=frozen_now
            )
        )
    db_session.commit()

    def fake_load(repo_root: Path) -> Any:
        cfg = mocker.Mock()
        cfg.container_prefix = repo_root.name
        cfg.repo_root = repo_root
        return cfg

    mocker.patch("jailbee.egress_pool.load_repo_config", side_effect=fake_load)


def test_refresh_all_invokes_mount_revert_even_when_pool_refresh_fails(
    db_session: Session,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    from jailbee import egress_pool

    _mount_revert_repos(db_session, tmp_path, frozen_now, mocker)
    mocker.patch.object(egress_pool, "refresh_pool", side_effect=RuntimeError("pool"))
    mocker.patch.object(egress_pool, "check_and_revert_loose")
    mounts = mocker.patch.object(egress_pool, "check_and_revert_mounts")

    results = egress_pool.refresh_all(db_session, gcfg, incus, now=frozen_now)

    mounts.assert_called_once()
    args, kwargs = mounts.call_args
    assert args[0].container_prefix == "A"
    assert args[1] is incus
    assert kwargs == {"now": frozen_now}
    assert results["A"].status == "error"


def test_refresh_all_continues_when_mount_revert_raises(
    db_session: Session,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    from jailbee import egress_pool

    _mount_revert_repos(db_session, tmp_path, frozen_now, mocker, prefixes=("A", "B"))
    refresh = mocker.patch.object(
        egress_pool,
        "_refresh_pool_locked",
        side_effect=[
            egress_pool.RefreshResult(container_prefix="A", status="ok"),
            egress_pool.RefreshResult(container_prefix="B", status="ok"),
        ],
    )
    loose = mocker.patch.object(egress_pool, "check_and_revert_loose")
    mounts = mocker.patch.object(
        egress_pool, "check_and_revert_mounts", side_effect=[RuntimeError("x"), []]
    )

    results = egress_pool.refresh_all(db_session, gcfg, incus, now=frozen_now)

    assert set(results) == {"A", "B"}
    assert refresh.call_count == loose.call_count == mounts.call_count == 2
    assert [call.args[0].container_prefix for call in mounts.call_args_list] == ["A", "B"]


def test_compute_mirror_endpoint_returns_none_when_the_mirror_is_down(
    cfg: Any, gcfg: Any, incus: Any, mocker: MockerFixture
) -> None:
    """`jailbee new` calls refresh_pool (cli.py:923), so a ValueError here
    surfaces as a traceback from a command that only wanted a container."""
    from jailbee import egress_pool

    mocker.patch("jailbee.docker_daemon.mirror_wanted", return_value=True)
    mocker.patch(
        "jailbee.docker_daemon.compute_mirror_endpoint",
        side_effect=ValueError("jailbee-registry-mirror container not found."),
    )

    assert egress_pool._compute_mirror_endpoint(cfg, incus, gcfg) is None


def test_compute_mirror_endpoint_skips_a_repo_that_does_not_want_the_mirror(
    tmp_path: Path, incus: Any, mocker: MockerFixture
) -> None:
    """The spec's headline benefit for non-Docker repos, in the module that
    writes the ACL. Uses real Config/GlobalConfig objects — the module-level
    `cfg`/`gcfg` fixtures are Mocks, so the gate cannot be exercised through
    them."""
    from jailbee import egress_pool
    from jailbee.global_config import DockerRegistryMirror, GlobalConfig
    from tests.conftest import make_cfg

    cfg = make_cfg(tmp_path / "repo")  # no docker, no extra_registries, no ecr
    gcfg = GlobalConfig(
        docker_registry_mirror=DockerRegistryMirror(data_dir=tmp_path / "registry"),
    )
    compute = mocker.patch("jailbee.docker_daemon.compute_mirror_endpoint")

    assert egress_pool._compute_mirror_endpoint(cfg, incus, gcfg) is None
    compute.assert_not_called()


def test_refresh_all_continues_when_one_repo_refresh_raises(
    db_session: Session,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    """One repo's failure must not skip every later repo — nor the trailing
    session.commit() — and must not vanish from the results either: `jailbee
    net refresh` (the systemd unit's ExecStart) derives its exit code from
    these keys, so a dropped one exits 0 on a broken cycle."""
    from jailbee import egress_pool

    for name in ("a", "b"):
        repo = tmp_path / name
        (repo / ".jailbee").mkdir(parents=True)
        (repo / ".jailbee" / "config.yaml").write_text("# placeholder")
        db_session.add(
            RegisteredRepo(
                container_prefix=name.upper(),
                repo_root=str(repo),
                registered_at=frozen_now,
            )
        )
    db_session.commit()

    def fake_load(repo_root: Path) -> Any:
        m = mocker.Mock()
        m.container_prefix = repo_root.name.upper()
        m.repo_root = repo_root
        m.effective_egress_allow.return_value = []
        return m

    mocker.patch("jailbee.egress_pool.load_repo_config", side_effect=fake_load)

    def refresh(cfg_arg: Any, *a: Any, **kw: Any) -> Any:
        if cfg_arg.container_prefix == "A":
            raise ValueError("boom")
        return egress_pool.RefreshResult(container_prefix="B", status="ok")

    mocker.patch.object(egress_pool, "_refresh_pool_locked", side_effect=refresh)

    results = egress_pool.refresh_all(db_session, gcfg, incus, now=frozen_now)

    assert set(results.keys()) == {"A", "B"}
    assert results["A"].status == "error"
    assert results["A"].error is not None and "boom" in results["A"].error
    assert results["B"].status == "ok"
    # Each repo commits its timestamp while still holding its prefix lock.
    with Session(db_session.get_bind()) as current:
        row = current.get(RegisteredRepo, "B")
        assert row is not None and row.last_refresh_at == frozen_now


# ---- Repo overrides in the ACL, container extras, and pool pruning ----


def test_refresh_pool_includes_the_config_repo_entries_and_legacy_db_rows(
    db_session: Session, make_cfg: Any, tmp_path: Path, mocker: MockerFixture, frozen_now: datetime
) -> None:
    """The repo-scope source is the config (host-local layer included); unmigrated
    state.sqlite override rows stay applied until `jailbee config migrate` moves
    them (the table goes in 2.1)."""
    from jailbee.egress_pool import _refresh_pool_locked as refresh_pool
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path / "myrepo", egress_allow=["github.com", "nexus.corp"])
    from jailbee.db.models import EgressOverride

    db_session.add(
        EgressOverride(
            container_prefix=cfg.container_prefix,
            entry="legacy.corp",
            added_at=frozen_now,
        )
    )
    db_session.commit()
    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        return_value=(
            {
                "github.com": ["1.1.1.1"],
                "nexus.corp": ["10.0.5.7"],
                "legacy.corp": ["10.0.5.8"],
            },
            {},
        ),
    )
    incus = mocker.MagicMock()
    incus.list_containers.return_value = []
    mocker.patch("jailbee.egress_pool._compute_mirror_endpoint", return_value=None)

    refresh_pool(cfg, GlobalConfig(), incus, db_session, now=frozen_now)

    acl_yaml = incus.network_acl_set_yaml.call_args_list[0][0][1]
    assert "nexus.corp" in acl_yaml
    assert "legacy.corp" in acl_yaml


def test_refresh_all_keeps_a_legacy_row_host_in_the_acl(
    db_session: Session, make_cfg: Any, tmp_path: Path, mocker: MockerFixture, frozen_now: datetime
) -> None:
    """The timer path (`jb net refresh`) has no CLI load guard: a legacy row's
    host must survive a tick, or upgrading silently drops it."""
    from jailbee import egress_pool
    from jailbee.db.models import EgressOverride
    from jailbee.global_config import GlobalConfig

    repo = tmp_path / "myrepo"
    (repo / ".jailbee").mkdir(parents=True)
    (repo / ".jailbee" / "config.yaml").write_text("# placeholder")
    cfg = make_cfg(repo, egress_allow=["github.com"])
    db_session.add(
        RegisteredRepo(
            container_prefix=cfg.container_prefix, repo_root=str(repo), registered_at=frozen_now
        )
    )
    db_session.add(
        EgressOverride(
            container_prefix=cfg.container_prefix, entry="legacy.corp", added_at=frozen_now
        )
    )
    db_session.commit()
    mocker.patch("jailbee.egress_pool.load_repo_config", return_value=cfg)
    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        return_value=({"github.com": ["1.1.1.1"], "legacy.corp": ["10.0.5.8"]}, {}),
    )
    mocker.patch("jailbee.egress_pool._compute_mirror_endpoint", return_value=None)
    incus = mocker.MagicMock()
    incus.list_containers.return_value = []
    incus.config_get.return_value = None
    incus.instance_snapshot.side_effect = contextlib.nullcontext

    results = egress_pool.refresh_all(db_session, GlobalConfig(), incus, now=frozen_now)

    assert results[cfg.container_prefix].status in ("ok", "partial")
    acl_yaml = incus.network_acl_set_yaml.call_args_list[0][0][1]
    assert "legacy.corp" in acl_yaml


def test_container_pool_key_is_disjoint_from_repo_prefixes() -> None:
    from jailbee.egress_pool import container_pool_key

    assert container_pool_key("myrepo-feat") == "ct:myrepo-feat"


def test_refresh_pool_writes_a_container_extra_acl(
    db_session: Session, make_cfg: Any, tmp_path: Path, mocker: MockerFixture, frozen_now: datetime
) -> None:
    from jailbee.egress_pool import _refresh_pool_locked as refresh_pool
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path / "myrepo", egress_allow=["github.com"])
    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        side_effect=[
            ({"github.com": ["1.1.1.1"]}, {}),
            ({"nexus.corp": ["10.0.5.7"]}, {}),
        ],
    )
    mocker.patch("jailbee.egress_pool._compute_mirror_endpoint", return_value=None)
    mocker.patch("jailbee.egress_scope.container_extras", return_value=["nexus.corp"])
    incus = mocker.MagicMock()

    # A real ContainerInfo, not a Mock: `Mock(name=...)` sets the mock's repr
    # rather than the attribute, which silently gives every container the name
    # "mock.name" and makes this test pass for the wrong reason.
    from jailbee.lifecycle import ContainerInfo

    mocker.patch(
        "jailbee.egress_pool._list_containers",
        return_value=[
            ContainerInfo(
                name="myrepo-feat",
                state="Stopped",
                network="strict",
                ip=None,
                memory_limit=None,
            )
        ],
    )

    refresh_pool(cfg, GlobalConfig(), incus, db_session, now=frozen_now)

    written = [c[0][0] for c in incus.network_acl_set_yaml.call_args_list]
    assert "myrepo-feat-extra" in written


def test_refresh_pool_syncs_the_bridge_extras_union_after_rewriting_extras(
    db_session: Session, make_cfg: Any, tmp_path: Path, mocker: MockerFixture, frozen_now: datetime
) -> None:
    """The timer rewrites a container's extra ACL whenever a GSLB host
    rotates to a new IP. That new IP has to reach `incusbr0`'s chain too, or
    the grant goes silently dead until the next `jailbee apply` — the same
    failure the union ACL exists to prevent, just delayed."""
    from jailbee.egress_pool import _refresh_pool_locked as refresh_pool
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path / "myrepo", egress_allow=["github.com"])
    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        side_effect=[
            ({"github.com": ["1.1.1.1"]}, {}),
            ({"nexus.corp": ["10.0.5.7"]}, {}),
        ],
    )
    mocker.patch("jailbee.egress_pool._compute_mirror_endpoint", return_value=None)
    mocker.patch("jailbee.egress_scope.container_extras", return_value=["nexus.corp"])
    sync = mocker.patch("jailbee.egress_scope.sync_bridge_extras")
    incus = mocker.MagicMock()
    mocker.patch(
        "jailbee.egress_pool._list_containers",
        return_value=[
            ContainerInfo(
                name="myrepo-feat",
                state="Stopped",
                network="strict",
                ip=None,
                memory_limit=None,
            )
        ],
    )

    refresh_pool(cfg, GlobalConfig(), incus, db_session, now=frozen_now)

    sync.assert_called_once_with(cfg, incus)


def test_refresh_pool_skips_extra_acl_churn_for_a_loose_container(
    db_session: Session, make_cfg: Any, tmp_path: Path, mocker: MockerFixture, frozen_now: datetime
) -> None:
    """M2: `apply_container_acl(mode="loose")` deletes a container's extra
    ACL on the mode switch. Without a mode filter here, this loop would
    recreate it every 60s tick right after — permanent, pointless churn the
    orphan sweep never reclaims because the ACL keeps coming back."""
    from jailbee.egress_pool import _refresh_pool_locked as refresh_pool
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path / "myrepo", egress_allow=["github.com"])
    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        return_value=({"github.com": ["1.1.1.1"]}, {}),
    )
    mocker.patch("jailbee.egress_pool._compute_mirror_endpoint", return_value=None)
    container_extras = mocker.patch(
        "jailbee.egress_scope.container_extras", return_value=["nexus.corp"]
    )
    incus = mocker.MagicMock()
    mocker.patch(
        "jailbee.egress_pool._list_containers",
        return_value=[
            ContainerInfo(
                name="myrepo-feat",
                state="Running",
                network="loose",
                ip="10.0.0.5",
                memory_limit=None,
            )
        ],
    )

    refresh_pool(cfg, GlobalConfig(), incus, db_session, now=frozen_now)

    written = [c[0][0] for c in incus.network_acl_set_yaml.call_args_list]
    assert "myrepo-feat-extra" not in written
    container_extras.assert_not_called()


def test_prune_container_pools_drops_rows_for_a_vanished_container(
    db_session: Session, make_cfg: Any, tmp_path: Path, mocker: MockerFixture, frozen_now: datetime
) -> None:
    """Also seeds a repo-scope (non-`ct:`) row and asserts it survives.

    Without this, deleting the `.where(...)` filter entirely inside
    `_prune_container_pools` still passes — that mutation deletes the repo's
    own pool rows too, which would silently empty the next allowlist ACL
    write. `container_prefix` values are provably disjoint from the `ct:`
    namespace: `config.py` enforces `^[a-z0-9][a-z0-9-]*$`, which can never
    contain `:`.
    """
    from sqlmodel import select

    from jailbee.db.models import PoolIP
    from jailbee.egress_pool import _prune_container_pools, merge_resolved_ips

    cfg = make_cfg(tmp_path / "myrepo")
    merge_resolved_ips(db_session, "ct:myrepo-gone", {"nexus.corp": ["10.0.5.7"]}, now=frozen_now)
    merge_resolved_ips(db_session, "ct:myrepo-live", {"nexus.corp": ["10.0.5.8"]}, now=frozen_now)
    merge_resolved_ips(
        db_session, cfg.container_prefix, {"github.com": ["1.1.1.1"]}, now=frozen_now
    )
    db_session.commit()

    incus = mocker.MagicMock()
    incus.list_containers.return_value = [
        {"name": "myrepo-live", "status": "Running", "profiles": [], "config": {}, "devices": {}}
    ]

    dropped = _prune_container_pools(incus, db_session)

    assert dropped == ["ct:myrepo-gone"]
    keys = {row.container_prefix for row in db_session.exec(select(PoolIP)).all()}
    assert keys == {"ct:myrepo-live", cfg.container_prefix}


def test_a_failing_container_refresh_does_not_abort_the_repo_cycle(
    db_session: Session, make_cfg: Any, tmp_path: Path, mocker: MockerFixture, frozen_now: datetime
) -> None:
    from jailbee.egress_pool import _refresh_pool_locked as refresh_pool
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path / "myrepo", egress_allow=["github.com"])
    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        return_value=({"github.com": ["1.1.1.1"]}, {}),
    )
    mocker.patch("jailbee.egress_pool._compute_mirror_endpoint", return_value=None)
    mocker.patch(
        "jailbee.egress_pool._refresh_container_extras",
        side_effect=RuntimeError("boom"),
    )
    incus = mocker.MagicMock()
    incus.list_containers.return_value = []

    result = refresh_pool(cfg, GlobalConfig(), incus, db_session, now=frozen_now)

    assert result.status == "ok"


def test_refresh_pool_runs_phase_b_for_a_literals_only_repo_allowlist(
    db_session: Session, make_cfg: Any, tmp_path: Path, mocker: MockerFixture, frozen_now: datetime
) -> None:
    """A repo whose `egress_allow` is IP/CIDR literals only has no hostnames
    to resolve at all, so `resolved` is legitimately `{}` — not a DNS
    failure. Before this fix, `refresh_pool` returned early on `not
    resolved` and phase B (container extras + prune) never ran for such a
    repo, silently and permanently."""
    from jailbee.egress_pool import _refresh_pool_locked as refresh_pool
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo
    from jailbee.network import acl_name

    cfg = make_cfg(tmp_path / "myrepo", egress_allow=["10.0.0.0/8"])
    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        side_effect=[
            ({}, {}),  # phase A: no hostnames in a literals-only allowlist
            ({"nexus.corp": ["10.0.5.7"]}, {}),  # phase B: the container's extra
        ],
    )
    mocker.patch("jailbee.egress_pool._compute_mirror_endpoint", return_value=None)
    mocker.patch("jailbee.egress_scope.container_extras", return_value=["nexus.corp"])
    incus = mocker.MagicMock()
    mocker.patch(
        "jailbee.egress_pool._list_containers",
        return_value=[
            ContainerInfo(
                name="myrepo-feat",
                state="Stopped",
                network="strict",
                ip=None,
                memory_limit=None,
            )
        ],
    )

    result = refresh_pool(cfg, GlobalConfig(), incus, db_session, now=frozen_now)

    assert result.status == "ok"
    written = [c[0][0] for c in incus.network_acl_set_yaml.call_args_list]
    assert "myrepo-feat-extra" in written
    # No repo-scope ACL write: `resolved` was empty for the repo's own scope.
    assert acl_name(cfg) not in written


def test_refresh_pool_leaves_a_container_extra_acl_alone_when_all_its_hosts_fail(
    db_session: Session, make_cfg: Any, tmp_path: Path, mocker: MockerFixture, frozen_now: datetime
) -> None:
    """Deleting phase B's `if not entries: continue` guard would push an
    empty extra ACL on any DNS blip, severing the container's own egress —
    the exact failure the guard exists to prevent. With no prior pool rows
    for this container and every hostname failing to resolve this cycle,
    the extra ACL must not be touched at all."""
    from jailbee.egress_pool import _refresh_pool_locked as refresh_pool
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path / "myrepo", egress_allow=["github.com"])
    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        side_effect=[
            ({"github.com": ["1.1.1.1"]}, {}),  # phase A: repo resolves fine
            ({}, {"nexus.corp": "getaddrinfo: -3"}),  # phase B: container's host fails
        ],
    )
    mocker.patch("jailbee.egress_pool._compute_mirror_endpoint", return_value=None)
    mocker.patch("jailbee.egress_scope.container_extras", return_value=["nexus.corp"])
    incus = mocker.MagicMock()
    mocker.patch(
        "jailbee.egress_pool._list_containers",
        return_value=[
            ContainerInfo(
                name="myrepo-feat",
                state="Stopped",
                network="strict",
                ip=None,
                memory_limit=None,
            )
        ],
    )

    refresh_pool(cfg, GlobalConfig(), incus, db_session, now=frozen_now)

    written = [c[0][0] for c in incus.network_acl_set_yaml.call_args_list]
    assert "myrepo-feat-extra" not in written
    incus.network_acl_create.assert_not_called()


def test_refresh_pool_one_container_extras_failure_does_not_block_the_next(
    db_session: Session, make_cfg: Any, tmp_path: Path, mocker: MockerFixture, frozen_now: datetime
) -> None:
    """Deleting the per-container `try/except` inside `_refresh_container_extras`
    breaks no existing test, because the outer guard in `refresh_pool` only
    catches a failure that escapes the whole phase. Two containers here: the
    first's own extras lookup raises, and the second's extra ACL must still
    be written."""
    from jailbee.egress_pool import _refresh_pool_locked as refresh_pool
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path / "myrepo", egress_allow=["github.com"])
    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        side_effect=[
            ({"github.com": ["1.1.1.1"]}, {}),  # phase A
            ({"nexus.corp": ["10.0.5.7"]}, {}),  # phase B, container "myrepo-b"
        ],
    )
    mocker.patch("jailbee.egress_pool._compute_mirror_endpoint", return_value=None)
    mocker.patch(
        "jailbee.egress_scope.container_extras",
        side_effect=[RuntimeError("boom"), ["nexus.corp"]],
    )
    incus = mocker.MagicMock()
    mocker.patch(
        "jailbee.egress_pool._list_containers",
        return_value=[
            ContainerInfo(
                name="myrepo-a", state="Stopped", network="strict", ip=None, memory_limit=None
            ),
            ContainerInfo(
                name="myrepo-b", state="Stopped", network="strict", ip=None, memory_limit=None
            ),
        ],
    )

    result = refresh_pool(cfg, GlobalConfig(), incus, db_session, now=frozen_now)

    assert result.status == "ok"
    written = [c[0][0] for c in incus.network_acl_set_yaml.call_args_list]
    assert "myrepo-a-extra" not in written
    assert "myrepo-b-extra" in written


def test_refresh_pool_pins_container_extras_on_first_tick(
    db_session: Session, make_cfg: Any, tmp_path: Path, mocker: MockerFixture, frozen_now: datetime
) -> None:
    """I5: a container's own extras must reach `/etc/hosts` on the SAME
    refresh cycle they are first resolved, not the one after.

    Before this fix, `_update_container_hosts` ran BEFORE
    `_refresh_container_extras` and built its `ct_entries` from the `ct:`
    pool key phase B had not populated yet. So the cycle where a fresh
    `jailbee net egress add` host is first resolved would still pin
    `/etc/hosts` without it — dropping (or, on a real host, overwriting the
    CLI's own correct immediate pin with) the wrong content for one extra
    cycle. With no pre-existing `ct:` pool row here, the entry can only
    appear in this call's `apply_hosts` if phase B ran first.
    """
    from jailbee.egress_pool import _refresh_pool_locked as refresh_pool
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path / "myrepo", egress_allow=["github.com"])
    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        side_effect=[
            ({"github.com": ["1.1.1.1"]}, {}),  # phase A: repo
            ({"nexus.corp": ["10.0.5.7"]}, {}),  # phase B: the container's fresh extra
        ],
    )
    mocker.patch("jailbee.egress_pool._compute_mirror_endpoint", return_value=None)
    mocker.patch("jailbee.egress_scope.container_extras", return_value=["nexus.corp"])
    incus = mocker.MagicMock()
    # `_prune_container_pools` runs (unmocked) as part of the same phase-B
    # try block and would otherwise delete the freshly-written `ct:` row
    # right back out again: a bare `MagicMock()` iterates as empty, so
    # `live` would be empty and every `ct:` row looks orphaned.
    incus.list_containers.return_value = [
        {"name": "myrepo-feat", "status": "Running", "profiles": [], "config": {}, "devices": {}}
    ]
    mocker.patch(
        "jailbee.egress_pool._list_containers",
        return_value=[
            ContainerInfo(
                name="myrepo-feat",
                state="Running",
                network="strict",
                ip="10.0.0.5",
                memory_limit=None,
            )
        ],
    )
    apply_hosts_mock = mocker.patch("jailbee.hosts.apply_hosts")

    refresh_pool(cfg, GlobalConfig(), incus, db_session, now=frozen_now)

    apply_hosts_mock.assert_called_once()
    entries = apply_hosts_mock.call_args.kwargs["entries"]
    assert {e.description for e in entries} == {"github.com", "nexus.corp"}
    nexus_entry = next(e for e in entries if e.description == "nexus.corp")
    assert nexus_entry.destinations == ["10.0.5.7"]


# ---------------------------------------------------------------------------
# The repo ACL is created when it is missing
# ---------------------------------------------------------------------------


def test_refresh_pool_creates_the_repo_acl_when_absent(
    db_session: Session,
    make_cfg: Any,
    tmp_path: Path,
    mocker: MockerFixture,
    frozen_now: datetime,
) -> None:
    """`incus network acl edit` fails with "Network ACL not found" against an
    ACL nobody created, and the refresh timer runs with no `jailbee apply` in
    front of it to create one. Repair it here, exactly as
    `_refresh_container_extras` already does for a container's own extra ACL.
    """
    from jailbee.egress_pool import _refresh_pool_locked as refresh_pool
    from jailbee.global_config import GlobalConfig
    from jailbee.network import acl_name

    cfg = make_cfg(tmp_path / "myrepo", egress_allow=["github.com"])
    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        return_value=({"github.com": ["1.1.1.1"]}, {}),
    )
    mocker.patch("jailbee.egress_pool._compute_mirror_endpoint", return_value=None)
    mocker.patch("jailbee.egress_pool._update_container_hosts")
    mocker.patch("jailbee.egress_pool._list_containers", return_value=[])
    incus = mocker.MagicMock()
    incus.network_acl_exists.return_value = False
    incus.list_containers.return_value = []

    result = refresh_pool(cfg, GlobalConfig(), incus, db_session, now=frozen_now)

    assert result.status == "ok"
    incus.network_acl_create.assert_called_once_with(acl_name(cfg))
    assert [c[0][0] for c in incus.network_acl_set_yaml.call_args_list] == [acl_name(cfg)]


def test_refresh_pool_does_not_recreate_an_existing_repo_acl(
    db_session: Session,
    make_cfg: Any,
    tmp_path: Path,
    mocker: MockerFixture,
    frozen_now: datetime,
) -> None:
    """The mirror image: `incus network acl create` on a name that already
    exists fails, so the normal per-tick path must not attempt it."""
    from jailbee.egress_pool import _refresh_pool_locked as refresh_pool
    from jailbee.global_config import GlobalConfig
    from jailbee.network import acl_name

    cfg = make_cfg(tmp_path / "myrepo", egress_allow=["github.com"])
    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        return_value=({"github.com": ["1.1.1.1"]}, {}),
    )
    mocker.patch("jailbee.egress_pool._compute_mirror_endpoint", return_value=None)
    mocker.patch("jailbee.egress_pool._update_container_hosts")
    mocker.patch("jailbee.egress_pool._list_containers", return_value=[])
    incus = mocker.MagicMock()
    incus.network_acl_exists.return_value = True
    incus.list_containers.return_value = []

    refresh_pool(cfg, GlobalConfig(), incus, db_session, now=frozen_now)

    incus.network_acl_create.assert_not_called()
    assert [c[0][0] for c in incus.network_acl_set_yaml.call_args_list] == [acl_name(cfg)]


def test_refresh_pool_reconciles_shared_acl_on_both_bridges_after_db_default_loss(
    db_session: Session,
    make_cfg: Any,
    tmp_path: Path,
    mocker: MockerFixture,
    frozen_now: datetime,
) -> None:
    """Instance markers retain work ACLs without a DB default; legacy stopped
    loose instances keep their existing incusbr0 ACL attachment too."""
    from jailbee.egress import EgressEntry
    from jailbee.egress_pool import _refresh_pool_locked as refresh_pool
    from jailbee.egress_scope import extra_acl_name
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo
    from jailbee.network import acl_name, extra_acl_yaml

    cfg = make_cfg(tmp_path / "myrepo", egress_allow=["github.com"])
    work_name = f"{cfg.container_prefix}-work-strict"
    old_name = f"{cfg.container_prefix}-old-loose-stopped"
    work_raw = {
        "name": work_name,
        "profiles": [f"{cfg.container_prefix}-net-work-strict"],
        "devices": {
            "eth0": {
                "type": "nic",
                "network": "jailbee-work",
                "ipv4.address": "10.42.0.2",
                "security.ipv4_filtering": "true",
            }
        },
    }
    old_raw = {
        "name": old_name,
        "profiles": [f"{cfg.container_prefix}-net-loose"],
        "devices": {"eth0": {"network": "jailbee-loose"}},
    }
    incus = mocker.MagicMock()
    incus.list_containers.return_value = [work_raw, old_raw]
    legacy_acls = f"{acl_name(cfg)},other-repo-allowlist"
    work_acls = "jailbee-work-baseline"
    incus.network_get.side_effect = lambda network, key: (
        legacy_acls if network == "incusbr0" else work_acls
    )
    work_extra_acl = extra_acl_name(work_name)
    incus.network_acl_exists.side_effect = lambda name: name in {acl_name(cfg), work_extra_acl}
    incus.network_acl_show.side_effect = lambda name: extra_acl_yaml(
        name,
        [EgressEntry(destinations=["10.0.5.7"], port=443, description="nexus.corp:443")],
    )
    incus.config_get.side_effect = lambda name, key: (
        '["nexus.corp:443"]' if name == work_name else None
    )
    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        side_effect=[
            ({"github.com": ["1.1.1.1"]}, {}),
            ({"nexus.corp": ["10.0.5.7"]}, {}),
        ],
    )
    mocker.patch("jailbee.egress_pool._compute_mirror_endpoint", return_value=None)
    mocker.patch("jailbee.egress_pool._update_container_hosts")
    mocker.patch(
        "jailbee.egress_pool._list_containers",
        return_value=[
            ContainerInfo(
                name=work_name,
                state="Stopped",
                network="strict",
                ip=None,
                memory_limit=None,
            ),
            ContainerInfo(
                name=old_name,
                state="Stopped",
                network="loose",
                ip=None,
                memory_limit=None,
            ),
        ],
    )

    result = refresh_pool(cfg, GlobalConfig(), incus, db_session, now=frozen_now)

    assert result.status == "ok"
    assert db_session.get(HostNetworkDefault, 1) is None
    work_membership_writes = [
        call.args[2].split(",")
        for call in incus.network_set.call_args_list
        if call.args[:2] == ("jailbee-work", "security.acls")
    ]
    assert any(
        "jailbee-work-baseline" in names and acl_name(cfg) in names
        for names in work_membership_writes
    )
    assert not any(
        call.args[:2] == ("incusbr0", "security.acls") and acl_name(cfg) not in call.args[2]
        for call in incus.network_set.call_args_list
    )
    assert any(call.args[0] == acl_name(cfg) for call in incus.network_acl_set_yaml.call_args_list)
    assert any(call.args[0] == work_extra_acl for call in incus.network_acl_set_yaml.call_args_list)
    assert incus.config_device_set.call_args.args == (
        work_name,
        "eth0",
        {
            **work_raw["devices"]["eth0"],
            "security.acls": f"{acl_name(cfg)},{work_extra_acl},jailbee-services",
        },
    )


def test_refresh_pool_keeps_wildcards_out_of_the_resolver(
    db_session: Session,
    cfg: Any,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    mocker: MockerFixture,
) -> None:
    from jailbee import egress_pool

    cfg.effective_egress_allow.return_value = ["*.vendor.com", "github.com:443"]
    rws = mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        return_value=({"github.com": ["1.1.1.1"]}, {}),
    )
    mocker.patch.object(egress_pool, "_write_acl", autospec=True)
    mocker.patch.object(egress_pool, "_update_container_hosts", autospec=True)
    mocker.patch.object(egress_pool, "_compute_mirror_endpoint", return_value=None)

    result = egress_pool._refresh_pool_locked(cfg, gcfg, incus, db_session, now=frozen_now)

    assert result.status == "ok"
    assert rws.call_args_list[0].args == (["github.com"],)


def test_refresh_container_extras_keeps_wildcards_out_of_dns_and_acl(
    db_session: Session, make_cfg: Any, tmp_path: Path, mocker: MockerFixture, frozen_now: datetime
) -> None:
    from jailbee.egress_pool import _refresh_container_extras
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path / "myrepo", egress_allow=[])
    rws = mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        return_value=({"b.com": ["2.2.2.2"]}, {}),
    )
    mocker.patch("jailbee.egress_scope.container_extras", return_value=["*.foo.com", "b.com"])
    mocker.patch("jailbee.egress_scope.sync_bridge_extras")
    mocker.patch(
        "jailbee.egress_pool._list_containers",
        return_value=[
            ContainerInfo(
                name="myrepo-feat", state="Running", network="strict", ip=None, memory_limit=None
            )
        ],
    )
    acl = mocker.patch("jailbee.egress_pool._apply_acl_with_nft_quirk")
    incus = mocker.MagicMock()
    incus.list_containers.return_value = []

    _refresh_container_extras(
        cfg, incus, db_session, now=frozen_now, ttl=timedelta(hours=1), max_per_host=8
    )

    rws.assert_called_once_with(["b.com"])
    yaml_text = acl.call_args.args[2]
    assert "*" not in yaml_text
    assert "2.2.2.2" in yaml_text


def test_entries_from_pool_drops_wildcards(db_session: Session) -> None:
    from jailbee.egress_pool import _entries_from_pool

    entries = _entries_from_pool(db_session, "X", ["*.vendor.com", "10.0.0.0/8"])

    assert [e.description for e in entries] == ["10.0.0.0/8"]


# ---- egress proxy wiring ----------------------------------------------------


def _quiet_refresh(mocker: MockerFixture) -> None:
    from jailbee import egress_pool

    mocker.patch.object(egress_pool, "_write_acl", autospec=True)
    mocker.patch.object(egress_pool, "_update_container_hosts", autospec=True)
    mocker.patch.object(egress_pool, "_compute_mirror_endpoint", return_value=None)


def test_refresh_pool_syncs_the_proxy_rules_once_and_never_starts_the_proxy(
    db_session: Session,
    cfg: Any,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    mocker: MockerFixture,
) -> None:
    from jailbee import egress_pool, egress_proxy

    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        return_value=({"github.com": ["1.1.1.1"]}, {}),
    )
    _quiet_refresh(mocker)
    sync = mocker.patch.object(egress_proxy, "sync_repo_rules")
    up = mocker.patch.object(egress_proxy, "proxy_up")

    egress_pool._refresh_pool_locked(cfg, gcfg, incus, db_session, now=frozen_now)

    sync.assert_called_once_with(cfg, incus, db_session)
    up.assert_not_called()


def test_refresh_pool_syncs_the_proxy_rules_for_a_wildcard_only_repo(
    db_session: Session,
    cfg: Any,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    mocker: MockerFixture,
) -> None:
    """Nothing resolves, so the `if resolved:` block is skipped; the sync is not."""
    from jailbee import egress_pool, egress_proxy

    cfg.effective_egress_allow.return_value = ["*.example.com"]
    mocker.patch("jailbee.egress_pool.resolve_with_status", return_value=({}, {}))
    _quiet_refresh(mocker)
    sync = mocker.patch.object(egress_proxy, "sync_repo_rules")

    egress_pool._refresh_pool_locked(cfg, gcfg, incus, db_session, now=frozen_now)

    sync.assert_called_once()


def test_refresh_pool_status_survives_a_proxy_rule_sync_failure(
    db_session: Session,
    cfg: Any,
    gcfg: Any,
    incus: Any,
    frozen_now: datetime,
    mocker: MockerFixture,
) -> None:
    from jailbee import egress_pool, egress_proxy

    mocker.patch(
        "jailbee.egress_pool.resolve_with_status",
        return_value=({"github.com": ["1.1.1.1"]}, {}),
    )
    write_acl = mocker.patch.object(egress_pool, "_write_acl", autospec=True)
    mocker.patch.object(egress_pool, "_update_container_hosts", autospec=True)
    mocker.patch.object(egress_pool, "_compute_mirror_endpoint", return_value=None)
    mocker.patch.object(egress_proxy, "sync_repo_rules", side_effect=RuntimeError("boom"))

    result = egress_pool._refresh_pool_locked(cfg, gcfg, incus, db_session, now=frozen_now)

    assert result.status == "ok"
    write_acl.assert_called_once()


def test_refresh_all_drops_the_proxy_fragment_of_a_pruned_repo(
    db_session: Session, tmp_path: Path, mocker: MockerFixture
) -> None:
    from datetime import UTC, datetime

    from jailbee import egress_proxy
    from jailbee.egress_pool import refresh_all
    from jailbee.global_config import GlobalConfig

    db_session.add(
        RegisteredRepo(
            container_prefix="ghost",
            repo_root=str(tmp_path / "gone"),
            registered_at=datetime.now(UTC),
        )
    )
    db_session.commit()
    drop = mocker.patch.object(egress_proxy, "drop_fragment")
    incus = mocker.MagicMock()

    refresh_all(db_session, GlobalConfig(), incus, now=datetime.now(UTC))

    drop.assert_called_once_with(incus, "ghost")


def test_refresh_all_survives_a_failing_fragment_drop(
    db_session: Session, tmp_path: Path, mocker: MockerFixture
) -> None:
    from datetime import UTC, datetime

    from jailbee import egress_proxy
    from jailbee.egress_pool import refresh_all
    from jailbee.global_config import GlobalConfig

    for prefix in ("ghost-a", "ghost-b"):
        db_session.add(
            RegisteredRepo(
                container_prefix=prefix,
                repo_root=str(tmp_path / prefix),
                registered_at=datetime.now(UTC),
            )
        )
    db_session.commit()
    drop = mocker.patch.object(egress_proxy, "drop_fragment", side_effect=RuntimeError("x"))

    refresh_all(db_session, GlobalConfig(), mocker.MagicMock(), now=datetime.now(UTC))

    assert drop.call_count == 2
    assert db_session.exec(select(RegisteredRepo)).all() == []


def test_refresh_all_runs_each_repo_inside_one_instance_snapshot(
    db_session: Session,
    gcfg: Any,
    frozen_now: datetime,
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    """Issue #106: every step of one repo's refresh shares a single listing."""
    from jailbee import egress_pool
    from jailbee.incus import Incus

    for name in ("a", "b"):
        (tmp_path / name / ".jailbee").mkdir(parents=True)
        (tmp_path / name / ".jailbee" / "config.yaml").write_text("# placeholder")
        db_session.add(
            RegisteredRepo(
                container_prefix=name.upper(),
                repo_root=str(tmp_path / name),
                registered_at=frozen_now,
            )
        )
    db_session.commit()

    def fake_load(repo_root: Path) -> Any:
        m = mocker.Mock()
        m.container_prefix = repo_root.name.upper()
        return m

    mocker.patch("jailbee.egress_pool.load_repo_config", side_effect=fake_load)
    real = Incus()
    listings: list[int] = []
    mocker.patch.object(
        real, "_run", side_effect=lambda args, **_: listings.append(1) or _completed("[]")
    )

    def many_listings(*_a: Any, **_k: Any) -> Any:
        for _ in range(5):
            real.list_containers()
        return egress_pool.RefreshResult(container_prefix="x", status="ok")

    mocker.patch.object(egress_pool, "_refresh_pool_locked", side_effect=many_listings)
    mocker.patch.object(egress_pool, "check_and_revert_loose", side_effect=many_listings)
    mocker.patch.object(egress_pool, "check_and_revert_mounts", side_effect=many_listings)
    mocker.patch.object(egress_pool, "check_and_revert_egress", side_effect=many_listings)
    mocker.patch.object(egress_pool, "_compute_mirror_endpoint", return_value=None)

    egress_pool.refresh_all(db_session, gcfg, real, now=frozen_now)

    assert len(listings) == 2  # one per repo, not one per step
    assert real._instance_snapshot is None


def _completed(stdout: str) -> Any:
    import subprocess

    return subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")
