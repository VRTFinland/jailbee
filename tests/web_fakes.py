"""Fakes for the web dashboard suite: clock, PIN generator, snapshot source."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from jailbee.config.models_remote import RemoteCommandPolicy, RemoteWebConfig
from jailbee.context_levels import ContextLevelRule
from jailbee.dashboard.model import RepoGroup
from jailbee.lifecycle import ContainerInfo
from jailbee.state_service.drafts import DraftOutcome, DraftStore, DraftView
from jailbee.state_service.gatherer import repository_activity_order
from jailbee.state_service.history import ResourceHistory
from jailbee.state_service.protocol import (
    ActionViewReply,
    ContainerDetailsReply,
    DismissBatchReply,
    HostHistoryReply,
    HostSample,
    Snapshot,
)
from jailbee.state_service.recent_use import RecentUse

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from pytest_mock import MockerFixture

    from jailbee.state_service.protocol import UserNotification
    from jailbee.web.context import WebContext
    from jailbee.web.state import Subscriber

START = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)


@dataclass
class FakeClock:
    """Wall clock for session TTLs; also the monotonic clock for the rate limit."""

    now: datetime = START

    def __call__(self) -> datetime:
        return self.now

    def monotonic(self) -> float:
        return (self.now - START).total_seconds()

    def advance(self, delta: timedelta) -> None:
        self.now += delta


def pin_sequence() -> Callable[[], str]:
    """Deterministic, distinct PINs: 100000, 100001, ..."""
    numbers: Iterator[int] = iter(range(100000, 1000000))
    return lambda: f"{next(numbers):06d}"


@dataclass
class FakeDrafts:
    """The state service's draft store, shared by every source of a factory
    (it outlives a web server restart, as the service does). Each write is
    seen by every open source, as each `StateClient` sees every broadcast."""

    store: DraftStore = field(default_factory=DraftStore)
    outcomes: dict[tuple[Any, str], DraftOutcome] = field(default_factory=dict)
    updates: list[Any] = field(default_factory=list)
    sources: list[FakeSnapshotSource] = field(default_factory=list)
    # True models the service dying before it stores the writes it is sent.
    losing: bool = False
    # Prefixes the service refuses, as it does a repository outside a client's scope.
    refused_prefixes: set[str] = field(default_factory=set)

    def write(self, update: Any) -> None:
        if self.losing:
            return
        self.updates.append(update)
        draft = None
        stale = self.store.stale(update, datetime.now(UTC))
        if update.key.prefix not in self.refused_prefixes and not stale:
            draft, _ = self.store.update(update, datetime.now(UTC))
        self.outcomes[(update.key, update.origin)] = (
            DraftOutcome(update.client_revision, revision=draft.revision)
            if draft is not None
            else DraftOutcome(update.client_revision, refused=True, stale=stale)
        )
        for source in list(self.sources):
            if not source.closed:
                source.on_update()


@dataclass
class FakeSnapshotSource:
    """Stands in for `StateClient`: the test pushes snapshots by hand."""

    on_update: Callable[[], None]
    started: bool = False
    closed: bool = False
    _latest: Snapshot | None = None
    _status: str | None = None
    # A `StateClient` that lost its service keeps `_latest`; one that is back
    # still holds the old connection's snapshot until the next one arrives.
    down: bool = False
    awaiting: bool = False
    dashboard_id: str = "web-source"
    runs: list[Any] = field(default_factory=list)
    batches: list[Any] = field(default_factory=list)
    entries: dict[int, Any] = field(default_factory=dict)
    questions: dict[int, Any] = field(default_factory=dict)
    rejected: dict[int, str] = field(default_factory=dict)
    resolutions: list[Any] = field(default_factory=list)
    answers: list[Any] = field(default_factory=list)
    user_notifications: dict[str, Any] = field(default_factory=dict)
    history: ResourceHistory = field(default_factory=ResourceHistory)
    # Host history replies: seeded by a test, empty by default.
    load_history: list[HostSample] = field(default_factory=list)
    cpu_history: list[HostSample] = field(default_factory=list)
    memory_history: list[HostSample] = field(default_factory=list)
    capacity_history: list[HostSample] = field(default_factory=list)

    # None until a test simulates the state service's notification replay.
    notification_generation: int | None = None
    shared_drafts: FakeDrafts = field(default_factory=FakeDrafts)
    # False (the default) models a connection whose draft replay has not
    # arrived: no draft messages, so suites about other messages see none.
    drafts_synced: bool = False
    # True models a disconnected state service: draft writes raise.
    drafts_down: bool = False
    refused_drafts: int = 0
    # Numbers the state-service connection, as `StateClient` does on reconnect.
    draft_connection: int = 1

    def draft_view(self, origin: str) -> DraftView | None:
        if not self.drafts_synced:
            return None
        shared = self.shared_drafts
        outcomes = {key: out for (key, writer), out in shared.outcomes.items() if writer == origin}
        return DraftView(dict(shared.store.entries), outcomes, self.draft_connection)

    visits: list[tuple[str, str | None]] = field(default_factory=list)
    # The state service's own recent-use store: a visit reorders the snapshot.
    recent_use: RecentUse = field(default_factory=RecentUse)

    def visit(self, prefix: str, container: str | None = None) -> None:
        self.visits.append((prefix, container))
        if self._latest is None:
            return
        self.recent_use.visit(prefix, container, datetime.now(UTC))
        # The retained snapshot in a new order: not a gather.
        self._deliver(
            replace(
                self._latest,
                recent_repositories=self.recent_use.repositories(),
                recent_containers=self.recent_use.containers(),
            )
        )

    def update_draft(self, update: Any) -> int:
        if self.drafts_down:
            from jailbee.state_service import StateServiceUnavailable

            self.refused_drafts += 1

            raise StateServiceUnavailable("state service disconnected")
        self.shared_drafts.write(update)
        return self.draft_connection

    def notification_connection(self) -> int | None:
        return self.notification_generation

    def notifications(self) -> dict[str, Any]:
        return dict(self.user_notifications)

    dismissed_job_targets: list[str] = field(default_factory=list)

    def dismiss_batch(
        self,
        entry_ids: list[int],
        notice_keys: list[str],
        job_targets: list[str] | None = None,
        timeout: float = 5.0,
        *,
        job_identities: dict[str, str] | None = None,
    ) -> DismissBatchReply:
        self.dismissed_job_targets.extend(job_targets or [])
        errors = {}
        for entry_id in entry_ids:
            entry = self.entries.get(entry_id)
            if entry is None or not entry.finished:
                errors[entry_id] = "Entry unavailable or running"
            else:
                self.entries.pop(entry_id)
        for key in notice_keys:
            self.resolve_notification(key)
        self.on_update()
        return DismissBatchReply("fake", errors, {})

    def resolve_notification(self, key: str, *, created_at: datetime | None = None) -> bool:
        entry = self.user_notifications.get(key)
        if (
            entry is not None
            and not entry.resolved
            and (created_at is None or entry.created_at == created_at)
        ):
            self.user_notifications[key] = replace(self.user_notifications[key], resolved=True)
            self.on_update()
            return True
        return False

    dismissed_notices: list[str] = field(default_factory=list)

    def dismiss_notification(self, key: str) -> bool:
        """The service's dismiss model, as far as the web needs it: finished
        work is acknowledged (resolved; one without a notice of its own gets an
        acknowledged one), every other notice archived."""
        from jailbee.state_service.action_notifications import action_entry_id, action_notification

        entry = self.user_notifications.get(key)
        entry_id = action_entry_id(key)
        action = self.entries.get(entry_id) if entry_id is not None else None
        finished = action is not None and action.finished
        if entry is None and not finished:
            return False
        self.dismissed_notices.append(key)
        if entry is None:
            assert action is not None
            self.user_notifications[key] = replace(action_notification(action), resolved=True)
        elif entry.resolved or entry.archived:
            return False
        elif finished:
            self.user_notifications[key] = replace(entry, resolved=True)
        else:
            self.user_notifications[key] = replace(entry, archived=True)
        self.on_update()
        return True

    view_rows: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    view_error: str | None = None
    view_queries: list[Any] = field(default_factory=list)

    def action_view(
        self,
        view: Any,
        name: str | None = None,
        excluded_prefixes: list[str] | None = None,
        timeout: float = 5.0,
        argv: list[str] | None = None,
        environment: dict[str, str] | None = None,
    ) -> ActionViewReply:
        self.view_queries.append((view, name, excluded_prefixes, argv))
        return ActionViewReply("fake", self.view_rows.get(view, []), self.view_error)

    def run_action(self, request: Any) -> None:
        self._require_service()
        self.runs.append(request)

    def run_action_batch(self, request: Any) -> None:
        self._require_service()
        self.batches.append(request)
        for item in request.requests:
            self.run_action(item)

    action_generation: int | None = 1

    def action_connection(self) -> int | None:
        return self.action_generation

    def action_entries(self) -> dict[int, Any]:
        return dict(self.entries)

    def action_questions(self) -> dict[int, Any]:
        return dict(self.questions)

    def action_rejection(self, entry_id: int) -> str | None:
        return self.rejected.get(entry_id)

    def drain_question_resolutions(self) -> list[Any]:
        values, self.resolutions = self.resolutions, []
        return values

    def answer_action_question(self, entry_id: int, question_id: int, value: Any) -> None:
        self.answers.append((entry_id, question_id, value))

    def dismiss_action(self, entry_id: int) -> None:
        self.entries.pop(entry_id, None)
        self.on_update()

    cancelled: list[int] = field(default_factory=list)

    def cancel_action(self, entry_id: int, *, cancelled: bool = False) -> None:
        self.cancelled.append(entry_id)

    def __post_init__(self) -> None:
        if self._latest and not self._latest.resource_history:
            self.history.record(self._latest)
            self._latest = self._with_history(self._latest)

    def _with_history(self, snapshot: Snapshot) -> Snapshot:
        return replace(
            snapshot,
            resource_history={
                info.name: self.history.card_samples(info.name, info.uuid)
                for group in snapshot.groups
                for info in group.containers
            },
        )

    def container_details(self, name: str, timeout: float = 5.0) -> ContainerDetailsReply:
        info = (
            next((c for g in self._latest.groups for c in g.containers if c.name == name), None)
            if self._latest
            else None
        )
        # As the state service answers: the host's facts, but no repository group.
        return ContainerDetailsReply(
            "fake",
            info,
            self.history.samples(name, info.uuid) if info else [],
            replace(self._latest, groups=[]) if info and self._latest else None,
        )

    def host_history(
        self,
        metric: str,
        window_seconds: float | None = None,
        timeout: float = 5.0,
        *,
        pool: str | None = None,
    ) -> HostHistoryReply:
        now = datetime.now(UTC)
        if metric == "memory":
            return HostHistoryReply(
                "fake",
                metric,
                now,
                list(self.memory_history),
                capacity_bytes=list(self.capacity_history),
            )
        if metric != "load1":
            return HostHistoryReply(
                "fake", metric, now, error=f"unknown host history metric: {metric!r}"
            )
        return HostHistoryReply(
            "fake", metric, now, list(self.load_history), list(self.cpu_history)
        )

    def start(self) -> None:
        self.started = True

    def latest(self) -> Snapshot | None:
        return self._latest

    def status(self) -> str | None:
        return self._status

    def stale_reason(self) -> str | None:
        from jailbee.state_service.client import AWAITING_STATE

        if self._status is None and (self.awaiting or self._latest is None):
            return AWAITING_STATE
        return self._status

    def _require_service(self) -> None:
        from jailbee.state_service import StateServiceUnavailable

        if self.down:
            raise StateServiceUnavailable("state service disconnected")

    def disconnect(self) -> None:
        """The service went away; the last snapshot stays."""
        from jailbee.state_service.client import DISCONNECTED

        self.down, self._status = True, DISCONNECTED
        self._wake()

    def reconnect(self) -> None:
        """The service answers again, but has not sent its state yet."""
        from jailbee.state_service.client import AWAITING_STATE

        self.down, self.awaiting, self._status = False, True, AWAITING_STATE
        self._wake()

    def fail_gather(self, message: str = "incus is down") -> None:
        """Connected, and the newest gather failed."""
        self._status = f"refresh failed: {message}"
        self._wake()

    def close(self) -> None:
        self.closed = True

    def push(self, snapshot: Snapshot) -> None:
        """A gather's snapshot: current state, also after a `reconnect`."""
        assert not self.down, "a disconnected service sends nothing"
        self.awaiting, self._status = False, None
        self._deliver(snapshot)

    def _deliver(self, snapshot: Snapshot) -> None:
        self.history.record(snapshot)
        self._latest = self._with_history(snapshot)
        self._wake()

    def _wake(self) -> None:
        """Report from another thread, as `StateClient`'s reader thread does."""
        worker = threading.Thread(target=self.on_update)
        worker.start()
        worker.join()


