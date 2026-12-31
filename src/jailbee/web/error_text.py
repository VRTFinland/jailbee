"""A recorded job failure as the one line a card may show.

The text comes from the CLI and from any command an autostart step ran, so it
can carry credentials and host directories. What is recognised is cut out; a
line that still looks like it holds one is replaced as a whole, because the job
log has it for a reader who may open that.

The text can also be long and is not trusted: only its start is examined, and no
pattern may backtrack over more than a few characters at one position.
"""

from __future__ import annotations

import re
from functools import lru_cache

IN_THE_LOG = "The job failed; its log has the details"
WITHHELD = "The job failed; reading its log is not permitted here"

_LIMIT = 240
_EXAMINED = 2048
"""How much of a text is read at all."""
_NAME_MAX = 255
"""The longest file name: a path with a space in it shows its next ``/`` within this."""

_CREDENTIALS = re.compile(r"(\b[a-z][\w+.-]{0,30}://)[^\s'\"]*@", re.I)
_FILE_URL = re.compile(r"\bfile:/+(?=[^\s/])", re.I)
_QUOTED_PATH = re.compile(r"""(["'`])/(?:[^/\n]+/)+([^/\n]*?)/?\1""")
_PATH = re.compile(r"(?<![\w./…-])/(?:[^\s/'\"`:]+/)+([^\s/'\"`:]*)")
_URL = re.compile(r"\b[a-z][\w+.-]{0,30}://\S+", re.I)
_URL_TAIL = re.compile(r"(://[^\s?\#]*+)[?\#]\S*?([\"'`)\].,;:]{0,3})(?!\S)")
"""A query or fragment, up to the punctuation of the sentence around the URL."""
_SECRET = re.compile(
    r"""
    (?:token|secret|passw(?:or)?d|passphrase|pwd|credential|cookie|authorization
        |(?:api|access|private|signing|encryption|account)[-_ ]?key)[\w-]*+["']?\s*[=:]
    | \bbearer\s+[\w+/.~-]{8}
    | --(?:password|token|secret|\w+-key)\s+\S
    | \b(?:gh[a-z]_|github_pat_|glpat-|sk-|xox[a-z]-|AKIA|eyJ)[\w-]{6}
    # name:value@host, from the start of its word
    | (?<!\S)\S[^\s:]*+:\S(?:[^\s@]|@(?![\w.-]))*+@(?=[\w.-])
    | -----BEGIN
    # curl -u name:value, also as a printed argument list
    | (?<![\w-])(?:-u[\s"',=]*|-[a-z]{1,8}u[\s"',]+|--(?:proxy-)?user[\s"',=]+)
        [^\s:"',]*+:(?!//)[^\s"',]
    # mysql -pvalue; in other commands -p is no password
    | (?:mysql|mariadb).*?[\s"'](?-i:-p)["']?[^\s"',]
    # "password hunter2 rejected": a quoted value, or one that is no plain word
    | (?:passw(?:or)?d|passphrase|pwd)\s+(?:(?:is|was)\s+)?
        (?:["'`]\w | (?=\S{4})(?=\S*?(?:\d|[@\#$%^&*!+=~]\w)))
    """,
    re.I | re.X,
)
_RANDOM = re.compile(r"\b(?=\w*?[a-z])(?=\w*?[A-Z])(?=\w*?\d)\w{24}")


def error_line(text: str | None) -> str | None:
    """``text`` in one bounded line without credentials or host directories."""
    text = text or ""
    return _line(text[:_EXAMINED], len(text) > _EXAMINED)


@lru_cache(maxsize=256)  # every page build asks again for the same few failures
def _line(text: str, cut: bool) -> str | None:
    words = text.split()
    if cut:
        # The last word may be the start of a credential that now looks like none.
        words = words[:-1]
    elif not words:
        return None
    line = _CREDENTIALS.sub(r"\1…@", " ".join(words))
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
    line = _URL_TAIL.sub(r"\1\2", line)
    # What marks a shown path as one can follow it; near the cut it may be missing.
    if cut and len(line) < _LIMIT + _NAME_MAX:
        return IN_THE_LOG
    return line if len(line) <= _LIMIT else line[: _LIMIT - 1] + "…"
