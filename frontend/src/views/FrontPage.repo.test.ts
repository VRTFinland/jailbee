import {CONTEXT_MENU_SECTIONS, menuLabel, repositoryMenuItems, seedContextMenus} from "../test-data/contextMenus"
import {config} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {flushPromises, mount} from "@vue/test-utils"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory} from "vue-router"
import {setToken} from "../api"
import {createAppRouter} from "../router"
import {withDashboardMode} from "../test-http"
import {updateSettings} from "../settings"
import FrontPage from "./FrontPage.vue"
import {DASHBOARD, Dashboard} from "../dashboard"
import {orchestrationView} from "../test-fixtures"
import {PROTOCOL_VERSION, type ClientMessage} from "../protocol"
import type {SocketHandlers} from "../socket"
import type {HostStatus} from "../protocol"
import samples from "../test-data/protocol-samples.json"

function jsonResponse(status: number, body: unknown): Response {
    return new Response(JSON.stringify(body), {
        status,
        headers: {"Content-Type": "application/json"},
    })
}

const sessions = [
    {
        live: true,
        session_id: "s-new",
        agent: "claude",
        title: "Fix the login bug",
        last_activity: "2026-11-01T10:05:00Z",
        models: ["claude-opus-4", "claude-haiku-4"],
        container: "alpha-1",
    },
    {
        live: false,
        session_id: "s-old",
        agent: "claude",
        title: "",
        last_activity: null,
        models: [],
        container: null,
    },
]

async function mountRepo(fetchMock: ReturnType<typeof vi.fn<typeof fetch>>, dashboard?: Dashboard, from = "/", repo = "alpha") {
    setToken("tok")
    vi.stubGlobal("fetch", withDashboardMode(fetchMock))
    const router = createAppRouter(createMemoryHistory())
    await router.push(from)
    await router.push(`/repos/${repo}`)
    await router.isReady()
    const wrapper = mount(FrontPage, {global: {plugins: [router], provide: dashboard ? {[DASHBOARD]: dashboard} : {}}})
    await flushPromises()
    return {wrapper, router}
}

// Cards unless a test asks for the table: the migrated assertions read card rows.
beforeEach(() => updateSettings({containerLayout: "cards", containerFilter: "all", detailsPaneOpen: false}))

