"""The Outbox manager's pure state: rows, preview, hint and `jailbee outbox` argv.

Shared by the terminal dashboard's Outbox box (`jailbee.dashboard.tui.outbox_box`)
and the standalone `jailbee outbox` app. The listing comes from
`jailbee outbox ls -o json`; `jailbee.dashboard.outbox_flow.OutboxController`
turns keys into state changes and children built from the argv helpers here.
Which actions a frontend offers is decided from the remote-SSH policy
(`dashboard.commands.permitted`) by the controller's runner.

Must not import `jailbee.dashboard.tui`, which imports this module.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from rich.text import Text

from jailbee.outbox.models import (
    AttachmentUploadView,
    AttachmentUse,
    AttachmentView,
    pr_push_argv,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from jailbee.outbox.sent import SentRow
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope


class OutboxLoadError(Exception):
    """`jailbee outbox ls` printed something that is not an outbox listing."""


def _bad_listing() -> OutboxLoadError:
    return OutboxLoadError("unexpected output from 'jailbee outbox ls'")


def _opt_str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _foreign_repos(actions: list[object]) -> tuple[str, ...]:
    from jailbee.issue_manifest import foreign_slug

    slugs: dict[str, str] = {}
    for action in actions:
        repo = action.get("repo") if isinstance(action, dict) else None
        slug = foreign_slug(repo) if isinstance(repo, str) else None
        if slug is not None:
            slugs.setdefault(slug.casefold(), slug)
    return tuple(sorted(slugs.values(), key=str.casefold))


def _scope(value: object) -> dict[str, str] | None:
    if not isinstance(value, dict):
        return None
    if value == {"kind": "repo"}:
        return {"kind": "repo"}
    if set(value) == {"kind", "path"} and value.get("kind") == "submodule":
        path = value.get("path")
        if isinstance(path, str) and path and path not in (".", ".."):
            return {"kind": "submodule", "path": path}
    if set(value) == {"kind", "manifest"} and value.get("kind") == "source":
        manifest = value.get("manifest")
        if isinstance(manifest, str) and manifest:
            return {"kind": "source", "manifest": manifest}
    return None


def create_pr_argv(name: str, scope: dict[str, str] | None) -> list[str] | None:
    return pr_push_argv(name, scope)


# ---------------------------------------------------------------------------
# Outbox manager: pure state, rows, preview, hint, argv
# ---------------------------------------------------------------------------

RowKey = tuple[str, str, int | None, int | None]  # (container, proposal id, action, comment)

_PUBLISHABLE_STATES = frozenset({"pending", "partial"})


@dataclass(frozen=True)
class CommentItem:
    index: int
    label: str
    text: str
    path: str | None
    line: int | None


@dataclass(frozen=True)
class ActionItem:
    index: int
    kind: str
    repo: str
    target: str
    title: str | None
    body: str | None
    markdown: bool
    state: str
    receipt: str | None
    reply_to: int | None
    delete_scope: tuple[int, ...] | None
    delete_block: str | None
    comments: tuple[CommentItem, ...]


@dataclass(frozen=True)
class ProposalItem:
    id: str
    kind: str
    state: str
    revision: str
    error: str | None
    edit_block: str | None
    create_scope: dict[str, str] | None
    draftable: bool
    deletable: bool
    delete_block: str | None
    delete_archive: bool
    foreign_repos: tuple[str, ...]
    raw_text: str
    actions: tuple[ActionItem, ...]
    attachments: tuple[AttachmentView, ...] = ()
    uploads: tuple[AttachmentUploadView, ...] = ()
    created_at: str | None = None

    @property
    def publishable(self) -> bool:
        return self.error is None and self.state in _PUBLISHABLE_STATES

    @property
    def creatable(self) -> bool:
        return self.create_scope is not None and (
            self.state == "awaiting-pr"
            or (self.state == "awaiting-push" and self.create_scope.get("kind") == "source")
        )


@dataclass(frozen=True)
class ContainerListing:
    name: str
    error: str | None
    warnings: tuple[str, ...]
    proposals: tuple[ProposalItem, ...]


@dataclass(frozen=True)
class Question:
    purpose: str
    title: str
    lines: tuple[str, ...]
    choices: tuple[tuple[str, str], ...]
    default: str
    carry: tuple[str, ...] = ()


@dataclass(frozen=True)
class PublishConfirmation:
    phase: Literal["planning", "confirm"]
    count: int
    breakdown: tuple[tuple[str, int], ...] = ()
    draft: bool = False
    draft_fallback: bool = False
    answer: str = "publish"
    held_back: int = 0


@dataclass(frozen=True)
class Abilities:
    delete: bool
    publish: bool
    publish_hand_off: bool
    create_pr: bool
    clear: bool
    scope: bool


@dataclass(frozen=True)
class SentItem:
    """One Sent record as the box shows it.

    ``gone`` is None for a record of the container as it is now; otherwise why
    it is marked: the container was destroyed, or recreated since (an earlier
    incarnation under the same name).
    """

    row: SentRow
    gone: str | None = None


@dataclass(frozen=True)
class OutboxState:
    title: str
    containers: tuple[ContainerListing, ...]
    expanded: frozenset[RowKey] = frozenset()
    marks: frozenset[RowKey] = frozenset()
    cursor: RowKey | None = None
    preview: Literal["auto", "on", "off", "full"] = "auto"
    raw: bool = False
    question: Question | None = None
    publish_confirmation: PublishConfirmation | None = None
    busy: str | None = None
    status: tuple[str, ...] = ()
    abilities: Abilities = Abilities(False, False, False, False, False, False)
    all_repos: bool = False
    prefix: str = ""  # dashboard: the container's repo prefix; standalone: ""
    scope_name: str | None = None  # dashboard: the one container; standalone: None
    # The Sent log: a tab of the box, or (``sent_repo``) the whole box for a repo timeline.
    tab: Literal["outbox", "sent"] = "outbox"
    sent: tuple[SentItem, ...] = ()
    sent_cursor: RowKey | None = None
    published_keys: frozenset[RowKey] = frozenset()
    sent_repo: bool = False
    tab_touched: bool = False  # the user chose a tab: never switch it for them


@dataclass(frozen=True)
class Row:
    """One line of the manager. ``text`` is complete, indentation included: render as-is."""

    key: RowKey | None
    depth: int
    text: Text
    markable: bool
    role: Literal["header", "proposal", "action", "comment", "note", "sent"]


def _str(value: object, default: str = "") -> str:
    return value if isinstance(value, str) else default


def _opt_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _comment_item(item: object) -> CommentItem:
    if not isinstance(item, dict) or _opt_int(item.get("index")) is None:
        raise _bad_listing()
    return CommentItem(
        int(item["index"]),
        _str(item.get("label")),
        _str(item.get("text")),
        _opt_str(item.get("path")),
        _opt_int(item.get("line")),
    )


def _action_item(item: object) -> ActionItem:
    if not isinstance(item, dict) or _opt_int(item.get("index")) is None:
        raise _bad_listing()
    scope = item.get("delete_scope")
    delete_scope = (
        tuple(i for i in scope if isinstance(i, int)) if isinstance(scope, list) and scope else None
    )
    comments = item.get("comments") or []
    if not isinstance(comments, list):
        raise _bad_listing()
    title, body, receipt = item.get("title"), item.get("body"), item.get("receipt")
    return ActionItem(
        int(item["index"]),
        _str(item.get("kind")),
        _str(item.get("repo")),
        _str(item.get("target")),
        title if isinstance(title, str) else None,
        body if isinstance(body, str) else None,
        item.get("markdown") is not False,
        _str(item.get("state"), "pending"),
        _opt_str(receipt),
        _opt_int(item.get("reply_to")),
        delete_scope,
        _opt_str(item.get("delete_block")),
        tuple(_comment_item(c) for c in comments),
    )


def _attachment_item(item: object) -> AttachmentView:
    if not isinstance(item, dict):
        raise _bad_listing()
    uses = item.get("uses")
    size = _opt_int(item.get("size"))
    fields = [item.get(key) for key in ("id", "name", "content_type", "sha256")]
    if (
        not all(isinstance(value, str) for value in fields)
        or size is None
        or not isinstance(uses, list)
    ):
        raise _bad_listing()
    parsed = []
    for use in uses:
        if not isinstance(use, dict):
            raise _bad_listing()
        action, line = _opt_int(use.get("action_index")), _opt_int(use.get("line"))
        if action is None or line is None:
            raise _bad_listing()
        comment = use.get("comment_index")
        if comment is not None and _opt_int(comment) is None:
            raise _bad_listing()
        parsed.append(AttachmentUse(action, line, _opt_int(comment)))
    return AttachmentView(
        _str(fields[0]), _str(fields[1]), _str(fields[2]), size, _str(fields[3]), tuple(parsed)
    )


def _upload_item(item: object) -> AttachmentUploadView:
    if not isinstance(item, dict):
        raise _bad_listing()
    keys = ("digest", "blob", "host", "name", "content_type", "sha256", "state")
    if not all(isinstance(item.get(key), str) for key in keys):
        raise _bad_listing()
    repository_id, size = _opt_int(item.get("repository_id")), _opt_int(item.get("size"))
    url = item.get("url")
    if repository_id is None or size is None or (url is not None and not isinstance(url, str)):
        raise _bad_listing()
    return AttachmentUploadView(
        _str(item["digest"]),
        _str(item["blob"]),
        _str(item["host"]),
        repository_id,
        _str(item["name"]),
        _str(item["content_type"]),
        size,
        _str(item["sha256"]),
        _str(item["state"]),
        url,
    )


def _proposal_item(item: object) -> ProposalItem:
    if not isinstance(item, dict):
        raise _bad_listing()
    pid, state, revision, actions = (
        item.get("id"),
        item.get("state"),
        item.get("revision"),
        item.get("actions"),
    )
    if not (
        isinstance(pid, str)
        and pid
        and isinstance(state, str)
        and isinstance(revision, str)
        and isinstance(actions, list)
    ):
        raise _bad_listing()
    attachments = item.get("attachments", [])
    uploads = item.get("uploads", [])
    if not isinstance(attachments, list) or not isinstance(uploads, list):
        raise _bad_listing()
    return ProposalItem(
        pid,
        _str(item.get("kind")) or pid.split("/", 1)[0],
        state,
        revision,
        _opt_str(item.get("error")),
        _opt_str(item.get("edit_block")),
        _scope(item.get("create_scope")),
        item.get("draftable") is True,
        item.get("deletable") is True,
        _opt_str(item.get("delete_block")),
        item.get("delete_archive") is True,
        _foreign_repos(actions),
        _str(item.get("raw_text")),
        tuple(_action_item(a) for a in actions),
        tuple(_attachment_item(a) for a in attachments),
        tuple(_upload_item(u) for u in uploads),
        _opt_str(item.get("created_at")),
    )


def _container_listing(entry: object) -> ContainerListing:
    if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
        raise _bad_listing()
    proposals = entry.get("proposals", [])
    stores = entry.get("stores", [])
    if not isinstance(proposals, list) or not isinstance(stores, list):
        raise _bad_listing()
    warnings = tuple(
        text
        for store in stores
        if isinstance(store, dict)
        for key in ("warnings", "rejected")
        for text in store.get(key) or ()
        if isinstance(text, str)
    )
    error = _opt_str(entry.get("error"))
    if entry.get("available") is False and error is None:
        error = "container unavailable"
    return ContainerListing(
        entry["name"], error, warnings, tuple(_proposal_item(p) for p in proposals)
    )


def parse_outbox_listing(stdout: str) -> tuple[ContainerListing, ...]:
    """Every container of `jailbee outbox ls -o json`."""
    try:
        data = json.loads(stdout)
    except ValueError as exc:
        raise _bad_listing() from exc
    if not isinstance(data, dict) or not isinstance(data.get("containers"), list):
        raise _bad_listing()
    return tuple(_container_listing(entry) for entry in data["containers"])


def find_proposal(
    state: OutboxState, key: RowKey | None
) -> tuple[ContainerListing, ProposalItem] | None:
    if key is None:
        return None
    for container in state.containers:
        if container.name != key[0]:
            continue
        for proposal in container.proposals:
            if proposal.id == key[1]:
                return container, proposal
    return None


def has_children(state: OutboxState, key: RowKey | None) -> bool:
    """Whether ``key``'s row has rows under it to expand (actions or comments)."""
    found = find_proposal(state, key)
    if found is None or key is None or key[3] is not None:
        return False
    _, proposal = found
    if key[2] is None:
        return bool(proposal.actions)
    return any(a.index == key[2] and a.comments for a in proposal.actions)


