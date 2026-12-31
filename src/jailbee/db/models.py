"""SQLModel tables for jailbee's host-side runtime state.

Tables are keyed by `container_prefix` (the natural identifier of a
jailbee repo), not by ACL name or repo path. `acl_name` is always
derivable as `f"{container_prefix}-allowlist"`.

SQLite drops tzinfo on round-trip, so we apply a TypeDecorator that
re-attaches UTC on load. All jailbee timestamps are UTC; this keeps the
in-Python type ``datetime`` consistent on both sides of the wire.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import PrivateAttr
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Dialect,
    Index,
    Integer,
    String,
    TypeDecorator,
    event,
    text,
)
from sqlalchemy.engine import Connection
from sqlmodel import Field, SQLModel


class _UTCDateTime(TypeDecorator[datetime]):
    """DateTime column that always returns timezone-aware UTC datetimes."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(
        self,
        value: datetime | None,
        dialect: Dialect,
    ) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def process_result_value(
        self,
        value: Any,
        dialect: Dialect,
    ) -> datetime | None:
        if value is None:
            return None
        dt: datetime = value
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)


class SchemaMeta(SQLModel, table=True):
    """Single-row table tracking schema version for in-place migration."""

    __tablename__ = "schema_meta"

    id: int = Field(default=1, primary_key=True)
    version: int


class ActionEntryRow(SQLModel, table=True):
    """Durable action snapshot; prompt-channel questions are never stored."""

    __tablename__ = "action_entry"

    entry_id: int = Field(primary_key=True)
    payload: str
    state: str


class DismissedJobRow(SQLModel, table=True):
    """View-only dismissal of one lifecycle job incarnation."""

    __tablename__ = "dismissed_job"

    fingerprint: str = Field(primary_key=True)


class UserNotificationRow(SQLModel, table=True):
    """Durable user notification, separate from the background action queue."""

    __tablename__ = "user_notification"

    key: str = Field(primary_key=True)
    payload: str


class MessageDraftRow(SQLModel, table=True):
    """Durable shared web draft (`jailbee.state_service.drafts`), keyed by its
    JSON-encoded `DraftKey`."""

    __tablename__ = "message_draft"

    key: str = Field(primary_key=True)
    payload: str


class HostHistoryRow(SQLModel, table=True):
    """One host metric sample (`jailbee.db.host_history`). ``ts`` is the
    sample time in Unix seconds."""

    __tablename__ = "host_history"
    __table_args__ = (Index("ix_host_history_metric_ts", "metric", "ts"),)

    id: int | None = Field(default=None, primary_key=True)
    metric: str
    ts: float
    value: float


class RecentUseRow(SQLModel, table=True):
    """The user's last use of a repository (``container`` "") or of one of
    its containers (`jailbee.state_service.recent_use`). ``used_at`` is an
    ISO-8601 timestamp with its offset."""

    __tablename__ = "recent_use"

    prefix: str = Field(primary_key=True)
    container: str = Field(primary_key=True)
    used_at: str


class WebNotificationSettingsRow(SQLModel, table=True):
    """Per-login notification preferences, keyed by `WebSession.id` (never the token).

    An absent row means the defaults. `NOTIFICATION_CLEANUP_TRIGGERS` deletes
    the row with its login, whatever deletes the login (logout, CLI revoke,
    expiry), so a reused SQLite id never inherits another device's settings.
    """

    __tablename__ = "web_notification_settings"

    session_id: int = Field(primary_key=True)
    settings_json: str


class WebPushSubscriptionRow(SQLModel, table=True):
    """One login's Web Push subscription; removed with its login by trigger."""

    __tablename__ = "web_push_subscriptions"

    session_id: int = Field(primary_key=True)
    subscription_json: str


class WebPushReceipt(SQLModel, table=True):
    """A tag pushed to one device, so a resolution closes exactly those.

    Removed with its login and with its subscription by trigger.
    """

    __tablename__ = "web_push_receipts"

    session_id: int = Field(primary_key=True)
    endpoint: str = Field(primary_key=True)
    tag: str = Field(primary_key=True)


class WebPushMute(SQLModel, table=True):
    """An unresolved notice episode whose system notifications were swiped away."""

    __tablename__ = "web_push_mutes"

    tag: str = Field(primary_key=True)
    episode: str


