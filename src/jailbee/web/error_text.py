"""A recorded job failure as the one line a card may show.

The text comes from the CLI and from any command an autostart step ran, so it
can carry credentials and host directories. What is recognised is cut out; a
line that still looks like it holds one is replaced as a whole, because the job
log has it for a reader who may open that.
"""

from __future__ import annotations

import re

IN_THE_LOG = "The job failed; its log has the details"
WITHHELD = "The job failed; reading its log is not permitted here"

_LIMIT = 240
_CREDENTIALS = re.compile(r"(\b[a-z][\w+.-]*://)[^\s'\"]*@", re.I)
_FILE_URL = re.compile(r"\bfile:/+(?=[^\s/])", re.I)
_QUOTED_PATH = re.compile(r"""(["'`])/(?:[^/\n]+/)+([^/\n]*?)/?\1""")
_PATH = re.compile(r"(?<![\w./…-])/(?:[^\s/'\"`:]+/)+([^\s/'\"`:]*)")
_URL = re.compile(r"\b[a-z][\w+.-]*://\S+", re.I)
_SECRET = re.compile(
    r"""
    [\w-]*(?:token|secret|passw(?:or)?d|passphrase|pwd|credential|cookie|authorization
        |(?:api|access|private|signing|encryption|account)[-_ ]?key)[\w-]*["']?\s*[=:]
    | \bbearer\s+[\w+/.~-]{8,}
    | --(?:password|token|secret|\w+-key)\s+\S
    | \b(?:gh[a-z]_|github_pat_|glpat-|sk-|xox[a-z]-|AKIA|eyJ)[\w-]{6,}
    | \S+:\S+@(?=[\w.-]+)
    | -----BEGIN
    """,
    re.I | re.X,
)
_RANDOM = re.compile(r"(?=\w*[a-z])(?=\w*[A-Z])(?=\w*\d)\w{24,}")


def error_line(text: str | None) -> str | None:
    """``text`` in one bounded line without credentials or host directories."""
    line = " ".join((text or "").split())
    if not line:
        return None
    line = _CREDENTIALS.sub(r"\1…@", line)
    line = _FILE_URL.sub("/", line)
    line = _QUOTED_PATH.sub(r"\1…/\2\1", line)
    line, paths = _PATH.subn(r"…/\1", line)
    rest = _URL.sub("", line.replace("…/", ""))
    # A path with a space in it ends early: its remaining directories follow.
    if (
        _SECRET.search(line.replace("://…@", "://"))
        or _RANDOM.search(line)
        or (paths and "/" in rest)
    ):
        return IN_THE_LOG
    return line if len(line) <= _LIMIT else line[: _LIMIT - 1] + "…"
