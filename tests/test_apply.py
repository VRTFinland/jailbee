"""Tests for `gie apply` orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from pytest_mock import MockerFixture

from jailbee.incus import Incus, IncusError


@pytest.fixture(autouse=True)
def _host_autostart_defaults(mocker: MockerFixture) -> None:
    """Unrelated apply tests do not read branch files from mocked containers."""
    mocker.patch(
        "jailbee.branch_config.effective_autostart_config",
        side_effect=lambda cfg, incus, container: cfg,
    )
    mocker.patch("jailbee.autostart_profiles.resolve_profile", return_value=None)


@pytest.fixture(autouse=True)
def _no_mirror_lookup(mocker: MockerFixture) -> Any:
    """Default: mirror disabled. Override per-test by re-patching.

    Returns the `_mirror_endpoint_or_warn` patch object so a test that needs
    the real implementation to run can undo just this one patch via
    ``mocker.stop(...)`` — not ``mocker.stopall()``, which would also tear
    down every other autouse patch made through this test's `mocker`
    instance (e.g. conftest's runtime-mounts and kitty-autodetect fixtures).
    """
    endpoint_patch = mocker.patch(
        "jailbee.apply._mirror_endpoint_or_warn",
        return_value=None,
    )
    mocker.patch(
        "jailbee.apply._read_mirror_ca_or_warn",
        return_value=None,
    )
    return endpoint_patch


@pytest.fixture(autouse=True)
def _no_egress_refresh(mocker: MockerFixture, db_engine: Any) -> Any:
    """Default: refresh_pool is a no-op success. Override per-test by re-patching.

    Returns the mock so tests that need to alter the RefreshResult can
    update its `return_value`, e.g. to simulate dns_error or partial.
    """
    from jailbee.egress_pool import RefreshResult

    mocker.patch("jailbee.apply.get_engine", return_value=db_engine)
    mocker.patch("jailbee.apply.register_repo")
    return mocker.patch(
        "jailbee.apply.refresh_pool",
        return_value=RefreshResult(container_prefix="X", status="ok"),
    )


@pytest.fixture(autouse=True)
def _no_container_acl_apply(mocker: MockerFixture) -> Any:
    """Default: per-container ACL re-materialisation is a no-op.

    `run_apply`'s per-container loop now calls
    `egress_scope.apply_container_acl`, which reads the container's
    `user.jailbee.egress_extra` label via `incus.config_get` — a call most
    `run_apply` tests here don't configure. Behaviour of
    `apply_container_acl` itself is covered by `tests/test_egress_scope.py`;
    the sweep it feeds is covered separately below (`_sweep_orphan_extra_acls`
    tests), which call it directly rather than through `run_apply`.
    """
    return mocker.patch("jailbee.egress_scope.apply_container_acl")


@pytest.fixture(autouse=True)
def _no_wildcard_entries(mocker: MockerFixture) -> None:
    """Default: no wildcard egress entries anywhere, so the proxy is not wanted.

    `run_apply` reads the repo's effective allowlist and each container's
    extras label to decide whether to start the proxy; most tests here don't
    configure either. The gating itself is tested at the end of the file.
    """
    mocker.patch("jailbee.egress_scope.effective_repo_entries", return_value=[])
    mocker.patch("jailbee.egress_scope.container_extras", return_value=[])


@pytest.fixture(autouse=True)
def _no_bridge_extras_sync(mocker: MockerFixture) -> Any:
    """Default: the repo's bridge-level union ACL sync is a no-op.

    `run_apply` syncs `<prefix>-container-extras` once after the container
    loop. The real implementation reads every container's extra ACL back out
    of Incus, which most `run_apply` tests here don't configure; its
    behaviour is covered in `tests/test_egress_scope.py`. The call site is
    asserted in `test_run_apply_syncs_the_bridge_extras_union_once`.
    """
    return mocker.patch("jailbee.egress_scope.sync_bridge_extras")


def test_profile_differs_returns_false_for_equivalent_yaml() -> None:
    from jailbee.apply import _profile_differs

    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.profile_show.return_value = (
        "name: foo\nconfig:\n  k: v\ndevices:\n  d1: {type: disk, source: /a, path: /b}\n"
    )
    new_yaml = (
        "name: foo\n"
        "devices:\n"
        "  d1:\n    type: disk\n    source: /a\n    path: /b\n"
        "config:\n  k: v\n"
    )
    assert _profile_differs(incus, "foo", new_yaml) is False


def test_profile_differs_returns_true_for_added_device() -> None:
    from jailbee.apply import _profile_differs

    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.profile_show.return_value = "name: foo\nconfig: {}\ndevices: {}\n"
    new_yaml = "name: foo\nconfig: {}\ndevices:\n  new: {type: disk, source: /a, path: /b}\n"
    assert _profile_differs(incus, "foo", new_yaml) is True


def test_acl_differs_returns_false_for_equivalent_yaml() -> None:
    from jailbee.apply import _acl_differs

    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_acl_show.return_value = (
        "name: a\negress:\n  - action: allow\n    destination: 1.2.3.4/32\n"
    )
    new_yaml = "name: a\negress: [{action: allow, destination: 1.2.3.4/32}]\n"
    assert _acl_differs(incus, "a", new_yaml) is False


def test_acl_differs_returns_true_for_changed_destination() -> None:
    from jailbee.apply import _acl_differs

    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_acl_show.return_value = (
        "name: a\negress:\n  - action: allow\n    destination: 1.2.3.4/32\n"
    )
    new_yaml = "name: a\negress:\n  - action: allow\n    destination: 5.6.7.8/32\n"
    assert _acl_differs(incus, "a", new_yaml) is True


def test_run_apply_noop_when_nothing_changed(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """All profiles + ACL identical, no running containers → empty result."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.profiles import (
        base_profile_yaml,
        binds_profile_yaml,
        net_profile_yaml,
        profile_names,
    )

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()  # mirror disabled by default
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.list_containers.return_value = []
    incus.network_get.return_value = ""

    names = profile_names(cfg)
    profile_yamls = {
        names.base: base_profile_yaml(cfg),
        names.binds: binds_profile_yaml(cfg),
        names.net_strict: net_profile_yaml(cfg, "strict"),
        names.net_loose: net_profile_yaml(cfg, "loose"),
    }
    incus.profile_show.side_effect = lambda n: profile_yamls[n]

    mocker.patch("jailbee.apply._acl_differs", return_value=False)

    result = run_apply(
        cfg,
        incus,
        gcfg,
        assume_yes=False,
        no_restart=False,
        confirm_fn=lambda _msg: False,
    )

    assert result.profiles_changed == []
    assert sorted(result.profiles_unchanged) == sorted(profile_yamls)
    assert result.acl_changed is False
    assert result.restarted == []
    assert result.restart_failures == []
    assert incus.profile_set_yaml.call_count == 0
    assert incus.network_acl_set_yaml.call_count == 0


