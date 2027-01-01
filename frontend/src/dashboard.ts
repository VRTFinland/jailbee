// The one dashboard connection a tab holds while on any signed-in page: the
// front page's live state and the live transcript subscriptions. App.vue
// starts it on authenticated routes and stops it on public ones; views reach
// it with useDashboard().
import {effectScope, inject, reactive, shallowRef, watch, type InjectionKey} from "vue"
import {apiFetch, getToken, NO_LOGIN_TOKEN} from "./api"
import {defaultNotificationSettings, type NotificationSettings} from './browserNotifications'
import {actionNoticeKey, rowDismissal, type NotificationRow} from './actionNotifications'
import {blockRuns} from "./blockedRuns"
import {flatMenuItems} from "./components/ui/menuTree"
import {showUnavailable} from './menuFeedback'

export interface FileRoot {name: string; path: string | null; state: string}
import {
    PROTOCOL_VERSION,
    type ChatAvailability,
    type ActionView,
    type HostHistory,
    type HostHistoryError,
    type QuotaRow,
    type GrantEdit,
    type ActionMenuEntry,
    type ActionMenuItem,
    type QuickAction,
    type MenuSection,
    type BulkVerb,
    type RunBulkAction,
    type RunMerge,
    type ActionEntry,
    type PendingCommandQuestion,
    type QuestionAttention,
    type ContainerDetailsView,
    type CardSettings,
    type ViewSettings,
    type ClientMessage,
    type DraftKey,
    type FollowKey,
    type MetaMode,
    type FrontPageView,
    type RenderedEntry,
    type ServerMessage,
    type UploadSettings,
    type UserNotification,
    type ContainerRow,
} from "./protocol"
import type {SocketHandlers} from "./socket"

/** Containers whose details are kept while no view shows them. */
const IDLE_DETAILS = 8

interface DetailsEntry {
    value: ContainerDetailsView | null
    error?: string
    key: string
    requestedKey: string | null
    requestId: string | null
    timer: ReturnType<typeof setTimeout> | null
    listeners: Set<(details: ContainerDetailsView | null, error?: string) => void>
}

export interface SocketLike {
    start(): void
    stop(): void
    /** `false`: the message was not sent (closed or still connecting); anything else counts as sent. */
    send(message: ClientMessage): boolean | void
}

/** The answer to a run request whose page shows the refusal itself: the started run, or why it was refused. */
export type RunReply = {entryId: number} | {reason: string; cancelled?: boolean}

/** Session storage key of this tab's draft writer id. */
const DRAFT_WRITER_KEY = "jailbee:draft-writer"
/** Why changes are blocked, as `Dashboard.mutationsBlocked` says it. */
export const NOT_CONNECTED = "not connected to the server"
export const AWAITING_PAGE = "waiting for current state from the server"
/** What a refused user-initiated send tells the user (the notification list's "Action refused" row). */
export const NOT_CONNECTED_NOTICE = "Not connected to the server: nothing was sent. Try again once the connection is back."


export type SocketFactory = (handlers: SocketHandlers) => SocketLike

export interface ActionToast {entryId: number; label: string; kind: 'running' | 'done' | 'failed' | 'question' | 'message'; detail?: string; notice?: UserNotification; showOutput?: boolean}

function actionSucceeded(entry: ActionEntry): boolean {
    return entry.state === 'done' && !entry.status && !entry.error && !entry.refused
}

interface MemberResult {succeeded: number; failed: number; notRun: number; cancelled: boolean}

function memberResult(entry: ActionEntry): MemberResult {
    let succeeded = 0, failed = 0, notRun = 0
    for (const name of entry.batch_members?.length ? entry.batch_members : [entry.target]) {
        const progress = entry.member_progress?.[name]?.state
        if (progress === 'queued' || (!progress && entry.state === 'interrupted' && entry.started_at == null)) notRun++
        else if (progress === 'done' || (!progress && actionSucceeded(entry))) succeeded++
        else failed++
    }
    return {succeeded, failed, notRun, cancelled: entry.state === 'cancelled'}
}

function batchResult(members: readonly MemberResult[]): {kind: 'done' | 'failed'; detail: string} {
    const totals = members.reduce((sum, member) => ({
        succeeded: sum.succeeded + member.succeeded,
        failed: sum.failed + member.failed,
        notRun: sum.notRun + member.notRun,
    }), {succeeded: 0, failed: 0, notRun: 0})
    const {succeeded, failed, notRun} = totals
    const detail = [`${succeeded} succeeded`, ...(failed ? [`${failed} failed`] : []), ...(notRun ? [`${notRun} not run`] : [])].join(' · ')
    return {kind: failed || notRun ? 'failed' : 'done', detail}
}

/**
 * A run request the browser sent: `sent` until the server's first reply (`action_accepted`, or
 * `action_started` from a request kind that sends no acceptance), then `accepted`.
 * It hands the dialog off to the shared entry when that entry arrives. With no
 * reply after `STILL_WAITING_MS`, the dialog shows a neutral waiting message.
 */
type ActionPresentation = 'background' | 'output' | 'legacy'
export interface PendingAction {requestId: string; label: string; target: string; presentation?: ActionPresentation; entryId?: number; accepted?: boolean; waiting?: boolean}

/** How long a run request may go unacknowledged before the progress dialog says it is still waiting. */
export const STILL_WAITING_MS = 30_000
/** How long a question that opened by itself ignores key presses, so a keystroke
 *  meant for the table cannot answer it. Mirrors the dashboard core's
 *  `QUESTION_KEY_GUARD_SECONDS` (src/jailbee/dashboard/notifications.py). */
export const QUESTION_KEY_GUARD_MS = 500

export interface DashboardState {
    notifications: UserNotification[]
    /** The first authoritative replay arrived: what it held is history. */
    notificationsSynced: boolean
    commandQuestionsSynced: boolean
    notificationSettings: NotificationSettings | null
    notificationSettingsError: string | null
    notificationSettingsPending: boolean
    bulkActions: BulkVerb[]
    bulkActionsPending: boolean
    destroyConfirmation: {targets: string[]; itemId?: string} | null
    actionsDisabled: boolean
    actionMenus: Record<string, ActionMenuEntry[]>
    /** Each container's direct card actions, found by their `quick` key. */
    cardActions: Record<string, QuickAction[]>
    repositoryMenus: Record<string, ActionMenuEntry[]>
    globalActions: ActionMenuEntry[]
    ownRepositoryMenus: Record<string, ActionMenuEntry[]>
    ownSessionMenus: Record<string, ActionMenuEntry[]>
    /** Server descriptors for the item `section` paths of every menu above. */
    menuSections: MenuSection[]
    actionEntries: ActionEntry[]
    pendingActions: PendingAction[]
    pendingProgress: PendingAction | null
    toasts: ActionToast[]
    commandQuestions: PendingCommandQuestion[]
    activeQuestion: PendingCommandQuestion | null
    /** The active question opened by itself and still ignores key presses. */
    questionKeysGuarded: boolean
    /** The quick-settings menu is open at its notifications: set to open it there
     *  (the global Notifications action), cleared to close it. */
    notificationMenuOpen: boolean
    /** Notification rows (`seenKey`) this tab has shown in the menu: read, so the dot ignores them. */
    seenNotifications: string[]
    questionSending: boolean
    /** The last request the server refused, until dismissed in the notification list. */
    actionNotice: string | null
    /** Rows (`NotificationRow.key`) dismissed here whose removal the server has not confirmed: hidden at once, back if the request fails. */
    pendingDismiss: string[]
    dismissReasons: Record<string, string>
    clearingFinished: boolean
    activeAction: number | null
    expandedActions: Record<number, boolean>
    view: FrontPageView | null
    fileRoots: FileRoot[] | null
    status: string | null
    connected: boolean
    /** No page has arrived since the connection was last lost, so `view` is from before it. */
    awaitingPage: boolean
    outdated: boolean
    device: string
    uploads: UploadSettings | null
    viewSettings: ViewSettings | null
    viewSettingsError: string | null
    viewSettingsPending: boolean
    cardSettings: CardSettings | null
    cardSettingsError: string | null
    cardSettingsPending: boolean
}

export interface FollowHandlers {
    /** New entries, in transcript order. */
    onAppend(entries: RenderedEntry[], chat?: ChatAvailability | null, agentState?: string | null, context?: import('./protocol').CardContext | null, subagents?: import('./protocol').FollowSubagent[], shells?: import('./protocol').FollowShell[]): void
    /** The server refused the subscription; nothing more arrives. */
    onError?(message: string): void
}

export interface DraftHandlers {
    /** Another device's draft, or none stored (revision 0, empty: no clear), in the server's write order. */
    onDraft(content: string, revision: number): void
    /** The server settled this tab's write `clientRevision` (and every earlier one): stored at
     * `revision`, or `refused`; `stale` when refused for an outdated base (the stored copy follows). */
    onAck(clientRevision: number, refused: boolean, stale: boolean, revision: number): void
}

/** Every message-keyed draft of one session (its answer sessions), by message id. */
export interface SessionDraftHandlers {
    onDraft(messageId: string, content: string, revision: number): void
    onAck(messageId: string, clientRevision: number, refused: boolean, stale: boolean, revision: number): void
}

/** One agent session whose message-keyed drafts a view follows. */
export interface DraftSessionKey {prefix: string; agent: string; session_id: string}

interface Follow {
    key: FollowKey
    offset: number
    meta: MetaMode
    handlers: FollowHandlers
}

function keyId(key: FollowKey): string {
    return JSON.stringify([key.prefix, key.agent, key.session_id, key.subagent_id])
}

export function draftId(key: DraftKey): string {
    return JSON.stringify([key.prefix, key.agent, key.session_id, key.message_id])
}

function draftSessionId(key: DraftSessionKey): string {
    return JSON.stringify([key.prefix, key.agent, key.session_id])
}

/** A dashboard with nothing from the server in it. */
function emptyState(): DashboardState {
    return {
        notifications: [],
        notificationsSynced: false,
        commandQuestionsSynced: false,
        notificationSettings: null,
        notificationSettingsError: null,
        notificationSettingsPending: false,
        bulkActions: [],
        bulkActionsPending: false,
        destroyConfirmation: null,
        actionsDisabled: true,
        actionMenus: {},
        cardActions: {},
        repositoryMenus: {},
        globalActions: [],
        ownRepositoryMenus: {},
        ownSessionMenus: {},
        menuSections: [],
        actionEntries: [],
        pendingActions: [],
        pendingProgress: null,
        toasts: [],
        commandQuestions: [],
        activeQuestion: null,
        questionKeysGuarded: false,
        notificationMenuOpen: false,
        seenNotifications: [],
        questionSending: false,
        actionNotice: null,
        pendingDismiss: [],
        dismissReasons: {},
        clearingFinished: false,
        activeAction: null,
        expandedActions: {},
        view: null,
        fileRoots: null,
        status: null,
        connected: false,
        awaitingPage: false,
        outdated: false,
        device: "",
        uploads: null,
        viewSettings: null,
        viewSettingsError: null,
        viewSettingsPending: false,
        cardSettings: null,
        cardSettingsError: null,
        cardSettingsPending: false,
    }
}

/** Merge progress is replayable shared action metadata, never an English confirmation guess. */
export function mergeContainerLabel(state: DashboardState, target: string, entryId?: number): string | null {
    for (const entry of state.actionEntries ?? []) {
        if (entryId !== undefined && entry.entry_id !== entryId) continue
        if (entry.finished || entry.state !== 'running' || state.commandQuestions.some(q => q.entry_id === entry.entry_id)) continue
        const offset = entry.argv[0] === 'merge' ? 1 : entry.argv[0] === 'git' && entry.argv[1] === 'merge' ? 2 : 0
        if (!offset) continue
        const sources: string[] = []
        const targets = [...(entry.merge_targets ?? [])]
        for (let i = offset; i < entry.argv.length; i++) {
            const arg = entry.argv[i]!
            if (arg === '--into') { if (entry.argv[i + 1]) targets.push(entry.argv[++i]!); continue }
            if (arg.startsWith('--into=')) { targets.push(arg.slice(7)); continue }
            if (['-b', '--branch', '--config'].includes(arg)) { i++; continue }
            if (!arg.startsWith('-')) sources.push(arg)
        }
        if (!targets.length) continue
        const addressed = entry.target.split(', ')
        const repo = state.view?.repos.find(group => group.containers.some(row => addressed.includes(row.name)))
        if (repo && !repo.containers.some(row => row.name === target)) continue
        const names = sources.length ? sources : addressed
        if (!names.some(name => name === target || repo?.containers.some(row => row.name === target && row.short_name === name))) continue
        const labels = [...new Set(targets)].map(name => repo?.containers.find(row => row.name === name || row.short_name === name)?.short_name ?? name)
        return `Merging into ${labels.join(', ')}…`
    }
    return null
}

