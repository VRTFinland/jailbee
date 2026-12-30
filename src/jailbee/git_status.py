"""Probe git state inside jailbee containers via `incus exec`.

The probe makes one ``incus exec`` round-trip per container, runs a
small shell snippet that emits thirteen NUL-separated fields, and the
host parses them into a ``GitStatus``. Designed to be safe for
parallel use from a thread pool.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TypedDict

from jailbee.host_target import SyncTarget, TargetSnapshot, host_sync_target
from jailbee.incus import Incus, IncusError
from jailbee.submodules import HOST_SOURCE

log = logging.getLogger(__name__)

_SHORTSTAT_RE = re.compile(r"(?P<ins>\d+)\s+insertion|(?P<del>\d+)\s+deletion")

# Values the probe may report for an in-progress operation. "" means
# "checked, and nothing is in progress" — distinct from "?" (not checked).
_IN_PROGRESS_VALUES = frozenset({"", "merge", "rebase", "cherry-pick", "revert"})


@dataclass(frozen=True, init=False)
class SubmoduleChange:
    """A single submodule's change vs the container's base branch.

    ``status`` is the gitlink pointer state vs base: ``"new"`` |
    ``"removed"`` | ``"modified"``. ``ahead_*`` describe committed
    changes inside the submodule; ``wt_*`` the uncommitted working tree.
    """

    path: str
    target_ins: int | None
    target_del: int | None
    ahead_commits: int | None
    wt_ins: int | None
    wt_del: int | None
    status: str
    behind_commits: int | None = 0

    def __init__(
        self,
        path: str,
        target_ins: int | None = 0,
        target_del: int | None = 0,
        ahead_commits: int | None = 0,
        wt_ins: int | None = 0,
        wt_del: int | None = 0,
        status: str = "modified",
        behind_commits: int | None = 0,
        *,
        ahead_ins: int | None = None,
        ahead_del: int | None = None,
    ) -> None:
        """Build a change, accepting old line-field names during migration."""
        object.__setattr__(self, "path", path)
        object.__setattr__(self, "target_ins", target_ins if ahead_ins is None else ahead_ins)
        object.__setattr__(self, "target_del", target_del if ahead_del is None else ahead_del)
        object.__setattr__(self, "ahead_commits", ahead_commits)
        object.__setattr__(self, "behind_commits", behind_commits)
        object.__setattr__(self, "wt_ins", wt_ins)
        object.__setattr__(self, "wt_del", wt_del)
        object.__setattr__(self, "status", status)

    @property
    def ahead_ins(self) -> int | None:
        """Compatibility alias for consumers not yet migrated to target names."""
        return self.target_ins

    @property
    def ahead_del(self) -> int | None:
        """Compatibility alias for consumers not yet migrated to target names."""
        return self.target_del


@dataclass(frozen=True)
class OtherBranch:
    """A local branch other than the checked-out one, with its tip commit.

    ``remote_contained`` is True when a remote-tracking ref in the container
    contains the tip, False when none does, None when that could not be asked.
    """

    name: str
    sha: str
    remote_contained: bool | None = None


def parse_other_branches(raw: str) -> tuple[OtherBranch, ...] | None:
    """Parse probe field 16; None when the listing failed (``?``)."""
    if raw.strip() == "?":
        return None
    out: list[OtherBranch] = []
    for line in raw.splitlines():
        cols = line.split("\t")
        if len(cols) != 3 or not cols[0] or not cols[1]:
            continue
        rc = cols[2].strip()
        contained = True if rc == "1" else False if rc == "0" else None
        out.append(OtherBranch(cols[0], cols[1], contained))
    return tuple(out)


@dataclass(frozen=True)
class GitStatus:
    """Per-container git status, formatted for table display.

    Each field is already rendered as the string the table will show.
    """

    wt: str  # "+12 -3" | "clean" | "—" | "?"
    ahead_diff: str  # "+245 -18" | "clean" | "—" | "?"
    ahead_count: str  # "3" | "0" | "—" | "?"
    conflict: str  # "ok" | "conflict" | "—" | "?"
    submodules: tuple[SubmoduleChange, ...] = ()
    # The container's own HEAD, and whether any remote-tracking ref contains
    # it. Not columns — they feed the destroy guard and the `git_status`
    # JSON payload. `remote_contained is None` means the question could not
    # be answered, never "no".
    head_sha: str = ""
    remote_contained: bool | None = None
    # Diff vs the *host's current branch*, as opposed to `ahead_*`, which is
    # vs the container's pinned base. "?" when neither side holds the other's
    # tip — see the module docstring.
    local_diff: str = "?"  # "+12 -3" | "clean" | "?"
    local_count: str = "?"  # "3" | "0" | "?"
    # The container's ACTUAL state, as opposed to `conflict`, which is a
    # prediction about a merge nobody ran. "?" means the probe could not say.
    in_progress: str = "?"  # "" | merge | rebase | cherry-pick | revert | "?"
    unmerged: int | None = None  # paths with unresolved conflicts; None = unknown
    # PR proposals waiting in the host outbox store. Never set by the probe:
    # `lifecycle.stamp_pr_outbox` fills it from the store. None means unknown.
    pending_pr_actions: int | None = None
    # Issue proposals waiting in the host outbox store. Never set by the
    # probe: `lifecycle.stamp_issue_outbox` fills it from the store.
    pending_issue_actions: int | None = None
    # Actionable unread (messages + failed/refused statuses), read from the
    # host broker store independently of the git probe.
    unread_inbox: int | None = None
    target_diff: str = "?"
    behind_count: str = "?"
    base_sha: str | None = None
    base_source: str = "unavailable"
    tracking_relation: str = "unavailable"
    upstream_ref: str = ""
    # What DIFF/↑/↓/MERGE above compare against (the sync target). None only
    # for a status built without a target. ``base_*``/``tracking_relation``/
    # ``upstream_ref`` keep describing the host branch whatever the target.
    sync_target: SyncTarget | None = None
    # ↑/↓ against the host branch. Equal to ``ahead_count``/``behind_count``
    # when the sync target is the host branch.
    host_ahead_count: str = "?"
    host_behind_count: str = "?"
    host_branch: str = ""  # the host branch's name; "" without a target

    # Other local branches whose tip is on neither the host nor a remote-tracking
    # ref (`lifecycle` filters the probe's raw list). None = not measured.
    other_branches: tuple[OtherBranch, ...] | None = None

    @property
    def ahead_of_host(self) -> str:
        """↑ against the host branch, whatever the sync target.

        What the host-side verbs (``git pull``, ``git diff``, the destroy
        guard) care about: their counterpart is the host branch, not the PR
        head DIFF/↑/↓ compare with.
        """
        if self.sync_target is not None and self.sync_target.kind != "host":
            return self.host_ahead_count
        return self.ahead_count


# Probe value -> the word shown to the user for an operation in progress.
_IN_PROGRESS_LABELS = {
    "merge": "merging",
    "rebase": "rebasing",
    "cherry-pick": "cherry-picking",
    "revert": "reverting",
}


def merge_label(status: GitStatus | None) -> tuple[str, str]:
    """Return ``(text, kind)`` for the MERGE cell — the one definition.

    ``kind`` is ``"none"`` | ``"ok"`` | ``"predicted"`` | ``"active"`` |
    ``"unknown"``; each UI maps it to its own colour vocabulary.

    Priority matters. ``conflict`` is a *prediction* (would merging this branch
    into its base conflict?), while ``unmerged``/``in_progress`` describe what
    the container is doing **right now**. A container left mid-merge by
    ``jailbee git push --current`` has an open conflict while the prediction
    against base is still clean, so the live state must win — that is the whole
    point of this function. The exclamation mark is what separates "go finish
    this merge" from "this merge would conflict if you ran it".
    """
    if status is None:
        return "—", "none"
    if status.unmerged:
        return "conflict!", "active"
    label = _IN_PROGRESS_LABELS.get(status.in_progress)
    if label is not None:
        return label, "active"
    if status.conflict == "conflict":
        return "conflict", "predicted"
    if status.conflict == "ok":
        return "ok", "ok"
    return "?", "unknown"


def _shortstat_values(raw: str) -> tuple[int | None, int | None]:
    """Parse a single ``git diff --shortstat`` line into ``(ins, del)``.

    Empty input is a known-clean diff; unrecognised output remains unknown.
    """
    if not raw.strip():
        return 0, 0
    if "file changed" not in raw and "files changed" not in raw:
        return None, None
    ins = 0
    dels = 0
    for m in _SHORTSTAT_RE.finditer(raw):
        if m.group("ins"):
            ins = int(m.group("ins"))
        elif m.group("del"):
            dels = int(m.group("del"))
    return ins, dels


def _shortstat_ints(raw: str) -> tuple[int, int]:
    """Compatibility parser for callers that intentionally coerce unknown to zero."""
    ins, dels = _shortstat_values(raw)
    return ins or 0, dels or 0


def parse_shortstat(raw: str) -> str:
    """Sum one or more ``git diff --shortstat`` lines into ``"+ins -del"``.

    Empty or whitespace-only input → ``"clean"``. Any line that
    contains no recognisable insertion/deletion phrase counts as
    malformed and the whole field becomes ``"?"``.
    """
    if not raw.strip():
        return "clean"
    total_ins = 0
    total_del = 0
    saw_any = False
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        if "file changed" not in line and "files changed" not in line:
            return "?"
        saw_any = True
        line_ins = 0
        line_del = 0
        for m in _SHORTSTAT_RE.finditer(line):
            if m.group("ins"):
                line_ins = int(m.group("ins"))
            elif m.group("del"):
                line_del = int(m.group("del"))
        total_ins += line_ins
        total_del += line_del
    if not saw_any:
        return "?"
    return f"+{total_ins} -{total_del}"


class _SubAcc(TypedDict):
    target_ins: int | None
    target_del: int | None
    ahead_commits: int | None
    behind_commits: int | None
    wt_ins: int | None
    wt_del: int | None
    status: str


def _parse_submodules(committed_raw: str, wt_raw: str) -> tuple[SubmoduleChange, ...]:
    """Merge committed + working-tree per-submodule lines by path.

    ``committed_raw`` lines: ``path \\t status \\t commits \\t shortstat``.
    ``wt_raw`` lines: ``path \\t shortstat``.

    Submodules with no committed change, no working-tree change, and a
    plain ``modified`` status are dropped so a clean submodule never
    shows. Result is sorted by path.
    """
    acc: dict[str, _SubAcc] = {}

    def _blank() -> _SubAcc:
        return _SubAcc(
            target_ins=0,
            target_del=0,
            ahead_commits=0,
            behind_commits=0,
            wt_ins=0,
            wt_del=0,
            status="modified",
        )

    for line in committed_raw.splitlines():
        if not line.strip():
            continue
        cols = line.split("\t")
        if len(cols) < 3:
            continue
        path, status = cols[0], cols[1]
        if not path.strip():
            continue
        if len(cols) >= 5:
            ahead_s, behind_s, shortstat = cols[2], cols[3], cols[4]
        else:
            ahead_s, behind_s = cols[2], "0"
            shortstat = cols[3] if len(cols) > 3 else ""
        ins, dels = _shortstat_values(shortstat)
        entry = acc.setdefault(path, _blank())
        entry["target_ins"] = ins
        entry["target_del"] = dels
        entry["ahead_commits"] = int(ahead_s) if ahead_s.strip().isdigit() else None
        entry["behind_commits"] = int(behind_s) if behind_s.strip().isdigit() else None
        entry["status"] = status or "modified"

    # Nested-submodule WT entries (from the probe's `sub_worktrees`,
    # keyed by the path from the top, e.g. "sub/nested") key independently of committed
    # entries (from the superproject's top-level `git diff --raw`, keyed by
    # the top-level gitlink path, e.g. "sub").  A dirty nested submodule will
    # therefore appear as its own row whose path does not match any committed
    # row — this is intentional and matches the "nested submodules as today"
    # feature scope (each submodule is tracked separately).
    for line in wt_raw.splitlines():
        if not line.strip():
            continue
        cols = line.split("\t", 1)
        path = cols[0]
        if not path.strip():
            continue
        shortstat = cols[1] if len(cols) > 1 else ""
        ins, dels = _shortstat_values(shortstat)
        entry = acc.setdefault(path, _blank())
        entry["wt_ins"] = ins
        entry["wt_del"] = dels

    out: list[SubmoduleChange] = []
    for path in sorted(acc):
        e = acc[path]
        changed = (
            e["target_ins"] is None
            or e["target_del"] is None
            or e["ahead_commits"] is None
            or e["behind_commits"] is None
            or e["wt_ins"] is None
            or e["wt_del"] is None
            or e["target_ins"]
            or e["target_del"]
            or e["ahead_commits"]
            or e["behind_commits"]
            or e["wt_ins"]
            or e["wt_del"]
            or e["status"] in ("new", "removed")
        )
        if not changed:
            continue
        out.append(
            SubmoduleChange(
                path=path,
                target_ins=e["target_ins"],
                target_del=e["target_del"],
                ahead_commits=e["ahead_commits"],
                behind_commits=e["behind_commits"],
                wt_ins=e["wt_ins"],
                wt_del=e["wt_del"],
                status=e["status"],
            )
        )
    return tuple(out)


# `behind_count` when the target commit is absent from the container.
BEHIND_UNKNOWN = "•"
# The same state on the wire (ASCII, locale-proof) and in JSON output.
PROBE_MISSING = "missing"

_PROBE_SNIPPET = r"""
set +e
cd "$REPO_DIR" 2>/dev/null || { printf '?\0?\0?\0?\0'; exit 0; }
test -d .git || { printf '?\0?\0?\0?\0'; exit 0; }

