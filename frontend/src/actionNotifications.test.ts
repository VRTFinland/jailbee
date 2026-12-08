import {describe, expect, it} from 'vitest'
import {archiveNotification, activityParts, attentionCount, controlButtons, dashboardNotificationRows, dismissAllPlan, notificationGroups, notificationRows, notificationSummary, questionsText, rowControls, rowDismissal, seenKey, sweepable, sweepPlan, sweepNotice, type NotificationRow} from './actionNotifications'
import type {ActionEntry, PendingCommandQuestion, UserNotification} from './protocol'

const entry = (entry_id: number, state: string, extra: Partial<ActionEntry> = {}): ActionEntry => ({
    entry_id, argv: ['restart', `box-${entry_id}`], target: `box-${entry_id}`, origin: 'Phone', transport: 'web',
    state, finished: !['running', 'awaiting'].includes(state), ...extra,
})
const noticeOf = (fields: Partial<UserNotification>): UserNotification => ({key: 'k', type: 'agent', container: 'alpha-one', session: null, title: 'Notice', body: null,
    created_at: '2026-11-28T12:00:00Z', resolved: false, prefix: 'alpha', repo_root: null, agent: null, source: null, ...fields})
const question = (entry_id: number, text: string): PendingCommandQuestion => ({
    entry_id, question_id: 1, can_answer: true, reason: null, show_now: false,
    prompt: {id: 1, kind: 'confirm', question: text, options: [], default: true},
})

