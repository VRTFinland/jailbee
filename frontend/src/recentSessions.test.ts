import {beforeEach, describe, expect, it, vi} from "vitest"
import {recordSession, recentSessions, type LiveSession} from "./recentSessions"

const session = (id: string, age: number, state: LiveSession["state"] = "idle"): LiveSession => ({prefix: "repo", agent: "claude", id, container: "box", state, age, title: id})

describe("recent sessions", () => {
    beforeEach(() => localStorage.clear())
    it("orders live sessions by open time, excludes current and fills by activity", () => {
        for (const [i, id] of ["a", "b", "c", "d"].entries()) recordSession({prefix: "repo", agent: "claude", id}, i)
        expect(recentSessions([session("a", 5), session("b", 4), session("c", 3), session("d", 2), session("e", 1)], {prefix: "repo", agent: "claude", id: "d"}).map(s => s.id)).toEqual(["c", "b", "a"])
        expect(recentSessions([session("a", 5), session("e", 1)], null).map(s => s.id)).toEqual(["a", "e"])
    })
    it("bounds history and survives unavailable storage", () => {
        for (let i = 0; i < 110; i++) recordSession({prefix: "repo", agent: "claude", id: String(i)}, i)
        expect(JSON.parse(localStorage.getItem("jailbee.recentSessions")!).length).toBeLessThanOrEqual(100)
        const getter = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked") })
        const setter = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked") })
        expect(() => recordSession({prefix: "repo", agent: "claude", id: "x"}, 1)).not.toThrow()
        expect(recentSessions([session("a", 5), session("b", 1)], null).map(s => s.id)).toEqual(["b", "a"])
        getter.mockRestore()
        setter.mockRestore()
    })
})
