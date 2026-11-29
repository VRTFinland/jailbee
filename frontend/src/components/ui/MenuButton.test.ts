import {mount} from "@vue/test-utils"
import {describe, expect, it} from "vitest"
import MenuButton from "./MenuButton.vue"

describe("MenuButton", () => {
    it("is a plain menu icon button when quiet", async () => {
        const button = mount(MenuButton, {props: {label: "Quick settings"}})
        expect(button.element.tagName).toBe("BUTTON")
        expect(button.attributes("aria-label")).toBe("Quick settings")
        expect(button.find(".menu-button-dot").exists()).toBe(false)
        expect(button.find(".menu-button-ring").exists()).toBe(false)
        await button.trigger("click")
        expect(button.emitted("click")).toHaveLength(1)
    })

    it.each(["info", "attention", "failed"] as const)("shows a decorative %s dot", severity => {
        const button = mount(MenuButton, {props: {label: "Quick settings", severity}})
        const dot = button.get(".menu-button-dot")
        expect(dot.attributes("data-severity")).toBe(severity)
        expect(dot.attributes("aria-hidden")).toBe("true")
        expect(button.find(".menu-button-ring").exists()).toBe(false)
    })

    it("draws the running ring alone or with a dot", () => {
        const running = mount(MenuButton, {props: {label: "Quick settings", running: true}})
        expect(running.get(".menu-button-ring").attributes("aria-hidden")).toBe("true")
        expect(running.find(".menu-button-dot").exists()).toBe(false)
        const both = mount(MenuButton, {props: {label: "Quick settings", running: true, severity: "attention"}})
        expect(both.find(".menu-button-ring").exists()).toBe(true)
        expect(both.get(".menu-button-dot").attributes("data-severity")).toBe("attention")
    })
})
