"""Tests for background job tracking (BackgroundJob table + accessors)."""

from __future__ import annotations

import os
from pathlib import Path
from datetime import UTC, datetime

import pytest
from sqlmodel import Session, SQLModel, create_engine


def _engine():
    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    return engine


def test_start_job_inserts_row() -> None:
    from jailbee import background
    from jailbee.db.models import BackgroundJob

    engine = _engine()
    now = datetime(2026, 6, 3, 12, 0, tzinfo=UTC)
    with Session(engine) as s:
        background.start_job(
            s,
            container_name="sampleapp-feat-foo",
            container_prefix="sampleapp",
            branch="feat/foo",
            pid=4242,
            log_path="/tmp/x.log",
            now=now,
        )
        row = s.get(BackgroundJob, "sampleapp-feat-foo")
    assert row is not None
    assert row.phase == background.PHASE_STARTING
    assert row.pid == 4242
    assert row.container_prefix == "sampleapp"
    assert row.branch == "feat/foo"


def test_set_phase_updates_existing_row() -> None:
    from jailbee import background
    from jailbee.db.models import BackgroundJob

    engine = _engine()
    now = datetime(2026, 6, 3, 12, 0, tzinfo=UTC)
    later = datetime(2026, 6, 3, 12, 5, tzinfo=UTC)
    with Session(engine) as s:
        background.start_job(
            s,
            container_name="c",
            container_prefix="sampleapp",
            branch=None,
            pid=1,
            log_path="/l",
            now=now,
        )
        background.set_phase(s, "c", background.PHASE_CLONING, now=later)
        row = s.get(BackgroundJob, "c")
    assert row is not None
    assert row.phase == background.PHASE_CLONING
    assert row.updated_at == later


def test_fail_job_sets_failed_and_error() -> None:
    from jailbee import background
    from jailbee.db.models import BackgroundJob

    engine = _engine()
    now = datetime(2026, 6, 3, 12, 0, tzinfo=UTC)
    with Session(engine) as s:
        background.start_job(
            s,
            container_name="c",
            container_prefix="sampleapp",
            branch=None,
            pid=1,
            log_path="/l",
            now=now,
        )
        background.fail_job(s, "c", "boom", now=now)
        row = s.get(BackgroundJob, "c")
    assert row is not None
    assert row.phase == background.PHASE_FAILED
    assert row.error_msg == "boom"


def test_delete_job_removes_row() -> None:
    from jailbee import background
    from jailbee.db.models import BackgroundJob

    engine = _engine()
    now = datetime(2026, 6, 3, 12, 0, tzinfo=UTC)
    with Session(engine) as s:
        background.start_job(
            s,
            container_name="c",
            container_prefix="sampleapp",
            branch=None,
            pid=1,
            log_path="/l",
            now=now,
        )
        background.delete_job(s, "c")
        assert s.get(BackgroundJob, "c") is None


def test_list_jobs_filters_by_prefix() -> None:
    from jailbee import background

    engine = _engine()
    now = datetime(2026, 6, 3, 12, 0, tzinfo=UTC)
    with Session(engine) as s:
        background.start_job(
            s,
            container_name="sampleapp-a",
            container_prefix="sampleapp",
            branch=None,
            pid=1,
            log_path="/l",
            now=now,
        )
        background.start_job(
            s,
            container_name="OTHER-b",
            container_prefix="OTHER",
            branch=None,
            pid=2,
            log_path="/l",
            now=now,
        )
        ops = background.list_jobs(s, "sampleapp")
    assert set(ops) == {"sampleapp-a"}


def test_worker_alive_true_for_self_false_for_dead() -> None:
    import os

    from jailbee import background

    assert background.worker_alive(os.getpid()) is True
    # PID 2**31-1 is effectively guaranteed absent on Linux.
    assert background.worker_alive(2**31 - 1) is False


def test_worker_alive_is_false_for_a_pid_too_large_for_the_syscall() -> None:
    """A number that cannot be a pid is not a live process — and must not
    raise. The pid reaching here comes from a container label
    (`user.jailbee.autostart_in_progress`) or a job row, so a garbage value
    is reachable; `os.kill` answers an out-of-range one with `OverflowError`
    rather than `ProcessLookupError`, and an escaping exception makes
    `loose_revert` skip that container on *every* tick — leaving it loose
    forever, the failure this probe exists to prevent.
    """
    from jailbee import background

    assert background.worker_alive(2**64) is False


