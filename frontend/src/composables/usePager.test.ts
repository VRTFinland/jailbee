import {enableAutoUnmount, mount} from "@vue/test-utils"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {defineComponent, h, ref} from "vue"
import PageNav from "../components/PageNav.vue"
import {reloadSettings, updateSettings} from "../settings"
import {usePager, type Pager} from "./usePager"

enableAutoUnmount(afterEach)

// Layout is faked: a viewport of 588px leaves 500px per page (88px reserved
// for the page-turn bar and the bottom guard), and 1750px of content is 4 pages.
const VIEWPORT = 588
const PAGE = 500

function fakeLayout(contentHeight: number, viewport = VIEWPORT, guardHeight = 32) {
    vi.spyOn(window, "innerHeight", "get").mockReturnValue(viewport)
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
        return {top: this.classList.contains("bottom-guard") ? viewport - 56 - guardHeight : 0} as DOMRect
    })
    vi.spyOn(document.documentElement, "scrollHeight", "get").mockReturnValue(contentHeight)
    // The browser reports back where a jump landed, clamped to the reachable range.
    let y = 0
    vi.spyOn(window, "scrollY", "get").mockImplementation(() => y)
    return vi.spyOn(window, "scrollTo").mockImplementation((_x, top) => {
        y = Math.max(0, Math.min(Number(top ?? 0), contentHeight - viewport))
    })
}

const TestNav = defineComponent({
    props: {pager: {type: Object, required: true}},
    setup(props) {
        const pager = props.pager as Pager
        return () => h("div", [h(PageNav, {pager}), h("span", {class: "page-indicator"}, `${pager.page.value + 1} / ${pager.pageCount.value}`)])
    },
})

const Harness = defineComponent({
    setup(_, {expose}) {
        const pager = usePager()
        expose({pager})
        return () => h(TestNav, {pager})
    },
})

const SpacerHarness = defineComponent({
    setup(_, {expose}) {
        const pager = usePager(() => 0, () => 500)
        expose({pager})
        return () => h(TestNav, {pager})
    },
})

