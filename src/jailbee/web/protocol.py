"""The `/api/ws` WebSocket protocol: typed JSON messages with a version.

Every message is one JSON object with ``type`` (its name) and ``v`` (the
protocol version it was written for). The browser's mirror of these types is
`frontend/src/protocol.ts`; bump `PROTOCOL_VERSION` on any change either side
could misread, in both files.

Handshake: the browser's first message is `ClientAuth` (the token travels in
the body, never the URL, so it stays out of access logs). The server answers
`ServerHello`, or closes with one of the ``CLOSE_*`` codes. After that the
server pushes `FrontPage` on every state-service snapshot and `Status` when
the state service's health changes.

Live transcript follow: the browser sends `Subscribe` with the byte offset
its REST `TranscriptView` was read to; the server answers `TranscriptAppend`
with the entries written since (an initial catch-up acknowledgement, even empty,
then on every change), or
`SubscribeError` for a session the REST endpoint would answer 404.
`Unsubscribe` (or closing the socket) stops it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    TypeAdapter,
    ValidationError,
    model_serializer,
)

from jailbee.context_levels import ContextUrgency
from jailbee.dashboard.format import MountLevel
from jailbee.state_service.drafts import MAX_KEY_CHARS
from jailbee.state_service.protocol import UserNotification
from jailbee.web.container_sessions import NewSessionOptions

# 12 adds per-surface card defaults, seen fields, and session context usage.
# 13 adds per-interval fresh token deltas.
# 14 adds opaque container action menus, run correlation and shared entry state.
# 15 adds command questions and tab-local attention.
# 16 adds output deltas/replay requests and shared finished-entry dismissal.
# 17 adds repository and global menus, including browser-view destinations.
# 20 adds slash-separated grouped sections within the container More menu.
# 21 removes web tree glyphs and adds session context, build IDs and answers.
# 22 adds service-produced user notifications, scoped resolution and generic
#    per-connection notification visibility.
# 23 adds menu item icon keys and menu section descriptors.
# 24 pages transcripts tail first and fetches thinking text and tool inputs on
#    expand: thinking entries carry ``redacted`` instead of ``html``, tool calls
#    no ``input_html``, and raw ``text`` only where the browser reads it.
# 25 adds disabled menu items, Files/Sessions container view items, and container
#    view items in a commands-disabled menu.
# 26 adds the card sync variant to the card settings.
# 27 groups container action menu items: an item is a leaf or a labelled group of leaves.
# 28 adds the open_agent_session request (New session, Resume) and
#    TranscriptView.awaiting_transcript.
# 29 groups repository menus too: a group may name the ``section`` it sits in.
# 30 adds ``show_output`` on report-style menu items and command-question
#    ``completions`` / ``must_match``.
# 31 adds shared message drafts: draft_update, draft and draft_ack;
#    DraftAck.refused (a write that was not stored ends its wait too);
#    DraftUpdate.base_revision makes a write conditional (DraftAck.stale), and
#    DraftAck.revision names the stored revision; DraftUpdate.writer the tab.
# 32 (#200 cards) adds the front page's host status bar (``FrontPageView.host``);
#    per card session ``recent_idle``, ``cache_state``, ``cache_age_seconds`` and
#    ``model``; the card's exception row (``ContainerCard.exceptions``: loose network,
#    mounts, extra egress); ``CardPr.slug``; and the ``cache_cooling`` user
#    notification type. (The #200 branch numbered this 30 before it met 30-31.)
# 33 (#206 session lock) adds the ``locked`` / ``unlocked`` server messages: a
#    socket whose session locks gets ``locked`` and then no data until ``unlocked``.
# 34 (#208) the container menu is the terminal dashboard's tree: its leaves name
#    no section, the container sections (Open, Git, PR, Network, More and its
#    sub-sections, Lifecycle) are gone from ``ActionMenus.sections``, and the
#    snapshot, service and mount leaves arrive as groups. "Orchestration…" is one
#    leaf opening the grant editor (``view: "orchestration"``): ``GetActionView``
#    for it answers ``ActionView.editor``, and ``EditOrchestration`` runs a change.
#    ``CloseAgentSession`` closes a live session (`jailbee agent close`).
# 35 (#210) adds explicit ``job_action`` on menu items for job lifecycle feedback.
# 36 (#214) adds scoped Outbox and Mounts views to ``GetActionView`` (``dialog_id``,
#    ``intent``, ``key``, ``value``), ``QuestionAttention.top_surface`` and
#    ``TranscriptView.profile``.
# 37 (#213) sends complete recursive context trees, shared hotkeys and session
#    menus (``ActionMenus.sessions``) and ``CardSession.state_age_seconds``.
#    (The #213 branch numbered this 36 before it met #214's 36.)
# 38 adds card-specific context menus without ancestor submenus.
# 39 adds inline quick-action sections and nested menu sections.
# 40 adds server-owned repository activity order and breadcrumb own-menu trees.
# 41 adds restart_agent_session and restart-session menu views.
# 42 (#220) adds rendered Mermaid Markdown to Outbox preview views.
# 43 (#222) rebuilds the Outbox view: structured rows, ``structured_preview``
#    (HTML blocks per action/comment) and publish-this/delete-this intents.
# 44 merges 42 and 43: the structured preview's Markdown blocks carry the
#    Mermaid fences (``pre[data-mermaid]``); 42's ``preview_html`` is gone.
# 45 (#221) adds account quota rows (Claude/Codex windows, age, reset) to the
#    scoped web menu and Accounts view.
# 46 (#222 review) removes the unused ``bodies``/``comments`` duplicates from
#    ``structured_preview``; focused-row keyboard intents.
# 47 (#219) adds ContainerRow.short_name (repo-prefix-free container names).
# 48 (#221 review) adds the on-demand quota action view (merged after 47).
# 51 adds action notification timestamps (start, or completion when terminal).
# 52 (#226) adds ``action_accepted``, the immediate first reply to
#    ``run_menu_item``; action menus are pushed on change, not per front page.
# 53 acknowledges dismiss/resolve with removed ids and refusal reasons, and adds
#    removed entry/notice/job lists to the batch dismissal result.
# 54 identifies lifecycle job incarnations so a new job survives an old dismissal.
# 55 (#228/06) adds shared merge targets and originating request IDs to action entries.
# 56 (#227/08) removes the unused sessions tree and ActionMenus.sessions field.
# 57 (#230 review) renders a leading answer block as answers and only its trailing
#    content as html/pasted; old clients hide that remainder when answers exist.
# 58 (#233) adds display_label to account quota rows; account retains the full identity.
# 59 (#234) adds queued/compaction entries; queued removed settles, answers/pasted/text match users.
# 60 (#235) adds the creation phase and active child counts to container rows and a
#    Child containers submenu node to container menus.
# 61 (#235 rework) adds an action-eligibility fingerprint to container rows.
# 62 (#236) adds short_title to quick-action chips and removes card_containers.
# 63 (#183) adds web list-view settings (columns, sort) and the view-settings messages.
# 64 (#239) adds the ``visit`` client message and the front page's recent-use order
#    (``FrontPageView.recent_repositories`` and ``.recent_containers``).
# 65 (#239) adds the ``dismiss_notification`` client message (the dismiss model:
#    archive a pending question or wait, acknowledge a failure), answered by
#    ``resolve_result``.
# 66 makes browser Destroy confirmation precede the forced command.
# 67 (#246) adds per-column display modes and resource field metadata; the web
# front page keeps every enabled column, even when its values are empty.
# 68 (#248) adds runner selection to the live session restart request.
# 69 (#249) adds the inline Outbox publish confirmation, draftability and Sent
#    keys/labels; a question carrying a publish confirmation omits its text.
# 70 (#250) carries canonical session names and New session options.
# 71 (#253) adds UserNotification.stale_after for prompt-cache cooling.
# 72 (#251) adds display commands, per-member bulk progress and streamed
#    per-member output deltas, and drops menu feedback flags.
# 73 adds checkpoint settings to the orchestration editor.
# 74 adds optional ``TranscriptAppend.subagents`` to transcript follows;
#    ``agent_state`` pre-existed.
# 75 (#269) adds optional ``TranscriptAppend.shells`` (``FollowShell``): running
#    background, monitor and foreground shells and those finished this turn.
# 76 (#270) removes ``QuestionAttention.interacted``: input no longer defers a
#    question of an action the tab started. The Outbox ``structured_preview``
#    adds ``blocks[].state`` and ``blocks[].receipt``, ``attachments`` (id, name,
#    content_type, size, sha256, uses) and ``uploads`` (blob, host,
#    repository_id, state, url).
# 77 (#267) adds ``targets`` to the bulk merge entry and ``hotkey`` to every
#    bulk entry (the terminal dashboard's letter).
# 78 (#267) adds the ``run_merge`` client message (explicit sources and
#    targets); ``run_bulk_action`` no longer runs ``merge``.
# 79 (#271) adds the host load history request and its reply (with the
#    host clock's ``now``).
# 80 adds used memory and capacity in bytes to host history.
# 81 adds ``TranscriptAppend.shells[].call_id`` for transcript navigation,
#    a resolved quota account key to live card sessions and output intent
#    to command-backed action menu items.
# 82 (#283) carries the shared context judgment: ``CardContext`` drops
#    ``context_level`` for ``context_percent``, ``context_urgency``,
#    ``context_label`` and ``context_reason``, and a card session nests one
#    as ``context`` instead of its flat context fields.
# 83 adds swap, pool and root host history metrics and pool identity.
# 84 (#287) retires card customization: card settings carry only the panel
#    selection (no ``card``, ``sync`` or per-field card defaults), and
#    ``CardGit`` drops the host-branch counts of the sync override.
#    It also adds the fixed card's facts. ``CardSession`` gains ``identity``,
#    ``profile``, ``title_is_fallback``, ``title_is_generic`` and ``route``.
#    ``ContainerCard.latest_session`` names the last active session, ended included.
#    ``CardMount`` gains ``mode`` and ``expiry_known`` and a nullable
#    ``configured``; ``CardExceptions`` gains ``mounts_known`` and
#    ``mounts_access``. A ``mounts`` view row has ``category``, ``attached`` and
#    ``mode``, and lists permanent and no longer configured mounts too.
#    ``CardExceptions`` gains ``egress_known`` and ``loose_expiry_known``.
#    ``ActionMenus.card`` holds the card's direct actions, each with a ``quick`` key.
#    ``CardGit`` gains ``applicable``, ``wt`` and ``target_missing``. The
#    ``conflict`` warning is only the predicted one; open conflicts are
#    ``unresolved``.
#    ``ContainerCard`` gains ``sessions_known`` and ``conflicts_known``: without
#    them no session and no conflict warning read as none.
#    ``ContainerCard`` gains ``context_session`` and ``outbox_pending``, and
#    ``inbox_unread`` is 0 or None (unavailable) also for a container that is not
#    running. ``ContainerJob`` gains ``kind``, ``phase`` and ``error``.
#    ``ContainerRow`` counts waiting, failing and unread children.
#    ``FrontPageView`` gains ``stale`` and ``stale_reason``.
PROTOCOL_VERSION = 84

CLOSE_UNAUTHORIZED = 4001
"""No valid session token: the browser goes back to the login page."""
CLOSE_PROTOCOL_MISMATCH = 4002
"""The browser speaks another protocol version: it should reload the app."""
CLOSE_SETUP_MODE = 4003
"""The server runs FIDO2 setup mode, not the dashboard: the browser opens the setup view."""
CLOSE_BAD_MESSAGE = 4400
"""A message that is not valid JSON or not a known message type."""
CLOSE_INTERNAL_ERROR = 1011
"""A request failed unexpectedly and could not be answered: the browser
reconnects as after any drop and resyncs (the standard WebSocket code)."""


class ProtocolError(ValueError):
    """A client message that does not parse."""


class _Message(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    v: int = PROTOCOL_VERSION


# ---- client -> server ------------------------------------------------------


class ClientAuth(_Message):
    type: Literal["auth"] = "auth"
    token: str


MetaMode = Literal["hidden", "collapsed", "shown"]
"""The *Agent context* display setting: what the server sends of the agent's own
wrapper records (task notifications, reminders, command output, ...). ``hidden``
(the default) omits them, ``collapsed`` sends only a label and the content is
fetched on expand, ``shown`` sends everything. A slash command the user typed
and an interruption notice keep their label line in every mode."""


class FollowKey(BaseModel):
    """Which transcript a subscription follows: a session, or one of its
    subagents when ``subagent_id`` is set. Hashable, so it keys a connection's
    subscriptions."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    prefix: str
    agent: str
    session_id: str
    subagent_id: str | None = None


