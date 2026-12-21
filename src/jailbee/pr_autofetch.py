"""Keep the host's copy of each bound PR's head current, for the state service.

A PR-bound container's ↑/↓ compare with `refs/jailbee/pr/<N>/head` on the host
(`host_target.resolve_sync_target`), which only moves when something fetches.
`PrHeadAutofetcher` is the something: once per gather it starts a background
fetch for every bound PR whose last attempt is older than the repo's
`pr.autofetch_interval`, and writes what it knows — when the head was last
fetched, the last failure — onto each container's `SyncTarget` so the card can
say so. The fetch never prompts (`pr.fetch_pr_head_unattended`), runs off the
gather's critical path, and a failure keeps the old ref and waits for the next
interval. The same cadence checks candidate publish heads for the shared menu.
With `pr.autofetch` off neither lookup runs.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from jailbee.dashboard.model import RepoGroup
    from jailbee.lifecycle import ContainerInfo

log = logging.getLogger(__name__)

PrState = Literal["open", "draft", "merged", "closed"]


def read_pr_state(root: Path, number: int, remote: str) -> PrState:
    from jailbee.pr import resolve_pr

    info = resolve_pr(root, number, remote=remote, timeout=10.0)
    if info.state == "OPEN":
        return "draft" if info.is_draft else "open"
    return "merged" if info.state == "MERGED" else "closed"


POLICY_TTL = 30.0
"""Seconds a repo's autofetch policy is reused before its config is read again."""

PUBLISH_MAX_AGE_INTERVALS = 2
"""Keep successful label evidence for less than two intervals, even on failure."""


@dataclass(frozen=True)
class AutofetchPolicy:
    """What a repo's config says about autofetching its PR heads."""

    repo_root: Path
    remote: str
    enabled: bool
    interval: float
    publish_repo: str | None = None
    ai_branch: bool = False


@dataclass
class _PolicyObservation:
    attempted: float
    in_flight: bool = True
    policy: AutofetchPolicy | None = None


@dataclass
class _PublishObservation:
    attempted: float
    in_flight: bool = True
    match: int | Literal["absent"] | None = None
    observed_at: float | None = None


@dataclass
class _PrState:
    last_attempt: float | None = None  # monotonic
    in_flight: bool = False
    fetched_at: float | None = None  # wall clock, epoch seconds
    error: str | None = None
    error_at: float | None = None
    error_sha: str | None = None  # the ref's sha when the failure was first shown
    pr_state: PrState | None = None
    metadata_attempt: float | None = None
    metadata_flight: bool = False


def read_policy(repo_root: Path) -> AutofetchPolicy | None:
    """The repo's autofetch policy from its config; None when it cannot be loaded."""
    from jailbee.config.loader import load_repo_config
    from jailbee.git import get_remote_push_urls, get_remote_url
    from jailbee.github_repo import github_slug, is_github_slug

    try:
        cfg = load_repo_config(repo_root)
    except Exception:
        log.debug("autofetch: config of %s not loadable", repo_root, exc_info=True)
        return None
    repo = None
    if cfg.pr.autofetch:
        raw = github_slug(get_remote_url(cfg.repo_root, cfg.upstream_remote, timeout=10) or "")
        if raw and is_github_slug(raw):
            destinations = get_remote_push_urls(cfg.repo_root, cfg.upstream_remote)
            if {(github_slug(url) or "").lower() for url in destinations} == {raw.lower()}:
                repo = raw.lower()
    return AutofetchPolicy(
        repo_root=cfg.repo_root,
        remote=cfg.upstream_remote,
        enabled=cfg.pr.autofetch,
        interval=float(cfg.pr.autofetch_interval),
        publish_repo=repo,
        ai_branch=cfg.pr.ai_branch,
    )


def _fetch_unattended(repo_root: Path, number: int, remote: str) -> None:
    from jailbee.pr import fetch_pr_head_unattended

    fetch_pr_head_unattended(repo_root, number, remote=remote)