@dataclass
class FakeSourceFactory:
    made: list[FakeSnapshotSource] = field(default_factory=list)
    initial: Snapshot | None = None
    # Given to every source made: set it to model a service whose
    # authoritative notification replay has already arrived.
    notification_generation: int | None = None
    drafts: FakeDrafts = field(default_factory=FakeDrafts)
    # Given to every source made: True models a service whose draft replay arrived.
    drafts_synced: bool = False

    def __call__(self, on_update: Callable[[], None]) -> FakeSnapshotSource:
        source = FakeSnapshotSource(
            on_update,
            _latest=self.initial,
            notification_generation=self.notification_generation,
            shared_drafts=self.drafts,
            drafts_synced=self.drafts_synced,
        )
        self.drafts.sources.append(source)
        self.made.append(source)
        return source

    @property
    def only(self) -> FakeSnapshotSource:
        assert len(self.made) == 1, f"expected one source, got {len(self.made)}"
        return self.made[0]

    def push(self, snapshot: Snapshot) -> None:
        """Make ``snapshot`` current: every open source delivers it, and a
        source made later (a reconnect, a restarted server) starts with it."""
        self.initial = snapshot
        for source in list(self.made):  # the server thread may add one meanwhile
            if not source.closed:
                source.push(snapshot)
                self.initial = source.latest()