class Subscribe(_Message):
    """Follow a transcript from ``offset`` (`TranscriptView.offset`). Subscribing
    again to the same key restarts it from the new offset."""

    type: Literal["subscribe"] = "subscribe"
    key: FollowKey
    offset: int = Field(ge=0)
    meta: MetaMode = "hidden"
    """The Agent context setting the appends are rendered with."""


class Unsubscribe(_Message):
    type: Literal["unsubscribe"] = "unsubscribe"
    key: FollowKey


class DraftKey(BaseModel):
    """Which shared draft: a session's free message, or (``message_id``) another
    draft of that session. Hashable."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    prefix: str = Field(min_length=1, max_length=MAX_KEY_CHARS)
    agent: str = Field(min_length=1, max_length=MAX_KEY_CHARS)
    session_id: str = Field(min_length=1, max_length=MAX_KEY_CHARS)
    message_id: str | None = Field(default=None, min_length=1, max_length=MAX_KEY_CHARS)


class DraftUpdate(_Message):
    """Store this tab's draft text (empty clears it) for every device. The
    tab numbers its writes with an increasing ``client_revision``; the
    server answers `DraftAck` once the state service stored it.
    ``base_revision`` is the stored revision the tab's text is based on (0:
    it knows of none): a write based on an older draft than another
    connection's newer one is refused as stale, and the stored copy wins."""

    type: Literal["draft_update"] = "draft_update"
    key: DraftKey
    content: str
    client_revision: int = Field(ge=0, lt=2**53)
    base_revision: int = Field(default=0, ge=0, lt=2**53)
    writer: str = Field(default="", max_length=128)
    """The tab's own id, the same over its connections and reloads: its write
    stored on a connection that dropped before the ack never makes it stale."""