def test_work_default_reconciles_work_profiles_without_attaching_legacy_acl(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.profiles import (
        base_profile_yaml,
        binds_profile_yaml,
        net_profile_yaml,
        profile_names,
        work_profile_yamls,
    )

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.profile_exists.return_value = True
    mocker.patch("jailbee.network_generation.default_generation", return_value="work")
    ensure_legacy = mocker.patch("jailbee.apply._ensure_acl_attached_to_bridge")
    legacy_union = mocker.patch("jailbee.egress_scope.sync_bridge_extras")
    names = profile_names(cfg)
    yamls = {
        names.base: base_profile_yaml(cfg),
        names.binds: binds_profile_yaml(cfg),
        names.net_strict: net_profile_yaml(cfg, "strict"),
        names.net_loose: net_profile_yaml(cfg, "loose"),
        **work_profile_yamls(cfg),
    }
    incus.profile_show.side_effect = lambda name: yamls[name]
    mocker.patch("jailbee.apply._acl_differs", return_value=False)

    result = run_apply(cfg, incus, GlobalConfig(), no_restart=True)

    assert set(result.profiles_unchanged) == set(yamls)
    ensure_legacy.assert_not_called()
    legacy_union.assert_not_called()


def test_golden_instance_does_not_trigger_legacy_maintenance(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = [
        {
            "name": f"{cfg.container_prefix}-base--golden",
            "status": "Stopped",
            "profiles": ["default"],
        }
    ]
    incus.network_acl_list.return_value = []
    incus.profile_exists.return_value = True
    incus.network_get.return_value = ""
    mocker.patch("jailbee.network_generation.default_generation", return_value="work")
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    ensure_legacy = mocker.patch("jailbee.apply._ensure_acl_attached_to_bridge")
    legacy_union = mocker.patch("jailbee.egress_scope.sync_bridge_extras")

    run_apply(cfg, incus, GlobalConfig(), no_restart=True)

    ensure_legacy.assert_not_called()
    legacy_union.assert_not_called()


def test_run_apply_syncs_gie_skills_when_claude_enabled(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """run_apply refreshes the bundled gie skills into the shared dir."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from tests.conftest import with_agent

    cfg = make_cfg(tmp_path)
    cfg = with_agent(cfg, "claude", enabled=True)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.list_containers.return_value = []
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    sync = mocker.patch("jailbee.agent_skills.sync_agent_skills")

    run_apply(cfg, incus, gcfg, confirm_fn=lambda _msg: False)

    sync.assert_called_once_with(cfg)


def test_run_apply_syncs_instructions_before_building_binds(make_cfg, tmp_path, mocker):
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    events = []
    sync = mocker.patch(
        "jailbee.agent_instructions.sync_global_instructions",
        side_effect=lambda cfg: events.append("sync"),
    )
    mocker.patch(
        "jailbee.apply.binds_profile_yaml",
        side_effect=lambda cfg: events.append("binds") or "devices: {}",
    )

    run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _msg: False)

    sync.assert_called_once_with(cfg)
    assert events == ["sync", "binds"]


def test_run_apply_restages_instructions_for_running_container_without_restart(
    make_cfg, tmp_path, mocker, monkeypatch
):
    from jailbee import agent_instructions as ai
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    cfg = make_cfg(tmp_path / "repo", agents={"claude": {"enabled": True}})
    source = ai.source_path()
    source.parent.mkdir(parents=True)
    source.write_bytes(b"Keep the host policy.\n")
    directory = Path(ai.profile_devices(cfg)["agent-instructions-claude"]["source"])
    directory.mkdir(parents=True)
    target = directory / "CLAUDE.md"
    target.write_bytes(b"Old verbose preamble\n\nKeep the host policy.\n")
    directory_inode = directory.stat().st_ino
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name=f"{cfg.container_prefix}-live",
                state="Running",
                network="strict",
                ip="10.0.0.1",
                memory_limit="16GiB",
                repo=cfg.container_prefix,
            )
        ],
    )
    mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch("jailbee.docker_daemon.apply_docker_proxy")

    result = run_apply(
        cfg,
        incus,
        GlobalConfig(),
        confirm_fn=lambda _msg: pytest.fail("Text refresh must not ask for a restart"),
    )

    assert b"Old verbose preamble" not in target.read_bytes()
    assert b"Load the jailbee-container skill" in target.read_bytes()
    assert target.read_bytes().endswith(b"\n\nKeep the host policy.\n")
    assert directory.stat().st_ino == directory_inode
    assert result.restarted == []
    incus.stop.assert_not_called()
    incus.start.assert_not_called()


def test_run_apply_pushes_changed_profile(make_cfg, tmp_path: Path, mocker: MockerFixture) -> None:
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.profiles import profile_names

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.list_containers.return_value = []
    incus.network_get.return_value = ""

    names = profile_names(cfg)
    mocker.patch(
        "jailbee.apply._profile_differs",
        side_effect=lambda _i, n, _y: n == names.binds,
    )
    mocker.patch("jailbee.apply._acl_differs", return_value=False)

    result = run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    assert names.binds in result.profiles_changed
    assert incus.profile_set_yaml.call_count == 1
    pushed_name = incus.profile_set_yaml.call_args[0][0]
    assert pushed_name == names.binds


def test_run_apply_ensures_services_acl_before_profile_write(make_cfg, tmp_path, mocker):
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_get.return_value = ""
    incus.network_acl_exists.side_effect = lambda acl: acl != "jailbee-services"
    incus.profile_exists.return_value = False
    mocker.patch("jailbee.apply._acl_differs", return_value=False)

    run_apply(cfg, incus, GlobalConfig(), no_restart=True)

    calls = incus.mock_calls
    create_idx = next(
        i
        for i, call in enumerate(calls)
        if call[0] == "network_acl_create" and call.args == ("jailbee-services",)
    )
    profile_idx = next(i for i, call in enumerate(calls) if call[0] == "profile_set_yaml")
    assert create_idx < profile_idx


def test_run_apply_creates_user_shared_cache_dirs(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """run_apply creates user-defined `shared_caches` host_subpaths so a
    user enabling a custom bind after init doesn't hit a missing disk
    source path at profile-assign time."""
    from jailbee.apply import run_apply
    from jailbee.config import SharedCache
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(
        tmp_path,
        shared_dir=tmp_path / "shared",
        shared_caches=[
            SharedCache(
                name="pebble-oauth",
                host_subpath="pebble-oauth",
                container_path="~/.config/pebble/oauth",
            ),
        ],
    )
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.list_containers.return_value = []
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)

    run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    assert (tmp_path / "shared" / "pebble-oauth").is_dir()


def test_run_apply_reports_acl_changed_when_pool_grew(
    make_cfg,
    tmp_path: Path,
    _no_egress_refresh: Any,
    mocker: MockerFixture,
) -> None:
    from jailbee.apply import run_apply
    from jailbee.egress_pool import RefreshResult
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.list_containers.return_value = []
    incus.network_get.return_value = ""

    _no_egress_refresh.return_value = RefreshResult(
        container_prefix=cfg.container_prefix,
        status="ok",
        added=[("github.com", "1.1.1.1")],
    )
    mocker.patch("jailbee.apply._profile_differs", return_value=False)

    result = run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    assert result.acl_changed is True
    _no_egress_refresh.assert_called_once()


def test_run_apply_survives_a_polluted_pool_root(
    make_cfg,
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    """A pool root needing hand-cleaning must not abort `apply` before the
    profiles, ACL and port forwards are written — otherwise it wedges every
    subsequent `jailbee apply`. `jailbee doctor` reports the unmigrated root,
    so warn-and-continue loses no information.
    """
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.pool import pools_for

    cfg = make_cfg(tmp_path, shared_dir=tmp_path / "shared", browsers={"chrome": {"enabled": True}})
    pools = pools_for(cfg)
    assert pools, "test needs at least one pool to pollute"
    # Loose content *and* an existing slot-0: ensure_pool_dirs refuses to
    # guess which is the real cache and raises PoolError.
    (pools[0].slots_dir / "slot-0").mkdir(parents=True)
    (pools[0].root / "Default").mkdir(parents=True)

    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=True)

    run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    assert incus.profile_set_yaml.call_count == 4  # base, binds, net-strict, net-loose


def test_run_apply_does_not_push_acl_directly(
    make_cfg,
    tmp_path: Path,
    _no_egress_refresh: Any,
    mocker: MockerFixture,
) -> None:
    """After the refresh_pool refactor, apply.run_apply itself never calls
    network_acl_set_yaml; the ACL write happens inside refresh_pool (mocked here).
    """
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.list_containers.return_value = []
    incus.network_get.return_value = ""

    mocker.patch("jailbee.apply._profile_differs", return_value=False)

    result = run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    assert incus.network_acl_set_yaml.call_count == 0
    assert result.acl_changed is False  # default RefreshResult has no added/removed


def test_run_apply_repins_hosts_on_running_strict_only(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name="a",
                state="Running",
                network="strict",
                ip="10.0.0.1",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
            ContainerInfo(
                name="b",
                state="Running",
                network="loose",
                ip="10.0.0.2",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
            ContainerInfo(
                name="c",
                state="Stopped",
                network="strict",
                ip=None,
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
        ],
    )
    apply_hosts = mocker.patch("jailbee.hosts.apply_hosts")

    result = run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    assert result.hosts_repinned == ["a"]
    assert apply_hosts.call_count == 1
    assert apply_hosts.call_args[0][2] == "a"


def test_run_apply_re_materialises_container_acl_for_every_container(
    make_cfg, tmp_path: Path, mocker: MockerFixture, _no_container_acl_apply: MagicMock
) -> None:
    """`run_apply` must call `egress_scope.apply_container_acl(cfg, incus,
    ci.name, mode=ci.network or "strict")` for EVERY container of the repo —
    running or stopped — including the `mode` fallback when `ci.network` is
    None. `incus config device override`/`set` (which `apply_container_acl`
    owns) work on a stopped instance too; only `/etc/hosts` pinning needs
    the container running. Skipping stopped containers here left one
    frozen on a stale NIC/ACL forever, contradicting `jailbee apply`'s job
    as the drift-killer for every container of the repo.

    The autouse `_no_container_acl_apply` fixture no-ops the call for the
    ~40 other `run_apply` tests in this module (their `incus` mocks don't
    configure `config_get`, so the real implementation would crash on
    `json.loads(MagicMock())`); this test asserts on that same mock instead
    of bypassing it, so it exercises the real call site in `run_apply`.
    """
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name="a",
                state="Running",
                network="strict",
                ip="10.0.0.1",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
            ContainerInfo(
                name="b",
                state="Running",
                network=None,
                ip="10.0.0.2",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
            ContainerInfo(
                name="c",
                state="Stopped",
                network="strict",
                ip=None,
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
        ],
    )
    mocker.patch("jailbee.hosts.apply_hosts")

    run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    assert _no_container_acl_apply.call_args_list == [
        # sync_bridge=False: the union is synced once after the loop instead
        # of re-reading every container's ACL once per container.
        mocker.call(cfg, incus, "a", mode="strict", sync_bridge=False),
        mocker.call(cfg, incus, "b", mode="strict", sync_bridge=False),  # None → "strict"
        mocker.call(cfg, incus, "c", mode="strict", sync_bridge=False),  # stopped, still done
    ]


def test_run_apply_reconciles_under_repo_host_mounts_on_every_container(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """Under-repo host_mounts are per-container devices outside the binds
    profile, so `apply` is what brings a changed entry to existing containers —
    stopped ones too. One container failing is warned about, not fatal."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.incus import IncusError
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    a_devices = {"host-x": {"type": "disk", "source": "/s", "path": "/p"}}
    incus.list_containers.return_value = [{"name": "a", "devices": a_devices}, {"name": "b"}]
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name="a",
                state="Stopped",
                network="strict",
                ip=None,
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
            ContainerInfo(
                name="b",
                state="Stopped",
                network="strict",
                ip=None,
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
        ],
    )
    reconcile = mocker.patch(
        "jailbee.lifecycle.reconcile_under_repo_host_mounts",
        side_effect=[IncusError("Missing source path"), ["host-y"]],
    )
    warn = mocker.patch("jailbee.tui.warn")

    run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _m: False)

    assert reconcile.call_args_list == [
        mocker.call(cfg, incus, "a", local_devices=a_devices),
        mocker.call(cfg, incus, "b", local_devices={}),
    ]
    assert any("Missing source path" in str(c) for c in warn.call_args_list)


def test_apply_attaches_notification_spools_to_stopped_containers(make_cfg, tmp_path, mocker):
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = [{"name": "a"}, {"name": "b"}]
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(name, "Stopped", "strict", None, None, repo=tmp_path.name)
            for name in ("a", "b")
        ],
    )
    ensure = mocker.patch("jailbee.notification_spool.ensure_mount")
    run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _: False)
    assert ensure.call_args_list == [mocker.call(incus, "a"), mocker.call(incus, "b")]


def test_run_apply_dispatches_all_network_generations_without_detaching_legacy_acl(
    make_cfg, tmp_path: Path, mocker: MockerFixture, _no_container_acl_apply: MagicMock
) -> None:
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo
    from jailbee.profiles import profile_names

    cfg = make_cfg(tmp_path)
    names = profile_names(cfg)
    specs = [
        ("legacy-strict", "strict", [names.net_strict], "incusbr0"),
        ("legacy-loose-stopped", "loose", [names.net_loose], "jailbee-loose"),
        ("work-strict", "strict", [f"{cfg.container_prefix}-net-work-strict"], "jailbee-work"),
        ("work-loose", "loose", [f"{cfg.container_prefix}-net-work-loose"], "jailbee-work"),
    ]
    raw = [
        {
            "name": f"{cfg.container_prefix}-{suffix}",
            "profiles": profiles,
            "devices": {
                "eth0": {
                    "type": "nic",
                    "network": bridge,
                    "ipv4.address": f"10.42.0.{index + 2}",
                    "security.ipv4_filtering": "true",
                }
            },
        }
        for index, (suffix, _mode, profiles, bridge) in enumerate(specs)
    ]
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = raw
    incus.config_get.return_value = None
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = f"jailbee-work-baseline,{cfg.container_prefix}-allowlist"
    incus.profile_exists.return_value = True
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    containers = [
        ContainerInfo(
            name=f"{cfg.container_prefix}-{suffix}",
            state="Stopped",
            network=mode,
            ip=None,
            memory_limit=None,
        )
        for suffix, mode, _profiles, _bridge in specs
    ]
    mocker.patch("jailbee.apply._list_containers", return_value=containers)
    apply_work = mocker.patch("jailbee.work_acl.apply_work_container_acl")
    reconcile_work_acl = mocker.patch("jailbee.work_acl.reconcile_work_acl")

    run_apply(cfg, incus, GlobalConfig(), no_restart=True)

    assert _no_container_acl_apply.call_args_list == [
        mocker.call(
            cfg, incus, f"{cfg.container_prefix}-legacy-strict", mode="strict", sync_bridge=False
        ),
        mocker.call(
            cfg,
            incus,
            f"{cfg.container_prefix}-legacy-loose-stopped",
            mode="loose",
            sync_bridge=False,
        ),
    ]
    assert [call.args[2] for call in apply_work.call_args_list] == [
        f"{cfg.container_prefix}-work-strict",
        f"{cfg.container_prefix}-work-loose",
    ]
    assert reconcile_work_acl.call_count == 2
    # The pre-existing repo attachment stays on incusbr0 even though its loose
    # occupant is stopped; apply must not detach a still-needed legacy ACL.
    assert not any(
        call.args[:2] == ("incusbr0", "security.acls")
        and cfg.container_prefix + "-allowlist" not in call.args[2]
        for call in incus.network_set.call_args_list
    )


def test_run_apply_syncs_the_bridge_extras_union_once(
    make_cfg,
    tmp_path: Path,
    mocker: MockerFixture,
    _no_bridge_extras_sync: MagicMock,
) -> None:
    """`jailbee apply` is the drift-killer, and the union ACL is drift: a
    container-scope grant that never reached `incusbr0`'s `security.acls` is
    silently unreachable. Once, after the loop — not once per container."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name=name,
                state="Stopped",
                network="strict",
                ip=None,
                memory_limit="16GiB",
                repo=tmp_path.name,
            )
            for name in ("a", "b")
        ],
    )

    run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    _no_bridge_extras_sync.assert_called_once_with(cfg, incus)


def test_run_apply_passes_mirror_endpoint_to_apply_hosts_for_strict(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """Strict containers need <mirror-ip> jailbee-registry-mirror.incus in
    /etc/hosts because incusbr0's dnsmasq can't see the mirror on
    jailbee-loose."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._mirror_endpoint_or_warn",
        return_value=("10.0.0.99", 3128),
    )
    mocker.patch(
        "jailbee.apply._read_mirror_ca_or_warn",
        return_value="CA",
    )
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name="a",
                state="Running",
                network="strict",
                ip="10.0.0.1",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
        ],
    )
    apply_hosts = mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch("jailbee.docker_daemon.apply_docker_proxy")

    run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    assert apply_hosts.call_count == 1
    assert apply_hosts.call_args.kwargs["mirror_endpoint"] == ("10.0.0.99", 3128)


def test_run_apply_pins_only_the_mirror_on_a_running_loose_container(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """Loose containers off `jailbee-loose` (the work bridge) cannot resolve
    the mirror through their dnsmasq, so apply pins its row there too — and
    nothing else."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch("jailbee.apply._mirror_endpoint_or_warn", return_value=("10.0.0.99", 3128))
    mocker.patch("jailbee.apply._read_mirror_ca_or_warn", return_value="CA")
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name="b",
                state="Running",
                network="loose",
                ip="10.0.0.2",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
        ],
    )
    apply_hosts = mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch("jailbee.docker_daemon.apply_docker_proxy")

    result = run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _m: False)

    assert result.hosts_repinned == ["b"]
    apply_hosts.assert_called_once_with(
        cfg, incus, "b", entries=[], mirror_endpoint=("10.0.0.99", 3128)
    )


def test_run_apply_passes_none_mirror_endpoint_to_apply_hosts_when_mirror_disabled(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """When the mirror is disabled, no row should be pinned."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    # autouse fixture leaves mirror disabled (returns None).
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name="a",
                state="Running",
                network="strict",
                ip="10.0.0.1",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
        ],
    )
    apply_hosts = mocker.patch("jailbee.hosts.apply_hosts")

    run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    assert apply_hosts.call_count == 1
    assert apply_hosts.call_args.kwargs.get("mirror_endpoint") is None


def test_run_apply_reapplies_docker_proxy_when_mirror_enabled(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    # Override the autouse `_no_mirror_lookup` fixture: mirror IS enabled.
    mocker.patch(
        "jailbee.apply._mirror_endpoint_or_warn",
        return_value=("10.0.0.99", 3128),
    )
    mocker.patch(
        "jailbee.apply._read_mirror_ca_or_warn",
        return_value="CA",
    )
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name="a",
                state="Running",
                network="strict",
                ip="10.0.0.1",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
            ContainerInfo(
                name="b",
                state="Running",
                network="loose",
                ip="10.0.0.2",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
        ],
    )
    mocker.patch("jailbee.hosts.apply_hosts")
    apply_proxy = mocker.patch("jailbee.docker_daemon.apply_docker_proxy", return_value=True)

    result = run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    # Every running container gets the proxy: strict needs it to reach
    # upstreams under its ACL, loose gets it for caching.
    assert [c.args[1] for c in apply_proxy.call_args_list] == ["a", "b"]
    # Pushing it is not restarting it — that was declined here.
    assert result.docker_restarted == []


