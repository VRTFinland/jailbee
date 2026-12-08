"""Host-side tracking + job marshalling for detached `jailbee new` operations.

State lives in the `background_op` SQLite table (see db/models.py), whose
rows this module calls *jobs*. This is the only place outside db/ that
touches that schema. It also (de)serialises `NewContainerOptions` for the
worker's job file, and `AutostartJob` for the detached autostart
supervisor's.

**Both ends of every codec, always.** A field added to `op_to_job` but not
`job_to_opts` — or to `autostart_job_to_dict` but not
`dict_to_autostart_job` — is dropped in silence: the worker simply runs
with the default, and nothing fails. Whenever `NewContainerOptions` or
`AutostartJob` grows a field, change both functions in the same edit.
"""

from __future__ import annotations

import os
import select as io_select
import signal
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol

from sqlmodel import Session, select

from jailbee.db.models import JOB_AUTOSTART as JOB_AUTOSTART
from jailbee.db.models import JOB_BOOT as JOB_BOOT
from jailbee.db.models import JOB_CREATE as JOB_CREATE
from jailbee.db.models import JOB_DESTROY as JOB_DESTROY
from jailbee.db.models import JOB_STOP as JOB_STOP
from jailbee.db.models import BackgroundJob

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.engine import Engine

    from jailbee.config import Autostart
    from jailbee.config.models_agents import AutostartStep
    from jailbee.lifecycle import NewContainerOptions

PHASE_STARTING = "starting"
PHASE_CREATING = "creating"
PHASE_CLONING = "cloning"
PHASE_WARMING = "warming"
PHASE_AUTOSTART = "autostart"
PHASE_STOPPING = "stopping"
PHASE_DELETING = "deleting"
PHASE_FAILED = "failed"

TERMINAL_PHASES = frozenset({PHASE_FAILED})

# Appended by `job_label` to a working phase whose worker has vanished. Kept
# short: the label is a table cell in `jailbee ls`, `jailbee job ls` and the
# dashboards, and the suffix is what renderers test for a dead row.
DEAD_SUFFIX = " (dead)"

# Phases at which the container is already `incus start`ed and can be attached
# to (shell/tmux) without waiting for the whole op to finish. A create starts
# the container before the clone, so by the autostart phase it's running and
# its repo is in place; a boot reaches this phase once the container is back
# up. Either way the autostart steps run as tmux windows the user may actually
# want to watch appear live.
ATTACHABLE_CREATE_PHASES = frozenset({PHASE_AUTOSTART})

# Op kinds whose container survives the op, so the phases above mean
# "attachable". A destroy is the exception: waiting it out is all a caller can
# do.
ATTACHABLE_OP_KINDS = frozenset({JOB_CREATE, JOB_BOOT, JOB_AUTOSTART})


def attachable(kind: str, phase: str) -> bool:
    """Whether a container carrying this job may be attached to.

    Single source of truth for the attach guards. A create or a boot is
    attachable only from the autostart phase onward; an autostart job is
    attachable always — the container is up by construction, since the
    supervisor only exists once the blocking stages handed the session over.
    """
    if kind == JOB_AUTOSTART:
        return True
    if kind not in ATTACHABLE_OP_KINDS:
        return False
    return phase in ATTACHABLE_CREATE_PHASES


@dataclass(frozen=True)
class ClearOutcome:
    """Result of a guarded `clear_job` call.

    ``reason`` explains what happened, so callers phrase their own message:
    ``failed``/``stale`` mean the row was deleted (terminal phase / worker
    gone), ``running`` means it was kept, ``missing`` means there was no row.
    """

    cleared: bool
    reason: Literal["failed", "stale", "running", "missing"]
    kind: str | None = None
    phase: str | None = None
    pid: int | None = None


