import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {flushPromises, mount} from "@vue/test-utils"
import {clearToken, NO_LOGIN_TOKEN, setToken} from "../api"
import {sessionLock} from "../sessionLock"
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

async function mountSection() {
    const wrapper = mount(ScreenLockSettings)
    await flushPromises()
    return wrapper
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
})
