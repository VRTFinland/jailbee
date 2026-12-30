import {describe, expect, it} from "vitest"
import {sessionsTooltip} from "./sessionLabel"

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
