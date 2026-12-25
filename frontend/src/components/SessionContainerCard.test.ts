import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {enableAutoUnmount, mount, flushPromises} from "@vue/test-utils"
import {defineComponent, h} from "vue"
import {createMemoryHistory, createRouter} from "vue-router"
import {Dashboard, DASHBOARD} from "../dashboard"
import {container, repoGroup, snapshotOf} from "../test-builders"
import {settings, updateSettings} from "../settings"
import SessionContainerCard from "./SessionContainerCard.vue"
import {ICON_PATHS} from './ui/material-symbols/paths'

enableAutoUnmount(afterEach)

beforeEach(() => {
    updateSettings({sessionContainerCard: true})
    localStorage.removeItem('jailbee.readerCardCollapsed.large')
    vi.stubGlobal('matchMedia', () => ({matches: false, addEventListener() {}, removeEventListener() {}}))
})
afterEach(() => vi.unstubAllGlobals())

function dashboardWith(...names: string[]): Dashboard {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    dashboard.state.actionMenus = Object.fromEntries(names.map(name => [name, [{id: 'files', label: 'Files', section: '', danger: false}]]))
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
    it("shows an expanded card for the session's live container", async () => {
        const wrapper = await mountCard()
        expect(card(wrapper).find('button[aria-label="Collapse container card"]').exists()).toBe(false)
        await card(wrapper).get('button[data-row-menu]').trigger('click')
        expect(document.body.textContent).toContain('Minimize card')
        expect(card(wrapper).get('button[data-row-menu]').attributes('aria-label')).toBe('Actions for 1')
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

    it("remains available at full content width", async () => {
        updateSettings({contentWidth: "full"})
        const wrapper = await mountCard()
        expect(card(wrapper).exists()).toBe(true)
    })

    it("collapses and restores the card across mounts", async () => {
        localStorage.removeItem('jailbee.readerCardCollapsed.large')
        const wrapper = await mountCard()
        await card(wrapper).get('button[data-row-menu]').trigger('click')
        const minimize = [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')].find(el => el.textContent?.includes('Minimize card'))!
        expect(minimize.querySelector('svg path')?.getAttribute('d')).toBe(ICON_PATHS['collapse-content'])
        minimize.click()
        await flushPromises()
        expect(card(wrapper).attributes('data-minimized')).toBeDefined()
        wrapper.unmount()
        const next = await mountCard()
        expect(card(next).attributes('data-minimized')).toBeDefined()
        await card(next).get('button[data-row-menu]').trigger('click')
        const expand = [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')].find(el => el.textContent?.includes('Expand card'))!
        expect(expand.querySelector('svg path')?.getAttribute('d')).toBe(ICON_PATHS['expand-content'])
        expand.click()
        await flushPromises()
        expect(card(next).attributes('data-minimized')).toBeUndefined()
    })

    it("keeps size controls available when container actions are empty", async () => {
        const dashboard = dashboardWith("alpha-1")
        dashboard.state.actionMenus["alpha-1"] = []
        const wrapper = await mountCard("alpha-1", dashboard)
        await card(wrapper).get('button[data-row-menu]').trigger('click')
        expect(document.body.textContent).toContain('Minimize card')
    })

    it("is hidden when the container is unknown or the session has none", async () => {
        expect(card(await mountCard("ghost")).exists()).toBe(false)
        expect(card(await mountCard(null)).exists()).toBe(false)
        expect(card(await mountCard("alpha-1", null)).exists()).toBe(false)
    })
})