export function containerProgress(state: DashboardState, target: string, hasCreatePhase = false): string[] {
    if (!target) return []
    const pending = state.pendingActions.filter(action => action.target === target)
    const running = state.actionEntries.filter(entry => !entry.finished && entry.state === 'running')
    const matches = (action: PendingAction, entry: ActionEntry) => action.entryId === entry.entry_id || entry.request_id === action.requestId
    // The creation phase already describes a matching `new` command, but not other work.
    const covered = new Set(hasCreatePhase ? running.filter(entry => entry.target === target && entry.argv[0] === 'new') : [])
    const labels = pending.filter(action => ![...covered].some(entry => matches(action, entry))).map(action => action.label)
    for (const entry of running) {
        if (covered.has(entry) || pending.some(action => matches(action, entry))) continue
        const merge = mergeContainerLabel(state, target, entry.entry_id)
        if (merge) labels.push(merge)
        else if (entry.target === target) labels.push(entry.argv.join(' '))
    }
    return labels
}

export function busyContainer(state: DashboardState, target: string): string | null {
    if (!target) return null
    const merge = mergeContainerLabel(state, target)
    if (merge) return merge
    const pending = state.pendingActions?.find(action => action.target === target)
    if (pending) return pending.label
    const entry = state.actionEntries?.find(action => action.target === target && !action.finished && action.state === 'running')
    return entry ? entry.argv.join(' ') : null
}

export class Dashboard {
    readonly state = reactive<DashboardState>(emptyState())
    private rootsRequest: Promise<void> | null = null
    private rootsLoaded = false
    private rootsSignature = ""
    private rootsVersion = 0
    private rootsEpoch = 0
    private rootsAbort: AbortController | null = null
    private active = false
    private replayPending = false
    async loadFileRoots(): Promise<void> {
        if (!this.active || this.rootsLoaded) return
        if (this.rootsRequest) return this.rootsRequest
        const version = this.rootsVersion
        const epoch = this.rootsEpoch
        this.rootsAbort = new AbortController()
        this.rootsRequest = apiFetch<{containers: FileRoot[]}>("/api/files/roots", {signal: this.rootsAbort.signal})
            .then(result => {
                if (epoch !== this.rootsEpoch || !this.active) return
                this.state.fileRoots = result.containers
                this.rootsLoaded = true
            })
            .catch(() => {
                if (epoch !== this.rootsEpoch || !this.active) return
                this.state.fileRoots = null
                this.rootsLoaded = true
            })
            .finally(() => {
                if (epoch !== this.rootsEpoch || !this.active) return
                this.rootsRequest = null
                this.rootsAbort = null
                if (version !== this.rootsVersion) { this.rootsLoaded = false; void this.loadFileRoots() }
            })
        return this.rootsRequest
    }

    private clearBatch: {request: string; rows: string[]; entryIds: number[]; noticeKeys: string[]; jobTargets: string[]; jobIdentities: Record<string, string>} | null = null
    private readonly views = new Map<string, (reply: ActionView) => void>()
    private readonly hostHistories = new Map<string, (reply: HostHistory | HostHistoryError) => void>()
    private viewTimeoutSeconds = 0
    private bulkRequest: string | null = null
    private bulkTargets: string[] = []
    private actionSerial = 0
    private quotaRequest = 0
    private appliedQuotaRequest = 0
    private readonly actionRequests = new Set<string>()
    private readonly runReplies = new Map<string, (reply: RunReply) => void>()
    private readonly restartRequests = new Map<string, {accepted: boolean; entryId?: number; timer?: ReturnType<typeof setTimeout>}>()
    private readonly restartRuns = new Map<string, {container: string; sessionId?: string; requestId?: string; entryId?: number}>()
    private readonly actionRuns = new Set<number>()
    private readonly backgrounded = new Set<number>()
    private readonly backgroundRequests = new Set<string>()
    private readonly actionOpened = new Set<number>()
    private progressTimer: ReturnType<typeof setTimeout> | undefined
    private runningToastTimer: ReturnType<typeof setTimeout> | undefined
    private readonly actionPresentations = new Map<number, ActionPresentation>()
    // Each admitted member points to the same ordered batch. Its first ID is
    // the toast key even if a different member starts or appears first.
    private readonly actionBatches = new Map<number, readonly number[]>()
    // Finished rows can be archived while siblings still run. Keep counts, not private log output.
    private readonly batchMemberResults = new Map<number, MemberResult>()
    private readonly progressStarted = new Map<string, number>()
    private readonly progressTimes = new Map<number, number>()
    private readonly cancellingQuestions = new Set<string>()
    private readonly pendingTimers = new Map<string, ReturnType<typeof setTimeout>>()
    private readonly toastRequests = new Map<string, string>()
    private readonly toastEntries = new Map<number, string>()
    private socket: SocketLike | null = null
    private attention: Omit<QuestionAttention, 'type' | 'v'> | null = null
    private questionKeyGuard: ReturnType<typeof setTimeout> | undefined
    private automaticQuestionOnly = false
    private readonly firstCreationQuestions = new Set<number>()
    private readonly follows = new Map<string, Follow>()
    private readonly drafts = new Map<string, DraftHandlers>()
    private unkeptWriter: string | undefined
    private readonly sessionDrafts = new Map<string, SessionDraftHandlers>()
    private settingsSerial = 0
    private readonly pendingViewSettings = shallowRef<Pick<ViewSettings, 'columns' | 'sort_field' | 'sort_desc' | 'display_modes'> | null>(null)
    private readonly viewSettingsRequestPrefix = `view-settings-${Date.now()}-${Math.random()}-`
    private latestViewSettingsRequest: string | null = null
    private viewSettingsTimeout: ReturnType<typeof setTimeout> | null = null
    private pendingSettings: string | null = null
    private settingsTimeout: ReturnType<typeof setTimeout> | null = null
    private detailsSerial = 0
    private readonly details = new Map<string, DetailsEntry>()
    /** Dismiss request id -> the row it hides until the server answers. */
    private readonly dismissRows = new Map<string, string>()
    /** `dismiss_notification` requests in flight: request id to notice key. */
    private readonly noticeDismissals = new Map<string, string>()
    private readonly dismissedJobs = new Map<string, string | null>()
    /**
     * Rows whose dismissal the server accepted, kept hidden only until a list
     * shows them gone: an entry absent from `action_state`, a notice resolved
     * (or absent) in `notifications`. Notice keys are reused (a session's next
     * wait raises the same key unresolved), so a row kept hidden for good
     * would hide that next occurrence.
     */
    private readonly settledRows = new Set<string>()
    /** Whether `state.notifications` is a list the server sent on this connection. */
    private noticesListed = false
    private unauthorized: () => void = () => {}
    private setupMode: () => void = () => {}
    private lockChange: (locked: boolean | null) => void = () => {}
    /** The session is locked: a connection asks for nothing (the server refuses it) until `unlocked`. */
    private held = false
    /** This connection was made while held: its requests are still to be sent. */
    private requestsDue = false

    constructor(private readonly factory: SocketFactory) {
        // Detached: the menus follow the block for as long as the dashboard lives.
        effectScope(true).run(() => watch(() => this.mutationsBlocked, () => this.presentMenus(), {flush: "sync"}))
    }

    /** Where to go when the session is gone (App.vue sends the user to login). */
    onUnauthorized(handler: () => void): void {
        this.unauthorized = handler
    }

    /** Where to go when the server turns out to run setup mode (App.vue opens setup). */
    onSetupMode(handler: () => void): void {
        this.setupMode = handler
    }

    start(): void {
        if (this.socket !== null) return
        this.active = true
        this.socket = this.factory({
            onMessage: (message) => this.handle(message),
            onConnectionChange: (connected) => {
                this.state.connected = connected
                if (!connected) this.state.awaitingPage = this.state.view !== null
                if (connected && this.bulkTargets.length) this.getBulkActions(this.bulkTargets)
                if (connected && this.pendingVisit) this.visit(this.pendingVisit.prefix, this.pendingVisit.container)
                for (const entry of this.details.values()) {
                    if (!connected) {
                        if (entry.timer) clearTimeout(entry.timer)
                        entry.timer = null
                        entry.requestId = null
                        entry.requestedKey = null
                        entry.value = null
                        entry.error = "Details unavailable while disconnected"
                        for (const receive of entry.listeners) receive(null, entry.error)
                    }
                }
                if (!connected) {
                    this.replayPending = true
                    // An accepted restart recovers after reconnect (#228);
                    // any other run sent or accepted but not yet started may or may not run: the
                    // server's queue says which (a run that started has an entry of its own) (#226).
                    const survives = (pending: {requestId: string}) => !!this.restartRequests.get(pending.requestId)?.accepted
                    const unstarted = this.state.pendingActions.filter(pending => !survives(pending) && pending.entryId === undefined && this.actionRequests.has(pending.requestId) && !this.runReplies.has(pending.requestId))
                    if (unstarted.length) {
                        const labels = unstarted.map(pending => `“${pending.label}”`).join(', ')
                        this.state.actionNotice = `The connection dropped before ${labels} started; check the queue before trying again.`
                    }
                    for (const pending of [...this.state.pendingActions]) {
                        const restart = this.restartRequests.get(pending.requestId)
                        if (!restart?.accepted && pending.entryId === undefined) this.finishPending(pending.requestId)
                    }
                }
                this.scheduleRunningToast()
                // An answer in flight may not have arrived; the replayed questions say what is still open.
                this.state.questionSending = false
                // A request whose reply was in flight is lost with the socket; its caller hears so.
                if (!connected) {
                    for (const [id, settle] of this.runReplies) {
                        const restart = this.restartRequests.get(id)
                        if (restart?.accepted) {
                            restart.timer ??= setTimeout(() => settle({reason: "Restart status could not be recovered; check the container's sessions."}), 60_000)
                        } else settle({reason: "The connection dropped before the server answered; check the sessions list and try again."})
                    }
                }
                if (!connected) {
                    // Each stored receiver clears its own timeout, so the drop answers it once.
                    const pending = [...this.hostHistories]
                    this.hostHistories.clear()
                    for (const [request_id, receive] of pending) receive({type: 'host_history_error', v: PROTOCOL_VERSION, request_id, message: 'History unavailable while disconnected'})
                }
                if (!connected && this.state.viewSettingsPending) {
                    this.clearViewSettingsPending()
                    this.state.viewSettingsError = "View settings could not be saved: disconnected."
                }
                if (!connected && this.state.cardSettingsPending) {
                    this.clearSettingsPending()
                    this.state.cardSettingsError = "Panel settings could not be saved: disconnected."
                }
            },
            onUnauthorized: () => this.unauthorized(),
            onSetupMode: () => this.setupMode(),
            onOutdated: () => { this.state.outdated = true },
        })
        this.socket.start()
    }

    stop(): void {
        this.active = false
        for (const settle of [...this.runReplies.values()]) settle({reason: '', cancelled: true})
        for (const id of this.restartRequests.keys()) this.forgetRestartRequest(id)
        this.restartRuns.clear()
        this.actionRequests.clear()
        this.dropData()
        this.socket?.stop()
        this.socket = null
        // The next sign-in may see less: nothing of this one may outlive it.
        Object.assign(this.state, emptyState(), {outdated: this.state.outdated})
    }

    /** Forget what the server sent and cancel what was asking for more. */
    private dropData(): void {
        this.clearViewSettingsPending()
        this.state.notifications = []
        for (const timer of this.pendingTimers.values()) clearTimeout(timer)
        this.pendingTimers.clear()
        clearTimeout(this.progressTimer)
        this.progressTimer = undefined
        clearTimeout(this.runningToastTimer)
        this.runningToastTimer = undefined
        this.actionPresentations.clear()
        this.actionBatches.clear()
        this.batchMemberResults.clear()
        this.observerBatchFailureSeen.clear()
        this.actionRuns.clear()
        clearTimeout(this.questionKeyGuard)
        this.automaticQuestionOnly = false
        this.firstCreationQuestions.clear()
        this.state.pendingActions = []
        this.state.pendingProgress = null
        this.toastRequests.clear()
        this.toastEntries.clear()
        this.backgrounded.clear()
        this.backgroundRequests.clear()
        this.actionOpened.clear()
        this.progressStarted.clear()
        this.progressTimes.clear()
        this.toastStates.clear()
        this.noticeToastSeen.clear()
        this.state.toasts = []
        this.clearDismissals()
        this.state.notificationsSynced = false
        this.state.commandQuestionsSynced = false
        this.notificationSettingsEpoch++
        this.notificationSettingsLoad = null
        this.state.notificationSettings = null
        this.state.notificationSettingsError = null
        this.state.notificationSettingsPending = false
        this.rootsEpoch++
        this.rootsAbort?.abort()
        this.rootsAbort = null
        this.rootsRequest = null
        this.rootsLoaded = false
        this.rootsSignature = ""
        this.state.fileRoots = null
        this.clearSettingsPending()
        for (const entry of this.details.values()) {
            if (entry.timer) clearTimeout(entry.timer)
            entry.value = null
            entry.error = undefined
            entry.requestId = null
            entry.requestedKey = null
        }
    }

