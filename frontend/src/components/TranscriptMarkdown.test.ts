import {flushPromises, mount} from "@vue/test-utils"
import {expect, it, vi} from "vitest"
import TranscriptMarkdown from "./TranscriptMarkdown.vue"

vi.mock("../api", () => ({getToken: () => "secret"}))

it("copies raw fenced code and excludes mermaid diagrams", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, "clipboard", {configurable: true, value: {writeText}})
    const wrapper = mount(TranscriptMarkdown, {props: {container: "c", html: '<pre><code><span>one</span> &amp; two\n</code></pre><pre data-mermaid>graph TD</pre>'}})
    await flushPromises()
    const buttons = wrapper.findAll('button[aria-label="Copy code"]')
    expect(buttons).toHaveLength(1)
    await buttons[0]!.trigger("click")
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith("one & two\n")
    expect(wrapper.text()).toContain("Copied")
    await new Promise(resolve => setTimeout(resolve, 1600))
    expect(wrapper.text()).not.toContain("Copied")
    wrapper.unmount()
})

it("shows question options on separate lines on initial render", async () => {
    const html = '<p>❓ <strong>Q1</strong> - <strong>Pick</strong>: Choose\na) Alpha\nb) Beta</p>'
    const text = '❓ **Q1** - **Pick**: Choose\na) Alpha\nb) Beta'
    const wrapper = mount(TranscriptMarkdown, {props: {container: 'c', html, text}})
    await flushPromises()
    expect(wrapper.get('[data-question-option="a"]').text()).toBe('a) Alpha')
    expect(wrapper.get('[data-question-option="b"]').text()).toBe('b) Beta')
})

it("loads an inline container image and opens the full-size view", async () => {
    vi.stubGlobal("IntersectionObserver", undefined)
    const fetchMock = vi.fn().mockResolvedValue({ok: true, blob: async () => new Blob(["image"])})
    vi.stubGlobal("fetch", fetchMock)
    vi.stubGlobal("URL", Object.assign(URL, {createObjectURL: vi.fn(() => "blob:test"), revokeObjectURL: vi.fn()}))
    const wrapper = mount(TranscriptMarkdown, {attachTo: document.body, props: {container: "c", html: '<p><img alt="diagram" data-container-image="/tmp/a.png"></p>'}})
    await flushPromises()
    expect(fetchMock.mock.calls[0][0]).toContain("path=%2Ftmp%2Fa.png")
    expect(fetchMock.mock.calls[0][1].headers.Authorization).toBe("Bearer secret")
    await wrapper.get('button[aria-label="Open image full size"]').trigger("click")
    await flushPromises()
    expect(document.body.querySelector('[aria-label="Original size image, scroll to inspect"]')).not.toBeNull()
    wrapper.unmount()
    vi.unstubAllGlobals()
})