NOTIFICATION_CLEANUP_TRIGGERS = (
    "CREATE TRIGGER IF NOT EXISTS web_notification_settings_revoke "
    "AFTER DELETE ON web_session BEGIN "
    "DELETE FROM web_notification_settings WHERE session_id = OLD.id; END",
    "CREATE TRIGGER IF NOT EXISTS web_push_session_delete "
    "AFTER DELETE ON web_session BEGIN "
    "DELETE FROM web_push_subscriptions WHERE session_id = OLD.id; END",
    "CREATE TRIGGER IF NOT EXISTS web_push_receipts_session_delete "
    "AFTER DELETE ON web_session BEGIN "
    "DELETE FROM web_push_receipts WHERE session_id = OLD.id; END",
    "CREATE TRIGGER IF NOT EXISTS web_push_receipts_subscription_delete "
    "AFTER DELETE ON web_push_subscriptions BEGIN "
    "DELETE FROM web_push_receipts WHERE session_id = OLD.session_id; END",
)
"""Login-owned rows go with their login on every deletion path. Idempotent."""


def create_cleanup_triggers(conn: Connection) -> None:
    for statement in NOTIFICATION_CLEANUP_TRIGGERS:
        conn.exec_driver_sql(statement)


@event.listens_for(SQLModel.metadata, "after_create")
def _after_create(_metadata: object, connection: Connection, **_kw: object) -> None:
    """`create_all` runs on every schema check, so a fresh database gets the
    triggers with its tables (the v36 migration covers an existing one)."""
    if {"web_session", "web_push_subscriptions"} <= set(
        connection.dialect.get_table_names(connection)
    ):
        create_cleanup_triggers(connection)


class NotificationSourceCursor(SQLModel, table=True):
    """Last observed broker sequence, retained beyond notification history pruning."""

    __tablename__ = "notification_source_cursor"

    key: str = Field(primary_key=True)
    value: int


class PoolIP(SQLModel, table=True):
    """One IP for one hostname in one repo's ACL pool."""

    __tablename__ = "pool_ip"

    container_prefix: str = Field(primary_key=True, index=True)
    hostname: str = Field(primary_key=True)
    ip: str = Field(primary_key=True)
    first_seen: datetime = Field(sa_column=Column(_UTCDateTime, nullable=False))
    last_seen: datetime = Field(sa_column=Column(_UTCDateTime, nullable=False))


class EgressOverride(SQLModel, table=True):
    """One host-local addition to a repo's egress allowlist.

    Host-local by design: these never reach a teammate, because they are not
    in `config.yaml`. Container-scope overrides do NOT live here — they are
    kept in the container's `user.jailbee.egress_extra` label so they die
    with the container (see `jailbee.egress_scope`).
    """

    __tablename__ = "egress_override"

    container_prefix: str = Field(primary_key=True, index=True)
    entry: str = Field(primary_key=True)
    added_at: datetime = Field(sa_column=Column(_UTCDateTime, nullable=False))


class RefreshState(SQLModel, table=True):
    """Per-repo bookkeeping: when did we last refresh and how did it go."""

    __tablename__ = "refresh_state"

    container_prefix: str = Field(primary_key=True)
    last_refresh_at: datetime = Field(sa_column=Column(_UTCDateTime, nullable=False))
    last_refresh_status: str  # "ok" | "dns_error" | "partial" | "acl_error"
    last_error_msg: str | None = None


class RegisteredRepo(SQLModel, table=True):
    """Repos the refresh timer iterates.

    Self-pruned when the config file is gone — unless `synthetic_config`,
    which marks a registration whose config was never a file at all (a
    directory relying on `global.yaml`'s `scratch:` block). Pruning those on
    "no config found" would let a scratch container's strict-mode ACL pool go
    stale, and strict is the default network mode.
    """

    __tablename__ = "registered_repo"

    container_prefix: str = Field(primary_key=True)
    repo_root: str
    registered_at: datetime = Field(sa_column=Column(_UTCDateTime, nullable=False))
    last_refresh_at: datetime | None = Field(
        default=None,
        sa_column=Column(_UTCDateTime, nullable=True),
    )
    synthetic_config: bool = Field(default=False)


