"""Per-dialog adapter for the shared Outbox controller; no publication logic here."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Sequence
from dataclasses import asdict
from typing import TYPE_CHECKING, Any, cast

from jailbee.dashboard import outbox as dob
from jailbee.dashboard.accounts import CliResult
from jailbee.dashboard.commands import check_dashboard_command
from jailbee.dashboard.jobs import JobResult
from jailbee.dashboard.outbox_flow import _MARK_PROPOSAL, Intent, OutboxController
from jailbee.outbox.inspect import safe_text
from jailbee.remote_ssh.router import RouteError
from jailbee.web.protocol import VIEW_TIMEOUT_SECONDS

if TYPE_CHECKING:
    from jailbee.outbox.sent import SentRow
    from jailbee.web.actions import BrowserActions
    from jailbee.web.protocol import GetActionView


class WebOutboxRunner:
    def __init__(self, actions: BrowserActions, name: str, dialog_id: str) -> None:
        self.actions = actions
        self.name = name
        self.dialog_id = dialog_id
        self.lock = threading.RLock()
        self.pending: dict[int, Callable[[JobResult], None]] = {}
        self.sent: tuple[dob.SentItem, ...] = ()
        self.started: list[dict[str, Any]] = []
        self.closed = False
        self.watching = False
        self.task: object | None = None

    def group(self) -> Any:
        group = next(
            (
                g
                for g in self.actions.view_groups()
                if g.prefix == self.name or any(c.name == self.name for c in g.containers)
            ),
            None,
        )
        if group is None or group.repo_root is None:
            raise ValueError("Outbox unavailable or outside repository scope")
        if self.actions.ctx.deps.action_policy.commands.mode == "disabled":
            raise ValueError("Outbox unavailable: commands disabled")
        return group

    def permitted(self, argv: Sequence[str]) -> bool:
        try:
            self.group()
            check_dashboard_command(
                argv,
                self.actions.ctx.deps.action_policy.policy,
                transport="web",
                excluded_prefixes=self.actions.ctx.scope.excluded,
                approved_outbox=True,
            )
        except (ValueError, RouteError):
            return False
        return True

    def run_quiet(self, argv: Sequence[str]) -> CliResult:
        self.group()
        if list(argv[:2]) == ["outbox", "drop"]:
            self.actions.audit("action_run", " ".join(argv))
        from jailbee.web.actions import host_environment

        reply = self.actions.ctx.hub.source.action_view(
            "outbox",
            self.name,
            sorted(self.actions.ctx.scope.excluded),
            timeout=VIEW_TIMEOUT_SECONDS - 5,
            argv=list(argv),
            environment=host_environment(),
        )
        if reply.error:
            return CliResult(False, reply.error)
        payload = reply.rows[0] if reply.rows else {}
        if "listing" in payload:
            from datetime import datetime

            from jailbee.outbox.sent import SentRow

            items = []
            for item in payload.get("sent", []):
                row = dict(item["row"])
                row["sent_at"] = datetime.fromisoformat(row["sent_at"])
                items.append(dob.SentItem(SentRow(**row), item.get("gone")))
            self.sent = tuple(items)
            return CliResult(True, "", json.dumps(payload["listing"]))
        return CliResult(
            payload.get("ok", False),
            payload.get("message", "Outbox unavailable"),
            payload.get("stdout", ""),
        )

    def run_quiet_later(
        self, key: str, label: str, argv: Sequence[str], on_done: Callable[[CliResult], None]
    ) -> None:
        if "--dry-run" not in argv:
            on_done(self.run_quiet(argv))
            return

        def run() -> None:
            try:
                result = self.run_quiet(argv)
            except Exception as exc:
                result = CliResult(False, str(exc))
            with self.lock:
                if not self.closed:
                    on_done(result)

        threading.Thread(target=run, daemon=True, name="outbox-quiet").start()

    def start(
        self,
        key: str,
        label: str,
        argv: Sequence[str],
        on_done: Callable[[JobResult], None],
        on_progress: Callable[[int, int], None] | None = None,
        *,
        approved_outbox: bool = False,
    ) -> None:
        group = self.group()
        reply = self.actions.start_command(
            f"outbox-{self.dialog_id}-{key}",
            list(argv),
            target=self.name,
            root=group.repo_root,
            prefix=group.prefix,
            originating_surface=f"outbox:{self.dialog_id}",
            approved_outbox=approved_outbox,
        )
        self.pending[reply.entry_id] = on_done
        self.started.append(reply.model_dump())
        from jailbee.web.actions import _on_loop

        _on_loop(self.actions.outbox_started.append, reply, token=self.actions._loop_token)
        _on_loop(self.watch, token=self.actions._loop_token)

    def watch(self) -> None:
        import asyncio

        from starlette.concurrency import run_in_threadpool

        if self.watching:
            return
        self.watching = True

        async def follow() -> None:
            try:
                while self.pending:
                    await asyncio.sleep(0.2)
                    await run_in_threadpool(self.poll)
            finally:
                self.watching = False

        self.task = asyncio.create_task(follow())

    def poll(self) -> None:
        with self.lock:
            self._poll()

    def _poll(self) -> None:
        source = self.actions.ctx.hub.source
        for entry_id, done in list(self.pending.items()):
            entry = source.action_entries().get(entry_id)
            refusal = source.action_rejection(entry_id)
            if refusal or (entry is not None and entry.finished):
                self.pending.pop(entry_id)
                done(
                    JobResult(
                        (entry.status or 0) if entry else 1,
                        (refusal or entry.error or "") if entry else refusal or "",
                        entry.output if entry else "",
                    )
                )

    def hand_off(self, argv: Sequence[str]) -> int | None:
        raise ValueError("Terminal hand-offs are unavailable in the web dashboard")

    def hand_off_diagnostic(self, argv: Sequence[str]) -> tuple[int | None, str | None]:
        return self.hand_off(argv), None

    def changed(self) -> None:
        pass


def _structured_preview(state: dob.OutboxState, key: dob.RowKey | None) -> dict[str, Any] | None:
    from jailbee.web.markdown_render import render_markdown

    found = dob.find_proposal(state, key)
    if not found or key is None or state.raw or state.tab != "outbox":
        return None
    proposal = found[1]
    actions = [a for a in proposal.actions if key[2] is None or a.index == key[2]]
    first = actions[0] if actions else None
    blocks = []
    for action in actions:
        body = ""
        if key[3] is None and action.body:
            text = safe_text(action.body)
            if action.markdown:
                body = render_markdown(text)
            else:
                import html

                body = f"<pre>{html.escape(text)}</pre>"
        comments = []
        for comment in action.comments:
            if key[3] is None or key[3] == comment.index:
                label = (
                    f"{comment.path}:{comment.line}"
                    if comment.path and comment.line
                    else comment.label
                )
                comments.append(
                    {"label": safe_text(label), "body": render_markdown(safe_text(comment.text))}
                )
        blocks.append(
            {
                "kind": safe_text(action.kind),
                "label": f"Action {action.index}: {safe_text(action.kind)}",
                "title": safe_text(action.title or ""),
                "html": body,
                "comments": comments,
                "state": safe_text(action.state),
                "receipt": safe_text(action.receipt) if action.receipt else None,
            }
        )
    shown_attachments, shown_uploads = dob.preview_attachments(proposal, key[2])
    attachments = [
        {
            "id": safe_text(a.id),
            "name": safe_text(a.name),
            "content_type": safe_text(a.content_type),
            "size": a.size,
            "sha256": safe_text(a.sha256),
            "uses": dob.attachment_uses(a),
        }
        for a in shown_attachments
    ]
    uploads = [
        {
            "blob": safe_text(u.blob),
            "host": safe_text(u.host),
            "repository_id": u.repository_id,
            "state": safe_text(u.state),
            "url": safe_text(u.url) if u.url else None,
        }
        for u in shown_uploads
    ]
    return {
        "title": safe_text((first.title if first else None) or dob.proposal_summary(proposal)),
        "kind": safe_text(proposal.kind),
        "target": safe_text(
            f"{first.repo}#{first.target}"
            if first and first.target
            else first.repo
            if first
            else proposal.id
        ),
        "proposal_id": safe_text(proposal.id),
        "source": safe_text(found[0].name),
        "action_count": len(proposal.actions),
        "comment_count": sum(len(action.comments) for action in proposal.actions),
        "state": safe_text(proposal.state),
        "blocks": blocks,
        "attachments": attachments,
        "uploads": uploads,
    }


RUN_INTENTS = frozenset({"publish", "delete", "delete-this", "answer"})
"""The dialog's intents that publish or drop something, or lead there."""