def test_start_job_records_op_kind_destroy() -> None:
    from jailbee import background
    from jailbee.db.models import JOB_CREATE, JOB_DESTROY, BackgroundJob

    engine = _engine()
    now = datetime(2026, 6, 4, 12, 0, tzinfo=UTC)
    with Session(engine) as s:
        background.start_job(
            s,
            container_name="sampleapp-del",
            container_prefix="sampleapp",
            branch=None,
            pid=7,
            log_path="/l",
            now=now,
            op_kind=JOB_DESTROY,
        )
        background.start_job(
            s,
            container_name="sampleapp-make",
            container_prefix="sampleapp",
            branch="feat/x",
            pid=8,
            log_path="/l",
            now=now,
        )
        delrow = s.get(BackgroundJob, "sampleapp-del")
        makerow = s.get(BackgroundJob, "sampleapp-make")
    assert delrow is not None and delrow.op_kind == JOB_DESTROY
    assert delrow.phase == background.PHASE_STARTING
    # Default kind is create, so the existing `gie new` callers are unchanged.
    assert makerow is not None and makerow.op_kind == JOB_CREATE
    # Destroy phase constants exist.
    assert (background.PHASE_STOPPING, background.PHASE_DELETING) == ("stopping", "deleting")
    # Re-exported for callers that import from background.
    assert (background.JOB_CREATE, background.JOB_DESTROY) == ("create", "destroy")


def test_job_roundtrip_keeps_skip_agents() -> None:
    from pathlib import Path

    from jailbee import background
    from jailbee.lifecycle import NewContainerOptions

    opts = NewContainerOptions(
        container_branch="feat/foo",
        name=None,
        network="strict",
        memory="4GB",
        cpu=4,
        from_base="gie-golden",
        clone=True,
        autostart=True,
        mirror_endpoint=("10.0.0.1", 3128),
        mirror_ca_path=Path("/tmp/ca.crt"),
        base=None,
        mount=False,
        base_branch_label="develop",
        base_explicit_label="true",
        pr=7,
        clone_commit="beefcafe1234",
        skip_agents=True,
    )
    job = background.op_to_job(opts, container_name="sampleapp-feat-foo", log_path="/l")
    loaded, container_name, log_path = background.job_to_opts(job)

    assert container_name == "sampleapp-feat-foo"
    assert log_path == "/l"
    assert loaded.pr == 7
    assert loaded.clone_commit == "beefcafe1234"
    assert loaded.skip_agents is True
    assert loaded == opts


def test_job_without_skip_agents_defaults_false() -> None:
    from jailbee import background
    from jailbee.lifecycle import NewContainerOptions

    opts = NewContainerOptions(
        container_branch="feat/foo",
        name=None,
        network="strict",
        memory="4GB",
        cpu=4,
        from_base="gie-golden",
        clone=True,
    )
    job = background.op_to_job(opts, container_name="sampleapp-feat-foo", log_path="/l")
    job["opts"].pop("skip_agents")

    loaded, _, _ = background.job_to_opts(job)

    assert loaded.skip_agents is False


def test_clearable_true_for_failed_phase_even_with_live_worker(mocker) -> None:
    from jailbee import background

    mocker.patch.object(background, "worker_alive", return_value=True)
    assert background.clearable(background.PHASE_FAILED, 1234) is True


def test_clearable_true_for_mid_phase_with_dead_worker(mocker) -> None:
    from jailbee import background

    mocker.patch.object(background, "worker_alive", return_value=False)
    assert background.clearable(background.PHASE_CLONING, 1234) is True


def test_clearable_false_for_mid_phase_with_live_worker(mocker) -> None:
    from jailbee import background

    mocker.patch.object(background, "worker_alive", return_value=True)
    assert background.clearable(background.PHASE_CLONING, 1234) is False


def test_job_label_terminal_phase_is_the_bare_phase(mocker) -> None:
    from jailbee import background

    mocker.patch.object(background, "worker_alive", return_value=False)
    assert background.job_label(background.PHASE_FAILED, 1234) == "failed"


def test_job_label_names_the_phase_a_dead_worker_died_in(mocker) -> None:
    from jailbee import background

    mocker.patch.object(background, "worker_alive", return_value=False)
    assert background.job_label(background.PHASE_CLONING, 1234) == "cloning (dead)"


def test_job_label_live_worker_is_the_bare_phase(mocker) -> None:
    from jailbee import background

    mocker.patch.object(background, "worker_alive", return_value=True)
    assert background.job_label(background.PHASE_CLONING, 1234) == "cloning"


def test_job_label_live_destroy_job_in_starting_renders_destroying(mocker) -> None:
    from jailbee import background
    from jailbee.db.models import JOB_DESTROY

    mocker.patch.object(background, "worker_alive", return_value=True)
    assert background.job_label(background.PHASE_STARTING, 1234, kind=JOB_DESTROY) == "destroying"


def test_job_label_dead_destroy_job_in_starting_keeps_worker_gone_suffix(mocker) -> None:
    """A dead destroy job must not be hidden behind the friendlier name."""
    from jailbee import background
    from jailbee.db.models import JOB_DESTROY

    mocker.patch.object(background, "worker_alive", return_value=False)
    assert (
        background.job_label(background.PHASE_STARTING, 1234, kind=JOB_DESTROY) == "starting (dead)"
    )