@pytest.mark.parametrize(
    "payload,failure",
    [
        (None, None),
        ({"json": {"version": 1}, "keys": {"default": "/host/key"}}, None),
        (
            {"json": {"version": 1}, "keys": {"default": "/host/key"}},
            FileNotFoundError("key removed"),
        ),
    ],
)
def test_run_apply_syncs_or_removes_litellm_for_running_containers(
    make_cfg, tmp_path: Path, mocker: MockerFixture, payload, failure
) -> None:
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch("jailbee.apply._litellm_payload_or_warn", return_value=payload)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo("a", "Running", "strict", "10.0.0.1", "16GiB", repo=tmp_path.name),
            ContainerInfo("b", "Stopped", "loose", "10.0.0.2", "16GiB", repo=tmp_path.name),
        ],
    )
    mocker.patch("jailbee.hosts.apply_hosts")
    sync = mocker.patch("jailbee.litellm.sync_container", side_effect=failure)
    warn = mocker.patch("jailbee.tui.warn")

    run_apply(cfg, incus, GlobalConfig(), no_restart=True)

    sync.assert_called_once_with(incus, "a", payload)
    if failure is not None:
        assert "jailbee apply" in warn.call_args.args[0]


def test_litellm_payload_lookup_failure_warns_and_removes_stale_settings(mocker):
    from jailbee.apply import _litellm_payload_or_warn
    from jailbee.global_config import GlobalConfig
    from jailbee.incus import IncusError

    incus = MagicMock(spec=Incus)
    mocker.patch("jailbee.litellm.container_sync_payload", side_effect=IncusError("offline"))
    warn = mocker.patch("jailbee.tui.warn")
    assert _litellm_payload_or_warn(incus, GlobalConfig()) is None
    assert "offline" in warn.call_args.args[0]


def _mirror_fleet(make_cfg, tmp_path: Path, mocker: MockerFixture, *, proxy_results):
    """Two running containers, `a` and `b`, with the registry mirror wired up.

    `proxy_results` is what `apply_docker_proxy` reports for each in turn —
    i.e. whether it had to restart that container's dockerd.
    """
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    # Override the autouse `_no_mirror_lookup` fixture: mirror IS enabled.
    mocker.patch("jailbee.apply._mirror_endpoint_or_warn", return_value=("10.0.0.99", 3128))
    mocker.patch("jailbee.apply._read_mirror_ca_or_warn", return_value="CA")
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name=f"{tmp_path.name}-a",
                state="Running",
                network="strict",
                ip="10.0.0.1",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
            ContainerInfo(
                name=f"{tmp_path.name}-b",
                state="Running",
                network="loose",
                ip="10.0.0.2",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
        ],
    )
    mocker.patch("jailbee.hosts.apply_hosts")
    apply_proxy = mocker.patch(
        "jailbee.docker_daemon.apply_docker_proxy", side_effect=list(proxy_results)
    )
    return cfg, incus, gcfg, apply_proxy


