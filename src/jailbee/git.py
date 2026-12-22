"""Thin git CLI wrapper. Only this module calls `subprocess` for git ops.

Architecture rule: keep `subprocess` calls out of `config.py` so config
loading stays unit-testable. Mirrors the `incus.py` wrapper convention.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from collections.abc import Sequence

    from jailbee.config.models_behaviour import TagPolicy
    from jailbee.version_info import BuildIdentity

#: Empty tree: read-tree removes tracked files, preserving ignored files.
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"

_FALLBACK_BRANCH = "main"

# Local config discovery only; network, merge and publication keep their budgets.
_LOCAL_DISCOVERY_TIMEOUT = 30

#: What every host-side helper falls back to when the upstream remote cannot
#: be resolved — the historical behaviour, preserved so an unresolvable repo is
#: no worse off than before. See `detect_upstream_remote`.
DEFAULT_REMOTE = "origin"


_CONVENTIONAL_BRANCHES = ("main", "master")
"""The names a project's trunk is called when nothing in the repo says.

Ordered: `main` wins a repo that somehow has both. Only ever consulted for
refs that **exist** — the point of the list is to stop guessing a name and
start reading one.
"""


def source_identity(repo_root: Path) -> BuildIdentity | None:
    """Read HEAD and dirtiness in one bounded, read-only local Git operation."""
    try:
        result = subprocess.run(
            [
                "git",
                "--no-optional-locks",
                "status",
                "--porcelain=v2",
                "--branch",
                "--untracked-files=normal",
            ],
            cwd=repo_root,
            env={key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
            capture_output=True,
            text=True,
            timeout=1,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return None
    if result.returncode != 0:
        return None
    lines = result.stdout.splitlines()
    commit = next(
        (line.removeprefix("# branch.oid ") for line in lines if line.startswith("# branch.oid ")),
        "",
    )
    if len(commit) not in {40, 64} or any(c not in "0123456789abcdef" for c in commit):
        return None
    return {"commit": commit, "dirty": any(line and not line.startswith("#") for line in lines)}


def exclude_artifact_sidecars(path: Path) -> None:
    """Keep private artifact revisions and their staging files out of Git."""
    import fcntl

    try:
        result = subprocess.run(
            [
                "git",
                "rev-parse",
                "--path-format=absolute",
                "--git-common-dir",
                "--git-path",
                "info/exclude",
            ],
            cwd=path,
            env={
                **{key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
                "LC_ALL": "C",
            },
            capture_output=True,
            text=True,
            timeout=_LOCAL_DISCOVERY_TIMEOUT,
            check=False,
        )
    except (subprocess.TimeoutExpired, UnicodeError) as exc:
        raise OSError("Could not locate Git exclusions") from exc
    if result.returncode:
        if "not a git repository" in result.stderr:
            return
        raise OSError("Could not locate Git exclusions")
    paths = result.stdout.splitlines()
    if len(paths) != 2 or not all(Path(value).is_absolute() for value in paths):
        raise OSError("Could not locate Git exclusions")
    common, exclude = (Path(value) for value in paths)
    common = common.resolve(strict=True)
    if exclude.name != "exclude" or exclude.parent.resolve(strict=True) != common / "info":
        raise OSError("Git exclusions outside common directory")
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    common_fd = os.open(common, directory_flags)
    try:
        info_fd = os.open("info", directory_flags, dir_fd=common_fd)
        try:
            fd = os.open(
                "exclude", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o666, dir_fd=info_fd
            )
        finally:
            os.close(info_fd)
    finally:
        os.close(common_fd)
    with os.fdopen(fd, "a+", encoding="utf-8", errors="surrogateescape") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        stream.seek(0)
        content = stream.read()
        pattern = ".jailbee-artifact-*"
        if pattern not in content.splitlines():
            stream.seek(0, os.SEEK_END)
            if content and not content.endswith("\n"):
                stream.write("\n")
            stream.write(pattern + "\n")
            stream.flush()


def repo_toplevel(path: Path) -> Path | None:
    """Return the Git working tree root, or None outside a working tree."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=path,
            capture_output=True,
            text=True,
            timeout=_LOCAL_DISCOVERY_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return Path(result.stdout.strip()) if result.returncode == 0 and result.stdout.strip() else None