class Visit(_Message):
    """The user opened a repository, container or session view: recent use."""

    type: Literal["visit"] = "visit"
    prefix: str = Field(max_length=MAX_KEY_CHARS)
    container: str | None = Field(default=None, max_length=256)


class ContainerDetailsRequest(_Message):
    type: Literal["container_details"] = "container_details"
    request_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=256)


class HostHistoryRequest(_Message):
    """Ask for a host metric's stored samples (``window_seconds`` None takes
    the state service's default window; it caps any window at its retention)."""

    type: Literal["host_history"] = "host_history"
    request_id: str = Field(min_length=1, max_length=128)
    metric: str = Field(min_length=1, max_length=64)
    window_seconds: float | None = Field(default=None, gt=0)
    pool: str | None = Field(default=None, min_length=1, max_length=256)


class GetActionView(_Message):
    type: Literal["get_action_view"] = "get_action_view"
    request_id: str = Field(min_length=1, max_length=128)
    view: Literal["accounts", "egress", "orchestration", "outbox", "mounts", "quota"]
    name: str | None = Field(default=None, max_length=256)
    dialog_id: str = Field(default="", max_length=128)
    intent: str = Field(default="refresh", max_length=32)
    key: tuple[str, str, int | None, int | None] | None = None
    value: str | None = Field(default=None, max_length=64)


class ActionView(_Message):
    type: Literal["action_view"] = "action_view"
    request_id: str
    rows: list[dict[str, Any]] = Field(default_factory=list)
    add: dict[str, str | bool] | None = None
    editor: dict[str, Any] | None = None
    """The orchestration grant editor (`orchestration_editor.editor_view`)."""
    error: str | None = None


class EditOrchestration(_Message):
    """One change in the orchestration grant editor (`orchestration_editor.GrantEdit`).

    The server builds the `jailbee orchestrate` command itself, refuses a
    widening past the web's remote bound, and answers `ActionStarted` or
    `ActionRejected` like a menu item."""

    type: Literal["edit_orchestration"] = "edit_orchestration"
    request_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=256)
    edit: dict[str, Any]


class GetActionMenus(_Message):
    type: Literal["get_action_menus"] = "get_action_menus"
    context_container: str | None = Field(default=None, max_length=256)


class GetActionState(_Message):
    type: Literal["get_action_state"] = "get_action_state"


class RunMenuItem(_Message):
    type: Literal["run_menu_item"] = "run_menu_item"
    request_id: str = Field(min_length=1, max_length=128)
    item_id: str = Field(min_length=1, max_length=128)


class OpenAgentSession(_Message):
    """Start an agent in a new tmux window of a container: New session, or
    Resume with ``session_id``. The server builds the `jailbee agent open`
    command line itself and checks it like any web action (ADR 0006)."""

    type: Literal["open_agent_session"] = "open_agent_session"
    request_id: str = Field(min_length=1, max_length=128)
    container: str = Field(min_length=1, max_length=128)
    agent: str | None = Field(default=None, max_length=64)
    session_id: str | None = Field(default=None, max_length=128)


class CloseAgentSession(_Message):
    """End a live agent session by killing its tmux window. The server builds
    the `jailbee agent close` command line itself and checks it like any web
    action (ADR 0006); the browser asks the user first."""

    type: Literal["close_agent_session"] = "close_agent_session"
    request_id: str = Field(min_length=1, max_length=128)
    container: str = Field(min_length=1, max_length=128)
    session_id: str = Field(min_length=1, max_length=128)


class RestartAgentSession(_Message):
    """Restart one live session through the shared action runner; CLI confirms."""

    type: Literal["restart_agent_session"] = "restart_agent_session"
    choose: bool = False
    request_id: str = Field(min_length=1, max_length=128)
    container: str = Field(min_length=1, max_length=128)
    session_id: str = Field(min_length=1, max_length=128)


class GetBulkActions(_Message):
    type: Literal["get_bulk_actions"] = "get_bulk_actions"
    request_id: str = Field(min_length=1, max_length=128)
    targets: list[str] = Field(max_length=1000)


class RunBulkAction(_Message):
    type: Literal["run_bulk_action"] = "run_bulk_action"
    request_id: str = Field(min_length=1, max_length=128)
    targets: list[str] = Field(max_length=1000)
    verb: str = Field(min_length=1, max_length=128)


class RunMerge(_Message):
    """Merge ``sources`` into ``targets``: the browser's merge-target mode submits it."""

    type: Literal["run_merge"] = "run_merge"
    request_id: str = Field(min_length=1, max_length=128)
    sources: list[str] = Field(min_length=1, max_length=1000)
    targets: list[str] = Field(min_length=1, max_length=1000)


class BulkActions(_Message):
    type: Literal["bulk_actions"] = "bulk_actions"
    request_id: str
    # The merge entry also carries ``targets``: the rows its sources may merge into.
    actions: list[dict[str, str | bool | list[str]]]


class DismissActions(_Message):
    type: Literal["dismiss_actions"] = "dismiss_actions"
    request_id: str = Field(min_length=1, max_length=128)
    entry_id: int | None = None


class ClearFinished(_Message):
    type: Literal["clear_finished"] = "clear_finished"
    request_id: str = Field(min_length=1, max_length=128)
    entry_ids: list[int] = Field(max_length=1000)
    notice_keys: list[str] = Field(max_length=1000)
    job_targets: list[str] = Field(default_factory=list, max_length=1000)
    job_identities: dict[str, str] = Field(default_factory=dict, max_length=1000)


class ClearFinishedResult(_Message):
    type: Literal["clear_finished_result"] = "clear_finished_result"
    request_id: str
    entry_rejections: dict[int, str] = Field(default_factory=dict)
    notice_rejections: dict[str, str] = Field(default_factory=dict)
    job_rejections: dict[str, str] = Field(default_factory=dict)
    removed_entries: list[int] = Field(default_factory=list)
    removed_notices: list[str] = Field(default_factory=list)
    removed_jobs: list[str] = Field(default_factory=list)


