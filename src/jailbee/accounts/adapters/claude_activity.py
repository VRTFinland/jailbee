"""What a Claude Code session is doing, read from its transcript.

Claude writes `<config home>/projects/<encoded cwd>/<sessionId>.jsonl`, one
JSON record per line, and a `<sessionId>/subagents/agent-*.jsonl` per subagent
next to it. Undocumented, internal format (observed on 2.1.291): every
unexpected shape degrades to "nothing", never to an exception. The files are
written from inside a container, so they are read bounded and without
following links.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from jailbee import claude_statusline
from jailbee.accounts.models import (
    RECENT_EVENTS,
    ActivityEvent,
    ActivityPaths,
    AgentActivity,
    AgentApiError,
    ApiErrorKind,
    Compaction,
)

TAIL_BYTES = 64 * 1024
# A compact summary and restored file attachments can span several normal tails.
COMPACTION_TAIL_BYTES = 1024 * 1024
MESSAGE_CHARS = 200
LAST_MESSAGE_CHARS = 3000
"""The latest message's own cap: the details panel renders it in full, as
Markdown, so its line breaks are kept. History entries keep `MESSAGE_CHARS`
and one line."""
ARG_CHARS = 80
SUBAGENT_FRESH_SECONDS = 30.0
"""A subagent file modified within this window counts as running. An estimate:
no record says a subagent finished, and one thinking for longer than this
with no output is missed."""

PROJECTS_DIRNAME = "projects"
SUBAGENTS_DIRNAME = "subagents"
WORKFLOWS_DIRNAME = "workflows"
"""Under `subagents/`: one `wf_*` directory of agent transcripts per Workflow run."""

SESSION_ID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)

_TOOL_ARGS = {
    "Bash": "command",
    "Read": "file_path",
    "Edit": "file_path",
    "MultiEdit": "file_path",
    "Write": "file_path",
    "NotebookEdit": "notebook_path",
    "Grep": "pattern",
    "Glob": "pattern",
    "WebFetch": "url",
    "WebSearch": "query",
    "Agent": "description",
    "Task": "description",
    "Skill": "skill",
}
"""Which input field says what a tool call is about."""


def recorded_window(config_home: Path, session_id: str | None) -> int | None:
    """The window Claude last told JailBee's statusline for this session, or None.

    Written from inside a container (`claude_statusline.record`), so it is read
    bounded, without following links, and validated.
    """
    if session_id is None:
        return None
    path = claude_statusline.window_path(config_home, session_id)
    if path is None:
        return None
    raw = read_tail(path, 4096)
    try:
        data = json.loads(raw) if raw else None
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    return claude_statusline.parse_window(data.get("context_window_size"))


def context_window(
    tokens: int | None, args: tuple[str, ...] | None, recorded: int | None = None
) -> int | None:
    """Claude's window: what it reported (`recorded`), else inferred.

    A recorded window smaller than the observed usage is stale (the session
    switched model since) and is ignored. Without one, the window is inferred
    from the observed size or readable launch arguments.
    """
    if tokens is None:
        return None
    if recorded is not None and recorded >= tokens:
        return recorded
    if tokens > 200_000:
        return 1_000_000
    if args is None:
        return None
    models = [arg.partition("=")[2] for arg in args if arg.startswith("--model=")]
    models += [args[i + 1] for i, arg in enumerate(args[:-1]) if arg == "--model"]
    return 1_000_000 if any(model.lower().endswith("[1m]") for model in models) else 200_000


def one_line(text: str, limit: int) -> str:
    """Whitespace collapsed, printable characters only, cut to `limit` with `…`.

    Reads a growing prefix of `text` until the result is decided: a tool's
    argument can be megabytes, the summary a few dozen characters. A prefix's
    result is a prefix of the whole text's, so once it is longer than `limit`
    the cut is the same.
    """
    size = max(4 * limit, 256)
    while True:
        part = text[:size]
        flat = "".join(ch for ch in " ".join(part.split()) if ch.isprintable())
        if len(flat) > limit:
            return flat[: limit - 1] + "…"
        if size >= len(text):
            return flat
        size *= 2


def _lines(text: str, limit: int) -> str:
    """`text` with its line breaks, printable characters only, cut to `limit` with `…`.

    Trailing whitespace goes from each line, runs of blank lines become one and
    the text is stripped. Tabs become spaces: Markdown indents with either.
    """
    kept: list[str] = []
    for raw in text.replace("\t", "    ").splitlines():
        line = "".join(ch for ch in raw if ch.isprintable()).rstrip()
        if line or (kept and kept[-1]):
            kept.append(line)
    flat = "\n".join(kept).strip()
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def read_tail(path: Path, limit: int = TAIL_BYTES) -> bytes | None:
    """The last `limit` bytes of a regular file, from a whole line on.

    None for anything but a regular file: a missing file, a symlink (not
    followed) or a FIFO (opened non-blocking, then refused), because the file
    is written from a container and a blocking open would hang the refresh.
    When the cut lands inside a line, that partial first line is dropped.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None
        start = max(0, info.st_size - limit)
        boundary = os.pread(fd, 1, start - 1) if start else b"\n"
        os.lseek(fd, start, os.SEEK_SET)
        chunks: list[bytes] = []
        size = 0
        while size < limit:
            chunk = os.read(fd, limit - size)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
    except OSError:
        return None
    finally:
        os.close(fd)
    data = b"".join(chunks)
    if start > 0 and boundary != b"\n":
        _, newline, data = data.partition(b"\n")
        if not newline:
            return b""
    return data


