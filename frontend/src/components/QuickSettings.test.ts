import {config} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {flushPromises, mount, type VueWrapper} from "@vue/test-utils"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory, createRouter} from "vue-router"
import {getByRole} from "@testing-library/dom"
import {reloadSettings, settings, startSettings} from "../settings"
import QuickSettings from "./QuickSettings.vue"
import ActionToasts from './ActionToasts.vue'
import {DASHBOARD, Dashboard} from "../dashboard"
import IconButton from "./ui/IconButton.vue"
import {ICON_PATHS} from "./ui/material-symbols/paths"
import {CONTEXT_MENU_SECTIONS, globalMenuItems, menuLabel, seedContextMenus, sessionMenuItems} from "../test-data/contextMenus"
import {sessionLock, type LockStatus} from "../sessionLock"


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

async function globalMenu(context: "containers" | "container" | "session", setup: (dashboard: Dashboard) => void = () => {}) {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    seedContextMenus(dashboard)
    dashboard.state.actionsDisabled = false
    dashboard.state.globalActions = GLOBAL_ACTIONS
    dashboard.state.menuSections = CONTEXT_MENU_SECTIONS
    setup(dashboard)
    const globals = dashboard.state.globalActions.length ? dashboard.state.globalActions : globalMenuItems(false)
    dashboard.state.globalActions = globals
    dashboard.state.sessionMenus = {box: sessionMenuItems('box', 'alpha', dashboard.state.actionMenus.box?.filter(item => item.label !== 'Repository' && item.label !== 'Global') ?? [], globals, !dashboard.state.actionsDisabled)}
    const stub = {template: '<div />'}
    const router = createRouter({history: createMemoryHistory(), routes: [
        {path: '/', component: stub},
        {path: '/containers/:name', name: 'container', component: stub},
        {path: '/containers/:name/files/:path(.*)*', name: 'container-files', component: stub},
        {path: '/repos/:prefix/sessions/:agent/:sessionId', name: 'session', component: stub},
    ]})
    if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
    await router.push('/')
    const wrapper = mount(QuickSettings, {props: {context, container: context === 'session' ? 'box' : null}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    await wrapper.get('button.quick-trigger').trigger('click')
    await flushPromises()
    /** Each row's text, "—" marking a divider before it and "#" a heading. */
    const rows = () => wrapper.findAll('.menu-row:not(.display-shortcuts):not(.content-width)').map(row =>
        `${row.attributes('data-section-start') !== undefined ? '— ' : ''}${row.attributes('role') === 'heading' ? '# ' : ''}${menuLabel(row.element)}`)
    const button = (label: string) => wrapper.findAll('button').find(b => menuLabel(b.element) === label)!
    return {wrapper, dashboard, router, rows, button}
}

it('reports stale and disabled context selections through shared feedback', async () => {
    const {wrapper, dashboard} = await globalMenu('session', dashboard => {
        dashboard.state.actionMenus.box = [{id: 'disabled', label: 'Denied', section: '', danger: false, disabled: true, reason: 'Not permitted'}]
    })
    wrapper.vm.selectContext('missing')
    expect(dashboard.state.actionNotice).toBe('This action is unavailable.')
    dashboard.state.actionNotice = null
    wrapper.vm.selectContext('disabled')
    expect(dashboard.state.actionNotice).toBe('Not permitted')
    dashboard.state.actionNotice = null
    wrapper.vm.selectContext('recent:missing')
    expect(dashboard.state.actionNotice).toMatch(/session is unavailable/i)
})

it('reports when a selected command becomes disabled', async () => {
    const {wrapper, dashboard, router} = await globalMenu('session', dashboard => {
        dashboard.state.actionMenus.box = [{id: 'command', label: 'Command', section: '', danger: false, context: 'container'}]
    })
    const toasts = mount(ActionToasts, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    mounted.push(toasts)
    const run = vi.spyOn(dashboard, 'runMenuItem')
    dashboard.state.actionsDisabled = true
    wrapper.vm.selectContext('command')
    await flushPromises()
    expect(toasts.get('[aria-label="Action feedback"]').text()).toContain('Actions are unavailable.')
    await toasts.get('[aria-label="Close notification"]').trigger('click')
    expect(toasts.get('[aria-label="Action feedback"]').text()).not.toContain('Actions are unavailable.')
    wrapper.vm.selectContext('command')
    await flushPromises()
    expect(toasts.get('[aria-label="Action feedback"]').text()).toContain('Actions are unavailable.')
    await toasts.get('[aria-label="Close notification"]').trigger('click')
    expect(run).not.toHaveBeenCalled()
})

it('reports a restart whose live session is missing', async () => {
    const {wrapper, dashboard} = await globalMenu('session')
    dashboard.state.sessionMenus.box = [{id: 'restart-missing', label: 'Restart', section: '', danger: false, context: 'session', view: 'restart-session'}]
    wrapper.vm.selectContext('restart-missing')
    expect(dashboard.state.actionNotice).toMatch(/session is unavailable/i)
})

describe("Global menu", () => {
    it('places session quick actions before display controls and other actions', async () => {
        const {wrapper} = await globalMenu('session', dashboard => {
            dashboard.state.menuSections = [...CONTEXT_MENU_SECTIONS, {path: 'Quick', label: 'Quick', icon: 'files', kind: 'group'}]
            dashboard.state.actionMenus.box = [{id: 'files', label: 'Files', section: 'Quick', danger: false, hotkey: 'f'}]
        })
        const dialog = wrapper.get('[role="dialog"]').element
        const quick = dialog.querySelector('[aria-label="Quick actions"]')!
        const display = dialog.querySelector('[aria-label="Display shortcuts"]')!
        expect(quick.compareDocumentPosition(display) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    })
    it.each(['files', 'sessions'] as const)('opens the actual %s view from its quick chip hotkey', async view => {
        const {wrapper, router, dashboard} = await globalMenu('session', dashboard => {
            dashboard.state.menuSections = [...CONTEXT_MENU_SECTIONS, {path: 'Quick', label: 'Quick', icon: 'files', kind: 'group'}]
            dashboard.state.fileRoots = [{name: 'box', path: '/workspace', state: 'Running'}]
            dashboard.state.actionMenus.box = [{id: 'quick', label: view === 'files' ? 'Files' : 'Sessions', view, section: 'Quick', danger: false, hotkey: 'f'}]
        })
        const run = vi.spyOn(dashboard, 'runMenuItem')
        const chips = wrapper.findAll<HTMLButtonElement>('.ui-menu-quick-chip:not(:disabled)')
        expect(chips.length).toBeGreaterThan(0)
        const first = chips[0]!.element
        first.focus()
        const hotkey = first.dataset.hotkey!
        expect(hotkey).toBeTruthy()
        const event = new KeyboardEvent('keydown', {key: hotkey, bubbles: true, cancelable: true})
        first.dispatchEvent(event)
        await flushPromises()
        expect(event.defaultPrevented).toBe(true)
        expect(router.currentRoute.value.name).toBe(view === 'files' ? 'container-files' : 'container')
        expect(router.currentRoute.value.params.name).toBe('box')
        expect(run).not.toHaveBeenCalled()
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    })
    it('does not consume hotkeys from the focused content width input', async () => {
        const {wrapper} = await globalMenu('session', dashboard => {
            dashboard.state.actionMenus = {box: [{id: 'run', label: 'Run', section: '', danger: false, hotkey: 'x'}]}
        })
        const input = wrapper.get('input[aria-label="Content width"]').element as HTMLInputElement
        input.focus()
        const event = new KeyboardEvent('keydown', {key: 'x', bubbles: true, cancelable: true})
        input.dispatchEvent(event)
        expect(event.defaultPrevented).toBe(false)
    })

    it('includes unavailable rows and quick chips in keyboard navigation and explains them', async () => {
        const {wrapper, dashboard} = await globalMenu('session', dashboard => {
            dashboard.state.menuSections = [...CONTEXT_MENU_SECTIONS, {path: 'Quick', label: 'Quick', icon: 'files', kind: 'group'}]
            dashboard.state.actionMenus = {box: [
                {id: 'files', label: 'Files', section: 'Quick', danger: false, disabled: true, reason: 'Files unavailable', hotkey: 'F'},
                {id: 'no', label: 'Refused', section: '', danger: false, disabled: true, reason: 'Not permitted', hotkey: 'x'},
            ]}
        })
        const run = vi.spyOn(dashboard, 'runMenuItem')
        const dialog = wrapper.get('[role="dialog"]')
        await dialog.trigger('keydown', {key: 'Home'})
        const chip = wrapper.get('[aria-label="Files · F"]')
        expect(document.activeElement).toBe(chip.element)
        expect(chip.attributes('tabindex')).not.toBe('-1')
        expect(document.getElementById(chip.attributes('aria-describedby')!)?.textContent).toBe('Files unavailable')
        const {menuFeedback} = await import('../menuFeedback')
        menuFeedback.value = ''
        await chip.trigger('keydown', {key: 'Enter'})
        expect(menuFeedback.value).toBe('Files unavailable')
        const refused = wrapper.get<HTMLButtonElement>('button[title="Not permitted"]')
        refused.element.focus()
        await dialog.trigger('keydown', {key: 'ArrowUp'})
        await dialog.trigger('keydown', {key: 'ArrowDown'})
        expect(document.activeElement).toBe(refused.element)
        await refused.trigger('keydown', {key: ' '})
        expect(menuFeedback.value).toBe('Not permitted')
        expect(run).not.toHaveBeenCalled()
        expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    })

    it('does not consume disabled row hotkeys', async () => {
        const {wrapper} = await globalMenu('session', dashboard => {
            dashboard.state.actionMenus = {box: [{id: 'no', label: 'Refused', section: '', danger: false, disabled: true, hotkey: 'x'}]}
        })
        const dialog = wrapper.get('[role="dialog"]').element
        const event = new KeyboardEvent('keydown', {key: 'x', bubbles: true, cancelable: true})
        dialog.dispatchEvent(event)
        expect(event.defaultPrevented).toBe(false)
    })
    it("groups the dashboard menu: quick row, System, views, then settings to help", async () => {
        const {wrapper, rows} = await globalMenu('containers')
        expect(wrapper.find('.display-shortcuts').exists()).toBe(true)
        expect(rows()).toEqual([
            'Show: All', '— # System', 'Stop all…', 'Resume…',
            '— # Views', 'Accounts', 'Notifications',
            '— # Settings', 'Settings', 'Keyboard shortcuts', 'Help',
        ])
    })

    it("opens the filter choice from the Show row and names the new choice", async () => {
        const {wrapper, rows} = await globalMenu('containers')
        await wrapper.get('[data-action="filter"]').trigger('click')
        expect(wrapper.get('[aria-label="All"]').attributes('aria-pressed')).toBe('true')
        await wrapper.get('[aria-label="Running"]').trigger('click')
        await flushPromises()
        expect(settings.containerFilter).toBe('running')
        expect(rows()).toContain('Show: Running')
        expect(document.activeElement).toBe(wrapper.get('[data-action="filter"]').element)
    })

    it("runs a global command by its opaque id and opens the view items", async () => {
        const {wrapper, dashboard, button} = await globalMenu('containers')
        const run = vi.spyOn(dashboard, 'runMenuItem').mockImplementation(() => {})
        await button('Stop all…').trigger('click')
        expect(run).toHaveBeenCalledWith('stop-all')
        await wrapper.get('[aria-label="Quick settings"]').trigger('click')
        await button('Notifications').trigger('click')
        expect(dashboard.state.questionQueueOpen).toBe(true)
        expect(run).toHaveBeenCalledTimes(1)
    })

    it("keeps Show and server-declared local views when commands are disabled", async () => {
        const {rows} = await globalMenu('containers', dashboard => {
            dashboard.state.actionsDisabled = true
            dashboard.state.globalActions = []
        })
        expect(rows()).toEqual(['Show: All', '— # Settings', 'Settings', 'Keyboard shortcuts'])
    })

    it("puts container items inline before Session, Repository and Global in the reader", async () => {
        const {rows} = await globalMenu('session', dashboard => {
            dashboard.state.actionMenus = {box: [{id: 'restart', label: 'Restart', section: '', danger: false}]}
        })
        expect(rows()).toEqual(['— Restart', 'Session', 'Repository', 'Global'])
    })

    it("includes System commands once under Global in the reader", async () => {
        const {wrapper, rows} = await globalMenu('session')
        await wrapper.get('[data-submenu="Global"]').trigger('click')
        expect(rows()).toEqual(['Global', '# System', 'Stop all…', 'Resume…', '— # Views', 'Accounts', 'Notifications', '— # Settings', 'Settings', 'Keyboard shortcuts', 'Help'])
    })

    it("keeps the System group out of a container view's menu", async () => {
        const {rows} = await globalMenu('container')
        expect(rows()).not.toContain('Stop all…')
        expect(rows()).not.toContain('# System')
    })

    it("draws the container tree inline and drills into its submenus", async () => {
        const {wrapper, dashboard, rows, button} = await globalMenu('session', dashboard => {
            dashboard.state.actionMenus = {box: [
                {id: 'sessions', label: 'Sessions', section: '', danger: false, view: 'sessions'},
                {label: 'Git', icon: 'git', items: [{id: 'pull', label: 'Send commits', section: '', danger: false}]},
                {label: 'Network', icon: 'network', items: [{id: 'strict', label: 'Strict network', section: '', danger: false}]},
                {label: 'Snapshots', icon: 'snapshot', items: [{id: 'snap', label: 'Create snapshot', section: '', danger: false}]},
                {label: 'Lifecycle', icon: 'lifecycle', items: [{id: 'destroy', label: 'Destroy', section: '', danger: true}]},
            ]}
        })
        const run = vi.spyOn(dashboard, 'runMenuItem').mockImplementation(() => {})
        expect(rows()).toEqual(['— Sessions', 'Git', 'Network', 'Snapshots', 'Lifecycle', 'Session', 'Repository', 'Global'])
        await button('Lifecycle').trigger('click')
        expect(button('Destroy').attributes('data-variant')).toBe('danger')
        await wrapper.get('[data-action="back"]').trigger('click')
        await flushPromises()
        await button('Snapshots').trigger('click')
        expect(rows()).toEqual(['Snapshots', 'Create snapshot'])
        await wrapper.get('[data-action="back"]').trigger('click')
        await flushPromises()
        expect(rows()).toEqual(['— Sessions', 'Git', 'Network', 'Snapshots', 'Lifecycle', 'Session', 'Repository', 'Global'])
        expect(document.activeElement).toBe(button('Snapshots').element)
        await button('Network').trigger('click')
        await wrapper.get('[role="dialog"]').trigger('keydown', {key: 'Escape'})
        await flushPromises()
        expect(document.activeElement).toBe(button('Network').element)
        await button('Network').trigger('click')
        await button('Strict network').trigger('click')
        expect(run).toHaveBeenCalledWith('strict')
    })

    it("opens an inline container view item even when commands are disabled", async () => {
        const {wrapper, router, dashboard, button} = await globalMenu('session', dashboard => {
            dashboard.state.actionsDisabled = true
            dashboard.state.globalActions = []
            dashboard.state.actionMenus = {box: [{id: 'sessions', label: 'Sessions', section: '', danger: false, view: 'sessions'}]}
        })
        const run = vi.spyOn(dashboard, 'runMenuItem').mockImplementation(() => {})
        expect(wrapper.find('[data-submenu="Global"]').exists()).toBe(true)
        await button('Sessions').trigger('click')
        await flushPromises()
        expect(router.currentRoute.value.name).toBe('container')
        expect(run).not.toHaveBeenCalled()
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
        ['info', [doneEntry], [], 'Quick settings, 1 finished'],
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

    it("starts the menu with summary rows that open the notification sheet at a filter", async () => {
        const {wrapper, dashboard} = await globalMenu('containers', dashboard => {
            dashboard.state.actionEntries = [runningEntry, failedEntry, doneEntry]
            dashboard.state.commandQuestions = [mergeQuestion]
        })
        const summaries = wrapper.findAll('.summary-row')
        expect(summaries.map(row => row.text())).toEqual([
            '1 running · 1 failed · 1 finisheddestroy feat-x · fork review-2 · git pull child-1',
            '1 question waitingorchestrator · Merge child-3?',
        ])
        const detail = summaries[0]!.get('small')
        expect(detail.attributes('title')).toBe('destroy feat-x · fork review-2 · git pull child-1')
        expect(detail.classes()).toContain('ui-clamp-secondary')
        const panelRows = Array.from(wrapper.get('.quick-panel').element.querySelectorAll('.menu-row'))
        expect(panelRows.indexOf(summaries[1]!.element)).toBeLessThan(panelRows.indexOf(wrapper.get('.display-shortcuts').element))
        await summaries[1]!.trigger('click')
        expect(dashboard.state.questionQueueOpen).toBe(true)
        expect(dashboard.state.notificationFilter).toBe('questions')
        await flushPromises()
        expect(wrapper.find('.summary-row').exists()).toBe(false)
    })

    it("opens the whole list from the activity summary without a Notifications item", async () => {
        const {wrapper, dashboard} = await globalMenu('containers', dashboard => {
            dashboard.state.globalActions = dashboard.state.globalActions.filter(item => !('view' in item) || item.view !== 'notifications')
            dashboard.state.actionEntries = [runningEntry, failedEntry]
            dashboard.state.commandQuestions = [mergeQuestion]
            dashboard.state.notificationFilter = 'failed'
        })
        expect(wrapper.findAll('.menu-row').some(row => row.text().startsWith('Notifications'))).toBe(false)
        expect(trigger(wrapper).find('.menu-button-dot').attributes('data-severity')).toBe('failed')
        await wrapper.get('.summary-row').trigger('click')
        expect(dashboard.state.questionQueueOpen).toBe(true)
        expect(dashboard.state.notificationFilter).toBe('all')
    })

    it("opens the sheet from a summary row when commands are disabled and only an agent waits", async () => {
        const {wrapper, dashboard} = await globalMenu('session', dashboard => {
            dashboard.state.actionsDisabled = true
            dashboard.state.notifications = [{key: 'wait', type: 'waiting', container: 'box', session: 's1', title: 'box: session s1 is waiting', body: null,
                created_at: '2026-11-28T12:00:00Z', resolved: false, prefix: 'alpha', repo_root: null, agent: 'claude', source: null}]
        })
        // No Notifications item without commands: the summary row is the way in.
        expect(wrapper.findAll('.menu-row').some(row => row.text().startsWith('Notifications'))).toBe(false)
        const summary = wrapper.get('.summary-row')
        expect(summary.text()).toContain('1 waiting')
        await summary.trigger('click')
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
        expect(wrapper.get('[data-summary="questions"]').text()).toContain('1 question waiting')
        dashboard.state.commandQuestions = []
        await flushPromises()
        expect(trigger(wrapper).find('.menu-button-dot').exists()).toBe(false)
        expect(wrapper.find('[data-summary="questions"]').exists()).toBe(false)
        // The summary still counts what the list holds.
        expect(wrapper.get('.summary-row').text()).toContain('1 failed · 1 finished')
    })

    it("summarizes agents waiting for you and opens the first waiting container", async () => {
        const card = (state: string) => ({sessions: [{agent: 'claude', state, activity_age_seconds: 1}], cpu: {percent: null, limit_cores: null, load_level: 'ok' as const}, memory: {used_bytes: null, limit_bytes: null, load_level: 'ok' as const}, git: {ahead: null, behind: null}})
        const row = (name: string, state: string) => ({name, short_name: name, state: 'Running', phase: null, agent: null, cells: [name], card: card(state)})
        const {wrapper, router} = await globalMenu('containers', dashboard => {
            dashboard.state.view = {seq: 1, gathered_at: '', columns: [], repos: [{prefix: 'alpha', containers: [row('alpha-1', 'busy'), row('alpha-2', 'waiting'), row('alpha-3', 'waiting')]}]} as never
        })
        const waiting = wrapper.get('[data-summary="waiting"]')
        expect(waiting.text()).toBe('2 agents waiting for youalpha-2 · alpha-3')
        // Agents waiting are not action state: the dot stays with actions and questions.
        expect(trigger(wrapper).find('.menu-button-dot').exists()).toBe(false)
        await waiting.trigger('click')
        await flushPromises()
        expect(router.currentRoute.value.path).toBe('/containers/alpha-2')
    })

    it("shows the summary in the read view's menu too", async () => {
        const {wrapper} = await globalMenu('session', dashboard => { dashboard.state.commandQuestions = [mergeQuestion] })
        expect(wrapper.get('.summary-row').text()).toContain('1 question waiting')
    })
})

describe("Quick settings", () => {
    it("offers the attributed container's server actions and runs their opaque id", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        seedContextMenus(dashboard)
        dashboard.state.actionsDisabled = false
        dashboard.state.menuSections = CONTEXT_MENU_SECTIONS
        dashboard.state.actionMenus = {box: [{id: 'opaque-stop', label: 'Stop', section: '', danger: true}]}
        const run = vi.spyOn(dashboard, 'runMenuItem').mockImplementation(() => {})
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
        if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
        await router.push('/')
        dashboard.state.sessionMenus = {box: sessionMenuItems('box', 'alpha', dashboard.state.actionMenus.box?.filter(item => item.label !== 'Repository' && item.label !== 'Global') ?? [], dashboard.state.globalActions)}
        const wrapper = mount(QuickSettings, {props: {context: 'session', container: 'box'}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await wrapper.get('[aria-label="Quick settings"]').trigger('click')
        await wrapper.findAll('button').find(button => button.text() === 'Stop')!.trigger('click')
        expect(run).toHaveBeenCalledWith('opaque-stop')
    })
    it("opens container view items instead of running them, and keeps a disabled one inert", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        seedContextMenus(dashboard)
        dashboard.state.actionsDisabled = false
        dashboard.state.menuSections = CONTEXT_MENU_SECTIONS
        dashboard.state.fileRoots = [{name: 'box', path: '/home/dev/box', state: 'Running'}]
        const items = (filesDisabled: boolean) => [
            {id: 'files', label: 'Files', section: '', danger: false, view: 'files' as const, ...(filesDisabled ? {disabled: true} : {})},
            {id: 'sessions', label: 'Sessions', section: '', danger: false, view: 'sessions' as const},
        ]
        dashboard.state.actionMenus = {box: items(true)}
        const run = vi.spyOn(dashboard, 'runMenuItem').mockImplementation(() => {})
        const stub = {template: '<div />'}
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: '/', component: stub},
            {path: '/containers/:name', name: 'container', component: stub},
            {path: '/containers/:name/files/:path(.*)*', name: 'container-files', component: stub},
        {path: '/repos/:prefix/sessions/:agent/:sessionId', name: 'session', component: stub},
        ]})
        if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
        await router.push('/')
        dashboard.state.sessionMenus = {box: sessionMenuItems('box', 'alpha', dashboard.state.actionMenus.box?.filter(item => item.label !== 'Repository' && item.label !== 'Global') ?? [], dashboard.state.globalActions)}
        const wrapper = mount(QuickSettings, {props: {context: 'session', container: 'box'}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        const open = async () => {
            await wrapper.get('[aria-label="Quick settings"]').trigger('click')
        }
        const button = (label: string) => wrapper.findAll('button').find(b => menuLabel(b.element) === label)!
        await open()
        expect(button('Files').attributes('aria-disabled')).toBe('true')
        dashboard.state.actionMenus = {box: items(false)}
        dashboard.state.sessionMenus = {box: sessionMenuItems('box', 'alpha', items(false))}
        await flushPromises()
        await button('Files').trigger('click')
        await flushPromises()
        expect(router.currentRoute.value.name).toBe('container-files')
        expect(router.currentRoute.value.params).toEqual({name: 'box', path: ['home', 'dev', 'box']})
        await open()
        await button('Sessions').trigger('click')
        await flushPromises()
        expect(router.currentRoute.value.name).toBe('container')
        expect(run).not.toHaveBeenCalled()
    })
    it("draws an icon on every global, container and fixed row, and none for an unknown key", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        seedContextMenus(dashboard)
        dashboard.state.actionsDisabled = false
        dashboard.state.menuSections = CONTEXT_MENU_SECTIONS
        dashboard.state.globalActions = [
            ...globalMenuItems(false),
            {id: 'stop-all', label: 'Stop all…', section: '', danger: true, icon: 'stop-all'},
            {id: 'odd', label: 'Odd', section: '', danger: false, icon: 'no-such-key'},
        ]
        dashboard.state.actionMenus = {box: [{id: 'opaque-restart', label: 'Restart', section: '', danger: false, icon: 'restart'}]}
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
        if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
        await router.push('/')
        dashboard.state.sessionMenus = {box: sessionMenuItems('box', 'alpha', dashboard.state.actionMenus.box?.filter(item => item.label !== 'Repository' && item.label !== 'Global') ?? [], dashboard.state.globalActions)}
        const wrapper = mount(QuickSettings, {props: {context: 'session', container: 'box'}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await wrapper.get('[aria-label="Quick settings"]').trigger('click')
        const button = (label: string) => wrapper.findAll('button').find(b => menuLabel(b.element) === label)!
        const icon = (label: string) => button(label).find('svg path').exists() ? button(label).get('svg path').attributes('d') : undefined
        expect(icon('Restart')).toBe(ICON_PATHS.restart)
        await button('Session').trigger('click')
        expect(icon('Jump to…')).toBe(ICON_PATHS.all)
        expect(icon('More sessions')).toBe(ICON_PATHS.chat)
        await wrapper.get('[data-action="back"]').trigger('click')
        await button('Global').trigger('click')
        expect(icon('Keyboard shortcuts')).toBe(ICON_PATHS.help)
        expect(icon('Settings')).toBe(ICON_PATHS.settings)
        expect(icon('Stop all…')).toBe(ICON_PATHS.stopped)
        expect(icon('Odd')).toBeUndefined()

    })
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

    it("keeps only daily actions in the session menu", async () => {
        const wrapper = await menu("session")
        expect(wrapper.find('[data-submenu="Global"]').exists()).toBe(true)
        await wrapper.get('[data-submenu="Global"]').trigger("click")
        expect(wrapper.text()).toContain("Keyboard shortcuts")
        expect(wrapper.text()).toContain("Settings")
        for (const label of ["Body:", "Code:", "Theme:", "Follow new messages", "Show thinking", "Agent context", "Log out"]) {
            expect(wrapper.text()).not.toContain(label)
        }
    })

    it.each([true, false])("keeps filters and removes device and parent rows with title bar %s", async (showTitleBar) => {
        settings.showTitleBar = showTitleBar
        const wrapper = await menu("containers")
        await wrapper.setProps({parent: {label: "work", to: "/"}, session: {agent: "codex", models: [], id: "123"}} as never)
        expect(wrapper.text()).not.toContain("Back to work")
        expect(wrapper.text()).not.toContain("Session")
        expect(wrapper.find('[aria-label="This device"]').exists()).toBe(false)
        await wrapper.get('[data-action="filter"]').trigger("click")
        await wrapper.get('[aria-label="Active"]').trigger("click")
        expect(settings.containerFilter).toBe("active")
        expect(wrapper.text()).toContain("Settings")
        expect(wrapper.text()).toContain("Keyboard shortcuts")
    })

    describe("Close session", () => {
        async function openSessionMenu(sessionId: string, actionsDisabled = false) {
            const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
            seedContextMenus(dashboard, {prefix: "repo", commands: !actionsDisabled})
            dashboard.state.actionsDisabled = actionsDisabled
            dashboard.state.view = {seq: 1, gathered_at: "", columns: [], repos: [{prefix: "repo", containers: [{name: "box", short_name: "box", state: "Running", phase: null, cells: ["box"], card: {git: {ahead: null, behind: null}, cpu: {percent: null, limit_cores: null, load_level: "ok"}, memory: {used_bytes: null, limit_bytes: null, load_level: "ok"}, sessions: [
                {agent: "claude", state: "idle", session_id: "one", latest_task: "First task", activity_age_seconds: 4},
            ]}} as never]}]}
            const stub = {template: "<div />"}
            const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", component: stub}, {path: "/repos/:prefix/sessions/:agent/:sessionId", name: "session", component: stub}]})
            if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
            await router.push(`/repos/repo/sessions/claude/${sessionId}`)
            const wrapper = mount(QuickSettings, {props: {context: "session", container: "box"}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
            mounted.push(wrapper)
            await wrapper.get('[aria-label="Quick settings"]').trigger("click")
            await wrapper.get('[data-submenu="Session"]').trigger("click")
            return {dashboard, wrapper}
        }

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

        it("shows a refusal and keeps the menu open", async () => {
            const {dashboard, wrapper} = await openSessionMenu("one")
            vi.spyOn(dashboard, "closeAgentSession").mockResolvedValue({reason: "Jailbee command is not allowed: agent close"})
            await wrapper.get('[data-action="close-session"]').trigger("click")
            await wrapper.get('[data-action="confirm-close-session"]').trigger("click")
            await flushPromises()
            expect(wrapper.get('[role="alert"]').text()).toContain("not allowed")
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
        const outbox = Array.from(document.querySelectorAll('button')).find(button => button.textContent?.trim() === 'Outbox')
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
        await wrapper.get('[data-submenu="Session"]').trigger("click")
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
        await wrapper.get('[data-submenu="Session"]').trigger('click')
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
        await wrapper.get('[data-submenu="Session"]').trigger("click")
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
        await wrapper.get('[data-submenu="Session"]').trigger('click')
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
        await wrapper.get('[data-submenu="Session"]').trigger('click')
        await wrapper.get('[data-action="jump"]').trigger("click")
        expect(wrapper.text()).toContain("Hello")
    })

    it("opens Jump to in place and returns focus to its row", async () => {
        const wrapper = await menu("session")
        await wrapper.get('[data-submenu="Session"]').trigger('click')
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
        await wrapper.get('[role="dialog"]').trigger("keydown", {key: "Escape"})
        await flushPromises()
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        expect(wrapper.find('[data-submenu="Session"]').exists()).toBe(true)
        expect(wrapper.text()).not.toContain("Latest answer")
    })

    it.each([true, false])("offers the shared jump to end action with title bar %s", async showTitleBar => {
        const wrapper = await menu("session")
        await wrapper.get('[data-submenu="Session"]').trigger("click")
        await wrapper.setProps({canJumpToEnd: true, followCount: 2})
        settings.showTitleBar = showTitleBar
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
            settings.showTitleBar = false
            const wrapper = await menu("session")
            await wrapper.get('[data-submenu="Session"]').trigger("click")
            await wrapper.setProps({canJumpToEnd: true})
            await flushPromises()
            expect((wrapper.findAll('button').find(button => menuLabel(button.element) === 'Jump to end')!.element as HTMLElement).hidden).toBe(true)
        } finally { geometry.mockRestore(); vi.unstubAllGlobals() }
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
            await wrapper.get('[data-submenu="Session"]').trigger('click')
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
            await wrapper.get('[data-submenu="Session"]').trigger("click")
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

    it('returns from an ancestor to its visible root page on e-ink', async () => {
        vi.stubGlobal('innerHeight', 180)
        const geometry = vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
            return {top: this.classList.contains('quick-panel') ? 50 : 0, height: 50} as DOMRect
        })
        try {
            settings.displayProfile = 'eink'
            const wrapper = await menu('session')
            const origin = wrapper.get('[data-submenu="Global"]').element as HTMLElement
            for (let count = 0; origin.hidden && count < 10; count++) {
                await wrapper.get('[role="dialog"]').trigger('keydown', {key: 'PageDown'})
            }
            expect(origin.hidden).toBe(false)
            await wrapper.get('[data-submenu="Global"]').trigger('click')
            await wrapper.get('[data-action="back"]').trigger('click')
            await flushPromises()
            const restored = wrapper.get('[data-submenu="Global"]').element as HTMLElement
            expect(restored.hidden).toBe(false)
            expect(document.activeElement).toBe(restored)
        } finally { geometry.mockRestore(); vi.unstubAllGlobals() }
    })

    it("does not restore trigger focus on navigation", async () => {
        const wrapper = await menu()
        const icon = wrapper.get('button[aria-label="Quick settings"]')
        await wrapper.get('.settings-action').trigger('click')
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
        await wrapper.get('.settings-action').trigger("click")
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

describe("Lock now (#206)", () => {
    const status = (state: LockStatus["state"]): LockStatus => ({state, idle_seconds: state === "none" ? null : 600, forced: false, device_name: "Tablet"})

    it.each(["containers", "session"] as const)("is hidden in the %s menu while the session has no lock", async context => {
        sessionLock.state.status = status("none")
        const {rows} = await globalMenu(context)
        expect(rows()).not.toContain('Lock now')
    })

    it("is hidden while the lock state is unknown or login is off", async () => {
        const {rows} = await globalMenu("containers")
        expect(rows()).not.toContain("Lock now")
        sessionLock.state.status = status("unlocked")
        sessionLock.state.available = false
        expect((await globalMenu("containers")).rows()).not.toContain("Lock now")
    })

    it("sits right before Keyboard shortcuts in the dashboard menu", async () => {
        sessionLock.state.status = status("unlocked")
        const {rows} = await globalMenu("containers")
        expect(rows().indexOf("Lock now")).toBe(rows().indexOf("Keyboard shortcuts") - 1)
    })

    it("sits right before Keyboard shortcuts in the read view, with the lock icon", async () => {
        sessionLock.state.status = status("unlocked")
        const {wrapper, rows, button} = await globalMenu("session")
        await wrapper.get('[data-submenu="Global"]').trigger("click")
        expect(rows().indexOf("Lock now")).toBe(rows().indexOf("Keyboard shortcuts") - 1)
        expect(button("Lock now").get("svg path").attributes("d")).toBe(ICON_PATHS.lock)
    })

    it.each(["containers", "session"] as const)("locks through the store and closes the menu in the %s menu", async context => {
        sessionLock.state.status = status("unlocked")
        const lockNow = vi.spyOn(sessionLock, "lockNow").mockResolvedValue(null)
        const {wrapper, button} = await globalMenu(context)
        if (context === "session") await wrapper.get('[data-submenu="Global"]').trigger("click")
        await button("Lock now").trigger("click")
        await flushPromises()
        expect(lockNow).toHaveBeenCalledTimes(1)
        expect(wrapper.find('[role="dialog"][aria-label="Quick settings"]').exists()).toBe(false)
    })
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