    /**
     * The session locked (#206): drop everything the server sent but keep the
     * socket, so the `unlocked` that follows (from any tab sharing the token)
     * arrives on it. The server sends nothing else meanwhile.
     */
    clear(): void {
        this.dropData()
        const {connected, device, uploads} = this.state
        Object.assign(this.state, emptyState(), {connected, device, uploads})
    }

    /** Ask for nothing while the lock screen shows; `unlocked` or `hold(false)` lifts it. */
    hold(on: boolean): void {
        this.held = on
        if (!on && this.requestsDue && this.state.connected) this.requestAll()
    }

    /** Whether this tab is connected but held at the lock screen. */
    get waitingAtLock(): boolean {
        return this.held && this.state.connected
    }

    /**
     * Called when the server says the session locked (true) or unlocked (false),
     * and with null for a connection made at the lock screen: the session may
     * have been unlocked while there was none to hear it on (#289).
     */
    onLockChange(handler: (locked: boolean | null) => void): void {
        this.lockChange = handler
    }

    /** Follow a transcript from `offset`; resubscribes after reconnects. Returns unfollow. */
    follow(key: FollowKey, offset: number, meta: MetaMode, handlers: FollowHandlers): () => void {
        const id = keyId(key)
        const entry: Follow = {key, offset, meta, handlers}
        this.follows.set(id, entry)
        if (this.state.connected) this.subscribe(entry)
        return () => {
            if (this.follows.get(id) !== entry) return
            this.follows.delete(id)
            if (this.state.connected) {
                this.socket?.send({type: "unsubscribe", v: PROTOCOL_VERSION, key})
            }
        }
    }

    /** Hear a shared draft's changes from other devices and the server's acks of this tab's writes. */
    watchDraft(key: DraftKey, handlers: DraftHandlers): () => void {
        const id = draftId(key)
        this.drafts.set(id, handlers)
        return () => { if (this.drafts.get(id) === handlers) this.drafts.delete(id) }
    }

    /** Hear every message-keyed draft of a session (and acks of this tab's writes to them). */
    watchSessionDrafts(session: DraftSessionKey, handlers: SessionDraftHandlers): () => void {
        const id = draftSessionId(session)
        this.sessionDrafts.set(id, handlers)
        return () => { if (this.sessionDrafts.get(id) === handlers) this.sessionDrafts.delete(id) }
    }

    /** This tab's id as a draft writer, kept over its reloads, so its own write stored on a
     * connection that dropped before the ack never makes its next write stale. */
    private draftWriter(): string {
        try {
            const kept = sessionStorage.getItem(DRAFT_WRITER_KEY)
            if (kept) return kept
            const made = crypto.randomUUID()
            sessionStorage.setItem(DRAFT_WRITER_KEY, made)
            return made
        } catch {
            return this.unkeptWriter ??= crypto.randomUUID()
        }
    }

    /** Send this tab's draft write, based on the stored draft at server revision `baseRevision`
     * (0: none known); false when not connected (the caller keeps it and retries). */
    sendDraft(key: DraftKey, content: string, clientRevision: number, baseRevision: number): boolean {
        if (!this.socket || !this.state.connected) return false
        return this.socket.send({type: "draft_update", v: PROTOCOL_VERSION, key, content, client_revision: clientRevision, base_revision: baseRevision, writer: this.draftWriter()}) !== false
    }

    refreshQuota(complete?: (error: string | null) => void): () => void {
        const request = ++this.quotaRequest
        let active = true
        let cancel: () => void = () => {}
        let stop: () => void = () => {}
        const finish = (error: string | null) => {
            if (!active) return
            active = false
            cancel(); stop()
            complete?.(error)
        }
        stop = watch(() => this.state.connected, connected => {
            if (!connected) finish('Quota unavailable while disconnected')
        }, {flush: 'sync'})
        cancel = this.actionView('quota', undefined, reply => {
            if (!active) return
            if (!reply.error && this.state.view && request > this.appliedQuotaRequest) {
                // A missing row is authoritative too: an earlier reply cannot bring it back.
                this.appliedQuotaRequest = request
                const previous = this.state.view.quota ?? []
                this.state.view.quota = (reply.rows as unknown as QuotaRow[]).map(row => {
                    const newer = previous.find(known => known.agent === row.agent && known.account === row.account && known.group === row.group && Date.parse(known.observed_at) > Date.parse(row.observed_at))
                    // Retain a newer reading, never older account memberships from a previous scope.
                    return newer ? {...row, observed_at: newer.observed_at, windows: newer.windows} : row
                })
            }
            finish(reply.error)
        })
        if (!active) cancel()
        return () => { active = false; cancel(); stop() }
    }

    actionView(view: 'accounts' | 'egress' | 'orchestration' | 'outbox' | 'mounts' | 'quota', name: string | undefined, receive: (reply: ActionView) => void, options: {dialog_id?: string; intent?: string; key?: [string, string, number | null, number | null] | null; value?: string} = {}): () => void {
        const request_id = `view-${++this.actionSerial}`
        const fail = (reason: string) => receive({type: 'action_view', v: PROTOCOL_VERSION, request_id, rows: [], add: null, error: reason})
        if (!this.socket || !this.state.connected || !this.viewTimeoutSeconds) {
            fail('View unavailable while disconnected')
            return () => {}
        }
        const timeout = setTimeout(() => { this.views.delete(request_id); fail('View request timed out; refresh to retry') }, this.viewTimeoutSeconds * 1000)
        this.views.set(request_id, reply => { clearTimeout(timeout); receive(reply) })
        this.socket.send({type: 'get_action_view', v: PROTOCOL_VERSION, request_id, view, ...(name ? {name} : {}), ...options})
        return () => { clearTimeout(timeout); this.views.delete(request_id) }
    }

    /** One host history request (#271); the returned function drops its reply. */
    hostHistory(metric: string, receive: (reply: HostHistory | HostHistoryError) => void, pool?: string): () => void {
        const request_id = `history-${++this.actionSerial}`
        const fail = (message: string) => receive({type: 'host_history_error', v: PROTOCOL_VERSION, request_id, message})
        if (!this.socket || !this.state.connected || !this.viewTimeoutSeconds) {
            fail('History unavailable while disconnected')
            return () => {}
        }
        const timeout = setTimeout(() => { this.hostHistories.delete(request_id); fail('History request timed out') }, this.viewTimeoutSeconds * 1000)
        this.hostHistories.set(request_id, reply => { clearTimeout(timeout); receive(reply) })
        this.socket.send({type: 'host_history', v: PROTOCOL_VERSION, request_id, metric, ...(pool ? {pool} : {})})
        return () => { clearTimeout(timeout); this.hostHistories.delete(request_id) }
    }

    /** Record a refusal and show it on every activation, including repeated identical refusals. */
    reportActionNotice(reason: string): void {
        this.state.actionNotice = reason
        showUnavailable(reason)
    }

    /**
     * Why nothing may be changed now, in words; null while changes are allowed.
     *
     * The last known state stays readable, but only a page that says it is
     * current lifts this: an open connection alone proves nothing. The server
     * refuses stale runs itself; this tells the user before they try. Before
     * the first page there is no known state on screen, so nothing to act on.
     */
    get mutationsBlocked(): string | null {
        const {connected, awaitingPage, view} = this.state
        if (!connected) return NOT_CONNECTED
        if (awaitingPage) return AWAITING_PAGE
        return view?.stale ? view.stale_reason ?? AWAITING_PAGE : null
    }

    /** Why the state on screen is only the last known one; null while it is current or there is none. */
    get staleReason(): string | null {
        return this.state.view === null ? null : this.mutationsBlocked
    }

    /** The refusal of a run now, or null when it may be sent. */
    runRefusal(): string | null {
        const blocked = this.mutationsBlocked
        return blocked === null ? null : blocked === NOT_CONNECTED ? NOT_CONNECTED_NOTICE : `Nothing was sent: ${blocked}.`
    }

    /** Say why a run is refused now; false when it may be sent. */
    refuseRun(): boolean {
        const refusal = this.runRefusal()
        if (refusal !== null) this.reportActionNotice(refusal)
        return refusal !== null
    }

    /** Close every run in the menus while changes are blocked, with the reason, and give them back after. */
    private presentMenus(): void {
        const reason = this.mutationsBlocked
        const state = this.state
        const all = <T extends ActionMenuEntry>(menus: Record<string, T[]>) =>
            Object.fromEntries(Object.entries(menus).map(([name, entries]) => [name, blockRuns(entries, reason)]))
        state.actionMenus = all(state.actionMenus)
        state.cardActions = all(state.cardActions)
        state.repositoryMenus = all(state.repositoryMenus)
        state.ownRepositoryMenus = all(state.ownRepositoryMenus)
        state.ownSessionMenus = all(state.ownSessionMenus)
        state.globalActions = blockRuns(state.globalActions, reason)
    }

    /** What was offered for a container or repository goes with it: a page without it is the current scope. */
    private dropOutOfScope(containers: ReadonlySet<string>, repositories: ReadonlySet<string>): void {
        const state = this.state
        if (state.destroyConfirmation?.targets.some(name => !containers.has(name))) state.destroyConfirmation = null
        let dropped = false
        const keep = <T>(menus: Record<string, T>, has: (key: string) => boolean): Record<string, T> => {
            const kept = Object.entries(menus).filter(([key]) => has(key))
            if (kept.length === Object.keys(menus).length) return menus
            dropped = true
            return Object.fromEntries(kept)
        }
        const container = (name: string) => containers.has(name)
        const repository = (prefix: string) => repositories.has(prefix)
        state.actionMenus = keep(state.actionMenus, container)
        state.cardActions = keep(state.cardActions, container)
        state.repositoryMenus = keep(state.repositoryMenus, repository)
        state.ownRepositoryMenus = keep(state.ownRepositoryMenus, repository)
        state.ownSessionMenus = keep(state.ownSessionMenus, key => key.startsWith("repo:") ? repository(key.slice(5)) : container(key))
        // The server pushes menus only when they change: a row that a gather
        // merely missed would come back without them.
        if (dropped) this.requestMenus()
    }

    /** A send the user asked for: refused with a visible notice rather than lost while the socket is down. */
    private sendUserRequest(message: ClientMessage): boolean {
        if (this.socket && this.socket.send(message) !== false) return true
        this.reportActionNotice(NOT_CONNECTED_NOTICE)
        return false
    }

    /**
     * New session (no `sessionId`) or Resume in `container`; resolves with the run's entry or the refusal.
     *
     * The caller shows a refusal itself, so it never becomes the global action
     * notice. A reply that does not arrive (a dropped connection, or none within
     * 6 s) settles as a refusal; a late reply is then ignored.
     */
    openAgentSession(container: string, agent: string | null, sessionId: string | null): Promise<RunReply> {
        return this.requestRun("agent-session", "check the sessions list and try again.", request_id => ({
            type: "open_agent_session", v: PROTOCOL_VERSION, request_id, container,
            ...(agent ? {agent} : {}), ...(sessionId ? {session_id: sessionId} : {}),
        }), undefined, {label: sessionId ? 'Resume session' : 'Open session', target: container, presentation: 'background'})
    }

    /**
     * One orchestration editor change; resolves with the run's entry or the refusal, as `openAgentSession`.
     * The run joins the shared action queue like a menu item; the editor shows a refusal itself.
     * A slow server is not a refusal: after 6 s `onSlow` is called instead and the request stays
     * open, so a late `action_started` or refusal still resolves the promise (a disconnect refuses it).
     */
    editOrchestration(name: string, edit: GrantEdit, onSlow?: () => void): Promise<RunReply> {
        return this.requestRun("orchestration", "try again.", request_id => ({
            type: "edit_orchestration", v: PROTOCOL_VERSION, request_id, name, edit,
        }), onSlow, {label: "Edit orchestration", target: name})
    }

