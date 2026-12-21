import {getByRole} from "@testing-library/dom"
import {flushPromises, mount} from "@vue/test-utils"
import {afterEach, describe, expect, it, vi} from "vitest"
import type {RenderedSubagent, RenderedToolCall, RenderedToolResult} from "../protocol"
import ToolCall from "./ToolCall.vue"
import {ref} from "vue"
import type {EntryDetails} from "../composables/useEntryDetails"
import {updateSettings, type DiffPreview} from "../settings"

/** Details that answer the call's input at once, recording what was asked. */
function fakeDetails(fail = false, html = '<div class="highlight"><pre>{"command": "pytest"}</pre></div>'): EntryDetails & {asked: string[]} {
    const content = ref<Record<string, string>>({})
    const failed = ref<Record<string, boolean>>({})
    const asked: string[] = []
    return {
        content, failed, asked, reset() {},
        async load(id: string) {
            asked.push(id)
            if (fail) failed.value[id] = true
            else content.value[id] = html
        },
    }
}

const call: RenderedToolCall = {
    kind: "tool_call",
    id: "r1:0",
    timestamp: null,
    call_id: "toolu_1",
    name: "Bash",
    summary: "Bash: run the tests",
    model: "claude-opus-5-5",
}

const result: RenderedToolResult = {
    kind: "tool_result",
    id: "r2:0",
    timestamp: null,
    call_id: "toolu_1",
    html: '<pre class="tool-output">42 passed</pre>',
    truncated: true,
    full_length: 12000,
    is_error: false,
}

afterEach(() => { vi.unstubAllGlobals(); updateSettings({diffPreview: 10}) })