def clearable(
    phase: str,
    pid: int,
    *,
    live: bool | None = None,
    pid_start: int | None = None,
) -> bool:
    """True when a job row is safe to delete: it reached a terminal phase, or
    its worker process is gone. Single source of truth for "this job is dead"
    — used by the attach guards, `jailbee job clear` and the dashboard action.

    Snapshot readers pass ``live`` from the same observation as the phase;
    commands acting on a current row omit it to probe the worker now, and
    pass the row's ``pid_start`` so a recycled pid is not mistaken for the
    worker (:func:`worker_alive`).
    """
    if phase in TERMINAL_PHASES:
        return True
    return not (worker_alive(pid, pid_start=pid_start) if live is None else live)


class JobRecord(Protocol):
    """What :func:`row_clearable` reads: a job row or a detached copy of one."""

    @property
    def phase(self) -> str: ...
    @property
    def pid(self) -> int: ...
    @property
    def pid_start(self) -> int | None: ...


def row_clearable(row: JobRecord) -> bool:
    """:func:`clearable` for a current row, probing its worker now."""
    return clearable(row.phase, row.pid, pid_start=row.pid_start)


def job_label(phase: str, pid: int, *, kind: str | None = None, live: bool | None = None) -> str:
    """Plain-text label for a job's state.

    A terminal phase speaks for itself. A working phase whose worker has
    vanished gains :data:`DEAD_SUFFIX` — keeping the phase, so the label
    says where progress stopped. Single source of truth for every renderer:
    the `jailbee ls` JOB column, its `--json` value, and `jailbee job ls`'s PHASE.

    ``kind`` lets a live `destroy`-kind job in the `starting` phase render as
    the more legible ``"destroying"`` — but only while its worker is alive;
    a dead destroy job still reads ``"starting (dead)"`` so a vanished
    worker is never hidden behind the friendlier name. This label is text
    only — callers must use :func:`clearable` (not a comparison against this
    label) to decide whether a job is dead, since a live destroy job's label
    now legitimately differs from its bare phase.

    An `autostart`-kind row renders as ``autostart:<stage>``: its phase is
    the stage name the supervisor is on, which means nothing on its own.
    Same ordering rule as ``destroying`` — only a live worker gets the
    friendlier form, so ``deps (dead)`` still surfaces a dead one.
    """
    if phase in TERMINAL_PHASES:
        return phase
    if clearable(phase, pid, live=live):
        return f"{phase}{DEAD_SUFFIX}"
    if kind == JOB_AUTOSTART:
        return f"autostart:{phase}"
    if kind == JOB_DESTROY and phase == PHASE_STARTING:
        return "destroying"
    return phase


def job_label_or_empty(
    phase: str | None,
    pid: int | None,
    *,
    kind: str | None = None,
    live: bool | None = None,
) -> str:
    """`job_label` for a container's optional job fields: "" when there is no
    job at all, and the bare phase for a row that somehow carries no pid
    (only reachable from a hand-built ContainerInfo — every populated row has
    a non-null pid)."""
    if phase is None:
        return ""
    if pid is None:
        return phase
    return job_label(phase, pid, kind=kind, live=live)


def get_job(session: Session, container_name: str) -> BackgroundJob | None:
    """The tracking row for one container, or None.

    Read-only counterpart to the mutators below, for callers that must inspect
    a row (its kind, its phase) before deciding what to do with it. Takes the
    full container name — `lifecycle.lookup_background_job` is the variant
    that resolves a user-typed short name.
    """
    return session.get(BackgroundJob, container_name)