    /**
     * Close the live session `sessionId` of `container` (`jailbee agent close`); resolves with the run's
     * entry or the refusal, as `openAgentSession`. The caller has asked the user first.
     */
    restartAgentSession(container: string, sessionId: string, choose = false): Promise<RunReply> {
        return this.requestRun("agent-restart", "check the session and try again.", request_id => {
            this.restartRequests.set(request_id, {accepted: false})
            const run = this.restartRuns.get(this.restartKey(container, sessionId))
            if (run) run.requestId = request_id
            return {type: "restart_agent_session", v: PROTOCOL_VERSION, request_id, container, session_id: sessionId, choose}
        }, undefined, {label: 'Restart session', target: container, presentation: 'background'}, true)
    }

    private restartKey(container: string, sessionId?: string): string {
        return JSON.stringify([container, sessionId ?? null])
    }

    /** An unresolved container picker overlaps any session; known sessions only overlap themselves. */
    beginRestart(container: string, sessionId?: string): boolean {
        const matches = (other?: string) => !sessionId || !other || sessionId === other
        const run = [...this.restartRuns.values()].find(r => r.container === container && matches(r.sessionId))
        const entry = this.state.actionEntries.find(e => !e.finished && e.target === container && e.argv[0] === 'agent' && e.argv[1] === 'restart' && matches(e.argv[3]))
        if (run || entry) {
            const entryId = run?.entryId ?? entry?.entry_id
            const question = this.state.commandQuestions.find(q => q.entry_id === entryId)
            const pending = this.state.pendingActions.find(p => run?.requestId !== undefined && p.requestId === run.requestId || entryId !== undefined && p.entryId === entryId)
            if (question) this.openQuestion(question)
            else if (pending) this.state.pendingProgress = pending
            else if (entryId !== undefined) this.openToast(entryId)
            else this.reportActionNotice('A session action is already running.')
            return false
        }
        this.restartRuns.set(this.restartKey(container, sessionId), {container, sessionId})
        return true
    }

    finishRestart(container: string, sessionId?: string): void { this.restartRuns.delete(this.restartKey(container, sessionId)) }

    closeAgentSession(container: string, sessionId: string): Promise<RunReply> {
        return this.requestRun("agent-session", "check the session and try again.", request_id => ({
            type: "close_agent_session", v: PROTOCOL_VERSION, request_id, container, session_id: sessionId,
        }), undefined, {label: 'Close session', target: container, presentation: 'background'})
    }

    /**
     * Send one run request whose caller shows the refusal itself; resolves with the run's entry or the refusal.
     * After 6 s without a reply, the wait settles with a reason; a sent action may still run.
     * With `onSlow`, the caller is told instead and the request stays registered until a reply or disconnect.
     * Acknowledged requests use the shared pending state instead of the six-second timer.
     */
    private requestRun(prefix: string, retryAdvice: string, message: (request_id: string) => ClientMessage, onSlow?: () => void, pending?: {label: string; target: string; presentation?: ActionPresentation}, acknowledged = false): Promise<RunReply> {
        const refusal = this.runRefusal()
        if (refusal !== null) return Promise.resolve({reason: refusal})
        const request_id = `${prefix}-${crypto.randomUUID()}`
        if (pending) {
            this.startPending(request_id, pending.label, pending.target, pending.presentation)
            this.toastRequests.set(request_id, pending.label)
        }
        return new Promise(resolve => {
            const timeout = acknowledged ? undefined : setTimeout(() => {
                if (onSlow) onSlow()
                else settle({reason: prefix === 'action' ? 'The action may still be running. Check its status before trying again.' : `The server did not answer in time (request timed out); ${retryAdvice}`})
            }, 6000)
            const settle = (reply: RunReply) => {
                clearTimeout(timeout)
                if (!("reason" in reply && reply.cancelled)) this.forgetRestartRequest(request_id)
                this.runReplies.delete(request_id)
                // Settled as refused: a late refusal must not become the global notice.
                if ("reason" in reply && !reply.cancelled) { this.actionRequests.delete(request_id); this.finishPending(request_id) }
                resolve(reply)
            }
            this.runReplies.set(request_id, settle)
            const sent = this.socket !== null && this.socket.send(message(request_id)) !== false
            if (sent) this.actionRequests.add(request_id)
            else settle({reason: NOT_CONNECTED_NOTICE})
        })
    }

    /** Track a background mutation even when its action is not in the cached menus. */
    runMenuItemTracked(item_id: string, action: {label: string; target: string; restart?: boolean}): Promise<RunReply> {
        return this.requestRun('action', 'check the action and try again.', request_id => {
            if (action.restart) {
                this.restartRequests.set(request_id, {accepted: false})
                const run = this.restartRuns.get(this.restartKey(action.target))
                if (run) run.requestId = request_id
            }
            return {type: 'run_menu_item', v: PROTOCOL_VERSION, request_id, item_id}
        }, undefined, {label: action.label, target: action.target, presentation: 'background'}, action.restart)
    }

    runMenuItem(item_id: string): void {
        if (this.refuseRun()) return
        const item = this.containerItem(item_id)
        if (item?.icon === 'destroy' && item.target) {
            this.state.destroyConfirmation = {targets: [item.target], itemId: item_id}
            return
        }
        this.sendMenuItem(item_id)
    }

    /** A container's menu leaf, or a card action no menu lists. */
    private containerItem(item_id: string): ActionMenuItem | undefined {
        return [...Object.values(this.state.actionMenus).flatMap(flatMenuItems), ...Object.values(this.state.cardActions).flat()]
            .find(item => item.id === item_id)
    }

    private sendMenuItem(item_id: string): void {
        if (this.refuseRun()) return
        const request_id = `action-${crypto.randomUUID()}`
        this.actionRequests.add(request_id)
        const item = this.containerItem(item_id)
            ?? [...Object.values(this.state.repositoryMenus), this.state.globalActions].flatMap(flatMenuItems).find(item => item.id === item_id)
        const pending = item && this.startPending(request_id, item.label, item.target ?? '', item.output ? 'output' : 'background')
        if (item) this.toastRequests.set(request_id, item.label)
        if (!this.sendUserRequest({type: "run_menu_item", v: PROTOCOL_VERSION, request_id, item_id})) {
            this.actionRequests.delete(request_id)
            this.progressStarted.delete(request_id)
            this.toastRequests.delete(request_id)
            this.finishPending(request_id)
        } else if (pending?.presentation === 'output') {
            this.state.pendingProgress = pending
            this.state.notificationMenuOpen = false
        }
    }

    private startPending(requestId: string, label: string, target: string, presentation: ActionPresentation = 'legacy'): PendingAction {
        const pending = reactive<PendingAction>({requestId, label, target, presentation})
        this.state.pendingActions.push(pending)
        this.progressStarted.set(requestId, Date.now())
        this.scheduleProgress()
        // Not an error: the server answers every run request; this only says it has not yet.
        this.pendingTimers.set(requestId, setTimeout(() => {
            this.pendingTimers.delete(requestId)
            const current = this.state.pendingActions.find(p => p.requestId === requestId)
            if (current && !current.accepted) current.waiting = true
        }, STILL_WAITING_MS))
        return pending
    }

    /** The server's first reply to a run request: it is accepted, no longer waiting. */
    private acceptPending(requestId: string): void {
        const restart = this.restartRequests.get(requestId)
        if (restart) restart.accepted = true
        const pending = this.state.pendingActions.find(p => p.requestId === requestId)
        if (!pending) return
        pending.accepted = true
        pending.waiting = false
        clearTimeout(this.pendingTimers.get(requestId))
        this.pendingTimers.delete(requestId)
    }

    private finishPending(requestId: string): void {
        const pending = this.state.pendingProgress
        if (pending?.requestId === requestId && pending.entryId !== undefined && this.state.actionEntries.some(e => e.entry_id === pending.entryId)) {
            this.showProgress(pending.entryId)
        }
        const timer = this.pendingTimers.get(requestId)
        if (timer) clearTimeout(timer)
        this.pendingTimers.delete(requestId)
        this.state.pendingActions = this.state.pendingActions.filter(p => p.requestId !== requestId)
        if (this.state.pendingProgress?.requestId === requestId) this.state.pendingProgress = null
        this.scheduleProgress()
    }

    private forgetRestartRequest(requestId: string): void {
        clearTimeout(this.restartRequests.get(requestId)?.timer)
        this.restartRequests.delete(requestId)
    }

    getBulkActions(targets: string[]): void {
        this.bulkTargets = [...targets]
        const request_id = `bulk-menu-${++this.actionSerial}`
        this.bulkRequest = request_id
        this.state.bulkActionsPending = true
        this.socket?.send({type: 'get_bulk_actions', v: PROTOCOL_VERSION, request_id, targets})
    }

    runBulkAction(verb: string, targets: string[]): void {
        if (this.refuseRun()) return
        if (verb === 'destroy') {
            this.state.destroyConfirmation = {targets: [...targets]}
            return
        }
        this.sendBulkAction(verb, targets)
    }

    /** The bulk entry for `verb` among the actions offered for the current marks. */
    bulkAction(verb: string): BulkVerb | undefined {
        return this.state.bulkActions.find(action => action.verb === verb)
    }

    /** The HTTP create form closes as soon as the state service admits its command. */
    trackCreation(entryId: number, started: number): void {
        if (!this.active || this.held) return
        this.actionRuns.add(entryId)
        this.actionPresentations.set(entryId, 'background')
        this.toastEntries.set(entryId, 'Create container')
        this.progressTimes.set(entryId, started)
        if (!this.state.actionEntries.find(entry => entry.entry_id === entryId)?.finished) {
            this.firstCreationQuestions.add(entryId)
            this.offerCreationQuestion(entryId)
        }
        this.reportActionFinishes()
    }

    private offerCreationQuestion(entryId: number): void {
        const question = this.state.commandQuestions.find(q => q.entry_id === entryId)
        if (!question || !this.firstCreationQuestions.delete(entryId)) return
        const attention = this.attention
        if (this.state.activeQuestion || this.state.activeAction !== null
            || this.state.pendingProgress || !attention || attention.suspended || !attention.on_top
            || (attention.overlay === 'other' && attention.top_surface !== 'new-container')) return
        this.openQuestion(question, {guarded: true})
    }

    /** Merge `sources` into `targets`; the CLI's own confirmation arrives as a command question. */
    runMerge(sources: string[], targets: string[]): void {
        const request_id = `merge-${crypto.randomUUID()}`
        const label = this.bulkAction('merge')?.label ?? 'Merge'
        this.sendTracked({type: 'run_merge', v: PROTOCOL_VERSION, request_id, sources: [...sources], targets: [...targets]},
            label, `${sources.join(', ')} into ${targets.join(', ')}`, 'background')
    }

    private sendBulkAction(verb: string, targets: string[]): void {
        const request_id = `bulk-${crypto.randomUUID()}`
        const label = this.bulkAction(verb)?.label ?? verb
        this.sendTracked({type: 'run_bulk_action', v: PROTOCOL_VERSION, request_id, verb, targets}, label, `${targets.length} containers`, 'background')
    }

    /** A user request whose reply starts an action: progress and toast until it does. */
    private sendTracked(message: RunBulkAction | RunMerge, label: string, target: string, presentation: ActionPresentation): void {
        if (this.refuseRun()) return
        const request_id = message.request_id
        this.actionRequests.add(request_id)
        this.startPending(request_id, label, target, presentation)
        this.toastRequests.set(request_id, label)
        if (!this.sendUserRequest(message)) {
            this.actionRequests.delete(request_id)
            this.toastRequests.delete(request_id)
            this.progressStarted.delete(request_id)
            this.finishPending(request_id)
        }
    }

    finishDestroyConfirmation(confirmed: boolean): void {
        const pending = this.state.destroyConfirmation
        // The question stays: it can be answered once the state is current again.
        if (confirmed && pending && this.refuseRun()) return
        this.state.destroyConfirmation = null
        if (!confirmed || !pending) return
        if (pending.itemId) this.sendMenuItem(pending.itemId)
        else this.sendBulkAction('destroy', pending.targets)
    }

    backgroundAction(): void {
        const active = this.state.actionEntries.find(entry => entry.entry_id === this.state.activeAction)
        if (active) for (const entry of this.state.actionEntries) {
            if (!entry.finished && (entry === active || (active.batch_id != null && entry.batch_id === active.batch_id))) {
                this.backgrounded.add(entry.entry_id)
                this.actionOpened.add(entry.entry_id)
            }
        }
        if (this.state.activeQuestion) this.answerQuestion('later')
        this.state.activeAction = null
        const pending = this.state.pendingProgress
        if (pending) this.backgroundRequests.add(pending.requestId)
        this.state.pendingProgress = null
        this.questionAttention({suspended: document.hidden, on_top: true, overlay: 'none'})
        this.scheduleRunningToast()
        this.scheduleProgress()
    }

