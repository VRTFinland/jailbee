// The web dashboard's notification list: the shared action queue, its pending
// command questions and the service's unresolved user notifications, as rows
// with one kind each, their groups and row controls, and the summary the menu button
// and the tab title show. Pure: no Vue, no socket.
import {commandQuestionTarget, type NotificationSettings} from './browserNotifications'
import type {ActionEntry, ActionMenuEntry, ActionMenuItem, FrontPageView, PendingCommandQuestion, UserNotification} from './protocol'
import {containerName, displayContainerText} from './containerNames'
import {flatMenuItems} from './components/ui/menuTree'

/** `message`: an agent message or child report, news but no finished work. */
export type NotificationKind = 'question' | 'waiting' | 'running' | 'failed' | 'done' | 'cancelled' | 'message'
/** The most severe unread state: finished work, something needing you, a failure. */
export type NotificationSeverity = 'info' | 'attention' | 'failed'

export interface NotificationRow {
    key: string
    kind: NotificationKind
    title: string
    detail: string
    /** The container or repository the row concerns ('' when unknown). */
    target: string
    entry?: ActionEntry
    /** The shared completion notice was acknowledged; the command log is still retained. */
    acknowledged?: boolean
    /** The key of the finished entry's own completion notice while it is unresolved:
     *  dismissing through it acknowledges the entry into the archive. */
    ownNotice?: string
    /** Dismissed while still pending (a question, a waiting agent): in the archive,
     *  still answerable, no longer attention. Held by the state service. */
    archived?: boolean
    question?: PendingCommandQuestion
    notice?: UserNotification
    /** A container's background lifecycle job: the container menu's job entries it offers. */
    job?: {container: string; items: ActionMenuItem[]}
}

export interface NotificationSummary {
    severity: NotificationSeverity | null
    running: number
    /** Agents waiting for you (waiting notices without a question set). */
    waiting: number
    questions: number
    failed: number
    finished: number
    messages: number
    total: number
    /** Rows not yet seen in the menu; a waiting question always counts. */
    unread: number
}

/** What a row offers besides Stop and its X; the first is what clicking the row does. */
export type RowAction = 'answer' | 'open' | 'log'

/** What the menu lists: the inputs of {@link notificationRows}. */
export interface NotificationSources {
    actionsDisabled: boolean
    actionEntries?: ActionEntry[]
    commandQuestions?: PendingCommandQuestion[]
    actionNotice?: string | null
    notifications?: UserNotification[]
    /** Row keys dismissed here and not yet confirmed by the server: not listed. */
    pendingDismiss?: string[]
    dismissReasons?: Record<string, string>
    /** This login's notification types (defaults when unknown): a prompt-cache
     *  cooling notice is listed only when its type is enabled. */
    notificationSettings?: NotificationSettings | null
    /** The containers' lifecycle jobs (`ContainerRow.job`) and the menus that offer their actions. */
    view?: FrontPageView | null
    actionMenus?: Record<string, ActionMenuEntry[]>
}

/** The container menu's entries that act on its job (the server marks them with `job_action`); a menu without any offers none. */
export function jobMenuItems(menu: readonly ActionMenuEntry[] = []): ActionMenuItem[] {
    // Container grouping must not move the destructive cancel ahead of the log.
    return flatMenuItems(menu).filter(item => item.job_action !== undefined)
        .sort((a, b) => Number(a.job_action === 'cancel') - Number(b.job_action === 'cancel'))
}

/** One row per container with a lifecycle job, as the terminal queue lists them: a live job
 *  is running, a dead or failed one failed. They go when the job does. */
export function jobRows(view: FrontPageView | null | undefined, menus: Record<string, ActionMenuEntry[]> = {}): NotificationRow[] {
    return (view?.repos ?? []).flatMap(repo => repo.containers.flatMap((container): NotificationRow[] => container.job
        ? [{key: `job:${container.name}`, kind: container.job.failed ? 'failed' : 'running', title: containerName(view, container.name, true), detail: container.job.label,
            target: container.name, job: {container: container.name, items: jobMenuItems(menus[container.name])}}]
        : []))
}

