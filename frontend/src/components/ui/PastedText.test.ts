import {mount} from "@vue/test-utils"
import {describe, expect, it} from "vitest"
import PastedText from "./PastedText.vue"

describe("pasted text block", () => {
    it("shows the preview before the counted toggle and collapses after the full text", async () => {
        const wrapper = mount(PastedText, {props: {html: '<pre class="pasted-raw">one\ntwo\nthree\nfour\nfive</pre>'}})
        expect(wrapper.text()).toContain("Pasted text")
        expect(wrapper.get("pre").text()).toBe("one\ntwo\nthree")
        expect(wrapper.get("pre").text()).not.toContain("four")
        expect(wrapper.text().indexOf("one")).toBeLessThan(wrapper.text().indexOf("Show 2 more lines"))
        expect(wrapper.get("button").attributes("aria-expanded")).toBe("false")
        await wrapper.get("button").trigger("click")
        expect(wrapper.text().indexOf("five")).toBeLessThan(wrapper.text().indexOf("Show less"))
        expect(wrapper.get("button").attributes("aria-expanded")).toBe("true")
    })

    it("does not offer a toggle for three lines", () => {
        const wrapper = mount(PastedText, {props: {html: '<pre class="pasted-raw">one\ntwo\nthree</pre>'}})
        expect(wrapper.find("button").exists()).toBe(false)
    })

    it("does not offer a toggle for three lines ending in a newline", () => {
        const wrapper = mount(PastedText, {props: {html: '<pre class="pasted-raw">one\ntwo\nthree\n</pre>'}})
        expect(wrapper.find("button").exists()).toBe(false)
    })
})