describe("page turns", () => {
    beforeEach(() => {
        vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}))
        reloadSettings()
        const guard = document.createElement("div")
        guard.className = "bottom-guard"
        document.body.append(guard)
    })
    afterEach(() => { document.querySelector(".bottom-guard")?.remove(); updateSettings({displayProfile: "normal"}) })

    it("renders no page controls in the normal profile", () => {
        fakeLayout(1750)
        const wrapper = mount(Harness, {attachTo: document.body})
        expect(wrapper.find(".page-nav").exists()).toBe(false)
        expect(wrapper.find(".tap-zone").exists()).toBe(false)
    })

    it("turns pages without navigation chrome in the e-ink profile", async () => {
        const scrollTo = fakeLayout(1750)
        updateSettings({displayProfile: "eink"})
        const wrapper = mount(Harness, {attachTo: document.body})
        await wrapper.vm.$nextTick()
        expect(wrapper.find("nav[aria-label=Pages]").exists()).toBe(false)

        await wrapper.get("button.forward").trigger("click")
        expect(wrapper.get(".page-indicator").text()).toBe("2 / 4")
        expect(scrollTo).toHaveBeenLastCalledWith(0, PAGE)

        await wrapper.get("button.back").trigger("click")
        expect(wrapper.get(".page-indicator").text()).toBe("1 / 4")
        expect(scrollTo).toHaveBeenLastCalledWith(0, 0)
    })

    it.each([32, 60])("never skips content with a tall sticky header on a short viewport (guard %ipx)", async (guardHeight) => {
        const scrollTo = fakeLayout(900, 320, guardHeight)
        updateSettings({displayProfile: "eink"})
        const ShortViewport = defineComponent({
            setup() {
                const pager = usePager(() => 200)
                return () => h(TestNav, {pager})
            },
        })
        const wrapper = mount(ShortViewport, {attachTo: document.body})
        await wrapper.vm.$nextTick()
        await wrapper.get("button.forward").trigger("click")
        expect(scrollTo).toHaveBeenLastCalledWith(0, guardHeight === 32 ? 32 : 4)
        await wrapper.get("button.forward").trigger("click")
        expect(scrollTo).toHaveBeenLastCalledWith(0, guardHeight === 32 ? 64 : 8)
        wrapper.unmount()
    })

    it("keeps a turned page anchored when the title settles into its sticky position", async () => {
        const scrollTo = fakeLayout(1750)
        const topInset = ref(60)
        let y = 0
        vi.spyOn(window, "scrollY", "get").mockImplementation(() => y)
        scrollTo.mockImplementation((_x, top) => { y = top ?? 0 })
        updateSettings({displayProfile: "eink"})
        const StickyTitle = defineComponent({
            setup() {
                const pager = usePager(() => topInset.value)
                return () => h(TestNav, {pager})
            },
        })
        const wrapper = mount(StickyTitle, {attachTo: document.body})
        await wrapper.vm.$nextTick()
        await wrapper.get("button.forward").trigger("click")
        expect(y).toBe(440)

        // The title's page padding scrolls away before the browser emits scroll.
        topInset.value = 44
        window.dispatchEvent(new Event("scroll"))
        await wrapper.vm.$nextTick()
        expect(wrapper.get(".page-indicator").text()).toBe("2 / 4")
        await wrapper.get("button.forward").trigger("click")
        expect(y).toBe(896)
        window.dispatchEvent(new Event("scroll"))
        await wrapper.get("button.back").trigger("click")
        expect(y).toBe(440)
        window.dispatchEvent(new Event("scroll"))
        await wrapper.get("button.back").trigger("click")
        expect(y).toBe(0)
        topInset.value = 60
        window.dispatchEvent(new Event("scroll"))
        await wrapper.vm.$nextTick()
        expect(wrapper.get(".page-indicator").text()).toBe("1 / 4")
    })

    it("reaches the last page and remeasures a settled title after a viewport resize", async () => {
        const scrollTo = fakeLayout(1750)
        const topInset = ref(60)
        let y = 0
        vi.spyOn(window, "scrollY", "get").mockImplementation(() => y)
        scrollTo.mockImplementation((_x, top) => { y = Math.min(top ?? 0, 1162) })
        updateSettings({displayProfile: "eink"})
        const StickyTitle = defineComponent({
            setup() {
                const pager = usePager(() => topInset.value)
                return () => h(TestNav, {pager})
            },
        })
        const wrapper = mount(StickyTitle, {attachTo: document.body})
        await wrapper.vm.$nextTick()
        await wrapper.get("button.forward").trigger("click")
        topInset.value = 44
        window.dispatchEvent(new Event("scroll"))
        await wrapper.get("button.forward").trigger("click")
        await wrapper.get("button.forward").trigger("click")
        window.dispatchEvent(new Event("scroll"))
        await wrapper.vm.$nextTick()
        expect(y).toBe(1162)
        expect(wrapper.get(".page-indicator").text()).toBe("4 / 4")
        await wrapper.get("button.back").trigger("click")
        expect(y).toBe(706)
        window.dispatchEvent(new Event("scroll"))

        // A wider viewport is a new grid, unlike a header scrolling into place.
        vi.spyOn(window, "innerHeight", "get").mockReturnValue(788)
        vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
            return {top: this.classList.contains("bottom-guard") ? 700 : 0} as DOMRect
        })
        window.dispatchEvent(new Event("resize"))
        await wrapper.vm.$nextTick()
        expect(y).toBe(706)
        expect(wrapper.get(".page-indicator").text()).toBe("2 / 3")
        await wrapper.get("button.back").trigger("click")
        expect(y).toBe(50)
        await wrapper.get("button.back").trigger("click")
        expect(y).toBe(0)
    })

    it("can return to page one after a title shrinks far down a long document", async () => {
        const scrollTo = fakeLayout(20000)
        const topInset = ref(60)
        let y = 0
        vi.spyOn(window, "scrollY", "get").mockImplementation(() => y)
        scrollTo.mockImplementation((_x, top) => { y = top ?? 0 })
        updateSettings({displayProfile: "eink"})
        let pager: Pager
        const StickyTitle = defineComponent({
            setup() {
                pager = usePager(() => topInset.value)
                return () => h(TestNav, {pager})
            },
        })
        const wrapper = mount(StickyTitle, {attachTo: document.body})
        await wrapper.vm.$nextTick()
        pager!.goToElement({getBoundingClientRect: () => ({top: 13200}) as DOMRect} as Element)
        expect(y).toBe(13140)
        topInset.value = 44
        window.dispatchEvent(new Event("scroll"))
        expect(y).toBe(13140)
        // Large reflows may renumber pages, but never move or skip the anchor.
        await wrapper.get("button.forward").trigger("click")
        expect(y).toBe(13596)
        window.dispatchEvent(new Event("scroll"))
        await wrapper.get("button.back").trigger("click")
        expect(y).toBe(13140)
        window.dispatchEvent(new Event("scroll"))
        for (let i = 0; i < 35; i++) {
            await wrapper.get("button.back").trigger("click")
            window.dispatchEvent(new Event("scroll"))
        }
        await wrapper.vm.$nextTick()
        expect(y).toBe(0)
        expect(wrapper.get(".page-indicator").text()).toMatch(/^1 \/ /)
    })

    it("keeps the next turn within readable content after the bottom guard shrinks", async () => {
        const scrollTo = fakeLayout(900, 320, 60)
        let boundary = 204
        vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
            return {top: this.classList.contains("bottom-guard") ? boundary : 0} as DOMRect
        })
        let y = 0
        vi.spyOn(window, "scrollY", "get").mockImplementation(() => y)
        scrollTo.mockImplementation((_x, top) => {
            y = top ?? 0
            window.dispatchEvent(new Event("scroll"))
        })
        updateSettings({displayProfile: "eink"})
        const ShortViewport = defineComponent({
            setup() {
                const pager = usePager(() => 200)
                return () => h(TestNav, {pager})
            },
        })
        const wrapper = mount(ShortViewport, {attachTo: document.body})
        await wrapper.vm.$nextTick()
        for (let i = 0; i < 10; i++) await wrapper.get("button.forward").trigger("click")
        expect(y).toBe(40)
        boundary = 232
        await wrapper.get("button.forward").trigger("click")
        expect(y).toBe(72)
    })

    it.each([
        [100, 500, 4], [90, 450, 4], [75, 375, 5], [66, 330, 5], [50, 250, 6],
    ] as const)("uses %i%% steps without changing the content end", async (pageStep, distance, count) => {
        const scrollTo = fakeLayout(1750)
        updateSettings({displayProfile: "eink", pageStep})
        const wrapper = mount(Harness, {attachTo: document.body})
        const pager = (wrapper.vm as unknown as {pager: Pager}).pager
        expect(pager.pageCount.value).toBe(count)
        pager.next()
        expect(scrollTo).toHaveBeenLastCalledWith(0, distance)
        pager.next()
        expect(scrollTo).toHaveBeenLastCalledWith(0, distance * 2)
        pager.end()
        expect(scrollTo).toHaveBeenLastCalledWith(0, 1162)
        expect(pager.page.value).toBe(count - 1)
        wrapper.unmount()
    })

    it.each([
        [100, 4, 8], [90, 3, 6], [75, 3, 6], [66, 2, 4], [50, 2, 4],
    ] as const)("never skips a 4px landscape readable area at %i%%", async (pageStep, first, second) => {
        const scrollTo = fakeLayout(900, 320, 60)
        updateSettings({displayProfile: "eink", pageStep})
        const Landscape = defineComponent({
            setup() { const pager = usePager(() => 200); return () => h(TestNav, {pager}) },
        })
        const wrapper = mount(Landscape, {attachTo: document.body})
        await wrapper.vm.$nextTick()
        await wrapper.get("button.forward").trigger("click")
        expect(scrollTo).toHaveBeenLastCalledWith(0, first)
        await wrapper.get("button.forward").trigger("click")
        expect(scrollTo).toHaveBeenLastCalledWith(0, second)
        wrapper.unmount()
    })

    it.each([100, 90, 75, 66, 50] as const)("has one page for short content at %i%%", (pageStep) => {
        fakeLayout(300)
        updateSettings({displayProfile: "eink", pageStep})
        const wrapper = mount(Harness, {attachTo: document.body})
        expect((wrapper.vm as unknown as {pager: Pager}).pager.pageCount.value).toBe(1)
        wrapper.unmount()
    })

    it.each([
        [100, 600, 3], [90, 650, 3], [75, 725, 3], [66, 770, 4], [50, 850, 5],
    ] as const)("anchors jumps and the last content page at %i%%", async (pageStep, previous, index) => {
        const scrollTo = fakeLayout(1750)
        updateSettings({displayProfile: "eink", pageStep})
        const wrapper = mount(SpacerHarness, {attachTo: document.body})
        const pager = (wrapper.vm as unknown as {pager: Pager}).pager
        pager.goToElement({getBoundingClientRect: () => ({top: 1100}) as DOMRect} as Element)
        expect(scrollTo).toHaveBeenLastCalledWith(0, 1100)
        expect(pager.page.value).toBe(index)
        pager.prev()
        expect(scrollTo).toHaveBeenLastCalledWith(0, previous)
        pager.end()
        expect(scrollTo).toHaveBeenLastCalledWith(0, 750)
        expect(pager.page.value).toBe(pager.pageCount.value - 1)
        wrapper.unmount()
    })

    it("keeps a single page when a one-pixel step has no scroll range", () => {
        fakeLayout(100, 320, 60)
        updateSettings({displayProfile: "eink", pageStep: 50})
        const Tiny = defineComponent({
            setup(_, {expose}) {
                const pager = usePager(() => 203)
                expose({pager})
                return () => h(TestNav, {pager})
            },
        })
        const wrapper = mount(Tiny, {attachTo: document.body})
        expect((wrapper.vm as unknown as {pager: Pager}).pager.pageCount.value).toBe(1)
    })

    it("updates the page grid immediately when the step changes", () => {
        const scrollTo = fakeLayout(1750)
        updateSettings({displayProfile: "eink"})
        const wrapper = mount(Harness, {attachTo: document.body})
        const pager = (wrapper.vm as unknown as {pager: Pager}).pager
        updateSettings({pageStep: 50})
        expect(pager.pageCount.value).toBe(6)
        pager.next()
        expect(scrollTo).toHaveBeenLastCalledWith(0, 250)
    })

    it("marks the old edge after every overlapping page turn until the next jump or manual scroll", () => {
        const scrollTo = fakeLayout(1750)
        const y = clampScrolls(scrollTo, 1162)
        updateSettings({displayProfile: "eink", pageStep: 75})
        const wrapper = mount(Harness, {attachTo: document.body})
        const pager = (wrapper.vm as unknown as {pager: Pager}).pager
        expect(pager.guideTop.value).toBeNull()
        pager.next()
        expect(y()).toBe(375)
        expect(pager.guideTop.value).toBe(125)
        pager.next()
        expect(y()).toBe(750)
        expect(pager.guideTop.value).toBe(125)
        pager.next()
        expect(pager.guideTop.value).toBe(125)
        window.dispatchEvent(new Event("scroll"))
        expect(pager.guideTop.value).toBeNull()
        pager.prev()
        expect(pager.guideTop.value).not.toBeNull()
        pager.next()
        expect(pager.guideTop.value).not.toBeNull()
        pager.end()
        expect(pager.guideTop.value).toBeNull()
    })

    it("keeps the guide through its own delayed scroll event and clears it on a jump", () => {
        const scrollTo = fakeLayout(1750)
        let y = 0
        vi.spyOn(window, "scrollY", "get").mockImplementation(() => y)
        scrollTo.mockImplementation((_x, top) => { y = top ?? 0 })
        updateSettings({displayProfile: "eink", pageStep: 75})
        const wrapper = mount(Harness, {attachTo: document.body})
        const pager = (wrapper.vm as unknown as {pager: Pager}).pager
        pager.next()
        expect(pager.guideTop.value).toBe(125)
        window.dispatchEvent(new Event("scroll"))
        expect(pager.guideTop.value).toBe(125)
        pager.goToElement({getBoundingClientRect: () => ({top: 100}) as DOMRect} as Element)
        expect(pager.guideTop.value).toBeNull()
    })

    it("draws no guide for a full-height turn", () => {
        clampScrolls(fakeLayout(1750), 1162)
        updateSettings({displayProfile: "eink"})
        const wrapper = mount(Harness, {attachTo: document.body})
        const pager = (wrapper.vm as unknown as {pager: Pager}).pager
        pager.next()
        expect(pager.guideTop.value).toBeNull()
    })

    it.each(["m", "PageDown"])("turns forward with %s without native scrolling", (key) => {
        const scrollTo = fakeLayout(1750)
        updateSettings({displayProfile: "eink", pageStep: 75})
        mount(Harness, {attachTo: document.body})
        const event = new KeyboardEvent("keydown", {key, cancelable: true})
        window.dispatchEvent(event)
        expect(scrollTo).toHaveBeenLastCalledWith(0, 375)
        expect(event.defaultPrevented).toBe(true)
        const back = new KeyboardEvent("keydown", {key: key === "m" ? "n" : "PageUp", cancelable: true})
        window.dispatchEvent(back)
        expect(scrollTo).toHaveBeenLastCalledWith(0, 0)
        expect(back.defaultPrevented).toBe(true)
    })

    it("turns pages with m and n while an answer radio has focus", async () => {
        const scrollTo = fakeLayout(1750)
        updateSettings({displayProfile: "eink", pageStep: 100})
        const wrapper = mount(Harness, {attachTo: document.body})
        const radio = document.createElement("input")
        radio.type = "radio"
        document.body.append(radio)
        radio.focus()
        expect(document.activeElement).toBe(radio)
        radio.dispatchEvent(new KeyboardEvent("keydown", {key: "m", bubbles: true, cancelable: true}))
        await wrapper.vm.$nextTick()
        expect(wrapper.get('.page-indicator').text()).toBe('2 / 4')
        expect(scrollTo).toHaveBeenLastCalledWith(0, PAGE)
        radio.dispatchEvent(new KeyboardEvent("keydown", {key: "n", bubbles: true, cancelable: true}))
        await wrapper.vm.$nextTick()
        expect(wrapper.get('.page-indicator').text()).toBe('1 / 4')
        expect(scrollTo).toHaveBeenLastCalledWith(0, 0)
        radio.remove()
    })

    it("leaves normal scrolling, form controls and open overlays to their own keys", () => {
        const scrollTo = fakeLayout(1750)
        mount(Harness, {attachTo: document.body})
        window.dispatchEvent(new KeyboardEvent("keydown", {key: "m"}))
        expect(scrollTo).not.toHaveBeenCalled()
        updateSettings({displayProfile: "eink"})
        const input = document.createElement("input")
        document.body.appendChild(input)
        input.dispatchEvent(new KeyboardEvent("keydown", {key: "m", bubbles: true}))
        const dialog = document.createElement("div")
        dialog.setAttribute("role", "dialog")
        document.body.appendChild(dialog)
        window.dispatchEvent(new KeyboardEvent("keydown", {key: "m"}))
        expect(scrollTo).not.toHaveBeenCalled()
        input.remove()
        dialog.remove()
    })

    it("stops at the first and last page", async () => {
        fakeLayout(1750)
        updateSettings({displayProfile: "eink"})
        const wrapper = mount(Harness, {attachTo: document.body})
        for (let i = 0; i < 6; i++) await wrapper.get("button.forward").trigger("click")
        expect(wrapper.get(".page-indicator").text()).toBe("4 / 4")
    })

    it("jumps to the last content page without the trailing answer spacer", async () => {
        const scrollTo = fakeLayout(2250)
        updateSettings({displayProfile: "eink"})
        const wrapper = mount(SpacerHarness, {attachTo: document.body})
        const pager = (wrapper.vm as unknown as {pager: Pager}).pager
        pager.end()
        await wrapper.vm.$nextTick()
        expect(scrollTo).toHaveBeenLastCalledWith(0, 1250)
    })

    it("turns pages from the edge tap zones", async () => {
        fakeLayout(1750)
        updateSettings({displayProfile: "eink"})
        const wrapper = mount(Harness, {attachTo: document.body})
        await wrapper.get(".tap-zone.forward").trigger("click")
        expect(wrapper.get(".page-indicator").text()).toBe("2 / 4")
        await wrapper.get(".tap-zone.back").trigger("click")
        expect(wrapper.get(".page-indicator").text()).toBe("1 / 4")
    })

    it("keeps Next enabled after a manual scroll that has not reached the bottom", async () => {
        // 1388px of content in a 588px viewport: the last reachable scroll is 800px (1.6 pages).
        fakeLayout(1388)
        updateSettings({displayProfile: "eink"})
        const wrapper = mount(Harness, {attachTo: document.body})
        vi.spyOn(window, "scrollY", "get").mockReturnValue(750)
        window.dispatchEvent(new Event("scroll"))
        await wrapper.vm.$nextTick()
        expect(wrapper.get(".page-indicator").text()).toBe("2 / 3")
    })

    it("steps a full page from where a partial keyboard scroll left the view", async () => {
        const scrollTo = fakeLayout(1750)
        updateSettings({displayProfile: "eink"})
        const wrapper = mount(Harness, {attachTo: document.body})
        vi.spyOn(window, "scrollY", "get").mockReturnValue(300)
        window.dispatchEvent(new Event("scroll"))
        await wrapper.vm.$nextTick()
        expect(wrapper.get(".page-indicator").text()).toBe("1 / 4")
        await wrapper.get("button.forward").trigger("click")
        expect(scrollTo).toHaveBeenLastCalledWith(0, 800)
    })

    it("keeps page turns advancing when the browser rounds fractional scroll offsets", async () => {
        const scrollTo = fakeLayout(1750, 588.4)
        let y = 0
        vi.spyOn(window, "scrollY", "get").mockImplementation(() => y)
        scrollTo.mockImplementation((_x, top) => {
            y = Math.round(top ?? 0)
            window.dispatchEvent(new Event("scroll"))
        })
        updateSettings({displayProfile: "eink"})
        const wrapper = mount(Harness, {attachTo: document.body})
        await wrapper.vm.$nextTick()
        await wrapper.get("button.forward").trigger("click")
        await wrapper.get("button.forward").trigger("click")
        expect(y).toBe(1000)
        expect(wrapper.get(".page-indicator").text()).toBe("3 / 4")
    })

    it("ends page turns where the content does, before trailing blank space", async () => {
        // 1750px document whose last 500px are a spacer: the content ends at 1250px,
        // readable once scrolled to 1250 - 500 = 750px.
        const scrollTo = fakeLayout(1750)
        updateSettings({displayProfile: "eink"})
        const wrapper = mount(SpacerHarness, {attachTo: document.body})
        await wrapper.vm.$nextTick()
        expect(wrapper.get(".page-indicator").text()).toBe("1 / 3")
        await wrapper.get("button.forward").trigger("click")
        await wrapper.get("button.forward").trigger("click")
        expect(scrollTo).toHaveBeenLastCalledWith(0, 750)
        expect(wrapper.get(".page-indicator").text()).toBe("3 / 3")
    })

    it("still jumps into trailing blank space to start a page at an element", async () => {
        const scrollTo = fakeLayout(1750)
        updateSettings({displayProfile: "eink"})
        const wrapper = mount(SpacerHarness, {attachTo: document.body})
        await wrapper.vm.$nextTick()
        const el = {getBoundingClientRect: () => ({top: 1100}) as DOMRect} as Element
        ;(wrapper.vm as unknown as {pager: Pager}).pager.goToElement(el)
        await wrapper.vm.$nextTick()
        expect(scrollTo).toHaveBeenLastCalledWith(0, 1100)
        expect(wrapper.get(".page-indicator").text()).toBe("4 / 4")
        await wrapper.get("button.back").trigger("click")
        expect(scrollTo).toHaveBeenLastCalledWith(0, 600)
    })

    // The browser clamps a scroll to the reachable range and reports it back.
    function clampScrolls(scrollTo: ReturnType<typeof fakeLayout>, maxScroll: number) {
        let y = 0
        vi.spyOn(window, "scrollY", "get").mockImplementation(() => y)
        scrollTo.mockImplementation((_x, top) => {
            y = Math.min(top ?? 0, maxScroll)
            window.dispatchEvent(new Event("scroll"))
        })
        return () => y
    }

    it("ends page turns at the reachable bottom without trailing space", async () => {
        // 1550px of content in a 588px viewport: the browser stops at 962px, short
        // of where the content's end would meet the bar (1050px).
        const y = clampScrolls(fakeLayout(1550), 1550 - VIEWPORT)
        updateSettings({displayProfile: "eink"})
        const wrapper = mount(Harness, {attachTo: document.body})
        await wrapper.vm.$nextTick()
        expect(wrapper.get(".page-indicator").text()).toBe("1 / 3")
        for (let i = 0; i < 2; i++) await wrapper.get("button.forward").trigger("click")
        expect(y()).toBe(962)
        expect(wrapper.get(".page-indicator").text()).toBe("3 / 3")
    })

    it("counts a fractional real bottom as the last page", async () => {
        // The computed bottom is 1162px; a fractional viewport stops the browser at 1161.5px.
        const y = clampScrolls(fakeLayout(1750), 1161.5)
        updateSettings({displayProfile: "eink"})
        const wrapper = mount(Harness, {attachTo: document.body})
        await wrapper.vm.$nextTick()
        for (let i = 0; i < 3; i++) await wrapper.get("button.forward").trigger("click")
        expect(y()).toBe(1161.5)
        expect(wrapper.get(".page-indicator").text()).toBe("4 / 4")
    })

    it("adds no extra page for content ending under a pixel past a page boundary", async () => {
        // The bar's top is at 500.6px, so pages are 500px; the content (2001px
        // document, 500px spacer) is readable from 1000.4px: still three pages.
        const scrollTo = fakeLayout(2001, 588.6)
        clampScrolls(scrollTo, 2001 - 588.6)
        updateSettings({displayProfile: "eink"})
        const wrapper = mount(SpacerHarness, {attachTo: document.body})
        await wrapper.vm.$nextTick()
        expect(wrapper.get(".page-indicator").text()).toBe("1 / 3")
        for (let i = 0; i < 2; i++) await wrapper.get("button.forward").trigger("click")
        expect(wrapper.get(".page-indicator").text()).toBe("3 / 3")
    })

    it.each(["PageDown", "PageUp"])("turns pages on %s with only the e-ink theme chosen", (key) => {
        const scrollTo = fakeLayout(1750)
        updateSettings({displayProfile: "normal", theme: "eink"})
        mount(Harness, {attachTo: document.body})
        const event = new KeyboardEvent("keydown", {key, cancelable: true})
        window.dispatchEvent(event)
        expect(event.defaultPrevented).toBe(true)
        expect(scrollTo).toHaveBeenCalled()
    })

    it("follows the scroll position, e.g. after a keyboard or system scroll", async () => {
        fakeLayout(1750)
        updateSettings({displayProfile: "eink"})
        const wrapper = mount(Harness, {attachTo: document.body})
        vi.spyOn(window, "scrollY", "get").mockReturnValue(PAGE * 2)
        window.dispatchEvent(new Event("scroll"))
        await wrapper.vm.$nextTick()
        expect(wrapper.get(".page-indicator").text()).toBe("3 / 4")
    })
})

