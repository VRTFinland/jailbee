"""GitHub PR resolution and fetch — supports `jailbee new --pr <N>`.

This module is the only place that calls the `gh` CLI. All other jailbee
modules stay PR-agnostic. The main functions are:

  - resolve_pr(): subprocess `gh pr view` → PrInfo
  - fetch_pr_head(): subprocess `git fetch <remote> +pull/N/head:...`
                     into jailbee's own `refs/jailbee/pr/<N>/head`
  - resolve_pr_head_sha(): the --no-fetch counterpart — resolve the head
                           from refs already on the host
  - create_pr(): subprocess `gh pr create` → PrCreated
                 (used by `jailbee pr`; idempotent on already-exists)
  - view_existing_pr(): subprocess `gh pr view <head> --json` (update path)
  - edit_pr(): subprocess `gh pr edit` — update title/body
  - set_ready(): subprocess `gh pr ready [--undo]` — toggle draft state
  - open_pr_in_browser(): subprocess `gh pr view --web` (best effort)

All raise PrError subclasses with user-actionable messages on failure.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Never

from jailbee.comment_edit import CommentSnapshot
from jailbee.retry import with_remote_retry

GH_PR_VIEW_JSON_FIELDS = (
    "number,headRefName,headRefOid,state,baseRefName,author,"
    "isCrossRepository,headRepositoryOwner,isDraft"
)


@dataclass(frozen=True)
class PrInfo:
    """Resolved metadata for a single GitHub PR.

    The last three fields describe *where the head lives and who owns it*.
    They carry defaults because gh may serialise them as `null` (a deleted
    author) and because test helpers construct PrInfo with the core fields
    only; `resolve_pr` always sets them explicitly.
    """

    number: int
    head_ref: str
    head_sha: str
    state: Literal["OPEN", "CLOSED", "MERGED"]
    base_ref: str
    author_login: str | None = None
    is_cross_repository: bool = False
    head_repo_owner: str | None = None
    is_draft: bool = False


@dataclass(frozen=True)
class FetchResult:
    """Outcome of fetching a PR head into `refs/jailbee/pr/<N>/head`."""

    updated: bool
    prev_sha: str | None  # None when jailbee had not fetched this head before
    new_sha: str
    ref: str  # the host ref the head now lives in


@dataclass(frozen=True)
class PreparedPr:
    info: PrInfo
    commit: str


def prepare_pr(
    repo_root: Path,
    number: int,
    *,
    remote: str,
    no_fetch: bool = False,
    info: Callable[[str], object],
    warn: Callable[[str], object],
) -> PreparedPr:
    """Resolve and pin a PR head, refreshing its base when fetching."""
    resolved = resolve_pr(repo_root, number, remote=remote)
    if resolved.state == "CLOSED":
        warn(f"PR #{number} is CLOSED (not merged). Continuing.")
    elif resolved.state == "MERGED":
        warn(f"PR #{number} is already MERGED. Continuing.")
    if no_fetch:
        commit = resolve_pr_head_sha(repo_root, resolved)
        info(
            f"PR #{number} '{resolved.head_ref}' at {commit[:12]} "
            "(--no-fetch: using the host's copy)"
        )
    else:
        result = fetch_pr_head(repo_root, resolved, remote=remote)
        commit = result.new_sha
        if result.updated:
            info(f"PR #{number} '{resolved.head_ref}' fetched ({commit[:12]})")
        else:
            info(f"PR #{number} '{resolved.head_ref}' already at {commit[:12]}")
        base_sha = fetch_base_ref(repo_root, resolved.base_ref, remote=remote)
        if base_sha is None:
            warn(
                f"Could not fetch PR base branch '{resolved.base_ref}' from origin; "
                "AHEAD numbers in `jailbee ls` may be inflated."
            )
        else:
            info(f"PR #{number} base '{resolved.base_ref}' at {base_sha[:12]}")
    return PreparedPr(resolved, commit)


@dataclass(frozen=True)
class PrCreated:
    """Outcome of create_pr — the PR that now exists for the head branch."""

    number: int
    url: str
    already_existed: bool


class PrError(Exception):
    """Base for all pr.py errors."""


class PrResolveError(PrError):
    """`gh pr view` failed: gh missing, not authed, PR not found, etc."""


class PrFetchError(PrError):
    """git fetch of the PR head failed (gh/network/auth, or git missing)."""


class PrCreateError(PrError):
    """`gh pr create` failed: gh missing, not authed, validation error, etc."""


class PrEditError(PrError):
    """`gh pr edit` / `gh pr ready` failed: gh missing, not authed, etc."""


def attachment_request(
    repo_root: Path, args: list[str], *, env: dict[str, str], timeout: int
) -> subprocess.CompletedProcess[bytes]:
    """Run one image request; the attachment module owns validation and recovery."""
    return subprocess.run(
        ["gh", "api", *args],
        cwd=repo_root,
        capture_output=True,
        check=False,
        timeout=timeout,
        env=env,
    )


def resolve_pr(
    repo_root: Path,
    number: int,
    *,
    remote: str,
    repo: str | None = None,
    timeout: float | None = None,
) -> PrInfo:
    """Resolve PR metadata via `gh pr view`.

    Pre-flights `git remote get-url <remote>` to fail fast with a clear
    message when the upstream is missing or isn't on GitHub, then invokes
    `gh pr view <number> --json ...` with cwd=repo_root so gh's own
    auto-detection picks up the right repo.

    Pass `repo` to pin GitHub operations to an explicit owner/name slug.
    Otherwise `gh` resolves the repo by its own rules (it prefers a remote
    named `upstream`, and honours `gh repo set-default`), so in a multi-remote
    repo it may not land on `remote`. This pre-flight only guarantees that the
    remote jailbee itself fetches from is a GitHub one.
    """
    _validate_github_origin(repo_root, remote, timeout=timeout)
    cmd = ["gh", "pr", "view", str(number), "--json", GH_PR_VIEW_JSON_FIELDS]
    if repo is not None:
        cmd += ["--repo", repo]
    try:
        proc = subprocess.run(
            cmd,
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except FileNotFoundError as e:
        raise PrResolveError("--pr requires the 'gh' CLI. Install: https://cli.github.com/") from e
    if proc.returncode != 0:
        _raise_from_gh_failure(number, proc.stderr)
    return _pr_info_from_json(proc.stdout)


def _pr_info_from_json(stdout: str) -> PrInfo:
    """Build a PrInfo from `gh pr view --json GH_PR_VIEW_JSON_FIELDS` output."""
    data = json.loads(stdout)
    return PrInfo(
        number=data["number"],
        head_ref=data["headRefName"],
        head_sha=data["headRefOid"],
        state=data["state"],
        is_draft=bool(data.get("isDraft")),
        base_ref=data["baseRefName"],
        author_login=(data.get("author") or {}).get("login"),
        is_cross_repository=bool(data.get("isCrossRepository")),
        head_repo_owner=(data.get("headRepositoryOwner") or {}).get("login"),
    )


def implicit_gh_repo(repo_root: Path) -> str | None:
    """Ask gh which GitHub.com repository its implicit lookup actually targets."""
    from jailbee.github_repo import github_slug, is_github_slug

    try:
        proc = subprocess.run(
            ["gh", "repo", "view", "--json", "url"],
            cwd=repo_root,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        if proc.returncode == 0:
            url = json.loads(proc.stdout)["url"]
            slug = github_slug(url) if isinstance(url, str) else None
            if slug and is_github_slug(slug):
                return slug.lower()
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        pass
    return None


def gh_repo_overridden() -> bool:
    """Whether the launcher's gh environment can change an unpinned PR lookup."""
    return bool(
        os.environ.get("GH_REPO") or os.environ.get("GH_HOST", "").lower() not in {"", "github.com"}
    )


