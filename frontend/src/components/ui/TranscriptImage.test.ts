import {afterEach, expect, it, vi} from "vitest"
import {flushPromises, mount} from "@vue/test-utils"
import TranscriptImage from "./TranscriptImage.vue"

afterEach(() => vi.unstubAllGlobals())

it("loads only when visible and exposes an image control", async () => {
    let visible: IntersectionObserverCallback | undefined
    const observe = vi.fn()
    const disconnect = vi.fn()
    vi.stubGlobal("IntersectionObserver", class {
        constructor(callback: IntersectionObserverCallback) { visible = callback }
        observe = observe
        disconnect = disconnect
    })
    const fetchImage = vi.fn().mockResolvedValue({ok: true, blob: () => Promise.resolve(new Blob(["image"]))})
    vi.stubGlobal("fetch", fetchImage)
    vi.stubGlobal("URL", {createObjectURL: () => "blob:test", revokeObjectURL: vi.fn()})
    const wrapper = mount(TranscriptImage, {props: {url: "/image"}})
    expect(fetchImage).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain("Loading image...")
    visible?.([{isIntersecting: true} as IntersectionObserverEntry], {} as IntersectionObserver)
    await flushPromises()
    expect(fetchImage).toHaveBeenCalledOnce()
    expect(wrapper.find('button[aria-label="Open image full size"]').exists()).toBe(true)
    expect(wrapper.find('img').attributes('src')).toBe('blob:test')
    await wrapper.find('img').trigger('error')
    expect(wrapper.text()).toContain('Image unavailable.')
    wrapper.unmount()
    expect(disconnect).toHaveBeenCalled()
})

it("shows an unavailable message when the image request fails", async () => {
    vi.stubGlobal("IntersectionObserver", undefined)
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ok: false}))
    const wrapper = mount(TranscriptImage, {props: {url: "/missing"}})
    expect(wrapper.text()).toContain("Loading image...")
    await flushPromises()
    expect(wrapper.text()).toContain("Image unavailable.")
    expect(wrapper.find("img").exists()).toBe(false)
    wrapper.unmount()
})
