import {config} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {flushPromises, mount} from "@vue/test-utils"
import {afterEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory} from "vue-router"
import {setToken} from "../api"
import type {TranscriptView} from "../protocol"
import {createAppRouter} from "../router"
import {withDashboardMode} from "../test-http"
import {DASHBOARD} from "../dashboard"
import SessionView from "./SessionView.vue"

function jsonResponse(status: number, body: unknown): Response {
    return new Response(JSON.stringify(body), {
        status,
        headers: {"Content-Type": "application/json"},
    })
}

const parent: TranscriptView = {
    offset: 0,
    session_id: "s-1",
    agent: "claude",
    title: "Fix the login bug",
    last_activity: null,
    models: [],
    entries: [
        {
            kind: "tool_call",
            id: "c1",
            timestamp: null,
            call_id: "toolu_agent",
            name: "Agent",
            summary: "Agent: Review auth",
            model: null,
        },
        {
            kind: "tool_result",
            id: "r1",
            timestamp: null,
            call_id: "toolu_agent",
            html: "<pre>Looks fine</pre>",
            truncated: false,
            full_length: 10,
            is_error: false,
        },
        {
            kind: "subagent",
            id: "r1:agent",
            timestamp: null,
            call_id: "toolu_agent",
            agent_id: "a1b2c3",
            agent_type: "general-purpose",
            description: "Review auth",
        },
    ],
}

const child: TranscriptView = {
    offset: 0,
    session_id: "s-1",
    agent: "claude",
    title: "Review auth",
    last_activity: null,
    models: ["claude-haiku-5"],
    entries: [
        {kind: "user", id: "u1", timestamp: null, html: "<p>Review it.</p>", meta: false, label: null, expandable: false},
        {
            kind: "assistant",
            id: "a1",
            timestamp: null,
            html: "<p>Looks fine.</p>",
            model: "claude-haiku-5",
        },
    ],
}

async function mountAt(path: string, fetchMock: ReturnType<typeof vi.fn<typeof fetch>>) {
    setToken("tok")
    vi.stubGlobal("fetch", withDashboardMode(fetchMock))
    const router = createAppRouter(createMemoryHistory())
    await router.push(path)
    await router.isReady()
    const wrapper = mount(SessionView, {global: {plugins: [router]}, attachTo: document.body})
    await flushPromises()
    return {wrapper, router}
}

afterEach(() => {
    document.body.innerHTML = ""
})

