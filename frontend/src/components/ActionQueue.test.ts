import {config, flushPromises, mount} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {afterEach, describe, expect, it, vi} from "vitest"
import {PROTOCOL_VERSION} from '../protocol'
import {DASHBOARD, Dashboard} from "../dashboard"
import ActionQueue from "./ActionQueue.vue"
import {jobMenuItems} from '../actionNotifications'
import {menuItem} from '../test-builders'
import type {ActionEntry, ActionMenuEntry, ActionMenuItem, ContainerRow, PendingCommandQuestion, UserNotification} from "../protocol"
import {createMemoryHistory} from "vue-router"
import {createAppRouter} from "../router"
import {clearToken, setToken} from "../api"

/** Opens the actions menu of the row `title` and returns its items' labels, optionally picking one. */
async function rowMenu(panel: () => {get(selector: string): {trigger(event: string): Promise<void>}}, title: string, pick?: string): Promise<string[]> {
    const direct = Array.from(document.querySelectorAll<HTMLButtonElement>('.row-controls button')).find(button => button.getAttribute('aria-label')?.endsWith(`: ${title}`) && !button.getAttribute('aria-label')?.startsWith('Stop: '))
    if (direct) {
        expect(direct.textContent?.trim()).toBe('')
        expect(direct.title).toBe(direct.getAttribute('aria-label'))
        const label = direct.getAttribute('aria-label')!.slice(0, -(`: ${title}`.length))
        if (pick) { expect(label).toBe(pick); direct.click(); await flushPromises() }
        return [label]
    }
    await panel().get(`[aria-label="Actions for ${title}"]`).trigger('click')
    await flushPromises()
    const items = Array.from(document.querySelectorAll<HTMLElement>('[role="menuitem"]'))
    const labels = items.map(item => item.textContent?.trim() ?? '')
    if (pick) items.find(item => item.textContent?.trim() === pick)!.click()
    else document.querySelector('[role="menu"]')?.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))
    await flushPromises()
    return labels
}
const controls = (row: {findAll(selector: string): {attributes(name: string): string | undefined}[]}) => row.findAll('.list-row-trailing button').map(button => button.attributes('aria-label'))

const mounted: {unmount(): void}[] = []
afterEach(() => { for (const wrapper of mounted.splice(0)) wrapper.unmount(); clearToken() })

const running: ActionEntry = {entry_id: 1, argv: ['destroy', 'feat-x'], target: 'feat-x', origin: 'Phone', state: 'running', finished: false, output: 'Stopping\n'}
const failed: ActionEntry = {entry_id: 2, argv: ['fork', 'review-2'], target: 'review-2', origin: 'Boox', state: 'failed', finished: true, error: 'disk quota', output: 'boom\n'}
const done: ActionEntry = {entry_id: 3, argv: ['git', 'pull', 'child-1'], target: 'child-1', origin: 'Phone', state: 'done', finished: true}
const question: PendingCommandQuestion = {entry_id: 9, question_id: 1, can_answer: true, reason: null, show_now: false, prompt: {id: 1, kind: 'confirm', question: 'Merge child-3?', options: [], context: {container: 'orchestrator'}}}