def first_response_model(path: Path) -> str | None:
    """Read a bounded prefix; never mistake a later tail model for the first."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        raw = os.read(fd, TAIL_BYTES)
    except OSError:
        return None
    finally:
        os.close(fd)
    # Ignore a potentially incomplete final line.
    raw = raw.rpartition(b"\n")[0]
    for line in raw.splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            return None
        if not isinstance(record, dict):
            continue
        message = record.get("message")
        if (
            record.get("type") == "assistant"
            and not record.get("isSidechain")
            and record.get("isApiErrorMessage") is not True
            and isinstance(message, dict)
            and isinstance(named := message.get("model"), str)
            and named != SYNTHETIC_MODEL
            and 0 < len(named) <= MODEL_ID_CHARS
        ):
            return named
    return None


def tool_summary(block: dict[str, object]) -> str | None:
    name = block.get("name")
    if not isinstance(name, str):
        return None
    shown = one_line(name, ARG_CHARS)
    if not shown:
        return None
    key = _TOOL_ARGS.get(name)
    tool_input = block.get("input")
    if key is not None and isinstance(tool_input, dict):
        argument = tool_input.get(key)
        if isinstance(argument, str):
            text = one_line(argument, ARG_CHARS)
            if text:
                return f"{shown}  {text}"
    return shown


@dataclass(frozen=True)
class TailActivity:
    """What the tail of a transcript says the session last did."""

    last_tool: str | None = None
    last_message: str | None = None
    last_event_at: datetime | None = None
    recent: tuple[ActivityEvent, ...] = ()
    """Up to `RECENT_EVENTS` tool calls and messages, oldest first."""
    api_error: AgentApiError | None = None
    """The API error the latest turn ended in, unless real progress followed it."""
    context_tokens: int | None = None
    question_source: str | None = None
    question_title: str | None = None
    questions_known: bool = False
    model: str | None = None
    """The model of the latest main-session reply a real model produced."""
    cache_write_ttl_seconds: float | None = None
    """TTL of the latest main-session turn that wrote prompt-cache entries."""


MODEL_ID_CHARS = 120
"""Longest model id believed; the transcript is untrusted."""


CACHE_TTL_5M_SECONDS = 300.0
CACHE_TTL_1H_SECONDS = 3600.0


def _cache_write_ttl(usage: object) -> float | None:
    """The TTL a turn's usage says its cache entries were written with.

    `usage.cache_creation` splits the written tokens by TTL; 1 hour wins when
    both are present, and None when nothing was written or the data is malformed.
    """
    if not isinstance(usage, dict) or not isinstance(written := usage.get("cache_creation"), dict):
        return None

    def wrote(key: str) -> bool:
        value = written.get(key)
        return type(value) is int and value > 0

    if wrote("ephemeral_1h_input_tokens"):
        return CACHE_TTL_1H_SECONDS
    if wrote("ephemeral_5m_input_tokens"):
        return CACHE_TTL_5M_SECONDS
    return None


def _records(raw: bytes) -> list[dict[str, Any]]:
    """The JSON object lines of a transcript tail, oldest first; others skipped."""
    records = []
    for line in raw.splitlines():
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def _questions(records: list[dict[str, Any]]) -> tuple[bool, str | None, str | None]:
    from jailbee.transcripts.markup import is_interruption, prompt_text
    from jailbee.transcripts.questions import question_title

    known = False
    source: str | None = None
    title: str | None = None
    for record in records:
        if not isinstance(message := record.get("message"), dict):
            continue
        content = message.get("content")
        texts = (
            [content]
            if isinstance(content, str)
            else [
                block["text"]
                for block in content
                if isinstance(block, dict)
                and block.get("type") == "text"
                and isinstance(block.get("text"), str)
            ]
            if isinstance(content, list)
            else []
        )
        if record.get("type") == "user":
            if (
                not record.get("isMeta")
                and not record.get("isCompactSummary")
                and any(prompt_text(text) and not is_interruption(text) for text in texts)
            ):
                known, source, title = True, None, None
        elif record.get("type") == "assistant" and not record.get("isSidechain"):
            found = question_title("\n".join(texts))
            identity = message.get("id") or record.get("uuid")
            if found and isinstance(identity, str):
                known, source, title = True, identity, found
    return known, source, title


def parse_tail(raw: bytes, *, now: float | None = None) -> TailActivity:
    """The latest tool call, the latest assistant text and the recent events.

    The latest tool and text may come from different records. Only
    `assistant` records supply display text; assistant text/thinking/tool calls
    and user tool results supply event timestamps. Prompts and metadata are ignored. One
    pass over the same buffer: events are collected newest first and returned
    in chronological order.
    """
    last_tool: str | None = None
    last_message: str | None = None
    newest_first: list[ActivityEvent] = []
    last_event_at: datetime | None = None
    api_error: AgentApiError | None = None
    context_tokens: int | None = None
    context_seen = False
    model: str | None = None
    cache_ttl: float | None = None
    settled = False  # The newest error record or real-model reply has been seen.
    records = _records(raw)  # parsed once, shared with the question scan
    for record in reversed(records):
        if record.get("type") not in ("assistant", "user"):
            continue
        failed = record["type"] == "assistant" and record.get("isApiErrorMessage") is True
        if not settled:
            if failed:
                api_error = classify_api_error(record, now=now)
                settled = True
            elif _real_reply(record):
                settled = True
        message = record.get("message")
        if (
            not context_seen
            and record["type"] == "assistant"
            and not record.get("isSidechain")
            and not failed
            and isinstance(message, dict)
            and message.get("model") != SYNTHETIC_MODEL
        ):
            context_seen = True
            usage = message.get("usage") if isinstance(message, dict) else None
            if isinstance(usage, dict):
                values = [
                    usage.get(k)
                    for k in (
                        "input_tokens",
                        "cache_creation_input_tokens",
                        "cache_read_input_tokens",
                    )
                ]
                valid = [value for value in values if type(value) is int and value >= 0]
                if len(valid) == len(values):
                    context_tokens = sum(valid, 0)
        if (
            cache_ttl is None
            and record["type"] == "assistant"
            and not record.get("isSidechain")
            and not failed
            and isinstance(message, dict)
            and message.get("model") != SYNTHETIC_MODEL
        ):
            cache_ttl = _cache_write_ttl(message.get("usage"))
        if (
            model is None
            and record["type"] == "assistant"
            and not record.get("isSidechain")
            and not failed
            and isinstance(message, dict)
            and isinstance(named := message.get("model"), str)
            and named != SYNTHETIC_MODEL
            and 0 < len(named) <= MODEL_ID_CHARS
        ):
            model = named
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        kinds = (
            ("text", "thinking", "tool_use") if record["type"] == "assistant" else ("tool_result",)
        )
        date = record_time(record, now)
        if (
            not failed
            and date is not None
            and any(isinstance(block, dict) and block.get("type") in kinds for block in content)
        ):
            if last_event_at is None or date > last_event_at:
                last_event_at = date
        if record["type"] != "assistant":
            continue
        for block in reversed(content):
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            event: ActivityEvent
            if kind == "tool_use":
                tool = tool_summary(block)
                if tool is None:
                    continue
                if last_tool is None:
                    last_tool = tool
                event = ActivityEvent("tool", tool, date)
            elif kind == "text":
                text = block.get("text")
                if not isinstance(text, str):
                    continue
                if last_message is None:
                    last_message = _lines(text, LAST_MESSAGE_CHARS) or None
                short = one_line(text, MESSAGE_CHARS)
                if not short:
                    continue
                event = ActivityEvent("message", short, date)
            else:
                continue
            if len(newest_first) < RECENT_EVENTS:
                newest_first.append(event)
    known, source, title = _questions(records)
    return TailActivity(
        last_tool,
        last_message,
        last_event_at,
        tuple(reversed(newest_first)),
        api_error,
        context_tokens,
        source,
        title,
        known,
        model,
        cache_ttl,
    )


SYNTHETIC_MODEL = "<synthetic>"
"""The model name Claude Code writes on records it made up itself (errors, interrupts)."""
API_ERROR_DETAIL_CHARS = 160
_API_ERROR_SCAN_CHARS = 4096
"""Only the head of an error text is searched: the body is untrusted and unbounded."""
_QUOTA_MARKERS = re.compile(
    r"usage_limit_reached|usage limit|insufficient_quota|quota[ _]exceeded"
    r"|exceeded[^.\n]{0,40}quota|quota[ _]exhausted"
)
"""Real quota signals only: a bare "quota" also appears in 500s ("quota project")."""
_RESETS_AT = re.compile(
    r'"resets_at"\s*:\s*(\d{1,12})\b|usage limit reached\|(\d{1,12})\b', re.IGNORECASE
)
_EMBEDDED_MESSAGE = re.compile(r'"message"\s*:\s*"([^"\\]{1,300})"')
_RESET_WINDOW_SECONDS = 400 * 86400
"""A reset further than this from now is not believed."""


def _real_reply(record: dict[str, object]) -> bool:
    """An assistant record a model actually produced: progress after an error."""
    if record.get("type") != "assistant" or record.get("isApiErrorMessage") is True:
        return False
    message = record.get("message")
    if not isinstance(message, dict) or message.get("model") == SYNTHETIC_MODEL:
        return False
    content = message.get("content")
    return isinstance(content, list) and any(
        isinstance(block, dict) and block.get("type") in ("text", "thinking", "tool_use")
        for block in content
    )


def record_time(record: dict[str, object], now: float | None) -> datetime | None:
    stamp = record.get("timestamp")
    if not isinstance(stamp, str):
        return None
    try:
        parsed = datetime.fromisoformat(stamp)
        if parsed.tzinfo is None or (now is not None and parsed.timestamp() > now):
            return None
        return parsed.astimezone(UTC)
    except (ValueError, OverflowError, OSError):
        return None


def _error_text(record: dict[str, object]) -> str:
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return ""
    parts = [
        block["text"]
        for block in content
        if isinstance(block, dict) and isinstance(block.get("text"), str)
    ]
    return "\n".join(parts)[:_API_ERROR_SCAN_CHARS]


def _resets_at(text: str, now: float | None) -> datetime | None:
    match = _RESETS_AT.search(text)
    if match is None:
        return None
    value = int(match[1] or match[2])
    reference = now if now is not None else datetime.now(UTC).timestamp()
    if abs(value - reference) > _RESET_WINDOW_SECONDS:
        return None
    try:
        return datetime.fromtimestamp(value, UTC)
    except (ValueError, OverflowError, OSError):
        return None


def _error_detail(text: str) -> str:
    """One short line about the error, never the raw response body."""
    embedded = _EMBEDDED_MESSAGE.search(text)
    if embedded is not None:
        summary = embedded[1]
    else:
        summary = next(iter(text.split("{", 1)[0].splitlines()), "")
        summary = summary.removeprefix("API Error:").strip(" ·-:")
    return one_line(summary, API_ERROR_DETAIL_CHARS)


def classify_api_error(record: dict[str, object], *, now: float | None = None) -> AgentApiError:
    """What kind of API error a synthetic `isApiErrorMessage` record reports.

    Tolerant of absent or mistyped fields: an unknown shape is `other`.
    """
    text = _error_text(record)
    raw_status = record.get("apiErrorStatus")
    status = raw_status if type(raw_status) is int and 100 <= raw_status <= 599 else None
    names = " ".join(
        value.lower()
        for value in (record.get("error"), record.get("apiErrorType"))
        if isinstance(value, str)
    )[:200]
    lowered = text.lower()
    resets_at: datetime | None = None
    kind: ApiErrorKind
    if _QUOTA_MARKERS.search(lowered) or _QUOTA_MARKERS.search(names):
        kind = "quota"
        resets_at = _resets_at(text, now)
    elif status == 429 or "rate_limit" in names:
        kind = "rate_limit"
    elif status in (401, 403) or "authentication" in names or "permission" in names:
        kind = "auth"
    elif status in (503, 529) or "overloaded" in names:
        kind = "overloaded"
    else:
        kind = "other"
    at = record_time(record, now)
    uuid = record.get("uuid")
    ident = one_line(uuid, 64) if isinstance(uuid, str) else ""
    if at is None and not ident:
        # Nothing names the record: its content does, so another error is another episode.
        digest = hashlib.sha256(json.dumps(record, sort_keys=True, default=str).encode())
        ident = f"sha256:{digest.hexdigest()[:32]}"
    return AgentApiError(
        kind=kind,
        at=at,
        status=status,
        detail=_error_detail(text),
        resets_at=resets_at,
        key=f"{at.isoformat() if at is not None else ''}|{ident}",
    )


def project_mismatch(paths: ActivityPaths, repo_dir: str) -> bool:
    """Whether Claude stores this transcript outside the launch project's directory."""
    # Claude replaces each non-ASCII-alphanumeric character with a hyphen.
    project = re.sub(r"[^a-zA-Z0-9]", "-", os.path.normpath(repo_dir))
    return paths.transcript.parent.name != project


