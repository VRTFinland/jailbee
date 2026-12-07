import {containerMenuItems, menuLabel} from "../test-data/contextMenus"
import {config, flushPromises} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: '<slot />'}
import {mount} from "@vue/test-utils"
import {beforeEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory} from "vue-router"
import {updateSettings} from "../settings"
import {setToken} from "../api"
import {createAppRouter} from "../router"
import {withDashboardMode} from "../test-http"
import {DASHBOARD, Dashboard} from "../dashboard"
import {PROTOCOL_VERSION, type ActionMenuEntry, type FrontPageView} from "../protocol"
import samples from "../test-data/protocol-samples.json"
import type {SocketHandlers} from "../socket"
import {MENU_SECTIONS} from "../test-fixtures"
import ContainerView from "./ContainerView.vue"
import userEvent from "@testing-library/user-event"
import {getByRole} from "@testing-library/dom"

const sessions = {container: "alpha-1", repo: "alpha", sessions: []}

async function mountWithMenu(containers: Record<string, ActionMenuEntry[]>, disabled = false) {
    updateSettings({liveSessionsOnly: false})
    let handlers!: SocketHandlers
    const send = vi.fn()
    const dashboard = new Dashboard(h => {
        handlers = h
        return {start() {}, stop() {}, send}
    })
    dashboard.start()
    handlers.onMessage({type: "action_menus", v: PROTOCOL_VERSION, disabled, sections: MENU_SECTIONS, containers: Object.fromEntries(Object.entries(containers).map(([name, items]) => [name, containerMenuItems(name, "alpha", items)]))})
    const view = structuredClone(samples.front_pages.agent_sessions) as FrontPageView
    view.repos[0]!.containers[0]!.name = "alpha-1"
    view.repos[0]!.containers[0]!.short_name = "1"
    dashboard.state.view = view
    dashboard.state.actionMenus = Object.fromEntries(Object.entries(containers).map(([name, items]) => [name, containerMenuItems(name, "alpha", items)]))
    setToken("tok")
    const fetchMock = vi.fn<typeof fetch>(() => Promise.resolve(new Response(JSON.stringify(sessions), {status: 200, headers: {"Content-Type": "application/json"}})))
    vi.stubGlobal("fetch", withDashboardMode(fetchMock))
    const router = createAppRouter(createMemoryHistory())
    await router.push("/")
    await router.push("/containers/alpha-1")
    await router.isReady()
    const wrapper = mount(ContainerView, {attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    await flushPromises()
    return {wrapper, send}
}

const buttons = (root: ParentNode) => [...root.querySelectorAll<HTMLElement>("button")]
const press = async (root: ParentNode, label: string) => {
    buttons(root).find(button => menuLabel(button) === label)!.click()
    await flushPromises()
}

beforeEach(() => { document.body.innerHTML = "" })

describe("the container page's single title bar menu", () => {
    it("is the only menu trigger in the title bar and the container actions trigger is gone", async () => {
        const {wrapper} = await mountWithMenu({"alpha-1": [{id: "restart-title", label: "Restart", section: "", danger: false}]})
        expect(wrapper.findAll("header button.quick-trigger")).toHaveLength(1)
        expect(wrapper.get('nav button[aria-label="JailBee"]').attributes('aria-haspopup')).toBe('dialog')
        expect(wrapper.find('[aria-label="Actions for alpha-1"]').exists()).toBe(false)
        wrapper.unmount()
    })

    it("runs grouped container actions from the breadcrumb card's menu, not from popup rows", async () => {
        const {wrapper, send} = await mountWithMenu({"alpha-1": [
            {id: "sessions", label: "Sessions", section: "", danger: false, view: "sessions"},
            {label: "Git", icon: "git", items: [{id: "pull-id", label: "Send commits", section: "", danger: false}]},
            {id: "restart-title", label: "Restart", section: "", danger: false},
        ]})
        await wrapper.get("header button.quick-trigger").trigger("click")
        await flushPromises()
        const quickMenu = wrapper.get<HTMLElement>('[role="dialog"]').element
        expect(buttons(quickMenu).map(menuLabel)).not.toContain("Sessions")
        expect(buttons(quickMenu).map(menuLabel)).not.toContain("Send commits")
        await wrapper.get("header button.quick-trigger").trigger("click")
        await wrapper.get("header h1 button.crumb-trigger").trigger("click")
        await flushPromises()
        const popup = wrapper.get<HTMLElement>('[role="dialog"]').element
        const card = popup.querySelector<HTMLElement>('[data-container="alpha-1"]')!
        expect(card).not.toBeNull()
        expect(buttons(popup).map(menuLabel)).not.toContain("Git")
        const user = userEvent.setup()
        await user.click(getByRole(card, "button", {name: "Actions for 1"}))
        await user.click(getByRole(document.body, "menuitem", {name: "Git"}))
        await user.click(getByRole(document.body, "menuitem", {name: "Send commits"}))
        expect(send).toHaveBeenCalledWith(expect.objectContaining({type: "run_menu_item", item_id: "pull-id"}))
        wrapper.unmount()
    })

    it("offers no Container submenu when the server sends no container actions", async () => {
        const {wrapper} = await mountWithMenu({}, true)
        await wrapper.get("header button.quick-trigger").trigger("click")
        await flushPromises()
        expect(document.querySelector('[data-action="container-actions"]')).toBeNull()
        wrapper.unmount()
    })
})
