// Mirror of src/jailbee/web/protocol.py. Bump PROTOCOL_VERSION in both files
// on any change either side could misread.

// 80 adds used memory and capacity in bytes to host history.
// 81 adds TranscriptAppend.shells[].call_id, a resolved quota account key
// to live card sessions and output intent to command-backed action menu items.
// 82 carries the shared context judgment: CardContext has context_percent,
// context_urgency, context_label and context_reason instead of context_level,
// and a card session nests one as context.
// 83 adds swap and disk history, including pool identity.
// 84 retires card customization: card settings carry only the panel selection,
// and CardGit drops the host-branch counts of the sync override. It also adds
// the fixed card's facts: CardSession.identity, profile, title_is_fallback,
// title_is_generic and route; ContainerCardData.latest_session;
// CardMount.mode, expiry_known and a nullable configured; CardExceptions.mounts_known
// and mounts_access; MountRow.category, attached and mode;
// CardExceptions.egress_known and loose_expiry_known; ActionMenus.card; CardGit.applicable, wt, target_missing,
// predicted_conflict, unmerged and in_progress; the warning kind "unresolved";
// ContainerCardData.context_session and outbox_pending; ContainerJob.kind, phase and
// error; ContainerRow.waiting_child_count, error_child_count, unknown_child_count;
// FrontPageView.stale and stale_reason.
export const PROTOCOL_VERSION = 84

export type UserNotificationType = 'waiting' | 'questions' | 'child' | 'action_failed' | 'action_succeeded' | 'agent' | 'cache_cooling'
export interface UserNotification {
    key: string; type: UserNotificationType; container: string; session: string | null
    title: string; body: string | null; created_at: string; resolved: boolean; stale_after?: string | null
    /** Dismissed while still pending: in the archive, still answerable, not attention (#239). */
    archived?: boolean
    prefix: string; repo_root: string | null; agent: string | null; source: string | null
}
export interface UserNotifications {type: 'notifications'; v: number; entries: UserNotification[]}
export interface NotificationVisibility {type: 'notification_visibility'; v: number; visible: boolean}
export interface ResolveNotification {type: 'resolve_notification'; v: number; request_id: string; key: string}
/** A row's X: the service archives a pending question or wait, acknowledges a failure, resolves the rest. Answered by `resolve_result`. */
export interface DismissNotification {type: 'dismiss_notification'; v: number; request_id: string; key: string}

export const CLOSE_UNAUTHORIZED = 4001
export const CLOSE_PROTOCOL_MISMATCH = 4002
export const CLOSE_SETUP_MODE = 4003
export const CLOSE_BAD_MESSAGE = 4400

export interface ClientAuth {
    type: "auth"
    v: number
    token: string
}

/** Which transcript a live subscription follows; `subagent_id` picks a subagent's. */
export interface FollowKey {
    prefix: string
    agent: string
    session_id: string
    subagent_id: string | null
}

/** The Agent context setting: what the server sends of the agent's wrapper records. */
export type MetaMode = "hidden" | "collapsed" | "shown"

/** Follow a transcript from `offset` (`TranscriptView.offset`). */
export interface Subscribe {
    type: "subscribe"
    v: number
    key: FollowKey
    offset: number
    meta: MetaMode
}

export interface Unsubscribe {
    type: "unsubscribe"
    v: number
    key: FollowKey
}

/** Which shared draft: a session's free message (`message_id` null) or another draft of it. */
export interface DraftKey {prefix: string; agent: string; session_id: string; message_id: string | null}
/** Store this tab's draft (empty clears it); `client_revision` increases per write. `base_revision`
 * is the server revision of the stored draft this content is based on (0: this tab knows of none);
 * the server refuses the write as stale when another connection stored a newer one since, or when
 * nothing is stored but `base_revision` is above 0 (the draft it saw was cleared and pruned, or dropped). */
export interface DraftUpdate {type: "draft_update"; v: number; key: DraftKey; content: string; client_revision: number; base_revision: number; writer: string}
/** A followed session's draft as another device left it. Empty at a revision above 0 is a clear;
 * revision 0 (empty) is nothing stored, never written or dropped by retention: no clear. */
export interface DraftState {type: "draft"; v: number; key: DraftKey; content: string; revision: number}
/** This connection's write `client_revision` is settled: stored (at server `revision`) or, `refused`,
 * never to be (`revision` 0). `stale` (refused too): the write's base was outdated; a `draft` with the
 * stored copy always follows. */
export interface DraftAck {type: "draft_ack"; v: number; key: DraftKey; client_revision: number; refused: boolean; revision: number; stale: boolean}

