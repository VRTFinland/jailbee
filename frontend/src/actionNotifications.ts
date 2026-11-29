// The web dashboard's notification list: the shared action queue and its
// pending command questions, as rows with one kind each, and the summary the
// menu button and the menu's summary rows show. Pure: no Vue, no socket.
import type {ActionEntry, PendingCommandQuestion} from './protocol'

export type NotificationKind = 'question' | 'running' | 'failed' | 'done'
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
    question?: PendingCommandQuestion
}

export interface NotificationSummary {
    severity: NotificationSeverity | null
    running: number
    questions: number
    failed: number
    finished: number
    total: number
    /** Rows not yet seen in the sheet; a waiting question always counts. */
    unread: number
}

export type RowAction = 'answer' | 'log' | 'dismiss'


const ORDER: NotificationKind[] = ['question', 'running', 'failed', 'done']

function entryKind(entry: ActionEntry): NotificationKind {
    if (entry.state === 'awaiting') return 'question'
    if (entry.state === 'failed' || entry.state === 'interrupted') return 'failed'
    if (entry.state === 'done') return 'done'
    return entry.finished ? 'done' : 'running'
}

/** Rows in display order; `refusal` is the last request the server refused. */
export function notificationRows(entries: ActionEntry[], questions: PendingCommandQuestion[], refusal: string | null): NotificationRow[] {
    const rows: NotificationRow[] = entries.map(entry => {
        const command = entry.argv.join(' ')
        const pending = questions.find(question => question.entry_id === entry.entry_id)
        return pending
            ? {key: `entry:${entry.entry_id}`, kind: 'question', title: pending.prompt.question, detail: `${entry.target} · ${command}`, target: entry.target, entry, question: pending}
            : {key: `entry:${entry.entry_id}`, kind: entryKind(entry), title: command, detail: entry.error || entry.refused || `${entry.state} · ${entry.target}`, target: entry.target, entry}
    })
    for (const question of questions) {
        if (entries.some(entry => entry.entry_id === question.entry_id)) continue
        const context = question.prompt.context
        const target = context?.container ?? context?.repo ?? ''
        rows.push({key: `question:${question.entry_id}:${question.question_id}`, kind: 'question', title: question.prompt.question,
            detail: target || 'Question', target, question})
    }
    if (refusal) rows.push({key: 'refusal', kind: 'failed', title: 'Action refused', detail: refusal, target: ''})
    return rows.map((row, index) => ({row, index}))
        .sort((a, b) => ORDER.indexOf(a.row.kind) - ORDER.indexOf(b.row.kind) || a.index - b.index)
        .map(({row}) => row)
}

/** What the sheet marks as seen: a row in one state (a rerun or a new failure is news again). */
export function seenKey(row: NotificationRow): string {
    return `${row.key}:${row.kind}:${row.entry?.state ?? ''}`
}

/** Counts over all rows; the severity and `unread` over rows not in `seen`. */
export function notificationSummary(rows: NotificationRow[], seen: ReadonlySet<string> = new Set()): NotificationSummary {
    const count = (kind: NotificationKind, among = rows) => among.filter(row => row.kind === kind).length
    const unread = rows.filter(row => row.kind === 'question' || (row.kind !== 'running' && !seen.has(seenKey(row))))
    const summary = {running: count('running'), questions: count('question'), failed: count('failed'), finished: count('done'), total: rows.length, unread: unread.length}
    const severity: NotificationSeverity | null = count('failed', unread) ? 'failed' : count('question', unread) ? 'attention' : count('done', unread) ? 'info' : null
    return {severity, ...summary}
}

/** A row's actions in display order: answer its question, open its log, or dismiss it. */
export function rowActions(row: NotificationRow): RowAction[] {
    if (row.question) return row.entry?.output ? ['answer', 'log'] : ['answer']
    if (row.entry) return row.entry.output || !row.entry.finished || row.kind === 'failed' ? ['log'] : ['dismiss']
    return row.key === 'refusal' ? ['dismiss'] : []
}

export type NotificationFilter = 'all' | 'running' | 'questions' | 'failed'
const FILTER_KINDS: Record<Exclude<NotificationFilter, 'all'>, NotificationKind> = {running: 'running', questions: 'question', failed: 'failed'}

export function filterRows(rows: NotificationRow[], filter: NotificationFilter): NotificationRow[] {
    return filter === 'all' ? rows : rows.filter(row => row.kind === FILTER_KINDS[filter])
}

/** The activity part of the summary: "2 running · 1 failed · 3 finished". */
export function activityParts(summary: NotificationSummary): string[] {
    return [[summary.running, 'running'], [summary.failed, 'failed'], [summary.finished, 'finished']]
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