JOB_CREATE = "create"
JOB_DESTROY = "destroy"
# `jailbee start` and `jailbee restart` share one kind: both boot a container
# and then run the same autostart, which is the part worth detaching.
JOB_BOOT = "boot"
# A detached autostart supervisor: the container is already up and its
# blocking stages are done, so unlike a create or a boot this job never
# gates attaching — it only reports how far the deferred stages got.
JOB_AUTOSTART = "autostart"
# A `jailbee stop` in progress. No worker of its own: the stopping command is
# the row's process, and it deletes the row when the stop ends either way.
JOB_STOP = "stop"
JOB_REFRESH = "refresh"


class BackgroundJob(SQLModel, table=True):
    """A detached `jailbee new`, `jailbee destroy` or boot job in flight (or failed).

    Inserted by the foreground when it spawns the worker, updated by the
    worker as it progresses, and deleted on success. A row that outlives
    its worker (failed, or worker killed) is what `jailbee ls` surfaces and
    `jailbee job clear` acknowledges.
    """

    # The table and the `op_kind` column keep their original names: renaming
    # a persisted SQLModel field renames its column, which would need a
    # schema migration for something no user ever sees.
    __tablename__ = "background_op"

    # Read-time observation, never a database column or a persisted worker claim.
    _observed_live: bool | None = PrivateAttr(default=None)

    @property
    def observed_live(self) -> bool | None:
        # Rows loaded by SQLAlchemy skip pydantic's __init__, so
        # __pydantic_private__ is None and the PrivateAttr default never applies.
        private = getattr(self, "__pydantic_private__", None)
        return None if private is None else private.get("_observed_live")

    def observe_live(self, live: bool) -> None:
        if getattr(self, "__pydantic_private__", None) is None:
            object.__setattr__(self, "__pydantic_private__", {})
        self._observed_live = live

    container_name: str = Field(primary_key=True)
    container_prefix: str = Field(index=True)
    branch: str | None = None
    phase: str
    pid: int
    # The worker's start in clock ticks since boot (/proc/<pid>/stat field 22),
    # read when the row is written: a later process handed the same pid has a
    # different value. None where /proc was unreadable, and on older rows.
    pid_start: int | None = None
    log_path: str
    error_msg: str | None = None
    op_kind: str = Field(default=JOB_CREATE)
    spawned_by: str | None = None
    started_at: datetime = Field(sa_column=Column(_UTCDateTime, nullable=False))
    updated_at: datetime = Field(sa_column=Column(_UTCDateTime, nullable=False))


class ViewPrefs(SQLModel, table=True):
    """One dashboard front-end's persisted view state.

    Keyed by front-end (``"tui"`` / ``"web"``) because the two are
    deliberately independent: a user may want a narrow TUI and a wide web
    table, and neither follows the other. Machine-written UI state, so it
    lives here rather than in config.yaml — the ``dashboard:`` config block
    this replaces is deprecated (seeded once, then inert).

    ``columns`` is a JSON list of enabled column names; ``None`` means the
    built-in default set. The list order is the column order the user chose;
    ``name`` is always first (``dashboard.columns.normalize_columns``).

    ``sort_field`` / ``sort_desc`` are the dashboard's row sort
    (``dashboard.sorting.SortSpec``); ``NULL`` means the default order.

    ``folded_repos`` is a JSON list of folded repo prefixes. Prefixes that
    are not currently registered are kept, so a repo whose containers are
    momentarily gone does not silently unfold.

    ``columns_version`` is the newest dashboard column-set migration
    (``jailbee.dashboard.columns.COLUMNS_VERSION``) the stored ``columns`` have been through.
    An older release's dashboard that is still running can write its old
    column set back while ``columns_version`` stays at 1, so the one-time
    migration will not re-run (accepted; restart the dashboard after
    upgrading).

    Two concurrent dashboards of the *same* front-end (two `jailbee
    dashboard` processes) share this one row
    with no merge: each write is a full overwrite, so whichever process
    saves last wins and the other's unsaved change is silently lost. This
    is not guarded against — an unusual setup, and the two front-ends
    already tolerate losing a concurrent write (see `db/view_prefs.py`).
    """

    __tablename__ = "view_prefs"

    frontend: str = Field(primary_key=True)
    # Retired with card customization (#287): unread, kept for a downgrade.
    card_fields: str | None = None
    popup_fields: str | None = None
    seen_card_fields: str | None = None
    # Retired like card_fields.
    card_sync: str | None = None
    display_modes: str | None = None
    columns: str | None = None
    folded_repos: str | None = None
    show_empty_repos: bool = Field(
        default=True, sa_column=Column(Boolean, nullable=False, server_default="1")
    )
    hidden_repos: str | None = None
    show_details: bool = Field(
        default=True, sa_column=Column(Boolean, nullable=False, server_default="1")
    )
    details_rows: int | None = None
    details_side: str = Field(
        default="bottom", sa_column=Column(String, nullable=False, server_default="bottom")
    )
    details_cols: int | None = None
    columns_version: int = Field(
        default=0, sa_column=Column(Integer, nullable=False, server_default="0")
    )
    sort_field: str | None = None
    sort_desc: bool = Field(
        default=False, sa_column=Column(Boolean, nullable=False, server_default="0")
    )
    show_system: bool = Field(
        default=True, sa_column=Column(Boolean, nullable=False, server_default="1")
    )


