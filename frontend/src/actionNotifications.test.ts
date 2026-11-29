import {describe, expect, it} from 'vitest'
import {activityParts, filterRows, notificationRows, notificationSummary, questionsText, rowActions, seenKey} from './actionNotifications'
import type {ActionEntry, PendingCommandQuestion} from './protocol'

const entry = (entry_id: number, state: string, extra: Partial<ActionEntry> = {}): ActionEntry => ({
    entry_id, argv: ['restart', `box-${entry_id}`], target: `box-${entry_id}`, origin: 'Phone', transport: 'web',
    state, finished: !['running', 'awaiting'].includes(state), ...extra,
})
const question = (entry_id: number, text: string): PendingCommandQuestion => ({
    entry_id, question_id: 1, can_answer: true, reason: null, show_now: false,
    prompt: {id: 1, kind: 'confirm', question: text, options: [], default: true},
})

describe('action notifications', () => {
    it('is quiet with no actions, questions or refusal', () => {
        const summary = notificationSummary(notificationRows([], [], null))
        expect(summary).toMatchObject({severity: null, running: 0, questions: 0, failed: 0, finished: 0, total: 0})
    })

    it('marks finished work as info, a question as needing you and a failure as failed', () => {
        expect(notificationSummary(notificationRows([entry(1, 'done')], [], null)).severity).toBe('info')
        expect(notificationSummary(notificationRows([entry(1, 'done')], [question(7, 'Merge?')], null)).severity).toBe('attention')
        expect(notificationSummary(notificationRows([entry(1, 'done'), entry(2, 'failed')], [question(7, 'Merge?')], null)).severity).toBe('failed')
        expect(notificationSummary(notificationRows([entry(2, 'interrupted')], [], null)).severity).toBe('failed')
    })

    it('runs without a severity of its own, and an awaiting entry needs you', () => {
        const running = notificationSummary(notificationRows([entry(1, 'running')], [], null))
        expect(running).toMatchObject({severity: null, running: 1})
        expect(notificationSummary(notificationRows([entry(1, 'awaiting')], [], null))).toMatchObject({severity: 'attention', questions: 1, running: 0})
    })

    it('counts a refused request as failed', () => {
        const rows = notificationRows([], [], 'Container is busy')
        expect(rows).toEqual([expect.objectContaining({kind: 'failed', title: 'Action refused', detail: 'Container is busy'})])
        expect(notificationSummary(rows)).toMatchObject({severity: 'failed', failed: 1, total: 1})
    })

    it('shows an entry with a pending question once, as the question', () => {
        const rows = notificationRows([entry(9, 'awaiting', {argv: ['merge', 'alpha'], target: 'alpha'})], [question(9, 'Merge now?'), question(4, 'Token?')], null)
        expect(rows.map(row => [row.kind, row.title])).toEqual([['question', 'Merge now?'], ['question', 'Token?']])
        expect(rows[0]).toMatchObject({detail: 'alpha · merge alpha', question: {entry_id: 9}, entry: {entry_id: 9}})
        expect(rows[1]!.entry).toBeUndefined()
    })

    it('orders questions, running, failed, then finished rows', () => {
        const rows = notificationRows([entry(1, 'done'), entry(2, 'failed'), entry(3, 'running')], [question(5, 'Name?')], 'Refused')
        expect(rows.map(row => row.kind)).toEqual(['question', 'running', 'failed', 'failed', 'done'])
        expect(notificationSummary(rows)).toMatchObject({running: 1, questions: 1, failed: 2, finished: 1, total: 5})
    })

    it('counts unread rows only: a seen finish or failure goes quiet, a question never does', () => {
        const rows = notificationRows([entry(1, 'done'), entry(2, 'failed')], [question(7, 'Merge?')], null)
        const seen = new Set(rows.map(seenKey))
        expect(notificationSummary(rows, seen)).toMatchObject({severity: 'attention', unread: 1, failed: 1, finished: 1})
        const answered = notificationRows([entry(1, 'done'), entry(2, 'failed')], [], null)
        expect(notificationSummary(answered, seen)).toMatchObject({severity: null, unread: 0})
        // The same entry in a new state is news again.
        const rerun = notificationRows([entry(1, 'failed')], [], null)
        expect(notificationSummary(rerun, seen)).toMatchObject({severity: 'failed', unread: 1})
        expect(notificationSummary(answered)).toMatchObject({severity: 'failed', unread: 2})
    })

    it('names the target of every row', () => {
        const rows = notificationRows([entry(9, 'awaiting', {target: 'alpha'}), entry(2, 'running')], [question(9, 'Merge?'), {...question(4, 'Token?'), prompt: {...question(4, 'Token?').prompt, context: {repo: 'repo-a'}}}], null)
        expect(rows.map(row => row.target)).toEqual(['alpha', 'repo-a', 'box-2'])
    })

    it('gives each row its actions: Answer, Log while there is output or work, Dismiss when finished without output', () => {
        const actions = (entries: ActionEntry[], questions: PendingCommandQuestion[] = [], refusal: string | null = null) =>
            notificationRows(entries, questions, refusal).map(rowActions)
        expect(actions([entry(1, 'running')])).toEqual([['log']])
        expect(actions([entry(1, 'failed')])).toEqual([['log']])
        expect(actions([entry(1, 'done', {output: 'ok\n'})])).toEqual([['log']])
        expect(actions([entry(1, 'done')])).toEqual([['dismiss']])
        expect(actions([entry(9, 'awaiting')], [question(9, 'Merge?')])).toEqual([['answer']])
        expect(actions([entry(9, 'awaiting', {output: 'x'})], [question(9, 'Merge?')])).toEqual([['answer', 'log']])
        expect(actions([], [question(4, 'Token?')])).toEqual([['answer']])
        expect(actions([], [], 'Busy')).toEqual([['dismiss']])
    })

    it('filters by kind and words the summary', () => {
        const rows = notificationRows([entry(1, 'done'), entry(2, 'failed'), entry(3, 'running')], [question(5, 'Name?')], null)
        expect(filterRows(rows, 'running').map(row => row.kind)).toEqual(['running'])
        expect(filterRows(rows, 'questions').map(row => row.kind)).toEqual(['question'])
        expect(filterRows(rows, 'failed').map(row => row.kind)).toEqual(['failed'])
        expect(filterRows(rows, 'all')).toHaveLength(4)
        expect(activityParts(notificationSummary(rows))).toEqual(['1 running', '1 failed', '1 finished'])
        expect(questionsText(1)).toBe('1 question waiting')
        expect(questionsText(2)).toBe('2 questions waiting')
    })
})
