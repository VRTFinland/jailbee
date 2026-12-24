"""Executor-side handlers for the broker socket ops."""

from __future__ import annotations

import dataclasses
import json
import logging
import math
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from jailbee.inbox.render import jq_tostring
from jailbee.inbox.waiting import matches_wake_filter
from jailbee.orchestration import (
    broker_replies,
    broker_state,
    idle_cleanup,
    manifests,
    publishing,
    wake,
    wire,
)
from jailbee.orchestration.actions import Outcome, refused
from jailbee.orchestration.outbox import acknowledge_delivery, deliver, grant_json_text
from jailbee.orchestration.protocol import ManifestError, body_file_of, parse_manifest
from jailbee.orchestration.store import StoreError
from jailbee.outbox_io import _validate_outbox_name

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Callable, Mapping

    from jailbee.orchestration.actions import ActionContext
    from jailbee.orchestration.protocol import Manifest
    from jailbee.orchestration.store import BrokerStore, ItemMeta, StoredItem

log = logging.getLogger(__name__)


def handle_send(
    ctx: ActionContext,
    memory: broker_state.BrokerMemory,
    store: BrokerStore,
    *,
    manifest: object,
    body: object,
    wait: bool,
    is_connected: Callable[[], bool],
) -> dict[str, object]:
    """Run one `send` request and return its status item (an `InboxStatus` object).

    The status is journalled in `requests` before it is delivered, so a re-sent
    id gets the recorded status back without acting again. It is inserted into
    the sender's inbox through the ordinary pending gate. A live client consumes
    a refusal or a `wait` response; a client gone during handling leaves it unread.
    """
    if not isinstance(manifest, dict):
        raise wire.WireError(wire.BAD_REQUEST, "manifest must be an object")
    request_id = manifest.get("id")
    if not isinstance(request_id, str) or not request_id:
        raise wire.WireError(wire.BAD_REQUEST, "manifest.id must be a non-empty string")
    if body is not None and not isinstance(body, str):
        raise wire.WireError(wire.BAD_REQUEST, "body must be a string or null")
    file_name = f"{request_id}.json"
    try:
        _validate_outbox_name(file_name)
    except ValueError as e:
        raise wire.WireError(wire.BAD_REQUEST, str(e)) from e
    if ctx.role() in ("none", "plain"):
        raise wire.WireError(wire.NOT_ORCHESTRATED, "this container has no orchestration role")

    cached_ctx = ctx
    ctx = dataclasses.replace(ctx, now=datetime.now(UTC))

    def deliver_status(status: dict[str, object]) -> None:
        deliver(
            ctx.incus,
            ctx.root,
            ctx.sender.full,
            status,
            running=ctx.sender.running,
            uid=ctx.cfg.container_user.uid,
            now=ctx.now,
            seq=next(ctx.seq),
            recipient_uuid=ctx.sender.key,
            acked=False,
        )

    # The notice of an unread receipt would itself be new work and cancel the checkpoint.
    negotiation = manifest.get("kind") in ("checkpoint", "decline", "defer") and not manifest.get(
        "to"
    )

    def consume_status(status: dict[str, object]) -> None:
        if wait or negotiation or status.get("state") == "refused":
            acknowledge_delivery(
                ctx.root,
                ctx.sender.full,
                str(status["id"]),
                recipient_uuid=ctx.sender.key,
                is_connected=is_connected,
            )

    recorded = store.lookup_request(ctx.sender.key, request_id)
    if recorded is not None and recorded.item is not None:
        # A crash between the journal and the insert may have lost the item;
        # the insert ignores a duplicate.
        if store.get(ctx.sender.key, str(recorded.item["id"])) is None:
            deliver_status(recorded.item)
        consume_status(recorded.item)
        return recorded.item
    if recorded is not None or publishing.was_accepted(ctx, request_id):
        # Requests without a recorded status need a stable duplicate answer,
        # not a refusal. The real status is (or will be) in the inbox, or was
        # already reported.
        raise wire.WireError(
            wire.DUPLICATE,
            f"request {request_id} was already handled; "
            "its status is in the inbox or was already reported",
        )

    text = json.dumps(manifest)
    files = {file_name: text}
    if body is not None:
        files[body_file_of(file_name, text) or f"{request_id}.md"] = body

    parsed: Manifest | None = None
    preset: Outcome | None = None
    try:
        parsed = parse_manifest(file_name, text, files)
    except ManifestError as e:
        preset = refused(str(e))

    item: dict[str, object] | None = None

    def record(
        ref: str,
        outcome: Outcome | None,
        also: Callable[[sqlite3.Connection], None] | None,
    ) -> None:
        nonlocal item
        if outcome is not None:
            item = _item(ref, outcome)
        store.record_request(
            ctx.sender.key,
            request_id,
            digest=None,
            state=outcome.state if outcome else "ignored",
            detail=outcome.detail if outcome else "",
            item=item,
            now=time.time(),
            also=also,
        )

    def reply(ref: str, outcome: Outcome) -> None:
        # Publish lifecycle refreshes back to the round's context before the
        # reply; the next socket request must not reuse its old inventory.
        cached_ctx.nodes = ctx.nodes
        assert item is not None
        deliver_status(item)
        try:
            broker_replies.clear_reply_path(ctx, ref)
        except OSError:
            # Only a stale gate remains; the status itself is delivered.
            log.warning("broker: %s: could not clear the reply gate of %s", ctx.sender.full, ref)

    outcome = manifests.handle_manifest(
        ctx,
        memory,
        ref=request_id,
        manifest=parsed,
        outcome=preset,
        record=record,
        reply=reply,
        before_publish=lambda: None,
        label=file_name,
    )
    if item is not None:
        consume_status(item)
        return item
    # dispatch ignored the request (no effective role); nothing was stored.
    return _item(request_id, outcome or refused("request ignored"))


