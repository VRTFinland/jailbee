import {mount} from "@vue/test-utils"
import {describe, expect, it} from "vitest"
import Spinner from "./Spinner.vue"

describe("Spinner", () => {
    it("is decorative without a label", () => {
        const spinner = mount(Spinner)
        expect(spinner.attributes("aria-hidden")).toBe("true")
        expect(spinner.attributes("role")).toBeUndefined()
    })

    it("is a named image with a label", () => {
        const spinner = mount(Spinner, {props: {label: "running"}})
        expect(spinner.attributes("role")).toBe("img")
        expect(spinner.attributes("aria-label")).toBe("running")
        expect(spinner.attributes("aria-hidden")).toBeUndefined()
    })
})
