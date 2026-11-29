import {mount} from "@vue/test-utils"
import {describe, expect, it} from "vitest"
import FilterChips from "./FilterChips.vue"

const OPTIONS = [{value: "all", label: "All"}, {value: "running", label: "Running", count: 2}, {value: "failed", label: "Failed", count: 0}]

describe("FilterChips", () => {
    it("names the group, marks the chosen chip and shows counts", () => {
        const chips = mount(FilterChips, {props: {label: "Filter notifications", options: OPTIONS, modelValue: "running"}})
        expect(chips.attributes("role")).toBe("group")
        expect(chips.attributes("aria-label")).toBe("Filter notifications")
        expect(chips.findAll("button").map(button => [button.text(), button.attributes("aria-pressed")])).toEqual([
            ["All", "false"], ["Running 2", "true"], ["Failed 0", "false"],
        ])
    })

    it("emits the clicked value", async () => {
        const chips = mount(FilterChips, {props: {label: "Filter", options: OPTIONS, modelValue: "all"}})
        await chips.findAll("button")[2]!.trigger("click")
        expect(chips.emitted("update:modelValue")).toEqual([["failed"]])
    })
})
