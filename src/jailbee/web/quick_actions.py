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

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from jailbee.dashboard import actions as dact
from jailbee.dashboard.model import RepoTarget
from jailbee.web.menu_layout import SESSIONS_VERB

if TYPE_CHECKING:
    from collections.abc import Callable

    from jailbee.dashboard.model import RepoGroup
    from jailbee.lifecycle import ContainerInfo

QUICK_PREFIX = "quick:"
MOUNTS_VERB = "view:mounts"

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
    return found