def _clean(value: str) -> str:
    from jailbee.outbox.inspect import safe_text

    return safe_text(value)


def _first_line(text: str | None) -> str | None:
    for line in _clean(text or "").splitlines():
        if line.strip():
            return line.strip()
    return None


def proposal_summary(item: ProposalItem) -> str:
    first = item.actions[0] if item.actions else None
    if first is not None:
        if first.title and first.title.strip():
            return _clean(first.title).strip()
        line = _first_line(first.body)
        if line is not None:
            return line
    return "(no text)"


def _state_text(item: ProposalItem) -> str:
    if item.state == "partial":
        done = sum(a.state == "applied" for a in item.actions)
        return f"applied {done}/{len(item.actions)}"
    return item.state


def _target(item: ProposalItem) -> str:
    first = item.actions[0] if item.actions else None
    if first is None:
        return _clean(item.id)
    repo = _clean(first.repo)
    if item.kind == "issue" and first.kind == "create":
        return repo
    return f"{repo}#{_clean(first.target)}" if first.target else repo


def _fit(text: Text, width: int, depth: int) -> Text:
    """Indent two spaces per depth level, then cut the whole line to ``width``."""
    line = text
    if depth:
        line = Text("  " * depth, style=text.style)
        line.append_text(text)
    line.no_wrap = True
    line.overflow = "ellipsis"
    line.truncate(max(width, 1), overflow="ellipsis")
    return line


