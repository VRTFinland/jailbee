import {config, flushPromises, mount} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: '<slot />'}
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {getByRole} from "@testing-library/dom"
import {createMemoryHistory} from "vue-router"
import {setToken} from "../api"
import {createAppRouter} from "../router"
import {updateSettings} from "../settings"
import {withDashboardMode} from "../test-http"
import ContainerView from "./ContainerView.vue"
import {DASHBOARD, Dashboard} from "../dashboard"
import {PROTOCOL_VERSION, type ClientMessage, type ContainerSession, type ContainerSessionList} from "../protocol"
import type {SocketHandlers} from "../socket"

function json(status: number, body: unknown): Response {
    return new Response(JSON.stringify(body), {status, headers: {"Content-Type": "application/json"}})
}

const running: ContainerSession = {session_id: "s-live", agent: "claude", live: true, title: "Fix the login bug", last_activity: "2026-11-01T10:05:00Z", models: []}
const ended: ContainerSession = {session_id: "s-past", agent: "claude", live: false, title: "Earlier work", last_activity: "2026-10-30T10:00:00Z", models: []}
const started: ContainerSession = {session_id: "s-new", agent: "claude", live: true, title: "", last_activity: null, models: []}

const offered = {effective: "claude", agents: ["claude-jb"], resumable: ["claude"]}

/** The live list answers `lists` in turn (the last one repeats); history is fixed. */
function serve(lists: ContainerSessionList[], history: ContainerSession[] = [ended]) {
    let calls = 0
    return vi.fn<typeof fetch>(async (input) => {
        const url = String(input)
        if (url.includes("/sessions/history?")) return json(200, {container: "alpha-1", repo: "alpha", sessions: history, total: history.length, limit: 20, offset: 0})
        return json(200, lists[Math.min(calls++, lists.length - 1)])
    })
}

function list(sessions: ContainerSession[], new_session: ContainerSessionList["new_session"] = offered): ContainerSessionList {
    return {container: "alpha-1", repo: "alpha", sessions, new_session}
}

