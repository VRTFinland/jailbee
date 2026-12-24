"""Manifest handling, child snapshots, and queued request settlement."""

from __future__ import annotations

import copy
import json
import logging
import time
from functools import partial
from typing import TYPE_CHECKING

from jailbee.orchestration import (
    broker_replies,
    broker_state,
    finishing,
    inbox_state,
    labels,
    publishing,
    query,
    socket_lifecycle,
    watch,
)
from jailbee.orchestration.actions import (
    GRANT_REVOKED,
    NOT_ALLOWED,
    ActionContext,
    Node,
    Outcome,
    dispatch,
    drain_queue,
    drop_queue,
    refused,
    settle_cancellations,
)
from jailbee.orchestration.checkpoint_messages import record_decision
from jailbee.orchestration.messages import relay_checkpoint
from jailbee.orchestration.outbox import flush_pending
from jailbee.orchestration.protocol import (
    DestroyManifest,
    MessageManifest,
    PublishManifest,
    RestartManifest,
    SpawnManifest,
    StopManifest,
)

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Callable

    from jailbee.orchestration.checkpoint import ChildCheckpoints
    from jailbee.orchestration.checkpoint_cycle import Decision
    from jailbee.orchestration.journal import Journal
    from jailbee.orchestration.protocol import Manifest

    # Journals an outcome, and in the same transaction what the last argument writes.
    type Record = Callable[[str, Outcome | None, Callable[[sqlite3.Connection], None] | None], None]

log = logging.getLogger(__name__)


def handle_manifest(
    ctx: ActionContext,
    memory: broker_state.BrokerMemory,
    *,
    ref: str,
    manifest: Manifest | None,
    outcome: Outcome | None,
    record: Record,
    reply: Callable[[str, Outcome], None],
    before_publish: Callable[[], None],
    label: str | None = None,
) -> Outcome | None:
    """Dispatch a parsed socket request, recording before replying or publishing.

    `outcome` is a preset refusal (parse failure); with a `manifest` and no
    preset the manifest is dispatched. `record` journals, together with what its
    third argument writes in the same transaction; `reply` delivers the
    status; `before_publish` is the caller's pre-activation hook.
    """
    if manifest is not None and outcome is None:
        try:
            outcome = dispatch(ctx, manifest)
        except Exception:
            # The detail goes to the container; the exception text stays in the log.
            log.exception("broker: %s: handler for %s failed", ctx.sender.full, label or ref)
            outcome = refused("broker error")
    if (
        isinstance(manifest, MessageManifest)
        and manifest.kind not in ("done", "decline", "defer")
        and outcome is not None
        and outcome.state in ("done", "queued")
        and ctx.role() == "child"
    ):
        watch.record_message(
            ctx.root,
            ctx.sender.config[labels.SPAWNED_BY],
            ctx.sender.full,
            manifest.kind or "note",
            manifest.body,
        )
    if isinstance(manifest, MessageManifest) and manifest.kind == "done" and outcome is not None:
        if outcome.state in ("done", "queued") and ctx.role() == "child":
            watch.cancel(ctx.root, ctx.sender.config[labels.SPAWNED_BY], ctx.sender.full)
        from jailbee.orchestration.state import atomic_write_text

        atomic_write_text(
            finishing.reply_path(ctx, ctx.sender),
            json.dumps({"ref": ref, "state": outcome.state, "detail": outcome.detail}),
        )
    delivered = outcome is not None and outcome.state in ("done", "queued")
    # A changed copy of the negotiations, with what it has to say: both are stored in the
    # transaction that journals the outcome, and only then used and said.
    checkpoint_update: ChildCheckpoints | None = None
    if delivered and isinstance(manifest, MessageManifest) and outcome is not None:
        if manifest.kind == "checkpoint":
            outcome, checkpoint_update = _checkpoint_reply(ctx, memory, manifest, outcome)
        elif manifest.kind in ("decline", "defer"):
            outcome, checkpoint_update = _decision_reply(ctx, memory, manifest, manifest.kind)
    # Journal before anything else: a crash after acting must never act again.
    record(ref, outcome, checkpoint_update.write if checkpoint_update is not None else None)
    if checkpoint_update is not None:
        memory.checkpoints = checkpoint_update
        checkpoint_update.adopted(ctx)
    if outcome is not None:
        broker_replies.watch_manifest(ctx, manifest, ref, outcome)
        _refresh_children_snapshot(ctx, manifest, outcome, memory)
        if isinstance(manifest, MessageManifest) and delivered and ctx.role() == "child":
            parent = ctx.nodes.get(ctx.sender.config[labels.SPAWNED_BY])
            if parent is not None:
                parent_ctx = memory.contexts.get(parent.key)
                if parent_ctx is not None:
                    if manifest.kind == "done":
                        memory.checkpoints.cancel(
                            parent.key,
                            memory.child_contexts.identity(ctx.sender),
                            wall=memory.wall(),
                        )
                    query.publish_context(memory, parent_ctx)
        reply(ref, outcome)
    is_publish = (
        isinstance(manifest, PublishManifest) and outcome is not None and outcome.state == "started"
    )
    try:
        before_publish()
    except Exception:
        if is_publish:
            publishing.abort_before_start(
                ctx,
                ref,
                "publish was not started: could not remove the request; retry with a new id",
            )
        raise
    if is_publish:
        assert isinstance(manifest, PublishManifest)
        try:
            worker = publishing.start(ctx, manifest)
            if worker is not None:
                memory.publish_threads.append(worker)
        except Exception:
            publishing.abort_before_start(
                ctx, ref, "publish worker could not start; retry with a new id"
            )
            raise
    return outcome