    private notificationSettingsEpoch = 0
    private notificationSettingsLoad: Promise<void> | null = null

    loadNotificationSettings(): Promise<void> {
        if (this.state.notificationSettings) return Promise.resolve()
        if (getToken() === NO_LOGIN_TOKEN) {
            // Preferences belong to a stored login; the no-login session has none to read.
            this.state.notificationSettingsError = 'Notification settings are unavailable on a server running without login.'
            return Promise.resolve()
        }
        if (this.notificationSettingsLoad) return this.notificationSettingsLoad
        const epoch = this.notificationSettingsEpoch
        this.notificationSettingsLoad = apiFetch<NotificationSettings>('/api/session/notifications')
            .then(value => {
                if (epoch !== this.notificationSettingsEpoch) return
                this.state.notificationSettings = value
                this.state.notificationSettingsError = null
            })
            .catch(() => {
                if (epoch === this.notificationSettingsEpoch) this.state.notificationSettingsError = 'Notification settings unavailable. A logged-in device is required.'
            })
            .finally(() => { if (epoch === this.notificationSettingsEpoch) this.notificationSettingsLoad = null })
        return this.notificationSettingsLoad
    }

    async saveNotificationSettings(value: NotificationSettings): Promise<void> {
        if (this.state.notificationSettingsPending) return
        const epoch = this.notificationSettingsEpoch
        this.state.notificationSettingsPending = true
        this.state.notificationSettingsError = null
        try {
            const saved = await apiFetch<NotificationSettings>('/api/session/notifications', {method: 'PUT', body: JSON.stringify(value)})
            if (epoch === this.notificationSettingsEpoch) this.state.notificationSettings = saved
        } catch {
            if (epoch === this.notificationSettingsEpoch) this.state.notificationSettingsError = 'Notification settings could not be saved. Please try again.'
        } finally {
            if (epoch === this.notificationSettingsEpoch) this.state.notificationSettingsPending = false
        }
    }

    notificationVisibility(visible: boolean): void {
        this.socket?.send({type: 'notification_visibility', v: PROTOCOL_VERSION, visible})
    }

    /** Hide a row until its dismissal is settled. */
    private hideRow(row: string): void {
        if (!this.state.pendingDismiss.includes(row)) this.state.pendingDismiss.push(row)
    }

    private restoreRow(row: string): void {
        this.settledRows.delete(row)
        this.state.pendingDismiss = this.state.pendingDismiss.filter(key => key !== row)
    }

    /** The server accepted this row's dismissal: unhide it once the lists agree. */
    private settleRow(row: string): void {
        if (!this.state.pendingDismiss.includes(row)) return
        this.settledRows.add(row)
        this.pruneSettled()
    }

    /** Unhide settled rows the latest lists no longer show; a stale list keeps them hidden. */
    private pruneSettled(): void {
        for (const row of [...this.settledRows]) {
            if (row.startsWith('entry:')) {
                const id = Number(row.slice('entry:'.length))
                if (!this.state.actionEntries.some(entry => entry.entry_id === id)) this.restoreRow(row)
            } else if (row.startsWith('notice:') && this.noticesListed) {
                const key = row.slice('notice:'.length)
                const notice = this.state.notifications.find(candidate => candidate.key === key)
                if (notice?.resolved) this.restoreRow(row)
                // An entry's own notice may be listed only after its dismissal: absent
                // counts as gone once the entry itself has left the action list.
                else if (!notice && !this.state.actionEntries.some(entry => actionNoticeKey(entry.entry_id) === key)) this.restoreRow(row)
            } else this.settledRows.delete(row)
        }
    }

    private clearDismissals(): void {
        this.failClear('Disconnected; retry clearing finished')
        this.dismissRows.clear()
        this.noticeDismissals.clear()
        this.dismissedJobs.clear()
        this.settledRows.clear()
        this.state.pendingDismiss = []
    }

    clearFinished(entryIds: number[], noticeKeys: string[], jobTargets: string[]): void {
        if (this.clearBatch) return
        const request = `clear-${++this.actionSerial}`
        const rows = [...entryIds.map(id => `entry:${id}`), ...noticeKeys.map(key => `notice:${key}`), ...jobTargets.map(target => `job:${target}`)]
        if (!rows.length) return
        this.state.dismissReasons = Object.fromEntries(Object.entries(this.state.dismissReasons).filter(([key]) => !rows.includes(key)))
        this.state.pendingDismiss = [...new Set([...this.state.pendingDismiss, ...rows])]
        this.state.clearingFinished = true
        const jobIdentities: Record<string, string> = {}
        for (const target of jobTargets) {
            const job = this.state.view?.repos.flatMap(repo => repo.containers).find(container => container.name === target)?.job
            this.dismissedJobs.set(target, job?.identity ?? null)
            jobIdentities[target] = job?.identity ?? ''
        }
        this.clearBatch = {request, rows, entryIds, noticeKeys, jobTargets, jobIdentities}
        if (!this.sendUserRequest({type: 'clear_finished', v: PROTOCOL_VERSION, request_id: request, entry_ids: entryIds, notice_keys: noticeKeys, job_targets: jobTargets, job_identities: jobIdentities})) {
            this.failClear('Disconnected; retry clearing finished')
        }
    }

    private failClear(reason: string): void {
        if (!this.clearBatch) return
        for (const row of this.clearBatch.rows) this.state.dismissReasons[row] = reason
        this.state.pendingDismiss = this.state.pendingDismiss.filter(row => !this.clearBatch?.rows.includes(row))
        this.clearBatch = null
        this.state.clearingFinished = false
    }

    resolveNotification(key: string): void {
        const row = `notice:${key}`
        const request_id = `resolve-${++this.actionSerial}`
        this.hideRow(row)
        this.dismissRows.set(request_id, row)
        if (!this.sendUserRequest({type: 'resolve_notification', v: PROTOCOL_VERSION, request_id, key})) {
            this.dismissRows.delete(request_id)
            this.restoreRow(row)
        }
    }

    /** A row's X (the #239 dismiss model): the service archives a pending question or
     *  wait, acknowledges a failure or resolves the rest. The row stays listed: it moves
     *  to the archive when the service publishes; a refusal shows as the action notice. */
    dismissNotification(key: string): void {
        const request_id = `dismiss-notice-${++this.actionSerial}`
        if (this.sendUserRequest({type: 'dismiss_notification', v: PROTOCOL_VERSION, request_id, key})) this.noticeDismissals.set(request_id, key)
    }

    /** A notification row's X: the one dismissal every surface (menu row, action log) uses. */
    dismissRow(row: NotificationRow): void {
        const dismissal = rowDismissal(row)
        if (dismissal?.kind === 'notice') this.dismissNotification(dismissal.key)
        else if (dismissal?.kind === 'entry') this.dismissActions(dismissal.entryId)
        else if (dismissal?.kind === 'refusal') this.state.actionNotice = null
        else if (dismissal?.kind === 'job') this.runMenuItem(dismissal.itemId)
    }

    /** Open the quick-settings menu at its notifications (the old notification panel's entry points). */
    openNotifications(): void {
        this.state.notificationMenuOpen = true
    }

    dismissSessionQuestions(prefix: string, agent: string, session: string, sources: string[]): void {
        for (const notice of this.state.notifications) {
            if (notice.type === 'questions' && !notice.resolved && notice.prefix === prefix
                && notice.agent === agent && notice.session === session && notice.source && sources.includes(notice.source)) {
                this.resolveNotification(notice.key)
            }
        }
    }

    dismissActions(entry_id?: number): void {
        const request_id = `dismiss-${++this.actionSerial}`
        this.actionRequests.add(request_id)
        if (entry_id !== undefined) {
            this.hideRow(`entry:${entry_id}`)
            this.dismissRows.set(request_id, `entry:${entry_id}`)
            // The entry's own notice is resolved only on the server's next gather: hide it with the entry.
            // It may not have been listed yet, and a timeout of this paired row says nothing on its own.
            this.hideRow(`notice:${actionNoticeKey(entry_id)}`)
        }
        if (!this.sendUserRequest({type: 'dismiss_actions', v: PROTOCOL_VERSION, request_id, ...(entry_id === undefined ? {} : {entry_id})}) && entry_id !== undefined) {
            this.dismissRows.delete(request_id)
            this.restoreEntryRows(entry_id)
        }
    }

    /** Ask the server to stop a running entry's command; it then finishes as interrupted. A refusal shows as the action notice. */
    stopAction(entry_id: number): void {
        const request_id = `stop-${++this.actionSerial}`
        this.actionRequests.add(request_id)
        this.sendUserRequest({type: 'stop_action', v: PROTOCOL_VERSION, request_id, entry_id})
    }

    /** An entry's row and its own notice's row come back together. */
    private restoreEntryRows(entry_id: number): void {
        this.restoreRow(`entry:${entry_id}`)
        this.restoreRow(`notice:${actionNoticeKey(entry_id)}`)
    }

    actionOrigin(entry: ActionEntry): string {
        if (this.actionRuns.has(entry.entry_id)) return 'this browser'
        if (entry.transport === 'none') return 'Terminal dashboard'
        return entry.origin || 'Terminal dashboard'
    }

    questionAttention(attention: Omit<QuestionAttention, 'type' | 'v'>): void {
        // Disconnected updates coalesce: only the latest state matters.
        this.attention = attention
        if (this.state.connected) this.sendQuestionAttention()
    }

    private sendQuestionAttention(): void {
        if (!this.socket || !this.attention) return
        this.socket.send({type: 'question_attention', v: PROTOCOL_VERSION, ...this.attention})
    }

    /** Show `question`. `guarded`: it opened by itself (not from the queue), so it
     *  ignores key presses for `QUESTION_KEY_GUARD_MS`; clicks and taps are never guarded. */
    openQuestion(question: PendingCommandQuestion, {guarded = false}: {guarded?: boolean} = {}): void {
        clearTimeout(this.questionKeyGuard)
        this.state.questionKeysGuarded = guarded
        if (guarded) this.questionKeyGuard = setTimeout(() => { this.state.questionKeysGuarded = false }, QUESTION_KEY_GUARD_MS)
        this.automaticQuestionOnly = guarded && this.state.activeAction !== question.entry_id
        this.state.activeQuestion = question
        this.state.pendingProgress = null
        if (this.actionPresentations.get(question.entry_id) === 'background') {
            this.dismissToast(this.actionBatches.get(question.entry_id)?.[0] ?? question.entry_id)
        }
        this.showProgress(question.entry_id)
        this.state.questionSending = false
    }

    answerQuestion(disposition: 'answer' | 'cancel' | 'later', value?: boolean | string | string[]): void {
        const question = this.state.activeQuestion
        if (!question) return
        const message: ClientMessage = {type: 'answer_question', v: PROTOCOL_VERSION, entry_id: question.entry_id, question_id: question.question_id, disposition, value}
        if (disposition === 'later') {
            // Later only closes the dialog here; the question stays open on the server either way.
            this.socket?.send(message)
            this.state.activeQuestion = null
            this.state.activeAction = null
        } else if (disposition === 'cancel') {
            this.cancellingQuestions.add(`${question.entry_id}:${question.question_id}`)
            this.sendUserRequest(message)
            this.state.activeQuestion = null
            this.state.activeAction = null
        } else if (this.sendUserRequest(message)) {
            this.state.questionSending = true
        }
        this.scheduleRunningToast()
    }

    /**
     * What invalidates the fetched part of a container's details (uptime, base
     * image, mode): its lifecycle, job and relations, never its live card or
     * resource samples, which change on every gather and are shown from the
     * front page's row instead (`ContainerView`).
     */
    private detailsKey(name: string, rows?: Map<string, ContainerRow>): string {
        const row = rows ? rows.get(name) : this.state.view?.repos.flatMap(repo => repo.containers).find(item => item.name === name)
        if (!row) return "null"
        return JSON.stringify([row.name, row.state, row.phase, row.agent, row.job?.identity ?? row.job?.label ?? null,
            row.orchestrator, row.child_count, row.child?.orchestrator ?? null, row.child?.state ?? null])
    }

    /**
     * Keep at most `IDLE_DETAILS` containers' details nobody shows (a view opened
     * from a card's popup finds them at once); drop the least recently opened.
     */
    private forgetDetails(): void {
        const idle = [...this.details].filter(([, entry]) => !entry.listeners.size && !entry.requestId)
        for (const [name, entry] of idle.slice(0, Math.max(0, idle.length - IDLE_DETAILS))) {
            if (entry.timer) clearTimeout(entry.timer)
            this.details.delete(name)
        }
    }