def container(name: str, repo: str = "alpha", **fields: Any) -> ContainerInfo:
    """A container as a gather reads it: every fact known, whatever is not given empty."""
    info = ContainerInfo(
        name=name,
        state="Running",
        network="strict",
        ip=None,
        memory_limit=None,
        repo=repo,
        egress_known=True,
        mounts_known=True,
        configured_mounts_known=True,
        permanent_mounts=(),
        outbox_pr=0,
        outbox_issue=0,
    )
    # A gather reads the store once for both; tests often give only the Git copy.
    git_status = fields.get("git_status")
    info.inbox_unread = git_status.unread_inbox if git_status is not None else 0
    for key, value in fields.items():
        setattr(info, key, value)
    return info


def repo_group(prefix: str, *containers: ContainerInfo) -> RepoGroup:
    """A repository whose running agents were all read; a test of the opposite says so."""
    group = RepoGroup(prefix, f"/repos/{prefix}", Path(f"/repos/{prefix}/.jailbee/config.yaml"), [])
    group.containers.extend(containers)
    group.agent_state_complete = True
    return group


def snapshot_of(
    *groups: RepoGroup,
    seq: int = 1,
    seconds: float = 0,
    context_levels: tuple[ContextLevelRule, ...] = (),
) -> Snapshot:
    """A snapshot as the state service sends it, with every context judged."""
    from datetime import timedelta

    from jailbee.dashboard.context_usage import annotate_context

    annotate_context(groups, context_levels)

    return Snapshot(
        seq=seq,
        gathered_at=START + timedelta(seconds=seconds),
        git_enabled=False,
        groups=list(groups),
        repository_activity_order=repository_activity_order(list(groups)),
        context_levels=context_levels,
    )


