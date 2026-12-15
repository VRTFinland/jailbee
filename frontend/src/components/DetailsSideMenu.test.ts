import {afterEach, describe, expect, it} from "vitest"
import {mount, type VueWrapper} from "@vue/test-utils"
import {getByRole} from "@testing-library/dom"
import userEvent from "@testing-library/user-event"
import DetailsSideMenu from "./DetailsSideMenu.vue"
import {reloadSettings, settings, updateSettings} from "../settings"

const mounted: VueWrapper[] = []
function open(resolved: "right" | "bottom" | "drawer" = "right") {
    const wrapper = mount(DetailsSideMenu, {props: {resolved}, attachTo: document.body})
    mounted.push(wrapper)
    return wrapper
}
afterEach(() => { mounted.splice(0).forEach(wrapper => wrapper.unmount()); updateSettings({detailsPaneSide: "right"}); reloadSettings() })

describe("DetailsSideMenu", () => {
    it("names the chosen side and draws the side in effect", async () => {
        updateSettings({detailsPaneSide: "auto"})
        const wrapper = open("bottom")
        const trigger = wrapper.get("button")
        expect(trigger.attributes("aria-label")).toBe("Details pane: Auto")
        expect(trigger.find("svg path").attributes("d")).toContain("v120h560v-120H200")
        await wrapper.setProps({resolved: "right"})
        expect(trigger.find("svg path").attributes("d")).toContain("h120v-560H640")
        updateSettings({detailsPaneSide: "bottom"})
        await wrapper.setProps({resolved: "drawer"})
        expect(trigger.attributes("aria-label")).toBe("Details pane: Bottom")
        expect(trigger.find("svg path").attributes("d")).toContain("v120h560v-120H200")
    })

    it("checks the chosen side and applies another", async () => {
        updateSettings({detailsPaneSide: "right"})
        const wrapper = open()
        const user = userEvent.setup()
        await user.click(wrapper.get("button").element)
        expect(getByRole(document.body, "menuitemradio", {name: "Right"}).getAttribute("aria-checked")).toBe("true")
        expect(getByRole(document.body, "menuitemradio", {name: "Auto"}).getAttribute("aria-checked")).toBe("false")
        await user.click(getByRole(document.body, "menuitemradio", {name: "Bottom"}))
        expect(settings.detailsPaneSide).toBe("bottom")
    })
})