# The target may move a submodule to a commit the container's clone lacks:
# the container cannot fetch it, but the host repo is bind-mounted read-only
# at HOST_SOURCE. Borrow that submodule's object store as a git alternate
# (read only, nothing is written) so the gitlink diff resolves instead of
# turning the whole DIFF field into "?".
sub_git() {
  sp=$1; shift
  hs="$HOST_SOURCE/$sp"
  gd=""
  if [ -d "$hs/.git" ]; then
    gd="$hs/.git"
  elif [ -f "$hs/.git" ]; then
    gd=$(sed -n 's/^gitdir: //p' "$hs/.git" 2>/dev/null)
    case "$gd" in /*) ;; ?*) gd="$hs/$gd" ;; esac
  fi
  if [ -n "$HOST_SOURCE" ] && [ -n "$gd" ] && [ -d "$gd/objects" ]; then
    GIT_ALTERNATE_OBJECT_DIRECTORIES="$gd/objects" git -C "$sp" "$@"
  else
    git -C "$sp" "$@"
  fi
}

# One "path<TAB>shortstat" line per checked-out submodule at any depth, for the
# repository in the current directory; $1 is the prefix of its paths. "?" is a
# diff that failed, and with an empty path a listing that did (the
# host skips that line in field 6). `git submodule
# foreach` is no use here: it stops at the first gitlink .gitmodules does not
# name (a repository committed inside this one), and so would hide the rest.
sub_worktrees() (
  set -o pipefail
  if [ -e .gitmodules ]; then set -- "$1" -f .gitmodules
  elif git cat-file -e :.gitmodules 2>/dev/null; then set -- "$1" --blob :.gitmodules
  else exit 0; fi
  prefix=$1; shift
  # Each NUL-ended "key<LF>path" becomes a "key<TAB>path" line. 1 = no entry.
  modules=$(git config "$@" --null --get-regexp '^submodule\..*\.path$' 2>/dev/null \
    | tr '\0\n' '\n\t')
  case $? in 0) ;; 1) exit 0 ;; *) printf '\t?\n'; exit 0 ;; esac
  printf '%s\n' "$modules" | cut -f2- | sort -u | while IFS= read -r sp; do
    link=$(git ls-files --stage -- ":(literal)$sp" 2>/dev/null) \
      || { printf '\t?\n'; continue; }
    case "$link" in "160000 "*) ;; *) continue ;; esac
    [ -e "$sp/.git" ] || continue
    (
      cd -- "$sp" 2>/dev/null || { printf '%s\t?\n' "$prefix$sp"; exit 0; }
      ss=$(git diff-index --shortstat --ignore-submodules=dirty HEAD 2>/dev/null) || ss="?"
      printf '%s\t%s\n' "$prefix$sp" "$ss"
      sub_worktrees "$prefix$sp/"
    )
  done
)

BASE=""
if [ -n "$TARGET_SHA" ] \
   && git cat-file -e "${TARGET_SHA}^{commit}" >/dev/null 2>&1; then
  BASE="$TARGET_SHA"
fi

# Worktree diffs use `git diff-index`: porcelain `git diff` rewrites the index
# (taking .git/index.lock) on stat-dirty entries even with GIT_OPTIONAL_LOCKS=0.
# Against HEAD, so staged work is in the figure once. A failed command prints "?",
# which makes the whole field unknown: it never reads as clean. Each repository's
# line is its own; dirty submodule content is counted in the submodule only.
WT_SUPER=$(git diff-index --shortstat --ignore-submodules=dirty HEAD 2>/dev/null) || WT_SUPER="?"
SUB_WT_STRUCT=$(sub_worktrees "")
WT="${WT_SUPER}
$(printf '%s\n' "$SUB_WT_STRUCT" | cut -f2)"

if [ -n "$BASE" ]; then
  COMMITTED=$(git diff --shortstat --ignore-submodules=all "${BASE}" HEAD 2>/dev/null) \
    || COMMITTED="?"
  RAW_DIFF=$(git diff --raw --abbrev=40 "${BASE}" HEAD 2>/dev/null) || RAW_DIFF="?"
  if [ "$RAW_DIFF" = "?" ]; then
    SUB_COMMITTED="?"
  else
    SUB_COMMITTED=$(
    IFS_TAB="$(printf '\t')"
    printf '%s\n' "$RAW_DIFF" \
      | while IFS="$IFS_TAB" read -r meta sub_path; do
      [ -z "$sub_path" ] && continue
      # meta = ":<oldmode> <newmode> <oldsha> <newsha> <status>"
      # Renamed gitlinks (status R*) carry a second tab-separated path, so
      # sub_path holds "<old>\t<new>"; the diff below then no-ops (empty line,
      # skipped) — rename deltas are not counted (rare, accepted).
      set -- $meta
      om=${1#:}; nm=$2; os=$3; ns=$4
      [ "$om" = "160000" ] || [ "$nm" = "160000" ] || continue
      # An added/removed submodule has no endpoint to diff its content
      # against. Count the gitlink line itself, as `git diff --shortstat`
      # does: the field never reads "clean", and the superproject's own diff
      # is not hidden behind "?".
      case "$os" in *[!0]*) ;; *) printf ' 1 file changed, 1 insertion(+)\n'; continue ;; esac
      case "$ns" in *[!0]*) ;; *) printf ' 1 file changed, 1 deletion(-)\n'; continue ;; esac
      sub_git "$sub_path" diff --shortstat "$os" "$ns" 2>/dev/null || printf '?\n'
    done
    )
  fi
  # If COMMITTED="?" (superproject diff failed) the whole field degrades to
  # "?"; SUB_COMMITTED is then ignored by the host parser.
  COMMITTED="${COMMITTED}
${SUB_COMMITTED}"
  COUNTS=$(git rev-list --left-right --count "${BASE}...HEAD" 2>/dev/null) || COUNTS="?"
  if [ "$COUNTS" != "?" ]; then
    set -- $COUNTS
    BEHIND_COUNT=$1
    COUNT=$2
  else
    BEHIND_COUNT="?"
    COUNT="?"
  fi
  # exit 0 = clean merge; exit 1 = conflicts detected (best-effort).
  # exit >1 (unresolvable ref, usage error, old git) falls through to "?".
  git merge-tree --write-tree "${BASE}" HEAD >/dev/null 2>&1
  MT=$?
  if [ "$MT" -eq 0 ]; then
    CONFLICT="ok"
  elif [ "$MT" -eq 1 ]; then
    CONFLICT="conflict"
  else
    CONFLICT="?"
  fi
else
  COMMITTED="?"
  COUNT="?"
  BEHIND_COUNT="?"
  CONFLICT="?"
  # A target the host knows but this container's object store lacks proves the
  # container is behind it: "missing" = pull needed, count unknown. Nothing is written.
  [ -n "$TARGET_SHA" ] && BEHIND_COUNT="@MISSING@"
fi

# A parent target counts ↑ from the newest commit the parent certainly has
# (AHEAD_BASE_SHA), not from the parent's HEAD: the parent moves on without
# the child, and those commits are ↓, not ↑. When the parent's HEAD is in this
# container (BASE set) its commits are excluded too, so work that reached the
# parent by another route drops out. An AHEAD_BASE_SHA this repository lacks
# makes rev-list fail, which leaves "?".
if [ -n "$AHEAD_BASE" ]; then
  COUNT="?"
  if [ -n "$AHEAD_BASE_SHA" ]; then
    if [ -n "$BASE" ]; then
      COUNT=$(git rev-list --count HEAD "^${AHEAD_BASE_SHA}" "^${BASE}" 2>/dev/null) \
        || COUNT="?"
    else
      COUNT=$(git rev-list --count "${AHEAD_BASE_SHA}..HEAD" 2>/dev/null) || COUNT="?"
    fi
  fi
fi

# --- fields 14-15: ↑/↓ against the host branch when the target is another ref ---
HOST_AHEAD="?"
HOST_BEHIND="?"
if [ -n "$HOST_TARGET_SHA" ] \
   && git cat-file -e "${HOST_TARGET_SHA}^{commit}" >/dev/null 2>&1; then
  HOST_COUNTS=$(git rev-list --left-right --count "${HOST_TARGET_SHA}...HEAD" 2>/dev/null) \
    || HOST_COUNTS="?"
  if [ "$HOST_COUNTS" != "?" ]; then
    set -- $HOST_COUNTS
    HOST_BEHIND=$1
    HOST_AHEAD=$2
  fi
elif [ -n "$HOST_TARGET_SHA" ]; then
  HOST_BEHIND="@MISSING@"
fi

# --- per-submodule breakdown (field 5; field 6 is SUB_WT_STRUCT above) ---
SUB_COMMITTED_STRUCT=""
if [ -n "$BASE" ]; then
  SUB_COMMITTED_STRUCT=$(
    IFS_TAB="$(printf '\t')"
    printf '%s\n' "$RAW_DIFF" \
      | while IFS="$IFS_TAB" read -r meta sub_path; do
      [ -z "$sub_path" ] && continue
      set -- $meta
      om=${1#:}; nm=$2; os=$3; ns=$4
      [ "$om" = "160000" ] || [ "$nm" = "160000" ] || continue
      os_zero=1; case "$os" in *[!0]*) os_zero=0 ;; esac
      ns_zero=1; case "$ns" in *[!0]*) ns_zero=0 ;; esac
      if [ "$os_zero" = "1" ] && [ "$ns_zero" = "0" ]; then
        status=new; ahead="?"; behind="?"; ss="?"
      elif [ "$ns_zero" = "1" ]; then
        status=removed; ahead="?"; behind="?"; ss="?"
      else
        status=modified
        counts=$(sub_git "$sub_path" rev-list --left-right --count "$os...$ns" 2>/dev/null) \
          || counts="?"
        if [ "$counts" = "?" ]; then ahead="?"; behind="?"
        else set -- $counts; behind=$1; ahead=$2; fi
        ss=$(sub_git "$sub_path" diff --shortstat "$os" "$ns" 2>/dev/null) || ss="?"
      fi
      printf '%s\t%s\t%s\t%s\t%s\n' "$sub_path" "$status" "$ahead" "$behind" "$ss"
    done
  )
fi

# --- fields 7-10: head sha, remote containment, LOCAL diff vs the host ---
HEAD_SHA=$(git rev-parse HEAD 2>/dev/null) || HEAD_SHA=""

# "were these commits ever pushed anywhere". Remote-tracking refs may be
# stale in strict mode; the question is whether the work escaped the
# container, not whether it is current. Empty = the command itself failed.
if REMOTE_REFS=$(git branch -r --contains HEAD 2>/dev/null); then
  if [ -n "$REMOTE_REFS" ]; then
    REMOTE_CONTAINED=1
  else
    REMOTE_CONTAINED=0
  fi
else
  REMOTE_CONTAINED=""
fi

# "?" until proven otherwise, so an EMPTY field unambiguously means
# "computed, and clean". The host only tries its own side when it sees "?".
LOCAL_DIFF="?"
LOCAL_COUNT="?"
if [ -n "$HOST_HEAD" ] \
   && git cat-file -e "${HOST_HEAD}^{commit}" >/dev/null 2>&1; then
  LOCAL_DIFF=$(git diff --shortstat --ignore-submodules=dirty \
    "${HOST_HEAD}...HEAD" 2>/dev/null) || LOCAL_DIFF="?"
  LOCAL_COUNT=$(git rev-list --count "${HOST_HEAD}..HEAD" 2>/dev/null) || LOCAL_COUNT="?"
fi

# --- fields 11-12: the container's ACTUAL in-progress state ---
# `.git` may be a FILE (linked worktree, submodule), so resolve the real dir.
GIT_DIR=$(git rev-parse --git-dir 2>/dev/null) || GIT_DIR=""
IN_PROGRESS=""
[ -n "$GIT_DIR" ] || IN_PROGRESS="?"
if [ -n "$GIT_DIR" ]; then
  # Rebase is tested first: a conflicted `git rebase --merge` also writes
  # the ref checked next, and "rebasing" is the more specific, more useful
  # answer.
  if [ -d "$GIT_DIR/rebase-merge" ] || [ -d "$GIT_DIR/rebase-apply" ]; then
    IN_PROGRESS="rebase"
  elif git rev-parse --verify --quiet MERGE_HEAD >/dev/null 2>&1; then
    IN_PROGRESS="merge"
  elif git rev-parse --verify --quiet CHERRY_PICK_HEAD >/dev/null 2>&1; then
    IN_PROGRESS="cherry-pick"
  elif git rev-parse --verify --quiet REVERT_HEAD >/dev/null 2>&1; then
    IN_PROGRESS="revert"
  fi
fi
# `git ls-files --unmerged` prints one line per stage: "<mode> <object>
# <stage>\t<path>". `cut -f2` splits on that tab, so a path containing a
# space is not truncated (unlike splitting on all whitespace).
# Listed before counting: a pipeline would hide a failed listing behind `wc`'s 0.
if UNMERGED=$(git ls-files --unmerged 2>/dev/null); then
  UNMERGED=$(printf '%s' "$UNMERGED" | cut -f2 | sort -u | grep -c .)
else
  UNMERGED="?"
fi
case "$UNMERGED" in '' | *[!0-9]*) UNMERGED="?" ;; esac

# --- field 16: other local branches, one "name<TAB>sha<TAB>remote" line each ---
# Every refs/heads tip except any tip equal to HEAD (HEAD is judged above, which
# also covers the checked-out branch). remote: 1 = a remote-tracking ref
# contains the tip, 0 = none does, ? = the question failed. "?" alone = the
# listing itself failed. Containment is ONE `rev-list <tips> --not --remotes`
# whatever the branch count: it prints the commits no remote reaches, so a tip
# is unpushed exactly when it appears in that output.
OTHER_BRANCHES=$(
  if ! REFS=$(git for-each-ref --format='%(refname:short)%09%(objectname)' \
      refs/heads 2>/dev/null); then
    printf '?'
  else
    TAB="$(printf '\t')"
    TIPS=$(printf '%s\n' "$REFS" | while IFS="$TAB" read -r bname bsha; do
      [ -z "$bsha" ] && continue
      [ "$bsha" = "$HEAD_SHA" ] && continue
      printf '%s\n' "$bsha"
    done | sort -u)
    if [ -n "$TIPS" ]; then
      # Tips go in on stdin (no ARG_MAX limit); awk keeps only the tips from the
      # unpushed-commit stream, so a long history never lands in a variable. A
      # failed rev-list prints FAIL, which awk passes through.
      UNPUSHED=$({ printf '%s\n' "$TIPS" | git rev-list --stdin --not --remotes 2>/dev/null \
        || echo FAIL; } | awk -v t="$TIPS" \
        'BEGIN { n = split(t, a, "\n"); for (i = 1; i <= n; i++) w[a[i]] = 1
                 w["FAIL"] = 1 } $0 in w')
      case "$UNPUSHED" in *FAIL*) RC_OK=0 ;; *) RC_OK=1 ;; esac
      printf '%s\n' "$REFS" | while IFS="$TAB" read -r bname bsha; do
        [ -z "$bsha" ] && continue
        [ "$bsha" = "$HEAD_SHA" ] && continue
        if [ "$RC_OK" = 0 ]; then
          rc="?"
        elif printf '%s\n' "$UNPUSHED" | grep -Fxq "$bsha"; then
          rc=0
        else
          rc=1
        fi
        printf '%s\t%s\t%s\n' "$bname" "$bsha" "$rc"
      done
    fi
  fi
)

printf '%s\0%s\0%s\0%s\0%s\0%s\0%s\0%s\0%s\0%s\0%s\0%s\0%s\0%s\0%s\0%s\0' \
  "$WT" "$COMMITTED" "$COUNT" "$CONFLICT" "$SUB_COMMITTED_STRUCT" "$SUB_WT_STRUCT" \
  "$HEAD_SHA" "$REMOTE_CONTAINED" "$LOCAL_DIFF" "$LOCAL_COUNT" \
  "$IN_PROGRESS" "$UNMERGED" "$BEHIND_COUNT" "$HOST_AHEAD" "$HOST_BEHIND" \
  "$OTHER_BRANCHES"
""".replace("@MISSING@", PROBE_MISSING)


def probe_container_git(
    incus: Incus,
    full_name: str,
    repo_dir: str,
    base_branch: str | None,
    default_branch: str,
    *,
    uid: int | None = None,
    timeout_s: int = 3,
    host_head: str | None = None,
    target: TargetSnapshot | None = None,
    sync: SyncTarget | None = None,
) -> GitStatus:
    """Run the probe snippet inside `full_name`, return parsed `GitStatus`.

    Committed comparisons use the supplied host target SHA only. If absent or
    unreadable, all comparison-dependent fields remain unknown. `uid` is
    forwarded to `incus exec --user` so `git` runs as the
    container's dev user (avoids the `dubious ownership` refusal on a
    dev-owned repo).

    ``host_head`` is the host repo's current HEAD sha. When the container
    already holds that commit object, the probe also reports LOCAL ±/↑ —
    the diff against the branch the host has checked out *now*, as opposed
    to AHEAD's pinned base. It costs no extra round-trip. When the object
    is absent the LOCAL fields come back ``"?"`` and the host tries the
    mirror direction itself (see ``lifecycle._resolve_local_on_host``).

    ``sync`` is the container's sync target (see `host_target.SyncTarget`);
    DIFF/↑/↓/MERGE compare against it. Without one, or when it is the host
    branch, they compare against ``target`` as before. A non-host sync target
    also has the probe count ↑/↓ against ``target`` for the host-branch row.

    Any exec failure (non-zero exit, missing binary, timeout) or partial
    output leaves probe-dependent fields unknown but preserves the host snapshot.
    """
    if sync is None and target is not None:
        sync = host_sync_target(target)
    compare_sha = sync.sha if sync is not None else None
    separate_host = sync is not None and sync.kind != "host"
    parent_target = sync is not None and sync.kind == "parent"
    unknown = GitStatus(
        wt="?",
        ahead_diff="?",
        ahead_count="?",
        conflict="?",
        base_sha=target.sha if target is not None else None,
        base_source=target.source if target is not None else "unavailable",
        tracking_relation=target.tracking_relation if target is not None else "unavailable",
        upstream_ref=target.upstream_ref if target is not None else "",
        host_branch=target.branch if target is not None else "",
        sync_target=sync,
    )
    try:
        raw = incus.exec(
            full_name,
            ["bash", "-c", _PROBE_SNIPPET],
            env={
                "REPO_DIR": repo_dir,
                "BASE_BRANCH": base_branch or "",
                "DEFAULT_BRANCH": default_branch,
                "HOST_HEAD": host_head or "",
                "TARGET_SHA": compare_sha or "",
                "AHEAD_BASE": "1" if parent_target else "",
                "AHEAD_BASE_SHA": (sync.ahead_sha or "") if parent_target and sync else "",
                "HOST_TARGET_SHA": (
                    (target.sha or "") if separate_host and target is not None else ""
                ),
                "HOST_SOURCE": HOST_SOURCE,
                # The probe only reads, but `git status`/`git diff --cached`
                # refresh the index and write it back — which takes
                # `.git/index.lock`. (Worktree `git diff` ignores this
                # variable, so the snippet uses `git diff-index` there.) A listing
                # (`jailbee ls`, the push picker, the dashboard's periodic
                # refresh) would then race any write in the same container and
                # make `git merge` die with "Unable to create
                # '.git/index.lock': File exists". This tells git to skip the
                # optional lock; the only cost is that the refreshed stat
                # cache is not persisted.
                "GIT_OPTIONAL_LOCKS": "0",
            },
            uid=uid,
            timeout=timeout_s,
        )
    except IncusError as exc:
        log.warning("git probe of %s failed: %s", full_name, exc)
        return unknown

    parts = raw.split("\x00")
    if len(parts) < 4:
        log.warning("git probe of %s returned short output (%d bytes)", full_name, len(raw))
        return unknown
    if parts[:4] == ["?", "?", "?", "?"]:
        log.warning("git probe of %s: no readable repository at %s", full_name, repo_dir)
    wt_raw, ahead_raw, count_raw, conflict_raw = parts[0], parts[1], parts[2], parts[3]

    wt = parse_shortstat(wt_raw)
    ahead_diff = parse_shortstat(ahead_raw) if ahead_raw.strip() != "?" else "?"
    count_str = count_raw.strip()
    if not count_str or count_str == "?":
        ahead_count = "?"
    elif count_str.isdigit():
        ahead_count = count_str
    else:
        ahead_count = "?"

    conflict_str = conflict_raw.strip()
    if conflict_str in ("ok", "conflict"):
        conflict = conflict_str
    else:
        conflict = "?"

    if len(parts) >= 6:
        submodules = _parse_submodules(parts[4], parts[5])
    else:
        submodules = ()

    if len(parts) >= 10:
        head_sha = parts[6].strip()
        remote_raw = parts[7].strip()
        if remote_raw == "1":
            remote_contained: bool | None = True
        elif remote_raw == "0":
            remote_contained = False
        else:
            remote_contained = None
        local_raw = parts[8]
        local_diff = "?" if local_raw.strip() == "?" else parse_shortstat(local_raw)
        local_count_str = parts[9].strip()
        local_count = local_count_str if local_count_str.isdigit() else "?"
    else:
        head_sha = ""
        remote_contained = None
        local_diff = "?"
        local_count = "?"

    if len(parts) >= 12:
        raw_progress = parts[10].strip()
        in_progress = raw_progress if raw_progress in _IN_PROGRESS_VALUES else "?"
        raw_unmerged = parts[11].strip()
        unmerged = int(raw_unmerged) if raw_unmerged.isdigit() else None
    else:
        in_progress = "?"
        unmerged = None

    raw_behind = parts[12].strip() if len(parts) >= 13 else "?"
    if raw_behind == PROBE_MISSING and sync is not None:  # ASCII on the wire; locale-proof
        behind_count = BEHIND_UNKNOWN
    else:
        behind_count = raw_behind if raw_behind.isdigit() and sync is not None else "?"
    target_diff = ahead_diff
    if separate_host:
        raw_host_ahead = parts[13].strip() if len(parts) >= 15 else "?"
        raw_host_behind = parts[14].strip() if len(parts) >= 15 else "?"
        host_ahead = raw_host_ahead if raw_host_ahead.isdigit() else "?"
        if raw_host_behind == PROBE_MISSING:
            host_behind = BEHIND_UNKNOWN
        else:
            host_behind = raw_host_behind if raw_host_behind.isdigit() else "?"
    else:
        host_ahead, host_behind = ahead_count, behind_count

    other_branches = parse_other_branches(parts[15]) if len(parts) >= 16 else None

    return GitStatus(
        wt=wt,
        ahead_diff=ahead_diff,
        ahead_count=ahead_count,
        conflict=conflict,
        submodules=submodules,
        other_branches=other_branches,
        head_sha=head_sha,
        remote_contained=remote_contained,
        local_diff=local_diff,
        local_count=local_count,
        in_progress=in_progress,
        unmerged=unmerged,
        target_diff=target_diff,
        behind_count=behind_count,
        base_sha=target.sha if target is not None else None,
        base_source=target.source if target is not None else "unavailable",
        tracking_relation=target.tracking_relation if target is not None else "unavailable",
        upstream_ref=target.upstream_ref if target is not None else "",
        host_branch=target.branch if target is not None else "",
        sync_target=sync,
        host_ahead_count=host_ahead,
        host_behind_count=host_behind,
    )


def probe_many_parallel(
    incus: Incus,
    targets: list[tuple[str, str, str | None]],
    default_branch: str,
    *,
    uid: int | None = None,
    max_workers: int = 8,
    timeout_s: int = 3,
    host_head: str | None = None,
    target_by_name: Mapping[str, TargetSnapshot] | None = None,
    host_head_by_name: Mapping[str, str | None] | None = None,
    sync_by_name: Mapping[str, SyncTarget] | None = None,
) -> dict[str, GitStatus]:
    """Run `probe_container_git` for each (full_name, repo_dir, base_branch) target.

    Returns a dict keyed by full_name. Failures and timeouts are captured
    as all-`?` results so a single broken container does not stall the
    listing. ``host_head`` is resolved once per listing (the host's current
    HEAD does not vary per container) and forwarded unchanged to every
    `probe_container_git` call.
    """
    if not targets:
        return {}

    def _probe(target: tuple[str, str, str | None]) -> tuple[str, GitStatus]:
        full_name, repo_dir, base_branch = target
        status = probe_container_git(
            incus,
            full_name,
            repo_dir,
            base_branch,
            default_branch,
            uid=uid,
            timeout_s=timeout_s,
            host_head=(
                host_head_by_name.get(full_name) if host_head_by_name is not None else host_head
            ),
            target=(target_by_name or {}).get(full_name),
            sync=(sync_by_name or {}).get(full_name),
        )
        return full_name, status

    worker_count = min(max_workers, len(targets))
    results: dict[str, GitStatus] = {}
    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        for full_name, status in pool.map(_probe, targets):
            results[full_name] = status
    return results
