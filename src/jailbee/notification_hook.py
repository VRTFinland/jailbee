"""Best-effort Claude Notification hook; standard library only."""

from __future__ import annotations

import json
import sys

from jailbee.notify import BODY_LIMIT, plain_text, queue_notify

MAX_INPUT = 65536


def main(*, push: bool = False) -> int:
    """Queue Claude's wording without letting hook failures interrupt the agent."""
    try:
        raw = sys.stdin.read(MAX_INPUT + 1)
        if len(raw) > MAX_INPUT:
            return 0
        data = json.loads(raw)
        if not isinstance(data, dict):
            return 0
        tool_input = data.get("tool_input")
        message = (
            tool_input.get("message")
            if push and isinstance(tool_input, dict)
            else (None if push else data.get("message"))
        )
        if not isinstance(message, str) or not message.strip():
            return 0
        try:
            session = plain_text(data.get("session_id"), 200, required=True)
        except ValueError:
            session = None
        kind = "push_notification" if push else data.get("notification_type", "notification")
        try:
            kind = plain_text(kind[:80] if isinstance(kind, str) else kind, 80, required=True)
        except ValueError:
            kind = "notification"
        queue_notify(
            "Claude notification",
            message[:BODY_LIMIT],
            session=session if isinstance(session, str) else None,
            source="hook",
            hook_kind=kind if isinstance(kind, str) else "notification",
        )
    except Exception:
        pass  # Hooks must remain silent even with malformed input or an unavailable spool.
    return 0
