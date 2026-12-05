import {enableAutoUnmount, mount} from "@vue/test-utils"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {defineComponent, h, ref} from "vue"
import PageNav from "../components/PageNav.vue"
import {reloadSettings, settings, updateSettings} from "../settings"
import {usePager, type Pager} from "./usePager"

enableAutoUnmount(afterEach)

// Layout is faked: a viewport of 588px leaves 500px per page (88px reserved
// for the composer), and 1750px of content is 4 pages.
const VIEWPORT = 588
const PAGE = 500

function fakeLayout(contentHeight: number, viewport = VIEWPORT, composerExtra = 32) {
    vi.spyOn(window, "innerHeight", "get").mockReturnValue(viewport)
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
        return {top: this.classList.contains("agent-composer") ? viewport - 56 - composerExtra : 0, height: this.classList.contains("agent-composer") ? 56 + composerExtra : 0} as DOMRect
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
        const composer = document.createElement("div")
        composer.className = "agent-composer"
        document.body.append(composer)
    })
    afterEach(() => { document.querySelector(".agent-composer")?.remove(); document.body.style.removeProperty("padding-bottom"); document.documentElement.style.removeProperty("--safe-area-bottom"); document.documentElement.style.removeProperty("zoom"); updateSettings({displayProfile: "normal"}) })

    it.each([
        ["0px", "1", 588], ["20px", "1", 568], ["20px", "1.5", 558], ["42.5px", "0.8", 554], ["28.333333px", "1.2", 554],
    ])("uses the safe area without a composer (inset %s, zoom %s)", (inset, zoom, distance) => {
        document.querySelector(".agent-composer")?.remove()
        document.body.style.paddingBottom = inset
        document.documentElement.style.setProperty("zoom", zoom)
        const scrollTo = fakeLayout(1750)
        updateSettings({displayProfile: "eink", pageStep: 100})
        const wrapper = mount(Harness, {attachTo: document.body})
        const pager = (wrapper.vm as unknown as {pager: Pager}).pager
        pager.next()
        expect(scrollTo).toHaveBeenLastCalledWith(0, distance)
    })

    it.each(["window", "container"] as const)("ignores unrelated scrolls for the %s pager and tracks its own scroll", (mode) => {
        fakeLayout(1750)
        const element = document.createElement("div")
        const unrelated = document.createElement("div")
        document.body.append(element, unrelated)
        Object.defineProperties(element, {clientHeight: {value: 400}, scrollHeight: {value: 1200}})
        vi.spyOn(element, "getBoundingClientRect").mockReturnValue({top: 100, bottom: 500, height: 400} as DOMRect)
        let current: HTMLElement | null = null
        const inset = vi.fn(() => 0)
        const ScrollHarness = defineComponent({
            setup(_, {expose}) {
                const pager = usePager(inset, () => 0, () => 1, () => current)
                expose({pager})
                return () => h(TestNav, {pager})
            },
        })
        const wrapper = mount(ScrollHarness, {attachTo: document.body})
        const pager = (wrapper.vm as unknown as {pager: Pager}).pager
        if (mode === "container") current = element
        inset.mockClear()
        unrelated.dispatchEvent(new Event("scroll"))
        expect(inset).not.toHaveBeenCalled()
        if (mode === "container") {
            element.scrollTop = 500
            element.dispatchEvent(new Event("scroll"))
        } else {
            vi.spyOn(window, "scrollY", "get").mockReturnValue(500)
            document.dispatchEvent(new Event("scroll"))
        }
        expect(inset).toHaveBeenCalled()
        if (mode === "container") expect(pager.page.value).toBe(1)
        wrapper.unmount()
        element.remove()
        unrelated.remove()
    })

    it.each([[0, 600], [100, 520]])("jumps at scale 1.25 with a %ipx header to %ipx without changing window semantics", (inset, destination) => {
        const windowScroll = fakeLayout(3000)
        document.documentElement.style.zoom = "1.25"
        const element = document.createElement("div")
        Object.defineProperties(element, {clientHeight: {value: 400}, scrollHeight: {value: 2000}})
        vi.spyOn(element, "getBoundingClientRect").mockReturnValue({top: 100, bottom: 600, height: 500} as DOMRect)
        element.scrollTop = 200
        const target = {getBoundingClientRect: () => ({top: 600}) as DOMRect} as Element
        const ElementHarness = defineComponent({
            setup(_, {expose}) {
                const pager = usePager(() => inset, () => 0, () => 1, () => element)
                expose({pager})
                return () => h(TestNav, {pager})
            },
        })
        const wrapper = mount(ElementHarness, {attachTo: document.body})
        ;(wrapper.vm as unknown as {pager: Pager}).pager.goToElement(target)
        expect(element.scrollTop).toBe(destination)
        expect(windowScroll).not.toHaveBeenCalled()
        const windowWrapper = mount(Harness, {attachTo: document.body})
        ;(windowWrapper.vm as unknown as {pager: Pager}).pager.goToElement(target)
        expect(windowScroll).toHaveBeenLastCalledWith(0, 600)
        document.documentElement.style.zoom = ""
    })

    it("turns an element instead of the transcript window", () => {
        const windowScroll = fakeLayout(1750)
        updateSettings({displayProfile: "eink", pageStep: 50})
        const element = document.createElement("div")
        Object.defineProperties(element, {clientHeight: {value: 400}, scrollHeight: {value: 1200}})
        vi.spyOn(element, "getBoundingClientRect").mockReturnValue({top: 100, bottom: 500, height: 400} as DOMRect)
        const ElementHarness = defineComponent({
            setup(_, {expose}) {
                const pager = usePager(() => 100, () => 0, () => settings.pageStep / 100, () => element)
                expose({pager})
                return () => h(TestNav, {pager})
            },
        })
        const wrapper = mount(ElementHarness, {attachTo: document.body})
        const pager = (wrapper.vm as unknown as {pager: Pager}).pager
        pager.next()
        expect(element.scrollTop).toBe(150)
        expect(windowScroll).not.toHaveBeenCalled()
    })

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
            return {top: this.classList.contains("agent-composer") ? 700 : 0, height: this.classList.contains("agent-composer") ? 88 : 0} as DOMRect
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

    it("keeps the next turn within readable content after the composer shrinks", async () => {
        const scrollTo = fakeLayout(900, 320, 60)
        let boundary = 204
        vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
            return {top: this.classList.contains("agent-composer") ? boundary : 0, height: this.classList.contains("agent-composer") ? 320 - boundary : 0} as DOMRect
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

    it("replaces a trailing reply anchor when jumping to a question destination", () => {
        const scrollTo = fakeLayout(1750)
        updateSettings({displayProfile: 'eink', pageStep: 75})
        const wrapper = mount(SpacerHarness, {attachTo: document.body})
        const pager = (wrapper.vm as unknown as {pager: Pager}).pager
        pager.goToElement({getBoundingClientRect: () => ({top: 1100}) as DOMRect} as Element)
        pager.goToPosition(600)
        expect(scrollTo).toHaveBeenLastCalledWith(0, 600)
        pager.next()
        expect(scrollTo).toHaveBeenLastCalledWith(0, 750)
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

    it.each([
        [75, [125, 375]], [66, [170, 330]], [50, [250]], [100, []],
    ] as const)("keeps %i%% guides fixed through turns, jumps and manual scrolling", async (pageStep, tops) => {
        const scrollTo = fakeLayout(1750)
        const y = clampScrolls(scrollTo, 1162)
        updateSettings({displayProfile: "eink", pageStep})
        const wrapper = mount(Harness, {attachTo: document.body})
        const pager = (wrapper.vm as unknown as {pager: Pager}).pager
        const guides = () => wrapper.findAll(".page-guide").map(guide => Number.parseFloat((guide.element as HTMLElement).style.top))
        await wrapper.vm.$nextTick()
        expect(guides()).toEqual(tops)
        for (const move of [() => pager.next(), () => pager.prev(), () => pager.end(),
            () => pager.goToElement({getBoundingClientRect: () => ({top: 100}) as DOMRect} as Element),
            () => { scrollTo(0, y() + 10); window.dispatchEvent(new Event("scroll")) }]) {
            move()
            await wrapper.vm.$nextTick()
            expect(guides()).toEqual(tops)
        }
    })

    it("updates guides and page count when a fixed bottom panel resizes without scrolling or resizing the body", async () => {
        const scrollTo = fakeLayout(1750)
        updateSettings({displayProfile: "eink", pageStep: 75})
        const observers: {targets: Set<Element>, notify: ResizeObserverCallback}[] = []
        vi.stubGlobal("ResizeObserver", class {
            targets = new Set<Element>()
            constructor(notify: ResizeObserverCallback) { observers.push({targets: this.targets, notify}) }
            observe(target: Element) { this.targets.add(target) }
            unobserve(target: Element) { this.targets.delete(target) }
            disconnect() { this.targets.clear() }
        })
        const panel = document.querySelector(".agent-composer")!
        let panelHeight = 100
        vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
            if (this === panel) return {top: 588 - panelHeight, height: panelHeight} as DOMRect
            return {top: 0, height: 0} as DOMRect
        })
        const wrapper = mount(Harness, {attachTo: document.body})
        const pager = (wrapper.vm as unknown as {pager: Pager}).pager
        expect(pager.guideTops.value).toEqual([122, 366])
        // Only the fixed panel changes size, not the document body.
        for (const [height, tops, pages] of [[0, [147, 441], 4], [300, [72, 216], 7], [100, [122, 366], 5]] as const) {
            panelHeight = height
            observers.filter(observer => observer.targets.has(panel)).forEach(observer => observer.notify([], {} as ResizeObserver))
            await wrapper.vm.$nextTick()
            expect(pager.guideTops.value).toEqual(tops)
            expect(pager.pageCount.value).toBe(pages)
        }
        expect(scrollTo).not.toHaveBeenCalled()
        wrapper.unmount()
        expect(observers.every(observer => observer.targets.size === 0)).toBe(true)
        panel.remove()
    })

    it("tracks a composer loaded after mount and releases it when removed", async () => {
        fakeLayout(1750)
        updateSettings({displayProfile: "eink", pageStep: 75})
        const observers: {targets: Set<Element>, notify: ResizeObserverCallback}[] = []
        vi.stubGlobal("ResizeObserver", class {
            targets = new Set<Element>()
            constructor(notify: ResizeObserverCallback) { observers.push({targets: this.targets, notify}) }
            observe(target: Element) { this.targets.add(target) }
            unobserve(target: Element) { this.targets.delete(target) }
            disconnect() { this.targets.clear() }
        })
        document.querySelector(".agent-composer")?.remove()
        const loaded = ref(false)
        let panelHeight = 100
        vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
            if (this.classList.contains("agent-composer")) return {top: 588 - panelHeight, height: panelHeight} as DOMRect
            return {top: 0, height: 0} as DOMRect
        })
        const AsyncComposer = defineComponent({
            setup(_, {expose}) {
                const pager = usePager()
                expose({pager})
                return () => h("div", [h(TestNav, {pager}), loaded.value ? h("div", {class: "agent-composer"}) : null])
            },
        })
        const wrapper = mount(AsyncComposer, {attachTo: document.body})
        const pager = (wrapper.vm as unknown as {pager: Pager}).pager
        expect(pager.guideTops.value).toEqual([147, 441])
        loaded.value = true
        await wrapper.vm.$nextTick()
        const panel = wrapper.get(".agent-composer").element
        panelHeight = 300
        observers.filter(observer => observer.targets.has(panel)).forEach(observer => observer.notify([], {} as ResizeObserver))
        expect(pager.guideTops.value).toEqual([72, 216])
        loaded.value = false
        await wrapper.vm.$nextTick()
        expect(observers.every(observer => !observer.targets.has(panel))).toBe(true)
    })

    it.each([
        [499, 75, 374, [186, 435]], [499, 66, 329, [231, 390]],
        [333, 75, 249, [145, 310]], [333, 66, 219, [175, 280]],
    ] as const)("places %ipx readable-area guides one integer %i%% step from the edges", async (height, pageStep, distance, tops) => {
        const scrollTo = fakeLayout(1750, height + 61 + 88)
        updateSettings({displayProfile: "eink", pageStep})
        const Inset = defineComponent({
            setup(_, {expose}) {
                const pager = usePager(() => 61)
                expose({pager})
                return () => h(TestNav, {pager})
            },
        })
        const wrapper = mount(Inset, {attachTo: document.body})
        const pager = (wrapper.vm as unknown as {pager: Pager}).pager
        expect(pager.guideTops.value).toEqual(tops)
        pager.next()
        expect(scrollTo).toHaveBeenLastCalledWith(0, distance)
        pager.prev()
        expect(scrollTo).toHaveBeenLastCalledWith(0, 0)
        await wrapper.vm.$nextTick()
        expect(pager.guideTops.value).toEqual(tops)
    })

    it("merges half-step guides at the readable midpoint even with an odd height and an inset", async () => {
        fakeLayout(1750)
        updateSettings({displayProfile: "eink", pageStep: 50})
        const Inset = defineComponent({
            setup() { const pager = usePager(() => 61); return () => h(TestNav, {pager}) },
        })
        const wrapper = mount(Inset, {attachTo: document.body})
        await wrapper.vm.$nextTick()
        const guides = wrapper.findAll('.page-guide')
        expect(guides).toHaveLength(1)
        expect((guides[0]!.element as HTMLElement).style.top).toBe('280.5px')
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

    it("turns behind a minimized dialog but not an active dialog", () => {
        const scrollTo = fakeLayout(1750)
        updateSettings({displayProfile: "eink", pageStep: 100})
        mount(Harness, {attachTo: document.body})
        const overlay = document.createElement("div")
        overlay.innerHTML = '<div role="dialog" class="ui-dialog-minimized"></div><div role="dialog" data-size="minimized" data-state="closed"></div>'
        document.body.append(overlay)
        window.dispatchEvent(new KeyboardEvent("keydown", {key: "m", cancelable: true}))
        expect(scrollTo).toHaveBeenLastCalledWith(0, PAGE)
        const active = document.createElement("div")
        active.setAttribute("role", "dialog")
        overlay.append(active)
        window.dispatchEvent(new KeyboardEvent("keydown", {key: "m", cancelable: true}))
        expect(scrollTo).toHaveBeenCalledTimes(1)
        overlay.remove()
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
        const composer = document.createElement("div")
        composer.className = "agent-composer"
        document.body.append(composer)
    })
    afterEach(() => { document.querySelector(".agent-composer")?.remove(); document.body.style.removeProperty("padding-bottom"); document.documentElement.style.removeProperty("--safe-area-bottom"); document.documentElement.style.removeProperty("zoom"); updateSettings({displayProfile: "normal"}) })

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

