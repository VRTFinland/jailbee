import {mount} from "@vue/test-utils"
import {describe, expect, it} from "vitest"
import MenuRow from "./MenuRow.vue"

describe("MenuRow", () => {
    it("exposes an action and its selected preference without inventing menu keyboard semantics", async () => {
        const row = mount(MenuRow, {props: {action: true, selected: true}, slots: {default: "Running"}})
        expect(row.get("button").attributes("aria-pressed")).toBe("true")
        expect(row.get("button").attributes("type")).toBe("button")
        await row.get("button").trigger("click")
        expect(row.emitted("click")).toHaveLength(1)
    })

    it("renders a section heading row as a heading, not an action", () => {
        const row = mount(MenuRow, {props: {heading: true}, slots: {default: "Containers"}})
        const heading = row.get('[role="heading"]')
        expect(heading.attributes("aria-level")).toBe("2")
        expect(heading.classes()).toContain("ui-menu-row-heading")
        expect(heading.text()).toBe("Containers")
        expect(row.find("button").exists()).toBe(false)
    })
})
