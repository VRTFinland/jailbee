"""High-level orchestration for `jailbee git fetch / checkout / merge`.

Pulls commits from a container's clone back into the host repo via git's
ext::-transport over `incus exec`. Writes fetched commits to
`refs/jailbee/<short>/<branch>` so the host's `.git/config` stays clean (no
persistent remote) and `git branch -r` is uncluttered.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal, assert_never

from jailbee import git, prompting, submodules
from jailbee.incus import IncusError
from jailbee.remote_ssh.session import host_tree_refusal, is_restricted_session
from jailbee.retry import confirm_retry_quiet, with_remote_retry
from jailbee.submodules import DanglingGitlink

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from jailbee.config import Config
    from jailbee.config.models_behaviour import FfPolicy, TagPolicy
    from jailbee.incus import Incus
    from jailbee.submodules import GitRun
    from jailbee.tui import ConfirmFn


SourcePref = Literal["origin", "local"]
"""Which copy of the push source branch to prefer on the host.

``"origin"`` means ``refs/remotes/origin/<source>``, ``"local"`` means
``refs/heads/<source>``. Configured repo-wide via ``push.push_from`` and
overridable per invocation (``jailbee git push --from-origin/--from-local``).
"""


def _refuse_remote_tree_write(action: str, hint: str | None = None) -> None:
    """Refuse, before anything is written, a flow that would change the host tree.

    A restricted remote session updates refs only (see
    `remote_ssh.session.host_tree_refusal`). `git`'s guarded primitives are the
    backstop; refusing here too, at the top of each flow, is what gives the
    user a message that names the command and what to run instead, rather
    than one about whichever primitive happened to be reached first.
    """
    if is_restricted_session():
        raise SyncError(host_tree_refusal(action, hint))


class SyncError(RuntimeError):
    """Raised when fetch/checkout/merge cannot proceed (user-visible)."""


@dataclass(frozen=True)
class FetchResult:
    """Outcome of `fetch_from_container`.

    `base_oid` is the OID used as the comparison base for counting "new"
    commits. When `old_oid` is set, `base_oid == old_oid`. When this is
    the first fetch (`old_oid is None`), `base_oid` is the host's HEAD
    captured *before* any subsequent merge moves it — so callers can
    still report `base_oid..new_oid` correctly after merging.
    """

    branch: str
    old_oid: str | None
    new_oid: str
    base_oid: str | None
    commits_added: int


@dataclass(frozen=True)
class CheckoutResult:
    """Outcome of `checkout_from_container`."""

    fetch: FetchResult
    branch: str
    head_oid: str
    created_new: bool
    # Short names of containers whose AHEAD base followed the target branch.
    anchors_refreshed: tuple[str, ...] = ()
    # Incoming gitlinks the host sub-repos cannot resolve (#194).
    dangling_gitlinks: tuple[DanglingGitlink, ...] = ()


@dataclass(frozen=True)
class RetargetResult:
    """Outcome of `retarget_container`."""

    old_base: str | None
    new_base: str
    base_oid: str


@dataclass(frozen=True)
class MergeResult:
    """Outcome of `merge_from_container` — fetch + merge only.

    Cleanup (destroy container, delete merged branch) is handled by a
    separate `run_post_merge_cleanup` call so the CLI can print the
    fetch summary and commit log before prompting the user.

    `pre_merge_head` is the into-branch's tip captured before the merge
    (equal to HEAD for the in-place path, or the target branch ref for
    the FF/checkout paths; may be None if the target didn't exist yet).
    Compared against `head_oid` it tells the cleanup step whether the
    merge actually moved the branch — `fetch.commits_added` only reflects
    new commits on the jailbee ref, which misses the case where a prior
    fetch already pulled them but the current host branch was behind.
    """

    fetch: FetchResult
    branch: str
    head_oid: str
    into_branch: str | None
    pre_merge_head: str | None
    # Short names of containers whose AHEAD base followed the merge target.
    anchors_refreshed: tuple[str, ...] = ()
    # Incoming gitlinks the host sub-repos cannot resolve (#194).
    dangling_gitlinks: tuple[DanglingGitlink, ...] = ()


@dataclass(frozen=True)
class SubmoduleMove:
    """A submodule pointer that moved as part of a merge.

    Produced for a host superproject merge (`jailbee git pull`) and for one
    that ran inside a container (`jailbee git merge`) alike — the two differ
    only in which repository the diff was read from.
    """

    path: str
    old_sha: str | None
    new_sha: str | None
    status: str  # "new" | "removed" | "modified"
    commits: int
    ins: int
    dels: int


@dataclass(frozen=True)
class ConflictReport:
    """Structured submodule-merge conflict data for the pull report."""

    resolution: submodules.GitlinkResolution
    nongitlink: list[str]
    branch: str
    location: str


class MergeConflictError(SyncError):
    """A merge that left submodule/superproject conflicts unresolved.

    Carries a ``ConflictReport`` so the CLI can render the submodule
    report block after git's own output.
    """

    def __init__(self, message: str, *, report: ConflictReport) -> None:
        super().__init__(message)
        self.report = report


class PostMergeError(SyncError):
    """A merge was applied but post-merge maintenance failed."""

    def __init__(self, message: str, head: str | None) -> None:
        super().__init__(message)
        self.head = head


@dataclass(frozen=True)
class CleanupResult:
    """Outcome of `run_post_merge_cleanup`."""

    destroyed: bool
    deleted_branch: bool
    cleanup_error: str | None
    skipped_reason: str | None


FfStatus = Literal[
    "created",
    "fast-forwarded",
    "up-to-date",
    "checked-out",
    "diverged",
    "failed",
]
"""Outcome of advancing a container's own ``refs/heads/<source>``.

``"checked-out"`` and ``"up-to-date"`` are both no-ops the user need not hear
about; ``"diverged"`` and ``"failed"`` are worth a warning.
"""


@dataclass(frozen=True)
class LocalBranchUpdate:
    """What `ff_container_branch` did to the container's `refs/heads/<branch>`.

    ``old_oid`` is the branch's value before the update, and None whenever it
    was never read: the branch did not exist (``"created"``), it is HEAD's own
    branch (``"checked-out"``), or the read itself failed.
    """

    branch: str
    status: FfStatus
    old_oid: str | None
    new_oid: str


HostPlacementStatus = git.PlaceStatus | Literal["checked-out-ff", "refused"]
"""What `sync_refs_from_container` did to a host branch.

Named `Host...` on purpose: `submodules.PlacementStatus` is a different
vocabulary for a different question, and the two must not be confused.

`git.PlaceStatus`'s seven ref-only outcomes plus the two that exist only
because the host has a working tree: `"checked-out-ff"` (the branch was HEAD's
own and had to be advanced by a fast-forward merge) and `"refused"` (it was
HEAD's own and could not be advanced that way).

`"checked-out"` is inherited from the shared ladder and is all but unreachable
here — `_place_host_branch` intercepts HEAD's own branch and does the merge
instead, so the ladder's refusal is a backstop, and reaching it means the repo
changed under us between two reads. Kept in the vocabulary because that is
still a possible answer, and because subtracting one literal from a composed
alias would mean restating the other seven.

Distinct from `FfStatus`, which describes a *container's* ref.
"""


@dataclass(frozen=True)
class BranchPlacement:
    """Where one host ref was asked to go, and what happened."""

    name: str  # full ref, e.g. "refs/heads/feat/foo"
    status: HostPlacementStatus
    old_oid: str | None
    new_oid: str


@dataclass(frozen=True)
class SyncRefsResult:
    """Outcome of `sync_refs_from_container` — refs moved, working tree not."""

    fetch: FetchResult
    target: str
    superproject: BranchPlacement
    submodules: tuple[submodules.SubBranchPlacement, ...]
    # Short names of containers whose AHEAD base followed the target branch.
    anchors_refreshed: tuple[str, ...] = ()
    # Incoming gitlinks the host sub-repos cannot resolve (#194).
    dangling_gitlinks: tuple[DanglingGitlink, ...] = ()


@dataclass(frozen=True)
class PushResult:
    """Outcome of `push_to_container` — transport only.

    `source` is the user-facing branch name. `source_ref` is the concrete
    host ref pushed from — `refs/remotes/origin/<source>` or
    `refs/heads/<source>`, in the order set by the effective
    `SourcePref` (see `_resolve_host_source_ref`). `container_ref` is the
    destination inside the container — `refs/jailbee/<namespace>/<source>`,
    `refs/jailbee/host/<source>` for the default host-origin `namespace`.
    `old_oid` reflects the destination ref's value inside the container
    before the push, or None if it didn't exist.

    The remaining fields let the CLI report what the source resolution
    did: `fetched` is True when the host `git fetch origin <source>` ran
    and succeeded, `fetch_error` carries git's stderr when that
    best-effort fetch failed, and `local_only_commits` counts commits on
    `refs/heads/<source>` that the pushed remote-tracking ref does not
    contain (0 whenever the local ref is itself what got pushed).

    `local_branch` reports what happened to the *container's* own
    `refs/heads/<source>` — see `ff_container_branch`. Never None in
    practice; the default keeps the field optional for the many test
    constructors that predate it.
    """

    source: str
    source_ref: str
    container_ref: str
    old_oid: str | None
    new_oid: str
    fetched: bool = False
    fetch_error: str | None = None
    local_only_commits: int = 0
    local_branch: LocalBranchUpdate | None = None


@dataclass(frozen=True)
class PublishResult:
    """Outcome of publish_branch_from_container — branch now on origin.

    `fetch` is the underlying fetch-from-container outcome. `dirty` reports an
    uncommitted container tree. `publish_name` is the branch name actually
    pushed to origin (the external name; may differ from the container branch).
    `forced` is True when the push used --force-with-lease.
    """

    fetch: FetchResult
    dirty: bool
    publish_name: str
    forced: bool


@dataclass(frozen=True)
class MergeInContainerResult:
    """Outcome of a push into a container, with or without a merge after it.

    Produced by `push_and_merge` (host source) and by
    `merge_container_into_container` (another container's branch, relayed
    through the host). `container_branch` is the target's own checked-out
    branch — the one a merge would land on — in both cases, or `""` for a
    plain relay into a detached target.

    `merge_container_into_container(plain=True)` returns this type for a
    transport with **no merge at all**: `head_oid` is then the target's
    unchanged HEAD and `fast_forward_only` is a `False` sentinel meaning "no
    merge was attempted", not a fact about one. Renderers must not print
    fast-forward semantics from a plain run.

    `submodule_moves` are the gitlinks the merge moved *inside the target*,
    read there rather than on the host: the merge commit is created in the
    container and the target's pre-merge HEAD was never fetched, so a
    host-side diff of the two would find neither commit. Empty for a `plain`
    run (nothing merged) and for `push_and_merge`, whose own summary has never
    printed a submodule block — giving it one is a separate change, not a
    field it is expected to fill.
    """

    push: PushResult
    container_branch: str
    fast_forward_only: bool
    head_oid: str
    submodule_moves: tuple[SubmoduleMove, ...] = ()
    # Incoming gitlinks the host sub-repos cannot resolve (#194).
    dangling_gitlinks: tuple[DanglingGitlink, ...] = ()


@dataclass(frozen=True)
class RebaseInContainerResult:
    """Outcome of `push_and_rebase` — push followed by git rebase in container."""

    push: PushResult
    container_branch: str
    head_oid: str


@dataclass(frozen=True)
class ResetInContainerResult:
    """Outcome of `push_and_reset` — push followed by git reset --hard in container."""

    push: PushResult
    container_branch: str
    head_oid: str
    discarded_commits: int
    old_branch_oid: str | None


@dataclass(frozen=True)
class RefSummary:
    """One side of a bridge operation: what it is called and where it points.

    ``label`` is the user-facing name (``origin/main``, ``feat/foo``), not the
    full ref. ``oid`` and ``subject`` are None when the ref does not resolve —
    a host branch that does not exist yet, or a container read that failed.
    """

    label: str
    oid: str | None
    subject: str | None


@dataclass(frozen=True)
class BridgePlan:
    """What a bridge command is about to do, before it does it.

    Built by ``plan_push`` / ``plan_pull`` / ``plan_checkout`` and rendered by
    ``tui.render_bridge_plan``. Purely descriptive: constructing one mutates
    nothing, and every field degrades (``None``, or a note) rather than raising,
    because a preview must never be the reason a command fails.

    ``source`` is the host side for a push and the container side for a
    pull/checkout; ``target`` is the other one. ``incoming`` is the number of
    commits the operation would bring across, or None when it is not
    computable. ``notes`` carries anything the user should read before saying
    yes — a dirty container tree, a failed host fetch, host commits that will
    not travel.
    """

    direction: Literal["push", "pull", "checkout"]
    container_short: str
    container_full: str
    container_state: str
    source: RefSummary
    target: RefSummary
    action: str
    incoming: int | None
    notes: tuple[str, ...]


def _build_ext_url(cfg: Config, incus: Incus, container: str) -> str:
    """Build the ext::-transport URL for fetching from `container`.

    Uses `incus exec --user <uid>` so `git upload-pack` runs as the
    container's dev user (avoiding git's `safe.directory` warning when
    the clone is owned by the dev user).
    """
    from jailbee.lifecycle import container_repo_dir

    repo_dir = container_repo_dir(cfg, incus, container)
    return (
        f"ext::incus exec --user {cfg.container_user.uid} {container} -- git upload-pack {repo_dir}"
    )


def _build_receive_url(cfg: Config, incus: Incus, container: str) -> str:
    """Build the ext::-transport URL for pushing into `container`.

    Mirror of `_build_ext_url`: uses `git receive-pack` instead of
    `git upload-pack` so the host can push refs into the container's
    clone via `git push ext::...`.
    """
    from jailbee.lifecycle import container_repo_dir

    repo_dir = container_repo_dir(cfg, incus, container)
    return (
        f"ext::incus exec --user {cfg.container_user.uid} {container} "
        f"-- git receive-pack {repo_dir}"
    )


def _container_ref_oid(
    incus: Incus,
    full_name: str,
    repo_dir: str,
    ref: str,
    *,
    uid: int,
) -> str | None:
    """Return the OID of `ref` inside the container, or None if it doesn't resolve."""
    try:
        out = incus.exec(
            full_name,
            ["git", "-C", repo_dir, "rev-parse", "--verify", "--quiet", ref],
            uid=uid,
        )
    except IncusError:
        return None
    oid = out.strip()
    return oid or None


#: Retry budget for a container-side git write blocked by `.git/index.lock`,
#: and the linear backoff between attempts (attempt * backoff seconds).
_INDEX_LOCK_ATTEMPTS = 3
_INDEX_LOCK_BACKOFF_S = 0.5

#: Environment for container-side git commands that only *read*. `git status`
#: and `git diff` refresh the index and write it back, which takes
#: `.git/index.lock` — so a read both contends for the lock and fails on one
#: held by someone else. `GIT_OPTIONAL_LOCKS=0` makes git skip it; the only
#: cost is that the refreshed stat cache is not persisted. The same variable is
#: set for the listing probe (`git_status._PROBE_SNIPPET`'s exec env).
_READ_ONLY_GIT_ENV = {"GIT_OPTIONAL_LOCKS": "0"}

#: Wall-clock bound for the container-side `git status --porcelain` probe.
#: Generous on purpose: it is not there to police a slow repository (a cold
#: stat cache in a large tree takes seconds), but to keep a stalled
#: `incus exec` from hanging the caller forever with nothing on the terminal —
#: `jailbee pr` runs this probe between the fetch and the push, where an
#: unbounded wait looks exactly like a hung fetch.
_STATUS_PROBE_TIMEOUT_S = 60


def _index_lock_held(exc: Exception) -> bool:
    """True when a container-side git command failed on `.git/index.lock`.

    The match is textual because `IncusError` carries the command's stderr in
    its message rather than a structured attribute (incus.py is the sole
    subprocess boundary). git's wording is stable: "Unable to create
    '<path>/.git/index.lock': File exists".
    """
    text = str(exc)
    return "index.lock" in text and "File exists" in text


def _index_lock_message(short: str, repo_dir: str, op: str) -> str:
    """User-facing report for a lock that outlived the retry budget."""
    return (
        f"git {op} could not start in container '{short}': another git process "
        f"is holding {repo_dir}/.git/index.lock "
        f"(retried {_INDEX_LOCK_ATTEMPTS} times).\n"
        f"\n"
        f"Either a git command is still running in the container, or one "
        f"crashed and left the lock file behind:\n"
        f"  jailbee shell {short}\n"
        f"  cd {repo_dir}\n"
        f"  git status              # what state the tree is in\n"
        f"  ls -l .git/index.lock   # delete it only if no git is running\n"
        f"\n"
        f"Then run the push again."
    )


def _exec_container_git_write(
    incus: Incus,
    full_name: str,
    cmd: list[str],
    *,
    uid: int,
    env: dict[str, str],
) -> str:
    """Run a writing container-side git command, retrying a held index lock.

    `git merge` / `rebase` / `reset --hard` refuse to start while another git
    process in the same repository holds `.git/index.lock`, and they refuse
    *before* changing anything — so re-running is safe, and in practice enough:
    the contention seen in the wild is a concurrent short-lived git command,
    not a deadlock. A lock still held after the whole budget is either a much
    longer operation or a leftover from a crashed git; that needs the user, so
    the error propagates for the caller to report.
    """
    for attempt in range(1, _INDEX_LOCK_ATTEMPTS + 1):
        try:
            return incus.exec(full_name, cmd, uid=uid, env=env)
        except IncusError as exc:
            if attempt == _INDEX_LOCK_ATTEMPTS or not _index_lock_held(exc):
                raise
            time.sleep(_INDEX_LOCK_BACKOFF_S * attempt)
    raise AssertionError("unreachable: the loop either returns or raises")


def _container_status_dirty(incus: Incus, full_name: str, repo_dir: str, *, uid: int) -> bool:
    """Return True if `git status --porcelain` in the container has output.

    Bounded by `_STATUS_PROBE_TIMEOUT_S`; a timeout surfaces as `SyncError`
    like any other exec failure, carrying incus's "timed out after Ns" text.
    """
    try:
        out = incus.exec(
            full_name,
            ["git", "-C", repo_dir, "status", "--porcelain"],
            uid=uid,
            env=_READ_ONLY_GIT_ENV,
            timeout=_STATUS_PROBE_TIMEOUT_S,
        )
    except IncusError as exc:
        raise SyncError(f"Failed to inspect container working tree at {repo_dir}: {exc}") from exc
    return bool(out.strip())


def _container_has_merge_in_progress(incus: Incus, full_name: str, repo_dir: str) -> bool:
    try:
        incus.exec(full_name, ["test", "-f", f"{repo_dir}/.git/MERGE_HEAD"])
    except IncusError:
        return False
    return True


def _container_has_rebase_in_progress(incus: Incus, full_name: str, repo_dir: str) -> bool:
    for subdir in (".git/rebase-merge", ".git/rebase-apply"):
        try:
            incus.exec(full_name, ["test", "-d", f"{repo_dir}/{subdir}"])
        except IncusError:
            continue
        return True
    return False


def _container_current_branch(
    incus: Incus, full_name: str, repo_dir: str, *, uid: int
) -> str | None:
    """Return the container's current branch name, or None on detached HEAD / error."""
    try:
        out = incus.exec(
            full_name,
            ["git", "-C", repo_dir, "symbolic-ref", "--short", "HEAD"],
            uid=uid,
        )
    except IncusError:
        return None
    branch = out.strip()
    return branch or None


def _container_branch_names(
    incus: Incus, full_name: str, repo_dir: str, *, uid: int
) -> tuple[str, ...] | None:
    """Return the container clone's local branch names, or None if unknown.

    None means "could not be determined" — the exec failed, or the output was
    empty (a clone with zero branches tells us nothing we can act on). Callers
    use it to *validate* a branch name, so an unreadable list must never be
    mistaken for "the branch does not exist".
    """
    try:
        out = incus.exec(
            full_name,
            [
                "git",
                "-C",
                repo_dir,
                "for-each-ref",
                "--format=%(refname:short)",
                "refs/heads",
            ],
            uid=uid,
        )
    except IncusError:
        return None
    names = tuple(line.strip() for line in out.splitlines() if line.strip())
    return names or None


def _container_head_oid(incus: Incus, full_name: str, repo_dir: str, *, uid: int) -> str:
    out = incus.exec(full_name, ["git", "-C", repo_dir, "rev-parse", "HEAD"], uid=uid)
    oid = out.strip()
    if not oid:
        raise SyncError("Could not resolve container HEAD after operation.")
    return oid


def _container_commit_subject(
    incus: Incus, full_name: str, repo_dir: str, ref: str, *, uid: int
) -> str | None:
    """Subject line of `ref` inside the container, or None on any failure."""
    try:
        out = incus.exec(
            full_name,
            ["git", "-C", repo_dir, "log", "-1", "--format=%s", ref],
            uid=uid,
        )
    except IncusError:
        return None
    subject = out.strip()
    return subject or None


def _container_commit_count(
    incus: Incus, full_name: str, repo_dir: str, range_spec: str, *, uid: int
) -> int | None:
    """`git rev-list --count <range_spec>` inside the container, or None."""
    try:
        out = incus.exec(
            full_name,
            ["git", "-C", repo_dir, "rev-list", "--count", range_spec],
            uid=uid,
        )
    except IncusError:
        return None
    raw = out.strip()
    return int(raw) if raw.isdigit() else None


def _container_divergence(
    incus: Incus, full_name: str, repo_dir: str, ref: str, *, uid: int
) -> tuple[int, int] | None:
    """`(commits only on HEAD, commits only on ref)` inside the container.

    One `git rev-list --left-right --count HEAD...<ref>` for both halves, and
    the left half alone answers the fast-forward question: HEAD can
    fast-forward to `ref` exactly when nothing is left-only. The right half
    is not needed for that decision but is what makes the prompt worth
    showing — "3 commits here, 2 there" is the fact a user needs to judge
    whether a merge commit is what they want.

    `None` means the count could not be read (exec failure, or output that is
    not two integers). Callers MUST treat that as *unknown* and not as "no
    divergence": guessing "no" would turn a failed probe into a merge commit
    written to the container's history.

    `merge-base --is-ancestor` would answer the yes/no question in one exit
    code, but it is also what `ff_container_branch` runs earlier in the same
    push, and reusing the command would make the two indistinguishable to
    anything reading the call log.
    """
    try:
        out = incus.exec(
            full_name,
            ["git", "-C", repo_dir, "rev-list", "--left-right", "--count", f"HEAD...{ref}"],
            uid=uid,
        )
    except IncusError:
        return None
    parts = out.split()
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        return None
    return (int(parts[0]), int(parts[1]))


def _divergence_report(source: str, container_branch: str, ahead: int, behind: int) -> str:
    """The shared body of the prompt and the non-interactive error.

    Plain text, not Rich markup: `source` is a branch name, and this repo's
    real ones look like `feature/#15319-price-adjustment-notice`. A name
    carrying square brackets would have them read as style tags and silently
    deleted — the `warn` / `warn_plain` hazard, on a string that names the
    very thing the user has to reason about.
    """
    return (
        f"'{source}' and the container's branch '{container_branch}' have diverged:\n"
        f"  container: {ahead} commit(s) not on the pushed ref\n"
        f"  pushed:    {behind} commit(s) not in the container\n"
        f"A fast-forward is not possible."
    )


def _container_dirty_quiet(incus: Incus, full_name: str, repo_dir: str, *, uid: int) -> bool | None:
    """Like `_container_status_dirty`, but None instead of raising.

    Plan builders describe; they do not fail. An unreadable working tree just
    means the plan says nothing about it.
    """
    try:
        return _container_status_dirty(incus, full_name, repo_dir, uid=uid)
    except SyncError:
        return None


def _short_ref_label(ref: str) -> str:
    """'refs/remotes/origin/main' -> 'origin/main'; 'refs/heads/main' -> 'main'."""
    for prefix in ("refs/remotes/", "refs/heads/"):
        if ref.startswith(prefix):
            return ref[len(prefix) :]
    return ref


def _host_ref_summary(cfg: Config, ref: str, *, label: str) -> RefSummary:
    """Summarise a host ref. Unresolvable refs yield oid=None, subject=None."""
    return RefSummary(
        label=label,
        oid=git.rev_parse(cfg.repo_root, ref),
        subject=git.commit_subject(cfg.repo_root, ref),
    )


def _run_container_preflights(
    incus: Incus,
    full_name: str,
    repo_dir: str,
    *,
    uid: int,
) -> str:
    """Run all preflights needed for --merge / --rebase. Returns current branch.

    Raises SyncError when the container is not in a clean state for a
    merge or rebase to be applied.
    """
    if _container_status_dirty(incus, full_name, repo_dir, uid=uid):
        raise SyncError("Container working tree is dirty. Commit or stash before --merge/--rebase.")
    if _container_has_merge_in_progress(incus, full_name, repo_dir):
        raise SyncError(
            "Container has merge in progress. Resolve it first inside 'jailbee shell <short>'."
        )
    if _container_has_rebase_in_progress(incus, full_name, repo_dir):
        raise SyncError(
            "Container has rebase in progress. Resolve it first inside 'jailbee shell <short>'."
        )
    branch = _container_current_branch(incus, full_name, repo_dir, uid=uid)
    if branch is None:
        raise SyncError("Container has detached HEAD. Check out a branch first.")
    return branch


def _resolve_host_source_ref(cfg: Config, source: str, *, prefer: SourcePref) -> str | None:
    """Return the host ref to push from for `source`, or None if neither exists.

    Both candidates are always accepted; `prefer` only sets the order:

    * ``"origin"`` — `refs/remotes/origin/<source>` first. A host
      `refs/heads/<base>` advances only on `git pull`, so for a branch the
      user does not check out it is stale exactly when they just fetched.
      Falls back to the local ref for branches with no upstream copy.
    * ``"local"`` — `refs/heads/<source>` first, then the remote-tracking
      ref, so a branch that was fetched but never checked out still works.
    """
    local = f"refs/heads/{source}" if git.local_branch_exists(cfg.repo_root, source) else None
    origin = (
        f"refs/remotes/{cfg.upstream_remote}/{source}"
        if git.remote_ref_exists(cfg.repo_root, cfg.upstream_remote, source)
        else None
    )
    if prefer == "origin":
        return origin or local
    return local or origin


def host_source_ref(cfg: Config, source: str, *, prefer: SourcePref) -> str | None:
    """Return the host ref to push from for `source`, or None if neither exists.

    Public wrapper over `_resolve_host_source_ref` for callers outside this
    module that need to check whether a source ref is available on the host.
    See `_resolve_host_source_ref` for the resolution logic and `prefer`
    semantics.
    """
    return _resolve_host_source_ref(cfg, source, prefer=prefer)


def _count_local_only_commits(cfg: Config, source: str, pushed_ref: str) -> int:
    """Commits on `refs/heads/<source>` that `pushed_ref` does not contain.

    Non-zero means the host has local work the push left behind — the one
    way origin-preference can surprise the user, so the CLI surfaces it.
    Returns 0 when the local branch is absent or the count is unavailable.
    """
    if not git.local_branch_exists(cfg.repo_root, source):
        return 0
    ok, out = git.run_capture(
        str(cfg.repo_root),
        ["rev-list", "--count", f"{pushed_ref}..refs/heads/{source}"],
    )
    if not ok:
        return 0
    raw = out.strip()
    return int(raw) if raw.isdigit() else 0


def prefetch_push_source(
    cfg: Config,
    *,
    source: str,
    prefer: SourcePref,
    fetch: bool | None,
) -> tuple[bool, str | None]:
    """Run push's best-effort host fetch ahead of the push itself.

    Same policy as the block inside `push_to_container` (origin mode plus
    `push.autofetch`), hoisted so a confirmation prompt can show the tip the
    push will actually send rather than the stale one the fetch exists to
    replace. Callers MUST pass `fetch=False` to the follow-up push so the fetch
    runs exactly once.

    Returns `(fetched, fetch_error)`. Never raises: a failed fetch is reported,
    not fatal — the source may be a ref no remote has.
    """
    do_fetch = cfg.push.autofetch if fetch is None else fetch
    if prefer != "origin" or not do_fetch:
        return (False, None)
    try:
        git.fetch_remote_ref(cfg.repo_root, cfg.upstream_remote, source)
    except git.GitFetchError as exc:
        return (False, exc.stderr.strip() or str(exc))
    return (True, None)


def plan_push(
    cfg: Config,
    incus: Incus,
    short: str,
    *,
    source: str,
    action: str,
    prefer_ref: SourcePref | None = None,
    fetch_note: tuple[bool, str | None] = (False, None),
    source_ref: str | None = None,
) -> BridgePlan:
    """Describe a pending `jailbee git push` without mutating anything.

    `source` and `action` are the already-resolved values the CLI will pass to
    the push. `source_ref`, when given, is the exact host ref that push will
    send (a PR head) and short-circuits branch-name resolution here too, so
    the plan describes the same ref the push does. `fetch_note` is the
    `(fetched, fetch_error)` pair from `prefetch_push_source`; it is reported
    here because a push invoked with `fetch=False` can no longer report it
    itself.

    Every *read* this function does degrades to `None` or a note rather than
    raising. Resolving the container itself does not: `resolve_container_name`
    raises `ValueError` for an unknown `short`, and `_container_is_running`'s
    `incus.list_containers()` call can raise `IncusError`. A plan is useless
    without a resolved container, so that failure is not swallowed here —
    callers must treat building the plan itself as best-effort and skip the
    confirmation prompt if it raises.
    """
    from jailbee.lifecycle import container_repo_dir, resolve_container_name

    full_name = resolve_container_name(cfg, incus, short)
    repo_dir = container_repo_dir(cfg, incus, full_name)
    uid = cfg.container_user.uid
    prefer: SourcePref = prefer_ref if prefer_ref is not None else cfg.push.push_from

    host_ref = (
        source_ref
        if source_ref is not None
        else _resolve_host_source_ref(cfg, source, prefer=prefer)
    )
    source_summary = (
        _host_ref_summary(cfg, host_ref, label=_short_ref_label(host_ref))
        if host_ref is not None
        else RefSummary(label=source, oid=None, subject=None)
    )

    branch = _container_current_branch(incus, full_name, repo_dir, uid=uid)
    target_summary = RefSummary(
        label=branch or "(detached HEAD)",
        oid=_container_ref_oid(incus, full_name, repo_dir, "HEAD", uid=uid),
        subject=_container_commit_subject(incus, full_name, repo_dir, "HEAD", uid=uid),
    )

    # The container's refs/jailbee/host/<source> was written BY a previous push from
    # this host, so its OID is an object the host still has — which makes the
    # count exact. Absent (first push) it stays None rather than guessing.
    incoming: int | None = None
    # "plain" only writes refs/jailbee/host/<source> — it applies nothing to the
    # container's branch (`target` here) — so a commit count would read as
    # "N commit(s) to apply" against a branch nothing is applied to.
    if host_ref is not None and action != "plain":
        anchor = _container_ref_oid(
            incus, full_name, repo_dir, f"refs/jailbee/host/{source}", uid=uid
        )
        if anchor is not None:
            ok, out = git.run_capture(
                str(cfg.repo_root), ["rev-list", "--count", f"{anchor}..{host_ref}"]
            )
            raw = out.strip()
            incoming = int(raw) if ok and raw.isdigit() else None

    notes: list[str] = []
    fetched, fetch_error = fetch_note
    # Mirrors the gate in cli._print_push_summary: a failed fetch only matters
    # when the origin-tracking ref is what travelled. When resolution fell
    # back to refs/heads/<source> (branch not on origin at all — the normal
    # stacked-PR case), the failure had no bearing on what the push will send,
    # and warning would be noise.
    if fetch_error and host_ref is not None and host_ref.startswith("refs/remotes/"):
        notes.append(f"host fetch of origin/{source} failed: {fetch_error}")
    elif fetched:
        notes.append(f"fetched origin/{source} first")
    if host_ref is None:
        notes.append(f"'{source}' does not exist on the host — the push will fail")
    elif host_ref.startswith("refs/remotes/"):
        local_only = _count_local_only_commits(cfg, source, host_ref)
        if local_only:
            notes.append(f"{local_only} local commit(s) on refs/heads/{source} will NOT travel")
    if branch is None:
        notes.append("container HEAD is detached")
    if action in ("merge", "rebase", "force"):
        dirty = _container_dirty_quiet(incus, full_name, repo_dir, uid=uid)
        if dirty:
            notes.append(f"container working tree is dirty — --{action} will refuse")

    return BridgePlan(
        direction="push",
        container_short=short,
        container_full=full_name,
        container_state="Running" if _container_is_running(incus, full_name) else "Stopped",
        source=source_summary,
        target=target_summary,
        action=action,
        incoming=incoming,
        notes=tuple(notes),
    )


_CONTAINER_BASE_REF_CANDIDATES = (
    "refs/jailbee/base/{base}",
    "refs/remotes/origin/{base}",
    "refs/heads/{base}",
)


def _container_base_anchor(
    incus: Incus, full_name: str, repo_dir: str, base: str | None, *, uid: int
) -> str | None:
    """First base ref that resolves inside the container, or None.

    Same cascade as the `jailbee ls` status probe (`git_status.py:201-223`): the
    pinned `refs/jailbee/base/<base>` anchor, then the origin-tracking copy, then a
    local branch. Returning None when none resolve makes the commit count
    unavailable rather than plausible-but-wrong.
    """
    if not base:
        return None
    for template in _CONTAINER_BASE_REF_CANDIDATES:
        ref = template.format(base=base)
        if _container_ref_oid(incus, full_name, repo_dir, ref, uid=uid) is not None:
            return ref
    return None


def _plan_container_side(
    cfg: Config,
    incus: Incus,
    short: str,
    *,
    branch: str | None,
) -> tuple[str, str, str | None, str | None, str | None, RefSummary, int | None]:
    """Shared container-side reads for pull and checkout plans.

    Returns ``(full_name, state, current_branch, resolved_branch, base, summary,
    ahead)``:

    * ``current_branch`` is the container's *actual* checked-out branch (via
      `_container_current_branch`) — None on detached HEAD, regardless of
      ``branch`` or the ``user.jailbee.branch`` label. Callers use this to decide
      whether to note a detached container HEAD.
    * ``resolved_branch`` is `_resolve_branch`'s result — ``branch`` (explicit)
      → the container's current branch → the ``user.jailbee.branch`` label — the
      exact precedence `fetch_from_container` uses to pick what gets fetched.
      ``summary`` and ``ahead`` describe *this* branch's tip inside the
      container (``refs/heads/<resolved_branch>``), not literal `HEAD`, so an
      explicit ``-b`` or a label-only fallback on a detached HEAD both report
      the ref that will actually be read — never the checked-out commit under
      a name that doesn't belong to it.
    * ``base`` is the ``user.jailbee.base_branch`` label (None when unset).
    * ``ahead`` counts commits since the base anchor — the same number
      `jailbee ls` shows in its AHEAD column.

    Every *read* this function does degrades to `None` rather than raising.
    Resolving the container itself does not: `resolve_container_name` raises
    `ValueError` for an unknown `short`, and `_container_is_running`'s
    `incus.list_containers()` call can raise `IncusError`. A plan is useless
    without a resolved container, so that failure is not swallowed here —
    callers (`plan_pull`, `plan_checkout`) inherit this contract and must
    treat building the plan itself as best-effort, skipping the confirmation
    prompt if it raises. See `plan_push` for the same contract on the push side.
    """
    from jailbee.lifecycle import container_repo_dir, resolve_container_name

    full_name = resolve_container_name(cfg, incus, short)
    repo_dir = container_repo_dir(cfg, incus, full_name)
    uid = cfg.container_user.uid

    current_branch = _container_current_branch(incus, full_name, repo_dir, uid=uid)
    resolved_branch = _resolve_branch(incus, full_name, repo_dir, branch, uid=uid)

    source_ref = f"refs/heads/{resolved_branch}" if resolved_branch is not None else "HEAD"
    summary = RefSummary(
        label=resolved_branch or "(detached HEAD)",
        oid=_container_ref_oid(incus, full_name, repo_dir, source_ref, uid=uid),
        subject=_container_commit_subject(incus, full_name, repo_dir, source_ref, uid=uid),
    )

    base_label = incus.config_get(full_name, "user.jailbee.base_branch")
    base = base_label if isinstance(base_label, str) and base_label else None
    anchor = _container_base_anchor(incus, full_name, repo_dir, base, uid=uid)
    ahead = (
        _container_commit_count(incus, full_name, repo_dir, f"{anchor}..{source_ref}", uid=uid)
        if anchor is not None
        else None
    )

    state = "Running" if _container_is_running(incus, full_name) else "Stopped"
    return (full_name, state, current_branch, resolved_branch, base, summary, ahead)


def plan_pull(
    cfg: Config,
    incus: Incus,
    short: str,
    *,
    branch: str | None,
    into: str | None,
    ff: FfPolicy,
) -> BridgePlan:
    """Describe a pending `jailbee git pull` without mutating anything.

    The target resolution mirrors `merge_from_container`: `into` wins, then the
    container's `user.jailbee.base_branch` label, then the host's current branch as
    the legacy fallback. See `_plan_container_side`'s docstring for the
    best-effort-vs-raises contract this shares with `plan_push`.
    """
    full_name, state, current_branch, _resolved_branch, base, source_summary, ahead = (
        _plan_container_side(cfg, incus, short, branch=branch)
    )

    current = git.get_current_branch(cfg.repo_root)
    target = into if into is not None else base
    if target is None:
        target = current

    target_summary = (
        _host_ref_summary(cfg, f"refs/heads/{target}", label=target)
        if target is not None
        else RefSummary(label="(detached HEAD)", oid=None, subject=None)
    )

    notes: list[str] = []
    if target is None:
        notes.append("host is in detached HEAD and the container has no base label")
    elif target != current:
        # merge_from_container fast-forwards refs/heads/<target> IN PLACE when
        # it isn't the checked-out branch — it does not need (or perform) a
        # checkout. --checkout only comes into play if that fast-forward is
        # rejected, i.e. the histories have diverged.
        notes.append(
            f"target '{target}' is not the checked-out branch ('{current}') — it "
            f"will be fast-forwarded in place; --checkout is needed only if it "
            f"has diverged."
        )
    if current_branch is None:
        notes.append("container HEAD is detached")

    return BridgePlan(
        direction="pull",
        container_short=short,
        container_full=full_name,
        container_state=state,
        source=source_summary,
        target=target_summary,
        action={"always": "ff-only", "never": "merge", "auto": "ff-or-merge"}[ff],
        incoming=ahead,
        notes=tuple(notes),
    )


def plan_checkout(
    cfg: Config,
    incus: Incus,
    short: str,
    *,
    branch: str | None,
    as_name: str | None = None,
) -> BridgePlan:
    """Describe a pending `jailbee git checkout` without mutating anything.

    The host target mirrors `checkout_from_container` exactly: an explicit
    `as_name` wins, then the container's `user.jailbee.pr_branch` label (a
    PR-review or `jailbee pr push --as` container updates its own PR head, whatever
    branch is checked out inside it), otherwise the resolved container branch
    is used for both sides. See `_plan_container_side`'s docstring for the
    best-effort-vs-raises contract this shares with `plan_push` and `plan_pull`.
    """
    full_name, state, current_branch, resolved_branch, _base, source_summary, ahead = (
        _plan_container_side(cfg, incus, short, branch=branch)
    )
    pr_branch = _container_pr_branch(incus, full_name)
    resolved = as_name or pr_branch or resolved_branch

    target_summary = (
        _host_ref_summary(cfg, f"refs/heads/{resolved}", label=resolved)
        if resolved is not None
        else RefSummary(label="(unknown)", oid=None, subject=None)
    )

    notes: list[str] = []
    if resolved is None:
        notes.append("container branch could not be determined")
    elif target_summary.oid is None:
        notes.append(f"'{resolved}' will be created on the host")
    if current_branch is None and branch is None:
        notes.append("container HEAD is detached")

    return BridgePlan(
        direction="checkout",
        container_short=short,
        container_full=full_name,
        container_state=state,
        source=source_summary,
        target=target_summary,
        action="ff-only",
        incoming=ahead,
        notes=tuple(notes),
    )


def _container_is_running(incus: Incus, full_name: str) -> bool:
    for raw in incus.list_containers():
        if raw["name"] == full_name:
            return raw.get("status") == "Running"
    return False


def _verify_clone_exists(incus: Incus, full_name: str, repo_dir: str) -> bool:
    """Run `test -d <repo_dir>` inside the container. False on missing."""
    try:
        incus.exec(full_name, ["test", "-d", repo_dir])
    except IncusError:
        return False
    return True


def _resolve_branch(
    incus: Incus,
    full_name: str,
    repo_dir: str,
    explicit: str | None,
    *,
    uid: int,
) -> str | None:
    """Return the branch to fetch.

    Order: explicit → container's HEAD symbolic-ref → user.jailbee.branch.

    The container's *current* HEAD branch is preferred over the persisted
    label because the user may have switched branches inside the container
    after `jailbee new`; the label only reflects the branch the container was
    created from. Falls back to the label when HEAD is detached (no symbolic
    ref) or the exec fails. ``uid`` is forwarded to ``incus exec --user``
    so the git command runs as the container's dev user (avoiding git's
    `dubious ownership` check on a dev-owned repo).
    """
    if explicit is not None:
        return explicit
    try:
        head = incus.exec(
            full_name,
            ["git", "-C", repo_dir, "symbolic-ref", "--short", "HEAD"],
            uid=uid,
        )
        branch = head.strip()
        if branch:
            return branch
    except IncusError:
        pass
    meta = incus.config_get(full_name, "user.jailbee.branch")
    if meta:
        return meta
    return None


def assert_container_publishable(cfg: Config, incus: Incus, short: str) -> str:
    """Preflight the mount/stopped/clone checks for publishing a container branch.

    Returns the resolved full container name. Raises `SyncError` (with the same
    messages `fetch_from_container` has always used) when the container is in
    mount mode, is not running, or has no clone. Callers that do expensive work
    before fetching (e.g. `jailbee pr`'s AI generation + name prompt) call this
    first so they fail fast instead of after the work.
    """
    from jailbee.lifecycle import container_repo_dir, resolve_container_name

    full_name = resolve_container_name(cfg, incus, short)

    mode = incus.config_get(full_name, "user.jailbee.mode")
    if mode == "mount":
        raise SyncError(
            f"container '{short}' is in mount mode — host and container share "
            f"the working tree, so fetch/checkout/merge are not applicable. "
            f"Use git on the host directly."
        )

    if not _container_is_running(incus, full_name):
        raise SyncError(f"Container '{short}' is not running. Start it with: jailbee start {short}")

    repo_dir = container_repo_dir(cfg, incus, full_name)
    if not _verify_clone_exists(incus, full_name, repo_dir):
        raise SyncError(f"Container '{short}' has no clone at {repo_dir}. Cannot fetch.")

    return full_name


_BRANCH_LIST_LIMIT = 20


def _assert_container_has_branch(
    incus: Incus,
    full_name: str,
    repo_dir: str,
    resolved: str,
    *,
    short: str,
    explicit: bool,
    uid: int,
) -> None:
    """Raise `SyncError` when `resolved` is not a branch in the container clone.

    Without this, a wrong branch name reaches `git fetch` and comes back as a
    bare `GitError("git fetch failed (exit 128)")` under git's own "couldn't
    find remote ref" — which says nothing about *which* side is missing it or
    what the branch names really are. Skipped when the branch list can't be
    read (see `_container_branch_names`): unknown is not "missing".
    """
    names = _container_branch_names(incus, full_name, repo_dir, uid=uid)
    if names is None or resolved in names:
        return

    shown = ", ".join(names[:_BRANCH_LIST_LIMIT])
    if len(names) > _BRANCH_LIST_LIMIT:
        shown += f", … ({len(names)} total)"
    hint = (
        "--branch/-b selects which branch to read inside the container; "
        "it does not name the branch written on the host."
        if explicit
        else "Pick the branch to read with --branch <name>."
    )
    raise SyncError(
        f"Container '{short}' has no branch '{resolved}'.\n"
        f"Branches in the container: {shown}\n{hint}"
    )


def fetch_from_container(
    cfg: Config,
    incus: Incus,
    short: str,
    *,
    branch: str | None = None,
    tags: TagPolicy = "reachable",
    timeout: float | None = None,
) -> FetchResult:
    """Fetch commits from container `short` into `refs/jailbee/<short>/<branch>`.

    Raises `SyncError` for user-visible problems (stopped container, no
    clone, unresolvable branch, a branch the container doesn't have). git
    failures bubble up as `GitError`.

    ``tags`` is the container-to-host tag policy (``cfg.pull.tags``, or the
    caller's flag). It reaches `git.fetch_url` unchanged; this function is the
    single choke point for that direction.

    ``timeout`` bounds the `git fetch` (None = unbounded, as for every CLI
    caller); the orchestration broker sets it for a child's `done`.
    """
    from jailbee.lifecycle import container_repo_dir

    full_name = assert_container_publishable(cfg, incus, short)

    repo_dir = container_repo_dir(cfg, incus, full_name)
    resolved = _resolve_branch(incus, full_name, repo_dir, branch, uid=cfg.container_user.uid)
    if resolved is None:
        raise SyncError(
            f"Cannot determine branch for container '{short}'. Use --branch <name> to specify."
        )
    _assert_container_has_branch(
        incus,
        full_name,
        repo_dir,
        resolved,
        short=short,
        explicit=branch is not None,
        uid=cfg.container_user.uid,
    )

    url = _build_ext_url(cfg, incus, full_name)
    ref = f"refs/jailbee/{short}/{resolved}"
    refspec = f"+refs/heads/{resolved}:{ref}"

    old_oid = git.rev_parse(cfg.repo_root, ref)
    git.fetch_url(cfg.repo_root, url, refspec, tags=tags, timeout=timeout)
    new_oid = git.rev_parse(cfg.repo_root, ref)
    if new_oid is None:
        raise SyncError(f"fetch succeeded but {ref} did not resolve")

    # Pick a base for counting "new" commits. If we had a prior fetch,
    # the previous ref OID is the obvious base. Otherwise fall back to
    # the host's HEAD so the count reflects "commits not yet on HEAD",
    # not the entire history reachable from new_oid.
    if old_oid is not None:
        base_oid: str | None = old_oid
    else:
        base_oid = git.rev_parse(cfg.repo_root, "HEAD")

    if base_oid == new_oid:
        commits_added = 0
    elif base_oid is None:
        commits_added = len(git.log_oneline(cfg.repo_root, new_oid))
    else:
        commits_added = len(git.log_oneline(cfg.repo_root, f"{base_oid}..{new_oid}"))

    return FetchResult(
        branch=resolved,
        old_oid=old_oid,
        new_oid=new_oid,
        base_oid=base_oid,
        commits_added=commits_added,
    )


def fetch_ref_from_container(
    cfg: Config,
    incus: Incus,
    short: str,
    ref: str,
    expected_sha: str,
    *,
    timeout: float | None = None,
) -> str:
    """Fetch a validated container ref and verify its manifest pin."""
    if not ref.startswith("refs/") or not git.check_ref_format(ref):
        raise SyncError(f"Invalid source ref: {ref}")
    if not re.fullmatch(r"[0-9a-fA-F]{40}", expected_sha):
        raise SyncError("Invalid source SHA: expected a full 40-character hexadecimal SHA")
    host_ref = f"refs/jailbee/{short}/source/{ref[5:]}"
    if not git.check_ref_format(host_ref):
        raise SyncError(f"Invalid host ref: {host_ref}")

    full_name = assert_container_publishable(cfg, incus, short)
    url = _build_ext_url(cfg, incus, full_name)
    git.fetch_url(cfg.repo_root, url, f"+{ref}:{host_ref}", tags="none", timeout=timeout)
    actual = git.rev_parse(cfg.repo_root, f"{host_ref}^{{commit}}")
    if actual is None:
        raise SyncError(f"fetch succeeded but {host_ref} did not resolve")
    if actual.lower() != expected_sha.lower():
        raise SyncError(
            f"{ref} is at {actual[:7]}, the manifest pins {expected_sha[:7]}; re-stage the manifest"
        )
    return host_ref


def fetch_sha_from_container(
    cfg: Config,
    incus: Incus,
    short: str,
    sha: str,
    *,
    timeout: float | None = None,
) -> str:
    """Fetch a verified commit object into a source-specific host ref."""
    if not re.fullmatch(r"[0-9a-fA-F]{40}", sha):
        raise SyncError("Invalid source SHA: expected a full 40-character hexadecimal SHA")
    host_ref = f"refs/jailbee/{short}/source/commits/{sha.lower()}"
    if not git.check_ref_format(host_ref):
        raise SyncError(f"Invalid host ref: {host_ref}")
    full = assert_container_publishable(cfg, incus, short)
    git.fetch_url(
        cfg.repo_root,
        _build_ext_url(cfg, incus, full),
        f"+{sha}:{host_ref}",
        tags="none",
        timeout=timeout,
    )
    actual = git.rev_parse(cfg.repo_root, f"{host_ref}^{{commit}}")
    if actual is None or actual.lower() != sha.lower():
        raise SyncError(f"Fetched source SHA {sha} does not resolve to the expected commit")
    return host_ref


def push_ref_to_remote(
    cfg: Config,
    host_ref: str,
    head: str,
    *,
    force: bool,
    on_before_push: Callable[[], None] | None = None,
    expected_sha: str | None = None,
    require_absent: bool = False,
) -> None:
    """Push a fetched ref, preserving the source and lease across retries."""
    if not host_ref.startswith("refs/") or not git.check_ref_format(host_ref):
        raise SyncError(f"Invalid source ref: {host_ref}")
    if not git.check_ref_format(head):
        raise SyncError(f"Invalid destination branch: {head}")
    if expected_sha is not None and not re.fullmatch(r"[0-9a-fA-F]{40}", expected_sha):
        raise SyncError("Invalid expected SHA")
    source_sha = git.rev_parse(cfg.repo_root, f"{host_ref}^{{commit}}")
    if source_sha is None:
        raise SyncError(f"Source ref does not resolve: {host_ref}")
    if expected_sha is not None and source_sha.lower() != expected_sha.lower():
        raise SyncError(
            f"{host_ref} is at {source_sha[:7]}, the manifest pins {expected_sha[:7]}; "
            "re-stage the manifest"
        )
    remote = cfg.upstream_remote
    try:
        # An empty lease is a create-only compare-and-swap, never permission
        # to overwrite an existing head (even a fast-forward one).
        lease = (
            ""
            if require_absent
            else (git.remote_branch_sha_strict(cfg.repo_root, remote, head) or "")
            if force
            else None
        )
    except git.GitError as exc:
        raise SyncError(str(exc)) from exc
    if on_before_push is not None:
        on_before_push()
    try:
        with_remote_retry(
            lambda: git.push_to_remote(
                cfg.repo_root, remote, source_sha, head, force_with_lease=lease
            ),
            label=f"pushing '{head}' to {remote}",
            catch=git.GitError,
            confirm=confirm_retry_quiet,
        )
    except git.GitError as exc:
        raise SyncError(f"Pushing '{head}' to {remote} failed: {exc}") from exc


def is_fast_forward(cfg: Config, host_ref: str, head: str) -> bool | None:
    """Return the ancestry relation, or None for a missing remote head."""
    if not host_ref.startswith("refs/") or not git.check_ref_format(host_ref):
        raise SyncError(f"Invalid source ref: {host_ref}")
    if not git.check_ref_format(head):
        raise SyncError(f"Invalid destination branch: {head}")
    source_sha = git.rev_parse(cfg.repo_root, f"{host_ref}^{{commit}}")
    if source_sha is None:
        raise SyncError(f"Source ref does not resolve: {host_ref}")
    try:
        remote_sha = git.remote_branch_sha_strict(cfg.repo_root, cfg.upstream_remote, head)
        if remote_sha is None:
            return None
        if not git.commit_object_exists(cfg.repo_root, remote_sha):
            git.fetch_remote_ref(cfg.repo_root, cfg.upstream_remote, f"refs/heads/{head}")
            if not git.commit_object_exists(cfg.repo_root, remote_sha):
                raise SyncError(f"Remote head {remote_sha} is unavailable after fetching '{head}'")
    except (git.GitError, git.GitFetchError) as exc:
        raise SyncError(f"Cannot inspect remote head '{head}': {exc}") from exc
    result = git.is_ancestor(cfg.repo_root, remote_sha, source_sha)
    if result is None:
        raise SyncError(f"Cannot determine whether '{head}' is a fast-forward")
    return result


def _container_pr_branch(incus: Incus, full_name: str) -> str | None:
    """Return the container's external PR branch name (user.jailbee.pr_branch), or None."""
    value = incus.config_get(full_name, "user.jailbee.pr_branch")
    return value if isinstance(value, str) and value else None


def sync_refs_from_container(
    cfg: Config,
    incus: Incus,
    short: str,
    *,
    branch: str | None = None,
    as_name: str | None = None,
    force: bool = False,
    tags: TagPolicy = "reachable",
) -> SyncRefsResult:
    """Bring container `short`'s state onto the host as refs, without a checkout.

    Everything `checkout_from_container` does except moving the working tree:
    the fetch, the submodule object transport, the host branch, and a
    `refs/heads/<target>` in every submodule pointing at the gitlink the
    fetched commit records. Switching to it afterwards is then a purely local
    operation.

    This is a layer *above* `fetch_from_container`, not a change to it:
    `merge_from_container` and the pull path both call that function for pure
    transport into `refs/jailbee/<short>/<branch>` and must keep getting
    exactly that — a fetch that started placing host branches would move refs
    under callers that never asked for it. What was missing is the step
    between: after a bare fetch there is nothing to switch *to*, because the
    host branch is absent or stale and the submodule objects are still in the
    container.

    The host branch is chosen by the same rule `checkout_from_container` uses —
    `as_name`, else the container's PR head label, else the container's branch —
    so fetch-then-switch lands exactly where a checkout would have; a second
    rule here would silently split one container's history across two host
    branch names depending on which command the user reached for.

    After placement, every running container based on the target branch is
    re-anchored — see `refresh_bases_for`.

    Non-fast-forward leaves the branch alone and reports `"diverged"`; `force`
    overwrites it, **except** when it is the checked-out branch, where the
    result is `"refused"`: an `update-ref` there would leave the index and
    working tree describing a commit the branch no longer points at.
    """
    from jailbee.lifecycle import container_repo_dir, resolve_container_name

    fetch_result = fetch_from_container(cfg, incus, short, branch=branch, tags=tags)

    full_name = resolve_container_name(cfg, incus, short)
    repo_dir = container_repo_dir(cfg, incus, full_name)
    # Objects first: the submodule refs placed below name commits that have to
    # already exist in the host sub-repos.
    try:
        submodules.transport_submodules_to_host(cfg, incus, full_name, short, repo_dir=repo_dir)
    except submodules.SubmoduleError as exc:
        raise SyncError(str(exc)) from exc
    dangling = _dangling_gitlinks(cfg, incus, full_name, repo_dir, fetch_result)

    target = as_name or _container_pr_branch(incus, full_name) or fetch_result.branch
    fetched_ref = f"refs/jailbee/{short}/{fetch_result.branch}"
    placement = _place_host_branch(
        cfg, target=target, new_oid=fetch_result.new_oid, fetched_ref=fetched_ref, force=force
    )
    sub_placements = submodules.place_branches_from_commit(
        cfg.repo_root, fetch_result.new_oid, target, force=force
    )
    anchors = (
        refresh_bases_for(cfg, incus, target)
        if placement.status
        in {
            "created",
            "up-to-date",
            "fast-forwarded",
            "forced",
            "checked-out-ff",
        }
        else ()
    )
    return SyncRefsResult(
        fetch=fetch_result,
        target=target,
        superproject=placement,
        submodules=tuple(sub_placements),
        anchors_refreshed=anchors,
        dangling_gitlinks=dangling,
    )


def _move_host_head[T](
    cfg: Config, *, target: str, base: str | None = None, op: Callable[[], T], label: str
) -> T:
    """Precheck disappearing submodules, move HEAD, then prune their worktrees.

    A failed operation (including an unresolved merge) never prunes. Merge
    callers supply the merge base so only incoming deletions are considered.
    """
    top = str(Path(cfg.repo_root).resolve())
    head = git.rev_parse(cfg.repo_root, "HEAD")
    try:
        vanishing = (
            submodules.vanishing_submodules(
                git.run_capture, top, head=head, target=target, base=base
            )
            if head is not None
            else []
        )
        submodules.assert_vanishing_clean(git.run_capture, top, vanishing, target_label=label)
    except submodules.SubmoduleError as exc:
        raise SyncError(str(exc)) from exc
    result = op()
    if vanishing:
        try:
            submodules.prune_vanished_worktrees(
                git.run_capture, top, vanishing, fs=submodules.HostFs(), target_label=label
            )
        except submodules.SubmoduleError as exc:
            raise SyncError(str(exc)) from exc
    return result


def _merge_base(cfg: Config, ref: str) -> str | None:
    ok, out = git.run_capture(str(cfg.repo_root), ["merge-base", "HEAD", ref])
    return out.strip() if ok and out.strip() else None


def _place_host_branch(
    cfg: Config, *, target: str, new_oid: str, fetched_ref: str, force: bool
) -> BranchPlacement:
    """Move `refs/heads/<target>` to `new_oid`, checked-out branch included.

    `git.place_branch` holds the ladder and is shared with the submodule
    placement; what this adds is the *recovery* for one case the ladder can
    only refuse. When `target` is HEAD's own branch and already has a
    *different* OID, an `update-ref` is illegal: it would leave the index and
    working tree describing a commit the branch no longer points at, i.e. a
    repo that reports every file as changed. `place_branch` therefore declines
    it (`"checked-out"`), and only a caller allowed to touch the working tree
    can do better — here, the fast-forward merge a checkout would run, and if
    that is not possible, nothing at all. `submodules.place_branches_from_commit`
    is *not* such a caller and takes the refusal as its answer.

    Whether a dirty tree blocks that merge is **not** pre-judged here — the
    merge is always attempted, and git's own `--ff-only` is the arbiter of
    "clean enough": it succeeds whenever no local change would be
    overwritten, which is strictly weaker (and correct) than refusing on
    any `git status --porcelain` output at all. A blanket pre-emptive dirty
    check would also refuse on untracked files in unrelated directories
    that could never conflict with the fast-forward. When the merge itself
    declines, the failure is classified by re-checking the tree: dirty means
    git refused because local edits are in the way (not because the
    branches diverged), and a clean tree means a genuine divergence —
    `force` still can't be honored on a checked-out branch either way
    (forcing a ref out from under a live index is the one destructive thing
    this command will not do), so it only distinguishes the message, not
    whether the write happens.

    The ordering matters: an absent ref and an already-current one must behave
    the same whether or not `target` is the current branch — creating
    `refs/heads/<target>` while HEAD points at an unborn `target` is both
    correct and the common case for a fresh container — so those two reach
    `place_branch` and never the special case.
    """
    ref = f"refs/heads/{target}"
    # Read twice: once here to decide the case, and again inside
    # `place_branch`. Deliberate. The theoretical hazard is a ref created
    # between the two reads while HEAD is on `target` — the special case below
    # would not fire and the ladder would be asked for a moving write on the
    # checked-out branch. Nothing here is concurrent (one process, one thread,
    # no callbacks between the reads), and since `place_branch` grew its own
    # checked-out refusal the ladder declines that write anyway. Passing
    # `old_oid` down instead would put a parameter on the shared helper that
    # only this caller could ever use.
    old_oid = git.rev_parse(cfg.repo_root, ref)
    moving_an_existing_ref = old_oid is not None and old_oid != new_oid
    if moving_an_existing_ref and git.get_current_branch(cfg.repo_root) == target:
        # Before the merge, not by its GitError: the classification below
        # would report the refusal as a dirty tree or a divergence.
        _refuse_remote_tree_write(
            f"Moving '{target}', the branch checked out on the host,",
            "Fetch into another host branch with --as, or check out another "
            "branch on the host first.",
        )
        try:
            _move_host_head(
                cfg,
                target=fetched_ref,
                label=target,
                op=lambda: git.merge_ref(
                    cfg.repo_root, fetched_ref, message=None, no_ff=False, ff_only=True
                ),
            )
        except git.GitError:
            if git.host_tree_dirty(cfg.repo_root):
                # Git declined because local modifications are in the way,
                # not because the branches diverged.
                status: HostPlacementStatus = "refused"
            elif force:
                # `force` on a checked-out branch is still refused, never
                # performed — see the docstring.
                status = "refused"
            else:
                status = "diverged"
            return BranchPlacement(ref, status, old_oid, new_oid)
        return BranchPlacement(ref, "checked-out-ff", old_oid, new_oid)

    status, placed_old = git.place_branch(cfg.repo_root, target, new_oid, force=force)
    return BranchPlacement(ref, status, placed_old, new_oid)


def publish_branch_from_container(
    cfg: Config,
    incus: Incus,
    short: str,
    *,
    branch: str | None = None,
    publish_name: str | None = None,
    force: bool = False,
    on_before_push: Callable[[PublishResult], None] | None = None,
    tags: TagPolicy = "reachable",
) -> PublishResult:
    """Fetch container `short`'s branch and push it to the GitHub origin.

    Pushes `refs/jailbee/<short>/<branch>` to `refs/heads/<publish_name>` on origin
    (defaulting `publish_name` to the container branch). With `force=True`, the
    push uses --force-with-lease anchored on the current origin sha; without it,
    git's fast-forward rule rejects a diverged remote branch (a SyncError).

    A failed push is offered as a retry on a TTY (see `retry.with_remote_retry`);
    only the push is re-run, never the container fetch or the lease anchor.

    `on_before_push` is called with the fully-resolved `PublishResult` once
    everything before the push is done, and is the caller's chance to flush its
    own report of that work. This matters for the terminal: `git push` inherits
    its output and prints nothing until the remote answers, so a push waiting on
    authentication is indistinguishable from a hung fetch unless the fetch's
    result is already on screen. The same object is returned on success.
    """
    from jailbee.lifecycle import container_repo_dir, resolve_container_name

    fetch = fetch_from_container(cfg, incus, short, branch=branch, tags=tags)

    full_name = resolve_container_name(cfg, incus, short)
    repo_dir = container_repo_dir(cfg, incus, full_name)
    dirty = _container_status_dirty(incus, full_name, repo_dir, uid=cfg.container_user.uid)

    dest = publish_name or fetch.branch
    remote = cfg.upstream_remote
    lease = git.remote_branch_sha(cfg.repo_root, remote, dest) if force else None

    src_ref = f"refs/jailbee/{short}/{fetch.branch}"
    result = PublishResult(fetch=fetch, dirty=dirty, publish_name=dest, forced=bool(lease))
    if on_before_push is not None:
        on_before_push(result)

    try:
        # Retry only the push. Re-fetching from the container or recomputing the
        # --force-with-lease anchor would be wrong: the lease must stay pinned to
        # the remote state the user was shown before the first attempt.
        with_remote_retry(
            lambda: git.push_to_remote(
                cfg.repo_root, remote, src_ref, dest, force_with_lease=lease
            ),
            label=f"pushing '{dest}' to {remote}",
            catch=git.GitError,
            # git's output is inherited, so its error is already on the terminal
            # above the prompt and the SyncError below repeats it on a decline.
            confirm=confirm_retry_quiet,
        )
    except git.GitError as exc:
        hint = (
            (
                f"If you rebased or amended this branch, re-run with --force to "
                f"update the PR head (uses --force-with-lease).\n"
                f"If '{dest}' is an unrelated branch that already exists on "
                f"{remote}, pick a different name with --as instead of forcing."
            )
            if not force
            else "The remote moved since jailbee last checked; re-run to pick up "
            "the change, or reconcile manually — jailbee never blindly overwrites."
        )
        raise SyncError(f"Pushing '{dest}' to {remote} failed: {exc}\n{hint}") from exc

    return result


def checkout_from_container(
    cfg: Config,
    incus: Incus,
    short: str,
    *,
    branch: str | None = None,
    as_name: str | None = None,
    tags: TagPolicy = "reachable",
) -> CheckoutResult:
    """Fetch + check out the container's branch on the host (ff-only).

    Everything except the working-tree switch is `sync_refs_from_container`:
    the fetch, the submodule object transport, and placing the host branch
    (and its submodule branches) at the fetched commit. This adds the
    checkout and the submodule *working-tree* update on top — the two used
    to be near-identical code paths.

    `branch` selects what is read *from* the container; `as_name` names the
    branch written *on the host* (default: the container's
    `user.jailbee.pr_branch` label when set, else the container branch's own
    name). The two are independent — `--as` never changes which ref gets
    fetched. On divergence this raises `SyncError` pointing at
    `jailbee git pull`.

    Returns a `CheckoutResult` so the CLI can print a post-op summary.
    It also re-anchors every running container based on the target branch — see
    `refresh_bases_for`.
    """
    _refuse_remote_tree_write(
        "`jailbee git checkout`",
        "`jailbee git fetch` updates the host branch without checking it out.",
    )
    # force is deliberately left at its default: a checkout must never
    # overwrite host history the way `jailbee git pull --force` can.
    refs = sync_refs_from_container(cfg, incus, short, branch=branch, as_name=as_name, tags=tags)
    target = refs.target
    status = refs.superproject.status

    match status:
        case "diverged":
            # The host branch and the container's have genuinely diverged —
            # a fast-forward is impossible either way, hence the pull hint.
            raise SyncError(
                f"Branch '{target}' on host has diverged from container. "
                f"Use 'jailbee git pull {short}' to merge, or rebase manually."
            )
        case "refused":
            # _place_host_branch's guard for HEAD's own branch: either git's
            # own ff-only merge found local modifications it would have to
            # overwrite, or (rarer) `force` was requested on a checked-out
            # branch — forcing a ref out from under a live index is refused
            # unconditionally. Neither is a divergence, and `jailbee git
            # pull` would refuse for the very same reason, so it is not
            # suggested here.
            raise SyncError(
                f"Branch '{target}' is checked out on the host and has "
                f"uncommitted local changes that a fast-forward would have "
                f"to overwrite. Commit or stash your changes and try again."
            )
        case "failed":
            # The ref write itself was refused by git (e.g. a lost update_ref
            # race) — not a divergence, so neither the message nor the fix
            # is "pull to merge".
            raise SyncError(f"Could not update '{target}' on the host to match the container.")
        case "checked-out":
            # place_branch's own backstop for a moving write on HEAD's own
            # branch — unreachable in practice because _place_host_branch
            # intercepts that case first (see above), but reachable in the
            # type, and proceeding on it would switch onto a branch that
            # never moved.
            raise SyncError(
                f"Branch '{target}' on the host did not move to the container's commit."
            )
        case "created" | "up-to-date" | "fast-forwarded" | "forced" | "checked-out-ff":
            # All five leave refs/heads/<target> at new_oid: "created" and
            # "forced" placed it directly, "up-to-date" found it already
            # there, "fast-forwarded" moved it there, and "checked-out-ff" is
            # _place_host_branch's own fast-forward merge when target was
            # already HEAD's branch (so the working tree is at new_oid too).
            pass
        case _ as unreachable:
            # Forces a decision here if HostPlacementStatus ever grows a new
            # member: mypy fails this line until it is added to one of the
            # two cases above.
            assert_never(unreachable)

    # git.place_branch's create path is a bare `update_ref`, so tracking is
    # not part of it the way `git.create_branch(..., track=...)` used to be —
    # restore it here, once, only for the branch this call actually created.
    created_new = status == "created"
    if created_new and git.remote_ref_exists(cfg.repo_root, cfg.upstream_remote, target):
        git.set_upstream(cfg.repo_root, target, f"{cfg.upstream_remote}/{target}")

    if git.get_current_branch(cfg.repo_root) != target:
        _move_host_head(
            cfg,
            target=target,
            label=target,
            op=lambda: git.checkout_branch(cfg.repo_root, target),
        )

    head_oid = git.rev_parse(cfg.repo_root, "HEAD")
    if head_oid is None:
        raise SyncError(f"checkout succeeded but HEAD did not resolve on branch '{target}'")
    submodules.update_submodules_on_host(cfg.repo_root, branch=target)
    return CheckoutResult(
        fetch=refs.fetch,
        branch=target,
        head_oid=head_oid,
        created_new=created_new,
        anchors_refreshed=refs.anchors_refreshed,
        dangling_gitlinks=refs.dangling_gitlinks,
    )


def checkout_submodules_on_host(
    cfg: Config, *, branch: str | None = None, switch_superproject: bool = False
) -> tuple[str, list[tuple[str, str | None]]]:
    """Place the host repo's submodules on ``branch`` (or the host's current
    branch), recursively, then return ``(resolved branch, per-submodule report)``.

    With ``switch_superproject``, check the resolved branch out in the
    superproject first, so one call moves the whole tree. That order is
    required, not cosmetic: the superproject checkout is what rewrites the
    gitlinks the submodule alignment then places branches at. A refused
    checkout (dirty tree, unknown branch) raises ``SyncError`` and the
    submodules are left alone — never aligned to a branch the superproject
    is not on. A submodule alignment failure raises ``SyncError``; after a
    successful superproject switch, that switch is left in place (no rollback)
    and the working tree may be partially aligned.

    Purely local — moves no objects between host and container. Raises
    ``SyncError`` when the host is in detached HEAD and no ``branch`` override
    is given, and in a restricted remote session, where every step of it
    rewrites the host's working tree.
    """
    _refuse_remote_tree_write(
        "Placing the host repo on a branch",
        "`--container` aligns a container's tree instead.",
    )
    resolved = branch if branch is not None else git.get_current_branch(cfg.repo_root)
    if resolved is None:
        raise SyncError(
            "Host is in detached HEAD; pass a branch to name what to place submodules on "
            "(`jailbee branch <branch>`)."
        )
    if switch_superproject:
        try:
            _move_host_head(
                cfg,
                target=resolved,
                label=resolved,
                op=lambda: git.checkout_branch(cfg.repo_root, resolved),
            )
        except git.GitError as exc:
            raise SyncError(f"could not check out '{resolved}' in the superproject: {exc}") from exc
    try:
        submodules.update_submodules_on_host(cfg.repo_root, branch=resolved)
    except submodules.SubmoduleError as exc:
        if switch_superproject:
            raise SyncError(
                f"The superproject was switched to '{resolved}', but submodule alignment failed; "
                f"the working tree may be partially aligned. {exc}\n"
                f"See the Git error above. Resolve the reported problem, then retry with: "
                f"jailbee branch {resolved}"
            ) from exc
        raise SyncError(f"Could not align host submodules to '{resolved}': {exc}") from exc
    report = submodules.report_submodule_branches(git.run_capture, str(cfg.repo_root))
    return resolved, report


def checkout_submodules_in_container(
    cfg: Config, incus: Incus, short: str, *, branch: str | None = None
) -> tuple[str, list[tuple[str, str | None]]]:
    """Place a container's submodules on its branch (or ``branch`` override),
    recursively, and return ``(resolved branch, report)``.

    Purely local (no host<->container transport). Refuses mount mode and a
    stopped container.
    """
    from jailbee.config import CONTAINER_USERNAME
    from jailbee.lifecycle import container_repo_dir, resolve_container_name

    full_name = resolve_container_name(cfg, incus, short)

    mode = incus.config_get(full_name, "user.jailbee.mode")
    if mode == "mount":
        raise SyncError(
            f"container '{short}' is in mount mode — host and container share "
            f"the working tree, so submodule checkout is not applicable."
        )
    if not _container_is_running(incus, full_name):
        raise SyncError(f"Container '{short}' is not running. Start it with: jailbee start {short}")

    resolved = branch if branch is not None else incus.config_get(full_name, "user.jailbee.branch")
    if not resolved:
        raise SyncError(
            f"container '{short}' has no recorded branch (user.jailbee.branch); pass a "
            f"branch explicitly (`jailbee branch <branch> --container {short}`)."
        )

    repo_dir = container_repo_dir(cfg, incus, full_name)
    uid = cfg.container_user.uid
    git_env = {
        "HOME": f"/home/{CONTAINER_USERNAME}",
        "USER": CONTAINER_USERNAME,
        "LOGNAME": CONTAINER_USERNAME,
    }
    submodules.update_submodules_in_container(
        incus, full_name, repo_dir=repo_dir, uid=uid, env=git_env, branch=resolved
    )
    run = submodules._container_runner(incus, full_name, uid=uid, env=git_env)
    report = submodules.report_submodule_branches(run, repo_dir)
    return resolved, report


def _dangling_gitlinks(
    cfg: Config,
    incus: Incus,
    container: str,
    repo_dir: str,
    fetch_result: FetchResult,
    *,
    exclude: tuple[str | None, ...] = (),
) -> tuple[DanglingGitlink, ...]:
    """Check the gitlinks just fetched from `container`, after the submodule
    transport, and keep its `DANGLING_GITLINKS_LABEL` in step (#194).

    The label carries open findings across transports: each one is rechecked
    until a transport resolves it, however the range of new commits moves
    (a host branch placed by `fetch`, a later `pull`, a same-SHA `done`).
    The previous fetch of the same ref (`fetch_result.old_oid`) and the
    `exclude` commits bound the range of new commits to check.
    """
    label = submodules.DANGLING_GITLINKS_LABEL
    current = incus.config_get(container, label)
    found = submodules.find_dangling_gitlinks(
        Path(cfg.repo_root),
        fetch_result.new_oid,
        exclude=tuple(x for x in (fetch_result.old_oid, *exclude) if x),
        recheck=tuple(submodules.dangling_from_label(current)),
        published=submodules.published_in_container(
            incus, container, repo_dir, uid=cfg.container_user.uid
        ),
    )
    value = submodules.dangling_to_label(found)
    if value != (current if isinstance(current, str) else ""):
        if value:
            incus.config_set(container, label, value)
        else:
            incus.config_unset(container, label)
    return tuple(found)


def _with_anchors(
    cfg: Config,
    incus: Incus,
    result: MergeResult,
    dangling: tuple[DanglingGitlink, ...],
) -> MergeResult:
    """Attach the dangling-gitlink findings, then re-anchor every container
    based on the branch the merge landed in. `dangling` has no default so
    every return path of `merge_from_container` has to pass it."""
    result = replace(result, dangling_gitlinks=dangling)
    if result.into_branch is None:
        return result
    return replace(result, anchors_refreshed=refresh_bases_for(cfg, incus, result.into_branch))


def merge_from_container(
    cfg: Config,
    incus: Incus,
    short: str,
    *,
    branch: str | None = None,
    ff: FfPolicy = "auto",
    into: str | None = None,
    allow_checkout: bool = False,
    tags: TagPolicy = "reachable",
) -> MergeResult:
    """Fetch + merge the container's branch into its base branch.

    The merge target defaults to the container's base branch
    (``user.jailbee.base_branch``), overridable with ``into``. There are
    three merge paths, and ``ff`` governs the first and third differently
    from the second:

    1. **In place** (``target == current`` HEAD): ``ff="never"`` writes a
       ``--no-ff`` merge commit, ``ff="always"`` requires ``--ff-only``, and
       ``ff="auto"`` passes neither flag — git's own default, which
       fast-forwards when the target is strictly behind and writes a merge
       commit otherwise. The provenance message is passed under every
       policy; git ignores ``-m`` when the merge actually fast-forwards.

    2. **Different target, fast-forwardable**: the target ref is moved at
       ref level by ``git.fast_forward_branch`` — no merge commit, and no
       checkout unless ``allow_checkout`` is set, in which case a courtesy
       ``git.checkout_branch`` follows the ref move. This path is
       **policy-independent by design** — a
       non-checked-out target that is strictly behind is fast-forwarded
       under every value of ``ff``. Honouring ``never`` here would mean
       checking out a branch the user did not ask to check out, purely to
       manufacture a merge commit; it is a ref move, not a merge.

    3. **Different target, diverged**: refused with ``SyncError`` unless
       ``allow_checkout`` is set. With ``allow_checkout``, ``ff="always"``
       still refuses (reaching this path at all means the branches have
       diverged, which a fast-forward-only policy cannot satisfy); otherwise
       the target is checked out and merged via ``_merge_via_checkout``
       (``ff="never"`` forces a merge commit, ``ff="auto"`` lets git decide),
       leaving host HEAD on the target.

     Every successful path re-anchors all running containers based on the
     branch the merge landed in. Cleanup is handled separately by
     ``run_post_merge_cleanup``.
    """
    from jailbee.lifecycle import container_repo_dir, resolve_container_name

    # The target is settled before anything is fetched, so a restricted
    # remote session is refused before a single ref moves.
    full_name = resolve_container_name(cfg, incus, short)
    base_label = incus.config_get(full_name, "user.jailbee.base_branch")
    base_branch = base_label if isinstance(base_label, str) and base_label else None
    target = into if into is not None else base_branch
    current = git.get_current_branch(cfg.repo_root)
    if target is None:
        target = current  # legacy fallback: merge into HEAD

    if target == current:
        _refuse_remote_tree_write(
            f"Merging into '{target}', the branch checked out on the host,",
            "Pull into another host branch with --into, or check out another "
            "branch on the host first.",
        )
    elif allow_checkout:
        _refuse_remote_tree_write("`--checkout`", "Pull without it to update the ref only.")

    fetch_result = fetch_from_container(cfg, incus, short, branch=branch, tags=tags)
    container_branch = fetch_result.branch
    fetched_ref = f"refs/jailbee/{short}/{container_branch}"

    repo_dir = container_repo_dir(cfg, incus, full_name)
    try:
        submodules.transport_submodules_to_host(cfg, incus, full_name, short, repo_dir=repo_dir)
    except submodules.SubmoduleError as exc:
        raise SyncError(str(exc)) from exc
    dangling = _dangling_gitlinks(cfg, incus, full_name, repo_dir, fetch_result)

    if target == current:
        # In-place path: HEAD IS the target branch.
        pre_merge_head = git.rev_parse(cfg.repo_root, "HEAD")

        _move_host_head(
            cfg,
            target=fetched_ref,
            base=_merge_base(cfg, fetched_ref),
            label=target or fetched_ref,
            op=lambda: _merge_host_ref(
                cfg, fetched_ref, container_branch, short, ff, location=f"cd {cfg.repo_root}"
            ),
        )
        head_oid = git.rev_parse(cfg.repo_root, "HEAD")
        if head_oid is None:
            raise SyncError("merge succeeded but HEAD did not resolve")
        submodules.update_submodules_on_host(cfg.repo_root, branch=target)
        result = MergeResult(
            fetch=fetch_result,
            branch=container_branch,
            head_oid=head_oid,
            into_branch=target,
            pre_merge_head=pre_merge_head,
        )
        return _with_anchors(cfg, incus, result, dangling)

    # target != current here; both-None is caught by target == current above
    assert target is not None, "both target and current are None — should have merged in place"

    if allow_checkout and git.host_tree_dirty(cfg.repo_root):
        raise SyncError(
            f"Host working tree is dirty; --checkout needs a clean tree to "
            f"check out '{target}'. Commit or stash first."
        )

    # Capture the target branch's OLD tip before any operation moves it.
    pre_merge_head = git.rev_parse(cfg.repo_root, f"refs/heads/{target}")
    tracking_base = None
    can_fast_forward = True
    if pre_merge_head is None:
        tracking_base = git.rev_parse(cfg.repo_root, f"refs/remotes/{cfg.upstream_remote}/{target}")
        if tracking_base is not None:
            pre_merge_head = tracking_base
            ancestor = git.is_ancestor(cfg.repo_root, tracking_base, fetched_ref)
            if ancestor is None:
                raise SyncError(
                    f"Cannot check fetched base '{target}' against container '{short}'."
                )
            can_fast_forward = ancestor

    if can_fast_forward and git.fast_forward_branch(cfg.repo_root, target, fetched_ref):
        head_oid = git.rev_parse(cfg.repo_root, fetched_ref)
        if head_oid is None:
            raise SyncError("fast-forward succeeded but ref did not resolve")
        # Keep submodule branches aligned without requiring a host checkout.
        submodules.place_branches_from_commit(cfg.repo_root, head_oid, target)
        if allow_checkout:
            _move_host_head(
                cfg,
                target=target,
                label=target,
                op=lambda: git.checkout_branch(cfg.repo_root, target),
            )
            submodules.update_submodules_on_host(cfg.repo_root, branch=target)
        result = MergeResult(
            fetch=fetch_result,
            branch=container_branch,
            head_oid=head_oid,
            into_branch=target,
            pre_merge_head=pre_merge_head,
        )
        return _with_anchors(cfg, incus, result, dangling)

    if not allow_checkout:
        also_ff_always = (
            " Note: with --ff (or pull.ff: always), --checkout will refuse this "
            "same divergence too — drop --ff, or set pull.ff to 'auto'/'never', "
            "before retrying."
            if ff == "always"
            else ""
        )
        raise SyncError(
            f"Base branch '{target}' has diverged from container '{short}' and "
            f"is not the checked-out branch, so it can't be fast-forwarded in "
            f"place. Re-run with --checkout to check it out and merge, or "
            f"check it out yourself and run 'jailbee git pull {short}'.{also_ff_always}"
        )

    if ff == "always":
        raise SyncError(
            f"Target branch '{target}' has diverged from container '{short}', and "
            f"--ff (or pull.ff: always) asks for a fast-forward only. Re-run "
            f"without --ff to merge, or resolve the divergence first."
        )

    if tracking_base is not None:
        # Seed the missing local target from the fetched base, never the container tip.
        if not git.update_ref(cfg.repo_root, f"refs/heads/{target}", tracking_base, old_oid=""):
            raise SyncError(f"Could not create local base branch '{target}'; retry the pull.")

    result = _merge_via_checkout(
        cfg, fetch_result, short, container_branch, fetched_ref, target, pre_merge_head, ff
    )
    return _with_anchors(cfg, incus, result, dangling)


def _merge_host_ref(
    cfg: Config,
    fetched_ref: str,
    container_branch: str,
    short: str,
    ff: FfPolicy,
    *,
    location: str,
) -> None:
    """Merge a fetched ref, resolving gitlinks only when merge commits are allowed."""
    if ff == "always":
        git.merge_ref(cfg.repo_root, fetched_ref, message=None, no_ff=False, ff_only=True)
        return
    try:
        git.merge_ref(
            cfg.repo_root,
            fetched_ref,
            message=f"Merge branch '{container_branch}' from container {short}",
            no_ff=(ff == "never"),
            ff_only=False,
        )
    except git.GitError:
        _resolve_gitlinks_and_commit_host(cfg, branch=container_branch, location=location)


def _merge_via_checkout(
    cfg: Config,
    fetch_result: FetchResult,
    short: str,
    container_branch: str,
    fetched_ref: str,
    target: str,
    pre_merge_head: str | None,
    ff: FfPolicy,
) -> MergeResult:
    """Check out ``target``, merge ``fetched_ref``, and stay on ``target``.

    The caller has already verified the working tree is clean and refused
    ``ff == "always"`` (reaching this function at all means the branches have
    diverged, which a fast-forward-only policy cannot satisfy). On a merge
    conflict the host is left on ``target`` in merge state so the user can
    resolve it; a ``SyncError`` carries the hint.
    """
    _move_host_head(
        cfg,
        target=target,
        label=target,
        op=lambda: git.checkout_branch(cfg.repo_root, target),
    )

    _move_host_head(
        cfg,
        target=fetched_ref,
        base=_merge_base(cfg, fetched_ref),
        label=target,
        op=lambda: _merge_host_ref(
            cfg,
            fetched_ref,
            container_branch,
            short,
            ff,
            location=f"cd {cfg.repo_root}  # on '{target}' in merge state; resolve, commit",
        ),
    )
    head_oid = git.rev_parse(cfg.repo_root, "HEAD")
    if head_oid is None:
        raise SyncError("merge succeeded but HEAD did not resolve")
    submodules.update_submodules_on_host(cfg.repo_root, branch=target)
    return MergeResult(
        fetch=fetch_result,
        branch=container_branch,
        head_oid=head_oid,
        into_branch=target,
        pre_merge_head=pre_merge_head,
    )


def _refresh_submodule_base_anchors(
    cfg: Config, incus: Incus, full_name: str, *, base_branch: str
) -> None:
    """Re-pin submodule base anchors inside the container after the superproject
    base ref moved. Best-effort — a refresh problem must not fail the caller."""
    from jailbee.lifecycle import container_repo_dir

    try:
        branch = incus.config_get(full_name, "user.jailbee.branch")
        if not branch:
            return
        repo_dir = container_repo_dir(cfg, incus, full_name)
        run = submodules._container_runner(incus, full_name, uid=cfg.container_user.uid)
        submodules.seed_submodule_base_anchors(
            run, repo_dir, base_branch=base_branch, container_branch=branch
        )
    except (IncusError, git.GitError):
        pass


def refresh_container_base(
    cfg: Config, incus: Incus, full_name: str, *, base_branch: str, force: bool = True
) -> bool:
    """Sync the host's `base_branch` tip into the container's `refs/jailbee/base/<base_branch>`.

    Local branches take precedence, with the fetched upstream ref as fallback.
    The anchor is used by bridge plans and container-side operations; live status
    comparisons resolve the host target independently. Unlike `refs/remotes/origin/*`,
    the `refs/jailbee/*` namespace is untouched by an in-container `git fetch`.

    Best-effort: returns True if the ref was pushed, False if the host base
    does not resolve or the transport fails. Never raises — a refresh problem
    must not fail the surrounding pull/push/new.

    ``force=False`` pushes without the leading ``+``: git then rejects an
    update that is not a fast-forward of the current anchor, and this returns
    False. Boot uses it — there nothing moved ``refs/heads/<base>``, which for
    a base never checked out on the host is often *older* than the
    ``origin/<base>`` the anchor was seeded from, and a forced push would move
    the anchor backwards. The push is always quiet: callers report the
    outcome themselves.
    """
    anchor_ref = f"refs/heads/{base_branch}"
    if git.rev_parse(cfg.repo_root, anchor_ref) is None:
        anchor_ref = f"refs/remotes/{cfg.upstream_remote}/{base_branch}"
        if git.rev_parse(cfg.repo_root, anchor_ref) is None:
            return False
    try:
        url = _build_receive_url(cfg, incus, full_name)
        git.push_url(
            cfg.repo_root,
            url,
            f"{'+' if force else ''}{anchor_ref}:refs/jailbee/base/{base_branch}",
            quiet=True,
        )
    except (git.GitError, IncusError):
        return False
    _refresh_submodule_base_anchors(cfg, incus, full_name, base_branch=base_branch)
    return True


def refresh_bases_for(cfg: Config, incus: Incus, branch: str) -> tuple[str, ...]:
    """Re-anchor every running container of this repo whose base is `branch`.

    Called after a command has set or confirmed the host's `refs/heads/<branch>`
    — checkout, fetch, pull into it — so `jailbee ls` AHEAD follows the host
    branch for *every* container based on it, not only the one the command
    named. Re-anchoring a container whose work is not in `branch` is harmless:
    the probe diffs `base...HEAD`, so a newer base still reports only that
    container's own commits.

    Skips stopped containers (a push needs a running `receive-pack`; boot
    catches them up) and mount-mode ones (they share the host's `.git`).
    Returns the short names that were re-anchored, in listing order. Never
    raises.
    """
    from jailbee.lifecycle import list_containers, short_name

    try:
        infos = list_containers(cfg, incus, fast=True)
    except IncusError:
        return ()
    refreshed: list[str] = []
    for info in infos:
        if info.base_branch != branch or info.state != "Running" or info.mode == "mount":
            continue
        if refresh_container_base(cfg, incus, info.name, base_branch=branch):
            refreshed.append(short_name(cfg, info.name))
    return tuple(refreshed)


def ff_container_branch(
    incus: Incus,
    full_name: str,
    repo_dir: str,
    *,
    branch: str,
    new_oid: str,
    uid: int,
) -> LocalBranchUpdate:
    """Fast-forward the container's own ``refs/heads/<branch>`` to ``new_oid``.

    The transport writes only the ``refs/jailbee/*`` namespace, so without this
    a container's local ``dev`` sits at whatever ``git clone`` gave it — and an
    in-container ``git rebase dev`` silently uses a stale base. Nor can the
    container fix that itself: its ``origin`` is the real upstream URL, so a
    ``git fetch`` there needs network and credentials. The objects are already
    present, pushed as ``refs/jailbee/host/<branch>`` by the caller.

    A ref write rather than a refspec, deliberately. A rejected refspec makes
    the whole ``git push`` exit non-zero (`git.push_url`), which would fail a
    push whose load-bearing refs all landed, and git's inherited output would
    print a multi-line rejection at the user.

    Strictly fast-forward, and never HEAD's own branch:

    * HEAD's branch is skipped (``"checked-out"``). Moving it would leave the
      index and worktree describing a commit the branch no longer points at —
      and ``receive.denyCurrentBranch`` refuses a push into it for the same
      reason. `push_and_merge` already advances that branch with its
      ``--ff-only`` merge. A detached HEAD collides with nothing, so it
      proceeds.
    * An absent branch is created; an already-equal one is left alone.
    * A branch that is not an ancestor of ``new_oid`` is reported
      (``"diverged"``) and left untouched — container-only commits are never
      discarded here.
    * The write uses ``update-ref``'s compare-and-swap form, so a commit made
      in the container between the read and the write loses the race rather
      than the commit.

    Best-effort, like `refresh_container_base`: never raises, and reports a
    transport or git failure as ``"failed"``.
    """
    run = submodules._container_runner(incus, full_name, uid=uid)
    ref = f"refs/heads/{branch}"

    # Non-zero here means detached HEAD: no checked-out branch to collide
    # with. A dead container also lands here, and is caught by the write below.
    on_branch, head = run(repo_dir, ["symbolic-ref", "--quiet", "--short", "HEAD"])
    if on_branch and head.strip() == branch:
        return LocalBranchUpdate(branch, "checked-out", None, new_oid)

    old_oid = _container_ref_oid(incus, full_name, repo_dir, ref, uid=uid)
    if old_oid is None:
        created, _ = run(repo_dir, ["update-ref", ref, new_oid])
        return LocalBranchUpdate(branch, "created" if created else "failed", None, new_oid)
    if old_oid == new_oid:
        return LocalBranchUpdate(branch, "up-to-date", old_oid, new_oid)

    is_ancestor, _ = run(repo_dir, ["merge-base", "--is-ancestor", old_oid, new_oid])
    if not is_ancestor:
        return LocalBranchUpdate(branch, "diverged", old_oid, new_oid)

    moved, _ = run(repo_dir, ["update-ref", ref, new_oid, old_oid])
    return LocalBranchUpdate(branch, "fast-forwarded" if moved else "failed", old_oid, new_oid)


def retarget_container(
    cfg: Config,
    incus: Incus,
    short: str,
    new_base: str,
    source_ref: str | None = None,
    explicit: bool = True,
) -> RetargetResult:
    """Re-point container ``short`` at a new base branch.

    Used in stacked-PR chains: when the parent PR (e.g. ``feat/a``) merges
    to ``main``, the dependent container's base flips to ``main``. Pushes
    ``refs/jailbee/base/<new_base>`` into the container from the host branch,
    deletes the stale ``refs/jailbee/base/<old>`` ref, then updates the
    ``user.jailbee.base_branch`` label (label last, so a transport failure
    leaves it pointing at the old, still-seeded base). Does NOT merge the
    new base into the container's branch — that is ``jailbee git push --merge``.

    ``source_ref`` overrides the host ref the anchor is taken from, exactly as
    it does in `push_to_container`. Default is ``refs/heads/<new_base>``, falling
    back to ``refs/remotes/<upstream>/<new_base>`` without creating a local branch.
    `jailbee pr push --stacked` retargets onto a PR head, which lives in jailbee's
    own ``refs/jailbee/pr/<N>/head`` and deliberately in no branch at all — a
    same-named local branch, stale or ahead, must not decide the anchor. The
    ``user.jailbee.base_branch`` label still records ``new_base``: it names the
    branch the work is stacked on, not the ref the anchor came from.

    ``explicit`` (default) marks the new base as the user's own choice
    (``user.jailbee.base_explicit=true``), which `jailbee pr bind` then leaves
    alone; the PR-bind flow passes False for a base it derived from the PR
    (``false``: a later bind may replace it).
    """
    from jailbee import background
    from jailbee.lifecycle import (
        container_repo_dir,
        lookup_background_job,
        resolve_container_name,
    )

    full_name = resolve_container_name(cfg, incus, short)

    mode = incus.config_get(full_name, "user.jailbee.mode")
    if mode == "mount":
        raise SyncError(
            f"container '{short}' is in mount mode — host and container share "
            f"the working tree, so retarget is not applicable."
        )
    op = lookup_background_job(cfg, short)
    # A dead row (terminal phase, or its worker gone) no longer blocks retarget
    # — that was the branch's central scenario: autostart failed, the user
    # fixed it by hand, and kept working, so a stale `failed` row must not
    # refuse retarget forever. Only a genuinely live job blocks.
    if op is not None and not background.row_clearable(op):
        label = background.job_label(op.phase, op.pid, kind=op.op_kind)
        raise SyncError(
            f"Container '{short}' has a live background job ({label}); wait for it to finish."
        )
    if not _container_is_running(incus, full_name):
        raise SyncError(f"Container '{short}' is not running. Start it with: jailbee start {short}")

    anchor_ref = source_ref if source_ref is not None else f"refs/heads/{new_base}"
    base_oid = git.rev_parse(cfg.repo_root, anchor_ref)
    if base_oid is None and source_ref is None:
        anchor_ref = f"refs/remotes/{cfg.upstream_remote}/{new_base}"
        base_oid = git.rev_parse(cfg.repo_root, anchor_ref)
    if base_oid is None:
        raise SyncError(
            f"Base ref '{anchor_ref}' does not exist on host. Create or fetch it first."
            if source_ref is not None
            else f"Branch '{new_base}' does not exist on host (refs/heads/{new_base} or "
            f"{anchor_ref}). Create or fetch it first."
        )

    old_label = incus.config_get(full_name, "user.jailbee.base_branch")
    old_base = old_label if isinstance(old_label, str) and old_label else None
    if old_base == new_base:
        raise SyncError(f"Container '{short}' already targets base branch '{new_base}'.")

    url = _build_receive_url(cfg, incus, full_name)
    refspecs = [f"+{anchor_ref}:refs/jailbee/base/{new_base}"]
    if old_base is not None:
        refspecs.append(f":refs/jailbee/base/{old_base}")  # empty source = delete
    git.push_url_multi(cfg.repo_root, url, refspecs)

    _refresh_submodule_base_anchors(cfg, incus, full_name, base_branch=new_base)
    if old_base is not None:
        try:
            run = submodules._container_runner(incus, full_name, uid=cfg.container_user.uid)
            repo_dir = container_repo_dir(cfg, incus, full_name)
            submodules.delete_submodule_base_anchors(run, repo_dir, old_base)
        except (IncusError, git.GitError):
            pass

    incus.config_set(full_name, "user.jailbee.base_branch", new_base)
    incus.config_set(full_name, "user.jailbee.base_explicit", "true" if explicit else "false")

    return RetargetResult(old_base=old_base, new_base=new_base, base_oid=base_oid)


def push_to_container(
    cfg: Config,
    incus: Incus,
    short: str,
    *,
    source: str | None = None,
    prefer_ref: SourcePref | None = None,
    fetch: bool | None = None,
    source_ref: str | None = None,
    namespace: str = "host",
    tags: TagPolicy = "none",
    ff_local_branch: bool = True,
    timeout: float | None = None,
) -> PushResult:
    """Push `source` into container `short` as refs/jailbee/<namespace>/<source>.

    Transport only — does not run merge or rebase inside the container.
    Raises `SyncError` for user-visible problems (stopped container, mount
    mode, missing source branch). git failures bubble up as `GitError`.

    `prefer_ref` decides which host copy of `source` is authoritative and
    defaults to `cfg.push.push_from`; `fetch` refreshes the remote-tracking
    ref first and defaults to `cfg.push.autofetch`. Both only matter in
    `"origin"` mode — with `"local"` the fetch is skipped, since its result
    could not be used. The fetch is best-effort: callers that hold a ref no
    remote has (an unpushed local branch) must still be able to push, so a
    failure is reported through `PushResult.fetch_error` rather than raised.

    `source_ref` overrides that resolution with an exact host ref, and
    `source` degrades to a label for the container-side
    `refs/jailbee/<namespace>/<source>` destination. A PR head lives in
    jailbee's own `refs/jailbee/pr/<N>/head` (see `pr.pr_head_ref`) and
    deliberately in no branch at all, so nothing on the host is looked up or
    fetched — a same-named local branch, stale or ahead, must not decide what
    a `--pr` push sends.

    `namespace` defaults to `"host"` for a push originating on the host.
    Task 12 passes a source container's short name (as `"from/<short>"`) when
    relaying that container's branch instead, so the ref lands at
    `refs/jailbee/from/<short>/<source>` rather than colliding with the
    `refs/jailbee/host/*` namespace a real host push uses. The base-advance
    described below — re-anchoring `refs/jailbee/base/<base>` — is skipped
    whenever `namespace != "host"`: a same-named branch relayed from another
    container is a different branch that happens to share a name with this
    container's base, and must not silently change what `jailbee ls`'s AHEAD
    column measures against.

    ``tags`` is the host-to-container tag policy (``cfg.push.tags``, or the
    caller's flag). ``reachable`` resolves the set with `git.tags_reachable_from`
    rather than `git push --follow-tags`, which would drop lightweight tags. No
    tag refspec is ever forced.

    ``ff_local_branch=False`` skips `ff_container_branch`, so nothing outside
    the `refs/jailbee/*` destination moves and `PushResult.local_branch` is
    None. The orchestration import passes it: a child chooses its own branch
    name, and a child on (say) `dev` must not fast-forward the orchestrator's
    own `dev` to unreviewed commits.

    ``timeout`` bounds each git transport this call runs (None = unbounded).
    """
    from jailbee.lifecycle import container_repo_dir, resolve_container_name

    full_name = resolve_container_name(cfg, incus, short)

    mode = incus.config_get(full_name, "user.jailbee.mode")
    if mode == "mount":
        raise SyncError(
            f"container '{short}' is in mount mode — host and container share "
            f"the working tree, so push is not applicable. Use git on the host directly."
        )

    if not _container_is_running(incus, full_name):
        raise SyncError(f"Container '{short}' is not running. Start it with: jailbee start {short}")

    resolved_source = (
        source
        if source is not None
        else git.detect_default_branch(cfg.repo_root, cfg.upstream_remote)
    )

    host_ref: str | None
    if source_ref is not None:
        host_ref = source_ref
        fetched, fetch_error = (False, None)
        local_only = 0
    else:
        prefer: SourcePref = prefer_ref if prefer_ref is not None else cfg.push.push_from
        fetched, fetch_error = prefetch_push_source(
            cfg, source=resolved_source, prefer=prefer, fetch=fetch
        )

        host_ref = _resolve_host_source_ref(cfg, resolved_source, prefer=prefer)
        if host_ref is None:
            raise SyncError(
                f"Source branch '{resolved_source}' does not exist on host "
                f"(neither refs/heads/{resolved_source} nor "
                f"refs/remotes/{cfg.upstream_remote}/{resolved_source})."
            )
        local_only = (
            _count_local_only_commits(cfg, resolved_source, host_ref)
            if host_ref.startswith("refs/remotes/")
            else 0
        )

    new_oid = git.rev_parse(cfg.repo_root, host_ref)
    if new_oid is None:
        raise SyncError(f"Source ref '{host_ref}' did not resolve on host.")

    container_ref = f"refs/jailbee/{namespace}/{resolved_source}"
    repo_dir = container_repo_dir(cfg, incus, full_name)
    old_oid = _container_ref_oid(
        incus, full_name, repo_dir, container_ref, uid=cfg.container_user.uid
    )

    url = _build_receive_url(cfg, incus, full_name)
    host_refspec = f"+{host_ref}:{container_ref}"

    base_label = incus.config_get(full_name, "user.jailbee.base_branch")
    base_branch = base_label if isinstance(base_label, str) and base_label else None

    refspecs = [host_refspec]
    if namespace == "host" and base_branch is not None and resolved_source == base_branch:
        # Pushing the container's base branch — also advance the jailbee-managed
        # base ref so `jailbee ls` reflects the fresh base. Restricted to a real
        # host push: a same-named branch relayed from another container
        # (namespace != "host") is a different branch that happens to share a
        # name, and must not re-anchor the base.
        refspecs.append(f"+{host_ref}:refs/jailbee/base/{base_branch}")

    # Tag refspecs are never forced: a tag that already exists in the container
    # keeps pointing where it does. Re-pointing one stays a deliberate manual
    # `git push --force`, which is what stops a routine push from rewriting a
    # release tag.
    if tags == "all":
        refspecs.append("refs/tags/*:refs/tags/*")
    elif tags == "reachable":
        refspecs.extend(
            f"refs/tags/{name}:refs/tags/{name}"
            for name in git.tags_reachable_from(cfg.repo_root, host_ref)
        )
    elif tags == "none":
        pass
    else:
        assert_never(tags)

    if namespace == "host":
        # Transfer pinned submodule objects before the superproject ref.
        try:
            submodules.transport_submodules_to_container(
                cfg, incus, full_name, repo_dir=repo_dir, commit=new_oid, timeout=timeout
            )
        except submodules.SubmoduleError as exc:
            raise SyncError(str(exc)) from exc

    if len(refspecs) == 1:
        git.push_url(cfg.repo_root, url, refspecs[0], timeout=timeout)
    else:
        git.push_url_multi(cfg.repo_root, url, refspecs, timeout=timeout)

    return PushResult(
        source=resolved_source,
        source_ref=host_ref,
        container_ref=container_ref,
        old_oid=old_oid,
        new_oid=new_oid,
        fetched=fetched,
        fetch_error=fetch_error,
        local_only_commits=local_only,
        # After the transport, so the objects `new_oid` names are already in
        # the container. Best-effort by contract — it never raises.
        local_branch=(
            ff_container_branch(
                incus,
                full_name,
                repo_dir,
                branch=resolved_source,
                new_oid=new_oid,
                uid=cfg.container_user.uid,
            )
            if ff_local_branch
            else None
        ),
    )


def _sub_merge_message(branch: str) -> str:
    """Commit message used for an auto-created submodule merge commit."""
    return f"Merge for superproject merge of '{branch}'"


@dataclass(frozen=True)
class MergeProbe:
    """Relationship between a container's HEAD and a merge ref."""

    relation: Literal["contained", "fast_forward", "merge"]
    conflicts: tuple[str, ...]
    conflicted: bool = False


def probe_merge_in_container(
    incus: Incus, full_name: str, repo_dir: str, *, ref: str, uid: int
) -> MergeProbe:
    """Check the merge relationship without modifying the worktree."""
    comparisons: tuple[tuple[str, str, Literal["contained", "fast_forward"]], ...] = (
        (ref, "HEAD", "contained"),
        ("HEAD", ref, "fast_forward"),
    )
    for left, right, relation in comparisons:
        result = incus.exec_bytes(
            full_name,
            ["git", "-C", repo_dir, "merge-base", "--is-ancestor", left, right],
            uid=uid,
            timeout=incus.exec_timeout,
        )
        if result.returncode == 0:
            return MergeProbe(relation, ())
        if result.returncode != 1:
            stderr = result.stderr.decode("utf-8", errors="replace").strip()
            raise SyncError(f"cannot compare HEAD with {ref} in {full_name}: {stderr}")

    result = incus.exec_bytes(
        full_name,
        [
            "git",
            "-C",
            repo_dir,
            "merge-tree",
            "--write-tree",
            "--name-only",
            "--no-messages",
            "HEAD",
            ref,
        ],
        uid=uid,
        timeout=incus.exec_timeout,
    )
    if result.returncode not in (0, 1):
        stderr = result.stderr.decode("utf-8", errors="replace").strip()
        raise SyncError(f"merge check failed in {full_name}: {stderr}")
    conflicts: tuple[str, ...] = ()
    if result.returncode == 1:
        conflicts = tuple(
            dict.fromkeys(result.stdout.decode("utf-8", errors="replace").splitlines()[1:])
        )
    return MergeProbe("merge", conflicts, conflicted=result.returncode == 1)


def abort_merge_in_container(incus: Incus, full_name: str, repo_dir: str, *, uid: int) -> bool:
    """Best-effort cleanup of an in-progress merge."""
    try:
        incus.exec(full_name, ["git", "-C", repo_dir, "merge", "--abort"], uid=uid)
    except IncusError:
        return False
    return True


def _merge_ref_in_container(
    incus: Incus,
    full_name: str,
    repo_dir: str,
    *,
    ref: str,
    label: str,
    message: str,
    short: str,
    uid: int,
    ff_only: bool,
    resolve_gitlinks: bool = True,
) -> str:
    """Merge `ref` into whatever `full_name` has checked out; return the new HEAD.

    `label` is the user-facing name of what is being merged (a branch name),
    used in the errors and in the gitlink resolver's commit. `message` is the
    merge commit message, passed in rather than built here: a host push and a
    cross-container merge word it differently, and threading a sentence through
    `label` to fake that would be a lie in every error string. Ignored when
    `ff_only`.

    Shared by `push_and_merge` and `merge_container_into_container` so the
    gitlink conflict resolver, the index-lock discrimination and the
    `MergeConflictError` report exist once.

    Raises `SyncError` on an index-lock timeout or another failed merge, and
    `MergeConflictError` when conflicts remain after the gitlink resolver has
    run. Only the `MergeConflictError` path guarantees the container is left
    in merge state for manual resolution; a `SyncError` leaves it as git left
    it, which for a plain merge failure is no merge in progress at all.
    """
    from jailbee.config import CONTAINER_USERNAME

    merge_cmd = ["git", "-C", repo_dir, "merge"]
    if ff_only:
        merge_cmd.append("--ff-only")
    else:
        merge_cmd.extend(["-m", message])
    merge_cmd.append(ref)

    # `incus exec --user UID` doesn't derive HOME/USER/LOGNAME from
    # /etc/passwd. Git needs HOME to find ~/.config/git/config (where
    # `git_identity` writes user.name / user.email) — without it, the merge commit fails
    # with "Committer identity unknown". See _attach_shell in cli.py.
    git_env = {
        "HOME": f"/home/{CONTAINER_USERNAME}",
        "USER": CONTAINER_USERNAME,
        "LOGNAME": CONTAINER_USERNAME,
    }

    run = submodules._container_runner(incus, full_name, uid=uid, env=git_env)
    head = _container_ref_oid(incus, full_name, repo_dir, "HEAD", uid=uid)
    try:
        ok, base_out = run(repo_dir, ["merge-base", "HEAD", ref])
        vanishing = (
            submodules.vanishing_submodules(
                run, repo_dir, head=head, target=ref, base=base_out.strip() if ok else None
            )
            if head is not None
            else []
        )
        submodules.assert_vanishing_clean(run, repo_dir, vanishing, target_label=label)
    except submodules.SubmoduleError as exc:
        raise SyncError(str(exc)) from exc

    try:
        _exec_container_git_write(incus, full_name, merge_cmd, uid=uid, env=git_env)
    except IncusError as exc:
        # Checked before the merge-state probe: a lock failure is never a
        # conflict, but `git merge` can have written MERGE_HEAD before it hit
        # the lock, which would send an unfinished merge down the gitlink
        # conflict resolver.
        if _index_lock_held(exc):
            raise SyncError(_index_lock_message(short, repo_dir, "merge")) from exc
        failure = str(exc).lower()
        if "merging is not possible because you have unmerged files" in failure or (
            "you have not concluded your merge" in failure
        ):
            raise SyncError(f"git merge failed in container '{short}': {exc}") from exc
        if not _container_has_merge_in_progress(incus, full_name, repo_dir):
            raise SyncError(f"git merge failed in container '{short}': {exc}") from exc
        if not resolve_gitlinks:
            raise MergeConflictError(
                f"Merge of '{label}' in container '{short}' hit conflicts.",
                report=ConflictReport(
                    resolution=submodules.GitlinkResolution(resolved=[], unresolved=[]),
                    nongitlink=[],
                    branch=label,
                    location=f"jailbee shell {short}\ncd {repo_dir}",
                ),
            ) from exc
        report = submodules.resolve_gitlink_conflicts(
            run, repo_dir, message=_sub_merge_message(label)
        )
        if submodules._has_unmerged(run, repo_dir):
            raise MergeConflictError(
                f"Merge of '{label}' in container '{short}' hit "
                f"conflicts — see the submodule report below.",
                report=ConflictReport(
                    resolution=report,
                    nongitlink=submodules._nongitlink_unmerged_paths(run, repo_dir),
                    branch=label,
                    location=f"jailbee shell {short}\ncd {repo_dir}",
                ),
            ) from exc
        # All conflicts were gitlink pointers the resolver staged — finalize.
        incus.exec(
            full_name,
            ["git", "-C", repo_dir, "commit", "--no-edit"],
            uid=uid,
            env=git_env,
        )
        # Fall through to the post-merge tail (prune + update_submodules_in_container + head).

    try:
        if vanishing:
            submodules.prune_vanished_worktrees(
                run,
                repo_dir,
                vanishing,
                fs=submodules.ContainerFs(incus, full_name, uid=uid),
                target_label=label,
            )
        submodules.update_submodules_in_container(
            incus, full_name, repo_dir=repo_dir, uid=uid, env=git_env
        )
        return _container_head_oid(incus, full_name, repo_dir, uid=uid)
    except (submodules.SubmoduleError, IncusError, SyncError) as exc:
        try:
            merged_head = _container_head_oid(incus, full_name, repo_dir, uid=uid)
        except (SyncError, IncusError):
            merged_head = None
        raise PostMergeError(str(exc), merged_head) from exc


def compute_submodule_moves(
    repo_root: Path, old: str | None, new: str | None
) -> list[SubmoduleMove]:
    """Gitlinks that moved between superproject commits ``old`` and ``new``.

    The host entry point, and the one the CLI calls: it keeps `cli.py` from
    having to know which `GitRun` reads the host. A merge that ran inside a
    container reads the container instead — see :func:`_submodule_moves_between`.
    """
    return _submodule_moves_between(git.run_capture, str(repo_root), old, new)


def _submodule_moves_between(
    run: GitRun, repo_dir: str, old: str | None, new: str | None
) -> list[SubmoduleMove]:
    """Gitlinks that moved between superproject commits ``old`` and ``new``.

    ``run`` decides *where* the repositories are read — `git.run_capture` for
    the host, `submodules._container_runner(...)` for a container — and
    ``repo_dir`` is the superproject's directory there. Commit counts and
    shortstats come from the sub-repo at ``<repo_dir>/<path>``; objects are
    present after submodule transport.

    The path join is POSIX (a plain ``/``) rather than `pathlib`: half the
    callers name a path inside a Linux container, where the host's separator
    would be wrong to apply.

    Best-effort: any sub-repo query failure degrades to zero counts.
    """
    from jailbee.git_status import _shortstat_ints

    if not old or not new or old == new:
        return []
    ok, raw = run(repo_dir, ["diff", "--raw", "--abbrev=40", f"{old}..{new}"])
    if not ok:
        return []
    moves: list[SubmoduleMove] = []
    for line in raw.splitlines():
        if not line.strip() or "\t" not in line:
            continue
        meta, _, path = line.partition("\t")
        path = path.split("\t")[0]  # rename: take the old path; rare, accepted
        parts = meta.lstrip(":").split()
        if len(parts) < 4:
            continue
        om, nm, os_sha, ns_sha = parts[0], parts[1], parts[2], parts[3]
        if om != "160000" and nm != "160000":
            continue
        sub = f"{repo_dir}/{path}"
        old_zero = set(os_sha) == {"0"}
        new_zero = set(ns_sha) == {"0"}
        if old_zero:
            # New submodule: the commit count would walk its entire history,
            # which is both misleading and expensive.  The pull report renders
            # "new → <sha>" with no count, so 0 is both cheaper and consistent
            # with the jailbee-ls probe (git_status.py), which also reports 0 here.
            status, commits, ins, dels = "new", 0, 0, 0
            old_out, new_out = None, ns_sha
        elif new_zero:
            status, commits, ins, dels = "removed", 0, 0, 0
            old_out, new_out = os_sha, None
        else:
            status = "modified"
            commits = _count(run, sub, f"{os_sha}..{ns_sha}")
            ok2, ss = run(sub, ["diff", "--shortstat", f"{os_sha}..{ns_sha}"])
            ins, dels = _shortstat_ints(ss) if ok2 else (0, 0)
            old_out, new_out = os_sha, ns_sha
        moves.append(SubmoduleMove(path, old_out, new_out, status, commits, ins, dels))
    return moves


def _count(run: GitRun, sub: str, rev: str) -> int:
    ok, out = run(sub, ["rev-list", "--count", rev])
    return int(out.strip()) if ok and out.strip().isdigit() else 0


_REPORT_RULE = "── Submodules " + "─" * 22


def render_submodule_report(
    *,
    moves: Sequence[SubmoduleMove] | None = None,
    conflict: ConflictReport | None = None,
) -> str | None:
    """Render the delimited submodule report block, or None if empty.

    Used by ``jailbee pull`` after git's own output so it is not buried.
    """
    if conflict is not None:
        return _render_conflict_report(conflict)
    if not moves:
        return None
    lines = [_REPORT_RULE]
    for m in moves:
        if m.status == "new":
            detail = f"new → {(m.new_sha or '')[:7]}"
        elif m.status == "removed":
            detail = f"{(m.old_sha or '')[:7]} → removed"
        else:
            detail = (
                f"{(m.old_sha or '')[:7]}..{(m.new_sha or '')[:7]}  "
                f"({m.commits} commits, +{m.ins} -{m.dels})"
            )
        lines.append(f"  ✓ {m.path}  {detail}")
    return "\n".join(lines)


# What each unresolved reason means, in the user's terms rather than the
# resolver's. Keys are `submodules.UnresolvedSub.reason` values.
_UNRESOLVED_LABELS = {
    "content-conflict": "file conflicts",
    "nested-conflict": "nested submodule conflict",
    "dirty": "working tree dirty — commit or stash, then re-run",
    "deleted-side": "gitlink on one side only — pick a side by hand",
}


def _unresolved_lines(subs: list[submodules.UnresolvedSub], marker: str) -> list[str]:
    """Aligned ``<marker> <path>  <label>`` lines, each followed by its git output."""
    width = max(len(u.path) for u in subs)
    lines: list[str] = []
    for u in subs:
        label = _UNRESOLVED_LABELS.get(u.reason, u.reason)
        lines.append(f"    {marker} {u.path.ljust(width)}  {label}")
        lines.extend(f"        {outline}" for outline in u.output.splitlines())
    return lines


def _render_conflict_report(conflict: ConflictReport) -> str:
    """Group the outcome by what the user has to do about it.

    Auto-merged submodules need nothing; the ones git left mid-merge need
    resolving and committing; the skipped ones were never touched and need a
    different fix, so they are deliberately kept out of the resolve list.
    """
    r = conflict.resolution
    in_merge = [u for u in r.unresolved if u.in_merge_state]
    skipped = [u for u in r.unresolved if not u.in_merge_state]

    lines = [_REPORT_RULE]
    if r.resolved:
        lines.append(f"  auto-merged ({len(r.resolved)}):")
        lines.extend(f"    ✓ {path}" for path in r.resolved)
    if in_merge:
        lines.append(f"  in merge state — resolve these ({len(in_merge)}):")
        lines.extend(_unresolved_lines(in_merge, "✗"))
    if skipped:
        lines.append(f"  skipped, not touched ({len(skipped)}):")
        lines.extend(_unresolved_lines(skipped, "•"))
    if conflict.nongitlink:
        lines.append(
            f"  superproject also has non-submodule conflicts: {', '.join(conflict.nongitlink)}"
        )
    lines.append("  superproject left in merge state")
    lines.append("")
    lines.append("  to finish:")
    lines.extend(f"    {line}" for line in conflict.location.splitlines())
    if in_merge:
        lines.append("    # in each submodule above: resolve, then  git add -A && git commit")
    lines.append("    git add <paths> && git commit")
    return "\n".join(lines)


def _resolve_gitlinks_and_commit_host(cfg: Config, *, branch: str, location: str) -> None:
    """After a host superproject merge conflict, auto-merge submodule gitlinks.

    On a clean resolution, finalize the merge commit. Otherwise raise
    ``MergeConflictError`` (a ``SyncError`` subclass) carrying a
    ``ConflictReport``, leaving the host in merge state for the user.
    """
    top = str(cfg.repo_root)
    report = submodules.resolve_gitlink_conflicts(
        git.run_capture, top, message=_sub_merge_message(branch)
    )
    if submodules._has_unmerged(git.run_capture, top):
        raise MergeConflictError(
            f"Merge of '{branch}' hit conflicts — see the submodule report below.",
            report=ConflictReport(
                resolution=report,
                nongitlink=submodules._nongitlink_unmerged_paths(git.run_capture, top),
                branch=branch,
                location=location,
            ),
        )
    ok, _ = git.run_capture(top, ["commit", "--no-edit"])
    if not ok:
        raise SyncError("Submodule gitlinks resolved, but finalizing the merge commit failed.")


def _decide_fast_forward_only(
    incus: Incus,
    full_name: str,
    repo_dir: str,
    *,
    ref: str,
    source: str,
    container_branch: str,
    no_ff: bool | None,
    confirm: ConfirmFn | None,
    short: str,
    uid: int,
    declined_hint: str,
) -> bool:
    """Whether a merge of `ref` into the container's HEAD runs `--ff-only`.

    `no_ff` is the tri-state `push_and_merge` and
    `merge_container_into_container` both take: `True` always makes a merge
    commit, `False` always demands a fast-forward, and `None` is automatic —
    `--ff-only` when the container is already on `source`, a merge commit
    otherwise. A same-name branch is a copy of the one arriving, so a merge
    commit there would be noise — unless the container has commits of its own,
    in which case no fast-forward exists and `confirm` is asked whether to make
    a merge commit instead. `confirm=None` is the non-interactive path and
    raises naming `--no-ff` rather than guessing.

    Raises `SyncError` when the merge cannot or may not go ahead; nothing has
    been merged then, and `declined_hint` closes the declined message with what
    the caller's own command needs to finish the job.
    """
    from jailbee.tui import warn_plain

    if no_ff is not None:
        return not no_ff
    if container_branch != source:
        return False
    divergence = _container_divergence(incus, full_name, repo_dir, ref, uid=uid)
    # `divergence is None` is "unknown", and falls through to `--ff-only` on
    # purpose — see `_container_divergence`.
    if divergence is None or divergence[0] == 0:
        return True
    report = _divergence_report(source, container_branch, divergence[0], divergence[1])
    if confirm is None:
        raise SyncError(
            f"{report}\nRe-run with --no-ff to merge with a merge commit instead, "
            f"or resolve it yourself in `jailbee shell {short}`."
        )
    warn_plain(report)
    if not confirm("Merge with a merge commit instead?"):
        raise SyncError(
            f"Merge of '{source}' into '{container_branch}' declined — a "
            f"fast-forward is not possible and no merge commit was made. {declined_hint}"
        )
    return False


def push_and_merge(
    cfg: Config,
    incus: Incus,
    short: str,
    *,
    source: str | None = None,
    prefer_ref: SourcePref | None = None,
    fetch: bool | None = None,
    source_ref: str | None = None,
    no_ff: bool | None = None,
    confirm: ConfirmFn | None = None,
    tags: TagPolicy = "none",
) -> MergeInContainerResult:
    """Push host's `source` into container and merge it into the current branch.

    Preflights (dirty tree, in-progress merge/rebase, detached HEAD) run
    inside the container before the push so a failure does not leave a
    partially-populated refs/jailbee/host/* ref. Conflicts raise SyncError
    with a hint pointing at `jailbee shell <short>`; the container is left in
    merge state for manual resolution.

    `no_ff` picks how the merge runs, and is a tri-state:

    - `None` (default) — automatic, and what every caller wanted before this
      parameter existed: a merge commit when the container is on some other
      branch, `--ff-only` when it is already on `source`. If that
      fast-forward is impossible, `confirm` is asked whether to make a merge
      commit instead; without a `confirm` it raises rather than guessing.
    - `True` (`--no-ff`) — always a merge commit, and never a prompt: the
      user has already answered the question the prompt would ask.
    - `False` (`--ff`) — always `--ff-only`, so a divergence is a failure by
      request.

    The automatic case used to force `--ff-only` on a matching branch with no
    way out, which made `jailbee push --pr --merge` unusable the moment a
    review container had commits of its own: `--pr` pushes the PR head, so
    the container is on that branch *by construction* and the ff-only path
    was the only one it could take.

    `confirm=None` is the non-interactive path (no TTY, a script, the
    detached background worker) — it must never block on stdin, so it is an
    error rather than a prompt.

    `prefer_ref` / `fetch` / `source_ref` / `tags` are forwarded to
    `push_to_container`.
    """
    from jailbee.lifecycle import container_repo_dir, resolve_container_name

    full_name = resolve_container_name(cfg, incus, short)

    mode = incus.config_get(full_name, "user.jailbee.mode")
    if mode == "mount":
        raise SyncError(
            f"container '{short}' is in mount mode — host and container share "
            f"the working tree, so push is not applicable. Use git on the host directly."
        )
    if not _container_is_running(incus, full_name):
        raise SyncError(f"Container '{short}' is not running. Start it with: jailbee start {short}")

    repo_dir = container_repo_dir(cfg, incus, full_name)
    uid = cfg.container_user.uid
    container_branch = _run_container_preflights(incus, full_name, repo_dir, uid=uid)

    push_result = push_to_container(
        cfg,
        incus,
        short,
        source=source,
        prefer_ref=prefer_ref,
        fetch=fetch,
        source_ref=source_ref,
        tags=tags,
    )

    fast_forward_only = _decide_fast_forward_only(
        incus,
        full_name,
        repo_dir,
        ref=push_result.container_ref,
        source=push_result.source,
        container_branch=container_branch,
        no_ff=no_ff,
        confirm=confirm,
        short=short,
        uid=uid,
        declined_hint="The pushed ref is in place, so --no-ff will finish the job "
        "without pushing again.",
    )

    head_oid = _merge_ref_in_container(
        incus,
        full_name,
        repo_dir,
        ref=push_result.container_ref,
        label=push_result.source,
        message=f"Merge '{push_result.source}' from host",
        short=short,
        uid=uid,
        ff_only=fast_forward_only,
    )
    return MergeInContainerResult(
        push=push_result,
        container_branch=container_branch,
        fast_forward_only=fast_forward_only,
        head_oid=head_oid,
    )


def merge_container_into_container(
    cfg: Config,
    incus: Incus,
    source_short: str,
    target_short: str,
    *,
    branch: str | None = None,
    plain: bool = False,
    no_ff: bool | None = None,
    confirm: ConfirmFn | None = None,
    ff_local_branch: bool = True,
    require_clean_target: bool = True,
    timeout: float | None = None,
) -> MergeInContainerResult:
    """Merge container `source_short`'s branch into container `target_short`.

    The host is a relay, not a party: objects travel source -> host -> target and
    no host branch, index or superproject working tree is touched. (A host
    *sub*-repo can still be created — `transport_submodules_to_host` clones one
    for a submodule that was born inside the source container and the host has
    never seen.) The merge itself runs inside the target, on whatever it has
    checked out, so a conflict is resolved where the work is —
    `jailbee shell <target>` — rather than on the host.

    The target is preflighted (running, not mount mode, clean tree, no merge or
    rebase already in progress) **before** any transport, so a refusal never
    leaves half-populated `refs/jailbee/*` behind. The source needs no preflight
    of its own: `fetch_from_container` already refuses a stopped container, a
    missing clone and an unresolvable branch. That guarantee ends once the
    preflight passes: a failure partway through transport (in
    `transport_submodules_to_container` or `push_to_container`) can leave
    objects — and possibly a newly `git init`'d, still-detached sub-repo — in
    the target, alongside the refs already written on the host, with nothing
    rolled back.

    Two ref namespaces are in play and they are deliberately not the same
    shape. The superproject lands in the target at
    `refs/jailbee/from/<source>/<branch>` — the `from/` segment keeps a
    container literally named `host` out of `refs/jailbee/host/*` (which would
    re-arm the base-advance `push_to_container` guards against) and one named
    `base` out of `refs/jailbee/base/*`. The submodules keep the bare
    `refs/jailbee-sub/<source>/<path>/...` layout that
    `submodules.transport_submodules_to_host` wrote on the host, so the relay
    is a namespace-to-namespace copy. The host-side superproject ref read here
    is bare as well: it is `fetch_from_container`'s own output.

    `plain` stops after the transport, leaving `refs/jailbee/from/<source>/<branch>`
    in the target for inspection. Its `MergeInContainerResult` describes a
    transport, not a merge: `head_oid` is the target's HEAD *before* any merge
    (unchanged by this call) and `fast_forward_only` is `False` as a sentinel
    for "no merge was attempted" — it is not meaningful, and a caller must not
    render fast-forward semantics from it.

    With `plain=True`, `require_clean_target=False` skips dirty-tree and
    in-progress merge/rebase checks and accepts a detached target HEAD (the
    result's `container_branch` is then `""`). Existing
    submodule repos receive only objects and refs; missing sub-repos are
    initialized and checked out detached by the relay. No existing worktree
    or index is changed when `ff_local_branch=False`.

    `ff_local_branch` is forwarded to `push_to_container`: False keeps the
    target's own same-named `refs/heads/<branch>` where it is (the
    orchestration import, which must land only in `refs/jailbee/from/...`).
    `timeout` bounds each git transport of the relay (None = unbounded).

    `no_ff` / `confirm` pick the merge mode exactly as for `push_and_merge`
    (see `_decide_fast_forward_only`). The automatic case matters more here
    than there: two containers on the same branch name that have both been
    worked in are diverged by construction, and a bare `--ff-only` could only
    fail on them.

    Raises `SyncError` for user-visible problems and `MergeConflictError` when
    the merge leaves conflicts.
    """
    from jailbee.lifecycle import container_repo_dir, resolve_container_name

    if not require_clean_target and not plain:
        raise ValueError("require_clean_target=False needs plain=True")

    target_full = resolve_container_name(cfg, incus, target_short)

    mode = incus.config_get(target_full, "user.jailbee.mode")
    if mode == "mount":
        raise SyncError(
            f"container '{target_short}' is in mount mode — host and container "
            f"share the working tree, so a merge into it is not applicable."
        )
    if not _container_is_running(incus, target_full):
        raise SyncError(
            f"Container '{target_short}' is not running. "
            f"Start it with: jailbee start {target_short}"
        )

    target_repo_dir = container_repo_dir(cfg, incus, target_full)
    uid = cfg.container_user.uid
    if require_clean_target:
        target_branch = _run_container_preflights(incus, target_full, target_repo_dir, uid=uid)
    else:
        # A plain relay writes `refs/jailbee/from/<source>/<source branch>`; the
        # target's own branch is informational only, so a detached HEAD (for
        # example mid-rebase) is fine and reported as "".
        target_branch = (
            _container_current_branch(incus, target_full, target_repo_dir, uid=uid) or ""
        )

    # Decision 7 (design doc): the relay runs source container -> host ->
    # target container through the same two transports. Inheriting the host's
    # tag policy would push the HOST's tag set into a target container that
    # asked for none of it, so both legs are pinned to "none".
    fetch_result = fetch_from_container(
        cfg, incus, source_short, branch=branch, tags="none", timeout=timeout
    )
    source_full = resolve_container_name(cfg, incus, source_short)
    source_repo_dir = container_repo_dir(cfg, incus, source_full)
    try:
        host_repos = submodules.transport_submodules_to_host(
            cfg, incus, source_full, source_short, repo_dir=source_repo_dir, timeout=timeout
        )
        sub_paths = submodules._container_submodule_paths(
            incus, source_full, source_repo_dir, uid=uid
        )
        if sub_paths:
            submodules.transport_submodules_to_container(
                cfg,
                incus,
                target_full,
                repo_dir=target_repo_dir,
                source_ns=source_short,
                mode="relay",
                host_repos=host_repos,
                paths=sub_paths,
                timeout=timeout,
            )
    except submodules.SubmoduleError as exc:
        raise SyncError(str(exc)) from exc
    # The target's own history was checked when it arrived; only the
    # source's new commits are this transport's to check.
    target_head = _container_head_oid(incus, target_full, target_repo_dir, uid=uid)
    dangling = _dangling_gitlinks(
        cfg,
        incus,
        source_full,
        source_repo_dir,
        fetch_result,
        exclude=(target_head if git.has_commit(cfg.repo_root, target_head) else None,),
    )

    push_result = push_to_container(
        cfg,
        incus,
        target_short,
        source=fetch_result.branch,
        source_ref=f"refs/jailbee/{source_short}/{fetch_result.branch}",
        namespace=f"from/{source_short}",
        tags="none",
        ff_local_branch=ff_local_branch,
        timeout=timeout,
    )

    if plain:
        return MergeInContainerResult(
            push=push_result,
            container_branch=target_branch,
            fast_forward_only=False,
            head_oid=_container_head_oid(incus, target_full, target_repo_dir, uid=uid),
            dangling_gitlinks=dangling,
        )

    fast_forward_only = _decide_fast_forward_only(
        incus,
        target_full,
        target_repo_dir,
        ref=push_result.container_ref,
        source=fetch_result.branch,
        container_branch=target_branch,
        no_ff=no_ff,
        confirm=confirm,
        short=target_short,
        uid=uid,
        declined_hint=f"The objects are in place as {push_result.container_ref}; "
        f"re-run with --no-ff to make the merge commit.",
    )
    # Read *before* the merge, and after the transport rather than with the
    # preflight: the transport cannot move it (`ff_container_branch` skips
    # HEAD's own branch), so both points are equivalent, and taking it here
    # keeps a refused transport from paying for a probe it never uses.
    pre_merge_head = _container_head_oid(incus, target_full, target_repo_dir, uid=uid)
    head_oid = _merge_ref_in_container(
        incus,
        target_full,
        target_repo_dir,
        ref=push_result.container_ref,
        label=fetch_result.branch,
        message=f"Merge branch '{fetch_result.branch}' from container {source_short}",
        short=target_short,
        uid=uid,
        ff_only=fast_forward_only,
    )
    return MergeInContainerResult(
        push=push_result,
        container_branch=target_branch,
        fast_forward_only=fast_forward_only,
        head_oid=head_oid,
        # Inside the target: the merge commit exists nowhere else, so this is
        # the only place the two superproject commits can both be resolved.
        submodule_moves=tuple(
            _submodule_moves_between(
                submodules._container_runner(incus, target_full, uid=uid),
                target_repo_dir,
                pre_merge_head,
                head_oid,
            )
        ),
        dangling_gitlinks=dangling,
    )


def push_and_rebase(
    cfg: Config,
    incus: Incus,
    short: str,
    *,
    source: str | None = None,
    prefer_ref: SourcePref | None = None,
    fetch: bool | None = None,
    source_ref: str | None = None,
    tags: TagPolicy = "none",
) -> RebaseInContainerResult:
    """Push host's `source` into container and rebase the current branch onto it.

    Same preflight regime as `push_and_merge`. Conflicts raise SyncError
    with a hint pointing at `jailbee shell <short>`; the container is left
    in rebase state for manual resolution. Same-branch is not treated
    specially — `git rebase` itself handles the no-op case.

    `prefer_ref` / `fetch` / `source_ref` / `tags` are forwarded to
    `push_to_container`.
    """
    from jailbee.config import CONTAINER_USERNAME
    from jailbee.lifecycle import container_repo_dir, resolve_container_name

    full_name = resolve_container_name(cfg, incus, short)

    mode = incus.config_get(full_name, "user.jailbee.mode")
    if mode == "mount":
        raise SyncError(
            f"container '{short}' is in mount mode — host and container share "
            f"the working tree, so push is not applicable. Use git on the host directly."
        )
    if not _container_is_running(incus, full_name):
        raise SyncError(f"Container '{short}' is not running. Start it with: jailbee start {short}")

    repo_dir = container_repo_dir(cfg, incus, full_name)
    uid = cfg.container_user.uid
    container_branch = _run_container_preflights(incus, full_name, repo_dir, uid=uid)

    push_result = push_to_container(
        cfg,
        incus,
        short,
        source=source,
        prefer_ref=prefer_ref,
        fetch=fetch,
        source_ref=source_ref,
        tags=tags,
    )

    rebase_cmd = ["git", "-C", repo_dir, "rebase", push_result.container_ref]
    # See push_and_merge for why HOME/USER/LOGNAME must be set explicitly.
    git_env = {
        "HOME": f"/home/{CONTAINER_USERNAME}",
        "USER": CONTAINER_USERNAME,
        "LOGNAME": CONTAINER_USERNAME,
    }
    try:
        _exec_container_git_write(incus, full_name, rebase_cmd, uid=uid, env=git_env)
    except IncusError as exc:
        # Before the rebase-state probe, for the reason given in push_and_merge.
        if _index_lock_held(exc):
            raise SyncError(_index_lock_message(short, repo_dir, "rebase")) from exc
        if _container_has_rebase_in_progress(incus, full_name, repo_dir):
            raise SyncError(
                f"Conflict during rebase in container '{short}'.\n"
                f"Working tree left in rebase state.\n"
                f"\n"
                f"To resolve:\n"
                f"  jailbee shell {short}\n"
                f"  cd {repo_dir}\n"
                f"  # ...resolve conflicts...\n"
                f"  git rebase --continue   # or 'git rebase --abort'"
            ) from exc
        raise SyncError(f"git rebase failed in container '{short}': {exc}") from exc

    submodules.update_submodules_in_container(
        incus, full_name, repo_dir=repo_dir, uid=uid, env=git_env
    )

    head_oid = _container_head_oid(incus, full_name, repo_dir, uid=uid)
    return RebaseInContainerResult(
        push=push_result,
        container_branch=container_branch,
        head_oid=head_oid,
    )


def push_and_reset(
    cfg: Config,
    incus: Incus,
    short: str,
    *,
    source: str | None = None,
    prefer_ref: SourcePref | None = None,
    fetch: bool | None = None,
    source_ref: str | None = None,
    tags: TagPolicy = "none",
) -> ResetInContainerResult:
    """Push host's `source` into container and hard-reset the current branch to it.

    Same preflight regime as `push_and_merge`/`push_and_rebase`. Refuses
    when the container's current branch differs from `source` — a
    force-reset only makes sense when both are the same logical branch.
    Non-fast-forward replacement is the whole point, so divergence is NOT
    refused; instead the result reports how many container-only commits
    were discarded.

    `prefer_ref` / `fetch` / `source_ref` / `tags` are forwarded to
    `push_to_container`.
    """
    from jailbee.config import CONTAINER_USERNAME
    from jailbee.lifecycle import container_repo_dir, resolve_container_name

    full_name = resolve_container_name(cfg, incus, short)

    mode = incus.config_get(full_name, "user.jailbee.mode")
    if mode == "mount":
        raise SyncError(
            f"container '{short}' is in mount mode — host and container share "
            f"the working tree, so push is not applicable. Use git on the host directly."
        )
    if not _container_is_running(incus, full_name):
        raise SyncError(f"Container '{short}' is not running. Start it with: jailbee start {short}")

    repo_dir = container_repo_dir(cfg, incus, full_name)
    uid = cfg.container_user.uid
    container_branch = _run_container_preflights(incus, full_name, repo_dir, uid=uid)

    push_result = push_to_container(
        cfg,
        incus,
        short,
        source=source,
        prefer_ref=prefer_ref,
        fetch=fetch,
        source_ref=source_ref,
        tags=tags,
    )

    if container_branch != push_result.source:
        raise SyncError(
            f"container '{short}' is on '{container_branch}', not "
            f"'{push_result.source}'; --force only replaces the same "
            f"logical branch. Check out '{push_result.source}' in the "
            f"container first, or push without --force."
        )

    old_branch_oid = _container_head_oid(incus, full_name, repo_dir, uid=uid)
    # The discarded-commit count is purely informational, so never let a
    # rev-list hiccup (exec failure or non-numeric output) abort the reset.
    try:
        count_out = incus.exec(
            full_name,
            [
                "git",
                "-C",
                repo_dir,
                "rev-list",
                "--count",
                f"{push_result.container_ref}..{old_branch_oid}",
            ],
            uid=uid,
        )
        discarded_commits = int(count_out.strip() or "0")
    except (IncusError, ValueError):
        discarded_commits = 0

    # `git reset --hard` creates no commit, but update_submodules_in_container
    # below runs in-container git that needs HOME to find its global config. See
    # push_and_merge for why HOME/USER/LOGNAME must be set explicitly.
    git_env = {
        "HOME": f"/home/{CONTAINER_USERNAME}",
        "USER": CONTAINER_USERNAME,
        "LOGNAME": CONTAINER_USERNAME,
    }
    reset_cmd = ["git", "-C", repo_dir, "reset", "--hard", push_result.container_ref]
    try:
        _exec_container_git_write(incus, full_name, reset_cmd, uid=uid, env=git_env)
    except IncusError as exc:
        if _index_lock_held(exc):
            raise SyncError(_index_lock_message(short, repo_dir, "reset --hard")) from exc
        raise SyncError(f"git reset --hard failed in container '{short}': {exc}") from exc

    # `reset --hard` moves the superproject gitlink but leaves submodule
    # working trees at their old commits — check them out to match, exactly
    # as push_and_merge/push_and_rebase do after their apply step.
    submodules.update_submodules_in_container(
        incus, full_name, repo_dir=repo_dir, uid=uid, env=git_env
    )

    head_oid = _container_head_oid(incus, full_name, repo_dir, uid=uid)
    return ResetInContainerResult(
        push=push_result,
        container_branch=container_branch,
        head_oid=head_oid,
        discarded_commits=discarded_commits,
        old_branch_oid=old_branch_oid,
    )


def _warn_before_container_destroy(
    cfg: Config, incus: Incus, full_name: str, short: str, *, question: str | None = None
) -> bool:
    """Probe ``full_name``'s git status and guard its destroy; True to proceed.

    Mirrors `jailbee destroy`'s single-name guard shape: one `incus exec`, the
    same 3s timeout `jailbee ls` uses. The "gather and assess" step lives here,
    right beside the one call site that needs it (`run_post_merge_cleanup`
    doesn't already have a `ContainerInfo`, unlike the CLI's `--all`/picker
    paths); only the "print the summary and confirm" step is shared, via
    `tui.confirm_destroy_risk`. ``question`` makes it the one prompt.
    """
    from jailbee import lifecycle as _lifecycle
    from jailbee.destroy_guard import assess, status_is_unknown
    from jailbee.git_status import probe_container_git
    from jailbee.tui import confirm_destroy_risk

    ci = next(
        (c for c in _lifecycle.list_containers(cfg, incus) if c.name == full_name),
        None,
    )
    if ci is None:
        # Vanished from the listing between resolve and here — nothing to
        # probe, but silence is never safety: say so explicitly.
        return confirm_destroy_risk([short], [], question=question)

    if ci.state == "Running" and ci.mode != "mount" and ci.repo_dir:
        ci.git_status = probe_container_git(
            incus,
            ci.name,
            ci.repo_dir,
            ci.base_branch,
            cfg.default_branch,
            uid=cfg.container_user.uid,
            host_head=git.get_head_sha(cfg.repo_root),
            target=_lifecycle.snapshot_targets_for(cfg, [ci])[
                (cfg.container_prefix, ci.base_branch or cfg.default_branch)
            ],
        )
    # The outbox is host-side: counted for every container, probed or not.
    _lifecycle.stamp_issue_outbox(ci)
    _lifecycle.stamp_pr_outbox(ci)

    unknown = [short] if status_is_unknown(ci) else []
    summary = assess(cfg, ci)
    return confirm_destroy_risk(
        unknown, [summary] if summary is not None else [], question=question
    )


def run_post_merge_cleanup(
    cfg: Config,
    incus: Incus,
    short: str,
    merge_result: MergeResult,
    *,
    destroy_policy: Literal["prompt", "always", "never"],
    branch_policy: Literal["prompt", "always", "never"],
) -> CleanupResult:
    """Optionally destroy the container and delete the merged host branch.

    Called by the CLI *after* it has printed the fetch summary and
    commit log, so the user sees what was merged before any prompt is
    shown.

    Each step has its own policy:
    - ``"always"`` → do it, no prompt.
    - ``"never"``  → skip it, no prompt.
    - ``"prompt"`` → ask interactively in TTY; skip silently in non-TTY.

    If the merge did not move HEAD (``pre_merge_head == head_oid``) the
    cleanup is skipped entirely *regardless of the policies* — a no-op
    merge can mean the user forgot to commit inside the container, so
    destroying it then would lose uncommitted work. The skip reason is
    returned so the CLI can warn the user.

    Note: ``fetch.commits_added == 0`` is *not* a reliable signal here.
    A prior ``jailbee git fetch``/``merge``/``checkout`` may have already
    populated the jailbee ref, so this fetch adds zero — yet the current
    host branch can still be behind that ref, in which case the merge
    does bring real changes into HEAD.

    Cleanup failures never raise; they're recorded in
    ``CleanupResult.cleanup_error`` so the merge stays the headline
    event.
    """
    from jailbee import lifecycle as _lifecycle

    if (
        merge_result.pre_merge_head is not None
        and merge_result.pre_merge_head == merge_result.head_oid
    ):
        return CleanupResult(
            destroyed=False,
            deleted_branch=False,
            cleanup_error=None,
            skipped_reason=("merge did not move HEAD — container kept in case of uncommitted work"),
        )
    if merge_result.dangling_gitlinks:
        # The container may be the last holder of the old submodule commits.
        return CleanupResult(
            destroyed=False,
            deleted_branch=False,
            cleanup_error=None,
            skipped_reason=(
                "merged gitlinks name submodule commits the host lacks — container kept "
                "so they can be recovered"
            ),
        )

    target = merge_result.branch
    current = merge_result.into_branch
    full_name = _lifecycle.resolve_container_name(cfg, incus, short)

    destroyed = False
    cleanup_error: str | None = None
    # `merge_from_container` only fetches the container's *committed*
    # history (`fetch_from_container`) and never inspects its working
    # tree — unlike the push direction's dirty-tree preflight
    # (`_run_container_preflights` / `_container_status_dirty`), nothing
    # above already knows whether uncommitted edits remain on top of the
    # merged commits. The "HEAD didn't move" skip only catches a
    # wholesale no-op merge, not that case. So this destroy is guarded too.
    # Only the interactive "prompt" policy runs the guard, and it asks
    # once: the risk summary is printed above the "Destroy …?" question
    # rather than as a second prompt after it. "always" is this call's
    # --force equivalent (must never block, exactly like `jailbee destroy
    # --force`), and "never" or a non-TTY "prompt" skip without probing.
    if destroy_policy == "prompt" and prompting.is_interactive():
        should_destroy = _warn_before_container_destroy(
            cfg, incus, full_name, short, question=f"Destroy container '{short}'?"
        )
    else:
        should_destroy = _should_run_cleanup_step(prompt="", policy=destroy_policy)
    if should_destroy:
        try:
            _lifecycle.destroy_container(cfg, incus, full_name, force=True)
            destroyed = True
        except Exception as exc:
            cleanup_error = str(exc)

    deleted_branch = False
    if (
        current is not None
        and git.local_branch_exists(cfg.repo_root, target)
        and target != current
        and git.is_merged_into(cfg.repo_root, target, current)
        and _should_run_cleanup_step(
            prompt=(
                f"Local branch '{target}' is fully merged into '{current}', "
                f"so deleting it loses no commits.\n"
                f"Delete merged local branch '{target}'?"
            ),
            policy=branch_policy,
        )
    ):
        try:
            git.delete_branch(cfg.repo_root, target)
            deleted_branch = True
        except Exception as exc:
            if cleanup_error is None:
                cleanup_error = str(exc)
            else:
                cleanup_error = f"{cleanup_error}; {exc}"

    return CleanupResult(
        destroyed=destroyed,
        deleted_branch=deleted_branch,
        cleanup_error=cleanup_error,
        skipped_reason=None,
    )


def _should_run_cleanup_step(
    *,
    prompt: str,
    policy: Literal["prompt", "always", "never"],
) -> bool:
    """Decide whether to run a cleanup step.

    Rules:
    - ``policy="always"`` → run, no prompt.
    - ``policy="never"``  → skip, no prompt.
    - ``policy="prompt"`` + non-TTY → skip silently.
    - ``policy="prompt"`` + TTY     → ask yes/no, default "no".
    """
    if policy == "always":
        return True
    if policy == "never":
        return False
    if not prompting.is_interactive():
        return False
    return prompting.ask_confirm(prompt, default=False)


_DIFF_STAT_SNIPPET = r"""
set +e
cd "$REPO_DIR" 2>/dev/null || exit 0
CF=""
[ "$COLOR" = "1" ] && CF="--color=always"

emit_committed() {
  if [ "$INCOMING" = "1" ]; then
    SUPER=$(git diff --stat --ignore-submodules=all $CF "${BASE}...HEAD" 2>/dev/null) || return 1
    RAW=$(git diff --raw --abbrev=40 "${BASE}...HEAD" 2>/dev/null) || return 1
  else
    SUPER=$(git diff --stat --ignore-submodules=all $CF "$BASE" HEAD 2>/dev/null) || return 1
    RAW=$(git diff --raw --abbrev=40 "$BASE" HEAD 2>/dev/null) || return 1
  fi
  SUBS=$(
    IFS_TAB="$(printf '\t')"
    printf '%s\n' "$RAW" | while IFS="$IFS_TAB" read -r meta sub_path; do
      [ -z "$sub_path" ] && continue
      set -- $meta
      om=${1#:}; nm=$2; os=$3; ns=$4
      [ "$om" = "160000" ] || [ "$nm" = "160000" ] || continue
      case "$os" in *[!0]*) ;; *) continue ;; esac
      case "$ns" in *[!0]*) ;; *) continue ;; esac
      out=$(git -C "$sub_path" diff --stat $CF "$os".."$ns" 2>/dev/null) || {
        printf 'Cannot compute submodule stat for %s\n' "$sub_path" >&2
        exit 1
      }
      [ -n "$out" ] && printf '=== %s ===\n%s\n' "$sub_path" "$out"
      :
    done
  ) || return 1
  _render
}

emit_wt() {
  SUPER=$(git diff --stat --ignore-submodules=all $CF HEAD 2>/dev/null)
  SUB_CMD='out=$(git diff --stat '"$CF"' HEAD 2>/dev/null)
[ -n "$out" ] && printf "=== %s ===\n%s\n" "$displaypath" "$out"; :'
  SUBS=$(git submodule foreach --recursive --quiet "$SUB_CMD" 2>/dev/null)
  _render
}

_render() {
  if [ -n "$SUBS" ]; then
    [ -n "$SUPER" ] && printf '=== superproject ===\n%s\n' "$SUPER"
    printf '%s\n' "$SUBS"
  else
    [ -n "$SUPER" ] && printf '%s\n' "$SUPER"
  fi
  :
}

case "$MODE" in
  wt) emit_wt ;;
  committed) emit_committed ;;
  all) emit_wt; printf '\n=== committed (vs host target) ===\n'; emit_committed ;;
esac
"""


_COMMIT_RE = re.compile(r"[0-9a-f]{7,64}")


def diff_from_container(
    cfg: Config,
    incus: Incus,
    short: str,
    *,
    branch: str | None = None,
    mode: Literal["committed", "wt", "all"] = "committed",
    incoming: bool = False,
    stat_only: bool = False,
    color: bool = True,
    against: str | None = None,
) -> str:
    """Stream a `git diff` from inside container `short`.

    ``against`` names a commit to compare the committed tree with instead of the
    configured host target; nothing stands in for one the container lacks.

    - ``mode="committed"``: direct ``git diff <host-target-sha> HEAD`` by
      default, or ``git diff <host-target-sha>...HEAD`` with ``incoming=True``.
      The host target is resolved from the container's configured base branch.
      Raises ``SyncError`` if the host ref or its container-visible object is
      unavailable.
    - ``mode="wt"``: ``git diff HEAD`` (patch) or per-submodule stat
      snippet (when ``stat_only=True``) — working tree vs HEAD.
      ``branch`` is ignored.
    - ``mode="all"``: working-tree output followed by the selected committed
      output, joined by a separator line.

    Patch modes pass ``--submodule=diff`` so changes *inside* submodules
    appear inline. Stat mode (``stat_only=True``) uses ``_DIFF_STAT_SNIPPET``
    which groups per-submodule stats under ``=== <path> ===`` headers when
    submodule changes are present; otherwise returns plain stat output.

    Refuses mount-mode and stopped containers. Returns the diff as a
    single string (the caller can write straight to stdout).
    """
    # `branch` is accepted for parity with fetch/checkout/merge so callers
    # can pass --branch through unconditionally. The current container
    # working tree is what we sniff regardless; if the user wants a diff
    # against a different branch's tip, they can run `jailbee git fetch -b
    # <branch> <short>` first and then `git diff` on the host.
    del branch

    from jailbee.lifecycle import container_repo_dir, resolve_container_name

    full_name = resolve_container_name(cfg, incus, short)

    if incus.config_get(full_name, "user.jailbee.mode") == "mount":
        raise SyncError(
            f"container '{short}' is in mount mode — host and container share "
            f"the working tree, so diff is not applicable. Use git on the host "
            f"directly."
        )

    if not _container_is_running(incus, full_name):
        raise SyncError(f"Container '{short}' is not running. Start it with: jailbee start {short}")

    repo_dir = container_repo_dir(cfg, incus, full_name)
    uid = cfg.container_user.uid

    def _run_diff(args: list[str]) -> str:
        cmd = ["git", "-C", repo_dir, "diff", "--submodule=diff"]
        if color:
            cmd.append("--color=always")
        cmd += args
        return incus.exec(full_name, cmd, uid=uid)

    def _run_stat(snippet_mode: str, resolved_base: str) -> str:
        try:
            return incus.exec(
                full_name,
                ["bash", "-c", _DIFF_STAT_SNIPPET],
                env={
                    "REPO_DIR": repo_dir,
                    "BASE": resolved_base,
                    "INCOMING": "1" if incoming else "0",
                    "MODE": snippet_mode,
                    "COLOR": "1" if color else "0",
                },
                uid=uid,
            )
        except IncusError as exc:
            raise SyncError(f"Cannot compute diff stat for container '{short}': {exc}") from exc

    if mode == "wt":
        if stat_only:
            return _run_stat("wt", "")
        return _run_diff(["HEAD"])

    if against is not None:
        if not _COMMIT_RE.fullmatch(against):
            raise SyncError(f"'{against}' is not a commit id (7 to 64 hexadecimal digits).")
        sha, described = against, f"Commit {against}"
    else:
        base_label = incus.config_get(full_name, "user.jailbee.base_branch")
        base_branch = base_label if isinstance(base_label, str) and base_label else None
        if base_branch is None:
            raise SyncError(f"Container '{short}' has no configured host target branch.")
        from jailbee.host_target import resolve_target

        target = resolve_target(cfg.repo_root, base_branch, cfg.upstream_remote)
        if target.sha is None:
            raise SyncError(f"Cannot resolve host target '{base_branch}' for container '{short}'.")
        sha, described = target.sha, f"Host target '{base_branch}' ({target.sha})"
    try:
        incus.exec(
            full_name,
            ["git", "-C", repo_dir, "cat-file", "-e", f"{sha}^{{commit}}"],
            uid=uid,
        )
    except IncusError as exc:
        raise SyncError(f"{described} is not readable in container '{short}'.") from exc

    if stat_only:
        return _run_stat(mode, sha)

    committed_args = [f"{sha}...HEAD"] if incoming else [sha, "HEAD"]
    committed = _run_diff(committed_args)

    if mode == "committed":
        return committed

    wt = _run_diff(["HEAD"])
    sep = f"\n=== committed (vs {'host target' if against is None else against}) ===\n"
    return wt + sep + committed