def test_run_apply_asks_before_restarting_dockerd(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """The restart stops every Docker container running inside the jailbee
    container and nothing brings them back, so it is offered, never taken."""
    from jailbee.apply import run_apply

    cfg, incus, gcfg, _ = _mirror_fleet(make_cfg, tmp_path, mocker, proxy_results=[False, True])
    restart = mocker.patch("jailbee.docker_daemon.restart_dockerd")
    prompts: list[str] = []

    def _confirm(msg: str) -> bool:
        prompts.append(msg)
        return True

    result = run_apply(cfg, incus, gcfg, confirm_fn=_confirm)

    assert [c.args[1] for c in restart.call_args_list] == [f"{tmp_path.name}-b"]
    assert result.docker_restarted == [f"{tmp_path.name}-b"]
    assert result.docker_restart_pending == []
    assert any("dockerd" in m for m in prompts)


def test_run_apply_leaves_dockerd_alone_when_the_restart_is_declined(
    make_cfg, tmp_path: Path, mocker: MockerFixture, capsys
) -> None:
    """Declining must leave the container running exactly as it was — and
    must not be silent, because dockerd is then knowingly out of date."""
    from jailbee.apply import run_apply

    cfg, incus, gcfg, _ = _mirror_fleet(make_cfg, tmp_path, mocker, proxy_results=[False, True])
    restart = mocker.patch("jailbee.docker_daemon.restart_dockerd")

    result = run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    assert restart.call_count == 0
    assert result.docker_restarted == []
    assert result.docker_restart_pending == [f"{tmp_path.name}-b"]
    assert "dockerd" in capsys.readouterr().out


def test_run_apply_never_mentions_dockerd_when_it_is_already_current(
    make_cfg, tmp_path: Path, mocker: MockerFixture, capsys
) -> None:
    """The whole point of the fix: an apply that changed nothing asks
    nothing, restarts nothing and says nothing about dockerd."""
    from jailbee.apply import run_apply

    cfg, incus, gcfg, apply_proxy = _mirror_fleet(
        make_cfg, tmp_path, mocker, proxy_results=[False, False]
    )
    restart = mocker.patch("jailbee.docker_daemon.restart_dockerd")
    prompts: list[str] = []

    result = run_apply(cfg, incus, gcfg, confirm_fn=lambda m: prompts.append(m) or True)

    assert apply_proxy.call_count == 2  # the proxy is still pushed everywhere
    assert restart.call_count == 0
    assert result.docker_restarted == []
    assert result.docker_restart_pending == []
    assert prompts == []
    assert "dockerd" not in capsys.readouterr().out


def test_run_apply_yes_flag_accepts_the_dockerd_restart_without_asking(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    from jailbee.apply import run_apply

    cfg, incus, gcfg, _ = _mirror_fleet(make_cfg, tmp_path, mocker, proxy_results=[True, True])
    restart = mocker.patch("jailbee.docker_daemon.restart_dockerd")

    def _confirm(msg: str) -> bool:
        raise AssertionError(f"--yes must not prompt: {msg}")

    result = run_apply(cfg, incus, gcfg, assume_yes=True, confirm_fn=_confirm)

    assert restart.call_count == 2
    assert result.docker_restarted == [f"{tmp_path.name}-a", f"{tmp_path.name}-b"]


def test_run_apply_no_restart_flag_covers_the_dockerd_restart_too(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """`--no-restart` is the flag for "push config, disturb nothing"; a
    dockerd restart is exactly the disturbance it promises to avoid."""
    from jailbee.apply import run_apply

    cfg, incus, gcfg, _ = _mirror_fleet(make_cfg, tmp_path, mocker, proxy_results=[False, True])
    restart = mocker.patch("jailbee.docker_daemon.restart_dockerd")

    def _confirm(msg: str) -> bool:
        raise AssertionError(f"--no-restart must not prompt: {msg}")

    result = run_apply(cfg, incus, gcfg, no_restart=True, confirm_fn=_confirm)

    assert restart.call_count == 0
    assert result.docker_restart_pending == [f"{tmp_path.name}-b"]


def test_run_apply_does_not_restart_dockerd_in_a_container_it_just_restarted(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """A full container restart brings dockerd up on the new files already.
    Restarting it again would stop the workloads the boot just started."""
    from jailbee.apply import run_apply

    cfg, incus, gcfg, _ = _mirror_fleet(make_cfg, tmp_path, mocker, proxy_results=[True, True])
    mocker.patch("jailbee.apply._profile_differs", return_value=True)
    mocker.patch("jailbee.apply._restart_one")
    restart = mocker.patch("jailbee.docker_daemon.restart_dockerd")

    result = run_apply(cfg, incus, gcfg, assume_yes=True)

    assert sorted(result.restarted) == [f"{tmp_path.name}-a", f"{tmp_path.name}-b"]
    assert restart.call_count == 0
    assert result.docker_restarted == []
    assert result.docker_restart_pending == []


def test_run_apply_skips_docker_proxy_when_mirror_disabled(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()  # autouse fixture forces mirror disabled
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name="a",
                state="Running",
                network="strict",
                ip="10.0.0.1",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
        ],
    )
    mocker.patch("jailbee.hosts.apply_hosts")
    apply_proxy = mocker.patch("jailbee.docker_daemon.apply_docker_proxy")

    result = run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    assert result.docker_restarted == []
    assert apply_proxy.call_count == 0


def test_run_apply_no_prompt_when_no_profile_changed(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """ACL changed but profiles identical → no restart prompt."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=True)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name="a",
                state="Running",
                network="strict",
                ip="10.0.0.1",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
        ],
    )
    mocker.patch("jailbee.hosts.apply_hosts")

    confirm = mocker.MagicMock(return_value=True)
    result = run_apply(cfg, incus, gcfg, confirm_fn=confirm)

    assert confirm.call_count == 0
    assert result.restarted == []


def test_run_apply_prompts_when_profile_changed_and_running(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo
    from jailbee.profiles import profile_names

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    names = profile_names(cfg)
    mocker.patch(
        "jailbee.apply._profile_differs",
        side_effect=lambda _i, n, _y: n == names.binds,
    )
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name="a",
                state="Running",
                network="strict",
                ip="10.0.0.1",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
        ],
    )
    mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch("jailbee.apply._restart_one")

    confirm = mocker.MagicMock(return_value=True)
    run_apply(cfg, incus, gcfg, confirm_fn=confirm)

    assert confirm.call_count == 1


def test_run_apply_user_declines_restart(make_cfg, tmp_path: Path, mocker: MockerFixture) -> None:
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo
    from jailbee.profiles import profile_names

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    names = profile_names(cfg)
    mocker.patch(
        "jailbee.apply._profile_differs",
        side_effect=lambda _i, n, _y: n == names.binds,
    )
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name="a",
                state="Running",
                network="strict",
                ip="10.0.0.1",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
        ],
    )
    mocker.patch("jailbee.hosts.apply_hosts")
    restart_one = mocker.patch("jailbee.apply._restart_one")

    result = run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    assert result.restarted == []
    assert restart_one.call_count == 0


def test_run_apply_assume_yes_skips_prompt(make_cfg, tmp_path: Path, mocker: MockerFixture) -> None:
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo
    from jailbee.profiles import profile_names

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    names = profile_names(cfg)
    mocker.patch(
        "jailbee.apply._profile_differs",
        side_effect=lambda _i, n, _y: n == names.binds,
    )
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name="a",
                state="Running",
                network="strict",
                ip="10.0.0.1",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
        ],
    )
    mocker.patch("jailbee.hosts.apply_hosts")
    restart_one = mocker.patch("jailbee.apply._restart_one")

    confirm = mocker.MagicMock()
    run_apply(cfg, incus, gcfg, assume_yes=True, confirm_fn=confirm)

    assert confirm.call_count == 0
    assert restart_one.call_count == 1


def test_run_apply_no_restart_flag_skips_prompt_and_restart(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo
    from jailbee.profiles import profile_names

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    names = profile_names(cfg)
    mocker.patch(
        "jailbee.apply._profile_differs",
        side_effect=lambda _i, n, _y: n == names.binds,
    )
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name="a",
                state="Running",
                network="strict",
                ip="10.0.0.1",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
        ],
    )
    mocker.patch("jailbee.hosts.apply_hosts")
    restart_one = mocker.patch("jailbee.apply._restart_one")

    confirm = mocker.MagicMock()
    result = run_apply(
        cfg,
        incus,
        gcfg,
        no_restart=True,
        confirm_fn=confirm,
    )

    assert confirm.call_count == 0
    assert restart_one.call_count == 0
    assert result.restarted == []


def test_run_apply_partial_restart_failure(make_cfg, tmp_path: Path, mocker: MockerFixture) -> None:
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.incus import IncusError
    from jailbee.lifecycle import ContainerInfo
    from jailbee.profiles import profile_names

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    names = profile_names(cfg)
    mocker.patch(
        "jailbee.apply._profile_differs",
        side_effect=lambda _i, n, _y: n == names.binds,
    )
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name="a",
                state="Running",
                network="strict",
                ip="10.0.0.1",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
            ContainerInfo(
                name="b",
                state="Running",
                network="strict",
                ip="10.0.0.2",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
            ContainerInfo(
                name="c",
                state="Running",
                network="strict",
                ip="10.0.0.3",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
        ],
    )
    mocker.patch("jailbee.hosts.apply_hosts")

    def fake_restart(_cfg, _incus, name, **_kwargs):
        if name == "b":
            raise IncusError("boom")

    mocker.patch(
        "jailbee.apply._restart_one",
        side_effect=fake_restart,
    )

    result = run_apply(cfg, incus, gcfg, assume_yes=True)

    assert result.restarted == ["a", "c"]
    assert result.restart_failures == [("b", "boom")]
    assert result.fully_successful is False


@pytest.mark.parametrize("setup", ["complete", "failed", "restarted", "identity-unavailable"])
def test_apply_records_only_the_start_it_successfully_sets_up(make_cfg, tmp_path, mocker, setup):
    from jailbee.apply import run_apply
    from jailbee.autostart_plan import AutostartPlan
    from jailbee.dashboard.model import RepoGroup
    from jailbee.global_config import GlobalConfig
    from jailbee.host_resume import resumable_repos
    from jailbee.lifecycle import list_containers

    cfg = make_cfg(tmp_path, container_prefix="myrepo")
    incus = MagicMock(spec=Incus)
    raw = {
        "name": "myrepo-work",
        "status": "Running",
        "profiles": ["myrepo-base"],
        "last_used_at": "2026-11-25T09:00:00Z",
    }
    incus.list_containers.return_value = [raw]
    incus.config_get.return_value = ""
    incus.exec.return_value = "recorded"
    incus.profile_show.return_value = "config: {}\ndevices: {}\n"
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""
    mocker.patch("jailbee.lifecycle.current_network_mode", return_value="strict")
    mocker.patch("jailbee.lifecycle.container_repo_dir", return_value="/repo")
    mocker.patch("jailbee.hosts.sync_hosts")
    mocker.patch("jailbee.egress_proxy.sync_container")
    mocker.patch("jailbee.autostart.inject_github_token")

    def boot(*args, **kwargs):
        raw["last_used_at"] = "2026-11-25T10:00:00Z"
        if setup == "identity-unavailable":
            # Fail only the identity capture immediately after the restart.
            incus.list_containers.side_effect = [IncusError("query failed"), [raw]]

    mocker.patch("jailbee.lifecycle.boot_container", side_effect=boot)

    def autostart(*args, **kwargs):
        if setup == "failed":
            raise IncusError("setup failed")
        if setup in ("restarted", "identity-unavailable"):
            raw["last_used_at"] = "2026-11-25T11:00:00Z"
        if setup == "identity-unavailable":
            incus.list_containers.side_effect = None
        return AutostartPlan(blocking=[], detached=[])

    mocker.patch("jailbee.autostart.run_autostart", side_effect=autostart)

    result = run_apply(cfg, incus, GlobalConfig(), assume_yes=True)

    assert result.fully_successful is (setup != "failed")
    assert resumable_repos(
        [RepoGroup("myrepo", str(tmp_path), None, list_containers(cfg, incus))]
    ) == ([] if setup == "complete" else ["myrepo"])


def test_run_apply_all_restarts_succeed_is_fully_successful(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo
    from jailbee.profiles import profile_names

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    names = profile_names(cfg)
    mocker.patch(
        "jailbee.apply._profile_differs",
        side_effect=lambda _i, n, _y: n == names.binds,
    )
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name="a",
                state="Running",
                network="strict",
                ip="10.0.0.1",
                memory_limit="16GiB",
                repo=tmp_path.name,
            ),
        ],
    )
    mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch("jailbee.apply._restart_one")

    result = run_apply(cfg, incus, gcfg, assume_yes=True)

    assert result.restarted == ["a"]
    assert result.restart_failures == []
    assert result.fully_successful is True


def test_run_apply_dns_failure_aborts_before_incus_calls(
    make_cfg, tmp_path: Path, _no_egress_refresh: Any, mocker: MockerFixture
) -> None:
    from jailbee.apply import run_apply
    from jailbee.egress import NetworkResolveError
    from jailbee.egress_pool import RefreshResult
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []

    _no_egress_refresh.return_value = RefreshResult(
        container_prefix=cfg.container_prefix,
        status="dns_error",
        error="github.com: getaddrinfo: -3",
    )

    with pytest.raises(NetworkResolveError):
        run_apply(cfg, incus, gcfg)

    assert incus.profile_set_yaml.call_count == 0
    assert incus.network_acl_set_yaml.call_count == 0


def test_run_apply_continues_when_the_mirror_endpoint_cannot_be_resolved(
    make_cfg,
    tmp_path: Path,
    mocker: MockerFixture,
    _no_mirror_lookup: Any,
    _no_egress_refresh: Any,
) -> None:
    """A mirror-endpoint failure must not abort `apply`: it degrades to a
    warning (via `_mirror_endpoint_or_warn`) and `apply` continues to its
    normal work rather than raising. This exercises the real
    `_mirror_endpoint_or_warn`, not a mock standing in for it, so it fails
    if that catch is ever removed."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path)
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    # Let the real `_mirror_endpoint_or_warn` run instead of the autouse
    # fixture's blanket mock of it (targeted `.stop()`, not
    # `mocker.stopall()` — see `_no_mirror_lookup`'s docstring).
    mocker.stop(_no_mirror_lookup)
    mocker.patch("jailbee.docker_daemon.mirror_wanted", return_value=True)
    mocker.patch(
        "jailbee.docker_daemon.compute_mirror_endpoint",
        side_effect=ValueError(
            "jailbee-registry-mirror container not found. Run 'jailbee registry up' first."
        ),
    )
    # Unrelated to the mirror: unlike the old abort test, this one now
    # reaches the profile/ACL diff step. `incus.profile_show` on a bare
    # `MagicMock(spec=Incus)` returns a MagicMock, and feeding that into
    # `_profile_differs`'s `yaml.safe_load` sends PyYAML's reader into an
    # unbounded loop reading "chunks" off a mock. Short-circuit the diff
    # itself, same as most other `run_apply` tests in this file that don't
    # care about profile/ACL content.
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch("jailbee.apply._list_containers", return_value=[])

    run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    # No exception escaped `run_apply` above; confirm it actually reached
    # its normal work past the mirror lookup rather than short-circuiting.
    _no_egress_refresh.assert_called_once()


def test_run_apply_pushes_extra_registries_to_mirror_when_enabled(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """`gie apply` must extend the mirror's REGISTRIES with the repo's
    extras so ECR (etc.) pulls hit the cache from then on."""
    from jailbee.apply import run_apply
    from jailbee.config import DockerRegistryMirrorRepoConfig
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path)
    object.__setattr__(
        cfg,
        "docker_registry_mirror",
        DockerRegistryMirrorRepoConfig(
            extra_registries=["803520778560.dkr.ecr.eu-north-1.amazonaws.com"]
        ),
    )
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._mirror_endpoint_or_warn",
        return_value=("10.0.0.99", 3128),
    )
    mocker.patch(
        "jailbee.apply._read_mirror_ca_or_warn",
        return_value="CA",
    )
    mocker.patch("jailbee.apply._list_containers", return_value=[])
    sync_env = mocker.patch("jailbee.registry.sync_mirror_env")

    run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    sync_env.assert_called_once_with(incus, ["803520778560.dkr.ecr.eu-north-1.amazonaws.com"])


def test_run_apply_syncs_mirror_env_for_a_repo_without_extra_registries(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """The mirror's IPv6/timeout tuning is host-global, not per-repo: `jb
    apply` in a repo with no extra registries is still how an existing mirror
    receives it (UPGRADE_NOTES 1.3.1 points users at exactly this command)."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path)
    assert cfg.docker_registry_mirror.extra_registries == []
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch("jailbee.apply._mirror_endpoint_or_warn", return_value=("10.0.0.99", 3128))
    mocker.patch("jailbee.apply._read_mirror_ca_or_warn", return_value="CA")
    mocker.patch("jailbee.apply._list_containers", return_value=[])
    sync_env = mocker.patch("jailbee.registry.sync_mirror_env")

    run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _m: False)

    sync_env.assert_called_once_with(incus, [])


# ---- Polluted pool roots ----


def _cfg_with_pool(make_cfg, tmp_path: Path):
    """A config carrying the `gradle` pool, rooted under `tmp_path`.

    `shared_dir` is passed explicitly: `make_cfg`'s default points at the
    real `~/.local/share/jailbee/shared`, and these tests create directories
    under it.
    """
    return make_cfg(
        tmp_path,
        shared_dir=tmp_path / "shared",
        golden={"stacks": {"java": "corretto-21"}},
    )


def _pollute_pools(cfg) -> list:
    """Make every pool root refuse: loose content beside an existing slot-0."""
    from jailbee import pool

    pools = pool.pools_for(cfg)
    assert pools, "the fixture config must pool something for this test to mean anything"
    for p in pools:
        (p.slots_dir / "slot-0").mkdir(parents=True)
        (p.root / "daemon").mkdir(parents=True)
    return pools


def _apply_mocks(mocker: MockerFixture, cfg, tmp_path: Path, *, running: bool) -> MagicMock:
    """Wire the incus/profile mocks the restart-prompt tests all share."""
    from jailbee.lifecycle import ContainerInfo
    from jailbee.profiles import profile_names

    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    names = profile_names(cfg)
    mocker.patch(
        "jailbee.apply._profile_differs",
        side_effect=lambda _i, n, _y: n == names.binds,
    )
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=(
            [
                ContainerInfo(
                    name="a",
                    state="Running",
                    network="strict",
                    ip="10.0.0.1",
                    memory_limit="16GiB",
                    repo=tmp_path.name,
                ),
            ]
            if running
            else []
        ),
    )
    mocker.patch("jailbee.hosts.apply_hosts")
    return incus


def test_run_apply_offers_to_resolve_a_polluted_pool_root(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """The fix for "Move or delete the loose entries by hand": `apply` is
    where the user is sitting at a terminal, so it asks."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg = _cfg_with_pool(make_cfg, tmp_path)
    pools = _pollute_pools(cfg)
    incus = _apply_mocks(mocker, cfg, tmp_path, running=False)
    mocker.patch("jailbee.apply._restart_one")

    result = run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _m: True)

    assert result.unresolved_pools == []
    for p in pools:
        assert not (p.root / "daemon").exists()
        assert list(p.root.parent.glob(f"{p.root.name}.loose-*"))


def test_run_apply_does_not_offer_a_restart_that_would_fail(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """Every boot runs `allocate_startup` -> `ensure_pool_dirs`, so with a
    pool root still polluted each restart is guaranteed to raise the very
    error the user was just shown. Don't ask, and don't try."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg = _cfg_with_pool(make_cfg, tmp_path)
    pools = _pollute_pools(cfg)
    incus = _apply_mocks(mocker, cfg, tmp_path, running=True)
    restart_one = mocker.patch("jailbee.apply._restart_one")

    confirm = mocker.MagicMock(return_value=False)
    result = run_apply(cfg, incus, GlobalConfig(), confirm_fn=confirm)

    assert result.unresolved_pools == [p.name for p in pools]
    assert restart_one.call_count == 0
    assert result.restarted == []
    assert result.restart_failures == []
    # Declining the move is the only question asked — never "Restart now?".
    assert not any("Restart" in c.args[0] for c in confirm.call_args_list)


def test_run_apply_restarts_once_the_pool_is_resolved(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """The suppression is conditional on the pool, not on it having ever
    been polluted: accepting the move must restore the normal prompt."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg = _cfg_with_pool(make_cfg, tmp_path)
    _pollute_pools(cfg)
    incus = _apply_mocks(mocker, cfg, tmp_path, running=True)
    restart_one = mocker.patch("jailbee.apply._restart_one")

    result = run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _m: True)

    assert result.unresolved_pools == []
    assert restart_one.call_count == 1


def test_run_apply_assume_yes_never_moves_cache_directories(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """`--yes` is documented as "skip restart confirmation". Relocating a
    user's cache content unasked is not covered by that."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg = _cfg_with_pool(make_cfg, tmp_path)
    pools = _pollute_pools(cfg)
    incus = _apply_mocks(mocker, cfg, tmp_path, running=True)
    restart_one = mocker.patch("jailbee.apply._restart_one")

    result = run_apply(cfg, incus, GlobalConfig(), assume_yes=True, confirm_fn=lambda _m: True)

    assert result.unresolved_pools == [p.name for p in pools]
    for p in pools:
        assert (p.root / "daemon").is_dir()
    assert restart_one.call_count == 0


def test_restart_one_uses_effective_branch_profile(make_cfg, tmp_path, mocker):
    from jailbee.apply import _restart_one

    cfg = make_cfg(tmp_path)
    branch = make_cfg(
        tmp_path,
        services={"db": {"run": "sleep infinity"}},
        autostart={
            "on_start": [{"stage": "branch", "steps": [{"name": "run", "run": "true"}]}],
            "profiles": {"light": "all"},
            "default_profile": "light",
        },
    )
    incus = MagicMock(spec=Incus)
    incus.config_get.return_value = "light"
    helper = mocker.patch("jailbee.branch_config.effective_autostart_config", return_value=branch)
    mocker.patch("jailbee.autostart_profiles.resolve_profile", return_value="light")
    mocker.patch("jailbee.lifecycle.boot_container")
    mocker.patch("jailbee.lifecycle.current_network_mode", return_value="loose")
    mocker.patch("jailbee.lifecycle.container_repo_dir", return_value="/r")
    mocker.patch("jailbee.hosts.sync_hosts")
    mocker.patch("jailbee.egress_proxy.sync_container")
    mocker.patch("jailbee.autostart.inject_github_token")
    run = mocker.patch("jailbee.autostart.run_autostart")

    _restart_one(cfg, incus, "c")

    helper.assert_called_once_with(cfg, incus, "c")
    used = run.call_args.args[0]
    assert "db" in used.services
    assert used.autostart.on_start[0].stage == "branch"


def test_restart_one_runs_autostart_on_start(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """Regression: `gie apply` restart must run on_start autostart.

    Otherwise the container comes back without services (docker daemon,
    pnpm dev, etc.) and is effectively unusable until the user manually
    runs `gie restart`.
    """
    from jailbee.apply import _restart_one
    from jailbee.autostart import AutostartTrigger

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []

    mocker.patch("jailbee.lifecycle.boot_container")
    mocker.patch("jailbee.lifecycle.current_network_mode", return_value="loose")
    mocker.patch("jailbee.lifecycle.container_repo_dir", return_value="/home/dev/repo")
    apply_hosts = mocker.patch("jailbee.hosts.apply_hosts")
    run_autostart = mocker.patch("jailbee.autostart.run_autostart")

    _restart_one(cfg, incus, "a")

    apply_hosts.assert_not_called()  # loose mode
    run_autostart.assert_called_once()
    call = run_autostart.call_args
    assert call.args[2] == "a"
    assert call.args[3] is AutostartTrigger.ON_START
    assert call.kwargs["repo_dir"] == "/home/dev/repo"


def test_restart_one_pins_hosts_in_strict_mode(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """Strict-mode containers also get /etc/hosts re-pinned before autostart."""
    from jailbee.apply import _restart_one

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []

    mocker.patch("jailbee.lifecycle.boot_container")
    mocker.patch("jailbee.lifecycle.current_network_mode", return_value="strict")
    mocker.patch("jailbee.lifecycle.container_repo_dir", return_value="/home/dev/repo")
    apply_hosts = mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch("jailbee.autostart.run_autostart")

    _restart_one(cfg, incus, "a", mirror_endpoint=("10.0.0.5", 5000))

    apply_hosts.assert_called_once()
    assert apply_hosts.call_args.kwargs["mirror_endpoint"] == ("10.0.0.5", 5000)


def test_restart_one_does_not_launch_gui_apps(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """`gie apply` must not pop up Chrome/IDE on every restarted container.

    Only the shell-step autostart runs; GUI launchers live in
    cli._post_start_actions and are exclusive to `gie start` / `gie restart`.
    """
    from jailbee.apply import _restart_one

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []

    mocker.patch("jailbee.lifecycle.boot_container")
    mocker.patch("jailbee.lifecycle.current_network_mode", return_value="loose")
    mocker.patch("jailbee.lifecycle.container_repo_dir", return_value="/home/dev/repo")
    mocker.patch("jailbee.autostart.run_autostart")
    launch = mocker.patch("jailbee.apps.launch")

    _restart_one(cfg, incus, "a")

    launch.assert_not_called()


def test_run_apply_creates_claude_shared_dir_when_enabled(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """Enabling claude after the initial `gie init` means the next
    `gie apply` must create `<shared_dir>/claude`, `<shared_dir>/claude-install`
    and seed `<shared_dir>/claude/.claude.json` so the binds profile's dir
    mounts have valid sources. Otherwise Incus refuses to start (or to
    accept the profile edit/assign for) the container with a "Missing
    source path ... for disk shared-claude-install" error.
    """
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    shared = tmp_path / "shared"
    cfg = make_cfg(tmp_path, shared_dir=shared, claude={"enabled": True})
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.list_containers.return_value = []
    incus.network_get.return_value = ""

    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch("jailbee.apply._list_containers", return_value=[])

    assert not (shared / "claude").exists()
    assert not (shared / "claude-install").exists()
    assert not (shared / "claude" / ".claude.json").exists()

    run_apply(cfg, incus, gcfg, assume_yes=True, confirm_fn=lambda _m: False)

    assert (shared / "claude").is_dir()
    # The shared version store (`~/.local/share/claude` inside the container)
    # — the disk device whose missing source path broke `gie apply`/assign.
    assert (shared / "claude-install").is_dir()
    assert (shared / "claude" / ".claude.json").read_text() == "{}\n"
    # The rest of the shared-dir tree should also be present.
    assert (shared / "caches" / "pnpm-store").is_dir()


def test_run_apply_does_not_create_claude_shared_dir_when_disabled(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """When `claude.enabled=false`, the binds profile has no claude
    mounts, so `gie apply` must NOT create the claude subdir/json
    file. The non-claude shared-dir tree (caches/pnpm-store etc.)
    must still be created.
    """
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    shared = tmp_path / "shared"
    cfg = make_cfg(tmp_path, shared_dir=shared, claude={"enabled": False})
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.list_containers.return_value = []
    incus.network_get.return_value = ""

    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch("jailbee.apply._list_containers", return_value=[])

    run_apply(cfg, incus, gcfg, assume_yes=True, confirm_fn=lambda _m: False)

    assert not (shared / "claude").exists()
    assert not (shared / "claude-install").exists()
    assert not (shared / "claude" / ".claude.json").exists()
    # The rest of the shared-dir tree IS still created.
    assert (shared / "caches" / "pnpm-store").is_dir()
    assert (shared / "ssh").is_dir()


def test_run_apply_creates_jetbrains_shared_dirs_when_enabled(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """Enabling jetbrains after the initial `gie init` (or upgrading gie
    while the share_idea cache is new) means the next `gie apply` must
    create `<shared_dir>/jetbrains-{config,data,idea}` so the binds
    profile + per-container under-repo attach have valid sources.
    Otherwise Incus refuses to add the disk device with
    "Missing source path".
    """
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    shared = tmp_path / "shared"
    cfg = make_cfg(tmp_path, shared_dir=shared, jetbrains={"enabled": True})
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.list_containers.return_value = []
    incus.network_get.return_value = ""

    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch("jailbee.apply._list_containers", return_value=[])

    assert not (shared / "jetbrains-config").exists()
    assert not (shared / "jetbrains-data").exists()
    assert not (shared / "jetbrains-idea").exists()

    run_apply(cfg, incus, gcfg, assume_yes=True, confirm_fn=lambda _m: False)

    assert (shared / "jetbrains-config").is_dir()
    assert (shared / "jetbrains-data").is_dir()
    assert (shared / "jetbrains-idea").is_dir()


def test_run_apply_does_not_create_jetbrains_idea_when_share_idea_off(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """share_idea=False suppresses just the .idea subdir; config/data
    still appear because jetbrains.enabled is still on."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    shared = tmp_path / "shared"
    cfg = make_cfg(
        tmp_path,
        shared_dir=shared,
        jetbrains={"enabled": True, "share_idea": False},
    )
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.list_containers.return_value = []
    incus.network_get.return_value = ""

    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch("jailbee.apply._list_containers", return_value=[])

    run_apply(cfg, incus, gcfg, assume_yes=True, confirm_fn=lambda _m: False)

    assert (shared / "jetbrains-config").is_dir()
    assert (shared / "jetbrains-data").is_dir()
    assert not (shared / "jetbrains-idea").exists()


def test_run_apply_does_not_create_jetbrains_dirs_when_disabled(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """jetbrains.enabled=False suppresses all jetbrains subdirs."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    shared = tmp_path / "shared"
    cfg = make_cfg(tmp_path, shared_dir=shared, jetbrains={"enabled": False})
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.list_containers.return_value = []
    incus.network_get.return_value = ""

    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch("jailbee.apply._list_containers", return_value=[])

    run_apply(cfg, incus, gcfg, assume_yes=True, confirm_fn=lambda _m: False)

    assert not (shared / "jetbrains-config").exists()
    assert not (shared / "jetbrains-data").exists()
    assert not (shared / "jetbrains-idea").exists()


def test_run_apply_skips_extra_registries_when_mirror_disabled(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """Mirror not running → nothing to push to. Skip silently."""
    from jailbee.apply import run_apply
    from jailbee.config import DockerRegistryMirrorRepoConfig
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path)
    object.__setattr__(
        cfg,
        "docker_registry_mirror",
        DockerRegistryMirrorRepoConfig(extra_registries=["ecr.example.com"]),
    )
    gcfg = GlobalConfig()  # autouse fixture forces mirror disabled
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""

    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch("jailbee.apply._list_containers", return_value=[])
    sync_env = mocker.patch("jailbee.registry.sync_mirror_env")

    run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    sync_env.assert_not_called()


def test_run_apply_migrates_offline_container_to_strict(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """A container still on <prefix>-net-offline is reassigned to net-strict.

    switch_network cannot do this: once `offline` leaves net_by_mode the
    profile is unrecognised and it raises "has no network profile attached".
    """
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.profiles import profile_names

    cfg = make_cfg(tmp_path)
    names = profile_names(cfg)
    stale = f"{cfg.container_prefix}-net-offline"
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.list_containers.return_value = [
        {
            "name": f"{cfg.container_prefix}-feat-x",
            "status": "Stopped",
            "profiles": ["default", names.base, names.binds, stale],
            "state": None,
            "config": {},
        }
    ]
    incus.network_get.return_value = ""
    incus.profile_exists.return_value = True
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)

    result = run_apply(cfg, incus, GlobalConfig(), assume_yes=True)

    incus.profile_assign.assert_called_once_with(
        f"{cfg.container_prefix}-feat-x",
        ["default", names.base, names.binds, names.net_strict],
    )
    incus.profile_delete.assert_called_once_with(stale)
    assert result.offline_migrated == [f"{cfg.container_prefix}-feat-x"]


def test_run_apply_deletes_offline_profile_with_no_containers_on_it(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """Nothing to migrate, but the leftover profile is still removed."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.list_containers.return_value = []
    incus.network_get.return_value = ""
    incus.profile_exists.return_value = True
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)

    result = run_apply(cfg, incus, GlobalConfig(), assume_yes=True)

    incus.profile_assign.assert_not_called()
    incus.profile_delete.assert_called_once_with(f"{cfg.container_prefix}-net-offline")
    assert result.offline_migrated == []


def test_run_apply_skips_offline_profile_delete_when_absent(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """A repo that never had the profile must not see a delete attempt."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.list_containers.return_value = []
    incus.network_get.return_value = ""
    incus.profile_exists.return_value = False
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)

    run_apply(cfg, incus, GlobalConfig(), assume_yes=True)

    incus.profile_delete.assert_not_called()


def test_run_apply_warns_but_continues_when_offline_profile_delete_fails(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """A stuck profile must not abort apply — the rest of the run still matters."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.incus import IncusError

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.list_containers.return_value = []
    incus.network_get.return_value = ""
    incus.profile_exists.return_value = True
    incus.profile_delete.side_effect = IncusError("profile is currently in use")
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    warn = mocker.patch("jailbee.tui.warn")

    result = run_apply(cfg, incus, GlobalConfig(), assume_yes=True)

    assert result.fully_successful is True
    assert any("net-offline" in str(c.args[0]) for c in warn.call_args_list)


def test_run_apply_reconciles_port_forwards_on_every_container(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """Stopped containers are reconciled too: a proxy device on a stopped
    container takes effect on its next boot, so skipping it hides drift."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo
    from jailbee.ports import ReconcileResult

    cfg = make_cfg(tmp_path, host_ports=[{"name": "adb", "port": 5037}])
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.list_containers.return_value = []
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name=f"{cfg.container_prefix}-a",
                state="Running",
                network="strict",
                ip=None,
                memory_limit=None,
                repo=cfg.container_prefix,
            ),
            ContainerInfo(
                name=f"{cfg.container_prefix}-b",
                state="Stopped",
                network="strict",
                ip=None,
                memory_limit=None,
                repo=cfg.container_prefix,
            ),
        ],
    )
    reconcile = mocker.patch(
        "jailbee.ports.reconcile_config_ports",
        side_effect=[
            ReconcileResult(added=["port-cfg-adb"], replaced=[], removed=[]),
            ReconcileResult(added=[], replaced=[], removed=[]),
        ],
    )

    result = run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    assert reconcile.call_count == 2
    assert [c.args[2] for c in reconcile.call_args_list] == [
        f"{cfg.container_prefix}-a",
        f"{cfg.container_prefix}-b",
    ]
    assert result.ports_changed == [f"{cfg.container_prefix}-a"]


def test_run_apply_reconciles_even_with_no_host_ports(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """Deleting the last host_ports entry must still clean up its device.

    So reconciliation is unconditional: gating it on `cfg.host_ports` would
    strand a `port-cfg-*` device forever.
    """
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo
    from jailbee.ports import ReconcileResult

    cfg = make_cfg(tmp_path)  # no host_ports at all
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.list_containers.return_value = []
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name=f"{cfg.container_prefix}-a",
                state="Stopped",
                network="strict",
                ip=None,
                memory_limit=None,
                repo=cfg.container_prefix,
            ),
        ],
    )
    reconcile = mocker.patch(
        "jailbee.ports.reconcile_config_ports",
        return_value=ReconcileResult(added=[], replaced=[], removed=["port-cfg-gone"]),
    )

    result = run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    assert reconcile.call_count == 1
    assert result.ports_changed == [f"{cfg.container_prefix}-a"]


def test_run_apply_reports_and_continues_on_a_port_forward_failure(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """A translated port-forward failure on one container must not abort the
    rest of the sweep: `apply` is asked to reconcile every container of the
    repo, and one container's proxy device being refused (e.g. something
    already listening on its container-side port) must not block the
    profile/ACL/hosts work already done this run for the others. Mirrors
    `restart_failures`'s report-and-continue behaviour below.
    """
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo
    from jailbee.ports import PortError, ReconcileResult

    cfg = make_cfg(tmp_path, host_ports=[{"name": "adb", "port": 5037}])
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.list_containers.return_value = []
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name=f"{cfg.container_prefix}-a",
                state="Stopped",
                network="strict",
                ip=None,
                memory_limit=None,
                repo=cfg.container_prefix,
            ),
            ContainerInfo(
                name=f"{cfg.container_prefix}-b",
                state="Stopped",
                network="strict",
                ip=None,
                memory_limit=None,
                repo=cfg.container_prefix,
            ),
        ],
    )
    mocker.patch("jailbee.ports.list_forwards", return_value={})
    reconcile = mocker.patch(
        "jailbee.ports.reconcile_config_ports",
        side_effect=[
            PortError("something is already listening on port 5037 inside the container"),
            ReconcileResult(added=["port-cfg-adb"], replaced=[], removed=[]),
        ],
    )

    result = run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    # Both containers were attempted — the first's failure did not stop
    # the loop before it reached the second.
    assert reconcile.call_count == 2
    assert result.port_failures == [
        (
            f"{cfg.container_prefix}-a",
            "something is already listening on port 5037 inside the container",
        )
    ]
    assert result.ports_changed == [f"{cfg.container_prefix}-b"]
    assert result.fully_successful is False


def test_run_apply_reconciles_ports_from_one_prefetched_call(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """`apply` fetches every container's forwards in a single `list_forwards`
    call and hands each container its own slice via `reconcile_config_ports`'s
    `forwards` kwarg — instead of that function re-querying Incus (via
    `forwards_for`) once per container.
    """
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo
    from jailbee.ports import Endpoint, Forward

    cfg = make_cfg(tmp_path, host_ports=[{"name": "adb", "port": 5037}])
    gcfg = GlobalConfig()
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.list_containers.return_value = []
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name=f"{cfg.container_prefix}-a",
                state="Stopped",
                network="strict",
                ip=None,
                memory_limit=None,
                repo=cfg.container_prefix,
            ),
        ],
    )
    fwd = Forward(
        device="port-cfg-adb",
        direction="to-container",
        proto="tcp",
        container=Endpoint(proto="tcp", address="127.0.0.1", port=5037, raw="tcp:127.0.0.1:5037"),
        host=Endpoint(proto="tcp", address="127.0.0.1", port=5037, raw="tcp:127.0.0.1:5037"),
        source="config",
    )
    list_forwards = mocker.patch(
        "jailbee.ports.list_forwards",
        return_value={f"{cfg.container_prefix}-a": [fwd]},
    )
    forwards_for = mocker.patch("jailbee.ports.forwards_for")

    result = run_apply(cfg, incus, gcfg, confirm_fn=lambda _m: False)

    list_forwards.assert_called_once_with(incus, [f"{cfg.container_prefix}-a"])
    # The already-matching forward was handed in directly, so
    # `reconcile_config_ports` never fell back to its own per-container query.
    forwards_for.assert_not_called()
    assert result.ports_changed == []


def test_apply_warns_and_continues_when_the_mirror_is_down(
    tmp_path, mocker, _no_mirror_lookup: Any
):
    """`apply` is the repair command; it must not die on the one thing the
    user might be running it to fix. The CA half already warns
    (`_read_mirror_ca_or_warn`) — the endpoint half must match."""
    from jailbee import apply as apply_mod
    from jailbee.global_config import DockerRegistryMirror, GlobalConfig
    from tests.conftest import make_cfg

    # The autouse `_no_mirror_lookup` fixture above blanket-mocks this exact
    # function to return_value=None so every other test in this module gets
    # "mirror disabled" for free. This test is testing that function's own
    # body, so it must undo just that one patch (not `mocker.stopall()`,
    # which would also tear down conftest's other autouse patches, e.g.
    # runtime-mounts and kitty-autodetect) before patching the two things
    # the real implementation actually calls.
    mocker.stop(_no_mirror_lookup)
    mocker.patch(
        "jailbee.docker_daemon.compute_mirror_endpoint",
        side_effect=ValueError("jailbee-registry-mirror container not found."),
    )
    # Patch the source module, not captured output: `warn` prints through a
    # Rich console that hard-wraps at 80 columns, so a substring assertion
    # would depend on terminal width. The helper imports `warn` lazily, so
    # this patch is what it resolves.
    warn = mocker.patch("jailbee.tui.warn")
    cfg = make_cfg(tmp_path / "repo", golden={"stacks": {"docker": True}})
    gcfg = GlobalConfig(
        docker_registry_mirror=DockerRegistryMirror(data_dir=tmp_path / "registry"),
    )

    assert apply_mod._mirror_endpoint_or_warn(cfg, mocker.MagicMock(), gcfg) is None
    warn.assert_called_once()


def test_sweep_orphan_extra_acls_deletes_acls_with_no_container(make_cfg, tmp_path, mocker):
    from jailbee.apply import _sweep_orphan_extra_acls

    cfg = make_cfg(tmp_path / "myrepo")
    incus = mocker.MagicMock()
    incus.list_containers.return_value = [
        {"name": "myrepo-live", "status": "Running", "profiles": [], "config": {}, "devices": {}}
    ]
    incus.network_acl_list.return_value = [
        "myrepo-allowlist",
        "myrepo-live-extra",
        "myrepo-gone-extra",
        "other-repo-x-extra",
    ]

    deleted = _sweep_orphan_extra_acls(cfg, incus)

    assert deleted == ["myrepo-gone-extra"]
    incus.network_acl_delete.assert_called_once_with("myrepo-gone-extra")


def test_sweep_leaves_another_repos_extra_acls_alone(make_cfg, tmp_path, mocker):
    from jailbee.apply import _sweep_orphan_extra_acls

    cfg = make_cfg(tmp_path / "myrepo")
    incus = mocker.MagicMock()
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = ["other-repo-x-extra"]

    assert _sweep_orphan_extra_acls(cfg, incus) == []
    incus.network_acl_delete.assert_not_called()


def test_sweep_leaves_a_hand_made_degenerate_acl_alone(make_cfg, tmp_path, mocker):
    """`<prefix>-extra` — prefix and suffix with nothing in between — is not
    a name any real jailbee container can produce (`extra_acl_name` always
    has a container name component before the `-extra` suffix). A hand-made
    ACL happening to be named exactly that must survive the sweep: it is an
    Incus object jailbee cannot recreate if wrongly deleted."""
    from jailbee.apply import _sweep_orphan_extra_acls

    cfg = make_cfg(tmp_path / "myrepo")
    incus = mocker.MagicMock()
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = ["myrepo-extra"]

    assert _sweep_orphan_extra_acls(cfg, incus) == []
    incus.network_acl_delete.assert_not_called()


# ---------------------------------------------------------------------------
# First-time bootstrap: a repo that never ran `jailbee init`
# ---------------------------------------------------------------------------


def test_run_apply_creates_the_repo_acl_before_refreshing_the_pool(
    make_cfg, tmp_path: Path, mocker: MockerFixture, _no_egress_refresh: Any
) -> None:
    """`jailbee new` bootstraps a scratch directory through `run_apply` — the
    repo has never run `jailbee init`, so `<prefix>-allowlist` does not exist.

    `refresh_pool` writes that ACL with `incus network acl edit`, which fails
    with "Network ACL not found" against an ACL nobody created. So `run_apply`
    must create it, and must do so *before* the refresh — not merely somewhere
    in the same run.
    """
    from jailbee.apply import run_apply
    from jailbee.egress_pool import RefreshResult
    from jailbee.global_config import GlobalConfig
    from jailbee.network import acl_name

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_acl_exists.side_effect = lambda name: (
        name == "jailbee-services"
        and any(call.args == (name,) for call in incus.network_acl_create.call_args_list)
    )
    incus.network_get.return_value = ""
    incus.profile_exists.return_value = True
    mocker.patch("jailbee.apply._profile_differs", return_value=False)

    created_before_refresh: list[bool] = []

    def _refresh(*_a: Any, **_k: Any) -> RefreshResult:
        created_before_refresh.append(incus.network_acl_create.called)
        return RefreshResult(container_prefix=cfg.container_prefix, status="ok")

    _no_egress_refresh.side_effect = _refresh

    run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _m: False)

    incus.network_acl_create.assert_any_call(acl_name(cfg))
    incus.network_acl_create.assert_any_call("jailbee-services")
    assert created_before_refresh == [True]


def test_run_apply_leaves_an_existing_acl_alone(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """The mirror image: an initialised repo's ACL is edited by `refresh_pool`,
    never re-created — `incus network acl create` on an existing name fails."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_acl_exists.return_value = True
    incus.network_get.return_value = ""
    incus.profile_exists.return_value = True
    mocker.patch("jailbee.apply._profile_differs", return_value=False)

    run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _m: False)

    incus.network_acl_create.assert_not_called()


def test_run_apply_creates_missing_profiles(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """Same bootstrap, one step further: none of the four profiles exist yet.

    `incus profile edit` does not create, and `_profile_differs` cannot even
    read a profile that isn't there — `incus profile show` exits non-zero, as
    the `profile_show` side effect here models. Every one of the four must be
    created and then filled, and reported as changed.
    """
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.incus import IncusError
    from jailbee.profiles import profile_names

    cfg = make_cfg(tmp_path)
    names = profile_names(cfg)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_acl_exists.return_value = True
    incus.network_get.return_value = ""
    incus.profile_exists.return_value = False
    incus.profile_show.side_effect = IncusError("Error: Profile not found")

    result = run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _m: False)

    created = [c[0][0] for c in incus.profile_create.call_args_list]
    assert sorted(created) == sorted([names.base, names.binds, names.net_strict, names.net_loose])
    written = [c[0][0] for c in incus.profile_set_yaml.call_args_list]
    assert sorted(written) == sorted(created)
    assert sorted(result.profiles_changed) == sorted(created)


def test_run_apply_creates_only_the_missing_profile(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """A partially-created profile set (an aborted first bootstrap) must be
    completed, not restarted: the profiles that exist keep going through the
    diff check, and only the absent one is created."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.profiles import profile_names

    cfg = make_cfg(tmp_path)
    names = profile_names(cfg)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_acl_exists.return_value = True
    incus.network_get.return_value = ""
    incus.profile_exists.side_effect = lambda name: name != names.net_loose
    differs = mocker.patch("jailbee.apply._profile_differs", return_value=False)

    result = run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _m: False)

    incus.profile_create.assert_called_once_with(names.net_loose)
    assert result.profiles_changed == [names.net_loose]
    assert names.base in result.profiles_unchanged
    assert names.net_loose not in [c[0][1] for c in differs.call_args_list]


def test_restart_one_runs_every_stage_in_the_foreground(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """`jailbee apply` opts out of detaching explicitly: its exit code has to
    mean "every container is back up and its stages ran", which one supervisor
    per container would make a lie."""
    from jailbee.apply import _restart_one

    cfg = make_cfg(
        tmp_path,
        autostart={
            "on_start": [
                {"stage": "schema", "steps": [{"name": "m", "run": "true"}]},
                {"stage": "deps", "detach": True, "steps": [{"name": "d", "run": "true"}]},
            ]
        },
    )
    incus = MagicMock(spec=Incus)
    mocker.patch("jailbee.lifecycle.boot_container")
    mocker.patch("jailbee.lifecycle.current_network_mode", return_value="loose")
    mocker.patch("jailbee.lifecycle.container_repo_dir", return_value="/home/dev/repo")
    mocker.patch("jailbee.autostart.inject_github_token")
    mocker.patch("jailbee.tmux.ensure_session")
    ran: list[str] = []
    mocker.patch(
        "jailbee.autostart.run_stages",
        side_effect=lambda c, i, n, stages, r, **kw: ran.extend(s.stage for s in stages),
    )

    _restart_one(cfg, incus, "a")

    assert ran == ["schema", "deps"]


def _strict_profile_without_services(cfg: Any, *, extra_device_key: bool = False) -> str:
    """The strict net profile as a pre-services-ACL jailbee stored it."""
    import yaml

    from jailbee.network import SERVICES_ACL
    from jailbee.profiles import net_profile_yaml

    profile = yaml.safe_load(net_profile_yaml(cfg, "strict"))
    eth0 = profile["devices"]["eth0"]
    eth0["security.acls"] = ",".join(
        a for a in eth0["security.acls"].split(",") if a != SERVICES_ACL
    )
    if extra_device_key:
        eth0["limits.egress"] = "10Mbit"
    return yaml.safe_dump(profile)


def _apply_with_strict_change(
    make_cfg: Any, tmp_path: Path, mocker: MockerFixture, old_yaml: str, *, litellm: bool
) -> list[str]:
    """Run apply with one running container; return the restart prompts shown."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo
    from jailbee.profiles import profile_names

    cfg = make_cfg(tmp_path)
    names = profile_names(cfg)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_acl_exists.return_value = True
    incus.network_get.return_value = ""
    incus.profile_exists.return_value = True
    incus.profile_show.return_value = old_yaml
    mocker.patch(
        "jailbee.apply._profile_differs", side_effect=lambda _i, n, _y: n == names.net_strict
    )
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch("jailbee.apply._restart_one")
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name=f"{tmp_path.name}-a",
                state="Running",
                network="strict",
                ip="10.0.0.1",
                memory_limit="16GiB",
                repo=tmp_path.name,
            )
        ],
    )
    prompts: list[str] = []
    gcfg = GlobalConfig.model_validate({"litellm": {"enabled": litellm}})
    result = run_apply(cfg, incus, gcfg, confirm_fn=lambda m: prompts.append(m) or False)
    assert names.net_strict in result.profiles_changed
    incus.profile_set_yaml.assert_called_once()
    return prompts


def test_services_acl_attach_alone_does_not_offer_a_restart_without_litellm(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """Every upgrader's strict profile gains `jailbee-services`; with LiteLLM off
    that ACL is empty, so asking them to restart running containers is noise."""
    old = _strict_profile_without_services(make_cfg(tmp_path))
    assert _apply_with_strict_change(make_cfg, tmp_path, mocker, old, litellm=False) == []


def test_services_acl_attach_still_offers_a_restart_with_litellm_enabled(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    old = _strict_profile_without_services(make_cfg(tmp_path))
    prompts = _apply_with_strict_change(make_cfg, tmp_path, mocker, old, litellm=True)
    assert len(prompts) == 1 and "need restart" in prompts[0]


def test_other_profile_changes_still_offer_a_restart_without_litellm(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    old = _strict_profile_without_services(make_cfg(tmp_path), extra_device_key=True)
    prompts = _apply_with_strict_change(make_cfg, tmp_path, mocker, old, litellm=False)
    assert len(prompts) == 1


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        (
            "devices: {eth0: {security.acls: a}}",
            "devices: {eth0: {security.acls: 'a,jailbee-services'}}",
            True,
        ),
        (
            "devices: {eth0: {type: nic}}",
            "devices: {eth0: {type: nic, security.acls: jailbee-services}}",
            True,
        ),
        (
            "devices: {eth0: {security.acls: a}}",
            "devices: {eth0: {security.acls: 'b,jailbee-services'}}",
            False,
        ),
        (
            "devices: {eth0: {security.acls: a}}",
            "devices: {eth0: {security.acls: 'jailbee-services,a'}}",
            False,
        ),
        ("devices: {eth0: {security.acls: a}}", "devices: {eth0: {security.acls: a}}", False),
        ("config: {x: '1'}\ndevices: {}", "config: {x: '2'}\ndevices: {}", False),
        (
            "devices: {eth0: {security.acls: a}}",
            "devices: {eth0: {security.acls: 'a,jailbee-services', mtu: '1400'}}",
            False,
        ),
    ],
)
def test_only_attaches_services_acl(old: str, new: str, expected: bool) -> None:
    from jailbee.apply import _only_attaches_services_acl

    assert _only_attaches_services_acl(old, new) is expected


def test_run_apply_removes_a_stale_litellm_service_rule(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_acl_exists.return_value = True
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    reconcile = mocker.patch("jailbee.litellm.reconcile_services_acl", return_value=True)

    run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _m: False)

    reconcile.assert_called_once_with(incus)


def test_run_apply_survives_a_failed_services_reconcile(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.incus import IncusError

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_acl_exists.return_value = True
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch("jailbee.litellm.reconcile_services_acl", side_effect=IncusError("acl busy"))

    result = run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _m: False)

    assert result.profiles_changed == []  # apply carried on past the failure


def test_apply_warns_about_profiles_without_a_proxy_instance(mocker):
    from unittest.mock import MagicMock

    from jailbee import apply
    from jailbee.global_config import GlobalConfig

    payload = {"json": {"profiles": {}}, "keys": {}, "unserved": ["work"]}
    mocker.patch("jailbee.litellm.container_sync_payload", return_value=payload)
    warn = mocker.patch("jailbee.tui.warn")
    assert apply._litellm_payload_or_warn(MagicMock(), GlobalConfig()) is payload
    assert "work" in warn.call_args.args[0] and "jailbee litellm up" in warn.call_args.args[0]


def test_apply_passes_the_repo_view_to_the_litellm_payload(make_cfg, tmp_path, mocker):
    from jailbee import apply
    from jailbee.config.models_litellm import LiteLLMRepoView
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path)
    view = LiteLLMRepoView(scope="x")
    cfg._litellm_view = view
    payload = mocker.patch("jailbee.litellm.container_sync_payload", return_value=None)
    apply._litellm_payload_or_warn(MagicMock(), GlobalConfig(), cfg.litellm_view())
    assert payload.call_args.kwargs["view"] is view


def _apply_harness(make_cfg, tmp_path, mocker):
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch("jailbee.apply._litellm_payload_or_warn", return_value=None)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo("a", "Running", "strict", "10.0.0.1", "16GiB", repo=tmp_path.name)
        ],
    )
    mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch("jailbee.litellm.sync_container")
    return cfg, incus


