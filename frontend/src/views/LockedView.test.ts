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
})
