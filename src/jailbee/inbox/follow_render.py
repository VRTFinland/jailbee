"""Render short, safe inbox follower notifications."""

import textwrap
import time
from typing import Any

from jailbee.inbox.render import age_of, clean_c0c1

CHILD_STATES = ("running", "stopped", "done", "destroyed")


def _context(event: dict[str, Any], now: float) -> str:
    """` (2d old; child destroyed)`: what the broker knows about a backlog item."""
    parts = []
    age = age_of(event.get("created_at"), now)
    if age is not None:
        parts.append(f"{age} old")
    state = event.get("child_state")
    if state in CHILD_STATES:
        parts.append(f"child {state}")
    return f" ({'; '.join(parts)})" if parts else ""


def checkpoint_step(stage: object, uncertain: object) -> str:
    """Which step of a checkpoint's action failed, or may have; empty if that is not known."""
    if stage == "start":
        return "start uncertain, the action may have run" if uncertain else "did not start"
    if stage == "completion":
        return "compaction failed" if uncertain is False else "compaction not confirmed"
    if stage == "continuation":
        if uncertain:
            return "compacted, but the continuation is uncertain"
        return "compacted, but the continuation was not sent"
    return ""


def render_event(event: dict[str, Any], *, now: float | None = None) -> str | None:
    """One line to announce; None for an event that needs nobody's attention."""
    if event.get("quiet") is True:
        return None
    kind = event.get("kind")
    if kind == "quiet-child":
        child = clean_c0c1(str(event.get("child", "")))
        return (
            f"JailBee inbox: child {child} has reached the quiet threshold "
            "— check it with jailbee inbox children"
        )
    if kind == "checkpoint-late":
        child = clean_c0c1(str(event.get("child", "")))
        detail = clean_c0c1(str(event.get("detail", "")))
        suffix = f" ({detail})" if detail else ""
        return (
            f"JailBee inbox: late checkpoint from child {child}{suffix} "
            "— no automatic action was taken"
        )
    if kind == "checkpoint-not-used":
        child = clean_c0c1(str(event.get("child", "")))
        detail = clean_c0c1(str(event.get("detail", "")))
        return f"JailBee inbox: checkpoint not used for {child}: {detail}"
    if kind in ("high-context", "checkpoint-requested", "checkpoint-overdue"):
        child = clean_c0c1(str(event.get("child", "")))
        if kind == "checkpoint-overdue":
            return (
                f"JailBee inbox: checkpoint overdue from child {child} "
                "— no automatic action was taken"
            )
        raw = event.get("context")
        reading = raw if isinstance(raw, dict) else {}
        tokens, window = reading.get("tokens"), reading.get("window")
        usage = (
            f"{tokens:,}/{window:,} tokens" if type(tokens) is int and type(window) is int else ""
        )
        # Older brokers send no urgency: then say only what the level says.
        reason = {
            "optimize": "context optimization",
            "pressure": "context window nearly full",
        }.get(str(reading.get("urgency")))
        if kind == "checkpoint-requested":
            action = clean_c0c1(str(event.get("action", "")))
            details = "; ".join(part for part in (reason, usage, f"action: {action}") if part)
            return f"JailBee inbox: checkpoint requested from child {child} ({details})"
        details = "; ".join(part for part in (reason, usage) if part)
        count = f" ({details})" if details else ""
        return (
            f"JailBee inbox: child {child} has high context{count} "
            "— check it with jailbee inbox children"
        )
    if kind in ("checkpoint-applied", "checkpoint-failed", "checkpoint-fallback"):
        child = clean_c0c1(str(event.get("child", "")))
        action = clean_c0c1(str(event.get("action", "")))
        result = {
            "checkpoint-applied": "result",
            "checkpoint-failed": "failed",
            "checkpoint-fallback": "fallback",
        }[kind]
        step = checkpoint_step(event.get("stage"), event.get("uncertain"))
        parts = (event.get("outcome"), step, event.get("detail"))
        detail = "; ".join(clean_c0c1(str(part)) for part in parts if part)
        suffix = f": {detail}" if detail else ""
        return f"JailBee inbox: checkpoint {result} for child {child} ({action}){suffix}"
    if kind == "checkpoint-ineffective":
        child = clean_c0c1(str(event.get("child", "")))
        return (
            f"JailBee inbox: child {child} still has high context after compaction "
            "— asked again after new growth"
        )
    if kind == "digest":
        return "JailBee inbox: child status digest — check it with jailbee inbox children"
    if kind == "grant-changed":
        raw = event.get("changes")
        items = raw if isinstance(raw, list) else []
        changes = "; ".join(clean_c0c1(str(c)) for c in items)[:400]
        detail = f" ({changes})" if changes else ""
        hint = "" if items == ["grant revoked"] else " — see jailbee inbox grant"
        return f"JailBee inbox: your orchestration grant changed{detail}{hint}"
    if kind != "message":
        return None
    raw_item = event.get("item")
    item = raw_item if isinstance(raw_item, dict) else {}
    ident = clean_c0c1(str(item.get("id", "")))
    sender = clean_c0c1(str(item.get("from", "")))
    item_kind = clean_c0c1(str(item.get("kind", item.get("state", ""))))
    text = clean_c0c1(str(item.get("body", item.get("detail", ""))))
    excerpt = textwrap.shorten(text, width=80, placeholder="…")
    if excerpt == "…" and len(text) > 80:
        excerpt = text[:79] + "…"
    context = _context(event, time.time() if now is None else now)
    return (
        f"JailBee inbox: {ident} from {sender} ({item_kind}): {excerpt}{context} "
        f"— read it with: jailbee inbox read {ident}"
    )
