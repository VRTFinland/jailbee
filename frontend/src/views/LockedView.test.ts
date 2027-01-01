import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {flushPromises, mount} from "@vue/test-utils"
import {createMemoryHistory} from "vue-router"
import {clearToken, getToken, setToken} from "../api"
import {createAppRouter} from "../router"
import {bindSessionLock, sessionLock} from "../sessionLock"
import LockedView from "./LockedView.vue"

function json(status: number, body: unknown): Response {
    return new Response(JSON.stringify(body), {status, headers: {"Content-Type": "application/json"}})
}

const LOCKED = {state: "locked", idle_seconds: 600, forced: true, device_name: "Kitchen tablet"}
const UNLOCKED = {...LOCKED, state: "unlocked", forced: false}

function serve(routes: Record<string, (init?: RequestInit) => Response>) {
    const mock = vi.fn(async (url: string, init?: RequestInit) => {
        const handler = routes[url]
        if (!handler) throw new Error(`unexpected fetch ${url}`)
        return handler(init)
    })
    vi.stubGlobal("fetch", mock)
    return mock
}

async function mountLocked() {
    const router = createAppRouter(createMemoryHistory(), {lock: sessionLock})
    const unbind = bindSessionLock(sessionLock, null, router)
    await router.push("/repos/alpha")
    await router.isReady()
    const wrapper = mount(LockedView, {global: {plugins: [router]}})
    await flushPromises()
    return {wrapper, router, unbind}
}

