"""The two-tier gather schedule, in the one place it now lives.

A cheap base tier (`incus list`, background jobs, CPU readings) every
``interval``; the expensive git tier (one `incus exec` per running container)
every ``git_interval``. Nothing here knows about sockets: `server.StateServer`
calls `Gatherer.tick` and ships whatever it returns.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from jailbee.agent_activity import ActivityReader
from jailbee.agent_status import annotate_routes
from jailbee.dashboard.context_usage import annotate_context
from jailbee.dashboard.model import (
    RepoGroup,
    carry_forward_git_status,
    gather_live,
    sample_activity,
)
from jailbee.dashboard.prompt_cache import annotate_cache_ttl
from jailbee.dashboard.system import SystemReader, pool_names
from jailbee.host_resume import resumable_repos
from jailbee.host_target import ParentHead
from jailbee.notification_spool import SpoolReader
from jailbee.outbox import sent
from jailbee.procstat import PRIME_INTERVAL_SECONDS, ActivitySampler
from jailbee.state_service.protocol import GatherError, Snapshot, UserNotification
from jailbee.update_check import current_notice

if TYPE_CHECKING:
    from pathlib import Path

    from jailbee.context_levels import ContextLevelRule
    from jailbee.dashboard.prompt_cache import TtlRule
    from jailbee.dashboard.system import SystemStatus
    from jailbee.global_config import DashboardRefresh
    from jailbee.incus import Incus
    from jailbee.pr_autofetch import PrHeadAutofetcher
    from jailbee.quota import AccountQuota
    from jailbee.state_service.service_probe import ServiceProbe
    from jailbee.update_check import UpdateNotice

log = logging.getLogger(__name__)

UPDATE_INTERVAL = 60.0
"""Seconds between reads of the update notice. A refresh reads it at once."""

FAST_INTERVAL = 1.0
FAST_GIT_INTERVAL = 3.0
"""The base and git tier intervals while a refresh's settle window is open."""


@dataclass(frozen=True)
class Cadence:
    interval: float
    git_interval: float
    git: bool
    activity: bool = True

    @classmethod
    def from_config(cls, refresh: DashboardRefresh) -> Cadence:
        """The configured cadence, floored: 0.5 s, and git no faster than base."""
        interval = max(0.5, refresh.interval)
        return cls(
            interval, max(refresh.git_interval, interval), refresh.git, refresh.agent_activity
        )


def refresh_due(
    *,
    now: float,
    last_base: float | None,
    last_full: float | None,
    cadence: Cadence,
    active: bool,
    refresh: bool,
    fast: bool = False,
) -> tuple[bool, bool]:
    """``(gather now, include the git tier)``.

    Nothing is gathered for nobody: with no active client only a `refresh`
    gets through. The very first gather is base-only so the first frame
    arrives fast; the git tier follows on the next tick (``last_full`` is
    still None then). ``now`` and the ``last_*`` stamps are monotonic.

    ``fast`` (a refresh's settle window is open) caps both intervals at
    `FAST_INTERVAL` / `FAST_GIT_INTERVAL`: the state an action set in motion
    needs a few seconds to settle, and a single gather right after it would
    show the half-way picture.
    """
    if not (active or refresh):
        return False, False
    if fast:
        cadence = replace(
            cadence,
            interval=min(cadence.interval, FAST_INTERVAL),
            git_interval=min(cadence.git_interval, FAST_GIT_INTERVAL),
        )
    if last_base is None:
        return True, False
    do_git = cadence.git and (
        refresh or last_full is None or now >= last_full + cadence.git_interval
    )
    do_base = refresh or do_git or now >= last_base + cadence.interval
    return do_base, do_git


def _running_heads(
    groups: list[RepoGroup], seen_at: float, previous: dict[str, ParentHead]
) -> dict[str, ParentHead]:
    """Every running container's probed HEAD, stamped with the pass time.

    A running container whose probe failed keeps its previous entry (and its
    older stamp): the card's age keeps growing instead of the children
    flapping to the host-branch fallback for one pass.
    """
    heads: dict[str, ParentHead] = {}
    for g in groups:
        for c in g.containers:
            if c.state != "Running":
                continue
            if c.git_status is not None and c.git_status.head_sha:
                heads[c.name] = ParentHead(c.git_status.head_sha, seen_at)
            elif c.name in previous:
                heads[c.name] = previous[c.name]
    return heads


def _repository_activity_key(group: RepoGroup) -> tuple[bool, float, str]:
    from jailbee.dashboard.sorting import newest_session_activity

    stamps = [
        stamp
        for container in group.containers
        if (stamp := newest_session_activity(container)) is not None
    ]
    latest = max(stamps) if stamps else None
    return (latest is None, -latest if latest is not None else 0.0, group.prefix)


def repository_activity_order(groups: list[RepoGroup]) -> list[str]:
    return [group.prefix for group in sorted(groups, key=_repository_activity_key)]