class DismissResult(_Message):
    type: Literal["dismiss_result"] = "dismiss_result"
    request_id: str
    removed: list[int]
    refused: dict[int, str]
    error: str | None = None


class ResolveResult(_Message):
    type: Literal["resolve_result"] = "resolve_result"
    request_id: str
    removed: list[str]
    refused: dict[str, str]


class StopAction(_Message):
    type: Literal["stop_action"] = "stop_action"
    request_id: str = Field(min_length=1, max_length=128)
    entry_id: int
    cancelled: bool = False


class ActionMenus(_Message):
    """``card`` holds each container's direct card actions (`web.quick_actions`).

    Each is a menu item with a ``quick`` key that names it; an unavailable one
    is ``disabled`` with a ``reason``, and one that does not apply is absent.
    """

    type: Literal["action_menus"] = "action_menus"
    disabled: bool
    containers: dict[str, list[dict[str, Any]]] | None = None
    card: dict[str, list[dict[str, Any]]] | None = None
    repositories: dict[str, list[dict[str, Any]]] | None = None
    global_actions: list[dict[str, Any]] | None = None
    own_repositories: dict[str, list[dict[str, Any]]] | None = None
    own_sessions: dict[str, list[dict[str, Any]]] | None = None
    sections: list[dict[str, str]] | None = None


class ActionAccepted(_Message):
    """The first reply to `RunMenuItem`, sent as soon as the request is read.

    The server knows the item and resolves it next, off the receive loop:
    `ActionStarted` or `ActionRejected` follows with the same ``request_id``.
    A request it cannot accept gets `ActionRejected` instead, as promptly.
    Every request with a ``request_id`` is answered: the browser needs no timer
    to guess (#226).
    """

    type: Literal["action_accepted"] = "action_accepted"
    request_id: str


class ActionStarted(_Message):
    type: Literal["action_started"] = "action_started"
    request_id: str
    entry_id: int
    entry_ids: list[int] | None = None


class ActionRejected(_Message):
    type: Literal["action_rejected"] = "action_rejected"
    request_id: str
    reason: str


class ActionState(_Message):
    type: Literal["action_state"] = "action_state"
    entries: list[dict[str, Any]]


class ActionOutput(_Message):
    type: Literal["action_output"] = "action_output"
    outputs: list[dict[str, Any]]


class AnswerQuestion(_Message):
    type: Literal["answer_question"] = "answer_question"
    entry_id: int
    question_id: int
    disposition: Literal["answer", "cancel", "later"]
    value: Any = None


class QuestionAttention(_Message):
    type: Literal["question_attention"] = "question_attention"
    suspended: bool = False
    on_top: bool = True
    overlay: Literal["none", "queue", "other"] = "none"
    top_surface: str = "dashboard"


class ActionQuestions(_Message):
    type: Literal["action_questions"] = "action_questions"
    questions: list[dict[str, Any]]


class QuestionResolved(_Message):
    type: Literal["question_resolved"] = "question_resolved"
    entry_id: int
    question_id: int
    answered_by: str | None


class QuestionRefused(_Message):
    type: Literal["question_refused"] = "question_refused"
    entry_id: int
    question_id: int
    reason: str


class UserNotifications(_Message):
    type: Literal["notifications"] = "notifications"
    entries: list[UserNotification]


class NotificationVisibility(_Message):
    type: Literal["notification_visibility"] = "notification_visibility"
    visible: bool


class ResolveUserNotification(_Message):
    type: Literal["resolve_notification"] = "resolve_notification"
    request_id: str = Field(default="", max_length=128)
    key: str = Field(max_length=2048)


class GetViewSettings(_Message):
    type: Literal["get_view_settings"] = "get_view_settings"


class SetViewSettings(_Message):
    type: Literal["set_view_settings"] = "set_view_settings"
    display_modes: dict[str, object] | None = None
    columns: list[str]
    sort_field: str | None = None
    sort_desc: bool = False
    request_id: str | None = Field(default=None, max_length=128)


class ViewField(BaseModel):
    name: str
    label: str
    sortable: bool
    sort_desc_first: bool
    resource_display: bool = False


class ViewSettings(_Message):
    type: Literal["view_settings"] = "view_settings"
    display_modes: dict[str, str] = Field(default_factory=dict)
    columns: list[str]
    sort_field: str | None
    sort_desc: bool
    fields: list[ViewField]
    request_id: str | None = None


class ViewSettingsError(_Message):
    type: Literal["view_settings_error"] = "view_settings_error"
    message: str
    request_id: str | None = None


class DismissUserNotification(_Message):
    """The row's X: the state service archives, acknowledges or resolves by kind."""

    type: Literal["dismiss_notification"] = "dismiss_notification"
    request_id: str = Field(default="", max_length=128)
    key: str = Field(max_length=2048)


class GetCardSettings(_Message):
    type: Literal["get_card_settings"] = "get_card_settings"


class SetCardSettings(_Message):
    request_id: str | None = Field(default=None, max_length=128)
    type: Literal["set_card_settings"] = "set_card_settings"
    popup: list[str] | None
    """The panel's fields; None restores the defaults."""


class CardSettings(_Message):
    request_id: str | None = None
    type: Literal["card_settings"] = "card_settings"
    fields: list[dict[str, str | bool]]
    popup: list[str] | None


class CardSettingsError(_Message):
    type: Literal["card_settings_error"] = "card_settings_error"
    message: str


ClientMessage = Annotated[
    ClientAuth
    | Subscribe
    | Unsubscribe
    | ContainerDetailsRequest
    | HostHistoryRequest
    | GetViewSettings
    | SetViewSettings
    | GetCardSettings
    | SetCardSettings
    | GetActionMenus
    | GetActionView
    | DismissActions
    | ClearFinished
    | StopAction
    | GetActionState
    | AnswerQuestion
    | QuestionAttention
    | ResolveUserNotification
    | DismissUserNotification
    | NotificationVisibility
    | GetBulkActions
    | RunBulkAction
    | RunMerge
    | RunMenuItem
    | OpenAgentSession
    | CloseAgentSession
    | RestartAgentSession
    | EditOrchestration
    | DraftUpdate
    | Visit,
    Field(discriminator="type"),
]
"""Every client message type."""

_CLIENT: TypeAdapter[
    ClientAuth
    | Subscribe
    | Unsubscribe
    | ContainerDetailsRequest
    | HostHistoryRequest
    | GetViewSettings
    | SetViewSettings
    | GetCardSettings
    | SetCardSettings
    | GetActionMenus
    | GetActionView
    | DismissActions
    | ClearFinished
    | StopAction
    | GetActionState
    | AnswerQuestion
    | QuestionAttention
    | ResolveUserNotification
    | DismissUserNotification
    | NotificationVisibility
    | GetBulkActions
    | RunBulkAction
    | RunMerge
    | RunMenuItem
    | OpenAgentSession
    | CloseAgentSession
    | RestartAgentSession
    | EditOrchestration
    | DraftUpdate
    | Visit
] = TypeAdapter(ClientMessage)


