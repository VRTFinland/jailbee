"""Agent-agnostic transcript reading: the normalised model and the source protocol.

An agent writes its sessions somewhere under its config home, in its own
format. A `TranscriptSource` knows one agent's format and turns it into the
entries below, so a dashboard renders every agent's session the same way. A
new agent is a new source module that calls `register`, not a change here.

Standard library only: the terminal dashboard reads transcripts too, and must
not need the web dashboard to do so.
"""

from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Sequence
    from datetime import datetime
    from pathlib import Path


@dataclass(frozen=True)
class ImageRef:
    offset: int
    block: int
    media_type: str
    size: int
    digest: str
    nested: int | None = None


@dataclass(frozen=True, kw_only=True)
class UserMessage:
    """What the person typed (not tool results, not injected meta text)."""

    id: str
    """Stable across reads: the same record always gets the same id, whether it
    was read whole or incrementally."""
    timestamp: datetime | None
    text: str
    image: ImageRef | None = None
    meta: bool = False
    """The agent wrote this into the person's turn (a compaction summary or an
    interruption notice), so it is shown as context and never becomes a session
    title."""
    kind: Literal["user"] = "user"


@dataclass(frozen=True, kw_only=True)
class QueuedMessage:
    """A human prompt still waiting; incremental reads retire it with `removed`.

    IDs use the enqueue's byte offset because Claude's enqueue has no UUID.
    Whole reads contain only pending items, after the ordinary timeline entries.
    """

    id: str
    timestamp: datetime | None
    text: str
    removed: bool = False
    kind: Literal["queued"] = "queued"


@dataclass(frozen=True, kw_only=True)
class AssistantText:
    """A text block the agent answered with, and the model that wrote it."""

    id: str
    timestamp: datetime | None
    text: str
    model: str | None
    kind: Literal["assistant"] = "assistant"
    message_id: str | None = None
    """Original assistant record shared by its text, thinking and tool blocks."""


@dataclass(frozen=True, kw_only=True)
class Thinking:
    """A thinking block. `text` is empty when the agent stored it redacted."""

    id: str
    timestamp: datetime | None
    text: str
    model: str | None
    kind: Literal["thinking"] = "thinking"
    message_id: str | None = None


@dataclass(frozen=True, kw_only=True)
class ToolCall:
    """A tool the agent called. `call_id` links it to its `ToolResult`."""

    id: str
    timestamp: datetime | None
    call_id: str
    name: str
    summary: str
    """One line: the tool name and the argument that says what the call is about."""
    input: dict[str, object] = field(default_factory=dict)
    model: str | None = None
    kind: Literal["tool_call"] = "tool_call"
    message_id: str | None = None


@dataclass(frozen=True, kw_only=True)
class ToolResult:
    """What a tool returned, cut to the source's limit."""

    id: str
    timestamp: datetime | None
    call_id: str
    """The `ToolCall.call_id` this result answers."""
    text: str
    truncated: bool = False
    full_length: int = 0
    """Length of the untruncated text, in characters."""
    is_error: bool = False
    images: tuple[ImageRef, ...] = ()
    context: str = ""
    """Agent context Claude Code appended to the result (``<system-reminder>``
    blocks), kept apart from ``text``; cut to the same limit."""
    kind: Literal["tool_result"] = "tool_result"


@dataclass(frozen=True, kw_only=True)
class SubagentRef:
    """A subagent the session started; `agent_id` opens its transcript."""

    id: str
    timestamp: datetime | None
    call_id: str
    """The `ToolCall.call_id` that started the subagent."""
    agent_id: str
    agent_type: str | None = None
    description: str | None = None
    kind: Literal["subagent"] = "subagent"


@dataclass(frozen=True, kw_only=True)
class SubagentActivity:
    """A linkable subagent running now or finished in the current turn."""

    agent_id: str
    agent_type: str
    description: str
    started_at: datetime
    ended_at: datetime | None = None


@runtime_checkable
class SubagentActivitySource(Protocol):
    """An optional transcript source capability, for main transcripts only."""

    def subagent_activity(self, path: Path) -> tuple[SubagentActivity, ...]: ...


ShellKind = Literal["background", "monitor", "foreground"]
ShellOutcome = Literal["completed", "failed", "killed", "ended"]


@dataclass(frozen=True, kw_only=True)
class ShellActivity:
    """A shell running now or finished in the current turn: a background
    command, a monitor, or a foreground command still waiting for its result."""

    task_id: str
    """The background task id when there is one, otherwise the tool-use id."""
    tool_use_id: str
    kind: ShellKind
    description: str
    command: str
    started_at: datetime
    ended_at: datetime | None = None
    outcome: ShellOutcome | None = None
    exit_code: int | None = None


