import {seedContextMenus} from "../test-data/contextMenus"
import {h, nextTick, reactive} from "vue"
import {config} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {flushPromises, mount} from "@vue/test-utils"
import {afterEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory, createRouter} from "vue-router"
import TitleBar from "./TitleBar.vue"
import {DASHBOARD, Dashboard} from "../dashboard"
import samples from "../test-data/protocol-samples.json"
import type {FrontPageView, HostStatus} from "../protocol"
import {reloadSettings, settings, updateSettings} from "../settings"
import {getByRole} from "@testing-library/dom"
import userEvent from "@testing-library/user-event"

config.global.stubs.BreadcrumbPopup = false
const mounted: {unmount(): void}[] = []
afterEach(() => { for (const wrapper of mounted.splice(0)) wrapper.unmount() })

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

describe("TitleBar host row with the title bar off, and without host data", () => {
    const host = samples.front_pages.host_bar.host as HostStatus
    const provide = (value: HostStatus | null) => ({[DASHBOARD as symbol]: {state: {view: {host: value}}} as unknown as Dashboard})
    afterEach(() => { updateSettings({showTitleBar: true}) })
    it("keeps the host row when the title bar is off", () => {
        reloadSettings()
        updateSettings({showTitleBar: false})
        const wrapper = mount(TitleBar, {props: {title: "Settings"}, global: {stubs: {QuickSettings: true, RouterLink: true, BreadcrumbPopup: true}, provide: provide(host)}})
        mounted.push(wrapper)
        expect(wrapper.find("header.title-bar").exists()).toBe(false)
        expect(wrapper.get(".host-only .host-bar").findAll(".host-segment")).toHaveLength(5)
        expect(wrapper.findComponent({name: "QuickSettings"}).exists()).toBe(true)
    })
    it("renders no strip with the title bar off and no host data", () => {
        reloadSettings()
        updateSettings({showTitleBar: false})
        const wrapper = mount(TitleBar, {props: {title: "Settings"}, global: {stubs: {QuickSettings: true, RouterLink: true, BreadcrumbPopup: true}, provide: provide(null)}})
        mounted.push(wrapper)
        expect(wrapper.find(".host-only").exists()).toBe(false)
    })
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

describe("TitleBar breadcrumbs", () => {
    it('ignores a digit for a missing popup without closing Quick settings', async () => {
        reloadSettings()
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', name: 'front', component: {template: '<div />'}}]})
        await router.push('/')
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const wrapper = mount(TitleBar, {attachTo: document.body, props: {title: 'JailBee'}, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        const user = userEvent.setup()
        await user.click(getByRole(wrapper.element, 'button', {name: 'Quick settings'}))
        const menu = getByRole(document.body, 'dialog', {name: 'Quick settings'})
        const missing = new KeyboardEvent('keydown', {key: '4', bubbles: true, cancelable: true})
        menu.dispatchEvent(missing)
        await flushPromises()
        expect(missing.defaultPrevented).toBe(false)
        expect(getByRole(document.body, 'dialog', {name: 'Quick settings'})).toBe(menu)
        menu.dispatchEvent(new KeyboardEvent('keydown', {key: '1', bubbles: true, cancelable: true}))
        await flushPromises()
        expect(menu.isConnected).toBe(false)
        expect(getByRole(document.body, 'dialog', {name: 'JailBee'})).toBeTruthy()
    })
    it('uses the server activity order for the logo and hides live-only actions for a closed current session', async () => {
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
            {id: 'more', label: 'More sessions', view: 'more-sessions', section: '', danger: false},
            {id: 'close', label: 'Close session', view: 'close-session', section: '', danger: false},
        ]
        const wrapper = mount(TitleBar, {attachTo: document.body, props: {title: 'Closed task', context: 'session', container: 'work-one', session: {agent: 'claude', id: 'closed', models: []}}, global: {plugins: [router], stubs: {QuickSettings: true}, provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        const user = userEvent.setup()
        await user.click(getByRole(wrapper.element, 'button', {name: 'JailBee'}))
        expect(Array.from(getByRole(document.body, 'dialog').querySelectorAll('a')).map(a => a.textContent)).toEqual(['Dashboard', 'recent', 'work'])
        await user.keyboard('{Escape}')
        await user.click(getByRole(wrapper.element, 'button', {name: 'Closed task'}))
        const dialog = getByRole(document.body, 'dialog', {name: 'Closed task'})
        expect(getByRole(dialog, 'link', {name: 'Closed task'}).getAttribute('aria-current')).toBe('true')
        expect(getByRole(dialog, 'button', {name: 'More sessions'})).toBeTruthy()
        expect(dialog.textContent).not.toContain('Close session')
    })
    it.each(['breadcrumb', 'status'] as const)('closes the live session from the %s using the pushed own-session list', async surface => {
        reloadSettings()
        const view = structuredClone(samples.front_pages.agent_sessions) as FrontPageView
        view.repos[0]!.containers[0]!.card!.sessions[0]!.session_id = 'live'
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: '/repos/:prefix/sessions/:agent/:sessionId', name: 'session', component: {template: '<div />'}},
            {path: '/containers/:name', name: 'container', component: {template: '<div />'}},
        ]})
        await router.push('/repos/work/sessions/claude/live')
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = view
        // The pushed session list is sufficient even without the old three-dot tree.
        dashboard.state.ownSessionMenus['work-one'] = [
            {id: 'pushed-restart', label: 'Restart session', view: 'restart-session', section: '', danger: false, context: 'session'},
            {id: 'pushed-close', label: 'Close session…', view: 'close-session', section: '', danger: false, context: 'session'},
            {id: 'pushed-jump', label: 'Jump to…', view: 'jump', section: '', danger: false, context: 'session'},
            {id: 'pushed-end', label: 'Jump to end', view: 'jump-end', section: '', danger: false, context: 'session'},
            {id: 'pushed-more', label: 'More sessions', view: 'more-sessions', section: '', danger: false, context: 'session'},
        ]
        const close = vi.spyOn(dashboard, 'closeAgentSession').mockResolvedValue({entryId: 1})
        let openStatus: ((origin: HTMLElement | null, header: string) => void) | null = null
        const wrapper = mount(TitleBar, {attachTo: document.body, props: {title: 'Live task', context: 'session', container: 'work-one', session: {agent: 'claude', id: 'live', models: []}}, global: {plugins: [router], provide: {
            [DASHBOARD]: dashboard,
            'session-status-menu': {register: (opener: typeof openStatus) => { openStatus = opener }},
        }}})
        mounted.push(wrapper)
        const user = userEvent.setup()
        if (surface === 'breadcrumb') await user.click(getByRole(wrapper.element, 'button', {name: 'Live task'}))
        else openStatus!(null, 'Working')
        await flushPromises()
        const actions = Array.from(getByRole(document.body, 'dialog').querySelectorAll('button')).map(button => button.textContent?.trim())
        expect(actions.filter(label => ['Restart session', 'Close session…', 'Jump to…', 'Jump to end', 'More sessions'].includes(label!))).toEqual(['Restart session', 'Close session…', 'Jump to…', 'Jump to end', 'More sessions'])
        await user.click(getByRole(document.body, 'button', {name: 'Close session…'}))
        expect(close).not.toHaveBeenCalled()
        const dialog = getByRole(document.body, 'dialog', {name: 'Quick settings'})
        expect(dialog.textContent).toContain('Close this session?')
        await user.click(getByRole(dialog, 'button', {name: 'Close session'}))
        await flushPromises()
        expect(close).toHaveBeenCalledExactlyOnceWith('work-one', 'live')
    })
    it('opens the session action view from a closed quick menu after a breadcrumb action', async () => {
        const view = structuredClone(samples.front_pages.agent_sessions) as FrontPageView
        view.repos[0]!.containers[0]!.card!.sessions[0]!.session_id = 'live'
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: '/repos/:prefix/sessions/:agent/:sessionId', name: 'session', component: {template: '<div />'}},
        ]})
        router.addRoute({path: '/containers/:name', name: 'container', component: {template: '<div />'}})
        router.addRoute({path: '/repos/:prefix', name: 'repo', component: {template: '<div />'}})
        await router.push('/repos/work/sessions/claude/live')
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = view
        seedContextMenus(dashboard, {prefix: 'work', names: ['work-one']})
        dashboard.state.ownSessionMenus['work-one'] = [{id: 'more-sessions', label: 'More sessions', view: 'more-sessions', section: '', danger: false}]
        const wrapper = mount(TitleBar, {attachTo: document.body, props: {title: 'Live task', context: 'session', container: 'work-one', session: {agent: 'claude', id: 'live', models: []}}, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        const user = userEvent.setup()
        await user.click(getByRole(wrapper.element, 'button', {name: 'Live task'}))
        await user.click(getByRole(document.body, 'button', {name: 'More sessions'}))
        await flushPromises()
        expect(getByRole(document.body, 'dialog', {name: 'Quick settings'})).toBeTruthy()
        expect(document.querySelector('[role="dialog"][aria-label="Live task"]')).toBeNull()
        expect(getByRole(document.body, 'heading', {name: 'Working'})).toBeTruthy()
        expect(getByRole(document.body, 'button', {name: 'claude one · working'})).toBeTruthy()
    })
    it("opens a repository crumb with sibling repositories", async () => {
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
        expect(getByRole(document.body, 'link', {name: 'alpha'}).getAttribute('href')).toBe('/repos/alpha')
        expect(getByRole(document.body, 'link', {name: 'alpha'}).getAttribute('aria-current')).toBe('true')
    })
    it("uses route identity for renamed crumbs and navigates popup destinations with arrows", async () => {
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: '/', name: 'front', component: {template: '<div />'}},
            {path: '/repos/:prefix', name: 'repo', component: {template: '<div />'}},
            {path: '/containers/:name', name: 'container', component: {template: '<div />'}},
        ]})
        await router.push('/')
        const wrapper = mount(TitleBar, {attachTo: document.body, props: {title: 'Reader', crumbs: [
            {label: 'My repository', to: {name: 'repo', params: {prefix: 'alpha'}}},
        ]}, global: {plugins: [router], stubs: {QuickSettings: true}, provide: {[DASHBOARD as symbol]: {state: {view: samples.front_page.view}} as unknown as Dashboard}}})
        mounted.push(wrapper)
        const user = userEvent.setup()
        const trigger = getByRole(wrapper.element, 'button', {name: 'My repository'})
        await user.click(trigger)
        const popup = getByRole(document.body, 'dialog', {name: 'My repository'})
        expect(getByRole(popup, 'link', {name: 'Open repository view'})).toBe(document.activeElement)
        await user.keyboard('{ArrowDown}')
        expect(getByRole(popup, 'link', {name: 'alpha'})).toBe(document.activeElement)
        await user.keyboard('{Enter}')
        await flushPromises()
        expect(router.currentRoute.value.path).toBe('/repos/alpha')
        expect(document.querySelector('[role="dialog"]')).toBeNull()
    })
    it("lists scoped live sessions with state, age and current destination, and keeps missing context navigable", async () => {
        const view = structuredClone(samples.front_pages.agent_sessions) as FrontPageView
        const row = view.repos[0]!.containers[0]!
        row.card!.sessions = [
            {agent: 'claude', state: 'idle', activity_age_seconds: 7200, session_id: 'idle', latest_task: 'Earlier task'},
            {agent: 'claude', state: 'busy', activity_age_seconds: 120, session_id: 'current', latest_task: 'Current task'},
            {agent: 'claude', state: 'waiting', activity_age_seconds: 600, session_id: null, latest_task: 'Unaddressable'},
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
    it("shows a named icon-only status in the session title bar", async () => {
        const {default: StatusChip} = await import("./ui/StatusChip.vue")
        const wrapper = mount(TitleBar, {props: {title: "Session", context: "session"},
            slots: {default: ({iconOnlyStatus}: {iconOnlyStatus: boolean}) => h(StatusChip, {status: "waiting", iconOnly: iconOnlyStatus})},
            global: {stubs: {QuickSettings: true, RouterLink: true, BreadcrumbPopup: true}}})
        mounted.push(wrapper)
        const status = wrapper.get('[role="img"][aria-label="waiting for you"]')
        expect(status.attributes("title")).toBe("waiting for you")
        expect(status.text()).toBe("")
    })
    it("indicates paused following even without unseen messages", async () => {
        reloadSettings()
        updateSettings({showTitleBar: false})
        const {wrapper} = await titleBar()
        await wrapper.setProps({context: "session", followCount: 0, followAttention: false, canJumpToEnd: true})
        expect(wrapper.find('[aria-label="Quick settings, following paused"]').exists()).toBe(false)
        await wrapper.setProps({followAttention: true})
        expect(wrapper.find('[aria-label="Quick settings, following paused"]').exists()).toBe(true)
        expect(wrapper.get('[aria-label="Quick settings, following paused"]').attributes("aria-expanded")).toBe("false")
        updateSettings({showTitleBar: true})
    })
    it("exposes unseen messages and jump to end in hidden title settings", async () => {
        reloadSettings()
        updateSettings({showTitleBar: false})
        const {wrapper} = await titleBar()
        await wrapper.setProps({container: "box", context: "session", followCount: 2, followAttention: true, canJumpToEnd: true})
        const trigger = wrapper.get('button[aria-label="Quick settings, 2 new messages"]')
        expect(wrapper.text()).toContain("2")
        await trigger.trigger("click")
        await wrapper.get('[data-submenu="Session"]').trigger("click")
        getByRole(wrapper.element, 'button', {name: 'Jump to end, 2 new messages'}).click()
        await flushPromises()
        expect(wrapper.emitted("jump-to-end")).toHaveLength(1)
        updateSettings({showTitleBar: true})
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
    it("keeps the lean menu when the bar is hidden", async () => {
        reloadSettings()
        updateSettings({showTitleBar: false})
        const {wrapper} = await titleBar()
        expect(wrapper.find("header").exists()).toBe(false)
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        expect(wrapper.get('[role="dialog"]').text()).toContain("Settings")
        expect(wrapper.find("a").exists()).toBe(false)
        updateSettings({showTitleBar: true})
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