const ORDER: NotificationKind[] = ['question', 'waiting', 'running', 'failed', 'done', 'cancelled', 'message']

const NOTICE_KINDS: Record<UserNotification['type'], NotificationKind> = {
    waiting: 'waiting', cache_cooling: 'message', questions: 'question', agent: 'message', child: 'message', action_succeeded: 'done', action_failed: 'failed',
}

function sessionOf(notice: UserNotification): string {
    return JSON.stringify([notice.container, notice.session, notice.agent])
}

/** The service's key for an action entry's notice (`source_key("action", id)`). */
export function actionNoticeKey(entryId: number): string {
    return JSON.stringify(['action', String(entryId)])
}

function entryKind(entry: ActionEntry): NotificationKind {
    if (entry.state === 'awaiting') return 'question'
    if (entry.state === 'cancelled' || (entry.state === 'failed' && entry.cancelled)) return 'cancelled'
    if (entry.state === 'failed' || entry.state === 'interrupted') return 'failed'
    if (entry.state === 'done') return 'done'
    return entry.finished ? 'done' : 'running'
}

/** Rows in display order; `refusal` is the last request the server refused.
 *  Each unresolved notice is a row of its own unless its action entry's row
 *  already stands for it. */
export function notificationRows(entries: ActionEntry[], questions: PendingCommandQuestion[], refusal: string | null, notices: UserNotification[] = []): NotificationRow[] {
    const acknowledged = new Set(notices.filter(notice => notice.resolved).map(notice => notice.key))
    const open = new Set(notices.filter(notice => !notice.resolved).map(notice => notice.key))
    // A command question the user archived: its own notice says so, per question (episode).
    const archivedQuestions = new Set(notices.filter(notice => notice.archived && !notice.resolved).map(commandQuestionTarget).filter(target => target !== null))
    const archivedQuestion = (question: PendingCommandQuestion) => archivedQuestions.has(`${question.entry_id}:${question.question_id}`) ? {archived: true} : {}
    const rows: NotificationRow[] = entries.map(entry => {
        const command = entry.argv.join(' ')
        const pending = questions.find(question => question.entry_id === entry.entry_id)
        const read = entry.finished && acknowledged.has(actionNoticeKey(entry.entry_id))
        const own = entry.finished && open.has(actionNoticeKey(entry.entry_id)) ? {ownNotice: actionNoticeKey(entry.entry_id)} : {}
        const kind = entryKind(entry)
        return pending
            ? {key: `entry:${entry.entry_id}`, kind: 'question', title: pending.prompt.question, detail: `Waiting for answer · ${entry.target} · ${command}`, target: entry.target, entry, question: pending, ...archivedQuestion(pending)}
            : {key: `entry:${entry.entry_id}`, kind, title: command, detail: kind === 'cancelled' ? `Cancelled · ${entry.target}` : entry.error || entry.refused || `${entry.state === 'awaiting' ? 'Waiting for answer' : entry.state} · ${entry.target}`, target: entry.target, entry, ...own, ...(read ? {acknowledged: true} : {})}
    })
    for (const question of questions) {
        if (entries.some(entry => entry.entry_id === question.entry_id)) continue
        const context = question.prompt.context
        const target = context?.container ?? context?.repo ?? ''
        rows.push({key: `question:${question.entry_id}:${question.question_id}`, kind: 'question', title: question.prompt.question,
            detail: target || 'Question', target, question, ...archivedQuestion(question)})
    }
    if (refusal) rows.push({key: 'refusal', kind: 'failed', title: 'Action refused', detail: refusal, target: ''})
    const listed = new Set(entries.map(entry => actionNoticeKey(entry.entry_id)))
    const asking = new Set(notices.filter(notice => !notice.resolved && notice.type === 'questions').map(sessionOf))
    const waiting = new Set(notices.filter(notice => !notice.resolved && notice.type === 'waiting').map(sessionOf))
    for (const notice of notices) {
        // A waiting session whose question set waits too is one item: the questions.
        if (notice.resolved || listed.has(notice.key) || questions.some(q => commandQuestionTarget(notice) === `${q.entry_id}:${q.question_id}`) || (notice.type === 'waiting' && asking.has(sessionOf(notice)))) continue
        // A session that waits or asks already has its row; its cooling cache adds none.
        if (notice.type === 'cache_cooling' && (waiting.has(sessionOf(notice)) || asking.has(sessionOf(notice)))) continue
        rows.push({key: `notice:${notice.key}`, kind: NOTICE_KINDS[notice.type], title: notice.title,
            detail: notice.body || notice.container || 'JailBee', target: notice.container, notice, ...(notice.archived ? {archived: true} : {})})
    }
    return sortRows(rows)
}