describe('action notifications', () => {
    it('groups rows: Needs you (questions, waiting agents, then unacknowledged failures and the refusal), Running, Recent, Archive', () => {
        const notices = [noticeOf({key: 'wait', type: 'waiting', session: 's1', agent: 'claude', title: 'waiting'}), noticeOf({key: 'msg', title: 'Build report'}),
            noticeOf({key: '["action","5"]', type: 'action_failed', resolved: true}), noticeOf({key: '["action","6"]', type: 'action_succeeded', resolved: true}),
            noticeOf({key: 'ask', type: 'questions', session: 's2', agent: 'claude', title: 'put aside', archived: true})]
        const rows = notificationRows([entry(1, 'done'), entry(2, 'failed'), entry(3, 'cancelled'), entry(4, 'running'), entry(5, 'failed'), entry(6, 'done')], [question(10, 'First?')], 'refused', notices)
        const keys = (group: NotificationRow[]) => group.map(row => row.key)
        const groups = notificationGroups(rows)
        expect(keys(groups.needs)).toEqual(['question:10:1', 'notice:wait', 'entry:2', 'refusal'])
        expect(keys(groups.running)).toEqual(['entry:4'])
        expect(keys(groups.recent)).toEqual(['entry:1', 'entry:3', 'notice:msg'])
        expect(keys(groups.archive)).toEqual(['notice:ask', 'entry:5', 'entry:6'])
        expect(keys(rows.filter(archiveNotification))).toEqual(keys(groups.archive))
        // Every row lands in exactly one group.
        expect([...groups.needs, ...groups.running, ...groups.recent, ...groups.archive]).toHaveLength(rows.length)
    })

    it('shows cancelled actions as neutral finished rows, including old records', () => {
        const rows = notificationRows([entry(1, 'cancelled'), entry(2, 'failed', {cancelled: true})], [], null)
        expect(rows.map(row => row.kind)).toEqual(['cancelled', 'cancelled'])
        expect(rows[1].detail).toContain('Cancelled')
        expect(rows.every(sweepable)).toBe(true)
        expect(notificationSummary(rows)).toMatchObject({failed: 0, finished: 2})
    })

    it('shows short container names but retains notification targets', () => {
        const view = {repos: [{prefix: 'alpha', containers: [{name: 'alpha-dev', short_name: 'work (dev)', job: null}]}]} as never
        const rows = dashboardNotificationRows({actionsDisabled: false, view, actionEntries: [entry(1, 'running', {target: 'alpha-dev', argv: ['restart', 'alpha-dev']})]})
        expect(rows[0]).toMatchObject({title: 'restart work (dev)', detail: 'running · work (dev)', target: 'alpha-dev'})
    })
    it('qualifies colliding short names across repositories without changing targets', () => {
        const view = {repos: ['alpha', 'beta'].map(prefix => ({prefix, containers: [{name: `${prefix}-main`, short_name: 'main', job: null}]}))} as never
        const rows = dashboardNotificationRows({actionsDisabled: false, view, actionEntries: ['alpha', 'beta'].map((prefix, index) => entry(index, 'running', {target: `${prefix}-main`, argv: ['restart', `${prefix}-main`]}))})
        expect(rows.map(row => [row.title, row.detail, row.target])).toEqual([
            ['restart alpha/main', 'running · alpha/main', 'alpha-main'],
            ['restart beta/main', 'running · beta/main', 'beta-main'],
        ])
    })
    it('sweeps failed jobs but leaves live jobs', () => {
        const view = {repos: [{prefix: 'alpha', containers: [
            {name: 'alpha-dead', short_name: 'dead', job: {label: 'failed', failed: true}},
            {name: 'alpha-live', short_name: 'live', job: {label: 'creating', failed: false}},
        ]}]} as never
        const plan = sweepPlan(dashboardNotificationRows({actionsDisabled: false, view}))
        expect(plan.jobTargets).toEqual(['alpha-dead'])
    })

    it('qualifies colliding lifecycle job names without changing job action targets', () => {
        const view = {repos: ['alpha', 'beta'].map(prefix => ({prefix, containers: [{name: `${prefix}-main`, short_name: 'main', job: {label: 'creating', failed: false}}]}))} as never
        const rows = dashboardNotificationRows({actionsDisabled: false, view})
        expect(rows.map(row => [row.title, row.target, row.job?.container])).toEqual([
            ['alpha/main', 'alpha-main', 'alpha-main'], ['beta/main', 'beta-main', 'beta-main'],
        ])
    })
    it('shortens only whole target tokens, never paths, other identities or replacement labels', () => {
        const view = {repos: [{containers: [{name: 'alpha-dev', short_name: 'work (dev)', job: null}]}]} as never
        const rows = dashboardNotificationRows({actionsDisabled: false, view, actionEntries: [entry(1, 'failed', {
            target: 'alpha-dev', argv: ['exec', 'alpha-dev', '/home/alpha-dev/log', 'alpha-dev-long'],
            error: 'alpha-dev: failed reading /home/alpha-dev/log; alpha-dev-long is fine',
        })]})
        expect(rows[0]?.title).toBe('exec work (dev) /home/alpha-dev/log alpha-dev-long')
        expect(rows[0]?.detail).toBe('work (dev): failed reading /home/alpha-dev/log; alpha-dev-long is fine')
    })
    it('is quiet with no actions, questions or refusal', () => {
        const summary = notificationSummary(notificationRows([], [], null))
        expect(summary).toMatchObject({severity: null, running: 0, questions: 0, failed: 0, finished: 0, total: 0})
    })

    it('excludes archive entries from the badge and counts important entries', () => {
        for (const state of ['done', 'cancelled']) {
            const rows = notificationRows([entry(1, state)], [], null)
            expect(notificationSummary(rows)).toMatchObject({severity: null, unread: 0})
            expect(attentionCount(rows)).toBe(0)
        }
        expect(notificationSummary(notificationRows([entry(1, 'done')], [question(7, 'Merge?')], null)).severity).toBe('attention')
        expect(notificationSummary(notificationRows([entry(1, 'done'), entry(2, 'failed')], [question(7, 'Merge?')], null)).severity).toBe('failed')
        expect(notificationSummary(notificationRows([entry(2, 'interrupted')], [], null)).severity).toBe('failed')
    })

    it('runs without a severity of its own, and an awaiting entry needs you', () => {
        const running = notificationSummary(notificationRows([entry(1, 'running')], [], null))
        expect(running).toMatchObject({severity: null, running: 1})
        const waiting = notificationRows([entry(1, 'awaiting')], [], null)
        expect(notificationSummary(waiting)).toMatchObject({severity: 'attention', questions: 1, running: 0})
        expect(waiting[0]?.detail).toBe('Waiting for answer · box-1')
    })

    it('counts a refused request as failed', () => {
        const rows = notificationRows([], [], 'Container is busy')
        expect(rows).toEqual([expect.objectContaining({kind: 'failed', title: 'Action refused', detail: 'Container is busy'})])
        expect(notificationSummary(rows)).toMatchObject({severity: 'failed', failed: 1, total: 1})
    })

    it('shows an entry with a pending question once, as the question', () => {
        const rows = notificationRows([entry(9, 'awaiting', {argv: ['merge', 'alpha'], target: 'alpha'})], [question(9, 'Merge now?'), question(4, 'Token?')], null)
        expect(rows.map(row => [row.kind, row.title])).toEqual([['question', 'Merge now?'], ['question', 'Token?']])
        expect(rows[0]).toMatchObject({detail: 'Waiting for answer · alpha · merge alpha', question: {entry_id: 9}, entry: {entry_id: 9}})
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
        expect(notificationSummary(answered)).toMatchObject({severity: 'failed', unread: 1})
    })

    it('names the target of every row', () => {
        const rows = notificationRows([entry(9, 'awaiting', {target: 'alpha'}), entry(2, 'running')], [question(9, 'Merge?'), {...question(4, 'Token?'), prompt: {...question(4, 'Token?').prompt, context: {repo: 'repo-a'}}}], null)
        expect(rows.map(row => row.target)).toEqual(['alpha', 'repo-a', 'box-2'])
    })

    it('gives each row its actions: Answer, Open, Log while there is output or work; Stop and X apart', () => {
        const controls = (entries: ActionEntry[], questions: PendingCommandQuestion[] = [], refusal: string | null = null) =>
            notificationRows(entries, questions, refusal).map(row => { const c = rowControls(row); return [c.actions, c.stop, !!c.dismiss] })
        expect(controls([entry(1, 'running')])).toEqual([[['log'], true, false]])
        // A terminal-started entry the web policy may not dismiss may not be stopped; queued and finished ones have no Stop.
        expect(controls([entry(1, 'running', {dismissable: false})])).toEqual([[['log'], false, false]])
        expect(controls([entry(1, 'queued', {finished: false})])).toEqual([[['log'], false, false]])
        expect(controls([entry(1, 'failed')])).toEqual([[['log'], false, true]])
        expect(controls([entry(1, 'done', {output: 'ok\n'})])).toEqual([[['log'], false, true]])
        expect(controls([entry(1, 'done')])).toEqual([[[], false, true]])
        expect(controls([entry(9, 'awaiting')], [question(9, 'Merge?')])).toEqual([[['answer'], true, true]])
        expect(controls([entry(9, 'awaiting', {output: 'x'})], [question(9, 'Merge?')])).toEqual([[['answer', 'log'], true, true]])
        expect(controls([], [question(4, 'Token?')])).toEqual([[['answer'], false, true]])
        expect(controls([], [], 'Busy')).toEqual([[[], false, true]])
    })

    it('words the summary', () => {
        const rows = notificationRows([entry(1, 'done'), entry(2, 'failed'), entry(3, 'running')], [question(5, 'Name?')], null)
        expect(activityParts(notificationSummary(rows))).toEqual(['1 running', '1 failed', '1 finished'])
        expect(questionsText(1)).toBe('1 question waiting')
        expect(questionsText(2)).toBe('2 questions waiting')
    })

    const notice = (fields: Partial<UserNotification>): UserNotification => ({key: 'k', type: 'agent', container: 'alpha-one', session: null, title: 'Notice', body: null,
        created_at: '2026-11-28T12:00:00Z', resolved: false, prefix: 'alpha', repo_root: null, agent: null, source: null, ...fields})

    it('does not duplicate a command question already in the queue', () => {
        const rows = notificationRows([], [question(1, 'Continue?')], null, [notice({type: 'questions', key: '["command_question","1","1"]'})])
        expect(rows).toHaveLength(1)
        expect(rows[0]?.question?.prompt.question).toBe('Continue?')
    })

    it('lists unresolved notices with a kind each and counts every row but running work', () => {
        const rows = notificationRows([entry(1, 'running'), entry(2, 'done')], [], null, [
            notice({key: '["action","2"]', type: 'action_succeeded', title: 'Action succeeded: restart box-2'}),
            notice({key: '["action","8"]', type: 'action_failed', title: 'Action failed: stop x'}),
            notice({key: 'msg', type: 'agent', title: 'Build finished'}),
            notice({key: 'child', type: 'child', title: 'child done'}),
            notice({key: 'wait', type: 'waiting', session: 's1', agent: 'claude', title: 'waiting'}),
            notice({key: 'gone', title: 'resolved', resolved: true}),
        ])
        expect(rows.map(row => [row.title, row.kind])).toEqual([
            ['waiting', 'waiting'], ['restart box-1', 'running'], ['Action failed: stop x', 'failed'],
            ['restart box-2', 'done'], ['Build finished', 'message'], ['child done', 'message'],
        ])
        expect(attentionCount(rows)).toBe(2)
        const summary = notificationSummary(rows)
        expect(summary).toMatchObject({waiting: 1, running: 1, failed: 1, finished: 1, messages: 2})
        expect(activityParts(summary)).toEqual(['1 waiting', '1 running', '1 failed', '1 finished', '2 messages'])
    })

    it('keeps the log of a read action failure without counting it as unread', () => {
        const rows = notificationRows([entry(2, 'failed')], [], null, [
            notice({key: '["action","2"]', type: 'action_failed', resolved: true}),
        ])
        expect(rows.map(row => row.key)).toEqual(['entry:2'])
        expect(rowControls(rows[0]!).actions).toEqual(['log'])
        expect(attentionCount(rows)).toBe(0)
        expect(notificationSummary(rows)).toMatchObject({failed: 1, unread: 0, severity: null})
    })

    it('counts a waiting session once when its question set is also waiting', () => {
        const rows = notificationRows([], [], null, [
            notice({key: 'wait', type: 'waiting', session: 's1', agent: 'claude', title: 'waiting'}),
            notice({key: 'ask', type: 'questions', session: 's1', agent: 'claude', title: 'has questions'}),
            notice({key: 'other', type: 'waiting', session: 's2', agent: 'claude', title: 'other waiting'}),
        ])
        expect(rows.map(row => row.title)).toEqual(['has questions', 'other waiting'])
        expect(attentionCount(rows)).toBe(2)
    })

    it('keeps a waiting agent and an unread message as attention and information', () => {
        expect(notificationSummary(notificationRows([], [], null, [notice({type: 'waiting', session: 's1'})]))).toMatchObject({severity: 'attention', unread: 1})
        const message = notificationRows([], [], null, [notice({})])
        expect(notificationSummary(message)).toMatchObject({severity: null, unread: 0})
        expect(attentionCount(message)).toBe(0)
        expect(notificationSummary(message, new Set(message.map(seenKey)))).toMatchObject({severity: null, unread: 0})
    })

    it('offers Open and X on every notice, waiting agents and question sets too, and sweeps one-shot notices with finished work', () => {
        const rows = notificationRows([entry(1, 'running'), entry(2, 'done')], [], 'refused', [
            notice({key: 'msg'}), notice({key: 'ask', type: 'questions', session: 's1', title: 'q'}), notice({key: 'wait', type: 'waiting', session: 's2', title: 'w'}),
        ])
        const byKey = (key: string) => rowControls(rows.find(row => row.key === key)!)
        for (const key of ['msg', 'ask', 'wait']) expect(byKey(`notice:${key}`)).toEqual({actions: ['open'], primary: 'open', stop: false, dismiss: {kind: 'notice', key}})
        expect(rows.filter(sweepable).map(row => row.key)).toEqual(['refusal', 'entry:2', 'notice:msg'])
    })

    describe('prompt cache cooling notices', () => {
        const cooling = notice({key: 'cool', type: 'cache_cooling', session: 's1', agent: 'claude', title: 'cache cooling'})
        const sources = (notifications: UserNotification[], enabled_types?: UserNotification['type'][]) => ({actionsDisabled: true, notifications,
            notificationSettings: enabled_types ? {browser_enabled: false, enabled_types, toast_types: []} : null})

        it('are listed regardless of the login choice', () => {
            expect(dashboardNotificationRows(sources([cooling])).map(row => row.key)).toEqual(['notice:cool'])
            expect(dashboardNotificationRows(sources([cooling], ['waiting', 'questions'])).map(row => row.key)).toEqual(['notice:cool'])
            expect(dashboardNotificationRows(sources([cooling], ['cache_cooling'])).map(row => row.key)).toEqual(['notice:cool'])
        })

        it('never raise the tab count, unread or attention', () => {
            const rows = dashboardNotificationRows(sources([cooling], ['cache_cooling']))
            expect(attentionCount(rows)).toBe(0)
            expect(notificationSummary(rows)).toMatchObject({severity: null, unread: 0})
        })

        it('give way to the same session waiting or asking', () => {
            const waiting = notice({key: 'wait', type: 'waiting', session: 's1', agent: 'claude', title: 'waiting'})
            const asking = notice({key: 'ask', type: 'questions', session: 's1', agent: 'claude', title: 'questions'})
            const other = {...cooling, key: 'cool2', session: 's2'}
            expect(dashboardNotificationRows(sources([waiting, cooling, other], ['cache_cooling'])).map(row => row.key)).toEqual(['notice:wait', 'notice:cool2'])
            expect(dashboardNotificationRows(sources([asking, cooling], ['cache_cooling'])).map(row => row.key)).toEqual(['notice:ask'])
        })

        it('can be dismissed, by its × and by the sweep, with Open as its action', () => {
            const [row] = dashboardNotificationRows(sources([cooling], ['cache_cooling']))
            expect(rowDismissal(row!)).toEqual({kind: 'notice', key: 'cool'})
            expect(sweepable(row!)).toBe(true)
            expect(rowControls(row!).actions).toEqual(['open'])
        })
    })

    it('lists only notices while commands are disabled', () => {
        const rows = dashboardNotificationRows({actionsDisabled: true, actionEntries: [entry(1, 'done')], commandQuestions: [question(1, 'Go?')], actionNotice: 'refused', notifications: [notice({})]})
        expect(rows.map(row => row.key)).toEqual(['notice:k'])
    })
})

