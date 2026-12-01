import {beforeEach, describe, expect, it, vi} from "vitest"
import {flushPromises, mount} from "@vue/test-utils"
import {Dashboard, DASHBOARD, type SocketLike} from "../dashboard"
import SettingsView from "./SettingsView.vue"
import SettingsPanel from "../components/SettingsPanel.vue"
import {readItem} from "../storage"
import {reloadSettings, settings, startSettings} from "../settings"

describe("SettingsView", () => {
    it("keeps the root breadcrumb before Settings", () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: {template: '<a><slot /></a>'}, QuickSettings: true}}})
        expect(wrapper.findAll('nav[aria-label="Breadcrumb"] a').map(link => link.text())).toEqual(["JailBee"])
        expect(wrapper.get('nav h1').text()).toBe('Settings')
        wrapper.unmount()
    })
    beforeEach(() => {
        vi.stubGlobal("matchMedia", () => ({matches: false, addEventListener() {}, removeEventListener() {}}))
        reloadSettings()
        startSettings(document.documentElement)
    })

    it("lets the user select and remember the content width", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        await wrapper.get('select[aria-label="Content width"]').setValue("wide")
        expect(settings.contentWidth).toBe("wide")
        expect(readItem("jailbee.contentWidth")).toBe("wide")
        expect(document.documentElement.style.getPropertyValue("--content-width")).toBe("80rem")
        wrapper.unmount()
    })

    it("lets the user select and remember an interface scale", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        await wrapper.get('select[aria-label="Interface scale"]').setValue("120")
        expect(document.documentElement.style.getPropertyValue("--interface-scale")).toBe("1.2")
        reloadSettings()
        expect(settings.interfaceScale).toBe(120)
        wrapper.unmount()
    })

    it("offers no palette choice", () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        expect(wrapper.find('input[name=palette]').exists()).toBe(false)
        wrapper.unmount()
    })

    it("switching the theme sets data-theme on the document", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        await wrapper.get("input[name=theme][value=dark]").setValue(true)
        expect(document.documentElement.dataset.theme).toBe("dark")
        await wrapper.get("input[name=theme][value=eink]").setValue(true)
        expect(document.documentElement.dataset.theme).toBe("eink")
    })

    it("offers only light and e-ink themes under the e-ink profile", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        const themes = () => wrapper.findAll("input[name=theme]").map(input => input.attributes("value"))
        expect(themes()).toEqual(["auto", "light", "dark", "eink"])
        await wrapper.get("input[name=profile][value=eink]").setValue(true)
        expect(themes()).toEqual(["light", "eink"])
        await wrapper.get("input[name=profile][value=normal]").setValue(true)
        expect(themes()).toEqual(["auto", "light", "dark", "eink"])
        wrapper.unmount()
    })

    it("picking the e-ink theme selects the e-ink profile", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        await wrapper.get("input[name=theme][value=eink]").setValue(true)
        expect((wrapper.get("input[name=profile][value=eink]").element as HTMLInputElement).checked).toBe(true)
        wrapper.unmount()
    })

    it("shows the key and code of the last keydown and stores nothing", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}, attachTo: document.body})
        const row = () => wrapper.get("[data-key-diagnostic]").text()
        expect(row()).toContain("Press a key")
        const before = JSON.stringify({...localStorage})
        window.dispatchEvent(new KeyboardEvent("keydown", {key: "PageDown", code: "PageDown"}))
        await wrapper.vm.$nextTick()
        expect(row()).toContain("PageDown")
        window.dispatchEvent(new KeyboardEvent("keydown", {key: "a", code: "KeyA"}))
        await wrapper.vm.$nextTick()
        expect(row()).toContain("key: a")
        expect(row()).toContain("code: KeyA")
        expect(JSON.stringify({...localStorage})).toBe(before)
        wrapper.unmount()
        window.dispatchEvent(new KeyboardEvent("keydown", {key: "z", code: "KeyZ"}))
    })

    it("lets the user turn off live filtering and direct opening", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        for (const label of ["Show only live sessions", "Open the only live session directly"]) {
            const toggle = wrapper.get(`[role="switch"][aria-label="${label}"]`)
            expect(toggle.attributes("aria-checked")).toBe("true")
            await toggle.trigger("click")
        }
        reloadSettings()
        expect(settings.liveSessionsOnly).toBe(false)
        expect(settings.openOnlyLiveSession).toBe(false)
        wrapper.unmount()
    })

    it("defaults Agent context to hidden and stores the choice", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        expect((wrapper.get('select[aria-label="Agent context"]').element as HTMLSelectElement).value).toBe("hidden")
        await wrapper.get('select[aria-label="Agent context"]').setValue("collapsed")
        expect(settings.agentContext).toBe("collapsed")
        expect(readItem("jailbee.agentContext")).toBe("collapsed")
        await wrapper.get('select[aria-label="Agent context"]').setValue("hidden")
    })

    it("offers page step percentages only for e-ink and remembers the selection", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        expect(wrapper.find('[aria-label="Page step"]').exists()).toBe(false)
        await wrapper.get("input[name=profile][value=eink]").setValue(true)
        const select = wrapper.get('[aria-label="Page step"]')
        // The removed page-controls choice (bar, side, indicator) stays gone.
        expect(wrapper.text()).not.toContain("Page controls")
        expect(select.findAll("option").map(option => option.text())).toEqual(["100 %", "90 %", "75 %", "66 %", "50 %"])
        expect((select.element as HTMLSelectElement).value).toBe("100")
        await select.setValue("75")
        expect(settings.pageStep).toBe(75)
        expect(readItem("jailbee.pageStep")).toBe("75")
        reloadSettings()
        expect(settings.pageStep).toBe(75)
    })

    it("toggles a preference when its visible label is clicked", async () => {
        const wrapper = mount(SettingsView, {attachTo: document.body, global: {stubs: {RouterLink: true, QuickSettings: true}}})
        const label = wrapper.findAll("label").find(label => label.text() === "Show thinking")!
        expect(label).toBeDefined()
        ;(label.element as HTMLLabelElement).click()
        await flushPromises()
        expect(settings.showThinking).toBe(true)
        wrapper.unmount()
    })

    it("edits font sizes and the thinking toggle", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        await wrapper.get("input.body-size").setValue("19")
        await wrapper.get("input.code-size").setValue("13")
        await wrapper.get('[role="switch"][aria-label="Show thinking"]').trigger("click")
        expect(settings.bodyFontSize).toBe(19)
        expect(settings.codeFontSize).toBe(13)
        expect(settings.showThinking).toBe(true)
    })

    it("chooses the display profile independently of the theme", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        await wrapper.get("input[name=profile][value=eink]").setValue(true)
        expect(document.documentElement.dataset.profile).toBe("eink")
        await wrapper.get("input[name=theme][value=light]").setValue(true)
        expect(document.documentElement.dataset.profile).toBe("eink")
        await wrapper.get("input[name=profile][value=normal]").setValue(true)
        expect(document.documentElement.dataset.profile).toBe("normal")
    })

    it("signs out from settings and disconnects the dashboard", async () => {
        const fetchMock = vi.fn(async (url: string) => url === '/api/session/notifications'
            ? new Response(JSON.stringify({browser_enabled: false, enabled_types: ['waiting']})) : url === "/api/session"
            ? new Response(JSON.stringify({device_name: "Reader"}), {status: 200})
            : new Response(JSON.stringify({ok: true}), {status: 200}))
        vi.stubGlobal("fetch", fetchMock)
        const {createMemoryHistory, createRouter} = await import("vue-router")
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: "/", name: "front", component: {template: "<div />"}},
            {path: "/settings", component: SettingsView},
            {path: "/login", name: "login", component: {template: "<div>Login</div>"}},
        ]})
        await router.push("/settings")
        const stop = vi.fn()
        const dashboard = new Dashboard((): SocketLike => ({start() {}, stop, send() {}}))
        dashboard.start()
        const wrapper = mount(SettingsView, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}, stubs: {QuickSettings: true}}})
        await flushPromises()
        const button = wrapper.findAll("button").find(item => item.text() === "Log out")!
        expect(button).toBeDefined()
        await button.trigger("click")
        await flushPromises()
        expect(fetchMock.mock.calls.some(([url]) => url === "/api/logout")).toBe(true)
        expect(stop).toHaveBeenCalled()
        expect(router.currentRoute.value.name).toBe("login")
        wrapper.unmount()
    })

    it("replaces the drawer history entry when logout succeeds", async () => {
        vi.stubGlobal("fetch", vi.fn(async (url: string) => new Response(JSON.stringify(url === "/api/session" ? {device_name: "Reader"} : {ok: true}), {status: 200})))
        const {createMemoryHistory, createRouter} = await import("vue-router")
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: "/", name: "front", component: {template: "<div />"}},
            {path: "/login", name: "login", component: {template: "<div />"}},
        ]})
        await router.push("/")
        history.replaceState({...history.state, jailbeeSettings: "/"}, "")
        const wrapper = mount(SettingsPanel, {props: {inDrawer: true}, global: {plugins: [router]}})
        await flushPromises()
        await wrapper.findAll("button").find(item => item.text() === "Log out")!.trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.name).toBe("login")
        expect(history.state.jailbeeSettings).toBeUndefined()
        wrapper.unmount()
    })

    it("reports a failed logout and lets the user retry without disconnecting", async () => {
        const fetchMock = vi.fn(async (url: string) => url === '/api/session/notifications'
            ? new Response(JSON.stringify({browser_enabled: false, enabled_types: ['waiting']})) : url === "/api/session"
            ? new Response(JSON.stringify({device_name: "Reader"}), {status: 200})
            : new Response("Unavailable", {status: 503}))
        vi.stubGlobal("fetch", fetchMock)
        const {createMemoryHistory, createRouter} = await import("vue-router")
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: "/", name: "front", component: {template: "<div />"}},
            {path: "/settings", component: SettingsView},
            {path: "/login", name: "login", component: {template: "<div />"}},
        ]})
        await router.push("/settings")
        const stop = vi.fn()
        const dashboard = new Dashboard((): SocketLike => ({start() {}, stop, send() {}}))
        dashboard.start()
        const wrapper = mount(SettingsView, {global: {plugins: [router], provide: {[DASHBOARD]: dashboard}, stubs: {QuickSettings: true}}})
        await flushPromises()
        const button = wrapper.findAll("button").find(item => item.text() === "Log out")!
        await button.trigger("click")
        await flushPromises()
        expect(wrapper.get('[role="alert"]').text()).toContain("log out")
        expect(stop).not.toHaveBeenCalled()
        expect(router.currentRoute.value.path).toBe("/settings")
        expect(button.attributes("disabled")).toBeUndefined()
        await button.trigger("click")
        await flushPromises()
        expect(fetchMock.mock.calls.filter(([url]) => url === "/api/logout")).toHaveLength(2)
        wrapper.unmount()
    })

    describe("session name", () => {
        function stubSessionFetch(name: string) {
            const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
                if (url === '/api/session/notifications') return new Response(JSON.stringify({browser_enabled: false, enabled_types: ['waiting']}))
                const body = init?.method === "PUT" ? JSON.parse(init.body as string) : {device_name: name}
                return new Response(JSON.stringify({device_name: body.device_name.trim()}), {
                    status: 200,
                    headers: {"Content-Type": "application/json"},
                })
            })
            vi.stubGlobal("fetch", fetchMock)
            return fetchMock
        }

        it("prefills the current name and has no product-name placeholder", async () => {
            stubSessionFetch("Firefox on Linux")
            const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
            await flushPromises()
            const input = wrapper.get("input[name=device]")
            expect(wrapper.text()).toContain("Name shown in Settings and in jailbee remote web auth")
            expect((input.element as HTMLInputElement).value).toBe("Firefox on Linux")
            expect(input.attributes("placeholder")).toBeUndefined()
        })

        it("renames the session and updates the quick-settings device live", async () => {
            const fetchMock = stubSessionFetch("Firefox on Linux")
            const dashboard = new Dashboard((): SocketLike => ({start() {}, stop() {}, send() {}}))
            dashboard.state.device = "Firefox on Linux"
            const wrapper = mount(SettingsView, {
                global: {stubs: {RouterLink: true, QuickSettings: true}, provide: {[DASHBOARD]: dashboard}},
            })
            await flushPromises()

            await wrapper.get("input[name=device]").setValue("  Hall tablet ")
            await wrapper.get("form.rename").trigger("submit")
            await flushPromises()

            const put = fetchMock.mock.calls.find(([, init]) => init?.method === "PUT")!
            expect(put[0]).toBe("/api/session")
            expect(JSON.parse(put[1]!.body as string)).toEqual({device_name: "Hall tablet"})
            expect(dashboard.state.device).toBe("Hall tablet")
        })

        it("refuses an empty name and wires the labelled field to its validation error", async () => {
            const fetchMock = stubSessionFetch("x")
            const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
            await flushPromises()
            const input = wrapper.get("input[name=device]")
            expect(input.attributes("aria-label") ?? input.attributes("aria-labelledby")).toBeTruthy()
            await input.setValue("   ")
            await wrapper.get("form.rename").trigger("submit")
            await flushPromises()
            expect(fetchMock.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(false)
            expect(wrapper.get("[role=alert]").text()).toContain("name")
            expect(input.attributes("aria-invalid")).toBe("true")
            expect(wrapper.get(`#${input.attributes("aria-describedby")!.split(" ").at(-1)}`).text()).toContain("name")
        })
    })
})