function sortRows(rows: NotificationRow[]): NotificationRow[] {
    return rows.map((row, index) => ({row, index}))
        .sort((a, b) => ORDER.indexOf(a.row.kind) - ORDER.indexOf(b.row.kind) || a.index - b.index)
        .map(({row}) => row)
}

/** The notification rows from dashboard state: the one source of the menu's list, the
 *  menu button and the tab count. Without actions only notices are listed. */
export function dashboardNotificationRows(state: NotificationSources): NotificationRow[] {
    const notices = state.notifications ?? []
    const rows = state.actionsDisabled
        ? notificationRows([], [], null, notices)
        : notificationRows(state.actionEntries ?? [], state.commandQuestions ?? [], state.actionNotice ?? null, notices)
    const hidden = state.pendingDismiss ?? []
    const listed = hidden.length ? rows.filter(row => !hidden.includes(row.key)) : rows
    const display = (row: NotificationRow, text: string) => {
        const name = row.target
        if (!name) return text
        return displayContainerText(text, new Map([[name, containerName(state.view, name, true)]]))
    }
    const all = [...listed, ...jobRows(state.view, state.actionMenus).filter(row => !hidden.includes(row.key))]
    return sortRows(all.map(row => ({...row, title: display(row, row.title), detail: [display(row, row.detail), state.dismissReasons?.[row.key]].filter(Boolean).join(' · ')})))
}

/** Important rows require attention; running work and archive entries do not. */
export function importantNotification(row: NotificationRow): boolean {
    if (row.archived) return false
    return row.kind === 'question' || row.kind === 'waiting' || (row.kind === 'failed' && !row.acknowledged)
}

/** Rows in the archive: what the user dismissed — questions and waiting agents
 *  (still answerable), acknowledged failures and acknowledged finished work. */
export function archiveNotification(row: NotificationRow): boolean {
    return !!row.archived || !!row.acknowledged
}

export interface NotificationGroups {
    /** Questions, waiting agents, then unacknowledged failures and the refusal. */
    needs: NotificationRow[]
    running: NotificationRow[]
    /** Finished, cancelled and informational rows not yet dismissed. */
    recent: NotificationRow[]
    archive: NotificationRow[]
}

/** The menu's groups, each in display order; every row is in exactly one. */
export function notificationGroups(rows: NotificationRow[]): NotificationGroups {
    const groups: NotificationGroups = {needs: [], running: [], recent: [], archive: []}
    for (const row of rows) {
        const group = archiveNotification(row) ? 'archive' : importantNotification(row) ? 'needs' : row.kind === 'running' ? 'running' : 'recent'
        groups[group].push(row)
    }
    return groups
}

/** The tab count includes important rows whether or not they have been seen. */
export function attentionCount(rows: NotificationRow[]): number {
    return rows.filter(importantNotification).length
}

/** What a sweep (Clear archive) clears: finished entries, the refusal and one-shot notices. */
export function sweepable(row: NotificationRow): boolean {
    // An archived question or waiting agent still waits for an answer: never swept.
    if (row.kind === 'question' || row.kind === 'waiting' || row.kind === 'running') return false
    if (row.notice) return true
    if (row.job) return row.kind === 'failed'
    return (!!row.entry?.finished && row.entry.dismissable !== false) || row.key === 'refusal'
}

/** What "Clear finished" does with the listed rows: the finished entries to dismiss, the
 *  one-shot notices to resolve, whether the refusal goes, and how many rows that need
 *  an answer stay (a question or a waiting agent is never swept). */