def outbox_view(actions: BrowserActions, message: GetActionView) -> dict[str, Any]:
    dialog_id = message.dialog_id
    if not dialog_id or not message.name:
        raise ValueError("An Outbox dialog and scope are required")
    if message.intent == "close":
        existing = actions.outboxes.pop(dialog_id, None)
        if existing:
            existing[0].closed = True
        return {}
    declined = message.intent == "answer" and message.value in {"cancel", "no"}
    if message.intent in RUN_INTENTS and not declined:
        # Before the dialog's own state changes: refused, it can be tried again.
        actions.ctx.hub.require_current()
    existing = actions.outboxes.get(dialog_id)
    if existing is None:
        if len(actions.outboxes) >= 8:
            raise ValueError("Close another Outbox dialog first")
        runner = WebOutboxRunner(actions, message.name, dialog_id)
        group = runner.group()
        container = message.name if message.name != group.prefix else None
        controller = OutboxController(
            runner,
            title=f"Outbox — {message.name}",
            container=container,
            prefix=group.prefix,
            standalone=False,
            on_change=lambda state: None,
            sent_loader=lambda: runner.sent,
            inline_publish=True,
            run_publish=lambda argv, done: runner.start(
                "publish", "Publishing", argv, done, approved_outbox=True
            ),
        )
        actions.outboxes[dialog_id] = (runner, controller)
    else:
        runner, controller = existing
    # Completion callbacks reload the same single-threaded controller.
    with runner.lock:
        return _locked_view(runner, controller, message, initial=existing is None)


