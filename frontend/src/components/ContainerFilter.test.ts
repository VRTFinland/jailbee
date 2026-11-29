import {afterEach, describe, expect, it} from "vitest"
import {mount, type VueWrapper} from "@vue/test-utils"
import {getByRole} from "@testing-library/dom"
import userEvent from "@testing-library/user-event"
import ContainerFilter from "./ContainerFilter.vue"
import {reloadSettings, settings, updateSettings} from "../settings"

const mounted: VueWrapper[] = []
function open() {
    const wrapper = mount(ContainerFilter, {attachTo: document.body})
    mounted.push(wrapper)
    return wrapper
}
afterEach(() => { mounted.splice(0).forEach(wrapper => wrapper.unmount()); reloadSettings() })

describe("ContainerFilter", () => {
    it("is an icon-only trigger with no text label", () => {
        updateSettings({containerFilter: "all"})
        const trigger = open().get("button")
        expect(trigger.text()).toBe("")
        expect(trigger.attributes("aria-label")).toBe("Container filter: All")
        expect(trigger.attributes("title")).toBe("Container filter: All")
    })
    it("shows the dot exactly when the filter is not All", async () => {
        updateSettings({containerFilter: "all"})
        const wrapper = open()
        // The trigger's own state dot, the same one the quick-settings button draws.
        const dot = () => wrapper.get("button").find(".menu-button-dot")
        expect(dot().exists()).toBe(false)
        updateSettings({containerFilter: "running"})
        await wrapper.vm.$nextTick()
        expect(dot().attributes("data-severity")).toBe("attention")
        updateSettings({containerFilter: "all"})
        await wrapper.vm.$nextTick()
        expect(dot().exists()).toBe(false)
        updateSettings({containerFilter: "running"})
        await wrapper.vm.$nextTick()
        expect(dot().exists()).toBe(true)
        updateSettings({containerFilter: "active"})
        await wrapper.vm.$nextTick()
        expect(dot().exists()).toBe(true)
        updateSettings({containerFilter: "all"})
        await wrapper.vm.$nextTick()
        expect(dot().exists()).toBe(false)
    })
    it("names the current choice in text inside the menu and applies a choice", async () => {
        updateSettings({containerFilter: "active"})
        const wrapper = open()
        const user = userEvent.setup()
        await user.click(wrapper.get("button").element)
        const menu = getByRole(document.body, "menu")
        expect(menu.textContent).toContain("Showing: Active")
        await user.click(getByRole(document.body, "menuitem", {name: "Running"}))
        expect(settings.containerFilter).toBe("running")
    })
})