def test_job_label_create_job_in_starting_is_unaffected_by_kind(mocker) -> None:
    from jailbee import background
    from jailbee.db.models import JOB_CREATE

    mocker.patch.object(background, "worker_alive", return_value=True)
    assert background.job_label(background.PHASE_STARTING, 1234, kind=JOB_CREATE) == "starting"


def test_job_label_dead_autostart_job_keeps_the_worker_gone_suffix(mocker) -> None:
    """Same rule as `destroying`: the friendlier form is only for a live
    worker, so an orphaned supervisor still says where it stopped."""
    from jailbee import background
    from jailbee.db.models import JOB_AUTOSTART

    mocker.patch.object(background, "worker_alive", return_value=False)
    assert background.job_label("deps", 1234, kind=JOB_AUTOSTART) == "deps (dead)"


def test_job_label_failed_autostart_job_is_the_bare_phase(mocker) -> None:
    from jailbee import background
    from jailbee.db.models import JOB_AUTOSTART

    mocker.patch.object(background, "worker_alive", return_value=True)
    assert background.job_label(background.PHASE_FAILED, 1234, kind=JOB_AUTOSTART) == "failed"


def test_attachable_create_and_boot_only_from_the_autostart_phase() -> None:
    """`attachable` replaced two inlined set memberships — a create or a boot
    must still be unattachable before its container is up."""
    from jailbee import background
    from jailbee.db.models import JOB_BOOT, JOB_CREATE

    for kind in (JOB_CREATE, JOB_BOOT):
        assert background.attachable(kind, background.PHASE_AUTOSTART) is True
        assert background.attachable(kind, background.PHASE_STARTING) is False
        assert background.attachable(kind, background.PHASE_CLONING) is False


def test_attachable_is_false_for_a_destroy_in_any_phase() -> None:
    """Waiting a destroy out is all a caller can do."""
    from jailbee import background
    from jailbee.db.models import JOB_DESTROY

    assert background.attachable(JOB_DESTROY, background.PHASE_AUTOSTART) is False
    assert background.attachable(JOB_DESTROY, background.PHASE_DELETING) is False


def test_attachable_is_false_for_an_unknown_kind() -> None:
    """A row written by a newer jailbee must not unlock an attach by accident."""
    from jailbee import background

    assert background.attachable("something-new", background.PHASE_AUTOSTART) is False


def test_job_label_or_empty_is_empty_for_no_job() -> None:
    from jailbee import background

    assert background.job_label_or_empty(None, None) == ""


def test_job_label_or_empty_returns_bare_phase_for_pidless_row() -> None:
    """Only reachable from a hand-built ContainerInfo; every populated row
    has a non-null pid."""
    from jailbee import background

    assert background.job_label_or_empty(background.PHASE_CLONING, None) == "cloning"


def test_job_label_or_empty_delegates_to_job_label(mocker) -> None:
    from jailbee import background

    mocker.patch.object(background, "worker_alive", return_value=False)
    assert background.job_label_or_empty(background.PHASE_CLONING, 1234) == "cloning (dead)"


def _seed(session, name: str, *, phase: str, pid: int = 1234) -> None:
    from jailbee import background

    now = datetime(2026, 7, 28, 12, 0, tzinfo=UTC)
    background.start_job(
        session,
        container_name=name,
        container_prefix="sampleapp",
        branch=None,
        pid=pid,
        log_path="/l",
        now=now,
    )
    if phase == background.PHASE_FAILED:
        background.fail_job(session, name, "boom", now=now)
    elif phase != background.PHASE_STARTING:
        background.set_phase(session, name, phase, now=now)


def test_clear_job_deletes_a_failed_row_and_reports_failed(mocker) -> None:
    from jailbee import background
    from jailbee.db.models import BackgroundJob

    mocker.patch.object(background, "worker_alive", return_value=True)
    engine = _engine()
    with Session(engine) as s:
        _seed(s, "c", phase=background.PHASE_FAILED)
        outcome = background.clear_job(s, "c")
        assert s.get(BackgroundJob, "c") is None
    assert outcome.cleared is True
    assert outcome.reason == "failed"
    assert outcome.kind == "create"
    assert outcome.phase == background.PHASE_FAILED


def test_clear_job_deletes_a_stale_row_and_reports_the_last_phase(mocker) -> None:
    from jailbee import background
    from jailbee.db.models import BackgroundJob

    mocker.patch.object(background, "worker_alive", return_value=False)
    engine = _engine()
    with Session(engine) as s:
        _seed(s, "c", phase=background.PHASE_CLONING, pid=999)
        outcome = background.clear_job(s, "c")
        assert s.get(BackgroundJob, "c") is None
    assert outcome.cleared is True
    assert outcome.reason == "stale"
    assert outcome.phase == background.PHASE_CLONING
    assert outcome.pid == 999


