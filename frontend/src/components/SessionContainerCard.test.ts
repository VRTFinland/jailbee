import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {enableAutoUnmount, mount, flushPromises} from "@vue/test-utils"
import {defineComponent, h} from "vue"
import {createMemoryHistory, createRouter} from "vue-router"
import {Dashboard, DASHBOARD} from "../dashboard"
import {container, repoGroup, snapshotOf} from "../test-builders"
import type {CardSession} from "../protocol"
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

function session(state: string, more: Partial<CardSession> = {}): CardSession {
    return {agent: "claude", state, activity_age_seconds: 5, session_id: state, identity: "unique", ...more}
}
function dashboardWith(...names: string[]): Dashboard {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.connected = true
    dashboard.state.actionMenus = Object.fromEntries(names.map(name => [name, [{id: 'files', label: 'Files', section: '', danger: false}]]))
    dashboard.state.view = snapshotOf([repoGroup("alpha", ...names.map(name => container(name)))]).view
    return dashboard
}

async function mountCard(containerName: string | null = "alpha-1", dashboard: Dashboard | null = dashboardWith("alpha-1")) {
    const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", name: "front", component: {template: "<div/>"}}, {path: "/c/:name", name: "container", component: {template: "<div/>"}}, {path: "/:p(.*)*", component: {template: "<div/>"}}]})
    const Host = defineComponent({props: {container: {type: String, default: null}}, render() { return h("div", {class: "page"}, [h(SessionContainerCard, {container: this.container})]) }})
    const wrapper = mount(Host, {props: {container: containerName ?? undefined}, attachTo: document.body, global: {plugins: [router], provide: dashboard ? {[DASHBOARD as symbol]: dashboard} : {}}})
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

    it("minimizes and restores with one click each, keeping the name, the agents and the menu", async () => {
        const dashboard = dashboardWith("alpha-1")
        dashboard.state.view!.repos[0]!.containers[0]!.card!.sessions = [session("idle"), session("waiting")]
        const wrapper = await mountCard("alpha-1", dashboard)
        await card(wrapper).get('button[aria-label="Minimize card"]').trigger('click')
        expect(card(wrapper).attributes('data-minimized')).toBeDefined()
        const restore = card(wrapper).get('button[aria-label^="Expand card"]')
        expect(restore.text()).toContain('1')
        expect(restore.attributes('aria-description')).toContain('claude: waiting')
        expect(restore.findAll('.ui-session-mark').map(mark => mark.attributes('data-state'))).toEqual(['waiting', 'idle'])
        expect(card(wrapper).get('button[data-row-menu]').attributes('aria-label')).toBe('Actions for 1')
        await restore.trigger('click')
        expect(card(wrapper).attributes('data-minimized')).toBeUndefined()
        expect(document.querySelector('[role="menu"]')).toBeNull()
        expect(document.querySelector('[role="dialog"]')).toBeNull()
    })

    it("shows the symbol alone for one session and an empty pill for none while minimized", async () => {
        const dashboard = dashboardWith("alpha-1")
        const row = dashboard.state.view!.repos[0]!.containers[0]!
        row.card!.sessions = [session("busy", {state_age_seconds: 120})]
        const wrapper = await mountCard("alpha-1", dashboard)
        await card(wrapper).get('button[aria-label="Minimize card"]').trigger('click')
        const pill = () => card(wrapper).get('.agent-pill')
        expect(pill().find('[data-state="busy"]').exists()).toBe(true)
        expect(pill().find('[data-pill-age]').exists()).toBe(false)
        dashboard.state.view = {...dashboard.state.view!, repos: [{...dashboard.state.view!.repos[0]!, containers: [{...row, card: {...row.card!, sessions: []}}]}]}
        await flushPromises()
        expect(pill().text()).toBe('—')
        dashboard.state.view = {...dashboard.state.view!, repos: [{...dashboard.state.view!.repos[0]!, containers: [{...row, card: {...row.card!, sessions: [], sessions_known: false}}]}]}
        await flushPromises()
        expect(pill().text()).toBe('?')
        expect(card(wrapper).get('[data-card-size]').attributes('aria-description')).toContain('Sessions unknown')
    })

    it("returns focus to the opposite control when a key changed the size", async () => {
        const wrapper = await mountCard()
        // A key's click carries no pointer detail.
        await card(wrapper).get('button[aria-label="Minimize card"]').trigger('click', {detail: 0})
        await flushPromises()
        expect(document.activeElement?.getAttribute('aria-label')).toMatch(/^Expand card/)
        await card(wrapper).get('button[aria-label^="Expand card"]').trigger('click', {detail: 0})
        await flushPromises()
        expect(document.activeElement?.getAttribute('aria-label')).toBe('Minimize card')
    })

    it("closes its menu when another container takes the card", async () => {
        const dashboard = dashboardWith("alpha-1", "alpha-2")
        const wrapper = await mountCard("alpha-1", dashboard)
        await wrapper.get('[data-row-menu]').trigger('click')
        await flushPromises()
        expect(document.querySelector('[role="menu"], [role="dialog"]')).not.toBeNull()
        await wrapper.setProps({container: "alpha-2"})
        await flushPromises()
        expect(wrapper.find('[data-container="alpha-2"]').exists()).toBe(true)
        expect(document.querySelector('[role="menu"], [role="dialog"]')).toBeNull()
    })
    it("keeps size controls available when container actions are empty", async () => {
        const dashboard = dashboardWith("alpha-1")
        dashboard.state.actionMenus["alpha-1"] = []
        const wrapper = await mountCard("alpha-1", dashboard)
        await card(wrapper).get('button[data-row-menu]').trigger('click')
        expect(document.body.textContent).toContain('Minimize card')
    })

    it.each([false, true])("stays with its last known values when the connection is lost (minimized: %s), and goes with the sign-in", async minimized => {
        localStorage.setItem('jailbee.readerCardCollapsed.large', minimized ? '1' : '0')
        const dashboard = dashboardWith("alpha-1")
        const wrapper = await mountCard("alpha-1", dashboard)
        const element = card(wrapper).element, text = card(wrapper).text()
        const boundary = () => card(wrapper).get(minimized ? '.minimized' : '.card').classes()
        expect(boundary()).not.toContain('stale')
        dashboard.state.connected = false
        await flushPromises()
        expect(card(wrapper).element).toBe(element)
        expect(card(wrapper).text()).toBe(text)
        expect(boundary()).toContain('stale')
        dashboard.stop()
        await flushPromises()
        expect(card(wrapper).exists()).toBe(false)
    })

    it("is hidden when the container is unknown or the session has none", async () => {
        expect(card(await mountCard("ghost")).exists()).toBe(false)
        expect(card(await mountCard(null)).exists()).toBe(false)
        expect(card(await mountCard("alpha-1", null)).exists()).toBe(false)
    })
})