describe("e-ink pager: guide, symmetric steps and the readable bottom", () => {
    beforeEach(() => {
        vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}))
        reloadSettings()
        const guard = document.createElement("div")
        guard.className = "bottom-guard"
        document.body.append(guard)
    })
    afterEach(() => { document.querySelector(".bottom-guard")?.remove(); updateSettings({displayProfile: "normal"}) })

    // 1750px of content: reachable scroll 1162, 500px readable area.
    function setup(pageStep: 50 | 66 | 75 | 90 | 100) {
        const scrollTo = fakeLayout(1750)
        let y = 0
        vi.spyOn(window, "scrollY", "get").mockImplementation(() => y)
        scrollTo.mockImplementation((_x, top) => {
            y = Math.max(0, Math.min(top ?? 0, 1162))
        })
        updateSettings({displayProfile: "eink", pageStep})
        const wrapper = mount(Harness, {attachTo: document.body})
        const pager = (wrapper.vm as unknown as {pager: Pager}).pager
        return {pager, scrollTo, y: () => y, scrollBy: (to: number) => { y = to; window.dispatchEvent(new Event("scroll")) }}
    }

    it("draws the guide where the old top edge now is after a partial page up", () => {
        const {pager, y} = setup(75)
        pager.end()
        expect(y()).toBe(1162)
        pager.prev()
        expect(y()).toBe(787)
        expect(pager.guideTop.value).toBe(375)
        // The guide stays fixed through the turn's own scroll event, until the next scroll.
        window.dispatchEvent(new Event("scroll"))
        expect(pager.guideTop.value).toBe(375)
    })

    it("draws the guide where the old bottom edge now is after a partial page down", () => {
        const {pager} = setup(75)
        pager.next()
        expect(pager.guideTop.value).toBe(125)
    })

    it("draws no guide after a full-height page up", () => {
        const {pager} = setup(100)
        pager.end()
        pager.prev()
        expect(pager.guideTop.value).toBeNull()
    })

    it.each([50, 66, 75, 90, 100] as const)("moves page up and page down by the same amount at a %i%% step", (step) => {
        const {pager, y, scrollBy} = setup(step)
        const amount = Math.floor(500 * step / 100)
        // An off-grid start, as after a manual scroll or a jump to the end.
        scrollBy(301)
        pager.next()
        expect(y()).toBe(301 + amount)
        pager.prev()
        expect(y()).toBe(301)
        pager.end()
        pager.prev()
        expect(y()).toBe(1162 - amount)
        pager.prev()
        expect(y()).toBe(1162 - 2 * amount)
    })

    it("ends exactly at the readable bottom when a jump left the grid one pixel short", () => {
        const {pager, y} = setup(75)
        // An anchor 36px down puts the grid shift at 339: the last grid line is 1161, not 1162.
        pager.goToElement({getBoundingClientRect: () => ({top: 36}) as DOMRect} as Element)
        pager.end()
        expect(y()).toBe(1162)
    })
})

