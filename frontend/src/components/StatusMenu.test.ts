import {flushPromises, mount, type VueWrapper} from "@vue/test-utils"
import {afterEach, describe, expect, it, vi} from "vitest"
import {Dashboard, DASHBOARD} from "../dashboard"
import StatusMenu from "./StatusMenu.vue"
import {settings, updateSettings} from "../settings"

const mounted: VueWrapper[] = []
afterEach(() => { mounted.splice(0).forEach(wrapper => wrapper.unmount()); document.body.innerHTML = ""; updateSettings({hideUnavailableMenuItems: false}) })

function mountChip(menu: Dashboard["state"]["actionMenus"][string], props: Record<string, unknown> = {status: {status: "stopped", label: "stopped"}}) {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.actionMenus = {box: menu}
    const wrapper = mount(StatusMenu, {props: {name: "box", ...props} as never, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    return {wrapper, dashboard}
}
const leaf = (id: string, label: string, icon: string) => ({id, label, section: "", danger: false, icon})

describe("StatusMenu", () => {
    it("hides unavailable lifecycle actions reactively and removes an empty trigger", async () => {
        updateSettings({hideUnavailableMenuItems: false})
        const {wrapper} = mountChip([{...leaf("start", "Start", "start"), disabled: true, reason: "Not allowed"}])
        expect(settings.hideUnavailableMenuItems).toBe(false)
        await wrapper.get("[data-status-menu]").trigger("click")
        await flushPromises()
        expect(document.querySelector('[role="menuitem"]')?.textContent).toContain("Start")
        updateSettings({hideUnavailableMenuItems: true})
        await flushPromises()
        expect(document.querySelector('[role="menuitem"]')).toBeNull()
        expect(wrapper.find("[data-status-menu]").exists()).toBe(false)
        expect(wrapper.text()).toContain("stopped")
    })
    it("opens the lifecycle leaves from the chip and runs the chosen one by id", async () => {
        const {wrapper, dashboard} = mountChip([leaf("start", "Start", "start"), {label: "Lifecycle", icon: "lifecycle", items: [leaf("restart-with", "Restart with…", "restart"), leaf("destroy", "Destroy", "destroy")]}])
        const run = vi.spyOn(dashboard, "runMenuItem").mockImplementation(() => {})
        await wrapper.get("[data-status-menu]").trigger("click")
        await flushPromises()
        const names = [...document.body.querySelectorAll('[role="menuitem"]')].map(el => el.textContent?.trim())
        expect(names).toEqual(["Start", "Restart with…", "Destroy"])
        ;(document.body.querySelector('[role="menuitem"]') as HTMLElement).click()
        expect(run).toHaveBeenCalledWith("start")
    })

    it("is a plain chip when the menu has no lifecycle leaf", () => {
        const {wrapper} = mountChip([{label: "Network", icon: "network", items: [leaf("strict", "Strict network", "network")]}])
        expect(wrapper.find("[data-status-menu]").exists()).toBe(false)
        expect(wrapper.text()).toContain("stopped")
    })

    it("opens a running container's lifecycle from its icon-only running chip", async () => {
        const {wrapper, dashboard} = mountChip([{label: "Lifecycle", icon: "lifecycle", items: [leaf("stop", "Stop", "stop"), leaf("restart", "Restart", "restart")]}], {status: {status: "running", label: "running"}, iconOnly: true, optional: true})
        const run = vi.spyOn(dashboard, "runMenuItem").mockImplementation(() => {})
        const trigger = wrapper.get("[data-status-menu]")
        expect(trigger.attributes("aria-label")).toBe("running, lifecycle of box")
        await trigger.trigger("click")
        await flushPromises()
        const names = [...document.body.querySelectorAll('[role="menuitem"]')].map(el => el.textContent?.trim())
        expect(names).toEqual(["Stop", "Restart"])
        ;(document.body.querySelector('[role="menuitem"]') as HTMLElement).click()
        expect(run).toHaveBeenCalledWith("stop")
    })

    it("keeps a touch tooltip alive when lifecycle actions arrive mid-gesture", async () => {
        vi.useFakeTimers()
        try {
            const {wrapper, dashboard} = mountChip([], {status: {status: "stopped", label: "stopped"}, iconOnly: true})
            const chip = wrapper.get('[role="img"]')
            await chip.trigger("pointerdown", {pointerType: "touch"})
            dashboard.state.actionMenus = {box: [leaf("start", "Start", "start")]}
            await flushPromises()
            await vi.advanceTimersByTimeAsync(500)
            expect(document.body.querySelector('[role="tooltip"]')?.textContent).toBe("stopped")
            expect(wrapper.find('[role="button"]').exists()).toBe(false)
            await chip.trigger("pointerup", {pointerType: "touch"})
            await chip.trigger("click")
            expect(document.body.querySelector('[role="menu"]')).toBeNull()
            await vi.advanceTimersByTimeAsync(700)
            await wrapper.get("[data-status-menu]").trigger("click")
            await flushPromises()
            expect(document.body.querySelector('[role="menuitem"]')?.textContent).toContain("Start")
        } finally {
            vi.useRealTimers()
        }
    })

    it("preserves plain-chip navigation and mouse context menus", async () => {
        const {wrapper} = mountChip([], {status: {status: "stopped", label: "stopped"}, iconOnly: true})
        const chip = wrapper.get('[role="img"]')
        await chip.trigger("click")
        expect(wrapper.emitted('navigate')).toHaveLength(1)
        const context = new MouseEvent('contextmenu', {bubbles: true, cancelable: true})
        chip.element.dispatchEvent(context)
        expect(context.defaultPrevented).toBe(false)
        await chip.trigger("pointerdown", {pointerType: "touch"})
        await chip.trigger("pointerup", {pointerType: "touch"})
        expect(wrapper.emitted('navigate')).toHaveLength(2)
    })

    it("draws nothing for an optional status with no lifecycle leaf", () => {
        const {wrapper} = mountChip([], {status: {status: "running", label: "running"}, iconOnly: true, optional: true})
        expect(wrapper.find("[data-status-menu]").exists()).toBe(false)
        expect(wrapper.find("[data-status]").exists()).toBe(false)
    })
})
