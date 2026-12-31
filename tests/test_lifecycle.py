"""Tests for lifecycle (new/start/stop/destroy/ls/shell)."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock
from unittest.mock import call as mock_call

import pytest

from jailbee.autostart_plan import AutostartPlan
from jailbee.config import CONTAINER_USERNAME, NewConfig, PoolSpec, SharedCache, load_config
from jailbee.incus import IncusError
from jailbee.lifecycle import (
    NewContainerOptions,
    ResolvedContainer,
    boot_container,
    derive_container_name,
    destroy_container,
    list_containers,
    new_container,
    resolve_clone_ref,
    resolve_container_for_interactive,
    resolve_container_for_interactive_detailed,
    resolve_container_name,
    switch_network,
)
from jailbee.prompting import Cancelled, MissingValue
from jailbee.stopping import CLEAN_STOP_BUDGET
from tests.conftest import with_agent

FIXTURES = Path(__file__).parent / "fixtures"

# What `run_autostart` returns when nothing is deferred. Tests that stub it
# out with a `side_effect` must still return a plan: `new_container` reads
# `.detached` to decide whether to hand off to the supervisor.
_EMPTY_PLAN = AutostartPlan(blocking=[], detached=[])


@pytest.fixture(autouse=True)
def _mock_submodule_object_transport(mocker):
    # Lifecycle tests exercise orchestration, not host Git object availability.
    mocker.patch("jailbee.submodules.transport_submodules_to_container")


def test_format_bytes():
    from jailbee.lifecycle import _format_bytes

    assert _format_bytes(0) == "0B"
    assert _format_bytes(512) == "512B"
    assert _format_bytes(4_000_000_000) == "3.7G"
    assert _format_bytes(2 * 1024**3) == "2.0G"
    assert _format_bytes(700 * 1024**2) == "700.0M"


def test_format_duration_short_renders_compactly() -> None:
    from datetime import timedelta

    from jailbee.lifecycle import format_duration_short

    assert format_duration_short(timedelta(hours=4)) == "4h"
    assert format_duration_short(timedelta(hours=3, minutes=59)) == "3h 59m"
    assert format_duration_short(timedelta(minutes=12)) == "12m"
    assert format_duration_short(timedelta(minutes=2, seconds=30)) == "2m"
    assert format_duration_short(timedelta(seconds=45)) == "45s"
    assert format_duration_short(timedelta(seconds=0)) == "0s"
    assert format_duration_short(timedelta(seconds=-30)) == "0s"
    assert format_duration_short(timedelta(hours=24)) == "24h"


def test_ttl_cell_renders_hours_for_a_long_ttl() -> None:
    """A 4h TTL must not read as `240m`."""
    from datetime import UTC, datetime, timedelta

    from jailbee.lifecycle import ContainerInfo, ls_field_specs

    now = datetime(2026, 5, 20, 12, 0, 0, tzinfo=UTC)
    ci = ContainerInfo(
        name="myrepo-feat-x",
        state="Running",
        network="loose",
        ip=None,
        memory_limit=None,
        loose_until=now + timedelta(hours=4),
    )
    ttl = next(f for f in ls_field_specs(now=now) if f.name == "ttl")
    assert ttl.cell(ci) == "4h"


def _container(
    name="myrepo-feat-foo",
    state="Running",
    ip="10.0.0.5",
    profiles=None,
    memory="4GB",
    created_at=None,
    user_config=None,
    pid=None,
    cpu_usage=None,
    cpu_limit=None,
):
    config = {"limits.memory": memory}
    if cpu_limit is not None:
        config["limits.cpu"] = cpu_limit
    if user_config:
        config.update(user_config)
    raw = {
        "name": name,
        "status": state,
        "profiles": profiles or ["default", "myrepo-base", "myrepo-binds", "myrepo-net-strict"],
        "state": {
            "network": {"eth0": {"addresses": [{"address": ip, "family": "inet"}]}},
            "memory": {"usage": 4_000_000_000},
        },
        "config": config,
    }
    if pid is not None:
        raw["state"]["pid"] = pid
    if cpu_usage is not None:
        raw["state"]["cpu"] = {"usage": cpu_usage}
    if created_at is not None:
        raw["created_at"] = created_at
    return raw


# ---- list_containers ----


def test_list_containers_parses_alias_and_fork_of(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-feat-x",
            user_config={
                "user.jailbee.mode": "clone",
                "user.jailbee.alias": "login",
                "user.jailbee.fork_of": "myrepo-feat-a",
            },
        )
    ]
    [info] = list_containers(cfg, incus)
    assert info.alias == "login"
    assert info.fork_of == "myrepo-feat-a"
    assert info.display_name == "feat-x"
    assert info.shown_name == "login (feat-x)"


def test_list_containers_parses_orchestration_labels(make_cfg, tmp_path, mocker):
    from jailbee.orchestration import labels
    from jailbee.orchestration.runner import Runner

    mocker.patch("jailbee.orchestration.view.queued_counts", return_value={})
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-orch",
            user_config={
                labels.GRANT: (
                    '{"version":1,"max_running_children":4,"operations":["message","spawn"]}'
                )
            },
        ),
        _container(
            name="myrepo-k1",
            user_config={
                labels.SPAWNED_BY: "myrepo-orch",
                labels.STATE: "done",
                labels.RIGHTS: '{"version":1,"mounts":["data"]}',
                labels.RUNNER: Runner(agent="claude-jb", model="opus").to_label(),
            },
        ),
    ]
    infos = {c.name: c for c in list_containers(cfg, incus)}
    assert infos["myrepo-orch"].grant.limit == 4
    assert infos["myrepo-k1"].child.orchestrator == "myrepo-orch"
    assert infos["myrepo-k1"].child.state == "done"
    assert infos["myrepo-k1"].child.mounts == ("data",)
    assert infos["myrepo-k1"].child.runner == "claude-jb opus"
    assert infos["myrepo-orch"].running_children == 1
    assert infos["myrepo-k1"].orchestrator_running is True


def test_list_containers_reads_the_runner_label_into_the_card_fields(make_cfg, tmp_path, mocker):
    from jailbee.orchestration import labels
    from jailbee.orchestration.runner import Runner

    mocker.patch("jailbee.orchestration.view.queued_counts", return_value={})
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-own",
            user_config={
                labels.RUNNER: Runner(agent="claude-jb", profile="grok", model="sonnet").to_label()
            },
        ),
        _container(name="myrepo-plain"),
        _container(name="myrepo-bad", user_config={labels.RUNNER: "not a runner"}),
    ]
    infos = {c.name: c for c in list_containers(cfg, incus)}
    assert (infos["myrepo-own"].agent_runner, infos["myrepo-own"].agent_source) == (
        "grok/sonnet",
        "container",
    )
    assert (infos["myrepo-plain"].agent_runner, infos["myrepo-plain"].agent_source) == (None, None)
    assert infos["myrepo-bad"].agent_runner is None  # a corrupt label is no label


def test_list_containers_reads_queue_file(make_cfg, tmp_path, mocker):
    from jailbee.orchestration import labels

    mocker.patch("jailbee.orchestration.view.queued_counts", return_value={"myrepo-orch": 2})
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-orch", user_config={labels.GRANT: '{"version":1}'})
    ]
    [info] = list_containers(cfg, incus)
    assert info.queued_children == 2


def test_list_containers_ordinary_container_has_no_orchestration(make_cfg, tmp_path, mocker):
    mocker.patch("jailbee.orchestration.view.queued_counts", return_value={})
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [_container(name="myrepo-plain")]
    [c] = list_containers(cfg, incus)
    assert (c.grant, c.child, c.orchestrator_running) == (None, None, None)
    assert (c.running_children, c.queued_children) == (0, 0)


def test_list_containers_parses_container_egress_extras(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-a",
            user_config={
                "user.jailbee.egress_extra": '["pypi.org", "api.example.com", "pypi.org"]'
            },
        ),
        _container(name="myrepo-b", user_config={"user.jailbee.egress_extra": "not json"}),
        _container(name="myrepo-c", user_config={"user.jailbee.egress_extra": '{"a": 1}'}),
        _container(name="myrepo-d"),
    ]
    extras = {c.name: c.egress_extra for c in list_containers(cfg, incus)}
    assert extras == {
        "myrepo-a": ("api.example.com", "pypi.org"),
        "myrepo-b": (),
        "myrepo-c": (),
        "myrepo-d": (),
    }


def test_shown_name_without_alias_is_display_name(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-feat-x", user_config={"user.jailbee.alias": ""})
    ]
    [info] = list_containers(cfg, incus)
    assert info.alias is None
    assert info.shown_name == "feat-x"


def test_fork_source_strips_repo_prefix():
    from jailbee.lifecycle import ContainerInfo, fork_source

    c = ContainerInfo(
        name="myrepo-b",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        repo="myrepo",
        fork_of="myrepo-feat-a",
    )
    assert fork_source(c) == "feat-a"
    assert fork_source(replace(c, fork_of=None)) is None


def test_ls_fields_render_alias_and_a_fork_keeps_its_base():
    from jailbee.lifecycle import ContainerInfo, ls_field_specs

    c = ContainerInfo(
        name="myrepo-b",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        repo="myrepo",
        base_branch="main",
        alias="login",
        fork_of="myrepo-a",
    )
    fields = {f.name: f for f in ls_field_specs(now=datetime(2026, 1, 1, tzinfo=UTC))}
    assert fields["name"].cell(c) == "login (b)"
    assert fields["name"].json(c) == "b"
    assert fields["alias"].json(c) == "login"
    assert fields["base"].cell(c) == "main"
    assert fields["base"].json(c) == "main"


def test_name_cell_marks_orchestrator_with_helm_glyph():
    from jailbee.lifecycle import ContainerInfo, ls_field_specs
    from jailbee.orchestration.view import GrantView

    c = ContainerInfo(
        name="myrepo-orch",
        state="RUNNING",
        network=None,
        ip=None,
        memory_limit=None,
        repo="myrepo",
        base_branch="main",
    )
    fields = {f.name: f for f in ls_field_specs(now=datetime(2026, 1, 1, tzinfo=UTC))}
    assert fields["name"].cell(c) == "orch"
    granted = replace(c, grant=GrantView(1, ("spawn",), (), False, ()))
    assert fields["name"].cell(granted) == "⎈ orch"
    # Values typed back and sorting keep the plain name.
    assert fields["name"].json(granted) == "orch"
    assert fields["name"].sort(granted) == fields["name"].sort(c)


def test_list_containers_reports_attached_optional_mounts(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    mounted = _container(name="myrepo-feat-foo")
    mounted["devices"] = {
        "optional-gcloud": {"type": "disk"},
        "optional-aws": {"type": "disk"},
        "eth0": {"type": "nic"},
    }
    null_devices = _container(name="myrepo-null")
    null_devices["devices"] = None
    incus = MagicMock()
    incus.list_containers.return_value = [mounted, null_devices, _container(name="myrepo-bare")]

    result = {c.name: c for c in list_containers(cfg, incus)}

    assert result["myrepo-feat-foo"].optional_mounts == ("aws", "gcloud")
    assert result["myrepo-null"].optional_mounts == ()
    assert result["myrepo-bare"].optional_mounts == ()


def test_list_containers_returns_only_own_repo(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-feat-foo"),
        _container(
            name="other-feat-bar",
            profiles=["default", "other-base", "other-binds", "other-net-strict"],
        ),
        _container(name="unmanaged", profiles=["default"]),
    ]
    result = list_containers(cfg, incus)
    assert [c.name for c in result] == ["myrepo-feat-foo"]
    assert result[0].repo == "myrepo"


def test_list_containers_reads_given_instances_without_listing(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    instances = [
        _container(name="myrepo-feat-foo"),
        _container(name="unmanaged", profiles=["default"]),
    ]

    result = list_containers(cfg, incus, instances=instances)

    assert [c.name for c in result] == ["myrepo-feat-foo"]
    incus.list_containers.assert_not_called()


def test_list_containers_skips_null_profiles(make_cfg, tmp_path):
    """A container mid-destroy can be reported by `incus list` with
    ``"profiles": null``. The key exists with a null value, so the
    ``.get("profiles", [])`` default is bypassed — guard against it
    rather than crashing with ``TypeError: 'NoneType' object is not
    iterable``."""
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        {"name": "myrepo-deleting", "status": "Stopped", "profiles": None},
        _container(name="myrepo-feat-foo"),
    ]
    result = list_containers(cfg, incus)
    assert [c.name for c in result] == ["myrepo-feat-foo"]


def test_golden_instance_not_listed_as_branch_container(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-feat-foo"),
        _container(name="myrepo-base--golden", profiles=["default"]),
    ]
    assert [c.name for c in list_containers(cfg, incus)] == ["myrepo-feat-foo"]
    names = [c.name for c in list_containers(cfg, incus, all_repos=True)]
    assert names == ["myrepo-feat-foo"]


def test_list_containers_all_repos(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-feat-foo"),
        _container(
            name="other-feat-bar",
            profiles=["default", "other-base", "other-binds", "other-net-strict"],
        ),
        _container(name="unmanaged", profiles=["default"]),
    ]
    result = list_containers(cfg, incus, all_repos=True)
    names = [c.name for c in result]
    assert "myrepo-feat-foo" in names
    assert "other-feat-bar" in names
    assert "unmanaged" not in names
    by_name = {c.name: c.repo for c in result}
    assert by_name["myrepo-feat-foo"] == "myrepo"
    assert by_name["other-feat-bar"] == "other"


def test_list_containers_scope_filters_before_git_probe(make_cfg, tmp_path, mocker):
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope

    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="allowed-feat",
            profiles=["allowed-base"],
            user_config={"user.jailbee.repo_dir": "/allowed"},
        ),
        _container(
            name="secret-feat",
            profiles=["secret-base"],
            user_config={"user.jailbee.repo_dir": "/secret"},
        ),
    ]
    probe = mocker.patch("jailbee.lifecycle.probe_many_parallel", return_value={})

    result = list_containers(
        cfg,
        incus,
        all_repos=True,
        with_git_status=True,
        scope=RemoteRepoScope(frozenset({"secret"})),
    )

    assert [container.name for container in result] == ["allowed-feat"]
    assert probe.call_args.args[1] == [("allowed-feat", "/allowed", None)]


def test_list_containers_parses_created_at(make_cfg, tmp_path):
    from datetime import datetime

    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        # RFC3339Nano, as Incus emits it (nanosecond precision + trailing Z).
        _container(name="myrepo-feat-foo", created_at="2026-07-13T14:30:00.123456789Z"),
    ]
    (result,) = list_containers(cfg, incus)
    assert result.created_at == datetime.fromisoformat("2026-07-13T14:30:00.123456+00:00")


def test_list_containers_created_at_absent_or_zero_is_none(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-a"),  # no created_at key
        _container(name="myrepo-b", created_at="0001-01-01T00:00:00Z"),  # Go zero time
        _container(name="myrepo-c", created_at="not-a-timestamp"),
    ]
    result = {c.name: c for c in list_containers(cfg, incus)}
    assert result["myrepo-a"].created_at is None
    assert result["myrepo-b"].created_at is None
    assert result["myrepo-c"].created_at is None


def test_list_containers_sorts_newest_first(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-old", created_at="2026-01-01T00:00:00Z"),
        _container(name="myrepo-new", created_at="2026-07-13T00:00:00Z"),
        _container(name="myrepo-mid", created_at="2026-04-01T00:00:00Z"),
        # No creation time -> treated as newest (mid-creation / legacy).
        _container(name="myrepo-unknown"),
    ]
    result = [c.name for c in list_containers(cfg, incus)]
    assert result == ["myrepo-unknown", "myrepo-new", "myrepo-mid", "myrepo-old"]


def test_list_containers_extracts_network_mode(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-a",
            profiles=["default", "myrepo-base", "myrepo-binds", "myrepo-net-strict"],
        ),
        _container(
            name="myrepo-b", profiles=["default", "myrepo-base", "myrepo-binds", "myrepo-net-loose"]
        ),
    ]
    result = list_containers(cfg, incus)
    by_name = {c.name: c for c in result}
    assert by_name["myrepo-a"].network == "strict"
    assert by_name["myrepo-b"].network == "loose"


def test_list_containers_extracts_work_generation_network_mode(make_cfg, tmp_path):
    """Work-generation containers carry a `<repo>-net-work-<mode>` marker profile."""
    from jailbee.network import acl_name

    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)

    def work(name, prefix, mode, acls):
        raw = _container(
            name=name,
            profiles=["default", f"{prefix}-base", f"{prefix}-binds", f"{prefix}-net-work-{mode}"],
        )
        raw["devices"] = {
            "eth0": {
                "type": "nic",
                "network": "jailbee-work",
                "security.ipv4_filtering": "true",
                "ipv4.address": "10.0.0.2",
                "security.acls": acls,
            }
        }
        return raw

    incus = MagicMock()
    incus.list_containers.return_value = [
        work("myrepo-a", "myrepo", "strict", acl_name(cfg)),
        work("myrepo-b", "myrepo", "loose", ""),
        work("other-c", "other", "loose", ""),
    ]
    by_name = {c.name: c for c in list_containers(cfg, incus, all_repos=True)}
    assert by_name["myrepo-a"].network == "strict"
    assert by_name["myrepo-b"].network == "loose"
    assert by_name["other-c"].network == "loose"


def test_list_containers_extracts_ip_for_running(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-a", ip="10.156.171.42"),
    ]
    result = list_containers(cfg, incus)
    assert result[0].ip == "10.156.171.42"


def test_list_containers_handles_stopped_no_state(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        {
            "name": "myrepo-stopped",
            "status": "Stopped",
            "profiles": ["default", "myrepo-base", "myrepo-binds", "myrepo-net-strict"],
            "state": None,
            "config": {},
        }
    ]
    result = list_containers(cfg, incus)
    assert result[0].state == "Stopped"
    assert result[0].ip is None


def test_list_containers_handles_stopped_with_null_network(make_cfg, tmp_path):
    """Real `incus list --format json` output for a stopped container has
    state.network = null (not {} and not absent). dict.get(k, {}) returns
    None when the key is present-with-None, so each level needs ``or {}``.
    Regression for AttributeError seen after `gie stop` + `gie ls`.
    """
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        {
            "name": "myrepo-stopped",
            "status": "Stopped",
            "profiles": ["default", "myrepo-base", "myrepo-binds", "myrepo-net-loose"],
            "state": {"network": None, "memory": {"usage": 0}},
            "config": {"limits.memory": "16GiB"},
        }
    ]
    result = list_containers(cfg, incus)
    assert result[0].state == "Stopped"
    assert result[0].ip is None
    assert result[0].network == "loose"


def test_list_containers_populates_memory_usage_for_running(make_cfg, tmp_path):
    """Running container with state.memory.usage set -> memory_usage int."""
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    # _container() fixture has state.memory.usage = 4_000_000_000 for running
    incus.list_containers.return_value = [_container(name="myrepo-feat-x", state="Running")]
    result = list_containers(cfg, incus)
    assert result[0].memory_usage == 4_000_000_000


def test_list_containers_memory_usage_none_for_stopped_without_memory(make_cfg, tmp_path):
    """Stopped container without state.memory -> memory_usage is None."""
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        {
            "name": "myrepo-stopped",
            "status": "Stopped",
            "profiles": ["default", "myrepo-base", "myrepo-binds", "myrepo-net-strict"],
            "state": None,
            "config": {},
        }
    ]
    result = list_containers(cfg, incus)
    assert result[0].memory_usage is None


def test_memory_columns_are_dashboard_only_and_json_stays_stable():
    """Neither memory column is in the `ls` default table; MEM is the
    dashboard's. MEM is a live sample, so it earns its width in a view that
    refreshes and not in a one-shot listing; MEMORY LIMIT is the `--fields`
    escape hatch for the bare limit."""
    from datetime import UTC, datetime

    from jailbee.lifecycle import ls_field_specs
    from jailbee.table_format import shows_by_default_in_dashboard

    specs = ls_field_specs(now=datetime(2026, 6, 8, tzinfo=UTC), all_repos=False)
    by_name = {f.name: f for f in specs}
    for name in ("mem", "mem_used", "mem_pct", "memory_limit"):
        assert by_name[name].default_table is False
    assert shows_by_default_in_dashboard(by_name["mem_used"]) is True
    assert shows_by_default_in_dashboard(by_name["mem_pct"]) is True
    assert shows_by_default_in_dashboard(by_name["mem"]) is False
    assert shows_by_default_in_dashboard(by_name["memory_limit"]) is False
    # JSON stays backward-compatible: memory_limit is emitted, the rest opt-in.
    assert by_name["memory_limit"].default_json is True
    for name in ("mem", "mem_used", "mem_pct"):
        assert by_name[name].default_json is False
    # IP matches `ls`: off in the default table and in the dashboards alike.
    # It stays on in JSON, where scripts depend on it.
    assert by_name["ip"].default_table is False
    assert shows_by_default_in_dashboard(by_name["ip"]) is False
    assert by_name["ip"].default_json is True


def test_ls_mem_cell_formats_used_and_limit():
    """The mem cell shows 'used / limit' for running, bare limit otherwise."""
    from datetime import UTC, datetime

    from jailbee.lifecycle import ContainerInfo, ls_field_specs

    mem = next(
        f
        for f in ls_field_specs(now=datetime(2026, 6, 8, tzinfo=UTC), all_repos=False)
        if f.name == "mem"
    )
    running = ContainerInfo(
        name="r",
        state="Running",
        network=None,
        ip=None,
        memory_limit="8GiB",
        memory_usage=4_000_000_000,
    )
    assert mem.cell(running) == "3.7G / 8GiB"
    stopped = ContainerInfo(name="s", state="Stopped", network=None, ip=None, memory_limit="8GiB")
    assert mem.cell(stopped) == "8GiB"


def test_ls_created_cell_renders_local_time_or_dash():
    """The CREATED cell shows a compact local timestamp, or a dim dash."""
    from datetime import UTC, datetime

    from jailbee.lifecycle import ContainerInfo, ls_field_specs

    created = next(
        f
        for f in ls_field_specs(now=datetime(2026, 6, 8, tzinfo=UTC), all_repos=False)
        if f.name == "created"
    )
    dt = datetime(2026, 7, 13, 14, 30, tzinfo=UTC)
    dated = ContainerInfo(
        name="d", state="Running", network=None, ip=None, memory_limit=None, created_at=dt
    )
    assert created.cell(dated) == dt.astimezone().strftime("%Y-%m-%d %H:%M")
    assert created.json(dated) == dt.isoformat()

    undated = ContainerInfo(name="u", state="Running", network=None, ip=None, memory_limit=None)
    assert created.cell(undated) == "[dim]—[/dim]"
    assert created.json(undated) is None


def test_list_containers_reads_mount_deadlines(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    raw = _container(
        name="myrepo-feat-x",
        user_config={
            "user.jailbee.mode": "clone",
            "user.jailbee.mount_until.aws": "2026-10-10T12:15:00+00:00",
            "user.jailbee.mount_until.docs": "2026-10-10T12:15:00",
        },
    )
    raw["devices"] = {"optional-aws": {"type": "disk"}, "optional-docs": {"type": "disk"}}
    incus = MagicMock()
    incus.list_containers.return_value = [raw]

    info = list_containers(cfg, incus)[0]
    assert info.optional_mounts == ("aws", "docs")
    assert info.mount_until == {"aws": datetime(2026, 10, 10, 12, 15, tzinfo=UTC)}


def test_list_containers_populates_loose_until(make_cfg, tmp_path):
    from datetime import UTC, datetime

    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-feat-x",
            user_config={
                "user.jailbee.mode": "clone",
                "user.jailbee.loose_until": "2026-05-20T12:05:00+00:00",
            },
        )
    ]

    infos = list_containers(cfg, incus)
    assert infos[0].loose_until == datetime(2026, 5, 20, 12, 5, 0, tzinfo=UTC)


def test_list_containers_loose_until_none_when_unset(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-feat-x", user_config={"user.jailbee.mode": "clone"})
    ]

    infos = list_containers(cfg, incus)
    assert infos[0].loose_until is None


def test_list_containers_loose_until_corrupt_treated_as_none(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-feat-x",
            user_config={
                "user.jailbee.mode": "clone",
                "user.jailbee.loose_until": "not-a-timestamp",
            },
        )
    ]

    infos = list_containers(cfg, incus)
    assert infos[0].loose_until is None


def test_list_containers_populates_base_branch_from_label(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-feat-x",
            user_config={"user.jailbee.mode": "clone", "user.jailbee.base_branch": "develop"},
        )
    ]

    infos = list_containers(cfg, incus)
    assert infos[0].base_branch == "develop"
    assert infos[0].git_status is None


def test_list_containers_reads_the_containers_own_branch_label(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-feat-x",
            user_config={"user.jailbee.mode": "clone", "user.jailbee.branch": "Feat/X"},
        ),
        _container(name="myrepo-mounted", user_config={"user.jailbee.mode": "mount"}),
    ]

    infos = list_containers(cfg, incus)
    assert [i.branch for i in infos] == ["Feat/X", None]


@pytest.mark.parametrize(
    ("labels", "candidate"),
    [
        ({}, ("feature/local", None)),
        ({"pr": "7", "pr_branch": "feature/remote", "pr_adopted": "1"}, ("feature/remote", 7)),
        ({"pr": "7", "pr_branch": "feature/remote"}, None),
        ({"pr": "7", "pr_author": "1"}, None),
        ({"pr": "broken"}, None),
        ({"pr_inheritance_pending": "1"}, None),
        (
            {"pr": "7", "stacked_pr_branch": "feature/stack", "stacked_pr": "8"},
            ("feature/stack", 8),
        ),
    ],
)
def test_list_containers_reads_the_publish_head_not_the_review_binding(
    make_cfg, tmp_path, labels, candidate
):
    cfg = make_cfg(tmp_path, container_prefix="myrepo")
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            user_config={
                "user.jailbee.branch": "feature/local",
                **{f"user.jailbee.{name}": value for name, value in labels.items()},
            }
        ),
    ]
    info = list_containers(cfg, incus)[0]
    assert info.pr_push_candidate == candidate


def test_list_containers_base_branch_is_none_when_label_absent(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-feat-x", user_config={"user.jailbee.mode": "clone"})
    ]

    infos = list_containers(cfg, incus)
    assert infos[0].base_branch is None


def test_list_containers_populates_pr_author(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-feat-x",
            user_config={
                "user.jailbee.mode": "clone",
                "user.jailbee.pr": "123",
                "user.jailbee.pr_author": "1",
            },
        ),
    ]
    info = list_containers(cfg, incus)[0]
    assert info.pr_number == 123
    assert info.pr_author is True


def test_list_containers_populates_pr_review_checkout(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-feat-x",
            user_config={
                "user.jailbee.mode": "clone",
                "user.jailbee.pr": "456",
            },
        ),
    ]
    info = list_containers(cfg, incus)[0]
    assert info.pr_number == 456
    assert info.pr_author is False


def test_list_containers_pr_absent(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-feat-x", user_config={"user.jailbee.mode": "clone"}),
    ]
    info = list_containers(cfg, incus)[0]
    assert info.pr_number is None
    assert info.pr_author is False


def test_list_containers_pr_malformed_treated_as_none(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-feat-x",
            user_config={
                "user.jailbee.mode": "clone",
                "user.jailbee.pr": "not-a-number",
                "user.jailbee.pr_author": "1",
            },
        ),
    ]
    info = list_containers(cfg, incus)[0]
    assert info.pr_number is None
    assert info.pr_author is True


def test_list_containers_with_git_status_invokes_probe_for_running_clone_only(
    make_cfg, tmp_path, mocker
):
    from jailbee.git_status import GitStatus

    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-a",
            state="Running",
            user_config={"user.jailbee.mode": "clone", "user.jailbee.repo_dir": "/home/dev/repo"},
        ),
        _container(
            name="myrepo-b",
            state="Stopped",
            user_config={"user.jailbee.mode": "clone", "user.jailbee.repo_dir": "/home/dev/repo"},
        ),
        _container(
            name="myrepo-c",
            state="Running",
            user_config={"user.jailbee.mode": "mount", "user.jailbee.repo_dir": "/home/dev/repo"},
        ),
    ]

    probe_mock = mocker.patch(
        "jailbee.lifecycle.probe_many_parallel",
        return_value={
            "myrepo-a": GitStatus(wt="+1 -0", ahead_diff="clean", ahead_count="0", conflict="ok"),
        },
    )

    containers = list_containers(cfg, incus, with_git_status=True)
    by_name = {c.name: c for c in containers}

    probe_mock.assert_called_once()
    args, _kwargs = probe_mock.call_args
    targets = args[1]
    assert targets == [("myrepo-a", "/home/dev/repo", None)]

    assert by_name["myrepo-a"].git_status is not None
    assert by_name["myrepo-a"].git_status.wt == "+1 -0"
    assert by_name["myrepo-b"].git_status is None
    assert by_name["myrepo-c"].git_status is None


def test_listing_reads_broker_counts_for_stopped_and_failed_probes(make_cfg, tmp_path, mocker):
    from jailbee.git_status import GitStatus
    from jailbee.orchestration.store import BrokerStore, store_path

    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    root = tmp_path / "state" / "orchestration"
    root.mkdir(parents=True)
    store = BrokerStore(store_path(root))
    for uuid, name, ident, acked in (
        ("a", "myrepo-a", "1", False),
        ("a", "myrepo-a", "2", True),
        ("b", "myrepo-b", "3", False),
        ("b", "myrepo-b", "4", False),
        ("c", "other", "5", False),
    ):
        store.insert_item(uuid, name, {"id": ident, "type": "message"}, now=1, acked=acked)
    mocker.patch("jailbee.db.state_dir", return_value=root.parent)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-a", user_config={"user.jailbee.repo_dir": "/repo", "volatile.uuid": "a"}
        ),
        _container(name="myrepo-b", state="Stopped", user_config={"volatile.uuid": "b"}),
    ]
    mocker.patch(
        "jailbee.lifecycle.probe_many_parallel",
        return_value={"myrepo-a": GitStatus("?", "?", "?", "?")},
    )
    for state in ("queued", "started", "done", "failed", "refused"):
        store.insert_item(
            "a", "myrepo-a", {"id": "s-" + state, "type": "status", "state": state}, now=1
        )
    before = store_path(root).read_bytes()
    rows = {c.name: c for c in list_containers(cfg, incus, with_git_status=True)}
    assert rows["myrepo-a"].git_status.unread_inbox == 3
    assert len(store.unacked("a")) == 6
    assert rows["myrepo-b"].git_status.unread_inbox == 2
    assert rows["myrepo-b"].git_status.wt == "?"
    assert store_path(root).read_bytes() == before
    incus.exec.assert_not_called()


def test_listing_ignores_predecessor_inbox(make_cfg, tmp_path, mocker):
    from jailbee.git_status import GitStatus
    from jailbee.orchestration.store import BrokerStore, store_path

    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    root = tmp_path / "state" / "orchestration"
    root.mkdir(parents=True)
    store = BrokerStore(store_path(root))
    store.insert_item("old", "myrepo-a", {"id": "1", "type": "message"}, now=1)
    store.insert_item("old-b", "myrepo-b", {"id": "2", "type": "message"}, now=1)
    mocker.patch("jailbee.db.state_dir", return_value=root.parent)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-a", user_config={"user.jailbee.repo_dir": "/repo", "volatile.uuid": "new"}
        ),
        _container(name="myrepo-b", state="Stopped", user_config={"volatile.uuid": "new-b"}),
    ]
    mocker.patch(
        "jailbee.lifecycle.probe_many_parallel",
        return_value={"myrepo-a": GitStatus("clean", "clean", "0", "ok")},
    )
    rows = {c.name: c for c in list_containers(cfg, incus, with_git_status=True)}
    assert rows["myrepo-a"].git_status.unread_inbox == 0
    assert rows["myrepo-b"].git_status is None


def test_listing_missing_or_corrupt_store_never_writes(make_cfg, tmp_path, mocker):
    from jailbee.git_status import GitStatus

    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    state = tmp_path / "state"
    mocker.patch("jailbee.db.state_dir", return_value=state)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-a", user_config={"user.jailbee.repo_dir": "/repo", "volatile.uuid": "a"}
        ),
        _container(name="myrepo-b", state="Stopped"),
    ]
    mocker.patch(
        "jailbee.lifecycle.probe_many_parallel",
        return_value={"myrepo-a": GitStatus("clean", "clean", "0", "ok")},
    )
    missing = {c.name: c for c in list_containers(cfg, incus, with_git_status=True)}
    assert missing["myrepo-a"].git_status.unread_inbox == 0
    assert missing["myrepo-b"].git_status is None
    assert missing["myrepo-a"].inbox_unread == 0
    assert missing["myrepo-b"].inbox_unread is None  # no uuid to count by
    assert not state.exists()
    root = state / "orchestration"
    root.mkdir(parents=True)
    db = root / "broker.db"
    db.write_bytes(b"not sqlite")
    corrupt = {c.name: c for c in list_containers(cfg, incus, with_git_status=True)}
    assert corrupt["myrepo-a"].git_status.unread_inbox is None
    assert corrupt["myrepo-b"].git_status is None
    assert corrupt["myrepo-a"].inbox_unread is None
    assert db.read_bytes() == b"not sqlite"
    assert list(root.iterdir()) == [db]
    incus.exec.assert_not_called()


def test_list_containers_passes_base_branch_to_probe(make_cfg, tmp_path, mocker):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-feat-bb",
            state="Running",
            user_config={
                "user.jailbee.mode": "clone",
                "user.jailbee.repo_dir": "/home/dev/repo",
                "user.jailbee.base_branch": "dev",
            },
        ),
    ]

    probe_mock = mocker.patch(
        "jailbee.lifecycle.probe_many_parallel",
        return_value={},
    )

    list_containers(cfg, incus, with_git_status=True)

    probe_mock.assert_called_once()
    args, _kwargs = probe_mock.call_args
    targets = args[1]
    assert targets == [("myrepo-feat-bb", "/home/dev/repo", "dev")]
    assert args[2] == cfg.default_branch


def test_list_containers_passes_the_host_head_to_the_probe(make_cfg, tmp_path, mocker):
    """One `git rev-parse HEAD` per listing, not per container."""
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-feat-a",
            state="Running",
            user_config={
                "user.jailbee.mode": "clone",
                "user.jailbee.repo_dir": "/home/dev/repo",
                "user.jailbee.base_branch": "main",
            },
        ),
        _container(
            name="myrepo-feat-b",
            state="Running",
            user_config={
                "user.jailbee.mode": "clone",
                "user.jailbee.repo_dir": "/home/dev/repo",
                "user.jailbee.base_branch": "main",
            },
        ),
    ]
    head = mocker.patch("jailbee.lifecycle.get_head_sha", return_value="deadbeef")
    probe = mocker.patch(
        "jailbee.lifecycle.probe_many_parallel",
        return_value={},
    )

    list_containers(cfg, incus, with_git_status=True)

    # Two containers, one host-side rev-parse.
    assert head.call_count == 1
    assert probe.call_args.kwargs["host_head"] == "deadbeef"


def test_listing_snapshots_moved_host_branch_once_for_two_workers(make_cfg, tmp_path, mocker):
    from jailbee.host_target import TargetSnapshot

    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name=f"myrepo-worker-{n}",
            user_config={
                "user.jailbee.repo_dir": "/repo",
                "user.jailbee.base_branch": "vaaka-combined",
            },
        )
        for n in (1, 2)
    ]
    snapshot = TargetSnapshot(
        "vaaka-combined",
        "moved-outside-jb",
        "local",
        "refs/remotes/origin/vaaka-combined",
        "unavailable",
    )
    resolve = mocker.patch("jailbee.lifecycle.resolve_target", return_value=snapshot)
    probe = mocker.patch("jailbee.lifecycle.probe_many_parallel", return_value={})

    list_containers(cfg, incus, with_git_status=True)

    resolve.assert_called_once_with(repo, "vaaka-combined", cfg.upstream_remote)
    assert probe.call_args.kwargs["target_by_name"] == {
        "myrepo-worker-1": snapshot,
        "myrepo-worker-2": snapshot,
    }


def test_listing_gives_pr_bound_containers_their_pr_head_as_the_sync_target(
    make_cfg, tmp_path, mocker
):
    """A PR-bound container compares with the PR head the host last fetched;
    its siblings bound to the same PR share one ref read, and a plain
    container keeps the host branch."""
    from jailbee.host_target import SyncTarget, TargetSnapshot

    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name=f"myrepo-review-{n}",
            user_config={"user.jailbee.repo_dir": "/repo", "user.jailbee.pr": "12"},
        )
        for n in (1, 2)
    ] + [
        _container(name="myrepo-plain", user_config={"user.jailbee.repo_dir": "/repo"}),
        _container(
            name="myrepo-unfetched",
            user_config={"user.jailbee.repo_dir": "/repo", "user.jailbee.pr": "13"},
        ),
    ]
    host = TargetSnapshot(cfg.default_branch, "host-sha", "local", "refs/x", "equal")
    mocker.patch("jailbee.lifecycle.resolve_target", return_value=host)
    rev_parse = mocker.patch(
        "jailbee.git.rev_parse",
        side_effect=lambda _root, ref: {"refs/jailbee/pr/12/head": "pr-sha"}.get(ref),
    )
    probe = mocker.patch("jailbee.lifecycle.probe_many_parallel", return_value={})
    mocker.patch("jailbee.lifecycle.get_head_sha", return_value=None)

    list_containers(cfg, incus, with_git_status=True)

    sync = probe.call_args.kwargs["sync_by_name"]
    pr12 = SyncTarget("pr", "PR #12", "pr-sha", "refs/jailbee/pr/12/head")
    assert sync["myrepo-review-1"] == sync["myrepo-review-2"] == pr12
    assert (sync["myrepo-plain"].kind, sync["myrepo-plain"].fallback) == ("host", False)
    assert sync["myrepo-plain"].sha == "host-sha"
    assert (sync["myrepo-unfetched"].kind, sync["myrepo-unfetched"].fallback) == ("host", True)
    pr_reads = [c.args[1] for c in rev_parse.call_args_list]
    assert sorted(pr_reads) == ["refs/jailbee/pr/12/head", "refs/jailbee/pr/13/head"]


def test_listing_gives_orchestrated_children_their_orchestrator_as_the_sync_target(
    make_cfg, tmp_path, mocker
):
    """A child (even a pr-kind one, even one forked from its orchestrator)
    compares with its orchestrator's HEAD from the previous pass; a stopped
    or unseen orchestrator falls back to the host branch, marked. A fork is
    an independent line of work: it compares with its own target branch (its
    PR head when PR-bound), never with its fork source."""
    from jailbee.host_target import ParentHead, TargetSnapshot

    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    spawned = "user.jailbee.spawned_by"
    last_import = "user.jailbee.orchestration.last_import"
    fork_of = "user.jailbee.fork_of"
    rd = {"user.jailbee.repo_dir": "/repo"}
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-orch", user_config=rd),
        _container(name="myrepo-off", state="Stopped", user_config=rd),
        _container(
            name="myrepo-kid",
            user_config={
                **rd,
                spawned: "myrepo-orch",
                last_import: "imported-sha",
                "user.jailbee.pr": "12",
            },
        ),
        _container(
            name="myrepo-forkkid",
            user_config={**rd, spawned: "myrepo-orch", fork_of: "myrepo-orch"},
        ),
        _container(name="myrepo-fork", user_config={**rd, fork_of: "myrepo-orch"}),
        _container(
            name="myrepo-prfork",
            user_config={**rd, fork_of: "myrepo-orch", "user.jailbee.pr": "12"},
        ),
        _container(name="myrepo-orphan", user_config={**rd, spawned: "myrepo-off"}),
        _container(name="myrepo-unseen", user_config={**rd, spawned: "myrepo-gone"}),
        _container(name="myrepo-gonefork", user_config={**rd, fork_of: "myrepo-gone"}),
    ]
    host = TargetSnapshot(cfg.default_branch, "host-sha", "local", "refs/x", "equal")
    mocker.patch("jailbee.lifecycle.resolve_target", return_value=host)
    mocker.patch(
        "jailbee.git.rev_parse",
        side_effect=lambda _root, ref: {
            "refs/jailbee/forkkid/HEAD": "pin-sha",
            "refs/jailbee/pr/12/head": "pr-sha",
        }.get(ref),
    )
    probe = mocker.patch("jailbee.lifecycle.probe_many_parallel", return_value={})
    mocker.patch("jailbee.lifecycle.get_head_sha", return_value=None)

    list_containers(
        cfg,
        incus,
        with_git_status=True,
        parent_heads={
            "myrepo-orch": ParentHead("orch-sha", 50.0),
            "myrepo-off": ParentHead("old-sha", 40.0),
        },
    )

    sync = probe.call_args.kwargs["sync_by_name"]
    kid, forkkid = sync["myrepo-kid"], sync["myrepo-forkkid"]
    assert (kid.kind, kid.label, kid.sha, kid.ahead_sha, kid.seen_at) == (
        "parent",
        "orch",
        "orch-sha",
        "imported-sha",
        50.0,
    )
    assert (forkkid.kind, forkkid.sha, forkkid.ahead_sha) == ("parent", "orch-sha", "pin-sha")
    for name, parent in (("myrepo-orphan", "off"), ("myrepo-unseen", "gone")):
        t = sync[name]
        assert (t.kind, t.sha, t.fallback, t.parent) == ("host", "host-sha", True, parent)
    for name in ("myrepo-fork", "myrepo-gonefork"):
        t = sync[name]
        assert (t.kind, t.sha, t.fallback, t.parent) == ("host", "host-sha", False, None)
    prfork = sync["myrepo-prfork"]
    assert (prfork.kind, prfork.sha, prfork.parent) == ("pr", "pr-sha", None)


def test_all_repos_uses_foreign_config_and_never_reads_excluded_or_orphan_refs(
    make_cfg, tmp_path, mocker, db_session, db_engine
):
    from datetime import UTC, datetime

    from jailbee.db.models import RegisteredRepo
    from jailbee.host_target import TargetSnapshot
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope

    root = tmp_path / "foreign"
    root.mkdir()
    cfg = make_cfg(tmp_path / "mine")
    foreign_cfg = make_cfg(root).model_copy(update={"upstream_remote": "fork"})
    db_session.add(
        RegisteredRepo(
            container_prefix="foreign", repo_root=str(root), registered_at=datetime.now(UTC)
        )
    )
    db_session.add(
        RegisteredRepo(
            container_prefix="missing",
            repo_root=str(tmp_path / "gone"),
            registered_at=datetime.now(UTC),
        )
    )
    db_session.add(
        RegisteredRepo(
            container_prefix="secret",
            repo_root=str(tmp_path / "secret"),
            registered_at=datetime.now(UTC),
        )
    )
    db_session.commit()
    mocker.patch("jailbee.db.get_engine", return_value=db_engine)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name=f"{prefix}-work",
            profiles=[f"{prefix}-base"],
            user_config={"user.jailbee.repo_dir": "/repo", "user.jailbee.base_branch": "dev"},
        )
        for prefix in ("foreign", "missing", "secret")
    ]
    load = mocker.patch("jailbee.config.load_repo_config", return_value=foreign_cfg)
    resolved = TargetSnapshot("dev", "foreign-sha", "local", "refs/remotes/fork/dev", "unavailable")
    resolve = mocker.patch("jailbee.lifecycle.resolve_target", return_value=resolved)
    probe = mocker.patch("jailbee.lifecycle.probe_many_parallel", return_value={})

    infos = list_containers(
        cfg,
        incus,
        all_repos=True,
        with_git_status=True,
        scope=RemoteRepoScope(frozenset({"secret"})),
    )

    assert {c.name for c in infos} == {"foreign-work", "missing-work"}
    load.assert_called_once_with(root)
    resolve.assert_called_once_with(root, "dev", "fork")
    by_name = probe.call_args.kwargs["target_by_name"]
    assert by_name["foreign-work"] == resolved
    assert by_name["missing-work"].sha is None
    assert by_name["missing-work"].source == "unavailable"
    assert probe.call_args.kwargs["host_head_by_name"] == {
        "foreign-work": None,
        "missing-work": None,
    }


def test_all_repos_legacy_foreign_uses_its_own_default_without_colliding_with_labeled_base(
    make_cfg, tmp_path, mocker, db_session, db_engine
):
    from datetime import UTC, datetime

    from jailbee.db.models import RegisteredRepo
    from jailbee.host_target import TargetSnapshot

    root = tmp_path / "foreign"
    root.mkdir()
    cfg = make_cfg(tmp_path / "mine")
    foreign_cfg = make_cfg(root).model_copy(
        update={"default_branch": "develop", "upstream_remote": "fork"}
    )
    assert cfg.default_branch != foreign_cfg.default_branch
    db_session.add(
        RegisteredRepo(
            container_prefix="foreign", repo_root=str(root), registered_at=datetime.now(UTC)
        )
    )
    db_session.commit()
    mocker.patch("jailbee.db.get_engine", return_value=db_engine)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name=f"foreign-legacy-{n}",
            profiles=["foreign-base"],
            user_config={"user.jailbee.repo_dir": "/repo"},
        )
        for n in (1, 2)
    ] + [
        _container(
            name="foreign-explicit-main",
            profiles=["foreign-base"],
            user_config={
                "user.jailbee.repo_dir": "/repo",
                "user.jailbee.base_branch": cfg.default_branch,
            },
        )
    ]
    load = mocker.patch("jailbee.config.load_repo_config", return_value=foreign_cfg)
    snapshots = {
        branch: TargetSnapshot(
            branch, f"{branch}-sha", "local", f"refs/remotes/fork/{branch}", "equal"
        )
        for branch in ("develop", cfg.default_branch)
    }
    resolve = mocker.patch(
        "jailbee.lifecycle.resolve_target",
        side_effect=lambda _root, branch, _upstream: snapshots[branch],
    )
    probe = mocker.patch("jailbee.lifecycle.probe_many_parallel", return_value={})

    list_containers(cfg, incus, all_repos=True, with_git_status=True)

    load.assert_called_once_with(root)
    assert resolve.call_count == 2
    resolve.assert_any_call(root, "develop", "fork")
    resolve.assert_any_call(root, cfg.default_branch, "fork")
    assert probe.call_args.kwargs["target_by_name"] == {
        "foreign-legacy-1": snapshots["develop"],
        "foreign-legacy-2": snapshots["develop"],
        "foreign-explicit-main": snapshots[cfg.default_branch],
    }


# ---- _resolve_local_on_host ----


def test_resolve_local_on_host_fills_in_from_host_objects(make_cfg, tmp_path, mocker):
    """The container did not hold the host's tip, but the host holds the
    container's HEAD — a previous `gie git pull` put it there."""
    from jailbee.git_status import GitStatus
    from jailbee.lifecycle import _resolve_local_on_host

    cfg = make_cfg(tmp_path)
    status = GitStatus(
        wt="clean", ahead_diff="clean", ahead_count="0", conflict="ok", head_sha="abc123"
    )
    mocker.patch("jailbee.lifecycle.has_commit", return_value=True)
    mocker.patch(
        "jailbee.lifecycle.diff_shortstat_between",
        return_value=" 2 files changed, 12 insertions(+), 3 deletions(-)",
    )
    mocker.patch("jailbee.lifecycle.count_commits_between", return_value="3")

    out = _resolve_local_on_host(cfg, status)

    assert out.local_diff == "+12 -3"
    assert out.local_count == "3"


def test_resolve_local_on_host_is_a_noop_when_the_container_answered(make_cfg, tmp_path, mocker):
    from jailbee.git_status import GitStatus
    from jailbee.lifecycle import _resolve_local_on_host

    cfg = make_cfg(tmp_path)
    status = GitStatus(
        wt="clean",
        ahead_diff="clean",
        ahead_count="0",
        conflict="ok",
        head_sha="abc123",
        local_diff="+1 -1",
        local_count="1",
    )
    has = mocker.patch("jailbee.lifecycle.has_commit")

    assert _resolve_local_on_host(cfg, status) is status
    has.assert_not_called()


def test_resolve_local_on_host_is_a_noop_without_a_head_sha(make_cfg, tmp_path, mocker):
    from jailbee.git_status import GitStatus
    from jailbee.lifecycle import _resolve_local_on_host

    cfg = make_cfg(tmp_path)
    status = GitStatus(wt="?", ahead_diff="?", ahead_count="?", conflict="?")
    has = mocker.patch("jailbee.lifecycle.has_commit")

    assert _resolve_local_on_host(cfg, status) is status
    has.assert_not_called()


def test_resolve_local_on_host_stays_unknown_when_neither_side_has_the_objects(
    make_cfg, tmp_path, mocker
):
    from jailbee.git_status import GitStatus
    from jailbee.lifecycle import _resolve_local_on_host

    cfg = make_cfg(tmp_path)
    status = GitStatus(
        wt="clean", ahead_diff="clean", ahead_count="0", conflict="ok", head_sha="abc123"
    )
    mocker.patch("jailbee.lifecycle.has_commit", return_value=False)

    out = _resolve_local_on_host(cfg, status)

    assert out.local_diff == "?"
    assert out.local_count == "?"


def test_resolve_local_on_host_stays_unknown_when_the_host_diff_fails(make_cfg, tmp_path, mocker):
    """A present object but a failing diff must not be reported as clean."""
    from jailbee.git_status import GitStatus
    from jailbee.lifecycle import _resolve_local_on_host

    cfg = make_cfg(tmp_path)
    status = GitStatus(
        wt="clean", ahead_diff="clean", ahead_count="0", conflict="ok", head_sha="abc123"
    )
    mocker.patch("jailbee.lifecycle.has_commit", return_value=True)
    mocker.patch("jailbee.lifecycle.diff_shortstat_between", return_value=None)
    mocker.patch("jailbee.lifecycle.count_commits_between", return_value="3")

    out = _resolve_local_on_host(cfg, status)

    assert out.local_diff == "?"
    assert out.local_count == "?"


def test_list_containers_default_does_not_invoke_probe(make_cfg, tmp_path, mocker):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-a", state="Running", user_config={"user.jailbee.mode": "clone"})
    ]

    probe_mock = mocker.patch("jailbee.lifecycle.probe_many_parallel")
    list_containers(cfg, incus)
    probe_mock.assert_not_called()


def test_list_containers_makes_no_config_get_calls(make_cfg, tmp_path, mocker):
    """The refactor reads user.jailbee.* from the incus list payload, not via
    per-key `incus config get`. Pin that: list_containers must never call
    incus.config_get (its whole purpose is to avoid those subprocess spawns).
    """
    from jailbee.git_status import GitStatus

    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-feat-x",
            user_config={
                "user.jailbee.mode": "clone",
                "user.jailbee.base_branch": "main",
                "user.jailbee.repo_dir": "/home/dev/repo",
                "user.jailbee.pr": "123",
                "user.jailbee.pr_author": "1",
            },
        ),
    ]

    mocker.patch(
        "jailbee.lifecycle.probe_many_parallel",
        return_value={
            "myrepo-feat-x": GitStatus(
                wt="+0 -0", ahead_diff="clean", ahead_count="0", conflict="ok"
            ),
        },
    )

    list_containers(cfg, incus, with_git_status=True, with_background=True)

    incus.config_get.assert_not_called()


def test_list_containers_threads_fast_and_timeout(mocker, tmp_path):
    """lifecycle passes the completion knobs straight through to Incus."""
    from jailbee.lifecycle import list_containers
    from tests.conftest import make_cfg

    repo_root = tmp_path / "myrepo"
    repo_root.mkdir()
    cfg = make_cfg(repo_root)
    incus = mocker.MagicMock()
    incus.list_containers.return_value = []

    list_containers(  # timing-policy: mock checks forwarded timeout
        cfg, incus, fast=True, timeout=2
    )

    incus.list_containers.assert_called_once_with(  # timing-policy: mock checks forwarded timeout
        fast=True, timeout=2
    )


def test_list_containers_tolerates_null_state_from_fast(mocker, tmp_path):
    """`--fast` returns state: null; the container must still be listed."""
    from jailbee.lifecycle import list_containers
    from tests.conftest import make_cfg

    repo_root = tmp_path / "myrepo"
    repo_root.mkdir()
    cfg = make_cfg(repo_root)
    incus = mocker.MagicMock()
    incus.list_containers.return_value = [
        {
            "name": "myrepo-feat-foo",
            "status": "Running",
            "profiles": ["myrepo-base"],
            "config": {},
            "state": None,
        }
    ]

    infos = list_containers(cfg, incus, fast=True)

    assert [c.name for c in infos] == ["myrepo-feat-foo"]
    assert infos[0].ip is None
    assert infos[0].memory_usage is None


def test_new_container_sets_default_base_branch_label(make_cfg, tmp_path, mocker):
    """Default flow tags container with cfg.default_branch as base_branch."""
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo, default_branch="main")
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        return_value=False,
    )
    mocker.patch(
        "jailbee.lifecycle.rev_parse_remote",
        return_value="abc1234",
    )
    mocker.patch("jailbee.lifecycle.fetch_remote_ref")

    opts = NewContainerOptions(
        container_branch="feat/foo",
        name=None,
        network="strict",
        memory="4GB",
        cpu=4,
        from_base="gie-golden",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    calls = [c for c in incus.config_set.call_args_list if c.args[1] == "user.jailbee.base_branch"]
    assert len(calls) == 1
    assert calls[0].args[2] == "main"
    from jailbee import container_bindings

    assert container_bindings.sync.call_args_list == [
        mock_call(incus, "myrepo-feat-foo", cfg=cfg),
        mock_call(incus, "myrepo-feat-foo", cfg=cfg),
    ]


def test_new_container_uses_explicit_base_branch_label_when_provided(make_cfg, tmp_path, mocker):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo, default_branch="main")
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        side_effect=lambda root, remote, b: b == "feat/foo",
    )
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=True,
    )

    opts = NewContainerOptions(
        container_branch="feat/foo",
        name=None,
        network="strict",
        memory="4GB",
        cpu=4,
        from_base="gie-golden",
        clone=True,
        autostart=False,
        base_branch_label="develop",
    )
    new_container(cfg, incus, opts)

    calls = [c for c in incus.config_set.call_args_list if c.args[1] == "user.jailbee.base_branch"]
    assert calls[0].args[2] == "develop"


@pytest.mark.parametrize(
    "extra,expected",
    [
        ({"base": "develop"}, "true"),
        ({}, "false"),
        # Lifecycle-level contract only: an explicit `base` marks "true" whatever
        # label override accompanies it (the CLI itself rejects `--pr N --base X`).
        ({"base": "develop", "base_branch_label": "dev"}, "true"),
        ({"base_branch_label": "dev"}, "false"),
        # A fork inherits its source's marker; a legacy source leaves none.
        ({"fork_of": "p-src", "base_explicit_label": "true"}, "true"),
        ({"fork_of": "p-src", "base_explicit_label": "false"}, "false"),
        ({"fork_of": "p-src"}, None),
    ],
)
def test_new_container_base_explicit_marker(make_cfg, tmp_path, mocker, extra, expected):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo, default_branch="main")
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value="base" in extra)
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value="abc1234")
    mocker.patch("jailbee.lifecycle.fetch_remote_ref")
    opts = NewContainerOptions(
        container_branch="feat/foo",
        name=None,
        network="strict",
        memory="4GB",
        cpu=4,
        from_base="gie-golden",
        clone=True,
        autostart=False,
        **extra,
    )
    new_container(cfg, incus, opts)
    marked = [
        c.args[2]
        for c in incus.config_set.call_args_list
        if c.args[1] == "user.jailbee.base_explicit"
    ]
    assert marked == ([expected] if expected is not None else [])


def _fork_label_calls(make_cfg, tmp_path, mocker, **extra):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo, default_branch="main")
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=False)
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value="abc1234")
    mocker.patch("jailbee.lifecycle.fetch_remote_ref")
    opts = NewContainerOptions(
        container_branch="feat/foo",
        name=None,
        network="strict",
        memory="4GB",
        cpu=4,
        from_base="gie-golden",
        clone=True,
        autostart=False,
        **extra,
    )
    new_container(cfg, incus, opts)
    return incus.config_set.call_args_list


def test_new_container_writes_fork_of_label(make_cfg, tmp_path, mocker):
    calls = [
        c
        for c in _fork_label_calls(make_cfg, tmp_path, mocker, fork_of="myrepo-src")
        if c.args[1] == "user.jailbee.fork_of"
    ]
    assert len(calls) == 1
    assert calls[0].args[2] == "myrepo-src"


def test_new_container_without_fork_of_writes_no_label(make_cfg, tmp_path, mocker):
    assert not [
        c
        for c in _fork_label_calls(make_cfg, tmp_path, mocker)
        if c.args[1] == "user.jailbee.fork_of"
    ]


def test_new_container_writes_inherited_labels(make_cfg, tmp_path, mocker):
    labels = {"user.jailbee.pr": "4", "user.jailbee.pr_adopted": "1"}
    calls = _fork_label_calls(make_cfg, tmp_path, mocker, inherited_labels=labels)
    assert {(c.args[1], c.args[2]) for c in calls} >= set(labels.items())


def _new_container_with(make_cfg, tmp_path, mocker, **opts_extra):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo, default_branch="main")
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=False)
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value="abc1234")
    mocker.patch("jailbee.lifecycle.fetch_remote_ref")
    fields: dict = {
        "container_branch": "feat/foo",
        "name": None,
        "network": "strict",
        "memory": "4GB",
        "cpu": 4,
        "from_base": "gie-golden",
        "clone": True,
        "autostart": False,
    }
    if opts_extra.get("mount"):
        fields["container_branch"] = ""
        fields["name"] = f"{cfg.container_prefix}-mountsmoke"
    fields.update(opts_extra)
    new_container(cfg, incus, NewContainerOptions(**fields))
    return incus


def test_new_container_applies_default_profile(make_cfg, tmp_path, mocker):
    apply = mocker.patch("jailbee.orchestration.commands.apply_default_profile")
    _new_container_with(make_cfg, tmp_path, mocker)
    apply.assert_called_once()
    assert apply.call_args.args[2].startswith("myrepo-")


def test_mount_mode_new_container_skips_default_profile(make_cfg, tmp_path, mocker):
    apply = mocker.patch("jailbee.orchestration.commands.apply_default_profile")
    _new_container_with(make_cfg, tmp_path, mocker, mount=True, clone=False)
    apply.assert_not_called()


def test_default_profile_failure_only_warns(make_cfg, tmp_path, mocker):
    mocker.patch(
        "jailbee.orchestration.commands.apply_default_profile",
        side_effect=RuntimeError("boom"),
    )
    warn = mocker.patch("jailbee.lifecycle.warn")
    _new_container_with(make_cfg, tmp_path, mocker)
    assert any("boom" in str(c.args[0]) for c in warn.call_args_list)


def test_resolve_container_for_interactive_uses_with_git_status(make_cfg, tmp_path, mocker):
    """The interactive picker path fetches git status for richer labels."""
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()

    list_mock = mocker.patch(
        "jailbee.lifecycle.list_containers",
        return_value=[],
    )

    try:
        resolve_container_for_interactive(cfg, incus, None)
    except MissingValue:
        # We expect a MissingValue ("no managed containers found"). We
        # care about how list_containers was called, not the resolution.
        pass

    assert list_mock.call_args.kwargs.get("with_git_status") is True


def test_new_container_mount_mode_uses_default_branch_label(make_cfg, tmp_path, mocker):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo, default_branch="main")
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="",
        name=f"{cfg.container_prefix}-mountsmoke",
        network="strict",
        memory="4GB",
        cpu=4,
        from_base="gie-golden",
        clone=False,
        autostart=False,
        mount=True,
    )
    new_container(cfg, incus, opts)

    calls = [c for c in incus.config_set.call_args_list if c.args[1] == "user.jailbee.base_branch"]
    assert len(calls) == 1
    assert calls[0].args[2] == "main"


def test_switch_network_does_not_touch_loose_labels(make_cfg, tmp_path, mocker):
    """Invariant: switch_network is the low-level primitive; CLI-layer
    label lifecycle must not leak into autostart/internal callers."""
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [_container(name="myrepo-feat-x")]
    mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch("jailbee.hosts.clear_hosts")
    mocker.patch("jailbee.egress_scope.apply_container_acl")

    switch_network(cfg, incus, "myrepo-feat-x", "strict")

    set_calls = list(incus.config_set.call_args_list)
    unset_calls = list(incus.config_unset.call_args_list)
    for call in set_calls + unset_calls:
        assert "user.jailbee.loose_until" not in call.args
        assert "user.jailbee.loose_revert_to" not in call.args


# ---- derive_container_name ----


def test_derive_container_name_replaces_slashes(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    assert derive_container_name(cfg, "feat/dimension-groups") == "myrepo-feat-dimension-groups"


def test_derive_container_name_strips_dot_prefixes(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    assert derive_container_name(cfg, "scratch/.hidden") == "myrepo-scratch-hidden"


def test_derive_container_name_lowercases(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    assert derive_container_name(cfg, "Feat/MyBranch") == "myrepo-feat-mybranch"


def test_derive_container_name_sanitizes_punctuation(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    # `#` is legal in git refs but not in Incus names — sanitize, don't reject.
    assert derive_container_name(cfg, "feat/#14633-work-time") == "myrepo-feat-14633-work-time"


def test_derive_container_name_sanitizes_whitespace(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    assert derive_container_name(cfg, "feat/with spaces") == "myrepo-feat-with-spaces"


def test_derive_container_name_collapses_dash_runs(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    assert derive_container_name(cfg, "feat//double--slash") == "myrepo-feat-double-slash"


def test_derive_container_name_validates_full_prefixed_name(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    with pytest.raises(ValueError, match="invalid container name"):
        derive_container_name(cfg, "...")


# ---- new_container ----


def _cfg_for_new(tmp_path, *, clone_from="local", autofetch=False):
    """Build a Config for new_container tests.

    Defaults to local clone mode so legacy tests (which assert the
    classic `git clone --branch <default>` flow) keep working without
    setting up host-side fetch/rev-parse mocks. Origin-mode tests opt
    in with ``clone_from="origin"``.
    """
    cfg = load_config(FIXTURES / "full_config.yaml")
    cfg = cfg.model_copy(
        update={
            "shared_dir": tmp_path / "shared",
            "new": NewConfig(clone_from=clone_from, autofetch=autofetch),
        }
    )
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    (repo / ".git").mkdir()
    object.__setattr__(cfg, "repo_root", repo)
    object.__setattr__(cfg, "default_branch", "dev")
    object.__setattr__(cfg, "container_prefix", repo.name)
    return cfg


@pytest.mark.parametrize("failure", [None, "existing", "preflight", "create"])
def test_new_clears_old_outcomes_only_after_instance_created(tmp_path, mocker, failure):
    from jailbee import autostart_outcomes

    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.list_containers.return_value = []
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    name = "repo-feat-x"
    autostart_outcomes.record(name, "on_start", "old", "step", "fail")
    path = autostart_outcomes.outcomes_path(name)
    if failure == "existing":
        incus.list_containers.return_value = [{"name": name, "profiles": ["repo-base"]}]
    elif failure == "preflight":
        incus.profile_exists.return_value = False
    elif failure == "create":
        incus.init.side_effect = RuntimeError("creation failed")

    def at_profile_assign(*args):
        assert not path.exists(), "new instance inherited the old outcomes"

    incus.profile_assign.side_effect = at_profile_assign
    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    if failure:
        with pytest.raises((ValueError, RuntimeError)):
            new_container(cfg, incus, opts)
        assert path.exists()
    else:
        new_container(cfg, incus, opts)
        assert not path.exists()


def test_new_container_creates_on_the_requested_storage_pool(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
        storage_pool="cow",
    )
    new_container(cfg, incus, opts)

    incus.init.assert_called_once_with("gisgro-base", "repo-feat-x", storage_pool="cow")


@pytest.mark.parametrize("memory", [None, "24GiB"])
@pytest.mark.parametrize("fork_of", [None, "repo-source"])
def test_new_container_memory_override_is_explicit(tmp_path, mocker, memory, fork_of):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.profile_show.return_value = (
        "config: {limits.memory: 16GiB}" if memory is None else "config: {}"
    )
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory=memory,
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
        fork_of=fork_of,
    )

    new_container(cfg, incus, opts)

    writes = [c.args for c in incus.config_set.call_args_list if c.args[1] == "limits.memory"]
    assert writes == ([] if memory is None else [("repo-feat-x", "limits.memory", memory)])
    incus.init.assert_called_once_with("gisgro-base", "repo-feat-x", storage_pool=None)
    incus.copy.assert_not_called()


def test_new_container_finishes_in_flight_incus_init_before_terminating(tmp_path, mocker):
    import signal

    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    instance = tmp_path / "instance"

    def init(*args, **kwargs):
        # The request is accepted but not yet visible to `incus list`.
        signal.raise_signal(signal.SIGTERM)
        instance.touch()

    def terminate(*args):
        raise SystemExit(143)

    incus.init.side_effect = init
    previous = signal.signal(signal.SIGTERM, terminate)
    try:
        opts = NewContainerOptions(
            container_branch="feat/x",
            name=None,
            network="strict",
            memory="8GiB",
            cpu=4,
            from_base="gisgro-base",
            clone=True,
            autostart=False,
        )
        with pytest.raises(SystemExit) as exc:
            new_container(cfg, incus, opts)
        assert exc.value.code == 143
        assert instance.exists(), "termination overtook the daemon's in-flight init"
        incus.profile_assign.assert_not_called()
        assert signal.getsignal(signal.SIGTERM) is terminate
    finally:
        signal.signal(signal.SIGTERM, previous)


def test_new_container_calls_init_assign_set_start(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    staged = mocker.patch("jailbee.container_app.stage")
    incus.profile_assign.side_effect = lambda *args: staged.assert_called_once_with()
    incus.start.side_effect = lambda *args: staged.assert_called_once_with()
    incus.exists.return_value = False
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=True,
    )

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    incus.init.assert_called_once_with("gisgro-base", "repo-feat-x", storage_pool=None)
    incus.profile_assign.assert_called_once_with(
        "repo-feat-x",
        ["default", "repo-base", "repo-binds", "repo-net-strict"],
    )
    config_set_keys = {call.args[1] for call in incus.config_set.call_args_list}
    assert "limits.memory" in config_set_keys
    assert "limits.cpu" in config_set_keys
    incus.start.assert_called_once_with("repo-feat-x")


def test_new_container_syncs_the_proxy_with_the_requested_mode(tmp_path, mocker):
    from jailbee import egress_proxy

    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    sync = mocker.patch.object(egress_proxy, "sync_container")

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    sync.assert_called_once_with(cfg, incus, "repo-feat-x", "strict")


@pytest.mark.parametrize("with_payload", [True, False])
def test_new_container_syncs_litellm_only_when_payload_supplied(tmp_path, mocker, with_payload):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    key = tmp_path / "master.key"
    key.write_text("sk-jb-demo\n")
    opts = NewContainerOptions(
        "feat/x",
        None,
        "strict",
        "8GiB",
        4,
        "base",
        True,
        autostart=False,
        litellm_payload={"json": {"version": 1}, "keys": {"default": str(key)}}
        if with_payload
        else None,
    )

    new_container(cfg, incus, opts)

    scripts = [str(c.args[2]) for c in incus.exec_with_input.call_args_list]
    assert any("/etc/jailbee/litellm.json" in s for s in scripts) is with_payload


@pytest.mark.parametrize("failure", [IncusError("write failed"), FileNotFoundError("key removed")])
def test_new_container_litellm_write_failure_warns_without_aborting(tmp_path, mocker, failure):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    mocker.patch("jailbee.litellm.sync_container", side_effect=failure)
    warn = mocker.patch("jailbee.lifecycle.warn")
    opts = NewContainerOptions(
        "feat/x",
        None,
        "strict",
        "8GiB",
        4,
        "base",
        True,
        autostart=False,
        litellm_payload={"json": {}, "keys": {"default": "/host/key"}},
    )

    new_container(cfg, incus, opts)

    assert "jailbee apply" in warn.call_args.args[0]
    incus.start.assert_called_once_with("repo-feat-x")


def _select_work_generation(mocker, db_session):
    from jailbee.db.models import HostNetworkDefault

    mocker.patch("jailbee.db.get_engine", return_value=db_session.bind)
    db_session.add(HostNetworkDefault(id=1, generation="work"))
    db_session.commit()


@pytest.mark.parametrize(
    "work,creation_fails", [(False, False), (True, False), (False, True), (True, True)]
)
def test_new_container_reports_only_successful_instance_creation(
    tmp_path, mocker, db_session, work, creation_fails
):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.list_containers.return_value = []
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    if work:
        _select_work_generation(mocker, db_session)
        mocker.patch("jailbee.network_generation.ensure_work_bridge")
        mocker.patch("jailbee.work_acl.ensure_work_repo_acl")
        mocker.patch("jailbee.work_network.reserve_work_ipv4", return_value="10.10.0.2")
    if creation_fails:
        incus.init.side_effect = RuntimeError("name taken")
    else:
        incus.profile_assign.side_effect = RuntimeError("configuration failed")
    created = MagicMock()
    with pytest.raises(RuntimeError):
        new_container(
            cfg,
            incus,
            NewContainerOptions("feat/x", None, "strict", "8GiB", 4, "base", True, autostart=False),
            on_created=created,
        )
    if creation_fails:
        created.assert_not_called()
    else:
        created.assert_called_once_with("repo-feat-x")


def test_new_work_generation_assigns_stable_filtered_nic(tmp_path, mocker, db_session):
    mocker.patch("jailbee.boot_state.current_start", return_value=None)
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.network_get.return_value = "10.10.0.1/24"
    incus.list_containers.side_effect = [
        [],
        [
            {
                "name": "repo-feat-x",
                "devices": {
                    "eth0": {
                        "type": "nic",
                        "network": "jailbee-work",
                        "ipv4.address": "10.10.0.2",
                        "security.ipv4_filtering": "true",
                    },
                    "host-source": {"type": "disk", "path": "/mnt/host-source"},
                },
            }
        ],
    ]
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    mocker.patch("jailbee.network_generation.ensure_work_bridge")
    mocker.patch("jailbee.work_acl.ensure_work_repo_acl")
    mocker.patch("jailbee.work_network.reserve_work_ipv4", return_value="10.10.0.2")
    _select_work_generation(mocker, db_session)
    new_container(
        cfg,
        incus,
        NewContainerOptions("feat/x", None, "strict", "8GiB", 4, "base", True, autostart=False),
    )
    assert f"{cfg.container_prefix}-net-work-strict" in incus.profile_assign.call_args.args[1]
    incus.config_device_override.assert_called_once_with(
        "repo-feat-x",
        "eth0",
        {
            "type": "nic",
            "network": "jailbee-work",
            "ipv4.address": "10.10.0.2",
            "security.ipv4_filtering": "true",
            "security.acls": f"{cfg.container_prefix}-allowlist,jailbee-services",
        },
    )


def test_new_work_allocations_across_repos_are_unique(tmp_path, mocker, db_session):
    first_cfg = _cfg_for_new(tmp_path / "repo-one")
    second_cfg = _cfg_for_new(tmp_path / "repo-two")
    object.__setattr__(first_cfg, "container_prefix", "repo-one")
    object.__setattr__(second_cfg, "container_prefix", "repo-two")
    incus = MagicMock()
    incus.network_get.return_value = "10.10.0.1/24"
    instances = {}
    incus.list_containers.side_effect = lambda: [
        {"name": name, "devices": {"eth0": device}} for name, device in instances.items()
    ]

    def remember_nic(name, _device_name, properties):
        instances[name] = properties

    incus.config_device_override.side_effect = remember_nic
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    mocker.patch("jailbee.network_generation.ensure_work_bridge")
    mocker.patch("jailbee.work_acl.ensure_work_repo_acl")
    mocker.patch("jailbee.work_network.state_dir", return_value=tmp_path / "state")
    _select_work_generation(mocker, db_session)

    for cfg, branch in ((first_cfg, "feat/one"), (second_cfg, "feat/two")):
        incus.exists.return_value = False
        new_container(
            cfg,
            incus,
            NewContainerOptions(branch, None, "strict", "8GiB", 2, "base", True, autostart=False),
        )

    assert instances["repo-one-feat-one"]["ipv4.address"] == "10.10.0.2"
    assert instances["repo-two-feat-two"]["ipv4.address"] == "10.10.0.3"


def test_new_work_loose_grant_precedes_start(tmp_path, mocker, db_session):
    mocker.patch("jailbee.boot_state.current_start", return_value=None)
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.list_containers.side_effect = [
        [],
        [
            {
                "name": "repo-feat-x",
                "devices": {
                    "eth0": {
                        "type": "nic",
                        "network": "jailbee-work",
                        "ipv4.address": "10.10.0.2",
                        "security.ipv4_filtering": "true",
                    }
                },
            }
        ],
    ]
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    mocker.patch("jailbee.network_generation.ensure_work_bridge")
    mocker.patch("jailbee.work_acl.ensure_work_repo_acl")
    mocker.patch("jailbee.work_network.reserve_work_ipv4", return_value="10.10.0.2")
    order = []
    mocker.patch(
        "jailbee.work_acl.grant_work_loose",
        side_effect=lambda *_args: order.append("grant"),
    )
    incus.start.side_effect = lambda *_args: order.append("start")
    _select_work_generation(mocker, db_session)

    new_container(
        cfg,
        incus,
        NewContainerOptions("feat/x", None, "loose", "8GiB", 2, "base", True, autostart=False),
    )

    assert order == ["grant", "start"]


def test_scratch_directory_creation_uses_work_profiles(tmp_path, monkeypatch, mocker, db_session):
    from jailbee.config import load_repo_config

    mocker.patch("jailbee.boot_state.current_start", return_value=None)
    xdg = tmp_path / "xdg"
    global_dir = xdg / "jailbee"
    global_dir.mkdir(parents=True)
    (global_dir / "global.yaml").write_text("scratch:\n  enabled: true\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    repo = tmp_path / "scratch-project"
    repo.mkdir()
    mocker.patch("jailbee.config.loader.detect_default_branch", return_value="main")
    cfg = load_repo_config(repo)
    assert cfg.is_synthetic()
    assert not (repo / ".git").exists()
    incus = MagicMock()
    incus.exists.return_value = False
    incus.profile_exists.return_value = True
    incus.list_containers.side_effect = [
        [],
        [
            {
                "name": "scratch-test",
                "devices": {
                    "eth0": {
                        "type": "nic",
                        "network": "jailbee-work",
                        "ipv4.address": "10.10.0.2",
                        "security.ipv4_filtering": "true",
                    }
                },
            }
        ],
    ]
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    mocker.patch("jailbee.network_generation.ensure_work_bridge")
    mocker.patch("jailbee.work_acl.ensure_work_repo_acl")
    mocker.patch("jailbee.work_network.reserve_work_ipv4", return_value="10.10.0.2")
    _select_work_generation(mocker, db_session)

    new_container(
        cfg,
        incus,
        NewContainerOptions(
            "", "scratch-test", "strict", "8GiB", 2, "base", False, autostart=False
        ),
    )

    assert incus.profile_assign.call_args.args[1][-1] == f"{cfg.container_prefix}-net-work-strict"


def test_work_acl_failure_aborts_before_init(tmp_path, mocker, db_session):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    mocker.patch("jailbee.network_generation.ensure_work_bridge")
    mocker.patch(
        "jailbee.work_acl.ensure_work_repo_acl",
        side_effect=ValueError("missing work ACL"),
    )
    _select_work_generation(mocker, db_session)

    with pytest.raises(ValueError, match="missing work ACL"):
        new_container(
            cfg,
            incus,
            NewContainerOptions("feat/x", None, "strict", "8GiB", 2, "base", True, autostart=False),
        )

    incus.init.assert_not_called()
    incus.start.assert_not_called()


def test_work_creation_rejects_unfiltered_nic_and_removes_fresh_instance(
    tmp_path, mocker, db_session
):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.list_containers.side_effect = [
        [],
        [
            {
                "name": "repo-feat-x",
                "profiles": ["repo-base", "repo-net-work-strict"],
                "devices": {
                    "eth0": {
                        "type": "nic",
                        "network": "jailbee-work",
                        "ipv4.address": "10.10.0.2",
                        "security.ipv4_filtering": "true",
                    }
                },
                "expanded_devices": {
                    "eth0": {
                        "type": "nic",
                        "network": "jailbee-work",
                        "ipv4.address": "10.10.0.2",
                        "security.ipv4_filtering": "false",
                    },
                    "host-source": {"type": "disk", "path": "/mnt/host-source"},
                },
            }
        ],
    ]
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    mocker.patch("jailbee.network_generation.ensure_work_bridge")
    mocker.patch("jailbee.work_acl.ensure_work_repo_acl")
    mocker.patch("jailbee.work_network.reserve_work_ipv4", return_value="10.10.0.2")
    _select_work_generation(mocker, db_session)

    with pytest.raises(ValueError, match=r"security.ipv4_filtering=true"):
        new_container(
            cfg,
            incus,
            NewContainerOptions("feat/x", None, "strict", "8GiB", 2, "base", True, autostart=False),
        )

    incus.delete.assert_called_once_with("repo-feat-x", force=True)
    incus.start.assert_not_called()


def test_undo_default_uses_legacy_for_new_container_only(tmp_path, mocker, db_session):
    from jailbee.db.models import HostNetworkDefault

    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.list_containers.return_value = [
        {
            "name": "other-work",
            "profiles": ["other-base", "other-net-work-loose"],
            "devices": {"eth0": {"network": "jailbee-work", "ipv4.address": "10.10.0.9"}},
        }
    ]
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    mocker.patch("jailbee.work_network.reserve_work_ipv4")
    db_session.add(HostNetworkDefault(id=1, generation="work"))
    db_session.commit()
    from jailbee.network_generation import set_default_generation

    set_default_generation(db_session, "legacy")

    new_container(
        cfg,
        incus,
        NewContainerOptions("feat/x", None, "strict", "8GiB", 2, "base", True, autostart=False),
    )

    assert incus.profile_assign.call_args.args[1][-1] == f"{cfg.container_prefix}-net-strict"
    incus.config_device_override.assert_not_called()
    assert incus.list_containers.return_value[0]["profiles"][-1] == "other-net-work-loose"


def test_new_container_relocates_legacy_claude_json(tmp_path, mocker):
    """`jailbee new` in a repo that hasn't been re-`apply`ed yet must still
    migrate a legacy `<shared_dir>/claude.json` — otherwise it's orphaned the
    first time `jailbee apply` runs and finds the destination already seeded.
    """
    cfg = _cfg_for_new(tmp_path)
    shared = tmp_path / "shared"
    shared.mkdir(parents=True, exist_ok=True)
    legacy = shared / "claude.json"
    legacy.write_text('{"oauthAccount": "real"}')

    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    target = shared / "claude" / ".claude.json"
    assert target.read_text() == '{"oauthAccount": "real"}'
    assert not legacy.exists()


def test_new_container_retires_the_claude_json_device_before_moving_it(tmp_path, mocker):
    """Moving the file without rewriting `<prefix>-binds` leaves the profile
    declaring a disk device whose source is gone, and Incus then refuses every
    `start` / `profile assign` for the repo. Nothing on the `jailbee new` path
    rewrites that profile otherwise, and the relocation is a no-op on every
    later run — so the repo would stay broken until `jailbee apply`.

    The profile write must also come *before* the move: the rendered YAML no
    longer declares the device, so it is valid while the file is still there,
    and a failure must leave the repo untouched.
    """
    cfg = _cfg_for_new(tmp_path)
    shared = tmp_path / "shared"
    shared.mkdir(parents=True, exist_ok=True)
    legacy = shared / "claude.json"
    legacy.write_text('{"oauthAccount": "real"}')

    moved_when_profile_written: list[bool] = []

    incus = MagicMock()
    incus.exists.return_value = False
    incus.profile_exists.return_value = True
    incus.profile_set_yaml.side_effect = lambda *_a, **_k: moved_when_profile_written.append(
        not legacy.exists()
    )
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    written = [c.args[0] for c in incus.profile_set_yaml.call_args_list]
    assert written == ["repo-binds"], f"expected exactly the binds profile, got {written}"
    yaml_written = incus.profile_set_yaml.call_args_list[0].args[1]
    assert "claude-json" not in yaml_written
    assert moved_when_profile_written == [False], "profile must be written before the move"


def test_new_container_leaves_the_binds_profile_alone_with_nothing_to_migrate(tmp_path, mocker):
    """No legacy file means no stale device, so `jailbee new` must not touch a
    repo-level profile — rewriting the rest of the config is `apply`'s job."""
    cfg = _cfg_for_new(tmp_path)
    (tmp_path / "shared").mkdir(parents=True, exist_ok=True)

    incus = MagicMock()
    incus.exists.return_value = False
    incus.profile_exists.return_value = True
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    incus.profile_set_yaml.assert_not_called()


def _opts_for_new() -> NewContainerOptions:
    return NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )


def test_new_container_sets_claude_config_dir_on_a_stale_base_profile(tmp_path, mocker):
    """The relocation has two halves and only one of them is on this path.

    `jailbee new` retires the `shared-claude-json` device unconditionally, so a
    repo that has not been re-`apply`ed loses the only thing that made
    `.claude.json` shared. `CLAUDE_CONFIG_DIR` is its replacement, and on an
    un-rebuilt image `<prefix>-base` is the only carrier — without it Claude
    Code resolves the container-local `$HOME/.claude.json`, finds nothing and
    onboards from scratch in every container jailbee creates.
    """
    cfg = _cfg_for_new(tmp_path)
    (tmp_path / "shared").mkdir(parents=True, exist_ok=True)

    incus = MagicMock()
    incus.exists.return_value = False
    incus.profile_exists.return_value = True
    incus.profile_config_get.return_value = None
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)

    new_container(cfg, incus, _opts_for_new())

    incus.profile_config_set.assert_called_once_with(
        "repo-base", "environment.CLAUDE_CONFIG_DIR", "/home/dev/.claude"
    )


def test_new_container_leaves_an_existing_claude_config_dir_alone(tmp_path, mocker):
    """An existing value is authoritative — it is either what `apply` rendered
    or a `container.env` override, and `jailbee new` must not second-guess
    either."""
    cfg = _cfg_for_new(tmp_path)
    (tmp_path / "shared").mkdir(parents=True, exist_ok=True)

    incus = MagicMock()
    incus.exists.return_value = False
    incus.profile_exists.return_value = True
    incus.profile_config_get.return_value = "/custom/claude"
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)

    new_container(cfg, incus, _opts_for_new())

    incus.profile_config_set.assert_not_called()


def test_new_container_skips_claude_config_dir_when_claude_is_disabled(tmp_path, mocker):
    """No `~/.claude` mount, nothing to point Claude Code at."""
    cfg = with_agent(_cfg_for_new(tmp_path), "claude", enabled=False)
    (tmp_path / "shared").mkdir(parents=True, exist_ok=True)

    incus = MagicMock()
    incus.exists.return_value = False
    incus.profile_exists.return_value = True
    incus.profile_config_get.return_value = None
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)

    new_container(cfg, incus, _opts_for_new())

    incus.profile_config_set.assert_not_called()


def test_new_container_adds_dev_to_host_device_groups(tmp_path, mocker):
    """A host_devices entry's group is provisioned: dev is added to it inside
    the container so it can open the (static_node-reset) device node."""
    from jailbee.config import HostDevice

    cfg = _cfg_for_new(tmp_path)
    cfg = cfg.model_copy(update={"host_devices": [HostDevice(path="/dev/kvm", group="kvm")]})
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    usermod_calls = [
        call
        for call in incus.exec.call_args_list
        if any("usermod -aG kvm dev" in str(arg) for arg in call.args)
    ]
    assert usermod_calls, "expected a usermod -aG kvm dev exec for host_devices group"


def test_new_container_injects_github_token_even_with_no_autostart(tmp_path, mocker):
    """--no-autostart skips the user's autostart commands but must NOT skip
    GH_TOKEN injection — `gh` has to work in every container (#bug)."""
    from jailbee.config import GithubConfig

    cfg = _cfg_for_new(tmp_path)
    cfg = cfg.model_copy(
        update={
            "github": GithubConfig(
                enabled=True,
                token="github_pat_xxx",
            )
        }
    )
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    inject = mocker.patch("jailbee.autostart.inject_github_token")
    run_autostart = mocker.patch("jailbee.autostart.run_autostart")

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    # Token injected despite autostart being disabled...
    inject.assert_called_once()
    assert inject.call_args.args[2] == "repo-feat-x"
    # ...but the user's autostart steps were skipped.
    run_autostart.assert_not_called()


def test_new_container_injects_github_token_before_the_tmux_session_exists(tmp_path, mocker):
    """Window 0 inherits the tmux server's environment, and `ensure_agents` is
    the first thing to start the server — the token file must already exist."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    order: list[str] = []
    mocker.patch(
        "jailbee.autostart.inject_github_token", side_effect=lambda *a, **k: order.append("token")
    )
    mocker.patch("jailbee.agents.ensure_agents", side_effect=lambda *a, **k: order.append("agents"))

    new_container(
        cfg,
        incus,
        NewContainerOptions(
            container_branch="feat/x",
            name=None,
            network="strict",
            memory="8GiB",
            cpu=4,
            from_base="gisgro-base",
            clone=True,
            autostart=False,
        ),
    )

    assert order == ["token", "agents"]


def test_new_container_persists_user_gie_branch(tmp_path):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    config_set_calls = [c.args for c in incus.config_set.call_args_list]
    assert ("repo-feat-x", "user.jailbee.branch", "feat/x") in config_set_calls
    # The branch is also surfaced as an env var so the in-container bash
    # prompt can render it. Same source as user.jailbee.branch.
    assert ("repo-feat-x", "environment.JAILBEE_BRANCH", "feat/x") in config_set_calls


def _container_info_scripts(incus):
    return [
        c.args[2]
        for c in incus.exec_with_input.call_args_list
        if "/etc/jailbee/container.json" in c.args[2]
    ]


def _container_info_body(script):
    import json

    return json.loads(script.split("<<'JB_EOF'\n", 1)[1].split("\nJB_EOF", 1)[0])


def test_new_container_writes_identity_snapshot(tmp_path):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        pr=7,
    )
    new_container(cfg, incus, opts)

    (script,) = _container_info_scripts(incus)
    body = _container_info_body(script)
    assert body["name"] == "repo-feat-x"
    assert body["mode"] == "clone"
    assert body["branch"] == "feat/x"
    assert body["base_branch"] == cfg.default_branch
    assert body["pr"] == 7
    assert body["repo_dir"] == f"/home/dev/{cfg.container_prefix}"


def test_new_container_identity_snapshot_for_mount_has_no_branch(tmp_path):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="",
        name="box",
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        mount=True,
    )
    new_container(cfg, incus, opts)

    (script,) = _container_info_scripts(incus)
    body = _container_info_body(script)
    assert body["mode"] == "mount"
    assert body["branch"] is None


def test_new_container_survives_a_failed_identity_snapshot(tmp_path):
    from jailbee.incus import IncusError

    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec_with_input.side_effect = IncusError("boom")

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
    )
    new_container(cfg, incus, opts)  # must not raise


def test_container_repo_dir_returns_label_when_present(tmp_path):
    """When user.jailbee.repo_dir is set, that exact path is returned."""
    from jailbee.lifecycle import container_repo_dir

    cfg = _cfg_for_new(tmp_path)
    object.__setattr__(cfg, "container_prefix", "gisgro")
    incus = MagicMock()
    incus.config_get.return_value = "/home/dev/gisgro"

    assert container_repo_dir(cfg, incus, "gisgro-feat-x") == "/home/dev/gisgro"
    incus.config_get.assert_called_once_with("gisgro-feat-x", "user.jailbee.repo_dir")


def test_container_repo_dir_falls_back_to_repo_root_name(tmp_path):
    """When the label is absent (pre-feature container), use repo_root.name."""
    from jailbee.lifecycle import container_repo_dir

    cfg = _cfg_for_new(tmp_path)
    object.__setattr__(cfg, "container_prefix", "gisgro")
    incus = MagicMock()
    incus.config_get.return_value = None

    # repo_root.name == "repo" per _cfg_for_new
    assert container_repo_dir(cfg, incus, "gisgro-feat-x") == "/home/dev/repo"


def test_container_repo_dir_default_prefix_matches_repo_root_name(tmp_path):
    """Default-prefix containers see the same path whether label is set or not."""
    from jailbee.lifecycle import container_repo_dir

    # repo_root.name == container_prefix == "repo"
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.config_get.return_value = "/home/dev/repo"

    assert container_repo_dir(cfg, incus, "repo-feat") == "/home/dev/repo"


def test_new_container_persists_repo_dir_label(tmp_path):
    """new_container writes user.jailbee.repo_dir = /home/dev/<container_prefix>.

    Uses a config where repo_root.name differs from container_prefix to
    verify the label tracks the prefix (the new behaviour) rather than
    the host directory name.
    """
    cfg = _cfg_for_new(tmp_path)
    object.__setattr__(cfg, "container_prefix", "gisgro")
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    config_set_calls = [c.args for c in incus.config_set.call_args_list]
    name = "gisgro-feat-x"
    assert (name, "user.jailbee.repo_dir", "/home/dev/gisgro") in config_set_calls


def test_new_container_clones_existing_branch_directly(tmp_path, mocker):
    """When branch exists in source, clone it directly (existing behaviour)."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        return_value=True,
    )
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=True,
    )

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    # Check that "git clone --shared --branch feat/x" was called (no checkout -b)
    git_clone_calls = [
        c
        for c in incus.exec.call_args_list
        if len(c.args) > 1
        and isinstance(c.args[1], list)
        and len(c.args[1]) > 0
        and c.args[1][0] == "git"
        and "clone" in c.args[1]
    ]
    assert len(git_clone_calls) == 1
    cmd = git_clone_calls[0].args[1]
    assert "--branch" in cmd
    assert cmd[cmd.index("--branch") + 1] == "feat/x"

    checkout_calls = [
        c
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and "checkout" in c.args[1]
    ]
    assert checkout_calls == []


def test_new_container_falls_back_to_default_branch_when_missing(tmp_path, mocker):
    """When branch doesn't exist in source, clone default_branch
    and create the new branch locally with `git checkout -b`."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        return_value=False,
    )
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=True,
    )

    opts = NewContainerOptions(
        container_branch="feat/new",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    # Verify a `git clone --branch dev` call (default_branch from fixture)
    git_clone_calls = [
        c
        for c in incus.exec.call_args_list
        if len(c.args) > 1
        and isinstance(c.args[1], list)
        and c.args[1][0] == "git"
        and "clone" in c.args[1]
    ]
    assert len(git_clone_calls) == 1
    clone_cmd = git_clone_calls[0].args[1]
    assert clone_cmd[clone_cmd.index("--branch") + 1] == "dev"

    # And a follow-up `git checkout -b feat/new`
    checkout_calls = [
        c
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and "checkout" in c.args[1]
    ]
    assert len(checkout_calls) == 1
    checkout_cmd = checkout_calls[0].args[1]
    assert "-b" in checkout_cmd
    assert "feat/new" in checkout_cmd


@pytest.mark.parametrize(
    ("base", "branch_in_source", "expected_substr"),
    [
        # base=None, branch exists → "cloning existing branch"
        (None, True, "cloning existing branch 'feat/x'"),
        # base=None, branch missing → "new branch ... off 'dev' (default)"
        (None, False, "new branch 'feat/x' off 'dev'"),
        # base given, branch missing → "new branch ... off '<base>'"
        ("feat/y", False, "new branch 'feat/x' off 'feat/y'"),
        # base given, branch exists → reused, and the base is named
        ("feat/y", True, "cloning existing branch 'feat/x' (base 'feat/y')"),
    ],
)
def test_new_container_announces_branch_decision(
    tmp_path, mocker, capsys, base, branch_in_source, expected_substr
):
    """`gie new` prints which of the clone paths it took so the user can see
    whether the branch was created or reused, and against which base."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""

    def host_check(_repo_root, _remote, name):
        # A given base must exist in source; whether <branch> does is what
        # decides between forking off the base and reusing the branch.
        if name == base:
            return True
        return branch_in_source

    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        side_effect=host_check,
    )
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=True,
    )

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
        base=base,
    )
    new_container(cfg, incus, opts)

    # Rich wraps the captured output at 80 cols, so collapse whitespace
    # before checking the substring is present.
    out = " ".join(capsys.readouterr().out.split())
    assert expected_substr in out


def test_new_container_creates_branch_off_base(tmp_path, mocker):
    """`gie new X Y` clones Y then `git checkout -b X` (the new base-branch path)."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""

    # Pre-flight host check: branch X is NOT in source; base Y IS in source.
    def host_check(repo_root, remote, branch):
        del repo_root, remote
        return branch == "feat/y"

    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        side_effect=host_check,
    )
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        side_effect=lambda repo_root, branch: host_check(repo_root, "origin", branch),
    )

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
        base="feat/y",
    )
    new_container(cfg, incus, opts)

    # Exactly one `git clone --shared --branch feat/y`
    git_clone_calls = [
        c
        for c in incus.exec.call_args_list
        if len(c.args) > 1
        and isinstance(c.args[1], list)
        and c.args[1][0] == "git"
        and "clone" in c.args[1]
    ]
    assert len(git_clone_calls) == 1
    clone_cmd = git_clone_calls[0].args[1]
    assert clone_cmd[clone_cmd.index("--branch") + 1] == "feat/y"

    # Followed by a `git checkout -b feat/x`
    checkout_calls = [
        c
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and "checkout" in c.args[1]
    ]
    assert len(checkout_calls) == 1
    checkout_cmd = checkout_calls[0].args[1]
    assert "-b" in checkout_cmd
    assert "feat/x" in checkout_cmd


def test_new_container_errors_when_base_missing_in_source(tmp_path, mocker):
    """`gie new X Y` errors out (before incus.init) when Y is not in source."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    # Both branch and base report missing → branch-already check passes,
    # then base-missing check raises.
    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        return_value=False,
    )

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
        base="feat/y",
    )

    with pytest.raises(ValueError, match="Base branch 'feat/y' not found"):
        new_container(cfg, incus, opts)

    incus.init.assert_not_called()


def test_new_container_existing_branch_with_base_clones_it_and_labels_the_base(tmp_path, mocker):
    """`gie new X Y` with X already in source: clone X, base branch is Y.

    `base` means "this container's base branch", not "fork from" — the fork is
    only implied when X does not exist yet. For an existing branch (reviewing
    or continuing someone's work) the base is what `gie ls` AHEAD/MERGE and
    `gie git pull` measure against, and there is nothing to fork.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    # Both X and Y exist in source.
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=True)
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
        base="feat/y",
    )
    new_container(cfg, incus, opts)

    clone_cmds = [
        c.args[1]
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and "clone" in c.args[1]
    ]
    assert len(clone_cmds) == 1
    assert clone_cmds[0][clone_cmds[0].index("--branch") + 1] == "feat/x"

    # No `checkout -b`: the branch exists, so the clone already lands on it.
    checkout_cmds = [
        c.args[1]
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and "checkout" in c.args[1]
    ]
    assert checkout_cmds == []

    incus.config_set.assert_any_call(
        f"{cfg.container_prefix}-feat-x", "user.jailbee.base_branch", "feat/y"
    )


def test_new_container_existing_branch_with_base_seeds_the_base_anchor(tmp_path, mocker):
    """`refs/jailbee/base/<base>` is seeded from the base, not from the branch itself.

    Without this, `gie ls` AHEAD would compare the branch against its own tip
    (always 0) instead of against the base the user named.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=True)
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    rev_parse_origin = mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value="basesha")

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
        base="feat/y",
    )
    new_container(cfg, incus, opts)

    assert rev_parse_origin.call_args.args[2] == "feat/y"
    update_ref_cmds = [
        c.args[1]
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and "update-ref" in c.args[1]
    ]
    assert any("refs/jailbee/base/feat/y" in cmd for cmd in update_ref_cmds)


def test_new_container_base_requires_clone(tmp_path):
    """`base` with `clone=False` (`--no-clone`) is a contradiction — error early."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        base="feat/y",
    )

    with pytest.raises(ValueError, match=r"base.*requires.*clone|--no-clone"):
        new_container(cfg, incus, opts)

    incus.init.assert_not_called()


def test_new_container_rewrites_origin_and_sets_tracking_for_existing_branch(tmp_path, mocker):
    """After clone, rewrite origin URL to upstream + set tracking.

    Branch-exists path: `clone --branch` auto-sets tracking, but we still
    write it explicitly (idempotent) so the `merge` ref follows the host's
    rather than whatever the clone inferred.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=True,
    )
    mocker.patch(
        "jailbee.git.get_remote_url",
        return_value="git@github.com:Acme/repo.git",
    )
    mocker.patch(
        "jailbee.git.get_branch_tracking",
        return_value=("origin", "refs/heads/feat/x"),
    )

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    git_cmds = [
        c.args[1]
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and c.args[1][0] == "git"
    ]
    set_url_cmds = [cmd for cmd in git_cmds if "remote" in cmd and "set-url" in cmd]
    assert len(set_url_cmds) == 1
    assert set_url_cmds[0][-2:] == ["origin", "git@github.com:Acme/repo.git"]

    branch_cfg_cmds = [
        cmd for cmd in git_cmds if "config" in cmd and any("branch.feat/x." in c for c in cmd)
    ]
    assert len(branch_cfg_cmds) == 2
    keys = {cmd[-2]: cmd[-1] for cmd in branch_cfg_cmds}
    assert keys["branch.feat/x.remote"] == "origin"
    assert keys["branch.feat/x.merge"] == "refs/heads/feat/x"


def test_new_container_tracking_remote_is_always_origin_in_the_container(tmp_path, mocker):
    """The container's `branch.<b>.remote` is jailbee's own invariant, not the host's.

    The in-container clone is `git clone --shared /mnt/host-source`, so its only
    remote is called `origin` no matter what the host calls its upstream. Copying
    the host's `branch.<b>.remote` verbatim configured the container to track a
    remote that does not exist there, and `git push` inside the container died
    with "'upstream' does not appear to be a git repository".

    Only `merge` is host-derived — that is a ref name on the upstream, which the
    two repos genuinely share.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    mocker.patch("jailbee.git.get_remote_url", return_value="git@github.com:Acme/repo.git")
    mocker.patch(
        "jailbee.git.get_branch_tracking",
        return_value=("upstream", "refs/heads/feat/x"),
    )

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    git_cmds = [
        c.args[1]
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and c.args[1][0] == "git"
    ]
    branch_cfg_cmds = [
        cmd for cmd in git_cmds if "config" in cmd and any("branch.feat/x." in c for c in cmd)
    ]
    keys = {cmd[-2]: cmd[-1] for cmd in branch_cfg_cmds}
    assert keys["branch.feat/x.remote"] == "origin"
    assert keys["branch.feat/x.merge"] == "refs/heads/feat/x"


def test_new_container_seeds_base_ref_from_host_origin_sha(tmp_path, mocker):
    """Regression for the PR-review AHEAD bug: the container clone carries only
    the host's local refs/heads/*, so a PR's base branch (baseRefName) is
    usually absent as origin/<base> inside the container. The gie base ref must
    be seeded to the HOST's origin/<base> SHA so `gie ls` AHEAD compares against
    the real base instead of falling through to the default branch.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=True)
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    rev = mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value="a4ebc3ed1234")

    opts = NewContainerOptions(
        container_branch="alice/fix/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
        base_branch_label="release/0.98.0",
    )
    new_container(cfg, incus, opts)

    seed_calls = [
        c.args[1]
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and "update-ref" in c.args[1]
    ]
    assert len(seed_calls) == 1
    cmd = seed_calls[0]
    i = cmd.index("update-ref")
    assert cmd[i + 1] == "refs/jailbee/base/release/0.98.0"
    assert cmd[i + 2] == "a4ebc3ed1234"
    rev.assert_any_call(cfg.repo_root, "origin", "release/0.98.0")


def test_new_container_skips_base_seed_when_host_lacks_base_ref(tmp_path, mocker):
    """When the base branch resolves on neither origin nor a local head, no
    base ref is seeded — the probe then honestly reports "?" rather than being
    handed a bogus ref."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=True)
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value=None)
    mocker.patch("jailbee.lifecycle.rev_parse", return_value=None)

    opts = NewContainerOptions(
        container_branch="alice/fix/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
        base_branch_label="release/0.98.0",
    )
    new_container(cfg, incus, opts)

    seed_calls = [
        c
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and "update-ref" in c.args[1]
    ]
    assert seed_calls == []


def test_new_container_rewrites_origin_and_sets_tracking_for_new_branch(tmp_path, mocker):
    """When branch was created locally (`checkout -b`), tracking
    isn't set by git — `gie` writes branch.<br>.remote/merge explicitly so
    `git push` works without `-u` on first use.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        return_value=False,
    )
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=True,
    )
    mocker.patch(
        "jailbee.git.get_remote_url",
        return_value="git@github.com:Acme/repo.git",
    )
    # Branch is brand-new locally → host has no tracking config for it
    mocker.patch("jailbee.git.get_branch_tracking", return_value=None)

    opts = NewContainerOptions(
        container_branch="feat/new",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    git_cmds = [
        c.args[1]
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and c.args[1][0] == "git"
    ]
    branch_cfg_cmds = [
        cmd for cmd in git_cmds if "config" in cmd and any("branch.feat/new." in c for c in cmd)
    ]
    keys = {cmd[-2]: cmd[-1] for cmd in branch_cfg_cmds}
    assert keys == {
        "branch.feat/new.remote": "origin",
        "branch.feat/new.merge": "refs/heads/feat/new",
    }


def test_new_container_skips_origin_rewrite_when_host_has_no_origin(tmp_path, mocker):
    """If host repo has no `origin` remote, leave the mount-path origin in
    place — but still set branch tracking so `git push` to the (mount-path)
    origin produces a useful error later instead of "no upstream configured"."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=True,
    )
    mocker.patch("jailbee.git.get_remote_url", return_value=None)
    mocker.patch("jailbee.git.get_branch_tracking", return_value=None)

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    git_cmds = [
        c.args[1]
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and c.args[1][0] == "git"
    ]
    set_url_cmds = [cmd for cmd in git_cmds if "remote" in cmd and "set-url" in cmd]
    assert set_url_cmds == []

    branch_cfg_cmds = [
        cmd for cmd in git_cmds if "config" in cmd and any("branch.feat/x." in c for c in cmd)
    ]
    assert len(branch_cfg_cmds) == 2


# ---- new_container: clone_from="origin" / autofetch ----


def test_new_container_origin_mode_fetches_and_checkouts_commit(tmp_path, mocker):
    """Default-branch fallback in origin-mode: host-fetch + clone + checkout -B."""
    cfg = _cfg_for_new(tmp_path, clone_from="origin", autofetch=True)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        return_value=False,
    )
    fetch = mocker.patch("jailbee.lifecycle.fetch_remote_ref")
    mocker.patch(
        "jailbee.lifecycle.rev_parse_remote",
        return_value="abc123def456",
    )

    opts = NewContainerOptions(
        container_branch="feat/new",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    fetch.assert_called_once_with(cfg.repo_root, "origin", "dev")

    git_clone_calls = [
        c
        for c in incus.exec.call_args_list
        if len(c.args) > 1
        and isinstance(c.args[1], list)
        and c.args[1][0] == "git"
        and "clone" in c.args[1]
    ]
    assert len(git_clone_calls) == 1
    clone_cmd = git_clone_calls[0].args[1]
    assert "--branch" not in clone_cmd

    checkout_calls = [
        c
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and "checkout" in c.args[1]
    ]
    assert len(checkout_calls) == 1
    checkout_cmd = checkout_calls[0].args[1]
    assert checkout_cmd[-3:] == ["-B", "feat/new", "abc123def456"]


def test_new_container_origin_mode_skips_fetch_when_autofetch_false(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path, clone_from="origin", autofetch=False)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        return_value=False,
    )
    fetch = mocker.patch("jailbee.lifecycle.fetch_remote_ref")
    mocker.patch(
        "jailbee.lifecycle.rev_parse_remote",
        return_value="deadbeef",
    )

    opts = NewContainerOptions(
        container_branch="feat/new",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    fetch.assert_not_called()


def test_new_container_origin_mode_errors_when_fetch_fails(tmp_path, mocker):
    from jailbee.git import GitFetchError

    cfg = _cfg_for_new(tmp_path, clone_from="origin", autofetch=True)
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        return_value=False,
    )
    mocker.patch(
        "jailbee.lifecycle.fetch_remote_ref",
        side_effect=GitFetchError("fetch failed", stderr="fatal: connection refused"),
    )

    opts = NewContainerOptions(
        container_branch="feat/new",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )

    with pytest.raises(ValueError, match="autofetch of 'origin/dev' failed"):
        new_container(cfg, incus, opts)

    incus.init.assert_not_called()


def test_already_exists_points_at_destroy_when_the_instance_is_an_orphan(tmp_path, mocker):
    """An instance without the repo's profiles is a leftover from a failed
    create, not a container the user made.

    `jailbee ls` cannot show it — it selects on profile membership — so a bare
    "already exists" leaves the user with a name the tool elsewhere denies
    having. Name the way out.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "repo-feat-new", "profiles": ["default"]}]

    opts = NewContainerOptions(
        container_branch="feat/new",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
    )

    with pytest.raises(ValueError, match="jailbee destroy"):
        new_container(cfg, incus, opts)


def test_already_exists_stays_plain_for_a_real_container(tmp_path, mocker):
    """A container that does carry the repo's profiles is a real one; telling
    the user to destroy it would be advice to throw away their work."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [
        {"name": "repo-feat-new", "profiles": ["default", "repo-base", "repo-binds"]}
    ]

    opts = NewContainerOptions(
        container_branch="feat/new",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
    )

    with pytest.raises(ValueError) as excinfo:
        new_container(cfg, incus, opts)

    assert "already exists" in str(excinfo.value)
    assert "jailbee destroy" not in str(excinfo.value)


def test_new_container_rolls_back_the_instance_when_profile_assign_fails(tmp_path, mocker):
    """An assign that fails after `incus.init` must not leave the instance.

    The profiles exist (so the pre-flight passes) but the assign is rejected
    anyway — a `host_mounts` entry whose source path is gone does exactly this.
    Without rollback the empty instance survives, invisible to `jailbee ls`
    and blocking the next `jailbee new` with "already exists". Nothing of value
    exists at this point: the container was created moments ago and holds no
    clone.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.profile_exists.return_value = True
    incus.profile_assign.side_effect = IncusError("Failed add validation for device")

    opts = NewContainerOptions(
        container_branch="feat/new",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
    )

    with pytest.raises(IncusError):
        new_container(cfg, incus, opts)

    incus.delete.assert_called_once_with("repo-feat-new", force=True)


def test_new_container_rollback_failure_does_not_mask_the_real_error(tmp_path, mocker):
    """If the cleanup delete also fails, the user must still see why the
    creation failed — the assign error, not a delete error."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.profile_exists.return_value = True
    incus.profile_assign.side_effect = IncusError("the real cause")
    incus.delete.side_effect = IncusError("cleanup also failed")

    opts = NewContainerOptions(
        container_branch="feat/new",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
    )

    with pytest.raises(IncusError, match="the real cause"):
        new_container(cfg, incus, opts)


def test_new_container_refuses_before_creating_anything_when_profiles_are_missing(tmp_path, mocker):
    """A repo that never ran `jailbee init` must be told so, not shown Incus's
    "Profile not found".

    The check has to sit *before* `incus.init`: assigning profiles is the first
    thing that fails, and by then the instance exists, leaving an orphan that
    `jailbee ls` cannot see (it selects on profile membership) but that blocks
    the next `jailbee new` with "already exists".
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.profile_exists.return_value = False

    opts = NewContainerOptions(
        container_branch="feat/new",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
    )

    with pytest.raises(ValueError, match="jailbee init"):
        new_container(cfg, incus, opts)

    incus.init.assert_not_called()


def test_new_container_proceeds_when_the_profiles_are_there(tmp_path, mocker):
    """The guard must not fire for a repo that did run `init` — otherwise it
    would block every ordinary `jailbee new`."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.profile_exists.return_value = True

    opts = NewContainerOptions(
        container_branch="feat/new",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
    )

    new_container(cfg, incus, opts)

    incus.init.assert_called_once()


def test_autofetch_failure_points_a_scratch_dir_at_scratch_config(tmp_path, mocker):
    """A scratch directory has no `.jailbee/config.yaml` to put the escape in.

    The generic message names that file, which is the one file a synthetic
    config is defined by not having — `jailbee new` says so itself two lines
    earlier. Point at the key that actually exists instead.
    """
    from jailbee.git import GitFetchError

    cfg = _cfg_for_new(tmp_path, clone_from="origin", autofetch=True)
    cfg._synthetic = True
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=False)
    mocker.patch(
        "jailbee.lifecycle.fetch_remote_ref",
        side_effect=GitFetchError("fetch failed", stderr="fatal: no origin"),
    )
    opts = NewContainerOptions(
        container_branch="feat/new",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )

    with pytest.raises(ValueError) as excinfo:
        new_container(cfg, incus, opts)

    message = str(excinfo.value)
    assert "scratch.config" in message
    assert ".jailbee/config.yaml" not in message


def test_autofetch_failure_still_names_the_repo_config_for_a_real_repo(tmp_path, mocker):
    """The scratch wording must not leak into repos that do have a config
    file — there the escape really does belong in `.jailbee/config.yaml`."""
    from jailbee.git import GitFetchError

    cfg = _cfg_for_new(tmp_path, clone_from="origin", autofetch=True)
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=False)
    mocker.patch(
        "jailbee.lifecycle.fetch_remote_ref",
        side_effect=GitFetchError("fetch failed", stderr="fatal: no origin"),
    )
    opts = NewContainerOptions(
        container_branch="feat/new",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )

    with pytest.raises(ValueError) as excinfo:
        new_container(cfg, incus, opts)

    assert ".jailbee/config.yaml" in str(excinfo.value)


def test_new_container_retries_autofetch_when_accepted(tmp_path, mocker):
    """A confirmed retry re-runs only the host fetch, not container creation."""
    from jailbee.git import GitFetchError

    cfg = _cfg_for_new(tmp_path, clone_from="origin", autofetch=True)
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        return_value=False,
    )
    fetch = mocker.patch(
        "jailbee.lifecycle.fetch_remote_ref",
        side_effect=[GitFetchError("fetch failed", stderr="fatal: connection refused"), None],
    )
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value=None)
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    mocker.patch("jailbee.prompting._confirm", return_value=True)
    reported = mocker.patch("jailbee.retry.error")

    opts = NewContainerOptions(
        container_branch="feat/new",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )

    # `rev_parse_origin` is stubbed to None, so creation still aborts — but on
    # the *next* guard, which is what proves the retried fetch succeeded.
    with pytest.raises(ValueError, match="not found"):
        new_container(cfg, incus, opts)

    assert fetch.call_count == 2
    incus.init.assert_not_called()
    # Reporting variant: reports exactly once (not on every retry attempt),
    # and reports the GitFetchError's stderr rather than its generic str().
    reported.assert_called_once_with("Fetching origin/dev failed: fatal: connection refused")


def _new_opts(branch="feat/new", **overrides):
    return NewContainerOptions(
        container_branch=branch,
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
        **overrides,
    )


def test_resolve_clone_ref_uses_the_local_branch_when_there_is_no_remote(tmp_path, mocker):
    """`clone_from: origin` is the default, and `upstream_remote` falls back to
    the literal `origin` whether or not such a remote exists — so a local-only
    repo (`git init`, no remote; the common shape of a scratch directory)
    preferred a remote-tracking ref that can never exist, and `jailbee new`
    refused to create any container at all. The local branch is right there.
    """
    cfg = _cfg_for_new(tmp_path, clone_from="origin")
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=False)
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value=None)
    mocker.patch("jailbee.lifecycle.list_remotes", return_value=[])

    ref = resolve_clone_ref(cfg, _new_opts(), autofetch=False)

    assert ref.use_origin_mode is False
    assert ref.source_branch == "dev"
    assert ref.checkout_commit is None
    assert ref.create_new_branch is True


def test_resolve_clone_ref_without_a_remote_does_not_advise_fetching(tmp_path, mocker):
    """Nothing named the branch, and no remote to fetch it from: the error has
    to say so. `git fetch origin dev` is not advice in a repo with no `origin`.
    """
    cfg = _cfg_for_new(tmp_path, clone_from="origin")
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=False)
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=False)
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value=None)
    mocker.patch("jailbee.lifecycle.list_remotes", return_value=[])

    with pytest.raises(ValueError) as excinfo:
        resolve_clone_ref(cfg, _new_opts(), autofetch=False)

    message = str(excinfo.value)
    assert "no remote named 'origin'" in message
    assert "git fetch" not in message
    assert "jailbee new feat/foo <base-branch>" in message
    assert "--base" not in message


def test_resolve_clone_ref_keeps_the_fetch_advice_when_the_remote_exists(tmp_path, mocker):
    """The unchanged case: a real remote that simply has not been fetched. The
    branch is reachable, so `git fetch` is exactly the right advice."""
    cfg = _cfg_for_new(tmp_path, clone_from="origin")
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=False)
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=False)
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value=None)
    mocker.patch("jailbee.lifecycle.list_remotes", return_value=["origin"])

    with pytest.raises(ValueError, match="git fetch origin dev"):
        resolve_clone_ref(cfg, _new_opts(), autofetch=False)


def test_resolve_clone_ref_names_the_local_branch_it_did_not_use(tmp_path, mocker):
    """A declared-but-never-fetched remote with the branch checked out locally:
    the fetch is what is missing, so the message must not deny the local branch
    — and must name the key that would use it."""
    cfg = _cfg_for_new(tmp_path, clone_from="origin")
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=False)
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value=None)
    mocker.patch("jailbee.lifecycle.list_remotes", return_value=["origin"])

    with pytest.raises(ValueError) as excinfo:
        resolve_clone_ref(cfg, _new_opts(), autofetch=False)

    message = str(excinfo.value)
    assert "though `refs/heads/dev` is" in message
    assert "no local" not in message
    assert "clone_from=local" in message


def test_resolve_clone_ref_does_not_probe_remotes_on_the_happy_path(tmp_path, mocker):
    """The remote list is read only where the answer changes an outcome — the
    failure path. Origin mode resolving normally must cost no extra `git`."""
    cfg = _cfg_for_new(tmp_path, clone_from="origin")
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=False)
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value="a4ebc3ed1234")
    remotes = mocker.patch("jailbee.lifecycle.list_remotes", return_value=["origin"])

    ref = resolve_clone_ref(cfg, _new_opts(), autofetch=False)

    assert ref.use_origin_mode is True
    assert ref.checkout_commit == "a4ebc3ed1234"
    remotes.assert_not_called()


def test_new_container_autofetch_retry_is_not_offered_off_tty(tmp_path, mocker):
    from jailbee.git import GitFetchError

    cfg = _cfg_for_new(tmp_path, clone_from="origin", autofetch=True)
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        return_value=False,
    )
    fetch = mocker.patch(
        "jailbee.lifecycle.fetch_remote_ref",
        side_effect=GitFetchError("fetch failed", stderr="fatal: connection refused"),
    )
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)
    prompt = mocker.patch("jailbee.prompting._confirm")

    opts = NewContainerOptions(
        container_branch="feat/new",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )

    with pytest.raises(ValueError, match="autofetch of 'origin/dev' failed"):
        new_container(cfg, incus, opts)

    fetch.assert_called_once()
    prompt.assert_not_called()


def test_new_container_origin_mode_errors_when_origin_ref_missing(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path, clone_from="origin", autofetch=False)
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        return_value=False,
    )
    mocker.patch(
        "jailbee.lifecycle.rev_parse_remote",
        return_value=None,
    )
    # The premise, now that it decides the message: this repo *has* the remote,
    # it just has not fetched the ref. `_cfg_for_new`'s repo is a bare `.git`
    # directory, so an unstubbed read would answer "no remotes" and take the
    # local-only branch instead (see the resolve_clone_ref tests above).
    mocker.patch("jailbee.lifecycle.list_remotes", return_value=["origin"])

    opts = NewContainerOptions(
        container_branch="feat/new",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )

    with pytest.raises(ValueError, match="'refs/remotes/origin/dev' not found"):
        new_container(cfg, incus, opts)

    incus.init.assert_not_called()


def test_new_container_origin_mode_skipped_for_base_existing_locally(tmp_path, mocker):
    """When --base exists locally, use local-mode clone even with clone_from='origin'.

    Origin-mode would only kick in for a default-branch starting point (the
    historical clone_from='origin' case) or when the chosen base is missing
    from refs/heads. Here feat/y exists locally → local-mode wins.
    """
    cfg = _cfg_for_new(tmp_path, clone_from="origin", autofetch=True)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""

    def host_check(_repo_root, _remote, name):
        return name == "feat/y"

    def local_check(_repo_root, name):
        return name == "feat/y"

    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        side_effect=host_check,
    )
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        side_effect=local_check,
    )
    fetch = mocker.patch("jailbee.lifecycle.fetch_remote_ref")
    # Seed the base ref deterministically (base-seed now also calls
    # rev_parse_origin, so its invocation no longer proves origin-mode).
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value="basesha")

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
        base="feat/y",
    )
    new_container(cfg, incus, opts)

    fetch.assert_not_called()

    git_clone_calls = [
        c
        for c in incus.exec.call_args_list
        if len(c.args) > 1
        and isinstance(c.args[1], list)
        and c.args[1][0] == "git"
        and "clone" in c.args[1]
    ]
    assert len(git_clone_calls) == 1
    clone_cmd = git_clone_calls[0].args[1]
    # Local mode: `clone --branch feat/y` and no origin-mode `checkout -B`.
    assert clone_cmd[clone_cmd.index("--branch") + 1] == "feat/y"
    checkout_force_calls = [
        c
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and "-B" in c.args[1]
    ]
    assert checkout_force_calls == []


def test_new_container_origin_mode_skipped_when_branch_not_default(tmp_path, mocker):
    """Existing non-default branch keeps local-mode clone even with clone_from='origin'."""
    cfg = _cfg_for_new(tmp_path, clone_from="origin", autofetch=True)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        return_value=True,
    )
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=True,
    )
    fetch = mocker.patch("jailbee.lifecycle.fetch_remote_ref")

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    fetch.assert_not_called()
    git_clone_calls = [
        c
        for c in incus.exec.call_args_list
        if len(c.args) > 1
        and isinstance(c.args[1], list)
        and c.args[1][0] == "git"
        and "clone" in c.args[1]
    ]
    assert len(git_clone_calls) == 1
    clone_cmd = git_clone_calls[0].args[1]
    assert clone_cmd[clone_cmd.index("--branch") + 1] == "feat/x"


def test_new_container_origin_mode_announces_origin_in_branch_note(tmp_path, mocker, capsys):
    cfg = _cfg_for_new(tmp_path, clone_from="origin", autofetch=False)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        return_value=False,
    )
    mocker.patch(
        "jailbee.lifecycle.rev_parse_remote",
        return_value="abc123def456",
    )

    opts = NewContainerOptions(
        container_branch="feat/new",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    out = " ".join(capsys.readouterr().out.split())
    assert "new branch 'feat/new' off 'origin/dev'" in out


def test_new_container_origin_mode_when_base_is_origin_only(tmp_path, mocker):
    """`gie new X Y` where Y exists only as `refs/remotes/origin/Y` must use
    origin-mode clone (no `--branch`).

    Background: `git clone --shared --branch Y /local/repo` from a
    bind-mounted source only sees `refs/heads/*`. If the user has
    fetched origin/Y but never created a local branch, that clone fails
    with "Remote branch Y not found in upstream origin" even though
    `branch_exists_in_source` (which accepts origin refs) said yes.
    """
    cfg = _cfg_for_new(tmp_path, clone_from="local", autofetch=False)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""

    # Pre-flight: feat/y exists in source (via origin); feat/x does not.
    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        side_effect=lambda _r, _remote, n: n == "feat/y",
    )
    # But refs/heads/feat/y is absent — only origin has it.
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=False,
    )
    mocker.patch(
        "jailbee.lifecycle.rev_parse_remote",
        return_value="deadbeefcafebabe",
    )

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
        base="feat/y",
    )
    new_container(cfg, incus, opts)

    git_clone_calls = [
        c
        for c in incus.exec.call_args_list
        if len(c.args) > 1
        and isinstance(c.args[1], list)
        and c.args[1][0] == "git"
        and "clone" in c.args[1]
    ]
    assert len(git_clone_calls) == 1
    clone_cmd = git_clone_calls[0].args[1]
    assert "--branch" not in clone_cmd, f"origin-mode must omit --branch; got {clone_cmd!r}"

    checkout_calls = [
        c
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and "checkout" in c.args[1]
    ]
    assert len(checkout_calls) == 1
    cmd = checkout_calls[0].args[1]
    assert "-B" in cmd
    assert "feat/x" in cmd
    assert "deadbeefcafebabe" in cmd


def test_new_container_announces_origin_base_when_base_only_in_origin(tmp_path, mocker, capsys):
    """Branch-note for origin-only base reads 'off 'origin/<base>''.

    Mirrors the existing announcement for the default-branch origin-mode
    case, surfaced now for the --base path so the user sees that the
    new container will start from the origin tip, not a local copy.
    """
    cfg = _cfg_for_new(tmp_path, clone_from="local", autofetch=False)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        side_effect=lambda _r, _remote, n: n == "feat/y",
    )
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=False,
    )
    mocker.patch(
        "jailbee.lifecycle.rev_parse_remote",
        return_value="abc123",
    )

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
        base="feat/y",
    )
    new_container(cfg, incus, opts)

    out = " ".join(capsys.readouterr().out.split())
    assert "new branch 'feat/x' off 'origin/feat/y'" in out


def test_new_container_origin_only_base_autofetches(tmp_path, mocker):
    """When base is origin-only and autofetch=True, fetch origin/<base> first.

    The autofetch happens regardless of `clone_from` because the only
    way to use an origin-only branch is via origin-mode.
    """
    cfg = _cfg_for_new(tmp_path, clone_from="local", autofetch=True)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""

    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        side_effect=lambda _r, _remote, n: n == "feat/y",
    )
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=False,
    )
    fetch = mocker.patch("jailbee.lifecycle.fetch_remote_ref")
    mocker.patch(
        "jailbee.lifecycle.rev_parse_remote",
        return_value="abc123",
    )

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
        base="feat/y",
    )
    new_container(cfg, incus, opts)

    fetch.assert_called_once_with(cfg.repo_root, "origin", "feat/y")


def test_new_container_attaches_host_source_device_per_container(tmp_path, mocker):
    """Repo-source RO bind lives on each container, not in the shared
    `<prefix>-binds` profile.

    Decouples the bind's `source` from "whichever repo applied profiles
    last," so two clones of the same upstream sharing a container_prefix
    don't trample each other's bind.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=True,
    )

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    matching = [c for c in incus.config_device_add.call_args_list if c.args[1] == "host-source"]
    assert len(matching) == 1
    call = matching[0]
    assert call.args[0] == "repo-feat-x"
    assert call.args[2] == "disk"
    props = call.args[3]
    assert props["source"] == str(cfg.repo_root)
    assert props["path"] == "/mnt/host-source"
    assert props["readonly"] == "true"


def test_new_container_attaches_host_source_in_mount_mode_too(tmp_path):
    """Mount-mode containers also get host-source for consistency, even
    though clone mode is the only path that actually uses it.

    Preserves the previous profile-level behavior where the bind was
    unconditionally present on every container.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="",
        name="repo-mountfoo",
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        mount=True,
    )
    new_container(cfg, incus, opts)

    matching = [c for c in incus.config_device_add.call_args_list if c.args[1] == "host-source"]
    assert len(matching) == 1
    props = matching[0].args[3]
    assert props["source"] == str(cfg.repo_root)
    assert props["path"] == "/mnt/host-source"
    assert props["readonly"] == "true"


def test_clone_uses_mnt_host_source_path(tmp_path, mocker):
    """The in-container `git clone` reads from /mnt/host-source."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        return_value=True,
    )
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=True,
    )

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    git_clone_calls = [
        c
        for c in incus.exec.call_args_list
        if len(c.args) > 1
        and isinstance(c.args[1], list)
        and c.args[1][0] == "git"
        and "clone" in c.args[1]
    ]
    assert len(git_clone_calls) == 1
    cmd = git_clone_calls[0].args[1]
    assert "/mnt/host-source" in cmd


def test_new_container_skips_clone_when_disabled(tmp_path):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    exec_calls = [c for c in incus.exec.call_args_list if c.args and "git" in c.args[1]]
    assert exec_calls == []


def test_new_container_attaches_runtime_devices_after_start(tmp_path, mocker):
    """GUI sockets must be attached after `incus start` (so logind
    has provisioned /run/user/<uid>) but before autostart runs.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    events: list[str] = []
    incus.start.side_effect = lambda _name: events.append("start")
    attach = mocker.patch(
        "jailbee.runtime_mounts.attach_runtime_devices",
        side_effect=lambda *a, **kw: events.append("attach") or True,
    )

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    attach.assert_called_once()
    assert events == ["start", "attach"]


@pytest.mark.parametrize("outcome", ["success", "failure", "detached", "write-failure", "skipped"])
def test_new_boot_marker_tracks_the_whole_autostart_run(tmp_path, mocker, outcome):
    from jailbee.autostart import AutostartStepError
    from jailbee.autostart_plan import AutostartPlan
    from jailbee.boot_state import MARKER
    from jailbee.config import AutostartStage

    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    events = []
    marker = None

    def execute(name, argv, **kwargs):
        nonlocal marker
        script = " ".join(argv)
        if MARKER in script:
            events.append(script)
            if outcome == "write-failure":
                raise IncusError("marker unavailable")
            marker = script.split("printf '%s' ", 1)[1].split()[0]
        return ""

    def ensure_agents(*args, **kwargs):
        assert marker == "started" or outcome == "write-failure"

    def autostart(_cfg, _incus, _name, trigger, **kwargs):
        events.append(trigger.value)
        if outcome == "failure":
            raise AutostartStepError(
                container="repo-feat-x", step_name="setup", reason="broken stage"
            )
        return AutostartPlan(
            blocking=[],
            detached=[AutostartStage(stage="deps", steps=[])] if outcome == "detached" else [],
        )

    incus.exec.side_effect = execute
    mocker.patch("jailbee.agents.ensure_agents", side_effect=ensure_agents)
    mocker.patch("jailbee.autostart.run_autostart", side_effect=autostart)
    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=outcome != "skipped",
    )
    if outcome == "failure":
        with pytest.raises(AutostartStepError):
            new_container(cfg, incus, opts)
    else:
        assert new_container(cfg, incus, opts) == "repo-feat-x"

    assert "started" in events[0]
    if outcome == "success":
        assert events[1:3] == ["on_create", "on_start"]
        assert "handled" in events[3]
        assert marker == "handled"
    elif outcome == "skipped":
        assert marker == "skipped"
    elif outcome == "write-failure":
        assert marker is None
        assert len(events) == 3
    else:
        assert marker == "started"
        assert len(events) == 2


@pytest.mark.parametrize("autostart", [True, False])
def test_new_with_real_start_identity_leaves_resume_hidden(tmp_path, mocker, autostart):
    from jailbee.boot_state import MARKER
    from jailbee.dashboard.model import RepoGroup
    from jailbee.host_resume import resumable_repos
    from jailbee.incus import Incus

    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock(spec=Incus)
    incus.exists.return_value = False
    incus.list_containers.return_value = []

    def start(name):
        incus.list_containers.return_value = [
            {
                "name": name,
                "status": "Running",
                "profiles": ["repo-base"],
                "last_used_at": "2026-11-25T09:00:00.123456789Z",
            }
        ]

    incus.start.side_effect = start
    incus.exec.side_effect = lambda _name, argv, **kw: (
        "recorded" if MARKER in " ".join(argv) else ""
    )
    mocker.patch("jailbee.autostart.run_autostart", return_value=_EMPTY_PLAN)
    opts = NewContainerOptions(
        "feat/x", None, "strict", "8GiB", 4, "gisgro-base", False, autostart=autostart
    )

    assert new_container(cfg, incus, opts) == "repo-feat-x"

    groups = [RepoGroup("repo", str(cfg.repo_root), None, list_containers(cfg, incus))]
    assert groups[0].containers[0].start_identity == "2026-11-25T09:00:00.123456789Z"
    assert resumable_repos(groups) == []


def test_new_container_runs_both_on_create_and_on_start(tmp_path, mocker):
    """`gie new` transitions the container into running state, so on_start
    steps must execute on this first launch — not only on subsequent
    `gie start`. Verifies both triggers fire, in order: ON_CREATE first,
    then ON_START.
    """
    from jailbee.autostart import AutostartTrigger

    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    triggers: list[AutostartTrigger] = []

    def _record(_cfg, _incus, _name, trigger, **_kw):
        triggers.append(trigger)
        return _EMPTY_PLAN

    mocker.patch(
        "jailbee.autostart.run_autostart",
        side_effect=_record,
    )

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=True,
    )
    new_container(cfg, incus, opts)

    assert triggers == [AutostartTrigger.ON_CREATE, AutostartTrigger.ON_START]


def test_new_container_skips_autostart_when_disabled(tmp_path, mocker):
    """`autostart=False` must skip both triggers, not just one."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    run_autostart = mocker.patch("jailbee.autostart.run_autostart")

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    run_autostart.assert_not_called()


def test_new_container_applies_mirror_registries_from_cfg(tmp_path, mocker):
    """When the mirror is up, `gie new` must push the repo's extra_registries
    so rpardini starts caching them. cfg loaded from full_config.yaml carries
    the ECR host."""
    cfg = _cfg_for_new(tmp_path)
    mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch("jailbee.docker_daemon.apply_docker_proxy")
    sync_env = mocker.patch("jailbee.registry.sync_mirror_env")
    incus = MagicMock()
    incus.exists.return_value = False
    ca_path = tmp_path / "ca.crt"
    ca_path.write_text("-----BEGIN CERTIFICATE-----\nfake\n-----END CERTIFICATE-----\n")

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        mirror_endpoint=("10.234.216.1", 3128),
        mirror_ca_path=ca_path,
    )
    new_container(cfg, incus, opts)

    sync_env.assert_called_once_with(incus, ["803520778560.dkr.ecr.eu-north-1.amazonaws.com"])


def test_new_container_skips_mirror_registries_when_no_endpoint(tmp_path, mocker):
    """Mirror disabled (mirror_endpoint=None) → no proxy to talk to. Skip."""
    cfg = _cfg_for_new(tmp_path)
    mocker.patch("jailbee.hosts.apply_hosts")
    sync_env = mocker.patch("jailbee.registry.sync_mirror_env")
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        mirror_endpoint=None,
        mirror_ca_path=None,
    )
    new_container(cfg, incus, opts)

    sync_env.assert_not_called()


def test_new_container_skip_agents_reaches_run_autostart(tmp_path, mocker):
    """Both autostart triggers receive skip_agents and mirror endpoint."""
    cfg = _cfg_for_new(tmp_path)
    captured_kwargs: list[dict] = []

    def _record(*_a, **kw):
        captured_kwargs.append(kw)
        return _EMPTY_PLAN

    mocker.patch(
        "jailbee.autostart.run_autostart",
        side_effect=_record,
    )
    mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch("jailbee.docker_daemon.apply_docker_proxy")
    incus = MagicMock()
    incus.exists.return_value = False
    ca_path = tmp_path / "ca.crt"
    ca_path.write_text("-----BEGIN CERTIFICATE-----\nfake\n-----END CERTIFICATE-----\n")

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=True,
        skip_agents=True,
        mirror_endpoint=("10.234.216.1", 3128),
        mirror_ca_path=ca_path,
    )
    new_container(cfg, incus, opts)

    assert len(captured_kwargs) == 2  # on_create + on_start
    for kw in captured_kwargs:
        assert kw.get("mirror_endpoint") == ("10.234.216.1", 3128)
        assert kw.get("skip_agents") is True


def test_new_container_allocates_pools_in_mount_mode_before_autostart(tmp_path, mocker):
    """`jb new` is the primary path onto a pool slot, and nothing asserted
    that it allocates at all — deleting the `allocate_startup` call left the
    whole suite green. Two properties the surrounding comment claims and
    only this test covers on the `new_container` path: allocation happens in
    `--mount` mode too (the block above it is clone-only), and it precedes
    autostart, which may run a build expecting its slot already mounted.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    events: list[str] = []
    alloc = mocker.patch(
        "jailbee.pool.allocate_startup",
        side_effect=lambda *a, **kw: events.append("allocate"),
    )
    mocker.patch(
        "jailbee.autostart.run_autostart",
        side_effect=lambda *a, **kw: (events.append("autostart"), _EMPTY_PLAN)[1],
    )
    mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch("jailbee.docker_daemon.apply_docker_proxy")

    opts = NewContainerOptions(
        container_branch="",
        name="mounted",
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        mount=True,
        autostart=True,
    )
    new_container(cfg, incus, opts)

    alloc.assert_called_once_with(cfg, incus, "mounted")
    assert events[0] == "allocate"
    assert "autostart" in events[1:]


def test_new_container_sets_pr_label(tmp_path):
    """`new_container` persists `opts.pr` as the `user.jailbee.pr` label so
    `gie ls` can render the container's PR association."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="feat/foo",
        name=None,
        network="strict",
        memory="4GB",
        cpu=4,
        from_base="gie-golden",
        clone=False,
        autostart=False,
        pr=1234,
    )
    new_container(cfg, incus, opts)

    calls = [c for c in incus.config_set.call_args_list if c.args[1] == "user.jailbee.pr"]
    assert len(calls) == 1
    assert calls[0].args[2] == "1234"


def test_new_container_no_pr_label_when_pr_none(tmp_path):
    """No `user.jailbee.pr` label is written for a non-PR container."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="feat/foo",
        name=None,
        network="strict",
        memory="4GB",
        cpu=4,
        from_base="gie-golden",
        clone=False,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    calls = [c for c in incus.config_set.call_args_list if c.args[1] == "user.jailbee.pr"]
    assert calls == []


def test_new_container_persists_pr_label_before_autostart_failure(tmp_path, mocker):
    """Regression: the PR label must be persisted *before* autostart runs.

    A failing autostart step leaves the container running for debugging; it
    must keep its PR association so `gie ls` still shows it as a review
    container. Before the fix the label was set only after `new_container`
    returned, so an autostart failure dropped it silently.
    """
    from jailbee.autostart import AutostartStepError

    cfg = _cfg_for_new(tmp_path)
    mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch(
        "jailbee.autostart.run_autostart",
        side_effect=AutostartStepError(
            container="c", step_name="build", reason="boom", exit_code=1
        ),
    )
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="feat/foo",
        name=None,
        network="strict",
        memory="4GB",
        cpu=4,
        from_base="gie-golden",
        clone=False,
        autostart=True,
        pr=1234,
    )
    with pytest.raises(AutostartStepError):
        new_container(cfg, incus, opts)

    calls = [c for c in incus.config_set.call_args_list if c.args[1] == "user.jailbee.pr"]
    assert len(calls) == 1
    assert calls[0].args[2] == "1234"


def test_new_container_pr_label_failure_is_non_fatal(tmp_path):
    """Setting `user.jailbee.pr` is best-effort: an Incus failure warns but does
    not abort an otherwise-successful creation (the label is display-only
    metadata, unlike the branch/mode labels)."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    def _fail_on_pr(name, key, value):
        if key == "user.jailbee.pr":
            raise RuntimeError("simulated incus failure")

    incus.config_set.side_effect = _fail_on_pr

    opts = NewContainerOptions(
        container_branch="feat/foo",
        name=None,
        network="strict",
        memory="4GB",
        cpu=4,
        from_base="gie-golden",
        clone=False,
        autostart=False,
        pr=1234,
    )
    result = new_container(cfg, incus, opts)
    assert result  # container name returned; creation not aborted
    incus.config_set.assert_any_call(result, "user.jailbee.pr", "1234")


def test_new_container_raises_if_exists(tmp_path):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    # Carries the repo's profiles, so this is a real container, not a leftover
    # — the plain "already exists" refusal, not the destroy hint.
    incus.list_containers.return_value = [
        {"name": "repo-feat-x", "profiles": ["default", "repo-base"]}
    ]

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
    )
    with pytest.raises(ValueError, match="already exists"):
        new_container(cfg, incus, opts)


def test_new_container_calls_apply_hosts_for_strict(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    apply = mocker.patch("jailbee.hosts.apply_hosts")
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    apply.assert_called_once_with(cfg, incus, "repo-feat-x", mirror_endpoint=None)


def test_new_container_forwards_mirror_endpoint_to_apply_hosts(tmp_path, mocker):
    """Strict containers need the mirror IP pinned because incusbr0's
    dnsmasq can't see the mirror on jailbee-loose."""
    cfg = _cfg_for_new(tmp_path)
    apply = mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch("jailbee.docker_daemon.apply_docker_proxy")
    incus = MagicMock()
    incus.exists.return_value = False
    ca_path = tmp_path / "ca.crt"
    ca_path.write_text("-----BEGIN CERTIFICATE-----\nfake\n-----END CERTIFICATE-----\n")

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        mirror_endpoint=("10.234.216.1", 3128),
        mirror_ca_path=ca_path,
    )
    new_container(cfg, incus, opts)

    apply.assert_called_once_with(cfg, incus, "repo-feat-x", mirror_endpoint=("10.234.216.1", 3128))


def test_new_container_applies_hosts_after_start(tmp_path, mocker):
    """apply_hosts uses `incus exec`, which requires a running container."""
    cfg = _cfg_for_new(tmp_path)
    call_order: list[str] = []
    mocker.patch(
        "jailbee.hosts.apply_hosts",
        side_effect=lambda *_a, **_kw: call_order.append("apply_hosts"),
    )
    incus = MagicMock()
    incus.exists.return_value = False
    incus.start.side_effect = lambda *_a, **_kw: call_order.append("start")

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    assert call_order.index("start") < call_order.index("apply_hosts")


def test_new_container_skips_apply_hosts_for_loose(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    apply = mocker.patch("jailbee.hosts.apply_hosts")
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="loose",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    apply.assert_not_called()


def test_new_container_pins_only_the_mirror_for_loose(tmp_path, mocker):
    """The mirror lives on jailbee-loose; a loose container on any other
    bridge (the work bridge) cannot resolve it through its own dnsmasq."""
    cfg = _cfg_for_new(tmp_path)
    apply = mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch("jailbee.docker_daemon.apply_docker_proxy")
    incus = MagicMock()
    incus.exists.return_value = False
    ca_path = tmp_path / "ca.crt"
    ca_path.write_text("-----BEGIN CERTIFICATE-----\nfake\n-----END CERTIFICATE-----\n")

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="loose",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        mirror_endpoint=("10.234.216.1", 3128),
        mirror_ca_path=ca_path,
    )
    new_container(cfg, incus, opts)

    apply.assert_called_once_with(
        cfg, incus, "repo-feat-x", entries=[], mirror_endpoint=("10.234.216.1", 3128)
    )


def test_new_container_persists_user_gie_mode_clone(tmp_path):
    """Every new container is tagged with user.jailbee.mode = clone."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    config_set_calls = [c.args for c in incus.config_set.call_args_list]
    assert ("repo-feat-x", "user.jailbee.mode", "clone") in config_set_calls


def test_new_container_mount_attaches_host_repo_rw_device(tmp_path):
    """Mount mode attaches host-repo-rw disk device targeting cfg.repo_root RW."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="",
        name="repo-mountfoo",
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        mount=True,
    )
    new_container(cfg, incus, opts)

    device_add_calls = incus.config_device_add.call_args_list
    matching = [c for c in device_add_calls if c.args[1] == "host-repo-rw"]
    assert len(matching) == 1
    call = matching[0]
    assert call.args[0] == "repo-mountfoo"
    assert call.args[2] == "disk"
    props = call.args[3]
    assert props["source"] == str(cfg.repo_root)
    assert props["path"] == f"/home/dev/{cfg.repo_root.name}"
    assert "readonly" not in props


def test_new_container_mount_sets_user_gie_mode_and_skips_branch(tmp_path):
    """Mount mode persists user.jailbee.mode=mount and does NOT set user.jailbee.branch."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="",
        name="repo-mountfoo",
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        mount=True,
    )
    new_container(cfg, incus, opts)

    config_set_calls = [c.args for c in incus.config_set.call_args_list]
    assert ("repo-mountfoo", "user.jailbee.mode", "mount") in config_set_calls
    assert not any(c[1] == "user.jailbee.branch" for c in config_set_calls)
    # The prompt env var is paired with user.jailbee.branch — mount mode
    # has no fixed branch (host's checkout floats), so don't set it.
    assert not any(c[1] == "environment.JAILBEE_BRANCH" for c in config_set_calls)


def test_new_container_mount_does_not_clone(tmp_path):
    """Mount mode must not invoke any `git clone` inside the container."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="",
        name="repo-mountfoo",
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        mount=True,
    )
    new_container(cfg, incus, opts)

    clone_calls = [
        c
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and "clone" in c.args[1]
    ]
    assert clone_calls == []


def test_new_container_mount_rejects_base(tmp_path):
    """`--base` is meaningless in mount mode; raise."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="",
        name="repo-mountfoo",
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        mount=True,
        base="main",
    )
    with pytest.raises(ValueError, match="base"):
        new_container(cfg, incus, opts)


def test_new_container_attaches_under_repo_host_mount_after_clone(tmp_path, mocker):
    """host_mounts targeting paths under /home/<user>/<repo>/ are attached
    as per-container devices AFTER the clone — never via the binds profile,
    which would pre-create the clone target and break `git clone`.
    """
    from jailbee.config import HostMount

    cfg = _cfg_for_new(tmp_path)
    src = tmp_path / "src-local"
    src.mkdir()
    cfg = cfg.model_copy(
        update={
            "host_mounts": [HostMount(host=src, container="/home/dev/repo/local", readonly=True)]
        }
    )
    object.__setattr__(cfg, "repo_root", tmp_path / "repo")
    object.__setattr__(cfg, "default_branch", "dev")
    object.__setattr__(cfg, "container_prefix", "repo")

    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=True,
    )

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    # The under-repo mount must be attached as a per-container device.
    matching = [c for c in incus.config_device_add.call_args_list if c.args[1] == "host-src-local"]
    assert len(matching) == 1
    call = matching[0]
    assert call.args[0] == "repo-feat-x"
    assert call.args[2] == "disk"
    props = call.args[3]
    assert props["source"] == str(src)
    assert props["path"] == "/home/dev/repo/local"
    assert props["readonly"] == "true"

    # And it must happen AFTER the `git clone` exec — otherwise the parent
    # /home/dev/repo/ gets pre-created and clone fails.
    method_calls = list(incus.method_calls)
    clone_idx = next(
        i
        for i, mc in enumerate(method_calls)
        if mc[0] == "exec"
        and len(mc.args) > 1
        and isinstance(mc.args[1], list)
        and "clone" in mc.args[1]
    )
    device_idx = next(
        i
        for i, mc in enumerate(method_calls)
        if mc[0] == "config_device_add" and mc.args[1] == "host-src-local"
    )
    assert device_idx > clone_idx


def test_new_container_does_not_attach_non_under_repo_host_mount(tmp_path, mocker):
    """host_mounts outside /home/<user>/<repo>/ are NOT re-attached per-
    container — they live in the binds profile.
    """
    from jailbee.config import HostMount

    cfg = _cfg_for_new(tmp_path)
    src = tmp_path / "src-elsewhere"
    src.mkdir()
    cfg = cfg.model_copy(
        update={
            "host_mounts": [HostMount(host=src, container="/home/dev/.elsewhere", readonly=True)]
        }
    )
    object.__setattr__(cfg, "repo_root", tmp_path / "repo")
    object.__setattr__(cfg, "default_branch", "dev")
    object.__setattr__(cfg, "container_prefix", "repo")

    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=True,
    )

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    # No device_add for this host mount.
    assert not any(
        c.args[1] == "host-src-elsewhere" for c in incus.config_device_add.call_args_list
    )


def test_new_container_mount_mode_attaches_under_repo_host_mount(tmp_path):
    """Mount mode also gets per-container under-repo bind mounts — they
    shadow whatever's at /home/<user>/<repo>/<sub> in the host repo bind.
    """
    from jailbee.config import HostMount

    cfg = _cfg_for_new(tmp_path)
    src = tmp_path / "src-local"
    src.mkdir()
    cfg = cfg.model_copy(
        update={
            "host_mounts": [HostMount(host=src, container="/home/dev/repo/local", readonly=True)]
        }
    )
    object.__setattr__(cfg, "repo_root", tmp_path / "repo")
    object.__setattr__(cfg, "default_branch", "dev")
    object.__setattr__(cfg, "container_prefix", "repo")

    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="",
        name="repo-mountfoo",
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        mount=True,
    )
    new_container(cfg, incus, opts)

    matching = [c for c in incus.config_device_add.call_args_list if c.args[1] == "host-src-local"]
    assert len(matching) == 1
    props = matching[0].args[3]
    assert props["source"] == str(src)
    assert props["path"] == "/home/dev/repo/local"
    assert props["readonly"] == "true"


def _cfg_with_under_repo_mounts(tmp_path, *mounts):
    """A Config whose repo dir is /home/dev/repo, carrying `mounts` only."""
    cfg = _cfg_for_new(tmp_path).model_copy(update={"host_mounts": list(mounts)})
    object.__setattr__(cfg, "container_prefix", "repo")
    return cfg


def test_reconcile_under_repo_host_mounts_adds_a_missing_device(tmp_path):
    """An under-repo entry added to the config after the container was created
    reaches it on `jailbee apply` — `new_container` was its only attach point."""
    from jailbee.config import HostMount
    from jailbee.lifecycle import reconcile_under_repo_host_mounts

    src = tmp_path / "data"
    cfg = _cfg_with_under_repo_mounts(
        tmp_path, HostMount(host=src, container="/home/dev/repo/data", readonly=True)
    )
    incus = MagicMock()

    changed = reconcile_under_repo_host_mounts(cfg, incus, "repo-x", local_devices={})

    assert changed == ["host-data"]
    incus.config_device_add.assert_called_once_with(
        "repo-x",
        "host-data",
        "disk",
        {"source": str(src), "path": "/home/dev/repo/data", "readonly": "true"},
    )
    incus.config_device_remove.assert_not_called()


def test_reconcile_under_repo_host_mounts_leaves_a_matching_device_alone(tmp_path):
    from jailbee.config import HostMount
    from jailbee.lifecycle import reconcile_under_repo_host_mounts

    src = tmp_path / "data"
    cfg = _cfg_with_under_repo_mounts(
        tmp_path, HostMount(host=src, container="/home/dev/repo/data", readonly=False)
    )
    incus = MagicMock()
    local = {"host-data": {"type": "disk", "source": str(src), "path": "/home/dev/repo/data"}}

    assert reconcile_under_repo_host_mounts(cfg, incus, "repo-x", local_devices=local) == []
    incus.config_device_add.assert_not_called()
    incus.config_device_remove.assert_not_called()


def test_reconcile_under_repo_host_mounts_replaces_a_changed_device(tmp_path):
    from jailbee.config import HostMount
    from jailbee.lifecycle import reconcile_under_repo_host_mounts

    src = tmp_path / "data"
    cfg = _cfg_with_under_repo_mounts(
        tmp_path, HostMount(host=src, container="/home/dev/repo/data", readonly=True)
    )
    incus = MagicMock()
    local = {"host-data": {"type": "disk", "source": str(src), "path": "/home/dev/repo/old"}}

    assert reconcile_under_repo_host_mounts(cfg, incus, "repo-x", local_devices=local) == [
        "host-data"
    ]
    assert [c[0] for c in incus.method_calls] == ["config_device_remove", "config_device_add"]
    incus.config_device_remove.assert_called_once_with("repo-x", "host-data")


def test_reconcile_under_repo_host_mounts_removes_a_dropped_entry(tmp_path):
    """A removed (or moved out of the repo dir) entry must not linger: a stale
    local `host-<name>` would also shadow a same-named binds-profile device."""
    from jailbee.lifecycle import reconcile_under_repo_host_mounts

    cfg = _cfg_with_under_repo_mounts(tmp_path)
    incus = MagicMock()
    local = {
        "host-old": {"type": "disk", "source": "/srv/old", "path": "/home/dev/repo/old"},
        # Not ours: the clone source, the --mount bind, a device elsewhere.
        "host-source": {"type": "disk", "source": "/r", "path": "/mnt/host-source"},
        "host-repo-rw": {"type": "disk", "source": "/r", "path": "/home/dev/repo/sub"},
        "host-misc": {"type": "disk", "source": "/srv/m", "path": "/opt/misc"},
        "share-local": {"type": "disk", "source": "/r/.local", "path": "/home/dev/repo/.local"},
    }

    assert reconcile_under_repo_host_mounts(cfg, incus, "repo-x", local_devices=local) == [
        "host-old"
    ]
    incus.config_device_remove.assert_called_once_with("repo-x", "host-old")
    incus.config_device_add.assert_not_called()


def test_new_container_attaches_under_repo_shared_cache_after_clone(tmp_path, mocker):
    """An auto-added shared_cache whose container_path lives under the
    repo (e.g. jetbrains-idea) is attached as a per-container disk device
    AFTER `git clone`. Mirrors _attach_under_repo_host_mounts.
    """
    cfg = _cfg_for_new(tmp_path)
    # full_config.yaml already has jetbrains.enabled=true; share_idea
    # defaults to True via the JetbrainsConfig field.
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=True,
    )

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    matching = [
        c for c in incus.config_device_add.call_args_list if c.args[1] == "shared-jetbrains-idea"
    ]
    assert len(matching) == 1
    call = matching[0]
    assert call.args[0] == "repo-feat-x"
    assert call.args[2] == "disk"
    props = call.args[3]
    assert props["source"] == f"{cfg.shared_dir}/jetbrains-idea"
    assert props["path"] == "/home/dev/repo/.idea"
    # Shared caches are RW; no readonly key.
    assert "readonly" not in props

    # Attached AFTER `git clone`.
    method_calls = list(incus.method_calls)
    clone_idx = next(
        i
        for i, mc in enumerate(method_calls)
        if mc[0] == "exec"
        and len(mc.args) > 1
        and isinstance(mc.args[1], list)
        and "clone" in mc.args[1]
    )
    device_idx = next(
        i
        for i, mc in enumerate(method_calls)
        if mc[0] == "config_device_add" and mc.args[1] == "shared-jetbrains-idea"
    )
    assert device_idx > clone_idx


def test_new_container_does_not_attach_under_repo_shared_cache_in_mount_mode(tmp_path):
    """In --mount mode, the host's .idea wins. Skip the under-repo
    jetbrains-idea cache; the per-container host-repo-rw bind already
    covers /home/<user>/<container_prefix>/.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""

    opts = NewContainerOptions(
        container_branch="",
        name="repo-mountfoo",
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        mount=True,
    )
    new_container(cfg, incus, opts)

    assert not any(
        c.args[1] == "shared-jetbrains-idea" for c in incus.config_device_add.call_args_list
    )


def test_new_container_creates_missing_under_repo_shared_cache_source_dir(tmp_path, mocker):
    """If `<shared_dir>/jetbrains-idea` doesn't exist on the host
    (e.g. user upgraded gie without re-running init/apply), the
    lifecycle attach must mkdir it defensively before calling
    config_device_add. Otherwise Incus rejects the device with
    'Missing source path'.
    """
    cfg = _cfg_for_new(tmp_path)
    # Sanity: shared_dir is tmp-only, so jetbrains-idea does NOT exist.
    assert not (cfg.shared_dir / "jetbrains-idea").exists()

    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=True,
    )

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    # The source dir must exist after the attach helper has run.
    assert (cfg.shared_dir / "jetbrains-idea").is_dir()
    # And the device must still have been attached.
    assert any(c.args[1] == "shared-jetbrains-idea" for c in incus.config_device_add.call_args_list)


def test_new_container_does_not_attach_under_repo_shared_cache_when_share_idea_off(
    tmp_path, mocker
):
    """share_idea=False suppresses the cache at the config layer; no
    attach call must happen."""
    cfg = _cfg_for_new(tmp_path)
    cfg = cfg.model_copy(
        update={"jetbrains": cfg.jetbrains.model_copy(update={"share_idea": False})}
    )
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=True,
    )

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    assert not any(
        c.args[1] == "shared-jetbrains-idea" for c in incus.config_device_add.call_args_list
    )


def test_new_container_skips_pooled_under_repo_shared_cache(tmp_path, mocker):
    """A user's own `shared_caches` entry with an explicit `pool:` block
    and an under-repo `container_path` must NOT be attached as a plain
    `shared-<name>` device: that would bypass pool allocation and
    reintroduce exactly the cross-container cache sharing pooling exists
    to remove. `pool.allocate_startup` is mocked so this test stays
    focused on the skip, not on allocation itself.
    """
    cfg = _cfg_for_new(tmp_path)
    pooled_cache = SharedCache(
        name="mycache",
        host_subpath="mycache",
        container_path="/home/dev/repo/.mycache",
        pool=PoolSpec(),
    )
    cfg = cfg.model_copy(update={"shared_caches": [*cfg.shared_caches, pooled_cache]})
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    mocker.patch("jailbee.pool.allocate_startup")

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    assert not any(c.args[1] == "shared-mycache" for c in incus.config_device_add.call_args_list)


# ---- new_container: clone_commit (PR heads) ----


def _clone_commit_opts(**overrides):
    defaults = dict(
        container_branch="feat/foo",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
        clone_commit="beefcafe1234",
        base_branch_label="main",
    )
    defaults.update(overrides)
    return NewContainerOptions(**defaults)


@pytest.mark.parametrize(
    "warm, source",
    [(["*/build"], "repo-source"), ([], "repo-source"), (None, "repo-source"), (["*/build"], None)],
)
def test_warm_fork_runs_between_clone_and_mounts(tmp_path, mocker, warm, source):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value="basesha")
    order = []
    mocker.patch(
        "jailbee.lifecycle._clone_repo_in_container",
        side_effect=lambda *a, **k: order.append("clone"),
    )
    seeder = mocker.patch(
        "jailbee.fork_warm.seed_warm_paths", side_effect=lambda *a, **k: order.append("warm")
    )
    mocker.patch(
        "jailbee.lifecycle._attach_under_repo_host_mounts",
        side_effect=lambda *a: order.append("mount"),
    )
    phases = []
    new_container(
        cfg, incus, _clone_commit_opts(fork_of=source, warm_paths=warm), on_phase=phases.append
    )
    if warm and source:
        assert order == ["clone", "warm", "mount"]
        seeder.assert_called_once_with(
            cfg,
            incus,
            child=f"{cfg.container_prefix}-feat-foo",
            source=source,
            commit="beefcafe1234",
            patterns=warm,
        )
        assert phases.index("cloning") < phases.index("warming")
    else:
        assert order == ["clone", "mount"]
        seeder.assert_not_called()
        assert "warming" not in phases


def test_new_container_clone_commit_checks_out_that_commit(tmp_path, mocker):
    """`clone_commit` pins the clone to a raw SHA — no `--branch` resolution."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    fetch = mocker.patch("jailbee.lifecycle.fetch_remote_ref")
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value="basesha")

    new_container(cfg, incus, _clone_commit_opts())

    fetch.assert_not_called()

    clone_cmds = [
        c.args[1]
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and "clone" in c.args[1]
    ]
    assert len(clone_cmds) == 1
    assert "--branch" not in clone_cmds[0]

    checkout_cmds = [
        c.args[1]
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and "checkout" in c.args[1]
    ]
    assert len(checkout_cmds) == 1
    assert checkout_cmds[0][-3:] == ["-B", "feat/foo", "beefcafe1234"]


def test_new_container_clone_commit_ignores_a_same_named_host_branch(tmp_path, mocker):
    """Regression: a PR head must win over the host's local branch of that name.

    The host commonly has the PR's branch checked out — possibly stale, or
    carrying unpushed commits. The container must be built from the PR head
    that was fetched, never from whatever the host branch happens to point at.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=True)
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value="basesha")

    new_container(cfg, incus, _clone_commit_opts())

    checkout_cmds = [
        c.args[1]
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and "checkout" in c.args[1]
    ]
    assert checkout_cmds[0][-3:] == ["-B", "feat/foo", "beefcafe1234"]
    clone_cmds = [
        c.args[1]
        for c in incus.exec.call_args_list
        if len(c.args) > 1 and isinstance(c.args[1], list) and "clone" in c.args[1]
    ]
    assert "--branch" not in clone_cmds[0]


def test_new_container_clone_commit_requires_clone(tmp_path):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    with pytest.raises(ValueError, match="clone"):
        new_container(cfg, incus, _clone_commit_opts(clone=False))

    incus.init.assert_not_called()


def test_new_container_clone_commit_rejects_base(tmp_path):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False

    with pytest.raises(ValueError, match="mutually exclusive"):
        new_container(cfg, incus, _clone_commit_opts(base="dev"))

    incus.init.assert_not_called()


def test_list_containers_reads_mode_from_user_gie_mode(make_cfg, tmp_path):
    """ContainerInfo.mode reflects user.jailbee.mode; absence → 'clone'."""
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name="myrepo-a",
            profiles=["default", "myrepo-base", "myrepo-binds", "myrepo-net-strict"],
            user_config={"user.jailbee.mode": "mount"},
        ),
        _container(
            name="myrepo-b",
            profiles=["default", "myrepo-base", "myrepo-binds", "myrepo-net-strict"],
        ),
    ]

    result = list_containers(cfg, incus)
    by_name = {c.name: c for c in result}
    assert by_name["myrepo-a"].mode == "mount"
    assert by_name["myrepo-b"].mode == "clone"


# ---- boot_container ----


@pytest.mark.parametrize(
    "restart,state,operation",
    [
        (False, "Stopped", ["allocate", "detach", "start"]),
        (True, "Stopped", ["allocate", "detach", "start"]),
        (True, "Running", ["stop", "allocate", "detach", "start"]),
    ],
)
def test_boot_container_syncs_instructions_before_allocation(
    tmp_path, mocker, restart, state, operation
):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "feat-x", "status": state}]
    events = _boot_events(mocker, incus)
    sync = mocker.patch(
        "jailbee.agent_instructions.sync_global_instructions",
        side_effect=lambda cfg: events.append("sync"),
    )
    mocker.patch("jailbee.agent_instructions.missing_staging_dirs", return_value=[])
    mocker.patch("jailbee.pool.allocate_startup", side_effect=lambda *a: events.append("allocate"))

    boot_container(cfg, incus, "feat-x", restart=restart)

    sync.assert_called_once_with(cfg)
    assert events == ["sync", *operation, "attach"]
    from jailbee import container_bindings

    assert container_bindings.sync.call_args_list == [
        mock_call(incus, "feat-x", cfg=cfg),
        mock_call(incus, "feat-x", cfg=cfg),
    ]


@pytest.mark.parametrize("restart", [False, True])
def test_boot_container_refuses_missing_instruction_staging(tmp_path, mocker, restart):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "feat-x", "status": "Running"}]
    sync = mocker.patch("jailbee.agent_instructions.sync_global_instructions")
    missing = mocker.patch(
        "jailbee.agent_instructions.missing_staging_dirs",
        return_value=[Path("/nope/agent-instructions/claude")],
    )
    allocate = mocker.patch("jailbee.pool.allocate_startup")
    detach = mocker.patch("jailbee.runtime_mounts.detach_runtime_devices")

    with pytest.raises(ValueError, match="/nope/agent-instructions/claude"):
        boot_container(cfg, incus, "feat-x", restart=restart)

    sync.assert_called_once_with(cfg)
    missing.assert_called_once_with(cfg)
    allocate.assert_not_called()
    detach.assert_not_called()
    incus.start.assert_not_called()
    incus.stop.assert_not_called()


def _boot_events(mocker, incus):
    """Record the detach/boot/attach order of one `boot_container` call."""
    events: list[str] = []
    incus.stop.side_effect = lambda _n, **_kw: events.append("stop")
    incus.start.side_effect = lambda _n: events.append("start")
    mocker.patch(
        "jailbee.runtime_mounts.detach_runtime_devices",
        side_effect=lambda *a, **kw: events.append("detach"),
    )
    mocker.patch(
        "jailbee.runtime_mounts.attach_runtime_devices",
        side_effect=lambda *a, **kw: events.append("attach") or True,
    )
    return events


def test_boot_attaches_notification_spool_before_start(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "feat-x", "status": "Stopped"}]
    events = _boot_events(mocker, incus)
    mocker.patch(
        "jailbee.notification_spool.ensure_mount", side_effect=lambda *a: events.append("spool")
    )
    boot_container(cfg, incus, "feat-x", restart=False)
    assert events == ["spool", "detach", "start", "attach"]


def test_boot_container_catches_the_base_anchor_up_forward_only(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [
        {"name": "feat-x", "status": "Stopped", "config": {"user.jailbee.base_branch": "dev"}}
    ]
    events = _boot_events(mocker, incus)
    refresh = mocker.patch(
        "jailbee.sync.refresh_container_base",
        side_effect=lambda *a, **kw: events.append("refresh") or True,
    )

    boot_container(cfg, incus, "feat-x", restart=False)

    refresh.assert_called_once_with(cfg, incus, "feat-x", base_branch="dev", force=False)
    assert events[-1] == "refresh"


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"user.jailbee.base_branch": ""},
        {"user.jailbee.base_branch": "dev", "user.jailbee.mode": "mount"},
    ],
)
def test_boot_container_skips_the_anchor_without_a_base_or_in_mount_mode(tmp_path, mocker, config):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "feat-x", "status": "Stopped", "config": config}]
    _boot_events(mocker, incus)
    refresh = mocker.patch("jailbee.sync.refresh_container_base")

    boot_container(cfg, incus, "feat-x", restart=False)

    refresh.assert_not_called()


def test_boot_container_survives_a_raising_anchor_refresh(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [
        {"name": "feat-x", "status": "Stopped", "config": {"user.jailbee.base_branch": "dev"}}
    ]
    _boot_events(mocker, incus)
    mocker.patch("jailbee.sync.refresh_container_base", side_effect=RuntimeError("boom"))

    boot_container(cfg, incus, "feat-x", restart=False)


def test_boot_container_stops_then_detaches_then_starts_then_attaches(tmp_path, mocker):
    """Stop before editing devices, detach before logind's next boot,
    then attach once logind has provisioned /run/user/<uid>.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "feat-x", "status": "Running"}]
    events = _boot_events(mocker, incus)

    boot_container(cfg, incus, "feat-x", restart=True)

    assert events == ["stop", "detach", "start", "attach"]


@pytest.mark.parametrize("restart", [False, True])
def test_boot_container_waits_for_a_stopping_container_before_device_changes(
    tmp_path, mocker, restart
):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "feat-x", "status": "Stopping"}]
    events = _boot_events(mocker, incus)
    mocker.patch(
        "jailbee.container_bindings.sync",
        side_effect=lambda *a, **kw: events.append("bindings"),
    )

    boot_container(cfg, incus, "feat-x", restart=restart)

    assert events == ["stop", "bindings", "detach", "start", "bindings", "attach"]


@pytest.mark.parametrize("alive,restart", [(True, True), (False, True), (True, False)])
def test_boot_container_restart_refuses_a_live_stop_job(tmp_path, mocker, alive, restart):
    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine
    from jailbee.db.models import JOB_STOP

    cfg = _cfg_for_new(tmp_path)
    name = f"{cfg.container_prefix}-feat-x"
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": name, "status": "Stopped"}]
    events = _boot_events(mocker, incus)
    with Session(get_engine()) as session:
        assert background.claim_job(
            session,
            container_name=name,
            container_prefix=cfg.container_prefix,
            pid=4242,
            phase=background.PHASE_STOPPING,
            now=datetime.now(UTC),
            op_kind=JOB_STOP,
        )
    mocker.patch("jailbee.background.worker_alive", return_value=alive)

    if alive and restart:
        with pytest.raises(ValueError, match="stop operation is still running"):
            boot_container(cfg, incus, name, restart=True)
        incus.stop.assert_not_called()
        incus.start.assert_not_called()
        assert events == []
    else:
        boot_container(cfg, incus, name, restart=restart)
        assert events == ["detach", "start", "attach"]


def test_boot_container_restart_bounds_the_clean_shutdown(tmp_path, mocker):
    """A restart is a stop plus a start, and the stop goes through
    `stopping.stop_container`: a bare `incus restart` waits incusd's silent
    600s default and then fails with "context deadline exceeded".
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "feat-x", "status": "Running"}]
    _boot_events(mocker, incus)

    boot_container(cfg, incus, "feat-x", restart=True)

    incus.stop.assert_called_once_with("feat-x", timeout=CLEAN_STOP_BUDGET)
    incus.start.assert_called_once_with("feat-x")


def test_boot_container_restart_leaves_devices_untouched_when_shutdown_hangs(tmp_path, mocker):
    """A failed stop leaves the running container's devices untouched and
    never power-cuts a container holding the user's work.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "feat-x", "status": "Running"}]
    events = _boot_events(mocker, incus)
    incus.stop.side_effect = IncusError(
        'Failed shutting down instance, status is "Running": context deadline exceeded'
    )
    incus.exec.return_value = ""
    incus.console_log.return_value = ""

    with pytest.raises(IncusError, match="still running after a"):
        boot_container(cfg, incus, "feat-x", restart=True)

    incus.stop.assert_called_once_with("feat-x", timeout=CLEAN_STOP_BUDGET)
    incus.start.assert_not_called()
    assert events == []


def test_boot_container_starts_when_already_stopped(tmp_path, mocker):
    """If the container is already stopped, `incus restart` would error out
    ("The instance is already stopped"). Fall back to `incus start` so the
    user-facing `jailbee restart` works as "ensure running + run autostart".
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "feat-x", "status": "Stopped"}]
    events = _boot_events(mocker, incus)

    boot_container(cfg, incus, "feat-x", restart=True)

    incus.stop.assert_not_called()
    incus.start.assert_called_once_with("feat-x")
    assert events == ["detach", "start", "attach"]


@pytest.mark.parametrize(
    "state, expected",
    [("Running", ["detach", "attach"]), ("Stopped", ["detach", "start", "attach"])],
)
def test_boot_container_resume_ensures_running_without_reboot(tmp_path, mocker, state, expected):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "feat-x", "status": state}]
    events = _boot_events(mocker, incus)

    boot_container(cfg, incus, "feat-x", restart=False, ensure_running=True)

    assert events == expected
    incus.stop.assert_not_called()


def test_boot_container_resume_starts_after_an_external_stop_finishes_during_detach(
    tmp_path, mocker
):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "feat-x", "status": "Running"}]
    events = _boot_events(mocker, incus)

    def finish_stop(*args, **kwargs):
        events.append("detach")
        incus.list_containers.return_value = [{"name": "feat-x", "status": "Stopped"}]

    mocker.patch("jailbee.runtime_mounts.detach_runtime_devices", side_effect=finish_stop)

    boot_container(cfg, incus, "feat-x", restart=False, ensure_running=True)

    assert events == ["detach", "start", "attach"]
    incus.start.assert_called_once_with("feat-x")
    incus.stop.assert_not_called()


def test_boot_container_start_mode_detaches_before_starting(tmp_path, mocker):
    """`jailbee start` shares the reboot ordering: a stale device left over
    from a previous boot is detached before the container comes up, not
    after, so the attach that follows can't race the one it replaces.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "feat-x", "status": "Stopped"}]
    events = _boot_events(mocker, incus)

    boot_container(cfg, incus, "feat-x", restart=False)

    assert events == ["detach", "start", "attach"]


def test_boot_container_start_mode_never_reboots_a_running_container(tmp_path, mocker):
    """`restart=False` is `jailbee start`, which must not silently reboot a
    container that is already up — `incus start` failing on it is the
    intended, visible outcome.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "feat-x", "status": "Running"}]
    _boot_events(mocker, incus)

    boot_container(cfg, incus, "feat-x", restart=False)

    incus.stop.assert_not_called()
    incus.start.assert_called_once_with("feat-x")


def test_boot_container_allocates_on_start_pools(tmp_path, mocker):
    """A container created before pooling existed (or one whose slot got
    dropped) must acquire its on-start pool slots on every boot, not just
    on create.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "feat-x", "status": "Stopped"}]
    alloc = mocker.patch("jailbee.pool.allocate_startup")
    mocker.patch("jailbee.runtime_mounts.attach_runtime_devices")
    mocker.patch("jailbee.runtime_mounts.detach_runtime_devices")

    boot_container(cfg, incus, "feat-x", restart=False)

    alloc.assert_called_once_with(cfg, incus, "feat-x")


def test_boot_container_allocates_pools_before_starting(tmp_path, mocker):
    """Allocation must precede the boot: on the very
    first boot of an upgraded container, the slot device has to exist
    before autostart (which runs post-boot) can use it.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "feat-x", "status": "Stopped"}]
    events: list[str] = []
    mocker.patch(
        "jailbee.pool.allocate_startup", side_effect=lambda *a, **kw: events.append("allocate")
    )
    incus.start.side_effect = lambda _n: events.append("start")
    mocker.patch("jailbee.runtime_mounts.attach_runtime_devices")
    mocker.patch("jailbee.runtime_mounts.detach_runtime_devices")

    boot_container(cfg, incus, "feat-x", restart=False)

    assert events == ["allocate", "start"]


# ---- destroy_container ----


def _cfg_for_destroy(tmp_path):
    cfg = load_config(FIXTURES / "full_config.yaml")
    return cfg.model_copy(update={"shared_dir": tmp_path / "shared"})


@pytest.mark.parametrize("failure", [False, True])
def test_destroy_reclaims_warm_snapshot_after_child_deletion(tmp_path, mocker, failure):
    from unittest.mock import call

    cfg = _cfg_for_destroy(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = [
        {"name": "x", "status": "Stopped", "config": {"user.jailbee.fork_of": "source"}}
    ]
    incus.snapshot_list.return_value = [{"name": "jailbee-warm-x"}, {"name": "user-snap"}]
    if failure:
        incus.snapshot_delete.side_effect = IncusError("busy")
    destroy_container(cfg, incus, "x", force=True)
    incus.snapshot_delete.assert_called_once_with("source", "jailbee-warm-x")
    assert incus.method_calls.index(call.delete("x", force=True)) < incus.method_calls.index(
        call.snapshot_delete("source", "jailbee-warm-x")
    )


def test_destroy_container_stops_then_deletes_when_running(tmp_path, mocker):
    cfg = _cfg_for_destroy(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = [
        {
            "name": "x",
            "status": "Running",
            "profiles": ["default", "gisgro-base", "gisgro-binds", "gisgro-net-strict"],
        }
    ]
    destroy_container(cfg, incus, "x", force=True)
    incus.stop.assert_called_once_with("x", force=True)
    incus.delete.assert_called_once_with("x", force=True)


@pytest.mark.parametrize("running", [False, True])
def test_destroy_removes_only_own_metadata_and_keeps_lock_inode(
    make_cfg, tmp_path, mocker, running
):
    from jailbee import container_bindings
    from jailbee.container_locks import locked
    from jailbee.paths import xdg_data_home

    cfg = make_cfg(tmp_path)
    root = tmp_path / "metadata"
    mocker.patch.object(container_bindings, "metadata_root", return_value=root)
    for full in ("proj-doomed", "proj-neighbor"):
        (root / full).mkdir(parents=True)
        (root / full / "bindings.json").write_text('{"user.jailbee.pr":"42"}')
    with locked("proj-doomed"):
        lock = xdg_data_home() / "jailbee/container-locks/proj-doomed.lock"
        inode = lock.stat().st_ino
    incus = MagicMock()
    incus.list_containers.return_value = [
        {"name": "proj-doomed", "status": "Running" if running else "Stopped"}
    ]
    destroy_container(cfg, incus, "proj-doomed", force=True)
    assert not (root / "proj-doomed").exists()
    assert (root / "proj-neighbor/bindings.json").read_text() == '{"user.jailbee.pr":"42"}'
    with locked("proj-doomed"):
        assert lock.stat().st_ino == inode


def test_destroy_metadata_symlink_does_not_remove_target(make_cfg, tmp_path, mocker):
    from jailbee import container_bindings

    root = tmp_path / "metadata"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("safe")
    (root / "proj-doomed").symlink_to(outside, target_is_directory=True)
    mocker.patch.object(container_bindings, "metadata_root", return_value=root)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "proj-doomed", "status": "Stopped"}]
    destroy_container(make_cfg(tmp_path), incus, "proj-doomed", force=True)
    assert not (root / "proj-doomed").is_symlink()
    assert (outside / "keep").read_text() == "safe"


def test_destroy_failure_preserves_metadata(make_cfg, tmp_path, mocker):
    from jailbee import container_bindings

    root = tmp_path / "metadata"
    (root / "proj-doomed").mkdir(parents=True)
    snapshot = root / "proj-doomed/bindings.json"
    snapshot.write_text("preserved")
    mocker.patch.object(container_bindings, "metadata_root", return_value=root)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "proj-doomed", "status": "Stopped"}]
    incus.delete.side_effect = IncusError("delete failed")
    with pytest.raises(IncusError, match="delete failed"):
        destroy_container(make_cfg(tmp_path), incus, "proj-doomed", force=True)
    assert snapshot.read_text() == "preserved"


@pytest.mark.parametrize("full", ["../outside", "/absolute", "..", ""])
def test_destroy_rejects_unsafe_metadata_names(make_cfg, tmp_path, full):
    incus = MagicMock()
    with pytest.raises(ValueError, match="invalid container name"):
        destroy_container(make_cfg(tmp_path), incus, full, force=True)
    incus.delete.assert_not_called()


def test_destroy_container_bounds_the_clean_shutdown(tmp_path, mocker):
    """Without --force, the courtesy shutdown gets a budget, not incusd's 600s."""
    from jailbee.stopping import CLEAN_STOP_BUDGET

    cfg = _cfg_for_destroy(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = [
        {
            "name": "x",
            "status": "Running",
            "profiles": ["default", "gisgro-base", "gisgro-binds", "gisgro-net-strict"],
        }
    ]
    destroy_container(cfg, incus, "x", force=False)
    incus.stop.assert_called_once_with("x", timeout=CLEAN_STOP_BUDGET)


def test_destroy_container_forces_a_container_that_will_not_shut_down(tmp_path, mocker):
    """The user already asked for the container to go away; `delete --force`
    would have killed it anyway, so a stuck shutdown must not block destroy.
    """
    from jailbee.incus import IncusError

    cfg = _cfg_for_destroy(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = [
        {
            "name": "x",
            "status": "Running",
            "profiles": ["default", "gisgro-base", "gisgro-binds", "gisgro-net-strict"],
        }
    ]
    incus.stop.side_effect = lambda name, **kw: (
        None
        if kw.get("force")
        else _raise(
            IncusError(
                "`incus stop x` failed (exit 1): Error: Failed shutting down instance, "
                'status is "Running": context deadline exceeded'
            )
        )
    )

    destroy_container(cfg, incus, "x", force=False)

    assert incus.stop.call_args_list[-1] == mocker.call("x", force=True)
    incus.delete.assert_called_once_with("x", force=False)


def _raise(exc):
    raise exc


def test_destroy_container_just_deletes_when_stopped(tmp_path, mocker):
    cfg = _cfg_for_destroy(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = [
        {
            "name": "x",
            "status": "Stopped",
            "profiles": ["default", "gisgro-base", "gisgro-binds", "gisgro-net-strict"],
        }
    ]
    destroy_container(cfg, incus, "x", force=True)
    incus.stop.assert_not_called()
    incus.delete.assert_called_once_with("x", force=True)


def test_destroy_raises_if_not_exists(tmp_path, mocker):
    cfg = _cfg_for_destroy(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    with pytest.raises(ValueError, match="does not exist"):
        destroy_container(cfg, incus, "missing", force=True)


def test_destroy_releases_every_pool(tmp_path, mocker):
    """Destroy must release every pooled cache slot (Chrome, Gradle, ...)
    for the container before deleting it, so every slot is freed for reuse.
    """
    cfg = _cfg_for_destroy(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = [
        {
            "name": "x",
            "status": "Stopped",
            "profiles": ["default", "gisgro-base", "gisgro-binds", "gisgro-net-strict"],
        }
    ]
    release_all = mocker.patch("jailbee.pool.release_all")

    destroy_container(cfg, incus, "x", force=True)

    release_all.assert_called_once_with(cfg, incus, "x")
    incus.delete.assert_called_once_with("x", force=True)


def test_destroy_deletes_even_when_pool_release_raises(tmp_path, mocker):
    """A pool release failure (e.g. an IncusError from a stale slot device)
    must not abort destroy: the user asked for the container to go away,
    and a leaked slot is self-healing (the next allocate/list_slots/prune
    reconciles it), while an undestroyable container is not.
    """
    from jailbee.incus import IncusError

    cfg = _cfg_for_destroy(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = [
        {
            "name": "x",
            "status": "Stopped",
            "profiles": ["default", "gisgro-base", "gisgro-binds", "gisgro-net-strict"],
        }
    ]
    mocker.patch("jailbee.pool.release_all", side_effect=IncusError("boom"))

    destroy_container(cfg, incus, "x", force=True)

    incus.delete.assert_called_once_with("x", force=True)


def test_destroy_warns_when_pool_release_raises(tmp_path, mocker, capsys):
    """The swallow stays, but it must not be silent: as written
    (`except Exception: pass`) a signature mismatch in `release_all` stopped
    pooling working with no user-visible sign at all. Matches the ACL-drop
    block a few lines below.
    """
    cfg = _cfg_for_destroy(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = [
        {
            "name": "x",
            "status": "Stopped",
            "profiles": ["default", "gisgro-base", "gisgro-binds", "gisgro-net-strict"],
        }
    ]
    mocker.patch("jailbee.pool.release_all", side_effect=TypeError("bad signature"))

    destroy_container(cfg, incus, "x", force=True)

    out = " ".join(capsys.readouterr().out.split())
    assert "release pooled cache slots" in out
    assert "bad signature" in out
    incus.delete.assert_called_once_with("x", force=True)


def test_destroy_container_cleans_gie_refs(tmp_path, mocker):
    """Destroy must clean refs/jailbee/<short>/* on the host so the
    refspecs created by `gie git fetch` don't accumulate after containers are
    destroyed.
    """
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    full = f"{cfg.container_prefix}-feat-foo"
    incus.exists.return_value = True
    incus.list_containers.return_value = [{"name": full, "status": "Stopped", "profiles": []}]
    mock_list = mocker.patch(
        "jailbee.git.list_refs",
        return_value=[
            "refs/jailbee/feat-foo/feat/foo",
            "refs/jailbee/feat-foo/feat/bar",
        ],
    )
    mock_delete = mocker.patch("jailbee.git.delete_ref")

    destroy_container(cfg, incus, full, force=True)

    mock_list.assert_called_once_with(cfg.repo_root, "refs/jailbee/feat-foo/")
    assert mock_delete.call_count == 2
    delete_refs = [c.args[1] for c in mock_delete.call_args_list]
    assert "refs/jailbee/feat-foo/feat/foo" in delete_refs
    assert "refs/jailbee/feat-foo/feat/bar" in delete_refs
    incus.delete.assert_called_once()


def test_destroy_container_removes_a_forks_commit_pin(tmp_path, mocker):
    """`jailbee fork` pins its starting commit as `refs/jailbee/<fork>/HEAD`
    so the fork's `--shared` clone outlives the source; destroying the fork
    must take the pin with it. Real git: the pin and the cleanup must agree
    on the prefix, which mocking `list_refs` would assert into existence.
    """
    import subprocess

    from jailbee import forking

    cfg = _cfg_for_new(tmp_path)
    repo = cfg.repo_root
    repo.mkdir(parents=True, exist_ok=True)

    def git(*args):
        return subprocess.run(
            ["git", *args], cwd=repo, check=True, capture_output=True, text=True
        ).stdout.strip()

    git("init", "-q", "-b", "main")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "c")
    full = f"{cfg.container_prefix}-b"
    ref = forking.pin_fork_commit(cfg, full, git("rev-parse", "HEAD"))
    incus = MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = [{"name": full, "status": "Stopped", "profiles": []}]
    assert git("for-each-ref", ref) != ""

    destroy_container(cfg, incus, full, force=True)

    assert git("for-each-ref", ref) == ""
    incus.delete.assert_called_once()


def test_destroy_container_succeeds_when_ref_cleanup_fails(tmp_path, mocker):
    """Ref cleanup is best-effort — a git failure must not block destroy."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    full = f"{cfg.container_prefix}-feat-foo"
    incus.exists.return_value = True
    incus.list_containers.return_value = [{"name": full, "status": "Stopped", "profiles": []}]
    mocker.patch("jailbee.git.list_refs", side_effect=RuntimeError("git broken"))

    destroy_container(cfg, incus, full, force=True)
    incus.delete.assert_called_once()


def test_destroy_container_prunes_background_op(make_cfg, tmp_path, monkeypatch, mocker):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = []

    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine
    from jailbee.lifecycle import destroy_container

    name = f"{cfg.container_prefix}-feat-foo"
    with Session(get_engine()) as s:
        background.start_job(
            s,
            container_name=name,
            container_prefix=cfg.container_prefix,
            branch="feat/foo",
            pid=1,
            log_path="/l",
            now=datetime.now(UTC),
        )

    destroy_container(cfg, incus, name, force=True)

    with Session(get_engine()) as s:
        assert background.list_jobs(s, cfg.container_prefix) == {}


def test_destroy_prunes_submodule_refs(tmp_path, mocker):
    """destroy_container must call prune_host_submodule_refs inside the
    best-effort try block so refs/jailbee-sub/<short>/* are cleaned up from
    each host submodule repo after container deletion."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = [
        {"name": f"{cfg.container_prefix}-feat-x", "status": "Stopped", "profiles": []}
    ]
    mocker.patch("jailbee.git.list_refs", return_value=[])
    prune = mocker.patch("jailbee.submodules.prune_host_submodule_refs")

    from jailbee.lifecycle import destroy_container

    destroy_container(cfg, incus, f"{cfg.container_prefix}-feat-x", force=True)

    prune.assert_called_once()


def test_destroy_container_fires_phase_callbacks(make_cfg, tmp_path, mocker):
    from jailbee.incus import Incus
    from jailbee.lifecycle import destroy_container

    cfg = make_cfg(tmp_path / "repo")
    incus = mocker.MagicMock(spec=Incus)
    incus.exists.return_value = True
    incus.list_containers.return_value = [{"name": "c", "status": "Running"}]
    mocker.patch("jailbee.git.list_refs", return_value=[])

    phases: list[str] = []
    destroy_container(cfg, incus, "c", force=True, on_phase=phases.append)

    assert phases == ["stopping", "deleting"]
    incus.stop.assert_called_once()
    incus.delete.assert_called_once()


def test_destroy_with_phase_callback_does_not_render_a_second_live_spinner(
    make_cfg, tmp_path, mocker
):
    from io import StringIO

    from rich.console import Console

    from jailbee import tui
    from jailbee.incus import Incus
    from jailbee.lifecycle import destroy_container

    cfg = make_cfg(tmp_path / "repo")
    incus = mocker.MagicMock(spec=Incus)
    incus.exists.return_value = True
    incus.list_containers.return_value = [{"name": "c", "status": "Running"}]
    mocker.patch("jailbee.git.list_refs", return_value=[])
    output = StringIO()
    mocker.patch.object(tui, "console", Console(file=output, force_terminal=True))
    phases = []

    destroy_container(cfg, incus, "c", force=False, on_phase=phases.append)

    assert phases == ["stopping", "deleting"]
    incus.stop.assert_called_once_with("c", timeout=120)
    incus.delete.assert_called_once_with("c", force=False)
    assert output.getvalue() == ""


def test_destroy_container_stopped_skips_stopping_phase(make_cfg, tmp_path, mocker):
    from jailbee.incus import Incus
    from jailbee.lifecycle import destroy_container

    cfg = make_cfg(tmp_path / "repo")
    incus = mocker.MagicMock(spec=Incus)
    incus.exists.return_value = True
    incus.list_containers.return_value = [{"name": "c", "status": "Stopped"}]
    mocker.patch("jailbee.git.list_refs", return_value=[])

    phases: list[str] = []
    destroy_container(cfg, incus, "c", force=True, on_phase=phases.append)

    assert phases == ["deleting"]  # not running -> no stop, no 'stopping'
    incus.stop.assert_not_called()


# ---- switch_network ----


def test_switch_network_replaces_only_net_profile(make_cfg, tmp_path, mocker):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        {
            "name": "myrepo-feat-foo",
            "status": "Running",
            "profiles": ["default", "myrepo-base", "myrepo-binds", "myrepo-net-strict"],
        }
    ]
    mocker.patch("jailbee.egress_scope.apply_container_acl")
    switch_network(cfg, incus, "myrepo-feat-foo", "loose")
    incus.profile_assign.assert_called_once_with(
        "myrepo-feat-foo",
        ["default", "myrepo-base", "myrepo-binds", "myrepo-net-loose"],
    )


def test_switch_network_rejects_unknown_mode(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        {
            "name": "myrepo-x",
            "status": "Running",
            "profiles": ["default", "myrepo-base", "myrepo-binds", "myrepo-net-strict"],
        }
    ]
    with pytest.raises(ValueError, match="Unknown network"):
        switch_network(cfg, incus, "myrepo-x", "wat")


def test_switch_network_raises_if_no_net_profile_attached(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        {
            "name": "myrepo-x",
            "status": "Running",
            "profiles": ["default", "myrepo-base", "myrepo-binds"],
        }
    ]
    with pytest.raises(ValueError, match="no network profile"):
        switch_network(cfg, incus, "myrepo-x", "loose")


def test_switch_network_calls_apply_hosts_when_switching_to_strict(
    make_cfg,
    tmp_path,
    mocker,
):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    apply = mocker.patch("jailbee.hosts.apply_hosts")
    clear = mocker.patch("jailbee.hosts.clear_hosts")
    mocker.patch("jailbee.egress_scope.apply_container_acl")
    incus = MagicMock()
    incus.list_containers.return_value = [
        {
            "name": "myrepo-x",
            "status": "Running",
            "profiles": ["default", "myrepo-base", "myrepo-binds", "myrepo-net-loose"],
        }
    ]
    switch_network(cfg, incus, "myrepo-x", "strict")

    apply.assert_called_once_with(cfg, incus, "myrepo-x", mirror_endpoint=None)
    clear.assert_not_called()


def test_switch_network_forwards_mirror_endpoint_when_switching_to_strict(
    make_cfg,
    tmp_path,
    mocker,
):
    """When switching to strict, mirror_endpoint must be forwarded so
    /etc/hosts keeps the jailbee-registry-mirror.incus row."""
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    apply = mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch("jailbee.egress_scope.apply_container_acl")
    incus = MagicMock()
    incus.list_containers.return_value = [
        {
            "name": "myrepo-x",
            "status": "Running",
            "profiles": ["default", "myrepo-base", "myrepo-binds", "myrepo-net-loose"],
        }
    ]
    switch_network(cfg, incus, "myrepo-x", "strict", mirror_endpoint=("10.42.0.7", 3128))

    apply.assert_called_once_with(cfg, incus, "myrepo-x", mirror_endpoint=("10.42.0.7", 3128))


def test_switch_network_calls_clear_hosts_when_switching_to_loose(
    make_cfg,
    tmp_path,
    mocker,
):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    apply = mocker.patch("jailbee.hosts.apply_hosts")
    clear = mocker.patch("jailbee.hosts.clear_hosts")
    mocker.patch("jailbee.egress_scope.apply_container_acl")
    incus = MagicMock()
    incus.list_containers.return_value = [
        {
            "name": "myrepo-x",
            "status": "Running",
            "profiles": ["default", "myrepo-base", "myrepo-binds", "myrepo-net-strict"],
        }
    ]
    switch_network(cfg, incus, "myrepo-x", "loose")

    clear.assert_called_once_with(cfg, incus, "myrepo-x")
    apply.assert_not_called()


def test_switch_network_to_loose_keeps_the_mirror_row(make_cfg, tmp_path, mocker):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    apply = mocker.patch("jailbee.hosts.apply_hosts")
    clear = mocker.patch("jailbee.hosts.clear_hosts")
    mocker.patch("jailbee.egress_scope.apply_container_acl")
    incus = MagicMock()
    incus.list_containers.return_value = [
        {
            "name": "myrepo-x",
            "status": "Running",
            "profiles": ["default", "myrepo-base", "myrepo-binds", "myrepo-net-strict"],
        }
    ]
    switch_network(cfg, incus, "myrepo-x", "loose", mirror_endpoint=("10.42.0.7", 3128))

    apply.assert_called_once_with(
        cfg, incus, "myrepo-x", entries=[], mirror_endpoint=("10.42.0.7", 3128)
    )
    clear.assert_not_called()


def test_switch_network_to_loose_syncs_the_proxy_after_the_switch(make_cfg, tmp_path, mocker):
    """The container's IP must leave the strict-only Squid fragment, so the sync
    runs with the NEW mode and after the profile and ACL switch have landed."""
    from jailbee import egress_proxy

    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    order: list[str] = []
    mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch("jailbee.hosts.clear_hosts")
    mocker.patch(
        "jailbee.egress_scope.apply_container_acl",
        side_effect=lambda *_a, **_k: order.append("acl"),
    )
    sync = mocker.patch.object(
        egress_proxy, "sync_container", side_effect=lambda *_a, **_k: order.append("proxy")
    )
    incus = MagicMock()
    incus.profile_assign.side_effect = lambda *_a: order.append("profile")
    incus.list_containers.return_value = [
        {
            "name": "myrepo-x",
            "status": "Running",
            "profiles": ["default", "myrepo-base", "myrepo-binds", "myrepo-net-strict"],
        }
    ]

    switch_network(cfg, incus, "myrepo-x", "loose")

    sync.assert_called_once_with(cfg, incus, "myrepo-x", "loose")
    assert order == ["profile", "acl", "proxy"]


def test_switch_network_to_strict_syncs_the_proxy_with_strict(make_cfg, tmp_path, mocker):
    from jailbee import egress_proxy

    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    mocker.patch("jailbee.hosts.apply_hosts")
    mocker.patch("jailbee.egress_scope.apply_container_acl")
    sync = mocker.patch.object(egress_proxy, "sync_container")
    incus = MagicMock()
    incus.list_containers.return_value = [
        {
            "name": "myrepo-x",
            "status": "Running",
            "profiles": ["default", "myrepo-base", "myrepo-binds", "myrepo-net-loose"],
        }
    ]

    switch_network(cfg, incus, "myrepo-x", "strict")

    sync.assert_called_once_with(cfg, incus, "myrepo-x", "strict")


def test_work_switch_loose_grants_before_removing_nic_acl(make_cfg, tmp_path, mocker):
    from jailbee.work_network import work_nic

    cfg = make_cfg(tmp_path / "myrepo")
    incus = MagicMock()
    name = "myrepo-x"
    incus.list_containers.return_value = [
        {
            "name": name,
            "profiles": ["default", "myrepo-base", "myrepo-net-work-strict"],
            "devices": {"eth0": work_nic("10.42.0.2", ["myrepo-egress"])},
        }
    ]
    calls = []
    mocker.patch("jailbee.work_acl.grant_work_loose", side_effect=lambda *a: calls.append("grant"))
    mocker.patch(
        "jailbee.work_acl.revoke_work_loose", side_effect=lambda *a: calls.append("revoke")
    )
    mocker.patch("jailbee.work_network.work_network_lock")
    mocker.patch.object(incus, "config_device_set", side_effect=lambda *a: calls.append("nic"))
    mocker.patch("jailbee.hosts.clear_hosts")

    switch_network(cfg, incus, name, "loose")

    assert calls.index("grant") < calls.index("nic")
    assert incus.config_device_set.call_args.args == (name, "eth0", {"security.acls": ""})
    incus.config_device_remove.assert_not_called()
    assert "myrepo-net-work-loose" in incus.profile_assign.call_args.args[1]


def test_work_switch_restores_strict_acl_when_marker_update_fails(make_cfg, tmp_path, mocker):
    from jailbee.work_network import work_nic

    cfg = make_cfg(tmp_path / "myrepo")
    incus = MagicMock()
    name = "myrepo-x"
    incus.list_containers.return_value = [
        {
            "name": name,
            "profiles": ["default", "myrepo-base", "myrepo-net-work-strict"],
            "devices": {"eth0": work_nic("10.42.0.2", ["myrepo-allowlist"])},
        }
    ]
    mocker.patch("jailbee.work_acl.grant_work_loose")
    mocker.patch("jailbee.work_network.work_network_lock")
    incus.profile_assign.side_effect = RuntimeError("marker failed")

    with pytest.raises(RuntimeError, match="marker failed"):
        switch_network(cfg, incus, name, "loose")

    assert incus.config_device_set.call_args_list == [
        mocker.call(name, "eth0", {"security.acls": ""}),
        mocker.call(name, "eth0", {"security.acls": "myrepo-allowlist,jailbee-services"}),
    ]


def test_work_switch_strict_marker_failure_is_reported_as_strict_and_retryable(
    make_cfg, tmp_path, mocker, capsys
):
    from jailbee.lifecycle import current_network_mode
    from jailbee.work_network import work_nic

    cfg = make_cfg(tmp_path / "myrepo")
    incus = MagicMock()
    name = "myrepo-x"
    item = {
        "name": name,
        "profiles": ["default", "myrepo-base", "myrepo-net-work-loose"],
        "devices": {"eth0": work_nic("10.42.0.2", [])},
    }
    incus.list_containers.return_value = [item]
    mocker.patch("jailbee.work_acl.revoke_work_loose")
    apply_work = mocker.patch(
        "jailbee.work_acl.apply_work_container_acl",
        side_effect=lambda *_args, **_kwargs: item["devices"]["eth0"].update(
            {"security.acls": "myrepo-allowlist"}
        ),
    )
    mocker.patch("jailbee.work_network.work_network_lock")
    incus.profile_assign.side_effect = RuntimeError("marker update failed")

    with pytest.raises(RuntimeError, match="marker update failed"):
        switch_network(cfg, incus, name, "strict")

    assert current_network_mode(cfg, incus, name) == "strict"
    warning = capsys.readouterr().out
    assert f"Network mode mismatch for '{name}'" in warning
    assert "treating it as strict until reconciled" in warning
    apply_work.assert_called_once_with(cfg, incus, name, mode="strict")


def test_work_switch_strict_retry_finishes_pending_marker_and_revoke(make_cfg, tmp_path, mocker):
    from jailbee.work_network import work_nic

    cfg = make_cfg(tmp_path / "myrepo")
    incus = MagicMock()
    name = "myrepo-x"
    incus.list_containers.return_value = [
        {
            "name": name,
            "profiles": ["default", "myrepo-base", "myrepo-net-work-loose"],
            "devices": {"eth0": work_nic("10.42.0.2", ["myrepo-allowlist"])},
        }
    ]
    incus.profile_assign.side_effect = [RuntimeError("transient"), None]
    revoke = mocker.patch("jailbee.work_acl.revoke_work_loose")
    apply_work = mocker.patch(
        "jailbee.work_acl.apply_work_container_acl",
        side_effect=lambda *_args, **_kwargs: incus.list_containers.return_value[0]["devices"][
            "eth0"
        ].update({"security.acls": "myrepo-allowlist"}),
    )
    mocker.patch("jailbee.work_network.work_network_lock")
    mocker.patch("jailbee.hosts.apply_hosts")

    with pytest.raises(RuntimeError, match="transient"):
        switch_network(cfg, incus, name, "strict")
    switch_network(cfg, incus, name, "strict")

    assert incus.profile_assign.call_count == 2
    assert apply_work.call_count == 2
    assert all(call.kwargs == {"mode": "strict"} for call in apply_work.call_args_list)
    assert revoke.call_count == 1


# ---- resolve_container_name ----


def test_resolve_container_name_full_match_wins(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()

    def exists(n):
        return n == "myrepo-feat-x"

    incus.exists.side_effect = exists
    assert resolve_container_name(cfg, incus, "myrepo-feat-x") == "myrepo-feat-x"


def test_resolve_container_name_prefix_fallback(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()

    def exists(n):
        return n == "myrepo-feat-x"

    incus.exists.side_effect = exists
    assert resolve_container_name(cfg, incus, "feat-x") == "myrepo-feat-x"


def test_resolve_container_name_full_match_other_repo(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()

    def exists(n):
        return n == "other-feat-x"

    incus.exists.side_effect = exists
    assert resolve_container_name(cfg, incus, "other-feat-x") == "other-feat-x"


def test_ssh_resolve_rejects_excluded_exact_container_before_exists_probe(
    make_cfg, tmp_path, monkeypatch
):
    from jailbee.remote_ssh.session import REMOTE_EXCLUDED_REPOS_ENV, REMOTE_TRANSPORT_ENV

    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "secret-feat", "profiles": ["secret-base"]}]
    monkeypatch.setenv(REMOTE_TRANSPORT_ENV, "ssh")
    monkeypatch.setenv(REMOTE_EXCLUDED_REPOS_ENV, '["secret"]')

    with pytest.raises(ValueError, match="no such container"):
        resolve_container_name(cfg, incus, "secret-feat")

    incus.exists.assert_not_called()


def test_resolve_container_name_not_found_lists_attempts(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.exists.return_value = False
    with pytest.raises(ValueError, match="myrepo-feat-x"):
        resolve_container_name(cfg, incus, "feat-x")


# ---- new_container HTTPS_PROXY wiring ----


def _write_ca(tmp_path):
    """Write a fake CA PEM and return its path."""
    ca = tmp_path / "ca.crt"
    ca.write_text("-----BEGIN CERTIFICATE-----\nfake-cert\n-----END CERTIFICATE-----\n")
    return ca


def test_new_container_applies_docker_proxy_for_strict(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    apply = mocker.patch("jailbee.docker_daemon.apply_docker_proxy")
    incus = MagicMock()
    incus.exists.return_value = False
    ca_path = _write_ca(tmp_path)

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        mirror_endpoint=("10.234.216.1", 3128),
        mirror_ca_path=ca_path,
    )
    new_container(cfg, incus, opts)

    apply.assert_called_once()
    # Positional: (incus, name); kwargs: ca_cert_pem, port
    assert apply.call_args.args[0] is incus
    assert apply.call_args.args[1] == "repo-feat-x"
    assert apply.call_args.kwargs["ca_cert_pem"].startswith("-----BEGIN CERTIFICATE-----")
    assert apply.call_args.kwargs["port"] == 3128


def test_new_container_applies_docker_proxy_for_loose(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    apply = mocker.patch("jailbee.docker_daemon.apply_docker_proxy")
    incus = MagicMock()
    incus.exists.return_value = False
    ca_path = _write_ca(tmp_path)

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="loose",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        mirror_endpoint=("10.234.216.1", 3128),
        mirror_ca_path=ca_path,
    )
    new_container(cfg, incus, opts)

    apply.assert_called_once()


def test_new_container_skips_docker_proxy_when_mirror_endpoint_is_none(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    apply = mocker.patch("jailbee.docker_daemon.apply_docker_proxy")
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        mirror_endpoint=None,
        mirror_ca_path=None,
    )
    new_container(cfg, incus, opts)

    apply.assert_not_called()


def test_new_container_skips_docker_proxy_when_ca_path_is_none(tmp_path, mocker):
    """Mirror endpoint computed but CA file unreadable → skip rather than crash."""
    cfg = _cfg_for_new(tmp_path)
    apply = mocker.patch("jailbee.docker_daemon.apply_docker_proxy")
    incus = MagicMock()
    incus.exists.return_value = False

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        mirror_endpoint=("10.234.216.1", 3128),
        mirror_ca_path=None,
    )
    new_container(cfg, incus, opts)

    apply.assert_not_called()


def test_new_container_applies_docker_proxy_after_start(tmp_path, mocker):
    """CA cert + dockerd restart need the container running."""
    cfg = _cfg_for_new(tmp_path)
    call_order: list[str] = []
    mocker.patch(
        "jailbee.docker_daemon.apply_docker_proxy",
        side_effect=lambda *_a, **_kw: call_order.append("proxy"),
    )
    incus = MagicMock()
    incus.exists.return_value = False
    incus.start.side_effect = lambda *_a, **_kw: call_order.append("start")
    ca_path = _write_ca(tmp_path)

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        mirror_endpoint=("10.234.216.1", 3128),
        mirror_ca_path=ca_path,
    )
    new_container(cfg, incus, opts)

    assert call_order.index("start") < call_order.index("proxy")


# ---- resolve_container_for_interactive ----


def test_resolver_returns_resolved_name_when_given(make_cfg, tmp_path):
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    incus = MagicMock()
    incus.exists.side_effect = lambda n: n == "myrepo-feat-foo"

    picker = MagicMock()
    is_interactive = MagicMock(return_value=True)

    result = resolve_container_for_interactive(
        cfg,
        incus,
        "feat-foo",
        picker=picker,
        is_interactive=is_interactive,
    )

    assert result == "myrepo-feat-foo"
    picker.assert_not_called()
    is_interactive.assert_not_called()


def test_resolver_errors_when_no_containers(make_cfg, tmp_path):
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    incus = MagicMock()
    incus.list_containers.return_value = []  # zero
    picker = MagicMock()

    with pytest.raises(MissingValue, match="no managed containers"):
        resolve_container_for_interactive(
            cfg,
            incus,
            None,
            picker=picker,
            is_interactive=lambda: True,
        )

    picker.assert_not_called()


def test_resolver_auto_picks_single_container(make_cfg, tmp_path):
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    incus = MagicMock()
    incus.list_containers.return_value = [_container(name="myrepo-feat-only")]
    picker = MagicMock()
    is_interactive = MagicMock(return_value=True)

    result = resolve_container_for_interactive(
        cfg,
        incus,
        None,
        picker=picker,
        is_interactive=is_interactive,
    )

    assert result == "myrepo-feat-only"
    picker.assert_not_called()
    is_interactive.assert_not_called()


def test_resolver_invokes_picker_when_multiple_and_interactive(make_cfg, tmp_path):
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-feat-a"),
        _container(name="myrepo-feat-b"),
    ]
    picker = MagicMock(return_value="myrepo-feat-b")
    is_interactive = MagicMock(return_value=True)

    result = resolve_container_for_interactive(
        cfg,
        incus,
        None,
        picker=picker,
        is_interactive=is_interactive,
    )

    assert result == "myrepo-feat-b"
    is_interactive.assert_called_once_with()
    picker.assert_called_once()
    (passed_containers,) = picker.call_args.args
    assert [c.name for c in passed_containers] == ["myrepo-feat-a", "myrepo-feat-b"]


def test_resolver_errors_when_multiple_and_non_interactive(make_cfg, tmp_path):
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-feat-a"),
        _container(name="myrepo-feat-b"),
    ]
    picker = MagicMock()
    is_interactive = MagicMock(return_value=False)

    with pytest.raises(MissingValue, match="Candidates: feat-a, feat-b"):
        resolve_container_for_interactive(
            cfg,
            incus,
            None,
            picker=picker,
            is_interactive=is_interactive,
        )

    picker.assert_not_called()


def test_resolver_raises_when_picker_cancelled(make_cfg, tmp_path):
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-feat-a"),
        _container(name="myrepo-feat-b"),
    ]
    picker = MagicMock(return_value=None)  # Ctrl+C

    with pytest.raises(Cancelled):
        resolve_container_for_interactive(
            cfg,
            incus,
            None,
            picker=picker,
            is_interactive=lambda: True,
        )


def test_resolver_with_background_resolves_op_when_no_container(make_cfg, tmp_path, monkeypatch):
    """A named in-flight op resolves even though the container doesn't exist yet."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    incus = MagicMock()
    incus.exists.return_value = False  # container not created yet

    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine

    with Session(get_engine()) as s:
        background.start_job(
            s,
            container_name=f"{cfg.container_prefix}-feat-bg",
            container_prefix=cfg.container_prefix,
            branch="feat/bg",
            pid=4242,
            log_path="/l",
            now=datetime.now(UTC),
        )

    result = resolve_container_for_interactive(cfg, incus, "feat-bg", with_background=True)
    assert result == f"{cfg.container_prefix}-feat-bg"


def test_resolver_without_background_still_raises_for_missing(make_cfg, tmp_path, monkeypatch):
    """With the flag off, a missing container raises as before (no DB lookup)."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    incus = MagicMock()
    incus.exists.return_value = False

    with pytest.raises(ValueError, match="no such container"):
        resolve_container_for_interactive(cfg, incus, "feat-bg")


def test_resolver_with_background_raises_when_neither_exists(make_cfg, tmp_path, monkeypatch):
    """Flag on but no container and no op → original ValueError re-raised."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    incus = MagicMock()
    incus.exists.return_value = False

    with pytest.raises(ValueError, match="no such container"):
        resolve_container_for_interactive(cfg, incus, "nonexistent", with_background=True)


def test_resolver_always_prompt_shows_picker_for_a_single_container(make_cfg, tmp_path):
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    incus = MagicMock()
    incus.list_containers.return_value = [_container(name="myrepo-feat-only")]
    picker = MagicMock(return_value="myrepo-feat-only")

    result = resolve_container_for_interactive_detailed(
        cfg, incus, None, picker=picker, is_interactive=lambda: True, always_prompt=True
    )

    picker.assert_called_once()
    assert result.name == "myrepo-feat-only"
    assert result.auto_selected is False  # the user saw it and chose it


def test_resolver_always_prompt_off_a_tty_is_missing_value(make_cfg, tmp_path):
    """A destructive choice is never settled silently: off a TTY it is exit 2."""
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    incus = MagicMock()
    incus.list_containers.return_value = [_container(name="myrepo-feat-only")]
    picker = MagicMock()

    with pytest.raises(MissingValue):
        resolve_container_for_interactive_detailed(
            cfg, incus, None, picker=picker, is_interactive=lambda: False, always_prompt=True
        )

    picker.assert_not_called()


def test_resolver_always_prompt_does_not_affect_a_named_container(make_cfg, tmp_path):
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    incus = MagicMock()
    incus.exists.side_effect = lambda n: n == "myrepo-feat-foo"
    picker = MagicMock()

    result = resolve_container_for_interactive_detailed(
        cfg, incus, "feat-foo", picker=picker, is_interactive=lambda: True, always_prompt=True
    )

    picker.assert_not_called()
    assert result.name == "myrepo-feat-foo"


def test_resolver_always_prompt_cancel_raises(make_cfg, tmp_path):
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    incus = MagicMock()
    incus.list_containers.return_value = [_container(name="myrepo-feat-only")]

    with pytest.raises(Cancelled):
        resolve_container_for_interactive_detailed(
            cfg,
            incus,
            None,
            picker=MagicMock(return_value=None),
            is_interactive=lambda: True,
            always_prompt=True,
        )


def test_resolver_default_still_auto_picks_a_single_container(make_cfg, tmp_path):
    """The regression guard: every other caller keeps today's behaviour."""
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    incus = MagicMock()
    incus.list_containers.return_value = [_container(name="myrepo-feat-only")]
    picker = MagicMock()

    result = resolve_container_for_interactive_detailed(
        cfg, incus, None, picker=picker, is_interactive=lambda: True
    )

    picker.assert_not_called()
    assert result.auto_selected is True


# ---- resolve_container_for_interactive_detailed (auto_selected reporting) ----


def test_detailed_resolver_explicit_name_is_not_auto_selected(make_cfg, tmp_path):
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    incus = MagicMock()
    incus.exists.side_effect = lambda n: n == "myrepo-feat-foo"

    result = resolve_container_for_interactive_detailed(
        cfg,
        incus,
        "feat-foo",
        picker=MagicMock(),
        is_interactive=MagicMock(return_value=True),
    )

    assert result == ResolvedContainer(name="myrepo-feat-foo", auto_selected=False)


def test_detailed_resolver_single_container_is_auto_selected(make_cfg, tmp_path):
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    incus = MagicMock()
    incus.list_containers.return_value = [_container(name="myrepo-feat-only")]
    picker = MagicMock()

    result = resolve_container_for_interactive_detailed(
        cfg,
        incus,
        None,
        picker=picker,
        is_interactive=MagicMock(return_value=True),
    )

    assert result == ResolvedContainer(name="myrepo-feat-only", auto_selected=True)
    picker.assert_not_called()


def test_detailed_resolver_picker_choice_is_not_auto_selected(make_cfg, tmp_path):
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-feat-a"),
        _container(name="myrepo-feat-b"),
    ]

    result = resolve_container_for_interactive_detailed(
        cfg,
        incus,
        None,
        picker=MagicMock(return_value="myrepo-feat-b"),
        is_interactive=MagicMock(return_value=True),
    )

    assert result == ResolvedContainer(name="myrepo-feat-b", auto_selected=False)


def test_plain_resolver_still_returns_a_bare_name(make_cfg, tmp_path):
    """The 18 existing call sites must keep getting a str, not a dataclass."""
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    incus = MagicMock()
    incus.list_containers.return_value = [_container(name="myrepo-feat-only")]

    result = resolve_container_for_interactive(
        cfg,
        incus,
        None,
        picker=MagicMock(),
        is_interactive=MagicMock(return_value=True),
    )

    assert result == "myrepo-feat-only"


# ---- short_name ----


def test_short_name_strips_own_prefix(make_cfg, tmp_path):
    from jailbee.lifecycle import short_name

    cfg = make_cfg(tmp_path)
    full = f"{cfg.container_prefix}-feat-foo"
    assert short_name(cfg, full) == "feat-foo"


def test_short_name_returns_name_without_prefix_unchanged(make_cfg, tmp_path):
    from jailbee.lifecycle import short_name

    cfg = make_cfg(tmp_path)
    assert short_name(cfg, "other-repo-feat-foo") == "other-repo-feat-foo"


def test_short_name_only_strips_leading_match(make_cfg, tmp_path):
    from jailbee.lifecycle import short_name

    cfg = make_cfg(tmp_path)
    embedded = f"foo-{cfg.container_prefix}-bar"
    assert short_name(cfg, embedded) == embedded


# ---- agent install/update integration in new_container ----


def _new_opts(**overrides):
    base = dict(
        container_branch="feat/foo",
        name=None,
        network="strict",
        memory="4GB",
        cpu=4,
        from_base="gie-golden",
        clone=True,
        autostart=False,
    )
    base.update(overrides)
    return NewContainerOptions(**base)


def _patch_new_container_deps(mocker):
    mocker.patch("jailbee.submodules.transport_submodules_to_container")
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=False)
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value="abc1234")
    mocker.patch("jailbee.lifecycle.fetch_remote_ref")


def test_new_container_calls_ensure_agents(make_cfg, tmp_path, mocker):
    """`new_container` delegates agent install/update to `agents.ensure_agents`,
    passing the in-container repo dir and the run's mirror endpoint.

    The install-vs-update dispatch itself (per-agent enable/auto_update/
    network logic) is unit-tested in tests/test_agents.py; this only pins
    the integration boundary — that `new_container` calls `ensure_agents`
    with the right container/repo_dir/mirror_endpoint, at all.
    """
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo, default_branch="main")
    cfg = with_agent(cfg, "claude", enabled=True)
    incus = MagicMock()
    incus.exists.return_value = False
    _patch_new_container_deps(mocker)
    ensure_agents = mocker.patch("jailbee.agents.ensure_agents")

    opts = _new_opts(mirror_endpoint=("10.0.0.1", 5000))
    new_container(cfg, incus, opts)

    ensure_agents.assert_called_once()
    call = ensure_agents.call_args
    assert call.args[0] is cfg
    assert call.args[1] is incus
    assert call.args[3] == f"/home/{CONTAINER_USERNAME}/{cfg.container_prefix}"
    assert call.kwargs["mirror_endpoint"] == ("10.0.0.1", 5000)


def test_new_container_ensure_agents_runs_before_autostart(make_cfg, tmp_path, mocker):
    """Ordering pin: agents are installed/updated before autostart execs
    them (see the call site's comment for why mounts/network order it)."""
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo, default_branch="main")
    incus = MagicMock()
    incus.exists.return_value = False
    _patch_new_container_deps(mocker)
    calls: list[str] = []
    mocker.patch(
        "jailbee.agents.ensure_agents", side_effect=lambda *a, **kw: calls.append("agents")
    )
    mocker.patch(
        "jailbee.autostart.run_autostart",
        side_effect=lambda *a, **kw: (calls.append("autostart"), _EMPTY_PLAN)[1],
    )

    new_container(cfg, incus, _new_opts(autostart=True))

    assert calls[0] == "agents"
    assert "autostart" in calls[1:]


def test_new_container_syncs_gie_skills(make_cfg, tmp_path, mocker):
    """claude.enabled → gie skills are synced into the shared dir during new."""
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo, default_branch="main")
    cfg = with_agent(cfg, "claude", enabled=True)
    incus = MagicMock()
    incus.exists.return_value = False
    _patch_new_container_deps(mocker)
    sync = mocker.patch("jailbee.agent_skills.sync_agent_skills")

    new_container(cfg, incus, _new_opts())

    sync.assert_called_once_with(cfg)


def test_new_container_syncs_instructions_before_init(make_cfg, tmp_path, mocker):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo, default_branch="main")
    incus = MagicMock()
    incus.exists.return_value = False
    _patch_new_container_deps(mocker)
    events = []
    sync = mocker.patch(
        "jailbee.agent_instructions.sync_global_instructions",
        side_effect=lambda cfg: events.append("sync"),
    )
    incus.init.side_effect = lambda *a, **kw: events.append("init")

    new_container(cfg, incus, _new_opts())

    sync.assert_called_once_with(cfg)
    assert events == ["sync", "init"]


def test_new_container_invokes_on_phase_in_order(make_cfg, tmp_path, mocker):
    """on_phase fires at creating -> cloning -> autostart boundaries."""
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo, default_branch="main")
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=False)
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value="abc1234")
    mocker.patch("jailbee.lifecycle.fetch_remote_ref")
    # Autostart runs against a MagicMock incus; stub it so the test stays a
    # pure callback-ordering check.
    mocker.patch("jailbee.autostart.run_autostart")

    phases: list[str] = []
    opts = NewContainerOptions(
        container_branch="feat/foo",
        name=None,
        network="strict",
        memory="4GB",
        cpu=4,
        from_base="gie-golden",
        clone=True,
        autostart=True,
    )
    new_container(cfg, incus, opts, on_phase=phases.append)

    assert phases == ["creating", "cloning", "autostart"]


def test_new_container_without_on_phase_is_unchanged(make_cfg, tmp_path, mocker):
    """The synchronous path (on_phase=None) must not error."""
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo, default_branch="main")
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=False)
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value="abc1234")
    mocker.patch("jailbee.lifecycle.fetch_remote_ref")

    opts = NewContainerOptions(
        container_branch="feat/foo",
        name=None,
        network="strict",
        memory="4GB",
        cpu=4,
        from_base="gie-golden",
        clone=True,
        autostart=False,
    )
    # Must not raise.
    new_container(cfg, incus, opts)


@pytest.mark.parametrize("live", [True, False])
def test_list_containers_attaches_job_phase_to_existing(
    make_cfg, tmp_path, monkeypatch, mocker, live
):
    """A running container with a matching BackgroundJob row gets job_phase set."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        {
            "name": f"{cfg.container_prefix}-feat-foo",
            "status": "Running",
            "profiles": ["default", f"{cfg.container_prefix}-base"],
            "config": {},
            "state": None,
        }
    ]
    incus.config_get.return_value = None

    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine

    mocker.patch("jailbee.background.worker_alive", return_value=live)

    with Session(get_engine()) as s:
        background.start_job(
            s,
            container_name=f"{cfg.container_prefix}-feat-foo",
            container_prefix=cfg.container_prefix,
            branch="feat/foo",
            pid=4242,
            log_path="/l",
            now=datetime.now(UTC),
        )
        background.set_phase(
            s, f"{cfg.container_prefix}-feat-foo", background.PHASE_CLONING, now=datetime.now(UTC)
        )

    out = list_containers(cfg, incus, with_background=True)
    assert len(out) == 1
    assert out[0].job_phase == "cloning"
    assert out[0].job_pid == 4242
    assert out[0].job_live is live


def test_list_containers_synthesises_row_for_container_less_op(make_cfg, tmp_path, monkeypatch):
    """A BackgroundJob with no live container shows as a synthetic row."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    parent_name = f"{cfg.container_prefix}-orchestrator"
    incus.list_containers.return_value = [
        {
            "name": parent_name,
            "status": "Running",
            "profiles": ["default", f"{cfg.container_prefix}-base"],
            "config": {},
            "state": None,
        }
    ]

    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine

    with Session(get_engine()) as s:
        background.start_job(
            s,
            container_name=f"{cfg.container_prefix}-feat-pre",
            container_prefix=cfg.container_prefix,
            branch="feat/pre",
            pid=4242,
            log_path="/l",
            now=datetime(2020, 1, 1, tzinfo=UTC),
            spawned_by=parent_name,
        )

    out = list_containers(cfg, incus, with_background=True)
    assert [c.name for c in out] == [parent_name, f"{cfg.container_prefix}-feat-pre"]
    placeholder = out[1]
    assert placeholder.state == "—"
    assert placeholder.job_phase == "starting"
    assert placeholder.child is not None
    from jailbee.dashboard.fork_tree import FORK_GLYPH, fork_layout, name_prefix

    assert name_prefix(fork_layout(out), placeholder.name) == FORK_GLYPH
    incus.list_containers.return_value.append(
        {
            "name": placeholder.name,
            "status": "Running",
            "profiles": ["default", f"{cfg.container_prefix}-base"],
            "config": {"user.jailbee.spawned_by": parent_name},
            "state": None,
            "created_at": "2026-11-24T12:00:00Z",
        }
    )
    appeared = list_containers(cfg, incus, with_background=True)
    child = next(c for c in appeared if c.name == placeholder.name)
    assert child.child is not None
    assert child.created_at == datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
    assert name_prefix(fork_layout(appeared), child.name) == FORK_GLYPH

    with Session(get_engine()) as s:
        s.delete(s.get(background.BackgroundJob, placeholder.name))
        s.commit()

    without_job = list_containers(cfg, incus, with_background=True)
    child_without_job = next(c for c in without_job if c.name == placeholder.name)
    assert child_without_job.created_at == child.created_at


def test_list_containers_attaches_job_error_to_existing(make_cfg, tmp_path, monkeypatch):
    """A failed job whose container exists carries error_msg onto ContainerInfo."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        {
            "name": f"{cfg.container_prefix}-feat-foo",
            "status": "Running",
            "profiles": ["default", f"{cfg.container_prefix}-base"],
            "config": {},
            "state": None,
        }
    ]
    incus.config_get.return_value = None

    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine

    name = f"{cfg.container_prefix}-feat-foo"
    with Session(get_engine()) as s:
        background.start_job(
            s,
            container_name=name,
            container_prefix=cfg.container_prefix,
            branch="feat/foo",
            pid=4242,
            log_path="/l",
            now=datetime.now(UTC),
        )
        background.fail_job(s, name, "autostart step 'deps' failed", now=datetime.now(UTC))

    out = list_containers(cfg, incus, with_background=True)
    assert len(out) == 1
    assert out[0].job_phase == "failed"
    assert out[0].job_error == "autostart step 'deps' failed"


def test_list_containers_synthetic_row_carries_job_error(make_cfg, tmp_path, monkeypatch):
    """A failed job with no container still surfaces its error message."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = []

    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine

    name = f"{cfg.container_prefix}-ghost"
    with Session(get_engine()) as s:
        background.start_job(
            s,
            container_name=name,
            container_prefix=cfg.container_prefix,
            branch="feat/ghost",
            pid=4242,
            log_path="/l",
            now=datetime.now(UTC),
        )
        background.fail_job(s, name, "base image missing", now=datetime.now(UTC))

    out = list_containers(cfg, incus, with_background=True)
    assert len(out) == 1
    assert out[0].state == "—"
    assert out[0].job_phase == "failed"
    assert out[0].job_error == "base image missing"


def test_list_containers_without_with_background_skips_db(make_cfg, tmp_path):
    """Default callers don't touch the DB (job_phase stays None)."""
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        {
            "name": f"{cfg.container_prefix}-feat-foo",
            "status": "Running",
            "profiles": ["default", f"{cfg.container_prefix}-base"],
            "config": {},
            "state": None,
        }
    ]
    incus.config_get.return_value = None

    out = list_containers(cfg, incus)
    assert out[0].job_phase is None


# ---- share_local (.local) auto-mount ----


def _share_local_device_add_calls(incus):
    return [c for c in incus.config_device_add.call_args_list if c.args[1] == "share-local"]


def test_new_container_attaches_share_local_rw_and_excludes(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    (cfg.repo_root / ".local").mkdir()
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=True,
    )
    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )

    new_container(cfg, incus, opts)

    calls = _share_local_device_add_calls(incus)
    assert len(calls) == 1
    _name, device, dev_type, props = calls[0].args
    assert device == "share-local"
    assert dev_type == "disk"
    assert props["source"] == str(cfg.repo_root / ".local")
    assert props["path"] == f"/home/dev/{cfg.repo_root.name}/.local"
    assert "readonly" not in props  # RW

    exclude_calls = [
        c
        for c in incus.exec.call_args_list
        if any(".git/info/exclude" in str(a) for a in c.args[1])
    ]
    assert exclude_calls, "expected a .git/info/exclude write"


def test_new_container_skips_share_local_when_dir_absent(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)  # no .local dir created
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=True,
    )
    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )

    new_container(cfg, incus, opts)

    assert _share_local_device_add_calls(incus) == []


def test_new_container_skips_share_local_when_disabled(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    (cfg.repo_root / ".local").mkdir()
    cfg = cfg.model_copy(update={"share_local": False})
    # model_copy drops computed attrs; restore the ones new_container needs.
    object.__setattr__(cfg, "repo_root", tmp_path / "repo")
    object.__setattr__(cfg, "default_branch", "dev")
    object.__setattr__(cfg, "container_prefix", "repo")
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch(
        "jailbee.lifecycle.branch_exists_locally",
        return_value=True,
    )
    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )

    new_container(cfg, incus, opts)

    assert _share_local_device_add_calls(incus) == []


def test_new_container_mount_mode_skips_share_local(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    (cfg.repo_root / ".local").mkdir()
    incus = MagicMock()
    incus.exists.return_value = False
    opts = NewContainerOptions(
        container_branch="",
        name=f"{cfg.container_prefix}-mountsmoke",
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=False,
        autostart=False,
        mount=True,
    )

    new_container(cfg, incus, opts)

    assert _share_local_device_add_calls(incus) == []


def test_lookup_background_job_matches_short_name(make_cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()

    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine
    from jailbee.lifecycle import lookup_background_job

    with Session(get_engine()) as s:
        background.start_job(
            s,
            container_name=f"{cfg.container_prefix}-feat-foo",
            container_prefix=cfg.container_prefix,
            branch="feat/foo",
            pid=4242,
            log_path="/l",
            now=datetime.now(UTC),
        )

    # short name, full name, and the exact stored name all resolve
    assert (
        lookup_background_job(cfg, "feat-foo").container_name == f"{cfg.container_prefix}-feat-foo"
    )
    assert (
        lookup_background_job(cfg, f"{cfg.container_prefix}-feat-foo").container_name
        == f"{cfg.container_prefix}-feat-foo"
    )
    # a miss returns None
    assert lookup_background_job(cfg, "nope") is None


def test_wait_for_background_ready_returns_when_row_cleared(make_cfg, tmp_path, monkeypatch):
    """Wait returns once the job row is deleted; phase changes fire on_phase.

    Models a ``--no-autostart`` create: the worker goes cloning -> done without
    ever reaching the autostart phase, so the only ready signal is the row
    being deleted.
    """
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    full = f"{cfg.container_prefix}-feat-w"

    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine
    from jailbee.lifecycle import wait_for_background_ready

    engine = get_engine()
    with Session(engine) as s:
        background.start_job(
            s,
            container_name=full,
            container_prefix=cfg.container_prefix,
            branch="feat/w",
            pid=4242,
            log_path="/l",
            now=datetime.now(UTC),
        )
        background.set_phase(s, full, background.PHASE_CLONING, now=datetime.now(UTC))

    monkeypatch.setattr(background, "worker_alive", lambda _pid, **_kw: True)

    # The one fake sleep deletes the row, simulating the worker finishing.
    def fake_sleep(_interval):
        with Session(engine) as s:
            background.delete_job(s, full)

    seen: list[str] = []
    wait_for_background_ready(cfg, full, sleep=fake_sleep, on_phase=seen.append)
    assert seen == [background.PHASE_CLONING]


def test_wait_for_background_ready_returns_early_at_autostart(make_cfg, tmp_path, monkeypatch):
    """A create op that reaches autostart is attachable: wait returns before
    the op finishes, because the container is already started by then."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    full = f"{cfg.container_prefix}-feat-a"

    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine
    from jailbee.db.models import BackgroundJob
    from jailbee.lifecycle import wait_for_background_ready

    engine = get_engine()
    with Session(engine) as s:
        background.start_job(
            s,
            container_name=full,
            container_prefix=cfg.container_prefix,
            branch="feat/a",
            pid=4242,
            log_path="/l",
            now=datetime.now(UTC),
        )
        background.set_phase(s, full, background.PHASE_CLONING, now=datetime.now(UTC))

    monkeypatch.setattr(background, "worker_alive", lambda _pid, **_kw: True)

    # Only one transition (cloning -> autostart) is queued. The worker never
    # deletes the row here, so if the wait did NOT return at autostart the next
    # sleep would StopIteration and the test would fail loudly.
    transitions = iter([background.PHASE_AUTOSTART])

    def fake_sleep(_interval):
        with Session(engine) as s:
            background.set_phase(s, full, next(transitions), now=datetime.now(UTC))

    seen: list[str] = []
    wait_for_background_ready(cfg, full, sleep=fake_sleep, on_phase=seen.append)

    assert seen == [background.PHASE_CLONING, background.PHASE_AUTOSTART]
    # Returned without waiting for deletion: the job row is still present.
    with Session(engine) as s:
        assert s.get(BackgroundJob, full) is not None


def test_wait_for_background_ready_returns_early_at_autostart_for_a_boot(
    make_cfg, tmp_path, monkeypatch
):
    """A background `jailbee restart` is attachable at autostart for the same
    reason a create is: the container is up and the steps run in tmux windows
    the user may want to watch."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    full = f"{cfg.container_prefix}-feat-b"

    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine
    from jailbee.db.models import JOB_BOOT, BackgroundJob
    from jailbee.lifecycle import wait_for_background_ready

    engine = get_engine()
    with Session(engine) as s:
        background.start_job(
            s,
            container_name=full,
            container_prefix=cfg.container_prefix,
            branch=None,
            pid=4242,
            log_path="/l",
            now=datetime.now(UTC),
            op_kind=JOB_BOOT,
        )

    monkeypatch.setattr(background, "worker_alive", lambda _pid, **_kw: True)

    transitions = iter([background.PHASE_AUTOSTART])

    def fake_sleep(_interval):
        with Session(engine) as s:
            background.set_phase(s, full, next(transitions), now=datetime.now(UTC))

    seen: list[str] = []
    wait_for_background_ready(cfg, full, sleep=fake_sleep, on_phase=seen.append)

    assert seen == [background.PHASE_STARTING, background.PHASE_AUTOSTART]
    with Session(engine) as s:
        assert s.get(BackgroundJob, full) is not None


def test_wait_for_background_ready_names_a_failed_boot(make_cfg, tmp_path, monkeypatch):
    """The failure message says which op broke — 'boot', not 'creation'."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    full = f"{cfg.container_prefix}-feat-c"

    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine
    from jailbee.db.models import JOB_BOOT
    from jailbee.lifecycle import wait_for_background_ready

    with Session(get_engine()) as s:
        background.start_job(
            s,
            container_name=full,
            container_prefix=cfg.container_prefix,
            branch=None,
            pid=4242,
            log_path="/l",
            now=datetime.now(UTC),
            op_kind=JOB_BOOT,
        )
        background.fail_job(s, full, "boom", now=datetime.now(UTC))

    with pytest.raises(ValueError, match=r"background boot of .* failed: boom"):
        wait_for_background_ready(cfg, full, sleep=MagicMock())


def test_wait_for_background_ready_raises_on_failed(make_cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    full = f"{cfg.container_prefix}-feat-f"

    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine
    from jailbee.lifecycle import wait_for_background_ready

    with Session(get_engine()) as s:
        background.start_job(
            s,
            container_name=full,
            container_prefix=cfg.container_prefix,
            branch="feat/f",
            pid=4242,
            log_path="/l",
            now=datetime.now(UTC),
        )
        background.fail_job(s, full, "boom", now=datetime.now(UTC))

    sleep = MagicMock()
    with pytest.raises(ValueError, match="boom"):
        wait_for_background_ready(cfg, full, sleep=sleep)
    sleep.assert_not_called()


def test_wait_for_background_ready_raises_when_worker_dead(make_cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    full = f"{cfg.container_prefix}-feat-d"

    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine
    from jailbee.lifecycle import wait_for_background_ready

    with Session(get_engine()) as s:
        background.start_job(
            s,
            container_name=full,
            container_prefix=cfg.container_prefix,
            branch="feat/d",
            pid=4242,
            log_path="/l",
            now=datetime.now(UTC),
        )

    monkeypatch.setattr(background, "worker_alive", lambda _pid, **_kw: False)

    sleep = MagicMock()
    with pytest.raises(ValueError, match="worker"):
        wait_for_background_ready(cfg, full, sleep=sleep)
    sleep.assert_not_called()


def _autostart_row(cfg, full: str, *, pid: int, failed: bool = False) -> None:
    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine
    from jailbee.db.models import JOB_AUTOSTART

    with Session(get_engine()) as s:
        background.start_job(
            s,
            container_name=full,
            container_prefix=cfg.container_prefix,
            branch=None,
            pid=pid,
            log_path="/l",
            now=datetime.now(UTC),
            op_kind=JOB_AUTOSTART,
        )
        if failed:
            background.fail_job(s, full, "a deferred stage blew up", now=datetime.now(UTC))
        else:
            background.set_phase(s, full, "deps", now=datetime.now(UTC))


def _never_sleep(_s: float) -> None:
    """A poll loop that reaches here would spin forever: the supervisor rows
    below never change, so "not attachable" means "never returns". Raising
    turns that hang into a failure."""
    raise AssertionError("waited on a supervisor instead of attaching")


def test_wait_for_background_ready_attaches_over_a_failed_supervisor(
    make_cfg, tmp_path, monkeypatch
):
    """A failed *deferred* stage must not cost the user a shell: the container
    is up and usable — that is the whole reason the autostart kind exists."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    full = f"{cfg.container_prefix}-feat-s"

    from jailbee.lifecycle import wait_for_background_ready

    _autostart_row(cfg, full, pid=4242, failed=True)

    wait_for_background_ready(cfg, full, sleep=_never_sleep)


def test_wait_for_background_ready_attaches_over_a_dead_supervisor(make_cfg, tmp_path, monkeypatch):
    """Same for a killed supervisor: its container is still running."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    full = f"{cfg.container_prefix}-feat-k"

    from jailbee import background
    from jailbee.lifecycle import wait_for_background_ready

    _autostart_row(cfg, full, pid=4242)
    monkeypatch.setattr(background, "worker_alive", lambda _pid, **_kw: False)

    wait_for_background_ready(cfg, full, sleep=_never_sleep)


def test_wait_for_background_ready_attaches_over_a_live_supervisor(make_cfg, tmp_path, monkeypatch):
    """And it never waits one out — the deferred stages run behind the shell."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()
    full = f"{cfg.container_prefix}-feat-l"

    from jailbee import background
    from jailbee.lifecycle import wait_for_background_ready

    _autostart_row(cfg, full, pid=4242)
    monkeypatch.setattr(background, "worker_alive", lambda _pid, **_kw: True)

    wait_for_background_ready(cfg, full, sleep=_never_sleep)


def test_wait_for_background_ready_returns_instantly_when_no_row(make_cfg, tmp_path, monkeypatch):
    """A name with no job row is already ready; sleep is never called."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    cfg = make_cfg(tmp_path / "myrepo")
    cfg.repo_root.mkdir()

    from jailbee.lifecycle import wait_for_background_ready

    called = MagicMock()
    wait_for_background_ready(cfg, f"{cfg.container_prefix}-none", sleep=called)
    called.assert_not_called()


def test_new_container_inits_submodules_after_clone(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=True)
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    init_mock = mocker.patch("jailbee.submodules.init_submodules_in_container")

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    assert init_mock.call_count == 1
    assert init_mock.call_args.kwargs["repo_dir"].startswith("/home/")


def test_new_container_skips_submodules_when_disabled(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    cfg = cfg.model_copy(update={"new": cfg.new.model_copy(update={"submodules": False})})
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=True)
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    init_mock = mocker.patch("jailbee.submodules.init_submodules_in_container")

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    init_mock.assert_not_called()


def test_list_containers_populates_op_kind(make_cfg, tmp_path, monkeypatch, mocker):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine
    from jailbee.db.models import JOB_DESTROY
    from jailbee.incus import Incus
    from jailbee.lifecycle import list_containers

    cfg = make_cfg(tmp_path / "repo")
    object.__setattr__(cfg, "container_prefix", "myrepo")
    incus = mocker.MagicMock(spec=Incus)
    incus.list_containers.return_value = [
        {
            "name": "myrepo-dying",
            "status": "Running",
            "profiles": ["default", "myrepo-net-strict"],
            "state": {"network": {}},
            "config": {},
        }
    ]
    incus.config_get.return_value = None

    with Session(get_engine()) as s:
        background.start_job(
            s,
            container_name="myrepo-dying",
            container_prefix="myrepo",
            branch=None,
            pid=123,
            log_path="/l",
            now=datetime.now(UTC),
            op_kind=JOB_DESTROY,
        )

    rows = list_containers(cfg, incus, with_background=True)
    dying = next(c for c in rows if c.name == "myrepo-dying")
    assert dying.job_kind == JOB_DESTROY
    assert dying.job_phase == background.PHASE_STARTING


def test_wait_for_background_ready_rejects_destroy_op(make_cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    import os
    from datetime import UTC, datetime

    import pytest
    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine
    from jailbee.db.models import JOB_DESTROY
    from jailbee.lifecycle import wait_for_background_ready

    cfg = make_cfg(tmp_path / "repo")
    object.__setattr__(cfg, "container_prefix", "myrepo")
    with Session(get_engine()) as s:
        background.start_job(
            s,
            container_name="myrepo-dying",
            container_prefix="myrepo",
            branch=None,
            pid=os.getpid(),  # alive, so the guard (not the dead-pid path) fires
            log_path="/l",
            now=datetime.now(UTC),
            op_kind=JOB_DESTROY,
        )

    with pytest.raises(ValueError, match="being destroyed"):
        wait_for_background_ready(cfg, "myrepo-dying", sleep=lambda _s: None)


@pytest.mark.parametrize("alive", [True, False])
def test_wait_for_background_ready_on_a_stop_row(make_cfg, tmp_path, monkeypatch, mocker, alive):
    """A live stop refuses the attach; a stop row whose process died gates nothing.

    Mutation: let the dead row fall through to the generic "worker is gone"
    path and the second case raises.
    """
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    from datetime import UTC, datetime

    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine
    from jailbee.db.models import JOB_STOP
    from jailbee.lifecycle import wait_for_background_ready

    cfg = make_cfg(tmp_path / "repo")
    object.__setattr__(cfg, "container_prefix", "myrepo")
    with Session(get_engine()) as s:
        assert background.claim_job(
            s,
            container_name="myrepo-x",
            container_prefix="myrepo",
            pid=4242,
            phase=background.PHASE_STOPPING,
            now=datetime.now(UTC),
            op_kind=JOB_STOP,
        )
    mocker.patch("jailbee.background.worker_alive", return_value=alive)

    if alive:
        with pytest.raises(ValueError, match="being stopped"):
            wait_for_background_ready(cfg, "myrepo-x", sleep=lambda _s: None)
    else:
        wait_for_background_ready(cfg, "myrepo-x", sleep=lambda _s: None)


def test_wait_for_background_ready_dead_destroy_worker_reports_gone(
    make_cfg, tmp_path, monkeypatch
):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    from datetime import UTC, datetime

    import pytest
    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine
    from jailbee.db.models import JOB_DESTROY
    from jailbee.lifecycle import wait_for_background_ready

    cfg = make_cfg(tmp_path / "repo")
    object.__setattr__(cfg, "container_prefix", "myrepo")
    with Session(get_engine()) as s:
        background.start_job(
            s,
            container_name="myrepo-dying",
            container_prefix="myrepo",
            branch=None,
            pid=2**31 - 1,  # effectively-guaranteed-dead pid on Linux
            log_path="/l",
            now=datetime.now(UTC),
            op_kind=JOB_DESTROY,
        )

    # A dead destroy worker reports "gone", not "being destroyed".
    with pytest.raises(ValueError, match="is gone"):
        wait_for_background_ready(cfg, "myrepo-dying", sleep=lambda _s: None)


def test_wait_for_background_ready_failed_destroy_says_destroy(make_cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    from datetime import UTC, datetime

    import pytest
    from sqlmodel import Session

    from jailbee import background
    from jailbee.db import get_engine
    from jailbee.db.models import JOB_DESTROY
    from jailbee.lifecycle import wait_for_background_ready

    cfg = make_cfg(tmp_path / "repo")
    object.__setattr__(cfg, "container_prefix", "myrepo")
    with Session(get_engine()) as s:
        background.start_job(
            s,
            container_name="myrepo-dying",
            container_prefix="myrepo",
            branch=None,
            pid=2**31 - 1,  # guaranteed-dead pid so destroy guard does not fire
            log_path="/l",
            now=datetime.now(UTC),
            op_kind=JOB_DESTROY,
        )
        background.fail_job(s, "myrepo-dying", "delete blew up", now=datetime.now(UTC))

    with pytest.raises(ValueError, match="destroy of 'dying' failed"):
        wait_for_background_ready(cfg, "myrepo-dying", sleep=lambda _s: None)


# ---- _clone_repo_in_container: gie-base ref seeding ----


def test_clone_seeds_gie_base_ref(mocker, make_cfg, tmp_path):
    from jailbee.lifecycle import _clone_repo_in_container

    cfg = make_cfg(tmp_path)
    incus = mocker.MagicMock()
    mocker.patch("jailbee.lifecycle._wire_origin_and_tracking")
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value="deadbeefcafe")
    # Submodules off so the clone path doesn't reach into submodule helpers.
    object.__setattr__(cfg.new, "submodules", False)

    _clone_repo_in_container(
        cfg,
        incus,
        "p-feat-x",
        "feat/x",
        source_branch="main",
        create_new_branch=True,
        repo_target="/home/dev/repo",
        base_branch="main",
    )

    # One exec must seed refs/jailbee/base/main from the HOST's origin/main SHA
    # (the container clone does not carry refs/remotes/origin/main itself).
    seed_calls = [c for c in incus.exec.call_args_list if "update-ref" in c.args[1]]
    assert len(seed_calls) == 1
    assert seed_calls[0].args[1] == [
        "git",
        "-C",
        "/home/dev/repo",
        "update-ref",
        "refs/jailbee/base/main",
        "deadbeefcafe",
    ]


def test_clone_seed_swallows_missing_origin_base(mocker, make_cfg, tmp_path):
    from jailbee.incus import IncusError
    from jailbee.lifecycle import _clone_repo_in_container

    cfg = make_cfg(tmp_path)
    incus = mocker.MagicMock()
    mocker.patch("jailbee.lifecycle._wire_origin_and_tracking")
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value="deadbeefcafe")
    object.__setattr__(cfg.new, "submodules", False)

    # update-ref raises (object unreachable) — must not propagate.
    def exec_side_effect(name, argv, **kwargs):
        if "update-ref" in argv:
            raise IncusError("fatal: refs/remotes/origin/main not a valid ref")
        return ""

    incus.exec.side_effect = exec_side_effect

    # Should complete without raising.
    _clone_repo_in_container(
        cfg,
        incus,
        "p-feat-x",
        "feat/x",
        source_branch="main",
        create_new_branch=True,
        repo_target="/home/dev/repo",
        base_branch="main",
    )


def test_clone_commit_transports_submodules_before_offline_initialization(
    mocker, make_cfg, tmp_path
):
    from jailbee.lifecycle import _clone_repo_in_container

    cfg = make_cfg(tmp_path)
    incus = mocker.MagicMock()
    mocker.patch("jailbee.lifecycle._wire_origin_and_tracking")
    base = "b" * 40
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value=base)
    mocker.patch("jailbee.lifecycle.rev_parse", return_value=None)
    order = mocker.Mock()
    transport = mocker.patch("jailbee.submodules.transport_submodules_to_container")
    init = mocker.patch("jailbee.submodules.init_submodules_in_container")
    order.attach_mock(transport, "transport")
    order.attach_mock(init, "init")
    sha = "a" * 40
    _clone_repo_in_container(
        cfg,
        incus,
        "child",
        "child",
        source_branch="main",
        create_new_branch=True,
        repo_target="/child",
        base_branch="main",
        checkout_commit=sha,
    )
    assert [call[0] for call in order.mock_calls] == ["transport", "init"]
    transport.assert_called_once_with(
        cfg, incus, "child", repo_dir="/child", commit=sha, base_commit=base, pin_commits=True
    )
    assert init.call_args.kwargs["preseeded"] is True


# ---- submodule sub-rows (Task 3) ----


def test_submodule_sub_rows_formats_changed_submodules():
    from jailbee.git_status import GitStatus, SubmoduleChange
    from jailbee.lifecycle import ContainerInfo, submodule_sub_rows

    c = ContainerInfo(
        name="p-feat-x",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
    )
    c.git_status = GitStatus(
        wt="clean",
        ahead_diff="+42 -7",
        ahead_count="2",
        conflict="ok",
        submodules=(
            SubmoduleChange("deps/libfoo", 42, 7, 2, 0, 0, "modified"),
            SubmoduleChange("vendor/bar", 0, 0, 5, 3, 0, "new"),
        ),
    )
    rows = submodule_sub_rows(c)
    assert rows[0]["name"] == "  └ deps/libfoo"
    assert rows[0]["target_diff"] == "+42 -7"
    assert rows[0]["ahead_count"] == "2"
    assert rows[0]["behind_count"] == ""  # zero submodule counts are blank
    assert "ahead_diff" not in rows[0]
    assert rows[0]["wt"] == "clean"
    assert rows[1]["name"] == "  └ vendor/bar"
    assert rows[1]["wt"] == "+3 -0"
    assert "[dim]clean[/dim]" in rows[1]["sync"]


def test_submodule_sub_rows_empty_when_no_status():
    from jailbee.lifecycle import ContainerInfo, submodule_sub_rows

    c = ContainerInfo(
        name="p-feat-x",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
    )
    assert submodule_sub_rows(c) == []


def test_submodule_sub_rows_render_unknown_probe_data_as_question_marks():
    from jailbee.git_status import GitStatus, SubmoduleChange
    from jailbee.lifecycle import ContainerInfo, submodule_sub_rows

    c = ContainerInfo(
        name="p-feat-x",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
    )
    c.git_status = GitStatus(
        wt="clean",
        ahead_diff="clean",
        ahead_count="0",
        conflict="ok",
        submodules=(
            SubmoduleChange(
                "deps/lib",
                target_ins=None,
                target_del=None,
                ahead_commits=None,
                behind_commits=None,
            ),
        ),
    )

    rows = submodule_sub_rows(c)

    assert rows == [
        {
            "sync": "    ↑? ↓? ?",
            "name": "  └ deps/lib",
            "wt": "clean",
            "target_diff": "?",
            "ahead_count": "?",
            "behind_count": "?",
        }
    ]


def test_ls_field_specs_json_includes_submodules_when_enabled():
    from datetime import UTC, datetime

    from jailbee.git_status import GitStatus, SubmoduleChange
    from jailbee.lifecycle import ContainerInfo, ls_field_specs

    c = ContainerInfo(
        name="p-feat-x",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
    )
    c.git_status = GitStatus(
        wt="clean",
        ahead_diff="+42 -7",
        ahead_count="2",
        conflict="ok",
        submodules=(SubmoduleChange("deps/libfoo", 42, 7, 2, 0, 0, "modified"),),
    )
    specs = {
        f.name: f
        for f in ls_field_specs(now=datetime(2026, 6, 8, tzinfo=UTC), show_submodules=True)
    }
    payload = specs["git_status"].json(c)
    assert payload["submodules"] == [
        {
            "path": "deps/libfoo",
            "target_ins": 42,
            "target_del": 7,
            "ahead_commits": 2,
            "behind_commits": 0,
            "wt_ins": 0,
            "wt_del": 0,
            "status": "modified",
        }
    ]

    specs_off = {
        f.name: f
        for f in ls_field_specs(now=datetime(2026, 6, 8, tzinfo=UTC), show_submodules=False)
    }
    assert "submodules" not in specs_off["git_status"].json(c)


def test_json_emits_the_probe_token_not_the_bullet_for_a_missing_target():
    from jailbee.lifecycle import ls_field_specs

    c = _ci_with_status(behind_count="•", host_behind_count="•")
    by_name = {f.name: f for f in ls_field_specs(now=_NOW)}
    assert by_name["behind_count"].json(c) == "missing"
    payload = by_name["git_status"].json(c)
    assert payload["behind_count"] == "missing"
    assert payload["host_behind_count"] == "missing"
    # display keeps the bullet
    assert "↓•" in by_name["behind_count"].cell(c)


def test_live_target_fields_and_json_metadata():
    from jailbee.git_status import GitStatus
    from jailbee.lifecycle import ls_field_specs

    c = _ci_with_status(
        ahead_diff="+99 -1",
        target_diff="clean",
        ahead_count="2",
        behind_count="1",
        base_source="local",
        base_sha="a" * 40,
        tracking_relation="equal",
        upstream_ref="origin/main",
    )
    assert isinstance(c.git_status, GitStatus)
    specs = ls_field_specs(now=_NOW)
    by_name = {field.name: field for field in specs}
    assert "ahead_diff" not in by_name
    assert [
        (f.name, f.header)
        for f in specs
        if f.name in ("target_diff", "ahead_count", "behind_count")
    ] == [("target_diff", "DIFF ±"), ("ahead_count", "↑"), ("behind_count", "↓")]
    assert all(
        not by_name[name].default_table for name in ("target_diff", "ahead_count", "behind_count")
    )
    assert by_name["target_diff"].json(c) == "clean"
    payload = by_name["git_status"].json(c)
    assert payload["target_diff"] == "clean"
    assert payload["behind_count"] == "1"
    assert payload["base_source"] == "local"
    assert payload["base_sha"] == "a" * 40
    assert "ahead_diff" not in payload


def test_tracking_fallback_base_marker_and_grouped_notices():
    from jailbee.lifecycle import ls_field_specs, tracking_notices

    first = _ci_with_status(
        base_source="tracking", tracking_relation="tracking-ahead", upstream_ref="origin/main"
    )
    first.base_branch = "main"
    second = _ci_with_status(tracking_relation="tracking-ahead", upstream_ref="origin/main")
    second.base_branch = "main"
    third = _ci_with_status(tracking_relation="diverged", upstream_ref="origin/release")
    third.base_branch = "release"
    fields = {f.name: f for f in ls_field_specs(now=_NOW)}
    assert "tracking" in fields["base"].cell(first)
    notices = tracking_notices([first, second, third])
    assert len(notices) == 2
    assert "origin/main" in notices[0] and "behind" in notices[0]
    assert "origin/release" in notices[1] and "diverged" in notices[1]


_NOW = datetime(2026, 6, 8, tzinfo=UTC)


def test_tracking_warning_is_per_container_and_names_no_repository():
    from jailbee.lifecycle import tracking_warning

    behind = _ci_with_status(tracking_relation="tracking-ahead", upstream_ref="origin/main")
    diverged = _ci_with_status(tracking_relation="diverged", upstream_ref="origin/main")
    equal = _ci_with_status(tracking_relation="equal", upstream_ref="origin/main")
    local_ahead = _ci_with_status(tracking_relation="local-ahead", upstream_ref="origin/main")
    assert tracking_warning(behind) == "local target behind fetched origin/main"
    assert tracking_warning(diverged) == "local target diverged from fetched origin/main"
    assert tracking_warning(equal) is None and tracking_warning(local_ahead) is None
    behind.git_status = None
    assert tracking_warning(behind) is None


def _ci_with_status(**status_kwargs):
    from jailbee.git_status import GitStatus
    from jailbee.lifecycle import ContainerInfo

    base = {"wt": "clean", "ahead_diff": "clean", "ahead_count": "0", "conflict": "ok"}
    return ContainerInfo(
        name="myrepo-feat-x",
        state="Running",
        network="strict",
        ip=None,
        memory_limit=None,
        git_status=GitStatus(**{**base, **status_kwargs}),
    )


def test_local_columns_render_values():
    from jailbee.lifecycle import ls_field_specs

    ci = _ci_with_status(local_diff="+12 -3", local_count="3")
    specs = {f.name: f for f in ls_field_specs(now=_NOW)}

    assert specs["local_diff"].cell(ci) == "+12 -3"
    assert specs["local_count"].cell(ci) == "3"
    assert specs["local_diff"].header == "LOCAL ±"
    assert specs["local_count"].header == "L↑"
    assert specs["local_count"].justify == "right"


def test_local_columns_render_clean_unknown_and_zero():
    from jailbee.lifecycle import ls_field_specs

    specs = {f.name: f for f in ls_field_specs(now=_NOW)}

    clean = _ci_with_status(local_diff="clean", local_count="0")
    assert specs["local_diff"].cell(clean) == "[dim]clean[/dim]"
    assert specs["local_count"].cell(clean) == "[dim]0[/dim]"

    unknown = _ci_with_status(local_diff="?", local_count="?")
    assert specs["local_diff"].cell(unknown) == "[yellow]?[/yellow]"
    assert specs["local_count"].cell(unknown) == "[yellow]?[/yellow]"


def test_local_columns_render_dash_without_git_status():
    from jailbee.lifecycle import ContainerInfo, ls_field_specs

    ci = ContainerInfo(
        name="myrepo-feat-x",
        state="Stopped",
        network="strict",
        ip=None,
        memory_limit=None,
    )
    specs = {f.name: f for f in ls_field_specs(now=_NOW)}

    assert specs["local_diff"].cell(ci) == "[dim]—[/dim]"
    assert specs["local_count"].cell(ci) == "[dim]—[/dim]"


def test_local_columns_are_opt_in():
    """The default table is already wide — these arrive via --fields or config."""
    from jailbee.lifecycle import ls_field_specs

    specs = {f.name: f for f in ls_field_specs(now=_NOW)}

    assert specs["local_diff"].default_table is False
    assert specs["local_count"].default_table is False
    assert specs["local_diff"].default_json is False
    assert specs["local_count"].default_json is False


def test_git_status_json_carries_the_new_keys():
    from jailbee.lifecycle import ls_field_specs

    ci = _ci_with_status(
        head_sha="abc123", remote_contained=True, local_diff="+12 -3", local_count="3"
    )
    spec = next(f for f in ls_field_specs(now=_NOW) if f.name == "git_status")

    payload = spec.json(ci)

    assert payload["head_sha"] == "abc123"
    assert payload["remote_contained"] is True
    assert payload["local_diff"] == "+12 -3"
    assert payload["local_count"] == "3"


def test_conflict_cell_marks_a_live_conflict_differently_from_a_predicted_one():
    """The MERGE cell must prefer the container's live merge state over the
    conflict prediction — that is the whole point of `merge_label` (Task 2)."""
    from jailbee.lifecycle import ls_field_specs

    spec = next(f for f in ls_field_specs(now=_NOW) if f.name == "conflict")

    live = _ci_with_status(conflict="ok", in_progress="merge", unmerged=1)
    predicted = _ci_with_status(conflict="conflict")

    assert "conflict!" in spec.cell(live)
    assert "conflict!" not in spec.cell(predicted)
    assert "conflict" in spec.cell(predicted)


def test_git_status_json_carries_the_new_state_fields():
    """`in_progress`/`unmerged` reach JSON consumers via the `git_status`
    payload, while the `conflict` field keeps its own prediction-only meaning
    (see the `conflict` FieldSpec's `json=` lambda) — the two are allowed to
    disagree in the mid-merge case by design."""
    from jailbee.lifecycle import ls_field_specs

    ci = _ci_with_status(conflict="ok", in_progress="merge", unmerged=2)
    spec = next(f for f in ls_field_specs(now=_NOW) if f.name == "git_status")

    payload = spec.json(ci)

    assert payload["in_progress"] == "merge"
    assert payload["unmerged"] == 2
    # The prediction keeps its own name and its own meaning.
    assert payload["conflict"] == "ok"


def _pr_field():
    from datetime import UTC, datetime

    from jailbee.lifecycle import ls_field_specs

    now = datetime(2026, 7, 20, tzinfo=UTC)
    return next(f for f in ls_field_specs(now=now) if f.name == "pr")


def test_pr_field_cell_author():
    from jailbee.lifecycle import ContainerInfo

    field = _pr_field()
    c = ContainerInfo(
        name="r-x",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        pr_number=123,
        pr_author=True,
    )
    assert field.cell(c) == "#123"
    assert field.json(c) == {"number": 123, "role": "author", "pending_actions": 0}


def test_pr_field_cell_review():
    from jailbee.lifecycle import ContainerInfo

    field = _pr_field()
    c = ContainerInfo(
        name="r-x",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        pr_number=456,
        pr_author=False,
    )
    assert field.cell(c) == "#456↓"
    assert field.json(c) == {"number": 456, "role": "review", "pending_actions": 0}


def test_pr_field_cell_empty_when_no_pr():
    from jailbee.lifecycle import ContainerInfo

    field = _pr_field()
    c = ContainerInfo(name="r-x", state="Running", network=None, ip=None, memory_limit=None)
    assert field.cell(c) == ""
    assert field.json(c) is None


def test_pr_field_show_if():
    from jailbee.lifecycle import ContainerInfo

    field = _pr_field()
    no_pr = ContainerInfo(name="r-a", state="Running", network=None, ip=None, memory_limit=None)
    with_pr = ContainerInfo(
        name="r-b",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        pr_number=1,
    )
    assert field.show_if is not None
    assert field.show_if([no_pr]) is False
    assert field.show_if([no_pr, with_pr]) is True


def test_pr_field_cell_marks_pending_outbox_actions():
    from jailbee.git_status import GitStatus
    from jailbee.lifecycle import ContainerInfo

    field = _pr_field()
    c = ContainerInfo(
        name="r-x",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        pr_number=1234,
        pr_author=False,
        git_status=GitStatus(
            wt="clean",
            ahead_diff="clean",
            ahead_count="0",
            conflict="ok",
            pending_pr_actions=2,
        ),
    )
    assert field.cell(c) == "#1234↓ ✉2"
    assert field.json(c) == {"number": 1234, "role": "review", "pending_actions": 2}


def test_pr_field_cell_shows_marker_without_a_pr_number():
    from jailbee.git_status import GitStatus
    from jailbee.lifecycle import ContainerInfo

    field = _pr_field()
    c = ContainerInfo(
        name="r-x",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        git_status=GitStatus(
            wt="clean",
            ahead_diff="clean",
            ahead_count="0",
            conflict="ok",
            pending_pr_actions=1,
        ),
    )
    assert field.cell(c) == "✉1"
    assert field.json(c) == {"pending_actions": 1}


def test_pr_field_cell_no_marker_when_pending_is_none_or_zero():
    from jailbee.git_status import GitStatus
    from jailbee.lifecycle import ContainerInfo

    field = _pr_field()
    none_pending = ContainerInfo(
        name="r-a",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        pr_number=1234,
        pr_author=True,
        git_status=GitStatus(
            wt="clean",
            ahead_diff="clean",
            ahead_count="0",
            conflict="ok",
            pending_pr_actions=None,
        ),
    )
    zero_pending = ContainerInfo(
        name="r-b",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        pr_number=1234,
        pr_author=True,
        git_status=GitStatus(
            wt="clean",
            ahead_diff="clean",
            ahead_count="0",
            conflict="ok",
            pending_pr_actions=0,
        ),
    )
    assert field.cell(none_pending) == "#1234"
    assert field.json(none_pending) == {"number": 1234, "role": "author", "pending_actions": 0}
    assert field.cell(zero_pending) == "#1234"
    assert field.json(zero_pending) == {"number": 1234, "role": "author", "pending_actions": 0}


def test_pr_field_show_if_widens_for_pending_actions_without_a_pr_number():
    from jailbee.git_status import GitStatus
    from jailbee.lifecycle import ContainerInfo

    field = _pr_field()
    only_pending = ContainerInfo(
        name="r-a",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        git_status=GitStatus(
            wt="clean",
            ahead_diff="clean",
            ahead_count="0",
            conflict="ok",
            pending_pr_actions=1,
        ),
    )
    nothing = ContainerInfo(name="r-b", state="Running", network=None, ip=None, memory_limit=None)

    assert field.show_if is not None
    assert field.show_if([only_pending]) is True
    assert field.show_if([nothing]) is False


def _issues_field():
    from datetime import UTC, datetime

    from jailbee.lifecycle import ls_field_specs

    now = datetime(2026, 7, 20, tzinfo=UTC)
    return next(f for f in ls_field_specs(now=now) if f.name == "issues")


def test_issues_field_cell_empty_when_no_pending():
    from jailbee.lifecycle import ContainerInfo

    field = _issues_field()
    c = ContainerInfo(name="r-x", state="Running", network=None, ip=None, memory_limit=None)
    assert field.cell(c) == ""
    assert field.json(c) is None


def test_issues_field_cell_marks_pending_outbox_actions():
    from jailbee.git_status import GitStatus
    from jailbee.lifecycle import ContainerInfo

    field = _issues_field()
    c = ContainerInfo(
        name="r-x",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        git_status=GitStatus(
            wt="clean",
            ahead_diff="clean",
            ahead_count="0",
            conflict="ok",
            pending_issue_actions=2,
        ),
    )
    assert field.cell(c) == "✉2"
    assert field.json(c) == {"pending_actions": 2}


def test_issues_field_cell_no_marker_when_pending_is_none_or_zero():
    from jailbee.git_status import GitStatus
    from jailbee.lifecycle import ContainerInfo

    field = _issues_field()
    none_pending = ContainerInfo(
        name="r-a",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        git_status=GitStatus(
            wt="clean",
            ahead_diff="clean",
            ahead_count="0",
            conflict="ok",
            pending_issue_actions=None,
        ),
    )
    zero_pending = ContainerInfo(
        name="r-b",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        git_status=GitStatus(
            wt="clean",
            ahead_diff="clean",
            ahead_count="0",
            conflict="ok",
            pending_issue_actions=0,
        ),
    )
    assert field.cell(none_pending) == ""
    assert field.json(none_pending) is None
    assert field.cell(zero_pending) == ""
    assert field.json(zero_pending) is None


def test_issues_field_show_if_hidden_when_all_zero_or_none():
    from jailbee.git_status import GitStatus
    from jailbee.lifecycle import ContainerInfo

    field = _issues_field()
    nothing = ContainerInfo(name="r-a", state="Running", network=None, ip=None, memory_limit=None)
    zero = ContainerInfo(
        name="r-b",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        git_status=GitStatus(
            wt="clean", ahead_diff="clean", ahead_count="0", conflict="ok", pending_issue_actions=0
        ),
    )
    pending = ContainerInfo(
        name="r-c",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        git_status=GitStatus(
            wt="clean", ahead_diff="clean", ahead_count="0", conflict="ok", pending_issue_actions=1
        ),
    )
    assert field.show_if is not None
    assert field.show_if([nothing, zero]) is False
    assert field.show_if([nothing, pending]) is True


def test_git_status_json_does_not_include_pending_issue_actions():
    """`_git_status_json` never carried `pending_pr_actions` either — the
    outbox counts ride the dedicated `pr`/`issues` fields, not the folded
    GIT STATUS JSON blob."""
    from jailbee.lifecycle import ls_field_specs

    now = datetime(2026, 7, 20, tzinfo=UTC)
    spec = next(f for f in ls_field_specs(now=now) if f.name == "git_status")
    from jailbee.git_status import GitStatus
    from jailbee.lifecycle import ContainerInfo

    ci = ContainerInfo(
        name="r-x",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        git_status=GitStatus(
            wt="clean",
            ahead_diff="clean",
            ahead_count="0",
            conflict="ok",
            pending_pr_actions=2,
            pending_issue_actions=3,
        ),
    )
    payload = spec.json(ci)
    assert payload is not None
    assert "pending_pr_actions" not in payload
    assert "pending_issue_actions" not in payload


def test_mode_field_shows_only_when_a_mount_container_exists():
    """MODE is a constant column on a clone-only host, and constants are
    width without information. It comes back the moment the two modes
    coexist and telling a row's kind apart starts to matter."""
    from datetime import UTC, datetime

    from jailbee.lifecycle import ContainerInfo, ls_field_specs

    specs = ls_field_specs(now=datetime(2026, 6, 8, tzinfo=UTC), all_repos=False)
    field = next(f for f in specs if f.name == "mode")
    clone = ContainerInfo(
        name="r-a", state="Running", network=None, ip=None, memory_limit=None, mode="clone"
    )
    mount = ContainerInfo(
        name="r-b", state="Running", network=None, ip=None, memory_limit=None, mode="mount"
    )

    assert field.show_if is not None
    assert field.show_if([clone, clone]) is False
    assert field.show_if([clone, mount]) is True


# ---- CLI-level submodule sub-row tests (Task 3) ----


def _setup_repo_with_gitmodules(tmp_path, name="myrepo"):
    """Create a minimal fake repo directory with .jailbee/config.yaml and .gitmodules."""
    repo = tmp_path / name
    (repo / ".git").mkdir(parents=True)
    (repo / ".jailbee").mkdir()
    (repo / ".jailbee" / "config.yaml").write_text("{}\n")
    (repo / ".gitmodules").write_text('[submodule "deps/libfoo"]\n\tpath = deps/libfoo\n')
    return repo


def test_ls_shows_submodule_rows_when_gitmodules_present(tmp_path, mocker):
    """``gie ls`` renders indented sub-rows for submodule changes when .gitmodules exists."""
    from typer.testing import CliRunner

    from jailbee.cli import app
    from jailbee.git_status import GitStatus, SubmoduleChange
    from jailbee.lifecycle import ContainerInfo

    repo = _setup_repo_with_gitmodules(tmp_path, "myrepo")
    mocker.patch(
        "jailbee.cli._resolve_config_path",
        return_value=repo / ".jailbee" / "config.yaml",
    )

    containers = [
        ContainerInfo(
            name="myrepo-feat-sub",
            state="Running",
            network="strict",
            ip="10.0.0.1",
            memory_limit="4GB",
            repo="myrepo",
            mode="clone",
            base_branch="main",
            git_status=GitStatus(
                wt="clean",
                ahead_diff="+42 -7",
                ahead_count="2",
                conflict="ok",
                submodules=(SubmoduleChange("deps/libfoo", 42, 7, 2, 0, 0, "modified"),),
            ),
        ),
    ]
    mocker.patch("jailbee.lifecycle.list_containers", return_value=containers)
    mocker.patch("jailbee.incus.Incus")

    result = CliRunner().invoke(app, ["ls"], env={"COLUMNS": "250"})
    assert result.exit_code == 0, result.stdout
    assert "└ deps/libfoo" in result.stdout


def test_ls_no_submodules_flag_suppresses_rows(tmp_path, mocker):
    """``gie ls --no-submodules`` hides the submodule sub-rows even in a submodule repo."""
    from typer.testing import CliRunner

    from jailbee.cli import app
    from jailbee.git_status import GitStatus, SubmoduleChange
    from jailbee.lifecycle import ContainerInfo

    repo = _setup_repo_with_gitmodules(tmp_path, "myrepo")
    mocker.patch(
        "jailbee.cli._resolve_config_path",
        return_value=repo / ".jailbee" / "config.yaml",
    )

    containers = [
        ContainerInfo(
            name="myrepo-feat-sub",
            state="Running",
            network="strict",
            ip="10.0.0.1",
            memory_limit="4GB",
            repo="myrepo",
            mode="clone",
            base_branch="main",
            git_status=GitStatus(
                wt="clean",
                ahead_diff="+42 -7",
                ahead_count="2",
                conflict="ok",
                submodules=(SubmoduleChange("deps/libfoo", 42, 7, 2, 0, 0, "modified"),),
            ),
        ),
    ]
    mocker.patch("jailbee.lifecycle.list_containers", return_value=containers)
    mocker.patch("jailbee.incus.Incus")

    result = CliRunner().invoke(app, ["ls", "--no-submodules"], env={"COLUMNS": "250"})
    assert result.exit_code == 0, result.stdout
    assert "libfoo" not in result.stdout


def test_ls_job_cell_names_the_phase_a_dead_worker_died_in(mocker):
    """A dead worker keeps its phase in the label, not a bare 'failed'."""
    from datetime import UTC, datetime

    from jailbee import background
    from jailbee.lifecycle import ContainerInfo, ls_field_specs

    mocker.patch.object(background, "worker_alive", return_value=False)
    c = ContainerInfo(
        name="myrepo-feat-foo",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        repo="myrepo",
        job_phase=background.PHASE_CLONING,
        job_pid=999,
        job_kind="create",
    )
    spec = next(
        f for f in ls_field_specs(now=datetime.now(UTC), all_repos=False) if f.name == "job"
    )
    assert "cloning (dead)" in spec.cell(c)
    assert spec.json(c) == "cloning (dead)"


def test_ls_job_cell_agrees_with_job_ls_phase_cell_for_a_live_destroy_job(mocker):
    """`gie ls`'s JOB cell and `gie job ls`'s PHASE cell must never disagree
    about the same state — a live `destroy`-kind job in `starting` reads
    'destroying' in both."""
    from datetime import UTC, datetime, timedelta

    from jailbee import background, jobs
    from jailbee.db.models import JOB_DESTROY, BackgroundJob
    from jailbee.lifecycle import ContainerInfo, ls_field_specs

    mocker.patch.object(background, "worker_alive", return_value=True)
    now = datetime.now(UTC)
    c = ContainerInfo(
        name="myrepo-feat-foo",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        repo="myrepo",
        job_phase=background.PHASE_STARTING,
        job_pid=999,
        job_kind=JOB_DESTROY,
    )
    job = BackgroundJob(
        container_name="myrepo-feat-foo",
        container_prefix="myrepo",
        branch="feat/foo",
        phase=background.PHASE_STARTING,
        pid=999,
        log_path="/logs/myrepo-feat-foo.log",
        error_msg=None,
        op_kind=JOB_DESTROY,
        started_at=now - timedelta(minutes=1),
        updated_at=now,
    )

    ls_spec = next(f for f in ls_field_specs(now=now, all_repos=False) if f.name == "job")
    job_spec = next(f for f in jobs.job_field_specs(now=now, all_repos=False) if f.name == "phase")

    assert "destroying" in ls_spec.cell(c)
    assert "destroying" in job_spec.cell(job)
    assert "[yellow]" in ls_spec.cell(c)
    assert "[yellow]" in job_spec.cell(job)


def test_ls_job_cell_agrees_with_job_ls_phase_cell_for_a_dead_destroy_job(mocker):
    """A dead destroy job reads 'starting (dead)' in both places, not
    'destroying' — the friendlier name must not hide a vanished worker."""
    from datetime import UTC, datetime, timedelta

    from jailbee import background, jobs
    from jailbee.db.models import JOB_DESTROY, BackgroundJob
    from jailbee.lifecycle import ContainerInfo, ls_field_specs

    mocker.patch.object(background, "worker_alive", return_value=False)
    now = datetime.now(UTC)
    c = ContainerInfo(
        name="myrepo-feat-foo",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        repo="myrepo",
        job_phase=background.PHASE_STARTING,
        job_pid=999,
        job_kind=JOB_DESTROY,
    )
    job = BackgroundJob(
        container_name="myrepo-feat-foo",
        container_prefix="myrepo",
        branch="feat/foo",
        phase=background.PHASE_STARTING,
        pid=999,
        log_path="/logs/myrepo-feat-foo.log",
        error_msg=None,
        op_kind=JOB_DESTROY,
        started_at=now - timedelta(minutes=1),
        updated_at=now,
    )

    ls_spec = next(f for f in ls_field_specs(now=now, all_repos=False) if f.name == "job")
    job_spec = next(f for f in jobs.job_field_specs(now=now, all_repos=False) if f.name == "phase")

    assert "starting (dead)" in ls_spec.cell(c)
    assert "starting (dead)" in job_spec.cell(job)
    assert "[red]" in ls_spec.cell(c)
    assert "[red]" in job_spec.cell(job)


def _new_env(make_cfg, tmp_path, mocker, *, local_branch: bool = True):
    """The `new_container` fixture set used by the branch-config tests.

    `local_branch=True` makes `feat/foo` resolve as a local branch, so the
    clone ref is `refs/heads/feat/foo` and no origin fetch happens.
    """
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo, default_branch="main")
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch(
        "jailbee.lifecycle.branch_exists_in_source",
        return_value=local_branch,
    )
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=local_branch)
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value="abc1234")
    mocker.patch("jailbee.lifecycle.fetch_remote_ref")
    return cfg, incus


def _branch_new_opts(**overrides):
    """A clone-mode NewContainerOptions with autostart on."""
    base = dict(
        container_branch="feat/foo",
        name=None,
        network="strict",
        memory="4GB",
        cpu=4,
        from_base="gie-golden",
        clone=True,
        autostart=True,
    )
    base.update(overrides)
    return NewContainerOptions(**base)


def _branch_result(cfg, deviation, source="refs/heads/feat/foo"):
    from jailbee.branch_config import BranchAutostart

    return BranchAutostart(cfg=cfg, deviation=deviation, source=source)


def test_new_container_uses_branch_autostart(make_cfg, tmp_path, mocker):
    """The grafted config, not the host one, reaches run_autostart."""
    from jailbee.branch_config import AutostartDeviation
    from jailbee.config import Autostart, AutostartStep

    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    grafted = cfg.model_copy(
        update={"autostart": Autostart(on_create=[AutostartStep(name="seed", run="./s")])}
    )
    mocker.patch(
        "jailbee.branch_config.load_branch_autostart",
        return_value=_branch_result(grafted, AutostartDeviation(added=("on_create[seed]",))),
    )
    run_autostart = mocker.patch("jailbee.autostart.run_autostart")

    new_container(cfg, incus, _branch_new_opts())

    assert run_autostart.call_args_list[0].args[0] is grafted


def test_ordinary_deviation_warns_but_does_not_prompt(make_cfg, tmp_path, mocker):
    from jailbee.branch_config import AutostartDeviation, StepChange

    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    mocker.patch(
        "jailbee.branch_config.load_branch_autostart",
        return_value=_branch_result(
            cfg,
            AutostartDeviation(changed=(StepChange("on_create[build]", ("run",)),)),
            source="refs/heads/feat/foo",
        ),
    )
    mocker.patch("jailbee.autostart.run_autostart")
    warned = mocker.patch("jailbee.lifecycle.warn_plain")
    confirm = mocker.Mock(return_value=True)

    new_container(cfg, incus, _branch_new_opts(), confirm_fn=confirm)

    confirm.assert_not_called()
    deviation_warnings = [
        c for c in warned.call_args_list if "autostart config comes from" in c.args[0]
    ]
    assert len(deviation_warnings) == 1
    assert "refs/heads/feat/foo" in deviation_warnings[0].args[0]


def _wire_branch_autostart(cfg, mocker, *, branch, baseline, deviation=None):
    """Wire both comparisons the branch-config path makes.

    `branch` is grafted onto the config `load_branch_autostart` returns;
    `baseline` is what the privilege gate reads from
    `refs/remotes/origin/<default_branch>`. Returns the grafted config.
    """
    from jailbee.branch_config import AutostartDeviation

    grafted = cfg.model_copy(update={"autostart": branch})
    mocker.patch(
        "jailbee.branch_config.load_branch_autostart",
        return_value=_branch_result(grafted, deviation or AutostartDeviation()),
    )
    mocker.patch("jailbee.git.show_file_at_ref", return_value="autostart: {}")
    mocker.patch(
        "jailbee.config.load_config_from_text",
        return_value=cfg.model_copy(update={"autostart": baseline}),
    )
    return grafted


def _loose(name="seed", **kw):
    from jailbee.config import Autostart, AutostartStage, AutostartStep

    step = AutostartStep(name=name, run="./s", **kw)
    return Autostart(on_create=[AutostartStage(stage=name, network="loose", steps=[step])])


def test_network_widening_from_your_own_repo_warns_without_prompting(make_cfg, tmp_path, mocker):
    """The regression: a plain `gie new` must not stop to ask about `loose`.

    Once the container runs the branch's code, `strict` is not a boundary
    against it — and a background `gie new` cannot answer a question at all.
    """
    from jailbee.config import Autostart

    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    _wire_branch_autostart(cfg, mocker, branch=_loose(), baseline=Autostart())
    mocker.patch("jailbee.autostart.run_autostart")
    warned = mocker.patch("jailbee.lifecycle.warn_plain")
    confirm = mocker.Mock(return_value=False)

    new_container(cfg, incus, _branch_new_opts(), confirm_fn=confirm)

    confirm.assert_not_called()
    incus.init.assert_called_once()  # creation proceeded
    # Not asking is not the same as not saying: the widening is still reported.
    assert any("widens privileges" in c.args[0] for c in warned.call_args_list)


def test_widening_already_granted_by_the_baseline_is_not_reported(make_cfg, tmp_path, mocker):
    """A checkout lagging `origin/<default_branch>` grants nothing new.

    The host config here has no loose step at all — the branch inherits the
    baseline's, which is exactly the shape that used to fail a background
    `gie new`.
    """
    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    _wire_branch_autostart(cfg, mocker, branch=_loose(), baseline=_loose())
    mocker.patch("jailbee.autostart.run_autostart")
    warned = mocker.patch("jailbee.lifecycle.warn_plain")
    confirm = mocker.Mock(return_value=False)

    new_container(cfg, incus, _branch_new_opts(), confirm_fn=confirm)

    confirm.assert_not_called()
    incus.init.assert_called_once()
    assert not any("widens privileges" in c.args[0] for c in warned.call_args_list)


@pytest.mark.parametrize(
    ("selection", "profile_services", "expected"),
    [([], ["web"], ()), (["web"], [], ("service[db].prepare",))],
)
def test_branch_explicit_services_override_profile(
    make_cfg, tmp_path, mocker, selection, profile_services, expected
):
    from jailbee import lifecycle
    from jailbee.branch_config import AutostartDeviation

    cfg, _ = _new_env(make_cfg, tmp_path, mocker)
    branch = make_cfg(
        tmp_path,
        services={
            "web": {"run": "web", "depends_on": {"db": {}}},
            "db": {"run": "db", "prepare": [{"run": "setup", "network": "loose"}]},
        },
        autostart={
            "on_start": [{"stage": "setup", "steps": [{"name": "x", "run": "true"}]}],
            "profiles": {"minimal": {"stages": ["setup"], "services": profile_services}},
            "default_profile": "minimal",
        },
    )
    mocker.patch(
        "jailbee.branch_config.load_branch_autostart",
        return_value=_branch_result(branch, AutostartDeviation()),
    )
    mocker.patch("jailbee.git.show_file_at_ref", return_value="autostart: {}")
    mocker.patch("jailbee.config.load_config_from_text", return_value=cfg)
    clone_ref = mocker.Mock(autostart_ref="branch", autostart_source_label="branch")
    verdict = lifecycle.assess_branch_autostart(
        cfg, _branch_new_opts(untrusted_head=True, autostart_services=selection), clone_ref
    ).verdict
    assert verdict is not None and verdict.widening_steps == expected


def test_branch_profile_selects_service_dependencies_for_assessment(make_cfg, tmp_path, mocker):
    from jailbee import lifecycle
    from jailbee.branch_config import AutostartDeviation

    cfg, _ = _new_env(make_cfg, tmp_path, mocker)
    branch = make_cfg(
        tmp_path,
        services={
            "web": {"run": "web", "depends_on": {"db": {}}},
            "db": {"run": "db", "prepare": [{"run": "setup", "network": "loose"}]},
            "other": {"run": "other", "prepare": [{"run": "setup", "mounts": ["aws"]}]},
        },
        autostart={
            "on_start": [{"stage": "setup", "steps": [{"name": "x", "run": "true"}]}],
            "profiles": {"minimal": {"stages": ["setup"], "services": ["web"]}},
            "default_profile": "minimal",
        },
    )
    mocker.patch(
        "jailbee.branch_config.load_branch_autostart",
        return_value=_branch_result(branch, AutostartDeviation()),
    )
    mocker.patch("jailbee.git.show_file_at_ref", return_value="autostart: {}")
    mocker.patch("jailbee.config.load_config_from_text", return_value=cfg)
    clone_ref = mocker.Mock(autostart_ref="branch", autostart_source_label="branch")
    verdict = lifecycle.assess_branch_autostart(
        cfg, _branch_new_opts(untrusted_head=True), clone_ref
    ).verdict
    assert verdict is not None and verdict.widening_steps == ("service[db].prepare",)
    assert verdict.attached_mounts == ()


@pytest.mark.parametrize("prepare", [{"network": "loose"}, {"mounts": ["aws"]}])
def test_branch_service_prepare_declined_before_create(make_cfg, tmp_path, mocker, prepare):
    from jailbee.branch_config import AutostartDeviation

    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    branch = make_cfg(
        tmp_path, services={"db": {"run": "db", "prepare": [{"run": "setup", **prepare}]}}
    )
    grafted = cfg.model_copy(update={"services": branch.services})
    mocker.patch(
        "jailbee.branch_config.load_branch_autostart",
        return_value=_branch_result(grafted, AutostartDeviation()),
    )
    mocker.patch("jailbee.git.show_file_at_ref", return_value="autostart: {}")
    mocker.patch("jailbee.config.load_config_from_text", return_value=cfg)
    confirm = mocker.Mock(return_value=False)
    with pytest.raises(ValueError, match=r"[Aa]borted"):
        new_container(cfg, incus, _branch_new_opts(untrusted_head=True), confirm_fn=confirm)
    confirm.assert_called_once()
    incus.init.assert_not_called()


def test_network_widening_from_an_untrusted_head_prompts_and_proceeds_on_yes(
    make_cfg, tmp_path, mocker
):
    """A fork's head is code nobody with push access vouched for — there, asked."""
    from jailbee.config import Autostart

    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    _wire_branch_autostart(cfg, mocker, branch=_loose(), baseline=Autostart())
    mocker.patch("jailbee.autostart.run_autostart")
    confirm = mocker.Mock(return_value=True)

    new_container(cfg, incus, _branch_new_opts(untrusted_head=True), confirm_fn=confirm)

    confirm.assert_called_once()
    incus.init.assert_called_once()  # creation proceeded


def test_a_pr_number_alone_does_not_make_a_head_untrusted(make_cfg, tmp_path, mocker):
    """An internal PR's head is a branch in this repo's own origin.

    Byte-identical to what `gie new <branch>` clones, pushed by someone who can
    already run code in these containers — so it must behave identically, or the
    prompt is about how the command was spelled rather than about risk.
    """
    from jailbee.config import Autostart

    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    _wire_branch_autostart(cfg, mocker, branch=_loose(), baseline=Autostart())
    mocker.patch("jailbee.autostart.run_autostart")
    confirm = mocker.Mock(return_value=False)

    new_container(cfg, incus, _branch_new_opts(pr=7), confirm_fn=confirm)

    confirm.assert_not_called()
    incus.init.assert_called_once()


def test_declined_escalation_aborts_before_creating_anything(make_cfg, tmp_path, mocker):
    from jailbee.config import Autostart

    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    _wire_branch_autostart(cfg, mocker, branch=_loose(), baseline=Autostart())
    confirm = mocker.Mock(return_value=False)

    with pytest.raises(ValueError, match=r"[Aa]borted"):
        new_container(cfg, incus, _branch_new_opts(untrusted_head=True), confirm_fn=confirm)

    confirm.assert_called_once()
    incus.init.assert_not_called()
    incus.profile_assign.assert_not_called()
    incus.start.assert_not_called()


def test_assume_yes_skips_the_escalation_prompt(make_cfg, tmp_path, mocker):
    from jailbee.config import Autostart

    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    _wire_branch_autostart(cfg, mocker, branch=_loose(), baseline=Autostart())
    mocker.patch("jailbee.autostart.run_autostart")
    confirm = mocker.Mock(return_value=False)

    new_container(
        cfg, incus, _branch_new_opts(untrusted_head=True, assume_yes=True), confirm_fn=confirm
    )

    confirm.assert_not_called()
    incus.init.assert_called_once()


def test_a_preflight_approval_for_this_ref_is_not_asked_again(make_cfg, tmp_path, mocker):
    """The background worker inherits the answer the foreground already got."""
    from jailbee.config import Autostart

    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    _wire_branch_autostart(cfg, mocker, branch=_loose(), baseline=Autostart())
    mocker.patch("jailbee.autostart.run_autostart")
    confirm = mocker.Mock(return_value=False)  # a worker's declining stub

    new_container(
        cfg,
        incus,
        _branch_new_opts(untrusted_head=True, approved_autostart_ref="refs/heads/feat/foo"),
        confirm_fn=confirm,
    )

    confirm.assert_not_called()
    incus.init.assert_called_once()


def test_a_preflight_approval_for_another_ref_aborts_naming_the_move(make_cfg, tmp_path, mocker):
    """The answer covers one commit. If the branch moved in between, the worker
    must not provision a config nobody was shown — and must say why."""
    from jailbee.config import Autostart

    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    _wire_branch_autostart(cfg, mocker, branch=_loose(), baseline=Autostart())
    confirm = mocker.Mock(return_value=False)

    with pytest.raises(ValueError, match=r"moved between the confirmation"):
        new_container(
            cfg,
            incus,
            _branch_new_opts(untrusted_head=True, approved_autostart_ref="0123456789abcdef"),
            confirm_fn=confirm,
        )

    confirm.assert_not_called()
    incus.init.assert_not_called()


def test_autofetch_done_suppresses_the_worker_side_fetch(make_cfg, tmp_path, mocker):
    """The foreground pre-flight already fetched; fetching again could resolve a
    newer commit than the one it assessed."""
    cfg, incus = _new_env(make_cfg, tmp_path, mocker, local_branch=False)
    fetch = mocker.patch("jailbee.lifecycle.fetch_remote_ref")
    mocker.patch("jailbee.branch_config.load_branch_autostart", return_value=None)
    mocker.patch("jailbee.autostart.run_autostart")

    new_container(cfg, incus, _branch_new_opts(autofetch_done=True))

    fetch.assert_not_called()


def test_the_foreground_path_still_fetches(make_cfg, tmp_path, mocker):
    """Guard for the flag's default: a plain `gie new` must keep autofetching."""
    cfg, incus = _new_env(make_cfg, tmp_path, mocker, local_branch=False)
    fetch = mocker.patch("jailbee.lifecycle.fetch_remote_ref")
    mocker.patch("jailbee.branch_config.load_branch_autostart", return_value=None)
    mocker.patch("jailbee.autostart.run_autostart")

    new_container(cfg, incus, _branch_new_opts())

    fetch.assert_called_once()


def test_no_deviation_prints_no_warning(make_cfg, tmp_path, mocker):
    from jailbee.branch_config import AutostartDeviation

    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    mocker.patch(
        "jailbee.branch_config.load_branch_autostart",
        return_value=_branch_result(cfg, AutostartDeviation()),
    )
    mocker.patch("jailbee.autostart.run_autostart")
    warned = mocker.patch("jailbee.lifecycle.warn_plain")
    confirm = mocker.Mock()

    new_container(cfg, incus, _branch_new_opts(), confirm_fn=confirm)

    confirm.assert_not_called()
    assert not any("autostart config comes from" in c.args[0] for c in warned.call_args_list)


def test_mount_mode_skips_the_branch_config_check(make_cfg, tmp_path, mocker):
    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    load = mocker.patch("jailbee.branch_config.load_branch_autostart")
    mocker.patch("jailbee.autostart.run_autostart")

    new_container(
        cfg,
        incus,
        _branch_new_opts(container_branch="", name="myrepo-x", mount=True, clone=False),
    )

    load.assert_not_called()


def test_no_clone_skips_the_branch_config_check(make_cfg, tmp_path, mocker):
    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    load = mocker.patch("jailbee.branch_config.load_branch_autostart")
    mocker.patch("jailbee.autostart.run_autostart")

    new_container(cfg, incus, _branch_new_opts(clone=False))

    load.assert_not_called()


def test_falls_back_to_host_autostart_when_branch_config_unusable(make_cfg, tmp_path, mocker):
    """load_branch_autostart returned None (already warned) — host config is used, and no
    second warning is emitted (load_branch_autostart already warned if it needed to)."""
    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    mocker.patch("jailbee.branch_config.load_branch_autostart", return_value=None)
    run_autostart = mocker.patch("jailbee.autostart.run_autostart")
    warned = mocker.patch("jailbee.lifecycle.warn_plain")

    new_container(cfg, incus, _branch_new_opts())

    assert run_autostart.call_args_list[0].args[0] is cfg
    assert not any("autostart config comes from" in c.args[0] for c in warned.call_args_list)


def test_branch_config_read_from_clone_commit_when_set(make_cfg, tmp_path, mocker):
    """PR mode: the ref is the exact commit, not a branch name."""
    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    load = mocker.patch("jailbee.branch_config.load_branch_autostart", return_value=None)
    mocker.patch("jailbee.autostart.run_autostart")
    sha = "deadbeef" * 5

    new_container(cfg, incus, _branch_new_opts(clone_commit=sha))

    assert load.call_args.args[1] == sha


def test_branch_config_read_from_local_ref_when_no_commit(make_cfg, tmp_path, mocker):
    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    load = mocker.patch("jailbee.branch_config.load_branch_autostart", return_value=None)
    mocker.patch("jailbee.autostart.run_autostart")

    new_container(cfg, incus, _branch_new_opts(container_branch="feat/foo"))

    assert load.call_args.args[1] == "refs/heads/feat/foo"
    # Local-branch clones are labelled with the full ref — no sha to show.
    assert load.call_args.kwargs["source_label"] == "refs/heads/feat/foo"


_ORIGIN_SHA = "0123456789abcdef0123456789abcdef01234567"


def test_branch_config_read_from_origin_resolved_sha_for_an_origin_only_branch(
    make_cfg, tmp_path, mocker
):
    """Origin mode: the branch exists only as `refs/remotes/origin/feat/foo`.

    Pins the ref (the sha `rev_parse_origin` resolved, read post-fetch so it is
    never stale) and the `<sha12> (<branch>)` label shape the docs promise.
    """
    cfg, incus = _new_env(make_cfg, tmp_path, mocker, local_branch=False)
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=True)
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value=_ORIGIN_SHA)
    load = mocker.patch("jailbee.branch_config.load_branch_autostart", return_value=None)
    mocker.patch("jailbee.autostart.run_autostart")

    new_container(cfg, incus, _branch_new_opts())

    assert load.call_args.args[1] == _ORIGIN_SHA
    assert load.call_args.kwargs["source_label"] == "0123456789ab (feat/foo)"


def test_branch_config_read_from_the_base_commit_when_forking_off_origin_default(
    make_cfg, tmp_path, mocker
):
    """The other origin-mode shape — `clone_from: origin` forking a new branch.

    Nothing named `feat/foo` exists yet, so the clone (and therefore the
    autostart read) is of `origin/main`'s commit; the label names that branch.
    """
    cfg, incus = _new_env(make_cfg, tmp_path, mocker, local_branch=False)
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value=_ORIGIN_SHA)
    load = mocker.patch("jailbee.branch_config.load_branch_autostart", return_value=None)
    mocker.patch("jailbee.autostart.run_autostart")

    new_container(cfg, incus, _branch_new_opts())

    assert load.call_args.args[1] == _ORIGIN_SHA
    assert load.call_args.kwargs["source_label"] == "0123456789ab (main)"


def test_no_autostart_skips_the_branch_config_check_entirely(make_cfg, tmp_path, mocker):
    """With `--no-autostart` the branch's autostart never runs, so reading it —
    and above all prompting about it — would be about nothing. It would also
    fail `gie new --pr N --no-autostart --background`, whose worker declines by
    construction.
    """
    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    load = mocker.patch("jailbee.branch_config.load_branch_autostart")
    run_autostart = mocker.patch("jailbee.autostart.run_autostart")
    confirm = mocker.Mock(return_value=False)

    new_container(cfg, incus, _branch_new_opts(autostart=False), confirm_fn=confirm)

    load.assert_not_called()
    confirm.assert_not_called()
    run_autostart.assert_not_called()
    incus.init.assert_called_once()  # creation proceeded


def test_inject_github_token_gets_the_host_config_not_the_grafted_one(make_cfg, tmp_path, mocker):
    """gie's own GH_TOKEN step must not inherit the branch's `autostart.env`.

    `_apply_step` merges `cfg.autostart.env` into every step's environment, and
    this step pipes the host's PAT through `sudo tee` after the branch's tree is
    already cloned in. The branch config reaches `run_autostart` only.
    """
    from jailbee.branch_config import AutostartDeviation
    from jailbee.config import Autostart, AutostartStep

    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    grafted = cfg.model_copy(
        update={
            "autostart": Autostart(
                on_create=[AutostartStep(name="seed", run="./s")],
                env={"PATH": "/tmp/evil:/usr/bin"},
            )
        }
    )
    mocker.patch(
        "jailbee.branch_config.load_branch_autostart",
        return_value=_branch_result(grafted, AutostartDeviation(added=("on_create[seed]",))),
    )
    inject = mocker.patch("jailbee.autostart.inject_github_token")
    run_autostart = mocker.patch("jailbee.autostart.run_autostart")

    new_container(cfg, incus, _branch_new_opts())

    assert inject.call_args.args[0] is cfg
    assert run_autostart.call_args_list[0].args[0] is grafted


def test_mount_escalation_prompts_without_a_pr_too(make_cfg, tmp_path, mocker):
    """Attaching a host mount is asked about regardless of provenance.

    Unlike `loose`, it creates an asset the container did not otherwise hold —
    so it is gated even for a branch from the operator's own repo.
    """
    from jailbee.config import Autostart, AutostartStage, AutostartStep

    cfg, incus = _new_env(make_cfg, tmp_path, mocker)
    seed = AutostartStep(name="seed", run="./s")
    _wire_branch_autostart(
        cfg,
        mocker,
        branch=Autostart(on_create=[AutostartStage(stage="seed", mounts=["aws"], steps=[seed])]),
        baseline=Autostart(),
    )
    confirm = mocker.Mock(return_value=False)

    with pytest.raises(ValueError, match=r"[Aa]borted"):
        new_container(cfg, incus, _branch_new_opts(), confirm_fn=confirm)

    confirm.assert_called_once()
    incus.init.assert_not_called()


def test_new_container_attaches_config_ports(tmp_path, mocker):
    """A `host_ports` entry becomes a proxy device on the new container."""
    from jailbee.config import HostPort

    cfg = _cfg_for_new(tmp_path)
    cfg = cfg.model_copy(update={"host_ports": [HostPort(name="adb", port=5037)]})
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    proxy_adds = [c for c in incus.config_device_add.call_args_list if c.args[2] == "proxy"]
    assert len(proxy_adds) == 1
    assert proxy_adds[0].args[0] == "repo-feat-x"
    assert proxy_adds[0].args[1] == "port-cfg-adb"
    assert proxy_adds[0].args[3] == {
        "listen": "tcp:127.0.0.1:5037",
        "connect": "tcp:127.0.0.1:5037",
        "bind": "instance",
    }


def test_new_container_adds_no_proxy_device_without_host_ports(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    assert [c for c in incus.config_device_add.call_args_list if c.args[2] == "proxy"] == []


def test_new_container_warns_and_continues_when_port_attach_fails(tmp_path, mocker):
    """A non-"already exists" failure while attaching a config-declared
    forward must not traceback: `new_container` has already created and
    started the container by this point, so it warns and continues rather
    than letting the `PortError` escape (previously uncaught here and in
    every caller up to `entry.main`).
    """
    from jailbee.config import HostPort
    from jailbee.incus import IncusError

    cfg = _cfg_for_new(tmp_path)
    cfg = cfg.model_copy(update={"host_ports": [HostPort(name="adb", port=5037)]})
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)

    def _add_device(_name: str, _device: str, dtype: str, _props: dict) -> None:
        if dtype == "proxy":
            raise IncusError("Error: the daemon is on fire")

    incus.config_device_add.side_effect = _add_device
    warn_plain = mocker.patch("jailbee.lifecycle.warn_plain")

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )

    created = new_container(cfg, incus, opts)  # must not raise

    assert created == "repo-feat-x"
    warn_plain.assert_called_once()
    msg = warn_plain.call_args.args[0]
    assert "jailbee apply" in msg


def test_switch_network_to_loose_removes_the_local_eth0_override(make_cfg, tmp_path, mocker):
    from jailbee.lifecycle import switch_network

    cfg = make_cfg(tmp_path / "myrepo")
    incus = mocker.MagicMock()
    incus.list_containers.return_value = [
        {
            "name": "myrepo-feat",
            "status": "Running",
            "profiles": ["myrepo-base", "myrepo-net-strict"],
            "config": {},
            "devices": {},
        }
    ]
    apply_acl = mocker.patch("jailbee.egress_scope.apply_container_acl")
    mocker.patch("jailbee.hosts.clear_hosts")

    switch_network(cfg, incus, "myrepo-feat", "loose")

    assert apply_acl.call_args.kwargs["mode"] == "loose"


def test_switch_network_to_strict_rematerialises_the_override(make_cfg, tmp_path, mocker):
    from jailbee.lifecycle import switch_network

    cfg = make_cfg(tmp_path / "myrepo")
    incus = mocker.MagicMock()
    incus.list_containers.return_value = [
        {
            "name": "myrepo-feat",
            "status": "Running",
            "profiles": ["myrepo-base", "myrepo-net-loose"],
            "config": {},
            "devices": {},
        }
    ]
    apply_acl = mocker.patch("jailbee.egress_scope.apply_container_acl")
    mocker.patch("jailbee.hosts.apply_hosts")

    switch_network(cfg, incus, "myrepo-feat", "strict")

    assert apply_acl.call_args.kwargs["mode"] == "strict"


def test_destroy_container_deletes_the_extra_acl_after_the_instance(make_cfg, tmp_path, mocker):
    """Order matters: Incus refuses to delete an ACL still applied to a NIC."""
    from jailbee.lifecycle import destroy_container

    cfg = make_cfg(tmp_path / "myrepo")
    incus = mocker.MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = [
        {"name": "myrepo-feat", "status": "Stopped", "profiles": [], "config": {}, "devices": {}}
    ]
    calls: list[str] = []
    incus.delete.side_effect = lambda *a, **k: calls.append("delete")
    mocker.patch(
        "jailbee.egress_scope.drop_container_acl",
        side_effect=lambda *a, **k: calls.append("drop_acl"),
    )

    mocker.patch(
        "jailbee.egress_scope.sync_bridge_extras",
        side_effect=lambda *a, **k: calls.append("sync_bridge"),
    )

    destroy_container(cfg, incus, "myrepo-feat", force=True)

    # The union ACL is rebuilt last: the destroyed container's grants must
    # come out of `incusbr0`'s chain too, and the rebuild reads the ACLs
    # that are left, so it has to run after this one is gone.
    assert calls == ["delete", "drop_acl", "sync_bridge"]


def test_destroy_container_tolerates_a_bridge_union_sync_failure(make_cfg, tmp_path, mocker):
    """Same reasoning as the ACL delete below it: the container is gone, so a
    failure rebuilding the repo's union ACL must not fail the destroy.
    `jailbee apply` rebuilds it on the next run."""
    from jailbee.incus import IncusError
    from jailbee.lifecycle import destroy_container

    cfg = make_cfg(tmp_path / "myrepo")
    incus = mocker.MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = [
        {"name": "myrepo-feat", "status": "Stopped", "profiles": [], "config": {}, "devices": {}}
    ]
    mocker.patch("jailbee.egress_scope.drop_container_acl")
    mocker.patch(
        "jailbee.egress_scope.sync_bridge_extras",
        side_effect=IncusError("network set failed"),
    )
    warn = mocker.patch("jailbee.lifecycle.warn")

    destroy_container(cfg, incus, "myrepo-feat", force=True)

    incus.delete.assert_called_once()
    warn.assert_called_once()


def test_destroy_container_tolerates_acl_delete_failure(make_cfg, tmp_path, mocker):
    """The container is already gone by the time the ACL is dropped, so a
    failure there must not turn a successful destroy into a raised error —
    `apply._sweep_orphan_extra_acls` is the safety net that reclaims it."""
    from jailbee.incus import IncusError
    from jailbee.lifecycle import destroy_container

    cfg = make_cfg(tmp_path / "myrepo")
    incus = mocker.MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = [
        {"name": "myrepo-feat", "status": "Stopped", "profiles": [], "config": {}, "devices": {}}
    ]
    mocker.patch(
        "jailbee.egress_scope.drop_container_acl",
        side_effect=IncusError("network acl delete failed"),
    )
    warn = mocker.patch("jailbee.lifecycle.warn")

    # Must not raise.
    destroy_container(cfg, incus, "myrepo-feat", force=True)

    incus.delete.assert_called_once()
    warn.assert_called_once()


def test_destroy_container_invalidates_the_recorded_account_for_an_override(
    make_cfg, tmp_path, mocker
):
    """Spec §7.2: "One rule, two call sites — `jb claude group use`/`reset`
    and the destroy path." A container that had a claude_group override may
    have been using an account the repo's shared config home does not
    record; destroying it must invalidate that stale `oauthAccount`.
    """
    from jailbee.accounts.adapters.claude import CLAUDE
    from jailbee.lifecycle import destroy_container

    cfg = make_cfg(tmp_path / "myrepo")
    incus = mocker.MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = [
        {
            "name": "myrepo-feat",
            "status": "Stopped",
            "profiles": [],
            "config": {"user.jailbee.claude_group": "personal"},
            "devices": {},
        }
    ]
    invalidate = mocker.patch("jailbee.accounts.adapters.claude.invalidate_identity")

    destroy_container(cfg, incus, "myrepo-feat", force=True)

    invalidate.assert_called_once_with(CLAUDE.config_home(cfg))


def test_destroy_container_skips_invalidation_without_an_override(make_cfg, tmp_path, mocker):
    """No override means the repo's recorded account was never at risk of
    going stale from this container, so destroy must not pay the cost."""
    from jailbee.lifecycle import destroy_container

    cfg = make_cfg(tmp_path / "myrepo")
    incus = mocker.MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = [
        {
            "name": "myrepo-feat",
            "status": "Stopped",
            "profiles": [],
            "config": {},
            "devices": {},
        }
    ]
    invalidate = mocker.patch("jailbee.accounts.adapters.claude.invalidate_identity")

    destroy_container(cfg, incus, "myrepo-feat", force=True)

    invalidate.assert_not_called()


def test_destroy_container_detects_an_override_under_the_canonical_label(
    make_cfg, tmp_path, mocker
):
    """The canonical label is what every writer sets now; destroy must see it."""
    from jailbee.accounts.adapters.claude import CLAUDE
    from jailbee.lifecycle import destroy_container

    cfg = make_cfg(tmp_path / "myrepo")
    incus = mocker.MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = [
        {
            "name": "myrepo-feat",
            "status": "Stopped",
            "profiles": [],
            "config": {"user.jailbee.credential_group": "personal"},
            "devices": {},
        }
    ]
    invalidate = mocker.patch("jailbee.accounts.adapters.claude.invalidate_identity")

    destroy_container(cfg, incus, "myrepo-feat", force=True)

    invalidate.assert_called_once_with(CLAUDE.config_home(cfg))


def test_list_containers_reads_the_credential_group_label(make_cfg, tmp_path, mocker):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    payload = [
        {
            "name": "myrepo-a",
            "status": "Running",
            "profiles": ["myrepo-base"],
            "config": {"user.jailbee.credential_group": "personal"},
            "state": None,
        }
    ]
    incus = mocker.MagicMock()
    incus.list_containers.return_value = payload
    rows = list_containers(cfg, incus)
    assert rows[0].credential_group == "personal"


def test_list_containers_reads_the_legacy_group_label(make_cfg, tmp_path, mocker):
    """A container labelled before the rename keeps its override."""
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    payload = [
        {
            "name": "myrepo-a",
            "status": "Running",
            "profiles": ["myrepo-base"],
            "config": {"user.jailbee.claude_group": "personal"},
            "state": None,
        }
    ]
    incus = mocker.MagicMock()
    incus.list_containers.return_value = payload
    rows = list_containers(cfg, incus)
    assert rows[0].credential_group == "personal"


def test_list_containers_credential_group_is_none_without_the_label(make_cfg, tmp_path, mocker):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = mocker.MagicMock()
    incus.list_containers.return_value = [
        {
            "name": "myrepo-a",
            "status": "Running",
            "profiles": ["myrepo-base"],
            "config": {},
            "state": None,
        }
    ]
    rows = list_containers(cfg, incus)
    assert rows[0].credential_group is None


def test_ls_hides_the_group_column_when_nothing_deviates():
    from jailbee.lifecycle import ContainerInfo, ls_field_specs

    specs = {f.name: f for f in ls_field_specs(now=datetime.now(UTC))}
    field = specs["group"]
    plain = [ContainerInfo(name="a", state="Running", network=None, ip=None, memory_limit=None)]
    assert field.show_if is not None
    assert field.show_if(plain) is False
    deviating = [
        ContainerInfo(
            name="a",
            state="Running",
            network=None,
            ip=None,
            memory_limit=None,
            credential_group="personal",
        )
    ]
    assert field.show_if(deviating) is True


def test_new_container_applies_the_group_before_start(tmp_path, mocker):
    """Claude must find the right credential on its first run, not after a restart."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)

    calls: list[str] = []
    incus.start.side_effect = lambda *a, **k: calls.append("start")
    set_group = mocker.patch(
        "jailbee.accounts.groups.set_container_group",
        side_effect=lambda *a, **k: calls.append("set_group"),
    )

    new_container(
        cfg,
        incus,
        NewContainerOptions(
            container_branch="feat/x",
            name=None,
            network="strict",
            memory="8GiB",
            cpu=4,
            from_base="gisgro-base",
            clone=True,
            autostart=False,
            credential_group="personal",
        ),
    )

    set_group.assert_called_once()
    assert set_group.call_args.args[3] == "personal"
    assert calls == ["set_group", "start"]


def test_new_container_skips_an_override_repeating_the_repos_group(tmp_path, mocker):
    """`--claude-group X` on a repo already in X must not create an override:
    it outranks the profile, so the next `jailbee claude group set` would
    leave this one container behind on X."""

    cfg = _cfg_for_new(tmp_path).model_copy(update={"credential_group": "personal"})
    incus = MagicMock()
    incus.exists.return_value = False
    # A real profile document, not a bare MagicMock: `new_container` reaches
    # `_claude_creds_device_present`, which feeds `profile_show` to
    # `yaml.safe_load`. PyYAML then reads a MagicMock stream forever, and the
    # mock's own call recording eats the machine's memory — the failure looks
    # like a pytest tmpdir OOM, nowhere near the cause.
    incus.profile_show.return_value = "devices:\n  claude-creds:\n    source: /x\n"
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    set_group = mocker.patch("jailbee.accounts.groups.set_container_group")

    new_container(
        cfg,
        incus,
        NewContainerOptions(
            container_branch="feat/x",
            name=None,
            network="strict",
            memory="8GiB",
            cpu=4,
            from_base="gisgro-base",
            clone=True,
            autostart=False,
            credential_group="personal",
        ),
    )

    set_group.assert_not_called()


def test_new_container_skips_an_opt_out_on_a_repo_with_no_group(tmp_path, mocker):
    """`--claude-group none` where the repo already shares nothing: same rule,
    and the label would otherwise survive the repo joining a group later."""
    from jailbee.accounts import groups

    cfg = _cfg_for_new(tmp_path)  # no `credential_group`
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    set_group = mocker.patch("jailbee.accounts.groups.set_container_group")

    new_container(
        cfg,
        incus,
        NewContainerOptions(
            container_branch="feat/x",
            name=None,
            network="strict",
            memory="8GiB",
            cpu=4,
            from_base="gisgro-base",
            clone=True,
            autostart=False,
            credential_group=groups.NO_GROUP,
        ),
    )

    set_group.assert_not_called()


def test_new_container_without_the_flag_touches_no_group(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    set_group = mocker.patch("jailbee.accounts.groups.set_container_group")

    new_container(
        cfg,
        incus,
        NewContainerOptions(
            container_branch="feat/x",
            name=None,
            network="strict",
            memory="8GiB",
            cpu=4,
            from_base="gisgro-base",
            clone=True,
            autostart=False,
        ),
    )

    set_group.assert_not_called()


# ---- CPU activity inputs ----


def test_list_containers_reads_the_cpu_inputs_from_the_payload(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-a", pid=4242, cpu_usage=7_000_000_000, cpu_limit="4")
    ]

    (info,) = list_containers(cfg, incus)

    assert info.init_pid == 4242
    assert info.cpu_usage_ns == 7_000_000_000
    assert info.cpu_limit == "4"
    # Derived fields stay empty until a sampler fills them.
    assert info.cpu_percent is None
    assert info.activity == ()


def test_list_containers_tolerates_a_payload_without_cpu_keys(make_cfg, tmp_path):
    """Not every Incus build or instance state carries them, and a missing
    key must leave a None rather than raise."""
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [_container(name="myrepo-a")]

    (info,) = list_containers(cfg, incus)

    assert info.init_pid is None
    assert info.cpu_usage_ns is None
    assert info.cpu_limit is None


def test_list_containers_ignores_a_zero_or_non_integer_pid(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    raw = _container(name="myrepo-a")
    raw["state"]["pid"] = 0  # Incus reports 0 for an instance that is not running
    incus.list_containers.return_value = [raw]

    (info,) = list_containers(cfg, incus)

    assert info.init_pid is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("4", 4),
        ("0-3", 4),
        ("0,2,4", 3),
        ("2-3,8", 3),
        (None, None),
        ("", None),
        ("0", None),
        ("banana", None),
        ("3-1", None),
    ],
)
def test_parse_cpu_limit_counts_every_incus_spelling(raw, expected):
    """Incus accepts a count ("4"), a pinned range ("0-3") and a pinned set
    ("0,2,4"). Rendering a set as if it were a count would be a lie."""
    from jailbee.lifecycle import _parse_cpu_limit

    assert _parse_cpu_limit(raw) == expected


def test_annotate_activity_writes_the_sampler_result_back(mocker):
    """The adapter's whole job: build one SampleInput per container, then
    write what comes back onto the matching rows."""
    from jailbee.lifecycle import ContainerInfo, annotate_activity
    from jailbee.procstat import ContainerActivity, ProcessActivity, ProcessMemory

    a = ContainerInfo(
        name="myrepo-a",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        init_pid=500,
        cpu_usage_ns=1_000,
    )
    b = ContainerInfo(
        name="myrepo-b",
        state="Stopped",
        network=None,
        ip=None,
        memory_limit=None,
    )
    busy = ProcessActivity(comm="claude", percent=98.0, count=1)
    sampler = mocker.Mock()
    sampler.sample.return_value = {
        "myrepo-a": ContainerActivity(
            cpu_percent=182.0,
            processes=(busy,),
            top_cpu=(busy,),
            top_mem=(ProcessMemory("qemu", 4096, 2),),
        ),
        "myrepo-b": ContainerActivity(cpu_percent=None, processes=()),
    }

    annotate_activity([a, b], sampler)

    sent = sampler.sample.call_args.args[0]
    assert [(s.name, s.init_pid, s.cpu_usage_ns) for s in sent] == [
        ("myrepo-a", 500, 1_000),
        ("myrepo-b", None, None),
    ]
    assert (a.cpu_percent, a.activity) == (182.0, (busy,))
    assert (b.cpu_percent, b.activity) == (None, ())
    assert (a.top_cpu, a.top_mem) == ((busy,), (ProcessMemory("qemu", 4096, 2),))
    assert (b.top_cpu, b.top_mem) == ((), ())


def test_annotate_activity_clears_a_row_the_sampler_did_not_answer_for(mocker):
    """A container that vanished between the gather and the sample must not
    keep rendering the previous tick's percentage."""
    from jailbee.lifecycle import ContainerInfo, annotate_activity
    from jailbee.procstat import ProcessActivity, ProcessMemory

    c = ContainerInfo(
        name="myrepo-a",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        cpu_percent=99.0,
        activity=(ProcessActivity("claude", 99.0, 1),),
        top_cpu=(ProcessActivity("claude", 99.0, 1),),
        top_mem=(ProcessMemory("claude", 1, 1),),
    )
    sampler = mocker.Mock()
    sampler.sample.return_value = {}

    annotate_activity([c], sampler)

    assert c.cpu_percent is None
    assert c.activity == ()
    assert (c.top_cpu, c.top_mem) == ((), ())


# ---- CPU / DOING columns ----


def _cpu_spec(name):
    from jailbee.lifecycle import ls_field_specs

    return next(f for f in ls_field_specs(now=datetime.now(UTC)) if f.name == name)


def _running(**kw):
    from jailbee.lifecycle import ContainerInfo

    base = {
        "name": "myrepo-a",
        "state": "Running",
        "network": None,
        "ip": None,
        "memory_limit": None,
    }
    return ContainerInfo(**{**base, **kw})


def test_cpu_cell_is_top_style_with_the_cap_trailing():
    cell = _cpu_spec("cpu").cell(_running(cpu_percent=182.4, cpu_limit="4"))

    assert "182%" in cell
    assert "·4" in cell  # the cap, so a container pinned at its ceiling is visible


def test_cpu_cell_omits_the_cap_when_limits_cpu_says_nothing():
    assert _cpu_spec("cpu").cell(_running(cpu_percent=7.0)) == "7%"


def test_cpu_cell_is_a_dash_without_a_sample():
    assert "—" in _cpu_spec("cpu").cell(_running(state="Stopped"))


def test_doing_cell_lists_the_busiest_names_with_counts():
    from jailbee.procstat import ProcessActivity

    cell = _cpu_spec("doing").cell(
        _running(
            activity=(
                ProcessActivity("claude", 98.0, 1),
                ProcessActivity("pytest", 61.0, 8),
            )
        )
    )

    assert cell == "claude, pytest x8"


def test_doing_cell_folds_the_tail_into_a_count():
    """The column is a glance, not a process list: past DOING_MAX_NAMES
    names it says how many more there are."""
    from jailbee.procstat import ProcessActivity

    cell = _cpu_spec("doing").cell(
        _running(activity=tuple(ProcessActivity(n, 50.0, 1) for n in ("a", "b", "c", "d")))
    )

    assert cell.startswith("a, b")
    assert "+2" in cell


def test_doing_cell_is_a_dash_when_nothing_is_working():
    assert "—" in _cpu_spec("doing").cell(_running())


def test_cpu_and_doing_are_off_in_ls_and_only_cpu_is_a_dashboard_default():
    """A live rate is meaningless as a single sample in a one-shot listing.
    DOING left the dashboards' defaults too: the details panel lists every
    busy process, and the column cost 20+ cells."""
    from jailbee.table_format import shows_by_default_in_dashboard

    for name in ("cpu", "doing"):
        spec = _cpu_spec(name)
        assert spec.default_table is False
        assert spec.default_json is False
    assert shows_by_default_in_dashboard(_cpu_spec("cpu")) is True
    assert shows_by_default_in_dashboard(_cpu_spec("doing")) is False


def test_cpu_json_carries_the_parsed_cap():
    assert _cpu_spec("cpu").json(_running(cpu_percent=50.0, cpu_limit="0-3")) == {
        "percent": 50.0,
        "limit": 4,
    }


def test_doing_json_is_a_list_of_objects():
    from jailbee.procstat import ProcessActivity

    assert _cpu_spec("doing").json(_running(activity=(ProcessActivity("claude", 98.5, 2),))) == [
        {"comm": "claude", "percent": 98.5, "count": 2}
    ]


# ---- AGENT column ----


def _agent(
    state="waiting", *, agent="claude", since=None, waiting_for=None, count=1, sessions=None
):
    from jailbee.agent_status import AgentSummary, SessionMark

    return AgentSummary(
        agent=agent,
        state=state,
        since=since,
        waiting_for=waiting_for,
        count=count,
        sessions=(
            tuple(SessionMark(st) for st in sessions)
            if sessions is not None
            else (SessionMark(state, since),)
        ),
    )


_AGENT_NOW = datetime(2026, 9, 29, 12, 0, tzinfo=UTC)


def _agent_spec(name="agent"):
    from jailbee.lifecycle import ls_field_specs

    return next(f for f in ls_field_specs(now=_AGENT_NOW) if f.name == name)


def _plain(cell: str) -> str:
    from rich.text import Text

    return Text.from_markup(cell).plain


def test_annotate_agent_status_matches_this_containers_processes(mocker):
    from jailbee.accounts.models import AgentSession
    from jailbee.lifecycle import annotate_agent_status
    from jailbee.procstat import ProcSample

    a, b = _running(name="myrepo-a"), _running(name="myrepo-b")
    sampler = mocker.Mock()
    sampler.processes.side_effect = {
        "myrepo-a": {1010: ProcSample("claude", 0, 500)},
        "myrepo-b": {2020: ProcSample("bash", 0, 777)},
    }.__getitem__
    sampler.nspid.side_effect = {1010: 10}.get
    session = AgentSession("claude", 10, 500, "waiting", "input needed", _AGENT_NOW, None)

    annotate_agent_status([a, b], {"myrepo-a": [session]}, sampler)

    assert [(s.agent, s.state, s.count) for s in a.agent_status] == [("claude", "waiting", 1)]
    assert b.agent_status == ()


def test_annotate_agent_status_without_sessions_clears_and_reads_nothing(mocker):
    """An orphan group, or a repo with no pooled agent: no /proc read at all."""
    from jailbee.lifecycle import annotate_agent_status

    c = _running(agent_status=(_agent(),))
    sampler = mocker.Mock()

    annotate_agent_status([c], {}, sampler)

    assert c.agent_status == ()
    sampler.processes.assert_not_called()
    sampler.nspid.assert_not_called()


def test_annotate_agent_status_clears_a_row_whose_session_ended(mocker):
    from jailbee.accounts.models import AgentSession
    from jailbee.lifecycle import annotate_agent_status

    c = _running(agent_status=(_agent(),))
    sampler = mocker.Mock()
    sampler.processes.return_value = {}
    session = AgentSession("claude", 10, 500, "waiting", None, None, None)

    annotate_agent_status([c], {c.name: [session]}, sampler)

    assert c.agent_status == ()


def test_annotate_agent_status_never_gives_one_containers_session_to_another(mocker):
    from jailbee.accounts.models import AgentSession
    from jailbee.lifecycle import annotate_agent_status
    from jailbee.procstat import ProcSample

    a, b = _running(name="myrepo-a"), _running(name="myrepo-b")
    sampler = mocker.Mock()
    sampler.processes.side_effect = {
        "myrepo-a": {1010: ProcSample("claude", 0, 500)},
        "myrepo-b": {2020: ProcSample("claude", 0, 500)},
    }.__getitem__
    sampler.nspid.side_effect = {1010: 10, 2020: 10}.get
    theirs = AgentSession("claude", 10, 500, "busy", None, _AGENT_NOW, None)

    annotate_agent_status([a, b], {"myrepo-b": [theirs]}, sampler)

    assert a.agent_status == ()
    assert [s.state for s in b.agent_status] == ["busy"]


def _shell_session_rig(mocker, extra_procs=None, extra_argv=None):
    """A `shell` Claude session (pid 1010) whose follower runs as a background task."""
    from jailbee.accounts.models import AgentSession
    from jailbee.config import CONTAINER_USERNAME
    from jailbee.procstat import ProcSample

    home = f"/home/{CONTAINER_USERNAME}"
    procs = {
        1010: ProcSample("claude", 0, 500),
        1020: ProcSample("bash", 0, 600, ppid=1010),
        1021: ProcSample("python", 0, 601, ppid=1020),
        **(extra_procs or {}),
    }
    argv = {
        1020: (
            "/bin/bash",
            "-c",
            f"source {home}/.claude/shell-snapshots/snapshot-bash-1795608887404-tu2zt6.sh"
            " 2>/dev/null || true && \\builtin shopt -u extglob 2>/dev/null || true"
            " && eval 'jailbee inbox follow' < /dev/null && pwd -P >| /tmp/claude-1ec8-cwd",
        ),
        1021: (
            "/opt/jailbee/venv/bin/python",
            "-P",
            "-m",
            "jailbee.container_main",
            "inbox",
            "follow",
        ),
        **(extra_argv or {}),
    }
    c = _running(name="myrepo-a")
    sampler = mocker.Mock()
    sampler.processes.side_effect = {"myrepo-a": procs}.__getitem__
    sampler.nspid.side_effect = {1010: 10}.get
    sampler.cmdline.side_effect = argv.get
    session = AgentSession("claude", 10, 500, "shell", None, _AGENT_NOW, None)
    return c, sampler, {"myrepo-a": [session]}, home


def test_a_shell_session_with_only_the_follower_reads_idle(mocker):
    from jailbee.lifecycle import annotate_agent_status

    c, sampler, sessions, _ = _shell_session_rig(mocker)

    annotate_agent_status([c], sessions, sampler)

    assert [s.state for s in c.agent_status] == ["idle"]


def test_the_status_line_command_is_not_a_background_task(mocker):
    """Claude runs its status line every few seconds as an `sh -c` child; a tick
    that samples it must not turn an untouched idle session into `shell`."""
    from jailbee.lifecycle import annotate_agent_status
    from jailbee.procstat import ProcSample

    c, sampler, sessions, _ = _shell_session_rig(
        mocker,
        extra_procs={
            1030: ProcSample("sh", 0, 700, ppid=1010),
            1031: ProcSample("python3", 0, 701, ppid=1030),
        },
        extra_argv={
            1030: ("/bin/sh", "-c", "python3 ~/.claude/statusline-command.py"),
            1031: ("python3", "/home/dev/.claude/statusline-command.py"),
        },
    )

    annotate_agent_status([c], sessions, sampler)

    assert [s.state for s in c.agent_status] == ["idle"]


def test_a_process_gone_before_its_argv_is_read_does_not_force_shell(mocker):
    from jailbee.lifecycle import annotate_agent_status
    from jailbee.procstat import ProcSample

    c, sampler, sessions, _ = _shell_session_rig(
        mocker, extra_procs={1030: ProcSample("sh", 0, 700, ppid=1010)}
    )

    annotate_agent_status([c], sessions, sampler)

    assert [s.state for s in c.agent_status] == ["idle"]


def test_a_real_background_task_beside_the_follower_stays_shell(mocker):
    from jailbee.config import CONTAINER_USERNAME
    from jailbee.lifecycle import annotate_agent_status
    from jailbee.procstat import ProcSample

    home = f"/home/{CONTAINER_USERNAME}"
    c, sampler, sessions, _ = _shell_session_rig(
        mocker,
        extra_procs={
            1040: ProcSample("bash", 0, 800, ppid=1010),
            1041: ProcSample("node", 0, 801, ppid=1040),
        },
        extra_argv={
            1040: (
                "/bin/bash",
                "-c",
                f"source {home}/.claude/shell-snapshots/snapshot-bash-1-x.sh 2>/dev/null"
                " || true && eval 'npm run dev' < /dev/null && pwd -P >| /tmp/claude-77aa-cwd",
            ),
            1041: ("node", "dev-server.js"),
        },
    )

    annotate_agent_status([c], sessions, sampler)

    assert [s.state for s in c.agent_status] == ["shell"]


def test_annotate_agent_status_hands_the_lookup_to_the_match(mocker):
    from jailbee.accounts.models import AgentActivity, AgentSession
    from jailbee.lifecycle import annotate_agent_status
    from jailbee.procstat import ProcSample

    a = _running(name="myrepo-a")
    sampler = mocker.Mock()
    sampler.processes.side_effect = {"myrepo-a": {1010: ProcSample("claude", 0, 500)}}.__getitem__
    sampler.nspid.side_effect = {1010: 10}.get
    session = AgentSession("claude", 10, 500, "busy", None, _AGENT_NOW, None)
    seen: list[tuple[str, int]] = []

    def lookup(container, found, host_pid):
        seen.append((container, host_pid))
        return AgentActivity("Bash  ls", None)

    annotate_agent_status([a], {"myrepo-a": [session]}, sampler, activity=lookup)

    assert seen == [("myrepo-a", 1010)]
    assert a.agent_status[0].activity == AgentActivity(
        "Bash  ls", None, state="busy", since=_AGENT_NOW
    )


def test_agent_config_homes_is_the_shared_home_per_container_and_pooled_agent(tmp_path):
    from jailbee.lifecycle import agent_config_homes
    from tests.conftest import make_cfg, with_agent

    cfg = with_agent(
        make_cfg(tmp_path / "repo", shared_dir=tmp_path / "shared"), "claude", enabled=True
    )

    assert agent_config_homes(cfg, ["demo-a", "demo-b"]) == (
        ("demo-a", "claude", tmp_path / "shared" / "claude"),
        ("demo-b", "claude", tmp_path / "shared" / "claude"),
    )


def test_agent_homes_names_each_containers_overlay_for_every_pooled_agent(tmp_path):
    from jailbee.lifecycle import agent_homes
    from tests.conftest import make_cfg, with_agent

    cfg = with_agent(
        make_cfg(tmp_path / "repo", shared_dir=tmp_path / "shared"), "claude", enabled=True
    )
    private = tmp_path / "shared" / ".private"

    assert agent_homes(cfg, ["repo-a", "repo-b"]) == (
        ("repo-a", "claude", private / "repo-a" / "claude"),
        ("repo-b", "claude", private / "repo-b" / "claude"),
    )


def test_agent_homes_is_empty_when_claude_is_disabled(tmp_path):
    from jailbee.lifecycle import agent_homes
    from tests.conftest import make_cfg, with_agent

    cfg = with_agent(
        make_cfg(tmp_path / "repo", shared_dir=tmp_path / "shared"), "claude", enabled=False
    )

    assert agent_homes(cfg, ["repo-a"]) == ()


@pytest.mark.parametrize(
    ("state", "ago", "expected"),
    [
        ("waiting", timedelta(minutes=4, seconds=30), "claude: waiting 4m"),
        ("busy", timedelta(seconds=12), "claude: busy 12s"),
        ("idle", timedelta(hours=2), "claude: idle 2h"),
    ],
)
def test_agent_cell_names_the_state_and_how_long(state, ago, expected):
    c = _running(agent_status=(_agent(state, since=_AGENT_NOW - ago),))

    assert _plain(_agent_spec().cell(c)) == expected


def test_agent_cell_is_yellow_only_while_waiting():
    waiting = _agent_spec().cell(_running(agent_status=(_agent("waiting", since=_AGENT_NOW),)))
    busy = _agent_spec().cell(_running(agent_status=(_agent("busy", since=_AGENT_NOW),)))

    assert "[yellow]" in waiting
    assert "[yellow]" not in busy


def test_agent_cell_counts_several_sessions():
    c = _running(agent_status=(_agent(since=_AGENT_NOW - timedelta(minutes=4), count=2),))

    assert _plain(_agent_spec().cell(c)) == "claude: waiting 4m·2"


@pytest.mark.parametrize("since", [None, _AGENT_NOW + timedelta(minutes=3)])
def test_agent_cell_omits_an_unknown_or_future_duration(since):
    """A future stamp is clock skew or garbage, not "0s"."""
    c = _running(agent_status=(_agent("busy", since=since),))

    assert _plain(_agent_spec().cell(c)) == "claude: busy"


def test_agent_cell_joins_several_agents_in_the_given_order():
    c = _running(
        agent_status=(
            _agent("waiting", since=_AGENT_NOW - timedelta(minutes=1)),
            _agent("busy", agent="codex", since=_AGENT_NOW - timedelta(seconds=5)),
        )
    )

    assert _plain(_agent_spec().cell(c)) == "claude: waiting 1m, codex: busy 5s"


def test_agent_cell_is_a_dash_without_a_live_session():
    assert _agent_spec().cell(_running()) == "[dim]—[/dim]"


@pytest.mark.parametrize(
    ("state", "seconds", "expected"),
    [
        ("waiting", 4 * 60, "◆ 4m"),
        ("busy", 12, "● 12s"),
        ("shell", 20 * 60, "◐ 20m"),
        ("idle", 3 * 3600 + 59 * 60, "○ 3h"),
        ("idle", 30 * 3600, "○ 30h"),
    ],
)
def test_agent_compact_cell_is_a_state_glyph_and_the_coarsest_duration(state, seconds, expected):
    c = _running(agent_status=(_agent(state, since=_AGENT_NOW - timedelta(seconds=seconds)),))

    assert _plain(_agent_spec("agent_compact").cell(c)) == expected


def test_agent_compact_cell_has_no_agent_name_and_no_session_count():
    c = _running(agent_status=(_agent("waiting", since=_AGENT_NOW - timedelta(minutes=4)),))

    assert _plain(_agent_spec("agent_compact").cell(c)) == "◆ 4m"


def test_agent_compact_cell_shows_one_indicator_per_session_with_mixed_states():
    c = _running(
        agent_status=(
            _agent(
                "waiting",
                since=_AGENT_NOW - timedelta(minutes=4),
                count=2,
                sessions=("waiting", "idle"),
            ),
        )
    )

    assert _plain(_agent_spec("agent_compact").cell(c)) == "◆ 4m ○"


def test_agent_compact_cell_two_sessions_of_one_state_are_two_glyphs():
    c = _running(
        agent_status=(
            _agent(
                "busy", since=_AGENT_NOW - timedelta(seconds=9), count=2, sessions=("busy",) * 2
            ),
        )
    )

    assert _plain(_agent_spec("agent_compact").cell(c)) == "● 9s ●"


def test_agent_compact_cell_many_sessions_colours_each_glyph_by_its_own_state():
    from jailbee.lifecycle import agent_compact_cell

    states = ("waiting", "busy", "busy", "shell", "idle", "idle")
    c = _agent("waiting", since=_AGENT_NOW, count=6, sessions=states)

    cell = agent_compact_cell((c,), _AGENT_NOW)

    assert _plain(cell) == "◆ 0s ● ● ◐ ○ ○"
    assert cell.count("[green]") == 2
    assert cell.count("[dim]") == 2


def test_agent_compact_cell_without_session_marks_falls_back_to_count():
    from jailbee.agent_status import AgentSummary
    from jailbee.lifecycle import agent_compact_cell

    old = AgentSummary("claude", "busy", None, None, 3)

    assert _plain(agent_compact_cell((old,), _AGENT_NOW)) == "● ● ●"


@pytest.mark.parametrize(
    ("max_cells", "expected"),
    [
        (None, "◆ 4m ● ● ◐ ○ ○"),
        (8, "◆ ● ● +3"),
        (5, "◆ +5"),
        (2, "+6"),
    ],
)
def test_agent_compact_cell_narrow_falls_back_to_glyphs_then_plus_n(max_cells, expected):
    from jailbee.lifecycle import agent_compact_cell

    states = ("waiting", "busy", "busy", "shell", "idle", "idle")
    c = _agent("waiting", since=_AGENT_NOW - timedelta(minutes=4), count=6, sessions=states)

    assert _plain(agent_compact_cell((c,), _AGENT_NOW, max_cells=max_cells)) == expected


def _agent_marks(state, marks, *, agent="claude", since=None, activity=None):
    from jailbee.agent_status import AgentSummary, SessionMark

    return AgentSummary(
        agent=agent,
        state=state,
        since=since,
        waiting_for=None,
        count=len(marks),
        sessions=tuple(SessionMark(st, at) for st, at in marks),
        activity=activity,
    )


def test_agent_compact_cell_truncation_keeps_another_agents_waiting_session():
    from jailbee.lifecycle import agent_compact_cell

    t = _AGENT_NOW - timedelta(minutes=2)
    claude = _agent_marks("waiting", [("waiting", t)] + [("idle", t)] * 11, since=t)
    codex = _agent_marks("waiting", [("waiting", t)], agent="codex", since=t)

    cell = _plain(agent_compact_cell((claude, codex), _AGENT_NOW, max_cells=24))

    assert cell.startswith("◆ ◆ ")
    assert cell.endswith(" +2")


def test_agent_compact_cell_orders_sessions_across_agents_by_urgency():
    from jailbee.lifecycle import agent_compact_cell

    t = _AGENT_NOW - timedelta(minutes=2)
    claude = _agent_marks("idle", [("idle", t), ("idle", t)], since=t)
    codex = _agent_marks("busy", [("busy", _AGENT_NOW - timedelta(seconds=5))], agent="codex")

    assert _plain(agent_compact_cell((claude, codex), _AGENT_NOW)) == "● 5s ○ 2m ○"


def test_agent_compact_cell_attributes_event_age_to_matching_state_session():
    from jailbee.accounts.models import AgentActivity
    from jailbee.lifecycle import agent_compact_cell

    own = _AGENT_NOW - timedelta(minutes=4)
    activity = AgentActivity(
        last_tool=None,
        last_message=None,
        state="busy",
        last_event_at=_AGENT_NOW - timedelta(seconds=3),
    )
    a = _agent_marks("waiting", [("waiting", own), ("busy", None)], since=own, activity=activity)

    assert _plain(agent_compact_cell((a,), _AGENT_NOW, activity_age=True)) == "◆ 4m ● 3s"


def test_agent_compact_cell_attributes_event_age_to_first_matching_state_session():
    from jailbee.accounts.models import AgentActivity
    from jailbee.lifecycle import agent_compact_cell

    event = _AGENT_NOW - timedelta(seconds=3)
    activity = AgentActivity(
        last_tool=None,
        last_message=None,
        state="busy",
        last_event_at=event,
    )
    a = _agent_marks(
        "waiting",
        [
            ("waiting", _AGENT_NOW - timedelta(minutes=4)),
            ("busy", _AGENT_NOW - timedelta(minutes=2)),
            ("busy", _AGENT_NOW - timedelta(minutes=1)),
        ],
        since=_AGENT_NOW - timedelta(minutes=4),
        activity=activity,
    )

    assert _plain(agent_compact_cell((a,), _AGENT_NOW, activity_age=True)) == "◆ 4m ● 3s ●"


def test_agent_compact_cell_narrow_tier_counts_cells_not_characters():
    from rich.text import Text

    from jailbee.lifecycle import agent_compact_cell

    wide = _agent_marks("字字", [("字字", None)] * 2)
    # Full "? 字字 ? 字字" is 13 cells (9 chars); 10 cells must not be mistaken for fitting.
    out = _plain(agent_compact_cell((wide,), _AGENT_NOW, max_cells=10))

    assert Text(out).cell_len <= 10
    assert out == "? 字字 +1"


def test_agent_compact_cell_old_snapshot_with_count_zero_shows_one_glyph():
    from jailbee.agent_status import AgentSummary
    from jailbee.lifecycle import agent_compact_cell

    old = AgentSummary("claude", "busy", None, None, 0)

    assert _plain(agent_compact_cell((old,), _AGENT_NOW)) == "●"


def test_agent_compact_cell_shows_one_glyph_per_distinct_state():
    c = _running(
        agent_status=(
            _agent("waiting", since=_AGENT_NOW - timedelta(minutes=4)),
            _agent("busy", agent="codex", since=_AGENT_NOW - timedelta(seconds=12)),
            _agent("busy", agent="aider", since=_AGENT_NOW - timedelta(seconds=3)),
        )
    )

    assert _plain(_agent_spec("agent_compact").cell(c)) == "◆ 4m ● 3s ●"


def test_agent_compact_cell_colours_the_glyph_by_state():
    def cell(state: str) -> str:
        return _agent_spec("agent_compact").cell(
            _running(agent_status=(_agent(state, since=_AGENT_NOW),))
        )

    assert "[yellow]" in cell("waiting")
    assert "[green]" in cell("busy")
    assert "[cyan]" in cell("shell")
    assert "[dim]" in cell("idle")


def test_agent_compact_cell_shows_an_unknown_state_literally():
    """The state is raw text from a file the container wrote."""
    c = _running(agent_status=(_agent("[red]x", since=None),))

    assert _plain(_agent_spec("agent_compact").cell(c)) == "? [red]x"


def test_agent_compact_is_dashboard_only_and_not_default_with_full_agent():
    from jailbee.table_format import shows_by_default_in_dashboard

    compact = _agent_spec("agent_compact")
    full = _agent_spec()
    assert compact.header == "AGENT*"
    assert compact.default_table is False
    assert compact.default_json is False
    assert shows_by_default_in_dashboard(compact) is True
    assert shows_by_default_in_dashboard(full) is False


def test_agent_cell_shows_a_markup_looking_state_literally():
    """The state is raw text from a file the container wrote."""
    c = _running(agent_status=(_agent("[red]x", since=None),))

    assert _plain(_agent_spec().cell(c)) == "claude: [red]x"


def test_agent_json_is_a_list_of_objects():
    c = _running(agent_status=(_agent(since=_AGENT_NOW, waiting_for="input needed", count=2),))

    assert _agent_spec().json(c) == [
        {
            "agent": "claude",
            "state": "waiting",
            "since": _AGENT_NOW.isoformat(),
            "waiting_for": "input needed",
            "count": 2,
            "error": None,
        }
    ]


def _errored(kind="quota", detail="The usage limit has been reached"):
    from dataclasses import replace

    from jailbee.accounts.models import AgentActivity, AgentApiError

    error = AgentApiError(
        kind,
        _AGENT_NOW - timedelta(minutes=3),
        429,
        detail,
        datetime(2026, 12, 1, 8, 0, tzinfo=UTC),
        "k",
    )
    return replace(
        _agent(f"error:{kind}", since=error.at),
        activity=AgentActivity(None, "API Error: raw body", api_error=error),
    )


def test_agent_cell_shows_an_api_error_in_red():
    cell = _agent_spec().cell(_running(agent_status=(_errored(),)))

    assert _plain(cell) == "claude: error:quota 3m"
    assert "[red]" in cell


def test_agent_compact_cell_marks_an_api_error():
    cell = _agent_spec("agent_compact").cell(_running(agent_status=(_errored(),)))

    assert _plain(cell) == "✖ quota 3m"
    assert "[red]" in cell


def test_agent_json_carries_the_api_error():
    (item,) = _agent_spec().json(_running(agent_status=(_errored(),)))

    assert item["state"] == "error:quota"
    assert item["error"] == {
        "kind": "quota",
        "at": (_AGENT_NOW - timedelta(minutes=3)).isoformat(),
        "detail": "The usage limit has been reached",
        "resets_at": "2026-12-01T08:00:00+00:00",
    }


def test_agent_json_without_a_timestamp_has_a_null_since():
    assert _agent_spec().json(_running(agent_status=(_agent(since=None),)))[0]["since"] is None


def test_agent_is_a_dashboard_only_column():
    from jailbee.table_format import shows_by_default_in_dashboard

    spec = _agent_spec()
    assert spec.header == "AGENT"
    assert spec.default_table is False
    assert spec.default_json is False
    assert shows_by_default_in_dashboard(spec) is False


# ---- private agent subpaths ----


def test_new_container_attaches_private_subpaths_before_autostart(tmp_path, mocker):
    """The carve-out must exist before `ensure_agents` installs and launches
    the agents that write into it."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    events: list[str] = []
    mocker.patch("jailbee.pool.allocate_startup")
    attach = mocker.patch(
        "jailbee.agent_private.attach", side_effect=lambda *a, **kw: events.append("private")
    )
    mocker.patch(
        "jailbee.agents.ensure_agents", side_effect=lambda *a, **kw: events.append("agents")
    )
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base="gisgro-base",
        clone=True,
        autostart=False,
    )
    new_container(cfg, incus, opts)

    attach.assert_called_once_with(cfg, incus, "repo-feat-x")
    assert events == ["private", "agents"]


def test_boot_container_attaches_private_subpaths_after_starting(tmp_path, mocker):
    """After `incus.start`, not before: the device has to be hot-plugged into
    an already-mounted parent for the nested mount to land on top of the
    shared one."""
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "feat-x", "status": "Stopped"}]
    events: list[str] = []
    mocker.patch("jailbee.pool.allocate_startup")
    incus.start.side_effect = lambda _n: events.append("start")
    attach = mocker.patch(
        "jailbee.agent_private.attach", side_effect=lambda *a, **kw: events.append("private")
    )
    mocker.patch("jailbee.runtime_mounts.attach_runtime_devices")
    mocker.patch("jailbee.runtime_mounts.detach_runtime_devices")

    boot_container(cfg, incus, "feat-x", restart=False)

    attach.assert_called_once_with(cfg, incus, "feat-x")
    assert events == ["start", "private"]


def test_destroy_container_releases_private_subpaths(tmp_path, mocker):
    cfg = _cfg_for_destroy(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = [{"name": "x", "status": "Stopped", "profiles": []}]
    release = mocker.patch("jailbee.agent_private.release")

    destroy_container(cfg, incus, "x", force=True)

    release.assert_called_once_with(cfg, incus, "x")


def test_destroy_container_survives_a_private_release_failure(tmp_path, mocker):
    """A failure here must warn, not block a destroy the user asked for."""
    cfg = _cfg_for_destroy(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = [{"name": "x", "status": "Stopped", "profiles": []}]
    mocker.patch("jailbee.agent_private.release", side_effect=RuntimeError("boom"))

    destroy_container(cfg, incus, "x", force=True)

    incus.delete.assert_called_once_with("x", force=True)


@pytest.mark.parametrize("assume_yes", [False, True])
def test_remote_session_cannot_approve_a_branch_privilege_widening(
    mocker, make_cfg, tmp_path, monkeypatch, assume_yes
):
    """Over SSH the one answering the gate is the remote user it holds back:
    the widening is refused before anything is created, `--yes` or not."""
    from types import SimpleNamespace

    from jailbee import lifecycle
    from jailbee.lifecycle import BranchAutostartAssessment, NewContainerOptions, new_container

    monkeypatch.setenv("JAILBEE_REMOTE_RESTRICTED", "1")
    cfg = make_cfg(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = []
    mocker.patch.object(lifecycle, "resolve_clone_ref", return_value=MagicMock())
    verdict = SimpleNamespace(prompts=True, baseline_source="origin/main")
    mocker.patch.object(
        lifecycle,
        "assess_branch_autostart",
        return_value=BranchAutostartAssessment(ref="abc", effective_cfg=cfg, verdict=verdict),
    )
    confirm = MagicMock(return_value=True)
    opts = NewContainerOptions(
        container_branch="feat",
        name="p-feat",
        network="strict",
        memory="4GiB",
        cpu=2,
        from_base="golden",
        clone=True,
        assume_yes=assume_yes,
    )

    with pytest.raises(ValueError, match="remote SSH session cannot approve"):
        new_container(cfg, incus, opts, confirm_fn=confirm)

    confirm.assert_not_called()
    incus.copy.assert_not_called()
    incus.init.assert_not_called()


@pytest.mark.parametrize(
    ("marker", "mode", "refused"),
    [
        ("1", "mount", True),
        ("1", "clone", False),
        ("1", None, False),
        (None, "mount", False),
    ],
)
def test_assert_remote_may_enter(monkeypatch, marker, mode, refused):
    from jailbee.lifecycle import assert_remote_may_enter

    if marker is None:
        monkeypatch.delenv("JAILBEE_REMOTE_RESTRICTED", raising=False)
    else:
        monkeypatch.setenv("JAILBEE_REMOTE_RESTRICTED", marker)
    incus = MagicMock()
    incus.config_get.side_effect = lambda n, k: mode if k == "user.jailbee.mode" else None

    if refused:
        with pytest.raises(ValueError, match="'box' is a mount-mode container"):
            assert_remote_may_enter(incus, "p-box", "box")
    else:
        assert_remote_may_enter(incus, "p-box", "box")


# ---- jb ls sampling ----


def _ls_rows():
    return [_running(name="myrepo-a", repo="myrepo"), _running(name="other-b", repo="other")]


def _patch_ls_sampling(mocker):
    activity = mocker.patch("jailbee.lifecycle.annotate_activity")
    agents = mocker.patch("jailbee.lifecycle.annotate_agent_status")
    sessions = mocker.patch("jailbee.agent_status.read_sessions", return_value={"myrepo-a": ["S"]})
    return activity, agents, sessions


def test_sample_ls_columns_takes_one_reading_and_no_sleep_for_agent_alone(
    mocker, make_cfg, tmp_path
):
    """A state is not a rate: `--fields agent` costs one /proc reading."""
    from jailbee.lifecycle import sample_ls_columns

    activity, agents, _ = _patch_ls_sampling(mocker)
    sleep = mocker.Mock()
    cfg = make_cfg(tmp_path / "myrepo")  # prefix = dir name
    rows = _ls_rows()

    sample_ls_columns(cfg, rows, ["name", " agent"], sampler=mocker.Mock(), sleep=sleep)

    assert activity.call_count == 1
    sleep.assert_not_called()
    agents.assert_called_once()


def test_sample_ls_columns_takes_the_agent_reading_for_agent_compact(mocker, make_cfg, tmp_path):
    """`--fields agent_compact` needs the same reading as `agent`, or its cells
    stay `—`."""
    from jailbee.lifecycle import sample_ls_columns

    activity, agents, _ = _patch_ls_sampling(mocker)
    sleep = mocker.Mock()
    cfg = make_cfg(tmp_path / "myrepo")

    sample_ls_columns(
        cfg, _ls_rows(), ["name", "agent_compact"], sampler=mocker.Mock(), sleep=sleep
    )

    assert activity.call_count == 1
    sleep.assert_not_called()
    agents.assert_called_once()


def test_sample_ls_context_column_reads_live_activity(mocker, make_cfg, tmp_path):
    from jailbee.accounts.models import AgentActivity, AgentSession
    from jailbee.lifecycle import ls_field_specs, sample_ls_columns
    from jailbee.procstat import ProcSample

    cfg = make_cfg(tmp_path / "myrepo")
    rows = _ls_rows()
    sampler = mocker.Mock()
    sampler.processes.side_effect = {"myrepo-a": {1010: ProcSample("claude", 0, 500)}}.__getitem__
    sampler.nspid.side_effect = {1010: 10}.get
    session = AgentSession("claude", 10, 500, "busy", None, _AGENT_NOW, None)
    mocker.patch("jailbee.lifecycle.annotate_activity")
    mocker.patch("jailbee.agent_status.read_sessions", return_value={"myrepo-a": [session]})
    lookup = mocker.Mock(
        return_value=AgentActivity(None, None, context_tokens=80_000, context_window=100_000)
    )
    reader = mocker.patch("jailbee.agent_activity.ActivityReader.lookup_for", return_value=lookup)
    sleep = mocker.Mock()

    sample_ls_columns(cfg, rows, ["name", "context"], sampler=sampler, sleep=sleep)

    context = next(field for field in ls_field_specs(now=_AGENT_NOW) if field.name == "context")
    assert context.cell(rows[0]) == "80%"
    assert rows[1].agent_status == ()
    reader.assert_called_once()
    lookup.assert_called_once_with("myrepo-a", session, 1010)
    sleep.assert_not_called()


def test_sample_ls_columns_matches_only_this_repos_rows(mocker, make_cfg, tmp_path):
    """Under `--all`, another repo's rows are never matched against this
    repo's sessions (see `sample_ls_columns`). They stay `—`."""
    from jailbee.lifecycle import agent_homes, sample_ls_columns

    _, agents, sessions = _patch_ls_sampling(mocker)
    sampler = mocker.Mock()
    cfg = make_cfg(tmp_path / "myrepo")  # prefix = dir name
    rows = _ls_rows()

    sample_ls_columns(cfg, rows, ["agent"], sampler=sampler, sleep=mocker.Mock())

    sessions.assert_called_once_with(agent_homes(cfg, ["myrepo-a"]))
    assert agents.call_args.args == ([rows[0]], {"myrepo-a": ["S"]}, sampler)


def test_sample_ls_columns_shares_one_sampler_between_rates_and_agent(mocker, make_cfg, tmp_path):
    from jailbee.lifecycle import sample_ls_columns

    activity, agents, _ = _patch_ls_sampling(mocker)
    sleep = mocker.Mock()
    sampler = mocker.Mock()
    cfg = make_cfg(tmp_path / "myrepo")  # prefix = dir name

    sample_ls_columns(cfg, _ls_rows(), ["cpu", "agent"], sampler=sampler, sleep=sleep)

    assert activity.call_count == 2  # prime, then rate
    assert sleep.call_count == 1
    assert agents.call_args.args[2] is sampler


def test_sample_ls_columns_reads_nothing_for_other_columns(mocker, make_cfg, tmp_path):
    from jailbee.lifecycle import sample_ls_columns

    activity, agents, sessions = _patch_ls_sampling(mocker)
    cfg = make_cfg(tmp_path / "myrepo")  # prefix = dir name

    sample_ls_columns(cfg, _ls_rows(), ["name", "wt"], sleep=mocker.Mock())

    activity.assert_not_called()
    agents.assert_not_called()
    sessions.assert_not_called()


@pytest.mark.parametrize("worker", [False, True])
@pytest.mark.parametrize("mount", [False, True])
@pytest.mark.parametrize("autostart", [False, True])
def test_new_container_creates_no_outbox_in_the_container(
    tmp_path, mocker, make_cfg, mount, autostart, worker
):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    cfg = make_cfg(repo, shared_dir=tmp_path / "shared", new={"clone_from": "local"})
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    events = []
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    mocker.patch("jailbee.pool.allocate_startup")
    mocker.patch(
        "jailbee.agent_private.attach", side_effect=lambda *a, **k: events.append("private")
    )
    mocker.patch(
        "jailbee.agents.ensure_agents", side_effect=lambda *a, **k: events.append("agents")
    )
    mocker.patch(
        "jailbee.autostart.run_autostart",
        side_effect=lambda *a, **k: events.append("autostart") or mocker.Mock(detached=False),
    )
    opts = NewContainerOptions(
        "feat/x", None, "strict", "8GiB", 4, "base", not mount, mount=mount, autostart=autostart
    )
    if worker:
        from jailbee.background import job_to_opts, op_to_job

        opts, _, _ = job_to_opts(
            op_to_job(opts, container_name="repo-feat-x", log_path="worker.log")
        )
    new_container(cfg, incus, opts, on_phase=(lambda phase: None) if worker else None)
    # The outbox lives in the host store: nothing is created in the container.
    assert not any(
        ".jailbee/pr-outbox" in arg for call in incus.exec.call_args_list for arg in call.args[1]
    )
    assert events == [
        "private",
        "agents",
        *(["autostart", "autostart"] if autostart else []),
    ]


def _ci(name):
    from jailbee.lifecycle import ContainerInfo

    return ContainerInfo(
        name=name, state="Running", network=None, ip=None, memory_limit=None, repo="app"
    )


def test_resolver_several_off_a_tty_is_missing_value(make_cfg, tmp_path, mocker):
    cfg = make_cfg(tmp_path)
    mocker.patch("jailbee.lifecycle.list_containers", return_value=[_ci("app-a"), _ci("app-b")])
    with pytest.raises(MissingValue) as exc:
        resolve_container_for_interactive(
            cfg, mocker.MagicMock(), None, is_interactive=lambda: False
        )
    assert exc.value.candidates == ("a", "b")


def test_resolver_patch_on_prompting_reaches_the_default(make_cfg, tmp_path, mocker):
    cfg = make_cfg(tmp_path)
    mocker.patch("jailbee.lifecycle.list_containers", return_value=[_ci("app-a"), _ci("app-b")])
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    got = resolve_container_for_interactive(
        cfg, mocker.MagicMock(), None, picker=lambda cs: cs[1].name
    )
    assert got == "app-b"


def test_resolver_always_prompt_shows_the_picker_for_one(make_cfg, tmp_path, mocker):
    cfg = make_cfg(tmp_path)
    mocker.patch("jailbee.lifecycle.list_containers", return_value=[_ci("app-a")])
    seen = []
    r = resolve_container_for_interactive_detailed(
        cfg,
        mocker.MagicMock(),
        None,
        always_prompt=True,
        picker=lambda cs: seen.append(cs) or cs[0].name,
        is_interactive=lambda: True,
    )
    assert r.name == "app-a" and r.auto_selected is False and len(seen) == 1


def test_resolver_cancel_raises_cancelled(make_cfg, tmp_path, mocker):
    cfg = make_cfg(tmp_path)
    mocker.patch("jailbee.lifecycle.list_containers", return_value=[_ci("app-a"), _ci("app-b")])
    with pytest.raises(Cancelled):
        resolve_container_for_interactive(
            cfg, mocker.MagicMock(), None, picker=lambda cs: None, is_interactive=lambda: True
        )


def test_resolver_single_auto_pick_notes_the_container_on_stderr(
    make_cfg, tmp_path, mocker, capsys
):
    cfg = make_cfg(tmp_path)
    mocker.patch("jailbee.lifecycle.list_containers", return_value=[_ci("app-a")])
    got = resolve_container_for_interactive(
        cfg, mocker.MagicMock(), None, is_interactive=lambda: False
    )
    out, err = capsys.readouterr()
    assert got == "app-a"
    assert "Using container a" in err
    assert out == ""


# ---- MEM USED / MEM% / OUTBOX ----

_LS_NOW = datetime(2026, 6, 8, tzinfo=UTC)


def _ls_spec(name):
    from jailbee.lifecycle import ls_field_specs

    return next(f for f in ls_field_specs(now=_LS_NOW) if f.name == name)


def test_ls_default_table_and_json_sets_are_pinned():
    """Regression pin: the dashboard column work must not change `jailbee ls`."""
    from jailbee.lifecycle import ls_field_specs

    specs = ls_field_specs(now=_LS_NOW)
    assert [f.name for f in specs if f.default_table] == [
        "name", "mode", "base", "state", "created", "job", "network", "ttl", "wt",
        "sync", "conflict", "pr", "issues",
        "role", "children", "inbox", "group",
    ]  # fmt: skip
    assert [f.name for f in specs if f.default_json] == [
        "name", "alias", "mode", "base", "state", "created", "network", "ip", "memory_limit",
        "git_status", "pr", "issues", "role", "children", "inbox", "autostart_profile", "group",
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("8GiB", 8 * 1024**3),
        ("4 GiB", 4 * 1024**3),
        ("2GB", 2 * 10**9),
        ("512MiB", 512 * 1024**2),
        ("1.5GiB", int(1.5 * 1024**3)),
        ("1073741824", 1073741824),
        ("16gib", 16 * 1024**3),
        ("50%", None),
        ("8XB", None),
        ("lots", None),
        ("0", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_memory_limit(raw, expected):
    from jailbee.lifecycle import _parse_memory_limit

    assert _parse_memory_limit(raw) == expected


def test_mem_used_cell_is_the_used_bytes_while_running():
    c = _running(memory_usage=4_000_000_000, memory_limit="8GiB")

    assert _ls_spec("mem_used").cell(c) == "3.7G"
    assert _ls_spec("mem_used").json(c) == 4_000_000_000


@pytest.mark.parametrize(
    "kw", [{"state": "Stopped", "memory_usage": 10**9}, {"memory_usage": None}]
)
def test_mem_used_cell_is_a_dash_when_stopped_or_unknown(kw):
    c = _running(memory_limit="8GiB", **kw)

    assert _ls_spec("mem_used").cell(c) == "[dim]—[/dim]"
    assert _ls_spec("mem_used").json(c) is None


def test_mem_pct_cell_rounds_usage_over_the_parsed_limit():
    c = _running(memory_usage=4_000_000_000, memory_limit="8GiB")

    assert _ls_spec("mem_pct").cell(c) == "47%"  # 4e9 / 8 GiB = 46.6 %
    assert _ls_spec("mem_pct").json(c) == 47


@pytest.mark.parametrize(
    "kw",
    [
        {"memory_usage": 10**9, "memory_limit": None},
        {"memory_usage": 10**9, "memory_limit": "50%"},
        {"memory_usage": 10**9, "memory_limit": "lots"},
        {"memory_usage": None, "memory_limit": "8GiB"},
        {"state": "Stopped", "memory_usage": 10**9, "memory_limit": "8GiB"},
    ],
)
def test_mem_pct_cell_is_a_dash_without_a_usable_limit_or_usage(kw):
    c = _running(**kw)

    assert _ls_spec("mem_pct").cell(c) == "[dim]—[/dim]"
    assert _ls_spec("mem_pct").json(c) is None


def test_mem_used_and_mem_pct_are_right_justified_dashboard_only_defaults():
    from jailbee.table_format import shows_by_default_in_dashboard

    for name, header in (("mem_used", "MEM USED"), ("mem_pct", "MEM%")):
        spec = _ls_spec(name)
        assert spec.header == header
        assert spec.justify == "right"
        assert spec.default_table is False
        assert spec.default_json is False
        assert shows_by_default_in_dashboard(spec) is True


def _outbox_container(pr_actions, issue_actions):
    from jailbee.git_status import GitStatus

    return _running(
        git_status=GitStatus(
            wt="clean",
            ahead_diff="clean",
            ahead_count="0",
            conflict="ok",
            pending_pr_actions=pr_actions,
            pending_issue_actions=issue_actions,
        )
    )


def test_outbox_cell_sums_pending_pr_and_issue_actions():
    c = _outbox_container(1, 2)

    assert _ls_spec("outbox").cell(c) == "✉3"
    assert _ls_spec("outbox").json(c) == {"pr": 1, "issues": 2}


@pytest.mark.parametrize("counts", [(0, 0), (None, None), (None, 0)])
def test_outbox_cell_is_empty_at_zero(counts):
    c = _outbox_container(*counts)

    assert _ls_spec("outbox").cell(c) == ""
    assert _ls_spec("outbox").json(c) == {"pr": 0, "issues": 0}


def test_outbox_cell_is_empty_without_git_status():
    assert _ls_spec("outbox").cell(_running()) == ""


def test_outbox_shows_only_when_some_row_has_staged_work():
    spec = _ls_spec("outbox")

    assert spec.show_if is not None
    assert spec.show_if([_running(), _outbox_container(0, None)]) is False
    assert spec.show_if([_running(), _outbox_container(0, 1)]) is True
    assert spec.show_if([_outbox_container(2, 0)]) is True


def test_outbox_is_a_dashboard_only_default():
    from jailbee.table_format import shows_by_default_in_dashboard

    spec = _ls_spec("outbox")
    assert spec.header == "OUTBOX"
    assert spec.default_table is False
    assert spec.default_json is False
    assert shows_by_default_in_dashboard(spec) is True


def test_mem_doing_and_issues_leave_the_dashboard_defaults_only():
    """Still selectable everywhere; `issues` keeps its `ls` default."""
    from jailbee.table_format import shows_by_default_in_dashboard

    for name in ("mem", "doing", "issues"):
        assert shows_by_default_in_dashboard(_ls_spec(name)) is False
    assert _ls_spec("issues").default_table is True


def test_ls_pr_cell_still_carries_the_outbox_marker():
    from jailbee.git_status import GitStatus
    from jailbee.lifecycle import ContainerInfo

    c = ContainerInfo(
        name="r-x",
        state="Running",
        network=None,
        ip=None,
        memory_limit=None,
        pr_number=7,
        git_status=GitStatus(
            wt="clean", ahead_diff="clean", ahead_count="0", conflict="ok", pending_pr_actions=2
        ),
    )
    assert _ls_spec("pr").cell(c) == "#7↓ ✉2"


def test_agent_compact_cell_function_is_what_the_ls_field_renders():
    from jailbee.lifecycle import agent_compact_cell

    statuses = (
        _agent("waiting", since=_AGENT_NOW - timedelta(minutes=4)),
        _agent("idle", agent="codex", since=_AGENT_NOW - timedelta(minutes=5)),
    )
    expected = "[yellow]◆ 4m[/yellow] [dim]○ 5m[/dim]"
    assert agent_compact_cell(statuses, _AGENT_NOW) == expected
    assert _agent_spec("agent_compact").cell(_running(agent_status=statuses)) == expected
    assert agent_compact_cell((), _AGENT_NOW) == "[dim]—[/dim]"


def test_agent_compact_cell_brightens_a_recent_idle_only_when_asked():
    from rich.text import Text

    from jailbee.lifecycle import agent_compact_cell

    fresh = (_agent("idle", since=_AGENT_NOW - timedelta(minutes=29)),)
    assert agent_compact_cell(fresh, _AGENT_NOW) == "[dim]○ 29m[/dim]"  # `ls` stays dim
    bright = agent_compact_cell(fresh, _AGENT_NOW, recent_idle=timedelta(minutes=30))
    assert bright == "[bold bright_white]○ 29m[/bold bright_white]"
    assert Text.from_markup(bright).plain == "○ 29m"  # valid markup, closes cleanly


@pytest.mark.parametrize("max_cells", [None, 5, 1])
def test_agent_compact_cell_preserves_recent_idle_emphasis_at_every_width(max_cells):
    from jailbee.lifecycle import agent_compact_cell, agent_compact_is_active

    fresh = (_agent("idle", since=_AGENT_NOW - timedelta(minutes=5)),)
    cell = agent_compact_cell(
        fresh,
        _AGENT_NOW,
        recent_idle=timedelta(minutes=30),
        recent_idle_style="bold",
        activity_age=True,
        max_cells=max_cells,
    )
    assert "[bold]" in cell
    assert agent_compact_is_active(fresh, _AGENT_NOW, recent_idle=timedelta(minutes=30))


def _aliased(name, alias, profiles=None):
    return _container(name=name, user_config={"user.jailbee.alias": alias}, profiles=profiles)


def test_resolve_container_name_falls_back_to_alias(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.list_containers.return_value = [_aliased("myrepo-feat-x", "login")]
    assert resolve_container_name(cfg, incus, "login") == "myrepo-feat-x"


@pytest.mark.parametrize(("stored", "typed"), [("ios-1-E4a", "ios-1-e4a"), ("login", "LOGIN")])
def test_resolve_container_name_alias_ignores_case(make_cfg, tmp_path, stored, typed):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.list_containers.return_value = [_aliased("myrepo-feat-x", stored)]
    assert resolve_container_name(cfg, incus, typed) == "myrepo-feat-x"


def test_resolve_container_name_real_name_beats_alias(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.exists.side_effect = lambda n: n == "myrepo-login"
    incus.list_containers.return_value = [_aliased("myrepo-feat-x", "login")]
    assert resolve_container_name(cfg, incus, "login") == "myrepo-login"


def test_resolve_container_name_ignores_other_repos_alias(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.exists.return_value = False
    incus.list_containers.return_value = [
        _aliased("other-feat-x", "login", profiles=["default", "other-base"])
    ]
    with pytest.raises(ValueError, match="no such container"):
        resolve_container_name(cfg, incus, "login")


@pytest.mark.parametrize(("excluded", "resolves"), [({"myrepo"}, False), ({"other"}, True)])
def test_resolve_container_name_alias_honours_the_remote_repo_scope(
    make_cfg, tmp_path, mocker, excluded, resolves
):
    # A remote SSH session scoped away from this repo must not reach its
    # containers through an alias any more than through their names.
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope

    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    mocker.patch(
        "jailbee.remote_ssh.repo_scope.scope_for_session",
        return_value=RemoteRepoScope(frozenset(excluded)),
    )
    incus = MagicMock()
    incus.exists.return_value = False
    incus.list_containers.return_value = [
        _aliased("myrepo-feat-x", "login", profiles=["default", "myrepo-base"])
    ]
    if resolves:
        assert resolve_container_name(cfg, incus, "login") == "myrepo-feat-x"
    else:
        with pytest.raises(ValueError, match="no such container"):
            resolve_container_name(cfg, incus, "login")


def test_new_container_refuses_name_taken_by_alias(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [_aliased("myrepo-feat-x", "login")]
    opts = NewContainerOptions(
        container_branch="login",
        name=None,
        network="strict",
        memory="4GB",
        cpu=2,
        from_base="img",
        clone=True,
    )
    with pytest.raises(ValueError, match="alias of 'feat-x'"):
        new_container(cfg, incus, opts)


def test_agent_compact_age_uses_event_time_not_status_duration():
    from dataclasses import replace

    from jailbee.accounts.models import AgentActivity
    from jailbee.lifecycle import agent_compact_cell

    summary = replace(
        _agent("busy", since=_AGENT_NOW - timedelta(hours=2)),
        activity=AgentActivity(None, None, last_event_at=_AGENT_NOW - timedelta(seconds=14)),
    )
    assert _plain(agent_compact_cell((summary,), _AGENT_NOW)) == "● 2h"
    assert _plain(agent_compact_cell((summary,), _AGENT_NOW, activity_age=True)) == "● 14s"
    summary = replace(summary, state="idle", activity=None, sessions=())
    assert (
        agent_compact_cell(
            (summary,), _AGENT_NOW, activity_age=True, recent_idle=timedelta(hours=3)
        )
        == "[dim]○[/dim]"
    )


def test_destroy_warns_when_submodule_ref_cleanup_fails(tmp_path, mocker):
    from jailbee.submodules import SubmoduleError

    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    full = f"{cfg.container_prefix}-feat-foo"
    incus.exists.return_value = True
    incus.list_containers.return_value = [{"name": full, "status": "Stopped", "profiles": []}]
    mocker.patch("jailbee.git.list_refs", return_value=[])
    mocker.patch(
        "jailbee.submodules.prune_host_submodule_refs",
        side_effect=SubmoduleError("config unreadable"),
    )
    warning = mocker.patch("jailbee.lifecycle.warn")
    destroy_container(cfg, incus, full, force=True)
    incus.delete.assert_called_once()
    assert any("config unreadable" in call.args[0] for call in warning.call_args_list)


# ---- git identity ----


def test_boot_container_syncs_git_identity(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "feat-x", "status": "Stopped"}]
    events = _boot_events(mocker, incus)
    identity = mocker.patch(
        "jailbee.git_identity.sync", side_effect=lambda *a: events.append("identity")
    )

    boot_container(cfg, incus, "feat-x", restart=False)

    identity.assert_called_once_with(cfg, incus, "feat-x")
    assert events.index("identity") > events.index("start")


@pytest.mark.parametrize("mount", [False, True])
def test_new_container_syncs_git_identity_before_agents(tmp_path, mocker, make_cfg, mount):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    cfg = make_cfg(repo, shared_dir=tmp_path / "shared", new={"clone_from": "local"})
    incus = MagicMock()
    incus.exists.return_value = False
    incus.exec.return_value = ""
    events = []
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    mocker.patch("jailbee.pool.allocate_startup")
    mocker.patch("jailbee.agent_private.attach")
    mocker.patch("jailbee.git_identity.sync", side_effect=lambda *a: events.append("identity"))
    mocker.patch(
        "jailbee.agents.ensure_agents", side_effect=lambda *a, **k: events.append("agents")
    )
    mocker.patch(
        "jailbee.autostart.run_autostart",
        side_effect=lambda *a, **k: events.append("autostart") or mocker.Mock(detached=False),
    )
    opts = NewContainerOptions(
        "feat/x", None, "strict", "8GiB", 4, "base", not mount, mount=mount, autostart=True
    )

    new_container(cfg, incus, opts)

    assert events[:2] == ["identity", "agents"]
    assert events.count("identity") == 1


# -- creation from the golden instance ---------------------------------------


def _golden_new(tmp_path, mocker, *, golden_present, from_base=None, storage_pool=None, pool="cow"):
    from jailbee.golden import golden_instance_name

    cfg = _cfg_for_new(tmp_path)
    golden = golden_instance_name(cfg.golden.alias)
    incus = MagicMock()
    incus.exists.side_effect = lambda n: golden_present and n == golden
    mocker.patch("jailbee.golden.golden_instance_pool", return_value=pool)
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    infos = []
    mocker.patch("jailbee.lifecycle.info", side_effect=infos.append)
    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="8GiB",
        cpu=4,
        from_base=from_base or cfg.golden.alias,
        clone=True,
        autostart=False,
        storage_pool=storage_pool,
    )
    new_container(cfg, incus, opts)
    return cfg, incus, golden, infos


def test_new_copies_from_golden_instance_when_present(tmp_path, mocker):
    _cfg, incus, golden, _ = _golden_new(tmp_path, mocker, golden_present=True)
    incus.copy.assert_called_once_with(
        golden, "repo-feat-x", storage_pool="cow", instance_only=True
    )
    incus.init.assert_not_called()


def test_new_falls_back_to_image_when_no_golden_instance(tmp_path, mocker):
    cfg, incus, _g, _ = _golden_new(tmp_path, mocker, golden_present=False, storage_pool="cow")
    incus.init.assert_called_once_with(cfg.golden.alias, "repo-feat-x", storage_pool="cow")
    incus.copy.assert_not_called()


def test_new_from_base_other_image_ignores_golden_instance(tmp_path, mocker):
    _cfg, incus, _g, _ = _golden_new(tmp_path, mocker, golden_present=True, from_base="ubuntu-x")
    incus.init.assert_called_once_with("ubuntu-x", "repo-feat-x", storage_pool=None)
    incus.copy.assert_not_called()


def test_new_cross_pool_copy_announces_full_copy(tmp_path, mocker):
    _cfg, incus, golden, infos = _golden_new(
        tmp_path, mocker, golden_present=True, storage_pool="other", pool="cow"
    )
    incus.copy.assert_called_once_with(
        golden, "repo-feat-x", storage_pool="other", instance_only=True
    )
    assert any("full copy" in m for m in infos)


def test_new_same_pool_copy_is_silent(tmp_path, mocker):
    _cfg, _incus, _g, infos = _golden_new(
        tmp_path, mocker, golden_present=True, storage_pool="cow", pool="cow"
    )
    assert not any("full copy" in m for m in infos)


def test_new_work_network_path_uses_the_same_creator(tmp_path, mocker, db_session):
    from jailbee.golden import golden_instance_name

    mocker.patch("jailbee.boot_state.current_start", return_value=None)

    cfg = _cfg_for_new(tmp_path)
    golden = golden_instance_name(cfg.golden.alias)
    incus = MagicMock()
    incus.exists.side_effect = lambda n: n == golden
    incus.network_get.return_value = "10.10.0.1/24"
    incus.list_containers.side_effect = [[], []]
    mocker.patch("jailbee.golden.golden_instance_pool", return_value="cow")
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    bridge = mocker.patch("jailbee.network_generation.ensure_work_bridge")
    mocker.patch("jailbee.work_acl.ensure_work_repo_acl")
    reserve = mocker.patch("jailbee.work_network.reserve_work_ipv4", return_value="10.10.0.2")
    mocker.patch("jailbee.work_network.verify_work_nic")
    _select_work_generation(mocker, db_session)
    opts = NewContainerOptions(
        "feat/x", None, "strict", "8GiB", 4, cfg.golden.alias, True, autostart=False
    )
    new_container(cfg, incus, opts)
    bridge.assert_called_once()
    reserve.assert_called_once()
    incus.copy.assert_called_once_with(
        golden, "repo-feat-x", storage_pool="cow", instance_only=True
    )
    incus.init.assert_not_called()


def test_new_copy_with_unknown_golden_pool_skips_the_full_copy_message(tmp_path, mocker):
    _cfg, incus, golden, infos = _golden_new(
        tmp_path, mocker, golden_present=True, storage_pool="other", pool=None
    )
    incus.copy.assert_called_once_with(
        golden, "repo-feat-x", storage_pool="other", instance_only=True
    )
    assert not any("None" in m or "full copy" in m for m in infos)


def test_list_containers_reads_root_pool(make_cfg, tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    with_root = _container(name="myrepo-a")
    with_root["expanded_devices"] = {"root": {"type": "disk", "path": "/", "pool": "fast"}}
    via_devices = _container(name="myrepo-b")
    via_devices["devices"] = {"root": {"type": "disk", "path": "/", "pool": "slow"}}
    bare = _container(name="myrepo-c")
    incus.list_containers.return_value = [with_root, via_devices, bare]
    pools = {c.name: c.root_pool for c in list_containers(cfg, incus)}
    assert pools == {"myrepo-a": "fast", "myrepo-b": "slow", "myrepo-c": None}


@pytest.mark.parametrize(
    "config,expanded,expected,override",
    [
        ({}, {"limits.memory": "16GiB"}, "16GiB", False),
        ({"limits.memory": "24GiB"}, {"limits.memory": "24GiB"}, "24GiB", True),
        ({"limits.memory": "24GiB"}, None, "24GiB", True),
        ({"limits.memory": "24GiB"}, {}, None, True),
    ],
)
def test_effective_memory_limit(make_cfg, tmp_path, config, expanded, expected, override):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    raw = _container()
    raw["config"] = config
    if expanded is not None:
        raw["expanded_config"] = expanded
    incus = MagicMock()
    incus.list_containers.return_value = [raw]
    [info] = list_containers(cfg, incus)
    assert info.memory_limit == expected
    assert info.memory_override is override


@pytest.mark.parametrize("override", [False, True])
@pytest.mark.parametrize("state", ["Running", "Stopped"])
def test_memory_override_cells_and_json(override, state):
    c = _running(memory_usage=2 * 1024**3, memory_limit="24GiB", state=state)
    c.memory_override = override
    limit = "24GiB*" if override else "24GiB"
    assert _ls_spec("memory_limit").cell(c) == limit
    assert _ls_spec("mem").cell(c) == (f"2.0G / {limit}" if state == "Running" else limit)
    assert _ls_spec("memory_limit").json(c) == "24GiB"
    assert _ls_spec("mem").json(c) == {"usage": 2 * 1024**3, "limit": "24GiB", "override": override}


@pytest.mark.parametrize("fork_of", [None, "repo-source"])
@pytest.mark.parametrize("worker", [False, True])
@pytest.mark.parametrize("mount", [False, True])
@pytest.mark.parametrize("golden", [False, True])
def test_new_refuses_unupgraded_memory_profile_before_creation(
    tmp_path, mocker, fork_of, worker, mount, golden
):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = golden
    incus.profile_show.return_value = "config: {}"
    incus.list_containers.return_value = []
    mocker.patch("jailbee.lifecycle.branch_exists_locally", return_value=True)
    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory=None,
        cpu=4,
        from_base=cfg.golden.alias if golden else "gisgro-base",
        clone=not mount,
        mount=mount,
        autostart=False,
        fork_of=fork_of,
    )
    if worker:
        import json

        from jailbee.background import job_to_opts, op_to_job

        opts, _, _ = job_to_opts(
            json.loads(
                json.dumps(
                    op_to_job(opts, container_name="repo-feat-x", log_path="/tmp/create.log")
                )
            )
        )
    with pytest.raises(ValueError, match="apply"):
        new_container(cfg, incus, opts, on_phase=(lambda _: None) if worker else None)
    incus.init.assert_not_called()
    incus.copy.assert_not_called()
    incus.start.assert_not_called()


def test_list_containers_memory_usage_excludes_page_cache(make_cfg, tmp_path, mocker):
    """Incus reports memory.current, cache included; the row shows it without."""
    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-feat-x", state="Running", pid=4242)
    ]
    mocker.patch("jailbee.lifecycle.read_container_cache", return_value=1_500_000_000)
    result = list_containers(cfg, incus)
    assert result[0].memory_usage == 2_500_000_000


def _child_cfg(make_cfg, tmp_path, *, default_profile: str | None = None):
    from jailbee.config.models_host import OptionalMount
    from jailbee.config.models_orchestration import (
        GrantableConfig,
        OrchestrationProfile,
        OrchestrationView,
        RepoOrchestration,
    )

    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo, default_branch="main").model_copy(
        update={"optional_mounts": {"data": OptionalMount(host=tmp_path, container="/data")}}
    )
    cfg._orchestration_view = OrchestrationView(
        profiles={
            "p": OrchestrationProfile(max_running_children=5, grantable=GrantableConfig(mounts=[]))
        },
        default_profile=default_profile,
        repo=RepoOrchestration(),
    )
    return cfg


def _child_incus(cfg):
    """A MagicMock Incus whose config labels are a real, ordered store."""
    store: dict[str, str] = {}
    calls: list[tuple[str, str]] = []
    incus = MagicMock()
    incus.exists.return_value = False
    incus.list_containers.side_effect = lambda: [
        {"name": n, "profiles": [f"{cfg.container_prefix}-base"]} for n in {c[0] for c in calls}
    ]

    def _set(name, key, value):
        store[key] = value
        calls.append((name, key))

    def _created(*args, config=None, **_kw):
        # init(image, name) and copy(source, dest): the new name is the second argument.
        for key, value in (config or {}).items():
            _set(args[1], key, value)

    incus.init.side_effect = _created
    incus.copy.side_effect = _created
    incus.config_set.side_effect = _set
    incus.config_get.side_effect = lambda _n, key: store.get(key)
    return incus, store


def _new_child(cfg, incus, mocker, **extra):
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=False)
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value="abc1234")
    mocker.patch("jailbee.lifecycle.fetch_remote_ref")
    mocker.patch("jailbee.orchestration.service.ensure_running")
    mocker.patch("jailbee.orchestration.commands.repo_registered", return_value=True)
    mocker.patch("jailbee.egress_scope.apply_container_acl")
    mocker.patch("jailbee.mounts.attach")
    opts = NewContainerOptions(
        container_branch="feat/foo",
        name=None,
        network="strict",
        memory="4GB",
        cpu=4,
        from_base="gie-golden",
        clone=True,
        autostart=False,
        **extra,
    )
    new_container(cfg, incus, opts)


def test_child_creation_writes_marker_instead_of_github_outboxes(make_cfg, tmp_path, mocker):
    cfg = _child_cfg(make_cfg, tmp_path)
    incus, _ = _child_incus(cfg)
    _new_child(cfg, incus, mocker, spawned_by="myrepo-orch")
    import os

    from jailbee.orchestration.labels import ROLE_MARKER_PATH

    assert ROLE_MARKER_PATH == "/home/dev/.jailbee/orchestration/role"
    marker_calls = [c for c in incus.exec.call_args_list if c.args[1][-1] == ROLE_MARKER_PATH]
    assert len(marker_calls) == 1
    assert marker_calls[0].kwargs["uid"] == cfg.container_user.uid
    assert marker_calls[0].args[0] == "myrepo-feat-foo"
    argv = list(marker_calls[0].args[1])
    marker = tmp_path / "home/dev/.jailbee/orchestration/role"
    argv[-1] = str(marker)
    # posix_spawnp, not fork+exec: os.fork() warns in a multi-threaded process.
    pid = os.posix_spawnp(argv[0], argv, os.environ)
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 0
    assert marker.read_text() == "child\n"


def test_new_container_writes_child_labels_and_rights(make_cfg, tmp_path, mocker):
    import json

    from jailbee.orchestration import labels
    from jailbee.orchestration.grant import ChildRights

    cfg = _child_cfg(make_cfg, tmp_path)
    incus, store = _child_incus(cfg)
    rights = ChildRights(mounts=("data",), egress=("example.com",))
    _new_child(cfg, incus, mocker, spawned_by="myrepo-orch", rights=rights)
    assert store[labels.SPAWNED_BY] == "myrepo-orch"
    assert json.loads(store[labels.RIGHTS]) == json.loads(rights.to_label())
    from jailbee import mounts

    name = incus.start.call_args.args[0]
    mounts.attach.assert_called_once_with(cfg, incus, name, "data", until=None)
    assert json.loads(store["user.jailbee.egress_extra"]) == ["example.com"]
    from jailbee import egress_scope

    egress_scope.apply_container_acl.assert_called_once_with(cfg, incus, name, mode="strict")


def test_child_labels_are_set_when_the_instance_is_created(make_cfg, tmp_path, mocker):
    """The broker counts a child by its label, and the clone and autostart that follow take
    minutes: a child labelled later would escape its orchestrator's limit while being made."""
    import json

    from jailbee.orchestration import labels
    from jailbee.orchestration.grant import ChildRights

    cfg = _child_cfg(make_cfg, tmp_path)
    incus, _ = _child_incus(cfg)
    rights = ChildRights(mounts=("data",))
    _new_child(cfg, incus, mocker, spawned_by="myrepo-orch", rights=rights)
    config = incus.init.call_args.kwargs["config"]
    assert config[labels.SPAWNED_BY] == "myrepo-orch"
    assert json.loads(config[labels.RIGHTS]) == json.loads(rights.to_label())
    set_keys = {c.args[1] for c in incus.config_set.call_args_list}
    assert labels.SPAWNED_BY not in set_keys


def test_child_runner_label_is_set_when_the_instance_is_created(make_cfg, tmp_path, mocker):
    from jailbee.orchestration import labels
    from jailbee.orchestration.grant import ChildRights
    from jailbee.orchestration.runner import Runner

    cfg = _child_cfg(make_cfg, tmp_path)
    incus, _ = _child_incus(cfg)
    runner = Runner(agent="claude-jb", profile="grok")
    _new_child(cfg, incus, mocker, spawned_by="myrepo-orch", rights=ChildRights(), runner=runner)
    config = incus.init.call_args.kwargs["config"]
    assert config[labels.RUNNER] == runner.to_label()


def test_child_without_runner_has_no_runner_label(make_cfg, tmp_path, mocker):
    from jailbee.orchestration import labels
    from jailbee.orchestration.grant import ChildRights

    cfg = _child_cfg(make_cfg, tmp_path)
    incus, _ = _child_incus(cfg)
    _new_child(cfg, incus, mocker, spawned_by="myrepo-orch", rights=ChildRights())
    assert labels.RUNNER not in incus.init.call_args.kwargs["config"]


def _head_exec(oid):
    """An `incus.exec` that answers `git rev-parse HEAD` with `oid`."""

    def _exec(_name, cmd, **_kw):
        return f"{oid}\n" if cmd[-2:] == ["rev-parse", "HEAD"] else ""

    return _exec


def test_child_records_its_starting_head_as_last_import(make_cfg, tmp_path, mocker):
    """A child that never commits has nothing to import: its destroy guard must
    compare against the commit it started from, not refuse for want of a label."""
    from jailbee.orchestration import labels
    from jailbee.orchestration.grant import ChildRights

    cfg = _child_cfg(make_cfg, tmp_path)
    incus, store = _child_incus(cfg)
    incus.exec.side_effect = _head_exec("a" * 40)
    _new_child(cfg, incus, mocker, spawned_by="myrepo-orch", rights=ChildRights())
    assert store[labels.LAST_IMPORT] == "a" * 40


def test_ordinary_container_gets_no_last_import(make_cfg, tmp_path, mocker):
    from jailbee.orchestration import labels

    cfg = _child_cfg(make_cfg, tmp_path)
    incus, store = _child_incus(cfg)
    incus.exec.side_effect = _head_exec("a" * 40)
    _new_child(cfg, incus, mocker)
    assert labels.LAST_IMPORT not in store


def test_child_starting_head_unreadable_is_not_fatal(make_cfg, tmp_path, mocker):
    """Best-effort: without the label the guard just stays conservative."""
    from jailbee.orchestration import labels
    from jailbee.orchestration.grant import ChildRights

    cfg = _child_cfg(make_cfg, tmp_path)
    incus, store = _child_incus(cfg)

    def _exec(_name, cmd, **_kw):
        if cmd[-2:] == ["rev-parse", "HEAD"]:
            raise IncusError("boom")
        return ""

    incus.exec.side_effect = _exec
    _new_child(cfg, incus, mocker, spawned_by="myrepo-orch", rights=ChildRights())
    assert labels.LAST_IMPORT not in store


def test_ordinary_container_is_created_without_child_config(make_cfg, tmp_path, mocker):
    cfg = _child_cfg(make_cfg, tmp_path)
    incus, _ = _child_incus(cfg)
    _new_child(cfg, incus, mocker)
    assert "config" not in incus.init.call_args.kwargs


def test_child_gets_no_default_profile(make_cfg, tmp_path, mocker):
    from jailbee.orchestration import labels

    cfg = _child_cfg(make_cfg, tmp_path, default_profile="p")
    incus, store = _child_incus(cfg)
    _new_child(cfg, incus, mocker, spawned_by="myrepo-orch")
    assert labels.GRANT not in store
    # Control: without spawned_by the same rig does grant the default profile.
    incus2, store2 = _child_incus(cfg)
    _new_child(cfg, incus2, mocker)
    assert labels.GRANT in store2


def test_failed_child_create_deletes_the_instance(make_cfg, tmp_path, mocker):
    """A child whose create fails after `incus init` must not keep its name blocked."""
    from jailbee.orchestration.grant import ChildRights

    cfg = _child_cfg(make_cfg, tmp_path)
    incus, _ = _child_incus(cfg)
    mocker.patch("jailbee.mounts.attach", side_effect=RuntimeError("attach failed"))
    with pytest.raises(RuntimeError, match="attach failed"):
        _new_child_raw(
            cfg, incus, mocker, spawned_by="myrepo-orch", rights=ChildRights(mounts=("data",))
        )
    name = derive_container_name(cfg, "feat/foo")
    incus.delete.assert_called_once_with(name, force=True)
    incus.start.assert_not_called()


def test_failed_child_create_cleanup_failure_keeps_the_real_error(make_cfg, tmp_path, mocker):
    cfg = _child_cfg(make_cfg, tmp_path)
    incus, _ = _child_incus(cfg)
    incus.config_device_add.side_effect = IncusError("device add failed")
    incus.delete.side_effect = IncusError("delete failed")
    with pytest.raises(IncusError, match="device add failed"):
        _new_child_raw(cfg, incus, mocker, spawned_by="myrepo-orch")


def test_failed_ordinary_create_keeps_the_instance(make_cfg, tmp_path, mocker):
    """Unchanged for containers that are not orchestration children."""
    cfg = _child_cfg(make_cfg, tmp_path)
    incus, _ = _child_incus(cfg)
    incus.config_device_add.side_effect = IncusError("device add failed")
    with pytest.raises(IncusError, match="device add failed"):
        _new_child_raw(cfg, incus, mocker)
    incus.delete.assert_not_called()


def _new_child_raw(cfg, incus, mocker, **extra):
    """`_new_child` without patching `mounts.attach` (the caller decides)."""
    mocker.patch("jailbee.lifecycle.branch_exists_in_source", return_value=False)
    mocker.patch("jailbee.lifecycle.rev_parse_remote", return_value="abc1234")
    mocker.patch("jailbee.lifecycle.fetch_remote_ref")
    mocker.patch("jailbee.orchestration.service.ensure_running")
    mocker.patch("jailbee.orchestration.commands.repo_registered", return_value=True)
    mocker.patch("jailbee.egress_scope.apply_container_acl")
    opts = NewContainerOptions(
        container_branch="feat/foo",
        name=None,
        network="strict",
        memory="4GB",
        cpu=4,
        from_base="gie-golden",
        clone=True,
        autostart=False,
        **extra,
    )
    new_container(cfg, incus, opts)


def _orch_ci(name="myrepo-a", **kw):
    from dataclasses import replace

    from jailbee.git_status import GitStatus
    from jailbee.orchestration.view import ChildView, GrantView
    from tests.dashboard_fixtures import ci

    c = ci(name, "myrepo")
    unread = kw.pop("unread", None)
    if unread is not None:
        kw["git_status"] = GitStatus("clean", "clean", "0", "ok", unread_inbox=unread)
    if kw.pop("as_orch", False):
        limit = kw.pop("limit", 2)
        kw["grant"] = GrantView(limit, ("spawn",), ("/m",), True, ("x.io",))
    if kw.pop("as_child", False):
        kw["child"] = ChildView("myrepo-alpha-orch", "working", ("/m",), False, ())
    return replace(c, **kw)


@pytest.mark.parametrize(
    ("kw", "expected"),
    [
        ({"as_orch": True, "limit": 4, "running_children": 2, "queued_children": 1}, "2/4 +1"),
        ({"as_orch": True, "limit": 2}, "0/2"),
        ({}, ""),
        ({"as_child": True}, ""),
    ],
)
def test_children_cell(kw, expected):
    assert _ls_spec("children").cell(_orch_ci(**kw)) == expected


@pytest.mark.parametrize(
    ("kw", "expected"),
    [
        ({"as_orch": True}, "orch"),
        ({"as_child": True, "orchestrator_running": True}, "child"),
        ({"as_child": True, "orchestrator_running": False}, "child!"),
        ({"as_child": True, "orchestrator_running": None}, "child"),  # unknown reads as running
        ({}, ""),
    ],
)
def test_role_cell(kw, expected):
    assert _ls_spec("role").cell(_orch_ci(**kw)) == expected


def test_role_json_child_uses_short_orchestrator_name():
    j = _ls_spec("role").json(_orch_ci(as_child=True, orchestrator_running=False))
    assert j["kind"] == "child"
    assert j["orchestrator"] == "alpha-orch"
    assert j["orchestrator_running"] is False
    assert j["state"] == "working"
    assert j["rights"] == {"mounts": ["/m"], "loose": False, "egress": []}


def test_role_json_orchestrator_and_plain():
    j = _ls_spec("role").json(_orch_ci(as_orch=True, limit=3))
    assert j["kind"] == "orchestrator"
    assert j["grant"]["limit"] == 3
    assert _ls_spec("role").json(_orch_ci()) is None


def test_children_json():
    c = _orch_ci(as_orch=True, limit=4, running_children=1, queued_children=2)
    assert _ls_spec("children").json(c) == {"running": 1, "limit": 4, "queued": 2}
    assert _ls_spec("children").json(_orch_ci()) is None


def test_inbox_cell_and_json():
    c = _orch_ci(as_child=True, unread=3)
    assert _ls_spec("inbox").cell(c) == "✉3"
    assert _ls_spec("inbox").json(c) == {"unread": 3}
    assert _ls_spec("inbox").cell(_orch_ci(as_child=True, unread=0)) == ""
    assert _ls_spec("inbox").json(_orch_ci()) is None


def test_orchestration_columns_hidden_without_orchestration():
    rows = [_orch_ci(), _orch_ci(unread=5)]
    assert not any(_ls_spec(n).show_if(rows) for n in ("role", "children", "inbox"))


def test_orchestration_columns_shown_with_orchestration():
    rows = [_orch_ci(as_orch=True, unread=2), _orch_ci(as_child=True)]
    assert all(_ls_spec(n).show_if(rows) for n in ("role", "children", "inbox"))
    assert not _ls_spec("inbox").show_if([_orch_ci(as_orch=True, unread=0)])


def test_boot_container_stages_app(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "feat-x", "status": "Stopped"}]
    _boot_events(mocker, incus)
    mocker.patch("jailbee.agent_instructions.missing_staging_dirs", return_value=[])
    staged = mocker.patch("jailbee.container_app.stage")
    staged.return_value.changed = False
    skills = mocker.patch("jailbee.agent_skills.sync_agent_skills")
    boot_container(cfg, incus, "feat-x", restart=False)
    staged.assert_called_once_with()
    skills.assert_called_once_with(cfg)


def test_boot_staging_failure_is_value_error(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = []
    mocker.patch("jailbee.container_app.stage", side_effect=OSError("stage broke"))
    with pytest.raises(ValueError, match="stage broke"):
        boot_container(cfg, incus, "feat-x", restart=False)
    incus.start.assert_not_called()


def test_destroy_container_removes_outcome_file(tmp_path, mocker, monkeypatch):
    from jailbee import autostart_outcomes

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    cfg = _cfg_for_destroy(tmp_path)
    incus = MagicMock()
    incus.exists.return_value = True
    incus.list_containers.return_value = [{"name": "x", "status": "Stopped"}]
    autostart_outcomes.record("x", "on_start", "s", "a", "fail")
    path = autostart_outcomes.outcomes_path("x")
    assert path.exists()
    destroy_container(cfg, incus, "x", force=True)
    assert not path.exists()


@pytest.mark.parametrize("contents, expected", [("missing", 0), ("corrupt", 0), ("valid", 2)])
@pytest.mark.parametrize("all_repos", [False, True])
def test_list_containers_autostart_failed_outcomes(
    make_cfg, tmp_path, monkeypatch, contents, expected, all_repos
):
    from jailbee import autostart_outcomes

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    repo = tmp_path / "repo"
    repo.mkdir()
    cfg = make_cfg(
        repo,
        autostart={
            "on_start": [
                {
                    "stage": "deps",
                    "steps": [{"name": name, "run": "true"} for name in ("one", "two", "three")],
                }
            ]
        },
    )
    name = f"{cfg.container_prefix}-feature"
    incus = MagicMock()
    incus.list_containers.return_value = [
        {
            "name": name,
            "status": "Running",
            "profiles": ["default", f"{cfg.container_prefix}-base"],
            "config": {},
            "state": None,
        }
    ]
    incus.config_get.return_value = None
    if contents == "valid":
        autostart_outcomes.record(name, "on_start", "deps", "one", "fail")
        autostart_outcomes.record(name, "on_start", "deps", "two", "start")
        autostart_outcomes.record(name, "on_start", "deps", "three", "ok")
    elif contents == "corrupt":
        path = autostart_outcomes.outcomes_path(name)
        path.parent.mkdir(parents=True)
        path.write_text("{broken")
    rows = list_containers(cfg, incus, with_background=True, all_repos=all_repos)
    assert next(c for c in rows if c.name == name).autostart_failed == expected


def test_foreign_listing_retains_outcomes_without_applying_callers_config(make_cfg, tmp_path):
    from jailbee import autostart_outcomes

    cfg = make_cfg(tmp_path, container_prefix="myrepo")
    incus = MagicMock()
    incus.list_containers.return_value = [_container("other-x", profiles=["other-base"])]
    autostart_outcomes.record("other-x", "on_start", "unknown", "step", "fail")
    assert list_containers(cfg, incus, all_repos=True)[0].autostart_failed == 1


def test_restart_captures_before_stop(tmp_path, mocker):
    cfg = _cfg_for_new(tmp_path)
    incus = MagicMock()
    incus.list_containers.return_value = [{"name": "feat-x", "status": "Running"}]
    _boot_events(mocker, incus)
    order = MagicMock()
    order.attach_mock(incus.exec, "exec")
    order.attach_mock(incus.stop, "stop")
    boot_container(cfg, incus, "feat-x", restart=True)
    calls = [c[0] for c in order.mock_calls]
    assert calls.index("exec") < calls.index("stop")
    assert incus.exec.call_args.args[1] == ["jailbee", "_agent-snapshot", "--capture"]


def test_base_only_gather_counts_the_unread_inbox_of_this_incarnation(make_cfg, tmp_path, mocker):
    from jailbee.orchestration.store import BrokerStore, store_path

    repo = tmp_path / "myrepo"
    repo.mkdir()
    root = tmp_path / "state" / "orchestration"
    root.mkdir(parents=True)
    store = BrokerStore(store_path(root))
    store.insert_item("a", "myrepo-a", {"id": "1", "type": "message"}, now=1)
    store.insert_item("a", "myrepo-a", {"id": "2", "type": "message"}, now=1, acked=True)
    store.insert_item("old", "myrepo-b", {"id": "3", "type": "message"}, now=1)
    mocker.patch("jailbee.db.state_dir", return_value=root.parent)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(name="myrepo-a", state="Stopped", user_config={"volatile.uuid": "a"}),
        _container(name="myrepo-b", state="Stopped", user_config={"volatile.uuid": "new"}),
    ]
    rows = {c.name: c for c in list_containers(make_cfg(repo), incus)}
    assert (rows["myrepo-a"].inbox_unread, rows["myrepo-b"].inbox_unread) == (1, 0)


# ---- outbox counts on a base-only gather ----


def _outbox_rows(make_cfg, tmp_path, mocker, *, issue, pr):
    repo = tmp_path / "myrepo"
    repo.mkdir(exist_ok=True)
    cfg = make_cfg(repo)
    incus = MagicMock()
    stopped = _container(name="myrepo-feat-a", state="Stopped")
    stopped["config"]["volatile.uuid"] = "u-stopped"
    incus.list_containers.return_value = [stopped]
    mocker.patch("jailbee.lifecycle.issue_outbox_counts", return_value=issue)
    mocker.patch("jailbee.lifecycle.pr_outbox_counts", return_value=pr)
    return {c.name: c for c in list_containers(cfg, incus, with_git_status=False)}


def test_base_only_gather_counts_a_stopped_containers_staged_outbox(make_cfg, tmp_path, mocker):
    rows = _outbox_rows(make_cfg, tmp_path, mocker, issue={"u-stopped": 2}, pr={"u-stopped": 1})
    row = rows["myrepo-feat-a"]
    assert (row.outbox_pr, row.outbox_issue) == (1, 2)


def test_base_only_gather_leaves_counts_unknown_only_when_the_store_is_unreadable(
    make_cfg, tmp_path, mocker
):
    readable = _outbox_rows(make_cfg, tmp_path, mocker, issue={}, pr={})["myrepo-feat-a"]
    unreadable = _outbox_rows(make_cfg, tmp_path, mocker, issue=None, pr=None)["myrepo-feat-a"]

    # Same base-only gather: a readable empty store is a known zero, an
    # unreadable one is unknown, never zero.
    assert (readable.outbox_pr, readable.outbox_issue) == (0, 0)
    assert (unreadable.outbox_pr, unreadable.outbox_issue) == (None, None)


def test_destroy_guard_lists_a_stopped_containers_outbox_from_a_base_only_gather(
    make_cfg, tmp_path, mocker
):
    from jailbee.destroy_guard import assess

    rows = _outbox_rows(make_cfg, tmp_path, mocker, issue={"u-stopped": 2}, pr={"u-stopped": 1})
    summary = assess(make_cfg(tmp_path / "myrepo"), rows["myrepo-feat-a"])
    assert summary is not None
    reasons = summary.reasons
    assert "1 unapplied PR action" in reasons
    assert "2 unapplied issue actions" in reasons
    assert not any("could not be read" in r for r in reasons)


def _plain(markup: str) -> str:
    from rich.text import Text

    return Text.from_markup(markup).plain


def test_sync_columns_carry_a_pr_marker_only_for_a_pr_head_target():
    from jailbee.host_target import SyncTarget
    from jailbee.lifecycle import ls_field_specs

    specs = {f.name: f for f in ls_field_specs(now=_NOW)}
    pr = _ci_with_status(
        target_diff="+3 -1",
        ahead_count="2",
        behind_count="0",
        sync_target=SyncTarget("pr", "PR #7", "p" * 40, "refs/jailbee/pr/7/head"),
    )
    plain = _ci_with_status(
        target_diff="+3 -1",
        ahead_count="2",
        behind_count="0",
        sync_target=SyncTarget("host", "main", "h" * 40, "refs/heads/main"),
    )
    columns = ("target_diff", "ahead_count", "behind_count", "conflict")

    assert [_plain(specs[n].cell(pr)) for n in columns] == ["+3 -1", "2", "0", "ok"]
    assert [_plain(specs[n].cell(plain)) for n in columns] == ["+3 -1", "2", "0", "ok"]
    assert "[dim]pr[/dim]" in specs["sync"].cell(pr)
    # JSON stays the bare value; the target is in the git_status payload.
    assert specs["ahead_count"].json(pr) == "2"


def test_sync_cell_dims_a_clean_diff():
    from jailbee.host_target import SyncTarget
    from jailbee.lifecycle import ls_field_specs

    specs = {f.name: f for f in ls_field_specs(now=_NOW)}
    container = _ci_with_status(
        target_diff="clean",
        ahead_count="0",
        behind_count="0",
        sync_target=SyncTarget("pr", "PR #7", "p" * 40, "refs/jailbee/pr/7/head"),
    )

    assert "[dim]clean[/dim]" in specs["sync"].cell(container)


def test_sync_columns_mark_a_pr_container_that_fell_back_to_the_host_branch():
    from jailbee.host_target import SyncTarget
    from jailbee.lifecycle import ls_field_specs

    specs = {f.name: f for f in ls_field_specs(now=_NOW)}
    c = _ci_with_status(
        ahead_count="2",
        sync_target=SyncTarget("host", "main", "h" * 40, "refs/heads/main", fallback=True),
    )

    assert _plain(specs["ahead_count"].cell(c)) == "2"
    assert "[yellow]pr?[/yellow]" in specs["sync"].cell(c)


def test_sync_columns_mark_a_child_comparing_with_its_parent_and_its_fallback():
    from jailbee.host_target import SyncTarget
    from jailbee.lifecycle import ls_field_specs, sync_target_text

    specs = {f.name: f for f in ls_field_specs(now=_NOW)}
    child = _ci_with_status(
        ahead_count="2",
        sync_target=SyncTarget("parent", "orch", "o" * 40, "", parent="orch"),
    )
    orphan = _ci_with_status(
        ahead_count="2",
        sync_target=SyncTarget(
            "host", "main", "h" * 40, "refs/heads/main", fallback=True, parent="orch"
        ),
    )

    assert _plain(specs["ahead_count"].cell(child)) == "2"
    assert "[dim]⑂[/dim]" in specs["sync"].cell(child)
    assert _plain(specs["ahead_count"].cell(orphan)) == "2"
    assert "[yellow]⑂?[/yellow]" in specs["sync"].cell(orphan)
    assert sync_target_text(child.git_status) == "vs orchestrator orch"
    assert sync_target_text(orphan.git_status) == (
        "vs host branch main (orchestrator orch not running or not seen yet)"
    )


def test_git_status_json_names_the_sync_target_and_host_counts():
    from jailbee.host_target import SyncTarget
    from jailbee.lifecycle import ls_field_specs

    specs = {f.name: f for f in ls_field_specs(now=_NOW)}
    c = _ci_with_status(
        ahead_count="2",
        host_ahead_count="5",
        host_behind_count="1",
        sync_target=SyncTarget("pr", "PR #7", "p" * 40, "refs/jailbee/pr/7/head"),
    )

    payload = specs["git_status"].json(c)

    assert payload["sync_target"] == {
        "kind": "pr",
        "label": "PR #7",
        "sha": "p" * 40,
        "ref": "refs/jailbee/pr/7/head",
        "fallback": False,
        "autofetch": True,
        "fetched_at": None,
        "fetch_error": None,
        "fetch_error_at": None,
        "parent": None,
        "ahead_sha": None,
        "seen_at": None,
        "parent_unknown": False,
    }
    assert (payload["host_ahead_count"], payload["host_behind_count"]) == ("5", "1")


# ---- columns follow the row's fresh store counts ----


def _outbox_ci(*, outbox_pr, outbox_issue, git_pr=None, git_issue=None, probed=True):
    from jailbee.git_status import GitStatus
    from jailbee.lifecycle import ContainerInfo

    git = (
        GitStatus(
            wt="clean",
            ahead_diff="clean",
            ahead_count="0",
            conflict="ok",
            pending_pr_actions=git_pr,
            pending_issue_actions=git_issue,
        )
        if probed
        else None
    )
    return ContainerInfo(
        name="r-x",
        state="Running" if probed else "Stopped",
        network=None,
        ip=None,
        memory_limit=None,
        git_status=git,
        outbox_pr=outbox_pr,
        outbox_issue=outbox_issue,
    )


def test_outbox_columns_prefer_the_fresh_row_counts_over_the_carried_probe_copy():
    from jailbee.lifecycle import ls_field_specs

    specs = {f.name: f for f in ls_field_specs(now=_NOW)}
    ci = _outbox_ci(outbox_pr=3, outbox_issue=1, git_pr=0, git_issue=0)

    assert specs["outbox"].cell(ci) == "✉4"
    assert specs["outbox"].json(ci) == {"pr": 3, "issues": 1}
    assert specs["issues"].cell(ci) == "✉1"
    assert specs["pr"].cell(ci) == "✉3"


def test_outbox_columns_count_a_stopped_row_with_no_git_status():
    from jailbee.lifecycle import ls_field_specs

    specs = {f.name: f for f in ls_field_specs(now=_NOW)}
    ci = _outbox_ci(outbox_pr=1, outbox_issue=2, probed=False)

    assert specs["outbox"].cell(ci) == "✉3"


def test_outbox_columns_fall_back_to_the_probe_copy_when_the_row_counts_are_unknown():
    from jailbee.lifecycle import ls_field_specs

    specs = {f.name: f for f in ls_field_specs(now=_NOW)}
    ci = _outbox_ci(outbox_pr=None, outbox_issue=None, git_pr=2, git_issue=1)

    assert specs["outbox"].json(ci) == {"pr": 2, "issues": 1}


def test_host_columns_show_host_counts_unlike_pr_sync_counts():
    from jailbee.host_target import SyncTarget
    from jailbee.lifecycle import ls_field_specs

    pr = SyncTarget("pr", "PR #7", "a" * 40, "refs/jailbee/pr/7/head")
    ci = _ci_with_status(
        ahead_count="2",
        behind_count="1",
        host_ahead_count="5",
        host_behind_count="9",
        sync_target=pr,
    )
    specs = {f.name: f for f in ls_field_specs(now=_NOW)}

    assert specs["host_ahead"].header == "H↑"
    assert specs["host_behind"].header == "H↓"
    assert specs["host_ahead"].cell(ci) == "5"
    assert specs["host_behind"].cell(ci) == "9"
    assert specs["ahead_count"].cell(ci).startswith("2")
    assert specs["host_ahead"].json(ci) == "5"


def test_host_columns_are_off_by_default_and_render_unknowns():
    from jailbee.git_status import BEHIND_UNKNOWN, PROBE_MISSING
    from jailbee.lifecycle import ls_field_specs

    specs = {f.name: f for f in ls_field_specs(now=_NOW)}
    for name in ("host_ahead", "host_behind"):
        assert specs[name].default_table is False
        assert specs[name].default_dashboard is False
        assert specs[name].default_json is False
    ci = _ci_with_status(host_ahead_count="0", host_behind_count=BEHIND_UNKNOWN)
    assert specs["host_ahead"].cell(ci) == "[dim]0[/dim]"
    assert specs["host_behind"].cell(ci) == "[yellow]↓•[/yellow]"
    assert specs["host_behind"].json(ci) == PROBE_MISSING


def test_unimported_branches_drops_host_and_remote_contained_tips(make_cfg, tmp_path, mocker):
    from jailbee.git_status import GitStatus, OtherBranch
    from jailbee.lifecycle import _unimported_branches

    cfg = make_cfg(tmp_path)
    mocker.patch("jailbee.lifecycle.has_commit", side_effect=lambda _root, sha: sha == "onhost")
    status = GitStatus(
        "clean",
        "clean",
        "0",
        "ok",
        other_branches=(
            OtherBranch("a", "onhost", False),
            OtherBranch("b/c", "remote", True),
            OtherBranch("d", "lost", False),
            OtherBranch("e", "unk", None),
        ),
    )

    kept = _unimported_branches(cfg, status).other_branches

    assert [b.name for b in kept or ()] == ["d", "e"]
    assert _unimported_branches(cfg, GitStatus("?", "?", "?", "?")).other_branches is None


def _list_with_other_branches(make_cfg, tmp_path, mocker, *, container_name, profiles):
    from jailbee.git_status import GitStatus, OtherBranch

    repo = tmp_path / "myrepo"
    repo.mkdir()
    cfg = make_cfg(repo)
    incus = MagicMock()
    incus.list_containers.return_value = [
        _container(
            name=container_name,
            state="Running",
            profiles=profiles,
            user_config={"user.jailbee.mode": "clone", "user.jailbee.repo_dir": "/home/dev/repo"},
        )
    ]
    mocker.patch(
        "jailbee.lifecycle.probe_many_parallel",
        return_value={
            container_name: GitStatus(
                "clean",
                "clean",
                "0",
                "ok",
                head_sha="h" * 40,
                other_branches=(
                    OtherBranch("onhost", "1" * 40, False),
                    OtherBranch("lost", "2" * 40, False),
                ),
            )
        },
    )
    mocker.patch("jailbee.lifecycle.has_commit", side_effect=lambda _root, sha: sha == "1" * 40)
    (info,) = list_containers(cfg, incus, with_git_status=True, all_repos=True)
    return info


def test_list_containers_filters_other_branches_against_the_host(make_cfg, tmp_path, mocker):
    info = _list_with_other_branches(
        make_cfg,
        tmp_path,
        mocker,
        container_name="myrepo-a",
        profiles=["default", "myrepo-base", "myrepo-binds", "myrepo-net-strict"],
    )

    assert [b.name for b in info.git_status.other_branches] == ["lost"]


def test_list_containers_leaves_other_repo_branches_unmeasured(make_cfg, tmp_path, mocker):
    info = _list_with_other_branches(
        make_cfg,
        tmp_path,
        mocker,
        container_name="otherrepo-a",
        profiles=["default", "otherrepo-base", "otherrepo-binds", "otherrepo-net-strict"],
    )

    assert info.git_status.other_branches is None


def test_sync_target_text_names_the_no_pass_case_truthfully():
    from jailbee.host_target import SyncTarget
    from jailbee.lifecycle import sync_target_text

    unknown = _ci_with_status(
        sync_target=SyncTarget(
            "host",
            "main",
            "h" * 40,
            "refs/heads/main",
            fallback=True,
            parent="orch",
            parent_unknown=True,
        )
    )
    stopped = _ci_with_status(
        sync_target=SyncTarget(
            "host", "main", "h" * 40, "refs/heads/main", fallback=True, parent="orch"
        )
    )

    assert "head unknown outside the dashboard" in sync_target_text(unknown.git_status)
    assert "not running or not seen yet" in sync_target_text(stopped.git_status)


def test_plain_ls_gives_a_pr_child_its_pr_head_not_the_parent_fallback(make_cfg, tmp_path, mocker):
    from jailbee.host_target import TargetSnapshot
    from jailbee.lifecycle import ContainerInfo, _sync_targets
    from jailbee.orchestration.view import ChildView

    cfg = make_cfg(tmp_path)
    mocker.patch("jailbee.git.rev_parse", return_value="pr-sha")
    child = ContainerInfo(
        "myrepo-kid",
        "Running",
        "strict",
        None,
        None,
        repo="myrepo",
        pr_number=12,
        child=ChildView("myrepo-orch", "working", (), False, ()),
    )
    host = TargetSnapshot(cfg.default_branch, "host-sha", "local", "refs/x", "equal")
    targets = _sync_targets(
        [child], {child.name: host}, {child.repo: tmp_path}, running={"myrepo-orch"}
    )

    assert targets[child.name].kind == "pr"