def decode_client(
    text: str,
) -> (
    ClientAuth
    | Subscribe
    | Unsubscribe
    | ContainerDetailsRequest
    | HostHistoryRequest
    | GetViewSettings
    | SetViewSettings
    | GetCardSettings
    | SetCardSettings
    | GetActionMenus
    | GetActionView
    | DismissActions
    | ClearFinished
    | StopAction
    | GetActionState
    | AnswerQuestion
    | QuestionAttention
    | ResolveUserNotification
    | DismissUserNotification
    | NotificationVisibility
    | GetBulkActions
    | RunBulkAction
    | RunMerge
    | RunMenuItem
    | OpenAgentSession
    | CloseAgentSession
    | RestartAgentSession
    | EditOrchestration
    | DraftUpdate
    | Visit
):
    try:
        return _CLIENT.validate_json(text)
    except ValidationError as exc:
        raise ProtocolError(str(exc)) from exc


# ---- server -> client ------------------------------------------------------


class ColumnHead(BaseModel):
    """One column: the core's field name (stable key) and its dashboard header."""

    model_config = ConfigDict(frozen=True)
    name: str
    header: str


class ChildRelation(BaseModel):
    """Display-only orchestration facts, without grant or child rights."""

    model_config = ConfigDict(frozen=True)
    orchestrator: str | None
    orchestrator_short_name: str
    state: str
    runner: str | None


LoadLevel = Literal["ok", "mid", "hi"]
PrState = Literal["open", "draft", "merged", "closed"]
WarningKind = Literal["unresolved", "conflict", "failed_job"]
NetworkMode = Literal["strict", "loose"]


class CardContext(BaseModel):
    model_config = ConfigDict(frozen=True)
    context_tokens: int
    context_window: int | None
    # Rounded down; None without a known window.
    context_percent: int | None
    context_urgency: ContextUrgency
    # The word for the urgency, and why it is not normal.
    context_label: str
    context_reason: str | None


class CardRoute(BaseModel):
    """What the observed model id names (`agent_status.ModelRoute`); never the backend."""

    model_config = ConfigDict(frozen=True)
    source: Literal["native", "route", "current_mapping", "unresolved"]
    # The route key as configured; None for a native id and an unresolved alias.
    route: str | None = None
    # The profile a tier alias names; None unless ``source`` is ``current_mapping``.
    profile: str | None = None
    # A route JailBee ships: only these keys may be shortened for display.
    builtin: bool = False


class CardSession(BaseModel):
    """One live session.

    ``identity`` says whether ``session_id`` may be opened: ``missing`` has no
    id, ``ambiguous`` is live in several visible containers.
    """

    model_config = ConfigDict(frozen=True)
    agent: str
    state: str
    activity_age_seconds: float | None
    state_age_seconds: float | None = None
    session_id: str | None = None
    latest_task: str | None = None
    title: str | None = None
    # None while the session's usage is unknown.
    context: CardContext | None = None
    # An idle session whose last real event is within the terminal dashboard's
    # recent-idle window: its card pill is drawn bright instead of dim.
    recent_idle: bool = False
    # The prompt cache (`dashboard.prompt_cache`): None without a real event.
    cache_state: Literal["warm", "cooling", "cold"] | None = None
    cache_age_seconds: float | None = None
    model: str | None = None
    quota_account: tuple[str, str, str | None] | None = None
    identity: Literal["unique", "missing", "ambiguous"] = "missing"
    # The gateway profile recorded at launch; None when none was.
    profile: str | None = None
    # The agent gave no title: ``title`` is the first prompt or a generic label.
    title_is_fallback: bool = True
    # ``title`` is only the generic "<Profile> session": it identifies no work.
    title_is_generic: bool = True
    # None while no model was observed.
    route: CardRoute | None = None


class CardCPU(BaseModel):
    model_config = ConfigDict(frozen=True)
    percent: float | None
    limit_cores: int | None
    load_level: LoadLevel


class CardMemory(BaseModel):
    model_config = ConfigDict(frozen=True)
    used_bytes: int | None
    limit_bytes: int | None
    load_level: LoadLevel


class CardLatestSession(BaseModel):
    """The visible container's most recently active session, live or ended.

    ``prefix``, ``agent`` and ``session_id`` open exactly the transcript
    ``title`` names.
    """

    model_config = ConfigDict(frozen=True)
    prefix: str
    agent: str
    session_id: str
    title: str
    title_is_fallback: bool
    title_is_generic: bool
    # None when the container's live agents could not be read: it may still run.
    live: bool | None
    activity_age_seconds: float


class CardGit(BaseModel):
    """The terminal dashboard's SYNC column as facts: counts and diff against the sync target.

    ``target`` names the preferred sync target's kind; with ``fallback`` the
    host branch stands in for it (a stopped or unseen orchestrator, an
    unfetched PR head) and the counts are against the host branch. None when
    no target is known. ``diff`` is the committed-tree diff (``"+12 -3"`` or
    ``"clean"``), ``ref_label`` the sentence naming what is compared. ``wt`` is
    the tracked working tree against HEAD in the same form.

    None is unknown throughout. ``applicable`` False is a container that works in
    the host's checkout: it has no Git state of its own to know. With
    ``target_missing`` the container lacks the target's commit, so it is behind by
    an unknown number.
    """

    model_config = ConfigDict(frozen=True)
    ahead: int | None
    behind: int | None
    target: Literal["host", "orchestrator", "pr"] | None = None
    fallback: bool = False
    diff: str | None = None
    ref_label: str | None = None
    applicable: bool = True
    wt: str | None = None
    target_missing: bool = False


class CardPr(BaseModel):
    model_config = ConfigDict(frozen=True)
    number: int
    state: PrState | None
    slug: str | None = None
    """The repository's GitHub ``owner/name``, only when valid; the link is ``https://github.com/<slug>/pull/<number>``."""


class CardWarning(BaseModel):
    model_config = ConfigDict(frozen=True)
    kind: WarningKind
    label: str


class CardMount(BaseModel):
    """One mount kind with the terminal MOUNT column's letter and TTL bucket.

    The letter and level come from the shared dashboard core; the browser
    never re-derives them. ``seconds_left`` is None when off or unbounded, and
    0 once the deadline passed. With ``expiry_known`` False a deadline is set but
    unreadable, so ``seconds_left`` and ``level`` say nothing.
    """

    model_config = ConfigDict(frozen=True)
    kind: str
    letter: str
    attached: bool
    # In the repository's configuration; None when that could not be read.
    configured: bool | None
    seconds_left: float | None
    level: MountLevel
    # From the attached device itself; None when off or unreadable.
    mode: Literal["ro", "rw"] | None = None
    expiry_known: bool = True


