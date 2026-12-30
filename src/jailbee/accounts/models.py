"""Shared data model for an agent's account pool.

Moved here, verbatim, from jailbee's original, Claude-only pool, as the
generic engine took shape behind `adapters.base.AccountAdapter`.
Nothing here is Claude-specific: `Identity` and `Slot` describe any agent's
stored login, `Member` any repo sharing a holder, `LiveAccount` any holder's
live credential, and `PoolChange` what one pool operation did, for the CLI to
report.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

LIVE_UNIDENTIFIED = "(unknown)"
"""Display name for a live credential whose account cannot be identified.

The parentheses are load-bearing: they cannot appear in a slug, so this name
can never collide with a parked slot or be typed as a bare-email reference.
"""

DISAMBIGUATOR = "~"
"""Separator between a slot's derived name and whatever makes it unique.

Safe because `_SLUG_UNSAFE` replaces it inside both halves of a derived name,
so it can never appear in one by accident. See `Slot` for the full grammar.
"""

_SLOT_SUFFIX = ".json"
"""Extension every file in the store carries; a slot name is the rest."""


class PoolError(Exception):
    """A pool operation cannot proceed; the message is user-facing."""


class AccountNotFoundError(PoolError):
    """A reference names no stored login in the pool it was looked up in.

    Split from `AmbiguousAccountError` because a caller resolving one reference
    against *several* agents' pools has to tell the two apart: "not in this
    agent's store" is ordinary — try the next one — while "this agent has
    candidates it cannot choose between" must stop the search, or an ambiguity
    would be swallowed because another agent happened to match and the wrong
    login would be acted on. A `PoolError` subclass, so every caller that only
    reports the message is unaffected.
    """


class AmbiguousAccountError(PoolError):
    """A reference names more than one stored login, and none can be preferred.

    Either two files carry one slot name, or one email has several grants. See
    `AccountNotFoundError` for why the distinction is a type rather than a
    message.
    """


@dataclass(frozen=True)
class Identity:
    """An agent account as its config home names it.

    `email` is the primary discriminator every agent has. `org_uuid` is an
    optional second discriminator an agent may record (Claude Code's
    `organizationUuid`); it is not inherently a Claude organization, and an
    agent that names no such value leaves it None.
    """

    email: str
    org_uuid: str | None = None


@dataclass(frozen=True)
class Slot:
    """One stored login: a parked file, or the live credential.

    **Slot names follow one grammar**, and this docstring is its definition:

        <email>[#<org8>][~<disambiguator>]

    - `<email>` and `<org8>` are what `slug_for` derives from the account's
      identity. Its allowed set — `[a-z0-9@._-]` — contains neither `#` nor
      `~`, which is exactly what makes both separators safe to split on. Widen
      that set and this grammar breaks.
    - `~<disambiguator>` appears only when the derived name is already taken by
      a **different** grant. One account can legitimately hold two independent
      logins: `/login` as the same account after a `park` is the documented way
      to add one, and two holders on a host can each be logged into it. See
      `_disambiguated_slot` for the park side and `_slots_for` for the live
      side, whose disambiguator is the literal `live`.
    - Two shapes carry no email at all: `LIVE_UNIDENTIFIED`, and
      `unknown-<timestamp>` from `unknown_slot_name`. Both properties below are
      None for them, disambiguator or not.

    `org_hint` is the **truncated** organization from the slot name, not a
    UUID. Never compare it with `Identity.org_uuid`, and do not treat a name as
    an identity: `slug_for(identity)` equals the *derived* part of a slot name,
    which for a disambiguated slot is not the whole of it.
    """

    name: str
    path: Path
    live: bool

    @property
    def _derived(self) -> str:
        """The name without its `~<disambiguator>` suffix."""
        return self.name.split(DISAMBIGUATOR, 1)[0]

    @property
    def email(self) -> str | None:
        """The account's email, or None for an unidentified slot.

        Display-only: a real email address that happens to start with
        `unknown-` would be misreported as unidentified. `read_identity` does
        not require an email-shaped string, so this is possible in principle.
        """
        if is_unidentified(self.name):
            return None
        return self._derived.split("#", 1)[0]

    @property
    def org_hint(self) -> str | None:
        """First 8 characters of the organization UUID, when the name has one."""
        if self.email is None:
            return None
        _, sep, tail = self._derived.partition("#")
        return tail if sep else None

    @property
    def disambiguator(self) -> str | None:
        """The `~<disambiguator>` part, or None when the name has none.

        Unlike `email` and `org_hint` this is defined for the emailless shapes
        too: an unidentified slot can collide with another just as an
        identified one can, and the suffix is then the only thing telling the
        two apart.
        """
        _, sep, tail = self.name.partition(DISAMBIGUATOR)
        return tail if sep else None

    @property
    def display_name(self) -> str:
        """The name minus the organization, for a table that has an ORG column.

        `org_hint` is parsed back out of `name`, so rendering both in one row
        repeats the same eight characters twice. This drops the `#<org8>` half
        and keeps everything else — the `~<disambiguator>` included, because
        that half is load-bearing: it is what distinguishes two grants of one
        account, and `resolve_ref` needs it typed.

        Not the reference to feed back to `jailbee account use`: for an account
        stored under two organizations that is `name`, and the ambiguity error
        names it. This is display only, like `email` and `org_hint`.
        """
        if self.email is None:
            return self.name
        suffix = "" if self.disambiguator is None else f"{DISAMBIGUATOR}{self.disambiguator}"
        return f"{self.email}{suffix}"


_SLUG_UNSAFE = re.compile(r"[^a-z0-9@._-]")


def slug_for(identity: Identity) -> str:
    """The slot name for an account: `<email>` or `<email>#<org8>`.

    The organization is in the name whenever the account has one, not only on
    collision: detecting a collision after the fact would mean knowing an
    existing slot's organization, which without a manifest is not knowable.

    **Both halves are sanitized, and the result is a single path component.**
    Identity comes from a `.claude.json` that containers write, so it is
    untrusted: an unsanitized organization carrying `/` would let a slot path
    escape the store. Leading dots are stripped as hygiene — a slot file is not
    meant to be hidden — though `Path.glob` would still list one.
    """
    email = _SLUG_UNSAFE.sub("-", identity.email.strip().lower())
    slug = email
    if identity.org_uuid:
        org = _SLUG_UNSAFE.sub("-", identity.org_uuid.strip().lower())[:8]
        slug = f"{email}#{org}"
    return slug.lstrip(".") or "unnamed"


_UNKNOWN_PREFIX = "unknown-"


def is_unidentified(name: str) -> bool:
    """Whether a slot name says nothing about which account it holds.

    True for the two emailless shapes: `unknown_slot_name`'s output and
    `LIVE_UNIDENTIFIED`. One definition, because `Slot.email` and the CLI's
    warning have to agree on what "unidentified" means — a name that reads as
    identified but warns, or the reverse, is worse than either.
    """
    derived = name.split(DISAMBIGUATOR, 1)[0]
    return derived == LIVE_UNIDENTIFIED or derived.startswith(_UNKNOWN_PREFIX)


def unknown_slot_name(when: datetime) -> str:
    """Name for parking a credential whose account cannot be identified.

    Self-healing rather than blocking: once that account is activated and used,
    its config home carries an identity, so the *next* park writes the real
    name.
    """
    return f"{_UNKNOWN_PREFIX}{when.strftime('%Y%m%d-%H%M%S')}"


@dataclass(frozen=True)
class Member:
    """One repo sharing a holder, and the config home whose identity it owns."""

    container_prefix: str
    config_home: Path


@dataclass(frozen=True)
class LiveAccount:
    """The holder's live login: an account, and the record that names it.

    The identity and the record come from the *same* read, which is why they
    are one object: the name a park writes and the record it stores must
    describe the same account, and two separate reads could land on two
    different files.
    """

    identity: Identity
    record: dict[str, Any]


@dataclass(frozen=True)
class AgentSession:
    """One agent session as the agent itself recorded it.

    Read from a file the agent writes on its own, so nothing here is known to
    be live, or to be any particular container's, until `agent_status`
    matches `(pid, proc_start)` against a real process. `pid` is the pid in
    the agent's own pid namespace (the container's), and `proc_start` is
    proc(5) field 22 of that process, in clock ticks since boot.

    `state` is kept raw: `waiting`, `busy` and `idle` are the values seen so
    far, and an unknown one is still worth showing. `since` is the last state
    change, tz-aware UTC. `updated_at` is milliseconds and serves only to pick
    between two files claiming one process. `session_id` names the session's
    transcript. It is text the container wrote: validate it before using it as
    part of a path (`claude_activity.locate` does).
    """

    agent: str
    pid: int
    proc_start: int
    state: str
    waiting_for: str | None
    since: datetime | None
    updated_at: int | None
    session_id: str | None = None
    profile: str | None = None
    runner: str | None = None
    quota_grant: str | None = None


RECENT_EVENTS = 20
"""How many recent tool calls / messages an `AgentActivity` carries at most."""


@dataclass(frozen=True)
class ActivityEvent:
    """One recent step of an agent session: a tool call or a message it wrote.

    Plain text, untrusted, already one line; renderers escape it.
    """

    kind: Literal["tool", "message"]
    text: str
    at: datetime | None = None
    """When the transcript recorded the step (UTC); None when it carried no valid time."""


type ApiErrorKind = Literal["quota", "rate_limit", "auth", "overloaded", "other"]


@dataclass(frozen=True)
class AgentApiError:
    """The API error a session's latest turn ended in, after the agent gave up retrying.

    `detail` is a cleaned, capped one-line
    summary, never the raw response body. `key` identifies the error record,
    so one episode is reported once.
    """

    kind: ApiErrorKind
    at: datetime | None
    status: int | None
    detail: str
    resets_at: datetime | None = None
    key: str = ""

    def resets_text(self) -> str | None:
        """The reset time as people read it (`2026-11-24 03:39 UTC`), or None."""
        if self.resets_at is None:
            return None
        return self.resets_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


@dataclass(frozen=True)
class Compaction:
    """Evidence that an agent finished a manual compaction of its session."""

    at: datetime
    post_tokens: int | None
    window: int | None


@dataclass(frozen=True)
class SubmittedCompaction:
    """What an agent's own records say about a compaction command that JailBee typed."""

    # `completed` and `failed` need the command's own echo; `foreign` is a compaction by
    # someone else.
    state: Literal["pending", "completed", "failed", "foreign"]
    compaction: Compaction | None = None
    # Input or a turn that came after the command; it stays set once that turn is over.
    newer_work: str | None = None
    # Something was entered that may or may not turn out to be newer work.
    unclear: str | None = None
    # What the agent said about a command that `failed`.
    failure: str | None = None
    # When the command that `completed` or `failed` was entered, by its echo.
    typed_at: datetime | None = None


