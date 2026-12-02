import {flushPromises, mount} from "@vue/test-utils"
import {expect, it, vi} from "vitest"
import TranscriptMarkdown from "./TranscriptMarkdown.vue"

vi.mock("../api", () => ({getToken: () => "secret"}))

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
