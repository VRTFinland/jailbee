import {describe, expect, it} from "vitest"
import type {CardRoute, CardSession} from "../../../protocol"
import {modelEvidence, modelLabel} from "./sessionModel"

const route = (source: CardRoute["source"], more: Partial<CardRoute> = {}): CardRoute => ({source, route: null, profile: null, builtin: false, ...more})
const of = (model: string | null, evidence: CardRoute | null): CardSession =>
    ({agent: "claude", state: "busy", activity_age_seconds: 1, model, route: evidence})

describe("modelLabel", () => {
    it.each([
        ["claude-opus-4-1-20250805", "Opus"], ["claude-sonnet-4-5-20250929", "Sonnet"], ["claude-3-5-haiku-20241022", "Haiku"],
        ["claude-opus-5-5[1m]", "Opus"], ["gpt-5", "gpt-5"], ["my-opus-clone", "my-opus-clone"],
    ])("shortens only a recognised native id: %s", (model, label) => {
        expect(modelLabel(of(model, route("native")))).toBe(label)
    })
    it.each([
        ["sol-high", "sol-h"], ["terra-medium", "terra-m"], ["terra-low", "terra-l"], ["astra", "astra"],
    ])("contracts the built-in route %s for display", (key, label) => {
        expect(modelLabel(of("jb.codex.capable", route("current_mapping", {route: key, profile: "codex", builtin: true})))).toBe(label)
        expect(modelLabel(of("jb.route", route("route", {route: key, builtin: true})))).toBe(label)
    })
    it("keeps a custom route key whole, even one that ends like a built-in", () => {
        expect(modelLabel(of("jb.route", route("route", {route: "terra-review-medium"})))).toBe("terra-review-medium")
        expect(modelLabel(of("jb.route", route("route", {route: "sol-high"})))).toBe("sol-high")
    })
    it("says ? when nothing was observed or the alias resolves to nothing, never a guess", () => {
        expect(modelLabel(of(null, null))).toBe("?")
        expect(modelLabel(of("jb.old.capable", route("unresolved")))).toBe("?")
        expect(modelLabel(of("claude-opus-5-5", null))).toBe("?")
    })
})

describe("modelEvidence", () => {
    it("gives the full observed id and says where a route comes from", () => {
        expect(modelEvidence(of("claude-opus-4-1-20250805", route("native")))).toEqual(["Last observed model: claude-opus-4-1-20250805"])
        expect(modelEvidence(of("jb.route.sol-high", route("route", {route: "sol-high", builtin: true}))))
            .toEqual(["Last observed model: jb.route.sol-high", "Route named by that model: sol-high"])
        expect(modelEvidence(of(null, null))).toEqual(["Model not reported"])
        expect(modelEvidence(of("jb.gone", route("unresolved")))).toEqual(["Last observed model: jb.gone", "Route unknown in the current configuration"])
    })
    it("words a current mapping as today's configuration, not as what ran", () => {
        const lines = modelEvidence(of("jb.codex.standard", route("current_mapping", {route: "terra-medium", profile: "codex", builtin: true})))
        expect(lines).toEqual(["Last observed model: jb.codex.standard", "Current mapping in profile codex: terra-medium (it may have changed since)"])
        expect(lines.join(" ")).not.toMatch(/\bran\b|\bserved\b|\bused\b/)
    })
})
