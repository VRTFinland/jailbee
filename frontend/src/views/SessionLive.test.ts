import {contextMenus} from "../test-data/contextMenus"
import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory} from "vue-router"
import {setToken} from "../api"
import {DASHBOARD, Dashboard, type SocketLike} from "../dashboard"
import {
    PROTOCOL_VERSION,
    type ClientMessage,
    type FollowKey,
    type RenderedEntry,
    type TranscriptView,
} from "../protocol"
import {createAppRouter} from "../router"
import {withDashboardMode} from "../test-http"
import {updateSettings} from "../settings"
import type {SocketHandlers} from "../socket"
import SessionView from "./SessionView.vue"

enableAutoUnmount(afterEach)

const transcript: TranscriptView = {
    session_id: "s-1",
    agent: "claude",
    title: "Fix the login bug",
    last_activity: null,
    models: [],
    offset: 420,
    entries: [{kind: "user", id: "u1", timestamp: null, html: "<p>Fix it</p>", meta: false, label: null, expandable: false}],
}

const answer: RenderedEntry = {
    kind: "assistant",
    id: "a1",
    timestamp: null,
    html: "<p>Working on it</p>",
    model: "claude-opus-5-5",
}

async function mountLive(path: string) {
    setToken("tok")
    const fetchMock = vi.fn().mockImplementation(async () =>
        new Response(JSON.stringify({...transcript, container: "box"}), {
            status: 200,
            headers: {"Content-Type": "application/json"},
        }),
    )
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
    handlers!.onMessage(contextMenus())

    const router = createAppRouter(createMemoryHistory())
    await router.push(path)
    await router.isReady()
    const wrapper = mount(SessionView, {
        global: {plugins: [router], provide: {[DASHBOARD]: dashboard}},
        attachTo: document.body,
    })
    await flushPromises()
    const append = async (key: FollowKey, entries: RenderedEntry[]) => {
        handlers!.onMessage({type: "append", v: PROTOCOL_VERSION, key, entries, offset: 999})
        await flushPromises()
    }
    const burst = async (key: FollowKey, first: RenderedEntry[], second: RenderedEntry[]) => {
        handlers!.onMessage({type: "append", v: PROTOCOL_VERSION, key, entries: first, offset: 700})
        // Deliver another frame after Vue patches the first, before its scroll.
        queueMicrotask(() => {
            handlers!.onMessage({type: "append", v: PROTOCOL_VERSION, key, entries: second, offset: 999})
        })
        await flushPromises()
    }
    const hello = () => handlers!.onMessage({type: "hello", v: PROTOCOL_VERSION, device_name: "boox"})
    return {
        wrapper,
        sent,
        append,
        state: async (agent_state: string | null) => {
            handlers!.onMessage({type: "append", v: PROTOCOL_VERSION, key: sessionKey, entries: [], offset: 420, agent_state})
            await flushPromises()
        },
        burst,
        hello,
        fetchMock,
        connection: (connected: boolean) => handlers!.onConnectionChange?.(connected),
    }
}

const sessionKey: FollowKey = {prefix: "alpha", agent: "claude", session_id: "s-1", subagent_id: null}

function setPageGeometry(scrollHeight: number, scrollY: number) {
    Object.defineProperty(document.documentElement, "scrollHeight", {
        value: scrollHeight,
        configurable: true,
    })
    Object.defineProperty(window, "scrollY", {value: scrollY, configurable: true})
    Object.defineProperty(window, "innerHeight", {value: 800, configurable: true})
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
        if (this.classList.contains("transcript")) return {top: -scrollY, bottom: scrollHeight - scrollY} as DOMRect
        return {top: 0, bottom: 0} as DOMRect
    })
}

beforeEach(() => localStorage.removeItem("jailbee.readingPositions"))

afterEach(() => {
    localStorage.removeItem("jailbee.readingPositions")
    updateSettings({displayProfile: "normal", einkFollow: false, agentContext: 'hidden'})
    document.body.innerHTML = ""
    vi.restoreAllMocks()
})

