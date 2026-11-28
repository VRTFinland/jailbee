"""Import a finished child's work before reporting it to its orchestrator."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import replace
from typing import TYPE_CHECKING

from jailbee.incus import IncusError
from jailbee.orchestration import labels
from jailbee.orchestration.protocol import (
    InboxMessage,
    PendingFinish,
    finish_file_name,
    new_host_id,
)
from jailbee.orchestration.state import pending_dir

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator
    from datetime import datetime
    from pathlib import Path

    from jailbee.incus import Incus
    from jailbee.orchestration.actions import ActionContext, Node


def reply_path(ctx: ActionContext, child: Node) -> Path:
    """Durable gate from accepting done until its status reaches the child."""
    return ctx.root / "done-replies" / f"{child.full}.json"


def _destroy_allowed(ctx: ActionContext, orchestrator: Node) -> bool:
    from dataclasses import replace

    grant = replace(ctx, sender=orchestrator).grant()
    return grant is not None and "destroy" in grant.operations


def complete(
    ctx: ActionContext, child: Node | None, orchestrator: Node, item: PendingFinish
) -> tuple[InboxMessage, str]:
    """Import and mark for later cleanup; never write to an inbox here."""
    from jailbee import lifecycle, submodules, sync
    from jailbee.git import GitError
    from jailbee.orchestration import child_outbox, importing
    from jailbee.orchestration.actions import CHILD_EXEC_TIMEOUT_S, _child_head

    error: str | None = None
    kept_reason: str | None = None
    imported: importing.Imported | str
    policy = "keep" if child is None else labels.on_done_of(child.config)
    ref: str | None = None
    oid: str | None = None
    warning: str | None = None
    if child is None:
        error = (
            f"child {item.child_short} no longer exists; its branch is on the host at "
            f"refs/jailbee/{item.child_short}/{item.branch} ({item.done_sha[:12]})"
        )
    elif child.config.get(labels.SPAWNED_BY) != orchestrator.full:
        error = f"stale done report: {item.child_short} is no longer this orchestrator's child"
    elif (
        child.config.get(labels.LAST_IMPORT) == item.done_sha
        # Open dangling gitlinks (#194) are rechecked by a new transport: the
        # recovery (a submodule branch) leaves the superproject SHA unchanged.
        and not child.config.get(submodules.DANGLING_GITLINKS_LABEL)
        and importing.imported_ref_matches(
            ctx, orchestrator, f"refs/jailbee/from/{item.child_short}/{item.branch}", item.done_sha
        )
    ):
        ref = f"refs/jailbee/from/{item.child_short}/{item.branch}"
        oid = item.done_sha
    elif not child.running:
        error = f"{item.child_short} is stopped; restart it and send import"
    else:
        bounded = ctx.incus.with_exec_timeout(CHILD_EXEC_TIMEOUT_S)
        try:
            repo_dir = lifecycle.container_repo_dir(ctx.cfg, bounded, child.full)
            branch = sync._container_current_branch(
                bounded, child.full, repo_dir, uid=ctx.cfg.container_user.uid
            )
            if branch != item.branch or _child_head(ctx, child) != item.done_sha:
                error = "child branch or HEAD changed since done; send a new done report"
        except (sync.SyncError, GitError, IncusError) as exc:
            error = str(exc)
        if error is None:
            ctx.pulse()
            imported = importing.import_child(ctx, child=child, orchestrator=orchestrator)
            if isinstance(imported, str):
                error = imported
            elif imported.oid != item.done_sha or imported.ref != (
                f"refs/jailbee/from/{item.child_short}/{item.branch}"
            ):
                error = "child branch or HEAD changed during import; send a new done report"
            else:
                ref, oid, warning = imported.ref, imported.oid, imported.warning
    body = item.body
    dangling_reason: str | None = None
    if warning is not None:
        # Only the child may still hold the old submodule commits: keep it.
        body += "\n\n" + warning
        dangling_reason = (
            "submodule gitlinks dangle; recover them in the child before destroying it"
        )
        kept_reason = dangling_reason
    if child is not None:
        # The host outbox store answers for a running and a stopped child alike.
        try:
            pending = child_outbox.probe(child.config.get("volatile.uuid"))
        except child_outbox.ChildOutboxError:
            kept_reason = child_outbox.unchecked(child.short)
        else:
            if pending.count:
                kept_reason = child_outbox.describe(child.short, pending)
                if pending.summaries:
                    body += "\n\n" + "\n".join(pending.summaries)
    if dangling_reason is not None and kept_reason != dangling_reason:
        # Another reason (e.g. the child outbox) must not hide this one.
        kept_reason = f"{dangling_reason}; {kept_reason}"
    if kept_reason is not None:
        body += "\n\n" + kept_reason
        policy = "keep"
    if error is not None:
        policy = "keep"
    elif policy == "destroy" and not _destroy_allowed(ctx, orchestrator):
        kept_reason = "orchestrator no longer has destroy permission"
        policy = "keep"
    elif policy == "destroy" and child is not None and oid is not None:
        try:
            ctx.incus.config_set(child.full, labels.PENDING_DESTROY, oid)
        except IncusError as exc:
            # The import succeeded, but cleanup must not hide the done report.
            kept_reason = f"could not schedule destruction: {exc}"
            policy = "keep"
    msg = InboxMessage.model_validate(
        {
            "version": 1,
            "id": new_host_id(),
            "type": "message",
            "from": item.child_short,
            "body": body,
            "kind": "done",
            "in_reply_to": item.in_reply_to,
            "origin_id": item.id,
            "imported_ref": ref,
            "imported_sha": oid,
            "import_error": error,
            "on_done": policy,
            "on_done_reason": kept_reason,
        }
    )
    if error is not None:
        summary = (
            f"done reported to {orchestrator.short} at {item.done_sha[:12]}, but the "
            f"import failed: {error}; this container is kept"
        )
        if kept_reason is not None:
            summary += f" ({kept_reason})"
    else:
        ending = "will be destroyed" if policy == "destroy" else "is kept"
        if kept_reason is not None:
            ending += f" ({kept_reason})"
        summary = f"imported into {orchestrator.short} at {str(oid)[:12]}; this container {ending}"
        if warning is not None:
            summary += f"\n\n{warning}"
    return msg, summary


def flush_callback(ctx: ActionContext) -> Callable[[PendingFinish], InboxMessage]:
    """Complete a queued report with the recipient as the orchestrator."""

    def finish(item: PendingFinish) -> InboxMessage:
        msg, _ = complete(ctx, ctx.nodes.get(item.child_full), ctx.sender, item)
        return msg

    return finish


def park(ctx: ActionContext, orchestrator: Node, item: PendingFinish) -> Path:
    """Keep a finish item in the same causal queue as ordinary inbox messages."""
    path = pending_dir(ctx.root, orchestrator.full) / finish_file_name(
        item, ctx.now, seq=next(ctx.seq)
    )
    from jailbee.orchestration.outbox import save_pending

    save_pending(path, item, recipient_uuid=orchestrator.config.get("volatile.uuid"))
    return path


def settle_destroys(ctx: ActionContext) -> None:
    from jailbee.orchestration.watch import mutation_locked

    with mutation_locked(ctx.root):
        _settle_destroys_locked(ctx)


def _settle_destroys_locked(ctx: ActionContext) -> None:
    """Destroy only after delivery, reply, journal and outbox cleanup finished."""
    from jailbee import lifecycle
    from jailbee.orchestration import idle_cleanup, outbox
    from jailbee.orchestration.actions import destroy_guard, refresh_guard
    from jailbee.orchestration.state import purge_pending

    if not ctx.sender.running or outbox.has_pending(ctx.root, ctx.sender.full):
        return
    # A stale finish may have been quarantined in this same broker round,
    # after the orphan-notice pass. Its child must survive until notified.
    quarantined: set[str] = set()
    directory = pending_dir(ctx.root, ctx.sender.full)
    for path in directory.glob("*.finish.json.bad"):
        try:
            pending = outbox.load_pending(path)
            quarantined.add(PendingFinish.model_validate(pending.item).child_full)
        except ValueError:
            continue
        except OSError:
            logging.getLogger(__name__).warning(
                "cannot inspect quarantined finish %s; deferring cleanup", path
            )
            return
    for child in ctx.children():
        ctx.pulse()  # each destroy may take a while (#123)
        if child.full in quarantined:
            continue
        marker = child.config.get(labels.PENDING_DESTROY)
        if not marker:
            continue
        rows = ctx.incus.list_containers()
        current = next((row for row in rows if row.get("name") == child.full), None)
        config = current.get("config") if current else None
        if not isinstance(config, dict) or config.get(labels.PENDING_DESTROY) != marker:
            continue
        child = replace(child, config=config)
        if reply_path(ctx, child).exists() or outbox.has_pending(ctx.root, child.full):
            continue
        if refresh_guard(child) is not None:
            continue
        reason: str | None
        if not _destroy_allowed(ctx, ctx.sender):
            reason = "orchestrator no longer has destroy permission"
        elif child.config.get(labels.LAST_IMPORT) != marker:
            reason = "the imported commit changed"
        else:
            reason = destroy_guard(ctx, child)
        if reason is not None:
            body = f"child {child.short} was kept instead of destroyed: {reason}"
        else:
            try:
                cleanup = idle_cleanup.prepare(ctx, child)
            except OSError:
                logging.getLogger(__name__).exception(
                    "broker: could not prepare idle cleanup for %s; deferring destroy", child.full
                )
                continue
            try:
                lifecycle.destroy_container(ctx.cfg, ctx.incus, child.full, force=True)
            except Exception as exc:
                if cleanup is not None:
                    cleanup.unlink(missing_ok=True)
                body = f"child {child.short} could not be destroyed: {exc}"
            else:
                idle_cleanup.settle(ctx.root, cleanup)
                purge_pending(ctx.root, child.full)
                if isinstance(ctx.nodes, dict):
                    ctx.nodes.pop(child.full, None)
                continue
        ctx.incus.config_unset_checked(child.full, labels.PENDING_DESTROY)
        msg = InboxMessage.model_validate(
            {
                "version": 1,
                "id": new_host_id(),
                "type": "message",
                "from": child.short,
                "kind": "note",
                "body": body,
            }
        )
        outbox.deliver(
            ctx.incus,
            ctx.root,
            ctx.sender.full,
            msg,
            running=True,
            uid=ctx.cfg.container_user.uid,
            now=ctx.now,
            seq=next(ctx.seq),
            recipient_uuid=ctx.sender.config.get("volatile.uuid"),
        )


def notify_orphaned_finishes(
    incus: Incus,
    root: Path,
    present: Collection[str],
    running: Collection[str],
    *,
    now: datetime,
    seq: Iterator[int],
    identities: dict[str, str] | None = None,
) -> set[str]:
    """Tell surviving workers about undeliverable reports before purging them.

    A notified report's file is removed. An item whose notice fails (the child
    vanished between listing and now) is logged and its file kept; the names of
    the vanished orchestrators that still hold such files are returned, so the
    caller leaves them unpurged and the next round retries.
    """
    from jailbee.orchestration import outbox

    retry: set[str] = set()
    base = root / "pending"
    if not base.is_dir():
        return retry
    for directory in base.iterdir():
        if not directory.is_dir():
            continue
        paths = list(directory.glob("*.finish.json.bad"))
        if directory.name not in present:
            paths.extend(directory.glob("*.finish.json"))
        for path in sorted(paths):
            try:
                pending = outbox.load_pending(path)
                item = PendingFinish.model_validate(pending.item)
            except (OSError, ValueError):
                continue
            if item.child_full not in present:
                continue
            reason = (
                "was replaced or its identity could not be verified"
                if path.name.endswith(".bad")
                else "was destroyed"
            )
            result = (
                "the completed report could not be delivered"
                if pending.completed is not None
                else "your work was not imported and this container is kept"
            )
            notice_key = f"{directory.name}\0{path.name}\0{item.child_full}\0{item.id}"
            notice_id = "h-" + hashlib.sha256(notice_key.encode()).hexdigest()
            msg = InboxMessage.model_validate(
                {
                    "version": 1,
                    "id": notice_id,
                    "type": "message",
                    "kind": "note",
                    "from": directory.name,
                    "body": f"your orchestrator {directory.name} {reason}; {result}",
                }
            )
            try:
                incus.config_unset_checked(item.child_full, labels.PENDING_DESTROY)
                outbox.deliver(
                    incus,
                    root,
                    item.child_full,
                    msg,
                    running=item.child_full in running,
                    uid=item.uid,
                    now=now,
                    seq=next(seq),
                    recipient_uuid=(identities or {}).get(item.child_full),
                )
                if path.name.endswith(".bad"):
                    path.rename(path.with_name("." + path.name + ".notified"))
                else:
                    path.unlink(missing_ok=True)
            except (IncusError, OSError, ValueError) as exc:
                logging.getLogger(__name__).warning(
                    "broker: notifying %s of the destroyed orchestrator %s failed: %s",
                    item.child_full,
                    directory.name,
                    exc,
                )
                retry.add(directory.name)
                continue
    return retry
