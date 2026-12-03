"""Read commit details inside a container as its unprivileged user."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import DiffLexer

from jailbee.incus import IncusError
from jailbee.web.file_links import valid_path, valid_revision

if TYPE_CHECKING:
    from jailbee.incus import Incus

_SCRIPT = r"""
import json, os, subprocess, sys
repo, rev = sys.argv[1:]
env = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "LC_ALL": "C.UTF-8",
       "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
       "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "GIT_LITERAL_PATHSPECS": "1",
       "GIT_CONFIG_COUNT": "3", "GIT_CONFIG_KEY_0": "core.fsmonitor", "GIT_CONFIG_VALUE_0": "false",
       "GIT_CONFIG_KEY_1": "diff.external", "GIT_CONFIG_VALUE_1": "",
       "GIT_CONFIG_KEY_2": "core.pager", "GIT_CONFIG_VALUE_2": "cat"}
def git(*args):
    cmd = ["git", "-C", repo, "-c", "core.pager=cat", "-c", "diff.external=", *args]
    return subprocess.check_output(cmd, env=env, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    def resolve(value):
        return git("rev-parse", "--verify", "--end-of-options", value + "^{commit}").strip().decode("ascii")
    endpoints = rev.split("..")
    sha = resolve(endpoints[-1])
    if len(endpoints) == 2:
        start = resolve(endpoints[0])
        commits = []
        for entry in git("rev-list", start + ".." + sha).decode("ascii").splitlines():
            record = git("show", "-s", "--format=%H%x00%s%x00%an%x00%aI", entry).decode("utf-8", "replace").rstrip("\n").split("\0")
            commits.append(dict(zip(("sha", "subject", "author", "time"), record)))
    else:
        parents = git("rev-list", "--parents", "-n", "1", sha).decode("ascii").split()
        start = parents[1] if len(parents) > 1 else git("hash-object", "-t", "tree", "--stdin").strip().decode("ascii")
        commits = []
    meta = git("show", "-s", "--format=%H%x00%s%x00%B%x00%an%x00%aI", sha)
    meta = meta.decode("utf-8", "replace").rstrip("\n").split("\0")
    raw = git("diff", "--no-ext-diff", "--no-textconv", "-M", "--name-status", "-z", start, sha)
    raw = raw.split(b"\0")
    files = []
    i = 0
    while i < len(raw) and raw[i]:
        status = raw[i].decode("ascii")[0]; i += 1
        old = raw[i]; i += 1
        path = raw[i] if status in "RC" else old
        if status in "RC": i += 1
        args = [os.fsdecode(old)] if old == path else [os.fsdecode(old), os.fsdecode(path)]
        num = git("diff", "--no-ext-diff", "--no-textconv", "--numstat", "-z", "-M", start, sha, "--", *args)
        num = num.split(b"\t", 2)
        added, removed = (num[0], num[1]) if len(num) >= 2 else (b"0", b"0")
        binary = added == b"-"
        patch = git("diff", "--no-ext-diff", "--no-textconv", "-M",
                    start, sha, "--", *args)
        files.append({"path": os.fsdecode(path), "status": status,
                      "added": None if binary else int(added),
                      "removed": None if binary else int(removed), "binary": binary,
                      "diff": patch.decode("utf-8", "replace")})
    print(json.dumps({"sha": meta[0], "subject": meta[1], "message": meta[2],
                      "author": meta[3], "time": meta[4], "files": files,
                      "commits": commits, "range": rev if len(endpoints) == 2 else None}))
except (subprocess.CalledProcessError, ValueError, IndexError):
    print(json.dumps({"error": "not_found"}))
"""


class CommitError(Exception):
    def __init__(self, code: str, status: int = 502) -> None:
        self.code = code
        self.status = status
        super().__init__(code)


def render_commit(
    incus: Incus, container: str, repo: str, rev: str, *, uid: int, gid: int
) -> dict[str, Any]:
    if not valid_revision(rev):
        raise CommitError("invalid_revision", 422)
    if uid <= 0 or gid < 0 or not valid_path(repo) or not repo.startswith("/"):
        raise CommitError("configuration_error")
    try:
        data = incus.exec_capped_bytes(
            container,
            ["python3", "-I", "-c", _SCRIPT, repo, rev],
            uid=uid,
            gid=gid,
            init_groups=True,
            max_bytes=8 * 1024 * 1024,
            timeout=15,
        )
        result: dict[str, Any] = json.loads(data)
    except (IncusError, ValueError) as exc:
        raise CommitError("read_error") from exc
    if result.get("error"):
        raise CommitError("not_found", 404)
    result["repo"] = repo
    for item in result["files"]:
        item["diff_html"] = highlight(item.pop("diff"), DiffLexer(), HtmlFormatter())
    return result