describe('archived notifications (#239 dismiss model)', () => {
    const notice = (fields: Partial<UserNotification>): UserNotification => ({key: 'k', type: 'agent', container: 'alpha-one', session: null, title: 'Notice', body: null,
        created_at: '2026-11-28T12:00:00Z', resolved: false, prefix: 'alpha', repo_root: null, agent: null, source: null, ...fields})
    const commandNotice = (archived: boolean, question_id = 1) => notice({key: `["command_question","9","${question_id}"]`, type: 'questions', archived})

    it('archives a dismissed command question: still answerable, no longer attention', () => {
        const rows = notificationRows([entry(9, 'awaiting')], [question(9, 'Merge?')], null, [commandNotice(true)])
        expect(rows).toHaveLength(1)
        expect(rows[0]).toMatchObject({kind: 'question', archived: true})
        expect(rows.filter(archiveNotification)).toHaveLength(1)
        expect(rowControls(rows[0]!).actions).toContain('answer')
        // Already put aside: no X in the archive.
        expect(rowDismissal(rows[0]!)).toBeNull()
        expect(attentionCount(rows)).toBe(0)
        expect(notificationGroups(rows).needs).toEqual([])
        expect(notificationSummary(rows)).toMatchObject({severity: null, unread: 0, questions: 0})
        // Clear archive puts away finished work only: an archived question is not swept.
        expect(sweepable(rows[0]!)).toBe(false)
    })

    it('treats a new question of the same command as active', () => {
        const next = {...question(9, 'Really?'), question_id: 2}
        const rows = notificationRows([entry(9, 'awaiting')], [next], null, [commandNotice(true, 1), commandNotice(false, 2)])
        expect(rows[0]).toMatchObject({kind: 'question'})
        expect(rows[0]!.archived).toBeFalsy()
        expect(notificationSummary(rows)).toMatchObject({severity: 'attention', questions: 1})
    })

    it('archives a dismissed question set and waiting agent of a session', () => {
        const rows = notificationRows([], [], null, [
            notice({key: 'ask', type: 'questions', session: 's1', agent: 'claude', title: 'has questions', archived: true}),
            notice({key: 'wait', type: 'waiting', session: 's2', agent: 'claude', title: 'waiting', archived: true}),
            notice({key: 'other', type: 'waiting', session: 's3', agent: 'claude', title: 'other waiting'}),
        ])
        expect(rows.filter(archiveNotification).map(row => row.title)).toEqual(['has questions', 'waiting'])
        expect(attentionCount(rows)).toBe(1)
        expect(notificationSummary(rows)).toMatchObject({severity: 'attention', waiting: 1, questions: 0, unread: 1})
    })

    it('files an acknowledged failure in the archive', () => {
        const rows = notificationRows([entry(2, 'failed'), entry(3, 'failed')], [], null, [notice({key: '["action","2"]', type: 'action_failed', resolved: true})])
        expect(rows.filter(archiveNotification).map(row => row.key)).toEqual(['entry:2'])
        expect(notificationSummary(rows).severity).toBe('failed')
        expect(attentionCount(rows)).toBe(1)
    })
})