class CardExceptions(BaseModel):
    """Deviations from the container's baseline: loose network, mounts, extra egress.

    ``loose_seconds_left`` is None while strict or loose without a deadline.
    ``mounts`` lists every kind (off ones too) whenever there is any. With
    ``mounts_known`` False the container's devices were not read: every
    ``attached`` is unknown, not off. ``mounts_access`` is ``configured`` for a
    container that is not running: what it will have when it starts.
    ``egress`` the container's own extra egress entries.
    """

    model_config = ConfigDict(frozen=True)
    loose: bool = False
    loose_seconds_left: float | None = None
    mounts: list[CardMount] = []
    egress: list[str] = []
    # False: the extra egress label is unreadable, so ``egress`` is unknown, not empty.
    egress_known: bool = False
    # False: the network is loose with an unreadable deadline, not without one.
    loose_expiry_known: bool = True
    mounts_known: bool = False
    mounts_access: Literal["live", "configured"] = "live"


class ContainerCard(BaseModel):
    """Structured browser facts, independent of the terminal column selection."""

    model_config = ConfigDict(frozen=True)
    sessions: list[CardSession]
    # False: the live agents could not all be read, so ``sessions`` may lack some
    # and an empty one is unknown, not none.
    sessions_known: bool = False
    # None without trustworthy data, also while the newest session has no openable identity.
    latest_session: CardLatestSession | None = None
    context: CardContext | None = None
    # The position in ``sessions`` of the session ``context`` is read from: its
    # cache state and age belong beside it. A busy session has no cache reading.
    context_session: int | None = None
    fresh_tokens: int | None = None
    cache_read_tokens: int | None = None
    cpu: CardCPU
    memory: CardMemory
    git: CardGit
    pr: CardPr | None
    # Actionable unread items; None when unavailable, 0 when there are none.
    inbox_unread: int | None
    # Unpublished PR and issue proposals together; None when either is unavailable.
    outbox_pending: int | None = None
    warnings: list[CardWarning]
    # False: open or predicted conflicts could not be read, so their absence from
    # ``warnings`` says nothing. True for a container without Git state of its own.
    conflicts_known: bool = False
    network: NetworkMode | None
    exceptions: CardExceptions = CardExceptions()
    history: list[HistorySample] = []


class HistorySample(BaseModel):
    at: datetime
    cpu_percent: float | None
    memory_bytes: int | None
    agent_state: str | None = None
    fresh_tokens: int | None = None
    fresh_token_delta: int | None = None


class ContainerDetailsView(BaseModel):
    name: str
    card: ContainerCard
    history: list[HistorySample]
    uptime_seconds: float | None
    base_image: str | None
    mode: str


class ContainerDetails(_Message):
    type: Literal["container_details"] = "container_details"
    request_id: str
    details: ContainerDetailsView


class ContainerDetailsError(_Message):
    type: Literal["container_details_error"] = "container_details_error"
    request_id: str
    message: str


class HostHistorySample(BaseModel):
    at: datetime
    value: float


class HostHistory(_Message):
    """Load samples with CPU counts, or used bytes with total capacity bytes.

    Samples are oldest first, with gaps inferred from spacing. The reference
    series contains change points. ``now`` is the host's clock at the reply.
    """

    type: Literal["host_history"] = "host_history"
    request_id: str
    metric: str
    samples: list[HostHistorySample]
    cpus: list[HostHistorySample]
    now: datetime
    capacity_bytes: list[HostHistorySample] | None = None


class HostHistoryError(_Message):
    type: Literal["host_history_error"] = "host_history_error"
    request_id: str
    message: str


class ContainerJob(BaseModel):
    """A container's background lifecycle job, as the notification list shows it.

    ``label`` is the JOB column text (``autostart:services#2``, ``create
    (dead)``, ``failed``); ``failed`` is a dead worker or a failed run, so the
    job can be cleared rather than followed.
    """

    model_config = ConfigDict(frozen=True)
    label: str
    failed: bool
    identity: str | None = None
    # The operation (create, boot, autostart, stop, destroy) and its phase as recorded.
    kind: str | None = None
    phase: str | None = None
    # Why it failed, in one bounded line without credentials or host directories;
    # a viewer who may not open the job log is told only that it failed.
    error: str | None = None


class ContainerRow(BaseModel):
    """One container: its name, family relationship, agent state and cells.

    ``cells`` is plain text aligned with the page's ``columns``. ``agent`` is
    the most urgent agent state (``waiting``, ``busy``, ``idle``, ...), or
    None when no agent runs there. ``state`` is the container's Incus state
    (``Running``, ``Stopped``, ...) and ``phase`` its non-normal row phase
    (``booting``, ``autostart``, ``job``, ``failed``; the dashboard core's
    ``row_phase``), or None at rest; the page styles the row from them.
    """

    model_config = ConfigDict(frozen=True)
    name: str
    short_name: str
    agent: str | None
    agent_recent_idle: str | None = None
    """Age of an emphasized idle session, even if another session is more urgent."""
    state: str
    new_session: NewSessionOptions | None = None
    actions_key: str = ""
    """Opaque fingerprint of shared-action policy inputs, not an authorization token."""
    phase: str | None
    create_phase: str | None = None
    cells: list[str]
    card: ContainerCard
    depth: int = 0
    orchestrator: bool = False
    child_count: int = 0
    active_child_count: int = 0
    # Children with a session waiting for an answer, and with one stopped by an
    # error; a child counts once in each. ``unknown_child_count`` running children
    # have agents that could not all be read, so a 0 beside it is no answer.
    waiting_child_count: int = 0
    error_child_count: int = 0
    unknown_child_count: int = 0
    child_states: dict[str, int] = Field(default_factory=dict)
    child: ChildRelation | None = None
    job: ContainerJob | None = None
    """The create, boot, autostart or destroy job in flight or failed, else None."""


class RepoRow(BaseModel):
    """A repository heading and its containers."""

    model_config = ConfigDict(frozen=True)
    prefix: str
    containers: list[ContainerRow]


class SessionView(BaseModel):
    """One agent session in a repository's session list (REST, not the WebSocket)."""

    model_config = ConfigDict(frozen=True)
    session_id: str
    agent: str
    title: str
    title_is_fallback: bool = False
    last_activity: datetime | None
    models: list[str]
    live: bool = False
    """True while the agent process runs, from the state-service snapshot."""
    container: str | None = None
    """The container the session was seen in, or None when unattributed."""


class SessionListView(BaseModel):
    """`GET /api/repos/{prefix}/sessions`: newest activity first."""

    model_config = ConfigDict(frozen=True)
    sessions: list[SessionView]