export interface ContainerDetailsRequest {type: "container_details"; v: number; request_id: string; name: string}
export interface HistorySample {at: string; cpu_percent: number | null; memory_bytes: number | null; agent_state?: string | null; fresh_tokens?: number | null; fresh_token_delta?: number | null}
export interface ContainerDetailsView {
    name: string; card: ContainerCardData; history: HistorySample[]
    uptime_seconds: number | null; base_image: string | null; mode: string
}
export interface ContainerDetails {type: "container_details"; v: number; request_id: string; details: ContainerDetailsView}
export interface ContainerDetailsError {type: "container_details_error"; v: number; request_id: string; message: string}
/** Ask for a host metric's stored samples; the window defaults to 12 h, capped at 24 h (#271). */
export interface HostHistoryRequest {type: "host_history"; v: number; request_id: string; metric: string; window_seconds?: number | null; pool?: string}
export interface HostHistorySample {at: string; value: number}
/** Oldest first, with gaps inferred from spacing. Load has CPU-count change points;
 * memory samples are used bytes, with total-byte change points in `capacity_bytes`. */
export interface HostHistory {type: "host_history"; v: number; request_id: string; metric: string; samples: HostHistorySample[]; cpus: HostHistorySample[]; capacity_bytes?: HostHistorySample[]; now: string}
export interface HostHistoryError {type: "host_history_error"; v: number; request_id: string; message: string}
export interface ViewField {name: string; label: string; sortable: boolean; sort_desc_first: boolean; resource_display?: boolean}
export type DisplayMode = "number" | "bar" | "both"
export interface ViewSettings {type: "view_settings"; v: number; columns: string[]; sort_field: string | null; sort_desc: boolean; display_modes?: Record<string, DisplayMode>; fields: ViewField[]; request_id?: string | null}
export interface ViewSettingsError {type: "view_settings_error"; v: number; message: string; request_id?: string | null}
export interface GetViewSettings {type: "get_view_settings"; v: number}
export interface SetViewSettings {type: "set_view_settings"; v: number; columns: string[]; sort_field: string | null; sort_desc: boolean; display_modes?: Record<string, DisplayMode>; request_id?: string}
export interface CardField {name: string; label: string; popup_default?: boolean}
export interface CardSettings {type: "card_settings"; v: number; request_id?: string | null; fields: CardField[]; popup: string[] | null}
export interface CardSettingsError {type: "card_settings_error"; v: number; message: string}
export interface GetCardSettings {type: "get_card_settings"; v: number}
export interface SetCardSettings {type: "set_card_settings"; v: number; request_id?: string; popup: string[] | null}
export interface GetActionState {type: 'get_action_state'; v: number}
export interface GetActionMenus {type: "get_action_menus"; v: number; context_container?: string | null}
export interface RunMenuItem {type: "run_menu_item"; v: number; request_id: string; item_id: string}
/** New session (no `session_id`) or Resume: `jailbee agent open` built and policy-checked by the server. */
export interface OpenAgentSession {type: "open_agent_session"; v: number; request_id: string; container: string; agent?: string | null; session_id?: string | null}
/** Restart a live session, optionally asking for a runner and conversation mode. */
export interface RestartAgentSession {type: "restart_agent_session"; v: number; request_id: string; container: string; session_id: string; choose?: boolean}
/** Close a live session via the policy-checked command runner. */
export interface CloseAgentSession {type: "close_agent_session"; v: number; request_id: string; container: string; session_id: string}
/** `icon` is a stable icon key (see `components/ui/menu-icons.json`); unknown keys render without an icon. */
export interface ActionMenuItem {id: string; label: string; short_title?: string; section: string; danger: boolean; /** Activating this command explicitly requests its output. */ output?: boolean; icon?: string; hotkey?: string; context?: 'container' | 'repository' | 'global' | 'session'; /** Explicit scope for a browser view, including repo:<prefix>. */ target?: string; /** The role of a container menu's background-job item (Job log, Clear failed job, Cancel autostart); absent on every other item. */ job_action?: 'log' | 'clear' | 'cancel'; disabled?: boolean; /** Why a disabled item is disabled (a remote-policy refusal). */ reason?: string; view?: 'accounts' | 'notifications' | 'help' | 'egress' | 'files' | 'sessions' | 'orchestration' | 'settings' | 'shortcuts' | 'lock' | 'session-history' | 'more-sessions' | 'jump' | 'jump-end' | 'close-session' | 'restart-session' | 'restart-as' | 'outbox' | 'mounts'}
/** A labelled group of leaves, drawn as a submenu; `icon` is an icon key. A container menu is the terminal
 * dashboard's tree (Git, PR, Lifecycle, Network, Snapshots, …) and names no section. `section` (repository
 * menus) places a group among that section's leaves, else it sits at the top level. */
