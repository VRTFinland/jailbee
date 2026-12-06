"""Transcript entries to their displayable form (`protocol.RenderedEntry`).

`render_entries` is the one conversion: the REST session view uses it for a
whole session and the WebSocket's live appends for the entries a later read
returns, so both carry the same HTML. Markdown rendering is the expensive
part; `RenderCache` keeps the HTML per entry, bounded, owned by the app.
"""

from __future__ import annotations

import html
import json
import re
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from datetime import datetime

from jailbee.transcripts.base import (
    AssistantText,
    Compaction,
    Entry,
    QueuedMessage,
    SubagentRef,
    Thinking,
    ToolCall,
    ToolResult,
    UserMessage,
)
from jailbee.transcripts.markup import (
    command_name,
    interruption_label,
    is_interruption,
    is_meta_wrapper,
    meta_label,
    prompt_text,
    split_prompt,
)
from jailbee.web.answer_message import split_answer_message, split_pastes
from jailbee.web.edit_diff import EDIT_TOOLS, diff_html, diff_lines, summary_line
from jailbee.web.file_links import LinkBase, resolve_file_link
from jailbee.web.highlight import highlight_json
from jailbee.web.markdown_render import render_markdown
from jailbee.web.protocol import (
    MetaMode,
    PromptRef,
    RenderedAssistant,
    RenderedCompaction,
    RenderedEntry,
    RenderedImage,
    RenderedQueued,
    RenderedSubagent,
    RenderedThinking,
    RenderedToolCall,
    RenderedToolResult,
    RenderedUser,
)

DEFAULT_CACHE_ENTRIES = 4096

# Shown for a tool result whose whole output was agent context the setting hides.
EMPTY_RESULT_NOTE = "(output was agent context only)"

# A prompt line naming an uploaded file; the browser reads such a prompt's raw text.
ATTACHMENT_MARK = "[attachment: "

TAIL_PAGE = 200
"""Source entries in the page a session opens at, and in each older page."""

PROMPT_TEXT_LIMIT = 200


class RenderCache:
    """HTML by (entry id, text), least recently used dropped beyond ``limit``.

    The text is part of the key, so an id reused with other content (a
    rewritten transcript) never shows stale HTML. Thread-safe: routes render
    in the thread pool.
    """

    def __init__(self, limit: int = DEFAULT_CACHE_ENTRIES) -> None:
        self._limit = limit
        self._items: OrderedDict[tuple[str, str, LinkBase | None], str] = OrderedDict()
        self._lock = threading.Lock()

    def get(
        self,
        entry_id: str,
        text: str,
        render: Callable[[str], str],
        link_base: LinkBase | None = None,
    ) -> str:
        key = (entry_id, text, link_base)
        with self._lock:
            hit = self._items.get(key)
            if hit is not None:
                self._items.move_to_end(key)
                return hit
        rendered = render(text)
        with self._lock:
            self._items[key] = rendered
            self._items.move_to_end(key)
            while len(self._items) > self._limit:
                self._items.popitem(last=False)
        return rendered

    def __len__(self) -> int:
        return len(self._items)


def _pre(text: str, css_class: str) -> str:
    return f'<pre class="{css_class}">{html.escape(text)}</pre>'


def _input_json(value: dict[str, object]) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False, sort_keys=False, default=str)


def _meta_user(
    entry_id: str, timestamp: datetime | None, markup: str, mode: MetaMode
) -> RenderedUser | None:
    """An agent wrapper record under the Agent context setting.

    ``hidden`` drops it (a slash command the user typed and an interruption
    notice keep their label line), ``collapsed`` sends only the label and
    withholds the content (``expandable``: the browser fetches it on expand),
    ``shown`` sends everything. An interruption notice is its own label, so it
    is never expandable.
    """
    interrupted = is_interruption(markup)
    if mode == "hidden" and not interrupted and not command_name(markup):
        return None
    label = interruption_label(markup) if interrupted else meta_label(markup) or "Agent context"
    if mode == "shown":
        return RenderedUser(
            id=entry_id, timestamp=timestamp, html=_pre(markup, "meta"), meta=True, label=label
        )
    return RenderedUser(
        id=entry_id,
        timestamp=timestamp,
        html="",
        meta=True,
        label=label,
        expandable=mode == "collapsed" and not interrupted,
    )


