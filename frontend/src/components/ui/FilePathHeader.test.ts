import {mount} from "@vue/test-utils"
import {getByRole} from "@testing-library/dom"
import {afterEach, describe, expect, it} from "vitest"
import {nextTick} from "vue"
import FilePathHeader from "./FilePathHeader.vue"

afterEach(() => { document.body.innerHTML = "" })

describe("FilePathHeader", () => {
    it("shows the current title and navigates to an ancestor", async () => {
        const header = mount(FilePathHeader, {attachTo: document.body, props: {path: "/repo/docs/one.md"}})
        expect(header.get('[title="one.md"]').text()).toBe("one.md")
        expect(header.get('[title="/repo/docs"]').text()).toBe("docs")
        getByRole(header.element, "button", {name: "Ancestor directories"}).click()
        await nextTick()
        getByRole(document.body, "menuitem", {name: "/repo/docs"}).click()
        await nextTick()
        expect(header.emitted("navigate")).toEqual([["/repo/docs"]])
        header.unmount()
    })
})
