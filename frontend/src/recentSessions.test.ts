import {beforeEach, describe, expect, it, vi} from "vitest"
import {liveSessions, recordSession, recentSessions, type LiveSession} from "./recentSessions"
import type {FrontPageView} from "./protocol"

const session = (id: string, age: number, state: LiveSession["state"] = "idle"): LiveSession => ({prefix: "repo", agent: "claude", id, container: "box", state, age, title: id})

describe("recent sessions", () => {
    beforeEach(() => localStorage.clear())
    it("orders live sessions by open time, excludes current and fills by activity", () => {
        for (const [i, id] of ["a", "b", "c", "d"].entries()) recordSession({prefix: "repo", agent: "claude", id}, i)
        expect(recentSessions([session("a", 5), session("b", 4), session("c", 3), session("d", 2), session("e", 1)], {prefix: "repo", agent: "claude", id: "d"}).map(s => s.id)).toEqual(["c", "b", "a", "e"])
        expect(recentSessions([session("a", 5), session("e", 1)], null).map(s => s.id)).toEqual(["a", "e"])
    })
    it("fills from activity without history, with unknown ages last", () => {
        expect(recentSessions([session("slow", 50), {...session("unknown", 0), age: null}, session("fast", 1)], null).map(s => s.id)).toEqual(["fast", "slow", "unknown"])
    })
    it("identifies sessions by repository and agent as well as id", () => {
        const one = session("same", 1)
        const otherRepo = {...one, prefix: "other"}
        const otherAgent = {...one, agent: "codex"}
        recordSession(otherRepo, 1)
        recordSession(otherAgent, 2)
        expect(recentSessions([one, otherRepo, otherAgent], one)).toEqual([otherAgent, otherRepo])
    })
    it("selects only live identifiable sessions from dashboard state", () => {
        const view = {repos: [{prefix: "repo", containers: [{name: "box", card: {sessions: [
            {agent: "claude", state: "waiting", session_id: "a", title: "Question", activity_age_seconds: 2},
            {agent: "claude", state: "busy", session_id: "b", activity_age_seconds: 1},
            {agent: "claude", state: "idle", session_id: "c", activity_age_seconds: null},
            {agent: "claude", state: "shell", session_id: "shell", activity_age_seconds: 3},
            {agent: "claude", state: "error:quota", session_id: "quota", activity_age_seconds: 4},
            {agent: "claude", state: "future-live-state", session_id: "future", activity_age_seconds: 0},
            {agent: "claude", state: "idle", session_id: null, activity_age_seconds: 0},
        ]}}]}]} as FrontPageView
        const live = liveSessions(view)
        expect(live.map(s => s.id)).toEqual(["a", "b", "c", "shell", "quota", "future"])
        expect(live[1].title).toBe("claude")
        expect(recentSessions(live, {prefix: "repo", agent: "claude", id: "a"}).map(s => s.id)).toEqual(["future", "b", "shell", "quota", "c"])
    })
    it("evicts old opens so they fall back to activity", () => {
        for (let i = 0; i < 101; i++) recordSession({prefix: "repo", agent: "claude", id: String(i)}, i)
        expect(recentSessions([session("0", 10), session("new", 1)], null).map(s => s.id)).toEqual(["new", "0"])
        expect(recentSessions([session("1", 10), session("new", 1)], null).map(s => s.id)).toEqual(["1", "new"])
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
