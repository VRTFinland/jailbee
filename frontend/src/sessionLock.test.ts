import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory} from "vue-router"
import {apiFetch, clearToken, Locked, setToken, Unauthorized} from "./api"
import {Dashboard, type SocketLike} from "./dashboard"
import {createAppRouter} from "./router"
import {bindSessionLock, SessionLockStore, type LockStatus} from "./sessionLock"

function json(status: number, body: unknown): Response {
    return new Response(JSON.stringify(body), {status, headers: {"Content-Type": "application/json"}})
}

const LOCKED = {state: "locked", idle_seconds: 600, forced: true, device_name: "Kitchen tablet"}
const UNLOCKED = {...LOCKED, state: "unlocked", forced: false}

type Handler = (url: string, init?: RequestInit) => Response
function serve(routes: Record<string, Handler>) {
    const mock = vi.fn(async (url: string, init?: RequestInit) => {
        const handler = routes[url]
        if (!handler) throw new Error(`unexpected fetch ${url}`)
        return handler(url, init)
    })
    vi.stubGlobal("fetch", mock)
    return mock
}

class QuietSocket implements SocketLike {
    started = 0
    stopped = 0
    start() { this.started++ }
    stop() { this.stopped++ }
    send() { return true }
}

describe("sessionLock store", () => {
    let store: SessionLockStore
    let unwatch: () => void
    beforeEach(() => {
        setToken("tok")
        store = new SessionLockStore()
        unwatch = store.watchResponses()
    })
    afterEach(() => {
        unwatch()
        clearToken()
    })

    it("reads the session's lock status", async () => {
        serve({"/api/session/lock": () => json(200, UNLOCKED)})

        await store.refresh()

        expect(store.state.status?.state).toBe("unlocked")
        expect(store.state.available).toBe(true)
    })

    it("treats a stale token's signed_out answer like a 401", async () => {
        serve({"/api/session/lock": () => json(200, {state: "signed_out", idle_seconds: null, forced: false, device_name: ""})})

        await expect(store.refresh()).rejects.toBeInstanceOf(Unauthorized)
        expect(store.state.status).toBeNull()
    })

    it("is unavailable when the server has login off", async () => {
        serve({"/api/session/lock": () => json(409, {detail: "The screen lock needs login turned on"})})

        await store.refresh()

        expect(store.state.available).toBe(false)
        expect(store.state.status).toBeNull()
    })

    it("turns locked on any 423 answer and tells its listeners once", async () => {
        serve({"/api/files/roots": () => json(423, {detail: "locked"})})
        const locked = vi.fn()
        store.onLocked(locked)

        await expect(apiFetch("/api/files/roots")).rejects.toBeInstanceOf(Locked)
        await expect(apiFetch("/api/files/roots")).rejects.toBeInstanceOf(Locked)

        expect(store.state.status?.state).toBe("locked")
        expect(locked).toHaveBeenCalledTimes(1)
    })

    it("a 423 keeps the token, unlike a 401", async () => {
        serve({"/api/files/roots": () => json(423, {detail: "locked"})})

        await expect(apiFetch("/api/files/roots")).rejects.toBeInstanceOf(Locked)

        expect(localStorage.getItem("jailbee.token")).toBe("tok")
    })

    it("unlocks with the right PIN and tells its listeners", async () => {
        serve({
            "/api/session/lock": () => json(200, LOCKED),
            "/api/session/lock/unlock": () => json(200, UNLOCKED),
        })
        await store.refresh()
        const unlocked = vi.fn()
        store.onUnlocked(unlocked)

        const result = await store.unlock("2468")

        expect(result).toEqual({ok: true})
        expect(store.state.status?.state).toBe("unlocked")
        expect(unlocked).toHaveBeenCalledTimes(1)
    })

    it("stays locked on a wrong PIN and says so", async () => {
        serve({
            "/api/session/lock": () => json(200, LOCKED),
            "/api/session/lock/unlock": () => json(403, {detail: "wrong_pin", attempts_remaining: null, retry_after: 0}),
        })
        await store.refresh()
        const unlocked = vi.fn()
        store.onUnlocked(unlocked)

        const result = await store.unlock("1357")

        expect(result.ok).toBe(false)
        expect(store.state.status?.state).toBe("locked")
        expect(unlocked).not.toHaveBeenCalled()
        expect(localStorage.getItem("jailbee.token")).toBe("tok")
    })

    it("Lock now waits for an activity report still in flight, so it never meets a 423", async () => {
        // The press on Lock now is itself activity: its report must reach the
        // server before the lock, or the server answers it 423.
        let answerActivity!: (res: Response) => void
        const mock = vi.fn((url: string) => {
            if (url === "/api/session/lock/activity") return new Promise<Response>(resolve => { answerActivity = resolve })
            if (url === "/api/session/lock/now") return Promise.resolve(json(200, LOCKED))
            throw new Error(`unexpected fetch ${url}`)
        })
        vi.stubGlobal("fetch", mock)

        const reported = store.reportActivity()
        const locking = store.lockNow()
        await Promise.resolve()
        await Promise.resolve()

        expect(mock.mock.calls.map(([url]) => url)).toEqual(["/api/session/lock/activity"])
        answerActivity(json(200, UNLOCKED))
        await reported
        expect(await locking).toBeNull()
        expect(mock.mock.calls.map(([url]) => url)).toEqual(["/api/session/lock/activity", "/api/session/lock/now"])
    })

    /** Every status request waits for `answer(n, …)`; other routes answer at once. */
    function heldStatusRequests(routes: Record<string, () => Promise<Response> | Response> = {}) {
        const pending: ((res: Response) => void)[] = []
        vi.stubGlobal("fetch", vi.fn((url: string) => {
            if (url === "/api/session/lock") return new Promise<Response>(resolve => { pending.push(resolve) })
            const route = routes[url]
            if (!route) throw new Error(`unexpected fetch ${url}`)
            return Promise.resolve(route())
        }))
        return {pending, answer: (n: number, body: unknown) => pending[n]!(json(200, body))}
    }

    it("a late locked answer does not undo a newer unlocked one (#289)", async () => {
        const {answer} = heldStatusRequests()
        store.state.status = LOCKED as LockStatus
        const first = store.refresh()
        const second = store.refresh()

        answer(1, UNLOCKED)
        await second
        answer(0, LOCKED)
        await first

        expect(store.state.status?.state).toBe("unlocked")
    })

    it("a newer unlocked answer counts although an older locked one came first (#289)", async () => {
        const {answer} = heldStatusRequests()
        store.state.status = LOCKED as LockStatus
        const first = store.refresh()
        const second = store.refresh()

        answer(0, LOCKED)
        await first
        answer(1, UNLOCKED)
        await second

        expect(store.state.status?.state).toBe("unlocked")
    })

    it("a late locked answer does not undo this tab's own unlock (#289)", async () => {
        const {answer} = heldStatusRequests({"/api/session/lock/unlock": () => json(200, UNLOCKED)})
        store.state.status = LOCKED as LockStatus
        const asked = store.refresh()

        expect(await store.unlock("2468")).toEqual({ok: true})
        answer(0, LOCKED)
        await asked

        expect(store.state.status?.state).toBe("unlocked")
    })

    it("a late unlocked answer does not undo a lock heard of meanwhile (#289)", async () => {
        const {answer} = heldStatusRequests()
        store.state.status = UNLOCKED as LockStatus
        const asked = store.refresh()

        store.markLocked()
        answer(0, UNLOCKED)
        await asked

        expect(store.state.status?.state).toBe("locked")
    })

    for (const [now, state] of [[UNLOCKED, "unlocked"], [LOCKED, "locked"]] as const) {
        it(`asks again when the unlock overtakes Lock now's own answer: ${state} (#289)`, async () => {
            let answerLock!: (res: Response) => void
            const {pending, answer} = heldStatusRequests({"/api/session/lock/now": () => new Promise(resolve => { answerLock = resolve })})
            store.state.status = UNLOCKED as LockStatus
            const locked = vi.fn()
            store.onLocked(locked)
            const locking = store.lockNow()
            await vi.waitFor(() => expect(answerLock).toBeDefined())

            void store.heardUnlock()
            answerLock(json(200, LOCKED))
            await vi.waitFor(() => expect(pending).toHaveLength(2))
            expect(locked, "the overtaken answer itself locks nothing").not.toHaveBeenCalled()
            answer(1, now)

            expect(await locking).toBeNull()
            expect(store.state.status?.state).toBe(state)
        })
    }

    it("a late unlocked answer does not undo Lock now (#289)", async () => {
        const {answer} = heldStatusRequests({"/api/session/lock/now": () => json(200, LOCKED)})
        store.state.status = UNLOCKED as LockStatus
        const asked = store.refresh()

        expect(await store.lockNow()).toBeNull()
        answer(0, UNLOCKED)
        await asked

        expect(store.state.status?.state).toBe("locked")
    })

    for (const how of ["request", "activity report"] as const) {
        it(`a 423 overtaken by the unlock asks again and drops nothing: ${how} (#289)`, async () => {
            let refuse!: (res: Response) => void
            const late = () => new Promise<Response>(resolve => { refuse = resolve })
            const {pending, answer} = heldStatusRequests({"/api/files/roots": late, "/api/session/lock/activity": late})
            store.state.status = UNLOCKED as LockStatus
            const locked = vi.fn()
            store.onLocked(locked)
            const sent = how === "request" ? apiFetch("/api/files/roots").catch(() => undefined) : store.reportActivity()

            const heard = store.heardUnlock()
            answer(0, UNLOCKED)
            await heard
            refuse(json(423, {detail: "locked"}))
            await sent
            // The app's own `sessionLock` hears an `apiFetch` refusal and asks too.
            expect(pending.length).toBeGreaterThan(1)
            for (let n = 1; n < pending.length; n++) answer(n, UNLOCKED)
            await vi.waitFor(() => expect(store.state.status?.state).toBe("unlocked"))

            expect(locked).not.toHaveBeenCalled()
        })
    }

    it("an overtaken 423 still locks when the server cannot be asked again (#289)", async () => {
        let refuse!: (res: Response) => void
        let down = false
        vi.stubGlobal("fetch", vi.fn((url: string) => {
            if (url === "/api/files/roots") return new Promise<Response>(resolve => { refuse = resolve })
            return down ? Promise.reject(new TypeError("offline")) : Promise.resolve(json(200, UNLOCKED))
        }))
        store.state.status = UNLOCKED as LockStatus
        const sent = apiFetch("/api/files/roots").catch(() => undefined)
        await store.heardUnlock()
        down = true

        refuse(json(423, {detail: "locked"}))
        await sent

        await vi.waitFor(() => expect(store.state.status?.state).toBe("locked"))
    })

    for (const [name, respond] of [
        ["no answer", () => Promise.reject(new TypeError("offline"))],
        ["a server error", () => json(500, {})],
    ] as const) {
        it(`takes the server's word for an unlock when its status request gets ${name} (#289)`, async () => {
            vi.stubGlobal("fetch", vi.fn(async () => respond()))
            store.state.status = LOCKED as LockStatus
            const unlocked = vi.fn()
            store.onUnlocked(unlocked)

            await store.heardUnlock()

            expect(store.state.status?.state).toBe("unlocked")
            expect(unlocked).toHaveBeenCalledOnce()
        })
    }

    it("its own late unlock answer does not undo a lock heard of meanwhile (#289)", async () => {
        let answerUnlock!: (res: Response) => void
        const {pending, answer} = heldStatusRequests({"/api/session/lock/unlock": () => new Promise(resolve => { answerUnlock = resolve })})
        store.state.status = LOCKED as LockStatus
        const unlocked = vi.fn()
        store.onUnlocked(unlocked)
        const unlocking = store.unlock("2468")

        store.markLocked()
        answer(0, LOCKED)
        answerUnlock(json(200, UNLOCKED))
        await vi.waitFor(() => expect(pending).toHaveLength(2))
        answer(1, LOCKED)

        expect(await unlocking).toEqual({ok: true})
        expect(unlocked).not.toHaveBeenCalled()
        expect(store.state.status?.state).toBe("locked")
    })

    describe("recheck at the lock screen (#289)", () => {
        let asked: number
        /** What the next status requests get; the last one repeats. */
        let answers: (() => Response | Promise<Response>)[]
        const down = () => Promise.reject(new TypeError("offline"))
        beforeEach(() => {
            vi.useFakeTimers()
            asked = 0
            vi.stubGlobal("fetch", vi.fn(async (url: string) => {
                if (url !== "/api/session/lock") throw new Error(`unexpected fetch ${url}`)
                asked++
                return (answers.length > 1 ? answers.shift()! : answers[0]!)()
            }))
            store.state.status = LOCKED as LockStatus
        })
        afterEach(() => { vi.useRealTimers() })

        it("asks again after growing waits until the server answers", async () => {
            answers = [down, () => json(500, {}), down, () => json(200, UNLOCKED)]
            const unlocked = vi.fn()
            store.onUnlocked(unlocked)

            store.recheck(() => true)
            await vi.advanceTimersByTimeAsync(999)
            expect(asked).toBe(1)
            await vi.advanceTimersByTimeAsync(1)
            expect(asked).toBe(2)
            await vi.advanceTimersByTimeAsync(1_999)
            expect(asked).toBe(2)
            await vi.advanceTimersByTimeAsync(1)
            expect(asked).toBe(3)
            expect(unlocked).not.toHaveBeenCalled()
            await vi.advanceTimersByTimeAsync(5_000)

            expect(unlocked).toHaveBeenCalledOnce()
            await vi.advanceTimersByTimeAsync(3_600_000)
            expect(asked).toBe(4)
        })

        it("is over once the server says locked", async () => {
            answers = [() => json(200, LOCKED)]

            store.recheck(() => true)
            await vi.advanceTimersByTimeAsync(3_600_000)

            expect(asked).toBe(1)
            expect(store.state.status?.state).toBe("locked")
        })

        it("gives up in the end", async () => {
            answers = [down]

            store.recheck(() => true)
            await vi.advanceTimersByTimeAsync(3_600_000)

            expect(asked).toBe(7)
        })

        it("is over when the session is gone", async () => {
            answers = [() => json(401, {})]

            store.recheck(() => true)
            await vi.advanceTimersByTimeAsync(3_600_000)

            expect(asked).toBe(1)
        })

        it("leaves the lock screen although no answer ever said locked", async () => {
            store.state.status = null
            answers = [down, () => json(200, UNLOCKED)]
            const unlocked = vi.fn()
            store.onUnlocked(unlocked)

            store.recheck(() => true)
            await vi.advanceTimersByTimeAsync(1_000)

            expect(unlocked).toHaveBeenCalledOnce()
        })

        it("runs once, however often the socket reconnects", async () => {
            answers = [down]

            store.recheck(() => true)
            store.recheck(() => true)
            await vi.advanceTimersByTimeAsync(0)
            expect(asked).toBe(2)
            await vi.advanceTimersByTimeAsync(1_000)

            expect(asked).toBe(3)
        })

        const stops: Record<string, () => void> = {
            "stopRecheck": () => store.stopRecheck(),
            "reset": () => store.reset(),
            // Its own request fails too; the server's word alone ends the lock.
            "an unlock": () => { void store.heardUnlock() },
        }
        for (const [name, stop] of Object.entries(stops)) {
            for (const when of ["between two requests", "during a request"] as const) {
                it(`stops on ${name} ${when}`, async () => {
                    let fail!: () => void
                    answers = [when === "during a request" ? () => new Promise((_, reject) => { fail = () => reject(new TypeError("offline")) }) : down, down]
                    store.recheck(() => true)
                    await vi.advanceTimersByTimeAsync(0)

                    stop()
                    await vi.advanceTimersByTimeAsync(0)
                    const before = asked
                    if (when === "during a request") fail()
                    await vi.advanceTimersByTimeAsync(3_600_000)

                    expect(asked).toBe(before)
                })
            }
        }

        it("stops when it is no longer due", async () => {
            answers = [down]
            let due = true
            store.recheck(() => due)
            await vi.advanceTimersByTimeAsync(1_000)
            expect(asked).toBe(2)

            due = false
            await vi.advanceTimersByTimeAsync(3_600_000)

            expect(asked).toBe(2)
        })
    })

    it("sends the PIN only in the request body and keeps it out of storage", async () => {
        const mock = serve({
            "/api/session/lock": () => json(200, UNLOCKED),
            "/api/session/lock/now": () => json(200, LOCKED),
        })

        await store.configure("97531", 300)
        await store.lockNow()

        const configure = mock.mock.calls.find(([url, init]) => url === "/api/session/lock" && init?.method === "POST")
        expect(JSON.parse(configure![1]!.body as string)).toEqual({pin: "97531", idle_seconds: 300})
        expect(JSON.stringify({...localStorage}) + JSON.stringify({...sessionStorage})).not.toContain("97531")
        expect(store.state.status?.state).toBe("locked")
    })
})

