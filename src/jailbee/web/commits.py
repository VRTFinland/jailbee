"""Bounded, unprivileged commit review against a container repository."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, cast

from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import DiffLexer

from jailbee.incus import IncusError
from jailbee.web.file_links import valid_path, valid_revision
from jailbee.web.files import preview_limit

if TYPE_CHECKING:
    from jailbee.config.models_remote import RemoteWebFilesConfig
    from jailbee.incus import Incus

_SCRIPT = r"""
import json, os, subprocess, sys
repo, rev, view, hard, selected = sys.argv[1:]
view, hard = int(view), int(hard)
env = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "LC_ALL": "C.UTF-8",
       "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
       "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "GIT_LITERAL_PATHSPECS": "1"}
class Limit(Exception): pass
metadata_bytes = 0
def git(*args, cap=1048576):
    cmd = ["git", "-C", repo, "-c", "core.fsmonitor=false", "-c", "core.pager=cat",
           "-c", "diff.external=", *args]
    with subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        data = proc.stdout.read(cap + 1)
        if len(data) > cap:
            proc.kill()
            proc.wait()
            raise Limit()
        if proc.wait():
            raise ValueError()
        return data

def metadata(sha):
    global metadata_bytes
    data = git("show", "--no-show-signature", "-s", "--format=%H%x00%s%x00%B%x00%an%x00%aI", sha)
    metadata_bytes += len(data)
    if metadata_bytes > 1048576: raise Limit()
    fields = data.decode("utf-8", "replace").rstrip("\n").split("\0")
    if len(fields) != 5: raise ValueError()
    return dict(zip(("sha", "subject", "message", "author", "time"), fields))

def resolve(value):
    data = git("rev-parse", "--verify", "--end-of-options", value + "^{commit}")
    return data.strip().decode("ascii")
try:
    repo = os.fsdecode(git("rev-parse", "--show-toplevel").rstrip(b"\n"))
    endpoints = rev.split("..")
    sha = resolve(endpoints[-1])
    commits = []
    if len(endpoints) == 2:
        start = resolve(endpoints[0])
        entries = git("rev-list", "--max-count=101", start + ".." + sha)
        entries = entries.decode("ascii").splitlines()
        if len(entries) > 100: raise Limit()
        for entry in entries:
            commits.append(metadata(entry))
        range_label = start + ".." + sha
    else:
        parents = git("rev-list", "--parents", "-n", "1", sha).decode("ascii").split()
        if len(parents) > 1:
            start = parents[1]
        else:
            start = git("hash-object", "-t", "tree", "--stdin").strip().decode("ascii")
        range_label = None
    diff = ("diff", "--no-ext-diff", "--no-textconv", "--no-color", "-M")
    raw = git(*diff, "--raw", "--no-abbrev", "-z", start, sha).split(b"\0")
    stats = git(*diff, "--numstat", "-z", start, sha).split(b"\0")
    files = []
    i = j = 0
    remaining = view
    while i < len(raw) - 1:
        oldmode, newmode, oldblob, newblob, rawstatus = raw[i].decode("ascii").lstrip(":").split()
        status = rawstatus[0]; i += 1
        old = raw[i]; i += 1
        path = raw[i] if status in "RC" else old
        if status in "RC": i += 1
        added, removed, statpath = stats[j].split(b"\t", 2); j += 1
        if not statpath:
            if stats[j:j+2] != [old, path]: raise ValueError()
            j += 2
        elif statpath != path: raise ValueError()
        # Git permits arbitrary bytes in paths; omit only undecodable entries.
        try:
            path.decode("utf-8"); old.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if selected and os.fsdecode(path) != selected: continue
        binary = added == b"-" and removed == b"-"
        patch = b""
        deferred = not binary and not selected and remaining == 0
        if not binary and not deferred:
            cap = hard if selected else min(view, remaining)
            try:
                # Blob pairs isolate a rename from other changes to either path.
                if status in "RC":
                    patch = git(*diff, oldblob, newblob, cap=cap) if oldblob != newblob else b""
                else:
                    patch = git(*diff, "--no-renames", start, sha, "--", os.fsdecode(path), cap=cap)
                remaining -= len(patch)
            except Limit:
                if selected:
                    print(json.dumps({"error": "too_large"})); sys.exit(0)
                remaining = 0
                deferred = True
        files.append({"path": os.fsdecode(path), "old_path": os.fsdecode(old), "status": status,
                      "added": None if binary else int(added),
                      "removed": None if binary else int(removed), "binary": binary,
                      "deferred": deferred, "diff": patch.decode("utf-8", "replace")})
    if j != len(stats) - 1: raise ValueError()
    if selected and not files:
        print(json.dumps({"error": "not_found"})); sys.exit(0)
    result = metadata(sha)
    result.update(repo=repo, files=files, commits=commits, range=range_label)
    print(json.dumps(result))
