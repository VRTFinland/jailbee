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
    expect(getByRole(document.body, "dialog", {name: "/repo/two.md"}).getAttribute("aria-modal")).toBe("true")
    expect(router.currentRoute.value.query.line).toBeUndefined()
    expect(transcriptRequests).toBe(initialRequests)
})