def _build_proposal_row(
    container: ContainerListing, item: ProposalItem, state: OutboxState, width: int
) -> Row:
    key: RowKey = (container.name, item.id, None, None)
    caret = ("▾" if key in state.expanded else "▸") if item.actions else " "
    mark = "● " if key in state.marks else "  "
    tag = "PR" if item.kind == "pr" else "ISS" if item.kind == "issue" else item.kind.upper()
    text = Text(f"{caret} {mark}{tag.ljust(3)} {_target(item)}  ", no_wrap=True)
    if item.error:
        text.append(_clean(item.error), style="yellow")
    else:
        text.append(proposal_summary(item))
    count = len(item.actions)
    word = "action" if count == 1 else "actions"
    text.append(f"  · {count} {word} · {_state_text(item)}")
    if item.foreign_repos:
        text.append("  ⚠ foreign")
    return Row(key, 0, _fit(text, width, 0), item.deletable, "proposal")


def _action_label(proposal: ProposalItem, action: ActionItem) -> str:
    kind = action.kind
    if proposal.kind == "pr":
        if kind == "review":
            n = len(action.comments)
            return f"review · {n} comment{'' if n == 1 else 's'}"
        if kind == "reply":
            return f"reply to #{action.reply_to}" if action.reply_to is not None else "reply"
        return kind
    if kind == "create":
        return f"create: {_clean(action.title or '').strip() or '(untitled)'}"
    return f"{kind} #{_clean(action.target)}" if action.target else kind


