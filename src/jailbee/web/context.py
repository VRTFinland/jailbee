"""What one web app instance holds: its dependencies and the objects built from them."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from jailbee.config.models_remote import (
    RemoteWebConfig,
    RemoteWebFilesConfig,
    RemoteWebUploadsConfig,
)
from jailbee.state_service.view_workers import ViewWorkers
from jailbee.web.artifact_frames import ArtifactFrames
from jailbee.web.auth import Clock, PinHolder, RateLimiter, SessionStore, utcnow
from jailbee.web.auth_admin import TotpVerifier
from jailbee.web.downloads import DownloadTickets, Transfers
from jailbee.web.fido2_auth import Fido2Auth
from jailbee.web.grant_guard import GrantEditGuard
from jailbee.web.latest_sessions import EndedSession, LatestSessions
from jailbee.web.menu_push import MenuPublisher
from jailbee.web.model_changes import ModelChanges
from jailbee.web.notification_settings import NotificationSettingsStore
from jailbee.web.push_delivery import PushDelivery
from jailbee.web.push_keys import VapidKeys, default_key_path
from jailbee.web.push_subscriptions import PushSubscriptionStore
from jailbee.web.push_transport import PushSend, send_push
from jailbee.web.repo_sessions import (
    AgentHomes,
    RepoSessions,
    snapshot_homes,
    snapshot_repo_dirs,
)
from jailbee.web.session_info_store import DbSessionInfoStore
from jailbee.web.session_lock import SessionLock, lock_limiter
from jailbee.web.state import (
    DEFAULT_GRACE_SECONDS,
    DEFAULT_SNAPSHOT_WAIT_SECONDS,
    SnapshotSourceFactory,
    StateHub,
    state_client_source,
)
from jailbee.web.transcript_follow import TranscriptFollows
from jailbee.web.transcript_render import RenderCache, render_entries

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

    from jailbee.db.view_prefs import ViewState
    from jailbee.incus import Incus
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope
    from jailbee.state_service.protocol import Snapshot
    from jailbee.web.file_watch import WatchFactory
    from jailbee.web.protocol import ChatAvailability


log = logging.getLogger(__name__)


@dataclass(frozen=True)
class WebDeps:
    """Everything `create_app` needs from outside. Tests pass fakes.

    New slices add fields with defaults (a TOTP replay cache, a FIDO2
    server, the auth-disabled switch), so existing callers keep working.
    """

    snapshot_source: SnapshotSourceFactory
    engine: Engine
    pin: PinHolder
    push_key_path: Path | None = None
    push_send: PushSend = send_push
    clock: Clock = utcnow
    monotonic: Callable[[], float] = time.monotonic
    static_dir: Path | None = None
    grace_seconds: float = DEFAULT_GRACE_SECONDS
    repo_scope: RemoteRepoScope | None = None
    """Which repositories a browser may see (`remote.web.excluded_repos`).
    None means every repository; the real server always passes one."""
    agent_homes: AgentHomes | None = None
    """Repo prefix → ``(agent, config home)`` pairs whose transcripts the session
    list reads. None derives them from the live snapshot."""
    fido2: Fido2Auth | None = None
    """The FIDO2 ceremony runner; None builds one over ``engine``."""
    auth_enabled: bool = True
    """False serves every route without a session (`remote.web.auth.enabled: false`).
    Never derived from the request's source address."""
    listen: str | None = None
    """The configured listen address. With login off, a request's `Host` must
    be loopback or this address (`web.origin_guard`)."""
    allow_unauthenticated_remote: bool = False
    """`remote.web.auth.allow_unauthenticated_remote`: with login off, answer any `Host`."""
    snapshot_wait_seconds: float = DEFAULT_SNAPSHOT_WAIT_SECONDS
    """How long a REST route waits for the first snapshot when no WebSocket
    holds the state-service connection (a deep link or a reload)."""
    file_watch: WatchFactory | None = None
    """Starts a watch on a followed transcript; None uses inotify (polling
    where it is unavailable)."""
    front_page_refresh_seconds: float | None = 10.0
    """Periodic front-page refresh interval; None disables time-based refreshes."""
    lock_poll_seconds: float = 1.0
    """How often an open WebSocket looks at its session's screen lock (#206)."""
    chat_poll_seconds: float | None = 2.0
    """Chat availability polling interval; None disables repeated polls."""
    action_policy: RemoteWebConfig = field(default_factory=RemoteWebConfig)
    agent_chat: bool = True
    uploads: RemoteWebUploadsConfig = field(default_factory=RemoteWebUploadsConfig)
    files: RemoteWebFilesConfig = field(default_factory=RemoteWebFilesConfig)
    incus_factory: Callable[[], Incus] | None = None
    warm_session_cache: bool = False
    """Read every visible repository's session info in the background at
    start-up (`WebContext.start_warm_up`). The real server turns it on; tests
    that do not exercise it leave it off."""