    private refreshDetails(name: string): void {
        const entry = this.details.get(name)
        if (!entry || !entry.listeners.size || entry.requestId || !this.socket || !this.state.connected || this.held) return
        const requestId = `details-${++this.detailsSerial}`
        entry.requestId = requestId
        entry.requestedKey = entry.key
        entry.timer = setTimeout(() => this.finishDetails(requestId, null, "Details request timed out"), 6000)
        this.socket.send({type: "container_details", v: PROTOCOL_VERSION, request_id: requestId, name})
    }

    private finishDetails(requestId: string, value: ContainerDetailsView | null, error?: string): void {
        for (const [name, entry] of this.details) {
            if (entry.requestId !== requestId) continue
            if (entry.timer) clearTimeout(entry.timer)
            entry.timer = null
            entry.requestId = null
            if (entry.key !== entry.requestedKey && !value) { this.refreshDetails(name); this.forgetDetails(); return }
            entry.value = value
            entry.error = error
            for (const receive of entry.listeners) receive(value, error)
            if (entry.key !== entry.requestedKey) this.refreshDetails(name)
            this.forgetDetails()
            return
        }
    }

    /** Subscribe to shared details; closing one consumer never cancels another. */
    containerDetails(name: string, receive: (details: ContainerDetailsView | null, error?: string) => void): () => void {
        let entry = this.details.get(name)
        if (entry) {
            this.details.delete(name)  // most recently opened last
            this.details.set(name, entry)
        } else {
            entry = {value: null, key: this.detailsKey(name), requestedKey: null, requestId: null, timer: null, listeners: new Set()}
            this.details.set(name, entry)
        }
        entry.listeners.add(receive)
        if (!this.socket || !this.state.connected) receive(null, "Details unavailable while disconnected")
        else if (entry.value || entry.error) receive(entry.value, entry.error)
        if (entry.requestedKey !== entry.key || !entry.value) this.refreshDetails(name)
        return () => {
            entry.listeners.delete(receive)
            this.forgetDetails()
        }
    }

    get effectiveDisplayModes() {
        return (this.pendingViewSettings.value ?? this.state.viewSettings)?.display_modes
    }

    /** Change columns without discarding a sort still awaiting acknowledgement. */
    saveViewColumns(columns: string[]): void {
        const settings = this.pendingViewSettings.value ?? this.state.viewSettings
        if (settings) this.saveViewSettings(columns, settings.sort_field, settings.sort_desc)
    }

    hideViewColumn(name: string): void {
        const settings = this.pendingViewSettings.value ?? this.state.viewSettings
        if (settings && name !== 'name') this.saveViewColumns(settings.columns.filter(column => column !== name))
    }

    insertViewColumn(after: string, name: string): void {
        const settings = this.pendingViewSettings.value ?? this.state.viewSettings
        if (!settings || settings.columns.includes(name) || !this.state.viewSettings?.fields.some(field => field.name === name)) return
        const index = settings.columns.indexOf(after)
        if (index < 0) return
        const columns = [...settings.columns]
        columns.splice(index + 1, 0, name)
        this.saveViewColumns(columns)
    }

    moveViewColumn(source: string, target: string, side: 'before' | 'after'): void {
        const settings = this.pendingViewSettings.value ?? this.state.viewSettings
        if (!settings || source === 'name' || source === target || !settings.columns.includes(source)) return
        const columns = settings.columns.filter(column => column !== source)
        const index = columns.indexOf(target)
        const insertAt = index + Number(side === 'after')
        if (index < 0 || insertAt < 1) return
        columns.splice(insertAt, 0, source)
        if (columns.some((column, i) => column !== settings.columns[i])) this.saveViewColumns(columns)
    }

    /** Sort by a header, reversing repeated clicks even before the server replies. */
    sortViewBy(name: string): void {
        const field = this.state.viewSettings?.fields.find(field => field.name === name)
        const settings = this.pendingViewSettings.value ?? this.state.viewSettings
        if (!field?.sortable || !settings) return
        this.saveViewSettings(settings.columns, name, settings.sort_field === name ? !settings.sort_desc : field.sort_desc_first)
    }

    sortViewDirection(name: string, desc: boolean): void {
        const settings = this.pendingViewSettings.value ?? this.state.viewSettings
        if (!settings || !this.state.viewSettings?.fields.some(field => field.name === name && field.sortable)) return
        this.saveViewSettings(settings.columns, name, desc)
    }

    saveColumnDisplay(name: string, mode: import('./protocol').DisplayMode): void {
        const settings = this.pendingViewSettings.value ?? this.state.viewSettings
        if (!settings) return
        const display = {...settings.display_modes, [name]: mode}
        this.saveViewSettings(settings.columns, settings.sort_field, settings.sort_desc, display)
    }

    /** Saves shared list settings. Newer writes supersede older acknowledgements. */
    saveViewSettings(columns: string[], sort_field: string | null, sort_desc: boolean,
        display_modes = (this.pendingViewSettings.value ?? this.state.viewSettings)?.display_modes): void {
        if (!this.socket || !this.state.connected) {
            this.state.viewSettingsError = "View settings unavailable while disconnected."
            return
        }
        this.clearViewSettingsPending()
        this.state.viewSettingsError = null
        const request_id = `${this.viewSettingsRequestPrefix}${++this.settingsSerial}`
        this.latestViewSettingsRequest = request_id
        this.pendingViewSettings.value = {columns, sort_field, sort_desc, display_modes}
        this.state.viewSettingsPending = true
        this.viewSettingsTimeout = setTimeout(() => {
            this.clearViewSettingsPending()
            this.state.viewSettingsError = "View settings request timed out. Reconnect to check the saved value."
        }, 6000)
        if (!this.socket.send({type: "set_view_settings", v: PROTOCOL_VERSION, columns, sort_field, sort_desc, ...(display_modes && {display_modes}), request_id})) {
            this.clearViewSettingsPending()
            this.state.viewSettingsError = "View settings unavailable while disconnected."
        }
    }

    private clearViewSettingsPending(): void {
        if (this.viewSettingsTimeout !== null) clearTimeout(this.viewSettingsTimeout)
        this.viewSettingsTimeout = null
        this.pendingViewSettings.value = null
        this.state.viewSettingsPending = false
    }

    /** Saves the panel's fields; null restores the defaults. */
    savePanelFields(popup: string[] | null): void {
        if (!this.socket || !this.state.connected) {
            this.state.cardSettingsError = "Panel settings unavailable while disconnected."
            return
        }
        this.state.cardSettingsError = null
        this.state.cardSettingsPending = true
        const request_id = `settings-${Date.now()}-${++this.settingsSerial}-${Math.random()}`
        this.pendingSettings = request_id
        this.settingsTimeout = setTimeout(() => {
            this.clearSettingsPending()
            this.state.cardSettingsError = "Panel settings request timed out. Reconnect to check the saved value."
        }, 6000)
        this.socket.send({type: "set_card_settings", v: PROTOCOL_VERSION, request_id, popup})
    }

    private clearSettingsPending(): void {
        if (this.settingsTimeout !== null) clearTimeout(this.settingsTimeout)
        this.settingsTimeout = null
        this.pendingSettings = null
        this.state.cardSettingsPending = false
    }

    private subscribe(entry: Follow): void {
        this.socket?.send({
            type: "subscribe",
            v: PROTOCOL_VERSION,
            key: entry.key,
            offset: entry.offset,
            meta: entry.meta,
        })
    }

    private pendingVisit: {prefix: string; container: string | null} | null = null

    /** Record use of repository ``prefix`` (or its ``container``) for the
     * recent-use menu order, on the host for this user. A visit made while
     * disconnected waits, the latest only, for the connection to come back. */
    visit(prefix: string, container: string | null = null): void {
        const sent = !!this.socket && this.state.connected
            && this.socket.send({type: 'visit', v: PROTOCOL_VERSION, prefix, container}) !== false
        this.pendingVisit = sent ? null : {prefix, container}
    }

    private nextNoticeToastId = -1
    private readonly toastStates = new Map<number, string>()
    private menuContext: string | null = null

    setMenuContext(name: string | null): void {
        if (this.menuContext === name) return
        this.menuContext = name
        if (this.state.connected && !this.held) this.requestMenus()
    }

    private requestMenus(): void {
        this.socket?.send({type: 'get_action_menus', v: PROTOCOL_VERSION, context_container: this.menuContext})
    }

    private toastRoute: {name: unknown; params: Readonly<Record<string, unknown>>} = {name: undefined, params: {}}

    setToastRoute(route: {name: unknown; params: Readonly<Record<string, unknown>>}): void {
        this.toastRoute = route
        this.updateToasts()
    }

    /**
     * Whether the list of notifications is on screen. Toast suppression, the
     * command-question overlay report and App's route and toast watchers read
     * this and nothing else, so only this getter names the hosting surface.
     */
    get notificationListOpen(): boolean {
        // The quick-settings menu at its notifications (#239); the menu keeps this current.
        return this.state.notificationMenuOpen
    }

    private actionFeedbackOpen(entry: ActionEntry): boolean {
        return this.notificationListOpen || this.state.activeAction === entry.entry_id || this.state.activeQuestion?.entry_id === entry.entry_id
    }

    private suppressActionToast(entry: ActionEntry): boolean {
        if (this.actionFeedbackOpen(entry)) return true
        const route = this.toastRoute
        const repo = this.state.view?.repos.find(repo => repo.prefix === entry.target)
        return (route.name === 'container' && route.params.name === entry.target)
            || (route.name === 'repo' && !!repo && route.params.prefix === repo.prefix)
            || (route.name === 'front' && entry.target === 'Host')
    }

    private readonly noticeToastSeen = new Set<string>()
    private readonly observerBatchFailureSeen = new Set<number>()

    addNotificationToast(notice: UserNotification, label: string): void {
        if (!(this.state.notificationSettings ?? defaultNotificationSettings()).toast_types.includes(notice.type)) return
        if (this.noticeToastSeen.has(notice.key)) return
        this.noticeToastSeen.add(notice.key)
        if ([...this.actionRuns].some(id => actionNoticeKey(id) === notice.key)) return
        const batchId = this.state.actionEntries.find(entry => entry.batch_id != null && actionNoticeKey(entry.entry_id) === notice.key)?.batch_id
        // The initiator gets the aggregate; an observer gets normal failure
        // attention once per batch. All other results remain in the shared queue.
        if (batchId != null) {
            if (notice.type !== 'action_failed' || this.observerBatchFailureSeen.has(batchId)) return
            this.observerBatchFailureSeen.add(batchId)
        }
        if (this.state.toasts.length >= 3) this.dismissToast(this.state.toasts[0]!.entryId)
        const entryId = this.nextNoticeToastId--
        const kind = notice.type === 'questions' || notice.type === 'waiting' ? 'question' : notice.type === 'action_failed' ? 'failed' : notice.type === 'agent' ? 'message' : 'done'
        this.state.toasts.push({entryId, label, kind, notice})
    }

    dismissToast(entryId: number): void {
        this.state.toasts = this.state.toasts.filter(toast => toast.entryId !== entryId)
    }

    actionLabel(entryId: number): string | undefined { return this.toastEntries.get(entryId) }

    openToast(entryId: number): void {
        const available = (id: number) => !this.state.pendingDismiss.includes(`entry:${id}`)
            && this.state.actionEntries.some(entry => entry.entry_id === id)
        const target = available(entryId) ? entryId : this.actionBatches.get(entryId)?.find(available)
        this.showProgress(target ?? entryId)
        this.state.notificationMenuOpen = false
        this.automaticQuestionOnly = false
        this.dismissToast(entryId)
    }

    private actionFeedbackGroups(): Map<number, ActionEntry[]> {
        const groups = new Map<number, ActionEntry[]>()
        const legacyBatches = new Map<number, number>()
        for (const entry of this.state.actionEntries) {
            const tracked = this.actionBatches.get(entry.entry_id)
            let id = tracked?.[0] ?? entry.entry_id
            if (!tracked && entry.batch_id != null) {
                id = legacyBatches.get(entry.batch_id) ?? id
                legacyBatches.set(entry.batch_id, id)
            }
            const group = groups.get(id)
            if (group) group.push(entry)
            else groups.set(id, [entry])
        }
        return groups
    }