export interface SweepPlan {
    entryIds: number[]
    noticeKeys: string[]
    jobTargets: string[]
    refusal: boolean
    remaining: number
}

export function sweepPlan(rows: NotificationRow[]): SweepPlan {
    const swept = rows.filter(sweepable)
    return {
        entryIds: swept.flatMap(row => row.entry ? [row.entry.entry_id] : []),
        noticeKeys: swept.flatMap(row => row.notice ? [row.notice.key] : []),
        jobTargets: swept.flatMap(row => row.job ? [row.job.container] : []),
        refusal: swept.some(row => row.key === 'refusal'),
        remaining: rows.filter(row => !sweepable(row) && (row.kind === 'question' || row.kind === 'waiting')).length,
    }
}

/** The notice shown after a sweep that left rows needing an answer ('' when none). */
export function sweepNotice(remaining: number): string {
    if (!remaining) return ''
    return `${remaining} ${remaining === 1 ? 'notification needs' : 'notifications need'} an answer and stayed.`
}

/** What the open menu marks as seen: a row in one state (a rerun or a new failure is news again). */
export function seenKey(row: NotificationRow): string {
    return `${row.key}:${row.kind}:${row.entry?.state ?? ''}`
}

/** Counts over all rows; severity and `unread` cover important rows not in `seen`.
 *  Questions and waiting agents always count until resolved or archived. */
export function notificationSummary(rows: NotificationRow[], seen: ReadonlySet<string> = new Set()): NotificationSummary {
    const count = (kind: NotificationKind, among = rows) => among.filter(row => row.kind === kind).length
    const unread = rows.filter(importantNotification).filter(row => row.kind === 'question' || row.kind === 'waiting' || !seen.has(seenKey(row)))
    // Archived questions and waiting agents no longer wait for you.
    const active = rows.filter(row => !row.archived)
    const summary = {running: count('running'), waiting: count('waiting', active), questions: count('question', active), failed: count('failed'), finished: count('done') + count('cancelled'), messages: count('message'), total: rows.length, unread: unread.length}
    const severity: NotificationSeverity | null = count('failed', unread) ? 'failed' : count('question', unread) || count('waiting', unread) ? 'attention' : null
    return {severity, ...summary}
}

/** Whether an entry's command is running and can be stopped (not queued, not finished). */
function stoppable(entry: ActionEntry): boolean {
    return (entry.state === 'running' || entry.state === 'awaiting') && !entry.finished
}

/** What a row's X does (the #239 dismiss model): `notice` goes to the state service,
 *  which archives a pending question or wait, acknowledges a failure into the archive
 *  and resolves the rest; `entry` removes finished work that has nothing to acknowledge;
 *  `refusal` clears the local refusal; `job` runs the failed job's own clear item. */
export type RowDismissal = {kind: 'notice'; key: string} | {kind: 'entry'; entryId: number} | {kind: 'refusal'} | {kind: 'job'; itemId: string}

/** The row's X, or null: running work (Stop instead), rows already put aside, and finished
 *  entries the server marks not dismissable with nothing left to acknowledge have none. */
export function rowDismissal(row: NotificationRow): RowDismissal | null {
    if (row.key === 'refusal') return {kind: 'refusal'}
    if (row.job) {
        const clear = row.job.items.find(item => item.job_action === 'clear' && !item.disabled)
        return row.kind === 'failed' && clear ? {kind: 'job', itemId: clear.id} : null
    }
    if (row.archived) return null
    if (row.notice) return {kind: 'notice', key: row.notice.key}
    if (row.question) return {kind: 'notice', key: JSON.stringify(['command_question', String(row.question.entry_id), String(row.question.question_id)])}
    const entry = row.entry
    if (!entry?.finished) return null
    const removable = entry.dismissable !== false ? {kind: 'entry' as const, entryId: entry.entry_id} : null
    if (row.acknowledged) return removable
    if (row.kind === 'failed') return {kind: 'notice', key: actionNoticeKey(entry.entry_id)}
    return row.ownNotice ? {kind: 'notice', key: row.ownNotice} : removable
}