class _LookupWorkers:
    """Drain queued work with at most four daemon threads per autofetcher."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: deque[Callable[[], None]] = deque()
        self._running = 0

    def submit(self, job: Callable[[], None]) -> None:
        with self._lock:
            self._pending.append(job)
            if self._running < 4:
                self._running += 1
                try:
                    threading.Thread(target=self._drain, name="pr-autofetch", daemon=True).start()
                except Exception:
                    self._running -= 1
                    self._pending.pop()
                    raise

    def _drain(self) -> None:
        while True:
            with self._lock:
                if not self._pending:
                    self._running -= 1
                    return
                job = self._pending.popleft()
            try:
                job()
            except Exception:
                log.debug("PR lookup worker failed", exc_info=True)


class _ImplicitRepo:
    """One cached gh default per repository and upstream; worker access only."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.attempted: float | None = None
        self.repo: str | None = None

    def read(self, policy: AutofetchPolicy, clock: Callable[[], float]) -> str | None:
        from jailbee.pr import implicit_gh_repo

        with self.lock:
            now = clock()
            if self.attempted is None or now - self.attempted >= policy.interval:
                self.repo = implicit_gh_repo(policy.repo_root)
                self.attempted = clock()
            return self.repo


class PrHeadAutofetcher:
    """Schedules PR head fetches and annotates sync targets with their outcome.

    ``policy``, ``fetch``, ``submit`` and the two clocks are seams: the state
    service uses the defaults; tests pass a fake policy, a recording fetch and
    a synchronous ``submit``.
    """

    def __init__(
        self,
        *,
        policy: Callable[[Path], AutofetchPolicy | None] = read_policy,
        fetch: Callable[[Path, int, str], None] = _fetch_unattended,
        metadata: Callable[[Path, int, str], PrState] | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        submit: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        self._policy = policy
        self._fetch = fetch
        self._metadata = metadata
        self._clock = clock
        self._wall = wall
        self._submit = submit if submit is not None else _LookupWorkers().submit
        self._lock = threading.Lock()
        self._states: dict[tuple[Path, int], _PrState] = {}
        self._policies: dict[str, _PolicyObservation] = {}
        self._publish: dict[tuple[Path, str, str, bool], _PublishObservation] = {}
        self._implicit_repos: dict[tuple[Path, str, str], _ImplicitRepo] = {}

    def annotate(self, groups: Iterable[RepoGroup]) -> None:
        """Schedule due lookups and annotate sync targets and PR menu evidence."""
        active: set[tuple[Path, str, str, bool]] = set()
        for group in groups:
            for c in group.containers:
                c.pr_push_match = None
            if group.repo_root is None:
                continue
            policy = self._policy_for(group.repo_root)
            if policy is None:
                continue
            for number in {c.pr_number for c in group.containers if c.pr_number is not None}:
                self._maybe_fetch(policy, number)
                self._maybe_metadata(policy, number)
            for c in group.containers:
                self._annotate_publish(c, policy, active)
                if c.pr_number is not None:
                    state = self._state(policy.repo_root, c.pr_number)
                    with self._lock:
                        c.pr_state = state.pr_state
                gs = c.git_status
                if c.pr_number is None or gs is None or gs.sync_target is None:
                    continue
                if gs.sync_target.parent is not None:
                    continue  # a child compares with its parent; no PR head facts apply
                state = self._state(policy.repo_root, c.pr_number)
                with self._lock:
                    self._settle_error(state, gs.sync_target.sha)
                    target = replace(
                        gs.sync_target,
                        autofetch=policy.enabled,
                        fetched_at=state.fetched_at,
                        fetch_error=state.error,
                        fetch_error_at=state.error_at,
                    )
                c.git_status = replace(gs, sync_target=target)
        with self._lock:
            self._publish = {
                key: value
                for key, value in self._publish.items()
                if key in active or value.in_flight
            }

    def _annotate_publish(
        self, c: ContainerInfo, policy: AutofetchPolicy, active: set[tuple[Path, str, str, bool]]
    ) -> None:
        from jailbee.pr import PrResolveError, gh_repo_overridden, open_publish_pr

        repo, candidate = policy.publish_repo, c.pr_push_candidate
        if (
            not policy.enabled
            or repo is None
            or candidate is None
            or c.state != "Running"
            or c.mode == "mount"
            or c.outbox_pr != 0
        ):
            return
        head, number = candidate
        # An unbound push first attempts adoption in gh's default repository,
        # then pins the create/update to the configured upstream repository.
        unbound = number is None
        if unbound and gh_repo_overridden():
            return
        # A pinned lookup must not stand in for one that verified gh's default.
        key = (policy.repo_root, repo, head, unbound)
        active.add(key)
        now = self._clock()
        with self._lock:
            value = self._publish.get(key)
            if value is None:
                value = self._publish[key] = _PublishObservation(now)
            else:
                if (
                    value.observed_at is not None
                    and now - value.observed_at < PUBLISH_MAX_AGE_INTERVALS * policy.interval
                ):
                    match = value.match
                    if number is not None:
                        c.pr_push_match = match if match == number else None
                    elif match != "absent" or not policy.ai_branch:
                        c.pr_push_match = match
                if value.in_flight or now - value.attempted < policy.interval:
                    return
                value.attempted = now
                value.in_flight = True
            implicit = None
            if unbound:
                repo_key = (policy.repo_root, policy.remote, repo)
                implicit = self._implicit_repos.get(repo_key)
                if implicit is None:
                    implicit = self._implicit_repos[repo_key] = _ImplicitRepo()

        def job() -> None:
            try:
                default_repo = implicit.read(policy, self._clock) if implicit is not None else repo
                if default_repo is None:
                    return  # Failed lookup: preserve recent evidence, not an asserted mismatch.
                match = (
                    open_publish_pr(policy.repo_root, repo, head) if default_repo == repo else None
                )
            except PrResolveError:
                log.debug("PR push target lookup failed", exc_info=True)
            else:
                with self._lock:
                    value.match = match
                    value.observed_at = self._clock()
            finally:
                with self._lock:
                    value.in_flight = False

        try:
            self._submit(job)
        except Exception:
            with self._lock:
                value.in_flight = False
            log.debug("PR push target lookup submission failed", exc_info=True)

    def _settle_error(self, state: _PrState, sha: str | None) -> None:
        """Drop a failure the ref has moved past (a manual fetch succeeded). Lock held."""
        if state.error is None or sha is None:
            return
        if state.error_sha is None:
            state.error_sha = sha
        elif state.error_sha != sha:
            state.fetched_at = self._wall()
            state.error = state.error_at = state.error_sha = None

    def _policy_for(self, repo_root: str) -> AutofetchPolicy | None:
        now = self._clock()
        with self._lock:
            value = self._policies.get(repo_root)
            if value is None:
                value = self._policies[repo_root] = _PolicyObservation(now)
            elif value.in_flight or now - value.attempted < POLICY_TTL:
                return value.policy
            else:
                value.attempted = now
                value.in_flight = True

        def job() -> None:
            try:
                policy = self._policy(Path(repo_root))
                with self._lock:
                    value.policy = policy
            finally:
                with self._lock:
                    value.in_flight = False

        try:
            self._submit(job)
        except Exception:
            with self._lock:
                value.in_flight = False
            log.debug("PR policy lookup submission failed", exc_info=True)
        with self._lock:
            return value.policy

    def _state(self, repo_root: Path, number: int) -> _PrState:
        with self._lock:
            return self._states.setdefault((repo_root, number), _PrState())

    def _maybe_metadata(self, policy: AutofetchPolicy, number: int) -> None:
        if not policy.enabled or self._metadata is None:
            return
        state = self._state(policy.repo_root, number)
        now = self._clock()
        with self._lock:
            if state.metadata_flight or (
                state.metadata_attempt is not None
                and now - state.metadata_attempt < policy.interval
            ):
                return
            state.metadata_flight = True
            state.metadata_attempt = now

        def job() -> None:
            try:
                value = (
                    self._metadata(policy.repo_root, number, policy.remote)
                    if self._metadata
                    else None
                )
            except Exception:
                log.debug("PR metadata lookup failed", exc_info=True)
            else:
                with self._lock:
                    state.pr_state = value
            finally:
                with self._lock:
                    state.metadata_flight = False

        try:
            self._submit(job)
        except Exception:
            with self._lock:
                state.metadata_flight = False
            log.debug("PR metadata submission failed", exc_info=True)

    def _maybe_fetch(self, policy: AutofetchPolicy, number: int) -> None:
        if not policy.enabled:
            return
        state = self._state(policy.repo_root, number)
        now = self._clock()
        with self._lock:
            if state.in_flight or (
                state.last_attempt is not None and now - state.last_attempt < policy.interval
            ):
                return
            state.in_flight = True
            state.last_attempt = now

        def job() -> None:
            error: str | None = None
            try:
                self._fetch(policy.repo_root, number, policy.remote)
            except Exception as exc:  # recorded for the card; the service lives on
                error = str(exc) or type(exc).__name__
                log.debug("autofetch of PR #%s failed", number, exc_info=True)
            try:
                stamp = self._wall()
                with self._lock:
                    if error is None:
                        state.fetched_at, state.error, state.error_at = stamp, None, None
                        state.error_sha = None
                    else:
                        state.error, state.error_at, state.error_sha = error, stamp, None
            finally:
                with self._lock:
                    state.in_flight = False

        try:
            self._submit(job)
        except Exception:
            with self._lock:
                state.in_flight = False
            log.debug("PR fetch submission failed", exc_info=True)