def test_clear_job_refuses_a_live_job_and_keeps_the_row(mocker) -> None:
    from jailbee import background
    from jailbee.db.models import BackgroundJob

    mocker.patch.object(background, "worker_alive", return_value=True)
    engine = _engine()
    with Session(engine) as s:
        _seed(s, "c", phase=background.PHASE_CLONING, pid=4242)
        outcome = background.clear_job(s, "c")
        assert s.get(BackgroundJob, "c") is not None
    assert outcome.cleared is False
    assert outcome.reason == "running"
    assert outcome.phase == background.PHASE_CLONING
    assert outcome.pid == 4242


def test_clear_job_on_unknown_name_reports_missing() -> None:
    from jailbee import background

    engine = _engine()
    with Session(engine) as s:
        outcome = background.clear_job(s, "nope")
    assert outcome.cleared is False
    assert outcome.reason == "missing"
    assert outcome.kind is None


def test_list_all_jobs_crosses_repo_prefixes() -> None:
    from jailbee import background

    engine = _engine()
    now = datetime(2026, 7, 28, 12, 0, tzinfo=UTC)
    with Session(engine) as s:
        for prefix, name in (("alpha", "alpha-a"), ("beta", "beta-b")):
            background.start_job(
                s,
                container_name=name,
                container_prefix=prefix,
                branch=None,
                pid=1,
                log_path="/l",
                now=now,
            )
        assert set(background.list_all_jobs(s)) == {"alpha-a", "beta-b"}
        assert set(background.list_jobs(s, "alpha")) == {"alpha-a"}


def test_op_to_job_round_trip_preserves_assume_yes():
    """Guards the known trap: a field added to only one side is silently lost."""
    from jailbee.background import job_to_opts, op_to_job
    from jailbee.lifecycle import NewContainerOptions

    opts = NewContainerOptions(
        container_branch="feature",
        name=None,
        network="strict",
        memory="4GiB",
        cpu=2,
        from_base="base",
        clone=True,
        assume_yes=True,
    )

    job = op_to_job(opts, container_name="p-feature", log_path="/tmp/l.log")
    restored, _name, _log = job_to_opts(job)

    assert restored.assume_yes is True


@pytest.mark.parametrize("memory", [None, "8GiB"])
def test_op_to_job_round_trip_preserves_every_field(memory):
    """Structural guard: no NewContainerOptions field may be dropped."""
    import dataclasses
    import json
    from pathlib import Path

    from jailbee.background import job_to_opts, op_to_job
    from jailbee.lifecycle import NewContainerOptions

    opts = NewContainerOptions(
        container_branch="feature",
        name="p-feature",
        network="loose",
        memory=memory,
        cpu=4,
        from_base="base",
        clone=True,
        autostart=False,
        mirror_endpoint=("10.0.0.1", 5000),
        mirror_ca_path=Path("/tmp/ca.crt"),
        litellm_payload={"json": {"version": 1}, "keys": {"default": "/host/default/master.key"}},
        base="main",
        mount=False,
        base_branch_label="main",
        pr=42,
        untrusted_head=True,
        clone_commit="a" * 40,
        fork_of="p-source",
        assume_yes=True,
        # Non-default values on purpose: a dropped field whose default happens
        # to equal the value would sail through the loop below.
        approved_autostart_ref="refs/heads/feature",
        autofetch_done=True,
        credential_group="personal",
    )

    job = op_to_job(opts, container_name="p-feature", log_path="/tmp/l.log")
    assert job["opts"]["litellm_payload"]["keys"] == {"default": "/host/default/master.key"}
    assert "sk-jb-" not in json.dumps(job)
    restored, _name, _log = job_to_opts(json.loads(json.dumps(job)))

    for f in dataclasses.fields(NewContainerOptions):
        assert getattr(restored, f.name) == getattr(opts, f.name), f.name


def test_job_to_opts_tolerates_a_job_file_without_assume_yes():
    """A job written by an older gie must still load after upgrade."""
    from jailbee.background import job_to_opts, op_to_job
    from jailbee.lifecycle import NewContainerOptions

    opts = NewContainerOptions(
        container_branch="feature",
        name=None,
        network="strict",
        memory="4GiB",
        cpu=2,
        from_base="base",
        clone=True,
    )
    job = op_to_job(opts, container_name="p-feature", log_path="/tmp/l.log")
    del job["opts"]["assume_yes"]
    del job["opts"]["approved_autostart_ref"]
    del job["opts"]["untrusted_head"]
    del job["opts"]["autofetch_done"]
    del job["opts"]["litellm_payload"]

    restored, _name, _log = job_to_opts(job)

    assert restored.assume_yes is False
    assert restored.approved_autostart_ref is None
    assert restored.untrusted_head is False
    # False, so that worker does its own fetch: the gie that wrote this job file
    # had no foreground pre-flight to do it.
    assert restored.autofetch_done is False