describe("SessionView live follow", () => {
    it('replaces a queued bubble with the absorbed user message without duplicating it', async () => {
        const {wrapper, append} = await mountLive('/repos/alpha/sessions/claude/s-1')
        const queued: RenderedEntry = {kind: 'queued', id: 'queue:420', timestamp: null, html: '<p>Check the phone too</p>', removed: false}
        await append(sessionKey, [queued])
        expect(wrapper.get('.entry.queued').text()).toContain('queued')
        expect(wrapper.get('.entry.queued').text()).toContain('Check the phone too')
        await append(sessionKey, [
            {...queued, removed: true},
            {kind: 'user', id: 'absorbed:0', timestamp: null, html: queued.html, meta: false, label: null, expandable: false},
        ])
        expect(wrapper.find('.entry.queued').exists()).toBe(false)
        expect(wrapper.findAll('.entry.user').filter(entry => entry.text().includes('Check the phone too'))).toHaveLength(1)
    })
    it('does not count a removed queued bubble as an unseen message', async () => {
        setPageGeometry(5000, 100)
        const {wrapper, append} = await mountLive('/repos/alpha/sessions/claude/s-1')
        const queued: RenderedEntry = {kind: 'queued', id: 'queue:420', timestamp: null, html: '<p>Dropped request</p>', removed: false}
        await append(sessionKey, [queued])
        expect(wrapper.get('.follow-count').text()).toBe('1')
        await append(sessionKey, [{...queued, removed: true}])
        expect(wrapper.find('.follow-count').exists()).toBe(false)
        expect(wrapper.find('.entry.queued').exists()).toBe(false)
    })
    it('holds queue settlement in the e-ink buffer until pending updates are applied', async () => {
        updateSettings({displayProfile: 'eink', einkFollow: false})
        setPageGeometry(5000, 100)
        const {wrapper, append} = await mountLive('/repos/alpha/sessions/claude/s-1')
        const queued: RenderedEntry = {kind: 'queued', id: 'queue:420', timestamp: null, html: '<p>Later request</p>', removed: false}
        await append(sessionKey, [queued])
        expect(wrapper.text()).not.toContain('Later request')
        await wrapper.get('header button[aria-label^="Jump to end"]').trigger('click')
        await flushPromises()
        expect(wrapper.get('.entry.queued').text()).toContain('Later request')
        await append(sessionKey, [{...queued, removed: true}, {kind: 'user', id: 'absorbed:0', timestamp: null, html: queued.html, meta: false, label: null, expandable: false}])
        expect(wrapper.get('.entry.queued').text()).toContain('Later request')
        expect(wrapper.findAll('.entry.user').filter(entry => entry.text().includes('Later request'))).toHaveLength(0)
        await wrapper.get('header button[aria-label^="Jump to end"]').trigger('click')
        await flushPromises()
        expect(wrapper.find('.entry.queued').exists()).toBe(false)
        expect(wrapper.findAll('.entry.user').filter(entry => entry.text().includes('Later request'))).toHaveLength(1)
    })
    it.each([
        ['auto', 218000, 20000, 'Context compacted · auto · 218k → 20k tokens'],
        ['manual', null, null, 'Context compacted · manual'],
        ['auto', 180000, null, 'Context compacted · auto · 180k tokens before'],
    ] as const)('shows a compaction divider (%s)', async (trigger, pre_tokens, post_tokens, label) => {
        const {wrapper, append} = await mountLive('/repos/alpha/sessions/claude/s-1')
        await append(sessionKey, [{kind: 'compaction', id: 'compact', timestamp: null, trigger, pre_tokens, post_tokens}])
        expect(wrapper.get('[role="separator"]').text()).toBe(label)
    })
    it("shows a newly arrived question once while answers are visible", async () => {
        // Count placements, not the frames of a single placement.
        updateSettings({readerSpeed: "off"})
        localStorage.setItem("jailbee.composerExpanded", "1")
        setPageGeometry(5000, 100)
        const scroll = vi.spyOn(window, "scrollTo").mockImplementation(() => {})
        const {wrapper, append} = await mountLive("/repos/alpha/sessions/claude/s-1")
        scroll.mockClear()
        const question: RenderedEntry = {kind: "assistant", id: "q1", timestamp: null, model: "m", html: "<p>❓ <strong>Q1</strong> - <strong>Deploy</strong>: Choose.</p><p>a) Canary</p>", text: "❓ **Q1** - **Deploy**: Choose.\na) Canary"}
        await append(sessionKey, [question])
        expect(wrapper.find(".question-highlight").exists()).toBe(true)
        expect(wrapper.find('header button[aria-label^="Jump to end, following paused"]').exists()).toBe(true)
        expect(scroll).toHaveBeenCalledTimes(1)
        scroll.mockClear()
        await append(sessionKey, [{...question, id: "q1-extra", message_id: "q1", html: "<p>More</p>", text: "More"}])
        expect(scroll).not.toHaveBeenCalled()
        await wrapper.get('[aria-label="Hide composer"]').trigger('click')
        await wrapper.get('[aria-label="Message agent, 1 pending question"]').trigger('click')
        await flushPromises()
        // Reopening explicitly shows the question; the visibility event must not show it twice.
        expect(scroll).toHaveBeenCalledTimes(1)
        scroll.mockClear()
        await append(sessionKey, [{...question, id: "q2", html: "<p>❓ <strong>Q2</strong> - <strong>Owner</strong>: Who?</p>", text: "❓ **Q2** - **Owner**: Who?"}])
        expect(scroll).toHaveBeenCalledTimes(1)
        expect(wrapper.find(".question-highlight").text()).toContain("Owner")
        localStorage.removeItem("jailbee.composerExpanded")
    })
    it("does not scroll again when a new question merges into an edited set", async () => {
        updateSettings({readerSpeed: "off"})
        localStorage.setItem("jailbee.composerExpanded", "1")
        setPageGeometry(5000, 100)
        const scroll = vi.spyOn(window, "scrollTo").mockImplementation(() => {})
        const {wrapper, append, fetchMock} = await mountLive("/repos/alpha/sessions/claude/s-1")
        const question: RenderedEntry = {kind: "assistant", id: "q1", timestamp: null, model: "m", html: "<p>❓ <strong>Q1</strong> - <strong>Deploy</strong>: Choose.</p><p>a) Canary</p>", text: "❓ **Q1** - **Deploy**: Choose.\na) Canary"}
        await append(sessionKey, [question])
        await wrapper.get('input[type="radio"]').setValue()
        scroll.mockClear()
        await append(sessionKey, [{...question, id: "q2", html: "<p>❓ <strong>Q2</strong> - <strong>Owner</strong>: Who?</p>", text: "❓ **Q2** - **Owner**: Who?"}])
        expect(wrapper.get('[aria-label^="Show Q1 in conversation"]').attributes('aria-label')).toContain('earlier')
        expect(scroll).not.toHaveBeenCalled()
        // A corrected transcript removes Q1, leaving the already-seen merged source alone.
        fetchMock.mockImplementation(async () => new Response(JSON.stringify({...transcript, entries: [
            {...question, id: 'q1', html: '<p>Superseded</p>', text: 'Superseded'},
            {...question, id: 'q2', html: '<p>❓ <strong>Q2</strong> - <strong>Owner</strong>: Who?</p>', text: '❓ **Q2** - **Owner**: Who?'},
        ]}), {status: 200, headers: {'Content-Type': 'application/json'}}))
        updateSettings({agentContext: 'collapsed'})
        await flushPromises()
        expect(wrapper.find('[aria-label="Show Q2 in conversation"]').exists()).toBe(true)
        expect(wrapper.find('[aria-label^="Show Q1 in conversation"]').exists()).toBe(false)
        expect(scroll).not.toHaveBeenCalled()
        localStorage.removeItem("jailbee.composerExpanded")
    })
    it("shows the live session state and updates it without transcript entries", async () => {
        const {wrapper, state} = await mountLive("/repos/alpha/sessions/claude/s-1")
        await state("busy")
        expect(wrapper.get('.context-strip [aria-label="working"]').attributes('title')).toContain('working')
        await state("waiting")
        expect(wrapper.get('.context-strip [aria-label="waiting for you"]').attributes('title')).toContain('waiting for you')
        await state(null)
        expect(wrapper.find('.context-strip [aria-label="waiting for you"]').exists()).toBe(false)
    })
    it("announces paused following and exposes the unseen-message badge", async () => {
        setPageGeometry(5000, 100)
        vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
        const {wrapper, append} = await mountLive('/repos/alpha/sessions/claude/s-1')
        expect(wrapper.get('header button[aria-label="Jump to end, following paused"]').attributes('title')).toBe('Jump to end, following paused')
        await append(sessionKey, [answer])
        expect(wrapper.get('header button[aria-label="Jump to end, following paused, 1 new message"]').attributes('data-variant')).toBe('tonal')
        expect(wrapper.get('.follow-count').text()).toBe('1')
        expect(wrapper.get('.follow-count').attributes('aria-hidden')).toBe('true')
        await wrapper.get('header button[aria-label^="Jump to end"]').trigger('click')
        expect(wrapper.find('.follow-count').exists()).toBe(false)
    })
    it("offers a quiet title-bar control that jumps to the end", async () => {
        setPageGeometry(1000, 200)
        vi.spyOn(window, "scrollTo").mockImplementation(() => {})
        const {wrapper} = await mountLive("/repos/alpha/sessions/claude/s-1")
        const button = wrapper.get('header button[aria-label="Jump to end"]')
        expect(button.attributes("data-variant")).toBe("text")
        expect(wrapper.get('button[aria-label^="Jump to end"]').attributes("data-variant")).toBe("text")
    })
    it("sends a message and waits for a new matching transcript entry", async () => {
        transcript.chat = {available: true, code: "available", message: ""}
        const {wrapper, append, fetchMock} = await mountLive("/repos/alpha/sessions/claude/s-1")
        fetchMock.mockImplementation(async (url: string) => new Response(JSON.stringify(
            url.endsWith("/messages") ? {code: "delivered", message: "Pasted"} : transcript,
        ), {status: 200, headers: {"Content-Type": "application/json"}}))
        await wrapper.get("textarea").setValue("**bold**\nnext")
        await wrapper.get('[aria-label="Send message"]').trigger("click")
        await flushPromises()
        expect(wrapper.get('textarea').attributes('readonly')).toBeDefined()
        expect(wrapper.get('button[aria-label="Send message: Waiting for transcript"]').attributes('disabled')).toBeDefined()
        expect(wrapper.get('[role="tooltip"]').text()).toBe('Waiting for transcript')
        await append(sessionKey, [{kind: "user", id: "u2", timestamp: null, html: "<p><strong>bold</strong><br>next</p>", text: "**bold**\nnext", meta: false, label: null, expandable: false}])
        expect(wrapper.get('textarea').attributes('readonly')).toBeUndefined()
        expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('')
        expect(wrapper.text()).not.toContain("Delivered")
        expect(fetchMock.mock.calls.some(call => String(call[0]).endsWith("/messages"))).toBe(true)
        delete transcript.chat
    })
    it("disables messaging when availability is absent", async () => {
        const {wrapper} = await mountLive("/repos/alpha/sessions/claude/s-1")
        expect(wrapper.get("textarea").attributes("disabled")).toBeUndefined()
        expect(wrapper.get('[role="tooltip"]').text()).toBe("Messaging is unavailable.")
    })

    it("disables cached-available Send while disconnected and restores it on reconnect", async () => {
        transcript.chat = {available: true, code: 'available', message: ''}
        try {
            const {wrapper, connection, fetchMock} = await mountLive('/repos/alpha/sessions/claude/s-1')
            await wrapper.get('textarea').setValue('Keep this')
            const send = wrapper.get('[aria-label="Send message"]')
            expect(send.attributes('disabled')).toBeUndefined()
            vi.useFakeTimers()
            connection(false)
            await wrapper.vm.$nextTick()
            await vi.advanceTimersByTimeAsync(999)
            expect(send.attributes('disabled')).toBeUndefined()
            expect(send.attributes('data-variant')).toBe('tonal')
            await vi.advanceTimersByTimeAsync(1)
            await wrapper.vm.$nextTick()
            expect(send.attributes('disabled')).toBeDefined()
            expect(send.attributes('data-variant')).toBe('error')
            expect(wrapper.get('[role="tooltip"]').text()).toBe('Not connected — reconnecting…')
            expect(wrapper.find('.message-field .ui-field-error').exists()).toBe(false)
            await wrapper.get('textarea').trigger('keydown', {key: 'Enter'})
            expect(fetchMock.mock.calls.some(call => String(call[0]).endsWith('/messages'))).toBe(false)
            connection(true)
            await wrapper.vm.$nextTick()
            expect(send.attributes('disabled')).toBeUndefined()
            expect(send.attributes('data-variant')).toBe('tonal')
            connection(false)
            await wrapper.vm.$nextTick()
            await vi.advanceTimersByTimeAsync(500)
            connection(true)
            await wrapper.vm.$nextTick()
            await vi.advanceTimersByTimeAsync(1000)
            expect(send.attributes('data-variant')).toBe('tonal')
        } finally { vi.useRealTimers(); delete transcript.chat }
    })

    it("retains a refused message and shows its reason", async () => {
        transcript.chat = {available: true, code: "available", message: ""}
        const {wrapper, fetchMock} = await mountLive("/repos/alpha/sessions/claude/s-1")
        fetchMock.mockResolvedValue(new Response(JSON.stringify({code: "no_pane", message: "No live pane"}), {status: 200}))
        await wrapper.get("textarea").setValue("Keep this")
        await wrapper.get('[aria-label="Send message"]').trigger("click")
        await flushPromises()
        expect(wrapper.text()).toContain("No live pane")
        expect((wrapper.get("textarea").element as HTMLTextAreaElement).value).toBe("Keep this")
        delete transcript.chat
    })

    it("subscribes from the offset the transcript was read to", async () => {
        const {sent} = await mountLive("/repos/alpha/sessions/claude/s-1")
        expect(sent.filter(message => message.type === "subscribe" || message.type === "unsubscribe")).toEqual([
            {type: "subscribe", v: PROTOCOL_VERSION, key: sessionKey, offset: 420, meta: "hidden"},
        ])
    })

    it("subscribes with the stored Agent context setting", async () => {
        updateSettings({agentContext: "collapsed"})
        try {
            const {sent} = await mountLive("/repos/alpha/sessions/claude/s-1")
            expect(sent.filter(message => message.type === "subscribe" || message.type === "unsubscribe")).toEqual([
                {type: "subscribe", v: PROTOCOL_VERSION, key: sessionKey, offset: 420, meta: "collapsed"},
            ])
        } finally {
            updateSettings({agentContext: "hidden"})
        }
    })

    it("resubscribes with the new mode when Agent context changes", async () => {
        const {sent, fetchMock} = await mountLive("/repos/alpha/sessions/claude/s-1")
        sent.length = 0
        updateSettings({agentContext: "collapsed"})
        try {
            await flushPromises()
            expect(sent.filter(message => message.type === "subscribe" || message.type === "unsubscribe")).toEqual([
                {type: "unsubscribe", v: PROTOCOL_VERSION, key: sessionKey},
                {type: "subscribe", v: PROTOCOL_VERSION, key: sessionKey, offset: 420, meta: "collapsed"},
            ])
            const urls = fetchMock.mock.calls.map((c) => c[0])
            expect(urls.at(-1)).toBe("/api/repos/alpha/sessions/claude/s-1?meta=collapsed")
        } finally {
            updateSettings({agentContext: "hidden"})
        }
    })

    it("an empty append moves the offset a reconnect resubscribes from", async () => {
        const {wrapper, sent, append, hello, connection} = await mountLive("/repos/alpha/sessions/claude/s-1")
        await append(sessionKey, [])
        expect(wrapper.findAll(".entry")).toHaveLength(1)
        sent.length = 0
        connection(false)
        connection(true)
        hello()
        expect(sent.filter(message => message.type === "subscribe" || message.type === "unsubscribe")).toEqual([
            {type: "subscribe", v: PROTOCOL_VERSION, key: sessionKey, offset: 999, meta: "hidden"},
        ])
    })

    it("appends new entries in place", async () => {
        const {wrapper, append} = await mountLive("/repos/alpha/sessions/claude/s-1")
        await append(sessionKey, [answer])
        const answers = wrapper.findAll(".entry.assistant")
        expect(answers).toHaveLength(1)
        expect(answers[0].html()).toContain("Working on it")
        expect(wrapper.findAll(".entry.user")).toHaveLength(1)
    })

    it("lands instantly on open and follows a live burst to its latest end without restarting", async () => {
        updateSettings({readerSpeed: "fast"})
        setPageGeometry(5000, 0)
        let y = 3100
        let bottom = 4000
        Object.defineProperty(window, "scrollY", {get: () => y, configurable: true})
        vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
            return {top: -y, bottom: this.classList.contains("transcript") ? bottom - y : 0} as DOMRect
        })
        vi.spyOn(window, "scrollTo").mockImplementation((_x, top) => { y = top ?? 0 })
        let resize = () => {}
        vi.stubGlobal("ResizeObserver", class {
            constructor(callback: () => void) { this.callback = callback }
            private callback: () => void
            observe(element: Element) { if (element === document.body) resize = this.callback }
            unobserve() {}
            disconnect() {}
        })
        vi.useFakeTimers({toFake: ["requestAnimationFrame", "cancelAnimationFrame", "performance"]})
        try {
            const {wrapper, append} = await mountLive("/repos/alpha/sessions/claude/s-1")
            expect(y).toBe(3200)
            bottom = 4100
            await append(sessionKey, [answer])
            await vi.advanceTimersByTimeAsync(48)
            expect(y).toBeGreaterThan(3200)
            expect(y).toBeLessThan(3300)
            window.dispatchEvent(new Event("scroll"))

            bottom = 4200
            await append(sessionKey, [{...answer, id: "a2"}])
            await vi.advanceTimersByTimeAsync(64)
            bottom = 4300
            resize()
            await vi.advanceTimersByTimeAsync(48)
            expect(y).toBe(3500)
            window.dispatchEvent(new Event("scroll"))
            await flushPromises()
            expect(wrapper.get('header button[aria-label="Jump to end"]').attributes('data-variant')).toBe('text')
            wrapper.unmount()
        } finally {
            vi.useRealTimers()
        }
    })

    it.each(["normal", "eink"] as const)("keeps following a burst across DOM updates (%s)", async (displayProfile) => {
        updateSettings({displayProfile, einkFollow: true})
        setPageGeometry(5000, 0)
        let y = 3200
        Object.defineProperty(window, "scrollY", {get: () => y, configurable: true})
        vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
            const bottom = document.querySelector("#entry-a1") ? 4500 : 4000
            if (this.classList.contains("transcript")) return {top: -y, bottom: bottom - y} as DOMRect
            if (this.classList.contains("page-nav")) return {top: 800, bottom: 800} as DOMRect
            return {top: 0, bottom: 0} as DOMRect
        })
        vi.spyOn(window, "scrollTo").mockImplementation((_x, top) => { y = top ?? 0 })
        const {wrapper, burst} = await mountLive("/repos/alpha/sessions/claude/s-1")
        await burst(sessionKey, [answer], [{...answer, id: "a2"}])
        expect(wrapper.findAll(".entry.assistant")).toHaveLength(2)
        expect(wrapper.find('button[aria-label*="new message"]').exists()).toBe(false)
    })

    it("keeps following when layout growth moves the end without a scroll", async () => {
        setPageGeometry(1000, 200)
        let bottom = 800
        vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
            return {top: 0, bottom: this.classList.contains("transcript") ? bottom : 0} as DOMRect
        })
        const scrollTo = vi.spyOn(window, "scrollTo").mockImplementation(() => {})
        const {append} = await mountLive("/repos/alpha/sessions/claude/s-1")
        bottom = 900
        window.dispatchEvent(new Event("resize"))
        await append(sessionKey, [answer])
        expect(scrollTo).toHaveBeenCalled()
    })

    it("leaves the scroll position alone when the reader was further up", async () => {
        setPageGeometry(5000, 100)
        const scrollTo = vi.spyOn(window, "scrollTo").mockImplementation(() => {})
        const {append} = await mountLive("/repos/alpha/sessions/claude/s-1")
        window.dispatchEvent(new Event("wheel"))
        window.dispatchEvent(new Event("scroll"))
        scrollTo.mockClear()
        await append(sessionKey, [answer])
        expect(scrollTo).not.toHaveBeenCalled()
    })

    it("stops following when later frames of one upward gesture leave the end", async () => {
        setPageGeometry(5000, 0)
        let y = 3400
        Object.defineProperty(window, "scrollY", {get: () => y, configurable: true})
        vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
            return {top: -y, bottom: this.classList.contains("transcript") ? 4000 - y : 0} as DOMRect
        })
        const scrollTo = vi.spyOn(window, "scrollTo").mockImplementation(() => {})
        const {wrapper, append} = await mountLive("/repos/alpha/sessions/claude/s-1")
        scrollTo.mockClear()
        window.dispatchEvent(new Event("wheel"))
        y = 3300 // The first frame still shows the end.
        window.dispatchEvent(new Event("scroll"))
        y = 3000 // Momentum continues without another input event.
        window.dispatchEvent(new Event("scroll"))
        await append(sessionKey, [answer])
        expect(scrollTo).not.toHaveBeenCalled()
        expect(wrapper.get('button[aria-label="Jump to end, following paused, 1 new message"]').attributes("data-variant")).toBe("tonal")
    })

    it("keeps follow through delayed programmatic scroll events while layout grows", async () => {
        setPageGeometry(5000, 0)
        let y = 3400
        let bottom = 4000
        Object.defineProperty(window, "scrollY", {get: () => y, configurable: true})
        vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
            return {top: -y, bottom: this.classList.contains("transcript") ? bottom - y : 0} as DOMRect
        })
        vi.spyOn(window, "scrollTo").mockImplementation((_x, top) => { y = top ?? 0 })
        vi.useFakeTimers({toFake: ["requestAnimationFrame", "cancelAnimationFrame", "performance"]})
        try {
            const {wrapper, append} = await mountLive("/repos/alpha/sessions/claude/s-1")
            // A delayed upward event from the initial placement must not pause
            // follow, even if growth moved the end out of view in the meantime.
            bottom = 4400
            window.dispatchEvent(new Event("scroll"))
            await append(sessionKey, [answer])
            await vi.advanceTimersByTimeAsync(200)
            expect(y).toBe(3600)
            expect(wrapper.find('button[aria-label*="new message"]').exists()).toBe(false)
            wrapper.unmount()
        } finally {
            vi.useRealTimers()
        }
    })

    it.each(['normal', 'eink'] as const)('counts one API message across multiple text blocks and append frames (%s)', async displayProfile => {
        updateSettings({displayProfile})
        setPageGeometry(5000, 100)
        vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
        const {wrapper, append} = await mountLive('/repos/alpha/sessions/claude/s-1')
        await append(sessionKey, [{...answer, id: 'block-1', message_id: 'one-message'}, {...answer, id: 'block-2', message_id: 'one-message'}])
        expect(wrapper.get('.follow-count').text()).toBe('1')
        await append(sessionKey, [{...answer, id: 'block-3', message_id: 'one-message'}])
        expect(wrapper.get('.follow-count').text()).toBe('1')
        await append(sessionKey, [{...answer, id: 'block-4', message_id: 'second-message'}])
        expect(wrapper.get('.follow-count').text()).toBe('2')
    })

    it.each(['normal', 'eink'] as const)('counts only user and assistant messages, not activity entries (%s)', async displayProfile => {
        updateSettings({displayProfile, showThinking: true})
        setPageGeometry(5000, 100)
        vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
        const {wrapper, append} = await mountLive('/repos/alpha/sessions/claude/s-1')
        await append(sessionKey, [
            {kind: 'thinking', id: 'thinking', timestamp: null, redacted: false, model: null},
            {kind: 'tool_call', id: 'call', timestamp: null, call_id: 'call', name: 'Bash', summary: 'Bash', model: null},
            {kind: 'tool_result', id: 'result', timestamp: null, call_id: 'call', html: '', truncated: false, full_length: 0, is_error: false},
        ])
        expect(wrapper.find('.follow-count').exists()).toBe(false)
        await append(sessionKey, [answer, {...transcript.entries[0], id: 'new-user'}])
        expect(wrapper.get('.follow-count').text()).toBe('2')
        expect(wrapper.get('header button[aria-label$="2 new messages"]').attributes('data-variant')).toBe('tonal')
        updateSettings({showThinking: false})
    })

    it("ignores hidden thinking and folded results when choosing unseen entries", async () => {
        setPageGeometry(5000, 100)
        const scrollTo = vi.spyOn(window, "scrollTo").mockImplementation(() => {})
        const {wrapper, append} = await mountLive("/repos/alpha/sessions/claude/s-1")
        const call: RenderedEntry = {kind: "tool_call", id: "c1", timestamp: null, call_id: "c", name: "Bash", summary: "Bash", model: null}
        await append(sessionKey, [call])
        await wrapper.get('button[aria-label^="Jump to end"]').trigger("click")
        Object.defineProperty(window, "scrollY", {value: 50, configurable: true})
        window.dispatchEvent(new Event("wheel"))
        window.dispatchEvent(new Event("scroll"))
        // Prove follow is off through its public effect before testing unseen.
        scrollTo.mockClear()
        await append(sessionKey, [{kind: "thinking", id: "probe", timestamp: null, redacted: true, model: null}])
        expect(scrollTo).not.toHaveBeenCalled()
        await append(sessionKey, [{kind: "thinking", id: "t1", timestamp: null, redacted: true, model: null}, {kind: "tool_result", id: "r1", timestamp: null, call_id: "c", html: "", truncated: false, full_length: 0, is_error: false}])
        expect(wrapper.find('button[aria-label*="new message"]').exists()).toBe(false)
        await append(sessionKey, [answer])
        expect(wrapper.find('button[aria-label*="new message"]').exists()).toBe(true)
    })

    it("turns follow off on scroll up and restores it with a non-answer New messages jump", async () => {
        setPageGeometry(5000, 0)
        let y = 3200
        let bottom = 4000
        Object.defineProperty(window, "scrollY", {get: () => y, configurable: true})
        vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
            if (this.classList.contains("transcript")) return {top: -y, bottom: bottom - y} as DOMRect
            return {top: 0, bottom: 0} as DOMRect
        })
        const scrollTo = vi.spyOn(window, "scrollTo").mockImplementation((_x, top) => {
            y = top ?? 0
            window.dispatchEvent(new Event("scroll"))
        })
        const {wrapper, append} = await mountLive("/repos/alpha/sessions/claude/s-1")
        expect(wrapper.get('button[aria-label^="Jump to end"]').attributes("data-variant")).toBe("text")
        await append(sessionKey, [answer])
        expect(scrollTo).toHaveBeenCalled()
        y = 100
        window.dispatchEvent(new Event("wheel"))
        window.dispatchEvent(new Event("scroll"))
        scrollTo.mockClear()
        bottom = 4500
        await append(sessionKey, [{...transcript.entries[0], id: "u2"}, {...answer, id: "a2"}])
        expect(scrollTo).not.toHaveBeenCalled()
        expect(wrapper.get('button[aria-label^="Jump to end"][aria-label$="2 new messages"]').attributes("data-variant")).toBe("tonal")
        await wrapper.get('button[aria-label^="Jump to end"]').trigger("click")
        expect(y).toBe(3700)
        expect(wrapper.get('button[aria-label^="Jump to end"]').attributes("data-variant")).toBe("text")
        // A subsequent far-away append still follows immediately.
        bottom = 5500
        await append(sessionKey, [{...answer, id: "a3"}])
        expect(y).toBe(4700)
    })

    it("lets a page-turn click interrupt an unfinished automatic follow", async () => {
        updateSettings({displayProfile: "eink", einkFollow: true})
        setPageGeometry(5000, 0)
        let y = 3200
        Object.defineProperty(window, "scrollY", {get: () => y, configurable: true})
        vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
            if (this.classList.contains("transcript")) return {top: -y, bottom: 4000 - y} as DOMRect
            if (this.classList.contains("page-nav")) return {top: 800, bottom: 800} as DOMRect
            return {top: 0, bottom: 0} as DOMRect
        })
        const scrollTo = vi.spyOn(window, "scrollTo").mockImplementation((_x, top) => {
            y = top ?? 0
            window.dispatchEvent(new Event("scroll"))
        })
        const {wrapper, append} = await mountLive("/repos/alpha/sessions/claude/s-1")
        await append(sessionKey, [answer])
        await wrapper.get("button.back").trigger("click")
        scrollTo.mockClear()
        await append(sessionKey, [{...answer, id: "a2"}])
        expect(scrollTo).not.toHaveBeenCalled()
        expect(wrapper.get('button[aria-label="Jump to end, following paused, 1 new message"]').attributes("data-variant")).toBe("tonal")
    })

    it("keeps the connection notice with the session context", async () => {
        const {wrapper, connection} = await mountLive("/repos/alpha/sessions/claude/s-1")
        connection(false)
        await flushPromises()
        expect(wrapper.get(".page > .notice").text()).toBe("Connecting…")
        expect(wrapper.get("header h1").text()).toBe("Fix the login bug")
        connection(true)
        await flushPromises()
        expect(wrapper.find(".page > .notice").exists()).toBe(false)
        wrapper.unmount()
    })

    it("unsubscribes when the view goes away", async () => {
        const {wrapper, sent} = await mountLive("/repos/alpha/sessions/claude/s-1")
        wrapper.unmount()
        expect(sent.at(-1)).toEqual({type: "unsubscribe", v: PROTOCOL_VERSION, key: sessionKey})
    })

    it("follows a subagent's own transcript on the subagent route", async () => {
        const {sent} = await mountLive("/repos/alpha/sessions/claude/s-1/subagents/a1b2c3")
        expect(sent.filter(message => message.type === "subscribe" || message.type === "unsubscribe")).toEqual([
            {
                type: "subscribe",
                v: PROTOCOL_VERSION,
                key: {...sessionKey, subagent_id: "a1b2c3"},
                offset: 420,
                meta: "hidden",
            },
        ])
    })
})

