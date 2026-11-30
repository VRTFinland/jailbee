import {config} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {flushPromises, mount} from "@vue/test-utils"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory} from "vue-router"
import {setToken} from "../api"
import {createAppRouter} from "../router"
import {withDashboardMode} from "../test-http"
import {updateSettings} from "../settings"
import RepoView from "./RepoView.vue"
import {DASHBOARD, Dashboard} from "../dashboard"
import {MENU_SECTIONS, orchestrationView} from "../test-fixtures"
import {PROTOCOL_VERSION, type ClientMessage} from "../protocol"
import type {SocketHandlers} from "../socket"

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

async function mountRepo(fetchMock: ReturnType<typeof vi.fn<typeof fetch>>, dashboard?: Dashboard, from = "/") {
    setToken("tok")
    vi.stubGlobal("fetch", withDashboardMode(fetchMock))
    const router = createAppRouter(createMemoryHistory())
    await router.push(from)
    await router.push("/repos/alpha")
    await router.isReady()
    const wrapper = mount(RepoView, {global: {plugins: [router], provide: dashboard ? {[DASHBOARD]: dashboard} : {}}})
    await flushPromises()
    return {wrapper, router}
}

describe("RepoView", () => {
    it("keeps the root breadcrumb before the current repository", async () => {
        const {wrapper} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions})))
        expect(wrapper.findAll('nav[aria-label="Breadcrumb"] a').map(link => link.text())).toEqual(["JailBee"])
        expect(wrapper.get('nav h1').text()).toBe('alpha')
        wrapper.unmount()
    })
    beforeEach(() => updateSettings({liveSessionsOnly: false, openOnlyLiveSession: false}))

    it("shows only live sessions by default and allows all sessions for this visit", async () => {
        updateSettings({liveSessionsOnly: true})
        const {wrapper} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions})))
        expect(wrapper.findAll("li.session")).toHaveLength(1)
        const toggle = wrapper.get('[role="switch"]')
        const label = wrapper.get("label.session-filter")
        expect(toggle.attributes("aria-label")).toBe(label.text())
        expect(label.text()).toBe("Live only")
        expect(toggle.attributes("aria-checked")).toBe("true")
        await toggle.trigger("click")
        expect(toggle.attributes("aria-label")).toBe(label.text())
        expect(label.text()).toBe("Live only")
        expect(toggle.attributes("aria-checked")).toBe("false")
        expect(wrapper.findAll("li.session")).toHaveLength(2)
        wrapper.unmount()
    })

    it.each([0, 1, 2])("jumps only when exactly one repo session is live (%i)", async count => {
        updateSettings({liveSessionsOnly: true, openOnlyLiveSession: true})
        const rows = Array.from({length: count}, (_, i) => ({...sessions[0], session_id: `live-${i}`}))
        const {wrapper, router} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions: rows})))
        expect(router.currentRoute.value.name).toBe(count === 1 ? "session" : "repo")
        wrapper.unmount()
    })

    it("ignores a late response after leaving for another repository", async () => {
        updateSettings({liveSessionsOnly: true, openOnlyLiveSession: true})
        let answerAlpha!: (response: Response) => void
        const fetchMock = vi.fn<typeof fetch>(input => {
            if (input === "/api/repos/alpha/sessions") {
                return new Promise<Response>(resolve => {answerAlpha = resolve})
            }
            return Promise.resolve(jsonResponse(200, {sessions: []}))
        })
        const {wrapper, router} = await mountRepo(fetchMock)
        await router.push("/repos/beta")
        await flushPromises()
        expect(fetchMock.mock.calls.map(call => call[0])).toEqual([
            "/api/repos/alpha/sessions", "/api/repos/beta/sessions",
        ])
        answerAlpha(jsonResponse(200, {sessions}))
        await flushPromises()
        expect(router.currentRoute.value.path).toBe("/repos/beta")
        expect(wrapper.findAll("li.session")).toHaveLength(0)
        expect(wrapper.text()).toContain("No live sessions")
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
        expect(wrapper.get('[data-container="alpha-task-a"] [data-role-icon]').attributes("aria-label")).toBe("Child of orch")
        wrapper.unmount()
    })

    it("does not jump from a subagent's repository breadcrumb", async () => {
        updateSettings({liveSessionsOnly: true, openOnlyLiveSession: true})
        const {wrapper, router} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions})),
            undefined, "/repos/alpha/sessions/claude/s-new/subagents/worker")
        expect(router.currentRoute.value.name).toBe("repo")
        wrapper.unmount()
    })

    it("does not bounce back when returning from the live session", async () => {
        updateSettings({liveSessionsOnly: true, openOnlyLiveSession: true})
        const {wrapper, router} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions})),
            undefined, "/repos/alpha/sessions/claude/s-new")
        expect(router.currentRoute.value.name).toBe("repo")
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
            await wrapper.get('[data-container="alpha-orch"] .list-row-link').trigger('click', {ctrlKey: true})
            await wrapper.get('[data-container="alpha-task-b"] .list-row-link').trigger('click', {shiftKey: true})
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

    it("lists the repository's sessions with title, time and models", async () => {
        const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, {sessions}))
        const {wrapper} = await mountRepo(fetchMock)

        expect(fetchMock.mock.calls[0][0]).toBe("/api/repos/alpha/sessions")
        const rows = wrapper.findAll("li.session")
        expect(rows).toHaveLength(2)
        expect(rows[0].text()).toContain("Fix the login bug")
        expect(rows[0].text()).toContain("claude-opus-4")
        expect(rows[0].text()).toContain("claude-haiku-4")
        expect(rows[0].get("time").attributes("datetime")).toBe("2026-11-01T10:05:00Z")
        expect(rows[1].text()).toContain("Untitled session")
    })

    it("shows each session's container, or that it is unattributed", async () => {
        const {wrapper} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions})))
        const rows = wrapper.findAll("li.session")
        expect(rows[0].get(".container").text()).toBe("alpha-1")
        expect(rows[1].get(".container").text()).toBe("unattributed")
    })

    it("includes session metadata in link names just like ContainerView", async () => {
        const {wrapper} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions})))
        const links = wrapper.findAll("li.session a")
        expect(links[0].attributes("href")).toBe("/repos/alpha/sessions/claude/s-new")
        expect(links[0].attributes("aria-label")).toBe("Fix the login bug live claude alpha-1 Nov 1, 2026, 12:05 PM claude-opus-4, claude-haiku-4")
        expect(links[1].attributes("aria-label")).toBe("Untitled session claude unattributed")
    })

    it("says so when there are no sessions", async () => {
        const {wrapper} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions: []})))
        expect(wrapper.text()).toContain("No sessions")
    })

    it("says the repository was not found on a 404", async () => {
        const {wrapper} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(404, {detail: "x"})))
        expect(wrapper.text()).toContain("Repository not found")
        expect(wrapper.get(".notice").element.tagName).toBe("P")
        expect(wrapper.get(".notice").classes()).toContain("ui-notice")
    })

    it("goes back to the front page", async () => {
        const {wrapper, router} = await mountRepo(
            vi.fn().mockResolvedValue(jsonResponse(200, {sessions})),
        )
        await wrapper.get('a[href="/"]').trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.name).toBe("front")
    })
})

