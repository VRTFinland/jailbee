import {flushPromises, mount, type VueWrapper} from "@vue/test-utils"
import {afterEach, describe, expect, it, vi} from "vitest"
import {Dashboard, DASHBOARD} from "../dashboard"
import StatusMenu from "./StatusMenu.vue"

const mounted: VueWrapper[] = []
afterEach(() => { mounted.splice(0).forEach(wrapper => wrapper.unmount()); document.body.innerHTML = "" })

function mountChip(menu: Dashboard["state"]["actionMenus"][string]) {
    const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
    dashboard.state.actionMenus = {box: menu}
    const wrapper = mount(StatusMenu, {props: {name: "box", status: {status: "stopped", label: "stopped"}}, attachTo: document.body, global: {provide: {[DASHBOARD]: dashboard}}})
    mounted.push(wrapper)
    return {wrapper, dashboard}
}
const leaf = (id: string, label: string, icon: string) => ({id, label, section: "", danger: false, icon})

describe("StatusMenu", () => {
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
})
