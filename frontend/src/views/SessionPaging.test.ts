import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils"
import {getByRole} from "@testing-library/dom"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory} from "vue-router"
import {setToken} from "../api"
import type {RenderedEntry, TranscriptView} from "../protocol"
import {createAppRouter} from "../router"
import {updateSettings} from "../settings"
import {withDashboardMode} from "../test-http"
import SessionView from "./SessionView.vue"

enableAutoUnmount(afterEach)
const originalScrollIntoView = Object.getOwnPropertyDescriptor(Element.prototype, "scrollIntoView")
const BASE = "/api/repos/alpha/sessions/claude/s-1"

function json(body: unknown): Response {
    return new Response(JSON.stringify(body), {status: 200, headers: {"Content-Type": "application/json"}})
}

const user = (id: string, html: string): RenderedEntry => ({kind: "user", id, timestamp: null, html, meta: false, label: null, expandable: false})
const answer = (id: string, html: string): RenderedEntry => ({kind: "assistant", id, timestamp: null, html, model: "m"})

function view(entries: RenderedEntry[], extra: Partial<TranscriptView> = {}): TranscriptView {
    return {offset: 10, session_id: "s-1", agent: "claude", title: "Paged", last_activity: null, models: [], entries, ...extra}
}

const TAIL = view([user("u3", "<p>Third</p>"), answer("a3", "<p>Answer three</p>")], {
    start: 4,
    prompts: [{id: "u1", text: "First"}, {id: "u2", text: "Second"}, {id: "u3", text: "Third"}],
})
const MIDDLE = view([user("u2", "<p>Second</p>"), answer("a2", "<p>Answer two</p>")], {start: 2})
const HEAD = view([user("u1", "<p>First</p>"), answer("a1", "<p>Answer one</p>")], {start: 0})

/** Answers each page by its query, as the server would for TAIL/MIDDLE/HEAD. */
function pagedFetch() {
    return vi.fn<typeof fetch>(async input => {
        const url = new URL(String(input), "http://x")
        const before = url.searchParams.get("before")
        const until = url.searchParams.get("until")
        const limit = url.searchParams.get("limit")
        if (url.pathname.includes("/entries/")) return json({id: decodeURIComponent(url.pathname.split("/").pop()!), html: `<p>detail of ${url.pathname.split("/").pop()}</p>`})
        if (before === null) return json(TAIL)
        if (before === "4" && (until === "u1" || limit === "4")) return json(view([...HEAD.entries, ...MIDDLE.entries], {start: 0}))
        if (before === "4") return json(MIDDLE)
        if (before === "2") return json(HEAD)
        throw new Error(`unexpected ${input}`)
    })
}

async function open(fetchMock: ReturnType<typeof pagedFetch>, path = "/repos/alpha/sessions/claude/s-1") {
    setToken("tok")
    vi.stubGlobal("fetch", withDashboardMode(fetchMock))
    const router = createAppRouter(createMemoryHistory())
    await router.push(path)
    await router.isReady()
    const wrapper = mount(SessionView, {global: {plugins: [router]}, attachTo: document.body})
    await flushPromises()
    return wrapper
}

const requested = (fetchMock: ReturnType<typeof pagedFetch>) => fetchMock.mock.calls.map(call => String(call[0])).filter(url => url.startsWith(BASE))
const entryIds = (wrapper: Awaited<ReturnType<typeof open>>) => wrapper.findAll(".transcript > [id^='entry-']").map(el => el.attributes("id"))

beforeEach(() => {
    document.body.innerHTML = ""
    Element.prototype.scrollIntoView = vi.fn()
    // Read far from the top unless a test scrolls there.
    vi.spyOn(window, "scrollY", "get").mockReturnValue(5000)
})

afterEach(() => {
    updateSettings({displayProfile: "normal", showThinking: false, agentContext: "hidden"})
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
    if (originalScrollIntoView) Object.defineProperty(Element.prototype, "scrollIntoView", originalScrollIntoView)
    else Reflect.deleteProperty(Element.prototype, "scrollIntoView")
})