def _checkpoint_owner(ctx: ActionContext) -> Node | None:
    """The orchestrator whose checkpoint cycles cover the sender: itself or its parent."""
    if ctx.role() == "orchestrator":
        return ctx.sender
    return ctx.nodes.get(ctx.sender.config[labels.SPAWNED_BY]) if ctx.role() == "child" else None


STARTING = "the broker is still starting; send it again"


def _checkpoint_reply(
    ctx: ActionContext, memory: broker_state.BrokerMemory, manifest: MessageManifest, sent: Outcome
) -> tuple[Outcome, ChildCheckpoints | None]:
    """Classify a checkpoint against the open request, then relay a child's text."""
    self_target = ctx.role() == "orchestrator"
    if self_target and manifest.to is not None:
        return sent, None
    if not memory.checkpoints.ready():
        return refused(f"checkpoint not used: {STARTING}"), None
    mono = memory.clock()
    update = copy.deepcopy(memory.checkpoints)
    owner = _checkpoint_owner(ctx)
    run = memory.child_contexts.identity(ctx.sender)
    if self_target:
        owner_ctx = None if ctx.sender.key in memory.shared_uuids else ctx
    else:
        owner_ctx = memory.contexts.get(owner.key) if owner is not None else None
    report: Callable[[], None] | None = None
    if owner_ctx is None:
        reason: str | None = "no checkpoint window is open"
        if owner is not None:
            update.unavailable(
                owner.key, run, ctx.sender.short, str(reason), self_target=self_target
            )
    else:
        reason = update.received(
            owner_ctx,
            ctx.sender,
            run,
            manifest.body,
            request=manifest.request,
            message=manifest.id,
            mono=mono,
            wall=memory.wall(),
            self_target=self_target,
        )
        report = partial(
            update.report_refused,
            owner_ctx,
            ctx.sender,
            run,
            clock=memory.clock,
            wall=memory.wall,
            self_target=self_target,
            text=manifest.body,
        )
    acting = (
        reason is None
        and owner is not None
        and update.acting(owner.key, run, self_target=self_target)
    )
    if not self_target:
        # Unread only if nothing else follows: the broker's action, its report or a repetition.
        handled = acting or (
            owner is not None
            and (
                update.refused_for_good(owner.key, run)
                or update.awaits_repeat(owner.key, run, manifest.request, mono=mono)
            )
        )
        try:
            sent = relay_checkpoint(ctx, manifest, read=handled)
        except Exception:
            log.exception("broker: %s: relaying a checkpoint failed", ctx.sender.full)
            sent = refused("broker error")
        if sent.state == "refused":
            return sent, None
    if report is not None:
        report()
    if reason is not None:
        delivery = "" if self_target else f"; message {sent.detail}"
        return refused(f"checkpoint not used: {reason}{delivery}"), update
    # Receipt only: the follow-up comes after the turn ends, or not at all.
    follow_up = (
        "not applied yet; end your turn now" if acting else "no action follows, continue working"
    )
    receipt = f"checkpoint accepted for request {manifest.request}; {follow_up}"
    if self_target:
        return Outcome("done", receipt), update
    return Outcome(sent.state, f"{sent.detail}; {receipt}"), update


def _decision_reply(
    ctx: ActionContext,
    memory: broker_state.BrokerMemory,
    manifest: MessageManifest,
    decision: Decision,
) -> tuple[Outcome, ChildCheckpoints | None]:
    if not memory.checkpoints.ready():
        return refused(f"{decision} not used: {STARTING}"), None
    update = copy.deepcopy(memory.checkpoints)
    owner = _checkpoint_owner(ctx)
    reason: str | None = "no checkpoint window is open"
    if owner is not None:
        reason = update.decided(
            owner.key,
            memory.child_contexts.identity(ctx.sender),
            decision,
            request=manifest.request,
            mono=memory.clock(),
            wall=memory.wall(),
            self_target=owner is ctx.sender,
        )
    if reason is not None:
        return refused(f"{decision} not used: {reason}"), None
    if decision == "defer":
        detail = (
            f"deferred request {manifest.request}; continue working and send the checkpoint "
            "for it at your next clean boundary"
        )
    else:
        detail = f"declined request {manifest.request}; continue working"
    assert owner is not None
    record_decision(
        update.staged(ctx), owner, ctx.sender, decision, manifest.request or "", manifest.body
    )
    return Outcome("done", detail), update