def _context(entry: Entry) -> tuple[str, str] | None:
    """The agent context an entry carries, as ``(id, markup)``; None without any.

    The id scheme `EntryContent` is fetched by: a whole meta record keeps its
    entry id; context split from a typed prompt (leading wrappers) or from a
    tool result (appended ``<system-reminder>`` blocks) is ``<entry id>:meta``.
    """
    match entry:
        case UserMessage():
            if entry.meta or is_meta_wrapper(entry.text):
                return entry.id, entry.text
            markup, typed = split_prompt(entry.text)
            if markup and typed:
                return f"{entry.id}:meta", markup
        case ToolResult() if entry.context:
            return f"{entry.id}:meta", entry.context
    return None


def entry_content(
    entries: Iterable[Entry],
    entry_id: str,
    cache: RenderCache | None = None,
    *,
    link_base: LinkBase | None = None,
) -> str | None:
    """The full HTML of what the list leaves out for ``entry_id``, rendering
    nothing else: the agent context it names (see `_context`), a thinking
    block's text or a tool call's arguments. None when no entry carries any."""
    cache = cache if cache is not None else RenderCache(1)
    for entry in entries:
        found = _context(entry)
        if found is not None and found[0] == entry_id:
            return _pre(found[1], "meta")
        if entry.id != entry_id:
            continue
        if isinstance(entry, Thinking) and entry.text:
            return _thinking_html(entry, cache, link_base)
        if isinstance(entry, ToolCall):
            return _tool_input_html(entry, cache, link_base)
    return None


def _thinking_html(entry: Thinking, cache: RenderCache, link_base: LinkBase | None) -> str:
    return cache.get(
        entry.id,
        entry.text,
        lambda text: render_markdown(text, link_base=link_base),
        link_base,
    )


def _pasted_html(text: str) -> str:
    """A pasted body verbatim: escaped with its line breaks preserved."""
    normalized = text.replace("\r\n", "\n")
    return f'<pre class="pasted-raw">{html.escape(normalized)}</pre>'


def _tool_input_html(entry: ToolCall, cache: RenderCache, link_base: LinkBase | None) -> str:
    """The arguments as highlighted JSON; a file tool's path links to the file.

    An edit call whose input holds a diff is shown as that diff instead."""
    lines = diff_lines(entry.name, entry.input) if entry.name in EDIT_TOOLS else None

    def render_diff(_text: str) -> str:
        target = entry.input.get("file_path")
        header = ""
        if isinstance(target, str):
            header = f'<span class="ui-output-heading">{_path_html(target, link_base)}</span>\n'
        return diff_html(lines or [], header)

    def render_input(text: str) -> str:
        rendered = highlight_json(text)
        target = entry.input.get("file_path")
        if (
            link_base
            and entry.name in {"Read", "Edit", "Write", "MultiEdit"}
            and isinstance(target, str)
        ):
            resolved = resolve_file_link(target, link_base)
            if resolved:
                # Match the entity spelling emitted by Pygments' HTML formatter.
                encoded = html.escape(json.dumps(target, ensure_ascii=False)[1:-1]).replace(
                    "&#x27;", "&#39;"
                )
                pattern = (
                    r'(<span class="nt">&quot;file_path&quot;</span>.*?'
                    r'<span class="s2">&quot;)(' + re.escape(encoded) + r")(&quot;</span>)"
                )
                path, href = resolved
                anchor = (
                    f'<a href="{html.escape(href, quote=True)}" '
                    f'data-container-file="{html.escape(path, quote=True)}" '
                    f'data-container="{html.escape(link_base.container, quote=True)}">'
                )
                rendered = re.sub(
                    pattern,
                    lambda m: m[1] + anchor + m[2] + "</a>" + m[3],
                    rendered,
                    count=1,
                )
        return rendered

    if lines is not None:
        return cache.get(entry.id, "diff:" + _input_json(entry.input), render_diff, link_base)
    return cache.get(entry.id, _input_json(entry.input), render_input, link_base)