export interface ActionMenuGroup {label: string; icon?: string; hotkey?: string; context?: string; section?: string; items: ActionMenuEntry[]; child_containers?: string[]}
/** A menu entry the server sends: an action leaf or a group of leaves. */
export type ActionMenuEntry = ActionMenuItem | ActionMenuGroup
/** How a slash-separated item `section` path renders: an inline group (heading, dividers) or a submenu. */
export interface MenuSection {path: string; label: string; icon: string; kind: "group" | "submenu"}
/** A card's direct action (`web/quick_actions.py`): run or open it as any menu item, find it by `quick`. */
export type QuickKey = "start" | "restart" | "stop" | "destroy" | "net-strict" | "net-loose-15m" | "net-loose-1h" | "net-loose-never" | "egress" | "git-pull" | "git-push" | "git-push-pr" | "diff-target" | "diff-wt" | "outbox" | "job-log" | "job-clear" | "autostart-status" | "mounts" | "sessions"
export interface QuickAction extends ActionMenuItem {quick: QuickKey}
/** `card`: each container's direct actions. A disabled one has its `reason`; an absent one does not apply. */
export interface ActionMenus {type: "action_menus"; v: number; disabled: boolean; card?: Record<string, QuickAction[]>; containers?: Record<string, ActionMenuEntry[]>; repositories?: Record<string, ActionMenuEntry[]>; global_actions?: ActionMenuEntry[]; own_repositories?: Record<string, ActionMenuEntry[]>; own_sessions?: Record<string, ActionMenuEntry[]>; sections?: MenuSection[]}
/** `targets`: on the merge entry only, the rows its sources may merge into (#267). */
export interface BulkVerb {verb: string; label: string; danger?: boolean; targets?: string[]; /** The terminal dashboard's letter for the verb. */ hotkey?: string}
export interface GetBulkActions {type: 'get_bulk_actions'; v: number; request_id: string; targets: string[]}
export interface RunBulkAction {type: 'run_bulk_action'; v: number; request_id: string; targets: string[]; verb: string}
/** Merge `sources` into `targets` (the list's merge-target mode); the server checks the targets. */
export interface RunMerge {type: 'run_merge'; v: number; request_id: string; sources: string[]; targets: string[]}
export interface BulkActions {type: 'bulk_actions'; v: number; request_id: string; actions: BulkVerb[]}
/** The first reply to `run_menu_item`: the server accepted the request; `action_started` or `action_rejected` follows (#226). */
export interface ActionAccepted {type: "action_accepted"; v: number; request_id: string}
export interface ActionStarted {type: "action_started"; v: number; request_id: string; entry_id: number; entry_ids?: number[] | null}
export interface ActionRejected {type: "action_rejected"; v: number; request_id: string; reason: string}
/** `dismissable`: absent (an older server) means true; false for a terminal-started entry the web policy may not dismiss. */
export interface ActionEntry {batch_id?: number | null; batch_members?: string[]; member_progress?: Record<string, {state: 'queued' | 'running' | 'done' | 'failed'; output: string}>; started_at?: string | null; display_command?: string; entry_id: number; request_id?: string | null; argv: string[]; target: string; origin: string; transport?: 'none' | 'ssh' | 'web'; output?: string; state: string; finished: boolean; cancelled?: boolean; status?: number | null; refused?: string | null; error?: string | null; dismissable?: boolean; timestamp?: string | null; merge_targets?: string[]}
export interface ActionState {type: "action_state"; v: number; entries: ActionEntry[]}
export interface ActionOutput {type: 'action_output'; v: number; outputs: {entry_id: number; member?: string; offset: number; text: string; reset: boolean}[]}
export interface DismissActions {type: 'dismiss_actions'; v: number; request_id: string; entry_id?: number}
export interface ClearFinished {type: 'clear_finished'; v: number; request_id: string; entry_ids: number[]; notice_keys: string[]; job_targets: string[]; job_identities?: Record<string, string>}
export interface DismissResult {type: 'dismiss_result'; v: number; request_id: string; removed: number[]; refused: Record<string, string>; error?: string | null}
export interface ResolveResult {type: 'resolve_result'; v: number; request_id: string; removed: string[]; refused: Record<string, string>}
export interface ClearFinishedResult {type: 'clear_finished_result'; v: number; request_id: string; entry_rejections: Record<string, string>; notice_rejections: Record<string, string>; job_rejections: Record<string, string>}
export interface StopAction {type: 'stop_action'; v: number; request_id: string; entry_id: number; cancelled?: boolean}
export interface CommandPrompt {id: number; kind: 'confirm' | 'choose_one' | 'choose_many' | 'text' | 'secret'; question: string; options: {id: string; title: string; label: string; description?: string}[]; default?: boolean | string | string[] | null; destructive?: boolean; /** A text prompt's suggestions; with `must_match` only one of them is accepted. */ completions?: string[] | null; must_match?: boolean; detail?: string | null; error?: string | null; context?: {repo?: string | null; container?: string | null} | null}
export interface PendingCommandQuestion {entry_id: number; question_id: number; prompt: CommandPrompt; can_answer: boolean; reason: string | null; show_now: boolean}
export interface ActionQuestions {type: 'action_questions'; v: number; questions: PendingCommandQuestion[]}
export interface AnswerQuestion {type: 'answer_question'; v: number; entry_id: number; question_id: number; disposition: 'answer' | 'cancel' | 'later'; value?: boolean | string | string[] | null}
export interface QuestionAttention {type: 'question_attention'; v: number; suspended: boolean; on_top: boolean; overlay: 'none' | 'queue' | 'other'; top_surface?: string}
export interface QuestionResolved {type: 'question_resolved'; v: number; entry_id: number; question_id: number; answered_by: string | null}
export interface QuestionRefused {type: 'question_refused'; v: number; entry_id: number; question_id: number; reason: string}
export type OutboxKey = [string, string, number | null, number | null]
export interface OutboxPreview {title: string; kind: string; target: string; proposal_id: string; source: string; action_count: number; comment_count: number; state: string; blocks: {kind: string; label: string; title: string; html: string; comments: {label: string; body: string}[]; state: string; receipt: string | null}[]; attachments: {id: string; name: string; content_type: string; size: number; sha256: string; uses: string[]}[]; uploads: {blob: string; host: string; repository_id: number; state: string; url: string | null}[]}
export interface OutboxPublishConfirmation {phase: 'planning' | 'confirm'; count: number; breakdown: [string, number][]; lines: string[]; draft?: boolean; draft_fallback?: boolean; answer?: string; held_back?: number}
export interface OutboxView {publish_confirmation?: OutboxPublishConfirmation | null; structured_preview: OutboxPreview | null; title: string; repo: string; container_count: number; pending_count: number; sent_count: number; published_keys?: OutboxKey[]; marked_count: number; publish_count: number; rows: {key: OutboxKey | null; text: string; role: string; kind: string; title: string; target: string; state: string; state_label?: string; draftable?: boolean; created_at?: string | null; action_count?: number; comment_count?: number; has_children: boolean; depth: number; marked: boolean; markable: boolean; expanded: boolean; url?: string; link_label?: string; sent?: {timestamp: string; publisher: string; kind: string; target: string; summary: string; withdrawn: string | null; uncertain: boolean}}[]; cursor: OutboxKey | null; preview: string[]; raw: boolean; tab: string; busy: string | null; status: string[]; abilities: {delete: boolean; publish: boolean; create_pr: boolean}; question: {title: string; lines: string[]; choices: [string, string][]; default: string} | null}
export interface GetActionView {type: 'get_action_view'; v: number; request_id: string; view: 'accounts' | 'egress' | 'orchestration' | 'outbox' | 'mounts' | 'quota'; name?: string; dialog_id?: string; intent?: string; key?: OutboxKey | null; value?: string}
export interface AccountRow {agent: string; account: string | null; group: string | null; state: string; repos: string[]; containers: string[]; quota: {container: string; kind: string; detail: string; resets_at: string | null}[]}
export interface EgressRow {entry: string; source: string; redundant: boolean; remove?: ActionMenuItem | null}
/** One mount of a container. `permanent`: always there; `unconfigured`: attached, but its kind left the configuration.
 * `kind` is unique in the view (a permanent mount's is its container `path`). `attached` null: not read.
 * `mode`: the attached device's own; null when not attached or unreadable. Absent facts: an older server. */