def start_job(
    session: Session,
    *,
    container_name: str,
    container_prefix: str,
    branch: str | None,
    pid: int,
    log_path: str,
    now: datetime,
    op_kind: str = JOB_CREATE,
    spawned_by: str | None = None,
) -> None:
    """Insert (or replace) the tracking row for a freshly-spawned worker.

    The worker's kernel start time is read now, while it runs, so a later
    reader can tell it from a process that inherits its pid.
    """
    pid_start = process_start_ticks(pid)
    row = session.get(BackgroundJob, container_name)
    if row is None:
        row = BackgroundJob(
            container_name=container_name,
            container_prefix=container_prefix,
            branch=branch,
            phase=PHASE_STARTING,
            pid=pid,
            pid_start=pid_start,
            log_path=log_path,
            error_msg=None,
            op_kind=op_kind,
            spawned_by=spawned_by,
            started_at=now,
            updated_at=now,
        )
    else:
        row.container_prefix = container_prefix
        row.branch = branch
        row.phase = PHASE_STARTING
        row.pid = pid
        row.pid_start = pid_start
        row.log_path = log_path
        row.error_msg = None
        row.op_kind = op_kind
        row.spawned_by = spawned_by
        row.started_at = now
        row.updated_at = now
    session.add(row)
    session.commit()


def claim_job(
    session: Session,
    *,
    container_name: str,
    container_prefix: str,
    pid: int,
    phase: str,
    now: datetime,
    op_kind: str,
) -> bool:
    """Record a short-lived op run by ``pid`` itself, unless a live job holds the row.

    For an op with no detached worker (a `jailbee stop`), whose row exists only
    so every view can say what is happening. One row per container, so any
    other row is left alone: a live one belongs to a worker still writing to
    the container, and a failed or dead one is the only record that, say, a
    create never finished — the release afterwards would delete it. Only a
    dead row of the same kind (a stop that was killed) is replaced. Returns
    whether the row is now ours.
    """
    from sqlalchemy import text

    session.execute(text("BEGIN IMMEDIATE"))
    row = session.get(BackgroundJob, container_name)
    if row is not None and not (row.op_kind == op_kind and row_clearable(row)):
        session.rollback()
        return False
    start_job(
        session,
        container_name=container_name,
        container_prefix=container_prefix,
        branch=None,
        pid=pid,
        log_path="",
        now=now,
        op_kind=op_kind,
    )
    set_phase(session, container_name, phase, now=now)
    return True


def release_job(session: Session, container_name: str, pid: int) -> None:
    """Delete the row :func:`claim_job` wrote, unless another op has replaced it since."""
    row = session.get(BackgroundJob, container_name)
    if row is not None and row.pid == pid:
        session.delete(row)
        session.commit()


def adopt_autostart(session: Session, container_name: str, *, now: datetime) -> None:
    """Re-kind a live worker's row as the autostart supervision it has become.

    A background `new` / boot worker that crosses the detach boundary keeps
    running the deferred stages itself (there is no second process to hand
    them to — see `cli._inline_autostart_handler`), and from that moment its
    row tracks exactly what a supervisor's does. The kind is what three
    readers act on, so it has to say so:

    * :func:`attachable` is unconditional for `autostart` and otherwise
      demands a phase in `ATTACHABLE_CREATE_PHASES` — a row still kinded
      `boot` with a *stage name* for a phase blocks every
      `jailbee shell` / `tmux` / `ide` until the last deferred stage ends,
      which is the whole thing deferring them was meant to avoid;
    * `lifecycle.wait_for_background_ready` exempts a failed or
      worker-gone `autostart` row from the attach gate, because the
      container is up regardless of how a deferred stage ended;
    * :func:`job_label` renders `autostart:<stage>`, without which
      `jailbee ls` shows a bare stage name that means nothing on its own.

    Phase, pid, log path and started_at are left alone: it is the same row,
    the same process and the same run.
    """
    row = session.get(BackgroundJob, container_name)
    if row is None:
        return
    row.op_kind = JOB_AUTOSTART
    row.updated_at = now
    session.add(row)
    session.commit()


