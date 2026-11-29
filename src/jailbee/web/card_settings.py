"""Server-owned card field vocabulary and web preferences."""

import json
from typing import Literal

from sqlalchemy.engine import Engine
from sqlmodel import Session

from jailbee.db.models import ViewPrefs

# Network was already shown on cards before field selection was introduced.
FIELDS = (
    ("agent", "Agent activity", True, True),
    ("agent_timeline", "Agent timeline", False, True),
    ("tokens", "Tokens", True, True),
    ("context", "Context window", True, True),
    ("cpu", "CPU", True, True),
    ("memory", "Memory", True, True),
    ("git", "Git", True, True),
    ("pr", "Pull request", True, True),
    ("inbox", "Inbox", True, True),
    ("warnings", "Warnings", True, True),
    ("network", "Network", True, True),
    ("metadata", "Metadata", False, True),
)
# Vocabulary known to selections saved before seen-field tracking was added.
LEGACY_NAMES = ("agent", "cpu", "memory", "git", "pr", "inbox", "warnings", "network", "metadata")


SyncVariant = Literal["target", "host"]
"""What the card's sync slot counts against: the sync target, or the host branch."""
DEFAULT_SYNC: SyncVariant = "target"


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


def load(engine: Engine) -> tuple[list[str] | None, list[str] | None]:
    with Session(engine) as session:
        row = session.get(ViewPrefs, "web")
        if row is None:
            return None, None
        seen = (
            _decode(row.seen_card_fields)
            if row.seen_card_fields is not None
            else list(LEGACY_NAMES)
        )
        seen = seen if seen is not None else list(LEGACY_NAMES)

        def resolved(raw: str | None, surface: int) -> list[str] | None:
            selected = _decode(raw)
            if selected is None:
                return None
            return [
                field[0]
                for field in FIELDS
                if field[0] in selected or (field[0] not in seen and field[surface])
            ]

        return resolved(row.card_fields, 2), resolved(row.popup_fields, 3)


def load_sync(engine: Engine) -> SyncVariant:
    """The stored sync variant; a missing or unknown value is the default."""
    with Session(engine) as session:
        row = session.get(ViewPrefs, "web")
        stored = row.card_sync if row is not None else None
    return "host" if stored == "host" else DEFAULT_SYNC


def save(
    engine: Engine,
    card: list[str] | None,
    popup: list[str] | None,
    sync: SyncVariant | None = None,
) -> None:
    with Session(engine) as session:
        row = session.get(ViewPrefs, "web")
        if row is None:
            row = ViewPrefs(frontend="web")
            session.add(row)
        row.card_fields = json.dumps(card) if card is not None else None
        row.popup_fields = json.dumps(popup) if popup is not None else None
        row.seen_card_fields = json.dumps(names())
        row.card_sync = sync
        session.commit()
