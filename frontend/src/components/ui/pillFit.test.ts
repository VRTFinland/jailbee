import {describe, expect, it} from "vitest"
import {fitPills, NARROW_CARD_PX, sessionsTooltip} from "./pillFit"

const base = {gap: 4, chip: 30}
describe("fitPills", () => {
    it("shows every pill when they fit the budget, with no fold", () => {
        expect(fitPills({...base, widths: [50, 50, 50], budget: 160, narrow: false})).toBe(3)
    })
    it("folds the least urgent pills, keeping room for the +N chip", () => {
        // 50+4+50 = 104, +4+30 chip = 138 <= 140; a third pill would need 192.
        expect(fitPills({...base, widths: [50, 50, 50, 50], budget: 140, narrow: false})).toBe(2)
        expect(fitPills({...base, widths: [50, 50, 50, 50], budget: 137, narrow: false})).toBe(1)
    })
    it("lets the last pill take the room the chip would have used when nothing is folded", () => {
        expect(fitPills({...base, widths: [50, 50], budget: 104, narrow: false})).toBe(2)
        expect(fitPills({...base, widths: [50, 50], budget: 103, narrow: false})).toBe(1)
    })
    it("always keeps the most urgent pill, however small the budget", () => {
        expect(fitPills({...base, widths: [50, 50], budget: 0, narrow: false})).toBe(1)
    })
    it("shows exactly one pill on a narrow card, even when all would fit", () => {
        expect(fitPills({...base, widths: [10, 10, 10], budget: 999, narrow: true})).toBe(1)
    })
    it("has nothing to fold without sessions", () => {
        expect(fitPills({...base, widths: [], budget: 100, narrow: false})).toBe(0)
    })
    it("calls a card narrow below 300px", () => { expect(NARROW_CARD_PX).toBe(300) })
})

describe("sessionsTooltip", () => {
    it("lists every session, one per line, with state and age", () => {
        expect(sessionsTooltip([
            {agent: "a", state: "waiting", activity_age_seconds: 300},
            {agent: undefined, state: "busy", activity_age_seconds: null},
        ])).toBe("a: waiting for you, 5m\nworking")
    })
})