@dataclass
class WebContext:
    """Per-app state, reachable from a route as ``request.app.state.web``."""

    deps: WebDeps
    card_listeners: dict[Any, Any] = field(default_factory=dict)
    card_settings_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    view_settings_revision: int = 0
    view_state: ViewState | None = None
    # Pending state-service admissions keyed by (repo, branch), on the event loop.
    pending_creations: dict[tuple[str, str], tuple[str, int]] = field(default_factory=dict)
    image_reads: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(2))
    preview_builds: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(2))
    preview_checks: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(2))
    preview_deliveries: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(2))
    artifact_frames: ArtifactFrames = field(default_factory=ArtifactFrames)
    transfers: Transfers = field(default_factory=Transfers)
    download_tickets: DownloadTickets = field(default_factory=DownloadTickets)
    model_changes: ModelChanges = field(default_factory=ModelChanges)
    chat_status: dict[tuple[str, str, str], tuple[ChatAvailability, float]] = field(
        default_factory=dict
    )
    """Last observed availability and when (``deps.monotonic``), shared across
    subscriptions and reconnects; bounded and aged by `ws_follow.cached_chat`."""
    view_workers: ViewWorkers = field(default_factory=ViewWorkers)
    sessions: SessionStore = field(init=False)
    session_lock: SessionLock = field(init=False)
    notification_settings: NotificationSettingsStore = field(init=False)
    push_keys: VapidKeys = field(init=False)
    push_subscriptions: PushSubscriptionStore = field(init=False)
    push_delivery: PushDelivery = field(init=False)
    limiter: RateLimiter = field(init=False)
    totp: TotpVerifier = field(init=False)
    fido2: Fido2Auth = field(init=False)
    hub: StateHub = field(init=False)
    menus: MenuPublisher = field(init=False)
    """The action menus, built once per menu context and pushed on change (#226)."""
    grant_edits: GrantEditGuard = field(init=False)
    """The web orchestration editor's grant changes in flight, shared by every tab."""
    repo_sessions: RepoSessions = field(init=False)
    latest_sessions: LatestSessions = field(init=False)
    """Each container's last ended session, resolved off the event loop for the cards."""
    render_cache: RenderCache = field(init=False)
    follows: TranscriptFollows = field(init=False)
    sessions_warmed: threading.Event = field(init=False)
    """Set once the start-up warm-up has finished (or was not asked for)."""
    _warm_stop: threading.Event = field(init=False)

    @property
    def scope(self) -> RemoteRepoScope:
        """The repo scope every REST and WebSocket output is filtered with."""
        from jailbee.remote_ssh.repo_scope import RemoteRepoScope

        return self.deps.repo_scope or RemoteRepoScope(frozenset())

    async def snapshot(self) -> Snapshot | None:
        """The latest snapshot, fetched on demand when no browser holds the hub."""
        return await self.hub.snapshot(self.deps.snapshot_wait_seconds)

    def ended_sessions(self, snapshot: Snapshot) -> Mapping[str, EndedSession]:
        """The visible containers' last ended sessions, as far as already looked up."""
        return self.latest_sessions.current(
            [g for g in snapshot.groups if self.scope.allows(g.prefix)]
        )

    async def homes_ready(self, prefix: str | None = None) -> None:
        """Make sure the session homes resolve: they come from the snapshot
        unless `WebDeps.agent_homes` overrides them.

        With a ``prefix`` whose homes a snapshot seen earlier already names
        (`StateHub.last_known`), nothing is waited for: a session deep link
        reads its transcript while the reopened source gathers.
        """
        if self.deps.agent_homes is None:
            if prefix is not None and self.repo_sessions.known(prefix):
                return
            await self.snapshot()

    async def start_warm_up(self) -> None:
        """Start reading every visible repository's session info in a thread.

        Waits only for the first snapshot (which names the repositories); the
        reading itself runs on a thread of its own, never the request pool, so
        no request waits for it. A no-op unless `WebDeps.warm_session_cache`.
        """
        if not self.deps.warm_session_cache:
            self.sessions_warmed.set()
            return
        try:
            snapshot = await self.snapshot()
        except Exception:
            # A failed warm-up only costs a slower first list.
            log.debug("session warm-up skipped", exc_info=True)
            snapshot = None
        if snapshot is None:
            self.sessions_warmed.set()
            return
        prefixes = [g.prefix for g in snapshot.groups if self.scope.allows(g.prefix)]
        # Resolve against this snapshot: the hub may close its source before
        # the warm-up is done, and the live resolver would then know nothing.
        homes = self.deps.agent_homes or snapshot_homes(lambda: snapshot)
        dirs = None if self.deps.agent_homes else snapshot_repo_dirs(lambda: snapshot)

        def run() -> None:
            try:
                self.repo_sessions.warm(prefixes, homes, dirs, self._warm_stop)
            finally:
                self.sessions_warmed.set()

        threading.Thread(target=run, name="jailbee-web-warm", daemon=True).start()

    def stop_warm_up(self) -> None:
        """Ask the warm-up to stop after the repository it is reading."""
        self._warm_stop.set()

    def __post_init__(self) -> None:
        self.sessions_warmed = threading.Event()
        self._warm_stop = threading.Event()
        self.sessions = SessionStore(self.deps.engine, self.deps.clock)
        self.session_lock = SessionLock(
            self.deps.engine, self.deps.clock, lock_limiter(self.deps.monotonic)
        )
        self.notification_settings = NotificationSettingsStore(self.deps.engine)
        self.push_keys = VapidKeys(self.deps.push_key_path or default_key_path())
        self.push_subscriptions = PushSubscriptionStore(self.deps.engine)
        self.push_delivery = PushDelivery(self, self.deps.push_send)
        self.limiter = RateLimiter(self.deps.monotonic)
        self.grant_edits = GrantEditGuard(self.deps.monotonic)
        self.totp = TotpVerifier(self.deps.engine, self.deps.clock)
        self.fido2 = self.deps.fido2 or Fido2Auth(
            self.deps.engine, clock=self.deps.clock, monotonic=self.deps.monotonic
        )
        factory = self.deps.snapshot_source
        if factory is state_client_source:
            from functools import partial

            factory = partial(
                state_client_source, excluded_prefixes=tuple(sorted(self.scope.excluded))
            )
        self.hub = StateHub(factory, grace_seconds=self.deps.grace_seconds)
        self.menus = MenuPublisher(self)
        # Injected homes (tests) list everything in them; homes from the
        # snapshot list only the sessions started in the repo's own containers.
        # Homes and repository paths rarely change: both resolve from the last
        # snapshot seen, so a session opens without waiting for a reopened
        # source, and a list from remembered homes keeps its own paths' filter.
        self.repo_sessions = RepoSessions(
            self.deps.agent_homes or snapshot_homes(self.hub.last_known),
            DbSessionInfoStore(self.deps.engine),
            None if self.deps.agent_homes else snapshot_repo_dirs(self.hub.last_known),
        )
        self.latest_sessions = LatestSessions(
            self.deps.engine,
            self.repo_sessions,
            self.deps.monotonic,
            self.hub.wake_subscribers,
        )
        self.render_cache = RenderCache()
        watch: WatchFactory
        if self.deps.file_watch is None:
            from jailbee.web.file_watch import watch_file

            watch = watch_file
        else:
            watch = self.deps.file_watch
        cache = self.render_cache
        self.follows = TranscriptFollows(
            watch, lambda entries, meta: render_entries(entries, cache, meta)
        )
