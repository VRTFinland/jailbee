"""Shared inbox filter vocabulary, parsing and matching (stdlib only)."""

from jailbee.inbox.errors import InboxUsage

MESSAGE_KINDS = ("note", "question", "done", "blocked", "checkpoint", "idle")
STATUS_STATES = ("queued", "started", "done", "refused", "failed")
# A bare token matches a message kind or a status state; `msg:<kind>` and
# `status:<state>` match only their own record type.
WAKE_TOKENS = tuple(dict.fromkeys((*MESSAGE_KINDS, *STATUS_STATES)))
MSG_PREFIX = "msg:"
STATUS_PREFIX = "status:"


def valid_wake_token(token: str) -> bool:
    if token.startswith(MSG_PREFIX):
        return token[len(MSG_PREFIX) :] in MESSAGE_KINDS
    if token.startswith(STATUS_PREFIX):
        return token[len(STATUS_PREFIX) :] in STATUS_STATES
    return token in WAKE_TOKENS


def parse_wake_filter(value: str | None) -> frozenset[str] | None:
    if value is None:
        return None
    tokens = value.split(",")
    if not all(valid_wake_token(token) for token in tokens):
        raise InboxUsage(
            "--wake-on needs comma-separated message kinds or status states "
            "(optionally msg:<kind> or status:<state>)"
        )
    return frozenset(tokens)


def matches_wake_filter(record_type: str, token: object, wake: frozenset[str] | None) -> bool:
    """Match only record type and kind/state; waiter first-message rules are separate."""
    if wake is None:
        return True
    prefix = STATUS_PREFIX if record_type == "status" else MSG_PREFIX
    return isinstance(token, str) and (token in wake or prefix + token in wake)


def is_checkpoint_report(record_type: str, token: object, sender: object) -> bool:
    """Whether this is the broker's own report of a checkpoint that failed.

    No wake filter hides it: it is sent once, and nobody else tells the orchestrator. A
    filter written before that kind existed must not hide it either.
    """
    return (record_type, token, sender) == ("message", "checkpoint", "broker")


# What `inbox ls` lists by default, and what the dashboard INBOX count counts:
# messages and failed/refused statuses. Success acks stay unread but are noise.
SUCCESS_STATES = ("queued", "started", "done")


def listed_by_default(record_type: str, token: object, wake: frozenset[str] | None) -> bool:
    """Hide success statuses unless the filter names one as a status.

    `status:<state>`, or a bare token that is only a status state (`queued`,
    `started`), asks for them; a bare `done` is the message kind.
    """
    if record_type != "status" or token not in SUCCESS_STATES:
        return True
    if wake is None:
        return False
    assert isinstance(token, str)
    return STATUS_PREFIX + token in wake or (token in wake and token not in MESSAGE_KINDS)