def snapshot(*names: str, seq: int = 1) -> Snapshot:
    group = RepoGroup("alpha", "/repos/alpha", Path("/repos/alpha/.jailbee/config.yaml"), [])
    group.containers.extend(container(n) for n in names)
    return Snapshot(seq=seq, gathered_at=START, git_enabled=False, groups=[group])


class PushFeed:
    """Publish a fake state update and wait for the real push loop to finish it.

    Install before startup. Only the push task's subscriber can acknowledge
    a batch; a WebSocket processing the same update is not sufficient.
    """

    def __init__(self, ctx: WebContext, factory: FakeSourceFactory, mocker: MockerFixture) -> None:
        self._factory = factory
        self._revision = 0
        self._processed = -1
        self._stopped = False
        attach_source = ctx.hub.attach
        run = ctx.push_delivery.run
        push_task: asyncio.Task[Any] | None = None

        async def tracked_run() -> None:
            nonlocal push_task
            push_task = asyncio.current_task()
            try:
                await run()
            finally:
                self._stopped = True

        def attach() -> Subscriber:
            subscriber = attach_source()
            if asyncio.current_task() is push_task:
                self._track(subscriber, mocker)
            return subscriber

        mocker.patch.object(ctx.push_delivery, "run", tracked_run)
        mocker.patch.object(ctx.hub, "attach", attach)

    def _track(self, subscriber: Subscriber, mocker: MockerFixture) -> None:
        wait = subscriber.wait
        received = -1

        async def tracked_wait() -> None:
            nonlocal received
            # The next wait starts only after the previous batch's sends and
            # filtering finish, including batches with nothing to deliver.
            self._processed = received
            await wait()
            received = self._revision

        mocker.patch.object(subscriber, "wait", tracked_wait)

    def publish(
        self,
        client: TestClient,
        *notices: UserNotification,
        generation: int | None = None,
    ) -> None:
        self._wait_for_revision(0)

        def update() -> int:
            # Update the feed and stamp it on the loop: a prior in-flight
            # batch cannot acknowledge the new contents just by finishing.
            source = self._factory.only
            source.user_notifications.update((notice.key, notice) for notice in notices)
            if generation is not None:
                source.notification_generation = generation
            self._revision += 1
            source.on_update()
            return self._revision

        assert client.portal is not None, "use PushFeed inside the TestClient context"
        revision = client.portal.call(update)
        self._wait_for_revision(revision)

    def _wait_for_revision(self, revision: int) -> None:
        wait_until(lambda: self._processed >= revision or self._stopped)
        assert self._processed >= revision, (
            f"push loop exited before processing feed revision {revision}"
        )


