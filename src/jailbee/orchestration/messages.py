"""Broker handlers for messages between an orchestrator and its children."""

from __future__ import annotations

import hashlib
import re
from typing import TYPE_CHECKING

from jailbee import lifecycle, sync
from jailbee.git import GitError
from jailbee.incus import IncusError
from jailbee.orchestration import finishing, labels, outbox
from jailbee.orchestration.actions import (
    CHILD_EXEC_TIMEOUT_S,
    CHILD_TRANSPORT_TIMEOUT_S,
    ActionContext,
    Node,
    Outcome,
    done,
    refused,
)
from jailbee.orchestration.outbox import deliver
from jailbee.orchestration.protocol import InboxMessage, MessageManifest, PendingFinish, new_host_id
from jailbee.sync import SyncError

if TYPE_CHECKING:
    from jailbee.orchestration.protocol import Manifest


def _recipient_uuid(target: Node) -> str | None:
    return target.config.get("volatile.uuid")


def original_reply_ref(ctx: ActionContext, recipient: Node, ref: str | None) -> str | None:
    """Map `in_reply_to` naming a relayed item back to the id its author gave it.

    The broker relays every message under a fresh host id, so a reply to an
    item read from the inbox names an id the reply's recipient never saw. When
    `ref` is a message in the replier's (`ctx.sender`'s) stored inbox that came
    from `recipient` and carries an `origin_id`, that original id is returned.
    Anything else — an original id, an unknown id, a store that cannot be
    read — passes through unchanged.
    """
    uuid = ctx.sender.config.get("volatile.uuid")
    if ref is None or not uuid:
        return ref
    from jailbee.orchestration.store import BrokerStore, StoreError, store_path

    path = store_path(ctx.root)
    if not path.exists():
        return ref
    try:
        stored = BrokerStore(path).get(uuid, ref)
    except StoreError:
        return ref
    if stored is None or stored.type != "message" or stored.from_name != recipient.short:
        return ref
    origin = stored.item.get("origin_id")
    return origin if isinstance(origin, str) and origin else ref


def relayed_checkpoint_id(ctx: ActionContext, manifest: MessageManifest) -> str:
    """The id of a relayed checkpoint text, the same when an unanswered request is repeated."""
    parts = "\0".join((ctx.sender.key, manifest.id, manifest.body))
    return "h-" + hashlib.sha256(parts.encode()).hexdigest()[:16]


def relay_checkpoint(ctx: ActionContext, manifest: MessageManifest, *, read: bool) -> Outcome:
    """Pass a child's checkpoint text on, as `read` history if the orchestrator need not act."""
    target = ctx.nodes.get(ctx.sender.config[labels.SPAWNED_BY])
    if target is None:
        return refused("your orchestrator no longer exists; message was not queued")
    return _relay(ctx, target, manifest, read=read, item_id=relayed_checkpoint_id(ctx, manifest))


def _relay(
    ctx: ActionContext,
    target: Node,
    manifest: MessageManifest,
    *,
    read: bool = False,
    item_id: str | None = None,
) -> Outcome:
    """Deliver to the target instance, parking only when store delivery is unavailable."""
    if not _recipient_uuid(target):
        return refused(f"cannot identify {target.short}; message was not queued")
    # Built from a dict: the wire name `from` is an alias, which mypy cannot see.
    msg = InboxMessage.model_validate(
        {
            "version": 1,
            "id": item_id or new_host_id(),
            "type": "message",
            "from": ctx.sender.short,
            "body": manifest.body,
            "kind": manifest.kind or "note",
            "in_reply_to": original_reply_ref(ctx, target, manifest.in_reply_to),
            "origin_id": manifest.id,
        }
    )
    result = deliver(
        ctx.incus,
        ctx.root,
        target.full,
        msg,
        running=target.running,
        uid=ctx.cfg.container_user.uid,
        now=ctx.now,
        seq=next(ctx.seq),
        recipient_uuid=_recipient_uuid(target),
        acked=read,
    )
    if result == "delivered":
        return done(f"delivered to {target.short}")
    return Outcome("queued", f"delivery to {target.short} is queued; the broker will retry")


def _from_orchestrator(ctx: ActionContext, manifest: MessageManifest) -> Outcome:
    if manifest.kind in ("decline", "defer"):
        if manifest.to is not None:
            return refused(f"a {manifest.kind} answers the broker; leave out `to`")
        return done(f"{manifest.kind} received")
    if manifest.to is None:
        if manifest.kind == "checkpoint":
            # The broker classifies the receipt before returning its final status.
            return done("self-checkpoint submitted")
        return refused("`to` is required for a message from an orchestrator")
    if manifest.request is not None:
        return refused("`request` answers the broker about your own session; leave out `to`")
    from jailbee.orchestration.watch import load_watch

    # A spawn is registered before its worker starts, even before Incus lists
    # the child. Do not claim delivery until startup has been confirmed.
    if any(
        entry.kind == "spawn"
        and not entry.confirmed
        and lifecycle.short_name(ctx.cfg, entry.child_full) == manifest.to
        for entry in load_watch(ctx.root).get(ctx.sender.full, [])
    ):
        return refused(
            f"child `{manifest.to}` is still being created; message was not queued; "
            "retry after creation finishes"
        )
    target = ctx.child(manifest.to)
    if isinstance(target, Outcome):
        return target
    return _relay(ctx, target, manifest)