def locate(config_home: Path, session_id: str | None) -> ActivityPaths | None:
    """Where a session's transcript and subagent files are, or None.

    `session_id` came from a file the container wrote, so it is accepted only
    as a UUID: no separator or `..` can reach the path. `projects/` is shared
    by every container of the repo, so the transcript is found by its UUID
    name in whichever project directory holds it; a symlinked project
    directory is skipped.
    """
    if session_id is None or SESSION_ID.fullmatch(session_id) is None:
        return None
    try:
        projects = sorted((config_home / PROJECTS_DIRNAME).iterdir())
    except OSError:
        return None
    for project in projects:
        if project.is_symlink():
            continue
        transcript = project / f"{session_id}.jsonl"
        if transcript.exists():
            return ActivityPaths(transcript, project / session_id / SUBAGENTS_DIRNAME)
    return None


def count_fresh_subagents(
    directory: Path, now: float, window: float = SUBAGENT_FRESH_SECONDS
) -> int | None:
    """How many `agent-*.jsonl` files under `directory` changed within `window`.

    A missing directory is 0 (it exists only once a subagent was started);
    any other failure is None (unknown). Symlinks are not counted.
    """
    try:
        entries = list(os.scandir(directory))
    except FileNotFoundError:
        return 0
    except OSError:
        return None
    count = 0
    for entry in entries:
        if not (entry.name.startswith("agent-") and entry.name.endswith(".jsonl")):
            continue
        try:
            info = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        if stat.S_ISREG(info.st_mode) and info.st_mtime >= now - window:
            count += 1
    return count