describe("SessionView in the e-ink profile", () => {
    const second: RenderedEntry = {...answer, id: "a2", html: "<p>Done</p>"}

    it("holds live entries back behind a new-messages notice", async () => {
        const scrollTo = vi.spyOn(window, "scrollTo").mockImplementation(() => {})
        setPageGeometry(1000, 200)
        updateSettings({displayProfile: "eink"})
        const {wrapper, append} = await mountLive("/repos/alpha/sessions/claude/s-1")
        scrollTo.mockClear()
        await append(sessionKey, [answer, second])
        expect(wrapper.findAll(".entry.assistant")).toHaveLength(0)
        expect(wrapper.get('button[aria-label^="Jump to end"][aria-label$="2 new messages"]').text()).toBe("")
        expect(scrollTo).not.toHaveBeenCalled()

        await append(sessionKey, [{...answer, id: "a3"}, {kind: "thinking", id: "t2", timestamp: null, redacted: true, model: null}])
        expect(wrapper.get('button[aria-label="Jump to end, 3 new messages"]').text()).toBe("")
    })

    it("keeps offered questions after a held reply", async () => {
        localStorage.setItem("jailbee.composerExpanded", "1")
        vi.spyOn(window, "scrollTo").mockImplementation(() => {})
        setPageGeometry(1000, 200)
        updateSettings({displayProfile: "eink"})
        const {wrapper, append} = await mountLive("/repos/alpha/sessions/claude/s-1")
        const question: RenderedEntry = {kind: "assistant", id: "q1", timestamp: null, model: "m", html: "<p>❓ <strong>Q1</strong> - <strong>Deploy</strong>: Choose.</p>", text: "❓ **Q1** - **Deploy**: Choose.\na) Canary"}
        await append(sessionKey, [question])
        // Showing a held question applies the held entries that contain it.
        expect(wrapper.find(".question-highlight").exists()).toBe(true)
        expect(wrapper.find('[aria-label="Show Q1 in conversation"]').exists()).toBe(true)
        const reply: RenderedEntry = {kind: "user", id: "u2", timestamp: null, html: "<p>Q1: a</p>", text: "Q1: a", meta: false, label: null, expandable: false}
        await append(sessionKey, [reply, {...answer, id: "a9"}])
        // Held, and the reply does not end the questions.
        expect(wrapper.find('button[aria-label$="2 new messages"]').exists()).toBe(true)
        expect(wrapper.findAll(".entry.user")).toHaveLength(1)
        expect(wrapper.find('[aria-label="Answer questions"]').exists()).toBe(true)
        localStorage.removeItem("jailbee.composerExpanded")
    })

    it("renders the held entries only when the notice is tapped", async () => {
        updateSettings({displayProfile: "eink"})
        const {wrapper, append} = await mountLive("/repos/alpha/sessions/claude/s-1")
        await append(sessionKey, [answer])
        await wrapper.get('button[aria-label^="Jump to end"]').trigger("click")
        expect(wrapper.findAll(".entry.assistant")).toHaveLength(1)
        expect(wrapper.find('button[aria-label*="new message"]').exists()).toBe(false)
    })

    it("applies held entries when switching back to the normal profile", async () => {
        updateSettings({displayProfile: "eink"})
        const {wrapper, append} = await mountLive("/repos/alpha/sessions/claude/s-1")
        await append(sessionKey, [answer])
        updateSettings({displayProfile: "normal"})
        await flushPromises()
        expect(wrapper.findAll(".entry.assistant")).toHaveLength(1)
        expect(wrapper.find('button[aria-label*="new message"]').exists()).toBe(false)
    })

    it("has page turns on the subagent route too", async () => {
        updateSettings({displayProfile: "eink"})
        const {wrapper} = await mountLive("/repos/alpha/sessions/claude/s-1/subagents/a1b2c3")
        expect(wrapper.find(".page-indicator").exists()).toBe(false)
        expect(wrapper.find('[aria-label="Next page"]').exists()).toBe(true)
    })

    it("keeps page turns forward when the connection notice makes the header taller", async () => {
        updateSettings({displayProfile: "eink"})
        setPageGeometry(10000, 0)
        let y = 0
        let height = 120
        const observers: ResizeObserverCallback[] = []
        vi.stubGlobal("ResizeObserver", class {
            constructor(callback: ResizeObserverCallback) { observers.push(callback) }
            observe() {}
            disconnect() {}
        })
        Object.defineProperty(window, "scrollY", {get: () => y, configurable: true})
        vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
            if (this.classList.contains("transcript")) return {top: -y, bottom: 9500 - y} as DOMRect
            return this.classList.contains("page-nav")
                ? {top: 712, bottom: 768} as DOMRect
                : {top: 0, bottom: height} as DOMRect
        })
        vi.spyOn(window, "scrollTo").mockImplementation((_x, top) => {
            y = top ?? 0
            window.dispatchEvent(new Event("scroll"))
        })
        const {wrapper, connection} = await mountLive("/repos/alpha/sessions/claude/s-1")
        window.dispatchEvent(new Event("wheel"))
        y = 0
        window.dispatchEvent(new Event("scroll"))
        await new Promise(resolve => requestAnimationFrame(resolve))
        for (let i = 0; i < 5; i++) await wrapper.get("button.forward").trigger("click")
        expect(y).toBe(3400)
        connection(false)
        height = 320
        observers.forEach((notify) => notify([], {} as ResizeObserver))
        await flushPromises()
        await wrapper.get("button.forward").trigger("click")
        expect(y).toBe(3880)
        wrapper.unmount()
    })


})
