import {describe, expect, it} from "vitest"
import {FOOTER_SLOTS, narrowTitleSpan, titleSpan, type FooterSlot} from "./footerTitle"

const wide = (...occupied: FooterSlot[]) => titleSpan(new Set(occupied))
const narrow = (...occupied: FooterSlot[]) => narrowTitleSpan(new Set(occupied))

describe("The footer's free span", () => {
    it("shares out the whole width", () => { expect(FOOTER_SLOTS.reduce((sum, slot) => sum + slot.share, 0)).toBe(100) })
    it("is the whole footer when nothing is in it", () => { expect(wide()).toEqual({first: "pr", last: "outbox", share: 100}) })
    it("follows a pull request", () => { expect(wide("pr")).toEqual({first: "conflict", last: "outbox", share: 80}) })
    it("takes the wider side of an occupant", () => {
        expect(wide("children")).toBeNull()
        expect(wide("failure")).toEqual({first: "children", last: "outbox", share: 60})
        expect(wide("inbox")).toEqual({first: "pr", last: "children", share: 72})
    })
    it("joins only neighbouring places", () => { expect(wide("conflict", "inbox")).toBeNull() })
    it("needs at least half, and exactly half is enough", () => {
        const slots = [{name: "pr", share: 50}, {name: "conflict", share: 1}, {name: "failure", share: 49}] as const
        expect(titleSpan(new Set(["conflict"]), slots)).toEqual({first: "pr", last: "pr", share: 50})
        expect(titleSpan(new Set(["pr"]), [{name: "pr", share: 51}, {name: "conflict", share: 49}])).toBeNull()
    })
    it("takes the first of equal runs", () => {
        expect(titleSpan(new Set(["conflict"]), [{name: "pr", share: 50}, {name: "conflict", share: 0}, {name: "failure", share: 50}])).toMatchObject({first: "pr", last: "pr"})
    })
    it("is gone when every place is taken", () => { expect(wide("pr", "conflict", "failure", "children", "inbox", "outbox")).toBeNull() })
})

describe("In two rows", () => {
    it("uses the second row, or the whole footer when it is empty", () => {
        expect(narrow()).toEqual({first: "pr", last: "outbox", share: 100})
        expect(narrow("pr", "failure")).toEqual({first: "children", last: "outbox", share: 60})
    })
    it("does not bend round the end of a row", () => {
        expect(narrow("outbox")).toBeNull()
        expect(wide("outbox")).toEqual({first: "pr", last: "inbox", share: 86})
    })
})