def test_fork_of_round_trips():
    from jailbee.background import job_to_opts, op_to_job
    from jailbee.lifecycle import NewContainerOptions

    opts = NewContainerOptions(
        container_branch="feature",
        name=None,
        network="strict",
        memory="4GiB",
        cpu=2,
        from_base="base",
        clone=True,
        fork_of="myrepo-src",
        warm_paths=["*/build"],
    )
    job = op_to_job(opts, container_name="p-feature", log_path="/tmp/l.log")
    restored, _name, _log = job_to_opts(job)
    assert restored.fork_of == "myrepo-src"
    assert restored.warm_paths == ["*/build"]
    del job["opts"]["warm_paths"]
    assert job_to_opts(job)[0].warm_paths is None


def test_job_without_fork_of_key_reads_none():
    from jailbee.background import job_to_opts, op_to_job
    from jailbee.lifecycle import NewContainerOptions

    opts = NewContainerOptions(
        container_branch="feature",
        name=None,
        network="strict",
        memory="4GiB",
        cpu=2,
        from_base="base",
        clone=True,
    )
    job = op_to_job(opts, container_name="p-feature", log_path="/tmp/l.log")
    del job["opts"]["fork_of"]
    restored, _name, _log = job_to_opts(job)
    assert restored.fork_of is None


def test_inherited_labels_job_round_trip_and_old_file():
    from jailbee.background import job_to_opts, op_to_job
    from jailbee.lifecycle import NewContainerOptions

    labels = {"user.jailbee.pr": "4", "user.jailbee.pr_adopted": "1"}
    opts = NewContainerOptions(
        container_branch="x",
        name=None,
        network="strict",
        memory=None,
        cpu=2,
        from_base="base",
        clone=True,
        inherited_labels=labels,
    )
    job = op_to_job(opts, container_name="c", log_path="/tmp/l")
    assert job_to_opts(job)[0].inherited_labels == labels
    del job["opts"]["inherited_labels"]
    assert job_to_opts(job)[0].inherited_labels is None


def test_credential_group_survives_the_job_round_trip():
    from jailbee.background import job_to_opts, op_to_job
    from jailbee.lifecycle import NewContainerOptions

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="4GiB",
        cpu=2,
        from_base="base",
        clone=True,
        credential_group="personal",
    )
    job = op_to_job(opts, container_name="myrepo-feat-x", log_path="/tmp/l")
    assert job["opts"]["credential_group"] == "personal"
    assert "claude_group" not in job["opts"]
    back, _, _ = job_to_opts(job)
    assert back.credential_group == "personal"


def test_storage_pool_survives_the_job_round_trip():
    from jailbee.background import job_to_opts, op_to_job
    from jailbee.lifecycle import NewContainerOptions

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="4GiB",
        cpu=2,
        from_base="base",
        clone=True,
        storage_pool="cow",
    )
    job = op_to_job(opts, container_name="myrepo-feat-x", log_path="/tmp/l")
    assert job["opts"]["storage_pool"] == "cow"
    back, _, _ = job_to_opts(job)
    assert back.storage_pool == "cow"


def test_job_file_without_storage_pool_loads_as_none():
    """An in-flight background `jailbee new` written before the key existed."""
    from jailbee.background import job_to_opts, op_to_job
    from jailbee.lifecycle import NewContainerOptions

    opts = NewContainerOptions(
        container_branch="feat/x",
        name=None,
        network="strict",
        memory="4GiB",
        cpu=2,
        from_base="base",
        clone=True,
    )
    job = op_to_job(opts, container_name="myrepo-feat-x", log_path="/tmp/l")
    del job["opts"]["storage_pool"]
    back, _, _ = job_to_opts(job)
    assert back.storage_pool is None


def test_legacy_claude_group_key_loads_into_credential_group():
    """An in-flight background `jailbee new` written before the rename must
    still load its group."""
    from jailbee.background import job_to_opts, op_to_job
    from jailbee.lifecycle import NewContainerOptions

    job = op_to_job(
        NewContainerOptions(
            container_branch="feat/x",
            name=None,
            network="strict",
            memory="4GiB",
            cpu=2,
            from_base="base",
            clone=True,
        ),
        container_name="myrepo-feat-x",
        log_path="/tmp/l",
    )
    del job["opts"]["credential_group"]
    job["opts"]["claude_group"] = "legacy"
    back, _, _ = job_to_opts(job)
    assert back.credential_group == "legacy"


def test_a_job_carrying_both_group_keys_follows_the_new_one():
    """A malformed file with both spellings resolves to the canonical value."""
    from jailbee.background import job_to_opts, op_to_job
    from jailbee.lifecycle import NewContainerOptions

    job = op_to_job(
        NewContainerOptions(
            container_branch="feat/x",
            name=None,
            network="strict",
            memory="4GiB",
            cpu=2,
            from_base="base",
            clone=True,
        ),
        container_name="myrepo-feat-x",
        log_path="/tmp/l",
    )
    job["opts"]["credential_group"] = "new"
    job["opts"]["claude_group"] = "old"
    back, _, _ = job_to_opts(job)
    assert back.credential_group == "new"