describe("FrontPage scoped to a repository", () => {
    it("keeps the root breadcrumb before the current repository", async () => {
        const {wrapper} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions})))
        expect(wrapper.get('nav button[aria-label="JailBee"]').attributes('aria-haspopup')).toBe('dialog')
        expect(wrapper.get('nav h1').text()).toBe('alpha')
        wrapper.unmount()
    })
    it("recognises an orchestrator listed in another repository", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const view = orchestrationView()
        const [orch, task] = view.repos[0].containers
        view.repos = [{prefix: "other", containers: [orch]}, {prefix: "alpha", containers: [task]}]
        dashboard.state.view = view
        const {wrapper} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions: []})), dashboard)
        expect(wrapper.find('[data-container="alpha-task-a"] [data-role-icon]').exists()).toBe(false)
        dashboard.state.view = {...view, repos: [view.repos[1]]}
        await flushPromises()
        expect(wrapper.find('[data-container="alpha-task-a"] [data-role-icon]').exists()).toBe(true)
        expect(wrapper.get('[data-container="alpha-task-a"] [data-card-name]').attributes("aria-description")).toContain("Child of orch")
        wrapper.unmount()
    })

    afterEach(() => updateSettings({displayProfile: "normal"}))

    it("shows the repository family and updates when a child disappears", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = orchestrationView()
        const {wrapper} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions})), dashboard)
        expect(wrapper.findAll("li.row").map(row => row.attributes("data-container"))).toEqual([
            "alpha-orch", "alpha-task-a", "alpha-task-b",
        ])
        const family = wrapper.get('[data-family="alpha-orch"]')
        expect(family.get('.family-heading').text()).toContain('orchestrator')
        expect(family.get('.family-heading').text()).toContain('2 children')
        expect(family.findAll('li.row').map(row => row.attributes('data-container'))).toEqual(['alpha-orch', 'alpha-task-a', 'alpha-task-b'])
        const next = orchestrationView()
        next.repos[0].containers.pop()
        next.repos[0].containers[0].child_count = 1
        dashboard.state.view = next
        await flushPromises()
        expect(family.findAll('li.row').map(row => row.attributes('data-container'))).toEqual(['alpha-orch', 'alpha-task-a'])
        expect(family.get('.family-heading').text()).toContain('1 child')
    })

    it('selects the visible repository range without navigating and resets mode when changing repositories', async () => {
        updateSettings({containerFilter: 'all', displayProfile: 'normal'})
        const send = vi.fn()
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send}))
        dashboard.start()
        dashboard.state.actionsDisabled = false
        const view = orchestrationView()
        const rows = view.repos[0]!.containers
        view.repos.push({prefix: 'beta', containers: rows.map(row => ({...row, name: row.name.replace('alpha', 'beta')}))})
        dashboard.state.view = view
        const {wrapper, router} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions: []})), dashboard)
        try {
            await wrapper.get('[data-container="alpha-orch"]').trigger('click', {ctrlKey: true})
            await wrapper.get('[data-container="alpha-task-b"]').trigger('click', {shiftKey: true})
            expect(wrapper.get('[role="toolbar"]').text()).toContain('3 selected')
            expect(router.currentRoute.value.path).toBe('/repos/alpha')
            expect(send.mock.calls.at(-1)![0]).toMatchObject({type: 'get_bulk_actions', targets: ['alpha-orch', 'alpha-task-a', 'alpha-task-b']})
            await router.push('/repos/beta')
            await flushPromises()
            expect(wrapper.find('[role="toolbar"]').exists()).toBe(false)
        } finally { wrapper.unmount() }
    })

    it("offers page turns instead of scrolling in the e-ink profile", async () => {
        updateSettings({displayProfile: "eink"})
        const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, {sessions}))
        const {wrapper} = await mountRepo(fetchMock)
        expect(wrapper.findAll(".tap-zone")).toHaveLength(2)
        expect(wrapper.find('nav[aria-label="Pages"]').exists()).toBe(false)
    })

    it("does not show transcript metadata in the repository menu", async () => {
        const {wrapper} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions})))
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        expect(wrapper.get('[role="dialog"]').attributes("aria-label")).toBe("Quick settings")
        expect(wrapper.find('[aria-label="Session"]').exists()).toBe(false)
        wrapper.unmount()
    })

    it("is the front page scoped to one repository: its cards, header filter and host bar, no session list", async () => {
        const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, {sessions}))
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const view = orchestrationView()
        view.repos.push({prefix: "beta", containers: view.repos[0].containers.map(row => ({...row, name: row.name.replace("alpha", "beta")}))})
        view.host = samples.front_pages.host_bar.host as HostStatus
        dashboard.state.view = view
        const {wrapper} = await mountRepo(fetchMock, dashboard)
        expect(wrapper.findAll("li.row").map(row => row.attributes("data-container"))).toEqual(["alpha-orch", "alpha-task-a", "alpha-task-b"])
        expect(wrapper.find(".host-segment").exists()).toBe(true)
        expect(wrapper.find('header [aria-label^="Container filter"]').exists()).toBe(true)
        expect(wrapper.find("li.session").exists()).toBe(false)
        expect(wrapper.find('[role="switch"]').exists()).toBe(false)
        expect(wrapper.text()).not.toContain("Sessions")
        expect(fetchMock.mock.calls.map(call => String(call[0]))).not.toContain("/api/repos/alpha/sessions")
        wrapper.unmount()
    })

    it("docks the shared details pane at the bottom when that side is chosen, and a row click opens it", async () => {
        const original = HTMLElement.prototype.getBoundingClientRect
        // jsdom has no layout: give the workspace and the dock budget a size.
        const layout = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
            if (this.classList.contains("workspace")) return DOMRect.fromRect({width: 1200, height: 800})
            if (this.classList.contains("dock-budget")) return DOMRect.fromRect({width: 500, height: 0})
            return original.call(this)
        })
        updateSettings({containerLayout: "list", detailsPaneSide: "bottom", detailsPaneHeight: null, detailsPaneOpen: false})
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = orchestrationView()
        const {wrapper} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions: []})), dashboard)
        try {
            const pane = () => wrapper.find('aside[aria-label="Container details"]')
            expect(pane().exists()).toBe(false)
            await wrapper.get('tr[data-container="alpha-task-a"]').trigger("click")
            await flushPromises()
            expect(wrapper.get(".workspace").classes()).toContain("pane-bottom")
            const aside = pane().element as HTMLElement
            expect(aside.style.height).toBe("320px")
            expect(aside.style.width).toBe("")
            expect(wrapper.find('[role="dialog"][aria-label="Container details"]').exists()).toBe(false)
            expect(pane().text()).toContain("task-a")
        } finally {
            wrapper.unmount()
            layout.mockRestore()
            updateSettings({detailsPaneSide: "right", detailsPaneOpen: false})
        }
    })

    it("counts only its own repository's quiet containers under a filter", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const view = orchestrationView()
        view.repos[0].containers[0].state = "Stopped"
        view.repos.push({prefix: "beta", containers: view.repos[0].containers.map(row => ({...row, name: row.name.replace("alpha", "beta"), state: "Stopped"}))})
        // The server's aggregate covers every repository on the front page.
        view.filters = {
            running: {visible: [], context: [], aggregate: {hidden_repositories: 2, quiet_containers: 6, stopped: 4}},
            active: {visible: ["alpha-task-a"], context: [], aggregate: {hidden_repositories: 1, quiet_containers: 5, stopped: 4}},
        }
        dashboard.state.view = view
        updateSettings({containerFilter: "running"})
        try {
            const {wrapper} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions})), dashboard)
            expect(wrapper.find("footer").text()).toMatch(/^3 quiet containers · 1 stopped · show all$/)
            updateSettings({containerFilter: "active"})
            await flushPromises()
            expect(wrapper.find("footer").text()).toMatch(/^2 quiet containers · 1 stopped · show all$/)
            wrapper.unmount()
        } finally {
            updateSettings({containerFilter: "all"})
        }
    })

    it("says the repository was not found when the view has no such prefix", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = orchestrationView()
        const {wrapper} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions: []})), dashboard, "/", "missing")
        expect(wrapper.text()).toContain("Repository not found")
        wrapper.unmount()
    })

    it("opens the root repository switcher instead of navigating immediately", async () => {
        const {wrapper, router} = await mountRepo(
            vi.fn().mockResolvedValue(jsonResponse(200, {sessions})),
        )
        await wrapper.get('nav button[aria-label="JailBee"]').trigger("click")
        await flushPromises()
        // Off the front page the logo leaves repositories to the repository crumb.
        expect(wrapper.get('[role="dialog"]').text()).toContain('Dashboard')
        expect(wrapper.get('[role="dialog"]').text()).not.toContain('Repositories')
        expect(router.currentRoute.value.name).toBe("repo")
        wrapper.unmount()
    })
})