def _path_html(target: str, link_base: LinkBase | None) -> str:
    """A file path as escaped text, linked to the file when it resolves."""
    resolved = resolve_file_link(target, link_base) if link_base else None
    if link_base is None or not resolved:
        return html.escape(target)
    path, href = resolved
    return (
        f'<a href="{html.escape(href, quote=True)}" '
        f'data-container-file="{html.escape(path, quote=True)}" '
        f'data-container="{html.escape(link_base.container, quote=True)}">'
        f"{html.escape(target)}</a>"
    )


def render_entry(
    entry: Entry,
    cache: RenderCache,
    meta: MetaMode = "shown",
    *,
    link_base: LinkBase | None = None,
    raw: bool = True,
) -> RenderedEntry | None:
    """One entry rendered; None when the Agent context setting leaves it out.

    ``raw`` adds a prompt's or an answer's raw ``text`` beside its HTML."""
    match entry:
        case QueuedMessage():
            user = render_entry(
                UserMessage(id=entry.id, timestamp=entry.timestamp, text=entry.text),
                cache,
                meta,
                link_base=link_base,
                raw=False,
            )
            if not isinstance(user, RenderedUser):
                return None
            return RenderedQueued(
                id=entry.id,
                timestamp=entry.timestamp,
                html=user.html,
                text=user.text if ATTACHMENT_MARK in entry.text else None,
                answers=user.answers,
                pasted=user.pasted,
                removed=entry.removed,
            )
        case Compaction():
            return RenderedCompaction(
                id=entry.id,
                timestamp=entry.timestamp,
                trigger=entry.trigger,
                pre_tokens=entry.pre_tokens,
                post_tokens=entry.post_tokens,
            )
        case UserMessage():
            if entry.meta or is_meta_wrapper(entry.text):
                return _meta_user(entry.id, entry.timestamp, entry.text, meta)
            answers, remainder = (
                split_answer_message(entry.text) if not entry.image else (None, entry.text)
            )
            typed, pastes = split_pastes(remainder if answers else entry.text)
            return RenderedUser(
                id=entry.id,
                timestamp=entry.timestamp,
                html=cache.get(
                    entry.id,
                    typed,
                    lambda text: render_markdown(text, link_base=link_base, bold_headings=True),
                    link_base,
                ),
                pasted=[
                    cache.get(
                        f"{entry.id}:paste{index}",
                        body,
                        _pasted_html,
                        link_base,
                    )
                    for index, body in enumerate(pastes)
                ]
                or None,
                text=entry.text if raw or ATTACHMENT_MARK in entry.text else None,
                answers=answers,
                image=RenderedImage.model_validate(entry.image, from_attributes=True)
                if entry.image
                else None,
            )
        case AssistantText():
            body = cache.get(
                entry.id,
                entry.text,
                lambda text: render_markdown(text, link_base=link_base, local_images=True),
                link_base,
            )
            return RenderedAssistant(
                id=entry.id,
                timestamp=entry.timestamp,
                html=body,
                model=entry.model,
                text=entry.text if raw else None,
                message_id=entry.message_id,
            )
        case Thinking():
            return RenderedThinking(
                id=entry.id,
                timestamp=entry.timestamp,
                redacted=not entry.text,
                model=entry.model,
                message_id=entry.message_id,
            )
        case ToolCall():
            description = entry.input.get("description")
            edit = summary_line(entry.name, entry.input) if entry.name in EDIT_TOOLS else None
            return RenderedToolCall(
                id=entry.id,
                timestamp=entry.timestamp,
                call_id=entry.call_id,
                name=entry.name,
                summary=edit or entry.summary,
                description=description
                if isinstance(description, str) and description.strip()
                else None,
                model=entry.model,
                message_id=entry.message_id,
            )
        case ToolResult():
            text = entry.text
            if not text and entry.context and meta == "hidden":
                text = EMPTY_RESULT_NOTE
            return RenderedToolResult(
                id=entry.id,
                timestamp=entry.timestamp,
                call_id=entry.call_id,
                html=_pre(text, "tool-output"),
                truncated=entry.truncated,
                full_length=entry.full_length,
                is_error=entry.is_error,
                images=[
                    RenderedImage.model_validate(image, from_attributes=True)
                    for image in entry.images
                ],
            )
        case SubagentRef():
            return RenderedSubagent(
                id=entry.id,
                timestamp=entry.timestamp,
                call_id=entry.call_id,
                agent_id=entry.agent_id,
                agent_type=entry.agent_type,
                description=entry.description,
            )