def test_credential_group_defaults_to_none_for_an_older_job_file():
    """An in-flight background `jailbee new` must survive an upgrade."""
    from jailbee.background import job_to_opts, op_to_job
    from jailbee.lifecycle import NewContainerOptions

    job = op_to_job(
        NewContainerOptions(
            container_branch="feat/x",
            name=None,
            network="strict",
            memory="4GiB",
            cpu=2,
            from_base="base",
            clone=True,
        ),
        container_name="myrepo-feat-x",
        log_path="/tmp/l",
    )
    del job["opts"]["credential_group"]
    back, _, _ = job_to_opts(job)
    assert back.credential_group is None


def _claim(s, pid: int) -> bool:
    from jailbee import background
    from jailbee.db.models import JOB_STOP

    return background.claim_job(
        s,
        container_name="c",
        container_prefix="sampleapp",
        pid=pid,
        phase=background.PHASE_STOPPING,
        now=datetime(2026, 6, 3, 12, 0, tzinfo=UTC),
        op_kind=JOB_STOP,
    )


def test_claim_job_writes_a_stop_row_and_release_deletes_it() -> None:
    from jailbee import background
    from jailbee.db.models import JOB_STOP, BackgroundJob

    engine = _engine()
    with Session(engine) as s:
        assert _claim(s, 4242)
        row = s.get(BackgroundJob, "c")
        assert row is not None
        assert (row.op_kind, row.phase, row.pid) == (JOB_STOP, background.PHASE_STOPPING, 4242)
        background.release_job(s, "c", 4242)
        assert s.get(BackgroundJob, "c") is None


def test_claim_job_leaves_a_live_job_alone(mocker) -> None:
    """Overwriting a live worker's row would hide it from every view.

    Mutation: claim unconditionally and the boot row is replaced.
    """
    from jailbee import background
    from jailbee.db.models import JOB_BOOT, BackgroundJob

    engine = _engine()
    mocker.patch("jailbee.background.worker_alive", return_value=True)
    with Session(engine) as s:
        background.start_job(
            s,
            container_name="c",
            container_prefix="sampleapp",
            branch=None,
            pid=7,
            log_path="/l",
            now=datetime(2026, 6, 3, 12, 0, tzinfo=UTC),
            op_kind=JOB_BOOT,
        )
        assert not _claim(s, 4242)
        background.release_job(s, "c", 4242)
        row = s.get(BackgroundJob, "c")
        assert row is not None and row.op_kind == JOB_BOOT


def test_claim_job_keeps_a_failed_create_row() -> None:
    """A failed create's row is the only record the setup never finished.

    Mutation: replace any clearable row and the stop's release deletes it.
    """
    from jailbee import background
    from jailbee.db.models import JOB_CREATE, BackgroundJob

    engine = _engine()
    with Session(engine) as s:
        background.start_job(
            s,
            container_name="c",
            container_prefix="sampleapp",
            branch=None,
            pid=7,
            log_path="/l",
            now=datetime(2026, 6, 3, 12, 0, tzinfo=UTC),
        )
        background.fail_job(s, "c", "clone failed", now=datetime(2026, 6, 3, 12, 1, tzinfo=UTC))
        assert not _claim(s, 4242)
        background.release_job(s, "c", 4242)
        row = s.get(BackgroundJob, "c")
        assert row is not None and row.op_kind == JOB_CREATE
        assert row.phase == background.PHASE_FAILED


def test_claim_job_replaces_a_killed_stop(mocker) -> None:
    from jailbee.db.models import BackgroundJob

    engine = _engine()
    mocker.patch("jailbee.background.worker_alive", return_value=False)
    with Session(engine) as s:
        assert _claim(s, 7)
        assert _claim(s, 4242)
        row = s.get(BackgroundJob, "c")
        assert row is not None and row.pid == 4242


def _prompt_opts(**kw):
    from jailbee.lifecycle import NewContainerOptions

    return NewContainerOptions(
        container_branch="b",
        name=None,
        network="strict",
        memory=None,
        cpu=2,
        from_base="img",
        clone=True,
        **kw,
    )


@pytest.mark.parametrize("services", [None, [], ["web"]])
def test_job_codec_round_trips_autostart_services(services):
    from jailbee.background import job_to_opts, op_to_job

    opts = _prompt_opts(autostart_services=services)
    job = op_to_job(opts, container_name="c", log_path="/l")
    restored, _, _ = job_to_opts(job)
    assert restored.autostart_services == services


def test_old_job_without_service_selection_defaults_to_none():
    from jailbee.background import job_to_opts, op_to_job

    job = op_to_job(_prompt_opts(), container_name="c", log_path="/l")
    del job["opts"]["autostart_services"]
    restored, _, _ = job_to_opts(job)
    assert restored.autostart_services is None