describe("RepoView repository menu", () => {
    it("draws the server's groups as submenus and runs a nested leaf", async () => {
        let handlers!: SocketHandlers
        const sent: ClientMessage[] = []
        const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send: m => { sent.push(m) }} })
        dashboard.start()
        handlers.onConnectionChange?.(true)
        handlers.onMessage({type: "action_menus", v: PROTOCOL_VERSION, disabled: false, sections: MENU_SECTIONS, repositories: {alpha: [
            {id: "new-id", label: "New container…", section: "Repository/Create", danger: false},
            {label: "Network", icon: "network", section: "Repository/Configure", items: [{id: "egress-id", label: "Egress…", section: "", danger: false}]},
            {id: "agent-id", label: "Agent…", section: "Repository/Configure", danger: false},
            {label: "Diagnostics", icon: "doctor", section: "Repository/Maintenance", items: [{id: "doctor-id", label: "Doctor", section: "", danger: false}]},
        ]}})
        dashboard.state.view = orchestrationView()
        const {wrapper} = await mountRepo(vi.fn().mockResolvedValue(jsonResponse(200, {sessions: []})), dashboard)
        await wrapper.get('button[aria-label="Actions for repository alpha"]').trigger("click")
        await flushPromises()
        const rows = () => [...document.querySelectorAll<HTMLElement>("[role=menuitem]")]
        const press = async (label: string) => {
            rows().find(row => row.textContent?.trim() === label)!.click()
            await flushPromises()
        }
        // Grouped leaves are not top-level rows: they sit in their submenus.
        expect(rows().map(row => row.textContent?.trim())).toEqual(["New container…", "Network", "Agent…", "Diagnostics"])
        await press("Diagnostics")
        await press("Doctor")
        expect(sent).toContainEqual(expect.objectContaining({type: "run_menu_item", item_id: "doctor-id"}))
        wrapper.unmount()
    })
})