def _sent_link_label(record: SentRow) -> str:
    number = f" #{record.target}" if record.target is not None else ""
    if record.outbox == "review":
        target = f"PR{number}"
        return {
            "review": f"Review on {target}",
            "reply": f"Reply on {target}",
            "comment": f"Comment on {target}",
            "comment_edit": f"{target} comment edit",
            "description": f"{target} description",
            "state": f"{target} state",
        }.get(record.kind, target)
    if record.outbox == "source":
        return f"PR{number}"
    if record.kind == "comment":
        return f"Comment on issue{number}"
    return f"Issue{number}"


def _locked_view(
    runner: WebOutboxRunner,
    controller: OutboxController,
    message: GetActionView,
    *,
    initial: bool,
) -> dict[str, Any]:
    if initial:
        controller.load()
    else:
        if runner.name != message.name:
            raise ValueError("Outbox scope changed; reopen the dialog")
        runner.group()
        runner.poll()
        if message.intent == "refresh":
            if not controller.state.busy and controller.state.question is None:
                controller.load()
        elif message.intent != "state":
            if message.intent not in {
                "expand",
                "collapse",
                "toggle",
                "mark",
                "delete",
                "delete-this",
                "publish",
                "preview",
                "raw",
                "answer",
                "cancel",
                "tab",
            }:
                raise ValueError("Unknown Outbox intent")
            if message.intent == "delete-this" and message.key is None:
                raise ValueError("An Outbox row is required")
            allowed = {row.key for row in dob.visible_rows(controller.state, 2000)}
            if message.key is not None and message.key not in allowed:
                raise ValueError("Outbox row is no longer visible")
            controller.intent(cast(Intent, message.intent), message.key, message.value)
    state = controller.state
    cursor = dob.active_cursor(state)
    rows = []
    group = runner.group()
    headers = iter(c for c in state.containers if c.error or len(state.containers) > 1)
    for row in dob.visible_rows(state, 2000):
        item: dict[str, Any] = {
            "key": row.key,
            "depth": row.depth,
            "text": safe_text(row.text.plain),
            "role": row.role,
            "markable": row.markable,
            "marked": row.key in state.marks,
            "expanded": row.key in state.expanded,
        }
        found = dob.find_proposal(state, row.key)
        item.update(
            kind="",
            title=safe_text(row.text.plain).strip(),
            target="",
            state="",
            has_children=dob.has_children(state, row.key),
        )
        if row.role == "header":
            header = next(headers, None)
            if header is not None:
                live = next(
                    (container for container in group.containers if container.name == header.name),
                    None,
                )
                from jailbee.outbox.sent import short_name

                item.update(
                    title=safe_text(
                        short_name(header.name, state.prefix)
                        + (f": {header.error}" if header.error else "")
                    ),
                    state=safe_text(live.state.lower()) if live else "",
                )
        if found and row.key:
            _, proposal = found
            action = next((a for a in proposal.actions if a.index == row.key[2]), None)
            if row.role == "proposal":
                first = proposal.actions[0] if proposal.actions else None
                target = (
                    f"{first.repo}#{first.target}"
                    if first
                    and first.target
                    and not (proposal.kind == "issue" and first.kind == "create")
                    else first.repo
                    if first
                    else proposal.id
                )
                applied = sum(a.state == "applied" for a in proposal.actions)
                item.update(
                    kind=safe_text(proposal.kind),
                    title=safe_text(proposal.error or dob.proposal_summary(proposal)),
                    target=safe_text(target),
                    state=safe_text(proposal.state),
                    state_label=(
                        f"applied {applied}/{len(proposal.actions)}"
                        if proposal.state == "partial"
                        else safe_text(proposal.state)
                    ),
                    draftable=proposal.draftable,
                    created_at=proposal.created_at,
                    action_count=len(proposal.actions),
                    comment_count=sum(len(a.comments) for a in proposal.actions),
                )
            elif action and row.role == "action":
                item.update(
                    kind=safe_text(action.kind),
                    title=safe_text(
                        f"review · {len(action.comments)} comments"
                        if action.kind == "review"
                        else f"reply to #{action.reply_to}"
                        if action.kind == "reply" and action.reply_to is not None
                        else action.kind
                    ),
                    target=safe_text(action.target),
                    state=safe_text(action.state),
                )
            elif action and row.role == "comment":
                comment = next((c for c in action.comments if c.index == row.key[3]), None)
                if comment:
                    item.update(
                        kind="comment",
                        title=safe_text(comment.text),
                        target=safe_text(
                            f"{comment.path}:{comment.line}"
                            if comment.path and comment.line
                            else comment.label
                        ),
                        state=safe_text(action.state),
                    )
        if row.role == "sent":
            sent = next((item for item in state.sent if dob.sent_key(item) == row.key), None)
            if sent:
                from jailbee.outbox.sent_view import summary

                record = sent.row
                item["sent"] = {
                    "timestamp": record.sent_at.isoformat(),
                    "publisher": safe_text(record.publisher),
                    "kind": safe_text(f"{record.outbox}/{record.kind}"),
                    "target": safe_text(
                        f"{record.repo}#{record.target}"
                        if record.target is not None
                        else record.repo
                    ),
                    "summary": safe_text(summary(record)),
                    "withdrawn": safe_text(sent.gone) if sent.gone else None,
                    "uncertain": record.state == "uncertain",
                }
                if record.url and record.url.startswith("https://"):
                    item["url"] = record.url
                    item["link_label"] = f"{_sent_link_label(record)} ↗"
        rows.append(item)
    started, runner.started = runner.started, []
    child_only_marks = bool(state.marks) and not any(k[2] is None for k in state.marks)
    status = [safe_text(s) for s in state.status]
    if child_only_marks and _MARK_PROPOSAL not in status:
        status.append(_MARK_PROPOSAL)
    return {
        "started": started,
        "title": state.title,
        "repo": state.prefix,
        "container_count": len(state.containers),
        "pending_count": sum(len(c.proposals) for c in state.containers),
        "sent_count": len(state.sent),
        "published_keys": list(state.published_keys),
        "marked_count": len({(k[0], k[1]) for k in state.marks}),
        "publish_count": sum(
            1
            for c in state.containers
            for p in c.proposals
            if (c.name, p.id, None, None) in state.marks
        ),
        "rows": rows,
        "cursor": cursor,
        "preview": [safe_text(line.plain) for line in dob.preview_lines(state, cursor, 2000)],
        "structured_preview": _structured_preview(state, cursor),
        "raw": state.raw,
        "tab": state.tab,
        "busy": state.busy,
        "status": status,
        "abilities": asdict(state.abilities),
        "question": asdict(state.question)
        if state.question and not state.publish_confirmation
        else None,
        "publish_confirmation": (
            {
                **asdict(state.publish_confirmation),
                "lines": state.question.lines if state.question else (),
            }
            if state.publish_confirmation
            else None
        ),
    }