def test_job_codec_round_trips_initial_prompt():
    import json

    from jailbee.background import job_to_opts, op_to_job

    opts = _prompt_opts(initial_prompt='do "x"\n')
    job = json.loads(json.dumps(op_to_job(opts, container_name="c", log_path="/l")))
    back, _, _ = job_to_opts(job)
    assert back.initial_prompt == 'do "x"\n'


def test_job_without_initial_prompt_key_reads_none():
    from jailbee.background import job_to_opts, op_to_job

    job = op_to_job(_prompt_opts(initial_prompt="x"), container_name="c", log_path="/l")
    del job["opts"]["initial_prompt"]
    back, _, _ = job_to_opts(job)
    assert back.initial_prompt is None


def test_track_job_with_no_engine_is_a_no_op() -> None:
    from jailbee.background import track_job

    calls: list[object] = []

    def work(session: Session) -> None:
        calls.append(session)

    track_job(None, work, "record the thing")
    assert calls == []


def test_track_job_swallows_a_raising_work_and_warns_with_what(capsys) -> None:
    from jailbee.background import track_job

    def work(session: Session) -> None:
        raise RuntimeError("boom")

    track_job(_engine(), work, "record the frobnicated row")  # must not raise

    out = capsys.readouterr()
    assert "record the frobnicated row" in out.out + out.err
    assert "boom" in out.out + out.err


def test_job_engine_returns_none_and_warns_when_get_engine_raises(mocker, capsys) -> None:
    from jailbee.background import job_engine

    mocker.patch("jailbee.db.get_engine", side_effect=RuntimeError("no state dir"))

    assert job_engine() is None

    out = capsys.readouterr()
    assert "Job tracking unavailable" in out.out + out.err
    assert "no state dir" in out.out + out.err


def test_codec_roundtrips_spawned_by_and_rights():
    import json

    from jailbee.background import job_to_opts, op_to_job
    from jailbee.orchestration.grant import ChildRights

    rights = ChildRights(mounts=("data",), loose=True, egress=("example.com",))
    opts = _prompt_opts(spawned_by="myrepo-orch", rights=rights)
    job = json.loads(json.dumps(op_to_job(opts, container_name="c", log_path="/l")))
    back, _, _ = job_to_opts(job)
    assert back.spawned_by == "myrepo-orch"
    assert back.rights == rights


def test_job_without_child_keys_reads_none():
    from jailbee.background import job_to_opts, op_to_job

    job = op_to_job(_prompt_opts(), container_name="c", log_path="/l")
    del job["opts"]["spawned_by"], job["opts"]["rights"]
    back, _, _ = job_to_opts(job)
    assert back.spawned_by is None and back.rights is None


def test_job_round_trip_keeps_on_done():
    import json

    from jailbee.background import job_to_opts, op_to_job

    job = json.loads(
        json.dumps(op_to_job(_prompt_opts(on_done="keep"), container_name="c", log_path="/l"))
    )
    back, _, _ = job_to_opts(job)
    assert back.on_done == "keep"


def test_codec_roundtrips_runner():
    import json

    from jailbee.background import job_to_opts, op_to_job
    from jailbee.orchestration.runner import Runner

    runner = Runner(agent="claude-jb", profile="grok", model="opus")
    job = json.loads(
        json.dumps(op_to_job(_prompt_opts(runner=runner), container_name="c", log_path="/l"))
    )
    back, _, _ = job_to_opts(job)
    assert back.runner == runner


def test_job_without_runner_key_reads_none():
    from jailbee.background import job_to_opts, op_to_job

    job = op_to_job(_prompt_opts(), container_name="c", log_path="/l")
    del job["opts"]["runner"]
    back, _, _ = job_to_opts(job)
    assert back.runner is None


# --- liveness: zombies and reused pids (#210) ---------------------------------

_CLK_TCK = os.sysconf("SC_CLK_TCK")  # the unit /proc/<pid>/stat counts starttime in
_BTIME = 1_794_215_551  # a realistic /proc/stat; liveness never reads it


def _fake_proc(root, pid: int, *, state: str, start_ticks: int, comm: str = "python3") -> None:
    """A /proc tree with one process, in the kernel's own `stat` layout.

    ``comm`` may hold spaces and parentheses (the kernel does not escape it),
    which is why the state is read after the *last* ``)``.
    """

    (root / str(pid)).mkdir(parents=True)
    fields = [state, "1", str(pid), str(pid), "0", "-1", "4194304", *["0"] * 12]
    fields += [str(start_ticks), "18210816", "1853", *["0"] * 30]
    (root / str(pid) / "stat").write_text(f"{pid} ({comm}) {' '.join(fields)}\n")
    (root / "stat").write_text(
        "cpu  1 2 3 4 5 6 7 0 0 0\nintr 0\nctxt 1\n"
        f"btime {_BTIME}\nprocesses 4\nprocs_running 1\nprocs_blocked 0\n"
    )