function sheet(setup: (dashboard: Dashboard) => void = () => {}, openArchive = true) {
    const sent: unknown[] = []
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send(message) { sent.push(message) }}))
    dashboard.start()
    dashboard.state.actionsDisabled = false
    dashboard.state.actionEntries = [done, failed, running]
    dashboard.state.commandQuestions = [question]
    dashboard.state.questionQueueOpen = true
    setup(dashboard)
    const wrapper = mount(ActionQueue, {attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    const panel = () => wrapper.get('[role="dialog"][aria-label="Notifications"]')
    const disclosure = panel().find('button.disclosure')
    if (openArchive && disclosure.exists()) void disclosure.trigger('click')
    const titles = () => panel().findAll('.notification-row .list-row-title').map(title => title.text())
    const chip = (name: string) => panel().findAll('.filter-chip').find(button => button.text().startsWith(name))!
    return {wrapper, dashboard, sent, panel, titles, chip}
}

describe("Notification sheet", () => {
    const notice = (fields: Partial<UserNotification>): UserNotification => ({key: 'k', type: 'agent', container: 'alpha-one', session: null, title: 'Notice', body: null,
        created_at: '2026-11-28T12:00:00Z', resolved: false, prefix: 'alpha', repo_root: null, agent: null, source: null, ...fields})

    it('keeps archive rows behind a collapsed disclosure and clears only the archive', async () => {
        const {panel, titles, sent, dashboard} = sheet(dashboard => {
            dashboard.state.notifications = [notice({key: 'msg', title: 'Build report'})]
        }, false)
        await flushPromises()
        expect(titles()).toEqual(['Merge child-3?', 'destroy feat-x', 'fork review-2'])
        const disclosure = panel().get('button.disclosure[aria-expanded="false"]')
        expect(disclosure.text()).toBe('Archive (2)')
        await disclosure.trigger('click')
        expect(panel().get('[aria-label="Archive"]').findAll('.notification-row').map(row => row.get('.list-row-title').text())).toEqual(['git pull child-1', 'Build report'])
        await panel().get('button[aria-label="Clear archive"]').trigger('click')
        expect(sent.at(-1)).toMatchObject({type: 'clear_finished', entry_ids: [3], notice_keys: ['msg']})
        expect(dashboard.state.pendingDismiss).not.toContain('entry:2')
        expect(titles()).toEqual(['Merge child-3?', 'destroy feat-x', 'fork review-2'])
    })

    it('files archived questions and acknowledged failures in the archive, still answerable', async () => {
        const {panel, titles, sent, dashboard} = sheet(dashboard => {
            dashboard.state.notifications = [
                notice({key: '["command_question","9","1"]', type: 'questions', container: '', title: 'jailbee merge', archived: true}),
                notice({key: '["action","2"]', type: 'action_failed', resolved: true}),
                notice({key: 'ask', type: 'questions', session: 's1', agent: 'claude', title: 'has questions', archived: true}),
            ]
        }, false)
        await flushPromises()
        expect(titles()).toEqual(['destroy feat-x'])
        const disclosure = panel().get('button.disclosure[aria-expanded="false"]')
        expect(disclosure.text()).toBe('Archive (4)')
        await disclosure.trigger('click')
        const archive = () => panel().get('[aria-label="Archive"]').findAll('.notification-row').map(row => row.get('.list-row-title').text())
        expect(archive()).toEqual(['Merge child-3?', 'has questions', 'fork review-2', 'git pull child-1'])
        // Answerable from the archive.
        await panel().get('[aria-label="Archive"]').get('.notification-row button[aria-label="Answer: Merge child-3?"]').trigger('click')
        await flushPromises()
        expect(dashboard.state.activeQuestion).toMatchObject({entry_id: 9, question_id: 1})
        // Clear archive leaves the questions alone.
        await panel().get('button[aria-label="Clear archive"]').trigger('click')
        expect(sent.at(-1)).toMatchObject({type: 'clear_finished', entry_ids: [2, 3], notice_keys: []})
    })

    it("shows local exact and relative notice and action times, refreshed without a new snapshot", async () => {
        vi.useFakeTimers({toFake: ['Date', 'setInterval', 'clearInterval']})
        vi.setSystemTime(new Date('2026-11-28T12:02:00Z'))
        try {
            const {panel} = sheet(dashboard => {
                dashboard.state.actionEntries = [{...running, timestamp: '2026-11-28T12:01:00Z'}, {...done, timestamp: '2026-11-26T12:00:00Z'}]
                dashboard.state.notifications = [notice({})]
            })
            await flushPromises()
            const times = () => panel().findAll('time')
            expect(times().map(time => time.text())).toEqual(['1 min ago', new Date('2026-11-26T12:00:00Z').toLocaleDateString(), '2 min ago'])
            expect(times()[2]!.attributes('datetime')).toBe('2026-11-28T12:00:00Z')
            expect(times()[2]!.attributes('title')).toBe(new Date('2026-11-28T12:00:00Z').toLocaleString())
            await vi.advanceTimersByTimeAsync(60_000)
            expect(times()[2]!.text()).toBe('3 min ago')
        } finally { vi.useRealTimers() }
    })

    it("does not invent times for old action entries, questions or refusals", async () => {
        const {panel} = sheet(dashboard => { dashboard.state.actionNotice = 'Request refused' })
        await flushPromises()
        expect(panel().findAll('.notification-row')).toHaveLength(5)
        expect(panel().findAll('time')).toHaveLength(0)
    })

    it("lists unresolved notices that no action row stands for, and opens or dismisses them", async () => {
        setToken('tok')
        const router = createAppRouter(createMemoryHistory())
        await router.push('/')
        const sent: unknown[] = []
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send(message) { sent.push(message) }}))
        dashboard.start()
        // Commands disabled by policy: the sheet still lists the notices the tab counts.
        dashboard.state.actionsDisabled = true
        dashboard.state.notifications = [
            notice({key: 'wait', type: 'waiting', session: 's1', agent: 'claude', title: 'alpha-one: session s1 is waiting'}),
            notice({key: 'msg', type: 'agent', title: 'Build finished', body: 'All green'}),
            notice({key: 'child', type: 'child', container: 'gone-child', title: 'gone-child: done'}),
            notice({key: 'seen', title: 'Resolved', resolved: true}),
        ]
        dashboard.state.questionQueueOpen = true
        const wrapper = mount(ActionQueue, {attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await flushPromises()
        const panel = () => wrapper.get('[role="dialog"][aria-label="Notifications"]')
        await panel().get('button.disclosure').trigger('click')
        const rows = panel().findAll('.notification-row')
        expect(rows.map(row => [row.get('.list-row-title').text(), row.attributes('data-kind'), controls(row)])).toEqual([
            // A still-waiting session cannot be dismissed and reserves no empty control slot.
            ['alpha-one: session s1 is waiting', 'waiting', ['Open: alpha-one: session s1 is waiting']],
            ['Build finished', 'message', ['Open: Build finished', 'Dismiss Build finished']],
            ['gone-child: done', 'message', ['Open: gone-child: done', 'Dismiss gone-child: done']],
        ])
        expect(rows[1]!.text()).toContain('All green')
        await panel().get('[aria-label="Dismiss gone-child: done"]').trigger('click')
        expect(sent.at(-1)).toMatchObject({type: 'resolve_notification', key: 'child'})
        expect(await rowMenu(panel, 'alpha-one: session s1 is waiting', 'Open')).toEqual(['Open'])
        await flushPromises()
        expect(router.currentRoute.value.name).toBe('session')
        expect(router.currentRoute.value.params).toMatchObject({prefix: 'alpha', agent: 'claude', sessionId: 's1'})
        expect(dashboard.state.questionQueueOpen).toBe(false)
    })

    it("clears finished work and one-shot notices together, leaving question sets", async () => {
        const {panel, sent} = sheet(dashboard => {
            dashboard.state.notifications = [notice({key: 'msg', title: 'Build finished'}), notice({key: 'ask', type: 'questions', session: 's1', agent: 'claude', title: 'Has questions'})]
        })
        await flushPromises()
        await panel().get('[aria-label="Clear archive"]').trigger('click')
        expect(sent.at(-1)).toMatchObject({type: 'clear_finished', notice_keys: ['msg'], entry_ids: [3]})
    })

    it("shows an action's notice once, as the action's own row", async () => {
        const {titles} = sheet(dashboard => { dashboard.state.notifications = [notice({key: '["action","2"]', type: 'action_failed', title: 'Action failed: fork review-2'})] })
        await flushPromises()
        expect(titles()).toEqual(['Merge child-3?', 'destroy feat-x', 'fork review-2', 'git pull child-1'])
    })

    it("is a side sheet listing questions, running, failed and finished rows with one action each", async () => {
        const {panel, titles} = sheet()
        await flushPromises()
        expect(panel().attributes('data-placement')).toBe('drawer')
        expect(titles()).toEqual(['Merge child-3?', 'destroy feat-x', 'fork review-2', 'git pull child-1'])
        // Menu on every row with actions; × only on finished entries (the failed one too), never on the question or running work.
        const actions = panel().findAll('.notification-row').map(controls)
        expect(actions).toEqual([['Answer: Merge child-3?'], ['Stop: destroy feat-x', 'Show log: destroy feat-x'], ['Show log: fork review-2', 'Dismiss fork review-2'], ['Dismiss git pull child-1']])
        expect(await rowMenu(panel, 'Merge child-3?')).toEqual(['Answer'])
        expect(await rowMenu(panel, 'destroy feat-x')).toEqual(['Show log'])
        // Finished entries keep Show log and Dismiss: no Stop.
        expect(await rowMenu(panel, 'fork review-2')).toEqual(['Show log'])
        expect(panel().get('.notification-row:nth-child(3)').text()).toContain('disk quota')
    })

    describe("background jobs", () => {
        const item = (id: string, label: string, icon: string, danger = false, job_action?: 'log' | 'clear' | 'cancel'): ActionMenuItem => menuItem(id, label, {danger, icon, ...(job_action ? {job_action} : {})})
        const container = (name: string, job: ContainerRow['job']): ContainerRow => ({name, short_name: name, agent: null, state: 'Running', phase: null, cells: [], depth: 0, orchestrator: false, child_count: 0, child: null, job})
        // Container menus as the server sends them: a live autostart offers cancel and the followed log, a dead one clear and the plain log.
        const menus: Record<string, ActionMenuEntry[]> = {
            'alpha-live': [item('open', 'Open shell', 'terminal'), item('log-f', 'Job log', 'job-log', false, 'log'), item('cancel', 'Cancel…', 'cancel', true, 'cancel'), {label: 'Git', items: [item('pull', 'Pull', 'git-pull')]}],
            'alpha-dead': [item('clear', 'Clear failed job', 'job-clear', false, 'clear'), item('log', 'Job log', 'job-log', false, 'log'), item('restart', 'Restart', 'restart')],
            'alpha-idle': [item('open', 'Open shell', 'terminal')],
        }
        const withJobs = (dashboard: Dashboard) => {
            dashboard.state.actionEntries = []
            dashboard.state.commandQuestions = []
            dashboard.state.actionMenus = menus
            dashboard.state.view = {seq: 1, gathered_at: '', columns: [], repos: [{prefix: 'alpha', containers: [
                container('alpha-live', {label: 'autostart:services#2', failed: false}),
                container('alpha-dead', {label: 'creating (dead)', failed: true}),
                container('alpha-idle', null),
            ]}]}
        }

        it("lists a row per job with its label, running or failed, and none for a container without one", async () => {
            const {panel, titles, chip} = sheet(withJobs)
            await flushPromises()
            expect(titles()).toEqual(['alpha-live', 'alpha-dead'])
            expect(panel().findAll('.notification-row').map(row => [row.attributes('data-kind'), row.text()])).toEqual([
                ['running', expect.stringContaining('autostart:services#2')], ['failed', expect.stringContaining('creating (dead)')],
            ])
            expect(chip('Running').text()).toContain('1')
            expect(chip('Failed').text()).toContain('1')
        })

        it("offers a live job its cancel and log, a dead one its clear and log, and no other menu entry", async () => {
            const {panel} = sheet(withJobs)
            await flushPromises()
            expect(await rowMenu(panel, 'alpha-live')).toEqual(['Job log', 'Cancel…'])
            expect(await rowMenu(panel, 'alpha-dead')).toEqual(['Clear failed job', 'Job log'])
            // A job row is derived from the snapshot: it has no dismissal.
            expect(panel().findAll('.notification-row').map(controls)).toEqual([['Actions for alpha-live'], ['Actions for alpha-dead']])
        })

        it("keeps log before cancel when container regrouping moves cancel first", async () => {
            const {panel, dashboard} = sheet(withJobs)
            dashboard.state.actionMenus = {...menus, 'alpha-live': [
                item('cancel', 'Cancel…', 'cancel', true, 'cancel'),
                item('log-f', 'Job log', 'job-log', false, 'log'),
            ]}
            await flushPromises()
            expect(await rowMenu(panel, 'alpha-live')).toEqual(['Job log', 'Cancel…'])
        })

        it("matches job entries by the server's job_action, not by icon", async () => {
            const lookalike = [item('log', 'Job log', 'job-log', false, 'log'), item('fake-log', 'Look-alike log', 'job-log'), item('fake-cancel', 'Look-alike cancel', 'cancel'), item('clear', 'Clear', 'job-clear', false, 'clear')]
            expect(jobMenuItems(lookalike).map(entry => entry.id)).toEqual(['log', 'clear'])
        })

        it("runs a picked entry as the container menu does, and drops the row with the job", async () => {
            const {panel, titles, sent, dashboard} = sheet(withJobs)
            await flushPromises()
            await rowMenu(panel, 'alpha-live', 'Cancel…')
            expect(sent.at(-1)).toMatchObject({type: 'run_menu_item', item_id: 'cancel'})
            await rowMenu(panel, 'alpha-dead', 'Clear failed job')
            expect(sent.at(-1)).toMatchObject({type: 'run_menu_item', item_id: 'clear'})
            dashboard.state.view = {...dashboard.state.view!, repos: [{prefix: 'alpha', containers: [container('alpha-live', null)]}]}
            await flushPromises()
            expect(titles()).toEqual([])
        })
    })

    it("asks before stopping a running entry and sends nothing until confirmed", async () => {
        const {panel, sent, dashboard} = sheet()
        await flushPromises()
        await panel().get('[aria-label="Stop: destroy feat-x"]').trigger('click')
        const stops = () => sent.filter(message => (message as {type: string}).type === 'stop_action')
        expect(stops()).toEqual([])
        const confirm = document.querySelector<HTMLElement>('[role="dialog"][aria-label="Confirm stop"]')!
        expect(confirm.textContent).toContain('destroy feat-x')
        confirm.querySelector<HTMLElement>('[data-action="confirm-stop"]')!.click()
        await flushPromises()
        expect(document.querySelector('[aria-label="Confirm stop"]')).toBeNull()
        const message = sent.at(-1) as {type: string; entry_id: number; request_id: string}
        expect(stops()).toHaveLength(1)
        expect(message).toMatchObject({type: 'stop_action', entry_id: 1, v: PROTOCOL_VERSION})
        // The row stays: only the server's interrupted state ends it.
        expect(panel().text().includes('destroy feat-x')).toBe(true)
        ;(dashboard as unknown as {handle(message: unknown): void}).handle({type: 'action_rejected', v: PROTOCOL_VERSION, request_id: message.request_id, reason: 'Entry unavailable or already finished'})
        expect(dashboard.state.actionNotice).toBe('Entry unavailable or already finished')
    })

    it("sends nothing when the stop confirmation is cancelled", async () => {
        const {panel, sent} = sheet()
        await flushPromises()
        await panel().get('[aria-label="Stop: destroy feat-x"]').trigger('click')
        document.querySelector<HTMLElement>('[aria-label="Confirm stop"] [data-action="cancel-stop"]')!.click()
        await flushPromises()
        expect(document.querySelector('[aria-label="Confirm stop"]')).toBeNull()
        expect(sent.filter(message => (message as {type: string}).type === 'stop_action')).toEqual([])
    })

    it("dismisses a finished entry without output from its row", async () => {
        const {panel, sent} = sheet()
        await flushPromises()
        await panel().get('[aria-label="Dismiss git pull child-1"]').trigger('click')
        expect(sent.at(-1)).toMatchObject({type: 'dismiss_actions', entry_id: 3})
    })

    it("removes a dismissed row at once, before any server reply, and restores it when the dismissal is refused", async () => {
        const {panel, titles, sent, dashboard} = sheet()
        await flushPromises()
        await panel().get('[aria-label="Dismiss git pull child-1"]').trigger('click')
        await flushPromises()
        expect(titles()).not.toContain('git pull child-1')
        const request = sent.at(-1) as {request_id: string}
        // The server refuses: the row returns and the refusal is listed.
        ;(dashboard as unknown as {handle(message: unknown): void}).handle({type: 'action_rejected', v: PROTOCOL_VERSION, request_id: request.request_id, reason: 'Still busy'})
        await flushPromises()
        expect(titles()).toContain('git pull child-1')
        expect(titles()).toContain('Action refused')
    })

    it("dismisses from the output dialog the same instant", async () => {
        const {wrapper, dashboard} = sheet()
        await flushPromises()
        dashboard.state.activeAction = 2
        dashboard.state.questionQueueOpen = false
        await flushPromises()
        const output = wrapper.get('[role="dialog"][aria-label="Action output"]')
        await output.get('[aria-label="Dismiss fork review-2"]').trigger('click')
        await flushPromises()
        expect(dashboard.state.pendingDismiss).toContain('entry:2')
        expect(wrapper.find('[role="dialog"][aria-label="Action output"]').exists()).toBe(false)
        expect(dashboard.state.activeAction).toBeNull()
    })

    it("keeps an awaiting entry's log beside its Answer", async () => {
        const awaiting: ActionEntry = {entry_id: 9, argv: ['merge', 'child-3'], target: 'orchestrator', origin: 'Phone', state: 'awaiting', finished: false, output: 'Checking\n'}
        const {panel} = sheet(dashboard => { dashboard.state.actionEntries = [awaiting] })
        await flushPromises()
        const row = panel().get('.notification-row')
        expect(controls(row)).toEqual(['Stop: Merge child-3?', 'Actions for Merge child-3?'])
        expect(await rowMenu(panel, 'Merge child-3?')).toEqual(['Answer', 'Show log'])
    })

    it("filters by chip, with counts, starting at the filter the menu chose", async () => {
        const {panel, titles, chip, dashboard} = sheet(dashboard => { dashboard.state.notificationFilter = 'failed' })
        await flushPromises()
        expect(panel().findAll('.filter-chip').map(button => button.text())).toEqual(['All', 'Running 1', 'Questions 1', 'Failed 1'])
        expect(chip('Failed').attributes('aria-pressed')).toBe('true')
        expect(titles()).toEqual(['fork review-2'])
        await chip('Running').trigger('click')
        expect(dashboard.state.notificationFilter).toBe('running')
        expect(titles()).toEqual(['destroy feat-x'])
        await chip('Questions').trigger('click')
        expect(titles()).toEqual(['Merge child-3?'])
        await chip('All').trigger('click')
        expect(titles()).toHaveLength(3)
        await panel().get('button.disclosure').trigger('click')
        expect(titles()).toHaveLength(4)
    })

    it("says so when a filter or the whole list is empty", async () => {
        const {panel, chip, dashboard} = sheet(dashboard => { dashboard.state.actionEntries = [done]; dashboard.state.commandQuestions = [] })
        await flushPromises()
        await chip('Failed').trigger('click')
        expect(panel().text()).toContain('Nothing here.')
        dashboard.state.actionEntries = []
        await chip('All').trigger('click')
        expect(panel().text()).toContain('No notifications.')
    })

    it("opens a question by activating its card without nesting the direct Answer button", async () => {
        const {panel, dashboard} = sheet()
        const open = vi.spyOn(dashboard, 'openQuestion')
        await flushPromises()
        const row = panel().findAll('.notification-row')[0]!
        const primary = row.get('button.list-row-link')
        expect(primary.attributes('aria-label')).toBe('Answer: Merge child-3?')
        await primary.trigger('click')
        expect(open).toHaveBeenCalledTimes(1)
        expect(open).toHaveBeenCalledWith(question)
        expect(primary.find('button').exists()).toBe(false)
        await row.get('[aria-label="Answer: Merge child-3?"]').trigger('click')
        expect(open).toHaveBeenCalledTimes(2)
        expect(panel().findAll('.notification-row')[1]!.find('button.list-row-link').exists()).toBe(false)
    })

    it("opens a session by activating its notification card", async () => {
        setToken('tok')
        const router = createAppRouter(createMemoryHistory())
        await router.push('/')
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.start()
        dashboard.state.notifications = [notice({type: 'waiting', session: 's1', agent: 'claude', title: 'Session waiting'})]
        dashboard.state.questionQueueOpen = true
        const wrapper = mount(ActionQueue, {attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await flushPromises()
        const primary = wrapper.find('.notification-row button.list-row-link')
        expect(primary.exists()).toBe(true)
        expect(primary.attributes('aria-label')).toBe('Open: Session waiting')
        expect(primary.find('button').exists()).toBe(false)
        await primary.trigger('click')
        await flushPromises()
        expect(router.currentRoute.value.name).toBe('session')
        expect(router.currentRoute.value.params).toEqual({prefix: 'alpha', agent: 'claude', sessionId: 's1'})
        expect(dashboard.state.questionQueueOpen).toBe(false)
    })

    it("answers a question from its row", async () => {
        const {panel, dashboard} = sheet()
        const open = vi.spyOn(dashboard, 'openQuestion')
        await flushPromises()
        await rowMenu(panel, 'Merge child-3?', 'Answer')
        expect(open).toHaveBeenCalledWith(question)
    })

    it("opens an action's log in the output dialog and closes the sheet", async () => {
        const {wrapper, panel, dashboard} = sheet()
        await flushPromises()
        await rowMenu(panel, 'fork review-2', 'Show log')
        expect(dashboard.state.questionQueueOpen).toBe(false)
        expect(dashboard.state.activeAction).toBe(2)
        const output = wrapper.get('[role="dialog"][aria-label="Action output"]')
        expect(output.get('[aria-label="Output for fork review-2"]').text()).toBe('boom')
        expect(output.find('[aria-label="Dismiss fork review-2"]').exists()).toBe(true)
    })

    it("clears finished actions and a refusal, and dismisses a refusal alone", async () => {
        const {panel, titles, sent, dashboard} = sheet(dashboard => { dashboard.state.actionNotice = 'Container is busy' })
        await flushPromises()
        expect(titles()).toContain('Action refused')
        await panel().get('[aria-label="Dismiss Action refused"]').trigger('click')
        expect(dashboard.state.actionNotice).toBeNull()
        dashboard.state.actionNotice = 'Again'
        await flushPromises()
        await panel().get('[aria-label="Clear archive"]').trigger('click')
        expect(sent.at(-1)).toMatchObject({type: 'clear_finished', entry_ids: [3]})
        expect(dashboard.state.actionNotice).toBe('Again')
    })

    it("clear finished hides the swept rows at once, counts the rows that stay, and a stale snapshot does not bring them back", async () => {
        const {panel, titles, dashboard} = sheet()
        await flushPromises()
        await panel().get('[aria-label="Clear archive"]').trigger('click')
        await flushPromises()
        expect(titles()).toEqual(['Merge child-3?', 'destroy feat-x', 'fork review-2'])
        expect(panel().text()).toContain('Clearing…')
        expect(panel().text()).not.toContain('needs an answer and stayed.')
        const handle = (message: unknown) => (dashboard as unknown as {handle(message: unknown): void}).handle(message)
        // A snapshot taken before the server saw the dismissals still lists the swept entries.
        handle({type: 'action_state', v: PROTOCOL_VERSION, entries: [done, failed, running]})
        await flushPromises()
        expect(titles()).toEqual(['Merge child-3?', 'destroy feat-x', 'fork review-2'])
        // A truly new finished entry appears, and the confirmed ones stay gone.
        handle({type: 'action_state', v: PROTOCOL_VERSION, entries: [running, {...done, entry_id: 7, argv: ['git', 'push', 'child-2']}]})
        await flushPromises()
        expect(titles()).toEqual(['Merge child-3?', 'destroy feat-x', 'git push child-2'])
    })

    it("clear finished sends no dismissal for an entry the server marks not dismissable", async () => {
        const kept: ActionEntry = {...done, entry_id: 8, argv: ['net', 'loose', 'feat-y'], target: 'feat-y', dismissable: false}
        const {panel, sent, titles} = sheet(dashboard => { dashboard.state.actionEntries = [done, kept, failed, running] })
        await flushPromises()
        expect(panel().find('[aria-label="Dismiss net loose feat-y"]').exists()).toBe(false)
        await panel().get('[aria-label="Clear archive"]').trigger('click')
        await flushPromises()
        expect(sent.at(-1)).toMatchObject({type: 'clear_finished', entry_ids: [3]})
        expect(titles()).toContain('net loose feat-y')
    })

    it("clear finished shows no notice when nothing needing an answer stays", async () => {
        const {panel} = sheet(dashboard => { dashboard.state.commandQuestions = [] })
        await flushPromises()
        await panel().get('[aria-label="Clear archive"]').trigger('click')
        await flushPromises()
        expect(panel().get('[role="status"]').text()).toBe('Clearing…')
    })

    it("marks what it shows as seen, so the menu button's dot goes quiet", async () => {
        const {dashboard} = sheet(dashboard => { dashboard.state.commandQuestions = [] })
        await flushPromises()
        expect(new Set(dashboard.state.seenNotifications)).toEqual(new Set(['entry:3:done:done', 'entry:2:failed:failed', 'entry:1:running:running']))
        dashboard.state.actionEntries = [...dashboard.state.actionEntries, {...done, entry_id: 4}]
        await flushPromises()
        expect(dashboard.state.seenNotifications).toContain('entry:4:done:done')
        dashboard.state.questionQueueOpen = false
        await flushPromises()
        dashboard.state.actionEntries = [...dashboard.state.actionEntries, {...done, entry_id: 5}]
        await flushPromises()
        expect(dashboard.state.seenNotifications).not.toContain('entry:5:done:done')
    })

    it("marks only the rows its filter shows: opening on Questions leaves a failure unread", async () => {
        const {dashboard, chip} = sheet(dashboard => { dashboard.state.notificationFilter = 'questions' })
        await flushPromises()
        expect(dashboard.state.seenNotifications).not.toContain('entry:2:failed:failed')
        expect(dashboard.state.seenNotifications).not.toContain('entry:3:done:done')
        await chip('Failed').trigger('click')
        await flushPromises()
        expect(dashboard.state.seenNotifications).toContain('entry:2:failed:failed')
        expect(dashboard.state.seenNotifications).not.toContain('entry:3:done:done')
    })
})
