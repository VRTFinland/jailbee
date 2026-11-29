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
}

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
            ? {key: `entry:${entry.entry_id}`, kind: 'question', title: pending.prompt.question, detail: `${entry.target} · ${command}`, entry, question: pending}
            : {key: `entry:${entry.entry_id}`, kind: entryKind(entry), title: command, detail: entry.error || entry.refused || `${entry.state} · ${entry.target}`, entry}
    })
    for (const question of questions) {
        if (entries.some(entry => entry.entry_id === question.entry_id)) continue
        const context = question.prompt.context
        rows.push({key: `question:${question.entry_id}:${question.question_id}`, kind: 'question', title: question.prompt.question,
            detail: context?.container ?? context?.repo ?? 'Question', question})
    }
    if (refusal) rows.push({key: 'refusal', kind: 'failed', title: 'Action refused', detail: refusal})
    return rows.map((row, index) => ({row, index}))
        .sort((a, b) => ORDER.indexOf(a.row.kind) - ORDER.indexOf(b.row.kind) || a.index - b.index)
        .map(({row}) => row)
}

export function notificationSummary(rows: NotificationRow[]): NotificationSummary {
    const count = (kind: NotificationKind) => rows.filter(row => row.kind === kind).length
    const summary = {running: count('running'), questions: count('question'), failed: count('failed'), finished: count('done'), total: rows.length}
    const severity: NotificationSeverity | null = summary.failed ? 'failed' : summary.questions ? 'attention' : summary.finished ? 'info' : null
    return {severity, ...summary}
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