def _remote_head_branch(repo_root: Path, remote: str) -> str | None:
    """`refs/remotes/<remote>/HEAD`'s branch, or None when it says nothing.

    The authoritative answer, and the only one that is the *project's* opinion
    rather than an inference: `git clone` writes this symref from what the
    server reports. `git fetch` into a hand-made repo does not, which is why
    the callers below exist.
    """
    try:
        result = subprocess.run(
            ["git", "symbolic-ref", "--short", f"refs/remotes/{remote}/HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=_LOCAL_DISCOVERY_TIMEOUT,
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    out = result.stdout.strip()
    prefix = f"{remote}/"
    if not out.startswith(prefix):
        return None
    return out[len(prefix) :] or None


def _existing_refs(repo_root: Path, refs: Sequence[str]) -> set[str]:
    """Which of `refs` exist, in one `git for-each-ref`.

    One call rather than one per candidate: `load_config` runs this on every
    config load, and the dashboard loads every registered repo's config on
    every refresh tick.
    """
    try:
        result = subprocess.run(
            ["git", "for-each-ref", "--format=%(refname)", *refs],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=_LOCAL_DISCOVERY_TIMEOUT,
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return set()
    if result.returncode != 0:
        return set()
    return {line.strip() for line in result.stdout.splitlines() if line.strip()}


def detect_default_branch(repo_root: Path, remote: str) -> str:
    """Return the branch jailbee treats as this repo's trunk.

    It is not only `jailbee new`'s starting point when the requested branch
    does not exist yet: it is also the comparison base for `jailbee ls`'s
    ahead/behind columns, for the container diff, and for a `jailbee pr` that
    names no base. So it has to be *stable* — a value that changed with
    whatever the host has checked out would silently re-anchor all of those.

    Resolution order, first hit wins, and every step but the last reads
    something that exists:

    1. `refs/remotes/<remote>/HEAD` — the project's own answer (see
       `_remote_head_branch`)
    2. `refs/remotes/<remote>/main`, then `/master` — a repo fetched by hand
       has the branches but no symref
    3. local `refs/heads/main`, then `refs/heads/master`
    4. the current branch — the only evidence left in a repo that follows
       neither convention
    5. the literal `main`, for a detached HEAD, a repo with no commit yet, or
       no git at all

    Steps 2-4 are why a local-only repo works at all: `remote` is a name
    `detect_upstream_remote` falls back to, not a promise that such a remote
    exists, and a repo with no remote used to be handed a `main` that existed
    nowhere — `jailbee new` then refused to create any container in it.

    The conventional names outrank the current branch deliberately (step 3
    before step 4): a checkout sitting on `feature/x` must not make `feature/x`
    the diff base for every container of the repo.
    """
    from_symref = _remote_head_branch(repo_root, remote)
    if from_symref is not None:
        return from_symref

    candidates = [f"refs/remotes/{remote}/{name}" for name in _CONVENTIONAL_BRANCHES]
    candidates += [f"refs/heads/{name}" for name in _CONVENTIONAL_BRANCHES]
    existing = _existing_refs(repo_root, candidates)
    for ref in candidates:
        if ref in existing:
            return ref.rsplit("/", 1)[-1]

    return get_current_branch(repo_root) or _FALLBACK_BRANCH


def list_remotes(repo_root: Path) -> list[str]:
    """Return the repo's remote names (`git remote`), or `[]`."""
    try:
        result = subprocess.run(
            ["git", "remote"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=_LOCAL_DISCOVERY_TIMEOUT,
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def _remote_has_head_symref(repo_root: Path, remote: str) -> bool:
    """True when `refs/remotes/<remote>/HEAD` resolves.

    Set by `git clone` for the remote it cloned from, and moved by
    `git remote rename`; a remote added later with `git remote add` has none
    unless someone ran `git remote set-head`. That makes it the one signal
    that survives both a rename and a branch that was never pushed.
    """
    try:
        result = subprocess.run(
            ["git", "symbolic-ref", "--short", f"refs/remotes/{remote}/HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=_LOCAL_DISCOVERY_TIMEOUT,
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def detect_upstream_remote(repo_root: Path) -> str | None:
    """Return the name of the remote jailbee should treat as the upstream.

    `origin` is only the name `git clone` picks by default; `git remote rename`
    is ordinary. Every host-side git operation therefore resolves the name
    rather than assuming it.

    Resolution order, first hit wins, and a candidate naming a remote that no
    longer exists is skipped (stale `remote.pushDefault` outlives its remote):

    1. the sole remote, when there is exactly one
    2. `origin`, when it exists — so every repo that works today keeps its
       exact behaviour, including a fork checkout whose branches track the
       canonical repo rather than the fork
    3. `remote.pushDefault` — git's own explicit override, which is why jailbee
       ships no config key of its own for this
    4. the current branch's `branch.<b>.remote`
    5. the unique remote carrying a `refs/remotes/<r>/HEAD` symref

    Returns None when the repo has no remotes, git is unavailable, or the
    setup is genuinely ambiguous (several remotes, none of them `origin`, and
    no signal picking one out). Callers fall back to the literal `origin`,
    i.e. the historical behaviour; `jailbee doctor` reports the ambiguity.
    """
    remotes = list_remotes(repo_root)
    if not remotes:
        return None
    if len(remotes) == 1:
        return remotes[0]
    if "origin" in remotes:
        return "origin"

    push_default = config_get(repo_root, "remote.pushDefault")
    if push_default in remotes:
        return push_default

    current = get_current_branch(repo_root)
    if current is not None:
        tracked = config_get(repo_root, f"branch.{current}.remote")
        if tracked in remotes:
            return tracked

    with_head = [r for r in remotes if _remote_has_head_symref(repo_root, r)]
    if len(with_head) == 1:
        return with_head[0]
    return None


def get_remote_url(repo_root: Path, remote: str, *, timeout: float | None = None) -> str | None:
    """Return the URL of the host repo's `remote`, or None.

    Used by `jailbee new` to rewrite the in-container clone's origin from the
    RO mount path (`/mnt/host-source`) to the real upstream so
    `git push`/`fetch` reach GitHub when strict-mode allows it.

    Returns None if there's no such remote, the command fails, or git
    isn't on PATH — callers fall back to leaving the mount path in place.
    """
    try:
        result = subprocess.run(
            ["git", "remote", "get-url", remote],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None

    if result.returncode != 0:
        return None

    url = result.stdout.strip()
    return url or None


def get_remote_push_urls(repo_root: Path, remote: str) -> list[str]:
    """Return every effective destination, including push URL rewrites."""
    try:
        result = subprocess.run(
            ["git", "remote", "get-url", "--push", "--all", remote],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    return result.stdout.splitlines() if result.returncode == 0 else []


def set_origin_url(repo_root: Path, url: str) -> None:
    """`git remote set-url origin <url>` in repo_root.

    Used after cloning a submodule out of a container over `ext::`: the clone's
    origin would otherwise point at `incus exec …`, a remote that pushes into
    the container and dies with it. Raises `GitError` when the command fails
    (e.g. no origin remote) — callers treat that as cosmetic.
    """
    result = subprocess.run(
        ["git", "remote", "set-url", "origin", url],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise GitError(f"git remote set-url origin failed (exit {result.returncode})")


def remove_origin(repo_root: Path) -> None:
    """`git remote remove origin` in repo_root.

    Used when a sub-repo cloned out of a container has no upstream the host
    could reach: the `ext::incus exec …` origin `git clone` left behind is
    worse than none — it dies with the container, and `git push origin` from
    the host would push *into* it. Raises `GitError` when the command fails;
    callers treat that as cosmetic.
    """
    result = subprocess.run(
        ["git", "remote", "remove", "origin"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise GitError(f"git remote remove origin failed: {result.stderr.strip()}")


def get_branch_tracking(repo_root: Path, branch: str) -> tuple[str, str] | None:
    """Return (remote, merge_ref) tracking config for `branch`, or None.

    Reads `branch.<branch>.remote` and `branch.<branch>.merge` from the host
    repo's git config. Both must be present for tracking to be considered
    configured; if either is missing, returns None and the caller defaults
    to ("origin", "refs/heads/<branch>").
    """
    remote = config_get(repo_root, f"branch.{branch}.remote")
    merge = config_get(repo_root, f"branch.{branch}.merge")
    if remote is None or merge is None:
        return None
    return remote, merge


def config_get(repo_root: Path, key: str) -> str | None:
    """`git config --get <key>` as seen from `repo_root`, or None.

    Git applies its own precedence (repo-local, `includeIf`, global, system),
    so this is the value a command run in that checkout would use. None on a
    missing key, an empty value, or any failure to run git.
    """
    try:
        result = subprocess.run(
            ["git", "config", "--get", key],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=_LOCAL_DISCOVERY_TIMEOUT,
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return None

    if result.returncode != 0:
        return None

    value = result.stdout.strip()
    return value or None


def get_current_branch(repo_root: Path) -> str | None:
    """Return the name of the currently checked-out branch in `repo_root`.

    Used by `jailbee new --current`. Returns None when:
      - HEAD is detached (`git symbolic-ref` exits non-zero), or
      - git is unavailable.

    Callers must surface a user-facing error for None; this helper stays
    purely informational so its tests don't need to assert error messages.
    """
    try:
        result = subprocess.run(
            ["git", "symbolic-ref", "--short", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=_LOCAL_DISCOVERY_TIMEOUT,
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return None

    if result.returncode != 0:
        return None

    branch = result.stdout.strip()
    return branch or None


def get_checkout_label(repo_root: Path) -> str | None:
    """What ``repo_root`` has checked out, as a short display label.

    The branch name, or ``@<short sha>`` on a detached HEAD; None when git
    cannot say (not a repo, no commits, git missing). Purely informational —
    the dashboards show it beside the repo name.
    """
    branch = get_current_branch(repo_root)
    if branch is not None:
        return branch
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=_LOCAL_DISCOVERY_TIMEOUT,
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return None
    sha = result.stdout.strip() if result.returncode == 0 else ""
    return f"@{sha}" if sha else None


def get_head_sha(repo_root: Path) -> str | None:
    """Return the full sha of ``repo_root``'s current HEAD, or None.

    Handed to the container-side git probe as ``HOST_HEAD`` so it can
    compute a diff against the host's *current* branch without a second
    round-trip. None when the repo has no commits yet, git is missing, or
    git failed — every one of those means "no LOCAL diff", not an error.
    """
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return None

    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def has_commit(repo_root: Path, sha: str) -> bool:
    """True when ``sha`` names a commit object already present in ``repo_root``.

    Purely local — no fetch, no network, no ref written. Answers both
    "can the host compute the LOCAL diff itself" (git_status fallback) and
    "does the host already hold this container's work" (destroy guard).
    """
    if not sha:
        return False
    try:
        result = subprocess.run(
            ["git", "cat-file", "-e", f"{sha}^{{commit}}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return False
    return result.returncode == 0


def diff_shortstat_between(repo_root: Path, base: str, tip: str) -> str | None:
    """``git diff --shortstat <base>...<tip>`` in ``repo_root``.

    Returns raw stdout — **empty string when there is no difference** — or
    None when the command could not run. Callers must keep the two apart:
    empty renders as ``clean``, None as ``?``.
    """
    try:
        result = subprocess.run(
            ["git", "diff", "--shortstat", "--ignore-submodules=dirty", f"{base}...{tip}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return None

    if result.returncode != 0:
        return None
    return result.stdout


def count_commits_between(repo_root: Path, base: str, tip: str) -> str | None:
    """``git rev-list --count <base>..<tip>`` in ``repo_root``, or None."""
    try:
        result = subprocess.run(
            ["git", "rev-list", "--count", f"{base}..{tip}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return None

    if result.returncode != 0:
        return None
    return result.stdout.strip()


class GitFetchError(RuntimeError):
    """`git fetch` returned non-zero or git itself is missing.

    Carries the captured stderr in `stderr` so callers can surface a
    user-actionable message (network issue, missing remote, ACL denied,
    etc.) without re-running the command.
    """

    def __init__(self, message: str, *, stderr: str = "") -> None:
        super().__init__(message)
        self.stderr = stderr


def fetch_remote_ref(repo_root: Path, remote: str, branch: str) -> None:
    """Run ``git fetch <remote> <branch>`` in ``repo_root``.

    Raises `GitFetchError` on any failure (git missing, fetch non-zero).
    The remote-tracking ref ``refs/remotes/<remote>/<branch>`` is updated
    on success; the host's local ``refs/heads/<branch>`` is left
    untouched (no `:refs/heads/...` refspec).
    """
    try:
        result = subprocess.run(
            ["git", "fetch", remote, branch],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError) as e:
        raise GitFetchError("git is not installed or not on PATH") from e
    if result.returncode != 0:
        raise GitFetchError(
            f"git fetch {remote} {branch} failed in {repo_root}",
            stderr=result.stderr,
        )


def rev_parse_remote(repo_root: Path, remote: str, branch: str) -> str | None:
    """Resolve ``refs/remotes/<remote>/<branch>`` to a commit SHA in ``repo_root``.

    Returns ``None`` when the ref does not exist or git is unavailable.
    Callers (notably `lifecycle.new_container` in origin-mode) treat
    None as "ref missing" and raise a user-facing error.
    """
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"refs/remotes/{remote}/{branch}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return None
    if result.returncode != 0:
        return None
    sha = result.stdout.strip()
    return sha or None


def show_file_at_ref(repo_root: Path, ref: str, path: str) -> str | None:
    """Read a file's content at a git ref, without touching the working tree.

    ``ref`` may be anything git resolves — a full ref name, a branch, or a raw
    SHA. Returns ``None`` when the ref or the file does not exist, or when git
    is unavailable; returns ``""`` for a file that exists but is empty (a
    distinct state the caller must not confuse with "absent").

    Used by `branch_config` to read a target branch's `.jailbee/config.yaml` before
    `jailbee new` clones it.
    """
    try:
        result = subprocess.run(
            ["git", "show", f"{ref}:{path}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout


def branch_exists_in_source(repo_root: Path, remote: str, branch: str) -> bool:
    """Check whether `branch` exists in `repo_root` as a local or `remote` ref.

    Used by `jailbee new` for pre-flight validation before creating a container.
    Mirrors the in-container `_branch_exists_in_source` in lifecycle.py but
    runs on the host (no `incus exec` round-trip).

    Returns False if neither ref resolves, or if git is unavailable.
    """
    for ref in (f"refs/heads/{branch}", f"refs/remotes/{remote}/{branch}"):
        try:
            result = subprocess.run(
                ["git", "show-ref", "--verify", "--quiet", ref],
                cwd=repo_root,
                capture_output=True,
                text=True,
                check=False,
            )
        except (FileNotFoundError, OSError):
            return False
        if result.returncode == 0:
            return True
    return False


def branch_exists_locally(repo_root: Path, branch: str) -> bool:
    """Check whether `branch` exists as a local `refs/heads/<branch>` ref.

    Distinct from `branch_exists_in_source` in that origin refs do **not**
    count: when `git clone --shared --branch X /local/path` runs in a
    container, the source's `refs/remotes/origin/*` are not visible to
    the clone. Only `refs/heads/*` qualifies as "local". Callers use
    this to decide whether to use the `--branch` clone (local mode) or
    fall back to origin-mode (clone + `checkout -B <branch> <origin sha>`).

    Returns False if the ref is absent or git is unavailable.
    """
    try:
        result = subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return False
    return result.returncode == 0


class GitError(RuntimeError):
    """Raised when a git command fails. Carries stderr in the message."""


class HostTreeWriteRefusedError(GitError):
    """A restricted remote SSH session asked to change the host's working tree.

    A `GitError`, so every caller of the guarded primitives already turns it
    into a clean error. The flows that reach them refuse earlier with a
    message of their own (see `sync`); this is the backstop that holds for a
    path nobody thought of.
    """


def _refuse_host_tree_write(action: str) -> None:
    """Raise `HostTreeWriteRefusedError` inside a restricted remote session.

    Guards every primitive here that writes the host's checked-out tree:
    `checkout_branch`, `merge_ref`, `submodule_update` and `init_subrepo_gitdir`.
    """
    from jailbee.remote_ssh.session import host_tree_refusal, is_restricted_session

    if is_restricted_session():
        raise HostTreeWriteRefusedError(host_tree_refusal(action))


def _call_transport(
    args: list[str], *, cwd: Path, op: str, timeout: float | None, **kwargs: Any
) -> int:
    """`subprocess.call` for an ext:: transport, optionally bounded.

    Without ``timeout`` the call is exactly as before (no ``timeout`` keyword).
    With one, `subprocess.call` kills git on expiry and the timeout surfaces
    as a `GitError` — the orchestration broker bounds child-driven transports
    this way so one hostile container cannot stall its loop.
    """
    if timeout is None:
        return subprocess.call(args, cwd=cwd, **kwargs)
    try:
        return subprocess.call(args, cwd=cwd, timeout=timeout, **kwargs)
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"git {op} timed out after {timeout:g}s") from exc


def fetch_url(
    repo_root: Path,
    url: str,
    refspec: str,
    *,
    tags: TagPolicy = "reachable",
    timeout: float | None = None,
) -> None:
    """Run `git fetch <url> <refspec>` in repo_root.

    Used by `jailbee git fetch` to pull commits from a container's clone via the
    ext::-transport URL built by `sync._build_ext_url`. `refspec` is
    expected in `+refs/heads/<branch>:refs/jailbee/<short>/<branch>` form;
    the leading `+` allows non-fast-forward updates so rewritten history
    inside the container is mirrored without manual cleanup.

    Passes ``-c protocol.ext.allow=always`` because git blocks ``ext::``
    transports by default (CVE-2020-5260 mitigation). We construct the
    URL ourselves from a trusted container name, so allowing it for
    this single invocation is safe.

    Passes ``--no-recurse-submodules`` because git's ``fetch.recurseSubmodules``
    defaults to ``on-demand``: without it, fetching a superproject commit that
    bumps a submodule to a container-authored commit makes git recurse and try
    to fetch that commit from the submodule's *real upstream* (which doesn't
    have it) — failing with ``not our ref``. jailbee transports submodule objects
    itself via ``submodules.transport_submodules_to_host``.

    ``tags`` selects what crosses with the commits. ``reachable`` passes no
    flag at all, because git's automatic tag following already fetches exactly
    the tags reachable from the fetched ref — including lightweight ones, and
    including tags added to commits the host already has (both measured; see
    the design doc). ``none`` and ``all`` map to git's own ``--no-tags`` and
    ``--tags``.

    git's output is inherited by the parent process — the user sees
    progress and the resulting ref update directly.
    """
    tag_flag = {"none": ["--no-tags"], "all": ["--tags"], "reachable": []}[tags]
    returncode = _call_transport(
        [
            "git",
            "-c",
            "protocol.ext.allow=always",
            "fetch",
            "--no-recurse-submodules",
            *tag_flag,
            url,
            refspec,
        ],
        cwd=repo_root,
        op="fetch",
        timeout=timeout,
    )
    if returncode != 0:
        raise GitError(f"git fetch failed (exit {returncode})")


def push_url(
    repo_root: Path,
    url: str,
    refspec: str,
    *,
    quiet: bool = False,
    timeout: float | None = None,
) -> None:
    """Run `git push <url> <refspec>` in repo_root.

    Mirror of `fetch_url` for the host->container direction. Used by
    `jailbee git push` to send a host branch into a container's clone via the
    ``ext::incus exec ... git receive-pack`` URL built by
    ``sync._build_receive_url``. `refspec` is expected in
    `+refs/heads/<branch>:refs/jailbee/host/<branch>` form; the leading `+`
    allows non-FF updates so a force-pushed host branch is mirrored
    without manual cleanup.

    Passes ``-c protocol.ext.allow=always`` because git blocks ``ext::``
    transports by default (CVE-2020-5260 mitigation). We construct the
    URL ourselves from a trusted container name, so allowing it for
    this single invocation is safe.

    Passes ``--no-recurse-submodules`` so a configured
    ``push.recurseSubmodules=check`` can't abort the superproject push over
    unpushed submodule commits — jailbee pushes submodule objects itself via
    ``submodules.transport_submodules_to_container``.

    git's output is inherited by the parent process — the user sees the
    push progress and any error from receive-pack directly.

    ``quiet=True`` discards git's output instead — for pushes that are
    plumbing rather than the user's request (the AHEAD base anchor), whose
    outcome the caller reports itself.
    """
    args = [
        "git",
        "-c",
        "protocol.ext.allow=always",
        "push",
        "--no-recurse-submodules",
        url,
        refspec,
    ]
    if quiet:
        returncode = _call_transport(
            args,
            cwd=repo_root,
            op="push",
            timeout=timeout,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        returncode = _call_transport(args, cwd=repo_root, op="push", timeout=timeout)
    if returncode != 0:
        raise GitError(f"git push failed (exit {returncode})")


def check_ref_format(name: str) -> bool:
    """Return True if `name` is a valid git branch name (`git check-ref-format --branch`)."""
    try:
        result = subprocess.run(
            ["git", "check-ref-format", "--branch", name],
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return False
    return result.returncode == 0


def remote_branch_sha(repo_root: Path, remote: str, branch: str) -> str | None:
    """Return the sha of `refs/heads/<branch>` on `<remote>`, or None if absent.

    Uses `git ls-remote`; a network/SSH round-trip. Used only as the
    `--force-with-lease` anchor, so it runs only on the `--force` path.
    """
    try:
        result = subprocess.run(
            ["git", "ls-remote", remote, f"refs/heads/{branch}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return None
    if result.returncode != 0:
        return None
    line = result.stdout.strip()
    return line.split("\t", 1)[0] if line else None


def remote_branch_sha_strict(repo_root: Path, remote: str, branch: str) -> str | None:
    """Return the remote head SHA, distinguishing a missing head from failure."""
    try:
        result = subprocess.run(
            ["git", "ls-remote", remote, f"refs/heads/{branch}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise GitError(f"Cannot query remote {remote}: {exc}") from exc
    if result.returncode != 0:
        raise GitError(f"Cannot query remote {remote}: {result.stderr.strip()}")
    line = result.stdout.strip()
    return line.split("\t", 1)[0] if line else None


def rename_branch(repo_root: Path, old: str, new: str) -> None:
    """Rename local branch `old` to `new` (`git branch -m`). Raises GitError."""
    returncode = subprocess.call(["git", "branch", "-m", old, new], cwd=repo_root)
    if returncode != 0:
        raise GitError(f"git branch -m failed (exit {returncode})")


def set_upstream(repo_root: Path, branch: str, upstream: str) -> None:
    """Set `branch`'s upstream to `upstream` (`git branch --set-upstream-to`). Raises GitError."""
    returncode = subprocess.call(
        ["git", "branch", f"--set-upstream-to={upstream}", branch], cwd=repo_root
    )
    if returncode != 0:
        raise GitError(f"git branch --set-upstream-to failed (exit {returncode})")


NO_TERMINAL_PUSH_HINT = (
    "If the remote needs credentials, git could not ask for them here: terminal "
    "prompts are disabled (GIT_TERMINAL_PROMPT=0, as in every dashboard action). "
    "Make the push work without a prompt, e.g. a git "
    "credential helper (`gh auth setup-git` for GitHub over HTTPS) or an SSH "
    "remote with a key loaded in a running ssh-agent; or run it from a terminal."
)


def push_to_remote(
    repo_root: Path,
    remote: str,
    src_ref: str,
    branch: str,
    *,
    force_with_lease: str | None = None,
) -> None:
    """Run `git push <remote> <src_ref>:refs/heads/<branch>` in repo_root.

    Used by `jailbee pr` to publish a container's fetched branch
    (`refs/jailbee/<short>/<branch>`) to the GitHub upstream under the host's
    credentials. With `force_with_lease=None` (default) no `--force` and no
    leading `+` is used — git's native fast-forward rule rejects a diverged
    remote branch, which is what we want before opening a PR. When
    `force_with_lease` is a sha, `--force-with-lease=refs/heads/<branch>:<sha>`
    is passed so the branch is overwritten only if it is still at `<sha>`
    (rebased/amended PR head); a concurrent push makes git refuse. jailbee never
    issues a plain `--force`.

    Output is inherited by the parent process so the user sees push
    progress and any SSH auth prompt directly. Under a dashboard, which sets
    `GIT_TERMINAL_PROMPT=0` (`dashboard.runner._child_env`), a fatal failure
    (exit 128) also names `NO_TERMINAL_PUSH_HINT`.
    """
    cmd = ["git", "push"]
    if force_with_lease is not None:
        cmd.append(f"--force-with-lease=refs/heads/{branch}:{force_with_lease}")
    cmd += [remote, f"{src_ref}:refs/heads/{branch}"]
    returncode = subprocess.call(cmd, cwd=repo_root)
    if returncode != 0:
        message = f"git push failed (exit {returncode})"
        # 128 is git's fatal exit (a refused credential among them); a rejected
        # non-fast-forward is 1 and needs no credential advice.
        if returncode == 128 and os.environ.get("GIT_TERMINAL_PROMPT") == "0":
            message += f"\n{NO_TERMINAL_PUSH_HINT}"
        raise GitError(message)


def commit_subject(repo_root: Path, ref: str) -> str | None:
    """Return the subject line of the commit at `ref`, or None.

    None covers both an unresolvable ref and an empty subject — callers
    fall back to another title source.
    """
    ok, out = run_capture(str(repo_root), ["log", "-1", "--format=%s", ref])
    if not ok:
        return None
    subject = out.strip()
    return subject or None


def run_capture(cwd: str, args: list[str]) -> tuple[bool, str]:
    """Run ``git <args>`` in ``cwd``; return ``(exit_ok, stdout)``.

    The generic host-side executor used by the submodule branch-placement
    routine. Never raises: a missing ``git`` / bad cwd maps to ``(False, "")``,
    matching the ``check=False`` style of the other helpers here.
    """
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return (False, "")
    return (result.returncode == 0, result.stdout)


def rev_parse(repo_root: Path, ref: str) -> str | None:
    """Return the full OID of `ref`, or None if it doesn't resolve."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", ref],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return None
    if result.returncode != 0:
        return None
    oid = result.stdout.strip()
    return oid or None


def commit_object_exists(repo_root: Path, sha: str) -> bool:
    """Verify that the object exists locally and resolves to a commit."""
    try:
        result = subprocess.run(
            ["git", "cat-file", "-e", f"{sha}^{{commit}}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return False
    return result.returncode == 0


def is_ancestor(repo_root: Path, old: str, new: str) -> bool | None:
    """Return whether `old` is an ancestor of `new`, or None on git failure.

    Git uses exit 1 for a successful negative ancestry result; other non-zero
    statuses and execution errors mean the relation could not be determined.
    """
    try:
        result = subprocess.run(
            ["git", "merge-base", "--is-ancestor", old, new],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return None
    if result.returncode == 0:
        return True
    if result.returncode == 1:
        return False
    return None


def list_refs(repo_root: Path, prefix: str) -> list[str]:
    """Return all refs under `prefix` (e.g. ``refs/jailbee/feat-foo/``)."""
    try:
        result = subprocess.run(
            ["git", "for-each-ref", "--format=%(refname)", prefix],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return []
    if result.returncode != 0:
        return []
    return [line for line in result.stdout.splitlines() if line.strip()]


def tags_reachable_from(repo_root: Path, ref: str) -> list[str]:
    """Tag names reachable from `ref` — `git tag --merged <ref>`.

    Covers lightweight and annotated tags alike, which is why the push side
    computes the set here instead of using `git push --follow-tags`: that flag
    pushes annotated tags only, and would silently drop the lightweight ones
    the fetch side has always carried.

    Returns [] on any failure (bad ref, missing git): a tag set that cannot be
    computed must degrade to "send no tags", never abort the transfer the user
    actually asked for.
    """
    try:
        result = subprocess.run(
            ["git", "tag", "--merged", ref],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return []
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def list_branches(repo_root: Path) -> list[str]:
    """Return local branch short names in `repo_root`, or [] on failure.

    Same never-raises contract as `list_refs`: shell completion calls this on
    every TAB press, where a missing git binary or a non-repo cwd must produce
    an empty list rather than a traceback across the user's prompt.
    """
    try:
        result = subprocess.run(
            ["git", "for-each-ref", "--format=%(refname:short)", "refs/heads/"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return []
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def list_remote_branches(repo_root: Path, remote: str) -> list[str]:
    """Return `remote`'s remote-tracking branches as short names, or [] on failure.

    Names come without the ``<remote>/`` prefix (``release/2.1``), the form
    `branch_exists_in_source` accepts as a base. The ``HEAD`` symref is left
    out. Only refs already fetched are listed: no network, so it is safe on a
    TAB press. Same never-raises contract as `list_branches`.
    """
    prefix = f"refs/remotes/{remote}/"
    try:
        result = subprocess.run(
            ["git", "for-each-ref", "--format=%(refname)", prefix],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return []
    if result.returncode != 0:
        return []
    names = (line.strip().removeprefix(prefix) for line in result.stdout.splitlines())
    return [n for n in names if n and n != "HEAD"]


def list_base_candidates(repo_root: Path) -> list[str]:
    """Local branches, then upstream-only ones: what `jailbee new` accepts as a base.

    A release branch is usually fetched but never checked out, so it exists
    only as ``refs/remotes/<upstream>/...``. Names present in both lists appear
    once, in the local position. Never raises.
    """
    local = list_branches(repo_root)
    remote = detect_upstream_remote(repo_root) or "origin"
    seen = set(local)
    return [*local, *(b for b in list_remote_branches(repo_root, remote) if b not in seen)]


def delete_ref_checked(repo_root: Path, ref: str) -> None:
    """Delete a ref, raising on failure so durable cleanup can retry."""
    try:
        subprocess.run(
            ["git", "update-ref", "-d", ref],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise GitError(f"could not delete ref {ref}") from exc


def delete_ref(repo_root: Path, ref: str) -> None:
    """Delete a ref via `git update-ref -d`. Never raises."""
    try:
        subprocess.run(
            ["git", "update-ref", "-d", ref],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return


def log_oneline(repo_root: Path, range_spec: str) -> list[str]:
    """Return the oneline log of `range_spec` (e.g. ``abc..def``)."""
    try:
        result = subprocess.run(
            ["git", "log", "--oneline", range_spec],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return []
    if result.returncode != 0:
        return []
    return [line for line in result.stdout.splitlines() if line.strip()]


def local_branch_exists(repo_root: Path, branch: str) -> bool:
    """Return True if `refs/heads/<branch>` exists in `repo_root`."""
    try:
        result = subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return False
    return result.returncode == 0


def remote_ref_exists(repo_root: Path, remote: str, branch: str) -> bool:
    """Return True if `refs/remotes/<remote>/<branch>` exists locally."""
    try:
        result = subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", f"refs/remotes/{remote}/{branch}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return False
    return result.returncode == 0


def is_merged_into(repo_root: Path, branch: str, into: str) -> bool:
    """Return True if `refs/heads/<branch>` is an ancestor of `<into>`.

    Used by `jailbee git pull --cleanup` to verify a host branch is safe to
    delete (its tip is already reachable from the merge target).
    Returns False on any error (missing git, missing ref) — callers
    treat False as "don't offer to delete this branch."
    """
    try:
        result = subprocess.run(
            ["git", "merge-base", "--is-ancestor", f"refs/heads/{branch}", into],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return False
    return result.returncode == 0


def fast_forward_branch(repo_root: Path, branch: str, source_ref: str) -> bool:
    """Fast-forward ``refs/heads/<branch>`` to ``source_ref`` without checkout.

    Uses ``git fetch . <source_ref>:refs/heads/<branch>``, which updates the
    branch ref only when the move is a fast-forward (no leading ``+``), and
    refuses to touch a branch that is currently checked out. Returns True
    on success, False on a non-fast-forward (the caller falls back to the
    checkout path or errors).
    """
    result = subprocess.run(
        ["git", "fetch", ".", f"{source_ref}:refs/heads/{branch}"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0


def update_ref(repo_root: Path, ref: str, new_oid: str, *, old_oid: str | None = None) -> bool:
    """Point `ref` at `new_oid`. Return True on success, False on refusal.

    With `old_oid`, uses `update-ref`'s three-argument compare-and-swap form:
    a commit written between the caller's read and this write loses the race
    rather than being silently overwritten. Without it the write is
    unconditional — callers use that only for a deliberate `--force`.

    Never raises: a missing git binary or a lost swap is a False, matching the
    `check=False` style of the other helpers here.
    """
    args = ["git", "update-ref", ref, new_oid]
    if old_oid is not None:
        args.append(old_oid)
    try:
        result = subprocess.run(args, cwd=repo_root, capture_output=True, text=True, check=False)
    except (FileNotFoundError, OSError):
        return False
    return result.returncode == 0


PlaceStatus = Literal[
    "created",
    "up-to-date",
    "fast-forwarded",
    "diverged",
    "forced",
    "checked-out",
    "failed",
]
"""What `place_branch` did to one `refs/heads/<branch>`.

The single vocabulary for a ref-only branch placement, wherever the repo is:
`submodules.PlacementStatus` and `sync.HostPlacementStatus` extend it with the
one extra outcome each of them has, rather than restating these seven.
"""


def place_branch(
    repo_root: Path, branch: str, new_oid: str, *, force: bool = False
) -> tuple[PlaceStatus, str | None]:
    """Point `refs/heads/<branch>` at `new_oid`; fast-forward only unless forced.

    Returns `(status, old_oid)`, where `old_oid` is the ref's value before the
    call and None when the ref did not exist. Ref writes only: HEAD, the index
    and the working tree are never touched, so this is safe to run while the
    repo sits on another branch.

    It is equally safe when the repo sits *on* `branch`, because a write that
    would move the ref is then refused outright and reported as
    `"checked-out"`. Moving `refs/heads/<branch>` under its own checkout —
    even by a fast-forward — leaves the index and working tree describing the
    old commit, so `git status` reports the new commit's changes as
    uncommitted reversions and committing would revert them for real. No
    commits are lost, which is why this is a refusal and not a failure: a
    caller that wants the branch advanced in place has to do what a checkout
    does (see `sync._place_host_branch`, which fast-forward-merges instead),
    and a caller that must not touch the working tree
    (`submodules.place_branches_from_commit`) wants exactly this refusal.

    Only a *moving* write is refused: creating an absent `refs/heads/<branch>`
    while HEAD already points at an unborn `branch`, and finding the ref
    already at `new_oid`, behave identically on and off HEAD's branch. Both
    are correct there and both are common.

    A fast-forward uses `update_ref`'s compare-and-swap form, so a commit
    written between the read below and the write loses the race instead of
    being clobbered. `force` drops the guard, which is the whole point of it.
    A non-fast-forward without `force` writes nothing and reports
    `"diverged"`. `force` does **not** override the checked-out refusal:
    forcing a ref out from under a live index is the one destructive thing
    this does not do.

    The one ladder for this, shared by the superproject and every submodule:
    two copies drift, and a drifted copy of "may I move this ref?" loses
    commits.
    """
    ref = f"refs/heads/{branch}"
    old_oid = rev_parse(repo_root, ref)
    if old_oid is None:
        ok = update_ref(repo_root, ref, new_oid, old_oid=None)
        return ("created" if ok else "failed", None)
    if old_oid == new_oid:
        return ("up-to-date", old_oid)
    if get_current_branch(repo_root) == branch:
        # Asked before the ancestor probe: whether the move would be a
        # fast-forward is moot when no move is permitted at all.
        return ("checked-out", old_oid)
    ancestor, _ = run_capture(str(repo_root), ["merge-base", "--is-ancestor", old_oid, new_oid])
    if not ancestor:
        if not force:
            return ("diverged", old_oid)
        ok = update_ref(repo_root, ref, new_oid, old_oid=None)
        return ("forced" if ok else "failed", old_oid)
    ok = update_ref(repo_root, ref, new_oid, old_oid=old_oid)
    return ("fast-forwarded" if ok else "failed", old_oid)


def host_tree_dirty(repo_root: Path) -> bool:
    """Return True if ``git status --porcelain`` in ``repo_root`` has output."""
    result = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    return bool(result.stdout.strip())


def checkout_branch(repo_root: Path, branch: str) -> None:
    """Run `git checkout <branch>`. Output goes to the terminal.

    Raises `GitError` on non-zero exit.
    """
    _refuse_host_tree_write(f"Checking out '{branch}'")
    returncode = subprocess.call(["git", "checkout", branch], cwd=repo_root)
    if returncode != 0:
        raise GitError(f"git checkout failed (exit {returncode})")


def merge_ref(
    repo_root: Path,
    ref: str,
    *,
    message: str | None,
    no_ff: bool,
    ff_only: bool,
) -> None:
    """Run `git merge` with the given flags. Output goes to the terminal.

    Raises `GitError` on non-zero exit — typically a conflict, in which
    case the user has already seen git's stderr and the working tree is
    in merge state for manual resolution.
    """
    _refuse_host_tree_write(f"Merging '{ref}'")
    cmd = ["git", "merge"]
    if ff_only:
        cmd.append("--ff-only")
    if no_ff:
        cmd.append("--no-ff")
    if message is not None:
        cmd.extend(["-m", message])
    cmd.append(ref)
    returncode = subprocess.call(cmd, cwd=repo_root)
    if returncode != 0:
        raise GitError(f"git merge failed (exit {returncode})")


def delete_branch(repo_root: Path, branch: str) -> None:
    """Run `git branch -d <branch>`. Output goes to the terminal.

    Uses `-d` (safe delete) not `-D` (force) — callers should verify
    the branch is merged via `is_merged_into` first. Raises `GitError`
    on non-zero exit (e.g., branch not fully merged, currently checked
    out).
    """
    returncode = subprocess.call(["git", "branch", "-d", branch], cwd=repo_root)
    if returncode != 0:
        raise GitError(f"git branch -d failed (exit {returncode})")


def submodule_update(repo_root: Path) -> None:
    """Run `git submodule update --init --checkout --recursive` in repo_root.

    Passes `-c protocol.file.allow=always` so submodule clones from local
    paths work (git blocks the file transport for submodules by default
    since 2.38 / CVE-2022-39253). `--checkout` overrides a configured
    `submodule.<name>.update` — above all `none`, which git would otherwise
    skip, leaving that sub-repo on a stale commit while every other one
    follows its gitlink. Output is inherited by the parent.
    """
    _refuse_host_tree_write("Updating the submodules")
    returncode = subprocess.call(
        [
            "git",
            "-c",
            "protocol.file.allow=always",
            "submodule",
            "update",
            "--init",
            "--checkout",
            "--recursive",
        ],
        cwd=repo_root,
    )
    if returncode != 0:
        raise GitError(f"git submodule update failed (exit {returncode})")


def submodule_absorb_gitdirs(repo_root: Path) -> None:
    """Run `git submodule absorbgitdirs` in repo_root. Best-effort.

    A sub-repo `submodules.transport_submodules_to_host` cloned out of a
    container keeps a legacy `.git` *directory* in the working tree; git's own
    layout since the submodule rewrite is a `.git` *file* pointing at
    `<superproject>/.git/modules/<name>`. This migrates it, preserving the
    sub-repo's remotes and refs.

    A non-zero exit is deliberately ignored rather than raised: by the time
    this runs the objects are already across and the legacy layout still
    works, so failing the caller's pull over a cosmetic migration would be
    the worse outcome. The command is a silent no-op (exit 0, no output) both
    on an already-absorbed repo and on one with no submodules, so it is safe
    to call unconditionally.
    """
    subprocess.call(["git", "submodule", "absorbgitdirs"], cwd=repo_root)


def fetch_url_multi(
    repo_root: Path, url: str, refspecs: list[str], *, timeout: float | None = None
) -> None:
    """`git fetch <url> <refspec...>` in repo_root (multiple refspecs).

    ``--no-recurse-submodules``: this is itself a per-submodule transport, so
    we must not let git's ``on-demand`` default recurse further (see
    ``fetch_url``).
    """
    returncode = _call_transport(
        [
            "git",
            "-c",
            "protocol.ext.allow=always",
            "fetch",
            "--no-recurse-submodules",
            url,
            *refspecs,
        ],
        cwd=repo_root,
        op="fetch",
        timeout=timeout,
    )
    if returncode != 0:
        raise GitError(f"git fetch failed (exit {returncode})")


def push_url_multi(
    repo_root: Path, url: str, refspecs: list[str], *, timeout: float | None = None
) -> None:
    """`git push <url> <refspec...>` in repo_root (multiple refspecs).

    ``--no-recurse-submodules``: jailbee drives submodule transport explicitly;
    don't let a configured ``push.recurseSubmodules`` interfere (see
    ``push_url``).
    """
    returncode = _call_transport(
        [
            "git",
            "-c",
            "protocol.ext.allow=always",
            "push",
            "--no-recurse-submodules",
            url,
            *refspecs,
        ],
        cwd=repo_root,
        op="push",
        timeout=timeout,
    )
    if returncode != 0:
        raise GitError(f"git push failed (exit {returncode})")


def init_subrepo_gitdir(gitdir: Path, origin_url: str) -> None:
    """Create a gitdir without a worktree, ready for submodule update --init.

    A non-bare gitdir can later adopt core.worktree without Git rejecting the
    combination of core.bare and core.worktree. Writes only under the gitdir.
    """
    _refuse_host_tree_write(f"Creating a new submodule gitdir '{gitdir}'")
    gitdir.parent.mkdir(parents=True, exist_ok=True)
    for args in (
        ["init", "-q", "--bare", str(gitdir)],
        ["--git-dir", str(gitdir), "config", "core.bare", "false"],
        ["--git-dir", str(gitdir), "remote", "add", "origin", origin_url],
    ):
        result = subprocess.run(["git", *args], capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise GitError(f"git {args[0]} failed: {result.stderr.strip()}")


def submodule_status_paths(repo_root: Path) -> list[str]:
    """Return submodule paths (recursive, top-relative) via `git submodule status`.

    Each line looks like ` <sha> <path> (<describe>)`, `-<sha> <path>`, or
    `+<sha> <path>` — the second whitespace-token is the path. Returns []
    when there are no submodules (or the call errors).
    """
    try:
        result = subprocess.run(
            ["git", "submodule", "status", "--recursive"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return []
    if result.returncode != 0:
        return []
    paths: list[str] = []
    for line in result.stdout.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2:
            paths.append(parts[1])
    return paths