export interface MountRow {kind: string; category?: "optional" | "unconfigured" | "permanent"; attached?: boolean | null; mode?: "ro" | "rw" | null; description: string; path: string; mount: ActionMenuItem | null; mount_reason: string | null; unmount: ActionMenuItem | null; unmount_reason: string | null}
export interface ActionView {type: 'action_view'; v: number; request_id: string; rows: (AccountRow | EgressRow | MountRow)[]; error: string | null; add: ActionMenuItem | null; editor?: OrchestrationEditor | null}
/** A switch row of the orchestration editor: an operation, a mount kind, an issue or board action. `implied`: on through another right. */
export interface EditorToggle {name: string; on: boolean; implied?: boolean}
export interface RunnerChoice {label: string; agent: string | null; profile?: string | null; model?: string | null}
/** The orchestration grant editor (`jailbee.dashboard.orchestration_editor.editor_view`): the terminal
 * editor's rows, each present exactly when the terminal shows it. A null row is not offered. */
export type CheckpointAction = 'fresh' | 'compact' | 'none' | 'off'
export type CheckpointTarget = 'children' | 'self'
export interface CheckpointRow {
    effective: CheckpointAction
    override: CheckpointAction | null
    default: CheckpointAction
    source: 'repo-default' | 'override'
}
export interface OrchestrationEditor {
    name: string
    display_name: string
    detail: string[]
    granted: boolean
    /** Grant edits are permitted; otherwise `unavailable` says why. */
    editable: boolean
    checkpoint: Record<CheckpointTarget, CheckpointRow> | null
    unavailable: string | null
    /** Profiles to grant (no grant yet) or re-apply. */
    profiles: string[]
    existing_profiles?: string[]
    grant: null | {
        limit: number
        operations: EditorToggle[]
        loose: {on: boolean} | null
        mounts: EditorToggle[]
        egress: string[]
        runner: {current: string | null; label: string; choices: RunnerChoice[]}
        publish: {
            issues: EditorToggle[] | null
            projects: {boards: {board: string; actions: EditorToggle[]}[]; can_add: boolean; default_board: string | null} | null
            foreign: {text: string} | null
            prs: {on: boolean} | null
            pr_reviews: {on: boolean} | null
            pr_comment_edits: {on: boolean} | null
            rate: {value: number; can_raise: boolean}
        }
    }
    save_profile: boolean
    revoke: boolean
    adopt: {name: string; label: string}[]
    release: {name: string; label: string}[]
}
/** One editor change (`orchestration_editor.GrantEdit`): the wanted value, never a toggle. */
export interface GrantEdit {
    kind: 'grant' | 'limit' | 'operation' | 'loose' | 'mount' | 'egress' | 'runner' | 'checkpoint' | 'publish_issues' | 'publish_project'
        | 'publish_foreign' | 'publish_prs' | 'publish_pr_reviews' | 'publish_pr_comment_edits' | 'publish_rate'
        | 'save_profile' | 'revoke' | 'adopt' | 'release'
    name?: string | null
    on?: boolean
    value?: number
    items?: string[]
    text?: string
    force?: boolean
    agent?: string | null
    profile?: string | null
    model?: string | null
    checkpoint?: CheckpointAction | null
}
/** Run one orchestration editor change: answered `action_started` or `action_rejected`. */
export interface EditOrchestration {type: 'edit_orchestration'; v: number; request_id: string; name: string; edit: GrantEdit}
/** The user opened a repository, container or session view: recent use, recorded per user on the host. */
export interface Visit {type: 'visit'; v: number; prefix: string; container?: string | null}
export type ClientMessage = Visit | GetViewSettings | SetViewSettings | NotificationVisibility | ResolveNotification | DismissNotification | GetActionView | GetBulkActions | RunBulkAction | RunMerge | GetActionState | DismissActions | ClearFinished | StopAction | AnswerQuestion | QuestionAttention | GetActionMenus | RunMenuItem | OpenAgentSession | CloseAgentSession | RestartAgentSession | EditOrchestration | ClientAuth | Subscribe | Unsubscribe | ContainerDetailsRequest | HostHistoryRequest | GetCardSettings | SetCardSettings | DraftUpdate

