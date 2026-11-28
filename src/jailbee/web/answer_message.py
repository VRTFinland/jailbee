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
    r"Q(?P<number>[1-9][0-9]*(?:\.[0-9]+)*)(?: \((?P<source>[^()\r\n]+)\))?: (?P<value>[^\r\n]+)"
)


def parse_answers(text: str) -> list[RenderedAnswer] | None:
    wrapper = re.fullmatch(
        r'<pasted_content id="([0-9a-f]+)">\n(.*)\n</pasted_content id="\1">',
        text,
        re.DOTALL,
    )
    if wrapper:
        text = wrapper.group(2)
    elif text.startswith("\x1b[200~") and text.endswith("\x1b[201~"):
        text = text[6:-6]
    answers = []
    for line in text.split("\n"):
        match = _LINE.fullmatch(line)
        if not match:
            return None
        value, separator, note = match["value"].partition(" – ")  # noqa: RUF001 -- the builder uses an en dash
        if not value.strip() or (separator and not note.strip()):
            return None
        answers.append(
            RenderedAnswer(
                number=match["number"],
                source=match["source"],
                value=value,
                note=note if separator else None,
            )
        )
    return answers or None
