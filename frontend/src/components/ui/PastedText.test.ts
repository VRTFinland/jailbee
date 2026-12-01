import {mount} from "@vue/test-utils"
import {describe, expect, it} from "vitest"
import PastedText from "./PastedText.vue"

describe("pasted text block", () => {
    it("starts collapsed with its content in the DOM and expands on toggle", async () => {
        const wrapper = mount(PastedText, {props: {html: "<p>one</p><p>two</p>"}})
        expect(wrapper.text()).toContain("Pasted text")
        expect(wrapper.get(".pasted-body").text()).toContain("one")
        expect(wrapper.get("button").attributes("aria-expanded")).toBe("false")
        expect(wrapper.attributes("data-open")).toBeUndefined()
        await wrapper.get("button").trigger("click")
        expect(wrapper.get("button").attributes("aria-expanded")).toBe("true")
        expect(wrapper.attributes("data-open")).toBe("true")
    })
})