export interface ColumnHead {
    name: string
    header: string
}

export type LoadLevel = "ok" | "mid" | "hi"
/** What a measured context calls for: `optimize` is a cost and speed threshold, `pressure` a nearly full window. */
export type ContextUrgency = "normal" | "warning" | "optimize" | "pressure"
/** A session's prompt cache (`dashboard.prompt_cache`): warm, cooling (answer soon) or cold (lost). */
export type CacheState = "warm" | "cooling" | "cold"
/** The server's judgment of a measured context (see `CardContext` in protocol.py). The browser only shows it. */
export interface CardContext {
    context_tokens: number
    context_window: number | null
    context_percent: number | null
    context_urgency: ContextUrgency
    /** The word for the urgency, "Normal" included. */
    context_label: string
    /** Why it is not normal; null when normal. */
    context_reason: string | null
}

export type SyncTargetKind = "host" | "orchestrator" | "pr"
/** The terminal dashboard's SYNC column as facts (see `CardGit` in protocol.py). */
export interface CardGit {
    ahead: number | null
    behind: number | null
    /** The preferred sync target's kind; with `fallback` the host branch stands in for it. */
    target?: SyncTargetKind | null
    fallback?: boolean
    /** Committed-tree diff against the target: "+12 -3" or "clean". */
    diff?: string | null
    /** Sentence naming what is compared, e.g. "vs PR #7 head". */
    ref_label?: string | null
    /** False: the container works in the host's checkout, so it has no Git state of its own. */
    applicable?: boolean
    /** Tracked working-tree changes against HEAD: "+12 -3" or "clean"; null is unknown. */
    wt?: string | null
    /** The container lacks the target's commit: behind by an unknown number. */
    target_missing?: boolean
    /** Merging with the target would conflict: a prediction, nothing was merged. Null is unknown. */
    predicted_conflict?: boolean | null
    /** Files with conflicts open in the container right now; null is unknown. */
    unmerged?: number | null
    /** merge, rebase, cherry-pick or revert; "" when none is open, null when unknown. */
    in_progress?: string | null
}

