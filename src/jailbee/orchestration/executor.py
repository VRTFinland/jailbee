"""The broker's request executor: serves queued socket requests between rounds.

Runs on the broker loop thread, the only thread that calls the op handlers, so
handlers never overlap a round. Long-polls (`next`) are parked in
`memory.waiters` and re-evaluated after every event and round, and at least
once per second.
"""

from __future__ import annotations

import logging
import queue
import time
from typing import TYPE_CHECKING

from jailbee.inbox.cli import parse_duration
from jailbee.orchestration import broker_state, socket_ops, wire
from jailbee.orchestration.listener import DisconnectEvent, RequestEvent
from jailbee.orchestration.store import StoreError

if TYPE_CHECKING:
    from collections.abc import Callable

    from jailbee.config import Config
    from jailbee.orchestration.actions import ActionContext
    from jailbee.orchestration.broker_state import BrokerMemory, StopFlag
    from jailbee.orchestration.listener import Event
    from jailbee.orchestration.store import BrokerStore

log = logging.getLogger(__name__)

POLL_SECONDS = 1.0


def serve_requests(
    memory: BrokerMemory,
    *,
    until: float,
    stop: StopFlag,
    clock: Callable[[], float] = time.monotonic,
    wake: Callable[[], bool] | None = None,
) -> None:
    """Serve queued requests until `clock()` reaches `until` or a stop is requested.

    ``wake``, checked after every poll, ends the wait early (the next round is due).
    """
    while not stop.requested:
        remaining = until - clock()
        if remaining <= 0:
            return
        try:
            event = memory.requests.get(timeout=min(POLL_SECONDS, remaining))
        except queue.Empty:
            event = None
        if event is not None:
            memory.pulse()  # a slow handler must not starve parked waiters (#123)
            handle_event(memory, event, clock=clock)
        advance_checkpoints(memory)
        evaluate_waiters(memory, clock=clock)
        if wake is not None and wake():
            return


def advance_checkpoints(memory: BrokerMemory) -> None:
    """Take one accepted checkpoint a step further, about once a second.

    Only one per call: requests are served in between. A slow container gets
    proportionally longer pauses for the same reason.
    """
    begun = memory.clock()
    if begun < memory.checkpoint_due:
        return
    memory.pulse()  # its container may be slow to answer (#123)

    def reload(ctx: ActionContext) -> Config | None:
        configs = broker_state.repo_configs(memory)
        return broker_state.owner_config(ctx.sender.full, ctx.sender.config, configs)

    try:
        memory.checkpoints.advance(
            memory.contexts,
            memory.child_contexts,
            clock=memory.clock,
            wall=memory.wall,
            shared_uuids=memory.shared_uuids,
            reload=reload,
        )
    except Exception:
        log.exception("broker: advancing checkpoints failed")
    ended = memory.clock()
    memory.checkpoint_due = ended + max(POLL_SECONDS, 2 * (ended - begun))


def handle_event(
    memory: BrokerMemory, event: Event, *, clock: Callable[[], float] = time.monotonic
) -> None:
    store = memory.store
    assert store is not None and memory.listener is not None
    if isinstance(event, DisconnectEvent):
        memory.waiters.drop(event.uuid, event.conn_id)
        memory.listener.release(event.conn_id)
        return
    if not memory.listener.is_connected(event.conn_id):
        # Sent and gone (open, send, close): nobody waits for the answer, and
        # running it would let such loops cost others; free its slot instead.
        memory.listener.release(event.conn_id)
        return
    try:
        result = _dispatch(memory, store, event, clock)
    except wire.WireError as e:
        response = wire.fail(e.code, e.detail)
    except StoreError as e:
        response = wire.fail(wire.STORE, str(e))
    except Exception:
        log.exception("broker: socket request %r failed", event.request.op)
        response = wire.fail(wire.REFUSED, "broker error")
    else:
        if result is _PARKED:
            return
        response = wire.ok(result)
    memory.listener.respond(event.conn_id, response)


_PARKED = object()
_INBOX_OPS = frozenset(
    {"send", "list", "read", "ack", "children", "status", "grant", "next", "follow"}
)