def _item(ref: str, outcome: Outcome) -> dict[str, object]:
    status = broker_replies.status(ref, outcome)
    loaded = json.loads(status.model_dump_json(by_alias=True))
    assert isinstance(loaded, dict)
    return loaded


# Longest text any `ls_line` cell shows is 60 characters; keep headroom.
_LIST_TEXT_CAP = 200
_LIST_FIELDS = (
    "id",
    "type",
    "kind",
    "from",
    "ref",
    "state",
    "body",
    "detail",
    "imported_sha",
    "import_error",
    "on_done_reason",
)
_LIST_TEXT_FIELDS = ("body", "detail", "on_done_reason")


def _list_view(item: dict[str, object]) -> dict[str, object]:
    """Only what `inbox.render.ls_line` reads, long texts cut, so a long inbox
    of big bodies still fits one response line. `ls_line` output is unchanged."""
    view: dict[str, object] = {}
    for key in _LIST_FIELDS:
        if key not in item:
            continue
        value = item[key]
        if key in _LIST_TEXT_FIELDS and value is not None and value is not False:
            # ls_line stringifies (jq_tostring) then cuts; do the same up front.
            value = jq_tostring(value)
            value = value[:_LIST_TEXT_CAP]
        elif key == "imported_sha" and isinstance(value, str):
            value = value[:12]
        elif key == "import_error" and value is not None and value is not False:
            value = True
        view[key] = value
    return view


# A list page's encoded items stay under this, well inside one wire line.
LIST_PAGE_BYTES = wire.MAX_LINE_BYTES // 2
_LIST_FETCH = 256  # rows read per store query while filling a page


