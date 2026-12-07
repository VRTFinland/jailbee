// The web dashboard's notification list: the shared action queue, its pending
// command questions and the service's unresolved user notifications, as rows
// with one kind each, and the summary the menu button, the menu's summary rows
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
    /** Rows not yet seen in the sheet; a waiting question always counts. */
    unread: number
}

export type RowAction = 'answer' | 'log' | 'open' | 'stop' | 'dismiss'

/** What the sheet lists: the inputs of {@link notificationRows}. */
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
    // A command question the user archived: its own notice says so, per question (episode).
    const archivedQuestions = new Set(notices.filter(notice => notice.archived && !notice.resolved).map(commandQuestionTarget).filter(target => target !== null))
    const archivedQuestion = (question: PendingCommandQuestion) => archivedQuestions.has(`${question.entry_id}:${question.question_id}`) ? {archived: true} : {}
    const rows: NotificationRow[] = entries.map(entry => {
        const command = entry.argv.join(' ')
        const pending = questions.find(question => question.entry_id === entry.entry_id)
        const read = entry.finished && acknowledged.has(actionNoticeKey(entry.entry_id))
        const kind = entryKind(entry)
        return pending
            ? {key: `entry:${entry.entry_id}`, kind: 'question', title: pending.prompt.question, detail: `Waiting for answer · ${entry.target} · ${command}`, target: entry.target, entry, question: pending, ...archivedQuestion(pending)}
            : {key: `entry:${entry.entry_id}`, kind, title: command, detail: kind === 'cancelled' ? `Cancelled · ${entry.target}` : entry.error || entry.refused || `${entry.state === 'awaiting' ? 'Waiting for answer' : entry.state} · ${entry.target}`, target: entry.target, entry, ...(read ? {acknowledged: true} : {})}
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

/** The sheet's rows from dashboard state: the one source of the sheet, the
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

/** Rows in the archive: informational ones, acknowledged failures, and questions
 *  or waiting agents the user dismissed (still answerable). */
export function archiveNotification(row: NotificationRow): boolean {
    return !!row.archived || row.kind === 'done' || row.kind === 'cancelled' || row.kind === 'message'
        || (row.kind === 'failed' && !!row.acknowledged)
}

/** Urgent queue rows first, then failures by newest timestamp. */
export function notificationMenuRows(rows: NotificationRow[]): NotificationRow[] {
    const important = rows.filter(importantNotification)
    const urgent = important.filter(row => row.kind !== 'failed' || row.key === 'refusal')
    const failed = important.filter(row => row.kind === 'failed' && row.key !== 'refusal')
    const time = (row: NotificationRow) => Date.parse(row.notice?.created_at ?? row.entry?.timestamp ?? '') || 0
    const selected = [...urgent, ...failed.sort((a, b) => time(b) - time(a))].slice(0, 5)
    const urgentCount = Math.min(urgent.length, selected.length)
    return [...selected.slice(0, urgentCount), ...rows.filter(row => row.kind === 'running'), ...selected.slice(urgentCount)]
}

/** The tab count includes important rows whether or not they have been seen. */
export function attentionCount(rows: NotificationRow[]): number {
    return rows.filter(importantNotification).length
}

/** What the sheet's sweep clears: finished entries, the refusal and one-shot notices. */
export function sweepable(row: NotificationRow): boolean {
    // An archived question or waiting agent still waits for an answer: never swept.
    if (row.kind === 'question' || row.kind === 'waiting') return false
    if (!archiveNotification(row) && row.kind !== 'failed') return false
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

/** What the sheet marks as seen: a row in one state (a rerun or a new failure is news again). */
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

/** A row's actions in display order: answer its question, open its log or
 *  its item, or dismiss it. A waiting agent clears only when it stops waiting. */
export function rowActions(row: NotificationRow): RowAction[] {
    if (row.notice) return row.notice.type === 'waiting' || row.notice.type === 'questions' ? ['open'] : ['open', 'dismiss']
    if (row.question) {
        const actions: RowAction[] = row.entry?.output ? ['answer', 'log'] : ['answer']
        if (row.entry && stoppable(row.entry) && row.entry.dismissable !== false) actions.push('stop')
        return actions
    }
    if (row.entry) {
        // Stop ends a running command; the server finishes the entry as interrupted. A terminal-started
        // entry the web policy may not dismiss may not be stopped either.
        if (stoppable(row.entry)) return row.entry.dismissable === false ? ['log'] : ['log', 'stop']
        if (row.entry.output || !row.entry.finished || row.kind === 'failed') return ['log']
        return row.entry.dismissable === false ? [] : ['dismiss']
    }
    return row.key === 'refusal' ? ['dismiss'] : []
}

/** The actions behind a row's menu: everything but the dismissal, which is the row's own ×. */
export function menuActions(row: NotificationRow): Exclude<RowAction, 'dismiss'>[] {
    return rowActions(row).filter((action): action is Exclude<RowAction, 'dismiss'> => action !== 'dismiss')
}

/** Whether the row has a ×: finished work, a one-shot notice or the refusal. Ongoing
 *  entries, a pending command question and a still-waiting session have none. */
export function dismissable(row: NotificationRow): boolean {
    if (row.notice) return row.notice.type !== 'waiting' && row.notice.type !== 'questions'
    if (row.question) return false
    // The server marks a terminal-started entry the web policy may not dismiss.
    if (row.entry?.dismissable === false) return false
    return row.entry ? row.entry.finished : row.key === 'refusal'
}

export type NotificationFilter = 'all' | 'running' | 'questions' | 'failed'
const FILTER_KINDS: Record<Exclude<NotificationFilter, 'all'>, NotificationKind> = {running: 'running', questions: 'question', failed: 'failed'}

export function filterRows(rows: NotificationRow[], filter: NotificationFilter): NotificationRow[] {
    return filter === 'all' ? rows : rows.filter(row => row.kind === FILTER_KINDS[filter])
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