TURN_COUNT_SINCE = (2, 1, 160)
"""The oldest Claude Code version seen writing `pendingBackgroundAgentCount`.

The field is omitted at zero, so a turn end from an older or unversioned
writer cannot tell zero from not counted."""


def _counts_background(version: object) -> bool:
    match = re.match(r"(\d+)\.(\d+)\.(\d+)", version) if isinstance(version, str) else None
    return match is not None and tuple(map(int, match.groups())) >= TURN_COUNT_SINCE


TRAILING_METADATA_TYPES = frozenset(
    {
        "last-prompt",
        "ai-title",
        "cost-state",
        "bridge-session",
        "mode",
        "atis-latch",
        "permission-mode",
        "session-owner",
        "artifact-comment-monitor",
        "artifact-autoreact-ledger",
        "tools-used",
        "custom-title",
        "agent-name",
        "continued-in",
        "history-suppression",
        "frame-link",
        "api-request-route",
        "system/away_summary",
        "system/bridge_status",
        "system/informational",
        "system/local_command",
    }
)
"""Session metadata seen after a turn end in idle sessions, as `type` or
`type/subtype`.

Anything else after a turn end may start a new turn (`attachment`,
`queue-operation` or `api-request` records precede its `user` record by
seconds), so it makes the turn end unknown. A metadata type a newer Claude
Code adds therefore makes the gate refuse until it is listed here."""