@pytest.mark.parametrize("no_restart", [False, True])
def test_apply_reconciles_the_proxy_and_honours_no_restart(make_cfg, tmp_path, mocker, no_restart):
    from jailbee import litellm as ll
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg, incus = _apply_harness(make_cfg, tmp_path, mocker)
    outcome = (
        ll.ReconcileResult(pending=["default"])
        if no_restart
        else ll.ReconcileResult(restarted=["default"])
    )
    reconcile = mocker.patch("jailbee.litellm.litellm_reconcile", return_value=outcome)
    info = mocker.patch("jailbee.tui.info")
    warn_plain = mocker.patch("jailbee.tui.warn_plain")

    result = run_apply(cfg, incus, GlobalConfig(), no_restart=no_restart)

    assert reconcile.call_args.kwargs["restart"] is (not no_restart)
    if no_restart:
        assert result.litellm_pending == ["default"] and result.litellm_restarted == []
        pending = [c.args[0] for c in warn_plain.call_args_list if "previous routes" in c.args[0]]
        assert pending and "--no-restart" not in pending[0]
    else:
        assert result.litellm_restarted == ["default"]
        assert any("in-flight" in c.args[0] for c in info.call_args_list)


def test_apply_reports_a_live_reload(make_cfg, tmp_path, mocker):
    from jailbee import litellm as ll
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg, incus = _apply_harness(make_cfg, tmp_path, mocker)
    mocker.patch(
        "jailbee.litellm.litellm_reconcile", return_value=ll.ReconcileResult(reloaded=["default"])
    )
    info = mocker.patch("jailbee.tui.info")
    run_apply(cfg, incus, GlobalConfig(), no_restart=False)
    assert any("without a restart" in str(c) for c in info.call_args_list)


