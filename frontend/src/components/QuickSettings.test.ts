import {config} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {flushPromises, mount, type VueWrapper} from "@vue/test-utils"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory, createRouter} from "vue-router"
import {getAllByRole, getByRole, queryByRole} from "@testing-library/dom"
import userEvent from "@testing-library/user-event"
import {recordSession} from "../recentSessions"
import {reloadSettings, settings, startSettings} from "../settings"
import QuickSettings from "./QuickSettings.vue"
import ActionToasts from './ActionToasts.vue'
import {DASHBOARD, Dashboard} from "../dashboard"
import IconButton from "./ui/IconButton.vue"
import {ICON_PATHS} from './ui/material-symbols/paths'
import {CONTEXT_MENU_SECTIONS, globalMenuItems, menuLabel, seedContextMenus} from "../test-data/contextMenus"
import {sessionLock} from "../sessionLock"


async function openSessionActions(wrapper: VueWrapper<InstanceType<typeof QuickSettings>>) {
    await wrapper.vm.openContext('more-sessions')
    await flushPromises()
    const back = wrapper.find('[data-action="back"]')
    if (back.exists()) await back.trigger('click')
    else if (wrapper.find('[data-action="sessions"][aria-expanded="true"]').exists()) await wrapper.get('[role="dialog"]').trigger('keydown', {key: 'ArrowLeft'})
    await flushPromises()
}

const mounted: {unmount(): void}[] = []
beforeEach(() => { reloadSettings(); sessionLock.reset() })
afterEach(() => { for (const wrapper of mounted.splice(0)) wrapper.unmount(); sessionLock.reset(); localStorage.removeItem("jailbee.recentSessions"); vi.restoreAllMocks() })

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
})

