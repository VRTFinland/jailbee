import {afterEach, expect, it, vi} from "vitest"
import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils"
import {getByRole} from "@testing-library/dom"
import {createMemoryHistory} from "vue-router"
import SessionView from "./SessionView.vue"
import {createAppRouter} from "../router"
import {setToken} from "../api"
import {withDashboardMode} from "../test-http"

enableAutoUnmount(afterEach)
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })

it("reloads attribution for reused routes and ignores late summaries before reading the same path", async () => {
    setToken("tok")
    const reads: string[] = []
    let resolveSecond!: (response: Response) => void
    let resolveThird!: (response: Response) => void
    let resolveTranscript!: (response: Response) => void
    vi.stubGlobal("fetch", withDashboardMode(vi.fn(async input => {
        const url = String(input)
        if (url.includes("/files/entry")) {
            const path = new URL(url, location.origin).searchParams.get("path")
            if (path === "/") return Response.json({path, kind: "directory", entries: [{name: "same.py", type: "file"}], truncated: false})
            reads.push(url)
            return Response.json({path, kind: "text", size: 1, mtime: 0, lines: ["x"]})
        }
        if (url.endsWith("s-1/summary")) return new Response(JSON.stringify({title: "One", container: "one-c"}))
        if (url.endsWith("s-2/summary")) return new Promise<Response>(resolve => { resolveSecond = resolve })
        if (url.endsWith("s-3/summary")) return new Promise<Response>(resolve => { resolveThird = resolve })
        if (url.includes("/s-2?")) return new Promise<Response>(resolve => { resolveTranscript = resolve })
        return new Response(JSON.stringify({offset: 0, session_id: "s", agent: "claude", title: "Session", last_activity: null, models: [], entries: url.includes("/s-1?") ? [{kind: "assistant", id: "old", timestamp: null, model: null, html: '<a data-container-file="/same.py" data-container="one-c" href="#">Old file</a>'}] : []}))
    })))
    const router = createAppRouter(createMemoryHistory())
    await router.push("/repos/alpha/sessions/claude/s-1?file=/same.py")
    const wrapper = mount(SessionView, {global: {plugins: [router]}, attachTo: document.body})
    await flushPromises()
    expect(reads).toHaveLength(1)
    expect(reads[0]).toContain("/containers/one-c/")
    await router.push("/repos/alpha/sessions/claude/s-2?file=/same.py")
    await flushPromises()
    const oldLink = wrapper.find('[data-container-file="/same.py"]')
    if (oldLink.exists()) await oldLink.trigger("click")
    await flushPromises()
    expect(reads).toHaveLength(1)
    resolveTranscript(new Response(JSON.stringify({offset: 0, session_id: "s-2", agent: "claude", title: "Two", last_activity: null, models: [], entries: []})))
    await flushPromises()
    await router.push("/repos/alpha/sessions/claude/s-3?file=/same.py")
    await flushPromises()
    resolveSecond(new Response(JSON.stringify({title: "Two", container: "two-c"})))
    await flushPromises()
    expect(reads).toHaveLength(1)
    resolveThird(new Response(JSON.stringify({title: "Three", container: "three-c"})))
    await flushPromises()
    expect(reads).toHaveLength(2)
    expect(reads[1]).toContain("/containers/three-c/")
})

it("opens a linked line and replaces a minimized file without reloading the transcript", async () => {
    setToken("tok")
    const view = {offset: 0, session_id: "s-1", agent: "claude", title: "Read files", last_activity: null, models: [], entries: [
        {kind: "assistant", id: "files", timestamp: null, model: null, html: '<a data-container-file="/repo/one.md" data-container="alpha-c" data-line="42-50" href="/#/repos/alpha/sessions/claude/s-1?file=/repo/one.md&line=42-50">One</a> <a data-container-file="/repo/two.md" data-container="alpha-c" href="/#/repos/alpha/sessions/claude/s-1?file=/repo/two.md">Two</a>'},
    ]}
    let transcriptRequests = 0
    vi.stubGlobal("fetch", withDashboardMode(vi.fn(async input => {
        const url = String(input)
        if (url.includes("/files/entry")) return new Response(JSON.stringify({path: new URL(url, "http://test").searchParams.get("path"), kind: "text", size: 5, mtime: 0, lines: ["hello"]}))
        transcriptRequests++
        return new Response(JSON.stringify(view))
    })))
    const router = createAppRouter(createMemoryHistory())
    await router.push("/repos/alpha/sessions/claude/s-1")
    const wrapper = mount(SessionView, {global: {plugins: [router]}, attachTo: document.body})
    await flushPromises()
    const initialRequests = transcriptRequests
    await wrapper.get('[data-container-file="/repo/one.md"]').trigger("click")
    await flushPromises()
    expect(router.currentRoute.value.query.line).toBe("42-50")
    getByRole(document.body, "button", {name: "Minimize dialog"}).click()
    await flushPromises()
    await wrapper.get('[data-container-file="/repo/two.md"]').trigger("click")
    await flushPromises()
    expect(getByRole(document.body, "dialog", {name: "/repo/two.md"}).getAttribute("data-size")).toBe("normal")
    expect(router.currentRoute.value.query.line).toBeUndefined()
    expect(transcriptRequests).toBe(initialRequests)
})