/** A mount kind's state by time left, bucketed by the terminal MOUNT column's rule. */
export type MountLevel = "off" | "short" | "hour" | "hours" | "long" | "unbounded"
/** One mount kind; the server assigns the letter (the terminal formatter's rule). */
export interface CardMount {
    kind: string
    letter: string
    attached: boolean
    /** In the repository's configuration; null when that could not be read. */
    configured: boolean | null
    /** Null when off or unbounded; 0 once the deadline passed. */
    seconds_left: number | null
    level: MountLevel
    /** From the attached device itself; null when off or unreadable. */
    mode?: "ro" | "rw" | null
    /** False: a deadline is set but unreadable, so `seconds_left` and `level` say nothing. */
    expiry_known?: boolean
}
/** Deviations from the container's baseline (see `CardExceptions` in protocol.py). */
export interface CardExceptions {
    loose: boolean
    /** Null while strict, or loose with no expiry. */
    loose_seconds_left: number | null
    /** Every mount kind, off ones too, whenever the repo has any. */
    mounts: CardMount[]
    /** The container's own extra egress entries. */
    egress: string[]
    /** False: the extra egress label is unreadable, so `egress` is unknown, not empty. */
    egress_known?: boolean
    /** False: loose with an unreadable deadline, not without one. */
    loose_expiry_known?: boolean
    /** False: the container's devices were not read, so every `attached` is unknown, not off. */
    mounts_known?: boolean
    /** `configured`: not running, so this is what it will have when it starts. */
    mounts_access?: "live" | "configured"
}

/** What a session's observed model id names (see `CardRoute` in protocol.py); never proof of the backend. */
export interface CardRoute {
    /** `current_mapping`: a tier alias read through today's configuration, not what ran. */
    source: "native" | "route" | "current_mapping" | "unresolved"
    route: string | null
    profile: string | null
    /** A route JailBee ships: only these keys may be shortened for display. */
    builtin: boolean
}
/** One live session of a card (see `CardSession` in protocol.py). */
export interface CardSession {
    agent: string
    state: string
    activity_age_seconds: number | null
    state_age_seconds?: number | null
    session_id?: string | null
    /** Whether `session_id` may be opened; absent (a hand-built row) means unknown. */
    identity?: "unique" | "missing" | "ambiguous"
    latest_task?: string | null
    title?: string | null
    /** The agent gave no title: it is the first prompt or a generic label. */
    title_is_fallback?: boolean
    /** Only the "<Profile> session" label: identifies no work. */
    title_is_generic?: boolean
    context?: CardContext | null
    recent_idle?: boolean
    cache_state?: CacheState | null
    cache_age_seconds?: number | null
    /** The model id last observed in the transcript, verbatim. */
    model?: string | null
    route?: CardRoute | null
    profile?: string | null
    quota_account?: QuotaAccountKey | null
}

/** The container's most recently active session; `prefix`, `agent` and `session_id` open what `title` names. */
export interface CardLatestSession {
    prefix: string
    agent: string
    session_id: string
    title: string
    title_is_fallback: boolean
    title_is_generic: boolean
    /** False: ended. Null: the live agents could not be read. */
    live: boolean | null
    activity_age_seconds: number
}

export interface ContainerCardData {
    history?: HistorySample[]
    sessions: CardSession[]
    /** Null without trustworthy data, also while the newest session cannot be opened. */
    latest_session?: CardLatestSession | null
    context?: CardContext | null
    /** The position in `sessions` of the session `context` is read from; its cache state belongs beside it. */
    context_session?: number | null
    fresh_tokens?: number | null
    cache_read_tokens?: number | null
    cpu: {percent: number | null; limit_cores: number | null; load_level: LoadLevel}
    memory: {used_bytes: number | null; limit_bytes: number | null; load_level: LoadLevel}
    git: CardGit
    pr?: {number: number; state: "open" | "draft" | "merged" | "closed" | null; slug?: string | null} | null
    /** Actionable unread items: 0 is none, null unavailable. */
    inbox_unread?: number | null
    /** Unpublished PR and issue proposals together; null when either is unavailable. */
    outbox_pending?: number | null
    /** `conflict` is predicted, `unresolved` open now. Each kind at most once, the more pressing first. */
    warnings?: {kind: "unresolved" | "conflict" | "failed_job"; label: string}[]
    network?: "strict" | "loose" | null
    exceptions?: CardExceptions
}

export interface ContainerRow {
    new_session?: NewSessionOptions | null
    name: string
    short_name: string
    agent: string | null
    /** Age of a recently active idle session, independent of the compact cell width. */
    agent_recent_idle?: string | null
    /** Incus state: "Running", "Stopped", ... */
    state: string
    /** Opaque shared-action policy fingerprint, never used to authorize execution. */
    actions_key?: string
    /** Non-normal row phase from the dashboard core: booting, autostart, job, failed. */
    phase: string | null
    create_phase?: string | null
    cells: string[]
    card?: ContainerCardData
    depth: number
    orchestrator: boolean
    child_count: number
    active_child_count?: number
    /** Children with a session waiting for an answer; each child once. */
    waiting_child_count?: number
    /** Children with a session stopped by an error; each child once. */
    error_child_count?: number
    /** Running children whose agents could not all be read: a 0 above is then no answer. */
    unknown_child_count?: number
    child_states?: Record<string, number>
    /** The create, boot, autostart or destroy job in flight or failed (the terminal queue's job row).
     *  `kind` names which; `phase` as recorded; `error` one bounded line without host directories. */
    job?: {label: string; failed: boolean; identity?: string | null; kind?: string | null; phase?: string | null; error?: string | null} | null
    child: {
        orchestrator: string | null
        orchestrator_short_name: string
        state: string
        runner: string | null
    } | null
}