async function mountView(fetchMock: ReturnType<typeof serve>) {
    setToken("tok")
    vi.stubGlobal("fetch", withDashboardMode(fetchMock))
    let handlers!: SocketHandlers
    const sent: ClientMessage[] = []
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send: m => { sent.push(m) }} })
    dashboard.start()
    handlers.onConnectionChange?.(true)
    const router = createAppRouter(createMemoryHistory())
    await router.push("/containers/alpha-1")
    await router.isReady()
    const wrapper = mount(ContainerView, {attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    await flushPromises()
    const opens = () => sent.filter(m => m.type === "open_agent_session")
    const answer = (message: Record<string, unknown>) => handlers.onMessage({v: PROTOCOL_VERSION, ...message} as never)
    const drop = () => handlers.onConnectionChange?.(false)
    return {wrapper, router, opens, answer, dashboard, drop}
}

beforeEach(() => updateSettings({liveSessionsOnly: false}))
afterEach(() => {
    vi.useRealTimers()
    document.body.innerHTML = ""
    vi.restoreAllMocks()
})

describe("ContainerView New session", () => {
    it("is offered only when the server offers it", async () => {
        const {wrapper} = await mountView(serve([list([running], null)]))
        expect(wrapper.find('[aria-label^="New session"]').exists()).toBe(false)
        wrapper.unmount()
    })

    it("starts the effective agent and opens the new session once its id appears", async () => {
        const {wrapper, router, opens, answer} = await mountView(serve([list([running]), list([running]), list([started, running])]))
        await wrapper.get('[aria-label="New session (claude)"]').trigger("click")
        await flushPromises()
        expect(opens()).toHaveLength(1)
        const [request] = opens() as Extract<ClientMessage, {type: "open_agent_session"}>[]
        expect(request).toMatchObject({container: "alpha-1"})
        expect(request!.agent ?? null).toBeNull()
        expect(request!.session_id ?? null).toBeNull()
        vi.useFakeTimers()
        answer({type: "action_started", request_id: request!.request_id, entry_id: 7})
        await vi.advanceTimersByTimeAsync(10_000)
        vi.useRealTimers()
        await flushPromises()
        expect(router.currentRoute.value.path).toBe("/repos/alpha/sessions/claude/s-new")
        wrapper.unmount()
    })

    it("does not open a session that went live after the page loaded but before the click", async () => {
        // Autostart or another tab started `s-other` while this page was open:
        // it is live by the time New session is clicked, so it is not the new one.
        const other: ContainerSession = {session_id: "s-other", agent: "claude", live: true, title: "", last_activity: null, models: []}
        const {wrapper, router, opens, answer} = await mountView(serve([
            list([running]),
            list([other, running]),
            list([other, running]),
            list([started, other, running]),
        ]))
        await wrapper.get('[aria-label="New session (claude)"]').trigger("click")
        await flushPromises()
        vi.useFakeTimers()
        answer({type: "action_started", request_id: opens()[0]!.request_id, entry_id: 9})
        await vi.advanceTimersByTimeAsync(10_000)
        vi.useRealTimers()
        await flushPromises()
        expect(router.currentRoute.value.path).toBe("/repos/alpha/sessions/claude/s-new")
        wrapper.unmount()
    })

    it("starts another agent from its menu", async () => {
        const {wrapper, opens} = await mountView(serve([list([running])]))
        await wrapper.get('[aria-label="New session with another agent"]').trigger("click")
        await flushPromises()
        ;(getByRole(document.body, "menuitem", {name: "New session with claude-jb"}) as HTMLElement).click()
        await flushPromises()
        expect(opens()).toHaveLength(1)
        expect(opens()[0]).toMatchObject({container: "alpha-1", agent: "claude-jb"})
        wrapper.unmount()
    })

    it("sends a refusal to shared feedback without duplicating it on the page", async () => {
        const {wrapper, router, opens, answer, dashboard} = await mountView(serve([list([running])]))
        await wrapper.get('[aria-label="New session (claude)"]').trigger("click")
        await flushPromises()
        answer({type: "action_rejected", request_id: opens()[0]!.request_id, reason: "Jailbee command is not allowed: agent open"})
        await flushPromises()
        expect(wrapper.text()).not.toContain("Jailbee command is not allowed: agent open")
        expect(dashboard.state.actionNotice).toBe("Jailbee command is not allowed: agent open")
        expect(router.currentRoute.value.path).toBe("/containers/alpha-1")
        wrapper.unmount()
    })

    it("stops waiting when the connection drops before the server answers", async () => {
        const {wrapper, opens, drop, dashboard} = await mountView(serve([list([running])]))
        await wrapper.get('[aria-label="New session (claude)"]').trigger("click")
        await flushPromises()
        expect(opens()).toHaveLength(1)
        expect(wrapper.text()).toContain("Starting the agent…")
        drop()
        await flushPromises()
        expect(wrapper.text()).not.toContain("Starting the agent…")
        expect(wrapper.text()).not.toContain("connection dropped")
        expect(dashboard.state.actionNotice).toMatch(/connection dropped/i)
        // Closed for the lost connection now, not for a start still under way.
        expect(wrapper.get('[aria-label="New session (claude)"]').attributes("title")).toBe("Unavailable: not connected to the server")
        wrapper.unmount()
    })
})

describe("ContainerView Resume", () => {
    it("appears only on sessions that are not live", async () => {
        const {wrapper} = await mountView(serve([list([running])]))
        const rows = wrapper.findAll("li.session")
        expect(rows).toHaveLength(2)
        expect(rows[0]!.find('[aria-label^="Resume"]').exists()).toBe(false)
        expect(rows[1]!.find('[aria-label="Resume Earlier work"]').exists()).toBe(true)
        wrapper.unmount()
    })

    it("is offered only on sessions of an agent the server can resume", async () => {
        const foreign: ContainerSession = {session_id: "s-codex", agent: "codex", live: false, title: "Codex work", last_activity: "2026-10-29T10:00:00Z", models: []}
        const {wrapper} = await mountView(serve([list([running])], [ended, foreign]))
        expect(wrapper.find('[aria-label="Resume Earlier work"]').exists()).toBe(true)
        expect(wrapper.find('[aria-label="Resume Codex work"]').exists()).toBe(false)
        wrapper.unmount()
    })

    it("is not offered where New session is not", async () => {
        const {wrapper} = await mountView(serve([list([running], null)]))
        expect(wrapper.find('[aria-label^="Resume"]').exists()).toBe(false)
        wrapper.unmount()
    })

    it("resumes the session and opens it once it is live", async () => {
        const resumed: ContainerSession = {...ended, live: true}
        const {wrapper, router, opens, answer} = await mountView(serve([list([running]), list([running]), list([running, resumed])]))
        await wrapper.get('[aria-label="Resume Earlier work"]').trigger("click")
        await flushPromises()
        expect(opens()).toHaveLength(1)
        // Resume reopens with the container's effective runner (claude or claude-jb alike run
        // the claude adapter), so the request names no runner of its own.
        expect(opens()[0]).toMatchObject({container: "alpha-1", session_id: "s-past"})
        expect(opens()[0]!.agent ?? null).toBeNull()
        vi.useFakeTimers()
        answer({type: "action_started", request_id: opens()[0]!.request_id, entry_id: 8})
        await vi.advanceTimersByTimeAsync(10_000)
        vi.useRealTimers()
        await flushPromises()
        expect(router.currentRoute.value.path).toBe("/repos/alpha/sessions/claude/s-past")
        wrapper.unmount()
    })
})