def synthesized_log_path(container_name: str) -> str:
    """A log-file name for a detached run whose job row is gone.

    The row is where a worker's log path lives; when job tracking is
    unavailable there is nothing to read it from, and the only thing that
    still needs a name is the run's progress file, which sits beside the
    log (`autostart_progress.path_for_log`). Stands in with the same shape
    in the same directory, so progress is lost only when the disk refuses
    it — not because the bookkeeping row went missing.
    """
    from jailbee.db import state_dir

    return str(
        state_dir() / "logs" / f"{container_name}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.log"
    )


def set_phase(session: Session, container_name: str, phase: str, *, now: datetime) -> None:
    """Advance an existing op to a new phase. No-op if the row is gone."""
    row = session.get(BackgroundJob, container_name)
    if row is None:
        return
    row.phase = phase
    row.updated_at = now
    session.add(row)
    session.commit()


def fail_job(session: Session, container_name: str, error_msg: str, *, now: datetime) -> None:
    """Mark an op failed and record the error. No-op if the row is gone."""
    row = session.get(BackgroundJob, container_name)
    if row is None:
        return
    row.phase = PHASE_FAILED
    row.error_msg = error_msg
    row.updated_at = now
    session.add(row)
    session.commit()


def delete_job(session: Session, container_name: str) -> None:
    """Remove the tracking row. Used on success and by `jailbee destroy`."""
    row = session.get(BackgroundJob, container_name)
    if row is not None:
        session.delete(row)
        session.commit()


def clear_job(session: Session, container_name: str) -> ClearOutcome:
    """Delete a dead job row; refuse a live one.

    Guarded counterpart to :func:`delete_job`, which stays unguarded because
    the success and destroy paths legitimately delete rows of jobs they own.
    Clearing a live job would orphan a worker that keeps writing to the
    container and can no longer mark itself failed.
    """
    row = session.get(BackgroundJob, container_name)
    if row is None:
        return ClearOutcome(cleared=False, reason="missing")
    if not row_clearable(row):
        return ClearOutcome(
            cleared=False,
            reason="running",
            kind=row.op_kind,
            phase=row.phase,
            pid=row.pid,
        )
    reason: Literal["failed", "stale"] = "failed" if row.phase in TERMINAL_PHASES else "stale"
    outcome = ClearOutcome(
        cleared=True, reason=reason, kind=row.op_kind, phase=row.phase, pid=row.pid
    )
    session.delete(row)
    session.commit()
    return outcome


def list_jobs(session: Session, container_prefix: str) -> dict[str, BackgroundJob]:
    """Return {container_name: row} for one repo's in-flight/failed ops."""
    rows = session.exec(
        select(BackgroundJob).where(BackgroundJob.container_prefix == container_prefix)
    ).all()
    return _observe_jobs(session, rows)


def list_all_jobs(session: Session) -> dict[str, BackgroundJob]:
    """Return {container_name: row} for every repo's jobs (`--all-repos`)."""
    rows = session.exec(select(BackgroundJob)).all()
    return _observe_jobs(session, rows)


def _observe_jobs(session: Session, rows: Sequence[BackgroundJob]) -> dict[str, BackgroundJob]:
    """Sample liveness once; confirm a dead worker's row still exists.

    Success deletes the row before process exit. A row read before that
    deletion must not be combined with a PID probe made after exit.
    """
    result: dict[str, BackgroundJob] = {}
    for row in rows:
        current: BackgroundJob | None = row
        live = not row_clearable(row)
        while not live:
            # Bypass the identity map: it still holds the pre-completion row.
            identity = (row.pid, row.started_at)
            current = session.exec(
                select(BackgroundJob)
                .where(BackgroundJob.container_name == row.container_name)
                .execution_options(populate_existing=True)
            ).first()
            if current is None:
                break
            row = current
            if (row.pid, row.started_at) == identity:
                break
            live = not row_clearable(row)
        if current is None:
            continue
        row.observe_live(live)
        result[row.container_name] = row
    return result


_PROC_ROOT = Path("/proc")