def record_kind(record: dict[str, object]) -> str:
    kind = record.get("type")
    subtype = record.get("subtype")
    return f"{kind}/{subtype}" if kind == "system" else str(kind)


BACKGROUND_AGENTS = "pendingBackgroundAgentCount"
PENDING_COUNT = re.compile(r"pending[A-Za-z]*Count")
"""A turn end's count of background work still running, e.g.
`pendingBackgroundAgentCount` or `pendingWorkflowCount`."""


def _manual_boundary(record: dict[str, object]) -> bool:
    metadata = record.get("compactMetadata")
    return (
        record_kind(record) == "system/compact_boundary"
        and record.get("isSidechain") is False
        and isinstance(metadata, dict)
        and metadata.get("trigger") == "manual"
    )


COMPACT_COMMAND_PREFIXES = (
    "<local-command-caveat>",
    "<command-name>/compact</command-name>",
    "<local-command-stdout>",
)


def user_content(record: dict[str, object]) -> str | None:
    message = record.get("message")
    if (
        record.get("type") == "user"
        and isinstance(message, dict)
        and message.get("role") == "user"
        and isinstance(content := message.get("content"), str)
    ):
        return content
    return None


def _compact_command_echo(
    caveat: dict[str, object], command: dict[str, object], stdout: dict[str, object]
) -> bool:
    prompt = command.get("promptId")
    session = command.get("sessionId")
    if (
        caveat.get("isMeta") is not True
        or not isinstance(prompt, str)
        or not isinstance(session, str)
    ):
        return False
    if not isinstance(parent := caveat.get("parentUuid"), str):
        return False
    for record, prefix in zip((caveat, command, stdout), COMPACT_COMMAND_PREFIXES, strict=True):
        content = user_content(record)
        if (
            content is None
            or not content.startswith(prefix)
            or record.get("promptId") != prompt
            or record.get("sessionId") != session
            or record.get("isSidechain") is not False
            or record.get("parentUuid") != parent
            or not isinstance(record.get("uuid"), str)
        ):
            return False
        parent = record["uuid"]
    return True