@dataclass(frozen=True)
class CommandShell:
    """A shell in which the agent runs a command or a Monitor."""

    task: str | None
    """The task that its output goes to; None where that names none, as for a Monitor."""
    waiter: bool = False
    """All that runs in it is an inbox waiter; what follows it is not known."""


@dataclass(frozen=True)
class CompactPrompt:
    """Whether an agent's main prompt can take a compaction, by the agent's own records."""

    # Why not, naming what is in the way; None when it can.
    blocker: str | None
    # Subagents go on running, so the session is to report itself busy at this prompt.
    busy: bool = False


@dataclass(frozen=True)
class Screen:
    """What an agent's pane shows: tmux's capture with its colours, and the cursor in it."""

    text: str
    cursor_x: int
    cursor_y: int
    cursor_visible: bool


type TurnState = Literal["open", "ended", "superseded", "compacted", "unproven"]


@dataclass(frozen=True)
class OfferedTurn:
    """What became of the turn in which an agent sent a checkpoint.

    Only `ended` allows an action. `open` and `unproven` can still become
    `ended`; `superseded` (newer work) and `compacted` are final.
    """

    state: TurnState
    detail: str = ""
    # No record explains a session that is still busy now. It may be compacting:
    # that leaves no record until it ends.
    may_compact: bool = False


