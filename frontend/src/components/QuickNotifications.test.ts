import {config, flushPromises, mount} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {afterEach, describe, expect, it, vi} from "vitest"
import {PROTOCOL_VERSION} from '../protocol'
import {DASHBOARD, Dashboard} from "../dashboard"
import QuickNotifications from "./QuickNotifications.vue"
import {ICON_PATHS} from './ui/material-symbols/paths'
import {menuItem} from '../test-builders'
import type {ActionEntry, ActionMenuEntry, ActionMenuItem, ContainerRow, PendingCommandQuestion, UserNotification} from "../protocol"
import {createMemoryHistory} from "vue-router"
import {createAppRouter} from "../router"
import {clearToken, setToken} from "../api"

// The notification part of the quick-settings menu (#239): the former notification
// panel's rows, grouped, with Stop, one action or a ⋮ menu, and an X.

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
const notice = (fields: Partial<UserNotification>): UserNotification => ({key: 'k', type: 'agent', container: 'alpha-one', session: null, title: 'Notice', body: null,
    created_at: '2026-11-28T12:00:00Z', resolved: false, prefix: 'alpha', repo_root: null, agent: null, source: null, ...fields})

async function sheet(setup: (dashboard: Dashboard) => void = () => {}, openArchive = true, router?: ReturnType<typeof createAppRouter>) {
    const sent: {type: string; [key: string]: unknown}[] = []
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send(message) { sent.push(message as never) }}))
    dashboard.state.connected = true
    dashboard.start()
    dashboard.state.actionsDisabled = false
    dashboard.state.actionEntries = [done, failed, running]
    dashboard.state.commandQuestions = [question]
    dashboard.state.notificationMenuOpen = true
    setup(dashboard)
    const wrapper = mount(QuickNotifications, {attachTo: document.body, global: {plugins: router ? [router] : [], provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    await flushPromises()
    const panel = () => wrapper.get('[role="group"][aria-label="Notifications"]')
    const disclosure = panel().find('button.disclosure')
    if (openArchive && disclosure.exists()) await disclosure.trigger('click')
    const titles = () => panel().findAll('.notification-row .list-row-title').map(title => title.text())
    const group = (label: string) => panel().findAll('section.notification-group').find(section => section.attributes('aria-label') === label)
    const grouped = () => panel().findAll('section.notification-group').map(section => [section.get('.notification-subheading').text(),
        section.findAll('.notification-row .list-row-title').map(title => title.text())])
    return {wrapper, dashboard, sent, panel, titles, group, grouped}
}

describe("Notifications in the quick-settings menu", () => {
    it('marks only agent messages in recent and archive with campaign', async () => {
        const {panel} = await sheet(dashboard => {
            dashboard.state.notifications = [notice({key: 'active', title: 'Active'}), notice({key: 'archived', title: 'Archived', archived: true}), notice({key: 'child', title: 'Child', type: 'child'})]
        })
        const rows = panel().findAll('.notification-row')
        const icon = (title: string) => rows.find(row => row.text().includes(title))!.get('.list-row-leading path').attributes('d')
        expect(icon('Active')).toBe(ICON_PATHS.campaign)
        expect(icon('Archived')).toBe(ICON_PATHS.campaign)
        expect(icon('Child')).toBe(ICON_PATHS.success)
    })
    it('groups rows under Needs you, Running and Recent, and keeps the archive behind a collapsed disclosure', async () => {
        const {panel, grouped, sent, dashboard} = await sheet(dashboard => {
            dashboard.state.notifications = [notice({key: 'msg', title: 'Build report'}), notice({key: '["action","5"]', type: 'action_succeeded', resolved: true})]
            dashboard.state.actionEntries = [done, failed, running, {...done, entry_id: 5, argv: ['net', 'loose']}]
        }, false)
        expect(grouped()).toEqual([
            ['Needs you (2)', ['Merge child-3?', 'fork review-2']],
            ['Running (1)', ['destroy feat-x']],
            ['Recent (2)', ['git pull child-1', 'Build report']],
        ])
        const disclosure = panel().get('button.disclosure[aria-expanded="false"]')
        expect(disclosure.text()).toBe('Archive (1)')
        expect(panel().get('[aria-label="Archive"]').findAll('.notification-row')).toHaveLength(0)
        await disclosure.trigger('click')
        expect(panel().get('[aria-label="Archive"]').findAll('.notification-row .list-row-title').map(title => title.text())).toEqual(['net loose'])
        // The archive closes with the menu.
        dashboard.state.notificationMenuOpen = false
        await flushPromises()
        expect(panel().get('button.disclosure').attributes('aria-expanded')).toBe('false')
        // Clear archive sweeps the archive only.
        await panel().get('button[aria-label="Clear archive"]').trigger('click')
        expect(sent.at(-1)).toMatchObject({type: 'clear_finished', entry_ids: [5], notice_keys: []})
    })

    it('leaves out empty groups and says so when there is nothing at all', async () => {
        const {panel, grouped, dashboard} = await sheet(dashboard => { dashboard.state.actionEntries = [running]; dashboard.state.commandQuestions = [] })
        expect(grouped()).toEqual([['Running (1)', ['destroy feat-x']]])
        expect(panel().find('[aria-label="Archive"]').exists()).toBe(false)
        dashboard.state.actionEntries = []
        await flushPromises()
        expect(panel().text()).toContain('No notifications.')
    })

    it('keeps the heading with Dismiss all outside the scrolling list', async () => {
        const {panel} = await sheet()
        const list = panel().get('.notification-scroll')
        expect(list.find('.notification-heading').exists()).toBe(false)
        expect(panel().get('.notification-heading').text()).toContain('Notifications')
        expect(panel().get('.notification-heading').find('button[aria-label^="Dismiss all"]').exists()).toBe(true)
        expect(list.findAll('.notification-row')).toHaveLength(4)
    })

    it('files archived questions and acknowledged failures in the archive, still answerable', async () => {
        const {panel, titles, sent, dashboard} = await sheet(dashboard => {
            dashboard.state.notifications = [
                notice({key: '["command_question","9","1"]', type: 'questions', container: '', title: 'jailbee merge', archived: true}),
                notice({key: '["action","2"]', type: 'action_failed', resolved: true}),
                notice({key: 'ask', type: 'questions', session: 's1', agent: 'claude', title: 'has questions', archived: true}),
            ]
        }, false)
        expect(titles()).toEqual(['destroy feat-x', 'git pull child-1'])
        const disclosure = panel().get('button.disclosure[aria-expanded="false"]')
        expect(disclosure.text()).toBe('Archive (3)')
        await disclosure.trigger('click')
        const archive = () => panel().get('[aria-label="Archive"]')
        expect(archive().findAll('.notification-row .list-row-title').map(row => row.text())).toEqual(['Merge child-3?', 'has questions', 'fork review-2'])
        // Put aside already: no X in the archive for the question, and it is answerable.
        expect(archive().find('[aria-label="Dismiss Merge child-3?"]').exists()).toBe(false)
        await archive().get('.notification-row button[aria-label="Answer: Merge child-3?"]').trigger('click')
        await flushPromises()
        expect(dashboard.state.activeQuestion).toMatchObject({entry_id: 9, question_id: 1})
        // Clear archive leaves the questions alone.
        await archive().get('button[aria-label="Clear archive"]').trigger('click')
        expect(sent.at(-1)).toMatchObject({type: 'clear_finished', entry_ids: [2], notice_keys: []})
    })

    it("shows local exact and relative notice and action times, refreshed without a new snapshot", async () => {
        vi.useFakeTimers({toFake: ['Date', 'setInterval', 'clearInterval']})
        vi.setSystemTime(new Date('2026-11-28T12:02:00Z'))
        try {
            const {panel} = await sheet(dashboard => {
                dashboard.state.actionEntries = [{...running, timestamp: '2026-11-28T12:01:00Z'}, {...done, timestamp: '2026-11-26T12:00:00Z'}]
                dashboard.state.notifications = [notice({})]
            })
            const times = () => panel().findAll('time')
            expect(times().map(time => time.text())).toEqual(['1 min ago', new Date('2026-11-26T12:00:00Z').toLocaleDateString(), '2 min ago'])
            expect(times()[2]!.attributes('datetime')).toBe('2026-11-28T12:00:00Z')
            expect(times()[2]!.attributes('title')).toBe(new Date('2026-11-28T12:00:00Z').toLocaleString())
            await vi.advanceTimersByTimeAsync(60_000)
            expect(times()[2]!.text()).toBe('3 min ago')
        } finally { vi.useRealTimers() }
    })

    it("does not invent times for old action entries, questions or refusals", async () => {
        const {panel} = await sheet(dashboard => { dashboard.state.actionNotice = 'Request refused' })
        expect(panel().findAll('.notification-row')).toHaveLength(5)
        expect(panel().findAll('time')).toHaveLength(0)
    })

    it("lists unresolved notices that no action row stands for, and opens or dismisses them", async () => {
        setToken('tok')
        const router = createAppRouter(createMemoryHistory())
        await router.push('/')
        const {panel, sent, dashboard} = await sheet(dashboard => {
            // Commands disabled by policy: the menu still lists the notices the tab counts.
            dashboard.state.actionsDisabled = true
            dashboard.state.notifications = [
                notice({key: 'wait', type: 'waiting', session: 's1', agent: 'claude', title: 'alpha-one: session s1 is waiting'}),
                notice({key: 'msg', type: 'agent', title: 'Build finished', body: 'All green'}),
                notice({key: 'child', type: 'child', container: 'gone-child', title: 'gone-child: done'}),
                notice({key: 'seen', title: 'Resolved', resolved: true}),
            ]
        }, true, router)
        const rows = panel().findAll('.notification-row')
        expect(rows.map(row => [row.get('.list-row-title').text(), row.attributes('data-kind'), controls(row)])).toEqual([
            // A waiting agent can be put aside too.
            ['alpha-one: session s1 is waiting', 'waiting', ['Open: alpha-one: session s1 is waiting', 'Dismiss alpha-one: session s1 is waiting']],
            ['Build finished', 'message', ['Open: Build finished', 'Dismiss Build finished']],
            ['gone-child: done', 'message', ['Open: gone-child: done', 'Dismiss gone-child: done']],
        ])
        expect(rows[1]!.text()).toContain('All green')
        await panel().get('[aria-label="Dismiss gone-child: done"]').trigger('click')
        expect(sent.at(-1)).toMatchObject({type: 'dismiss_notification', key: 'child'})
        await panel().get('[aria-label="Dismiss alpha-one: session s1 is waiting"]').trigger('click')
        expect(sent.at(-1)).toMatchObject({type: 'dismiss_notification', key: 'wait'})
        expect(await rowMenu(panel, 'alpha-one: session s1 is waiting', 'Open')).toEqual(['Open'])
        await flushPromises()
        expect(router.currentRoute.value.name).toBe('session')
        expect(router.currentRoute.value.params).toMatchObject({prefix: 'alpha', agent: 'claude', sessionId: 's1'})
        expect(dashboard.state.notificationMenuOpen).toBe(false)
    })

    it("shows an action's notice once, as the action's own row", async () => {
        const {titles} = await sheet(dashboard => { dashboard.state.notifications = [notice({key: '["action","2"]', type: 'action_failed', title: 'Action failed: fork review-2'})] })
        expect(titles()).toEqual(['Merge child-3?', 'fork review-2', 'destroy feat-x', 'git pull child-1'])
    })

    it("gives every row Stop and X where they apply and its one other action as an icon", async () => {
        const {panel} = await sheet()
        const actions = panel().findAll('.notification-row').map(controls)
        expect(actions).toEqual([
            ['Answer: Merge child-3?', 'Dismiss Merge child-3?'],
            ['Show log: fork review-2', 'Dismiss fork review-2'],
            ['Stop: destroy feat-x', 'Show log: destroy feat-x'],
            ['Dismiss git pull child-1'],
        ])
        expect(panel().findAll('.notification-row')[1]!.text()).toContain('disk quota')
    })

    it("puts a question's Answer and log in a ⋮ menu between Stop and X", async () => {
        const awaiting: ActionEntry = {entry_id: 9, argv: ['merge', 'child-3'], target: 'orchestrator', origin: 'Phone', state: 'awaiting', finished: false, output: 'Checking\n'}
        const {panel, sent} = await sheet(dashboard => { dashboard.state.actionEntries = [awaiting] })
        const row = panel().get('.notification-row')
        expect(controls(row)).toEqual(['Stop: Merge child-3?', 'Actions for Merge child-3?', 'Dismiss Merge child-3?'])
        expect(await rowMenu(panel, 'Merge child-3?')).toEqual(['Answer', 'Show log'])
        // X puts the question aside through its own notice; nothing is answered.
        await row.get('[aria-label="Dismiss Merge child-3?"]').trigger('click')
        expect(sent.at(-1)).toMatchObject({type: 'dismiss_notification', key: '["command_question","9","1"]'})
        expect(sent.some(message => message.type === 'answer_question')).toBe(false)
    })

    it("archives failures, finished and cancelled work through the dismiss model, and removes acknowledged work from the archive", async () => {
        const cancelled: ActionEntry = {entry_id: 4, argv: ['net', 'loose'], target: 'alpha-one', origin: 'Terminal', state: 'cancelled', finished: true, dismissable: false}
        const {panel, sent, titles, dashboard} = await sheet(dashboard => {
            dashboard.state.actionEntries = [done, failed, running, cancelled]
        }, false)
        await panel().get('[aria-label="Dismiss fork review-2"]').trigger('click')
        expect(sent.at(-1)).toMatchObject({type: 'dismiss_notification', key: '["action","2"]'})
        await panel().get('[aria-label="Dismiss git pull child-1"]').trigger('click')
        expect(sent.at(-1)).toMatchObject({type: 'dismiss_notification', key: '["action","3"]'})
        // A terminal-started cancelled entry the web may not remove still has an X: it archives.
        await panel().get('[aria-label="Dismiss net loose"]').trigger('click')
        expect(sent.at(-1)).toMatchObject({type: 'dismiss_notification', key: '["action","4"]'})
        expect(sent.some(message => message.type === 'dismiss_actions')).toBe(false)
        // The service acknowledges: the rows move to the archive, where X removes the work.
        dashboard.state.notifications = [notice({key: '["action","3"]', type: 'action_succeeded', resolved: true})]
        await flushPromises()
        await panel().get('button.disclosure').trigger('click')
        const archive = () => panel().get('[aria-label="Archive"]')
        await archive().get('[aria-label="Dismiss git pull child-1"]').trigger('click')
        const request = sent.at(-1) as {type: string; entry_id: number; request_id: string}
        expect(request).toMatchObject({type: 'dismiss_actions', entry_id: 3})
        await flushPromises()
        expect(titles()).not.toContain('git pull child-1')
        // The server refuses: the row returns and the refusal is listed.
        ;(dashboard as unknown as {handle(message: unknown): void}).handle({type: 'action_rejected', v: PROTOCOL_VERSION, request_id: request.request_id, reason: 'Still busy'})
        await flushPromises()
        expect(titles()).toContain('git pull child-1')
        expect(titles()).toContain('Action refused')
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
            dashboard.state.view = {seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [{prefix: 'alpha', containers: [
                container('alpha-live', {label: 'autostart:services#2', failed: false}),
                container('alpha-dead', {label: 'creating (dead)', failed: true}),
                container('alpha-idle', null),
            ]}]}
        }

        it("lists a row per job: a live one with Stop and its log, a dead one with its log and X", async () => {
            const {panel, grouped} = await sheet(withJobs)
            expect(grouped()).toEqual([['Needs you (1)', ['alpha-dead']], ['Running (1)', ['alpha-live']]])
            expect(panel().findAll('.notification-row').map(controls)).toEqual([
                ['Show log: alpha-dead', 'Dismiss alpha-dead'], ['Stop: alpha-live', 'Show log: alpha-live'],
            ])
        })

        it("runs the job's own menu items, so their confirmation and policy are the menu's, and drops the row with the job", async () => {
            const {panel, titles, sent, dashboard} = await sheet(withJobs)
            await panel().get('[aria-label="Show log: alpha-live"]').trigger('click')
            expect(sent.at(-1)).toMatchObject({type: 'run_menu_item', item_id: 'log-f'})
            await panel().get('[aria-label="Dismiss alpha-dead"]').trigger('click')
            expect(sent.at(-1)).toMatchObject({type: 'run_menu_item', item_id: 'clear'})
            await panel().get('[aria-label="Stop: alpha-live"]').trigger('click')
            document.querySelector<HTMLElement>('[aria-label="Confirm stop"] [data-action="confirm-stop"]')!.click()
            await flushPromises()
            expect(sent.at(-1)).toMatchObject({type: 'run_menu_item', item_id: 'cancel'})
            dashboard.state.view = {...dashboard.state.view!, repos: [{prefix: 'alpha', containers: [container('alpha-live', null)]}]}
            await flushPromises()
            expect(titles()).toEqual([])
        })
    })

    it("asks before stopping a running entry and sends nothing until confirmed", async () => {
        const {panel, sent, dashboard} = await sheet()
        await panel().get('[aria-label="Stop: destroy feat-x"]').trigger('click')
        const stops = () => sent.filter(message => message.type === 'stop_action')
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
        const {panel, sent} = await sheet()
        await panel().get('[aria-label="Stop: destroy feat-x"]').trigger('click')
        document.querySelector<HTMLElement>('[aria-label="Confirm stop"] [data-action="cancel-stop"]')!.click()
        await flushPromises()
        expect(document.querySelector('[aria-label="Confirm stop"]')).toBeNull()
        expect(sent.filter(message => message.type === 'stop_action')).toEqual([])
    })

    it("performs a row's primary action on a click: answer, open or log, and closes the menu", async () => {
        const {panel, dashboard} = await sheet()
        const open = vi.spyOn(dashboard, 'openQuestion')
        const rows = () => panel().findAll('.notification-row')
        const primary = rows()[0]!.get('button.list-row-link')
        expect(primary.attributes('aria-label')).toBe('Answer: Merge child-3?')
        expect(primary.find('button').exists()).toBe(false)
        await primary.trigger('click')
        expect(open).toHaveBeenCalledWith(question)
        expect(dashboard.state.notificationMenuOpen).toBe(false)
        dashboard.state.notificationMenuOpen = true
        await flushPromises()
        expect(rows()[1]!.get('button.list-row-link').attributes('aria-label')).toBe('Show log: fork review-2')
        await rows()[1]!.get('button.list-row-link').trigger('click')
        expect(dashboard.state.activeAction).toBe(2)
        expect(dashboard.state.expandedActions[2]).toBe(true)
        expect(dashboard.state.notificationMenuOpen).toBe(false)
        // A row with nothing but its X has no row action.
        expect(rows()[3]!.find('button.list-row-link').exists()).toBe(false)
    })

    it("opens a session by activating its notification row", async () => {
        setToken('tok')
        const router = createAppRouter(createMemoryHistory())
        await router.push('/')
        const {wrapper, dashboard} = await sheet(dashboard => {
            dashboard.state.actionEntries = []
            dashboard.state.commandQuestions = []
            dashboard.state.notifications = [notice({type: 'waiting', session: 's1', agent: 'claude', title: 'Session waiting'})]
        }, true, router)
        const primary = wrapper.get('.notification-row button.list-row-link')
        expect(primary.attributes('aria-label')).toBe('Open: Session waiting')
        await primary.trigger('click')
        await flushPromises()
        expect(router.currentRoute.value.name).toBe('session')
        expect(router.currentRoute.value.params).toEqual({prefix: 'alpha', agent: 'claude', sessionId: 's1'})
        expect(dashboard.state.notificationMenuOpen).toBe(false)
    })

    it("dismisses a refusal alone, and Dismiss all puts every active row away but running work", async () => {
        const {panel, sent, dashboard} = await sheet(dashboard => { dashboard.state.actionNotice = 'Container is busy' })
        await panel().get('[aria-label="Dismiss Action refused"]').trigger('click')
        expect(dashboard.state.actionNotice).toBeNull()
        dashboard.state.actionNotice = 'Again'
        await flushPromises()
        const all = panel().get('.notification-heading button[aria-label="Dismiss all (4)"]')
        expect(all.attributes('title')).toBe('Dismiss all (4)')
        await all.trigger('click')
        await flushPromises()
        expect(document.activeElement).toBe(panel().get('.notification-heading').element)
        expect(dashboard.state.actionNotice).toBeNull()
        // Finished work is archived like the rest, not deleted.
        expect(sent.filter(message => message.type === 'dismiss_notification').map(message => message.key)).toEqual(['["command_question","9","1"]', '["action","2"]', '["action","3"]'])
        expect(sent.some(message => message.type === 'clear_finished' || message.type === 'dismiss_actions')).toBe(false)
        expect(sent.some(message => message.type === 'stop_action')).toBe(false)
    })

    it("hides Dismiss all when nothing active can be dismissed and disables it while clearing", async () => {
        const {panel, dashboard} = await sheet(dashboard => { dashboard.state.actionEntries = [running]; dashboard.state.commandQuestions = [] })
        expect(panel().find('button[aria-label^="Dismiss all"]').exists()).toBe(false)
        dashboard.state.actionEntries = [done]
        dashboard.state.clearingFinished = true
        await flushPromises()
        expect(panel().get('button[aria-label="Dismiss all (1)"]').attributes('disabled')).toBeDefined()
        expect(panel().get('[role="status"]').text()).toBe('Clearing…')
    })

    it("marks what it shows as seen while the menu is open at notifications, so the button's dot goes quiet", async () => {
        const {dashboard} = await sheet(dashboard => { dashboard.state.commandQuestions = [] })
        expect(new Set(dashboard.state.seenNotifications)).toEqual(new Set(['entry:3:done:done', 'entry:2:failed:failed', 'entry:1:running:running']))
        dashboard.state.actionEntries = [...dashboard.state.actionEntries, {...done, entry_id: 4}]
        await flushPromises()
        expect(dashboard.state.seenNotifications).toContain('entry:4:done:done')
        dashboard.state.notificationMenuOpen = false
        await flushPromises()
        dashboard.state.actionEntries = [...dashboard.state.actionEntries, {...done, entry_id: 5}]
        await flushPromises()
        expect(dashboard.state.seenNotifications).not.toContain('entry:5:done:done')
    })
})