class RepoUpgradeState(SQLModel, table=True):
    """Per-repo record of the version at which `base build` / `apply` last ran.

    Per repo, not global: both are repo-scoped operations (`golden.alias` is
    derived from `container_prefix`, `apply` runs from a repo root), so
    running `base build` in one repo must not silence another that has its
    own golden image.

    The `*_observed` flags separate a run jailbee actually saw from the
    assumption written when a repo is first seen. See `jailbee.upgrade` —
    the flag decides whether that version's own upgrade notes are considered
    satisfied: an observed run sets an exclusive lower bound (that version's
    notes are already satisfied), while an assumed one is inclusive (that
    version's notes are not yet covered).
    """

    __tablename__ = "repo_upgrade_state"

    container_prefix: str = Field(primary_key=True)
    base_build_version: str
    base_build_observed: bool
    apply_version: str
    apply_observed: bool
    updated_at: datetime = Field(sa_column=Column(_UTCDateTime, nullable=False))


class HostSetupState(SQLModel, table=True):
    """Host-level record of `jailbee setup` — one row, `id=1`.

    Unlike `RepoUpgradeState` this is not per repo: shell completions, the
    refresh timer and the host's agent skills belong to the user's machine, not to
    any one checkout. Both timestamps are nullable and both are one-way:
    `setup_at` is set the first time `jailbee setup` runs anything, and
    `hint_shown_at` the one time the first-run hint is printed. Either one
    silences the hint for good — see `setup_command.consume_hint`.
    """

    __tablename__ = "host_setup_state"

    id: int = Field(default=1, primary_key=True)
    setup_at: datetime | None = Field(
        default=None,
        sa_column=Column(_UTCDateTime, nullable=True),
    )
    setup_version: str | None = None
    hint_shown_at: datetime | None = Field(
        default=None,
        sa_column=Column(_UTCDateTime, nullable=True),
    )


class HostNetworkDefault(SQLModel, table=True):
    """Host-wide default network generation for future instances."""

    __tablename__ = "host_network_default"

    id: int = Field(default=1, primary_key=True)
    generation: str = "legacy"


class DismissedNotice(SQLModel, table=True):
    """One advisory the user has marked read, and the state it was read at.

    Two families share this table, told apart by `key`:

    - **Upgrade advice.** `scope` is the repo's `container_prefix`, `key` is
      an `upgrade.Action` in its CLI spelling (`base-build`, `apply`), and
      `fingerprint` is the highest ``UPGRADE_NOTES`` version the dismissal
      acknowledged. A later release that adds a reason *above* that version
      re-arms the advice — which is the whole re-arm rule, and why the
      fingerprint is the highest firing note's version rather than the version
      of jailbee that happened to be running.
    - **Deprecation notices.** `scope` is the config file the notice names,
      `key` is the notice id (e.g. `legacy-per-repo-map`), and
      `fingerprint` is ``""``. Such a notice never grows a new reason on its
      own, so its identity *is* ``(scope, key)`` and the dismissal holds until
      the config changes.

    `version` is the jailbee version at the moment of dismissal. It is
    **display only** — what `jailbee doctor` reports as "dismissed at 1.3.2" —
    and is never compared, so that the re-arm rule stays "a new reason
    appeared" and not "the tool was upgraded".

    Deliberately *not* folded into `RepoUpgradeState`: that row records when an
    action actually ran and is written once, never rewritten. A dismissal is a
    different claim, and conflating the two is what would make doctor's
    "dismissed at 1.3.2 — still owed" a lie.
    """

    __tablename__ = "dismissed_notice"

    scope: str = Field(primary_key=True)
    key: str = Field(primary_key=True)
    fingerprint: str
    version: str
    dismissed_at: datetime = Field(sa_column=Column(_UTCDateTime, nullable=False))


