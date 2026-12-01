import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {flushPromises, mount} from "@vue/test-utils"
import {createMemoryHistory, createRouter} from "vue-router"
import {clearToken, NO_LOGIN_TOKEN, setToken} from "../api"
import {PIN_LOCKOUT_REASON, sessionLock} from "../sessionLock"
import ScreenLockSettings from "./ScreenLockSettings.vue"

function json(status: number, body: unknown): Response {
    return new Response(JSON.stringify(body), {status, headers: {"Content-Type": "application/json"}})
}

const NONE = {state: "none", idle_seconds: null, forced: false, device_name: "Kitchen tablet"}
const ON = {state: "unlocked", idle_seconds: 1800, forced: false, device_name: "Kitchen tablet"}

function serve(routes: Record<string, (init?: RequestInit) => Response>) {
    const mock = vi.fn(async (url: string, init?: RequestInit) => {
        const key = `${init?.method ?? "GET"} ${url}`
        const handler = routes[key]
        if (!handler) throw new Error(`unexpected fetch ${key}`)
        return handler(init)
    })
    vi.stubGlobal("fetch", mock)
    return mock
}

function makeRouter() {
    const stub = {template: "<div />"}
    return createRouter({
        history: createMemoryHistory(),
        routes: [
            {path: "/", name: "home", component: stub},
            {path: "/login", name: "login", component: stub},
        ],
    })
}

async function mountSection() {
    const router = makeRouter()
    await router.push("/")
    const wrapper = mount(ScreenLockSettings, {global: {plugins: [router]}})
    await flushPromises()
    return Object.assign(wrapper, {router})
}