export interface RepoRow {
    prefix: string
    containers: ContainerRow[]
}

export type ContainerFilter = "all" | "running" | "active"

export interface ContainerFilterRows {
    visible: string[]
    context: string[]
    aggregate?: {hidden_repositories: number; quiet_containers: number; stopped: number}
}

export type HostLevel = "ok" | "warn" | "crit"

/** One figure of the host bar; `level` is classified by the server. */
export interface HostSegment {
    kind: "mem" | "swap" | "load" | "pool" | "root"
    label: string
    text: string
    short: string
    fraction: number | null
    level: HostLevel
    pool?: string | null
}

export interface HostStatus {
    segments: HostSegment[]
}

export interface QuotaWindow {name: string; used_percentage: number; resets_at: string}
export type QuotaAccountKey = [agent: string, account: string, group: string | null]
export interface QuotaRow {agent: string; account: string; display_label: string; group: string | null; repos: string[]; containers: string[]; observed_at: string; windows: QuotaWindow[]}

export interface FrontPageView {
    seq: number
    gathered_at: string
    /** Retained state: the service that gathers it is lost or failing. Nothing may be run from it. */
    stale: boolean
    /** Why the state is stale, in words; null while it is current. */
    stale_reason: string | null
    quota?: QuotaRow[]
    columns: ColumnHead[]
    repos: RepoRow[]
    repository_activity_order?: string[]
    /** Repository prefixes the user used, most recent first; unused ones are absent. */
    recent_repositories?: string[]
    /** Per repository, the container names the user used, most recent first. */
    recent_containers?: Record<string, string[]>
    filters?: Partial<Record<Exclude<ContainerFilter, "all">, ContainerFilterRows>>
    host?: HostStatus | null
}

export interface UploadSettings { enabled: boolean; max_file_mib: number; max_files: number; max_request_mib: number }

export interface ServerHello {
    type: "hello"
    v: number
    device_name: string
    build_id?: string | null
    uploads?: UploadSettings
    view_timeout_seconds?: number
}

export interface FrontPage {
    type: "front_page"
    v: number
    view: FrontPageView
}

export interface Status {
    type: "status"
    v: number
    message: string | null
}

/** The session's screen lock is on (#206): no data follows until `unlocked`. */
export interface Locked {
    type: "locked"
    v: number
}

/** The session was unlocked: data resumes on this connection. */
export interface Unlocked {
    type: "unlocked"
    v: number
}

/** Entries a followed transcript gained; never empty. */
export interface ChatAvailability {
    available: boolean
    code: string
    message: string
}

export interface MessageOutcome {
    code: string
    message: string
}

export interface FollowSubagent {
    agent_id: string
    agent_type: string
    description: string
    started_at: string
    status: 'running' | 'finished'
    ended_at?: string
}

export type ShellKind = 'background' | 'monitor' | 'foreground'
export type ShellOutcome = 'completed' | 'failed' | 'killed' | 'ended'

/** A shell the main agent runs, or finished this turn. */
export interface FollowShell {
    task_id: string
    call_id: string
    kind: ShellKind
    description: string
    command: string
    started_at: string
    status: 'running' | 'finished'
    ended_at?: string
    outcome?: ShellOutcome
    exit_code?: number
}

export interface TranscriptAppend {
    type: "append"
    v: number
    key: FollowKey
    entries: RenderedEntry[]
    offset: number
    chat?: ChatAvailability | null
    agent_state?: string | null
    context?: CardContext | null
    subagents?: FollowSubagent[]
    shells?: FollowShell[]
}

/** A subscription refused (unknown or hidden session): nothing follows. */
export interface SubscribeError {
    type: "subscribe_error"
    v: number
    key: FollowKey
    message: string
}

export type ServerMessage = ViewSettings | ViewSettingsError | DismissResult | ResolveResult | ClearFinishedResult | UserNotifications | ActionView | BulkActions | ActionOutput | ActionQuestions | QuestionResolved | QuestionRefused | ActionMenus | ActionAccepted | ActionStarted | ActionRejected | ActionState | ServerHello | FrontPage | Status | Locked | Unlocked | TranscriptAppend | SubscribeError | DraftState | DraftAck | ContainerDetails | ContainerDetailsError | HostHistory | HostHistoryError | CardSettings | CardSettingsError

/** One row of `GET /api/repos/{prefix}/sessions` (REST, not the WebSocket). */
export interface SessionSummary {
    live: boolean
    session_id: string
    agent: string
    title: string
    title_is_fallback?: boolean
    last_activity: string | null
    models: string[]
    /** The container the session was seen in; null when unattributed. */
    container: string | null
}

export interface SessionList {
    sessions: SessionSummary[]
}

