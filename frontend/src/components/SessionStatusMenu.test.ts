import {enableAutoUnmount, mount} from "@vue/test-utils"
import {getByRole, queryByRole} from "@testing-library/dom"
import {afterEach, describe, expect, it} from "vitest"
import SessionStatusMenu from "./SessionStatusMenu.vue"

enableAutoUnmount(afterEach)
afterEach(() => { document.body.innerHTML = "" })

describe("SessionStatusMenu", () => {
    it("opens the session menu with the same state and age as its tooltip", async () => {
        const wrapper = mount(SessionStatusMenu, {props: {state: "busy", age: 181}, attachTo: document.body})
        const trigger = getByRole(document.body, "button", {name: "● working · 3m"})
        expect(trigger.title).toBe("● working · 3m")
        expect(trigger.getAttribute("aria-haspopup")).toBe("dialog")
        expect(trigger.textContent).toBe("")
        await wrapper.get("button").trigger("click")
        expect(wrapper.emitted("open")).toEqual([[trigger, trigger.title]])
    })

    it.each([
        ["waiting", 0, "◆ waiting for you · 0s"],
        ["idle", 7200, "○ idle · 2h"],
        ["error:quota", null, "✖ API error: quota"],
        ["future-state", 45, "? future-state · 45s"],
    ])("names %s without losing unknown states or inventing missing ages", (state, age, header) => {
        mount(SessionStatusMenu, {props: {state, age}, attachTo: document.body})
        expect(getByRole(document.body, "button", {name: header}).title).toBe(header)
    })

    it("updates its name and opening header together, and disappears without a state", async () => {
        const wrapper = mount(SessionStatusMenu, {props: {state: "busy", age: 61}, attachTo: document.body})
        await wrapper.setProps({state: "waiting", age: 181})
        const trigger = getByRole(document.body, "button", {name: "◆ waiting for you · 3m"})
        await wrapper.get("button").trigger("click")
        expect(wrapper.emitted("open")).toEqual([[trigger, "◆ waiting for you · 3m"]])
        expect(trigger.title).toBe("◆ waiting for you · 3m")
        await wrapper.setProps({state: null, age: null})
        expect(queryByRole(document.body, "button")).toBeNull()
    })
})