def _refresh_children_snapshot(
    ctx: ActionContext,
    manifest: Manifest | None,
    outcome: Outcome,
    memory: broker_state.BrokerMemory,
) -> None:
    """Refresh the children view right after the broker changed a child's state.

    Otherwise the orchestrator can read `done` for a `stop` and still see
    `running: true` until the end of the round. Failures only cost the lag.
    """
    if (
        not isinstance(manifest, (StopManifest, DestroyManifest, RestartManifest, SpawnManifest))
        or outcome.state not in ("done", "started")
        or ctx.role() != "orchestrator"
        or not ctx.sender.running
    ):
        return
    try:
        if isinstance(manifest, RestartManifest):
            child = ctx.child(manifest.child)
            if isinstance(child, Node):
                memory.child_contexts.restarted(
                    child.key,
                    time.time(),
                    resumed=manifest.agent_only and manifest.resume is not None,
                )
        ctx.nodes = broker_state.nodes(
            ctx.incus.list_containers(), broker_state.repo_configs(memory)
        )
        remember_children(ctx, memory, inbox_state.sync_children(ctx, memory.status))
        query.publish_context(memory, ctx)
    except Exception:
        log.exception("broker: child inbox state of %s failed", ctx.sender.full)


def remember_children(
    ctx: ActionContext, memory: broker_state.BrokerMemory, children: object
) -> None:
    if isinstance(children, list):
        nodes = {child.short: child for child in ctx.children()}
        samples = {}
        finished = set()
        for item in children:
            child = nodes.get(item["name"])
            if child is not None:
                if item["done"]:
                    finished.add(child.short)
                sample = samples[child.short] = memory.child_contexts.sample(
                    child, now=ctx.now.timestamp(), done=item["done"]
                )
                item["context"] = sample.usage
                if memory.child_contexts.ambiguous(child):
                    memory.checkpoints.in_doubt(
                        ctx.sender.key,
                        memory.child_contexts.identity(child),
                        mono=memory.clock(),
                    )
        identities = {name: memory.child_contexts.identity(nodes[name]) for name in samples}
        for key in memory.checkpoints.observe(
            ctx,
            nodes,
            identities,
            samples,
            finished,
            clock=memory.clock,
            wall=memory.wall,
            shared_uuids=memory.shared_uuids,
        ):
            memory.child_contexts.restarted(key, time.time())
        own = ctx.sender
        contexts = memory.child_contexts
        own_sample = contexts.sample(own, now=ctx.now.timestamp(), done=False)
        if contexts.ambiguous(own):
            memory.checkpoints.in_doubt(
                ctx.sender.key, contexts.identity(own), mono=memory.clock(), self_target=True
            )
        if memory.checkpoints.observe_self(
            ctx,
            contexts.identity(own),
            own_sample,
            clock=memory.clock,
            wall=memory.wall,
            shared_uuids=memory.shared_uuids,
        ):
            contexts.restarted(own.key, memory.wall())
        seen = memory.high_context_seen.get(ctx.sender.key)
        if seen is not None:
            # Rearm on measured drops even when the follower is reconnecting.
            seen.intersection_update(identities.values())
            for item in children:
                reading = item.get("context")
                identity = identities.get(item["name"])
                if identity is not None and (
                    not item["running"]
                    or (isinstance(reading, dict) and reading.get("level") in ("ok", "warn"))
                ):
                    seen.discard(identity)
        memory.children[ctx.sender.full] = broker_state.ChildrenView(
            time.time(), children, identities
        )


def serve(ctx: ActionContext, journal: Journal, memory: broker_state.BrokerMemory) -> None:
    """One running orchestrator or child: socket setup and durable deliveries."""
    socket_lifecycle.ensure_env(ctx, memory)
    uid = ctx.cfg.container_user.uid
    # Parked messages first, so a new status never overtakes them.
    flush_pending(
        ctx.incus,
        ctx.root,
        ctx.sender.full,
        uid=uid,
        finish=finishing.flush_callback(ctx) if ctx.sender.running else None,
        recipient_uuid=ctx.sender.config.get("volatile.uuid"),
    )
    path = finishing.reply_path(ctx, ctx.sender)
    if path.exists():
        saved = json.loads(path.read_text())
        if saved.get("ref"):
            broker_replies.reply(
                ctx, saved["ref"], Outcome(saved["state"], saved["detail"]), memory
            )
    publishing.settle(ctx, lambda ref, out: broker_replies.reply(ctx, ref, out, memory))


def settle_queue(ctx: ActionContext, memory: broker_state.BrokerMemory) -> None:
    """Start what the queue can start, or drop it when the grant is gone; report each."""
    settle_cancellations(ctx)
    if ctx.grant() is None:
        from jailbee.orchestration.state import purge_cancellations

        # Settlement above is best-effort once the owner loses its grant.
        purge_cancellations(ctx.root, ctx.sender.full)
        # A grant label still there means the repo cap forbids orchestration.
        reason = GRANT_REVOKED if ctx.raw_grant() is None else NOT_ALLOWED
        for req in drop_queue(ctx, reason):
            broker_replies.reply(ctx, req.manifest_id, refused(reason), memory)
        return
    for req, outcome in drain_queue(ctx):
        broker_replies.watch_drained(ctx, req, outcome)
        broker_replies.reply(ctx, req.manifest_id, outcome, memory)