def _at(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, UTC)


def test_worker_alive_reads_a_zombie_as_dead(tmp_path) -> None:
    """A worker that exited but was never reaped still answers signal 0."""
    import os

    from jailbee import background

    pid = os.getpid()
    _fake_proc(tmp_path, pid, state="Z", start_ticks=500, comm="jailbee (worker) x")
    assert background.worker_alive(pid, proc_root=tmp_path) is False


def test_worker_alive_keeps_the_recorded_worker_alive(tmp_path) -> None:
    import os

    from jailbee import background

    pid = os.getpid()
    _fake_proc(tmp_path, pid, state="S", start_ticks=500, comm="jailbee (worker) x")
    assert background.worker_alive(pid, pid_start=500, proc_root=tmp_path) is True


def test_worker_alive_reads_a_reused_pid_as_dead(tmp_path) -> None:
    """The pid now names a process that started at another tick than the worker."""
    import os

    from jailbee import background

    pid = os.getpid()
    _fake_proc(tmp_path, pid, state="S", start_ticks=3600 * _CLK_TCK)
    assert background.worker_alive(pid, pid_start=60 * _CLK_TCK, proc_root=tmp_path) is False


def test_worker_alive_assumes_no_reuse_without_a_recorded_start(tmp_path) -> None:
    """A row from before `pid_start` existed: only positive evidence kills it."""
    import os

    from jailbee import background

    pid = os.getpid()
    _fake_proc(tmp_path, pid, state="S", start_ticks=3600 * _CLK_TCK)
    assert background.worker_alive(pid, pid_start=None, proc_root=tmp_path) is True


def test_worker_alive_falls_back_to_the_signal_probe_without_proc(tmp_path) -> None:
    """No /proc (macOS, a restricted mount): the signal answer stands."""
    import os

    from jailbee import background

    assert background.worker_alive(os.getpid(), pid_start=1, proc_root=tmp_path) is True


def test_start_job_records_the_workers_kernel_start() -> None:
    import os

    from jailbee import background

    engine = _engine()
    with Session(engine) as s:
        background.start_job(
            s,
            container_name="sampleapp-a",
            container_prefix="sampleapp",
            branch=None,
            pid=os.getpid(),
            log_path="/tmp/x.log",
            now=datetime.now(UTC),
        )
        row = background.get_job(s, "sampleapp-a")
        assert row is not None
        stat = Path(f"/proc/{os.getpid()}/stat").read_text()
        assert row.pid_start == int(stat.rpartition(")")[2].split()[19])


def test_a_live_worker_survives_a_wall_clock_step() -> None:
    """The row's time says the worker began years ago (an NTP step, a VM
    resume): the kernel's start ticks still match, so it stays alive."""
    import os

    from jailbee import background

    engine = _engine()
    with Session(engine) as s:
        background.start_job(
            s,
            container_name="sampleapp-a",
            container_prefix="sampleapp",
            branch=None,
            pid=os.getpid(),
            log_path="/tmp/x.log",
            now=datetime(2020, 1, 1, tzinfo=UTC),
        )
        rows = background.list_jobs(s, "sampleapp")
        assert rows["sampleapp-a"].observed_live is True
        assert background.clear_job(s, "sampleapp-a").reason == "running"


def test_clear_job_clears_a_row_whose_pid_was_reused() -> None:
    """End to end on the real /proc: the row recorded another process's start
    for this pid, so the process holding it now is not the worker."""
    import os

    from jailbee import background

    engine = _engine()
    with Session(engine) as s:
        background.start_job(
            s,
            container_name="sampleapp-a",
            container_prefix="sampleapp",
            branch=None,
            pid=os.getpid(),
            log_path="/tmp/x.log",
            now=datetime.now(UTC),
        )
        row = background.get_job(s, "sampleapp-a")
        assert row is not None and row.pid_start is not None
        row.pid_start -= 1  # the recorded worker started one tick earlier
        s.add(row)
        s.commit()
        rows = background.list_jobs(s, "sampleapp")
        assert rows["sampleapp-a"].observed_live is False
        outcome = background.clear_job(s, "sampleapp-a")
    assert outcome.cleared is True
    assert outcome.reason == "stale"


def test_a_fresh_row_for_this_process_reads_alive() -> None:
    import os

    from jailbee import background

    engine = _engine()
    with Session(engine) as s:
        background.start_job(
            s,
            container_name="sampleapp-a",
            container_prefix="sampleapp",
            branch=None,
            pid=os.getpid(),
            log_path="/tmp/x.log",
            now=datetime.now(UTC),
        )
        rows = background.list_jobs(s, "sampleapp")
        assert rows["sampleapp-a"].observed_live is True
        assert background.clear_job(s, "sampleapp-a").reason == "running"