it('reports an unavailable breadcrumb action through shared feedback', async () => {
    const {wrapper, dashboard, router} = await globalMenu('session', dashboard => {
        dashboard.state.ownSessionMenus.box = [{id: 'jump-denied', label: 'Jump to…', section: '', danger: false, context: 'session', view: 'jump', disabled: true, reason: 'Not permitted'}]
    })
    const toasts = mount(ActionToasts, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    mounted.push(toasts)
    await wrapper.vm.openContext('jump-denied')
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
    expect(wrapper.get('[aria-label="Notifications"]').text()).toContain('No notifications.')
    expect(wrapper.find('[aria-label="Quick actions"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Stop all')
})

it('provides a persistent Compact transcript toggle before Settings, only in the reader', async () => {
    const control = '[aria-label="Display shortcuts"] button[aria-label="Compact transcript"]'
    try {
        expect((await menu('container')).find(control).exists()).toBe(false)
        const reader = await menu('session')
        expect(reader.find(control).exists()).toBe(true)
        const compact = reader.get(control)
        const fallback = reader.get('.compact-fallback button')
        const densityPath = 'M120-80v-80h720v80H120Zm0-240v-80h720v80H120Zm0-240v-80h720v80H120Zm0-240v-80h720v80H120Z'
        expect(ICON_PATHS['density-small']).toBe(densityPath)
        expect(compact.get('svg path').attributes('d')).toBe(densityPath)
        expect(fallback.get('svg path').attributes('d')).toBe(densityPath)
        expect(compact.attributes('aria-pressed')).toBe('false')
        expect(compact.element.nextElementSibling?.getAttribute('aria-label')).toBe('Settings')
        await compact.trigger('click')
        expect(compact.attributes('aria-pressed')).toBe('true')
        expect(compact.attributes('data-variant')).toBe('tonal')
        reloadSettings()
        await flushPromises()
        expect(compact.attributes('aria-pressed')).toBe('true')
    } finally {
        localStorage.removeItem('jailbee.compactTranscript')
        reloadSettings()
    }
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

const runningEntry = {entry_id: 1, argv: ['destroy', 'feat-x'], target: 'feat-x', origin: 'Phone', state: 'running', finished: false}
const failedEntry = {entry_id: 2, argv: ['fork', 'review-2'], target: 'review-2', origin: 'Phone', state: 'failed', finished: true}
const doneEntry = {entry_id: 3, argv: ['git', 'pull', 'child-1'], target: 'child-1', origin: 'Phone', state: 'done', finished: true}
const mergeQuestion = {entry_id: 9, question_id: 1, can_answer: true, reason: null, show_now: false, prompt: {id: 1, kind: 'confirm' as const, question: 'Merge child-3?', options: [], context: {container: 'orchestrator'}}}
const box = {seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [{prefix: 'alpha', containers: [{name: 'box', short_name: 'box', state: 'Running', phase: null, cells: ['box']}]}]}
const quota = [{agent: 'claude', account: 'claude work', display_label: 'work', current: false, windows: [], error: null, updated_at: null, containers: []}]

describe("Settings and notifications menu", () => {
    it.each(['containers', 'container', 'session'] as const)('orders shortcuts, quota without a heading, then notifications, with no container card in %s', async context => {
        const {wrapper} = await globalMenu(context, dashboard => {
            dashboard.state.view = {...box, quota} as never
            dashboard.state.actionMenus.box = [{id: 'stop', label: 'Server stop', section: '', danger: true}]
        })
        const panel = wrapper.get('[role="dialog"]')
        const display = wrapper.get('[aria-label="Display shortcuts"]')
        const quotaGroup = wrapper.get('[aria-label="Quota"]')
        const notifications = wrapper.get('[aria-label="Notifications"]')
        const precedes = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
        expect(precedes(display.element, quotaGroup.element)).toBe(true)
        expect(precedes(quotaGroup.element, notifications.element)).toBe(true)
        expect(panel.findAll('[role="heading"]').map(heading => heading.text())).toEqual(['Notifications'])
        expect(wrapper.find('.compact-context').exists()).toBe(false)
        expect(wrapper.find('[aria-label="Actions for box"]').exists()).toBe(false)
        expect(wrapper.find('[aria-label="Quick actions"]').exists()).toBe(false)
        expect(!!queryByRole(panel.element as HTMLElement, 'button', {name: 'Session'})).toBe(context === 'session')
        for (const label of ['Server stop', 'Stop all', 'Recent sessions', 'Keyboard shortcuts', 'All notifications']) expect(panel.text()).not.toContain(label)
    })
    it('pins shortcuts, quota and the notifications heading: only the notification list is in the scrolling region', async () => {
        const {wrapper} = await globalMenu('containers', dashboard => {
            dashboard.state.view = {...box, quota} as never
            dashboard.state.actionEntries = [doneEntry, failedEntry]
        })
        const root = wrapper.get('.ui-submenu-root')
        const list = root.get('.notification-scroll')
        expect(list.findAll('.notification-row')).toHaveLength(2)
        for (const pinned of ['[aria-label="Display shortcuts"]', '[aria-label="Quota"]', '.notification-heading']) {
            expect(root.find(pinned).exists()).toBe(true)
            expect(list.find(pinned).exists()).toBe(false)
        }
    })
    it('navigates the quick controls and notifications in keyboard order', async () => {
        const {wrapper} = await globalMenu('containers', dashboard => { dashboard.state.actionEntries = [doneEntry] })
        const panel = wrapper.get('[role="dialog"]')
        await panel.trigger('keydown', {key: 'Home'})
        expect(document.activeElement).toBe(wrapper.get('button[aria-label^="Theme:"]').element)
        for (const label of ['Decrease scale', 'Increase scale', 'Settings', 'Dismiss all (1)', 'Dismiss git pull child-1']) {
            await panel.trigger('keydown', {key: 'ArrowDown'})
            expect(document.activeElement?.getAttribute('aria-label')).toContain(label)
        }
        await panel.trigger('keydown', {key: 'ArrowUp'})
        expect(document.activeElement?.getAttribute('aria-label')).toBe('Dismiss all (1)')
    })
    it('keeps Settings and notifications when commands are disabled', async () => {
        const {wrapper} = await globalMenu('containers', dashboard => { dashboard.state.actionsDisabled = true })
        expect(wrapper.find('button[title="Settings · F2"]').exists()).toBe(true)
        expect(wrapper.find('[aria-label="Notifications"]').exists()).toBe(true)
    })
})

describe("The menu is the notification list", () => {
    it('opens at its notifications from any entry point and reports itself as the open list', async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        seedContextMenus(dashboard)
        dashboard.state.actionsDisabled = false
        dashboard.state.actionEntries = [failedEntry]
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
        await router.push('/')
        const wrapper = mount(QuickSettings, {props: {context: 'containers'}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
        expect(dashboard.notificationListOpen).toBe(false)
        dashboard.openNotifications()
        await flushPromises()
        await flushPromises()
        expect(wrapper.get('[role="dialog"]').find('[aria-label="Notifications"]').exists()).toBe(true)
        expect(dashboard.notificationListOpen).toBe(true)
        // Focus lands in the notifications, not on the theme toggle.
        expect(document.activeElement?.closest('[data-notifications]')).not.toBeNull()
        // A command question's overlay report treats the menu at its notifications as the queue.
        expect(wrapper.get('[role="dialog"]').attributes('data-command-surface')).toBeDefined()
        await wrapper.get('[role="dialog"]').trigger('keydown', {key: 'Escape'})
        await flushPromises()
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
        expect(dashboard.notificationListOpen).toBe(false)
    })

    it('counts as the open list when opened from its trigger, and not in a session submenu', async () => {
        const {wrapper, dashboard} = await globalMenu('session')
        expect(dashboard.notificationListOpen).toBe(true)
        await openSessionActions(wrapper)
        expect(dashboard.notificationListOpen).toBe(false)
        expect(wrapper.find('[data-notifications]').exists()).toBe(false)
    })

    it('closes when a question, log or page takes over', async () => {
        const {wrapper, dashboard} = await globalMenu('containers')
        dashboard.state.notificationMenuOpen = false
        await flushPromises()
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    })
})

describe("Notification state on the menu button", () => {
    const trigger = (wrapper: VueWrapper) => wrapper.get('button.quick-trigger')

    it("is quiet with no actions or questions", async () => {
        const {wrapper} = await globalMenu('containers')
        expect(trigger(wrapper).attributes('aria-label')).toBe('Quick settings')
        expect(trigger(wrapper).find('.menu-button-dot').exists()).toBe(false)
        expect(trigger(wrapper).find('.menu-button-ring').exists()).toBe(false)
        expect(wrapper.find('.notification-row').exists()).toBe(false)
    })

    it.each([
        ['attention', [], [mergeQuestion], 'Quick settings, 1 question waiting'],
        ['failed', [doneEntry, failedEntry], [mergeQuestion], 'Quick settings, 1 failed, 1 finished, 1 question waiting'],
    ] as const)("shows a %s dot named in the trigger label", async (severity, entries, questions, label) => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        seedContextMenus(dashboard)
        dashboard.state.actionsDisabled = false
        dashboard.state.actionEntries = [...entries]
        dashboard.state.commandQuestions = [...questions]
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
        await router.push('/')
        // Closed: the open menu would mark what it shows as seen.
        const wrapper = mount(QuickSettings, {props: {context: 'containers'}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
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
        await wrapper.get('button.disclosure').trigger('click')
        expect(wrapper.get('[aria-label="Archive"]').text()).toContain('Merge child-3?')
    })

    it('lists every row, running jobs among them, and spins only while running work is listed', async () => {
        const {wrapper, dashboard} = await globalMenu('containers', dashboard => {
            dashboard.state.commandQuestions = Array.from({length: 7}, (_, i) => ({...mergeQuestion, entry_id: 20 + i}))
            dashboard.state.actionEntries = [runningEntry, failedEntry]
            dashboard.state.view = {seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [{prefix: 'repo', containers: [{name: 'box', short_name: 'box', state: 'Running', phase: null, cells: ['box'], job: {label: 'autostart:setup', failed: false}}]}]} as never
        })
        expect(wrapper.findAll('.notification-row .list-row-title').map(row => row.text())).toEqual([
            ...Array(7).fill('Merge child-3?'), 'fork review-2', 'destroy feat-x', 'box',
        ])
        expect(trigger(wrapper).find('.menu-button-ring').exists()).toBe(true)
        dashboard.state.actionEntries = [failedEntry]
        dashboard.state.view!.repos[0]!.containers[0]!.job = null
        await flushPromises()
        expect(trigger(wrapper).find('.menu-button-ring').exists()).toBe(false)
    })

    it("spins the ring while an action runs and follows the state live", async () => {
        const {wrapper, dashboard} = await globalMenu('containers', dashboard => { dashboard.state.actionEntries = [runningEntry] })
        expect(trigger(wrapper).find('.menu-button-ring').exists()).toBe(true)
        expect(trigger(wrapper).find('.menu-button-dot').exists()).toBe(false)
        expect(trigger(wrapper).attributes('aria-label')).toBe('Quick settings, 1 running')
        dashboard.state.actionEntries = [{...runningEntry, state: 'failed', finished: true}]
        await flushPromises()
        expect(trigger(wrapper).find('.menu-button-ring').exists()).toBe(false)
    })

    it("hides the state while commands are disabled", async () => {
        const {wrapper} = await globalMenu('containers', dashboard => {
            dashboard.state.actionsDisabled = true
            dashboard.state.actionEntries = [runningEntry, failedEntry]
        })
        expect(trigger(wrapper).find('.menu-button-ring').exists()).toBe(false)
        expect(trigger(wrapper).find('.menu-button-dot').exists()).toBe(false)
        expect(wrapper.find('.notification-row').exists()).toBe(false)
    })

    it("opens a waiting session directly even when commands are disabled", async () => {
        const {wrapper, dashboard, router} = await globalMenu('session', dashboard => {
            dashboard.state.actionsDisabled = true
            dashboard.state.notifications = [{key: 'wait', type: 'waiting', container: 'box', session: 's1', title: 'box: session s1 is waiting', body: null,
                created_at: '2026-11-28T12:00:00Z', resolved: false, prefix: 'alpha', repo_root: null, agent: 'claude', source: null}]
        })
        const row = wrapper.get('.notification-row')
        expect(row.text()).toContain('box: session s1 is waiting')
        await row.get('button.list-row-link').trigger('click')
        await flushPromises()
        expect(dashboard.state.notificationMenuOpen).toBe(false)
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
        expect(router.currentRoute.value.name).toBe('session')
        expect(router.currentRoute.value.params).toEqual({prefix: 'alpha', agent: 'claude', sessionId: 's1'})
    })

    it("quiets the dot for rows seen in the menu, but never for a waiting question", async () => {
        const {wrapper, dashboard} = await globalMenu('containers', dashboard => {
            dashboard.state.actionEntries = [failedEntry, doneEntry]
            dashboard.state.commandQuestions = [mergeQuestion]
        })
        expect(trigger(wrapper).find('.menu-button-dot').attributes('data-severity')).toBe('attention')
        dashboard.state.commandQuestions = []
        await flushPromises()
        expect(trigger(wrapper).find('.menu-button-dot').exists()).toBe(false)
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
            dashboard.state.connected = true
            seedContextMenus(dashboard, {prefix: "repo", commands: !actionsDisabled})
            dashboard.state.actionsDisabled = actionsDisabled
            dashboard.state.view = {seq: 1, gathered_at: "", stale: false, stale_reason: null, columns: [], repos: [{prefix: "repo", containers: [{name: "box", short_name: "box", state: "Running", phase: null, cells: ["box"], card: {git: {ahead: null, behind: null}, cpu: {percent: null, limit_cores: null, load_level: "ok"}, memory: {used_bytes: null, limit_bytes: null, load_level: "ok"}, sessions: [
                {agent: "claude", state, session_id: "one", title: "First task", activity_age_seconds: 4},
            ]}} as never]}]}
            const stub = {template: "<div />"}
            const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", component: stub}, {path: "/repos/:prefix/sessions/:agent/:sessionId", name: "session", component: stub}]})
            if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
            await router.push(`/repos/repo/sessions/claude/${sessionId}`)
            const wrapper = mount(QuickSettings, {props: {context: "session", container: "box"}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
            mounted.push(wrapper)
            await wrapper.get('[aria-label="Quick settings"]').trigger("click")
            await openSessionActions(wrapper)
            return {dashboard, wrapper}
        }

        it("renders the session-only actions in server order without restoring the three-dot tree", async () => {
            const {dashboard, wrapper} = await openSessionMenu("one")
            const labels = () => wrapper.findAll('button.menu-row').map(button => menuLabel(button.element))
            expect(labels().slice(0, 5)).toEqual(['Restart session', 'Close session…', 'Jump to…', 'Jump to end', 'Recent sessions'])
            const actions = dashboard.state.ownSessionMenus.box!
            dashboard.state.ownSessionMenus.box = [actions[4]!, ...actions.slice(0, 4)]
            await flushPromises()
            expect(labels().slice(0, 5)).toEqual(['Recent sessions', 'Restart session', 'Close session…', 'Jump to…', 'Jump to end'])
            await wrapper.get('button.quick-trigger').trigger('click')
            await wrapper.get('button.quick-trigger').trigger('click')
            expect(wrapper.find('[data-action="close-session"]').exists()).toBe(false)
            expect(wrapper.find('[data-notifications]').exists()).toBe(true)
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

        it("closes the confirmation with the reason while the state is not current", async () => {
            const {dashboard, wrapper} = await openSessionMenu("one")
            await wrapper.get('[data-action="close-session"]').trigger("click")
            const confirm = wrapper.get<HTMLButtonElement>('[data-action="confirm-close-session"]')
            expect([confirm.element.disabled, confirm.element.title]).toEqual([false, ""])
            dashboard.state.connected = false
            await flushPromises()
            expect([confirm.element.disabled, confirm.element.title]).toEqual([true, "Unavailable: not connected to the server"])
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

    it("lists every other live session once, ordered by last open then activity", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        seedContextMenus(dashboard, {prefix: 'repo'})
        const session = (session_id: string | null, title: string, state: string, activity_age_seconds: number) =>
            ({agent: 'claude', state, session_id, title, activity_age_seconds})
        dashboard.state.view = {seq: 1, gathered_at: '', stale: false, stale_reason: null, columns: [], repos: [{prefix: 'repo', containers: [
            {name: 'box', short_name: 'box', card: {sessions: [
                session('current', 'Current task', 'waiting', 2),
                session('old', 'Older activity', 'idle', 50),
                session('first-opened', 'Opened earlier', 'busy', 20),
                session(null, 'No transcript', 'waiting', 0),
            ]}},
            {name: 'repo-child', short_name: 'child', card: {sessions: [
                session('fast', 'Latest activity', 'busy', 1),
                session('last-opened', 'Opened latest', 'waiting', 100),
            ]}},
        ]}]} as never
        const stub = {template: '<div />'}
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: '/:prefix/:agent/:sessionId', name: 'session', component: stub},
            {path: '/containers/:name', name: 'container', component: stub},
        ]})
        await router.push('/repo/claude/current')
        for (const id of ['first-opened', 'last-opened', 'current']) recordSession({prefix: 'repo', agent: 'claude', id})
        const wrapper = mount(QuickSettings, {props: {context: 'session', container: 'box'}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        const user = userEvent.setup()
        await user.click(getByRole(wrapper.element, 'button', {name: 'Quick settings'}))
        const dialog = getByRole(wrapper.element, 'dialog', {name: 'Quick settings'})
        await user.click(getByRole(dialog, 'button', {name: 'Session'}))
        expect(dialog.textContent).not.toContain('Opened latest')
        const recent = getByRole(dialog, 'button', {name: 'Recent sessions'})
        recent.focus()
        await user.keyboard('{ArrowRight}')
        const back = getByRole(dialog, 'button', {name: 'Back'})
        const rows = getAllByRole(dialog, 'button').filter(row => row !== back)
        expect(rows).toEqual([
            getByRole(dialog, 'button', {name: /Opened latest.*child/}),
            getByRole(dialog, 'button', {name: /Opened earlier.*box/}),
            getByRole(dialog, 'button', {name: /Latest activity.*child/}),
            getByRole(dialog, 'button', {name: /Older activity.*box/}),
        ])
        expect(rows.map(row => getByRole(row, 'img').getAttribute('aria-label'))).toEqual(['waiting for you', 'working', 'working', 'idle'])
        expect(queryByRole(dialog, 'heading', {name: /waiting|working|idle/i})).toBeNull()
        expect(document.activeElement).toBe(rows[0])
        await user.keyboard('{ArrowDown}')
        expect(document.activeElement).toBe(rows[1])
        await user.keyboard('{ArrowLeft}')
        expect(document.activeElement).toBe(getByRole(dialog, 'button', {name: 'Recent sessions'}))
        await user.keyboard('{Escape}')
        expect(document.activeElement).toBe(getByRole(dialog, 'button', {name: 'Session'}))
    })

    it("navigates from Recent sessions and follows live membership", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        seedContextMenus(dashboard)
        const view = (sessions: object[]) => ({seq: 1, gathered_at: "", stale: false, stale_reason: null, columns: [], repos: [{prefix: "repo", containers: [{name: "box", short_name: "box", state: "Running", phase: null, cells: ["box"], card: {git: {ahead: null, behind: null}, cpu: {percent: null, limit_cores: null, load_level: "ok"}, memory: {used_bytes: null, limit_bytes: null, load_level: "ok"}, sessions}} as never]}]})
        dashboard.state.view = view([{agent: "claude", state: "waiting", session_id: "two", title: "Needs answer", activity_age_seconds: 2}])
        const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", component: {template: "<div />"}}, {path: "/:prefix/:agent/:sessionId", name: "session", component: {template: "<div />"}}]})
        if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
        await router.push("/")
        const wrapper = mount(QuickSettings, {props: {context: "session", container: "box"}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        await openSessionActions(wrapper)
        await wrapper.get('[data-action="sessions"]').trigger("click")
        const row = () => wrapper.findAll("button").find(button => button.text().includes("Needs answer"))
        expect(row()).toBeDefined()
        dashboard.state.view = view([])
        await flushPromises()
        expect(row()).toBeUndefined()
        dashboard.state.view = view([{agent: "claude", state: "waiting", session_id: "two", title: "Needs answer", activity_age_seconds: 2}])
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
        const snapshot = () => ({seq: 1, gathered_at: "", stale: false, stale_reason: null, columns: [], repos: [{prefix: "repo", containers: [{name: "box", short_name: "box", state: "Running", phase: null, cells: ["box"], card: {git: {ahead: null, behind: null}, cpu: {percent: null, limit_cores: null, load_level: "ok"}, memory: {used_bytes: null, limit_bytes: null, load_level: "ok"}, sessions: [{agent: "claude", state: "idle", session_id: "one", title: "Task", activity_age_seconds: 4}]}} as never]}]})
        dashboard.state.view = snapshot()
        const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", component: {template: "<div />"}}, {path: "/:prefix/:agent/:sessionId", name: "session", component: {template: "<div />"}}]})
        if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
        await router.push("/")
        const wrapper = mount(QuickSettings, {props: {context: "session", container: "box"}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        await openSessionActions(wrapper)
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
        await openSessionActions(wrapper)
        await wrapper.get('[data-action="jump"]').trigger("click")
        expect(wrapper.text()).toContain("Hello")
    })

    it('opens Jump to alongside the session actions on desktop', async () => {
        vi.stubGlobal('matchMedia', (media: string) => ({media, matches: media.includes('pointer: fine') && media.includes('min-width'), addEventListener() {}, removeEventListener() {}}))
        try {
            const wrapper = await menu('session')
            await openSessionActions(wrapper)
            const jump = wrapper.get('[data-action="jump"]')
            await jump.trigger('click')
            const dialog = wrapper.get<HTMLElement>('[role="dialog"]')
            const flyout = getByRole(dialog.element, 'group', {name: 'Jump to'})
            expect(getByRole(dialog.element, 'button', {name: 'Recent sessions'})).toBeTruthy()
            expect(document.activeElement).toBe(getByRole(flyout, 'button', {name: 'Start'}))
            await wrapper.get('[data-action="jump"]').trigger('keydown', {key: 'Escape'})
            expect(flyout.isConnected).toBe(false)
            expect(document.activeElement).toBe(jump.element)
        } finally { vi.unstubAllGlobals() }
    })

    it("opens Jump to in place and returns focus to its row", async () => {
        const wrapper = await menu("session")
        await openSessionActions(wrapper)
        const jump = wrapper.get('[data-action="jump"]')
        await jump.trigger("click")
        expect(wrapper.text()).toContain("Latest answer")
        expect(wrapper.text()).not.toContain("Keyboard shortcuts")
        await wrapper.get('[role="dialog"]').trigger("keydown", {key: "Escape"})
        await flushPromises()
        expect(wrapper.text()).toContain("Recent sessions")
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
        await openSessionActions(wrapper)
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
            await openSessionActions(wrapper)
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
            await openSessionActions(wrapper)
            const actions = dashboard.state.ownSessionMenus.box!
            dashboard.state.ownSessionMenus.box = [actions[4]!, ...actions.slice(0, 4)]
            await flushPromises()
            const more = wrapper.get('[data-action="sessions"]').element as HTMLElement
            const jump = wrapper.get('[data-action="jump"]').element as HTMLElement
            const dialog = wrapper.get('[role="dialog"]')
            for (let i = 0; i < actions.length; i++) await dialog.trigger('keydown', {key: 'PageUp'})
            expect(more.hidden).toBe(false)
            expect(jump.hidden).toBe(true)
        } finally { vi.unstubAllGlobals() }
    })

    it("repaginates live session changes in Recent sessions on e-ink", async () => {
        vi.stubGlobal("innerHeight", 180)
        const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
            return {top: this.classList.contains("quick-panel") ? 50 : 0, height: 50} as DOMRect
        })
        try {
            settings.displayProfile = "eink"
            const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
            seedContextMenus(dashboard)
            const sessions = [{agent: "claude", state: "idle", session_id: "one", title: "First", activity_age_seconds: 4}]
            dashboard.state.view = {seq: 1, gathered_at: "", stale: false, stale_reason: null, columns: [], repos: [{prefix: "repo", containers: [{name: "box", short_name: "box", state: "Running", phase: null, cells: ["box"], card: {git: {ahead: null, behind: null}, cpu: {percent: null, limit_cores: null, load_level: "ok"}, memory: {used_bytes: null, limit_bytes: null, load_level: "ok"}, sessions}} as never]}]}
            const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", component: {template: "<div />"}}, {path: "/:prefix/:agent/:sessionId", name: "session", component: {template: "<div />"}}]})
            if (!router.hasRoute("container")) router.addRoute({path: "/containers/:name", name: "container", component: {template: "<div />"}})
            await router.push("/")
            const wrapper = mount(QuickSettings, {props: {context: "session", container: "box"}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
            mounted.push(wrapper)
            await wrapper.get('[aria-label="Quick settings"]').trigger("click")
            await openSessionActions(wrapper)
            await wrapper.get('[data-action="sessions"]').trigger("click")
            dashboard.state.view.repos[0]!.containers[0]!.card!.sessions!.push({agent: "claude", state: "waiting", session_id: "two", title: "Second", activity_age_seconds: 5} as never)
            await flushPromises()
            const dialog = getByRole(wrapper.element, 'dialog', {name: 'Quick settings'})
            const user = userEvent.setup()
            expect(queryByRole(dialog, 'button', {name: /Second/})).toBeNull()
            await user.click(getByRole(dialog, 'button', {name: 'Next settings page'}))
            const back = getByRole(dialog, 'button', {name: 'Back'})
            expect(getByRole(dialog, 'button', {name: /Second/})).toBeTruthy()
            await user.click(back)
            expect(queryByRole(dialog, 'button', {name: /Second/})).toBeNull()
            expect(document.activeElement).toBe(getByRole(dialog, 'button', {name: 'Recent sessions'}))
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
            await openSessionActions(wrapper)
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

it.each(["1", "2", "3", "4"])("does not open a breadcrumb for %s in quick settings", async digit => {
    const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", component: {template: "<div />"}}]})
    await router.push("/")
    const openBreadcrumb = vi.fn(() => true)
    const wrapper = mount(QuickSettings, {attachTo: document.body, global: {plugins: [router], provide: {"open-breadcrumb": openBreadcrumb}}})
    mounted.push(wrapper)
    await wrapper.get('button[aria-label="Quick settings"]').trigger("click")
    await flushPromises()
    wrapper.get('[role="dialog"]').element.dispatchEvent(new KeyboardEvent("keydown", {key: digit, bubbles: true}))
    await flushPromises()
    expect(openBreadcrumb).not.toHaveBeenCalled()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
})