describe("ScreenLockSettings", () => {
    beforeEach(() => {
        setToken("tok")
        sessionLock.reset()
    })
    afterEach(() => {
        clearToken()
        sessionLock.reset()
    })

    it("is not shown when the server runs without login", async () => {
        serve({"GET /api/session/lock": () => json(409, {detail: "The screen lock needs login turned on"})})

        const wrapper = await mountSection()

        expect(wrapper.find("fieldset").exists()).toBe(false)
    })

    it("asks nothing and shows nothing on a login-off dashboard", async () => {
        setToken(NO_LOGIN_TOKEN)
        const mock = serve({})

        const wrapper = await mountSection()

        expect(wrapper.find("fieldset").exists()).toBe(false)
        expect(mock).not.toHaveBeenCalled()
    })

    it("offers a PIN twice and an idle time, ten minutes by default, when off", async () => {
        serve({"GET /api/session/lock": () => json(200, NONE)})

        const wrapper = await mountSection()

        expect(wrapper.get("legend").text()).toBe("Screen lock")
        expect(wrapper.findAll("input[type=password]")).toHaveLength(2)
        expect((wrapper.get("select").element as HTMLSelectElement).value).toBe("600")
        expect(wrapper.findAll("option").map(o => o.attributes("value"))).toEqual(["60", "300", "600", "1800", "3600"])
        expect(wrapper.get("[data-test=lock-on]").attributes("data-variant")).toBe("tonal")
        expect(wrapper.find("[data-test=lock-now]").exists()).toBe(false)
    })

    it("refuses PINs that differ or are not 4-12 digits, without asking the server", async () => {
        const mock = serve({"GET /api/session/lock": () => json(200, NONE)})
        const wrapper = await mountSection()
        const [first, second] = wrapper.findAll("input[type=password]")

        await first.setValue("2468")
        await second.setValue("2469")
        await wrapper.get("form").trigger("submit")
        await flushPromises()
        expect(wrapper.text()).toContain("The PINs do not match.")

        await first.setValue("246")
        await second.setValue("246")
        await wrapper.get("form").trigger("submit")
        await flushPromises()
        expect(wrapper.text()).toContain("4–12 digits")
        expect(mock.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(0)
    })

    it("turns the lock on with the chosen idle time and then shows it on", async () => {
        const mock = serve({
            "GET /api/session/lock": () => json(200, NONE),
            "POST /api/session/lock": () => json(200, ON),
        })
        const wrapper = await mountSection()
        const [first, second] = wrapper.findAll("input[type=password]")

        await first.setValue("2468")
        await second.setValue("2468")
        await wrapper.get("select").setValue("1800")
        await wrapper.get("form").trigger("submit")
        await flushPromises()

        const post = mock.mock.calls.find(([, init]) => init?.method === "POST")
        expect(JSON.parse(post![1]!.body as string)).toEqual({pin: "2468", idle_seconds: 1800})
        expect(wrapper.text()).toContain("On · locks after 30 minutes idle")
        expect(wrapper.find("input[type=password]").exists()).toBe(false)
        expect(wrapper.get("[data-test=lock-now]").attributes("data-variant")).toBe("tonal")
    })

    it("Lock now locks the session", async () => {
        serve({
            "GET /api/session/lock": () => json(200, ON),
            "POST /api/session/lock/now": () => json(200, {...ON, state: "locked", forced: true}),
        })
        const wrapper = await mountSection()

        await wrapper.get("[data-test=lock-now]").trigger("click")
        await flushPromises()

        expect(sessionLock.state.status?.state).toBe("locked")
    })

    describe("when on", () => {
        const post = (mock: ReturnType<typeof serve>) =>
            mock.mock.calls.filter(([, init]) => init?.method === "POST").map(([url, init]) => [url, JSON.parse(init!.body as string)])

        it("offers Lock now tonal beside Change… and Remove lock… as text buttons", async () => {
            serve({"GET /api/session/lock": () => json(200, ON)})

            const wrapper = await mountSection()

            expect(wrapper.get("[data-test=lock-now]").attributes("data-variant")).toBe("tonal")
            expect(wrapper.get("[data-test=lock-change]").attributes("data-variant")).toBe("text")
            expect(wrapper.get("[data-test=lock-remove]").attributes("data-variant")).toBe("text")
        })

        it("opens one change form with the current idle time chosen, and Cancel closes it", async () => {
            serve({"GET /api/session/lock": () => json(200, ON)})
            const wrapper = await mountSection()

            await wrapper.get("[data-test=lock-change]").trigger("click")

            expect(wrapper.findAll("input[type=password]")).toHaveLength(3)
            expect((wrapper.get("select").element as HTMLSelectElement).value).toBe("1800")
            expect(wrapper.get("[data-test=lock-save]").attributes("data-variant")).toBe("tonal")
            await wrapper.get("[data-test=lock-cancel]").trigger("click")
            expect(wrapper.find("[data-test=lock-change-form]").exists()).toBe(false)
            expect(wrapper.find("[data-test=lock-now]").exists()).toBe(true)
        })

        it("changes only the idle time and sends no new PIN", async () => {
            const mock = serve({
                "GET /api/session/lock": () => json(200, ON),
                "POST /api/session/lock/change": () => json(200, {...ON, idle_seconds: 60}),
            })
            const wrapper = await mountSection()
            await wrapper.get("[data-test=lock-change]").trigger("click")

            await wrapper.get("input[name=lock-current-pin]").setValue("2468")
            await wrapper.get("select").setValue("60")
            await wrapper.get("form").trigger("submit")
            await flushPromises()

            expect(post(mock)).toEqual([["/api/session/lock/change", {current_pin: "2468", new_pin: null, idle_seconds: 60}]])
            expect(wrapper.text()).toContain("On · locks after 1 minute idle")
            expect(wrapper.find("form").exists()).toBe(false)
        })

        it("changes the PIN only, needs it twice, and drops every PIN from the form", async () => {
            const mock = serve({
                "GET /api/session/lock": () => json(200, ON),
                "POST /api/session/lock/change": () => json(200, ON),
            })
            const wrapper = await mountSection()
            await wrapper.get("[data-test=lock-change]").trigger("click")
            await wrapper.get("input[name=lock-current-pin]").setValue("2468")
            await wrapper.get("input[name=lock-pin]").setValue("9753")
            await wrapper.get("input[name=lock-pin-repeat]").setValue("9754")
            await wrapper.get("form").trigger("submit")
            await flushPromises()
            expect(wrapper.text()).toContain("The PINs do not match.")
            expect(post(mock)).toHaveLength(0)

            await wrapper.get("input[name=lock-pin-repeat]").setValue("9753")
            await wrapper.get("form").trigger("submit")
            await flushPromises()

            expect(post(mock)).toEqual([["/api/session/lock/change", {current_pin: "2468", new_pin: "9753", idle_seconds: null}]])
            expect(wrapper.html()).not.toContain("9753")
        })

        it("refuses a change that changes nothing, and a missing current PIN, without asking the server", async () => {
            const mock = serve({"GET /api/session/lock": () => json(200, ON)})
            const wrapper = await mountSection()
            await wrapper.get("[data-test=lock-change]").trigger("click")

            await wrapper.get("form").trigger("submit")
            await flushPromises()
            expect(wrapper.text()).toContain("Enter the current PIN.")

            await wrapper.get("input[name=lock-current-pin]").setValue("2468")
            await wrapper.get("form").trigger("submit")
            await flushPromises()
            expect(wrapper.text()).toContain("Enter a new PIN or choose another idle time.")
            expect(post(mock)).toHaveLength(0)
        })

        it("shows a wrong current PIN with the attempts left, keeps the form and clears the PIN", async () => {
            serve({
                "GET /api/session/lock": () => json(200, ON),
                "POST /api/session/lock/change": () => json(403, {detail: "wrong_pin", attempts_remaining: 4, retry_after: 0}),
            })
            const wrapper = await mountSection()
            await wrapper.get("[data-test=lock-change]").trigger("click")
            await wrapper.get("input[name=lock-current-pin]").setValue("1357")
            await wrapper.get("select").setValue("60")
            await wrapper.get("form").trigger("submit")
            await flushPromises()

            expect(wrapper.text()).toContain("Wrong PIN. 4 attempts left before this device is logged out.")
            expect((wrapper.get("input[name=lock-current-pin]").element as HTMLInputElement).value).toBe("")
            expect(wrapper.find("[data-test=lock-change-form]").exists()).toBe(true)
        })

        it("disables Save during the server's wait and says for how long", async () => {
            serve({
                "GET /api/session/lock": () => json(200, ON),
                "POST /api/session/lock/change": () => json(403, {detail: "wrong_pin", attempts_remaining: 3, retry_after: 4}),
            })
            const wrapper = await mountSection()
            await wrapper.get("[data-test=lock-change]").trigger("click")
            await wrapper.get("input[name=lock-current-pin]").setValue("1357")
            await wrapper.get("select").setValue("60")
            await wrapper.get("form").trigger("submit")
            await flushPromises()

            expect(wrapper.get("[data-test=lock-wait]").text()).toContain("Try again in 4 s.")
            expect(wrapper.get("[data-test=lock-save]").attributes("disabled")).toBeDefined()
            wrapper.unmount()
        })

        it("asks for the current PIN before removing, with a danger button", async () => {
            const mock = serve({
                "GET /api/session/lock": () => json(200, ON),
                "POST /api/session/lock/remove": () => json(200, {...NONE}),
            })
            const wrapper = await mountSection()

            await wrapper.get("[data-test=lock-remove]").trigger("click")
            expect(wrapper.text()).toContain("Remove the lock from this device?")
            expect(wrapper.get("[data-test=lock-remove-confirm]").attributes("data-variant")).toBe("danger")
            await wrapper.get("form").trigger("submit")
            await flushPromises()
            expect(post(mock)).toHaveLength(0)

            await wrapper.get("input[name=lock-current-pin]").setValue("2468")
            await wrapper.get("form").trigger("submit")
            await flushPromises()

            expect(post(mock)).toEqual([["/api/session/lock/remove", {current_pin: "2468"}]])
            expect(sessionLock.state.status?.state).toBe("none")
            expect(wrapper.find("[data-test=lock-now]").exists()).toBe(false)
            expect(wrapper.find("[data-test=lock-on]").exists()).toBe(true)
        })

        it("shows a wrong PIN on the remove confirmation and keeps the lock", async () => {
            serve({
                "GET /api/session/lock": () => json(200, ON),
                "POST /api/session/lock/remove": () => json(403, {detail: "wrong_pin", attempts_remaining: 2, retry_after: 0}),
            })
            const wrapper = await mountSection()
            await wrapper.get("[data-test=lock-remove]").trigger("click")
            await wrapper.get("input[name=lock-current-pin]").setValue("1357")
            await wrapper.get("form").trigger("submit")
            await flushPromises()

            expect(wrapper.text()).toContain("Wrong PIN. 2 attempts left")
            expect(sessionLock.state.status?.state).toBe("unlocked")
        })

        it.each(["change", "remove"])("a revoked session from the %s form ends on the login view with the lockout reason", async form => {
            serve({
                "GET /api/session/lock": () => json(200, ON),
                [`POST /api/session/lock/${form}`]: () => json(401, {detail: "lock_revoked"}),
            })
            const wrapper = await mountSection()
            await wrapper.get(`[data-test=lock-${form}]`).trigger("click")
            await wrapper.get("input[name=lock-current-pin]").setValue("1357")
            if (form === "change") await wrapper.get("select").setValue("60")
            await wrapper.get("form").trigger("submit")
            await flushPromises()

            expect(wrapper.router.currentRoute.value.name).toBe("login")
            expect(wrapper.router.currentRoute.value.query.reason).toBe(PIN_LOCKOUT_REASON)
        })
    })
})
