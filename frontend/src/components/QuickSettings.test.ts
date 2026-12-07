import {config} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
let statusOpener: ((origin: HTMLElement | null, header: string) => void) | null = null
config.global.provide['session-status-menu'] = {register: (opener: typeof statusOpener) => { statusOpener = opener }}
async function openSessionActions() {
    expect(statusOpener).not.toBeNull()
    statusOpener!(null, 'Session status')
    await flushPromises()
}
import {flushPromises, mount, type VueWrapper} from "@vue/test-utils"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory, createRouter} from "vue-router"
import {getByRole, queryByRole} from "@testing-library/dom"
import {reloadSettings, settings, startSettings} from "../settings"
import QuickSettings from "./QuickSettings.vue"
import ActionToasts from './ActionToasts.vue'
import {DASHBOARD, Dashboard} from "../dashboard"
import IconButton from "./ui/IconButton.vue"
import {CONTEXT_MENU_SECTIONS, globalMenuItems, menuLabel, seedContextMenus} from "../test-data/contextMenus"
import {sessionLock} from "../sessionLock"


const mounted: {unmount(): void}[] = []
beforeEach(() => { reloadSettings(); sessionLock.reset() })
afterEach(() => { for (const wrapper of mounted.splice(0)) wrapper.unmount(); sessionLock.reset(); vi.restoreAllMocks() })

