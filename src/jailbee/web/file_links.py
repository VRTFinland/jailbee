"""Container file link resolution, shared by Markdown and future tool links."""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlencode, urlsplit


@dataclass(frozen=True)
class LinkBase:
    directory: str
    route: str
    container: str
    home: str | None = None


def valid_path(path: str) -> bool:
    return (
        bool(path) and len(path.encode("utf-8")) <= 4096 and not re.search(r"[\x00-\x1f\x7f]", path)
    )


def valid_revision(rev: str) -> bool:
    """Accept safe refs or one explicit two-endpoint range, never Git expressions."""
    if ".." in rev:
        parts = rev.split("..")
        return (
            len(parts) == 2
            and all(parts)
            and all(".." not in part and valid_revision(part) for part in parts)
            and len(rev) <= 255
        )
    if re.fullmatch(r"[0-9a-fA-F]+", rev):
        return 4 <= len(rev) <= 40
    if not rev or len(rev) > 255 or rev.startswith(("-", "/", ".")):
        return False
    if rev.endswith(("/", ".", ".lock")) or ".." in rev or "//" in rev or "@{" in rev:
        return False
    return bool(re.fullmatch(r"[A-Za-z0-9_/-]+(?:\.[A-Za-z0-9_/-]+)*", rev)) and all(
        not part.startswith((".", "-")) and not part.endswith(".lock") for part in rev.split("/")
    )


def resolve_commit_link(target: str, base: LinkBase) -> str | None:
    if not target.startswith("commit:"):
        return None
    rev = target.removeprefix("commit:")
    if (
        not valid_revision(rev)
        or not valid_path(base.directory)
        or not base.directory.startswith("/")
    ):
        return None
    query = urlencode({"directory": base.directory})
    return f"/#/containers/{quote(base.container, safe='')}/commits/{quote(rev, safe='')}?{query}"


def resolve_file_link(target: str, base: LinkBase) -> tuple[str, str] | None:
    """Return (absolute path, app href), never a host path or external URL."""
    line = None
    suffix = re.search(r":([1-9][0-9]*)(?::[1-9][0-9]*)?$", target)
    if suffix:
        candidate = target[: suffix.start()]
        if "/" not in candidate and "." not in candidate:
            return None
        line = suffix.group(1)
        target = candidate
    try:
        parts = urlsplit(target)
    except ValueError:
        return None
    if parts.scheme or parts.netloc or not parts.path or parts.query:
        return None
    if parts.fragment:
        match = re.fullmatch(r"L([1-9][0-9]*)(?:-L([1-9][0-9]*))?", parts.fragment)
        if not match or line:
            return None
        line = match.group(1) + (f"-{match.group(2)}" if match.group(2) else "")
    path = unquote(parts.path)
    if not valid_path(path):
        return None
    if path.startswith("~/"):
        if base.home is None:
            return None
        path = posixpath.join(base.home, path[2:])
    elif path.startswith("~"):
        return None
    if not path.startswith("/"):
        path = posixpath.join(base.directory, path)
    path = posixpath.normpath(path)
    if not path.startswith("/"):
        return None
    query = {"file": path}
    if line:
        query["line"] = line
    return path, f"/#{base.route}?{urlencode(query)}"