class UpdateCheckState(SQLModel, table=True):
    """Host-level cache of the PyPI update check — one row, `id=1`.

    Not per repo: which jailbee is installed is a property of the machine,
    like `HostSetupState`. Two pairs of columns, written by two different
    processes: `checked_at` / `latest_version` by the detached probe
    (`update_check.run_probe`), `hint_shown_at` / `hint_shown_version`, which
    once rate-limited the hint and are no longer read or written (the hint now
    stands until dismissed; the columns stay so no migration is needed). A
    failed fetch stamps `checked_at` while leaving the last known version in
    place — see `update_check.record_check`.

    Every column is nullable: a row exists as soon as either half has
    something to say, and the other half stays empty until it does.
    """

    __tablename__ = "update_check_state"

    id: int = Field(default=1, primary_key=True)
    checked_at: datetime | None = Field(
        default=None,
        sa_column=Column(_UTCDateTime, nullable=True),
    )
    latest_version: str | None = None
    hint_shown_at: datetime | None = Field(
        default=None,
        sa_column=Column(_UTCDateTime, nullable=True),
    )
    hint_shown_version: str | None = None


class GoldenSeedState(SQLModel, table=True):
    """Latest Docker seed result for one golden alias."""

    __tablename__ = "golden_seed_state"

    alias: str = Field(primary_key=True)
    container_prefix: str = Field(index=True)
    seeded_at: datetime = Field(sa_column=Column(_UTCDateTime, nullable=False))
    source: str
    outcome: str
    image_count: int = Field(sa_column=Column(Integer, nullable=False))
    size_bytes: int = Field(sa_column=Column(Integer, nullable=False))
    detail: str = Field(default="", nullable=False)


class WebSession(SQLModel, table=True):
    """One logged-in web dashboard device (#109).

    The bearer token itself is never stored, only its SHA-256 hex digest, so
    a copy of the database logs nobody in. `last_used_at` slides on every
    authenticated request; a session unused for the TTL (30 days,
    `jailbee.web.auth.SESSION_TTL`) is expired and deleted on its next use.
    `id` is what CLI management (list, revoke) addresses a session by.

    The ``lock_*`` columns are the session's screen lock (#206), owned by
    `jailbee.web.session_lock.SessionLock`; all NULL means no lock. On the
    session row, so revoking or expiring the session removes its lock.
    """

    __tablename__ = "web_session"

    id: int | None = Field(default=None, primary_key=True)
    token_hash: str = Field(index=True, unique=True)
    device_name: str
    created_at: datetime = Field(sa_column=Column(_UTCDateTime, nullable=False))
    last_used_at: datetime = Field(sa_column=Column(_UTCDateTime, nullable=False))
    lock_pin_hash: str | None = Field(default=None, nullable=True)
    """Self-describing salted scrypt hash of the lock PIN; never the PIN."""
    lock_idle_seconds: int | None = Field(default=None, nullable=True)
    lock_last_activity_at: datetime | None = Field(
        default=None, sa_column=Column(_UTCDateTime, nullable=True)
    )
    """Last reported human activity; the idle time counts from it."""
    lock_forced_at: datetime | None = Field(
        default=None, sa_column=Column(_UTCDateTime, nullable=True)
    )
    """Set by Lock now; the session stays locked until a right PIN clears it."""
    lock_failures: int | None = Field(default=None, nullable=True)
    """Consecutive wrong PINs across every PIN-checking call."""


class WebAuthSetting(SQLModel, table=True):
    """One web dashboard login setting, as a key/value row (#109).

    Only `pin_enabled` so far ("true"/"false"; a missing row means on).
    Written by `jailbee remote web auth`, read by the server on every login,
    so a change takes effect without a restart.
    """

    __tablename__ = "web_auth_setting"

    key: str = Field(primary_key=True)
    value: str


class WebTotpKey(SQLModel, table=True):
    """One authenticator-app key the web dashboard accepts TOTP codes from (#109).

    `secret` is the base32 TOTP secret in the clear: verifying a code needs
    it, so unlike a session token it cannot be stored as a hash.
    """

    __tablename__ = "web_totp_key"

    id: int | None = Field(default=None, primary_key=True)
    name: str
    secret: str
    created_at: datetime = Field(sa_column=Column(_UTCDateTime, nullable=False))