def compact_command_id(boundary: dict[str, object], tail: list[dict[str, object]]) -> str | None:
    """The /compact command UUID, only for the linked, completed local-command tail."""
    if not _manual_boundary(boundary) or len(tail) < 4:
        return None
    summary, caveat, command, stdout, *attachments = reversed(tail)
    at = record_time(boundary, None)
    parent = boundary.get("uuid")
    session = boundary.get("sessionId")
    if at is None or not isinstance(session, str) or not isinstance(parent, str):
        return None
    for record in (summary, caveat, command, stdout, *attachments):
        if (
            record.get("sessionId") != session
            or record.get("isSidechain") is not False
            or record.get("parentUuid") != parent
            or not isinstance(record.get("uuid"), str)
        ):
            return None
        parent = record["uuid"]
    if (
        summary.get("isCompactSummary") is not True
        or summary.get("isVisibleInTranscriptOnly") is not True
        or user_content(summary) is None
        or summary.get("promptId") != command.get("promptId")
        or not _compact_command_echo(caveat, command, stdout)
    ):
        return None
    # Compaction builds attachments before writing the boundary. A starter
    # for the next turn can be appended before its user message is visible.
    for record in attachments:
        stamp = record_time(record, None)
        if record.get("type") != "attachment" or stamp is None or stamp > at:
            return None
    command_id = command["uuid"]
    assert isinstance(command_id, str)
    return command_id


def turn_end_background(raw: bytes) -> bool | None:
    """Whether the last finished turn left no background work running.

    Claude Code ends every main-session turn with a `system`/`turn_duration`
    record whose `pendingBackgroundAgentCount` counts the background subagents
    still running. Finished or paused subagents and Monitor tasks (the JailBee
    inbox monitor among them) are not in it. A subagent can only be started
    or resumed by a turn, and one that finishes starts a turn, so the count
    at the latest turn end stands until a new turn begins.

    Other `pending*Count` fields count other background work the same way
    (2.1.332 writes `pendingWorkflowCount` for a running Workflow and then
    omits the subagent count), so every one of them must be zero.

    True when every count is zero, False when any is positive or when input taken
    or queued during that turn is still to run (`input_pending`). None (unknown)
    when another turn may have started, the tail holds no usable turn end,
    or a line is malformed. Known session metadata and a completed manual
    /compact do not start a turn.
    """
    end = find_turn_end(raw)
    return _nothing_pending(raw, end) if isinstance(end, TurnEnd) else None


def _nothing_pending(raw: bytes, end: TurnEnd) -> bool | None:
    counts = turn_end_pending_counts(end.record)
    if counts is None:
        return None
    return not any(counts.values()) and not input_pending(raw, compacted=end.compacted)


def _lines_of_last_turn(raw: bytes) -> tuple[list[dict[str, Any]], bool]:
    """The queue and user records of the turn that ended last, oldest first.

    Also whether the end of the turn before it, where they start, is in `raw`.
    """
    found: list[dict[str, Any]] = []
    ended = False
    for line in reversed(raw.splitlines()):
        # Most of a transcript is large records of other kinds: do not decode them.
        if not any(mark in line for mark in (b"turn_duration", b"queue-operation", b'"user"')):
            continue
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(record, dict) or record.get("isSidechain") is True:
            continue
        kind = record_kind(record)
        if kind == "system/turn_duration":
            if ended:
                return found[::-1], True
            ended = True
        elif ended and kind in ("queue-operation", "user"):
            found.append(record)
    return found[::-1], False


TURN_TAIL_BYTES = 16 * 1024 * 1024
"""How far back the start of the last turn is looked for. 4 % of 13,112 real turns
(2026-12) were longer than `COMPACTION_TAIL_BYTES`."""


@dataclass(frozen=True)
class TurnTail:
    raw: bytes
    # The last finished turn is in `raw` from its start.
    whole_turn: bool


def read_last_turn(path: Path) -> TurnTail | None:
    """The transcript's end, as far back as the last finished turn needs."""
    raw = b""
    for limit in (COMPACTION_TAIL_BYTES, TURN_TAIL_BYTES):
        tail = read_tail(path, limit)
        if tail is None:
            return None
        raw = tail
        try:
            everything = path.lstat().st_size <= limit
        except OSError:
            return None
        if everything or _lines_of_last_turn(raw)[1]:
            return TurnTail(raw, True)
        if b"turn_duration" not in raw:
            break  # No turn end to look at.
    return TurnTail(raw, False)


def starts_work(record: dict[str, Any]) -> bool:
    """Whether a `user` record is input to the agent, not the result of its tool call."""
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return not (
        isinstance(content, list)
        and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content)
    )


def input_pending(raw: bytes, *, compacted: bool = False) -> bool:
    """Whether the last finished turn left input behind that is about to start another.

    Either it is still queued, or it was taken from the queue and its own `user`
    record is still to come. A queued `/compact` never gets one, only the
    boundary: `compacted` says that a manual compaction followed the turn.

    File order counts, not the timestamps: a `dequeue` can carry a later time
    than the turn end written after it. Only the last turn is read. Claude Code
    loses removal records, and a count carried over a turn end would then stay
    wrong for good; here it is wrong until the next turn end at most.
    """
    records, _ = _lines_of_last_turn(raw)
    queued = taken = 0
    for record in records:
        if record.get("type") == "user":
            if starts_work(record):
                taken = 0
            continue
        operation = record.get("operation")
        if operation == "enqueue":
            queued += 1
        elif operation == "popAll":
            queued = 0
        else:
            queued = max(0, queued - 1)
            if operation == "dequeue":
                taken += 1
    return queued > 0 or taken > int(compacted)