@dataclass(frozen=True)
class AgentActivity:
    """What one live agent session is doing, from what the agent itself wrote.

    Plain text, untrusted; `None` means unknown, never rendered as 0.
    Renderers escape before it reaches Rich or HTML.
    """

    last_tool: str | None
    last_message: str | None
    """The latest text the agent wrote, line breaks kept (it is usually Markdown)."""
    subagents: int | None = None
    shells: int | None = None
    modified: float | None = None
    state: str | None = None
    since: datetime | None = None
    last_event_at: datetime | None = None
    """Latest validated real-event time (UTC), independent of state age and file mtime."""
    recent: tuple[ActivityEvent, ...] = ()
    """Up to `RECENT_EVENTS` steps, oldest first; `()` for an agent whose adapter reads none."""
    background_clear: bool | None = None
    """Positive adapter evidence of no background agents, not an mtime estimate."""
    context_tokens: int | None = None
    """Latest main-session context size, or None when usage is unknown."""
    context_window: int | None = None
    fresh_tokens: int | None = None
    cache_read_tokens: int | None = None
    question_source: str | None = None
    question_title: str | None = None
    questions_known: bool = False
    api_error: AgentApiError | None = None
    """The API error the latest turn ended in, while no progress followed it;
    None for an agent whose adapter does not detect them."""
    model: str | None = None
    """The model id of the latest real reply; None when unknown (TTL falls back)."""
    cache_write_ttl_seconds: float | None = None
    """Cache TTL the latest cache-writing turn recorded (300 or 3600); None when none did."""
    first_model: str | None = None
    """The first main-session response model, when its transcript prefix is readable."""
    session_title: str = ""
    session_title_is_fallback: bool = True


