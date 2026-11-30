"""Recognise the browser answer-sheet grammar in gathered transcript text."""

import re

# All three dash characters belong to the answer-sheet grammar.
# A number is `<int>` or a clarifying sub-number `<int>.<int>`. At most 16
# digits per part: `int()` refuses more than 4300, and no real question
# number comes near the 2**53 - 1 cap below.
_HEADER = re.compile(
    r"^❓ \*\*Q([1-9]\d{0,15}(?:\.[1-9]\d{0,15})?)\*\* [-–—] \*\*(.+?)\*\*(?::\s*|\s+|$)"  # noqa: RUF001
)
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_OPTION = re.compile(r"^([a-z])\)\s+(.+)$")
_RECOMMENDATION = re.compile(r"^➡️\s*(.*)$")


def question_title(text: str) -> str | None:
    """First valid question, ignoring code fences, prose mentions and invalid blocks."""
    fence: str | None = None
    title: str | None = None
    options: set[str] = set()
    recommended = False
    for line in text.splitlines():
        marker = _FENCE.match(line)
        if marker:
            token = marker[1]
            if fence is None:
                fence = token
            elif (
                token[0] == fence[0]
                and len(token) >= len(fence)
                and not line.strip().strip(token[0])
            ):
                fence = None
            continue
        if fence is not None:
            continue
        if re.search(r"[\x00-\x08\x0b-\x1f\x7f]", line):
            return None
        if line.lstrip().startswith("❓"):
            if title is not None:
                return title
            match = _HEADER.match(line)
            title = (
                match[2].strip()[:300]
                if match and all(int(part) <= 9007199254740991 for part in match[1].split("."))
                else None
            )
            options = set()
            recommended = False
        elif title is not None:
            option = _OPTION.match(line)
            recommendation = _RECOMMENDATION.match(line)
            if option:
                if recommended or option[1] in options or not option[2].strip():
                    title = None
                else:
                    options.add(option[1])
            elif re.match(r"^[A-Za-z]\)", line):
                title = None
            elif recommendation:
                if recommended or not recommendation[1].strip():
                    title = None
                recommended = True
    return title or None