class WebLoginLink(SQLModel, table=True):
    """A pending one-time localhost login link (#109).

    `jailbee remote web open` mints one; only the SHA-256 hex digest of the
    token is stored. The row is deleted when the link is used, and expired
    rows are deleted when the next link is minted or tried.
    """

    __tablename__ = "web_login_link"

    id: int | None = Field(default=None, primary_key=True)
    token_hash: str = Field(index=True, unique=True)
    expires_at: datetime = Field(sa_column=Column(_UTCDateTime, nullable=False))


class WebAuthEvent(SQLModel, table=True):
    """One entry of the web dashboard's login audit log (#109).

    `event` is login, login_failed, backoff (a PIN or TOTP wait lengthened),
    logout, revoke, rename (a session renamed in Settings) or key_added (a FIDO2 key
    registered in setup mode);
    `method` the login method tried (pin, totp, link, fido2, setup-pin) or
    "cli" for a revocation from the command line;
    `source` the client address when there was one. Pruned to the newest
    rows by `jailbee.web.auth_admin`.
    """

    __tablename__ = "web_auth_event"

    id: int | None = Field(default=None, primary_key=True)
    at: datetime = Field(sa_column=Column(_UTCDateTime, nullable=False, index=True))
    event: str
    method: str = ""
    device_name: str = ""
    source: str = ""


class ContainerSession(SQLModel, table=True):
    """One agent session seen live in one container instance (#109).

    Recorded by the state service's gatherer, so a session that was never
    live while the service ran has no row. The Incus instance uuid, not the
    name, is what identifies the container: a container recreated under the
    same name does not inherit its predecessor's sessions. `container_uuid`
    is "" when the instance's uuid was unknown.
    """

    __tablename__ = "container_session"

    id: int | None = Field(default=None, primary_key=True)
    container_name: str = Field(index=True)
    container_uuid: str = Field(default="", index=True)
    agent: str
    session_id: str
    first_seen: datetime = Field(sa_column=Column(_UTCDateTime, nullable=False))
    last_seen: datetime = Field(sa_column=Column(_UTCDateTime, nullable=False))


class WebFido2Key(SQLModel, table=True):
    """One FIDO2 security key or passkey the web dashboard accepts (#109).

    Registered only in setup mode (`jailbee remote web auth fido2 setup`).
    `credential_data` is the WebAuthn attested credential data (credential id
    and COSE public key) as the authenticator sent it; no secret is stored.
    `rp_id` is the domain the key was registered for: a key only signs for
    that domain. `sign_count` is the authenticator's last signature counter,
    kept to notice a cloned key.
    """

    __tablename__ = "web_fido2_key"

    id: int | None = Field(default=None, primary_key=True)
    name: str
    credential_id: bytes = Field(index=True, unique=True)
    credential_data: bytes
    rp_id: str
    sign_count: int = 0
    created_at: datetime = Field(sa_column=Column(_UTCDateTime, nullable=False))
    last_used_at: datetime | None = Field(
        default=None, sa_column=Column(_UTCDateTime, nullable=True)
    )


class SessionInfoRow(SQLModel, table=True):
    """One agent transcript's session-list row, as last read (#152).

    The web dashboard's `SessionInfoCache` keeps these so a restarted server
    does not read every transcript again: a row answers while the file's
    `size` and `mtime_ns` are unchanged. `format` is the reader's
    `SESSION_INFO_FORMAT`; a row of another format is read again. `models` is
    a JSON list. `cwd` and `git_branch` say where the session started, which
    attributes it to a container (ticket 28). Rebuildable: losing the table
    costs one slow listing.
    """

    __tablename__ = "session_info_cache"

    path: str = Field(primary_key=True)
    size: int
    mtime_ns: int
    format: int
    session_id: str
    title: str
    title_is_fallback: bool = Field(
        default=False, sa_column=Column(Boolean, nullable=False, server_default=text("0"))
    )
    started: datetime | None = Field(default=None, sa_column=Column(_UTCDateTime, nullable=True))
    last_activity: datetime | None = Field(
        default=None, sa_column=Column(_UTCDateTime, nullable=True)
    )
    models: str = "[]"
    cwd: str | None = None
    git_branch: str | None = None