def test_apply_names_why_a_pending_instance_could_not_reload(make_cfg, tmp_path, mocker):
    from jailbee import litellm as ll
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg, incus = _apply_harness(make_cfg, tmp_path, mocker)
    outcome = ll.ReconcileResult(pending=["default"], fallbacks={"default": "no ack"})
    mocker.patch("jailbee.litellm.litellm_reconcile", return_value=outcome)
    warn_plain = mocker.patch("jailbee.tui.warn_plain")
    run_apply(cfg, incus, GlobalConfig(), no_restart=True)
    assert any(
        "no ack" in str(c) and "previous routes" in str(c) for c in warn_plain.call_args_list
    )


def test_apply_says_a_stopped_instance_is_not_running_not_serving_old_routes(
    make_cfg, tmp_path, mocker
):
    from jailbee import litellm as ll
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg, incus = _apply_harness(make_cfg, tmp_path, mocker)
    mocker.patch(
        "jailbee.litellm.litellm_reconcile",
        return_value=ll.ReconcileResult(pending=["a", "b"], stopped=["b"]),
    )
    warn_plain = mocker.patch("jailbee.tui.warn_plain")
    run_apply(cfg, incus, GlobalConfig(), no_restart=True)
    texts = [c.args[0] for c in warn_plain.call_args_list]
    old = next(t for t in texts if "previous routes" in t)
    down = next(t for t in texts if "not running" in t)
    assert " a " in f" {old} " and " b " not in f" {old} " and "--no-restart" not in old
    assert " b " in f" {down} " and "previous routes" not in down and "--no-restart" not in down


