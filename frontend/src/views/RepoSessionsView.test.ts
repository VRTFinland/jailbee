import {config} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {flushPromises, mount} from "@vue/test-utils"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory} from "vue-router"
import {setToken} from "../api"
import {createAppRouter} from "../router"
import {updateSettings} from "../settings"
import {withDashboardMode} from "../test-http"
import {DASHBOARD, Dashboard} from "../dashboard"
import {orchestrationView} from "../test-fixtures"
import type {HostStatus} from "../protocol"
import samples from "../test-data/protocol-samples.json"
import RepoSessionsView from "./RepoSessionsView.vue"

function jsonResponse(status: number, body: unknown): Response {
    return new Response(JSON.stringify(body), {status, headers: {"Content-Type": "application/json"}})
}

const sessions = [
    {live: true, session_id: "s-new", agent: "claude", title: "Fix the login bug",
        last_activity: "2026-11-01T10:05:00Z", models: ["claude-opus-4", "claude-haiku-4"], container: "alpha-1"},
    {live: false, session_id: "s-old", agent: "claude", title: "Claude session", last_activity: null, models: [], container: null},
]

async function mountSessions(fetchMock: ReturnType<typeof vi.fn<typeof fetch>>, repo = "alpha", withHost = false) {
    setToken("tok")
    vi.stubGlobal("fetch", withDashboardMode(fetchMock))
    const router = createAppRouter(createMemoryHistory())
    await router.push(`/repos/${repo}/sessions`)
    await router.isReady()
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    if (withHost) {
        const view = orchestrationView()
        view.host = samples.front_pages.host_bar.host as HostStatus
        dashboard.state.view = view
    }
    const wrapper = mount(RepoSessionsView, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    await flushPromises()
    return {wrapper, router, fetchMock, dashboard}
}

describe("RepoSessionsView", () => {
    beforeEach(() => updateSettings({liveSessionsOnly: false}))
    afterEach(() => { updateSettings({liveSessionsOnly: false}); vi.unstubAllGlobals() })

    it("lists the repository's sessions, also those whose container is gone", async () => {
        const {wrapper, fetchMock} = await mountSessions(vi.fn().mockResolvedValue(jsonResponse(200, {sessions})))
        expect(fetchMock.mock.calls.map(c => String(c[0]))).toContain("/api/repos/alpha/sessions")
        expect(wrapper.get("nav h1, h1").text()).toContain("Session history")
        const rows = wrapper.findAll("li.session")
        expect(rows).toHaveLength(2)
        expect(rows[0].text()).toContain("Fix the login bug")
        expect(rows[0].text()).toContain("claude-opus-4")
        expect(rows[0].get(".container").text()).toBe("alpha-1")
        expect(rows[0].get("time").attributes("datetime")).toBe("2026-11-01T10:05:00Z")
        expect(rows[1].text()).toContain("Claude session")
        expect(rows[1].get(".container").text()).toBe("unattributed")
        wrapper.unmount()
    })

    it("rows link to the transcript", async () => {
        const {wrapper} = await mountSessions(vi.fn().mockResolvedValue(jsonResponse(200, {sessions})))
        const links = wrapper.findAll("li.session a")
        expect(links[0].attributes("href")).toBe("/repos/alpha/sessions/claude/s-new")
        expect(links[0].attributes("aria-label")).toBe("Fix the login bug live claude alpha-1 Nov 1, 2026, 12:05 PM claude-opus-4, claude-haiku-4")
        expect(links[1].attributes("aria-label")).toBe("Claude session claude unattributed")
        wrapper.unmount()
    })

    it("the live-only switch filters, and the saved preference is its default", async () => {
        updateSettings({liveSessionsOnly: true})
        const {wrapper} = await mountSessions(vi.fn().mockResolvedValue(jsonResponse(200, {sessions})))
        expect(wrapper.findAll("li.session")).toHaveLength(1)
        const toggle = wrapper.get('[role="switch"]')
        expect(toggle.attributes("aria-checked")).toBe("true")
        await toggle.trigger("click")
        expect(toggle.attributes("aria-checked")).toBe("false")
        expect(wrapper.findAll("li.session")).toHaveLength(2)
        wrapper.unmount()
    })

    it("offers all sessions when none is live", async () => {
        updateSettings({liveSessionsOnly: true})
        const {wrapper} = await mountSessions(vi.fn().mockResolvedValue(jsonResponse(200, {sessions: [sessions[1]]})))
        expect(wrapper.text()).toContain("No live sessions")
        await wrapper.findAll("button").find(b => b.text() === "Show all sessions")!.trigger("click")
        expect(wrapper.findAll("li.session")).toHaveLength(1)
        wrapper.unmount()
    })

    it("does not say that none is live when a container's agents could not be read", async () => {
        updateSettings({liveSessionsOnly: true})
        const {wrapper, dashboard} = await mountSessions(vi.fn().mockResolvedValue(jsonResponse(200, {sessions: [sessions[1]]})), "alpha", true)
        expect(wrapper.text()).toContain("No live sessions")
        const row = dashboard.state.view!.repos.find(repo => repo.prefix === "alpha")!.containers[0]!
        row.card = {...row.card!, sessions: [], sessions_known: false}
        await flushPromises()
        expect(wrapper.text()).not.toContain("No live sessions")
        expect(wrapper.text()).toContain("Live sessions unknown")
        wrapper.unmount()
    })

    it("says so when there are no sessions", async () => {
        const {wrapper} = await mountSessions(vi.fn().mockResolvedValue(jsonResponse(200, {sessions: []})))
        expect(wrapper.text()).toContain("No sessions")
        wrapper.unmount()
    })

    it("says the repository was not found on a 404", async () => {
        const {wrapper} = await mountSessions(vi.fn().mockResolvedValue(jsonResponse(404, {detail: "x"})))
        expect(wrapper.get(".notice").text()).toContain("Repository not found")
        wrapper.unmount()
    })

    it("ignores a late response after leaving for another repository", async () => {
        let answerAlpha!: (response: Response) => void
        const fetchMock = vi.fn<typeof fetch>(input => {
            if (input === "/api/repos/alpha/sessions") return new Promise<Response>(resolve => { answerAlpha = resolve })
            return Promise.resolve(jsonResponse(200, {sessions: []}))
        })
        const {wrapper, router} = await mountSessions(fetchMock)
        await router.push("/repos/beta/sessions")
        await flushPromises()
        answerAlpha(jsonResponse(200, {sessions}))
        await flushPromises()
        expect(wrapper.findAll("li.session")).toHaveLength(0)
        wrapper.unmount()
    })

    it("breadcrumbs lead back to the repository view", async () => {
        const {wrapper, router} = await mountSessions(vi.fn().mockResolvedValue(jsonResponse(200, {sessions})))
        await wrapper.get('header a[aria-label="alpha"]').trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.name).toBe("repo")
        wrapper.unmount()
    })
})

describe("RepoSessionsView header", () => {
    it("shows the host row", async () => {
        const {wrapper} = await mountSessions(vi.fn().mockResolvedValue(jsonResponse(200, {sessions})), "alpha", true)
        expect(wrapper.find(".host-segment").exists()).toBe(true)
        wrapper.unmount()
    })
})
