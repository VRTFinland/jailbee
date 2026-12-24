"""Whether Claude Code's input box is empty, read from its screen.

Text typed into the box joins what is already there, so nothing may be typed on top of
a user's draft. No record tells of a draft; only the screen does. What it looks like was
tried on 2.1.358 (docs/manual-testing.md, "What the input box shows"). Whatever looks
different is unknown, and refuses.
"""

from __future__ import annotations

import re

from jailbee.accounts.models import Screen

DRAFT = "the agent's input box holds text that was not sent"
STASHED = "the agent's input box has a stashed draft"
SUBAGENT_VIEW = "the terminal shows a subagent, which would get the input"
UNKNOWN = "the agent's input box could not be recognised on its screen"

_PROMPT = "\N{HEAVY RIGHT-POINTING ANGLE QUOTATION MARK ORNAMENT}\xa0"
_ESCAPE = re.compile(r"\x1b\[([0-9;:]*)m|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|[\x0e\x0f]")


def input_blocker(screen: Screen) -> str | None:
    """Why text typed now would not be alone in the main agent's input box, if so.

    The box is found by the cursor. With nothing typed the cursor is at its first column, and
    the only text there, if any, is a faint one that Claude Code suggests.
    """
    rows = _rows(screen.text)
    line = screen.cursor_y
    if not screen.cursor_visible or line >= len(rows) or _is_rule(rows[line][0]):
        return UNKNOWN
    top = next((i for i in range(line - 1, -1, -1) if _is_rule(rows[i][0])), None)
    bottom = next((i for i in range(line + 1, len(rows)) if _is_rule(rows[i][0])), None)
    if top is None or bottom is None:
        return UNKNOWN
    box = rows[top + 1 : bottom]
    if not box[0][0].startswith(_PROMPT):
        # The first line of a long draft is scrolled away; a shell command begins with "!".
        return DRAFT if box[0][0].startswith("  ") else UNKNOWN
    typed = box[0][1][len(_PROMPT) :] + "".join(plain for _, plain in box[1:])
    at_start = (screen.cursor_x, line) == (len(_PROMPT), top + 1)
    # A box with nothing but blank lines holds them: a faint text fills all its lines.
    blank_lines = any(not text.strip() for text, _ in box[1:])
    if typed.strip() or not at_start or blank_lines:
        return DRAFT
    if any(text.strip() == "◯ main" for text, _ in rows[bottom + 1 :]):
        return SUBAGENT_VIEW
    if top and rows[top - 1][0].endswith("draft stashed"):
        return STASHED
    return None


def _is_rule(text: str) -> bool:
    """A border of the box; the upper one can carry a name or a scroll position."""
    return text.startswith("───") and text.endswith("─")


def _rows(captured: str) -> list[tuple[str, str]]:
    """Each line's text, and the same with every faint character blanked out."""
    rows, faint = [], False
    for line in captured.split("\n"):
        text = plain = ""
        position = 0
        for escape in _ESCAPE.finditer(line):
            part = line[position : escape.start()]
            text += part
            plain += " " * len(part) if faint else part
            position = escape.end()
            if escape[1] is not None:
                faint = _faint_after(escape[1], faint)
        part = line[position:]
        rows.append(((text + part).rstrip(" "), plain + (" " * len(part) if faint else part)))
    return rows


def _faint_after(parameters: str, faint: bool) -> bool:
    codes = iter(parameters.split(";"))
    for code in codes:
        if code in ("38", "48", "58"):
            # An indexed or RGB colour: its own numbers are no attributes.
            for _ in range({"5": 1, "2": 3}.get(next(codes, ""), 0)):
                next(codes, None)
        elif code in ("", "0", "22"):
            faint = False
        elif code == "2":
            faint = True
    return faint
