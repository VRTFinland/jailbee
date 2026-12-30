"""Server-owned field vocabulary and preferences of the container view's panel.

The container card has no preferences: it always shows the same fields. The
``card_fields`` and ``card_sync`` columns of ``ViewPrefs`` are left from when it
did; nothing reads or writes them, so a downgrade finds the old choices.
"""

import json

from sqlalchemy.engine import Engine
from sqlmodel import Session

from jailbee.db.models import ViewPrefs

# (name, label, panel default). Never drop a name: `_decode` rejects a stored
# selection holding an unknown one, which would reset the user's saved choices.
FIELDS = (
    ("agent", "Agent activity", True),
    ("agent_timeline", "Agent timeline", True),
    ("tokens", "Tokens", True),
    ("context", "Context window", True),
    ("cpu", "CPU", True),
    ("memory", "Memory", True),
    ("git", "Git", True),
    ("pr", "Pull request", True),
    ("inbox", "Inbox", True),
    ("warnings", "Warnings", True),
    ("network", "Network", True),
    ("metadata", "Metadata", True),
)
# Vocabulary known to selections saved before seen-field tracking was added.
LEGACY_NAMES = ("agent", "cpu", "memory", "git", "pr", "inbox", "warnings", "network", "metadata")


def names() -> tuple[str, ...]:
    return tuple(field[0] for field in FIELDS)


def normalize(value: list[str] | None) -> list[str] | None:
    if value is None:
        return None
    if len(value) != len(set(value)) or any(name not in names() for name in value):
        raise ValueError("Unknown or duplicate field")
    return [name for name in names() if name in value]


def _decode(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    try:
        value = json.loads(raw)
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            return None
        return normalize(value)
    except (ValueError, TypeError, RecursionError):
        return None


def load(engine: Engine) -> list[str] | None:
    """The panel's selected fields; None means the defaults."""
    with Session(engine) as session:
        row = session.get(ViewPrefs, "web")
        if row is None:
            return None
        selected = _decode(row.popup_fields)
        if selected is None:
            return None
        seen = _decode(row.seen_card_fields)
        known = seen if seen is not None else LEGACY_NAMES
        return [
            name
            for name, _, default in FIELDS
            if name in selected or (name not in known and default)
        ]


def save(engine: Engine, popup: list[str] | None) -> None:
    with Session(engine) as session:
        row = session.get(ViewPrefs, "web")
        if row is None:
            row = ViewPrefs(frontend="web")
            session.add(row)
        row.popup_fields = json.dumps(popup) if popup is not None else None
        row.seen_card_fields = json.dumps(names())
        session.commit()