    private updateToasts(): void {
        for (const [id, batch] of this.actionFeedbackGroups()) {
            const expected = this.actionBatches.get(id)
            let result: ReturnType<typeof batchResult> | undefined
            if (expected) {
                if (['done', 'failed', 'cancelled'].includes(this.toastStates.get(id) ?? '')) continue
                for (const entry of batch) if (entry.finished) this.batchMemberResults.set(entry.entry_id, memberResult(entry))
                const results = expected.flatMap(member => this.batchMemberResults.get(member) ?? [])
                if (results.length !== expected.length) continue
                for (const member of expected) this.batchMemberResults.delete(member)
                if (results.every(member => member.cancelled)) {
                    this.toastStates.set(id, 'cancelled')
                    this.dismissToast(id)
                    continue
                }
                const targetCount = results.reduce((sum, member) => sum + member.succeeded + member.failed + member.notRun, 0)
                if (targetCount > 1) result = batchResult(results)
            } else if (batch.some(member => !member.finished)) continue
            const background = this.actionPresentations.get(id) === 'background'
            const legacyShowOutput = !background && batch.some(member => this.backgrounded.has(member.entry_id))
            const showOutput = background || legacyShowOutput
            const label = this.toastEntries.get(id) ?? (showOutput ? batch[0]!.argv.join(' ') : undefined)
            if (!label) continue
            if (!expected && batch.every(member => member.state === 'cancelled')) { this.dismissToast(id); continue }
            const kind = result?.kind ?? (batch.every(actionSucceeded) ? 'done' : 'failed')
            const toast = this.state.toasts.find(item => item.entryId === id)
            const previousKind = this.toastStates.get(id)
            this.toastStates.set(id, kind)
            const allowed = legacyShowOutput || (this.state.notificationSettings ?? defaultNotificationSettings()).toast_types.includes(kind === 'done' ? 'action_succeeded' : 'action_failed')
            const suppressed = batch.some(member => legacyShowOutput ? this.state.activeAction === member.entry_id
                : toast?.kind === 'running' ? this.actionFeedbackOpen(member) : this.suppressActionToast(member))
            if (!allowed || suppressed) {
                // Consume this state even while suppressed: closing the drawer is not news.
                if (toast) this.dismissToast(id)
                continue
            }
            if (!toast && (previousKind === kind || (!expected && this.noticeToastSeen.has(actionNoticeKey(id))))) continue
            if (toast) {
                toast.kind = kind
                if (result) toast.detail = result.detail
            } else {
                this.pushActionToast({entryId: id, label, kind, ...(result ? {detail: result.detail} : {}), ...(showOutput ? {showOutput} : {})})
            }
        }
    }

    private reportActionFinishes(): void {
        this.updateToasts()
        this.scheduleRunningToast()
        this.scheduleProgress()
    }

    /** Only actions correlated to this tab's request may show running feedback. */
    private scheduleRunningToast(): void {
        clearTimeout(this.runningToastTimer)
        this.runningToastTimer = undefined
        if (!this.active || this.held || !this.state.connected || this.replayPending) return
        let next = Infinity
        for (const [id, batch] of this.actionFeedbackGroups()) {
            if (this.actionPresentations.get(id) !== 'background' || this.toastStates.has(id)
                || !batch.some(entry => !entry.finished && entry.state === 'running')
                || batch.some(entry => this.state.activeAction === entry.entry_id
                    || this.state.commandQuestions.some(question => question.entry_id === entry.entry_id))) continue
            const due = (this.progressTimes.get(id) ?? Date.now()) + 1000 - Date.now()
            if (due > 0) { next = Math.min(next, due); continue }
            const label = this.toastEntries.get(id)
            if (!label) continue
            this.toastStates.set(id, 'running')
            this.pushActionToast({entryId: id, label, kind: 'running', showOutput: true})
        }
        if (next !== Infinity) this.runningToastTimer = setTimeout(() => this.scheduleRunningToast(), next)
    }

    private pushActionToast(toast: ActionToast): void {
        if (this.state.toasts.length >= 3) {
            const oldest = this.state.toasts.find(item => item.kind === 'done') ?? this.state.toasts[0]!
            this.dismissToast(oldest.entryId)
        }
        this.state.toasts.push(toast)
    }

    private scheduleProgress(): void {
        clearTimeout(this.progressTimer)
        this.progressTimer = undefined
        if (!this.active || this.held || this.state.activeAction !== null || this.state.activeQuestion || this.state.pendingProgress) return
        const entry = this.state.actionEntries.find(item => this.actionRuns.has(item.entry_id) && !this.actionPresentations.has(item.entry_id) && !item.finished && !this.actionOpened.has(item.entry_id))
        const pending = this.state.pendingActions.find(item => item.presentation === 'legacy' && !this.backgroundRequests.has(item.requestId) && !this.state.actionEntries.some(entry => entry.entry_id === item.entryId))
        if (!entry && !pending) return
        const start = entry ? this.progressTimes.get(entry.entry_id) : this.progressStarted.get(pending!.requestId)
        this.progressTimer = setTimeout(() => {
            this.progressTimer = undefined
            if (this.state.activeAction !== null || this.state.activeQuestion || this.state.pendingProgress) return
            if (entry) this.showProgress(entry.entry_id)
            else if (pending) this.state.pendingProgress = pending
            this.state.notificationMenuOpen = false
        }, Math.max(0, 1000 - (Date.now() - (start ?? Date.now()))))
    }

    private clearQuestion(): void {
        const id = this.state.activeQuestion?.entry_id
        if (this.automaticQuestionOnly && id !== undefined && this.state.activeAction === id
            && this.actionPresentations.get(id) === 'background') this.state.activeAction = null
        this.automaticQuestionOnly = false
        this.state.activeQuestion = null
        this.state.questionSending = false
    }

    private showProgress(id: number): void {
        const chosen = this.state.actionEntries.find(entry => entry.entry_id === id)
        for (const entry of this.state.actionEntries) {
            if (entry.entry_id === id || (chosen?.batch_id != null && chosen.batch_id === entry.batch_id)) this.actionOpened.add(entry.entry_id)
        }
        this.state.activeAction = id
        this.state.expandedActions[id] = true
    }

    /** What a fresh connection asks for: after `hello`, and after an unlock on the same one. */
    private resync(): void {
        this.state.notifications = []
        this.noticesListed = false
        this.requestsDue = this.held
        if (!this.held) this.requestAll()
    }

    private requestAll(): void {
        this.requestsDue = false
        // A dropped socket may have lost the request or its reply. Replay it with the
        // same correlation id; the server treats an already-removed row as settled.
        for (const [request_id, row] of this.dismissRows) {
            if (row.startsWith('entry:')) this.socket?.send({type: 'dismiss_actions', v: PROTOCOL_VERSION, request_id, entry_id: Number(row.slice(6))})
            else if (row.startsWith('notice:')) this.socket?.send({type: 'resolve_notification', v: PROTOCOL_VERSION, request_id, key: row.slice(7)})
        }
        if (this.clearBatch) {
            const {request, entryIds, noticeKeys, jobTargets, jobIdentities} = this.clearBatch
            this.socket?.send({type: 'clear_finished', v: PROTOCOL_VERSION, request_id: request, entry_ids: entryIds, notice_keys: noticeKeys, job_targets: jobTargets, job_identities: jobIdentities})
        }
        this.rootsVersion++
        this.rootsLoaded = false
        void this.loadFileRoots()
        // Only an accepted socket proves the token; a revoked one gets no hello.
        void this.loadNotificationSettings()
        this.sendQuestionAttention()
        this.socket?.send({type: "get_view_settings", v: PROTOCOL_VERSION})
        this.socket?.send({type: "get_card_settings", v: PROTOCOL_VERSION})
        this.requestMenus()
        for (const name of this.details.keys()) this.refreshDetails(name)
        for (const entry of this.follows.values()) this.subscribe(entry)
    }