_FULL_OID = re.compile(r"[0-9a-f]{40}")


def handle_done(ctx: ActionContext, manifest: MessageManifest) -> Outcome:
    """Check a child's `done` report, record its commit, then relay it.

    Nothing is recorded or relayed unless the work tree is clean, HEAD is on a
    branch and that branch was fetched to the host. Every exec into the child
    and the fetch from it are bounded (`CHILD_EXEC_TIMEOUT_S`,
    `CHILD_TRANSPORT_TIMEOUT_S`); an expiry is a refusal like any failure.
    """
    uid = ctx.cfg.container_user.uid
    full = ctx.sender.full
    bounded = ctx.incus.with_exec_timeout(CHILD_EXEC_TIMEOUT_S)
    try:
        repo_dir = lifecycle.container_repo_dir(ctx.cfg, bounded, full)
        if sync._container_status_dirty(bounded, full, repo_dir, uid=uid):
            return refused("uncommitted changes: commit everything before reporting done")
        # None also covers a failed exec, which cannot be told from a detached HEAD.
        branch = sync._container_current_branch(bounded, full, repo_dir, uid=uid)
    except (SyncError, GitError, IncusError) as exc:
        return refused(str(exc))
    if branch is None:
        return refused("detached HEAD: check out your branch before reporting done")
    try:
        fetched = sync.fetch_from_container(
            ctx.cfg,
            bounded,
            ctx.sender.short,
            branch=branch,
            tags="none",
            timeout=CHILD_TRANSPORT_TIMEOUT_S,
        )
    except (SyncError, GitError, IncusError) as exc:
        return refused(f"could not fetch your branch to the host: {exc}")
    oid = fetched.new_oid
    if not _FULL_OID.fullmatch(oid or ""):
        return refused(f"could not fetch your branch to the host: unexpected commit id `{oid}`")
    try:
        # STATE last: a crash in between never shows `done` without a commit.
        ctx.incus.config_set(full, labels.DONE_SHA, oid)
        ctx.incus.config_set(full, labels.STATE, labels.STATE_DONE)
    except IncusError as exc:
        return refused(f"could not record the done report: {exc}")
    orchestrator_full = ctx.sender.config[labels.SPAWNED_BY]
    target = ctx.nodes.get(orchestrator_full)
    if target is None:
        short = lifecycle.short_name(ctx.cfg, orchestrator_full)
        return refused(
            f"your orchestrator {short} no longer exists; your work is on the host "
            f"at {oid[:12]} and this container is kept"
        )
    item = PendingFinish(
        version=1,
        type="finish",
        id=manifest.id,
        child_full=full,
        child_short=ctx.sender.short,
        branch=branch,
        done_sha=oid,
        body=manifest.body,
        in_reply_to=original_reply_ref(ctx, target, manifest.in_reply_to),
        uid=uid,
    )
    # Before any cleanup marker: a crash before the broker journals/replies
    # must conservatively keep the child, even if its outbox disappears.
    from jailbee.orchestration.state import atomic_write_text

    atomic_write_text(finishing.reply_path(ctx, ctx.sender), "{}\n")
    if target.running and not outbox.has_pending(ctx.root, target.full):
        # Persist intent before a destroy marker can exist: a broker crash
        # before the store insert must leave a retryable delivery gate.
        pending = finishing.park(ctx, target, item)
        msg, summary = finishing.complete(ctx, ctx.sender, target, item)
        outbox.save_pending(pending, item, recipient_uuid=_recipient_uuid(target), completed=msg)
        from jailbee.orchestration.store import StoreError

        try:
            inserted = outbox.insert_into_store(
                ctx.root, target.full, msg, recipient_uuid=_recipient_uuid(target)
            )
        except StoreError:
            inserted = False
        if inserted:
            pending.unlink(missing_ok=True)
        return done(summary)
    finishing.park(ctx, target, item)
    return Outcome(
        "queued",
        f"{target.short} is not running or busy; your work is on the host "
        f"at {oid[:12]} and is imported when it is delivered",
    )


def _from_child(ctx: ActionContext, manifest: MessageManifest) -> Outcome:
    full = ctx.sender.config[labels.SPAWNED_BY]
    short = lifecycle.short_name(ctx.cfg, full)
    if manifest.to is not None and manifest.to != short:
        return refused("a child can only message its orchestrator")
    if manifest.kind in ("decline", "defer"):
        # Answers the broker, which keeps the reason in the orchestrator's history.
        return done(f"{manifest.kind} received")
    if manifest.kind == "done":
        target = ctx.nodes.get(full)
        if target is not None and not _recipient_uuid(target):
            return refused(f"cannot identify {short}; done report was not queued")
        return handle_done(ctx, manifest)
    target = ctx.nodes.get(full)
    if target is None:
        return refused(f"your orchestrator {short} no longer exists; message was not queued")
    if manifest.kind == "checkpoint" and _recipient_uuid(target):
        # Relayed once the broker knows whether it acts on it itself (`relay_checkpoint`).
        return done("checkpoint received")
    return _relay(ctx, target, manifest)


def handle_message(ctx: ActionContext, manifest: Manifest) -> Outcome:
    if not isinstance(manifest, MessageManifest):
        return refused("not a message manifest")
    if ctx.role() == "child":
        return _from_child(ctx, manifest)
    return _from_orchestrator(ctx, manifest)