def _action_row(
    container: ContainerListing,
    proposal: ProposalItem,
    action: ActionItem,
    state: OutboxState,
    width: int,
) -> Row:
    key: RowKey = (container.name, proposal.id, action.index, None)
    caret = ("▾" if key in state.expanded else "▸") if action.comments else " "
    mark = "● " if key in state.marks else "  "
    text = Text(f"{caret} {mark}{_action_label(proposal, action)}  [{_clean(action.state)}]")
    return Row(key, 1, _fit(text, width, 1), action.delete_scope is not None, "action")


def _comment_row(
    container: ContainerListing,
    proposal: ProposalItem,
    action: ActionItem,
    comment: CommentItem,
    state: OutboxState,
    width: int,
) -> Row:
    key: RowKey = (container.name, proposal.id, action.index, comment.index)
    mark = "● " if key in state.marks else "  "
    where = (
        f"{_clean(comment.path)}:{comment.line}"
        if comment.path is not None and comment.line is not None
        else _clean(comment.label)
    )
    text = Text(f"  {mark}{where}  {_first_line(comment.text) or ''}".rstrip())
    return Row(key, 2, _fit(text, width, 2), action.delete_scope is not None, "comment")


def active_cursor(state: OutboxState) -> RowKey | None:
    """The cursor of whichever tab is showing."""
    return state.sent_cursor if state.tab == "sent" else state.cursor