def test_apply_flags_a_litellm_problem_so_the_cli_never_says_up_to_date(make_cfg, tmp_path, mocker):
    from jailbee import litellm as ll
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg, incus = _apply_harness(make_cfg, tmp_path, mocker)
    mocker.patch("jailbee.tui.warn_plain")
    mocker.patch("jailbee.litellm.litellm_reconcile", side_effect=RuntimeError("dns down"))
    assert run_apply(cfg, incus, GlobalConfig()).litellm_problem is True
    mocker.patch(
        "jailbee.litellm.litellm_reconcile",
        return_value=ll.ReconcileResult(needs_up="account(s) work have no proxy instance yet"),
    )
    assert run_apply(cfg, incus, GlobalConfig()).litellm_problem is True
    mocker.patch("jailbee.litellm.litellm_reconcile", return_value=ll.ReconcileResult())
    assert run_apply(cfg, incus, GlobalConfig()).litellm_problem is False


def test_apply_survives_a_failing_reconcile_and_reports_needs_up(make_cfg, tmp_path, mocker):
    from jailbee import litellm as ll
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg, incus = _apply_harness(make_cfg, tmp_path, mocker)
    warn_plain = mocker.patch("jailbee.tui.warn_plain")
    mocker.patch("jailbee.litellm.litellm_reconcile", side_effect=RuntimeError("dns down"))
    run_apply(cfg, incus, GlobalConfig(), no_restart=True)
    assert any("dns down" in c.args[0] for c in warn_plain.call_args_list)

    mocker.patch(
        "jailbee.litellm.litellm_reconcile",
        return_value=ll.ReconcileResult(
            needs_up="account work has no instance", issues=["bad.yaml"]
        ),
    )
    warn_plain.reset_mock()
    run_apply(cfg, incus, GlobalConfig(), no_restart=True)
    messages = [c.args[0] for c in warn_plain.call_args_list]
    assert any("jailbee litellm up" in m and "work" in m for m in messages)
    assert "bad.yaml" in messages


# ---- egress proxy wiring ----------------------------------------------------


def _proxy_apply_setup(make_cfg, tmp_path: Path, mocker: MockerFixture, *, entries, extras=()):
    """A run_apply with one running strict container `a` and a chosen allowlist."""
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    listed = [
        ContainerInfo(
            name="a",
            state="Running",
            network="strict",
            ip="10.0.0.1",
            memory_limit="16GiB",
            repo=tmp_path.name,
        )
    ]
    mocker.patch("jailbee.apply._list_containers", return_value=listed)
    # ``proxy_needed`` lists through lifecycle itself.
    mocker.patch("jailbee.lifecycle.list_containers", return_value=listed)
    mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch("jailbee.egress_scope.effective_repo_entries", return_value=list(entries))
    mocker.patch("jailbee.egress_scope.container_extras", return_value=list(extras))
    return cfg, incus


def test_run_apply_starts_the_proxy_for_a_repo_wildcard(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    from jailbee import egress_proxy
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg, incus = _proxy_apply_setup(make_cfg, tmp_path, mocker, entries=["*.example.com"])
    order: list[str] = []
    mocker.patch.object(egress_proxy, "proxy_up", side_effect=lambda *a, **k: order.append("up"))
    env = mocker.patch.object(
        egress_proxy, "sync_container_env_only", side_effect=lambda *a, **k: order.append("env")
    )
    rules = mocker.patch.object(
        egress_proxy, "sync_repo", side_effect=lambda *a, **k: order.append("rules")
    )
    sync = mocker.patch.object(egress_proxy, "sync_container")

    run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _m: False)

    # Proxy first, the environment per container, the repo's rules once at the end.
    assert order == ["up", "env", "rules"]
    assert egress_proxy.proxy_up.call_args.args == (incus,)
    assert callable(egress_proxy.proxy_up.call_args.kwargs["on_step"])
    assert env.call_args.args == (cfg, incus, "a", "strict")
    rules.assert_called_once_with(cfg, incus)
    sync.assert_not_called()


def test_run_apply_starts_the_proxy_for_a_container_extras_wildcard(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    from jailbee import egress_proxy
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg, incus = _proxy_apply_setup(
        make_cfg, tmp_path, mocker, entries=["example.com"], extras=["*.corp.test"]
    )
    up = mocker.patch.object(egress_proxy, "proxy_up")

    run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _m: False)

    up.assert_called_once()


def test_run_apply_without_a_wildcard_skips_the_proxy_but_still_syncs(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """The sync is what unsets a stale proxy env after the last wildcard goes."""
    from jailbee import egress_proxy
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg, incus = _proxy_apply_setup(make_cfg, tmp_path, mocker, entries=["example.com"])
    up = mocker.patch.object(egress_proxy, "proxy_up")
    env = mocker.patch.object(egress_proxy, "sync_container_env_only")
    rules = mocker.patch.object(egress_proxy, "sync_repo")

    run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _m: False)

    up.assert_not_called()
    env.assert_called_once()
    assert env.call_args.args == (cfg, incus, "a", "strict")
    rules.assert_called_once_with(cfg, incus)