describe("FrontPage scoped: repository menu", () => {
    it("draws the server's groups as submenus and runs a nested leaf", async () => {
        let handlers!: SocketHandlers
        const sent: ClientMessage[] = []
        const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send: m => { sent.push(m) }} })
        dashboard.start()
        handlers.onConnectionChange?.(true)
        handlers.onMessage({type: "action_menus", v: PROTOCOL_VERSION, disabled: false, sections: CONTEXT_MENU_SECTIONS, repositories: {alpha: repositoryMenuItems("alpha", [
            {id: "new-id", label: "New container…", section: "Create", danger: false},
            {label: "Network", icon: "network", section: "Configure", items: [{id: "egress-id", label: "Egress…", section: "", danger: false}]},
            {id: "agent-id", label: "Agent…", section: "Configure", danger: false},
            {label: "Diagnostics", icon: "doctor", section: "Maintenance", items: [{id: "doctor-id", label: "Doctor", section: "", danger: false}]},
        ])}})
        dashboard.state.view = orchestrationView()
        const {wrapper} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions: []})), dashboard)
        await wrapper.get('button[aria-label="Actions for repository alpha"]').trigger("click")
        await flushPromises()
        const rows = () => [...document.querySelectorAll<HTMLElement>("[role=menuitem]")]
        const press = async (label: string) => {
            rows().find(row => menuLabel(row) === label)!.click()
            await flushPromises()
        }
        // Grouped leaves are not top-level rows: they sit in their submenus.
        expect(rows().map(menuLabel)).toEqual(["New container…", "Network", "Agent…", "Diagnostics", "Session history", "Global"])
        await press("Diagnostics")
        await press("Doctor")
        expect(sent).toContainEqual(expect.objectContaining({type: "run_menu_item", item_id: "doctor-id"}))
        wrapper.unmount()
    })
})