# ---------------------------------------------------------------------------
# Sent log: rows and preview
# ---------------------------------------------------------------------------

SENT_EMPTY = "(nothing sent yet)"


def sent_key(item: SentItem) -> RowKey:
    return ("", "sent", item.row.id, None)


def sent_items(
    rows: Sequence[SentRow], live: Mapping[str, str | None] | None = None
) -> tuple[SentItem, ...]:
    """``rows`` as items; with ``live`` (instance -> its uuid), mark stale incarnations.

    A row is current when its instance is in ``live`` with the same uuid.
    Without ``live`` every row is current (the per-container tab already
    filtered to the live incarnation).
    """
    items: list[SentItem] = []
    for row in rows:
        gone = None
        if live is not None:
            if row.instance not in live:
                gone = "container destroyed"
            elif live[row.instance] != row.uuid:
                gone = "earlier incarnation (container recreated)"
        items.append(SentItem(row, gone))
    return tuple(items)


def read_sent(
    prefix: str,
    *,
    instance: str | None = None,
    uuid: str | None = None,
    live: Mapping[str, str | None] | None = None,
    scope: RemoteRepoScope | None = None,
) -> tuple[SentItem, ...]:
    """Read the Sent records on demand: one container's current incarnation, or a repo's all.

    With ``instance`` the rows are that container's incarnation ``uuid`` (none
    when its uuid is unknown); otherwise every row of ``prefix``, marked against
    ``live`` (instance -> uuid of the containers that exist now).
    """
    from jailbee.outbox import sent, sent_view

    if instance is not None and uuid is None:
        return ()
    rows = sent.list_records(container_prefix=prefix, uuid=uuid if instance is not None else None)
    return sent_items(sent_view.in_scope(rows, scope), live)