@dataclass(frozen=True)
class ActivityPaths:
    """Paths to the agent's transcript files."""

    transcript: Path
    subagents: Path


@dataclass(frozen=True)
class PoolChange:
    """What one pool operation did, for the CLI to report."""

    parked_as: str | None
    activated: str | None
    updated: list[str]
    """Members whose recorded account now agrees with the holder.

    "Updated" rather than "cleared": an activation *writes* the record the slot
    was carrying (see `ACCOUNT_RECORD_KEY`), and only a `park` — or a slot with
    no record — deletes it. Both leave the member correct, which is the fact the
    CLI reports.
    """
    not_updated: list[str]
    """Members still naming the previous account, unreadable ones included."""
    live_sessions: list[str]


def account_display_labels(accounts: list[tuple[str, str]]) -> list[str]:
    """Shorten identifiers, disambiguating distinct accounts within each agent."""
    labels = []
    for agent, account in accounts:
        peers = {other for kind, other in accounts if kind == agent and other != account}
        if "@" not in account:
            labels.append(account)
            continue
        email = account.partition("#")[0]
        local = email.partition("@")[0]
        if not any(other.partition("@")[0] == local for other in peers):
            labels.append(local)
        elif not any(other.partition("#")[0] == email for other in peers) or "#" not in account:
            labels.append(email)
        else:
            organisation = account.partition("#")[2]
            organisations = {
                other.partition("#")[2] for other in peers if other.partition("#")[0] == email
            }
            length = min(8, len(organisation))
            while length < len(organisation) and any(
                other.startswith(organisation[:length]) for other in organisations
            ):
                length += 1
            labels.append(f"{email}#{organisation[:length]}")
    return labels