def wait_until(predicate: Callable[[], bool], timeout: float | None = None) -> None:
    from tests.load_env import scaled

    deadline = time.monotonic() + (scaled(5.0) if timeout is None else timeout)
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        time.sleep(0.01)


@dataclass
class FakeWatch:
    """One file watch; the test fires it as inotify would."""

    path: Path
    on_change: Callable[[], None]
    closed: bool = False

    def close(self) -> None:
        self.closed = True

    def fire(self) -> None:
        """Report a change from another thread, as the real watcher's thread does."""
        if not self.closed:
            worker = threading.Thread(target=self.on_change)
            worker.start()
            worker.join()


@dataclass
class FakeWatchFactory:
    made: list[FakeWatch] = field(default_factory=list)

    def __call__(self, path: Path, on_change: Callable[[], None]) -> FakeWatch:
        watch = FakeWatch(path, on_change)
        self.made.append(watch)
        return watch

    @property
    def open(self) -> list[FakeWatch]:
        return [w for w in self.made if not w.closed]


def commands_disabled_web_config() -> RemoteWebConfig:
    """A `remote.web` policy with commands off.

    The web defaults now run commands (as SSH does), which makes the socket
    send action-catalog messages. Tests about pages, follows and auth use this
    so those messages do not interleave with what they assert on.
    """
    return RemoteWebConfig(commands=RemoteCommandPolicy(mode="disabled"))


def flat_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Menu leaves of a wire menu, with each group's leaves in place of the group."""
    return [
        leaf
        for item in items
        for leaf in (flat_items(item["items"]) if "items" in item else [item])
    ]


def enabled_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The leaves of a wire menu that can run: the policy-refused ones are sent disabled."""
    return [leaf for leaf in flat_items(items) if not leaf.get("disabled")]