describe("LockedView", () => {
    let unbind = () => {}
    beforeEach(() => {
        setToken("tok")
        sessionLock.reset()
    })
    afterEach(() => {
        unbind()
        clearToken()
        sessionLock.reset()
    })

    it("names the device and asks for a masked numeric PIN", async () => {
        serve({"/api/mode": () => json(200, {mode: "dashboard"}), "/api/session/lock": () => json(200, LOCKED)})
        const mounted = await mountLocked()
        unbind = mounted.unbind

        expect(mounted.router.currentRoute.value.name).toBe("locked")
        expect(mounted.wrapper.get("h1").text()).toBe("JailBee is locked")
        expect(mounted.wrapper.get("[data-test=lock-device]").text()).toBe("Kitchen tablet")
        const input = mounted.wrapper.get("input[name=pin]")
        expect(input.attributes("type")).toBe("password")
        expect(input.attributes("inputmode")).toBe("numeric")
        expect(input.attributes("autocomplete")).toBe("off")
        expect(mounted.wrapper.find("[aria-label='Quick settings']").exists()).toBe(false)
    })

    it("enables Unlock from the fourth digit", async () => {
        serve({"/api/mode": () => json(200, {mode: "dashboard"}), "/api/session/lock": () => json(200, LOCKED)})
        const mounted = await mountLocked()
        unbind = mounted.unbind
        const unlock = () => mounted.wrapper.get("button[type=submit]")

        expect(unlock().attributes("disabled")).toBeDefined()
        await mounted.wrapper.get("input[name=pin]").setValue("246")
        expect(unlock().attributes("disabled")).toBeDefined()
        await mounted.wrapper.get("input[name=pin]").setValue("2468")
        expect(unlock().attributes("disabled")).toBeUndefined()
        await mounted.wrapper.get("input[name=pin]").setValue("24a8")
        expect(unlock().attributes("disabled")).toBeDefined()
    })

    it("shows a wrong PIN, clears the field and stays", async () => {
        serve({
            "/api/mode": () => json(200, {mode: "dashboard"}),
            "/api/session/lock": () => json(200, LOCKED),
            "/api/session/lock/unlock": () => json(403, {detail: "wrong_pin", attempts_remaining: null, retry_after: 0}),
        })
        const mounted = await mountLocked()
        unbind = mounted.unbind

        await mounted.wrapper.get("input[name=pin]").setValue("1357")
        await mounted.wrapper.get("form").trigger("submit")
        await flushPromises()

        expect(mounted.wrapper.get("[role=alert]").text()).toContain("Wrong PIN")
        expect((mounted.wrapper.get("input[name=pin]").element as HTMLInputElement).value).toBe("")
        expect(mounted.router.currentRoute.value.name).toBe("locked")
    })

    it("returns where the tab was after the right PIN", async () => {
        serve({
            "/api/mode": () => json(200, {mode: "dashboard"}),
            "/api/session/lock": () => json(200, LOCKED),
            "/api/session/lock/unlock": () => json(200, UNLOCKED),
        })
        const mounted = await mountLocked()
        unbind = mounted.unbind

        await mounted.wrapper.get("input[name=pin]").setValue("2468")
        await mounted.wrapper.get("form").trigger("submit")
        await flushPromises()

        expect(mounted.router.currentRoute.value.fullPath).toBe("/repos/alpha")
    })

    it("returns where the tab was when its own look finds the session unlocked already (#289)", async () => {
        let current: object = LOCKED
        serve({"/api/mode": () => json(200, {mode: "dashboard"}), "/api/session/lock": () => json(200, current)})
        const router = createAppRouter(createMemoryHistory(), {lock: sessionLock})
        unbind = bindSessionLock(sessionLock, null, router)
        await router.push("/repos/alpha")
        expect(router.currentRoute.value.name).toBe("locked")
        current = UNLOCKED

        mount(LockedView, {global: {plugins: [router]}})
        await flushPromises()

        expect(router.currentRoute.value.fullPath).toBe("/repos/alpha")
    })

    it("an unlock heard of during its own look leaves for where the tab was, and stays there (#289)", async () => {
        const answers: ((res: Response) => void)[] = []
        let held = false
        vi.stubGlobal("fetch", vi.fn((url: string) => {
            if (url === "/api/mode") return Promise.resolve(json(200, {mode: "dashboard"}))
            if (!held) return Promise.resolve(json(200, LOCKED))
            return new Promise<Response>(resolve => { answers.push(resolve) })
        }))
        const router = createAppRouter(createMemoryHistory(), {lock: sessionLock})
        unbind = bindSessionLock(sessionLock, null, router)
        await router.push("/repos/alpha")
        await flushPromises()
        expect(router.currentRoute.value.name).toBe("locked")
        held = true
        mount(LockedView, {global: {plugins: [router]}})
        const heard = sessionLock.heardUnlock()

        answers[1]!(json(200, UNLOCKED))
        await heard
        await flushPromises()
        expect(router.currentRoute.value.fullPath).toBe("/repos/alpha")
        answers[0]!(json(200, LOCKED))
        await flushPromises()

        expect(sessionLock.state.status?.state).toBe("unlocked")
        expect(router.currentRoute.value.fullPath).toBe("/repos/alpha")
    })

    it("opens the front page for a session that was not locked", async () => {
        serve({"/api/mode": () => json(200, {mode: "dashboard"}), "/api/session/lock": () => json(200, UNLOCKED)})
        const router = createAppRouter(createMemoryHistory(), {lock: sessionLock})
        unbind = bindSessionLock(sessionLock, null, router)
        await router.push("/locked")
        mount(LockedView, {global: {plugins: [router]}})
        await flushPromises()

        expect(router.currentRoute.value.fullPath).toBe("/")
    })

    it("Log out ends the session and opens the login page", async () => {
        const mock = serve({
            "/api/mode": () => json(200, {mode: "dashboard"}),
            "/api/session/lock": () => json(200, LOCKED),
            "/api/logout": () => json(200, {ok: true}),
            "/api/auth/methods": () => json(200, {methods: ["pin"]}),
        })
        const mounted = await mountLocked()
        unbind = mounted.unbind

        await mounted.wrapper.get("[data-test=lock-logout]").trigger("click")
        await flushPromises()

        expect(mock.mock.calls.some(([url]) => url === "/api/logout")).toBe(true)
        expect(getToken()).toBeNull()
        expect(mounted.router.currentRoute.value.name).toBe("login")
    })

    it("names the attempts left after a wrong PIN", async () => {
        serve({
            "/api/mode": () => json(200, {mode: "dashboard"}),
            "/api/session/lock": () => json(200, LOCKED),
            "/api/session/lock/unlock": () => json(403, {detail: "wrong_pin", attempts_remaining: 3, retry_after: 0}),
        })
        const mounted = await mountLocked()
        unbind = mounted.unbind

        await mounted.wrapper.get("input[name=pin]").setValue("1357")
        await mounted.wrapper.get("form").trigger("submit")
        await flushPromises()

        expect(mounted.wrapper.get("[role=alert]").text()).toBe("Wrong PIN. 3 attempts left before this device is logged out.")
    })

    for (const [status, detail] of [[403, "wrong_pin"], [429, "backoff"]] as const) {
        it(`disables Unlock with a countdown during the server's wait (${status})`, async () => {
            vi.useFakeTimers({toFake: ["setInterval", "clearInterval", "Date"]})
            try {
                serve({
                    "/api/mode": () => json(200, {mode: "dashboard"}),
                    "/api/session/lock": () => json(200, LOCKED),
                    "/api/session/lock/unlock": () => json(status, {detail, attempts_remaining: 2, retry_after: 3.2}),
                })
                const mounted = await mountLocked()
                unbind = mounted.unbind
                const unlock = () => mounted.wrapper.get("button[type=submit]")

                await mounted.wrapper.get("input[name=pin]").setValue("1357")
                await mounted.wrapper.get("form").trigger("submit")
                await flushPromises()
                await mounted.wrapper.get("input[name=pin]").setValue("2468")

                expect(unlock().text()).toBe("Try again in 4 s")
                expect(unlock().attributes("disabled")).toBeDefined()
                await vi.advanceTimersByTimeAsync(1000)
                expect(unlock().text()).toBe("Try again in 3 s")
                await vi.advanceTimersByTimeAsync(3000)
                expect(unlock().text()).toBe("Unlock")
                expect(unlock().attributes("disabled")).toBeUndefined()
                expect(mounted.wrapper.get("[role=alert]").text()).toContain("2 attempts left")
            } finally {
                vi.useRealTimers()
            }
        })
    }

    it("lands on the login page with the reason after the last wrong PIN", async () => {
        serve({
            "/api/mode": () => json(200, {mode: "dashboard"}),
            "/api/session/lock": () => json(200, LOCKED),
            "/api/session/lock/unlock": () => json(401, {detail: "lock_revoked"}),
            "/api/auth/methods": () => json(200, {methods: ["pin"]}),
        })
        const mounted = await mountLocked()
        unbind = mounted.unbind

        await mounted.wrapper.get("input[name=pin]").setValue("1357")
        await mounted.wrapper.get("form").trigger("submit")
        await flushPromises()

        expect(getToken()).toBeNull()
        expect(mounted.router.currentRoute.value.name).toBe("login")
        expect(mounted.router.currentRoute.value.query.reason).toBe("pin_lockout")
    })

    it("lands on the login page without a reason when the session is gone otherwise", async () => {
        serve({
            "/api/mode": () => json(200, {mode: "dashboard"}),
            "/api/session/lock": () => json(200, LOCKED),
            "/api/session/lock/unlock": () => json(401, {detail: "Missing or invalid token"}),
            "/api/auth/methods": () => json(200, {methods: ["pin"]}),
        })
        const mounted = await mountLocked()
        unbind = mounted.unbind

        await mounted.wrapper.get("input[name=pin]").setValue("1357")
        await mounted.wrapper.get("form").trigger("submit")
        await flushPromises()

        expect(mounted.router.currentRoute.value.name).toBe("login")
        expect(mounted.router.currentRoute.value.query.reason).toBeUndefined()
    })
})