async function menu(context: "containers" | "container" | "session" | null = null) {
    const router = createRouter({history: createMemoryHistory(), routes: [
        {path: "/", component: {template: "<div />"}},
        {path: "/settings", name: "settings", component: {template: "<div />"}},
    ]})
    if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
    await router.push("/")
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    seedContextMenus(dashboard)
    const wrapper = mount(QuickSettings, {props: {context, container: context === "session" ? "box" : null}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    await wrapper.get('button[aria-label="Quick settings"]').trigger("click")
    await flushPromises()
    return wrapper
}

it("the theme toggle follows a system colour scheme change made while it is mounted", async () => {
    let dark = true
    const listeners: (() => void)[] = []
    vi.stubGlobal("matchMedia", (query: string) => ({matches: query.includes("dark") ? dark : query.includes("light") ? !dark : false, media: query,
        addEventListener: (_type: string, listener: () => void) => { if (query.includes("dark")) listeners.push(listener) }, removeEventListener: () => {}}))
    reloadSettings()
    startSettings()
    const wrapper = await menu()
    expect(wrapper.get('button[aria-label^="Theme:"]').attributes("aria-label")).toBe("Theme: auto. Switch to light")
    dark = false
    listeners.forEach(listener => listener())
    await flushPromises()
    expect(wrapper.get('button[aria-label^="Theme:"]').attributes("aria-label")).toBe("Theme: auto. Switch to dark")
    vi.unstubAllGlobals()
})

const GLOBAL_ACTIONS = globalMenuItems()

async function globalMenu(context: "containers" | "container" | "session", setup: (dashboard: Dashboard) => void = () => {}, send: (message: unknown) => void = () => {}) {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send}))
    seedContextMenus(dashboard)
    dashboard.state.actionsDisabled = false
    dashboard.state.globalActions = GLOBAL_ACTIONS
    dashboard.state.menuSections = CONTEXT_MENU_SECTIONS
    setup(dashboard)
    const stub = {template: '<div />'}
    const router = createRouter({history: createMemoryHistory(), routes: [
        {path: '/', component: stub},
        {path: '/containers/:name', name: 'container', component: stub},
        {path: '/containers/:name/files/:path(.*)*', name: 'container-files', component: stub},
        {path: '/repos/:prefix/sessions/:agent/:sessionId', name: 'session', component: stub},
    ]})
    if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
    await router.push('/')
    const wrapper = mount(QuickSettings, {props: {context, container: context === 'session' || context === 'container' ? 'box' : null}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    await wrapper.get('button.quick-trigger').trigger('click')
    await flushPromises()
    return {wrapper, dashboard, router}
}

it('reports stale breadcrumb session selections through shared feedback', async () => {
    const {wrapper, dashboard} = await globalMenu('session')
    await wrapper.vm.openContext('missing')
    expect(dashboard.state.actionNotice).toBe('This action is unavailable.')
    dashboard.state.actionNotice = null
    await wrapper.vm.openContext('recent:missing')
    expect(dashboard.state.actionNotice).toMatch(/session is unavailable/i)
})

it('reports a disabled session action from the status menu', async () => {
    const {wrapper, dashboard, router} = await globalMenu('session', dashboard => {
        dashboard.state.ownSessionMenus.box = [{id: 'jump-denied', label: 'Jump to…', section: '', danger: false, context: 'session', view: 'jump', disabled: true, reason: 'Not permitted'}]
    })
    const toasts = mount(ActionToasts, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    mounted.push(toasts)
    await openSessionActions()
    await wrapper.get('[data-action="jump"]').trigger('keydown', {key: 'Enter'})
    expect(toasts.get('[aria-label="Action feedback"]').text()).toContain('Not permitted')
    expect(wrapper.text()).not.toContain('Latest answer')
})

it('reports a restart whose live session is missing', async () => {
    const {wrapper, dashboard} = await globalMenu('session')
    dashboard.state.ownSessionMenus.box = [{id: 'restart-missing', label: 'Restart', section: '', danger: false, context: 'session', view: 'restart-session'}]
    await wrapper.vm.openContext('restart-missing')
    expect(dashboard.state.actionNotice).toMatch(/session is unavailable/i)
})
it.each(['containers', 'container', 'session'] as const)('shows display controls and notifications without action menus in %s', async context => {
    const {wrapper} = await globalMenu(context)
    expect(wrapper.find('[aria-label="Display shortcuts"]').exists()).toBe(true)
    expect(wrapper.find('button[title="Settings · F2"]').exists()).toBe(true)
    expect(wrapper.find('input[aria-label="Content width"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('All notifications (0)')
    expect(wrapper.find('[aria-label="Quick actions"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Stop all')
})

it('opens the settings overlay from the icon button', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
    await router.push('/')
    const openSettings = vi.fn()
    const wrapper = mount(QuickSettings, {attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard, 'open-settings': openSettings}}})
    mounted.push(wrapper)
    await wrapper.get('button.quick-trigger').trigger('click')
    await wrapper.get('button[title="Settings · F2"]').trigger('click')
    expect(openSettings).toHaveBeenCalledWith(wrapper.get('button.quick-trigger').element)
})

describe("Settings and notifications menu", () => {
    it.each(['containers', 'container', 'session'] as const)('has one ordered structure and no server rows in %s', async context => {
        const {wrapper} = await globalMenu(context, dashboard => {
            dashboard.state.view = {seq: 1, gathered_at: '', columns: [], repos: [{prefix: 'alpha', containers: [{name: 'box', short_name: 'box', state: 'Running', phase: null, cells: ['box']}]}]} as never
            dashboard.state.actionMenus.box = [{id: 'stop', label: 'Server stop', section: '', danger: true}]
        })
        const panel = wrapper.get('[role="dialog"]')
        const display = wrapper.get('[aria-label="Display shortcuts"]')
        const notifications = wrapper.get('[aria-label="Notifications"]')
        const precedes = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
        expect(precedes(display.element, notifications.element)).toBe(true)
        expect(wrapper.find('.compact-context').exists()).toBe(context !== 'containers')
        if (context !== 'containers') {
            const card = wrapper.get('.compact-context')
            expect(precedes(display.element, card.element)).toBe(true)
            expect(precedes(card.element, notifications.element)).toBe(true)
        }
        expect(wrapper.find('[aria-label="Quick actions"]').exists()).toBe(false)
        expect(wrapper.find('[data-submenu]').exists()).toBe(false)
        for (const label of ['Server stop', 'Stop all', 'More sessions', 'Keyboard shortcuts']) expect(panel.text()).not.toContain(label)
    })
    it('navigates the quick controls and notifications in keyboard order', async () => {
        const {wrapper} = await globalMenu('containers')
        const panel = wrapper.get('[role="dialog"]')
        await panel.trigger('keydown', {key: 'Home'})
        expect(document.activeElement).toBe(wrapper.get('button[aria-label^="Theme:"]').element)
        for (const label of ['Decrease scale', 'Increase scale', 'Settings']) {
            await panel.trigger('keydown', {key: 'ArrowDown'})
            expect(document.activeElement?.getAttribute('aria-label')).toContain(label)
        }
        await panel.trigger('keydown', {key: 'ArrowDown'})
        expect(document.activeElement?.textContent).toContain('All notifications (0)')
        await panel.trigger('keydown', {key: 'ArrowUp'})
        expect(document.activeElement?.getAttribute('aria-label')).toBe('Settings')
    })
    it.each(['container', 'session'] as const)('includes the compact card in %s arrow navigation', async context => {
        const {wrapper} = await globalMenu(context, dashboard => {
            dashboard.state.view = {seq: 1, gathered_at: '', columns: [], repos: [{prefix: 'repo', containers: [{name: 'box', short_name: 'box', state: 'Running', phase: null, cells: ['box']}]}]} as never
        })
        const panel = wrapper.get('[role="dialog"]')
        ;(wrapper.get('button[aria-label="Settings"]').element as HTMLElement).focus()
        await panel.trigger('keydown', {key: 'ArrowDown'})
        expect(document.activeElement).toBe(wrapper.get('.compact-context .list-row-link').element)
        await panel.trigger('keydown', {key: 'ArrowDown'})
        expect(document.activeElement).toBe(wrapper.get('button[aria-label="Actions for box"]').element)
        await panel.trigger('keydown', {key: 'ArrowUp'})
        expect(document.activeElement).toBe(wrapper.get('.compact-context .list-row-link').element)
    })
    it('keeps Settings and notifications when commands are disabled', async () => {
        const {wrapper} = await globalMenu('containers', dashboard => { dashboard.state.actionsDisabled = true })
        expect(wrapper.find('button[title="Settings · F2"]').exists()).toBe(true)
        expect(wrapper.text()).toContain('All notifications (0)')
    })
})

const runningEntry = {entry_id: 1, argv: ['destroy', 'feat-x'], target: 'feat-x', origin: 'Phone', state: 'running', finished: false}
const failedEntry = {entry_id: 2, argv: ['fork', 'review-2'], target: 'review-2', origin: 'Phone', state: 'failed', finished: true}
const doneEntry = {entry_id: 3, argv: ['git', 'pull', 'child-1'], target: 'child-1', origin: 'Phone', state: 'done', finished: true}
const mergeQuestion = {entry_id: 9, question_id: 1, can_answer: true, reason: null, show_now: false, prompt: {id: 1, kind: 'confirm' as const, question: 'Merge child-3?', options: [], context: {container: 'orchestrator'}}}

describe("Notification state on the menu button", () => {
    const trigger = (wrapper: VueWrapper) => wrapper.get('button.quick-trigger')

    it("is quiet with no actions or questions", async () => {
        const {wrapper} = await globalMenu('containers')
        expect(trigger(wrapper).attributes('aria-label')).toBe('Quick settings')
        expect(trigger(wrapper).find('.menu-button-dot').exists()).toBe(false)
        expect(trigger(wrapper).find('.menu-button-ring').exists()).toBe(false)
        expect(wrapper.find('.summary-row').exists()).toBe(false)
    })

    it.each([
        ['attention', [], [mergeQuestion], 'Quick settings, 1 question waiting'],
        ['failed', [doneEntry, failedEntry], [mergeQuestion], 'Quick settings, 1 failed, 1 finished, 1 question waiting'],
    ] as const)("shows a %s dot named in the trigger label", async (severity, entries, questions, label) => {
        const {wrapper} = await globalMenu('containers', dashboard => {
            dashboard.state.actionEntries = [...entries]
            dashboard.state.commandQuestions = [...questions]
        })
        expect(trigger(wrapper).find('.menu-button-dot').attributes('data-severity')).toBe(severity)
        expect(trigger(wrapper).find('.menu-button-ring').exists()).toBe(false)
        expect(trigger(wrapper).attributes('aria-label')).toBe(label)
    })

    it("ignores an archived question: no dot while it stays answerable in the archive", async () => {
        const archived = {key: '["command_question","9","1"]', type: 'questions' as const, container: '', session: null, title: 'jailbee merge', body: 'Merge child-3?',
            created_at: '2026-11-28T12:00:00Z', resolved: false, archived: true, prefix: 'alpha', repo_root: null, agent: null, source: null}
        const {wrapper} = await globalMenu('containers', dashboard => {
            dashboard.state.commandQuestions = [mergeQuestion]
            dashboard.state.notifications = [archived]
        })
        expect(trigger(wrapper).find('.menu-button-dot').exists()).toBe(false)
        expect(trigger(wrapper).attributes('aria-label')).toBe('Quick settings')
    })

    it('lists running jobs outside the important cap and spins only while listed', async () => {
        const {wrapper, dashboard} = await globalMenu('containers', dashboard => {
            dashboard.state.commandQuestions = Array.from({length: 5}, (_, i) => ({...mergeQuestion, entry_id: 20 + i}))
            dashboard.state.actionEntries = [runningEntry, failedEntry]
            dashboard.state.view = {seq: 1, gathered_at: '', columns: [], repos: [{prefix: 'repo', containers: [{name: 'box', short_name: 'box', state: 'Running', phase: null, cells: ['box'], job: {label: 'autostart:setup', failed: false}}]}]} as never
        })
        expect(wrapper.findAll('.summary-row').map(row => row.get('.summary-text > span').text())).toEqual([
            ...Array(5).fill('Merge child-3?'), 'destroy feat-x', 'box',
        ])
        expect(trigger(wrapper).find('.menu-button-ring').exists()).toBe(true)
        dashboard.state.actionEntries = [failedEntry]
        dashboard.state.view!.repos[0]!.containers[0]!.job = null
        await flushPromises()
        expect(trigger(wrapper).find('.menu-button-ring').exists()).toBe(false)
    })

    it('offers stop only for authorized running actions and job controls', async () => {
        const {wrapper} = await globalMenu('containers', dashboard => {
            dashboard.state.actionEntries = [runningEntry, {...runningEntry, entry_id: 7, argv: ['restricted'], dismissable: false}]
        })
        expect(getByRole(wrapper.element, 'button', {name: 'Stop: destroy feat-x'})).toBeTruthy()
        expect(queryByRole(wrapper.element, 'button', {name: 'Stop: restricted'})).toBeNull()
    })

    it('offers Answer and authorized Stop for a waiting action', async () => {
        const {wrapper, dashboard} = await globalMenu('containers', dashboard => {
            dashboard.state.actionEntries = [{...runningEntry, entry_id: 9, state: 'awaiting'}, {...runningEntry, entry_id: 10, state: 'awaiting', dismissable: false}]
            dashboard.state.commandQuestions = [mergeQuestion, {...mergeQuestion, entry_id: 10, prompt: {...mergeQuestion.prompt, question: 'Restricted?'}}]
        })
        const answer = vi.spyOn(dashboard, 'openQuestion').mockImplementation(() => {})
        const stop = vi.spyOn(dashboard, 'stopAction').mockImplementation(() => {})
        expect(getByRole(wrapper.element, 'button', {name: /Answer.*Merge child-3/})).toBeTruthy()
        expect(queryByRole(wrapper.element, 'button', {name: 'Stop: Restricted?'})).toBeNull()
        await wrapper.get('button[aria-label="Stop: Merge child-3?"]').trigger('click')
        expect(stop).not.toHaveBeenCalled()
        await wrapper.get('[aria-label="Confirm stop"]').findAll('button').find(button => button.text() === 'Stop')!.trigger('click')
        expect(stop).toHaveBeenCalledWith(9)
        await wrapper.get('.summary-main').trigger('click')
        expect(answer).toHaveBeenCalledWith(mergeQuestion)
    })

    it('confirms action stops and uses the container menu for job cancellation', async () => {
        const send = vi.fn()
        const {wrapper, dashboard} = await globalMenu('containers', dashboard => {
            dashboard.state.actionEntries = [runningEntry]
            dashboard.state.view = {seq: 1, gathered_at: '', columns: [], repos: [{prefix: 'repo', containers: [{name: 'box', short_name: 'box', state: 'Running', phase: null, cells: ['box'], job: {label: 'setup', failed: false}}]}]} as never
            dashboard.state.actionMenus.box = [{id: 'cancel-job', label: 'Cancel job', section: '', danger: true, job_action: 'cancel'}]
        }, send)
        const stop = vi.spyOn(dashboard, 'stopAction').mockImplementation(() => {})
        const run = vi.spyOn(dashboard, 'runMenuItem').mockImplementation(() => {})
        await wrapper.get('button[aria-label="Stop: destroy feat-x"]').trigger('click')
        expect(stop).not.toHaveBeenCalled()
        await wrapper.get('[aria-label="Confirm stop"]').findAll('button').find(button => button.text() === 'Stop')!.trigger('click')
        expect(stop).toHaveBeenCalledWith(1)
        await wrapper.get('button[aria-label="Stop: box"]').trigger('click')
        await wrapper.get('[aria-label="Confirm stop"]').findAll('button').find(button => button.text() === 'Stop')!.trigger('click')
        expect(run).toHaveBeenCalledWith('cancel-job')
    })

    it("spins the ring while an action runs and follows the state live", async () => {
        const {wrapper, dashboard} = await globalMenu('containers', dashboard => { dashboard.state.actionEntries = [runningEntry] })
        expect(trigger(wrapper).find('.menu-button-ring').exists()).toBe(true)
        expect(trigger(wrapper).find('.menu-button-dot').exists()).toBe(false)
        expect(trigger(wrapper).attributes('aria-label')).toBe('Quick settings, 1 running')
        dashboard.state.actionEntries = [{...runningEntry, state: 'failed', finished: true}]
        await flushPromises()
        expect(trigger(wrapper).find('.menu-button-ring').exists()).toBe(false)
        expect(trigger(wrapper).find('.menu-button-dot').attributes('data-severity')).toBe('failed')
    })

    it("hides the state while commands are disabled", async () => {
        const {wrapper} = await globalMenu('containers', dashboard => {
            dashboard.state.actionsDisabled = true
            dashboard.state.actionEntries = [runningEntry, failedEntry]
        })
        expect(trigger(wrapper).find('.menu-button-ring').exists()).toBe(false)
        expect(trigger(wrapper).find('.menu-button-dot').exists()).toBe(false)
        expect(wrapper.find('.summary-row').exists()).toBe(false)
    })

    it('hides dismissal when nothing is safe and disables it while busy', async () => {
        const {wrapper, dashboard} = await globalMenu('containers', dashboard => {
            dashboard.state.actionEntries = [runningEntry, {...doneEntry, dismissable: false}]
            dashboard.state.commandQuestions = [mergeQuestion]
        })
        expect(queryByRole(wrapper.element, 'button', {name: /^Dismiss all/})).toBeNull()
        dashboard.state.actionEntries = [doneEntry]
        dashboard.state.clearingFinished = true
        await flushPromises()
        const button = getByRole(wrapper.element, 'button', {name: 'Dismiss all (1)'}) as HTMLButtonElement
        expect(button.getAttribute('title')).toBe('Dismiss all (1)')
        expect(button.textContent).toBe('')
        expect(button.querySelector('svg')).not.toBeNull()
        expect(button.disabled).toBe(true)
    })

    it('dismisses only safe notifications and keeps the button in keyboard order', async () => {
        const {wrapper, dashboard} = await globalMenu('containers', dashboard => {
            dashboard.state.actionEntries = [runningEntry, failedEntry, doneEntry, {...doneEntry, entry_id: 7, dismissable: false}]
            dashboard.state.commandQuestions = [mergeQuestion]
            dashboard.state.actionNotice = 'refused'
        })
        const clear = vi.spyOn(dashboard, 'clearFinished').mockImplementation(() => {})
        const panel = wrapper.get('[role="dialog"]')
        ;(wrapper.get('button[aria-label="Settings"]').element as HTMLElement).focus()
        await panel.trigger('keydown', {key: 'ArrowDown'})
        expect(document.activeElement).toBe(getByRole(wrapper.element, 'button', {name: 'Dismiss all (3)'}))
        ;(document.activeElement as HTMLElement).click()
        await flushPromises()
        expect(document.activeElement).toBe(wrapper.get('[data-action="all-notifications"]').element)
        expect(clear).toHaveBeenCalledWith([failedEntry.entry_id, doneEntry.entry_id], [], [])
        expect(dashboard.state.actionNotice).toBeNull()
        expect(dashboard.state.commandQuestions).toHaveLength(1)
    })

    it('counts hidden failures as well as archive entries in the accessible sweep label', async () => {
        const {wrapper, dashboard} = await globalMenu('containers', dashboard => {
            dashboard.state.actionEntries = [1, 2, 3, 4, 5, 6, 7].map(entry_id => ({...failedEntry, entry_id}))
            dashboard.state.actionEntries.push({...doneEntry, entry_id: 8})
        })
        expect(wrapper.findAll('.summary-row')).toHaveLength(5)
        const clear = vi.spyOn(dashboard, 'clearFinished').mockImplementation(() => {})
        const button = getByRole(wrapper.element, 'button', {name: 'Dismiss all (8)'})
        button.click()
        expect(clear).toHaveBeenCalledWith(expect.arrayContaining([1, 2, 3, 4, 5, 6, 7, 8]), [], [])
    })

    it('keeps unanswered questions ahead of newer completed notifications', async () => {
        const {wrapper} = await globalMenu('containers', dashboard => {
            dashboard.state.commandQuestions = [mergeQuestion]
            dashboard.state.actionEntries = [1, 2, 3].map(entry_id => ({...doneEntry, entry_id, timestamp: `2026-12-04T10:0${entry_id}:00Z`}))
        })
        expect(wrapper.findAll('.summary-row').map(row => row.get('.summary-text > span').text())).toEqual([
            'Merge child-3?',
        ])
    })

    it.each(['job', 'refusal'] as const)('keeps an untimestamped %s ahead of completed notifications', async source => {
        const {wrapper} = await globalMenu('containers', dashboard => {
            dashboard.state.actionEntries = [1, 2, 3].map(entry_id => ({...doneEntry, entry_id, timestamp: `2026-12-04T10:0${entry_id}:00Z`}))
            if (source === 'refusal') dashboard.state.actionNotice = 'Not permitted'
            else dashboard.state.view = {seq: 1, gathered_at: '', columns: [], repos: [{prefix: 'repo', containers: [{name: 'box', short_name: 'box', state: 'Running', phase: null, cells: ['box'], job: {label: 'Update from base · running', failed: false}}]}]} as never
        })
        const rows = wrapper.findAll('.summary-row')
        expect(rows).toHaveLength(1)
        if (source === 'refusal') expect(rows[0]!.text()).toContain('Not permitted')
    })

    it("shows important notifications after display controls and opens the command log directly", async () => {
        const {wrapper, dashboard} = await globalMenu('containers', dashboard => {
            dashboard.state.actionEntries = [
                {...runningEntry, timestamp: '2026-12-04T10:00:00Z'},
                {...failedEntry, timestamp: '2026-12-04T10:03:00Z'},
                {...doneEntry, timestamp: '2026-12-04T10:02:00Z'},
                {...doneEntry, entry_id: 4, timestamp: '2026-12-04T10:01:00Z', argv: ['old-command']},
            ]
        })
        const summaries = wrapper.findAll('.summary-row')
        expect(summaries.map(row => row.get('.summary-text > span').text())).toEqual(['destroy feat-x', 'fork review-2'])
        expect(summaries.every(row => row.find('time').exists())).toBe(true)
        const detail = summaries[1]!.get('small')
        expect(detail.attributes('title')).toBe('failed · review-2')
        expect(detail.classes()).toContain('ui-clamp-secondary')
        const panelRows = Array.from(wrapper.get('.quick-panel').element.querySelectorAll('.menu-row'))
        expect(panelRows.indexOf(summaries[0]!.element)).toBeGreaterThan(panelRows.indexOf(wrapper.get('[aria-label="Display shortcuts"]').element))
        expect(wrapper.text()).toContain('All notifications (4)')
        await summaries[1]!.get('.summary-main').trigger('click')
        expect(dashboard.state.questionQueueOpen).toBe(false)
        expect(dashboard.state.activeAction).toBe(failedEntry.entry_id)
        expect(dashboard.state.expandedActions[failedEntry.entry_id]).toBe(true)
        await flushPromises()
        expect(wrapper.find('.summary-row').exists()).toBe(false)
    })

    it('runs the failed job log action without opening the notification sheet', async () => {
        const send = vi.fn()
        const {wrapper, dashboard} = await globalMenu('containers', dashboard => {
            dashboard.state.view = {seq: 1, gathered_at: '', columns: [], repos: [{prefix: 'repo', containers: [{name: 'box', short_name: 'box', state: 'Running', phase: null, cells: ['box'], job: {label: 'Update failed', failed: true}}]}]} as never
            dashboard.state.actionMenus.box = [
                {id: 'clear-job', label: 'Clear job', section: '', danger: false, job_action: 'clear'},
                {id: 'job-log', label: 'Job log', section: '', danger: false, job_action: 'log'},
            ]
        }, send)
        dashboard.start()
        send.mockClear()
        const summary = wrapper.get('.summary-row')
        expect(summary.text()).toContain('Update failed')
        await summary.get('.summary-main').trigger('click')
        expect(send).toHaveBeenCalledWith(expect.objectContaining({type: 'run_menu_item', item_id: 'job-log'}))
        expect(dashboard.state.questionQueueOpen).toBe(false)
        dashboard.stop()
    })

    it("answers a command question directly without opening the sheet", async () => {
        const {wrapper, dashboard} = await globalMenu('containers', dashboard => {
            dashboard.state.globalActions = dashboard.state.globalActions.filter(item => !('view' in item) || item.view !== 'notifications')
            dashboard.state.actionEntries = [runningEntry, failedEntry]
            dashboard.state.commandQuestions = [mergeQuestion]
            dashboard.state.notificationFilter = 'failed'
        })
        expect(wrapper.find('[aria-label="Notifications"]').exists()).toBe(true)
        expect(trigger(wrapper).find('.menu-button-dot').attributes('data-severity')).toBe('failed')
        await wrapper.get('.summary-row .summary-main').trigger('click')
        expect(dashboard.state.questionQueueOpen).toBe(false)
        expect(dashboard.state.activeQuestion).toEqual(mergeQuestion)
    })

    it("opens a waiting session directly even when commands are disabled", async () => {
        const {wrapper, dashboard, router} = await globalMenu('session', dashboard => {
            dashboard.state.actionsDisabled = true
            dashboard.state.notifications = [{key: 'wait', type: 'waiting', container: 'box', session: 's1', title: 'box: session s1 is waiting', body: null,
                created_at: '2026-11-28T12:00:00Z', resolved: false, prefix: 'alpha', repo_root: null, agent: 'claude', source: null}]
        })
        // Navigation stays available when command execution is disabled.
        expect(wrapper.find('[aria-label="Notifications"]').exists()).toBe(true)
        const summary = wrapper.get('.summary-row')
        expect(summary.text()).toContain('box: session s1 is waiting')
        await summary.get('.summary-main').trigger('click')
        await flushPromises()
        expect(dashboard.state.questionQueueOpen).toBe(false)
        expect(router.currentRoute.value.name).toBe('session')
        expect(router.currentRoute.value.params).toEqual({prefix: 'alpha', agent: 'claude', sessionId: 's1'})
    })

    it('falls back to the full panel for a row without a primary action', async () => {
        const {wrapper, dashboard} = await globalMenu('containers', dashboard => { dashboard.state.actionNotice = 'Not permitted' })
        await wrapper.get('.summary-row .summary-main').trigger('click')
        expect(dashboard.state.questionQueueOpen).toBe(true)
        expect(dashboard.state.notificationFilter).toBe('all')
    })

    it("quiets the dot for rows seen in the sheet, but never for a waiting question", async () => {
        const {wrapper, dashboard} = await globalMenu('containers', dashboard => {
            dashboard.state.actionEntries = [failedEntry, doneEntry]
            dashboard.state.commandQuestions = [mergeQuestion]
            dashboard.state.seenNotifications = ['entry:2:failed:failed', 'entry:3:done:done', 'question:9:1:question:']
        })
        expect(trigger(wrapper).find('.menu-button-dot').attributes('data-severity')).toBe('attention')
        expect(wrapper.findAll('.summary-row').some(row => row.text().includes('Merge child-3?'))).toBe(true)
        dashboard.state.commandQuestions = []
        await flushPromises()
        expect(trigger(wrapper).find('.menu-button-dot').exists()).toBe(false)
        expect(wrapper.findAll('.summary-row').some(row => row.text().includes('Merge child-3?'))).toBe(false)
        // The summary still counts what the list holds.
        expect(wrapper.text()).toContain('All notifications (2)')
    })

    it("opens the complete notification list even when there are no entries", async () => {
        const {wrapper, dashboard} = await globalMenu('containers')
        await wrapper.findAll('button').find(button => button.text() === 'All notifications (0) →')!.trigger('click')
        expect(dashboard.state.questionQueueOpen).toBe(true)
        expect(dashboard.state.notificationFilter).toBe('all')
    })

    it("shows the summary in the read view's menu too", async () => {
        const {wrapper} = await globalMenu('session', dashboard => { dashboard.state.commandQuestions = [mergeQuestion] })
        expect(wrapper.get('.summary-row').text()).toContain('Merge child-3?')
    })
})

describe("Quick settings", () => {
    it.each([[true, 'box'], [false, null]] as const)("has no legacy Container wrapper when it has no items or no container (disabled %s)", async (disabled, container) => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        seedContextMenus(dashboard)
        dashboard.state.actionsDisabled = disabled
        // A disabled server sends no command items; nothing is left to show.
        dashboard.state.actionMenus = disabled ? {box: []} : {box: [{id: 'stop', label: 'Stop', section: '', danger: true}]}
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
        if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
        await router.push('/')
        const wrapper = mount(QuickSettings, {props: {context: 'session', container}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await wrapper.get('[aria-label="Quick settings"]').trigger('click')
        expect(wrapper.find('[data-action="container-actions"]').exists()).toBe(false)
    })

    it("omits device, parent and filter rows", async () => {
        const wrapper = await menu("containers")
        await wrapper.setProps({session: {agent: "codex", models: [], id: "123"}})
        expect(wrapper.text()).not.toContain("Back to work")
        expect(wrapper.find('[aria-label="This device"]').exists()).toBe(false)
        expect(wrapper.find('[data-action="filter"]').exists()).toBe(false)
        expect(wrapper.find('button[title="Settings · F2"]').exists()).toBe(true)
    })

    describe("Close session", () => {
        async function openSessionMenu(sessionId: string, actionsDisabled = false, state = 'idle') {
            const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
            seedContextMenus(dashboard, {prefix: "repo", commands: !actionsDisabled})
            dashboard.state.actionsDisabled = actionsDisabled
            dashboard.state.view = {seq: 1, gathered_at: "", columns: [], repos: [{prefix: "repo", containers: [{name: "box", short_name: "box", state: "Running", phase: null, cells: ["box"], card: {git: {ahead: null, behind: null}, cpu: {percent: null, limit_cores: null, load_level: "ok"}, memory: {used_bytes: null, limit_bytes: null, load_level: "ok"}, sessions: [
                {agent: "claude", state, session_id: "one", latest_task: "First task", activity_age_seconds: 4},
            ]}} as never]}]}
            const stub = {template: "<div />"}
            const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", component: stub}, {path: "/repos/:prefix/sessions/:agent/:sessionId", name: "session", component: stub}]})
            if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
            await router.push(`/repos/repo/sessions/claude/${sessionId}`)
            const wrapper = mount(QuickSettings, {props: {context: "session", container: "box"}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
            mounted.push(wrapper)
            await wrapper.get('[aria-label="Quick settings"]').trigger("click")
            await openSessionActions()
            return {dashboard, wrapper}
        }

        it("renders the session-only actions in server order without restoring the three-dot tree", async () => {
            const {dashboard, wrapper} = await openSessionMenu("one")
            const labels = () => wrapper.findAll('button.menu-row').map(button => menuLabel(button.element))
            expect(labels().slice(0, 5)).toEqual(['Restart session', 'Close session…', 'Jump to…', 'Jump to end', 'More sessions'])
            const actions = dashboard.state.ownSessionMenus.box!
            dashboard.state.ownSessionMenus.box = [actions[4]!, ...actions.slice(0, 4)]
            await flushPromises()
            expect(labels().slice(0, 5)).toEqual(['More sessions', 'Restart session', 'Close session…', 'Jump to…', 'Jump to end'])
            await wrapper.get('button.quick-trigger').trigger('click')
            await wrapper.get('button.quick-trigger').trigger('click')
            expect(wrapper.find('[data-action="close-session"]').exists()).toBe(false)
            expect(wrapper.text()).toContain('All notifications (0)')
        })

        it("asks first, then closes the open live session of its container", async () => {
            const {dashboard, wrapper} = await openSessionMenu("one")
            const close = vi.spyOn(dashboard, "closeAgentSession").mockResolvedValue({entryId: 1})
            await wrapper.get('[data-action="close-session"]').trigger("click")
            expect(close).not.toHaveBeenCalled()
            expect(wrapper.text()).toContain("Close this session?")
            await wrapper.get('[data-action="confirm-close-session"]').trigger("click")
            await flushPromises()
            expect(close).toHaveBeenCalledExactlyOnceWith("box", "one")
        })

        it.each(['close-session', 'jump', 'more-sessions'])("returns from breadcrumb %s to the session actions", async action => {
            const {wrapper} = await openSessionMenu("one")
            await wrapper.get('button.quick-trigger').trigger('click')
            await wrapper.vm.openContext(action)
            await flushPromises()
            await wrapper.get('[data-action="back"]').trigger('click')
            await flushPromises()
            expect(wrapper.find('[data-action="close-session"]').exists()).toBe(true)
            expect(wrapper.find('[aria-label="Display shortcuts"]').exists()).toBe(false)
            const selector = action === 'more-sessions' ? 'sessions' : action
            expect(document.activeElement).toBe(wrapper.get(`[data-action="${selector}"]`).element)
        })

        it("shows a refusal and keeps the menu open", async () => {
            const {dashboard, wrapper} = await openSessionMenu("one")
            vi.spyOn(dashboard, "closeAgentSession").mockResolvedValue({reason: "Jailbee command is not allowed: agent close"})
            await wrapper.get('[data-action="close-session"]').trigger("click")
            await wrapper.get('[data-action="confirm-close-session"]').trigger("click")
            await flushPromises()
            expect(wrapper.get('[role="alert"]').text()).toContain("not allowed")
        })

        it.each(['shell', 'error:quota'])("closes a registered live session in %s state", async state => {
            const {dashboard, wrapper} = await openSessionMenu('one', false, state)
            const close = vi.spyOn(dashboard, 'closeAgentSession').mockResolvedValue({entryId: 1})
            expect(wrapper.find('[data-action="close-session"]').exists()).toBe(true)
            await wrapper.get('[data-action="close-session"]').trigger('click')
            await wrapper.get('[data-action="confirm-close-session"]').trigger('click')
            await flushPromises()
            expect(close).toHaveBeenCalledExactlyOnceWith('box', 'one')
        })

        it("is not offered for a session that is not live or while commands are disabled", async () => {
            expect((await openSessionMenu("gone")).wrapper.find('[data-action="close-session"]').exists()).toBe(false)
            expect((await openSessionMenu("one", true)).wrapper.find('[data-action="close-session"]').exists()).toBe(false)
        })
    })

    it('keeps the compact card Outbox dialog after quick settings closes', async () => {
        const {wrapper, dashboard} = await globalMenu('session', dashboard => {
            dashboard.state.view = {seq: 1, gathered_at: '', columns: [], repos: [{prefix: 'repo', containers: [{name: 'box', short_name: 'box', state: 'Running', phase: null, cells: ['box'], card: {git: {ahead: null, behind: null}, cpu: {percent: null, limit_cores: null, load_level: 'ok'}, memory: {used_bytes: null, limit_bytes: null, load_level: 'ok'}, sessions: []}}]}]} as never
            dashboard.state.actionMenus.box = [{id: 'outbox', label: 'Outbox', section: '', danger: false, view: 'outbox', target: 'box'}]
        })
        await wrapper.get('button[aria-label="Actions for box"]').trigger('click')
        await flushPromises()
        const outbox = getByRole(document.body, 'menuitem', {name: 'Outbox'})
        expect(outbox).toBeTruthy()
        outbox!.click()
        await flushPromises()
        expect(wrapper.find('.compact-context').exists()).toBe(false)
        expect(document.body.textContent).toContain('Outbox')
        expect(dashboard.state.actionMenus.box).toBeTruthy()
    })

    it("shows live sessions and groups all sessions by state", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        seedContextMenus(dashboard)
        dashboard.state.view = {seq: 1, gathered_at: "", columns: [], repos: [{prefix: "repo", containers: [{name: "box", short_name: "box", state: "Running", phase: null, cells: ["box"], card: {git: {ahead: null, behind: null}, cpu: {percent: null, limit_cores: null, load_level: "ok"}, memory: {used_bytes: null, limit_bytes: null, load_level: "ok"}, sessions: [
            {agent: "claude", state: "idle", session_id: "one", latest_task: "First task", activity_age_seconds: 4},
            {agent: "claude", state: "waiting", session_id: "two", latest_task: "Needs answer", activity_age_seconds: 2},
        ]}} as never]}]}
        const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", component: {template: "<div />"}}, {path: "/:prefix/:agent/:sessionId", name: "session", component: {template: "<div />"}}]})
        if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
        await router.push("/")
        const wrapper = mount(QuickSettings, {props: {context: "session", container: "box"}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        await openSessionActions()
        expect(wrapper.text()).toContain("Needs answer")
        expect(wrapper.findAll('.ui-session-title').map(title => title.attributes('title'))).toContain('Needs answer')
        expect(wrapper.text()).toContain("1 waiting")
        await wrapper.findAll("button").find(button => button.text().includes("More sessions"))!.trigger("click")
        expect(wrapper.text().indexOf("Needs answer")).toBeLessThan(wrapper.text().indexOf("First task"))
        expect(wrapper.findAll('.ui-session-title').map(title => title.attributes('title'))).toEqual(['Needs answer', 'First task'])
        const headings = wrapper.findAll('[role="heading"]')
        expect(headings.map(heading => heading.text())).toEqual(['Waiting', 'Idle'])
        expect(headings.every(heading => heading.classes().includes('ui-menu-row-heading'))).toBe(true)
    })

    it("marks the current session and navigates to another session", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        seedContextMenus(dashboard)
        dashboard.state.view = {seq: 1, gathered_at: "", columns: [], repos: [{prefix: "repo", containers: [{name: "box", short_name: "box", state: "Running", phase: null, cells: ["box"], card: {git: {ahead: null, behind: null}, cpu: {percent: null, limit_cores: null, load_level: "ok"}, memory: {used_bytes: null, limit_bytes: null, load_level: "ok"}, sessions: [
            {agent: "claude", state: "waiting", session_id: "one", latest_task: "Current task", activity_age_seconds: 4},
            {agent: "claude", state: "idle", session_id: "two", latest_task: "Other task", activity_age_seconds: 2},
        ]}} as never]}]}
        const router = createRouter({history: createMemoryHistory(), routes: [{path: "/:prefix/:agent/:sessionId", name: "session", component: {template: "<div />"}}]})
        if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
        await router.push("/repo/claude/one")
        const wrapper = mount(QuickSettings, {props: {context: "session", container: "box"}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        await openSessionActions()
        await wrapper.get('[data-action="sessions"]').trigger("click")
        const current = wrapper.findAll("button").find(button => button.text().includes("Current task"))!
        expect(current.attributes("aria-current")).toBe("true")
        expect(current.attributes("aria-pressed")).toBeUndefined()
        expect(current.attributes("data-state")).toBe("checked")
        expect(wrapper.get('[role="heading"]').text()).toBe("Waiting")
        expect(current.get('[role="img"]').attributes("aria-hidden")).toBe("true")
        expect(getByRole(wrapper.element, 'button', {name: 'Current task box · waiting for you'})).toBe(current.element)
        await wrapper.findAll("button").find(button => button.text().includes("Other task"))!.trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.path).toBe("/repo/claude/two")
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    })

    it("navigates from a recent session row in Session and follows live membership", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        seedContextMenus(dashboard)
        const view = (sessions: object[]) => ({seq: 1, gathered_at: "", columns: [], repos: [{prefix: "repo", containers: [{name: "box", short_name: "box", state: "Running", phase: null, cells: ["box"], card: {git: {ahead: null, behind: null}, cpu: {percent: null, limit_cores: null, load_level: "ok"}, memory: {used_bytes: null, limit_bytes: null, load_level: "ok"}, sessions}} as never]}]})
        dashboard.state.view = view([{agent: "claude", state: "waiting", session_id: "two", latest_task: "Needs answer", activity_age_seconds: 2}])
        const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", component: {template: "<div />"}}, {path: "/:prefix/:agent/:sessionId", name: "session", component: {template: "<div />"}}]})
        if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
        await router.push("/")
        const wrapper = mount(QuickSettings, {props: {context: "session", container: "box"}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        await openSessionActions()
        const row = () => wrapper.findAll("button").find(button => button.text().includes("Needs answer"))
        expect(row()).toBeDefined()
        dashboard.state.view = view([])
        await flushPromises()
        expect(row()).toBeUndefined()
        dashboard.state.view = view([{agent: "claude", state: "waiting", session_id: "two", latest_task: "Needs answer", activity_age_seconds: 2}])
        await flushPromises()
        await row()!.trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.path).toBe("/repo/claude/two")
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    })

    it("keeps focus without remeasuring unchanged sessions on dashboard updates", async () => {
        settings.displayProfile = "eink"
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        seedContextMenus(dashboard)
        const snapshot = () => ({seq: 1, gathered_at: "", columns: [], repos: [{prefix: "repo", containers: [{name: "box", short_name: "box", state: "Running", phase: null, cells: ["box"], card: {git: {ahead: null, behind: null}, cpu: {percent: null, limit_cores: null, load_level: "ok"}, memory: {used_bytes: null, limit_bytes: null, load_level: "ok"}, sessions: [{agent: "claude", state: "idle", session_id: "one", latest_task: "Task", activity_age_seconds: 4}]}} as never]}]})
        dashboard.state.view = snapshot()
        const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", component: {template: "<div />"}}, {path: "/:prefix/:agent/:sessionId", name: "session", component: {template: "<div />"}}]})
        if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
        await router.push("/")
        const wrapper = mount(QuickSettings, {props: {context: "session", container: "box"}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        await openSessionActions()
        await wrapper.get('[data-action="sessions"]').trigger("click")
        await flushPromises()
        const row = wrapper.findAll("button").find(button => button.text().includes("Task"))!.element as HTMLElement
        row.focus()
        const measure = vi.spyOn(row, "getBoundingClientRect")
        dashboard.state.view = snapshot()
        await flushPromises()
        expect(document.activeElement).toBe(row)
        expect(measure).not.toHaveBeenCalled()
        measure.mockRestore()
    })

    it("reads the prompts only while the Jump submenu is open", async () => {
        const prompts = vi.fn(() => [{id: "one", text: "Hello"}])
        const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", component: {template: "<div />"}}, {path: "/:prefix/:agent/:sessionId", name: "session", component: {template: "<div />"}}]})
        if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
        await router.push("/")
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        seedContextMenus(dashboard)
        const wrapper = mount(QuickSettings, {props: {context: "session", container: "box"}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard, "quick-jump": {prompts, select() {}, register() {}}}}})
        mounted.push(wrapper)
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        await flushPromises()
        expect(prompts).not.toHaveBeenCalled()
        await openSessionActions()
        await wrapper.get('[data-action="jump"]').trigger("click")
        expect(wrapper.text()).toContain("Hello")
    })

    it('opens Jump to alongside the session actions on desktop', async () => {
        vi.stubGlobal('matchMedia', (media: string) => ({media, matches: media.includes('pointer: fine') && media.includes('min-width'), addEventListener() {}, removeEventListener() {}}))
        try {
            const wrapper = await menu('session')
            await openSessionActions()
            const jump = wrapper.get('[data-action="jump"]')
            await jump.trigger('click')
            const dialog = wrapper.get<HTMLElement>('[role="dialog"]')
            const flyout = getByRole(dialog.element, 'group', {name: 'Jump to'})
            expect(getByRole(dialog.element, 'button', {name: 'More sessions'})).toBeTruthy()
            expect(document.activeElement).toBe(getByRole(flyout, 'button', {name: 'Start'}))
            await wrapper.get('[data-action="jump"]').trigger('keydown', {key: 'Escape'})
            expect(flyout.isConnected).toBe(false)
            expect(document.activeElement).toBe(jump.element)
        } finally { vi.unstubAllGlobals() }
    })

    it("opens Jump to in place and returns focus to its row", async () => {
        const wrapper = await menu("session")
        await openSessionActions()
        const jump = wrapper.get('[data-action="jump"]')
        await jump.trigger("click")
        expect(wrapper.text()).toContain("Latest answer")
        expect(wrapper.text()).not.toContain("Keyboard shortcuts")
        await wrapper.get('[role="dialog"]').trigger("keydown", {key: "Escape"})
        await flushPromises()
        expect(wrapper.text()).toContain("More sessions")
        expect(document.activeElement).toBe(wrapper.get('[data-action="jump"]').element)
        await wrapper.get('[data-action="jump"]').trigger("click")
        await wrapper.get('[role="dialog"]').trigger("keydown", {key: "Escape"})
        await wrapper.get('[role="dialog"]').trigger("keydown", {key: "Escape"})
        await flushPromises()
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        expect(wrapper.find('[aria-label="Display shortcuts"]').exists()).toBe(true)
        expect(wrapper.text()).not.toContain("Latest answer")
    })

    it("offers the shared jump to end action in the session menu", async () => {
        const wrapper = await menu("session")
        await openSessionActions()
        await wrapper.setProps({followCount: 2})
        await flushPromises()
        getByRole(wrapper.element, 'button', {name: 'Jump to end, 2 new messages'}).click()
        await flushPromises()
        expect(wrapper.emitted("jump-to-end")).toHaveLength(1)
    })

    it("pages rows only on e-ink", async () => {
        vi.stubGlobal("innerHeight", 180)
        const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
            return {top: this.classList.contains("quick-panel") ? 50 : 0, height: 50} as DOMRect
        })
        try {
            const wrapper = await menu("containers")
            expect(wrapper.get('[aria-label="Settings pages"]').attributes("hidden")).toBeDefined()
            settings.displayProfile = "eink"
            await flushPromises()
            expect(wrapper.get('[aria-label="Settings pages"]').text()).toContain("1 / ")
            await wrapper.get('[role="dialog"]').trigger("keydown", {key: "PageDown"})
            expect(wrapper.get('[aria-label="Settings pages"]').text()).toContain("2 / ")
            await wrapper.get('[role="dialog"]').trigger("keydown", {key: "PageUp"})
            expect(wrapper.get('[aria-label="Settings pages"]').text()).toContain("1 / ")
        } finally {
            geometry.mockRestore()
            vi.unstubAllGlobals()
        }
    })

    it("repaginates when menu rows appear while open on e-ink", async () => {
        vi.stubGlobal("innerHeight", 180)
        const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
            return {top: this.classList.contains("quick-panel") ? 50 : 0, height: 50} as DOMRect
        })
        try {
            settings.displayProfile = "eink"
            const wrapper = await menu("session")
            await openSessionActions()
            await flushPromises()
            expect((wrapper.findAll('button').find(button => menuLabel(button.element) === 'Jump to end')!.element as HTMLElement).hidden).toBe(true)
        } finally { geometry.mockRestore(); vi.unstubAllGlobals() }
    })

    it("repaginates a reordered same-length session action list on e-ink", async () => {
        vi.stubGlobal('innerHeight', 180)
        vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
            return {top: this.classList.contains('quick-panel') ? 50 : 0, height: 50} as DOMRect
        })
        try {
            settings.displayProfile = 'eink'
            const {wrapper, dashboard} = await globalMenu('session')
            await openSessionActions()
            const actions = dashboard.state.ownSessionMenus.box!
            dashboard.state.ownSessionMenus.box = [actions[4]!, ...actions.slice(0, 4)]
            await flushPromises()
            const more = wrapper.get('[data-action="sessions"]').element as HTMLElement
            const jump = wrapper.get('[data-action="jump"]').element as HTMLElement
            expect(more.hidden).toBe(true)
            expect(jump.hidden).toBe(true)
            await wrapper.get('[role="dialog"]').trigger('keydown', {key: 'PageDown'})
            expect(more.hidden).toBe(false)
            expect(jump.hidden).toBe(true)
        } finally { vi.unstubAllGlobals() }
    })

    it("repaginates live session changes in More sessions on e-ink", async () => {
        vi.stubGlobal("innerHeight", 180)
        const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
            return {top: this.classList.contains("quick-panel") ? 50 : 0, height: 50} as DOMRect
        })
        try {
            settings.displayProfile = "eink"
            const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
            seedContextMenus(dashboard)
            const sessions = [{agent: "claude", state: "idle", session_id: "one", latest_task: "First", activity_age_seconds: 4}]
            dashboard.state.view = {seq: 1, gathered_at: "", columns: [], repos: [{prefix: "repo", containers: [{name: "box", short_name: "box", state: "Running", phase: null, cells: ["box"], card: {git: {ahead: null, behind: null}, cpu: {percent: null, limit_cores: null, load_level: "ok"}, memory: {used_bytes: null, limit_bytes: null, load_level: "ok"}, sessions}} as never]}]}
            const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", component: {template: "<div />"}}, {path: "/:prefix/:agent/:sessionId", name: "session", component: {template: "<div />"}}]})
            if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
            await router.push("/")
            const wrapper = mount(QuickSettings, {props: {context: "session", container: "box"}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
            mounted.push(wrapper)
            await wrapper.get('[aria-label="Quick settings"]').trigger("click")
            await openSessionActions()
            await wrapper.get('[data-action="sessions"]').trigger("click")
            dashboard.state.view.repos[0]!.containers[0]!.card!.sessions!.push({agent: "claude", state: "waiting", session_id: "two", latest_task: "Second", activity_age_seconds: 1} as never)
            await flushPromises()
            const second = wrapper.findAll('.session-row').find(row => row.text().includes("Second"))!
            expect((second.element as HTMLElement).hidden).toBe(true)
        } finally { geometry.mockRestore(); vi.unstubAllGlobals() }
    })

    it("returns to the visible origin page from a submenu on e-ink", async () => {
        vi.stubGlobal("innerHeight", 180)
        const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
            return {top: this.classList.contains("quick-panel") ? 50 : 0, height: 50} as DOMRect
        })
        try {
            settings.displayProfile = "eink"
            const wrapper = await menu("session")
            await wrapper.get('[role="dialog"]').trigger("keydown", {key: "PageDown"})
            await openSessionActions()
            await wrapper.get('[role="dialog"]').trigger('keydown', {key: 'PageDown'})
            await wrapper.get('[role="dialog"]').trigger('keydown', {key: 'PageDown'})
            await wrapper.get('[data-action="jump"]').trigger("click")
            await wrapper.get('[data-action="back"]').trigger("click")
            await flushPromises()
            const jump = wrapper.get('[data-action="jump"]').element as HTMLElement
            expect(jump.hidden).toBe(false)
            expect(document.activeElement).toBe(jump)
        } finally { geometry.mockRestore(); vi.unstubAllGlobals() }
    })

    it("does not restore trigger focus on navigation", async () => {
        const wrapper = await menu()
        const icon = wrapper.get('button[aria-label="Quick settings"]')
        await wrapper.get('button[title="Settings · F2"]').trigger('click')
        await flushPromises()
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
        expect(document.activeElement).not.toBe(icon.element)
    })

    it("does not restore trigger focus on a route change", async () => {
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: "/", component: {template: "<div />"}},
            {path: "/other", component: {template: "<div />"}},
            {path: "/settings", name: "settings", component: {template: "<div />"}},
        ]})
        if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
        await router.push("/")
        const wrapper = mount(QuickSettings, {attachTo: document.body, global: {plugins: [router]}})
        mounted.push(wrapper)
        const icon = wrapper.get('button[aria-label="Quick settings"]')
        await icon.trigger("click")
        await flushPromises()
        if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
        await router.push("/other")
        await flushPromises()
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
        expect(document.activeElement).not.toBe(icon.element)
    })

    it("passes the real trigger to Settings even when the component click has no DOM currentTarget", async () => {
        const openSettings = vi.fn()
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: "/", component: {template: "<div />"}},
        ]})
        if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
        await router.push("/")
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        seedContextMenus(dashboard)
        const wrapper = mount(QuickSettings, {attachTo: document.body,
            global: {plugins: [router], provide: {[DASHBOARD]: dashboard, "open-settings": openSettings}}})
        mounted.push(wrapper)
        wrapper.getComponent(IconButton).vm.$emit("click", new MouseEvent("click"))
        await flushPromises()
        await wrapper.get('button[title="Settings · F2"]').trigger("click")
        expect(openSettings).toHaveBeenCalledWith(wrapper.get('button[aria-label="Quick settings"]').element)
    })

    it("opens from the icon, closes by icon, Escape and backdrop, and restores focus", async () => {
        const wrapper = await menu()
        const icon = wrapper.get('button[aria-label="Quick settings"]')
        expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
        await icon.trigger("click")
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
        await vi.waitFor(() => expect(document.activeElement).toBe(icon.element))
        await icon.trigger("click")
        await wrapper.get('[role="dialog"]').trigger("keydown", {key: "Escape"})
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
        await vi.waitFor(() => expect(document.activeElement).toBe(icon.element))
        await icon.trigger("click")
        await vi.waitFor(async () => {
            await wrapper.get(".ui-dialog-scrim").trigger("pointerdown", {button: 0})
            await flushPromises()
            expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
        })
        await vi.waitFor(() => expect(document.activeElement).toBe(icon.element))
    })
})

it.each(['containers', 'session'] as const)('keeps Lock now in the logo/context menus, not the %s quick menu', async context => {
    sessionLock.state.status = {state: 'unlocked', idle_seconds: 600, forced: false, device_name: 'Browser'}
    const {wrapper} = await globalMenu(context)
    expect(wrapper.text()).not.toContain('Lock now')
})

it.each([["1", "global"], ["2", "repository"], ["3", "container"], ["4", "session"]])("opens breadcrumb %s while the menu is open", async (digit, level) => {
    const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", component: {template: "<div />"}}]})
    await router.push("/")
    const openBreadcrumb = vi.fn(() => true)
    const wrapper = mount(QuickSettings, {attachTo: document.body, global: {plugins: [router], provide: {"open-breadcrumb": openBreadcrumb}}})
    mounted.push(wrapper)
    await wrapper.get('button[aria-label="Quick settings"]').trigger("click")
    await flushPromises()
    wrapper.get('[role="dialog"]').element.dispatchEvent(new KeyboardEvent("keydown", {key: digit, bubbles: true}))
    await flushPromises()
    expect(openBreadcrumb).toHaveBeenCalledWith(level)
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
})