def _dispatch(
    memory: BrokerMemory, store: BrokerStore, event: RequestEvent, clock: Callable[[], float]
) -> object:
    uuid = event.uuid
    op = event.request.op
    args = event.request.args
    if not store.has_recipient_uuid(uuid):
        raise wire.WireError(wire.STORE, "inbox store recipient is not ready; retry shortly")
    if op in _INBOX_OPS and uuid not in memory.contexts:
        # A plain container has a socket (outbox ops only) but no inbox.
        raise wire.WireError(wire.NOT_ORCHESTRATED, "this container has no orchestration role")
    if op == "send":
        ctx = memory.contexts.get(uuid)
        if ctx is None:
            raise wire.WireError(wire.NOT_ORCHESTRATED, "this container has no orchestration role")
        return socket_ops.handle_send(
            ctx,
            memory,
            store,
            manifest=args.get("manifest"),
            body=args.get("body"),
            wait=args.get("wait") is True,
            is_connected=lambda: (
                memory.listener is not None and memory.listener.is_connected(event.conn_id)
            ),
        )
    if op == "list":
        return socket_ops.handle_list(store, uuid, after=args.get("after"))
    if op == "read":
        return socket_ops.handle_read(
            store, uuid, id=args.get("id"), keep=args.get("keep", False), now=time.time()
        )
    if op == "ack":
        return socket_ops.handle_ack(
            store,
            uuid,
            id=args.get("id"),
            now=time.time(),
            ok_statuses=args.get("ok_statuses", False),
        )
    if op == "children":
        return socket_ops.handle_children(memory, store, uuid)
    if op == "status":
        return socket_ops.handle_status(memory, store, uuid, child=args.get("child"))
    if op == "grant":
        return socket_ops.handle_grant(memory, uuid)
    if op == "follow":
        ctx = memory.contexts[uuid]
        policy = ctx.cfg.orchestration_view().repo.follow
        orchestrator = ctx.role() == "orchestrator"
        mono = clock()
        memory.waiters.add(
            socket_ops.Waiter(
                uuid=uuid,
                conn_id=event.conn_id,
                wake=(
                    frozenset(policy.wake_on)
                    if orchestrator and policy.wake_on is not None
                    else None
                ),
                quiet=(
                    parse_duration(policy.quiet_after)
                    if orchestrator and policy.quiet_after != "off"
                    else 0
                ),
                digest=(
                    parse_duration(policy.digest) if orchestrator and policy.digest != "off" else 0
                ),
                deadline=None,
                follow=True,
                keepalive=True,
                next_keepalive=mono + wire.KEEPALIVE_INTERVAL,
            )
        )
        assert memory.listener is not None
        memory.listener.keepalive(event.conn_id)
        return _PARKED
    if op == "next":
        parsed = socket_ops.handle_next_args(args)
        socket_ops.validate_next_context(memory, uuid, parsed, now=time.time())
        mono = clock()
        previous = memory.waiters.add(
            socket_ops.Waiter(
                uuid=uuid,
                conn_id=event.conn_id,
                ref=parsed.ref,
                wake=parsed.wake,
                quiet=parsed.quiet,
                digest=parsed.digest,
                deadline=mono + parsed.timeout if parsed.timeout is not None else None,
                info=parsed.info,
                keepalive=parsed.keepalive,
                next_keepalive=mono + wire.KEEPALIVE_INTERVAL if parsed.keepalive else None,
            ),
            replace=parsed.replace,
        )
        if previous is not None:
            assert memory.listener is not None
            memory.listener.respond(previous.conn_id, wire.ok({"kind": "replaced"}))
        if parsed.keepalive:
            assert memory.listener is not None
            memory.listener.keepalive(event.conn_id)
        return _PARKED
    raise wire.WireError(wire.BAD_REQUEST, f"unknown op '{op}'")


def evaluate_waiters(memory: BrokerMemory, *, clock: Callable[[], float] = time.monotonic) -> None:
    """Answer every parked `next` that is ready."""
    store = memory.store
    listener = memory.listener
    if store is None or listener is None or not len(memory.waiters):
        return
    mono = clock()
    try:
        answered = memory.waiters.evaluate(memory, store, now=time.time(), mono=mono)
    except Exception:
        log.exception("broker: evaluating waiters failed")
        return
    for waiter, outcome in answered:
        if isinstance(outcome, wire.WireError):
            listener.respond(waiter.conn_id, wire.fail(outcome.code, outcome.detail))
        elif waiter.follow:
            listener.stream(waiter.conn_id, wire.ok(outcome))
        else:
            listener.respond(waiter.conn_id, wire.ok(outcome))
    for conn_id in memory.waiters.due_keepalives(mono):
        if listener.is_connected(conn_id):
            listener.keepalive(conn_id)