describe("a session opened at its tail", () => {
    it("loads older entries before the tail on request, in transcript order", async () => {
        const fetchMock = pagedFetch()
        const wrapper = await open(fetchMock)
        expect(entryIds(wrapper)).toEqual(["entry-u3", "entry-a3"])

        await wrapper.get("button.load-older").trigger("click")
        await flushPromises()
        expect(entryIds(wrapper)).toEqual(["entry-u2", "entry-a2", "entry-u3", "entry-a3"])
        expect(requested(fetchMock).at(-1)).toBe(`${BASE}?meta=hidden&before=4`)

        await wrapper.get("button.load-older").trigger("click")
        await flushPromises()
        expect(entryIds(wrapper)).toEqual(["entry-u1", "entry-a1", "entry-u2", "entry-a2", "entry-u3", "entry-a3"])
        expect(wrapper.find("button.load-older").exists()).toBe(false)
    })

    it("loads older entries when the reader scrolls near the top", async () => {
        const fetchMock = pagedFetch()
        const wrapper = await open(fetchMock)
        vi.spyOn(window, "scrollY", "get").mockReturnValue(0)
        window.dispatchEvent(new Event("scroll"))
        await flushPromises()
        expect(requested(fetchMock)).toContain(`${BASE}?meta=hidden&before=4`)
        expect(entryIds(wrapper)[0]).toBe("entry-u2")
    })

    it("lists every prompt for jumping and loads back to one not yet shown", async () => {
        const scrolled: string[] = []
        Element.prototype.scrollIntoView = vi.fn(function (this: Element) { scrolled.push(this.id) })
        const fetchMock = pagedFetch()
        const wrapper = await open(fetchMock)
        window.dispatchEvent(new KeyboardEvent("keydown", {key: "j"}))
        await flushPromises()
        const panel = getByRole(document.body, "dialog", {name: "Quick settings"})
        expect(Array.from(panel.querySelectorAll(".prompt-row"), row => row.textContent)).toEqual(["First", "Second", "Third"])

        getByRole(panel, "button", {name: "First"}).click()
        await flushPromises()
        expect(requested(fetchMock).at(-1)).toBe(`${BASE}?meta=hidden&before=4&until=u1`)
        expect(entryIds(wrapper)[0]).toBe("entry-u1")
        expect(scrolled.at(-1)).toBe("entry-u1")
    })

    it("jumping to the start loads every older entry first", async () => {
        const to = vi.spyOn(window, "scrollTo").mockImplementation(() => {})
        const fetchMock = pagedFetch()
        const wrapper = await open(fetchMock)
        window.dispatchEvent(new KeyboardEvent("keydown", {key: "j"}))
        await flushPromises()
        getByRole(getByRole(document.body, "dialog", {name: "Quick settings"}), "button", {name: "Start"}).click()
        await flushPromises()
        expect(requested(fetchMock).at(-1)).toBe(`${BASE}?meta=hidden&before=4&limit=4`)
        expect(entryIds(wrapper)[0]).toBe("entry-u1")
        expect(to).toHaveBeenLastCalledWith(0, 0)
    })

    it("a deep link to an older entry loads back to it", async () => {
        const scrolled: string[] = []
        Element.prototype.scrollIntoView = vi.fn(function (this: Element) { scrolled.push(this.id) })
        const fetchMock = pagedFetch()
        const wrapper = await open(fetchMock, "/repos/alpha/sessions/claude/s-1#entry-u1")
        expect(requested(fetchMock)).toContain(`${BASE}?meta=hidden&before=4&until=u1`)
        expect(entryIds(wrapper)[0]).toBe("entry-u1")
        expect(scrolled).toContain("entry-u1")
    })
})

describe("details fetched when opened", () => {
    it("fetches thinking text on expand and never for a redacted block", async () => {
        updateSettings({showThinking: true})
        const fetchMock = vi.fn<typeof fetch>(async input => String(input).includes("/entries/")
            ? json({id: "t1", html: "<p>Hmm, auth</p>"})
            : json(view([
                {kind: "thinking", id: "t1", timestamp: null, redacted: false, model: "m"},
                {kind: "thinking", id: "t2", timestamp: null, redacted: true, model: "m"},
            ])))
        const wrapper = await open(fetchMock as ReturnType<typeof pagedFetch>)
        const [thought, redacted] = wrapper.findAll(".entry.thinking")
        expect(thought.text()).not.toContain("Hmm, auth")
        expect(redacted.text()).toContain("(redacted)")
        expect(redacted.find("button").exists()).toBe(false)

        await thought.get("button").trigger("click")
        await flushPromises()
        expect(requested(fetchMock as ReturnType<typeof pagedFetch>)).toContain(`${BASE}/entries/t1`)
        expect(thought.html()).toContain("<p>Hmm, auth</p>")
        expect(requested(fetchMock as ReturnType<typeof pagedFetch>).filter(url => url.includes("/entries/"))).toEqual([`${BASE}/entries/t1`])
    })

    it("fetches a tool call's input when it is expanded", async () => {
        const fetchMock = vi.fn<typeof fetch>(async input => String(input).includes("/entries/")
            ? json({id: "c1", html: '<div class="highlight">{"command": "pytest"}</div>'})
            : json(view([{kind: "tool_call", id: "c1", timestamp: null, call_id: "t", name: "Bash", summary: "Bash: pytest", model: "m"}])))
        const wrapper = await open(fetchMock as ReturnType<typeof pagedFetch>)
        expect(requested(fetchMock as ReturnType<typeof pagedFetch>).some(url => url.includes("/entries/"))).toBe(false)

        await wrapper.get("button.tool-summary").trigger("click")
        await flushPromises()
        expect(requested(fetchMock as ReturnType<typeof pagedFetch>)).toContain(`${BASE}/entries/c1`)
        expect(wrapper.get(".tool-input").html()).toContain('{"command": "pytest"}')
    })
})
