"""Recognise the complete line format emitted by the browser answer builder.

Each line is ``Q<number> (optional source): value`` with an optional
an en dash and note; numbers may contain decimal components. Values and notes are
single-line text; the builder writes a spaced en dash inside a value as a
hyphen, so the first one always starts the note. The shared fixture documents
the wire format.
"""

import re

from jailbee.web.protocol import RenderedAnswer

_LINE = re.compile(
    r"Q(?P<number>[1-9][0-9]*(?:\.[0-9]+)*)(?: \((?P<source>[^()\r\n]+)\))?: (?P<value>[^\r\n]*)"
)


_PASTE = re.compile(
    r'<pasted_content id="([0-9a-f]+)">\r?\n?(.*?)\r?\n?</pasted_content id="\1">'
    r"|\x1b\[200~(.*?)\x1b\[201~",
    re.DOTALL,
)
_STRAY_TAG = re.compile(r'</?pasted_content(?: id="[^"\n]*")?>?|\x1b\[20[01]~')
# Code the user typed: fenced blocks and inline spans keep any tag text they mention.
_CODE = re.compile(
    r"^ {0,3}(`{3,}|~{3,})[^\n]*\n.*?^ {0,3}\1[`~]*[ \t]*$|(`+)(?!`).+?(?<!`)\2(?!`)",
    re.DOTALL | re.MULTILINE,
)
_MARK = "\x00"
_AROUND_MARK = re.compile(r"(\n*)\x00(\n*)")


def _drop_stray_tags(text: str) -> str:
    """Remove a lone wrapper tag, except inside the user's code spans and fences."""
    out: list[str] = []
    last = 0
    for code in _CODE.finditer(text):
        out.append(_STRAY_TAG.sub("", text[last : code.start()]))
        out.append(code[0])
        last = code.end()
    out.append(_STRAY_TAG.sub("", text[last:]))
    return "".join(out)


def split_pastes(text: str) -> tuple[str, list[str]]:
    """The message without its paste wrappers, and each wrapped body in order.

    Handles the ``<pasted_content id=...>`` wrapper and bracketed paste anywhere
    in the message; a tag with no matching partner is dropped, never shown,
    unless it sits in a code span or fence. Line breaks are collapsed only where
    a paste was removed."""
    pastes: list[str] = []

    def take(match: re.Match[str]) -> str:
        body = match[2] if match[1] is not None else match[3]
        if body.strip():
            pastes.append(body)
        return _MARK

    rest = _drop_stray_tags(_PASTE.sub(take, text.replace(_MARK, "")))
    if not pastes and rest == text:
        return text, []
    rest = _AROUND_MARK.sub(lambda m: "\n" * min(2, len(m[1]) + len(m[2]) + 1), rest)
    return rest.strip(), pastes


def split_answer_message(text: str) -> tuple[list[RenderedAnswer] | None, str]:
    wrapper = re.fullmatch(
        r'<pasted_content id="([0-9a-f]+)">\n(.*)\n</pasted_content id="\1">',
        text,
        re.DOTALL,
    )
    if wrapper:
        text = wrapper.group(2)
    elif text.startswith("\x1b[200~") and text.endswith("\x1b[201~"):
        text = text[6:-6]
    block, _, trailing = text.partition("\n\n")
    answers = []
    for line in block.split("\n"):
        match = _LINE.fullmatch(line)
        if not match:
            return None, text
        value, separator, note = match["value"].partition(" – ")  # noqa: RUF001 -- the builder uses an en dash
        if (value and not value.strip()) or (separator and not note.strip()):
            return None, text
        value = value or "(no answer)"
        answers.append(
            RenderedAnswer(
                number=match["number"],
                source=match["source"],
                value=value,
                note=note if separator else None,
            )
        )
    return answers or None, trailing
