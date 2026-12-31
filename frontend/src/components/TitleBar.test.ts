import {seedContextMenus} from "../test-data/contextMenus"
import {nextTick, reactive} from "vue"
import {config} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {flushPromises, mount} from "@vue/test-utils"
import {afterEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory, createRouter} from "vue-router"
import TitleBar from "./TitleBar.vue"
import {ICON_PATHS} from "./ui/material-symbols/paths"
import {DASHBOARD, Dashboard} from "../dashboard"
import samples from "../test-data/protocol-samples.json"
import type {FrontPageView, HostStatus} from "../protocol"
import {reloadSettings, settings, updateSettings} from "../settings"
import {getByRole} from "@testing-library/dom"
import userEvent from "@testing-library/user-event"

config.global.stubs.BreadcrumbPopup = false
const mounted: {unmount(): void}[] = []
afterEach(() => {
    for (const wrapper of mounted.splice(0)) wrapper.unmount()
    localStorage.removeItem('jailbee.sessionContainerCard')
    reloadSettings()
})

async function titleBar() {
    const router = createRouter({history: createMemoryHistory(), routes: [
        {path: "/", component: {template: "<div />"}},
        {path: "/repo", component: {template: "<div />"}},
        {path: "/parent", component: {template: "<div />"}},
    ]})
    await router.push("/")
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    seedContextMenus(dashboard)
    const wrapper = mount(TitleBar, {props: {
        title: "Subagent",
        crumbs: [{label: "JailBee", to: "/"}, {label: "Repository", to: "/repo"}, {label: "Parent session", to: "/parent"}],
    }, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    return {wrapper, router}
}

it('shows the title bar despite a legacy hidden preference', async () => {
    localStorage.setItem('jailbee.showTitleBar', '0')
    reloadSettings()
    const {wrapper} = await titleBar()
    expect(wrapper.find('header.title-bar').exists()).toBe(true)
    expect(wrapper.find('nav[aria-label="Breadcrumb"]').exists()).toBe(true)
    localStorage.removeItem('jailbee.showTitleBar')
    reloadSettings()
})

describe("TitleBar host row", () => {
    const host = samples.front_pages.host_bar.host as HostStatus
    const provide = (value: HostStatus | null) => ({[DASHBOARD as symbol]: {state: {view: {host: value}}} as unknown as Dashboard})
    it("renders the shared host status inside the header, below the breadcrumbs", () => {
        reloadSettings()
        const wrapper = mount(TitleBar, {props: {title: "Settings"}, global: {stubs: {QuickSettings: true, RouterLink: true, BreadcrumbPopup: true}, provide: provide(host)}})
        mounted.push(wrapper)
        expect(wrapper.get("header.title-bar .host-bar").findAll(".host-segment")).toHaveLength(5)
    })
    it("renders no host bar before the host status is known", () => {
        reloadSettings()
        const wrapper = mount(TitleBar, {props: {title: "Settings"}, global: {stubs: {QuickSettings: true, RouterLink: true, BreadcrumbPopup: true}, provide: provide(null)}})
        mounted.push(wrapper)
        expect(wrapper.find(".host-bar").exists()).toBe(false)
        expect(wrapper.find("header.title-bar").exists()).toBe(true)
    })
})

describe("TitleBar host row height", () => {
    const host = samples.front_pages.host_bar.host as HostStatus
    it("collapses the host row's height token while there is no host data and restores it with data", async () => {
        reloadSettings()
        const view = reactive({host: null as HostStatus | null})
        const wrapper = mount(TitleBar, {props: {title: "Settings"}, global: {stubs: {QuickSettings: true, RouterLink: true, BreadcrumbPopup: true}, provide: {[DASHBOARD as symbol]: {state: {view}} as unknown as Dashboard}}})
        mounted.push(wrapper)
        expect(document.documentElement.hasAttribute("data-no-host")).toBe(true)
        view.host = host
        await nextTick()
        expect(document.documentElement.hasAttribute("data-no-host")).toBe(false)
        wrapper.unmount()
        mounted.pop()
    })
})

it('publishes the tab labels only when the visible label changes', async () => {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
    await router.push('/')
    const publish = vi.fn()
    const wrapper = mount(TitleBar, {props: {title: 'Reader', crumbs: [
        {label: 'work-one', to: {name: 'container', params: {name: 'work-one'}}},
    ]}, global: {plugins: [router], stubs: {QuickSettings: true, RouterLink: true}, provide: {[DASHBOARD]: dashboard, 'view-title': publish}}})
    mounted.push(wrapper)
    dashboard.state.view = structuredClone(samples.front_pages.agent_sessions) as FrontPageView
    await nextTick()
    expect(publish.mock.lastCall?.[1]).toEqual(['Reader', 'one'])
    publish.mockClear()
    dashboard.state.view = structuredClone(samples.front_pages.agent_sessions) as FrontPageView
    await nextTick()
    expect(publish).not.toHaveBeenCalled()
    await wrapper.setProps({title: 'Renamed'})
    expect(publish.mock.lastCall?.[1]).toEqual(['Renamed', 'one'])
})

it("reserves container actions while loading and opens the resolved container menu", async () => {
    const view = structuredClone(samples.front_pages.agent_sessions) as FrontPageView
    const router = createRouter({history: createMemoryHistory(), routes: [
        {path: '/containers/:name', name: 'container', component: {template: '<div />'}},
    ]})
    await router.push('/containers/work-one')
    updateSettings({sessionContainerCard: false})
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    dashboard.state.view = view
    seedContextMenus(dashboard, {prefix: 'work', names: ['work-one']})
    const wrapper = mount(TitleBar, {attachTo: document.body, props: {title: 'Reader', context: 'session', container: null}, global: {plugins: [router], stubs: {QuickSettings: true}, provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    expect((getByRole(wrapper.element, 'button', {name: 'Container actions'}) as HTMLButtonElement).disabled).toBe(true)
    await wrapper.setProps({container: 'work-one'})
    dashboard.state.pendingActions.push({requestId: 'start-1', target: 'work-one', label: 'Starting container'})
    await nextTick()
    const trigger = getByRole(wrapper.element, 'button', {name: /Container actions for /})
    expect(trigger.querySelector('.spinner')).toBeNull()
    await userEvent.setup().click(trigger)
    expect(getByRole(document.body, 'menu').querySelector('[data-container="work-one"]')).not.toBeNull()
    // A lost connection closes the runs in the menu, not the menu.
    dashboard.state.connected = false
    await nextTick()
    expect(trigger.isConnected).toBe(true)
    expect((trigger as HTMLButtonElement).disabled).toBe(false)
    await wrapper.setProps({context: null, container: null})
    expect(wrapper.find('[aria-label="Container actions"]').exists()).toBe(false)
})

describe("TitleBar breadcrumbs", () => {
    it('shows level icons even when breadcrumb menus lack snapshot data', async () => {
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: '/repos/:prefix', name: 'repo', component: {template: '<div />'}},
            {path: '/containers/:name', name: 'container', component: {template: '<div />'}},
            {path: '/sessions/:sessionId', name: 'session', component: {template: '<div />'}},
        ]})
        await router.push('/sessions/current')
        const wrapper = mount(TitleBar, {props: {title: 'Current', context: 'session', crumbs: [
            {label: 'work', to: {name: 'repo', params: {prefix: 'work'}}},
            {label: 'main', to: {name: 'container', params: {name: 'work-main'}}},
        ]}, global: {plugins: [router], stubs: {QuickSettings: true}}})
        mounted.push(wrapper)
        for (const [name, icon] of [['work', 'folder'], ['main', 'deployed-code']] as const) {
            expect(getByRole(wrapper.element, 'link', {name}).querySelector('svg[aria-hidden="true"] path')?.getAttribute('d')).toBe(ICON_PATHS[icon])
        }
        expect(getByRole(wrapper.element, 'heading', {name: 'Current'}).querySelector('svg[aria-hidden="true"] path')?.getAttribute('d')).toBe(ICON_PATHS.chat)
    })
    it('does not open breadcrumb popups from Quick settings with number keys', async () => {
        reloadSettings()
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', name: 'front', component: {template: '<div />'}}]})
        await router.push('/')
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const wrapper = mount(TitleBar, {attachTo: document.body, props: {title: 'JailBee'}, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        const user = userEvent.setup()
        await user.click(getByRole(wrapper.element, 'button', {name: 'Quick settings'}))
        const menu = getByRole(document.body, 'dialog', {name: 'Quick settings'})
        for (const key of ['4', '1']) {
            const event = new KeyboardEvent('keydown', {key, bubbles: true, cancelable: true})
            menu.dispatchEvent(event)
            await flushPromises()
            expect(event.defaultPrevented).toBe(false)
            expect(getByRole(document.body, 'dialog', {name: 'Quick settings'})).toBe(menu)
        }
        expect(document.querySelector('[role="dialog"][aria-label="JailBee"]')).toBeNull()
    })
    it('uses the server activity order for the logo on the front page', async () => {
        const view = structuredClone(samples.front_pages.agent_sessions) as FrontPageView
        view.repos.push({prefix: 'recent', containers: []})
        view.repository_activity_order = ['recent', 'work']
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: '/', name: 'front', component: {template: '<div />'}},
            {path: '/repos/:prefix', name: 'repo', component: {template: '<div />'}},
        ]})
        await router.push('/')
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = view
        const wrapper = mount(TitleBar, {attachTo: document.body, props: {title: 'JailBee'}, global: {plugins: [router], stubs: {QuickSettings: true}, provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await userEvent.setup().click(getByRole(wrapper.element, 'button', {name: 'JailBee'}))
        const logoDialog = getByRole(document.body, 'dialog', {name: 'JailBee'})
        expect(Array.from(logoDialog.querySelectorAll('button[data-submenu]')).map(button => button.textContent?.trim())).toEqual(['recent', 'work'])
    })
    it('lists the logo repositories by the Menu order setting, and every one without an order list', async () => {
        const view = structuredClone(samples.front_pages.agent_sessions) as FrontPageView
        view.repos.push({prefix: 'busy', containers: []}, {prefix: 'used', containers: []})
        view.repository_activity_order = []
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', name: 'front', component: {template: '<div />'}}]})
        await router.push('/')
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = view
        const wrapper = mount(TitleBar, {attachTo: document.body, props: {title: 'JailBee'}, global: {plugins: [router], stubs: {QuickSettings: true}, provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await userEvent.setup().click(getByRole(wrapper.element, 'button', {name: 'JailBee'}))
        const listed = () => Array.from(getByRole(document.body, 'dialog', {name: 'JailBee'}).querySelectorAll('button[data-submenu]')).map(button => button.textContent?.trim())
        try {
            expect(listed()).toEqual(['busy', 'used', 'work'])
            dashboard.state.view = {...view, repository_activity_order: ['busy', 'work', 'used'], recent_repositories: ['used']}
            await flushPromises()
            expect(listed()).toEqual(['used', 'busy', 'work'])
            updateSettings({menuOrder: 'activity'})
            await flushPromises()
            expect(listed()).toEqual(['busy', 'work', 'used'])
            updateSettings({menuOrder: 'name'})
            await flushPromises()
            expect(listed()).toEqual(['busy', 'used', 'work'])
        } finally {
            updateSettings({menuOrder: 'recent'})
        }
    })
    it.each([
        ['/repos/work', {}, ['work', null]],
        ['/containers/work-main', {context: 'container', container: 'work-main'}, ['work', 'work-main']],
        ['/repos/work/sessions/claude/s-1', {context: 'session', container: 'work-main'}, ['work', 'work-main']],
    ] as const)('reports opening %s as a visit', async (path, props, visit) => {
        const view = structuredClone(samples.front_pages.agent_sessions) as FrontPageView
        view.repos[0]!.containers[0]!.name = 'work-main'
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: '/repos/:prefix', name: 'repo', component: {template: '<div />'}},
            {path: '/containers/:name', name: 'container', component: {template: '<div />'}},
            {path: '/repos/:prefix/sessions/:agent/:sessionId', name: 'session', component: {template: '<div />'}},
        ]})
        await router.push(path)
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = view
        const visits = vi.spyOn(dashboard, 'visit')
        mounted.push(mount(TitleBar, {props: {title: 'Here', ...props}, global: {plugins: [router], stubs: {QuickSettings: true}, provide: {[DASHBOARD]: dashboard}}}))
        await flushPromises()
        expect(visits.mock.calls).toEqual([visit])
    })
    it('leaves repositories out of the logo off the front page and hides live-only actions for a closed current session', async () => {
        const view = structuredClone(samples.front_pages.agent_sessions) as FrontPageView
        view.repos.push({prefix: 'recent', containers: []})
        view.repository_activity_order = ['recent', 'work']
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: '/', name: 'front', component: {template: '<div />'}},
            {path: '/repos/:prefix/sessions/:agent/:sessionId', name: 'session', component: {template: '<div />'}},
            {path: '/repos/:prefix', name: 'repo', component: {template: '<div />'}},
        ]})
        await router.push('/repos/work/sessions/claude/closed')
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = view
        dashboard.state.ownSessionMenus['work-one'] = [
            {id: 'more', label: 'Recent sessions', view: 'more-sessions', section: '', danger: false},
            {id: 'close', label: 'Close session', view: 'close-session', section: '', danger: false},
        ]
        const wrapper = mount(TitleBar, {attachTo: document.body, props: {title: 'Closed task', context: 'session', container: 'work-one', session: {agent: 'claude', id: 'closed', models: []}}, global: {plugins: [router], stubs: {QuickSettings: true}, provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        const user = userEvent.setup()
        await user.click(getByRole(wrapper.element, 'button', {name: 'JailBee'}))
        const logoDialog = getByRole(document.body, 'dialog')
        expect(getByRole(logoDialog, 'link', {name: 'Dashboard'})).toBeTruthy()
        expect(logoDialog.querySelectorAll('button[data-submenu]')).toHaveLength(0)
        expect(logoDialog.textContent).not.toContain('Repositories')
        await user.keyboard('{Escape}')
        await user.click(getByRole(wrapper.element, 'button', {name: 'Closed task'}))
        const dialog = getByRole(document.body, 'dialog', {name: 'Closed task'})
        // The row carries its placeholder pill's name: the session has no live state.
        expect(getByRole(dialog, 'link', {name: /^Closed task\s*No status$/}).getAttribute('aria-current')).toBe('true')
        expect(getByRole(dialog, 'button', {name: 'Recent sessions'})).toBeTruthy()
        expect(dialog.textContent).not.toContain('Close session')
    })
    it('closes the live session from the breadcrumb using the pushed own-session list', async () => {
        reloadSettings()
        const view = structuredClone(samples.front_pages.agent_sessions) as FrontPageView
        view.repos[0]!.containers[0]!.card!.sessions[0]!.session_id = 'live'
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: '/repos/:prefix/sessions/:agent/:sessionId', name: 'session', component: {template: '<div />'}},
            {path: '/containers/:name', name: 'container', component: {template: '<div />'}},
        ]})
        await router.push('/repos/work/sessions/claude/live')
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.connected = true
        dashboard.state.view = view
        // The pushed session list is sufficient even without the old three-dot tree.
        dashboard.state.ownSessionMenus['work-one'] = [
            {id: 'pushed-restart', label: 'Restart session', view: 'restart-session', section: '', danger: false, context: 'session'},
            {id: 'pushed-close', label: 'Close session…', view: 'close-session', section: '', danger: false, context: 'session'},
            {id: 'pushed-jump', label: 'Jump to…', view: 'jump', section: '', danger: false, context: 'session'},
            {id: 'pushed-end', label: 'Jump to end', view: 'jump-end', section: '', danger: false, context: 'session'},
            {id: 'pushed-more', label: 'Recent sessions', view: 'more-sessions', section: '', danger: false, context: 'session'},
        ]
        const close = vi.spyOn(dashboard, 'closeAgentSession').mockResolvedValue({entryId: 1})
        const wrapper = mount(TitleBar, {attachTo: document.body, props: {title: 'Live task', context: 'session', container: 'work-one', session: {agent: 'claude', id: 'live', models: []}}, global: {plugins: [router], provide: {
            [DASHBOARD]: dashboard,
        }}})
        mounted.push(wrapper)
        const user = userEvent.setup()
        await user.click(getByRole(wrapper.element, 'button', {name: 'Live task'}))
        await flushPromises()
        const actions = Array.from(getByRole(document.body, 'dialog').querySelectorAll('button')).map(button => button.textContent?.trim())
        expect(actions.filter(label => ['Restart session', 'Close session…', 'Jump to…', 'Jump to end', 'Recent sessions'].includes(label!))).toEqual(['Restart session', 'Close session…', 'Jump to…', 'Jump to end', 'Recent sessions'])
        await user.click(getByRole(document.body, 'button', {name: 'Close session…'}))
        expect(close).not.toHaveBeenCalled()
        const dialog = getByRole(document.body, 'dialog', {name: 'Quick settings'})
        expect(dialog.textContent).toContain('Close this session?')
        await user.click(getByRole(dialog, 'button', {name: 'Close session'}))
        await flushPromises()
        expect(close).toHaveBeenCalledExactlyOnceWith('work-one', 'live')
    })
    it('opens Recent sessions inside the breadcrumb, restores row focus and switches sessions', async () => {
        const view = structuredClone(samples.front_pages.agent_sessions) as FrontPageView
        const sessions = view.repos[0]!.containers[0]!.card!.sessions
        sessions[0]!.session_id = 'live'
        sessions.push({...sessions[0]!, session_id: 'other', title: 'Other task'})
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: '/repos/:prefix/sessions/:agent/:sessionId', name: 'session', component: {template: '<div />'}},
        ]})
        router.addRoute({path: '/containers/:name', name: 'container', component: {template: '<div />'}})
        router.addRoute({path: '/repos/:prefix', name: 'repo', component: {template: '<div />'}})
        await router.push('/repos/work/sessions/claude/live')
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = view
        seedContextMenus(dashboard, {prefix: 'work', names: ['work-one']})
        dashboard.state.ownSessionMenus['work-one'] = [{id: 'more-sessions', label: 'Recent sessions', view: 'more-sessions', section: '', danger: false}]
        const wrapper = mount(TitleBar, {attachTo: document.body, props: {title: 'Live task', context: 'session', container: 'work-one', session: {agent: 'claude', id: 'live', models: []}}, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        const user = userEvent.setup()
        await user.click(getByRole(wrapper.element, 'button', {name: 'Live task'}))
        const dialog = getByRole(document.body, 'dialog', {name: 'Live task'})
        const opener = () => getByRole(dialog, 'button', {name: 'Recent sessions'})
        const recentRow = () => getByRole(dialog, 'button', {name: /Other task.*one/})
        await user.click(opener())
        expect(document.activeElement).toBe(recentRow())
        expect(getByRole(recentRow(), 'img', {name: 'working'})).toBeTruthy()
        await user.keyboard('{ArrowLeft}')
        expect(document.activeElement).toBe(opener())
        await user.keyboard('{ArrowRight}')
        expect(document.activeElement).toBe(recentRow())
        await user.keyboard('{Escape}')
        expect(document.activeElement).toBe(opener())
        await user.click(opener())
        await user.click(recentRow())
        await flushPromises()
        expect(router.currentRoute.value.params.sessionId).toBe('other')
        expect(dialog.isConnected).toBe(false)
    })
    it("opens a repository crumb listing every repository with the current one marked", async () => {
        const view = samples.front_page.view
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: '/', name: 'front', component: {template: '<div />'}},
            {path: '/repos/:prefix', name: 'repo', component: {template: '<div />'}},
            {path: '/containers/:name', name: 'container', component: {template: '<div />'}},
        ]})
        await router.push('/')
        const wrapper = mount(TitleBar, {attachTo: document.body, props: {title: 'alpha-one', crumbs: [
            {label: 'JailBee', to: {name: 'front'}}, {label: 'alpha', to: {name: 'repo', params: {prefix: 'alpha'}}},
        ]}, global: {plugins: [router], stubs: {QuickSettings: true}, provide: {[DASHBOARD as symbol]: {state: {view}} as unknown as Dashboard}}})
        mounted.push(wrapper)
        await userEvent.setup().click(getByRole(wrapper.element, 'button', {name: 'alpha'}))
        const dialog = getByRole(document.body, 'dialog', {name: 'alpha'})
        expect(getByRole(dialog, 'link', {name: 'Open repository view'}).getAttribute('href')).toBe('/repos/alpha')
        const current = Array.from(dialog.querySelectorAll('button[data-submenu]')).filter(button => button.getAttribute('aria-current') === 'true')
        expect(current.map(button => button.textContent?.trim())).toEqual(['alpha'])
    })
    it("uses route identity for renamed crumbs and navigates popup destinations with arrows", async () => {
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: '/', name: 'front', component: {template: '<div />'}},
            {path: '/repos/:prefix', name: 'repo', component: {template: '<div />'}},
            {path: '/containers/:name', name: 'container', component: {template: '<div />'}},
        ]})
        await router.push('/')
        const view = structuredClone(samples.front_page.view) as FrontPageView
        view.repos.push({...structuredClone(view.repos[0]!), prefix: 'beta'})
        view.repository_activity_order = ['alpha', 'beta']
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = view
        const wrapper = mount(TitleBar, {attachTo: document.body, props: {title: 'Reader', crumbs: [
            {label: 'My repository', to: {name: 'repo', params: {prefix: 'alpha'}}},
        ]}, global: {plugins: [router], stubs: {QuickSettings: true}, provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        const user = userEvent.setup()
        const trigger = getByRole(wrapper.element, 'button', {name: 'My repository'})
        await user.click(trigger)
        const popup = getByRole(document.body, 'dialog', {name: 'My repository'})
        expect(getByRole(popup, 'link', {name: 'Open repository view'})).toBe(document.activeElement)
        const beta = popup.querySelector<HTMLElement>('button[data-submenu="beta"]')!
        await user.keyboard('{ArrowDown}{ArrowDown}')
        expect(document.activeElement).toBe(beta)
        await user.keyboard('{Enter}')
        await flushPromises()
        expect(document.activeElement).toBe(getByRole(popup, 'link', {name: 'Open repository view'}))
        await user.keyboard('{ArrowDown}')
        const firstCard = popup.querySelector<HTMLElement>('[data-container] button[aria-expanded]')!
        expect(document.activeElement).toBe(firstCard)
        await user.keyboard('{ArrowUp}{Enter}')
        await flushPromises()
        expect(router.currentRoute.value.path).toBe('/repos/beta')
        expect(document.querySelector('[role="dialog"]')).toBeNull()
    })
    it("lists scoped live sessions with state, age and current destination, and keeps missing context navigable", async () => {
        const view = structuredClone(samples.front_pages.agent_sessions) as FrontPageView
        const row = view.repos[0]!.containers[0]!
        row.card!.sessions = [
            {agent: 'claude', state: 'idle', activity_age_seconds: 7200, session_id: 'idle', title: 'Earlier task'},
            {agent: 'claude', state: 'busy', activity_age_seconds: 120, session_id: 'current', title: 'Current task'},
            {agent: 'claude', state: 'waiting', activity_age_seconds: 600, session_id: null, title: 'Unaddressable'},
        ]
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: '/', name: 'front', component: {template: '<div />'}},
            {path: '/containers/:name', name: 'container', component: {template: '<div />'}},
            {path: '/repos/:prefix/sessions/:agent/:sessionId', name: 'session', component: {template: '<div />'}},
        ]})
        await router.push('/repos/work/sessions/claude/current')
        const wrapper = mount(TitleBar, {attachTo: document.body, props: {title: 'Reader', context: 'session', container: row.name, session: {agent: 'claude', models: [], id: 'current'}, crumbs: [
            {label: 'Container', to: {name: 'container', params: {name: row.name}}},
        ]}, global: {plugins: [router], stubs: {QuickSettings: true}, provide: {[DASHBOARD as symbol]: {state: {view}} as unknown as Dashboard}}})
        mounted.push(wrapper)
        const user = userEvent.setup()
        const trigger = getByRole(wrapper.element, 'button', {name: 'Reader'})
        await user.click(trigger)
        const popup = getByRole(document.body, 'dialog', {name: 'Reader'})
        expect(Array.from(popup.querySelectorAll('a')).map(link => link.getAttribute('href'))).toEqual([
            '/repos/work/sessions/claude/current', '/repos/work/sessions/claude/idle',
        ])
        const current = getByRole(popup, 'link', {name: /Current task/})
        expect(current.getAttribute('aria-current')).toBe('true')
        expect(getByRole(current, 'img', {name: /working.*2m/})).toBeTruthy()
        expect(getByRole(popup, 'link', {name: /Earlier task/}).textContent).toContain('2h')
        expect(popup.querySelector('button')).toBeNull()
        await user.keyboard('{Escape}')
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        expect(trigger).toBe(document.activeElement)
        await wrapper.setProps({crumbs: [{label: 'Missing', to: {name: 'container', params: {name: 'missing'}}}]})
        expect(getByRole(wrapper.element, 'link', {name: 'Missing'}).getAttribute('href')).toBe('/containers/missing')
    })

    it("shows an icon and current filter only in the front-page slot and persists a menu choice", async () => {
        reloadSettings()
        updateSettings({containerFilter: "active"})
        const {wrapper} = await titleBar()
        expect(wrapper.find('[aria-label="Container filter: Active"]').exists()).toBe(false)
        await wrapper.setProps({context: "containers"})
        // Container pages also use this context; only the front page supplies the slot.
        expect(wrapper.find('[aria-label="Container filter: Active"]').exists()).toBe(false)
        wrapper.unmount()
        const {default: ContainerFilter} = await import("./ContainerFilter.vue")
        const front = mount(TitleBar, {props: {title: "JailBee", context: "containers"},
            slots: {default: ContainerFilter}, attachTo: document.body,
            global: {plugins: [createRouter({history: createMemoryHistory(), routes: [{path: "/", component: {template: "<div />"}}]})]}})
        mounted.push(front)
        const user = userEvent.setup()
        const trigger = getByRole(front.element, "button", {name: "Container filter: Active"})
        expect(trigger.textContent?.trim()).toBe("")
        expect(trigger.querySelector('svg[aria-hidden="true"]')).not.toBeNull()
        await user.click(trigger)
        await user.click(getByRole(document.body, "menuitem", {name: "Running"}))
        expect(settings.containerFilter).toBe("running")
        expect(localStorage.getItem("jailbee.containerFilter")).toBe("running")
        expect(getByRole(front.element, "button", {name: "Container filter: Running"})).toBeTruthy()
    })
    it("uses bundled decorative vectors for the menu and breadcrumb separators", async () => {
        const {wrapper} = await titleBar()
        expect(wrapper.get('[aria-label="Quick settings"]').find('svg[aria-hidden="true"]').exists()).toBe(true)
        expect(wrapper.get('nav[aria-label="Breadcrumb"]').findAll('svg[aria-hidden="true"]')).toHaveLength(3)
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        expect(wrapper.get('[role="dialog"]').attributes("aria-label")).toBe("Quick settings")
    })

    it("renders only one heading and one link per ancestor, including after title updates", async () => {
        const {wrapper} = await titleBar()
        expect(wrapper.findAll("h1").map(heading => heading.text())).toEqual(["Subagent"])
        expect(wrapper.findAll("a").map(link => link.text())).toEqual(["Repository", "Parent session"])
        const logo = wrapper.get("button.logo")
        expect(logo.attributes("aria-label")).toBe("JailBee")
        expect(logo.get("img").attributes("src")).toMatch(/jailbee-mark.*\.png$|^data:image\/png/)
        await wrapper.setProps({title: "Updated subagent"})
        expect(wrapper.findAll("h1").map(heading => heading.text())).toEqual(["Updated subagent"])
    })
    it("links each named ancestor to its route and updates the current title", async () => {
        const {wrapper, router} = await titleBar()
        const links = wrapper.get('nav[aria-label="Breadcrumb"]').findAll("a")
        expect(links.map(link => link.attributes("aria-label"))).toEqual(["Repository", "Parent session"])
        await links[1]!.trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.path).toBe("/parent")
        await wrapper.setProps({title: "Updated subagent", crumbs: [{label: "Another parent", to: "/repo"}]})
        expect(wrapper.get("nav h1").text()).toBe("Updated subagent")
        expect(wrapper.get("nav a:not(.logo)").attributes("aria-label")).toBe("Another parent")
        await wrapper.get("nav a:not(.logo)").trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.path).toBe("/repo")
    })

    it("keeps equally named ancestors distinct when the path changes", async () => {
        const {wrapper} = await titleBar()
        const crumb = (to: string) => ({label: "Same title", to})
        await wrapper.setProps({crumbs: [crumb("/"), crumb("/repo"), crumb("/parent")]})
        await wrapper.setProps({crumbs: [crumb("/parent"), crumb("/repo"), crumb("/"), {label: "New ancestor", to: "/repo"}]})
        await wrapper.setProps({crumbs: [crumb("/repo"), {label: "New ancestor", to: "/parent"}, crumb("/")]})
        expect(wrapper.findAll("nav a:not(.logo)").map(link => [link.text(), link.attributes("href")])).toEqual([
            ["Same title", "/repo"], ["New ancestor", "/parent"], ["Same title", "/"],
        ])
    })

    it("keeps session details on the current title without making them breadcrumb levels", async () => {
        const {wrapper} = await titleBar()
        await wrapper.setProps({session: {agent: "codex", models: ["model-a", "model-b"], id: "session-123"}})
        expect(wrapper.get("nav h1").attributes("title")).toBe("Subagent\nAgent: codex\nModels: model-a, model-b\nSession ID: session-123")
        await wrapper.setProps({crumbs: []})
        expect(wrapper.findAll("nav a:not(.logo)")).toHaveLength(0)
        expect(wrapper.get("nav h1").text()).toBe("Subagent")
    })
})
