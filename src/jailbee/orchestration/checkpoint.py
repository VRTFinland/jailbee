"""Child checkpoint cycles, driven by the broker's children refresh."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from jailbee.orchestration import outbox
from jailbee.orchestration.protocol import InboxMessage, new_host_id

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from jailbee.orchestration.actions import ActionContext, Node
    from jailbee.orchestration.child_context import ChildRun, ContextUsage


@dataclass
class _Cycle:
    # None after the checkpoint arrives, the child finishes, or the timeout fires.
    deadline: float | None
    action: str
    armed: bool = False


@dataclass
class _Owner:
    cycles: dict[ChildRun, _Cycle] = field(default_factory=dict)
    # Keep one pending event of each kind per run across follower reconnects.
    events: dict[tuple[ChildRun, str], dict[str, object]] = field(default_factory=dict)

    def prune(self, runs: Collection[ChildRun]) -> None:
        for run in self.cycles.keys() - runs:
            del self.cycles[run]
        active_instances = {run[0] for run in runs}
        for key in list(self.events):
            if key[0][0] not in active_instances:
                del self.events[key]

    def notify(self, run: ChildRun, kind: str, child: str, **fields: object) -> None:
        self.events[run, kind] = {"kind": kind, "child": child, **fields}


class ChildCheckpoints:
    """One request per run and high crossing, without depending on a follower."""

    def __init__(self) -> None:
        self._owners: dict[str, _Owner] = {}

    def prune(self, owners: Collection[str], children: Collection[str]) -> None:
        for key in self._owners.keys() - owners:
            del self._owners[key]
        for owner in self._owners.values():
            runs = {*owner.cycles, *(run for run, _ in owner.events)}
            owner.prune({run for run in runs if run[0] in children})

    def observe(
        self,
        ctx: ActionContext,
        nodes: Mapping[str, Node],
        identities: Mapping[str, ChildRun],
        readings: Mapping[str, ContextUsage],
        finished: Collection[str],
        *,
        mono: float,
        shared_uuids: Collection[str],
    ) -> None:
        policy = ctx.cfg.orchestration_view().repo.checkpoint
        if policy.action == "off":
            self._owners.pop(ctx.sender.key, None)
            return
        owner = self._owners.setdefault(ctx.sender.key, _Owner())
        owner.prune(set(identities.values()))
        for name, run in identities.items():
            child = nodes[name]
            reading = readings[name]
            cycle = owner.cycles.get(run)
            if not child.running:
                owner.cycles.pop(run, None)
                continue
            if name in finished:
                if cycle is not None:
                    cycle.deadline = None
                continue
            if cycle is not None:
                if cycle.deadline is not None and mono >= cycle.deadline:
                    cycle.deadline = None
                    owner.notify(run, "checkpoint-overdue", name, action=cycle.action)
                if reading["level"] in ("ok", "warn"):
                    cycle.armed = True
            if reading["level"] != "high" or (cycle is not None and not cycle.armed):
                continue
            uuid = child.config.get("volatile.uuid")
            if not uuid or uuid in shared_uuids:
                continue
            _alert(ctx, child, uuid, reading, policy.action)
            # A second crossing can repeat the reminder, but it does not extend an open request.
            if cycle is not None and cycle.deadline is not None:
                cycle.armed = False
            else:
                owner.cycles[run] = _Cycle(mono + policy.timeout_seconds, policy.action)
            owner.notify(run, "checkpoint-requested", name, action=policy.action, context=reading)

    def received(self, ctx: ActionContext, child: Node, run: ChildRun, text: str) -> bool:
        owner = self._owners.get(ctx.sender.key)
        if owner is None or (cycle := owner.cycles.get(run)) is None or cycle.deadline is None:
            return False
        cycle.deadline = None
        if cycle.action != "fresh":
            return False
        try:
            action, outcome, detail = apply_fresh(ctx, child, text)
        except Exception:
            action, outcome, detail = "fresh", "failed", "checkpoint restart could not be applied"
        owner.notify(
            run, "checkpoint-applied", child.short, action=action, outcome=outcome, detail=detail
        )
        return outcome == "started"

    def take_events(self, owner_key: str) -> list[dict[str, object]]:
        owner = self._owners.get(owner_key)
        if owner is None:
            return []
        events = list(owner.events.values())
        owner.events.clear()
        return events


def apply_fresh(ctx: ActionContext, child: Node, text: str) -> tuple[str, str, str]:
    """Apply a checkpoint effect against the current, not inventoried, grant."""
    from dataclasses import replace

    from jailbee.orchestration import actions, labels
    from jailbee.orchestration.protocol import RestartManifest

    try:
        raw = ctx.incus.config_get_checked(ctx.sender.full, labels.GRANT)
    except Exception:
        raw = None
    sender = replace(ctx.sender, config={**ctx.sender.config, labels.GRANT: raw or ""})
    live = replace(ctx, sender=sender)
    grant = live.grant()
    if grant is None or "restart" not in grant.operations:
        return "none", "degraded", "restart is not in the current grant"
    branch = child.config.get("user.jailbee.branch", child.short)
    prompt = (
        f"Continuing on branch {branch} after a context checkpoint. "
        f"Your checkpoint note: «{text}». Resume from there."
    )
    manifest = RestartManifest(
        version=1,
        id=new_host_id(),
        type="restart",
        child=child.short,
        prompt=prompt,
        agent_only=True,
    )
    outcome = actions.handle_restart(live, manifest)
    return "fresh", outcome.state, outcome.detail


def _alert(ctx: ActionContext, child: Node, uuid: str, reading: ContextUsage, action: str) -> None:
    tokens, window = reading["tokens"], reading["window"]
    usage = f"{tokens:,} tokens" if tokens is not None else "token usage unknown"
    if window is not None:
        usage += f" of {window:,}"
    body = (
        f"Your context level is high ({usage}). Configured follow-up action: {action}.\n\n"
        "At your next clean boundary, commit your work and send a checkpoint with enough "
        'text to resume: `jailbee inbox send message --kind checkpoint --wait --text "..."`. '
        "End your turn after sending it. A checkpoint is not a done report."
    )
    outbox.deliver(
        ctx.incus,
        ctx.root,
        child.full,
        InboxMessage.model_validate(
            {
                "version": 1,
                "id": new_host_id(),
                "type": "message",
                "from": "broker",
                "kind": "note",
                "body": body,
            }
        ),
        running=child.running,
        uid=ctx.cfg.container_user.uid,
        now=ctx.now,
        seq=next(ctx.seq),
        recipient_uuid=uuid,
    )
