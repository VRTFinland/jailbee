import {mount} from "@vue/test-utils"
import {describe, expect, it} from "vitest"
import SessionPill from "./SessionPill.vue"
import {sortSessions} from "./status"

// The terminal dashboard's AGENT marks (lifecycle._AGENT_GLYPHS): one glyph per
// state, so the states read apart without colour (e-ink).
describe("SessionPill", () => {
    it.each([
        ["waiting", "◆", "waiting", "waiting for you"],
        ["busy", "●", "busy", "working"],
        ["shell", "◐", "shell", "shell"],
        ["idle", "○", "idle", "idle"],
        ["error:quota", "✖", "error", "API error: quota"],
    ])("draws %s as %s with its age and the state word only in the tooltip", (state, glyph, status, word) => {
        const pill = mount(SessionPill, {props: {state, age: 125, agent: "claude"}})
        expect(pill.get(".session-pill-glyph").text()).toBe(glyph)
        expect(pill.get(".session-pill-glyph").attributes("aria-hidden")).toBe("true")
        expect(pill.get(".session-pill-age").text()).toBe("2m")
        expect(pill.attributes("data-state")).toBe(status)
        expect(pill.text()).toBe(`${glyph}2m`)
        expect(pill.attributes("role")).toBe("img")
        expect(pill.attributes("aria-label")).toBe(`claude: ${word}, 2m`)
        expect(pill.attributes("title")).toBe(`claude: ${word}, 2m`)
    })

    it.each([[0, "0s"], [59, "59s"], [3599, "59m"], [3600, "1h"], [86399, "23h"], [86400, "1d"]])("words age %ss as %s", (age, text) => {
        expect(mount(SessionPill, {props: {state: "busy", age}}).get(".session-pill-age").text()).toBe(text)
    })

    it("keeps an unknown state readable and omits an unknown age", () => {
        const pill = mount(SessionPill, {props: {state: "mystery", age: null}})
        expect(pill.attributes("data-state")).toBe("unknown")
        expect(pill.get(".session-pill-glyph").text()).toBe("?")
        expect(pill.find(".session-pill-age").exists()).toBe(false)
        expect(pill.attributes("aria-label")).toBe("mystery")
    })

    it("marks a recently idle session bright, and only an idle one", () => {
        expect(mount(SessionPill, {props: {state: "idle", age: 1, recentIdle: true}}).attributes("data-recent")).toBe("true")
        expect(mount(SessionPill, {props: {state: "idle", age: 1}}).attributes("data-recent")).toBeUndefined()
        expect(mount(SessionPill, {props: {state: "busy", age: 1, recentIdle: true}}).attributes("data-recent")).toBeUndefined()
    })

    it("holds a trailing marker in its marker slot", () => {
        const pill = mount(SessionPill, {props: {state: "waiting", age: 1}, slots: {marker: "<b class=\"mark\">⧗</b>"}})
        expect(pill.get(".session-pill-marker .mark").text()).toBe("⧗")
        expect(mount(SessionPill, {props: {state: "waiting", age: 1}}).find(".session-pill-marker").exists()).toBe(false)
    })
})

describe("sortSessions", () => {
    const s = (state: string, activity_age_seconds: number | null) => ({state, activity_age_seconds})
    it("orders by the core's urgency: error, waiting, busy, shell, idle, then unknown", () => {
        const sorted = sortSessions([s("idle", 1), s("mystery", 1), s("shell", 1), s("busy", 1), s("waiting", 1), s("error:quota", 1)])
        expect(sorted.map(x => x.state)).toEqual(["error:quota", "waiting", "busy", "shell", "idle", "mystery"])
    })
    it("puts the longest wait first and otherwise the latest change first, undated last", () => {
        expect(sortSessions([s("waiting", 10), s("waiting", null), s("waiting", 300)]).map(x => x.activity_age_seconds)).toEqual([300, 10, null])
        expect(sortSessions([s("idle", 5400), s("idle", null), s("idle", 240)]).map(x => x.activity_age_seconds)).toEqual([240, 5400, null])
    })
    it("does not reorder its input", () => {
        const input = [s("idle", 1), s("waiting", 1)]
        sortSessions(input)
        expect(input.map(x => x.state)).toEqual(["idle", "waiting"])
    })
})
