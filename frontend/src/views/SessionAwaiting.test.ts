import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils"
import {afterEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory} from "vue-router"
import {setToken} from "../api"
import {DASHBOARD, Dashboard, type SocketLike} from "../dashboard"
import {PROTOCOL_VERSION, type ClientMessage, type FollowKey, type TranscriptView} from "../protocol"
import {createAppRouter} from "../router"
import {withDashboardMode} from "../test-http"
import type {SocketHandlers} from "../socket"
import SessionView from "./SessionView.vue"

enableAutoUnmount(afterEach)

/** What the server answers for a live session whose agent has not written yet. */
const awaiting: TranscriptView = {
    session_id: "s-new",
    agent: "claude",
    title: "",
    last_activity: null,
    models: [],
    offset: 0,
    start: 0,
    prompts: [],
    entries: [],
    chat: {available: true, code: "available", message: ""},
    awaiting_transcript: true,
}

const emptyView = {seq: 1, gathered_at: "", stale: false, stale_reason: null as string | null, columns: [], repos: [], quota: []}

const key: FollowKey = {prefix: "alpha", agent: "claude", session_id: "s-new", subagent_id: null}

function json(status: number, body: unknown): Response {
    return new Response(JSON.stringify(body), {status, headers: {"Content-Type": "application/json"}})
}

async function mountAwaiting() {
    setToken("tok")
    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
        if (init?.method === "POST" && String(input).endsWith("/messages")) return json(200, {code: "delivered", message: ""})
        if (String(input).endsWith("/summary")) return json(200, {...awaiting, container: "alpha-1", live: true})
        return json(200, awaiting)
    })
    vi.stubGlobal("fetch", withDashboardMode(fetchMock))
    let handlers: SocketHandlers | null = null
    const sent: ClientMessage[] = []
    const dashboard = new Dashboard((h): SocketLike => {
        handlers = h
        return {start() {}, stop() {}, send: (m) => { sent.push(m) }}
    })
    dashboard.start()
    handlers!.onConnectionChange?.(true)
    handlers!.onMessage({type: "hello", v: PROTOCOL_VERSION, device_name: "boox"})
    const router = createAppRouter(createMemoryHistory())
    await router.push("/repos/alpha/sessions/claude/s-new")
    await router.isReady()
    const wrapper = mount(SessionView, {
        global: {plugins: [router], provide: {[DASHBOARD]: dashboard}},
        attachTo: document.body,
    })
    await flushPromises()
    const subscribes = () => sent.filter(m => m.type === "subscribe")
    return {wrapper, fetchMock, dashboard, subscribes, server: () => handlers!}
}

afterEach(() => {
    vi.useRealTimers()
    document.body.innerHTML = ""
    vi.restoreAllMocks()
})

describe("SessionView: a live session without a transcript", () => {
    it("keeps the message and its files while the state is only the last known one, and sends again once it is current", async () => {
        const {wrapper, fetchMock, dashboard} = await mountAwaiting()
        const posts = () => fetchMock.mock.calls.filter(([input, init]) => init?.method === "POST" && String(input).endsWith("/messages")).length
        await wrapper.get("textarea").setValue("Start with the tests")
        dashboard.state.view = {...emptyView, stale: true, stale_reason: "gather failed"}
        const send = () => wrapper.get('[aria-label="Send message"]')
        await vi.waitFor(() => expect(wrapper.text()).toContain("Not up to date: gather failed"), {timeout: 3000})
        await wrapper.get("textarea").trigger("keydown", {key: "Enter"})
        await flushPromises()
        expect(posts()).toBe(0)
        expect(wrapper.get("textarea").element.value).toBe("Start with the tests")
        dashboard.state.view = {...emptyView, stale: false, stale_reason: null}
        await vi.waitFor(() => expect(send().attributes("disabled")).toBeUndefined())
        expect(posts()).toBe(0)
        await send().trigger("click")
        await flushPromises()
        expect(posts()).toBe(1)
    })

    it("opens as an empty live session whose composer sends a message", async () => {
        const {wrapper, fetchMock} = await mountAwaiting()
        expect(wrapper.text()).not.toContain("Session not found.")
        expect(wrapper.text()).toContain("No messages yet.")
        await wrapper.get("textarea").setValue("Start with the tests")
        await vi.waitFor(() => expect(wrapper.get('[aria-label="Send message"]').attributes("disabled")).toBeUndefined())
        await wrapper.get('[aria-label="Send message"]').trigger("click")
        await flushPromises()
        const post = fetchMock.mock.calls.find(([input, init]) => init?.method === "POST" && String(input).endsWith("/messages"))
        expect(String(post?.[0])).toContain("/api/repos/alpha/sessions/claude/s-new/messages")
        expect(post?.[1]?.body).toBe(JSON.stringify({text: "Start with the tests"}))
    })

    it("keeps subscribing until the transcript exists, then renders it without a reload", async () => {
        const {wrapper, fetchMock, subscribes, server} = await mountAwaiting()
        expect(subscribes()).toHaveLength(1)
        const loads = fetchMock.mock.calls.length
        vi.useFakeTimers()
        // No transcript yet: the server refuses the subscription.
        server().onMessage({type: "subscribe_error", v: PROTOCOL_VERSION, key, message: "Unknown session"})
        await vi.advanceTimersByTimeAsync(60_000)
        expect(subscribes().length).toBeGreaterThanOrEqual(2)
        expect(subscribes().at(-1)).toMatchObject({key, offset: 0})
        // The agent wrote its first records; the next subscription follows them.
        server().onMessage({
            type: "append",
            v: PROTOCOL_VERSION,
            key,
            offset: 300,
            entries: [{kind: "user", id: "u1", timestamp: null, html: "<p>Start with the tests</p>", meta: false, label: null, expandable: false}],
        })
        await vi.advanceTimersByTimeAsync(0)
        vi.useRealTimers()
        await flushPromises()
        expect(wrapper.text()).toContain("Start with the tests")
        expect(wrapper.text()).not.toContain("No messages yet.")
        expect(fetchMock.mock.calls.length).toBe(loads)
    })

    it("stops retrying once the view is left", async () => {
        const {wrapper, subscribes, server} = await mountAwaiting()
        vi.useFakeTimers()
        server().onMessage({type: "subscribe_error", v: PROTOCOL_VERSION, key, message: "Unknown session"})
        wrapper.unmount()
        await vi.advanceTimersByTimeAsync(60_000)
        expect(subscribes()).toHaveLength(1)
    })
})