@pytest.mark.parametrize("error", [RuntimeError("squid down"), IncusError("boom")])
def test_run_apply_continues_when_the_proxy_cannot_start(
    make_cfg, tmp_path: Path, mocker: MockerFixture, error: Exception
) -> None:
    from jailbee import egress_proxy
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg, incus = _proxy_apply_setup(make_cfg, tmp_path, mocker, entries=["*.example.com"])
    mocker.patch.object(egress_proxy, "proxy_up", side_effect=error)
    env = mocker.patch.object(egress_proxy, "sync_container_env_only")
    mocker.patch.object(egress_proxy, "sync_repo")
    warn = mocker.patch("jailbee.tui.warn_plain")

    run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _m: False)

    assert any("egress proxy" in c.args[0] for c in warn.call_args_list)
    env.assert_called_once()


def test_restart_one_syncs_the_proxy_with_the_current_mode(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    from jailbee import egress_proxy
    from jailbee.apply import _restart_one

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    mocker.patch("jailbee.lifecycle.boot_container")
    mocker.patch("jailbee.lifecycle.current_network_mode", return_value="strict")
    mocker.patch("jailbee.lifecycle.container_repo_dir", return_value="/home/dev/repo")
    mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch("jailbee.autostart.run_autostart")
    sync = mocker.patch.object(egress_proxy, "sync_container")

    _restart_one(cfg, incus, "a")

    sync.assert_called_once_with(cfg, incus, "a", "strict")


@pytest.mark.parametrize("needed", [True, False])
def test_ensure_egress_proxy_follows_proxy_needed(make_cfg, tmp_path, mocker, needed):
    from jailbee import apply, egress_proxy

    mocker.patch.object(egress_proxy, "proxy_needed", return_value=needed)
    mocker.patch.object(apply, "get_engine")
    mocker.patch.object(apply, "Session")
    up = mocker.patch.object(egress_proxy, "proxy_up_or_warn")
    apply._ensure_egress_proxy_or_warn(make_cfg(tmp_path), MagicMock())
    assert up.called is needed


def test_run_apply_creates_the_missing_loose_bridge_before_the_loose_profile(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """A scratch directory on a host that never ran `jailbee init` has no
    `jailbee-loose`, yet `<prefix>-net-loose` names it as its NIC's network.
    `run_apply` must create the bridge before writing that profile."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.profiles import profile_names

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_acl_exists.return_value = True
    incus.network_get.return_value = ""
    incus.network_exists.return_value = False
    incus.profile_exists.return_value = False

    run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _m: False)

    incus.network_create.assert_called_once_with("jailbee-loose")
    timeline = [(c[0], c.args) for c in incus.mock_calls]
    loose_profile = profile_names(cfg).net_loose
    assert timeline.index(("network_create", ("jailbee-loose",))) < timeline.index(
        ("profile_create", (loose_profile,))
    )


def test_run_apply_leaves_an_existing_loose_bridge_alone(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_acl_exists.return_value = True
    incus.network_get.return_value = ""
    incus.network_exists.return_value = True
    incus.profile_exists.return_value = True
    mocker.patch("jailbee.apply._profile_differs", return_value=False)

    run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _m: False)

    incus.network_create.assert_not_called()


def _apply_with_base_change(
    make_cfg: Any, tmp_path: Path, mocker: MockerFixture, *, extra_config: bool
) -> list[str]:
    """Run apply where only the base profile changed; return the restart prompts shown.

    The stored profile is the rendering without `cpu_share`; the new one sets it,
    plus an extra `container.env` key when `extra_config`.
    """
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo
    from jailbee.profiles import base_profile_yaml, profile_names

    old_cfg = make_cfg(tmp_path)
    old_yaml = base_profile_yaml(old_cfg)
    cfg = old_cfg.model_copy(
        update={"defaults": old_cfg.defaults.model_copy(update={"cpu_share": 20})}
    )
    if extra_config:
        cfg = cfg.model_copy(
            update={"container": cfg.container.model_copy(update={"env": {"FOO": "1"}})}
        )
    names = profile_names(cfg)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_acl_exists.return_value = True
    incus.network_get.return_value = ""
    incus.profile_exists.return_value = True
    incus.profile_show.return_value = old_yaml
    mocker.patch("jailbee.apply._profile_differs", side_effect=lambda _i, n, _y: n == names.base)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch("jailbee.apply._restart_one")
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name=f"{tmp_path.name}-a",
                state="Running",
                network="strict",
                ip="10.0.0.1",
                memory_limit="16GiB",
                repo=tmp_path.name,
            )
        ],
    )
    prompts: list[str] = []
    result = run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda m: prompts.append(m) or False)
    assert names.base in result.profiles_changed
    return prompts


def test_cpu_share_change_alone_does_not_offer_a_restart(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """Incus applies `limits.cpu.allowance` to running containers live; restarting
    every running container (and re-running its autostart) for it is pure load."""
    assert _apply_with_base_change(make_cfg, tmp_path, mocker, extra_config=False) == []


def test_cpu_share_change_with_other_config_still_offers_a_restart(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    prompts = _apply_with_base_change(make_cfg, tmp_path, mocker, extra_config=True)
    assert len(prompts) == 1 and "need restart" in prompts[0]


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("config: {}\ndevices: {}", "config: {limits.cpu.allowance: 20%}\ndevices: {}", True),
        (
            "config: {limits.cpu.allowance: 20%}\ndevices: {}",
            "config: {limits.cpu.allowance: 50%}\ndevices: {}",
            True,
        ),
        ("config: {limits.cpu.allowance: 20%}\ndevices: {}", "config: {}\ndevices: {}", True),
        ("config: {x: '1'}\ndevices: {}", "config: {x: '1'}\ndevices: {}", False),
        (
            "config: {x: '1'}\ndevices: {}",
            "config: {x: '2', limits.cpu.allowance: 20%}\ndevices: {}",
            False,
        ),
        (
            "config: {}\ndevices: {a: {type: disk}}",
            "config: {limits.cpu.allowance: 20%}\ndevices: {}",
            False,
        ),
    ],
)
def test_only_changes_live_config(old: str, new: str, expected: bool) -> None:
    from jailbee.apply import _only_changes_live_config

    assert _only_changes_live_config(old, new) is expected


def test_memory_change_is_live() -> None:
    from jailbee.apply import _only_changes_live_config

    assert _only_changes_live_config(
        "config: {limits.memory: 16GiB}", "config: {limits.memory: 8GiB}"
    )


def test_apply_migrates_memory_after_profile_write_and_warns_from_old_snapshot(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo
    from jailbee.profiles import base_profile_yaml, profile_names

    cfg = make_cfg(tmp_path)
    base = profile_names(cfg).base
    incus = MagicMock(spec=Incus)
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""
    incus.profile_exists.return_value = True
    applied_profiles = {base: "config: {}"}
    incus.profile_show.side_effect = lambda name: applied_profiles.get(name, "config: {}")
    incus.profile_set_yaml.side_effect = lambda name, content: applied_profiles.__setitem__(
        name, content
    )
    mocker.patch("jailbee.apply._profile_differs", side_effect=lambda _i, n, _y: n == base)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    rows = [
        ("migrated", "Running", True, 20, base, cfg.defaults.memory),
        ("following", "Running", False, 20, base, None),
        ("override", "Running", True, 20, base, "24GiB"),
        ("stopped", "Stopped", False, 20, base, None),
        ("low", "Running", False, 1, base, None),
        ("unknown", "Running", False, None, base, None),
        ("no-base", "Running", True, 20, "other-base", cfg.defaults.memory),
    ]
    containers = [
        ContainerInfo(
            name,
            state,
            "loose",
            None,
            cfg.defaults.memory,
            memory_override=override,
            memory_usage=usage * 1024**3 if usage else None,
        )
        for name, state, override, usage, _profile, _limit in rows
    ]
    mocker.patch("jailbee.apply._list_containers", return_value=containers)
    incus.list_containers.return_value = [
        {"name": name, "profiles": [profile], "config": {"limits.memory": limit} if limit else {}}
        for name, _state, _override, _usage, profile, limit in rows
    ] + [{"name": "foreign", "profiles": [base], "config": {"limits.memory": cfg.defaults.memory}}]

    result = run_apply(cfg, incus, GlobalConfig(), no_restart=True)

    assert result.memory_defaulted == ["migrated"]
    assert result.memory_low == ["migrated", "following"]
    incus.config_unset_checked.assert_called_once_with("migrated", "limits.memory")
    timeline = [(c[0], c.args) for c in incus.mock_calls]
    assert timeline.index(("profile_set_yaml", (base, base_profile_yaml(cfg)))) < timeline.index(
        ("config_unset_checked", ("migrated", "limits.memory"))
    )


def test_apply_samples_usage_before_live_memory_enforcement(make_cfg, tmp_path, mocker):
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo
    from jailbee.profiles import profile_names

    cfg = make_cfg(tmp_path)
    cfg = cfg.model_copy(update={"defaults": cfg.defaults.model_copy(update={"memory": "8GiB"})})
    base = profile_names(cfg).base
    incus = MagicMock(spec=Incus)
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""
    incus.profile_exists.return_value = True
    profiles = {base: "config: {limits.memory: 16GiB}"}
    events = []

    def write(name, content):
        events.append("write")
        profiles[name] = content

    incus.profile_show.side_effect = lambda n: profiles.get(n, "config: {}")
    incus.profile_set_yaml.side_effect = write
    incus.config_unset_checked.side_effect = lambda *args: events.append("unset")
    incus.list_containers.return_value = [
        {"name": n, "profiles": [base], "config": {"limits.memory": "8GiB"} if n == "pin" else {}}
        for n in ["following", "pin"]
    ]
    mocker.patch("jailbee.apply._profile_differs", side_effect=lambda _i, n, _y: n == base)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)

    def listing(*args):
        usage = 6 if "write" in events else 12
        events.append("usage")
        return [
            ContainerInfo(
                n,
                "Running",
                "loose",
                None,
                "16GiB",
                memory_override=n == "pin",
                memory_usage=usage * 1024**3,
            )
            for n in ["following", "pin"]
        ]

    mocker.patch("jailbee.apply._list_containers", side_effect=listing)
    result = run_apply(cfg, incus, GlobalConfig(), no_restart=True)
    assert result.memory_low == ["following", "pin"]
    assert result.memory_defaulted == ["pin"]
    assert events.index("usage") < events.index("write") < events.index("unset")


@pytest.mark.parametrize("failure", [False, True])
def test_apply_stages_app(make_cfg, tmp_path, mocker, capsys, failure):
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    events = []

    def do_stage():
        events.append("stage")
        if failure:
            raise OSError("stage broke")

    stage = mocker.patch("jailbee.container_app.stage", side_effect=do_stage)
    mocker.patch(
        "jailbee.apply.binds_profile_yaml",
        side_effect=lambda cfg: events.append("binds") or "devices: {}",
    )
    run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _: False)
    stage.assert_called_once_with()
    assert events == ["stage", "binds"]
    if failure:
        assert "stage broke" in capsys.readouterr().out


def test_run_apply_reinjects_github_token_without_a_profile_change(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """A rotated token alters no profile, so no restart happens; apply still
    rewrites the token file in every running container (and only those)."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name=name,
                state=state,
                network="loose",
                ip=None,
                memory_limit="16GiB",
                repo=tmp_path.name,
            )
            for name, state in (("a", "Running"), ("b", "Stopped"))
        ],
    )
    mocker.patch("jailbee.lifecycle.container_repo_dir", return_value="/work")
    inject = mocker.patch("jailbee.autostart.inject_github_token")
    restart_one = mocker.patch("jailbee.apply._restart_one")

    result = run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _m: False)

    assert [c.args[2] for c in inject.call_args_list] == ["a"]
    restart_one.assert_not_called()
    assert result.restarted == []


def test_run_apply_warns_and_continues_when_token_injection_fails(
    make_cfg, tmp_path: Path, mocker: MockerFixture
) -> None:
    """A failed injection is a warning, not a failure: the next container is
    still refreshed and apply does not raise."""
    from jailbee.apply import run_apply
    from jailbee.global_config import GlobalConfig
    from jailbee.lifecycle import ContainerInfo

    cfg = make_cfg(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.list_containers.return_value = []
    incus.network_acl_list.return_value = []
    incus.network_get.return_value = ""
    mocker.patch("jailbee.apply._profile_differs", return_value=False)
    mocker.patch("jailbee.apply._acl_differs", return_value=False)
    mocker.patch(
        "jailbee.apply._list_containers",
        return_value=[
            ContainerInfo(
                name=name,
                state=state,
                network="loose",
                ip=None,
                memory_limit="16GiB",
                repo=tmp_path.name,
            )
            for name, state in (("a", "Running"), ("b", "Running"))
        ],
    )
    mocker.patch("jailbee.lifecycle.container_repo_dir", return_value="/work")
    inject = mocker.patch(
        "jailbee.autostart.inject_github_token", side_effect=[IncusError("boom"), None]
    )
    warn = mocker.patch("jailbee.tui.warn")
    restart_one = mocker.patch("jailbee.apply._restart_one")

    result = run_apply(cfg, incus, GlobalConfig(), confirm_fn=lambda _m: False)

    assert [c.args[2] for c in inject.call_args_list] == ["a", "b"]
    assert any(
        "Could not refresh GH_TOKEN" in str(c) and "boom" in str(c) for c in warn.call_args_list
    )
    restart_one.assert_not_called()
    assert result.restarted == []