describe('row controls and dismissal (#239)', () => {
    const entry = (fields: Partial<ActionEntry>): ActionEntry => ({entry_id: 1, argv: ['stop', 'a'], target: 'a', origin: 'Phone', state: 'done', finished: true, ...fields})
    const notice = (fields: Partial<UserNotification>): UserNotification => ({key: 'k', type: 'agent', container: 'a', session: null, title: 'T', body: null, created_at: '2026-11-28T12:00:00Z', resolved: false, prefix: 'alpha', repo_root: null, agent: null, source: null, ...fields})
    const q: PendingCommandQuestion = {entry_id: 1, question_id: 1, can_answer: true, reason: null, show_now: false, prompt: {id: 1, kind: 'confirm', question: 'Sure?', options: [], context: {}}}
    const first = (entries: ActionEntry[], questions: PendingCommandQuestion[] = [], refusal: string | null = null, notices: UserNotification[] = []) => notificationRows(entries, questions, refusal, notices)[0]!
    const actionKey = (id: number) => JSON.stringify(['action', String(id)])

    it('archives a pending question through its own notice, and never offers X on running work', () => {
        expect(rowDismissal(first([entry({state: 'awaiting', finished: false})], [q]))).toEqual({kind: 'notice', key: '["command_question","1","1"]'})
        expect(rowDismissal(first([], [{...q, entry_id: 4, question_id: 2}]))).toEqual({kind: 'notice', key: '["command_question","4","2"]'})
        expect(rowDismissal(first([entry({state: 'running', finished: false, output: 'x'})]))).toBeNull()
        expect(rowDismissal(first([entry({state: 'queued', finished: false})]))).toBeNull()
    })

    it('acknowledges a failure into the archive, then removes it from there', () => {
        expect(rowDismissal(first([entry({state: 'failed', error: 'x', output: 'boom'})]))).toEqual({kind: 'notice', key: actionKey(1)})
        expect(rowDismissal(first([entry({state: 'interrupted'})]))).toEqual({kind: 'notice', key: actionKey(1)})
        // A terminal-started failure is acknowledged too: X archives what the web may not remove.
        expect(rowDismissal(first([entry({state: 'failed', dismissable: false})]))).toEqual({kind: 'notice', key: actionKey(1)})
        const acknowledged = [notice({key: actionKey(1), type: 'action_failed', resolved: true})]
        expect(rowDismissal(first([entry({state: 'failed'})], [], null, acknowledged))).toEqual({kind: 'entry', entryId: 1})
        expect(rowDismissal(first([entry({state: 'failed', dismissable: false})], [], null, acknowledged))).toBeNull()
    })

    it('archives finished and cancelled work through its notice, and removes it from the archive', () => {
        expect(rowDismissal(first([entry({})], [], null, [notice({key: actionKey(1), type: 'action_succeeded'})]))).toEqual({kind: 'notice', key: actionKey(1)})
        expect(rowDismissal(first([entry({dismissable: false})], [], null, [notice({key: actionKey(1), type: 'action_succeeded'})]))).toEqual({kind: 'notice', key: actionKey(1)})
        // Without a notice of its own (a cancelled command never gets one) the service acknowledges it.
        expect(rowDismissal(first([entry({})]))).toEqual({kind: 'notice', key: actionKey(1)})
        expect(rowDismissal(first([entry({state: 'cancelled'})]))).toEqual({kind: 'notice', key: actionKey(1)})
        // A terminal-started entry the web may not remove is archived all the same.
        expect(rowDismissal(first([entry({state: 'cancelled', dismissable: false})]))).toEqual({kind: 'notice', key: actionKey(1)})
        expect(rowDismissal(first([entry({dismissable: false})]))).toEqual({kind: 'notice', key: actionKey(1)})
        const acknowledged = [notice({key: actionKey(1), type: 'action_succeeded', resolved: true})]
        expect(rowDismissal(first([entry({})], [], null, acknowledged))).toEqual({kind: 'entry', entryId: 1})
        expect(rowDismissal(first([entry({state: 'cancelled', dismissable: false})], [], null, acknowledged))).toBeNull()
    })

    it('dismisses the refusal locally and a failed job by its own clear item', () => {
        expect(rowDismissal(first([], [], 'Busy'))).toEqual({kind: 'refusal'})
        const job = (kind: 'running' | 'failed', items: {id: string; job_action: 'log' | 'clear' | 'cancel'; disabled?: boolean}[]): NotificationRow =>
            ({key: 'job:box', kind, title: 'box', detail: '', target: 'box', job: {container: 'box', items: items.map(item => ({label: item.id, section: '', danger: false, ...item}))}})
        expect(rowControls(job('failed', [{id: 'clear', job_action: 'clear'}, {id: 'log', job_action: 'log'}]))).toEqual({actions: ['log'], primary: 'log', stop: false, dismiss: {kind: 'job', itemId: 'clear'}})
        expect(rowControls(job('running', [{id: 'log', job_action: 'log'}, {id: 'cancel', job_action: 'cancel'}]))).toEqual({actions: ['log'], primary: 'log', stop: true, dismiss: null})
        expect(rowControls(job('running', [{id: 'cancel', job_action: 'cancel', disabled: true}]))).toEqual({actions: [], primary: undefined, stop: false, dismiss: null})
    })

    it('lays out at most three buttons: Stop, one action or a ⋮ menu, X', () => {
        const layout = (row: NotificationRow) => controlButtons(rowControls(row))
        const awaiting = entry({state: 'awaiting', finished: false, output: 'x'})
        // A question with a log and Stop: Stop, ⋮ (Answer, Show log), X.
        expect(layout(first([awaiting], [q]))).toEqual(['stop', 'menu', 'dismiss'])
        expect(layout(first([entry({state: 'awaiting', finished: false})], [q]))).toEqual(['stop', 'action', 'dismiss'])
        expect(layout(first([entry({state: 'running', finished: false})]))).toEqual(['stop', 'action'])
        expect(layout(first([entry({state: 'running', finished: false, dismissable: false})]))).toEqual(['action'])
        expect(layout(first([entry({state: 'failed', output: 'x'})]))).toEqual(['action', 'dismiss'])
        expect(layout(first([entry({})]))).toEqual(['dismiss'])
        expect(layout(first([], [], null, [notice({type: 'waiting', session: 's'})]))).toEqual(['action', 'dismiss'])
        expect(layout(first([], [], 'Busy'))).toEqual(['dismiss'])
        expect(layout(first([entry({dismissable: false})]))).toEqual(['dismiss'])
    })

    it('dismisses every active row with an X at once, leaving running work and the archive alone', () => {
        const rows = notificationRows([entry({entry_id: 1}), entry({entry_id: 2, state: 'failed'}), entry({entry_id: 3, state: 'running', finished: false}),
            entry({entry_id: 4, state: 'awaiting', finished: false}), entry({entry_id: 6, state: 'failed'})], [{...q, entry_id: 4}], 'Busy',
            [notice({key: 'msg'}), notice({key: actionKey(6), type: 'action_failed', resolved: true})])
        expect(dismissAllPlan(rows)).toEqual({noticeKeys: ['["command_question","4","1"]', actionKey(2), actionKey(1), 'msg'], jobTargets: [], refusal: true, count: 5})
        expect(dismissAllPlan([])).toEqual({noticeKeys: [], jobTargets: [], refusal: false, count: 0})
    })

    it('plans a sweep: finished entries, one-shot notices and the refusal go; questions and waiting rows stay and are counted', () => {
        const rows = notificationRows([entry({entry_id: 1, state: 'done'}), entry({entry_id: 2, state: 'failed'}), entry({entry_id: 3, state: 'running', finished: false}), entry({entry_id: 4, state: 'awaiting', finished: false})], [question(5, 'Merge?')], 'Busy')
        expect(sweepPlan(rows)).toEqual({entryIds: [2, 1], noticeKeys: [], jobTargets: [], refusal: true, remaining: 2})
        expect(sweepPlan([])).toEqual({entryIds: [], noticeKeys: [], jobTargets: [], refusal: false, remaining: 0})
    })

    it('never sweeps an entry the server marks not dismissable', () => {
        const kept = entry({entry_id: 6, state: 'done', dismissable: false})
        const rows = notificationRows([kept, entry({entry_id: 7, state: 'done'}), entry({entry_id: 8, state: 'done', dismissable: true})], [], null)
        const keptRow = rows.find(row => row.entry?.entry_id === 6)!
        expect(sweepable(keptRow)).toBe(false)
        expect(rowControls(keptRow).actions).toEqual([])
        expect(sweepPlan(rows).entryIds).toEqual([7, 8])
        // not an answer-needing row, so it is not counted as having stayed
        expect(sweepPlan(rows).remaining).toBe(0)
        const withOutput = notificationRows([entry({entry_id: 9, state: 'done', dismissable: false, output: 'x'})], [], null)[0]!
        expect(rowControls(withOutput).actions).toEqual(['log'])
    })

    it('words the notice with the count, and says nothing when no row stayed', () => {
        expect(sweepNotice(0)).toBe('')
        expect(sweepNotice(1)).toBe('1 notification needs an answer and stayed.')
        expect(sweepNotice(3)).toBe('3 notifications need an answer and stayed.')
    })
})
