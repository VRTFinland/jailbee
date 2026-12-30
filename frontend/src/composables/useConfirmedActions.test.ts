import {mount} from "@vue/test-utils"
import {defineComponent, h, reactive} from "vue"
import {describe, expect, it, vi} from "vitest"
import {DASHBOARD, type Dashboard} from "../dashboard"
import type {ActionMenuItem} from "../protocol"
import {useConfirmedActions} from "./useConfirmedActions"

function harness() {
    const runMenuItemTracked = vi.fn(() => new Promise<{entryId: number}>(() => {}))
    let actions!: ReturnType<typeof useConfirmedActions<boolean>>
    mount(defineComponent({setup() { actions = useConfirmedActions<boolean>(() => "work-main", "Failed."); return () => h("i") }}),
        {global: {provide: {[DASHBOARD as symbol]: {state: reactive({actionEntries: []}), runMenuItemTracked} as unknown as Dashboard}}})
    return {actions, runMenuItemTracked}
}
const item = (extra: Partial<ActionMenuItem> = {}) => ({id: "signed", label: "Mount docs", ...extra}) as ActionMenuItem
const expected = {value: true, confirmed: () => false, unconfirmed: "Not seen."}

describe("useConfirmedActions", () => {
    it("never sends an action the server refuses", () => {
        const {actions, runMenuItemTracked} = harness()
        void actions.run("docs", item({disabled: true, reason: "Not allowed"}), expected)
        expect(runMenuItemTracked).not.toHaveBeenCalled()
        expect(actions.pending.value.size).toBe(0)
    })

    it("sends one action at a time for a key", () => {
        const {actions, runMenuItemTracked} = harness()
        void actions.run("docs", item(), expected)
        void actions.run("docs", item(), expected)
        void actions.run("ssh", item(), expected)
        expect(runMenuItemTracked).toHaveBeenCalledTimes(2)
    })
})