class Gatherer:
    """Runs the schedule and turns each gather into a `Snapshot` or `GatherError`.

    Not thread-safe: the server calls `tick` from one worker thread at a time.
    """

    def __init__(
        self,
        incus: Incus,
        cadence: Cadence,
        *,
        gather: Callable[..., list[RepoGroup]] = gather_live,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        wall_clock: Callable[[], datetime] = lambda: datetime.now().astimezone(),
        update: Callable[[], UpdateNotice | None] = current_notice,
        system: SystemReader | None = None,
        sent_counts: Callable[[], sent.SentCounts] = sent.counts,
        recorder: Callable[[list[RepoGroup]], None] | None = None,
        pr_heads: PrHeadAutofetcher | None = None,
        services: ServiceProbe | None = None,
        spool: SpoolReader | None = None,
        cache_ttl: Sequence[TtlRule] = (),
        context_levels: Sequence[ContextLevelRule] = (),
        quota_read: Callable[[list[RepoGroup]], list[AccountQuota]] | None = None,
    ) -> None:
        self._quota_read = quota_read or (lambda groups: _collect_quota(groups, incus))
        self._quota_lock = threading.Lock()
        self._quota_rows: list[AccountQuota] = []
        self._quota_pending = False
        self._quota_last: float | None = None
        self._quota_generation = 0
        self._cache_ttl = tuple(cache_ttl)
        self._context_levels = tuple(context_levels)
        self._spool = spool if spool is not None else SpoolReader(clock=clock)
        self._notifications: list[UserNotification] = []
        self._services = services
        self._pr_heads = pr_heads
        self._recorder = recorder
        self._sent_counts = sent_counts
        self._incus = incus
        self.cadence = cadence
        self._gather = gather
        self._clock = clock
        self._sleep = sleep
        self._wall_clock = wall_clock
        # One sampler for the service's lifetime: a rate needs the previous reading.
        self._sampler = ActivitySampler()
        # Owned for the service's lifetime: it remembers where each live
        # session's transcript is.
        self._reader = ActivityReader() if cadence.activity else None
        self._primed = False
        self._last_base: float | None = None
        self._last_full: float | None = None
        self._prev: list[RepoGroup] = []
        # Each running container's HEAD as the last git pass saw it: the next
        # pass compares a child or fork with its parent's entry.
        self._heads: dict[str, ParentHead] = {}
        self._seq = 0
        self._update = update
        # Pool reads are throttled inside the reader; the base tier adds no incus call.
        self._system = system or SystemReader(interval=cadence.git_interval)
        self._update_notice: UpdateNotice | None = None
        self._last_update: float | None = None
        # The message of the failure being logged, so an outage that lasts
        # all night writes one traceback, not one every few seconds.
        self._failing: str | None = None

    def tick(
        self, *, active: bool, refresh: bool, roots: Sequence[Path], fast: bool = False
    ) -> Snapshot | GatherError | None:
        """Gather if due. None when nothing was due.

        ``fast`` is the settle window of `refresh_due`. ``roots`` are the
        connected clients' cwd repos, gathered on top of the
        registered ones. A failed gather is reported, never raised, and still
        moves the schedule on — so a dead incusd is retried once per
        ``interval``, not in a hot loop.
        """
        do_base, do_git = refresh_due(
            now=self._clock(),
            last_base=self._last_base,
            last_full=self._last_full,
            cadence=self.cadence,
            active=active,
            refresh=refresh,
            fast=fast,
        )
        if not do_base:
            return None
        result: Snapshot | GatherError
        # Gaps reveal failed gathers even when clients coalesce error updates.
        self._seq += 1
        try:
            groups = self._gather(
                self._incus, roots, with_git=do_git, parent_heads=dict(self._heads)
            )
            if not do_git:
                carry_forward_git_status(groups, self._prev)
            if not self._primed:
                # A rate needs two readings; only the /proc read repeats.
                sample_activity(groups, self._sampler, self._reader)
                self._sleep(PRIME_INTERVAL_SECONDS)
                self._primed = True
            sample_activity(groups, self._sampler, self._reader)
            for group in groups:
                annotate_cache_ttl([group], self._cache_ttl, group.cache_aliases)
                for info in group.containers:
                    annotate_routes(info, group.alias_routes)
            annotate_context(groups, self._context_levels)
            self._annotate_sent(groups)
            self._annotate_pr_heads(groups)
            self._annotate_services(groups)
            self._record_sessions(groups)
        except Exception as exc:  # reported to every client; the service lives on
            message = str(exc) or type(exc).__name__
            if message != self._failing:
                log.warning("gather failed", exc_info=True)
                self._failing = message
            result = GatherError(message, self._seq)
        else:
            if self._failing is not None:
                log.warning("gather recovered (was failing: %s)", self._failing)
                self._failing = None
            self._prev = groups
            if do_git:
                self._heads = _running_heads(groups, self._wall_clock().timestamp(), self._heads)
            result = Snapshot(
                self._seq,
                self._wall_clock(),
                self.cadence.git,
                groups,
                self._update_notice_now(refresh=refresh),
                self._system_now(groups),
                resumable_repos(groups),
                quota=self._quota_now(groups),
                repository_activity_order=repository_activity_order(groups),
                context_levels=self._context_levels,
            )
        if isinstance(result, Snapshot):
            try:
                self._notifications.extend(self._spool.read(result))
            except Exception:
                log.warning("notification spool read failed", exc_info=True)
        stamp = self._clock()
        self._last_base = stamp
        # A failure stamps the git tier too: otherwise a failed first (base-only)
        # gather leaves ``last_full`` unset and the git tier retries next tick.
        if do_git or isinstance(result, GatherError):
            self._last_full = stamp
        return result

    def _quota_now(self, groups: list[RepoGroup]) -> list[AccountQuota]:
        now = self._clock()
        with self._quota_lock:
            if not self._quota_pending and (
                self._quota_last is None or now - self._quota_last >= 300
            ):
                self._quota_pending = True
                self._quota_last = now
                threading.Thread(
                    target=self._read_quota,
                    args=(list(groups), self._quota_generation),
                    daemon=True,
                ).start()
            rows = self._quota_rows
        instant = self._wall_clock().astimezone(UTC)
        from jailbee.quota import annotate_session_accounts

        annotate_session_accounts(groups, rows)
        return [
            replace(row, windows=tuple(w for w in row.windows if w.resets_at > instant))
            for row in rows
            if row.windows
        ]

    def quota_requested(self) -> None:
        """Reload cached observations after an explicit probe, without probing on a tick."""
        with self._quota_lock:
            self._quota_generation += 1
            self._quota_last = None

    def _read_quota(self, groups: list[RepoGroup], generation: int) -> None:
        try:
            rows = self._quota_read(groups)
            with self._quota_lock:
                if generation == self._quota_generation:
                    self._quota_rows = rows
        except Exception:
            log.debug("quota collection failed", exc_info=True)
        finally:
            with self._quota_lock:
                self._quota_pending = False

    def take_notifications(self) -> list[UserNotification]:
        """Drain spool entries after the tick worker returns, for the sole producer."""
        entries, self._notifications = self._notifications, []
        return entries

    def _annotate_pr_heads(self, groups: list[RepoGroup]) -> None:
        """Start due PR head fetches and note their outcome; never fails the gather."""
        if self._pr_heads is None:
            return
        try:
            self._pr_heads.annotate(groups)
        except Exception:
            log.debug("PR head autofetch failed", exc_info=True)

    def _annotate_services(self, groups: list[RepoGroup]) -> None:
        """Write each running container's service states; never fails the gather."""
        if self._services is None:
            return
        try:
            self._services.annotate(groups)
        except Exception:
            log.debug("service probe failed", exc_info=True)

    def _record_sessions(self, groups: list[RepoGroup]) -> None:
        """Hand the live sessions to the recorder; its failure never fails the gather."""
        if self._recorder is None:
            return
        try:
            self._recorder(groups)
        except Exception:
            log.debug("session recording failed", exc_info=True)

    def _annotate_sent(self, groups: list[RepoGroup]) -> None:
        """Write the Sent record counts onto the groups and their containers.

        One read per round; a failed read leaves every count 0, never failing the gather.
        """
        try:
            counts = self._sent_counts()
        except Exception:
            log.debug("sent counts read failed", exc_info=True)
            return
        for group in groups:
            group.sent_count = counts.by_prefix.get(group.prefix, 0)
            for c in group.containers:
                c.sent_count = counts.by_uuid.get(c.uuid, 0) if c.uuid else 0

    def _update_notice_now(self, *, refresh: bool) -> UpdateNotice | None:
        """The update notice, re-read once a minute or when a client asks.

        A courtesy never fails a gather: a read that raises keeps nothing and
        is retried on the next interval.
        """
        now = self._clock()
        due = self._last_update is None or refresh or now - self._last_update >= UPDATE_INTERVAL
        if due:
            self._last_update = now
            try:
                self._update_notice = self._update()
            except Exception:
                log.debug("update notice read failed", exc_info=True)
                self._update_notice = None
        return self._update_notice

    def _system_now(self, groups: list[RepoGroup]) -> SystemStatus | None:
        """Host memory and storage; a failed read ships None, never fails the gather."""
        try:
            return self._system.read(self._incus, pool_names(groups))
        except Exception:
            log.debug("system status read failed", exc_info=True)
            return None


def _collect_quota(
    groups: list[RepoGroup], incus: Incus, *, probe_codex: bool = False
) -> list[AccountQuota]:
    from pathlib import Path

    from jailbee.config import load_repo_config
    from jailbee.dashboard.model import global_config_or_defaults
    from jailbee.quota import collect

    for group in groups:
        if group.repo_root is not None:
            try:
                cfg = load_repo_config(Path(group.repo_root))
                return collect(
                    cfg,
                    global_config_or_defaults(),
                    incus,
                    probe_codex=probe_codex,
                    prefixes={g.prefix for g in groups},
                    session_evidence=not probe_codex,
                )
            except Exception:
                log.debug("quota repo unavailable", exc_info=True)
    return []