def _sent_when(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%m-%d %H:%M")


def _sent_target(row: SentRow) -> str:
    return f"{row.repo}#{row.target}" if row.target is not None else row.repo


def _sent_row(item: SentItem, state: OutboxState, width: int) -> Row:
    from jailbee.outbox import sent_view

    row = item.row
    mark = "†" if item.gone else " "
    flag = "?" if row.state == "uncertain" else " "
    by = "orch" if row.publisher == "orchestrator" else "user"
    parts = [f"{mark}{flag}{_sent_when(row.sent_at)}", by.ljust(4)]
    if state.sent_repo:
        parts.append(_clean(row.container or row.instance))
    parts += [f"{row.outbox}/{row.kind}", _clean(_sent_target(row)), sent_view.summary(row)]
    text = Text("  ".join(parts), no_wrap=True)
    if row.state == "uncertain":
        text.append("  ⚠ uncertain", style="yellow")
    if item.gone:
        text.stylize("dim")
    return Row(sent_key(item), 0, _fit(text, width, 0), False, "sent")


def sent_rows(state: OutboxState, width: int) -> tuple[Row, ...]:
    return tuple(_sent_row(item, state, width) for item in state.sent)


def find_sent(state: OutboxState, key: RowKey | None) -> SentItem | None:
    if key is None or key[1] != "sent":
        return None
    return next((i for i in state.sent if i.row.id == key[2]), None)


def sent_preview_lines(state: OutboxState, key: RowKey | None) -> list[Text]:
    """The full record of the cursor row: its fields, the URL and the whole content."""
    from jailbee.outbox import sent_view

    item = find_sent(state, key)
    if item is None:
        return []
    lines = [Text(line) for line in sent_view.show_lines(item.row)]
    if item.gone:
        lines.insert(1, Text(f"Note:       {item.gone}", style="yellow"))
    return lines


def visible_rows(state: OutboxState, width: int) -> tuple[Row, ...]:
    if state.tab == "sent":
        return sent_rows(state, width)
    from jailbee.outbox.sent import short_name

    rows: list[Row] = []
    many = len(state.containers) > 1
    for container in state.containers:
        display = _clean(short_name(container.name, state.prefix))
        if container.error:
            header = Text(f"{display}  ⚠ {_clean(container.error)}", style="yellow")
            rows.append(Row(None, 0, _fit(header, width, 0), False, "header"))
            continue
        if many:
            header = Text(display, style="bold")
            rows.append(Row(None, 0, _fit(header, width, 0), False, "header"))
        for proposal in container.proposals:
            rows.append(_build_proposal_row(container, proposal, state, width))
            if (container.name, proposal.id, None, None) not in state.expanded:
                continue
            for action in proposal.actions:
                rows.append(_action_row(container, proposal, action, state, width))
                if (container.name, proposal.id, action.index, None) not in state.expanded:
                    continue
                for comment in action.comments:
                    rows.append(_comment_row(container, proposal, action, comment, state, width))
        for note in container.warnings:
            rows.append(
                Row(None, 1, _fit(Text(_clean(note), style="dim"), width, 1), False, "note")
            )
    return tuple(rows)


def _body_lines(body: str | None, markdown: bool, width: int) -> list[Text]:
    if not body:
        return []
    if markdown:
        from jailbee.outbox.markdown_view import render_markdown

        return [Text.from_ansi(line) for line in render_markdown(body, width=width)]
    return [Text(line) for line in _clean(body).split("\n")]


def _action_preview(action: ActionItem, width: int) -> list[Text]:
    kind, repo, target = _clean(action.kind), _clean(action.repo), _clean(action.target)
    head = f"Action {action.index}: {kind} {repo} {target} [{_clean(action.state)}]"
    lines = [Text(head)]
    if action.title is not None:
        lines.append(Text(f"Title: {_clean(action.title)}"))
    lines.extend(_body_lines(action.body, action.markdown, width))
    if action.receipt:
        lines.append(Text(f"Receipt: {_clean(action.receipt)}"))
    for comment in action.comments:
        lines.extend(_comment_preview(comment, width))
    return lines


def _comment_preview(comment: CommentItem, width: int) -> list[Text]:
    return [
        Text(f"Comment {comment.index}: {_clean(comment.label)}"),
        *_body_lines(comment.text, True, width),
    ]


def attachment_uses(attachment: AttachmentView) -> list[str]:
    """Where ``attachment`` is placed, one ``action N [comment M] line L`` per use."""
    return [
        f"action {u.action_index}"
        + (f" comment {u.comment_index}" if u.comment_index is not None else "")
        + f" line {u.line}"
        for u in attachment.uses
    ]


def preview_attachments(
    proposal: ProposalItem, action_index: int | None
) -> tuple[tuple[AttachmentView, ...], tuple[AttachmentUploadView, ...]]:
    """The attachments and uploads a preview of ``proposal`` shows.

    The whole proposal (``action_index`` None) shows all of them; an action
    shows only the attachments it uses, and only the uploads of those
    attachments (matched by content hash). Both dashboards preview through this.
    """
    if action_index is None:
        return proposal.attachments, proposal.uploads
    attachments = tuple(
        a for a in proposal.attachments if any(u.action_index == action_index for u in a.uses)
    )
    shown = {a.sha256 for a in attachments}
    return attachments, tuple(u for u in proposal.uploads if u.sha256 in shown)


def preview_lines(state: OutboxState, key: RowKey | None, width: int) -> tuple[Text, ...]:
    lines: list[Text] = []
    if state.tab == "sent" and state.question is None:
        lines.extend(sent_preview_lines(state, key))
        if state.status:
            lines.append(Text(""))
            lines.extend(Text(_clean(line)) for line in state.status)
        return tuple(lines)
    found = find_proposal(state, key)
    if state.question is not None:
        lines.extend(Text(_clean(line)) for line in state.question.lines)
    elif found is not None and key is not None:
        _, proposal = found
        if state.raw:
            lines.extend(Text(_clean(line)) for line in proposal.raw_text.splitlines())
        elif key[2] is None:
            if proposal.error:
                lines.append(Text(_clean(proposal.error), style="yellow"))
            if proposal.edit_block:
                lines.append(Text(_clean(proposal.edit_block)))
            for action in proposal.actions:
                lines.extend(_action_preview(action, width))
        else:
            target = next((a for a in proposal.actions if a.index == key[2]), None)
            if target is not None and key[3] is None:
                lines.extend(_action_preview(target, width))
            elif target is not None:
                comment = next((c for c in target.comments if c.index == key[3]), None)
                if comment is not None:
                    lines.extend(_comment_preview(comment, width))
    if found is not None and key is not None and state.question is None and not state.raw:
        attachments, uploads = preview_attachments(found[1], key[2])
        for attachment in attachments:
            uses = ", ".join(attachment_uses(attachment))
            lines.append(
                Text(
                    f"Attachment {_clean(attachment.id)}: {_clean(attachment.name)} "
                    f"({_clean(attachment.content_type)}, {attachment.size} bytes)"
                )
            )
            lines.append(Text(f"SHA256: {_clean(attachment.sha256)}; uses: {uses}"))
        for upload in uploads:
            lines.append(
                Text(
                    f"Upload {_clean(upload.blob)} to "
                    f"{_clean(upload.host)}/{upload.repository_id}: "
                    f"{_clean(upload.state)}; URL: {_clean(upload.url or '-')}"
                )
            )
    if state.status:
        if lines:
            lines.append(Text(""))
        lines.extend(Text(_clean(line)) for line in state.status)
    return tuple(lines)


def delete_scope_lines(state: OutboxState, keys: Iterable[RowKey]) -> tuple[str, ...]:
    from jailbee.outbox.sent import short_name

    chosen = set(keys)
    many = len(state.containers) > 1
    lines: list[str] = []
    for container in state.containers:
        prefix = f"{_clean(short_name(container.name, state.prefix))}: " if many else ""
        for proposal in container.proposals:
            whole = (container.name, proposal.id, None, None)
            pid = _clean(proposal.id)
            if whole in chosen:
                suffix = "whole, journal archived" if proposal.delete_archive else "whole"
                lines.append(f"{prefix}{pid} ({suffix})")
                continue
            for action in proposal.actions:
                akey = (container.name, proposal.id, action.index, None)
                if akey in chosen:
                    extra = [i for i in (action.delete_scope or ()) if i != action.index]
                    dep = ""
                    if extra:
                        word = "dependent" if len(extra) == 1 else "dependents"
                        dep = f" + {word} {', '.join(str(i) for i in extra)}"
                    lines.append(
                        f"{prefix}{pid} action {action.index} ({_clean(action.kind)}){dep}"
                    )
                    continue
                for comment in action.comments:
                    if (container.name, proposal.id, action.index, comment.index) in chosen:
                        where = (
                            f"{comment.path}:{comment.line}"
                            if comment.path is not None and comment.line is not None
                            else comment.label
                        )
                        lines.append(
                            f"{prefix}{pid} action {action.index} comment {comment.index} "
                            f"({_clean(where)})"
                        )
    return tuple(lines)


def outbox_hint(state: OutboxState, *, standalone: bool) -> str:
    if state.question is not None:
        return "↑/↓ choose · Enter confirm · Esc cancel"
    ab = state.abilities
    if state.tab == "sent":
        parts = ["↑/↓ move", "o open URL", "v view", "f full screen"]
        if not state.sent_repo:
            parts.append("Tab Outbox")
        return " · ".join([*parts, "r refresh", "Esc close"])
    if standalone:
        return _standalone_hint(ab)
    parts = ["↑/↓ move", "Enter open", "Space mark"]
    if state.sent:
        parts.append("Tab Sent")
    if ab.delete:
        parts.append("d delete")
    if ab.publish or ab.publish_hand_off or ab.create_pr:
        parts.append("p publish")
    if ab.clear:
        parts.append("X clear")
    parts += ["v view", "f full screen", "m manifest"]
    if standalone and ab.scope:
        parts.append("a all repos")
    parts.append("r refresh")
    parts.append("q quit" if standalone else "Esc close")
    return " · ".join(parts)


def _standalone_hint(ab: Abilities) -> str:
    """The full-screen app's hint: quit first, short labels, fits 96 columns with every ability.

    96 is the content width of the box at 100 terminal columns; ↑/↓ and Enter
    (open) are left out as the conventional keys.
    """
    parts = ["q quit", "Space mark"]
    if ab.delete:
        parts.append("d delete")
    if ab.publish or ab.publish_hand_off or ab.create_pr:
        parts.append("p publish")
    if ab.clear:
        parts.append("X clear")
    parts += ["v view", "f full", "m raw"]
    if ab.scope:
        parts.append("a all repos")
    parts.append("r refresh")
    return "  ".join(parts)


def outbox_ls_argv(name: str | None, *, all_repos: bool = False) -> list[str]:
    argv = ["outbox", "ls"]
    if name is not None:
        argv.append(name)
    if all_repos:
        argv.append("--all-repos")
    return [*argv, "-o", "json"]


def outbox_plan_argv(name: str, proposal: str, revision: str) -> list[str]:
    return [
        "outbox", "apply", name, proposal, "--dry-run", "--foreign",
        "--revision", revision, "-o", "json",
    ]  # fmt: skip


def outbox_apply_argv(
    name: str,
    proposal: str,
    revision: str,
    *,
    yes: bool,
    draft: bool = False,
    foreign: bool = False,
) -> list[str]:
    argv = ["outbox", "apply", name, proposal, "--revision", revision]
    if yes:
        argv.append("-y")
    if draft:
        argv.append("--draft")
    if foreign:
        argv.append("--foreign")
    return argv


def outbox_drop_argv(
    name: str,
    proposal: str,
    revision: str,
    *,
    action: int | None = None,
    comment: int | None = None,
    with_dependents: bool = False,
    archive_journal: bool = False,
) -> list[str]:
    argv = ["outbox", "drop", name, proposal]
    if action is not None:
        argv += ["--action", str(action)]
    if comment is not None:
        argv += ["--comment", str(comment)]
    if with_dependents:
        argv.append("--with-dependents")
    if archive_journal:
        argv.append("--archive-journal")
    return [*argv, "--yes", "--revision", revision]


def clear_prepare_argv(name: str) -> list[str]:
    return ["outbox", "clear", name, "--prepare-snapshot"]


def clear_approved_argv(name: str, token: str) -> list[str]:
    return ["outbox", "clear", name, "--approved-snapshot", token, "--yes"]
