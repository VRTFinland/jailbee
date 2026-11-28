import {mount, flushPromises} from "@vue/test-utils"
import {describe, expect, it, vi} from "vitest"
import ContainerFileReader from "./ContainerFileReader.vue"

vi.mock("../api", () => ({apiFetch: vi.fn(async () => ({path: "/a.md", kind: "markdown", size: 8, mtime: 0, text: "one\ntwo", lines: ["one", "two"], html: "<p>one</p>"})), getToken: () => null}))

describe("ContainerFileReader", () => {
    it("opens a cited markdown line in source and highlights it", async () => {
        const wrapper = mount(ContainerFileReader, {props: {container: "c", path: "/a.md", line: "2"}})
        await flushPromises()
        expect(wrapper.text()).toContain("two")
        expect(wrapper.find('[data-line="2"]').classes()).toContain("selected")
        expect(wrapper.text()).toContain("Rendered")
        await wrapper.findAll("button").find(button => button.text() === "Rendered")!.trigger("click")
        expect(wrapper.find(".markdown").text()).toBe("one")
        await wrapper.findAll("button").find(button => button.text() === "Source")!.trigger("click")
        expect(wrapper.find('[data-line="2"]').classes()).toContain("selected")
    })
})
