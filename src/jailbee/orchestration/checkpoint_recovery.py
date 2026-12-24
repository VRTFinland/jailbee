"""What becomes of a checkpoint negotiation when the broker starts again.

The policy goes on where it was: decisions, growth thresholds, used attempts and deadlines.
Authority does not. An open request gets a new id, which a reply to the old one is told; a
permission that was not used is void, and its agent hears so. An action that had begun is
neither repeated nor asked for again: it is reported once as uncertain.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from jailbee.orchestration import checkpoint_report
from jailbee.orchestration.checkpoint_advance import not_ours
from jailbee.orchestration.checkpoint_compact import let_go, went_on
from jailbee.orchestration.checkpoint_held import NOTE_HOLD, shortly
from jailbee.orchestration.checkpoint_store import Moment

if TYPE_CHECKING:
    from pathlib import Path

    from jailbee.incus import Incus
    from jailbee.orchestration.broker_state import BrokerMemory
    from jailbee.orchestration.checkpoint_cycle import Cycle
    from jailbee.orchestration.checkpoint_series import Party
    from jailbee.orchestration.child_context import Sample


log = logging.getLogger(__name__)

NOT_BEGUN = "the broker restarted before the action began"
INTERRUPTED = "the broker restarted while the action was under way"


def restore(memory: BrokerMemory, incus: Incus, root: Path) -> bool:
    """Take over what the former broker left.

    False if that could not be read yet; until then nothing is negotiated.
    """
    now = Moment(memory.clock(), memory.wall())
    try:
        runs = memory.checkpoints.restore(
            incus, root, now, at=datetime.fromtimestamp(now.wall, UTC), seq=memory.seq
        )
    except OSError:
        log.exception("broker: the checkpoint negotiations could not be restored; will retry")
        return False
    # The latest restart of each agent: the run of a former one may still be stored too.
    for restarted, key in sorted((run[2], run[0]) for run in runs if run[2] is not None):
        memory.child_contexts.restarted(key, restarted)
    return True


def take_over(cycle: Cycle, mono: float) -> None:
    """Void what the former broker allowed. Doing it again after another restart adds nothing."""
    pending = cycle.pending
    if pending is None:
        if cycle.deadline is not None and mono < cycle.deadline:
            cycle.reissue()
    elif not pending.underway():
        # As after newer work: a `done` or a compaction may still end it without a word.
        cycle.hold(replace(shortly(pending.offer, NOT_BEGUN, mono=mono), counts=False))
    elif pending.interrupted is None:
        pending.interrupted = mono + NOTE_HOLD


def settle(party: Party, cycle: Cycle, sample: Sample) -> bool:
    """Report an action that the restart interrupted; True while a reading is waited for."""
    pending = cycle.pending
    if pending is None or pending.interrupted is None:
        return False
    if sample.session_id is None and party.clock() < pending.interrupted:
        return True
    submitted, confirmed = pending.submitted is not None, pending.confirmed
    moved_on = went_on(party.ctx, pending, cycle.session_id, party.wall())
    cycle.pending = None
    if confirmed:
        cycle.finish_action(party.wall())
    else:
        cycle.action_uncertain(party.wall())
    if moved_on:
        return False
    fresh = cycle.action == "fresh"
    checkpoint_report.action_failed(
        party,
        cycle.action,
        INTERRUPTED,
        stage="continuation" if confirmed else "completion" if submitted else "start",
        uncertain=not confirmed or pending.continuing,
        outcome="uncertain" if fresh else None,
    )
    replaced = sample.session_id not in (None, cycle.session_id)
    # A new agent after `fresh` may be the one that this very action started.
    if pending.continuing or (replaced and not fresh) or not_ours(party):
        return False
    if submitted:
        let_go(party.ctx, party.node, pending, cycle.session_id, INTERRUPTED, wall=party.wall())
    else:
        party.release(INTERRUPTED, uncertain=True, note=pending.note)
    return False