describe("FrontPage scoped: Session history entry", () => {
    it("is declared by the server even without command items and opens the page", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = orchestrationView()
        seedContextMenus(dashboard, {commands: false})
        const {wrapper, router} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions: []})), dashboard)
        await wrapper.get('button[aria-label="Actions for repository alpha"]').trigger("click")
        await flushPromises()
        const row = [...document.querySelectorAll<HTMLElement>("[role=menuitem]")].find(r => menuLabel(r) === "Session history")!
        expect(row).toBeTruthy()
        row.click()
        await flushPromises()
        expect(router.currentRoute.value.name).toBe("repo-sessions")
        expect(router.currentRoute.value.params.prefix).toBe("alpha")
        wrapper.unmount()
    })
})

describe("FrontPage scoped: reachability of Session history", () => {
    it("keeps the heading menu for a repository whose containers the filter hides", async () => {
        updateSettings({containerFilter: "running"})
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const view = orchestrationView()
        view.filters = {active: {visible: [], context: []}, running: {visible: [], context: []}} as typeof view.filters
        dashboard.state.view = view
        const {wrapper} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions: []})), dashboard)
        expect(wrapper.find('button[aria-label="Actions for repository alpha"]').exists()).toBe(true)
        expect(wrapper.text()).toContain("No matching containers.")
        wrapper.unmount()
        updateSettings({containerFilter: "all"})
    })
})

describe("FrontPage scoped: table layout", () => {
    function twoRepos(dashboard: Dashboard) {
        const view = orchestrationView()
        view.repos.push({prefix: "beta", containers: view.repos[0].containers.map(row => ({...row, name: row.name.replace("alpha", "beta")}))})
        dashboard.state.view = view
    }

    it("lists only the route's repository in the table, with the layout toggle and the details pane", async () => {
        updateSettings({containerLayout: "list", detailsPaneOpen: true})
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        twoRepos(dashboard)
        const {wrapper} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions: []})), dashboard)
        try {
            expect(wrapper.findAll("tr[data-container]").map(row => row.attributes("data-container"))).toEqual(["alpha-orch", "alpha-task-a", "alpha-task-b"])
            expect(wrapper.find('button[aria-label="Actions for repository beta"]').exists()).toBe(false)
            expect(wrapper.find('header button[aria-label="Show cards"]').exists()).toBe(true)
            expect(wrapper.find('aside[aria-label="Container details"]').exists()).toBe(true)
            expect(wrapper.get("nav h1").text()).toBe("alpha")
        } finally { wrapper.unmount() }
    })

    it("shares the front page's layout setting: the toggle switches the repository page to cards", async () => {
        updateSettings({containerLayout: "list"})
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        twoRepos(dashboard)
        const {wrapper} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions: []})), dashboard)
        try {
            await wrapper.get('header button[aria-label="Show cards"]').trigger("click")
            await flushPromises()
            expect(wrapper.findAll("li.row").map(row => row.attributes("data-container"))).toEqual(["alpha-orch", "alpha-task-a", "alpha-task-b"])
        } finally { wrapper.unmount() }
    })

    it("keeps an empty repository in the table without a filter notice", async () => {
        updateSettings({containerLayout: "list", containerFilter: "running"})
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const view = orchestrationView()
        view.filters = {active: {visible: [], context: []}, running: {visible: [], context: []}} as typeof view.filters
        dashboard.state.view = view
        const {wrapper} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions: []})), dashboard)
        try {
            expect(wrapper.find('button[aria-label="Actions for repository alpha"]').exists()).toBe(true)
            expect(wrapper.find(".filter-notice").exists()).toBe(false)
            expect(wrapper.text()).not.toContain("No matching containers.")
        } finally { wrapper.unmount() }
    })

    it("keeps the front page unscoped: every repository, the JailBee title", async () => {
        updateSettings({containerLayout: "list"})
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        twoRepos(dashboard)
        setToken("tok")
        vi.stubGlobal("fetch", withDashboardMode(vi.fn().mockResolvedValue(jsonResponse(200, {sessions: []}))))
        const router = createAppRouter(createMemoryHistory())
        await router.push("/")
        await router.isReady()
        const wrapper = mount(FrontPage, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        await flushPromises()
        try {
            expect(wrapper.findAll("tr[data-container]")).toHaveLength(6)
            expect(wrapper.find('nav h1').text()).toBe("JailBee")
        } finally { wrapper.unmount() }
    })
})
