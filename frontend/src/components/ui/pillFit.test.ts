import {afterEach, describe, expect, it, vi} from "vitest"
import {fitPills, narrowCard, sessionsTooltip} from "./pillFit"
import {CARD_PHONE_PX} from "./breakpoints"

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
})

describe("narrowCard", () => {
    // A viewport of `width` px answering `(width < Npx)` queries the way a browser does.
    const viewport = (width: number) => vi.stubGlobal("matchMedia", (query: string) => {
        const limit = /\(width < (\d+)px\)/.exec(query)
        return {matches: !!limit && width < Number(limit[1]), media: query}
    })
    afterEach(() => { vi.unstubAllGlobals() })

    it("calls a card narrow below 300px", () => {
        viewport(1280)
        expect(narrowCard(299)).toBe(true)
        expect(narrowCard(300)).toBe(false)
    })

    it("folds every card where the container panel turns into a bottom sheet", () => {
        expect(CARD_PHONE_PX).toBe(768)
        viewport(700)
        expect(narrowCard(400)).toBe(true)
        viewport(768)
        expect(narrowCard(400)).toBe(false)
    })
})

describe("sessionsTooltip", () => {
    it("lists every session, one per line, with state and age", () => {
        expect(sessionsTooltip([
            {agent: "a", state: "waiting", activity_age_seconds: 300},
            {agent: undefined, state: "busy", activity_age_seconds: null},
        ])).toBe("a: waiting for you, 5m\nworking")
    })
    it("adds a cooling or cold prompt cache with its exact age", () => {
        expect(sessionsTooltip([
            {agent: "a", state: "waiting", activity_age_seconds: 250, cache_state: "cooling", cache_age_seconds: 250},
            {state: "idle", activity_age_seconds: 4000, cache_state: "cold", cache_age_seconds: 4000},
            {state: "busy", activity_age_seconds: 5, cache_state: "warm", cache_age_seconds: 5},
        ])).toBe("a: waiting for you, 4m; prompt cache cooling, last model call 4m 10s ago\nidle, 1h; prompt cache cold, last model call 1h 6m ago\nworking, 5s")
    })
})
