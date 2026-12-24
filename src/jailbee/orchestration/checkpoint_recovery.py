"""What becomes of a checkpoint negotiation when the broker starts again.

The policy goes on where it was: decisions, growth thresholds, used attempts and deadlines.
Authority does not. An open request gets a new id, which a reply to the old one is told; a
permission that was not used is void, and its agent hears so.
A submitted compact goes on under its own deadline. An input or a restart that was about to
happen is marked `interrupted`: `checkpoint_compact` and `checkpoint_advance` look for its
traces first, and may repeat it once if there are none.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from jailbee.orchestration.checkpoint_held import NOTE_HOLD, not_begun
from jailbee.orchestration.checkpoint_store import Moment

if TYPE_CHECKING:
    from pathlib import Path

    from jailbee.incus import Incus
    from jailbee.orchestration.broker_state import BrokerMemory
    from jailbee.orchestration.checkpoint_cycle import Cycle


log = logging.getLogger(__name__)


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
    latest = {key: at for at, key in sorted((run[2], run[0]) for run in runs if run[2] is not None)}
    for key, restarted in latest.items():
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
        cycle.hold(not_begun(pending.offer, mono=mono))
    elif pending.submitted is None or pending.continuing:
        # After every restart anew: the last broker may have repeated it a moment ago.
        pending.interrupted = mono + NOTE_HOLD