def _has_compact_command_echo_line(lines: list[bytes]) -> bool:
    """Look past trailing attachments without decoding ordinary records."""
    prefix = COMPACT_COMMAND_PREFIXES[1]
    marker = prefix.encode()
    for line in reversed(lines):
        if marker not in line:
            continue
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(record, dict):
            content = user_content(record)
            if content is not None and content.startswith(prefix):
                return True
    return False


@dataclass(frozen=True)
class TurnEnd:
    """The end of the last main-session turn, with nothing but metadata after it."""

    record: dict[str, object]
    # A completed manual /compact followed it.
    compacted: bool


def find_turn_end(raw: bytes) -> TurnEnd | Literal["truncated_compaction"] | None:
    """The last turn's end; None when another turn may have started since."""
    compact_tail: list[dict[str, object]] = []
    compact_users: list[dict[str, object]] = []
    boundary: dict[str, object] | None = None
    command_id = None
    lines = raw.splitlines()
    for line in reversed(lines):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            return None
        if not isinstance(record, dict):
            return None
        kind = record_kind(record)
        if kind in TRAILING_METADATA_TYPES:
            continue
        if kind == "system/compact_boundary" and boundary is None:
            command_id = compact_command_id(record, compact_tail)
            if command_id is None:
                return None
            boundary = record
            continue
        if kind != "system/turn_duration":
            if boundary is None:
                # Restored attachments follow the local command. Do not decode
                # a run of ordinary attachments looking for an old turn end.
                if kind == "attachment" and not compact_users:
                    if not compact_tail and not _has_compact_command_echo_line(lines):
                        return None
                elif kind == "user":
                    index = len(compact_users)
                    if index < 3:
                        content = user_content(record)
                        if content is None or not content.startswith(
                            COMPACT_COMMAND_PREFIXES[2 - index]
                        ):
                            return None
                        if index == 2:
                            stdout, command = compact_users
                            if not _compact_command_echo(record, command, stdout):
                                return None
                    elif index != 3 or record.get("isCompactSummary") is not True:
                        return None
                    compact_users.append(record)
                else:
                    return None
                compact_tail.append(record)
                continue
            if kind == "file-history-snapshot" and record.get("messageId") == command_id:
                continue
            return None
        if boundary is None:
            if compact_tail:
                return None
        elif (
            not isinstance(record.get("uuid"), str)
            or record.get("uuid") != boundary.get("logicalParentUuid")
            or record.get("sessionId") != boundary["sessionId"]
            or record.get("isSidechain") is not False
        ):
            return None
        return TurnEnd(record, compacted=boundary is not None)
    if boundary is not None or len(compact_users) >= 3:
        return "truncated_compaction"
    return None


def turn_end_pending_counts(record: dict[str, object]) -> dict[str, int] | None:
    """The known pending counts of a turn end; a supported writer omits zeroes."""
    if record_kind(record) != "system/turn_duration" or not _counts_background(
        record.get("version")
    ):
        return None
    counts: dict[str, int] = {}
    for key, value in record.items():
        if PENDING_COUNT.fullmatch(key):
            if type(value) is not int or value < 0:
                return None
            counts[key] = value
    return counts


def _background_clear(directory: Path, turn_end: bool | None) -> bool | None:
    """The latest turn end decides; without one, only no subagent history is clear.

    A stale subagent transcript does not prove completion, and a finished
    subagent leaves its transcript behind, so file presence alone can only
    ever prove "none was started".
    """
    if turn_end is not None:
        return turn_end
    try:
        with os.scandir(directory) as entries:
            started = any(
                (e.name.startswith("agent-") and e.name.endswith(".jsonl"))
                or (e.name == WORKFLOWS_DIRNAME and _non_empty(Path(e.path)))
                for e in entries
            )
    except FileNotFoundError:
        return True
    except OSError:
        return None
    return None if started else True


def _non_empty(directory: Path) -> bool:
    """Whether `directory` holds anything; unreadable counts as non-empty."""
    try:
        with os.scandir(directory) as entries:
            return next(entries, None) is not None
    except FileNotFoundError:
        return False
    except OSError:
        return True