@runtime_checkable
class ShellActivitySource(Protocol):
    """An optional transcript source capability, for main transcripts only."""

    def shell_activity(self, path: Path) -> tuple[ShellActivity, ...]: ...


@dataclass(frozen=True, kw_only=True)
class Compaction:
    """A context boundary, not the synthetic prompt that follows it."""

    id: str
    timestamp: datetime | None
    trigger: str | None = None
    pre_tokens: int | None = None
    post_tokens: int | None = None
    kind: Literal["compaction"] = "compaction"


Entry = (
    QueuedMessage
    | UserMessage
    | AssistantText
    | Thinking
    | ToolCall
    | ToolResult
    | SubagentRef
    | Compaction
)


@dataclass(frozen=True)
class ReadResult:
    """Entries read from a transcript and where the next read starts."""

    entries: tuple[Entry, ...]
    offset: int
    """Byte offset just past the last complete line consumed. A partial trailing
    line is not consumed: the next read from `offset` picks it up."""
    start: int = 0
    """Byte offset the read began at. A `read_from` normally starts at the
    offset asked for, but restarts at 0 when the file was replaced by a shorter
    one, so a caller extending earlier entries checks this first."""


@dataclass(frozen=True)
class SessionFiles:
    """A session's transcript and its subagents' transcripts, by agent id."""

    transcript: Path
    subagents: dict[str, Path] = field(default_factory=dict)


def session_display_title(
    agent: str, profile: str | None, title: str = "", *, fallback: bool = True
) -> str:
    """Use recorded launch metadata only for the generic agent label."""
    default = f"{agent.capitalize()} session"
    if not title or (fallback and title == default):
        return f"{(profile or agent).capitalize()} session"
    return title


_GENERIC_TITLE_RE = re.compile(r"[\w-]+ session")


def is_generic_title(title: str, *, fallback: bool) -> bool:
    """Whether ``title`` is only the "<Agent or profile> session" label, which identifies no work.

    A two-word first prompt of that form counts too: it says no more than the label.
    """
    return not title or (fallback and _GENERIC_TITLE_RE.fullmatch(title) is not None)


@dataclass(frozen=True)
class SessionInfo:
    """One session as a list shows it."""

    session_id: str
    path: Path
    title: str
    """The agent's title, the first typed prompt, or the agent's session label."""
    started: datetime | None
    last_activity: datetime | None
    models: tuple[str, ...]
    """Every model that answered, in first-use order."""
    cwd: str | None = None
    """The directory the session started in, from its first record naming one."""
    title_is_fallback: bool = False
    git_branch: str | None = None
    """The git branch checked out where the session started (that same record's),
    None when it named none. With ``cwd`` and ``started``, what attributes a
    session to a container nobody saw it run in."""


SESSION_INFO_FORMAT = 4
"""Bump when what a source derives for a `SessionInfo` changes (how the title
is chosen, which models are named, which fields are kept), so infos a
`SessionInfoStore` kept from an older reader are read again instead of served."""

Stamp = tuple[int, int]
"""A transcript file's ``(size, mtime_ns)``: while it is unchanged, so is its info."""


class SessionInfoStore(Protocol):
    """Where a `SessionInfoCache` keeps its entries beyond the process (a database)."""

    def load_dir(self, directory: Path) -> dict[Path, tuple[Stamp, SessionInfo]]:
        """The stored infos of the transcripts directly in `directory`, by path,
        with the stamp each was read at. Never raises."""
        ...

    def prune_missing(self) -> None:
        """Forget every stored info whose transcript no longer exists (or may
        not be looked at), and any an older reader stored. Never raises."""
        ...

    def save(self, entries: Sequence[tuple[Path, Stamp, SessionInfo]]) -> bool:
        """Remember these infos, all at once; False when they were not stored.
        Never raises."""
        ...