def open_publish_pr(repo_root: Path, repo: str, head: str) -> int | Literal["absent"]:
    """Find one open PR on this repository's own head, or prove there is none.

    This is advisory dashboard evidence, not the command's execution-time lookup.
    A failed or incomplete query must not look like a confirmed empty result.
    """
    limit = 100
    cmd = [
        "gh",
        "pr",
        "list",
        "--repo",
        f"github.com/{repo}",
        "--state",
        "open",
        "--head",
        head,
        "--json",
        "number,headRefName,state,isCrossRepository",
        "--limit",
        str(limit),
    ]
    try:
        proc = subprocess.run(
            cmd,
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        if proc.returncode != 0:
            raise PrResolveError(f"Cannot determine the open PR for {head}")
        rows = json.loads(proc.stdout)
        if not isinstance(rows, list) or len(rows) >= limit:
            raise ValueError("incomplete PR list")
        matches = []
        for row in rows:
            number = row["number"]
            same_repo = row["isCrossRepository"] is False
            if (
                type(number) is not int
                or number < 1
                or type(row["isCrossRepository"]) is not bool
                or row["headRefName"] != head
                or row["state"] != "OPEN"
            ):
                raise ValueError("unexpected PR metadata")
            if same_repo:
                matches.append(number)
        if len(matches) > 1:
            raise ValueError("multiple open PRs for the publish head")
        return matches[0] if matches else "absent"
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        raise PrResolveError(f"Cannot determine the open PR for {head}") from exc


def find_open_pr_for_branch_strict(repo_root: Path, branch: str, *, repo: str) -> PrInfo | None:
    """Find an open same-repository head, failing closed on lookup errors."""
    cmd = [
        "gh",
        "pr",
        "list",
        "--repo",
        repo,
        "--state",
        "open",
        "--head",
        branch,
        "--json",
        GH_PR_VIEW_JSON_FIELDS,
        "--limit",
        "100",
    ]
    try:
        proc = subprocess.run(cmd, cwd=repo_root, capture_output=True, text=True, check=False)
        if proc.returncode:
            raise PrResolveError(f"Cannot inspect existing PRs for {branch}: {proc.stderr.strip()}")
        data = json.loads(proc.stdout)
        if not isinstance(data, list):
            raise ValueError("expected a PR list")
        matches = [_pr_info_from_json(json.dumps(item)) for item in data]
        matches = [item for item in matches if item.head_ref == branch]
        if len(matches) > 1:
            raise PrResolveError(f"Multiple open PRs match head {branch}; specify a PR")
        return matches[0] if matches else None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise PrResolveError(f"Cannot inspect existing PRs for {branch}: {exc}") from exc


def find_pr_for_branch(repo_root: Path, branch: str, *, repo: str | None = None) -> PrInfo | None:
    """Return the PR whose head is `branch`, or None when there is none.

    `jailbee pr` uses this on the create path: a container made from an existing
    branch carries no PR label, yet that branch may already have a PR open —
    and without this lookup jailbee would propose a fresh head branch name and open
    a *second* PR for the same work.

    Best-effort by design: no PR, no `gh`, no network, an origin that is not on
    GitHub, or output gh changes the shape of all yield None, which falls back
    to the ordinary create path. Never raises.
    """
    cmd = ["gh", "pr", "view", branch, "--json", GH_PR_VIEW_JSON_FIELDS]
    if repo is not None:
        cmd += ["--repo", repo]
    try:
        proc = subprocess.run(
            cmd,
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return None
    if proc.returncode != 0:
        return None
    try:
        return _pr_info_from_json(proc.stdout)
    except (json.JSONDecodeError, KeyError, TypeError):
        return None


def pr_head_ref(number: int) -> str:
    """Host ref where jailbee keeps PR #`number`'s head.

    Deliberately *not* a branch. `git fetch` refuses to update a
    `refs/heads/*` ref that is checked out in any worktree of the repo
    ("refusing to fetch into branch ... checked out at ..."), which made
    `jailbee new --pr N` fail outright whenever the host happened to have the
    PR's own branch checked out — the normal state when reviewing your own
    PR. jailbee's own namespace has no such restriction, cannot collide with
    the user's branches, and keeps the fetched objects alive against `gc`.
    """
    return f"refs/jailbee/pr/{number}/head"


def fetch_pr_head(repo_root: Path, pr: PrInfo, *, remote: str) -> FetchResult:
    """Fetch PR head into `refs/jailbee/pr/<N>/head` (forced).

    Uses `git fetch <remote> +pull/<N>/head:refs/jailbee/pr/<N>/head`, which works
    uniformly for same-repo and fork PRs and never touches a branch — see
    `pr_head_ref`. The refspec is forced because the PR head is
    authoritative: an author who force-pushes (rebase, amend) rewrites it,
    and jailbee's copy must follow rather than reject the update.

    Returns a FetchResult describing whether jailbee's copy of the head moved.
    When jailbee had not fetched this head before, `prev_sha` is `None` and
    `updated` is `True`. Raises PrFetchError when the fetch fails, which is
    offered as a retry on a TTY (see `retry.with_remote_retry`).
    """
    prev_sha = _rev_parse(repo_root, pr_head_ref(pr.number))

    with_remote_retry(
        lambda: _run_pr_head_fetch(repo_root, pr, remote),
        label=f"fetching PR #{pr.number}'s head",
        catch=PrFetchError,
    )

    return FetchResult(
        updated=prev_sha != pr.head_sha,
        prev_sha=prev_sha,
        new_sha=pr.head_sha,
        ref=pr_head_ref(pr.number),
    )


def _run_pr_head_fetch(repo_root: Path, pr: PrInfo, remote: str) -> None:
    """Fetch PR `pr`'s head into `refs/jailbee/pr/<N>/head` once.

    The retryable unit of `fetch_pr_head`: one `git fetch` plus the
    classification of its failure as `PrFetchError`.
    """
    refspec = f"+pull/{pr.number}/head:{pr_head_ref(pr.number)}"
    try:
        proc = subprocess.run(
            ["git", "fetch", remote, refspec],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError) as e:
        raise PrFetchError("--pr requires git to be installed and on PATH") from e
    if proc.returncode != 0:
        raise PrFetchError(f"git fetch failed for PR #{pr.number}: {proc.stderr.strip()}")


UNATTENDED_FETCH_TIMEOUT = 30
"""Seconds an unattended PR head fetch may take before it is given up on."""


def _unattended_ssh_command(repo_root: Path) -> str:
    """The ssh command git would use, with `-o BatchMode=yes` appended.

    `GIT_SSH_COMMAND` wins over `core.sshCommand`, as in git itself; with
    neither, plain `ssh`. Appending (not replacing) keeps the user's key and
    config options.
    """
    base = os.environ.get("GIT_SSH_COMMAND", "").strip()
    if not base:
        proc = subprocess.run(
            ["git", "config", "--get", "core.sshCommand"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        base = proc.stdout.strip() if proc.returncode == 0 else ""
    return f"{base or 'ssh'} -o BatchMode=yes"


def _unattended_git_fetch(
    repo_root: Path, remote: str, refspec: str, *, timeout: int
) -> subprocess.CompletedProcess[str]:
    """Run `git fetch remote refspec` that can neither prompt nor hang.

    Git's terminal prompt, askpass programs and credential helpers' interactive
    mode are off, ssh runs in batch mode, stdin is closed and the fetch is
    bounded by `timeout`. May raise TimeoutExpired / OSError.
    """
    env = {
        **{k: v for k, v in os.environ.items() if k not in ("GIT_ASKPASS", "SSH_ASKPASS")},
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_SSH_COMMAND": _unattended_ssh_command(repo_root),
    }
    return subprocess.run(
        [
            "git",
            "-c",
            "credential.interactive=never",
            "-c",
            "core.askPass=",
            "fetch",
            remote,
            refspec,
        ],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=timeout,
    )


def fetch_pr_head_unattended(
    repo_root: Path, number: int, *, remote: str, timeout: int = UNATTENDED_FETCH_TIMEOUT
) -> None:
    """Fetch PR `number`'s head into `refs/jailbee/pr/<N>/head`, never prompting.

    For the detached state service, which has no terminal: git's terminal
    prompt, askpass programs and credential helpers' interactive mode are off, ssh runs in batch
    mode, stdin is closed and the fetch is bounded by `timeout`. A failed
    fetch leaves the ref as it was. Raises PrFetchError.
    """
    refspec = f"+pull/{number}/head:{pr_head_ref(number)}"
    try:
        proc = _unattended_git_fetch(repo_root, remote, refspec, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise PrFetchError(f"git fetch for PR #{number} timed out after {timeout} s") from e
    except (FileNotFoundError, OSError) as e:
        raise PrFetchError(f"git fetch for PR #{number} could not run: {e}") from e
    if proc.returncode != 0:
        raise PrFetchError(f"git fetch failed for PR #{number}: {proc.stderr.strip()}")


def refresh_pr_head(repo_root: Path, number: int, *, remote: str) -> FetchResult:
    """Interactive refresh of PR `number`'s head (auth prompts allowed, retry offered).

    The by-number counterpart of `fetch_pr_head`, for callers that have only a
    PR number: no gh lookup, so `new_sha` is read back from the fetched ref.
    """
    prev_sha = _rev_parse(repo_root, pr_head_ref(number))
    with_remote_retry(
        lambda: _run_pr_head_fetch(repo_root, _bare_pr(number), remote),
        label=f"fetching PR #{number}'s head",
        catch=PrFetchError,
    )
    new_sha = _rev_parse(repo_root, pr_head_ref(number))
    if new_sha is None:
        raise PrFetchError(f"PR #{number}'s head is missing after the fetch")
    return FetchResult(
        updated=prev_sha != new_sha,
        prev_sha=prev_sha,
        new_sha=new_sha,
        ref=pr_head_ref(number),
    )


def _bare_pr(number: int) -> PrInfo:
    """A PrInfo carrying only the number, for `_run_pr_head_fetch`."""
    return PrInfo(number=number, head_ref="", head_sha="", state="OPEN", base_ref="")


def _rev_parse(repo_root: Path, ref: str) -> str | None:
    """Resolve `ref` in `repo_root`; None when it does not exist.

    Raises PrFetchError when git itself is unavailable — a missing git is a
    setup problem, not an absent ref.
    """
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", ref],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError) as e:
        raise PrFetchError("--pr requires git to be installed and on PATH") from e
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def fetch_base_ref(repo_root: Path, base_ref: str, *, remote: str) -> str | None:
    """Refresh ``refs/remotes/<remote>/<base_ref>`` in `repo_root`; return its SHA.

    A PR-review container's AHEAD numbers are computed against
    ``refs/jailbee/base/<base_ref>``, which `lifecycle` seeds from the host's
    ``refs/remotes/<remote>/<base_ref>`` at create time. Fetching the PR head
    alone leaves that remote-tracking ref at whatever the host last fetched;
    once it predates the PR's branch point, the three-dot diff picks *it* as
    the merge base and folds every base-branch commit made since into the PR's
    diff. Refreshing it here makes the seeded anchor at-or-after the branch
    point, which is exactly the condition for `jailbee ls` to match GitHub.

    The refspec is forced: a base branch can be rebased or force-pushed
    upstream, and the remote-tracking ref must follow the real remote tip.

    Best-effort and unattended (never prompts; bounded by
    `UNATTENDED_FETCH_TIMEOUT`) — returns ``None`` on any failure (base branch
    deleted upstream, no network, timeout, git missing) and never raises. A stale anchor
    degrades the AHEAD numbers; it must not block container creation.
    """
    refspec = f"+refs/heads/{base_ref}:refs/remotes/{remote}/{base_ref}"
    try:
        proc = _unattended_git_fetch(repo_root, remote, refspec, timeout=UNATTENDED_FETCH_TIMEOUT)
        if proc.returncode != 0:
            return None
        resolved = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"refs/remotes/{remote}/{base_ref}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if resolved.returncode != 0:
        return None
    return resolved.stdout.strip() or None


def resolve_pr_head_sha(repo_root: Path, pr: PrInfo) -> str:
    """Resolve PR `pr`'s head from refs already on the host, without fetching.

    The --no-fetch path: jailbee's own `refs/jailbee/pr/<N>/head` first (what a
    previous `--pr` run left behind, and the only ref jailbee itself maintains),
    then a local `refs/heads/<head_ref>` for the user who fetched the head by
    hand. Raises PrError when the head is on neither — without it the
    container would be built against the wrong code.
    """
    for ref in (pr_head_ref(pr.number), f"refs/heads/{pr.head_ref}"):
        sha = _rev_parse(repo_root, ref)
        if sha is not None:
            return sha
    raise PrError(
        f"PR #{pr.number}'s head is not on the host: neither "
        f"'{pr_head_ref(pr.number)}' nor 'refs/heads/{pr.head_ref}' exists in "
        f"{repo_root}. Drop --no-fetch to fetch it."
    )


def create_pr(
    repo_root: Path,
    *,
    head: str,
    base: str,
    title: str,
    body: str,
    remote: str,
    draft: bool = True,
    label: str = "jailbee pr",
    repo: str | None = None,
) -> PrCreated:
    """Create a GitHub PR for `head` via `gh pr create` (non-interactive).

    Pre-flights the GitHub upstream like resolve_pr. When gh reports that a
    PR for `head` already exists, the existing PR is looked up with
    `gh pr view <head>` and returned with `already_existed=True`, making
    repeated invocations idempotent for the caller.

    The `label` parameter names the caller in error messages. It defaults to
    "jailbee pr" because create_pr is reached only from the `jailbee pr`
    command (never from `jailbee new --pr`). When forwarded to
    _validate_github_origin, this corrects the old pre-flight message that
    named "--pr", a flag that doesn't exist for this command.
    """
    _validate_github_origin(repo_root, remote, label=label)
    cmd = [
        "gh",
        "pr",
        "create",
        "--head",
        head,
        "--base",
        base,
        "--title",
        title,
        "--body",
        body,
    ]
    if draft:
        cmd.append("--draft")
    if repo is not None:
        cmd += ["--repo", repo]
    try:
        proc = subprocess.run(cmd, cwd=repo_root, capture_output=True, text=True, check=False)
    except FileNotFoundError as e:
        raise PrCreateError(
            f"{label} requires the 'gh' CLI. Install: https://cli.github.com/"
        ) from e
    if proc.returncode != 0:
        stderr = proc.stderr
        if "already exists" in stderr.lower():
            return view_existing_pr(repo_root, head, **({"repo": repo} if repo is not None else {}))
        if (
            "not logged" in stderr.lower()
            or "authentication" in stderr.lower()
            or "gh auth login" in stderr.lower()
        ):
            raise PrCreateError("'gh' is not authenticated. Run: gh auth login")
        raise PrCreateError(f"'gh pr create' failed: {stderr.strip()}")
    url = proc.stdout.strip().splitlines()[-1].strip() if proc.stdout.strip() else ""
    return PrCreated(number=_number_from_url(url), url=url, already_existed=False)


def open_pr_in_browser(repo_root: Path, number: int) -> None:
    """Open PR #`number` in the browser via `gh pr view --web` (best effort)."""
    subprocess.run(
        ["gh", "pr", "view", str(number), "--web"],
        cwd=repo_root,
        check=False,
    )


def edit_pr(
    repo_root: Path,
    number: int,
    *,
    title: str | None = None,
    body: str | None = None,
    repo: str | None = None,
) -> None:
    """Update PR #`number`'s title/body via `gh pr edit`.

    A field left as None is omitted so it stays unchanged; a no-op when both
    are None. Used by `jailbee pr` on the update path.
    """
    if title is None and body is None:
        return
    cmd = ["gh", "pr", "edit", str(number)]
    if repo is not None:
        cmd += ["--repo", repo]
    if title is not None:
        cmd += ["--title", title]
    if body is not None:
        cmd += ["--body", body]
    _run_gh_mutation(repo_root, cmd, "gh pr edit")


def set_ready(repo_root: Path, number: int, ready: bool, *, repo: str | None = None) -> None:
    """Mark PR #`number` ready (`gh pr ready`) or back to draft (`--undo`)."""
    cmd = ["gh", "pr", "ready", str(number)]
    if repo is not None:
        cmd += ["--repo", repo]
    if not ready:
        cmd.append("--undo")
    _run_gh_mutation(repo_root, cmd, "gh pr ready")


def set_state(repo_root: Path, number: int, state: str, *, repo: str | None = None) -> None:
    """Close (`gh pr close`) or reopen (`gh pr reopen`) PR #`number`."""
    verb = "close" if state == "closed" else "reopen"
    cmd = ["gh", "pr", verb, str(number)]
    if repo is not None:
        cmd += ["--repo", repo]
    _run_gh_mutation(repo_root, cmd, f"gh pr {verb}")


class PrReviewError(PrError):
    """Posting a review, a reply, or a comment failed."""


def _run_gh_api(
    repo_root: Path,
    cmd: list[str],
    payload: str | None,
    label: str,
    *,
    graphql_errors: bool = False,
) -> dict[str, Any]:
    """Run a `gh api` call, return its parsed JSON response.

    The sibling of `_run_gh_mutation` for calls whose *response* matters:
    every mutation here reports the created object's `html_url`, which is what
    the user is shown afterwards.
    """
    try:
        proc = subprocess.run(
            cmd,
            cwd=repo_root,
            input=payload,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as e:
        raise PrReviewError(
            f"{label} requires the 'gh' CLI. Install: https://cli.github.com/"
        ) from e
    if proc.returncode != 0:
        stderr = proc.stderr.lower()
        if "not logged" in stderr or "authentication" in stderr or "gh auth login" in stderr:
            raise PrReviewError("'gh' is not authenticated. Run: gh auth login")
        if graphql_errors:
            # gh exits nonzero for GraphQL application errors, even with HTTP 200.
            try:
                response = json.loads(proc.stdout)
            except json.JSONDecodeError:
                response = None
            if isinstance(response, dict) and (errors := response.get("errors")):
                raise PrReviewError(f"'{label}' failed: {errors[0]['message']}")
        raise PrReviewError(f"'{label}' failed: {proc.stderr.strip()}")
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as e:
        raise PrReviewError(f"'{label}' returned output that is not JSON") from e
    return data if isinstance(data, dict) else {}


@dataclass(frozen=True)
class PendingReview:
    """An unpublished review, identified for both REST and GraphQL."""

    id: int
    node_id: str
    url: str
    body: str
    commit_oid: str


def _run_gh_graphql(
    repo_root: Path, query: str, variables: dict[str, Any], label: str
) -> dict[str, Any]:
    """Run GraphQL with typed variables and report application-level errors."""
    cmd = ["gh", "api", "graphql"]
    payload = None
    if "owner" in variables and "name" in variables:
        # gh expands repository placeholders in typed fields, not in stdin JSON.
        cmd += ["-f", f"query={query}"]
        for key, value in variables.items():
            flag = "-f" if isinstance(value, str) and value not in ("{owner}", "{repo}") else "-F"
            cmd += [flag, f"{key}={value}"]
    else:
        cmd += ["--input", "-"]
        payload = json.dumps({"query": query, "variables": variables})
    data = _run_gh_api(repo_root, cmd, payload, label, graphql_errors=True)
    if errors := data.get("errors"):
        raise PrReviewError(f"'{label}' failed: {errors[0]['message']}")
    return data


def find_pending_review(
    repo_root: Path, number: int, *, repo: str | None = None
) -> PendingReview | None:
    """Find the viewer's pending review, if any."""
    owner, name = "{owner}", "{repo}"
    if repo is not None:
        try:
            owner, name = repo.split("/")
        except ValueError as e:
            raise PrReviewError("repository must be an owner/name slug") from e
    query = """
        query($owner: String!, $name: String!, $number: Int!) {
          repository(owner: $owner, name: $name) {
            pullRequest(number: $number) {
              reviews(states: PENDING, first: 20) {
                nodes { databaseId id url body viewerDidAuthor commit { oid } }
              }
            }
          }
        }
    """
    response = _run_gh_graphql(
        repo_root, query, {"owner": owner, "name": name, "number": number}, "find pending review"
    )
    try:
        nodes = response["data"]["repository"]["pullRequest"]["reviews"]["nodes"]
        for node in nodes:
            if node["viewerDidAuthor"]:
                return PendingReview(
                    int(node["databaseId"]),
                    node["id"],
                    node["url"],
                    node["body"],
                    node["commit"]["oid"],
                )
    except (KeyError, TypeError, ValueError) as e:
        raise PrReviewError("'find pending review' returned an invalid review response") from e
    return None


def create_pending_review(
    repo_root: Path,
    number: int,
    *,
    commit_id: str,
    body: str,
    comments: list[dict[str, Any]],
    repo: str | None = None,
) -> PendingReview:
    """Create a pending review without submitting it."""
    cmd = [
        "gh",
        "api",
        "--method",
        "POST",
        f"repos/{repo or '{owner}/{repo}'}/pulls/{number}/reviews",
        "--input",
        "-",
    ]
    response = _run_gh_api(
        repo_root,
        cmd,
        json.dumps({"commit_id": commit_id, "body": body, "comments": comments}),
        "create pending review",
    )
    try:
        return PendingReview(
            int(response["id"]),
            response["node_id"],
            response["html_url"],
            response["body"],
            response.get("commit_id") or commit_id,
        )
    except (KeyError, TypeError, ValueError) as e:
        raise PrReviewError("'create pending review' returned an invalid review response") from e


def add_pending_review_thread(
    repo_root: Path, review: PendingReview, comment: dict[str, Any]
) -> None:
    """Append an inline thread to an existing pending review."""
    try:
        fields = {key: comment[key] for key in ("path", "line", "side", "body")}
        fields["pullRequestReviewId"] = review.node_id
        for source, target in (("start_line", "startLine"), ("start_side", "startSide")):
            if source in comment:
                fields[target] = comment[source]
    except KeyError as e:
        raise PrReviewError(f"pending review comment is missing {e}") from e
    _run_gh_graphql(
        repo_root,
        """mutation($input: AddPullRequestReviewThreadInput!) {
          addPullRequestReviewThread(input: $input) { thread { id } }
        }""",
        {"input": fields},
        "add pending review thread",
    )


def update_pending_review_body(
    repo_root: Path, number: int, review: PendingReview, body: str, *, repo: str | None = None
) -> None:
    """Replace a review summary unconditionally; unsafe for draft publication.

    A stale PendingReview can refer to a submitted review. GitHub does not
    document an atomic pending-only condition for this endpoint.
    """
    cmd = [
        "gh",
        "api",
        "--method",
        "PUT",
        f"repos/{repo or '{owner}/{repo}'}/pulls/{number}/reviews/{review.id}",
        "--input",
        "-",
    ]
    _run_gh_api(repo_root, cmd, json.dumps({"body": body}), "update pending review body")


def add_pending_reply(
    repo_root: Path,
    review: PendingReview,
    comment_id: int,
    body: str,
    *,
    repo: str | None = None,
) -> None:
    """Resolve a REST comment ID and attach a reply to a pending review."""
    cmd = [
        "gh",
        "api",
        "--method",
        "GET",
        f"repos/{repo or '{owner}/{repo}'}/pulls/comments/{comment_id}",
    ]
    response = _run_gh_api(repo_root, cmd, None, "get review comment")
    try:
        node_id = response["node_id"]
    except KeyError as e:
        raise PrReviewError("'get review comment' returned no node_id") from e
    _run_gh_graphql(
        repo_root,
        """mutation($input: AddPullRequestReviewCommentInput!) {
          addPullRequestReviewComment(input: $input) { comment { id } }
        }""",
        {"input": {"pullRequestReviewId": review.node_id, "inReplyTo": node_id, "body": body}},
        "add pending reply",
    )


def submit_review(
    repo_root: Path,
    number: int,
    *,
    commit_id: str,
    body: str,
    comments: list[dict[str, Any]],
    repo: str | None = None,
) -> str:
    """Post one review (event COMMENT) carrying every line comment at once.

    A single API call, so the whole set lands or none of it does — which is
    what makes a retry after a failure safe.
    """
    payload = json.dumps(
        {"commit_id": commit_id, "body": body, "event": "COMMENT", "comments": comments}
    )
    cmd = [
        "gh",
        "api",
        "--method",
        "POST",
        f"repos/{repo or '{owner}/{repo}'}/pulls/{number}/reviews",
        "--input",
        "-",
    ]
    return str(_run_gh_api(repo_root, cmd, payload, "gh api pulls/reviews").get("html_url", ""))


def reply_to_review_comment(
    repo_root: Path, number: int, comment_id: int, body: str, *, repo: str | None = None
) -> str:
    """Reply to review comment `comment_id` on PR #`number` (threaded reply)."""
    payload = json.dumps({"body": body})
    cmd = [
        "gh",
        "api",
        "--method",
        "POST",
        f"repos/{repo or '{owner}/{repo}'}/pulls/{number}/comments/{comment_id}/replies",
        "--input",
        "-",
    ]
    return str(
        _run_gh_api(repo_root, cmd, payload, "gh api pulls/comments/replies").get("html_url", "")
    )


_PULL_API_URL_RE = re.compile(r"https://api\.github\.com/repos/([^/]+/[^/]+)/pulls/([1-9][0-9]*)")


def get_review_comment(repo_root: Path, repo: str, comment_id: int) -> CommentSnapshot:
    """Read one pull-request review (line) comment, a reply included."""
    cmd = ["gh", "api", f"repos/{repo}/pulls/comments/{comment_id}"]
    data = _run_gh_api(repo_root, cmd, None, "gh api pulls/comments")
    user = data.get("user")
    login = user.get("login") if isinstance(user, dict) else None
    cid, body, url = data.get("id"), data.get("body"), data.get("html_url")
    if type(cid) is not int or not isinstance(login, str) or not isinstance(url, str):
        raise PrReviewError("'gh api pulls/comments' returned an unexpected comment")
    if body is not None and not isinstance(body, str):
        raise PrReviewError("'gh api pulls/comments' returned an unexpected comment")
    pull_url = data.get("pull_request_url")
    match = _PULL_API_URL_RE.fullmatch(pull_url) if isinstance(pull_url, str) else None
    return CommentSnapshot(
        id=cid,
        author=login,
        body=body or "",
        url=url,
        parent=int(match.group(2)) if match else None,
        repo=match.group(1) if match else None,
    )


def edit_review_comment(repo_root: Path, repo: str, comment_id: int, body: str) -> str:
    """Replace the body of review comment `comment_id`; return its URL."""
    cmd = [
        "gh",
        "api",
        "--method",
        "PATCH",
        f"repos/{repo}/pulls/comments/{comment_id}",
        "--input",
        "-",
    ]
    data = _run_gh_api(repo_root, cmd, json.dumps({"body": body}), "gh api pulls/comments edit")
    return str(data.get("html_url", ""))


def add_issue_comment(repo_root: Path, number: int, body: str, *, repo: str | None = None) -> str:
    """Post a top-level (issue-style) comment on PR #`number`."""
    payload = json.dumps({"body": body})
    cmd = [
        "gh",
        "api",
        "--method",
        "POST",
        f"repos/{repo or '{owner}/{repo}'}/issues/{number}/comments",
        "--input",
        "-",
    ]
    return str(_run_gh_api(repo_root, cmd, payload, "gh api issues/comments").get("html_url", ""))


def pr_body(repo_root: Path, number: int, *, repo: str | None = None) -> str:
    """Return PR #`number`'s current description (`gh pr view --json body`)."""
    cmd = ["gh", "pr", "view", str(number), "--json", "body"]
    if repo is not None:
        cmd += ["--repo", repo]
    data = _run_gh_api(repo_root, cmd, None, "gh pr view")
    return str(data.get("body") or "")


def gh_login(repo_root: Path) -> str | None:
    """Return the authenticated `gh` login, or None on any failure.

    A courtesy for the plan's "will be published to GitHub as <login>" line —
    never a gate. Every failure (gh missing, not authenticated, network) is
    swallowed so it can never block a publish.
    """
    try:
        proc = subprocess.run(
            ["gh", "api", "user", "--jq", ".login"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def _run_gh_mutation(repo_root: Path, cmd: list[str], label: str) -> None:
    """Run a mutating `gh pr ...` command, mapping failures to PrEditError."""
    try:
        proc = subprocess.run(cmd, cwd=repo_root, capture_output=True, text=True, check=False)
    except FileNotFoundError as e:
        raise PrEditError(
            "updating a PR requires the 'gh' CLI. Install: https://cli.github.com/"
        ) from e
    if proc.returncode != 0:
        stderr = proc.stderr.lower()
        if "not logged" in stderr or "authentication" in stderr or "gh auth login" in stderr:
            raise PrEditError("'gh' is not authenticated. Run: gh auth login")
        raise PrEditError(f"'{label}' failed: {proc.stderr.strip()}")


def _validate_github_origin(
    repo_root: Path, remote: str, *, label: str = "--pr", timeout: float | None = None
) -> None:
    """Fail fast unless `remote` exists in `repo_root` and points at GitHub."""
    try:
        proc = subprocess.run(
            ["git", "remote", "get-url", remote],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except (FileNotFoundError, OSError) as e:
        raise PrResolveError(f"{label} requires git to be installed and on PATH") from e
    if proc.returncode != 0:
        raise PrResolveError(f"{label} requires a GitHub '{remote}' remote in {repo_root}")
    if "github.com" not in proc.stdout:
        raise PrResolveError(
            f"{label} requires a GitHub '{remote}' remote in {repo_root} "
            f"(found: {proc.stdout.strip()})"
        )


def assert_github_remote(repo_root: Path, remote: str, *, label: str = "--pr") -> None:
    """Fail unless `remote` exists in `repo_root` and points at GitHub.

    The public form of `_validate_github_origin`, for callers that must check
    before they publish. `create_pr` validates too, but only once the branch is
    already on the remote — too late for a submodule whose upstream turns out
    not to be a GitHub one.
    """
    _validate_github_origin(repo_root, remote, label=label)


def _raise_from_gh_failure(number: int, stderr: str) -> Never:
    msg = stderr.lower()
    if "no pull requests found" in msg or "could not resolve" in msg or "not found" in msg:
        raise PrResolveError(f"PR #{number} not found")
    if "not logged" in msg or "authentication" in msg or "gh auth login" in msg:
        raise PrResolveError("'gh' is not authenticated. Run: gh auth login")
    raise PrResolveError(f"'gh pr view' failed: {stderr.strip()}")


def view_existing_pr(repo_root: Path, head: str, *, repo: str | None = None) -> PrCreated:
    """Resolve the PR that already exists for `head` (already-exists / update path)."""
    cmd = ["gh", "pr", "view", head, "--json", "number,url"]
    if repo is not None:
        cmd += ["--repo", repo]
    try:
        proc = subprocess.run(
            cmd,
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as e:
        raise PrCreateError(
            "jailbee pr requires the 'gh' CLI. Install: https://cli.github.com/"
        ) from e
    if proc.returncode != 0:
        raise PrCreateError(f"'gh pr view {head}' failed: {proc.stderr.strip()}")
    data = json.loads(proc.stdout)
    return PrCreated(number=int(data["number"]), url=str(data["url"]), already_existed=True)


def _number_from_url(url: str) -> int:
    """Parse the trailing PR number out of a github.com/.../pull/<N> URL."""
    try:
        return int(url.rstrip("/").rsplit("/", 1)[-1])
    except ValueError as e:
        raise PrCreateError(f"could not parse PR number from gh output: {url!r}") from e


def pr_repo_slug(repo_root: Path, remote: str) -> str | None:
    """The GitHub ``owner/name`` a PR number of this checkout belongs to, or None.

    Mirrors how `gh` picks the repository for `gh pr view N` (which `jailbee new
    --pr` and `open_pr_in_browser` use), without a network call: the remote
    marked by `gh repo set-default` (``remote.<r>.gh-resolved``), else a remote
    named ``upstream``, else `remote`. A candidate that is not on GitHub is skipped.
    """
    from jailbee import git
    from jailbee.github_repo import github_slug, is_github_slug

    candidates: list[str] = []
    try:
        proc = subprocess.run(
            ["git", "config", "--get-regexp", r"^remote\..*\.gh-resolved$"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        proc = None
    if proc is not None and proc.returncode == 0:
        for line in proc.stdout.splitlines():
            key, _, value = line.partition(" ")
            value = value.strip()
            if is_github_slug(value):
                return value
            if value == "base":
                candidates.append(key.removeprefix("remote.").removesuffix(".gh-resolved"))
    candidates += ["upstream", remote]
    for name in dict.fromkeys(candidates):
        slug = github_slug(git.get_remote_url(repo_root, name) or "")
        if slug is not None:
            return slug
    return None
