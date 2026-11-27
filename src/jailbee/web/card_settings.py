"""Server-owned card field vocabulary and web preferences."""

import json

from sqlalchemy.engine import Engine
from sqlmodel import Session

from jailbee.db.models import ViewPrefs

# Network was already shown on cards before field selection was introduced.
FIELDS = (
    ("agent", "Agent activity", True),
    ("cpu", "CPU", True),
    ("memory", "Memory", True),
    ("git", "Git", True),
    ("pr", "Pull request", True),
    ("inbox", "Inbox", True),
    ("warnings", "Warnings", True),
    ("network", "Network", True),
    ("metadata", "Metadata", False),
)
NAMES = tuple(name for name, _, _ in FIELDS)


def normalize(value: list[str] | None) -> list[str] | None:
    if value is None:
        return None
    if len(value) != len(set(value)) or any(name not in NAMES for name in value):
        raise ValueError("Unknown or duplicate field")
    return [name for name in NAMES if name in value]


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
        return (_decode(row.card_fields), _decode(row.popup_fields)) if row else (None, None)


def save(engine: Engine, card: list[str] | None, popup: list[str] | None) -> None:
    with Session(engine) as session:
        row = session.get(ViewPrefs, "web")
        if row is None:
            row = ViewPrefs(frontend="web")
            session.add(row)
        row.card_fields = json.dumps(card) if card is not None else None
        row.popup_fields = json.dumps(popup) if popup is not None else None
        session.commit()