class SessionInfoCache:
    """Remembers `SessionInfo` by the file's path, size and mtime.

    Listing reads every transcript; a long-lived caller (the web server) passes
    one cache so only a file that grew or was rewritten is read again. With a
    `store`, what was read survives a restart: a transcript directory's stored
    entries are loaded on the first use of a file in it (so the first listing
    of one repository loads no other's), and what was read since is written
    back by `flush` (one write per listing, not per file). `prune` drops the
    entries of deleted transcripts; a long-lived caller runs it off the
    request path. Owned by the caller, never a module
    global. Safe to share between threads.
    """

    def __init__(self, store: SessionInfoStore | None = None) -> None:
        self._entries: dict[Path, tuple[Stamp, SessionInfo | None]] = {}
        self._store = store
        self._loaded: set[Path] = set()
        self._unsaved: dict[Path, tuple[Stamp, SessionInfo]] = {}
        self._lock = threading.Lock()

    def get(
        self, path: Path, load: Callable[[], SessionInfo | None], stamp: Stamp | None
    ) -> SessionInfo | None:
        """`load()`'s result, reused while `stamp` (size, mtime_ns) is unchanged."""
        if stamp is None:
            return load()
        self._load_dir(path.parent)
        hit = self._entries.get(path)
        if hit is not None and hit[0] == stamp:
            return hit[1]
        info = load()
        with self._lock:
            self._entries[path] = (stamp, info)
            if info is not None and self._store is not None:
                self._unsaved[path] = (stamp, info)
        return info

    def flush(self) -> None:
        """Write what was read since the last flush to the store."""
        if self._store is None:
            return
        with self._lock:
            unsaved, self._unsaved = self._unsaved, {}
        if not unsaved:
            return
        if not self._store.save([(path, stamp, info) for path, (stamp, info) in unsaved.items()]):
            with self._lock:  # kept for the next flush; anything newer wins
                self._unsaved = {**unsaved, **self._unsaved}

    def prune(self) -> None:
        """Forget the entries of transcripts that no longer exist, here and in
        the store. Stats every remembered file: not for a request path."""
        with self._lock:
            paths = list(self._entries)
        gone = [path for path in paths if not os.path.exists(path)]
        with self._lock:
            for path in gone:
                self._entries.pop(path, None)
                self._unsaved.pop(path, None)
        if self._store is not None:
            self._store.prune_missing()

    def _load_dir(self, directory: Path) -> None:
        if self._store is None or directory in self._loaded:
            return
        with self._lock:
            if directory in self._loaded:
                return
            for path, entry in self._store.load_dir(directory).items():
                self._entries.setdefault(path, entry)
            self._loaded.add(directory)


@runtime_checkable
class TranscriptSource(Protocol):
    """One agent's transcript format.

    Every operation degrades to "nothing" on an unexpected shape or an
    unreadable file; a malformed line is skipped, never raised.
    """

    name: str
    """The agent name this source is registered under."""

    def locate(self, config_home: Path, session_id: str) -> SessionFiles | None:
        """A session's transcript and subagent transcripts, or None."""
        ...

    def list_sessions(
        self,
        config_home: Path,
        cache: SessionInfoCache | None = None,
        cwds: Collection[str] | None = None,
    ) -> list[SessionInfo]:
        """Every session under `config_home`, newest activity first.

        With a `cache`, a transcript unchanged since the last call is not read.
        With `cwds`, only sessions started in one of those directories (or
        below one) are listed, and no other transcript is read."""
        ...

    def session_info(
        self, session_id: str, path: Path, cache: SessionInfoCache | None = None
    ) -> SessionInfo | None:
        """One session's list row, from the transcript `locate` found."""
        ...

    def subagent_transcript(self, config_home: Path, session_id: str, agent_id: str) -> Path | None:
        """The transcript a `SubagentRef.agent_id` names, or None."""
        ...

    def read(self, path: Path) -> ReadResult:
        """Every complete entry in a transcript."""
        ...

    def read_from(self, path: Path, offset: int) -> ReadResult:
        """The entries written since `offset`, and the offset to read from next."""
        ...


SOURCES: dict[str, TranscriptSource] = {}
"""Agent name → source. Populated by each source module at import time."""


def register(source: TranscriptSource, *names: str) -> None:
    """Register `source` under its own name and any `names` that share its format."""
    for name in (source.name, *names):
        SOURCES[name] = source


_MODULES = {"claude-jb": "claude"}
"""Agent names whose source lives in a module named differently."""


def get_source(name: str) -> TranscriptSource:
    """The source for agent `name`, importing the module that registers it.

    Imported here rather than at module level so `base` stays free of every
    source's code; an agent with no source raises `KeyError`.
    """
    if name not in SOURCES:
        import importlib

        module = _MODULES.get(name, name)
        try:
            importlib.import_module(f"jailbee.transcripts.{module}")
        except ModuleNotFoundError:
            pass
    return SOURCES[name]