def created_iso(stamp: float) -> str:
    """A stored row's creation time as ISO 8601 UTC, to the second."""
    return datetime.fromtimestamp(stamp, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _list_page(
    store: BrokerStore, uuid: str, after: int
) -> tuple[list[dict[str, object]], int | None]:
    """The oldest unacked views after seq `after` that fit `LIST_PAGE_BYTES`,
    and the cursor of the next page (None when this page reached the end)."""
    views: list[dict[str, object]] = []
    used = 0
    while True:
        rows = store.unacked(uuid, after=after, limit=_LIST_FETCH)
        for row in rows:
            view = {**_list_view(row.item), "created_at": created_iso(row.created_at)}
            size = len(json.dumps(view, ensure_ascii=False).encode()) + 2
            if views and used + size > LIST_PAGE_BYTES:
                return views, after
            views.append(view)
            used += size
            after = row.seq
        if len(rows) < _LIST_FETCH:
            return views, None


def handle_list(store: BrokerStore, uuid: str, *, after: object) -> object:
    """The unacked items of a container's inbox, oldest first, in `ls` shape.

    `after` is 0 for the first page, then the previous page's `next` cursor.
    The answer is ``{"items": [...], "next": cursor | None}``.
    """
    if type(after) is not int or after < 0:
        raise wire.WireError(wire.BAD_REQUEST, "after must be a non-negative integer")
    items, cursor = _list_page(store, uuid, after)
    return {"items": items, "next": cursor}


def handle_read(
    store: BrokerStore, uuid: str, *, id: object, keep: object, now: float
) -> dict[str, object]:
    """Return one unacked item, acking it unless `keep`."""
    if not isinstance(id, str) or not id:
        raise wire.WireError(wire.BAD_REQUEST, "id must be a non-empty string")
    if not isinstance(keep, bool):
        raise wire.WireError(wire.BAD_REQUEST, "keep must be a boolean")
    row = store.get(uuid, id)
    if row is None or row.acked_at is not None:
        raise wire.WireError(wire.NOT_FOUND, f"no unread item '{id}'")
    if not keep:
        store.ack(uuid, id, now=now)
    return {**row.item, "created_at": created_iso(row.created_at)}


def handle_ack(
    store: BrokerStore, uuid: str, *, id: object, now: float, ok_statuses: object = False
) -> dict[str, object]:
    """Mark one item read (idempotent), or all unread success statuses."""
    if not isinstance(ok_statuses, bool):
        raise wire.WireError(wire.BAD_REQUEST, "ok_statuses must be a boolean")
    if ok_statuses:
        if id is not None:
            raise wire.WireError(wire.BAD_REQUEST, "ok_statuses cannot be combined with id")
        return {"acked": store.ack_ok_statuses(uuid, now=now)}
    if not isinstance(id, str) or not id:
        raise wire.WireError(wire.BAD_REQUEST, "id must be a non-empty string")
    if not store.ack(uuid, id, now=now):
        raise wire.WireError(wire.NOT_FOUND, f"no item '{id}'")
    return {"acked": True}


def _orchestrator(memory: broker_state.BrokerMemory, uuid: str) -> ActionContext:
    ctx = memory.contexts.get(uuid)
    if ctx is None or ctx.role() != "orchestrator":
        raise wire.WireError(wire.NOT_ORCHESTRATED, "this container is not an orchestrator")
    return ctx


def children_result(
    memory: broker_state.BrokerMemory, store: BrokerStore, uuid: str, ctx: ActionContext
) -> dict[str, object]:
    view = memory.children.get(ctx.sender.full)
    return {
        "observed_at": view.observed_at if view is not None else None,
        "children": list(view.children) if view is not None else [],
        "last_from_child": wake.newest_from_child(store.history_meta(uuid)),
    }


def handle_children(
    memory: broker_state.BrokerMemory, store: BrokerStore, uuid: str
) -> dict[str, object]:
    """The orchestrator's published children list and when each child last wrote."""
    return children_result(memory, store, uuid, _orchestrator(memory, uuid))


def handle_status(
    memory: broker_state.BrokerMemory, store: BrokerStore, uuid: str, *, child: object
) -> dict[str, object]:
    """Like `handle_children`, optionally narrowed to one child by name."""
    if child is not None and not isinstance(child, str):
        raise wire.WireError(wire.BAD_REQUEST, "child must be a string or null")
    result = children_result(memory, store, uuid, _orchestrator(memory, uuid))
    if child is not None:
        children = result["children"]
        assert isinstance(children, list)
        picked = [c for c in children if c.get("name") == child]
        if not picked:
            raise wire.WireError(wire.NOT_FOUND, f"unknown child '{child}'")
        result["children"] = picked
    return result


def handle_grant(memory: broker_state.BrokerMemory, uuid: str) -> dict[str, object]:
    ctx = memory.contexts.get(uuid)
    grant = ctx.grant() if ctx is not None else None
    if ctx is None or grant is None:
        raise wire.WireError(wire.NOT_ORCHESTRATED, "this container holds no orchestration grant")
    loaded = json.loads(grant_json_text(grant, *ctx.default_runner()))
    assert isinstance(loaded, dict)
    return loaded


# -- long-poll ---------------------------------------------------------------


@dataclass(frozen=True)
class WaiterInfo:
    """Client-reported diagnostic identity, never used to signal a process."""

    pid: int
    started_at: str
    command: str

    def describe(self) -> str:
        return f"PID {self.pid}, wait started {self.started_at}, command: {self.command}"


def _waiter_info(value: object) -> WaiterInfo | None:
    if value is None:
        return None  # older clients do not report their identity
    if not isinstance(value, dict):
        raise wire.WireError(wire.BAD_REQUEST, "waiter must be an object")
    pid = value.get("pid")
    if type(pid) is not int or pid <= 0:
        raise wire.WireError(wire.BAD_REQUEST, "waiter.pid must be a positive integer")
    texts = []
    for key in ("started_at", "command"):
        text = value.get(key)
        if not isinstance(text, str) or not text or len(text) > 1024:
            raise wire.WireError(wire.BAD_REQUEST, f"waiter.{key} must be 1-1024 characters")
        texts.append("".join(c for c in text if c.isprintable()))
    return WaiterInfo(pid, texts[0], texts[1])


@dataclass(frozen=True)
class NextArgs:
    wake: frozenset[str] | None
    quiet: int
    digest: int
    timeout: float | None
    replace: bool = False
    keepalive: bool = False
    info: WaiterInfo | None = None
    ref: str | None = None


def _positive_int(args: dict[str, object], key: str) -> int:
    value = args.get(key)
    if value is None:
        return 0
    if type(value) is not int or value <= 0:
        raise wire.WireError(wire.BAD_REQUEST, f"{key} must be a positive integer")
    return value


def handle_next_args(args: dict[str, object]) -> NextArgs:
    """Validate the `next` arguments (BAD_REQUEST on anything malformed)."""
    replace = args.get("replace", False)
    if not isinstance(replace, bool):
        raise wire.WireError(wire.BAD_REQUEST, "replace must be a boolean")
    keepalive = args.get("keepalive", False)
    if not isinstance(keepalive, bool):
        raise wire.WireError(wire.BAD_REQUEST, "keepalive must be a boolean")
    info = _waiter_info(args.get("waiter"))
    tokens = args.get("wake_on")
    wake_set: frozenset[str] | None = None
    if tokens is not None:
        if not isinstance(tokens, list) or not all(
            isinstance(t, str) and wake.valid_wake_token(t) for t in tokens
        ):
            raise wire.WireError(wire.BAD_REQUEST, "wake_on must be a list of valid wake tokens")
        wake_set = frozenset(tokens)
    raw_timeout = args.get("timeout")
    timeout: float | None = None
    if raw_timeout is not None:
        if (
            type(raw_timeout) not in (int, float)
            or not math.isfinite(raw_timeout)  # type: ignore[arg-type]  # type() test above
            or raw_timeout < 0  # type: ignore[operator]  # type() test above
        ):
            raise wire.WireError(wire.BAD_REQUEST, "timeout must be a non-negative number")
        timeout = float(raw_timeout)  # type: ignore[arg-type]  # validated above
    ref = args.get("ref")
    if ref is not None:
        if not isinstance(ref, str) or not ref or len(ref) > 256:
            raise wire.WireError(wire.BAD_REQUEST, "ref must be a non-empty request id")
        if any(args.get(k) is not None for k in ("wake_on", "quiet_after", "digest")):
            raise wire.WireError(wire.BAD_REQUEST, "ref cannot be combined with wake filters")
    return NextArgs(
        ref=ref,
        wake=wake_set,
        quiet=_positive_int(args, "quiet_after"),
        digest=_positive_int(args, "digest"),
        timeout=timeout,
        replace=replace,
        keepalive=keepalive,
        info=info,
    )


def validate_next_context(
    memory: broker_state.BrokerMemory, uuid: str, args: NextArgs, *, now: float
) -> None:
    """Reject unusable watchdog options before displacing an existing waiter."""
    if not (args.quiet or args.digest):
        return
    ctx = _orchestrator(memory, uuid)
    view = memory.children.get(ctx.sender.full)
    try:
        wake.select_wakeup(
            [],
            [],
            view.children if view is not None else None,
            children_observed_at=view.observed_at if view is not None else None,
            wake=args.wake,
            quiet=args.quiet,
            digest=args.digest,
            digest_at=None,
            now=now,
        )
    except wake.WakeUsage as e:
        raise wire.WireError(wire.BAD_REQUEST, str(e)) from e


SETTLE_SECONDS = 1.0


@dataclass
class Waiter:
    uuid: str
    conn_id: int
    wake: frozenset[str] | None
    quiet: int
    digest: int
    deadline: float | None  # time.monotonic()
    ref: str | None = None
    waited: bool = False
    settle_until: float | None = None
    info: WaiterInfo | None = None
    keepalive: bool = False
    next_keepalive: float | None = None
    follow: bool = False
    after: int = 0
    follow_digest_at: float | None = None
    quiet_children: set[str] = field(default_factory=set)
    grant_seen: dict[str, object] | None = None
    grant_baselined: bool = False


class Waiters:
    """Parked `next` long-polls: one ordinary wait plus request-specific waits."""

    def __init__(self) -> None:
        self._by_uuid: dict[tuple[str, str | int | None], Waiter] = {}

    def __len__(self) -> int:
        return len(self._by_uuid)

    def add(self, waiter: Waiter, *, replace: bool = False) -> Waiter | None:
        """Park `waiter`; with `replace`, displace and return the one on the same key."""
        key = (waiter.uuid, waiter.conn_id if waiter.follow else waiter.ref)
        current = self._by_uuid.get(key)
        if current is not None and not replace:
            identity = current.info.describe() if current.info else "PID unavailable (older client)"
            raise wire.WireError(
                wire.BUSY,
                f"another process is already waiting in this container ({identity}); "
                "use jailbee inbox wait --replace to take over",
            )
        self._by_uuid[key] = waiter
        return current

    def drop(self, uuid: str, conn_id: int) -> None:
        for key, current in list(self._by_uuid.items()):
            if current.uuid == uuid and current.conn_id == conn_id:
                del self._by_uuid[key]

    def due_keepalives(self, mono: float, *, lead: float = 0.0) -> list[int]:
        """Return due parked connections and advance their next keepalive time.

        ``lead`` counts a keepalive due that much early: a round's pulse (#123)
        sends whenever one is not too recent, since it cannot know when the
        loop thread will next get the chance.
        """
        due: list[int] = []
        for waiter in self._by_uuid.values():
            if (
                waiter.keepalive
                and waiter.next_keepalive is not None
                and mono + lead >= waiter.next_keepalive
            ):
                due.append(waiter.conn_id)
                waiter.next_keepalive = mono + wire.KEEPALIVE_INTERVAL
        return due

    def evaluate(
        self, memory: broker_state.BrokerMemory, store: BrokerStore, *, now: float, mono: float
    ) -> list[tuple[Waiter, dict[str, object] | wire.WireError]]:
        """Answer every waiter that is ready; the answered ones are removed."""
        answered: list[tuple[Waiter, dict[str, object] | wire.WireError]] = []
        context_events: dict[str, list[dict[str, object]]] = {}
        for key, waiter in list(self._by_uuid.items()):
            outcome: dict[str, object] | wire.WireError | None
            try:
                if waiter.follow:
                    ctx = memory.contexts.get(waiter.uuid)
                    if ctx is None:
                        # The tick drops the context when the GRANT label goes: say so
                        # before the error, or the stream never shows the revoke.
                        if waiter.grant_baselined and waiter.grant_seen is not None:
                            answered.append(
                                (waiter, {"kind": "grant-changed", "changes": ["grant revoked"]})
                            )
                            memory.grants_seen[waiter.uuid] = None
                        outcome = wire.WireError(
                            wire.NOT_ORCHESTRATED, "this container has no orchestration role"
                        )
                    else:
                        # Read before the cursor moves: a failure must not skip an item.
                        destroyed = idle_cleanup.destroyed_children(store, waiter.uuid)
                        for item in store.unacked(waiter.uuid, after=waiter.after):
                            waiter.after = item.seq
                            if matches_wake_filter(item.type, item.kind_or_state, waiter.wake):
                                answered.append(
                                    (waiter, _message_event(item, ctx, memory, destroyed))
                                )
                        failure_key = f"grant-change:{ctx.sender.full}"
                        try:
                            change = _grant_change(waiter, ctx, memory)
                            memory.failures.pop(failure_key, None)
                        except Exception as exc:  # a bad config must not stall other waiters
                            memory.report_failure(
                                failure_key,
                                exc,
                                "broker: grant change check for %s failed",
                                ctx.sender.full,
                            )
                            change = None
                        if change is not None:
                            answered.append((waiter, change))
                        if ctx.role() == "orchestrator":
                            if waiter.uuid not in context_events:
                                context_events[waiter.uuid] = _context_events(
                                    memory, ctx
                                ) + memory.checkpoints.take_events(waiter.uuid)
                            answered.extend(
                                (waiter, event) for event in context_events[waiter.uuid]
                            )
                            answered.extend(
                                (waiter, event)
                                for event in _follow_events(waiter, memory, store, now)
                            )
                        continue
                else:
                    outcome = _evaluate_one(waiter, memory, store, now=now, mono=mono)
            except StoreError as e:
                outcome = wire.WireError(wire.STORE, str(e))
            if outcome is not None:
                del self._by_uuid[key]
                answered.append((waiter, outcome))
        return answered


def _flatten(data: object, prefix: str = "") -> dict[str, object]:
    if isinstance(data, dict):
        out: dict[str, object] = {}
        for key, value in data.items():
            out.update(_flatten(value, f"{prefix}{key}."))
        return out
    return {prefix[:-1]: data}


MAX_GRANT_CHANGES = 8


def grant_diff(before: dict[str, object] | None, after: dict[str, object] | None) -> list[str]:
    """Readable lines naming what differs between two grant views (None = no grant)."""
    if before is None and after is None:
        return []
    if before is None:
        return ["grant added"]
    if after is None:
        return ["grant revoked"]
    old, new = _flatten(before), _flatten(after)
    return [
        f"{key}: {json.dumps(old.get(key))} -> {json.dumps(new.get(key))}"
        for key in sorted(old.keys() | new.keys())
        if old.get(key) != new.get(key)
    ]


def _grant_change(
    waiter: Waiter, ctx: ActionContext, memory: broker_state.BrokerMemory
) -> dict[str, object] | None:
    """One ``grant-changed`` event when the effective grant differs from the last one seen.

    A new connection starts from what the broker last saw for the container, so a
    change landing between two connections is still announced.
    """
    if not waiter.grant_baselined and waiter.uuid in memory.grants_seen:
        waiter.grant_seen = memory.grants_seen[waiter.uuid]
        waiter.grant_baselined = True
    grant = ctx.grant()
    current: dict[str, object] | None = (
        json.loads(grant_json_text(grant, *ctx.default_runner())) if grant is not None else None
    )
    previous = waiter.grant_seen
    baselined = waiter.grant_baselined
    waiter.grant_seen = current
    waiter.grant_baselined = True
    memory.grants_seen[waiter.uuid] = current
    if not baselined:
        return None
    changes = grant_diff(previous, current)
    if not changes:
        return None
    if len(changes) > MAX_GRANT_CHANGES:
        extra = len(changes) - MAX_GRANT_CHANGES
        changes = [*changes[:MAX_GRANT_CHANGES], f"... and {extra} more"]
    return {"kind": "grant-changed", "changes": changes}


def _message_event(
    row: StoredItem,
    ctx: ActionContext,
    memory: broker_state.BrokerMemory,
    destroyed: Mapping[str, float],
) -> dict[str, object]:
    """A follower's message event: the item, when it was stored and, when known,
    the state of the child that sent it."""
    event: dict[str, object] = {
        "kind": "message",
        "item": row.item,
        "created_at": created_iso(row.created_at),
    }
    state = _sender_state(row, ctx, memory, destroyed)
    if state is not None:
        event["child_state"] = state
    return event


def _sender_state(
    row: StoredItem,
    ctx: ActionContext,
    memory: broker_state.BrokerMemory,
    destroyed: Mapping[str, float],
) -> str | None:
    """`destroyed` only for a destroy the broker recorded after the message was
    stored (a reused name's new child is not the sender); otherwise the sender's
    state in the children view, or None. A child that left the view without a
    recorded destroy (released by adoption, say) still exists: None."""
    if row.type != "message" or not row.from_name or ctx.role() != "orchestrator":
        return None
    destroyed_at = destroyed.get(row.from_name)
    if destroyed_at is not None and destroyed_at >= row.created_at:
        return "destroyed"
    view = memory.children.get(ctx.sender.full)
    if view is None:
        return None
    for child in view.children:
        if child.get("name") == row.from_name:
            if child.get("done"):
                return "done"
            return "running" if child.get("running") else "stopped"
    return None


def _context_events(
    memory: broker_state.BrokerMemory, ctx: ActionContext
) -> list[dict[str, object]]:
    view = memory.children.get(ctx.sender.full)
    if view is None:
        return []
    seen = memory.high_context_seen.setdefault(ctx.sender.key, set())
    seen.intersection_update(view.identities.values())
    events: list[dict[str, object]] = []
    for child in view.children:
        name = child.get("name")
        identity = view.identities.get(name) if isinstance(name, str) else None
        if identity is None:
            continue
        from jailbee.orchestration.checkpoint_actions import child_action

        node = next((node for node in ctx.children() if node.short == name), None)
        if node is None or child_action(ctx, node.config) != "off":
            seen.discard(identity)
            continue
        context = child.get("context")
        level = context.get("level") if isinstance(context, dict) else None
        if level in ("ok", "warn") or not child.get("running"):
            seen.discard(identity)
        elif isinstance(context, dict) and level == "high" and not child.get("done"):
            if identity not in seen:
                events.append({"kind": "high-context", "child": name, "context": context})
                seen.add(identity)
    return events


def _follow_events(
    waiter: Waiter, memory: broker_state.BrokerMemory, store: BrokerStore, now: float
) -> list[dict[str, object]]:
    ctx = memory.contexts[waiter.uuid]
    view = memory.children.get(ctx.sender.full)
    if view is None:
        return []
    history = store.history_meta(waiter.uuid)
    events: list[dict[str, object]] = []
    quiet_now: set[str] = set()
    try:
        for child in view.children:
            found, _ = wake.select_wakeup(
                [],
                history,
                [child],
                children_observed_at=view.observed_at,
                wake=None,
                quiet=waiter.quiet,
                digest=0,
                digest_at=None,
                now=now,
            )
            if isinstance(found, wake.QuietChildWake):
                quiet_now.add(found.child)
                if found.child not in waiter.quiet_children:
                    events.append({"kind": "quiet-child", "child": found.child})
        found, stamp = wake.select_wakeup(
            [],
            history,
            view.children,
            children_observed_at=view.observed_at,
            wake=None,
            quiet=0,
            digest=waiter.digest,
            digest_at=waiter.follow_digest_at,
            now=now,
        )
    except wake.WakeUsage:
        return events
    waiter.quiet_children = quiet_now
    if stamp is not None:
        waiter.follow_digest_at = stamp
    if isinstance(found, wake.DigestWake):
        events.append({"kind": "digest"})
    return events


def _evaluate_one(
    waiter: Waiter,
    memory: broker_state.BrokerMemory,
    store: BrokerStore,
    *,
    now: float,
    mono: float,
) -> dict[str, object] | wire.WireError | None:
    if waiter.settle_until is not None and mono < waiter.settle_until:
        return None
    uuid = waiter.uuid
    if waiter.ref is not None:
        status = store.terminal_status(uuid, waiter.ref)
        if status is not None:
            return {"kind": "status", "item": status.item}
        if waiter.deadline is not None and mono >= waiter.deadline:
            return {"kind": "timeout"}
        return None
    ctx = memory.contexts.get(uuid)
    if (waiter.quiet or waiter.digest) and (ctx is None or ctx.role() != "orchestrator"):
        return wire.WireError(wire.NOT_ORCHESTRATED, "this container is not an orchestrator")
    view = (
        memory.children.get(ctx.sender.full)
        if ctx is not None and ctx.role() == "orchestrator"
        else None
    )
    history = store.history_meta(uuid)
    try:
        found, stamp = wake.select_wakeup(
            store.unacked(uuid),
            history,
            view.children if view is not None else None,
            children_observed_at=view.observed_at if view is not None else None,
            wake=waiter.wake,
            quiet=waiter.quiet,
            digest=waiter.digest,
            digest_at=store.get_digest_at(uuid),
            now=now,
        )
    except wake.WakeUsage as e:
        return wire.WireError(wire.BAD_REQUEST, str(e))
    settled = waiter.settle_until is not None
    if found is None:
        if stamp is not None:
            store.set_digest_at(uuid, stamp)
        waiter.settle_until = None
        waiter.waited = True
        if waiter.deadline is not None and mono >= waiter.deadline:
            return {"kind": "timeout"}
        return None
    if waiter.waited and not settled:
        # Let a burst of related messages land before answering (run_wait's settle).
        waiter.settle_until = mono + SETTLE_SECONDS
        return None
    if stamp is not None:
        store.set_digest_at(uuid, stamp)
    return _wake_result(found, view, history, now)


def _wake_result(
    found: wake.Wake,
    view: broker_state.ChildrenView | None,
    history: list[ItemMeta],
    now: float,
) -> dict[str, object]:
    if isinstance(found, wake.MessageWake):
        return {"kind": "message", "id": found.id}
    if isinstance(found, wake.QuietChildWake):
        return {"kind": "quiet-child", "child": found.child}
    return {
        "kind": "digest",
        "children": list(view.children) if view is not None else [],
        "last_from_child": wake.newest_from_child(history),
        "observed_at": view.observed_at if view is not None else now,
    }