def subagent_descriptions(entries: Iterable[Entry]) -> dict[str, str]:
    """Subagent id → what it was asked to do.

    A reference carries its own description when the agent logged one; otherwise
    it is the ``description`` argument of the tool call that started it.
    """
    entries = tuple(entries)
    asked = {
        e.call_id: d
        for e in entries
        if isinstance(e, ToolCall) and isinstance(d := e.input.get("description"), str) and d
    }
    found: dict[str, str] = {}
    for e in entries:
        if isinstance(e, SubagentRef):
            text = e.description or asked.get(e.call_id)
            if text:
                found[e.agent_id] = text
    return found


def _is_typed_prompt(entry: Entry) -> bool:
    return isinstance(entry, UserMessage) and not (entry.meta or is_meta_wrapper(entry.text))


def latest_prompt(entries: Sequence[Entry]) -> int:
    """Index of the latest typed prompt, 0 without one: from there on prompts and
    answers carry raw text (see `render_entries`)."""
    for index in range(len(entries) - 1, -1, -1):
        if _is_typed_prompt(entries[index]):
            return index
    return 0


def prompt_refs(entries: Iterable[Entry]) -> list[PromptRef]:
    """Every typed prompt, as the jump list shows it: whitespace collapsed,
    cut to a line's worth."""
    refs: list[PromptRef] = []
    for e in entries:
        if not isinstance(e, UserMessage) or not _is_typed_prompt(e):
            continue
        markup, typed = split_prompt(e.text)
        text = " ".join((prompt_text(e.text) if markup and typed else e.text).split())
        if len(text) > PROMPT_TEXT_LIMIT:
            text = text[: PROMPT_TEXT_LIMIT - 1] + "…"
        refs.append(PromptRef(id=e.id, text=text or ("Image" if e.image else "(empty prompt)")))
    return refs


def page_bounds(
    entries: Sequence[Entry], before: int | None, limit: int, until: str | None = None
) -> tuple[int, int]:
    """The ``[start, stop)`` source-entry range of a page: ``limit`` entries
    ending at ``before`` (the end when None), reaching further back to include
    the entry ``until`` names (a rendered id; ``<id>:meta`` is its entry's)."""
    stop = len(entries) if before is None else min(before, len(entries))
    start = max(0, stop - limit)
    if until is not None:
        wanted = until.removesuffix(":meta")
        for index in range(start):
            if entries[index].id == wanted:
                start = index
                break
    return start, stop


def render_entries(
    entries: Iterable[Entry],
    cache: RenderCache,
    meta: MetaMode = "shown",
    *,
    link_base: LinkBase | None = None,
    window: tuple[int, int] | None = None,
    raw_from: int = 0,
) -> list[RenderedEntry]:
    """Entries in order, rendered; HTML reused from ``cache`` where it can be.

    ``meta`` is the Agent context setting: what happens to the agent's wrapper
    records (see `_meta_user`). ``window`` renders only that ``[start, stop)``
    range of source entries (subagent descriptions still come from all).
    Prompts and answers before index ``raw_from`` leave out their raw text."""
    entries = tuple(entries)
    described = subagent_descriptions(entries)
    start, stop = window if window is not None else (0, len(entries))
    rendered: list[RenderedEntry] = []
    for index in range(start, stop):
        e = entries[index]
        context = _context(e)
        split = None
        if context is not None and context[0] != e.id:
            # Context split off an entry is its own meta record: before a
            # typed prompt, after a tool result.
            split = _meta_user(context[0], e.timestamp, context[1], meta)
        before, after = (split, None) if isinstance(e, UserMessage) else (None, split)
        if isinstance(e, UserMessage) and context is not None and context[0] != e.id:
            e = replace(e, text=prompt_text(e.text))
        r = render_entry(e, cache, meta, link_base=link_base, raw=index >= raw_from)
        if r is not None and isinstance(r, RenderedSubagent) and r.description is None:
            r = r.model_copy(update={"description": described.get(r.agent_id)})
        rendered.extend(x for x in (before, r, after) if x is not None)
    return rendered