class SnapshotRepeats:
    """Tells a repeated `file-history-snapshot` from one that opens something new.

    Claude Code writes one before each prompt and each `/compact`, naming a
    message that is not in the transcript yet. The first tool call that runs
    under that prompt, a subagent's included, can repeat it with
    `hasUntrackedChanges` set; the message is there by then. All 745 repeats
    like that in 1,477 real transcripts (2026-12) had these marks, and none of
    the snapshots that opened something. Any other shape is not a repeat.
    """

    def __init__(self) -> None:
        self._messages: set[object] = set()
        self._snapshots: set[object] = set()

    def follow(self, record: dict[str, Any]) -> bool:
        """Read the next main-session record; whether it is such a repeat."""
        if record.get("type") == "user" and starts_work(record):
            self._messages.add(record.get("uuid"))
        if record.get("type") != "file-history-snapshot":
            return False
        message, snapshot = record.get("messageId"), record.get("snapshot")
        if not isinstance(message, str):
            return False
        repeated = message in self._snapshots and message in self._messages
        self._snapshots.add(message)
        return (
            repeated
            and record.get("isSnapshotUpdate") is False
            and isinstance(snapshot, dict)
            and snapshot.get("hasUntrackedChanges") is True
        )


def subagents_running(turn_end: dict[str, Any]) -> bool:
    count = (turn_end_pending_counts(turn_end) or {}).get(BACKGROUND_AGENTS, 0)
    return count > 0


def without_subagent_snapshots(raw: bytes) -> bytes:
    """`raw` without the snapshots that a running subagent added to it at rest.

    They say nothing about the main agent, but hide its turn end or a finished
    compaction from the parsers here. Only for `/compact`: a restart must refuse
    a running subagent anyway, so its check reads every record.
    """
    repeats = SnapshotRepeats()
    running = False
    kept: list[bytes] = []
    for line in raw.splitlines(keepends=True):
        if any(mark in line for mark in (b"turn_duration", b"file-history-snapshot", b'"user"')):
            try:
                record = json.loads(line)
            except (ValueError, RecursionError):
                record = None
            if isinstance(record, dict) and record.get("isSidechain") is not True:
                if record_kind(record) == "system/turn_duration":
                    running = subagents_running(record)
                if repeats.follow(record) and running:
                    continue
        kept.append(line)
    return b"".join(kept)


def latest_compaction(
    paths: ActivityPaths, session_id: str, *, now: float, window: int | None
) -> Compaction | None:
    """A manual compact boundary, not the command echo or an arbitrary idle turn."""
    tail = read_tail(paths.transcript, COMPACTION_TAIL_BYTES)
    if tail is None:
        return None
    from jailbee.accounts.adapters.claude_commands import without_local_commands

    after_boundary: list[dict[str, object]] = []
    rest = without_local_commands(without_subagent_snapshots(tail))
    for line in reversed(rest.splitlines()):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            return None
        if not isinstance(record, dict):
            return None
        kind = record_kind(record)
        if kind in TRAILING_METADATA_TYPES:
            continue
        if kind != "system/compact_boundary":
            if kind not in ("user", "attachment"):
                return None
            after_boundary.append(record)
            continue
        metadata = record.get("compactMetadata")
        at = record_time(record, now)
        if (
            at is None
            or record.get("sessionId") != session_id
            or not isinstance(metadata, dict)
            or compact_command_id(record, after_boundary) is None
        ):
            return None
        tokens = metadata.get("postTokens")
        return Compaction(at, tokens if type(tokens) is int and tokens >= 0 else None, window)
    return None


def read_activity(paths: ActivityPaths, *, now: float) -> AgentActivity | None:
    """The session's activity, or None when its transcript cannot be read.

    `shells` stays None: the process tree, not the transcript, knows them.
    """
    tail = read_tail(paths.transcript)
    if tail is None:
        return None
    try:
        info = paths.transcript.lstat()
        modified = info.st_mtime if stat.S_ISREG(info.st_mode) else None
    except OSError:
        modified = None
    parsed = parse_tail(tail, now=now)
    found = find_turn_end(tail)
    turn_end = _nothing_pending(tail, found) if isinstance(found, TurnEnd) else None
    if (
        # The summary can be longer than the ordinary tail, leaving only
        # the linked /compact echo. The wider tail must still prove the
        # full compaction and its link to the finished turn.
        (found == "truncated_compaction" or (turn_end and not _lines_of_last_turn(tail)[1]))
        and modified is not None
        and info.st_size > TAIL_BYTES
    ):
        # So can the last turn itself, with input queued near its start.
        wider = read_tail(paths.transcript, COMPACTION_TAIL_BYTES)
        turn_end = turn_end_background(wider) if wider is not None else None
    return AgentActivity(
        last_tool=parsed.last_tool,
        last_message=parsed.last_message,
        subagents=count_fresh_subagents(paths.subagents, now),
        background_clear=_background_clear(paths.subagents, turn_end),
        modified=modified,
        recent=parsed.recent,
        last_event_at=parsed.last_event_at,
        api_error=parsed.api_error,
        context_tokens=parsed.context_tokens,
        question_source=parsed.question_source,
        question_title=parsed.question_title,
        questions_known=parsed.questions_known,
        model=parsed.model,
        first_model=first_response_model(paths.transcript),
        cache_write_ttl_seconds=parsed.cache_write_ttl_seconds,
    )