def process_start_ticks(pid: int, *, proc_root: Path = _PROC_ROOT) -> int | None:
    """``pid``'s start in clock ticks since boot, or None without ``/proc``.

    Fixed for the life of the process and unaffected by wall-clock steps
    (NTP, suspend/resume), so it identifies a process together with its pid.
    """
    stat = _proc_stat(proc_root, pid)
    return None if stat is None else stat[1]


def stop_create_worker(row: BackgroundJob, *, timeout: float = 30) -> bool:
    """Stop and wait for the identified create worker, or return False if gone.

    Open the pidfd *before* checking start ticks. It pins the signal and the
    wait to the same process, even if the numeric pid is recycled after the
    check. A timeout is a refusal, not a reason to interrupt an Incus copy.
    """
    pid = row.pid
    if pid <= 0:
        return False
    if row.pid_start is None or not hasattr(os, "pidfd_open"):
        if not worker_alive(pid, pid_start=row.pid_start):
            return False
        raise ValueError(f"cannot verify the create worker (pid {pid}); retry after it exits")
    try:
        fd = os.pidfd_open(pid)
        try:
            poll = io_select.poll()
            poll.register(fd, io_select.POLLIN)
            if poll.poll(0):
                return False
            start = process_start_ticks(pid)
            if start is None and not poll.poll(0):
                raise ValueError(f"cannot verify the create worker (pid {pid})")
            if start != row.pid_start:
                return False
            signal.pidfd_send_signal(fd, signal.SIGTERM)
            if not poll.poll(round(timeout * 1000)):
                raise ValueError(
                    f"create worker {pid} is still stopping; retry destroy after it exits"
                )
            return True
        finally:
            os.close(fd)
    except (ProcessLookupError, OverflowError):
        return False
    except OSError as exc:
        raise ValueError(f"could not stop create worker {pid}: {exc}") from exc


