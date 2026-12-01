import {enableAutoUnmount, mount} from "@vue/test-utils"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {defineComponent} from "vue"
import {clearToken, setToken} from "../api"
import {SessionLockStore, type LockStatus} from "../sessionLock"
import {ACTIVITY_THROTTLE_MS, useActivityReporter} from "./useActivityReporter"

enableAutoUnmount(afterEach)

const UNLOCKED: LockStatus = {state: "unlocked", idle_seconds: 60, forced: false, device_name: "tab"}
const LOCKED: LockStatus = {...UNLOCKED, state: "locked"}

function json(status: number, body: unknown): Response {
    return new Response(JSON.stringify(body), {status, headers: {"Content-Type": "application/json"}})
}

describe("useActivityReporter", () => {
    let store: SessionLockStore
    let calls: string[]
    let answer: (url: string) => Response

    beforeEach(() => {
        vi.useFakeTimers()
        setToken("tok")
        store = new SessionLockStore()
        store.state.status = {...UNLOCKED}
        calls = []
        answer = () => json(200, UNLOCKED)
        vi.stubGlobal("fetch", vi.fn(async (url: string) => {
            calls.push(url)
            return answer(url)
        }))
    })
    afterEach(() => {
        vi.useRealTimers()
        vi.unstubAllGlobals()
        clearToken()
    })

    function mountReporter() {
        return mount(defineComponent({setup() { useActivityReporter(store) }, template: "<div/>"}))
    }
    const reports = () => calls.filter((url) => url === "/api/session/lock/activity").length
    const fire = (type: string, target: EventTarget = document) => target.dispatchEvent(new Event(type, {bubbles: true}))

    it.each(["pointerdown", "pointermove", "keydown", "wheel", "touchstart", "touchmove"])("reports a %s", async (type) => {
        mountReporter()
        fire(type)
        await vi.advanceTimersByTimeAsync(0)
        expect(reports()).toBe(1)
    })

    it("does not report a programmatic scroll, of the window or of an inner element", async () => {
        mountReporter()
        const inner = document.createElement("div")
        document.body.append(inner)
        inner.dispatchEvent(new Event("scroll"))
        fire("scroll")
        window.dispatchEvent(new Event("scroll"))
        await vi.advanceTimersByTimeAsync(0)
        expect(reports()).toBe(0)
        inner.remove()
    })

    it("reports a wheel over an inner element", async () => {
        mountReporter()
        const inner = document.createElement("div")
        document.body.append(inner)
        inner.dispatchEvent(new Event("wheel"))
        await vi.advanceTimersByTimeAsync(0)
        expect(reports()).toBe(1)
        inner.remove()
    })

    it("throttles to one report per 30 seconds", async () => {
        mountReporter()
        fire("pointerdown")
        fire("keydown")
        fire("pointermove")
        await vi.advanceTimersByTimeAsync(ACTIVITY_THROTTLE_MS - 1)
        fire("keydown")
        await vi.advanceTimersByTimeAsync(0)
        expect(reports()).toBe(1)

        await vi.advanceTimersByTimeAsync(1)
        fire("keydown")
        await vi.advanceTimersByTimeAsync(0)
        expect(reports()).toBe(2)
    })

    it("sends nothing while locked", async () => {
        store.state.status = {...LOCKED}
        mountReporter()
        fire("pointerdown")
        fire("keydown")
        await vi.advanceTimersByTimeAsync(ACTIVITY_THROTTLE_MS * 3)
        expect(calls).toEqual([])
    })

    it("sends nothing when the session has no lock", async () => {
        store.state.status = {...UNLOCKED, state: "none", idle_seconds: null}
        mountReporter()
        fire("pointerdown")
        await vi.advanceTimersByTimeAsync(0)
        expect(calls).toEqual([])
    })

    it("stops listening when unmounted", async () => {
        const wrapper = mountReporter()
        wrapper.unmount()
        fire("pointerdown")
        await vi.advanceTimersByTimeAsync(0)
        expect(calls).toEqual([])
    })

    it("treats a 423 answer to a report as the lock arriving", async () => {
        answer = (url) => url === "/api/session/lock" ? json(200, LOCKED) : json(423, {detail: "locked"})
        mountReporter()
        fire("pointerdown")
        await vi.advanceTimersByTimeAsync(0)
        expect(store.state.status?.state).toBe("locked")
    })

    it("asks the server for the lock once the idle time passes without interaction", async () => {
        answer = (url) => json(200, url === "/api/session/lock" ? LOCKED : UNLOCKED)
        mountReporter()
        fire("pointerdown")
        await vi.advanceTimersByTimeAsync(59_000)
        expect(calls).not.toContain("/api/session/lock")

        await vi.advanceTimersByTimeAsync(2_000)
        expect(calls).toContain("/api/session/lock")
        expect(store.state.status?.state).toBe("locked")
    })

    it("does not ask while the person keeps interacting", async () => {
        mountReporter()
        for (let i = 0; i < 5; i++) {
            fire("pointerdown")
            await vi.advanceTimersByTimeAsync(40_000)
        }
        expect(calls).not.toContain("/api/session/lock")
    })

    it("does not count a request of its own as interaction", async () => {
        mountReporter()
        await store.refresh()
        await vi.advanceTimersByTimeAsync(ACTIVITY_THROTTLE_MS * 2)
        expect(reports()).toBe(0)
    })
})