/** One row of `GET /api/containers/{name}/sessions`. */
export interface ContainerSession {
    session_id: string
    agent: string
    live: boolean
    title: string
    title_is_fallback?: boolean
    last_activity: string | null
    models: string[]
}

/** What New session starts: the container's effective agent and the other agents its menu offers.
 * `resumable` names the session agents Resume reopens with the effective runner. */
export interface NewSessionOptions {
    effective: string | null
    agents: string[]
    resumable: string[]
}

export interface ContainerSessionList {
    container: string
    repo: string
    sessions: ContainerSession[]
    /** Offered only where the web policy allows `agent open`; on the live list only. */
    new_session?: NewSessionOptions | null
}

/** One server-side page from `GET /api/containers/{name}/sessions/history`. */
export interface ContainerSessionHistory extends ContainerSessionList {
    total: number
    limit: number
    offset: number
}

// ---- a session's transcript (REST now; the WebSocket's live appends reuse RenderedEntry) ----
// Every `html` / `input_html` field is rendered and sanitised by the server
// (raw HTML escaped, unsafe link schemes dropped): it is the only HTML
// the session view inserts.

interface RenderedBase {
    id: string
    timestamp: string | null
    /** Original assistant record id, shared across its rendered content blocks. */
    message_id?: string | null
}

export interface ImageRef {
    offset: number
    block: number
    media_type: string
    size: number
    digest: string
    nested?: number | null
}

export interface RenderedAnswer {
    number: string
    source: string | null
    value: string
    note: string | null
}

export interface RenderedUser extends RenderedBase {
    kind: "user"
    html: string
    /** Raw prompt text, only where the client reads it (latest prompt, live appends, attachments). */
    text?: string | null
    image?: ImageRef | null
    // With answers, html/pasted contain only the trailing free message (v57).
    answers?: RenderedAnswer[] | null
    /** Rendered HTML of each pasted block, split off `html` with its wrapper removed. */
    pasted?: string[] | null
    /** An agent's own wrapper text (`<command-name>`, `<system-reminder>`, ...). */
    meta: boolean
    /** What a meta record is ("Task notification", "Command: /model", "Shell: ls"). */
    label: string | null
    /** Content withheld by the Agent context setting; `entries/{id}` serves it. */
    expandable: boolean
}

/** `GET .../entries/{id}`: what the list leaves out (withheld meta content, thinking text, tool input). */
export interface EntryContent {
    id: string
    html: string
}

export interface RenderedQueued extends RenderedBase {
    kind: "queued"
    html: string
    text?: string | null
    answers?: RenderedAnswer[] | null
    pasted?: string[] | null
    /** Incremental settlement of an earlier queued bubble, never displayed. */
    removed: boolean
}

export interface RenderedCompaction extends RenderedBase {
    kind: "compaction"
    trigger: string | null
    pre_tokens: number | null
    post_tokens: number | null
}

export interface RenderedAssistant extends RenderedBase {
    kind: "assistant"
    html: string
    /** Raw answer text, only after the latest prompt and in live appends (question parsing). */
    text?: string | null
    model: string | null
}

export interface RenderedThinking extends RenderedBase {
    kind: "thinking"
    /** No text was stored; otherwise `entries/{id}` serves it on expand. */
    redacted: boolean
    model: string | null
}

export interface RenderedToolCall extends RenderedBase {
    kind: "tool_call"
    call_id: string
    name: string
    summary: string
    description?: string | null
    model: string | null
}

export interface RenderedToolResult extends RenderedBase {
    kind: "tool_result"
    call_id: string
    html: string
    truncated: boolean
    full_length: number
    is_error: boolean
    images?: ImageRef[]
}

export interface RenderedSubagent extends RenderedBase {
    kind: "subagent"
    call_id: string
    agent_id: string
    agent_type: string | null
    description: string | null
}

export type RenderedEntry =
    | RenderedUser
    | RenderedCompaction
    | RenderedQueued
    | RenderedAssistant
    | RenderedThinking
    | RenderedToolCall
    | RenderedToolResult
    | RenderedSubagent

/** A typed prompt anywhere in the session, for jumping before its page is loaded. */
export interface PromptRef {
    id: string
    text: string
}

/** `GET /api/repos/{prefix}/sessions/{agent}/{session_id}`: the tail, or an older page with `before`. */
export interface TranscriptView {
    session_id: string
    agent: string
    title: string
    title_is_fallback?: boolean
    last_activity: string | null
    models: string[]
    entries: RenderedEntry[]
    profile?: string | null
    agent_state?: string | null
    chat?: ChatAvailability
    /** Byte offset the entries were read to: where a live subscription resumes. */
    offset: number
    /** Cursor of the page's first entry; older entries exist while above zero. */
    start?: number
    /** Every typed prompt, oldest first; only on the tail page. */
    prompts?: PromptRef[]
    /** Live, but its agent has not written a transcript yet: the view is empty
     * and a subscription succeeds only once the transcript exists. */
    awaiting_transcript?: boolean
}