except Limit:
    print(json.dumps({"error": "too_large"}))
except (ValueError, IndexError, UnicodeError, OSError):
    print(json.dumps({"error": "not_found"}))
"""


class CommitError(Exception):
    def __init__(self, code: str, status: int = 502) -> None:
        self.code = code
        self.status = status
        super().__init__(code)


def _metadata(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and all(
            isinstance(value.get(key), str)
            for key in ("sha", "subject", "message", "author", "time")
        )
        and re.fullmatch(r"[0-9a-f]{40}", value["sha"]) is not None
    )


def _git_path(path: Any) -> bool:
    return (
        isinstance(path, str)
        and bool(path)
        and len(path) <= 4096
        and "\0" not in path
        and not path.startswith("/")
        and ".." not in path.split("/")
        and not re.search(r"[\ud800-\udfff]", path)
    )


def _valid_result(result: Any, budget: int) -> bool:
    if (
        not _metadata(result)
        or not isinstance(result.get("repo"), str)
        or not valid_path(result["repo"])
        or not result["repo"].startswith("/")
        or not isinstance(result.get("files"), list)
        or not isinstance(result.get("commits"), list)
    ):
        return False
    if result.get("range") is not None and (
        not isinstance(result["range"], str) or not valid_revision(result["range"])
    ):
        return False
    if not all(_metadata(entry) for entry in result["commits"]):
        return False
    seen = set()
    total = 0
    for item in result["files"]:
        if not isinstance(item, dict):
            return False
        for key in ("path", "old_path"):
            path = item.get(key)
            if not _git_path(path):
                return False
        if item["path"] in seen or item.get("status") not in (
            "A",
            "M",
            "D",
            "R",
            "C",
            "T",
            "U",
            "X",
            "B",
        ):
            return False
        seen.add(item["path"])
        if (
            type(item.get("binary")) is not bool
            or type(item.get("deferred")) is not bool
            or not isinstance(item.get("diff"), str)
        ):
            return False
        for key in ("added", "removed"):
            if item["binary"]:
                if item.get(key) is not None:
                    return False
            elif type(item.get(key)) is not int or item[key] < 0:
                return False
        if (item["binary"] or item["deferred"]) and item["diff"]:
            return False
        try:
            total += len(item["diff"].encode("utf-8"))
        except UnicodeError:
            return False
    return total <= budget * 3


def render_commit(
    incus: Incus,
    container: str,
    repo: str,
    rev: str,
    *,
    uid: int,
    gid: int,
    limits: RemoteWebFilesConfig | None = None,
    file: str | None = None,
) -> dict[str, Any]:
    if not valid_revision(rev):
        raise CommitError("invalid_revision", 422)
    if file is not None and not _git_path(file):
        raise CommitError("invalid_path", 422)
    if uid <= 0 or gid < 0 or not valid_path(repo) or not repo.startswith("/"):
        raise CommitError("configuration_error")
    view = (limits.max_view_mib if limits else 2) * 1024 * 1024
    hard = preview_limit(limits) if limits else 25 * 1024 * 1024
    budget = hard if file is not None else view
    try:
        data = incus.exec_capped_bytes(
            container,
            ["python3", "-I", "-c", _SCRIPT, repo, rev, str(view), str(hard), file or ""],
            uid=uid,
            gid=gid,
            init_groups=True,
            max_bytes=budget * 6 + 8 * 1024 * 1024,
            timeout=30,
        )
        result: Any = json.loads(data)
    except (IncusError, ValueError) as exc:
        raise CommitError("read_error") from exc
    if isinstance(result, dict) and result.get("error") in ("not_found", "too_large"):
        code = result["error"]
        raise CommitError(code, 404 if code == "not_found" else 413)
    if not _valid_result(result, budget):
        raise CommitError("read_error")
    validated = cast(dict[str, Any], result)
    for item in validated["files"]:
        patch = item.pop("diff")
        item["diff_html"] = highlight(patch, DiffLexer(), HtmlFormatter()) if patch else ""
    return validated