describe("subagent transcripts", () => {
    it("keeps the context strip at the bottom edge although it has no composer", async () => {
        let handler: ((entries: never[], chat: undefined, state: undefined, context: {context_tokens: number, context_window: number | null, context_level: "ok" | "warn" | "high"} | null) => void) | undefined
        const dashboard = {state: {connected: true, view: {repos: []}}, watchDraft: () => () => {}, watchSessionDrafts: () => () => {}, sendDraft: () => true, follow: vi.fn((_key, _offset, _mode, handlers) => { handler = handlers.onAppend; return () => {} })}
        setToken("tok")
        vi.stubGlobal("fetch", withDashboardMode(vi.fn().mockResolvedValue(jsonResponse(200, child))))
        const router = createAppRouter(createMemoryHistory())
        await router.push("/repos/alpha/sessions/claude/s-1/subagents/a1b2c3")
        await router.isReady()
        const wrapper = mount(SessionView, {global: {plugins: [router], provide: {[DASHBOARD as symbol]: dashboard}}, attachTo: document.body})
        await flushPromises()
        expect(wrapper.find(".agent-composer").exists()).toBe(false)
        handler?.([], undefined, undefined, {context_tokens: 100000, context_window: 200000, context_level: "ok"})
        await flushPromises()
        expect(wrapper.get(".agent-strip [role=progressbar]").attributes("aria-valuenow")).toBe("50")
        wrapper.unmount()
    })

    it("lists a subagent under its call, linking to its own route", async () => {
        const {wrapper, router} = await mountAt(
            "/repos/alpha/sessions/claude/s-1",
            vi.fn().mockResolvedValue(jsonResponse(200, parent)),
        )
        const link = wrapper.get("a.subagent-link")
        expect(link.text()).toContain("Review auth")
        await link.trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.name).toBe("subagent")
        expect(router.currentRoute.value.params).toMatchObject({
            prefix: "alpha",
            agent: "claude",
            sessionId: "s-1",
            agentId: "a1b2c3",
        })
    })

    it("fetches and renders the subagent transcript like a session", async () => {
        const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, child))
        const {wrapper} = await mountAt(
            "/repos/alpha/sessions/claude/s-1/subagents/a1b2c3",
            fetchMock,
        )
        expect(fetchMock.mock.calls[0][0]).toBe(
            "/api/repos/alpha/sessions/claude/s-1/subagents/a1b2c3?meta=hidden",
        )
        expect(wrapper.get("h1").text()).toBe("Review auth")
        expect(wrapper.get(".entry.assistant").html()).toContain("<p>Looks fine.</p>")
        expect(wrapper.get(".entry.assistant .model").text()).toBe("claude-haiku-5")
    })

    it("gets the parent breadcrumb from summaries without downloading its transcript", async () => {
        const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
            if (input === "/api/repos/alpha/sessions/claude/s-1/summary") return jsonResponse(200,
                {session_id: "s-1", agent: "claude", title: "Parent title", container: "alpha-1"},
            )
            return jsonResponse(200, child)
        })
        const {wrapper} = await mountAt("/repos/alpha/sessions/claude/s-1/subagents/a1b2c3", fetchMock)
        expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
            "/api/repos/alpha/sessions/claude/s-1/subagents/a1b2c3?meta=hidden",
            "/api/repos/alpha/sessions/claude/s-1/summary",
        ])
        expect(wrapper.get('a[href="/repos/alpha/sessions/claude/s-1"]').text()).toBe("Parent title")
        expect(wrapper.get('nav button[aria-label="JailBee"]').attributes('aria-haspopup')).toBe('dialog')
        expect(wrapper.findAll('nav[aria-label="Breadcrumb"] a').map(link => link.text())).toEqual(["alpha", "alpha-1", "Parent title"])
        expect(wrapper.findAll('nav[aria-label="Breadcrumb"] a').map(link => link.attributes("href"))).toEqual([
            "/repos/alpha", "/containers/alpha-1", "/repos/alpha/sessions/claude/s-1",
        ])
        wrapper.unmount()
    })

    it("shows the subagent metadata in the title tooltip", async () => {
        const {wrapper} = await mountAt(
            "/repos/alpha/sessions/claude/s-1/subagents/a1b2c3",
            vi.fn().mockResolvedValue(jsonResponse(200, child)),
        )
        const tooltip = wrapper.get("h1").attributes("title")
        expect(tooltip).toContain("Agent: claude")
        expect(tooltip).toContain("Models: claude-haiku-5")
        expect(tooltip).toContain("Session ID: s-1")
        wrapper.unmount()
    })

    it("goes back to the parent session", async () => {
        const {wrapper, router} = await mountAt(
            "/repos/alpha/sessions/claude/s-1/subagents/a1b2c3",
            vi.fn().mockResolvedValue(jsonResponse(200, child)),
        )
        await wrapper.get('a[href="/repos/alpha/sessions/claude/s-1"]').trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.name).toBe("session")
        expect(router.currentRoute.value.params.sessionId).toBe("s-1")
    })

    it("says the subagent was not found on a 404", async () => {
        const {wrapper} = await mountAt(
            "/repos/alpha/sessions/claude/s-1/subagents/a1b2c3",
            vi.fn().mockResolvedValue(jsonResponse(404, {detail: "x"})),
        )
        expect(wrapper.text()).toContain("Subagent not found")
    })
})
