"""The card's direct actions: server-owned choices a card may offer beside its facts.

A quick action is found by its ``key``, not by its label or place in a menu.
Most are leaves of the ordinary container menu under the same id. The ones
whose verb starts with `QUICK_PREFIX` exist only here, because they fix a
choice the menu's command asks for (how long to stay loose): neither the
ordinary menus nor the terminal list them. `BrowserActions.run` resolves them
again from the current snapshot and policy, so an id grants nothing and the
browser never supplies a command or a duration.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from jailbee.background import JOB_STOP, clearable
from jailbee.dashboard import actions as dact
from jailbee.dashboard.model import RepoTarget
from jailbee.git_status import BEHIND_UNKNOWN
from jailbee.state_service.dismissed_jobs import fingerprint
from jailbee.web.menu_layout import SESSIONS_VERB

if TYPE_CHECKING:
    from collections.abc import Callable

    from jailbee.dashboard.model import RepoGroup
    from jailbee.lifecycle import ContainerInfo
    from jailbee.web.orchestrators import Orchestrators

QUICK_PREFIX = "quick:"
MOUNTS_VERB = "view:mounts"
JOB_LOG_VERB = QUICK_PREFIX + "job-log:"

_NOT_RUNNING = "The container is not running"

_LOOSE_CHOICES = (
    ("net-loose-15m", "Loose for 15 minutes", "15m"),
    ("net-loose-1h", "Loose for 1 hour", "1h"),
    ("net-loose-never", "Loose without expiry", "never"),
)

_MENU_KEYS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("start", ("start",)),
    ("restart", ("restart",)),
    ("stop", ("stop",)),
    ("destroy", ("destroy",)),
    ("egress", ("net egress ls",)),
    ("git-pull", ("git pull",)),
    ("git-push", ("git push",)),
    ("git-push-pr", ("git push --pr",)),
    ("outbox", ("outbox browse",)),
    ("job-clear", ("job clear",)),
    ("autostart-status", (f"extra:{dact.AUTOSTART_STATUS}",)),
)
"""Quick key and the ordinary menu verbs that serve it, the first offered one winning."""


@dataclass(frozen=True)
class QuickAction:
    key: str
    label: str
    verb: str
    argv: tuple[str, ...] | None = None
    """The command of a `QUICK_PREFIX` verb; None for a view and for a menu leaf."""
    reason: str | None = None
    """Why it cannot be chosen now; None when it can."""


def quick_actions(
    info: ContainerInfo,
    group: RepoGroup,
    *,
    leaves: Sequence[tuple[str, str]],
    refused: Sequence[tuple[str, str, str]],
    refusal: Callable[[Sequence[str]], str | None],
    mounts_refusal: str | None,
    orchestrators: Orchestrators,
) -> list[QuickAction]:
    """The card's quick actions for ``info``, unavailable ones with their reason.

    ``leaves`` and ``refused`` are the container's ordinary menu leaves;
    ``refusal`` is the policy's answer for a command. A key that does not apply
    to the container at all (``start`` while it runs) is left out.
    """
    found = [
        QuickAction("sessions", "Sessions", SESSIONS_VERB),
        QuickAction("mounts", "Mounts", MOUNTS_VERB, reason=mounts_refusal),
    ]
    if RepoTarget.of(group) is None:
        return found
    offered: Mapping[str, tuple[str, str | None]] = {
        **{verb: (label, reason) for label, verb, reason in refused},
        **{verb: (label, None) for label, verb in leaves},
    }
    for key, verbs in _MENU_KEYS:
        verb = next((v for v in verbs if v in offered), None)
        if verb is not None:
            label, reason = offered[verb]
            found.append(QuickAction(key, label, verb, reason=reason))

    def command(key: str, label: str, argv: list[str], unavailable: str | None) -> None:
        # The policy's refusal is the one no change of state can lift.
        reason = refusal(argv) or unavailable
        found.append(QuickAction(key, label, QUICK_PREFIX + key, tuple(argv), reason))

    stopped = None if info.state == "Running" else _NOT_RUNNING
    command(
        "net-strict",
        "Strict",
        ["net", "strict", info.name],
        stopped or ("The network is already strict" if info.network == "strict" else None),
    )
    for key, label, duration in _LOOSE_CHOICES:
        command(key, label, ["net", "loose", "--for", duration, info.name], stopped)

    if info.job_phase is not None:
        # As the menu's own Job log leaf: a live worker's log is followed.
        follow = info.job_pid is None or not clearable(
            info.job_phase, info.job_pid, live=info.job_live
        )
        started = info.job_started_at.isoformat() if info.job_started_at is not None else ""
        argv = [
            "job",
            "log",
            *(["--follow"] if follow else []),
            "--started-at",
            started,
            info.name,
        ]
        reason = (
            refusal(argv)
            or ("Stopping a container keeps no log" if info.job_kind == JOB_STOP else None)
            or (None if started else "This job cannot be told from another one")
        )
        verb = JOB_LOG_VERB + job_digest(info)
        found.append(QuickAction("job-log", "Job log", verb, tuple(argv), reason))
    elif info.autostart_failed and not any(a.key == "autostart-status" for a in found):
        command(
            "autostart-status", "Autostart status", dact.autostart_status_argv(info.name), stopped
        )

    against = orchestrators.sync_text(info)
    target_reason, tree_reason = _diff_reasons(info, against)
    git = info.git_status
    sync = git.sync_target if git is not None else None
    command(
        "diff-target",
        f"Committed diff {against}" if sync is not None else "Committed diff",
        ["git", "diff", "--against", (sync.sha if sync else None) or "", info.name],
        target_reason,
    )
    command("diff-wt", "Working tree diff", ["git", "diff", "--wt", info.name], tree_reason)
    return found


def job_digest(info: ContainerInfo) -> str:
    """Names this run of the job, so an id published for one never opens another's log."""
    return hashlib.sha256((fingerprint(info) or "").encode()).hexdigest()[:16]


def _diff_reasons(info: ContainerInfo, against: str) -> tuple[str | None, str | None]:
    """Why the committed and the working tree diff cannot be shown; None when they can.

    The committed diff is only ever against the card's own sync target: a target
    that is unknown or not in the container is said to be so, never replaced.
    """
    if info.mode == "mount":
        shared = "The container works in the host's own checkout; use Git there"
        return shared, shared
    if info.state != "Running":
        return _NOT_RUNNING, _NOT_RUNNING
    git = info.git_status
    tree = "The working tree has no tracked changes" if git and git.wt == "clean" else None
    sync = git.sync_target if git is not None else None
    if git is None or sync is None or not sync.sha:
        return "The commit to compare with is not known", tree
    if git.behind_count == BEHIND_UNKNOWN:
        return "The container does not have the commit to compare with yet", tree
    if git.target_diff == "clean":
        return f"No committed changes {against}", tree
    return None, tree