describe("ToolCall", () => {
    it("describes a tool result image", async () => {
        vi.stubGlobal("IntersectionObserver", undefined)
        vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ok: true, blob: () => Promise.resolve(new Blob(["image"]))}))
        vi.stubGlobal("URL", {createObjectURL: () => "blob:test", revokeObjectURL: vi.fn()})
        const wrapper = mount(ToolCall, {props: {call, result: {...result, images: [{offset: 0, block: 0, media_type: "image/png", size: 1, digest: "abc"}]}, imageUrl: () => "/image"}})
        await wrapper.get("button.tool-summary").trigger("click")
        await flushPromises()
        expect(wrapper.get("img").attributes("alt")).toBe("Tool result image")
        wrapper.unmount()
    })

    it("does not request a result image without an image URL resolver", async () => {
        vi.stubGlobal("IntersectionObserver", undefined)
        const fetchImage = vi.fn()
        vi.stubGlobal("fetch", fetchImage)
        const wrapper = mount(ToolCall, {props: {call, result: {...result, images: [{offset: 0, block: 0, media_type: "image/png", size: 1, digest: "abc"}]}}})
        await wrapper.get("button.tool-summary").trigger("click")
        await flushPromises()
        expect(fetchImage).not.toHaveBeenCalled()
        expect(wrapper.text()).not.toContain("Loading image")
        wrapper.unmount()
    })

    it("keeps a manually opened Bash call open when the diff preview changes", async () => {
        const wrapper = mount(ToolCall, {props: {call, result}})
        const toggle = wrapper.get("button.tool-summary")
        await toggle.trigger("click")
        updateSettings({diffPreview: "collapsed"})
        await flushPromises()
        expect(toggle.attributes("aria-expanded")).toBe("true")
        wrapper.unmount()
    })

    it("is folded to its one-line summary", () => {
        const wrapper = mount(ToolCall, {props: {call, result}})
        const toggle = wrapper.get("button.tool-summary")
        expect(toggle.text()).toContain("Bash: run the tests")
        expect(toggle.attributes("aria-expanded")).toBe("false")
        expect(toggle.find("svg[aria-hidden='true']").exists()).toBe(true)
        expect(wrapper.find(".tool-input").exists()).toBe(false)
        expect(wrapper.text()).not.toContain("42 passed")
    })

    it.each(["Edit", "MultiEdit", "Write"])("opens a %s diff by default and can fold it", async name => {
        const summary = "✎ /work/src/app.py +1 −0"
        const details = fakeDetails(false, '<pre class="tool-diff"><span class="ui-output-heading">/work/src/app.py</span>\n<span class="ui-output-added">+new line</span></pre>')
        const wrapper = mount(ToolCall, {props: {call: {...call, name, summary}, result, details}})
        const toggle = wrapper.get("button.tool-summary")
        expect(toggle.attributes("aria-expanded")).toBe("true")
        await flushPromises()
        expect(details.asked).toEqual([call.id])
        expect(wrapper.get(".tool-diff").text()).toContain("+new line")

        await toggle.trigger("click")
        expect(toggle.attributes("aria-expanded")).toBe("false")
        expect(toggle.text()).toContain(summary)
        expect(wrapper.find(".tool-diff").exists()).toBe(false)
        wrapper.unmount()
    })

    it("loads default-open edits only near the viewport and disconnects on unmount", async () => {
        let notify!: IntersectionObserverCallback
        const observe = vi.fn()
        const disconnect = vi.fn()
        vi.stubGlobal("IntersectionObserver", class {
            constructor(callback: IntersectionObserverCallback) { notify = callback }
            observe = observe
            disconnect = disconnect
        })
        const details = fakeDetails()
        const wrapper = mount(ToolCall, {props: {call: {...call, name: "Edit"}, result, details}})
        await flushPromises()
        expect(wrapper.get("button.tool-summary").attributes("aria-expanded")).toBe("true")
        expect(details.asked).toEqual([])
        expect(observe).toHaveBeenCalledOnce()
        notify([{isIntersecting: true} as IntersectionObserverEntry], {} as IntersectionObserver)
        await flushPromises()
        expect(details.asked).toEqual([call.id])
        wrapper.unmount()
        expect(disconnect).toHaveBeenCalled()
    })

    it("defers hundreds of edits, loads visible calls, and opens an offscreen call immediately", async () => {
        const callbacks: IntersectionObserverCallback[] = []
        vi.stubGlobal("IntersectionObserver", class {
            constructor(callback: IntersectionObserverCallback) { callbacks.push(callback) }
            observe() {}
            disconnect() {}
        })
        const details = fakeDetails()
        const wrappers = Array.from({length: 200}, (_, i) => mount(ToolCall, {props: {call: {...call, id: `edit-${i}`, name: "Edit"}, result, details}}))
        await flushPromises()
        expect(details.asked).toEqual([])
        callbacks[0]!([{isIntersecting: true} as IntersectionObserverEntry], {} as IntersectionObserver)
        await flushPromises()
        expect(details.asked).toEqual(["edit-0"])
        const toggle = wrappers[199]!.get("button.tool-summary")
        await toggle.trigger("click")
        await toggle.trigger("click")
        await flushPromises()
        expect(details.asked).toEqual(["edit-0", "edit-199"])
        wrappers.forEach(wrapper => wrapper.unmount())
    })

    it("defers cache reset offscreen and handles a reused component's new call", async () => {
        let notify!: IntersectionObserverCallback
        vi.stubGlobal("IntersectionObserver", class {
            constructor(callback: IntersectionObserverCallback) { notify = callback }
            observe() {}
            disconnect() {}
        })
        const details = fakeDetails()
        const wrapper = mount(ToolCall, {props: {call: {...call, name: "Edit"}, result, details}})
        notify([{isIntersecting: true} as IntersectionObserverEntry], {} as IntersectionObserver)
        await flushPromises()
        notify([{isIntersecting: false} as IntersectionObserverEntry], {} as IntersectionObserver)
        details.content.value = {}
        await wrapper.setProps({call: {...call, id: "other", name: "Write"}})
        await flushPromises()
        expect(details.asked).toEqual([call.id])
        notify([{isIntersecting: true} as IntersectionObserverEntry], {} as IntersectionObserver)
        await flushPromises()
        expect(details.asked).toEqual([call.id, "other"])
        wrapper.unmount()
    })

    it.each([["Bash", "true"], ["Edit", "false"]])("keeps the manual %s disclosure state when the call is replaced", async (name, expanded) => {
        const initial = {...call, name}
        const wrapper = mount(ToolCall, {props: {call: initial, result}})
        const toggle = wrapper.get("button.tool-summary")
        await toggle.trigger("click")
        expect(toggle.attributes("aria-expanded")).toBe(expanded)

        await wrapper.setProps({call: {...initial}})
        expect(toggle.attributes("aria-expanded")).toBe(expanded)
        wrapper.unmount()
    })

    it("reloads an open edit after the transcript clears its detail cache", async () => {
        const details = fakeDetails(false, '<pre class="tool-diff"><span class="ui-output-added">+new line</span></pre>')
        const wrapper = mount(ToolCall, {props: {call: {...call, name: "Edit"}, result, details}})
        await flushPromises()
        details.content.value = {}
        await flushPromises()
        expect(details.asked).toEqual([call.id, call.id])
        expect(wrapper.get(".tool-diff").text()).toBe("+new line")
        wrapper.unmount()
    })

    it("shows ten diff lines before revealing the remaining lines", async () => {
        const lines = Array.from({length: 42}, (_, i) => `<span class="ui-output-added">+line ${i + 1}</span>`)
        const html = `<pre class="tool-diff"><span class="ui-output-heading"><a href="#file">/work/src/app.py</a></span>\n${lines.join("\n")}</pre>`
        const details = fakeDetails(false, html)
        const wrapper = mount(ToolCall, {props: {call: {...call, name: "Write", summary: "✎ /work/src/app.py +42 −0"}, result, details}})
        await flushPromises()
        const diff = () => wrapper.get(".tool-diff")
        expect(diff().get("a").attributes("href")).toBe("#file")
        expect(diff().findAll(".ui-output-added")).toHaveLength(10)
        expect(diff().text()).toContain("+line 10")
        expect(diff().text()).not.toContain("+line 11")
        const reveal = wrapper.findAll("button").find(button => button.text() === "Show 32 more lines")!
        await reveal.trigger("click")
        expect(diff().findAll(".ui-output-added")).toHaveLength(42)
        expect(diff().text()).toContain("+line 42")
        expect(reveal.attributes("aria-expanded")).toBe("true")
        expect(reveal.text()).toBe("Show less")
        await reveal.trigger("click")
        expect(diff().findAll(".ui-output-added")).toHaveLength(10)
        wrapper.unmount()
    })

    it.each([5, 10, 15, 20, 40] as DiffPreview[])("respects the %s line preference at the boundary", async limit => {
        updateSettings({diffPreview: limit})
        const count = limit as number
        const html = `<pre class="tool-diff"><span class="ui-output-heading">file</span>${Array.from({length: count + 1}, (_, i) => `<span>line ${i + 1}</span>`).join("\n")}</pre>`
        const details = fakeDetails(false, html)
        const wrapper = mount(ToolCall, {props: {call: {...call, name: "Edit"}, result, details}})
        await flushPromises()
        expect(wrapper.get(".tool-diff").element.children).toHaveLength(count + 1)
        expect(getByRole(wrapper.element, "button", {name: "Show 1 more line"})).toBeTruthy()
        expect(wrapper.text()).toContain("Truncated; the full result has 12000 characters")
        wrapper.unmount()
    })

    it.each([9, 10])("does not offer a reveal for %s lines", async count => {
        const html = `<pre class="tool-diff"><span class="ui-output-heading">file</span>${Array.from({length: count}, (_, i) => `<span>line ${i}</span>`).join("\n")}</pre>`
        const wrapper = mount(ToolCall, {props: {call: {...call, name: "Edit"}, result, details: fakeDetails(false, html)}})
        await flushPromises()
        expect(wrapper.get(".tool-diff").element.children).toHaveLength(count + 1)
        expect(wrapper.text()).not.toContain("more lines")
        wrapper.unmount()
    })

    it("shows all lines without a reveal in All mode", async () => {
        updateSettings({diffPreview: "all"})
        const html = `<pre class="tool-diff">${Array.from({length: 42}, (_, i) => `<span>line ${i}</span>`).join("\n")}</pre>`
        const wrapper = mount(ToolCall, {props: {call: {...call, name: "Write"}, result, details: fakeDetails(false, html)}})
        await flushPromises()
        expect(wrapper.get(".tool-diff").element.children).toHaveLength(42)
        expect(wrapper.text()).not.toContain("more lines")
        wrapper.unmount()
    })

    it("keeps collapsed edits lazy and allows manual opening", async () => {
        updateSettings({diffPreview: "collapsed"})
        const details = fakeDetails()
        const wrapper = mount(ToolCall, {props: {call: {...call, name: "Edit"}, result, details}})
        await flushPromises()
        expect(details.asked).toEqual([])
        expect(wrapper.get("button.tool-summary").attributes("aria-expanded")).toBe("false")
        await wrapper.get("button.tool-summary").trigger("click")
        await flushPromises()
        expect(details.asked).toEqual([call.id])
        wrapper.unmount()
    })

    it("is labelled with the description and shows the command beneath it", () => {
        const wrapper = mount(ToolCall, {props: {call: {...call, summary: "Bash  pytest -q", description: "Run the unit tests"}, result}})
        const toggle = wrapper.get("button.tool-summary")
        expect(toggle.get(".disclosure-label").text()).toBe("Run the unit tests")
        expect(toggle.get(".disclosure-detail").text()).toBe("Bash  pytest -q")
    })

    it("is labelled with the command alone without a description", () => {
        const wrapper = mount(ToolCall, {props: {call: {...call, description: null}, result}})
        const toggle = wrapper.get("button.tool-summary")
        expect(toggle.text()).toContain("Bash: run the tests")
        expect(toggle.find(".disclosure-detail").exists()).toBe(false)
    })

    it("fetches the input on first expand and shows it with the truncated result, and folds again", async () => {
        const details = fakeDetails()
        const wrapper = mount(ToolCall, {props: {call, result, details}})
        expect(details.asked).toEqual([])
        await wrapper.get("button.tool-summary").trigger("click")
        await flushPromises()
        expect(details.asked).toEqual(["r1:0"])
        expect(wrapper.get("button.tool-summary").attributes("aria-expanded")).toBe("true")
        expect(wrapper.get(".tool-input").html()).toContain('"command": "pytest"')
        expect(wrapper.get(".tool-result").text()).toContain("42 passed")
        expect(wrapper.get(".tool-result").findAll('button[aria-label="Copy code"]')).toHaveLength(1)
        expect(wrapper.get(".tool-result").text()).toContain("12000")

        await wrapper.get("button.tool-summary").trigger("click")
        expect(wrapper.find(".tool-input").exists()).toBe(false)
    })

    it("says when the input could not be fetched", async () => {
        const wrapper = mount(ToolCall, {props: {call, result, details: fakeDetails(true)}})
        await wrapper.get("button.tool-summary").trigger("click")
        await flushPromises()
        expect(wrapper.find(".tool-input").exists()).toBe(false)
        expect(wrapper.text()).toContain("The input could not be loaded.")
    })

    it("says when the result has not arrived yet", async () => {
        const wrapper = mount(ToolCall, {props: {call, result: null}})
        await wrapper.get("button.tool-summary").trigger("click")
        expect(wrapper.text()).toContain("No result yet")
    })

    it("marks an error result on the folded line", () => {
        const wrapper = mount(ToolCall, {props: {call, result: {...result, is_error: true}}})
        expect(wrapper.get("button.tool-summary").attributes("data-error")).toBe("true")
    })

    it("lists a subagent the call started", () => {
        const sub: RenderedSubagent = {
            kind: "subagent",
            id: "r2:0:agent",
            timestamp: null,
            call_id: "toolu_1",
            agent_id: "a0123456789abcdef",
            agent_type: "general-purpose",
            description: "Review it",
        }
        const wrapper = mount(ToolCall, {props: {call, result, subagents: [sub]}})
        expect(wrapper.get(".tool-subagent").text()).toContain("Review it")
    })
})