export interface RowControls {
    /** Answer, open or log, in that order; the first is the row's own click. */
    actions: RowAction[]
    primary: RowAction | undefined
    stop: boolean
    dismiss: RowDismissal | null
}

/** A row's controls: Stop and X whenever they apply, and its other actions. */
export function rowControls(row: NotificationRow): RowControls {
    const dismiss = rowDismissal(row)
    if (row.job) {
        const items = row.job.items
        const actions: RowAction[] = items.some(item => item.job_action === 'log' && !item.disabled) ? ['log'] : []
        const stop = row.kind === 'running' && items.some(item => item.job_action === 'cancel' && !item.disabled)
        return {actions, primary: actions[0], stop, dismiss}
    }
    const actions: RowAction[] = []
    if (row.question) actions.push('answer')
    if (row.notice) actions.push('open')
    const entry = row.entry
    // A terminal-started entry the web policy may not dismiss may not be stopped either.
    const stop = !!entry && stoppable(entry) && entry.dismissable !== false
    if (entry && (row.question ? entry.output : entry.output || !entry.finished || row.kind === 'failed')) actions.push('log')
    return {actions, primary: actions[0], stop, dismiss}
}

/** The buttons a row shows, left to right: at most Stop, one action (or a ⋮ menu of several) and X. */
export function controlButtons(controls: RowControls): ('stop' | 'action' | 'menu' | 'dismiss')[] {
    return [
        ...(controls.stop ? ['stop' as const] : []),
        ...(controls.actions.length === 1 ? ['action' as const] : controls.actions.length > 1 ? ['menu' as const] : []),
        ...(controls.dismiss ? ['dismiss' as const] : []),
    ]
}

/** What "Dismiss all" does: every active (not archived) row's X at once. */
export interface DismissAllPlan {
    noticeKeys: string[]
    entryIds: number[]
    jobTargets: string[]
    refusal: boolean
    count: number
}

export function dismissAllPlan(rows: NotificationRow[]): DismissAllPlan {
    const plan: DismissAllPlan = {noticeKeys: [], entryIds: [], jobTargets: [], refusal: false, count: 0}
    for (const row of rows) {
        if (archiveNotification(row)) continue
        const dismissal = rowDismissal(row)
        if (!dismissal) continue
        plan.count += 1
        if (dismissal.kind === 'notice') plan.noticeKeys.push(dismissal.key)
        else if (dismissal.kind === 'entry') plan.entryIds.push(dismissal.entryId)
        else if (dismissal.kind === 'refusal') plan.refusal = true
        else if (row.job) plan.jobTargets.push(row.job.container)
    }
    return plan
}

/** The activity part of the summary: "1 waiting · 2 running · 1 failed · 3 finished · 1 message".
 *  With the questions row it covers every kind, so every row is reachable from the menu. */
export function activityParts(summary: NotificationSummary): string[] {
    return [[summary.waiting, 'waiting'], [summary.running, 'running'], [summary.failed, 'failed'], [summary.finished, 'finished'], [summary.messages, summary.messages === 1 ? 'message' : 'messages']]
        .filter(([count]) => count).map(([count, word]) => `${count} ${word}`)
}

export function questionsText(count: number): string {
    return `${count} ${count === 1 ? 'question' : 'questions'} waiting`
}

/** What a screen reader hears when actions observed running end: "<command> finished" or "<command> failed: <why>". */
export function endedActions(before: ActionEntry[], after: ActionEntry[]): string[] {
    const wasOpen = new Set(before.filter(entry => !['done', 'failed'].includes(entryKind(entry))).map(entry => entry.entry_id))
    return after.filter(entry => wasOpen.has(entry.entry_id)).flatMap(entry => {
        const kind = entryKind(entry)
        const command = entry.argv.join(' ')
        if (kind === 'done') return [`${command} finished`]
        if (kind === 'failed') return [`${command} failed${entry.error || entry.refused ? `: ${entry.error || entry.refused}` : ''}`]
        return []
    })
}