class _Rendered(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: str
    """The transcript entry's id: stable across reads, unique in a session."""
    timestamp: datetime | None
    message_id: str | None = None
    """Original assistant record id, shared across its rendered content blocks."""


class RenderedImage(BaseModel):
    offset: int
    block: int
    media_type: str
    size: int
    digest: str
    nested: int | None = None


class RenderedAnswer(BaseModel):
    number: str
    source: str | None = None
    value: str
    note: str | None = None


class RenderedUser(_Rendered):
    """A prompt. ``meta`` marks an agent's own wrapper text (``<command-name>``,
    ``<system-reminder>``, ...). A meta record carries a short ``label`` ("Task
    notification", "Command: /model", "Shell: ls"); its ``html`` is the wrapper
    text verbatim when the Agent context setting is ``shown``, and empty
    otherwise. ``expandable`` says the content was withheld and `EntryContent`
    serves it. Context split off another entry (wrappers before a typed prompt,
    ``<system-reminder>`` blocks appended to a tool result) is its own record
    with the id ``<entry id>:meta``."""

    kind: Literal["user"] = "user"
    html: str
    text: str | None = None
    """The raw prompt, sent only where the browser reads it: the latest typed
    prompt (answer parsing, send confirmation), live appends, and a prompt
    with attachment lines."""
    image: RenderedImage | None = None
    # With answers, html/pasted carry only the trailing free message (since v57).
    answers: list[RenderedAnswer] | None = None
    pasted: list[str] | None = None
    """Rendered HTML of each pasted block, split off ``html`` with its wrapper
    removed; the browser shows each as a collapsible "Pasted text" block."""
    meta: bool = False
    label: str | None = None
    expandable: bool = False


class RenderedQueued(_Rendered):
    kind: Literal["queued"] = "queued"
    html: str
    text: str | None = None
    answers: list[RenderedAnswer] | None = None
    pasted: list[str] | None = None
    removed: bool = False


class RenderedCompaction(_Rendered):
    kind: Literal["compaction"] = "compaction"
    trigger: str | None = None
    pre_tokens: int | None = None
    post_tokens: int | None = None


class RenderedAssistant(_Rendered):
    kind: Literal["assistant"] = "assistant"
    html: str
    text: str | None = None
    """The raw answer, sent only after the latest typed prompt and in live
    appends: the browser parses questions from it."""
    model: str | None


class RenderedThinking(_Rendered):
    """A thinking block, without its text: `EntryContent` serves it on expand.
    ``redacted`` when the agent stored no text (nothing to fetch)."""

    kind: Literal["thinking"] = "thinking"
    redacted: bool = False
    model: str | None


class RenderedToolCall(_Rendered):
    """One tool call: ``summary`` is the folded one-liner; the arguments, as
    highlighted JSON, are fetched on expand through `EntryContent`. Its result
    is a separate `RenderedToolResult` with the same ``call_id``, which may
    arrive in a later read."""

    kind: Literal["tool_call"] = "tool_call"
    call_id: str
    name: str
    summary: str
    description: str | None = None
    """The tool input's own ``description`` (what the agent says the call does);
    the label when present, with ``summary`` beneath it."""
    model: str | None


class RenderedToolResult(_Rendered):
    """What a tool returned, escaped into ``html``; cut at the source's limit
    when ``truncated`` (``full_length`` is the untruncated length)."""

    kind: Literal["tool_result"] = "tool_result"
    call_id: str
    html: str
    truncated: bool
    full_length: int
    is_error: bool
    images: list[RenderedImage] = []


class RenderedSubagent(_Rendered):
    """A subagent started by the tool call ``call_id``; ``agent_id`` opens it."""

    kind: Literal["subagent"] = "subagent"
    call_id: str
    agent_id: str
    agent_type: str | None
    description: str | None


RenderedEntry = Annotated[
    RenderedUser
    | RenderedQueued
    | RenderedCompaction
    | RenderedAssistant
    | RenderedThinking
    | RenderedToolCall
    | RenderedToolResult
    | RenderedSubagent,
    Field(discriminator="kind"),
]
"""One transcript entry, ready to display. The REST session view and the
WebSocket's live appends carry the same shape."""


class EntryContent(BaseModel):
    """`GET .../entries/{entry_id}`: one entry's full rendering, for what the
    list leaves out: a withheld meta record, a thinking block's text, a tool
    call's arguments."""

    model_config = ConfigDict(frozen=True)
    id: str
    html: str


class ChatAvailability(BaseModel):
    available: bool
    code: str
    message: str


class PromptRef(BaseModel):
    """A typed prompt anywhere in the session, for jumping to it before its
    page is loaded: the rendered entry's ``id`` and a one-line ``text``."""

    model_config = ConfigDict(frozen=True)
    id: str
    text: str


class TranscriptView(BaseModel):
    """`GET /api/repos/{prefix}/sessions/{agent}/{session_id}`: one page of a
    session, the tail unless ``before`` asks for older entries."""

    model_config = ConfigDict(frozen=True)
    session_id: str
    agent: str
    title: str
    title_is_fallback: bool = False
    last_activity: datetime | None
    models: list[str]
    entries: list[RenderedEntry]
    profile: str | None = None
    agent_state: str | None = None
    chat: ChatAvailability = ChatAvailability(
        available=False, code="permission_denied", message="Agent chat is disabled"
    )
    offset: int = 0
    """Byte offset the entries were read to: where a live `Subscribe` resumes."""
    start: int = 0
    """Cursor of the page's first entry: older entries exist while it is above
    zero, and ``before=start`` asks for them."""
    prompts: list[PromptRef] = []
    """Every typed prompt of the session, oldest first; only on the tail page."""
    awaiting_transcript: bool = False
    """The session is live but its agent has not written a transcript yet: the
    view is empty, and a live `Subscribe` succeeds once the transcript exists."""


class QuietAggregate(BaseModel):
    model_config = ConfigDict(frozen=True)
    hidden_repositories: int
    quiet_containers: int
    stopped: int


class ContainerFilterRows(BaseModel):
    """Scoped filter membership and recomputed tree prefixes, without duplicate cells."""

    model_config = ConfigDict(frozen=True)
    visible: list[str]
    context: list[str]
    aggregate: QuietAggregate


class HostSegment(BaseModel):
    """One figure of the host bar, classified with the terminal dashboard's thresholds."""

    model_config = ConfigDict(frozen=True)
    kind: Literal["mem", "swap", "load", "pool", "root"]
    label: str
    """``Mem``, ``Swap``, ``Load``, a pool's name (``Pool`` when there is one) or ``/``."""
    text: str
    """The figure as the terminal shows it: ``3.2G/15.6G``, or the load with the CPU count."""
    short: str
    """The collapsed phone form: a percentage, or the bare load."""
    fraction: float | None = None
    """Used share of the bar, 0 to 1; None for the load."""
    level: Literal["ok", "warn", "crit"]
    pool: str | None = None


class HostStatus(BaseModel):
    """The host's memory, swap, load and disk figures, in the terminal bar's order."""

    model_config = ConfigDict(frozen=True)
    segments: list[HostSegment]


class QuotaWindowView(BaseModel):
    name: str
    used_percentage: float
    resets_at: datetime


class AccountQuotaView(BaseModel):
    agent: str
    account: str
    display_label: str
    group: str | None
    repos: list[str]
    containers: list[str]
    observed_at: datetime
    windows: list[QuotaWindowView]


class FrontPageView(BaseModel):
    """The whole front page, sent in full on every snapshot."""

    model_config = ConfigDict(frozen=True)
    quota: list[AccountQuotaView] = Field(default_factory=list)
    seq: int
    gathered_at: datetime
    stale: bool = False
    """The state is the last known one, not current: every run is refused. Ages
    still advance, so neither they nor a new page say anything about it."""
    stale_reason: str | None = None
    columns: list[ColumnHead]
    repos: list[RepoRow]
    repository_activity_order: list[str] = Field(default_factory=list)
    """Scoped repository prefixes, most recent agent activity first; unknowns last."""
    recent_repositories: list[str] = Field(default_factory=list)
    """Scoped repository prefixes the user used, most recent first; unused ones absent."""
    recent_containers: dict[str, list[str]] = Field(default_factory=dict)
    """Per scoped repository, the container names the user used, most recent first."""
    filters: dict[Literal["running", "active"], ContainerFilterRows] = Field(default_factory=dict)
    host: HostStatus | None = None
    """None when the state service could not read the host."""


# The browser waits longer than the state-service query so its error can arrive.
VIEW_TIMEOUT_SECONDS = 70


class ServerHello(_Message):
    type: Literal["hello"] = "hello"
    device_name: str
    build_id: str | None = None
    uploads: dict[str, bool | int] = Field(default_factory=dict)
    view_timeout_seconds: int = VIEW_TIMEOUT_SECONDS


class FrontPage(_Message):
    type: Literal["front_page"] = "front_page"
    view: FrontPageView


class Status(_Message):
    """The state service's health: ``message`` is None while healthy."""

    type: Literal["status"] = "status"
    message: str | None


class Locked(_Message):
    """The session's screen lock is on (#206): no data follows on this
    connection until `Unlocked`. Sent once per locking."""

    type: Literal["locked"] = "locked"


class Unlocked(_Message):
    """The session was unlocked (from any tab sharing the token): data resumes
    on this connection, and the browser asks again for what it needs. Comes
    without a `Locked` before it when the lock was over before this connection
    looked (#289)."""

    type: Literal["unlocked"] = "unlocked"


class FollowSubagent(BaseModel):
    """One identified agent's status in a session-follow update."""

    agent_id: str
    agent_type: str
    description: str
    started_at: datetime
    status: Literal["running", "finished"]
    ended_at: datetime | None = None

    @model_serializer(mode="wrap")
    def _serialize(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if self.ended_at is None:
            data.pop("ended_at", None)
        return data


SHELL_COMMAND_LIMIT = 240
"""Characters of a shell command sent to the browser; longer ones end in "…"."""


class FollowShell(BaseModel):
    """One shell's status in a session-follow update."""

    task_id: str
    call_id: str
    kind: Literal["background", "monitor", "foreground"]
    description: str
    command: str
    started_at: datetime
    status: Literal["running", "finished"]
    ended_at: datetime | None = None
    outcome: Literal["completed", "failed", "killed", "ended"] | None = None
    exit_code: int | None = None

    @model_serializer(mode="wrap")
    def _serialize(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        for name in ("ended_at", "outcome", "exit_code"):
            if data.get(name) is None:
                data.pop(name, None)
        return data


class TranscriptAppend(_Message):
    """Entries or session metadata a followed transcript gained. ``offset`` is
    where the next read starts; a partly written line waits until complete.
    An omitted ``subagents`` or ``shells`` leaves the last list in place; an
    empty list clears it.
    """

    type: Literal["append"] = "append"
    key: FollowKey
    entries: list[RenderedEntry]
    offset: int
    chat: ChatAvailability | None = None
    agent_state: str | None = None
    context: CardContext | None = None
    subagents: list[FollowSubagent] | None = None
    shells: list[FollowShell] | None = None

    @model_serializer(mode="wrap")
    def _serialize(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if self.subagents is None:
            data.pop("subagents", None)
        if self.shells is None:
            data.pop("shells", None)
        return data


class DraftState(_Message):
    """A followed session's shared draft as another device (or no one) left it:
    sent when the session is subscribed and on every later write by another
    connection. A clear (submitted, discarded, sent) is empty ``content`` at a
    ``revision`` above 0. ``revision`` 0: nothing is stored, never written or
    dropped by retention; that is no clear, and the tab keeps what it has."""

    type: Literal["draft"] = "draft"
    key: DraftKey
    content: str
    revision: int


class DraftAck(_Message):
    """This connection's write ``client_revision`` is settled: stored by the
    state service at ``revision`` or, ``refused``, never to be (too long, not
    allowed, or too many writes waiting). Either way the tab stops waiting for
    it. A ``stale`` refusal (another device's draft is newer than the write's
    base) is always followed by a `DraftState` with the stored copy, which
    replaces the tab's."""

    type: Literal["draft_ack"] = "draft_ack"
    key: DraftKey
    client_revision: int
    refused: bool = False
    revision: int = 0
    stale: bool = False


class SubscribeError(_Message):
    """A subscription refused: unknown, hidden or invalid. Nothing follows."""

    type: Literal["subscribe_error"] = "subscribe_error"
    key: FollowKey
    message: str


ServerMessageType = (
    ActionView
    | BulkActions
    | ActionMenus
    | ActionStarted
    | ActionRejected
    | ClearFinishedResult
    | DismissResult
    | ResolveResult
    | ActionState
    | ActionOutput
    | ActionQuestions
    | UserNotifications
    | QuestionResolved
    | QuestionRefused
    | ServerHello
    | FrontPage
    | Status
    | Locked
    | Unlocked
    | TranscriptAppend
    | SubscribeError
    | DraftState
    | DraftAck
    | ContainerDetails
    | ContainerDetailsError
    | HostHistory
    | HostHistoryError
    | CardSettings
    | CardSettingsError
    | ViewSettings
    | ViewSettingsError
)

ServerMessage = Annotated[ServerMessageType, Field(discriminator="type")]

_SERVER: TypeAdapter[ServerMessageType] = TypeAdapter(ServerMessage)


def encode(message: _Message) -> str:
    return message.model_dump_json()


def decode_server(text: str) -> ServerMessageType:
    """For tests and tools: parse a server message."""
    return _SERVER.validate_json(text)