    private handle(message: ServerMessage): void {
        if (!this.active) return
        switch (message.type) {
            case 'notifications':
                this.state.notifications = message.entries
                this.state.notificationsSynced = true
                this.noticesListed = true
                this.pruneSettled()
                break
            case 'host_history':
            case 'host_history_error': {
                const receive = this.hostHistories.get(message.request_id)
                this.hostHistories.delete(message.request_id)
                receive?.(message)
                break
            }
            case 'action_view': {
                const receive = this.views.get(message.request_id)
                this.views.delete(message.request_id)
                if (message.editor && 'started' in message.editor) {
                    const started = (message.editor as unknown as {started: {entry_id: number}[]}).started
                    for (const run of started) this.actionRuns.add(run.entry_id)
                }
                receive?.(message)
                break
            }
            case 'action_questions': {
                this.state.commandQuestions = message.questions
                this.state.commandQuestionsSynced = true
                // A queued question is not running work, even if it is not shown now.
                for (const {entry_id} of message.questions) {
                    const id = this.actionBatches.get(entry_id)?.[0] ?? entry_id
                    if (this.state.toasts.some(toast => toast.entryId === id && toast.kind === 'running')) this.dismissToast(id)
                }
                const active = this.state.activeQuestion
                if (active) {
                    const current = message.questions.find(q => q.entry_id === active.entry_id && q.question_id === active.question_id)
                    // A replay can confirm that a resolution was missed during disconnect.
                    if (current) this.state.activeQuestion = current
                    else this.clearQuestion()
                }
                const question = message.questions.find(q => q.show_now && !this.cancellingQuestions.has(`${q.entry_id}:${q.question_id}`)
                    && (this.actionPresentations.get(q.entry_id) !== 'background'
                        || (!this.state.pendingProgress && (this.state.activeAction === null || this.state.activeAction === q.entry_id))))
                if (question && !this.state.activeQuestion) this.openQuestion(question, {guarded: true})
                for (const id of this.firstCreationQuestions) this.offerCreationQuestion(id)
                this.reportActionFinishes()
                break
            }
            case 'question_resolved':
                this.cancellingQuestions.delete(`${message.entry_id}:${message.question_id}`)
                this.state.commandQuestions = this.state.commandQuestions.filter(q => q.entry_id !== message.entry_id || q.question_id !== message.question_id)
                if (this.state.activeQuestion?.entry_id === message.entry_id && this.state.activeQuestion.question_id === message.question_id) {
                    this.clearQuestion()
                }
                this.reportActionFinishes()
                break
            case 'question_refused':
                if (this.cancellingQuestions.delete(`${message.entry_id}:${message.question_id}`)) {
                    this.dismissToast(message.entry_id)
                    if ((this.state.notificationSettings ?? defaultNotificationSettings()).toast_types.includes('action_failed')) this.state.toasts.push({entryId: message.entry_id, label: message.reason, kind: 'failed'})
                }
                this.reportActionNotice(message.reason)
                if (this.state.activeQuestion?.entry_id === message.entry_id && this.state.activeQuestion.question_id === message.question_id) {
                    this.state.questionSending = false
                    this.state.activeQuestion.can_answer = false
                    this.state.activeQuestion.reason = message.reason
                }
                break
            case 'bulk_actions':
                if (message.request_id === this.bulkRequest) {
                    this.state.bulkActionsPending = false
                    this.state.bulkActions = message.actions
                }
                break
            case "action_menus":
                this.state.actionsDisabled = message.disabled
                this.state.actionMenus = message.containers ?? {}
                this.state.cardActions = message.card ?? {}
                this.state.repositoryMenus = message.repositories ?? {}
                this.state.globalActions = message.global_actions ?? []
                this.state.ownRepositoryMenus = message.own_repositories ?? {}
                this.state.ownSessionMenus = message.own_sessions ?? {}
                this.state.menuSections = message.sections ?? []
                this.presentMenus()
                break
            case "action_accepted":
                this.acceptPending(message.request_id)
                break
            case "action_started": {
                this.acceptPending(message.request_id)
                const restart = this.restartRequests.get(message.request_id)
                if (restart) restart.entryId = message.entry_id
                const pending = this.state.pendingActions.find(p => p.requestId === message.request_id)
                if (pending) pending.entryId = message.entry_id
                if (message.request_id.startsWith('outbox-')) {
                    this.actionRuns.add(message.entry_id)
                    this.updateToasts()
                }
                if (this.actionRequests.has(message.request_id)) {
                    const toastLabel = this.toastRequests.get(message.request_id)
                    const started = this.progressStarted.get(message.request_id) ?? Date.now()
                    this.progressStarted.delete(message.request_id)
                    this.toastRequests.delete(message.request_id)
                    for (const id of message.entry_ids ?? [message.entry_id]) {
                        this.actionRuns.add(id)
                        if (message.entry_ids?.length) this.actionBatches.set(id, message.entry_ids)
                        if (pending?.presentation && pending.presentation !== 'legacy') this.actionPresentations.set(id, pending.presentation)
                        if (toastLabel) this.toastEntries.set(id, toastLabel)
                        if (!this.progressTimes.has(id)) this.progressTimes.set(id, started)
                    }
                    if (this.backgroundRequests.delete(message.request_id)) {
                        for (const id of message.entry_ids ?? [message.entry_id]) {
                            this.actionOpened.add(id)
                            this.backgrounded.add(id)
                        }
                    }
                    if (pending && this.state.actionEntries.some(e => e.entry_id === message.entry_id)) this.finishPending(message.request_id)
                    this.reportActionFinishes()
                }
                for (const run of this.restartRuns.values()) if (run.requestId === message.request_id) run.entryId = message.entry_id
                this.runReplies.get(message.request_id)?.({entryId: message.entry_id})
                break
            }
            case 'dismiss_result': {
                const row = this.dismissRows.get(message.request_id)
                if (!row) {
                    if (message.error && this.actionRequests.has(message.request_id)) this.state.actionNotice = message.error
                    break
                }
                const id = row.slice('entry:'.length)
                if (id in message.refused) {
                    this.restoreEntryRows(Number(id))
                    this.state.actionNotice = message.refused[id]!
                    this.state.dismissReasons[row] = message.refused[id]!
                } else {
                    this.settleRow(row)
                    this.settleRow(`notice:${actionNoticeKey(Number(id))}`)
                }
                this.dismissRows.delete(message.request_id)
                break
            }
            case 'resolve_result': {
                const dismissed = this.noticeDismissals.get(message.request_id)
                if (dismissed !== undefined) {
                    this.noticeDismissals.delete(message.request_id)
                    const reason = message.refused[dismissed]
                    if (reason) this.state.actionNotice = reason
                    break
                }
                const row = this.dismissRows.get(message.request_id)
                if (!row) break
                const key = row.slice('notice:'.length)
                if (key in message.refused) {
                    this.restoreRow(row)
                    this.state.dismissReasons[row] = message.refused[key]!
                    this.state.actionNotice = message.refused[key]!
                } else this.settleRow(row)
                this.dismissRows.delete(message.request_id)
                break
            }
            case 'clear_finished_result': {
                if (!this.clearBatch || message.request_id !== this.clearBatch.request) break
                const rejected: Record<string, string> = {}
                for (const [id, reason] of Object.entries(message.entry_rejections)) rejected[`entry:${id}`] = reason
                for (const [key, reason] of Object.entries(message.notice_rejections)) rejected[`notice:${key}`] = reason
                for (const [target, reason] of Object.entries(message.job_rejections)) rejected[`job:${target}`] = reason
                Object.assign(this.state.dismissReasons, rejected)
                this.state.pendingDismiss = this.state.pendingDismiss.filter(row => !(row in rejected))
                for (const row of this.clearBatch.rows) if (!(row in rejected) && !row.startsWith('job:')) this.settleRow(row)
                this.clearBatch = null
                this.state.clearingFinished = false
                break
            }
            case "action_rejected": {
                this.forgetRestartRequest(message.request_id)
                this.finishPending(message.request_id)
                // A run request's refusal is shown by the page that sent it.
                const runReply = this.runReplies.get(message.request_id)
                this.progressStarted.delete(message.request_id)
                this.backgroundRequests.delete(message.request_id)
                this.toastRequests.delete(message.request_id)
                if (runReply) runReply({reason: message.reason})
                else if (this.actionRequests.has(message.request_id)) {
                    this.reportActionNotice(message.reason)
                    const row = this.dismissRows.get(message.request_id)
                    if (row) this.restoreEntryRows(Number(row.slice('entry:'.length)))
                }
                this.dismissRows.delete(message.request_id)
                break
            }
            case 'action_output':
                for (const delta of message.outputs) {
                    const entry = this.state.actionEntries.find(e => e.entry_id === delta.entry_id)
                    if (!entry) continue
                    const member = delta.member === undefined ? undefined : entry.member_progress?.[delta.member]
                    if (delta.member !== undefined && !member) {
                        this.socket?.send({type: 'get_action_state', v: PROTOCOL_VERSION})
                        continue
                    }
                    const output = member ? member.output : entry.output ?? ''
                    if (delta.reset || delta.offset === output.length) {
                        const next = delta.reset ? delta.text : output + delta.text
                        if (member) member.output = next
                        else entry.output = next
                    } else if (!Number.isInteger(delta.offset) || delta.offset < 0 || output.slice(delta.offset, delta.offset + delta.text.length) !== delta.text) {
                        this.socket?.send({type: 'get_action_state', v: PROTOCOL_VERSION})
                    }
                }
                break
            case "action_state":
                this.state.actionEntries = message.entries
                this.pruneSettled()
                for (const [id, restart] of [...this.restartRequests]) {
                    if (!restart.accepted) continue
                    const entry = restart.entryId !== undefined
                        ? message.entries.find(e => e.entry_id === restart.entryId)
                        : message.entries.find(e => e.request_id === id)
                    if (!entry) continue
                    restart.entryId = entry.entry_id
                    const pending = this.state.pendingActions.find(p => p.requestId === id)
                    if (pending) pending.entryId = entry.entry_id
                    this.runReplies.get(id)?.({entryId: entry.entry_id})
                }
                for (const pending of [...this.state.pendingActions]) {
                    const entry = message.entries.find(e => e.entry_id === pending.entryId || e.request_id === pending.requestId)
                    if (entry && pending.presentation && pending.presentation !== 'legacy') {
                        this.actionRuns.add(entry.entry_id)
                        this.actionPresentations.set(entry.entry_id, pending.presentation)
                        this.toastEntries.set(entry.entry_id, pending.label)
                        this.progressTimes.set(entry.entry_id, this.progressStarted.get(pending.requestId) ?? Date.now())
                        pending.entryId = entry.entry_id
                    }
                    if (entry || (this.replayPending && pending.entryId !== undefined)) this.finishPending(pending.requestId)
                }
                this.replayPending = false
                for (const entry of message.entries) if (entry.finished) this.firstCreationQuestions.delete(entry.entry_id)
                if (!message.entries.some(entry => entry.entry_id === this.state.activeAction) && this.state.activeQuestion?.entry_id !== this.state.activeAction) this.state.activeAction = null
                for (const id of Object.keys(this.state.expandedActions)) {
                    if (!message.entries.some(entry => entry.entry_id === Number(id))) delete this.state.expandedActions[Number(id)]
                }
                this.reportActionFinishes()
                break
            case "view_settings":
                // Other tabs' broadcasts are welcome when no local write is pending.
                if (message.request_id?.startsWith(this.viewSettingsRequestPrefix)
                    && (message.request_id !== this.latestViewSettingsRequest || !this.pendingViewSettings.value)) break
                if (this.pendingViewSettings.value && message.request_id !== this.latestViewSettingsRequest) break
                this.state.viewSettings = message
                if (this.pendingViewSettings.value) {
                    this.clearViewSettingsPending()
                    this.state.viewSettingsError = null
                }
                break
            case "view_settings_error":
                if ((!message.request_id && !this.pendingViewSettings.value)
                    || (this.pendingViewSettings.value && message.request_id === this.latestViewSettingsRequest)) {
                    this.clearViewSettingsPending()
                    this.state.viewSettingsError = message.message
                }
                break
            case "card_settings":
                this.state.cardSettings = message
                this.state.cardSettingsError = null
                if (message.request_id === this.pendingSettings) this.clearSettingsPending()
                break
            case "card_settings_error":
                this.state.cardSettingsError = message.message
                this.clearSettingsPending()
                break
            case "container_details":
            case "container_details_error": {
                this.finishDetails(message.request_id, message.type === "container_details" ? message.details : null,
                    message.type === "container_details_error" ? message.message : undefined)
                break
            }
            case "hello":
                this.viewTimeoutSeconds = message.view_timeout_seconds ?? this.viewTimeoutSeconds
                this.state.device = message.device_name
                this.state.uploads = message.uploads ?? null
                this.resync()
                if (this.held) this.lockChange(null)
                break
            case "locked":
                this.held = true
                this.clear()
                this.lockChange(true)
                break
            case "unlocked":
                // The server sends everything afresh; ask for what only a request brings.
                this.held = false
                this.resync()
                this.lockChange(false)
                break
            case "front_page": {
                const incoming = message.view
                for (const container of incoming.repos.flatMap(repo => repo.containers)) {
                    const old = this.dismissedJobs.get(container.name)
                    if (old && container.job?.identity && container.job.identity !== old) {
                        this.dismissedJobs.delete(container.name)
                        this.restoreRow(`job:${container.name}`)
                    }
                }
                const names = new Set(incoming.repos.flatMap(repo => repo.containers.map(row => row.name)))
                const prefixes = new Set(incoming.repos.map(repo => repo.prefix))
                const liveQuotaAccounts = new Set(incoming.repos.flatMap(repo => repo.containers.flatMap(container =>
                    (container.card?.sessions ?? []).flatMap(session => session.quota_account ? [JSON.stringify([repo.prefix, ...session.quota_account])] : []))))
                const newer = (this.state.view?.quota ?? []).filter(row => Date.parse(row.observed_at) > Date.parse(incoming.gathered_at)
                    && row.repos.some(prefix => prefixes.has(prefix)) && (row.containers.some(name => names.has(name))
                        || row.repos.some(prefix => liveQuotaAccounts.has(JSON.stringify([prefix, row.agent, row.account, row.group])))))
                    .map(row => ({...row, repos: row.repos.filter(prefix => prefixes.has(prefix)), containers: row.containers.filter(name => names.has(name))}))
                const ids = new Set(newer.map(row => `${row.agent}:${row.account}:${row.group}`))
                this.state.awaitingPage = false
                this.state.view = newer.length ? {...incoming, quota: [...(incoming.quota ?? []).filter(row => !ids.has(`${row.agent}:${row.account}:${row.group}`)), ...newer]} : incoming
                this.dropOutOfScope(names, prefixes)
                const rows = new Map(this.state.view.repos.flatMap(repo => repo.containers).map(row => [row.name, row]))
                for (const [name, entry] of this.details) {
                    const key = this.detailsKey(name, rows)
                    if (entry.key !== key) {
                        // A cold open asks before the first page names the row: that
                        // request already fetches this container, so it is no change.
                        if (entry.key === "null" && !entry.value && entry.requestId && entry.requestedKey === "null") {
                            entry.key = entry.requestedKey = key
                            continue
                        }
                        entry.key = key
                        if (key === "null") {
                            if (entry.timer) clearTimeout(entry.timer)
                            entry.timer = null
                            entry.requestId = null
                            entry.requestedKey = key
                            entry.value = null
                            entry.error = "Container not found"
                            for (const receive of entry.listeners) receive(null, entry.error)
                        } else this.refreshDetails(name)
                    }
                }
                const signature = JSON.stringify(message.view.repos.flatMap(repo => repo.containers.map(row => [row.name, row.state])))
                if (signature !== this.rootsSignature) {
                    const changed = this.rootsSignature !== ""
                    this.rootsSignature = signature
                    if (changed) {
                        this.rootsVersion++
                        this.rootsLoaded = false
                    }
                    void this.loadFileRoots()
                }
                // Menus are pushed by the server when they change (#226), never asked for per page.
                break
            }
            case "status":
                this.state.status = message.message
                break
            case "append": {
                const entry = this.follows.get(keyId(message.key))
                if (entry === undefined) return
                entry.offset = message.offset
                entry.handlers.onAppend(message.entries, message.chat, message.agent_state, message.context, message.subagents, message.shells)
                break
            }
            case "draft": {
                const {message_id: messageId} = message.key
                if (messageId === null) this.drafts.get(draftId(message.key))?.onDraft(message.content, message.revision)
                else this.sessionDrafts.get(draftSessionId(message.key))?.onDraft(messageId, message.content, message.revision)
                break
            }
            case "draft_ack": {
                const {message_id: messageId} = message.key
                if (messageId === null) this.drafts.get(draftId(message.key))?.onAck(message.client_revision, message.refused, message.stale, message.revision)
                else this.sessionDrafts.get(draftSessionId(message.key))?.onAck(messageId, message.client_revision, message.refused, message.stale, message.revision)
                break
            }
            case "subscribe_error": {
                const id = keyId(message.key)
                const entry = this.follows.get(id)
                if (entry === undefined) return
                this.follows.delete(id)
                entry.handlers.onError?.(message.message)
                break
            }
        }
    }
}

export const DASHBOARD: InjectionKey<Dashboard> = Symbol("dashboard")

/** The app's dashboard connection; null where none is provided (isolated tests). */
export function useDashboard(): Dashboard | null {
    return inject(DASHBOARD, null)
}
