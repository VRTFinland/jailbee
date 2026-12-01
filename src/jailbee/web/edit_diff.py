"""File-edit tool calls (Edit, MultiEdit, Write) as diffs.

Built from the tool input alone: Edit's old/new string, each of MultiEdit's
edits, Write's content as additions. `summary_line` is the folded one-liner
(``path +12 -3`` after a pencil mark); `diff_lines` the lines the expanded view shows, each
``(kind, text)`` with kind ``added``, ``removed``, ``hunk`` or ``context``.
"""

from __future__ import annotations

import difflib
import html
import itertools

EDIT_TOOLS = frozenset({"Edit", "MultiEdit", "Write"})

Line = tuple[str, str]


def _lines(text: str) -> list[str]:
    """Split on ``\\n`` only; ``str.splitlines`` also splits on form feed, U+2028 and more."""
    return text.split("\n")


def _line_pair(old: str, new: str) -> tuple[list[str], list[str]]:
    """Both texts as lines: a shared final newline adds no empty line, a difference in it shows."""
    if old.endswith("\n") and new.endswith("\n"):
        old, new = old[:-1], new[:-1]
    return _lines(old), _lines(new)


def _hunks(old: str, new: str, *, replace_all: bool = False) -> list[Line]:
    out: list[Line] = [("hunk", "replace all occurrences")] if replace_all else []
    if old == new:
        return [*out, ("hunk", "no change")]
    before, after = _line_pair(old, new)
    # The first two lines are the file headers; a content line may itself start with "--" or "++".
    for line in itertools.islice(difflib.unified_diff(before, after, n=3, lineterm=""), 2, None):
        if line.startswith("@@"):
            out.append(("hunk", line))
        elif line.startswith("+"):
            out.append(("added", line))
        elif line.startswith("-"):
            out.append(("removed", line))
        else:
            out.append(("context", line))
    return out


def diff_lines(name: str, tool_input: dict[str, object]) -> list[Line] | None:
    """The diff of an edit tool call; None when the input holds nothing to diff."""
    if name == "Edit":
        old, new = tool_input.get("old_string"), tool_input.get("new_string")
        if isinstance(old, str) and isinstance(new, str):
            return _hunks(old, new, replace_all=tool_input.get("replace_all") is True)
    elif name == "MultiEdit":
        edits = tool_input.get("edits")
        if isinstance(edits, list):
            out: list[Line] = []
            found = False
            for edit in edits:
                if not isinstance(edit, dict):
                    continue
                old, new = edit.get("old_string"), edit.get("new_string")
                if isinstance(old, str) and isinstance(new, str):
                    found = True
                    out.extend(_hunks(old, new, replace_all=edit.get("replace_all") is True))
            return out if found else None
    elif name == "Write":
        content = tool_input.get("content")
        if isinstance(content, str):
            if not content:
                return [("hunk", "empty file")]
            body = content[:-1] if content.endswith("\n") else content
            return [("added", f"+{line}") for line in _lines(body)]
    return None


def counts(lines: list[Line]) -> tuple[int, int]:
    """``(added, removed)`` line counts."""
    return (
        sum(1 for kind, _ in lines if kind == "added"),
        sum(1 for kind, _ in lines if kind == "removed"),
    )


def summary_line(name: str, tool_input: dict[str, object]) -> str | None:
    """the pencil-prefixed ``path +A -R`` line for an edit call with a path and a diffable input."""
    path = tool_input.get("file_path")
    lines = diff_lines(name, tool_input) if isinstance(path, str) and path else None
    if lines is None:
        return None
    added, removed = counts(lines)
    marks = ""
    if any(text == "replace all occurrences" for _, text in lines):
        marks += " (all occurrences)"
    if not added and not removed:
        marks += " (no change)"
    return f"\u270e {path} +{added} \u2212{removed}{marks}"


def diff_html(lines: list[Line], header: str = "") -> str:
    """The diff as one ``<pre class="tool-diff">``; ``header`` is trusted HTML."""
    body = "\n".join(
        f'<span class="ui-output-{kind}">{html.escape(text)}</span>' for kind, text in lines
    )
    return f'<pre class="tool-diff">{header}{body}</pre>'
