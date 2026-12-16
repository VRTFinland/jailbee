import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {enableAutoUnmount, mount, flushPromises} from "@vue/test-utils"
import {defineComponent, h} from "vue"
import {createMemoryHistory, createRouter} from "vue-router"
import {Dashboard, DASHBOARD} from "../dashboard"
import {container, repoGroup, snapshotOf} from "../test-builders"
import {settings, updateSettings} from "../settings"
import SessionContainerCard from "./SessionContainerCard.vue"

enableAutoUnmount(afterEach)

const REM = 16
let viewport = 1600
let pageRight = 900
let resizeCallbacks: (() => void)[] = []

beforeEach(() => {
    viewport = 1600
    pageRight = 900
    resizeCallbacks = []
    updateSettings({sessionContainerCard: true, contentWidth: 100})
    Object.defineProperty(document.documentElement, "clientWidth", {configurable: true, get: () => viewport})
    vi.stubGlobal("ResizeObserver", class {
        constructor(callback: () => void) { resizeCallbacks.push(callback) }
        observe() {}
        disconnect() {}
    })
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(() => ({right: pageRight, left: 0, width: pageRight, top: 0, bottom: 0, height: 0, x: 0, y: 0, toJSON() {}}))
})

function dashboardWith(...names: string[]): Dashboard {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.view = snapshotOf([repoGroup("alpha", ...names.map(name => container(name)))]).view
    return dashboard
}

async function mountCard(containerName: string | null = "alpha-1", dashboard: Dashboard | null = dashboardWith("alpha-1")) {
    const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", name: "front", component: {template: "<div/>"}}, {path: "/c/:name", name: "container", component: {template: "<div/>"}}, {path: "/:p(.*)*", component: {template: "<div/>"}}]})
    const Host = defineComponent({render: () => h("div", {class: "page"}, [h(SessionContainerCard, {container: containerName})])})
    const wrapper = mount(Host, {attachTo: document.body, global: {plugins: [router], provide: dashboard ? {[DASHBOARD as symbol]: dashboard} : {}}})
    await flushPromises()
    return wrapper
}
const card = (wrapper: Awaited<ReturnType<typeof mountCard>>) => wrapper.find("[data-session-container-card]")

describe("SessionContainerCard", () => {
    it("shows the session's container card in a wide gutter when the setting is on", async () => {
        const wrapper = await mountCard()
        expect(card(wrapper).exists()).toBe(true)
        // The full card (fixed slots, not the compact row density) linking to this container.
        expect(card(wrapper).find(".slots").exists()).toBe(true)
        expect(card(wrapper).find("[data-row-density]").exists()).toBe(false)
        expect(card(wrapper).find('button.list-row-link').exists()).toBe(true)
    })

    it("is absent while the setting is off and appears when it is turned on", async () => {
        updateSettings({sessionContainerCard: false})
        const wrapper = await mountCard()
        expect(card(wrapper).exists()).toBe(false)
        updateSettings({sessionContainerCard: true})
        await flushPromises()
        expect(card(wrapper).exists()).toBe(true)
        expect(settings.sessionContainerCard).toBe(true)
    })

    it("remains available when the gutter is narrow", async () => {
        viewport = 900 + 22 * REM - 1
        const wrapper = await mountCard()
        expect(card(wrapper).exists()).toBe(true)
    })

    it("remains available at full content width", async () => {
        updateSettings({contentWidth: "full"})
        const wrapper = await mountCard()
        expect(card(wrapper).exists()).toBe(true)
    })

    it("collapses and restores the card across mounts", async () => {
        localStorage.removeItem('jailbee.readerCardCollapsed.large')
        const wrapper = await mountCard()
        await card(wrapper).get('button[aria-label="Collapse container card"]').trigger('click')
        expect(card(wrapper).find('button[aria-label^="Restore container card"]').exists()).toBe(true)
        wrapper.unmount()
        const next = await mountCard()
        expect(card(next).find('button[aria-label^="Restore container card"]').exists()).toBe(true)
        await card(next).get('button[aria-label^="Restore container card"]').trigger('click')
        expect(card(next).find('button[aria-label="Collapse container card"]').exists()).toBe(true)
    })

    it("is hidden when the container is unknown or the session has none", async () => {
        expect(card(await mountCard("ghost")).exists()).toBe(false)
        expect(card(await mountCard(null)).exists()).toBe(false)
        expect(card(await mountCard("alpha-1", null)).exists()).toBe(false)
    })
})