describe("bindSessionLock", () => {
    let store: SessionLockStore
    let unwatch: () => void
    beforeEach(() => {
        setToken("tok")
        store = new SessionLockStore()
        unwatch = store.watchResponses()
    })
    afterEach(() => {
        unwatch()
        clearToken()
    })

    it("clears the dashboard and opens the lock screen on a 423, then returns after unlock", async () => {
        let current: object = UNLOCKED
        serve({
            "/api/mode": () => json(200, {mode: "dashboard"}),
            "/api/files/roots": () => { current = LOCKED; return json(423, {detail: "locked"}) },
            "/api/session/lock": () => json(200, current),
            "/api/session/lock/unlock": () => json(200, UNLOCKED),
        })
        const socket = new QuietSocket()
        const dashboard = new Dashboard(() => socket)
        dashboard.start()
        dashboard.state.device = "Kitchen tablet"
        dashboard.state.actionEntries = [{entry_id: 1} as never]
        const router = createAppRouter(createMemoryHistory(), {lock: store})
        await router.push("/repos/alpha")
        expect(router.currentRoute.value.name).toBe("repo")
        bindSessionLock(store, dashboard, router)

        await expect(apiFetch("/api/files/roots")).rejects.toBeInstanceOf(Locked)
        await vi.waitFor(() => expect(router.currentRoute.value.name).toBe("locked"))

        expect(dashboard.state.actionEntries).toEqual([])
        expect(socket.stopped).toBe(0)

        await store.unlock("2468")
        await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe("/repos/alpha"))
    })

    it("sends a reload of a locked session to the lock screen", async () => {
        serve({
            "/api/mode": () => json(200, {mode: "dashboard"}),
            "/api/session/lock": () => json(200, LOCKED),
        })
        const router = createAppRouter(createMemoryHistory(), {lock: store})

        await router.push("/repos/alpha")

        expect(router.currentRoute.value.name).toBe("locked")
        await router.push("/settings")
        expect(router.currentRoute.value.name).toBe("locked")
    })

    it("lets an unlocked or lock-less session through", async () => {
        serve({
            "/api/mode": () => json(200, {mode: "dashboard"}),
            "/api/session/lock": () => json(200, UNLOCKED),
        })
        const router = createAppRouter(createMemoryHistory(), {lock: store})

        await router.push("/repos/alpha")

        expect(router.currentRoute.value.name).toBe("repo")
    })
})
