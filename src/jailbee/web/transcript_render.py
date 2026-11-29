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
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime

from jailbee.transcripts.base import (
    AssistantText,
    Entry,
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
from jailbee.web.answer_message import parse_answers
from jailbee.web.file_links import LinkBase, resolve_file_link
from jailbee.web.highlight import highlight_json
from jailbee.web.markdown_render import render_markdown
from jailbee.web.protocol import (
    MetaMode,
    RenderedAssistant,
    RenderedEntry,
    RenderedImage,
    RenderedSubagent,
    RenderedThinking,
    RenderedToolCall,
    RenderedToolResult,
    RenderedUser,
)

DEFAULT_CACHE_ENTRIES = 4096

# Shown for a tool result whose whole output was agent context the setting hides.
EMPTY_RESULT_NOTE = "(output was agent context only)"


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


def entry_content(entries: Iterable[Entry], entry_id: str) -> str | None:
    """The full HTML of the agent context ``entry_id`` names (see `_context`),
    rendering nothing else; None when no entry carries it."""
    for entry in entries:
        found = _context(entry)
        if found is not None and found[0] == entry_id:
            return _pre(found[1], "meta")
    return None


def render_entry(
    entry: Entry, cache: RenderCache, meta: MetaMode = "shown", *, link_base: LinkBase | None = None
) -> RenderedEntry | None:
    """One entry rendered; None when the Agent context setting leaves it out."""
    match entry:
        case UserMessage():
            if entry.meta or is_meta_wrapper(entry.text):
                return _meta_user(entry.id, entry.timestamp, entry.text, meta)
            return RenderedUser(
                id=entry.id,
                timestamp=entry.timestamp,
                html=cache.get(
                    entry.id,
                    entry.text,
                    lambda text: render_markdown(text, link_base=link_base, bold_headings=True),
                    link_base,
                ),
                text=entry.text,
                answers=parse_answers(entry.text) if not entry.image else None,
                image=RenderedImage.model_validate(entry.image, from_attributes=True)
                if entry.image
                else None,
            )
        case AssistantText():
            body = cache.get(
                entry.id,
                entry.text,
                lambda text: render_markdown(text, link_base=link_base),
                link_base,
            )
            return RenderedAssistant(
                id=entry.id,
                timestamp=entry.timestamp,
                html=body,
                model=entry.model,
                text=entry.text,
                message_id=entry.message_id,
            )
        case Thinking():
            body = (
                cache.get(
                    entry.id,
                    entry.text,
                    lambda text: render_markdown(text, link_base=link_base),
                    link_base,
                )
                if entry.text
                else ""
            )
            return RenderedThinking(
                id=entry.id,
                timestamp=entry.timestamp,
                html=body,
                model=entry.model,
                message_id=entry.message_id,
            )
        case ToolCall():
            arguments = _input_json(entry.input)
            description = entry.input.get("description")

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

            return RenderedToolCall(
                id=entry.id,
                timestamp=entry.timestamp,
                call_id=entry.call_id,
                name=entry.name,
                summary=entry.summary,
                description=description
                if isinstance(description, str) and description.strip()
                else None,
                input_html=cache.get(entry.id, arguments, render_input, link_base),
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


def render_entries(
    entries: Iterable[Entry],
    cache: RenderCache,
    meta: MetaMode = "shown",
    *,
    link_base: LinkBase | None = None,
) -> list[RenderedEntry]:
    """Every entry in order, rendered; HTML reused from ``cache`` where it can be.

    ``meta`` is the Agent context setting: what happens to the agent's wrapper
    records (see `_meta_user`)."""
    entries = tuple(entries)
    described = subagent_descriptions(entries)
    rendered: list[RenderedEntry] = []
    for e in entries:
        context = _context(e)
        split = None
        if context is not None and context[0] != e.id:
            # Context split off an entry is its own meta record: before a
            # typed prompt, after a tool result.
            split = _meta_user(context[0], e.timestamp, context[1], meta)
        before, after = (split, None) if isinstance(e, UserMessage) else (None, split)
        if isinstance(e, UserMessage) and context is not None and context[0] != e.id:
            e = replace(e, text=prompt_text(e.text))
        r = render_entry(e, cache, meta, link_base=link_base)
        if r is not None and isinstance(r, RenderedSubagent) and r.description is None:
            r = r.model_copy(update={"description": described.get(r.agent_id)})
        rendered.extend(x for x in (before, r, after) if x is not None)
    return rendered