def worker_alive(
    pid: int,
    *,
    pid_start: int | None = None,
    proc_root: Path = _PROC_ROOT,
) -> bool:
    """True if ``pid`` names a live process that can be the recorded worker.

    The signal-0 probe answers "a process with this number exists". Where
    ``/proc`` is available it is refined twice, because both cases otherwise
    hold a dead job's row "running" forever (#210):

    * a zombie (exited, never reaped by its parent) still answers signal 0 —
      it is dead;
    * with ``pid_start`` (the worker's start ticks, recorded in its row), a
      process that started at another tick is a later process that was
      handed the recycled pid — the worker is dead.

    Without a recorded ``pid_start`` reuse is never assumed: only positive
    evidence reads a live pid as dead. Without ``/proc`` (macOS, an
    unreadable entry) the signal answer stands.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OverflowError:
        # Out of range for the syscall's pid_t, so it cannot name a process.
        # Not hypothetical: `loose_revert.autostart_holds` parses this pid
        # out of a container label, and an escaping exception there is caught
        # per-container — skipping that container on every tick and leaving it
        # loose forever, which is the unsafe direction.
        return False
    except PermissionError:
        # Exists but owned by another user — still "alive" for our purposes.
        pass
    stat = _proc_stat(proc_root, pid)
    if stat is None:
        return True
    state, start_ticks = stat
    if state in ("Z", "X"):
        return False
    return pid_start is None or start_ticks == pid_start


def _proc_stat(proc_root: Path, pid: int) -> tuple[str, int] | None:
    """``(state, starttime ticks)`` from ``/proc/<pid>/stat``, or None.

    The command name (field 2) is unescaped and may hold spaces and
    parentheses, so the remaining fields are split after its *last* ``)``.
    """
    try:
        raw = (proc_root / str(pid) / "stat").read_text()
    except OSError:
        return None
    _, sep, rest = raw.rpartition(")")
    fields = rest.split()
    # After the name: state is field 3, starttime field 22 (1-based, man proc).
    if not sep or len(fields) < 20:
        return None
    try:
        return fields[0], int(fields[19])
    except ValueError:
        return None


def op_to_job(
    opts: NewContainerOptions,
    *,
    container_name: str,
    log_path: str,
) -> dict[str, Any]:
    """Serialise a NewContainerOptions (+ run metadata) to a JSON-safe dict.

    The fields are enumerated by hand: a field added to ``NewContainerOptions``
    must also be added here and in ``job_to_opts`` (read with a default, for
    jobs queued before the field existed), or background mode silently
    drops it. ``tests/test_background.py`` asserts the round trip.
    """
    return {
        "container_name": container_name,
        "log_path": log_path,
        "opts": {
            "container_branch": opts.container_branch,
            "name": opts.name,
            "network": opts.network,
            "memory": opts.memory,
            "cpu": opts.cpu,
            "from_base": opts.from_base,
            "clone": opts.clone,
            "autostart": opts.autostart,
            "mirror_endpoint": (
                list(opts.mirror_endpoint) if opts.mirror_endpoint is not None else None
            ),
            "mirror_ca_path": (
                str(opts.mirror_ca_path) if opts.mirror_ca_path is not None else None
            ),
            "litellm_payload": opts.litellm_payload,
            "base": opts.base,
            "mount": opts.mount,
            "base_branch_label": opts.base_branch_label,
            "base_explicit_label": opts.base_explicit_label,
            "pr": opts.pr,
            "untrusted_head": opts.untrusted_head,
            "clone_commit": opts.clone_commit,
            "fork_of": opts.fork_of,
            "warm_paths": opts.warm_paths,
            "inherited_labels": opts.inherited_labels,
            "assume_yes": opts.assume_yes,
            "approved_autostart_ref": opts.approved_autostart_ref,
            "autofetch_done": opts.autofetch_done,
            "credential_group": opts.credential_group,
            "autostart_override": opts.autostart_override,
            "autostart_profile": opts.autostart_profile,
            "autostart_services": opts.autostart_services,
            "skip_agents": opts.skip_agents,
            "storage_pool": opts.storage_pool,
            "initial_prompt": opts.initial_prompt,
            "spawned_by": opts.spawned_by,
            "rights": (opts.rights.model_dump(mode="json") if opts.rights is not None else None),
            "runner": (opts.runner.model_dump(mode="json") if opts.runner is not None else None),
            "on_done": opts.on_done,
        },
    }


def job_to_opts(job: dict[str, Any]) -> tuple[NewContainerOptions, str, str]:
    """Inverse of op_to_job. Returns (opts, container_name, log_path)."""
    from pathlib import Path

    from jailbee.lifecycle import NewContainerOptions
    from jailbee.orchestration.grant import ChildRights
    from jailbee.orchestration.runner import Runner

    o = job["opts"]
    endpoint = o["mirror_endpoint"]
    opts = NewContainerOptions(
        container_branch=o["container_branch"],
        name=o["name"],
        network=o["network"],
        memory=o["memory"],
        cpu=o["cpu"],
        from_base=o["from_base"],
        clone=o["clone"],
        autostart=o["autostart"],
        mirror_endpoint=(tuple(endpoint) if endpoint is not None else None),
        mirror_ca_path=(Path(o["mirror_ca_path"]) if o["mirror_ca_path"] is not None else None),
        litellm_payload=o.get("litellm_payload"),
        base=o["base"],
        mount=o["mount"],
        base_branch_label=o["base_branch_label"],
        base_explicit_label=o.get("base_explicit_label"),
        pr=o["pr"],
        untrusted_head=o.get("untrusted_head", False),
        clone_commit=o["clone_commit"],
        fork_of=o.get("fork_of"),
        warm_paths=o.get("warm_paths"),
        inherited_labels=o.get("inherited_labels"),
        # `.get` not `[...]`: a job file written by an older jailbee predates these
        # keys, and an in-flight background `jailbee new` must survive an upgrade.
        assume_yes=o.get("assume_yes", False),
        approved_autostart_ref=o.get("approved_autostart_ref"),
        # False for an older job file: its worker then does its own fetch, as
        # that jailbee version's foreground never did one.
        autofetch_done=o.get("autofetch_done", False),
        # `.get` with the old key as fallback: a job file written by an
        # older jailbee predates this key, and an in-flight background
        # `jailbee new` must survive an upgrade. The new key wins when a
        # malformed file carries both.
        credential_group=o.get("credential_group", o.get("claude_group")),
        # `--wait` / `--no-wait`. Dropped here (or in `op_to_job`) the
        # worker would re-plan with no override and silently lose every
        # stage the operator asked to defer.
        autostart_override=o.get("autostart_override"),
        autostart_profile=o.get("autostart_profile"),
        autostart_services=o.get("autostart_services"),
        skip_agents=o.get("skip_agents", False),
        # Dropped here (or in `op_to_job`) the worker would create the container
        # on the profile's pool, not the one the operator chose.
        storage_pool=o.get("storage_pool"),
        # Dropped here (or in `op_to_job`) a background prompted create would
        # start the agent with no task.
        initial_prompt=o.get("initial_prompt"),
        # Dropped here (or in `op_to_job`) a background child would be created
        # unattributed and without its mounts and egress.
        spawned_by=o.get("spawned_by"),
        rights=(ChildRights.model_validate(o["rights"]) if o.get("rights") else None),
        # Dropped here (or in `op_to_job`) a background child would run the
        # repo's default agent instead of the runner its orchestrator chose.
        runner=(Runner.model_validate(o["runner"]) if o.get("runner") else None),
        on_done=o.get("on_done"),
    )
    return opts, job["container_name"], job["log_path"]


@dataclass(frozen=True)
class AutostartJob:
    """One detached autostart run, as handed to `_autostart-worker`."""

    container_name: str
    autostart: Autostart
    from_trigger: str
    repo_dir: str
    mirror_endpoint: tuple[str, int] | None
    override: Literal["wait", "no_wait"] | None
    log_path: str
    progress_path: str
    services_present: bool | None = None
    rerun: bool = False
    agent_steps: list[AutostartStep] | None = None
    agents_last: bool = False
    boot_identity: str | None = None


def autostart_job_to_dict(
    *,
    container_name: str,
    autostart: Autostart,
    from_trigger: str,
    repo_dir: str,
    mirror_endpoint: tuple[str, int] | None,
    override: Literal["wait", "no_wait"] | None,
    log_path: str,
    progress_path: str,
    services_present: bool | None = None,
    rerun: bool = False,
    agent_steps: list[AutostartStep] | None = None,
    agents_last: bool = False,
    boot_identity: str | None = None,
) -> dict[str, Any]:
    """Serialize a detached autostart run to the worker's job file.

    ``autostart`` is the **effective** block — on the create path that is
    the target branch's, grafted by `branch_config.load_branch_autostart`,
    not the host checkout's. Re-loading config in the worker instead would
    run the wrong stages and bypass the branch-autostart privilege gate,
    so this field is the whole reason the job file exists.

    ``override`` is the CLI's ``--wait`` / ``--no-wait``, and travels for the
    same reason: the worker re-plans the trigger it resumed into, and
    ``_boundary`` branches on the override. Without it, ``--no-wait`` over a
    config where no stage sets ``detach: true`` makes the foreground defer
    ``stages[1:]`` while the worker recomputes ``plan.detached == []``, runs
    nothing and exits 0 — every deferred stage silently lost.

    Every field of :class:`AutostartJob` must appear here *and* in
    :func:`dict_to_autostart_job` — see the module docstring.
    """
    return {
        "container_name": container_name,
        "autostart": autostart.model_dump(mode="json"),
        "from_trigger": from_trigger,
        "repo_dir": repo_dir,
        "mirror_endpoint": list(mirror_endpoint) if mirror_endpoint else None,
        "override": override,
        "log_path": log_path,
        "progress_path": progress_path,
        "services_present": services_present,
        "rerun": rerun,
        "agent_steps": [s.model_dump(mode="json") for s in agent_steps]
        if agent_steps is not None
        else None,
        "agents_last": agents_last,
        "boot_identity": boot_identity,
    }


def dict_to_autostart_job(raw: dict[str, Any]) -> AutostartJob:
    """Inverse of :func:`autostart_job_to_dict`."""
    from jailbee.config import Autostart
    from jailbee.config.models_agents import AutostartProfile, AutostartStep

    data = dict(raw["autostart"])
    profiles = data.pop("profiles", {})
    default = data.pop("default_profile", None)
    # The foreground already filtered both triggers. Unselected stage names
    # remain in profile metadata, so validate the executed block separately.
    block = Autostart.model_validate(data).model_copy(
        update={
            "profiles": {
                k: v if v == "all" else AutostartProfile.model_validate(v)
                for k, v in profiles.items()
            },
            "default_profile": default,
        }
    )
    endpoint = raw.get("mirror_endpoint")
    return AutostartJob(
        container_name=raw["container_name"],
        autostart=block,
        from_trigger=raw["from_trigger"],
        repo_dir=raw["repo_dir"],
        mirror_endpoint=(endpoint[0], int(endpoint[1])) if endpoint else None,
        override=raw["override"],
        log_path=raw["log_path"],
        progress_path=raw["progress_path"],
        services_present=raw.get("services_present"),
        rerun=raw.get("rerun", False),
        agent_steps=(
            [AutostartStep.model_validate(s) for s in raw["agent_steps"]]
            if raw.get("agent_steps") is not None
            else None
        ),
        agents_last=raw.get("agents_last", False),
        boot_identity=raw.get("boot_identity"),
    )


def job_engine() -> Engine | None:
    """The state-DB engine used for background-job tracking, or None.

    Same contract as the advice helpers above, one step earlier: a job row is
    bookkeeping for `jailbee ls` / `jailbee job`, not part of the container, so
    an unwritable state dir or a database that refuses to open must cost the
    user the tracking — not the create/destroy the worker exists to run.
    """
    from jailbee.db import get_engine
    from jailbee.tui import warn_plain

    try:
        return get_engine()
    except Exception as e:  # bookkeeping only; never abort the operation
        # `warn_plain`: a DBAPI error body carries `[SQL: ...]` /
        # `[parameters: ...]`, which Rich markup would silently eat.
        warn_plain(f"Job tracking unavailable ({e}) — the operation itself continues")
        return None


def track_job(
    engine: Engine | None,
    work: Callable[[Session], None],
    what: str,
) -> bool:
    """Run one job-row write, warning instead of raising when the DB says no.

    Every phase update, failure record and cleanup of a detached worker goes
    through here, because the write is bookkeeping and the operation around it
    is not: a locked database, a read-only state dir or a vanished table must
    not abort a container create halfway.

    Not hypothetical. A *concurrently running older* jailbee is enough: older
    `db._ensure_schema` versions dropped and recreated every table they knew
    about whenever they met a database newer than their own
    `CURRENT_SCHEMA_VERSION`, and re-checked on every connection. A long-lived
    process from such a build (a dashboard left open across an upgrade) reset
    the schema under a live worker, whose next phase update then died on
    `no such table: background_op` and, unguarded, took the whole
    `jailbee new` with it. That reset is gone — a newer database is now used
    as-is — but the worker must survive one regardless, because the process
    doing it is the *old* build, which no fix here can reach.
    """
    if engine is None:
        return False

    from sqlmodel import Session

    from jailbee.tui import warn_plain

    try:
        with Session(engine) as session:
            work(session)
    except Exception as e:  # bookkeeping only; never abort the operation
        warn_plain(f"Job tracking: could not {what} ({e})")  # see `job_engine`
        return False
    return True
