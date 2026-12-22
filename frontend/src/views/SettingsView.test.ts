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
        expect(wrapper.get('nav[aria-label="Breadcrumb"] button[aria-label="JailBee"]').attributes('aria-haspopup')).toBe('dialog')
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
        await wrapper.get('input[aria-label="Content width"]').setValue("115")
        expect(settings.contentWidth).toBe(115)
        expect(readItem("jailbee.contentWidth")).toBe("115")
        expect(document.documentElement.style.getPropertyValue("--content-width")).toBe("115ch")
        wrapper.unmount()
    })

    it("remembers horizontal position while full width disables its control", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        const position = wrapper.get('input[aria-label="Horizontal position"]')
        expect((position.element as HTMLInputElement).value).toBe("50")
        await position.setValue("0")
        reloadSettings()
        expect(settings.contentPosition).toBe(0)
        await wrapper.get('input[aria-label="Content width"]').setValue("125")
        expect((position.element as HTMLInputElement).disabled).toBe(true)
        await wrapper.get('input[aria-label="Content width"]').setValue("80")
        expect((position.element as HTMLInputElement).value).toBe("0")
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

    it("switches e-ink mode and restores the selected theme", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        await wrapper.get("input[name=theme][value=dark]").setValue(true)
        expect(wrapper.find("input[name=theme][value=eink]").exists()).toBe(false)
        await wrapper.get('[role=switch][aria-label="E-ink mode"]').trigger("click")
        expect(document.documentElement.dataset.theme).toBe("eink")
        expect(document.documentElement.dataset.profile).toBe("eink")
        expect(wrapper.find("input[name=theme]").exists()).toBe(false)
        await wrapper.get('[role=switch][aria-label="E-ink mode"]').trigger("click")
        expect(document.documentElement.dataset.theme).toBe("dark")
        expect(document.documentElement.dataset.profile).toBe("normal")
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

    it("lets the user turn off live filtering", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        for (const label of ["Show only live sessions"]) {
            const toggle = wrapper.get(`[role="switch"][aria-label="${label}"]`)
            expect(toggle.attributes("aria-checked")).toBe("true")
            await toggle.trigger("click")
        }
        reloadSettings()
        expect(settings.liveSessionsOnly).toBe(false)
        wrapper.unmount()
    })

    it("turns the default conversation container card off from the Sessions group", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        const toggle = wrapper.get('[role="switch"][aria-label="Container card in conversations"]')
        expect(toggle.attributes("aria-checked")).toBe("true")
        await toggle.trigger("click")
        reloadSettings()
        expect(settings.sessionContainerCard).toBe(false)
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

    it("offers Reader motion speeds and remembers the selection", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        const select = wrapper.get('select[aria-label="Reader motion"]')
        expect(select.findAll("option").map(option => option.text())).toEqual(["Off", "Fast", "Normal", "Slow"])
        expect((select.element as HTMLSelectElement).value).toBe("fast")
        await select.setValue("slow")
        expect(settings.readerSpeed).toBe("slow")
        expect(readItem("jailbee.readerSpeed")).toBe("slow")
        reloadSettings()
        expect(settings.readerSpeed).toBe("slow")
        wrapper.unmount()
    })

    it("offers Toast duration and stores the choice", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        const select = wrapper.get('select[aria-label="Toast duration"]')
        expect(select.findAll("option").map(option => option.text())).toEqual(["5 s", "10 s", "20 s", "Until dismissed"])
        expect((select.element as HTMLSelectElement).value).toBe("10")
        await select.setValue("until-dismissed")
        expect(settings.toastDuration).toBe("until-dismissed")
        expect(readItem("jailbee.toastDuration")).toBe("until-dismissed")
        await select.setValue("10")
        expect(settings.toastDuration).toBe(10)
    })

    it("defaults Menu order to recently used and stores the choice", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        const select = wrapper.get('select[aria-label="Menu order"]')
        expect(select.findAll("option").map(option => option.text())).toEqual(["Recently used", "Agent activity", "Name"])
        expect((select.element as HTMLSelectElement).value).toBe("recent")
        await select.setValue("name")
        expect(settings.menuOrder).toBe("name")
        expect(readItem("jailbee.menuOrder")).toBe("name")
        await select.setValue("recent")
    })

    it("puts the details pane on the right by default and stores another side", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        const select = wrapper.get('select[aria-label="Details pane"]')
        expect(select.findAll("option").map(option => option.text())).toEqual(["Right", "Bottom", "Auto"])
        expect((select.element as HTMLSelectElement).value).toBe("right")
        await select.setValue("auto")
        expect(settings.detailsPaneSide).toBe("auto")
        expect(readItem("jailbee.detailsPaneSide")).toBe("auto")
        await select.setValue("right")
    })

    it("offers page step percentages only for e-ink and remembers the selection", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        expect(wrapper.find('[aria-label="Page step"]').exists()).toBe(false)
        await wrapper.get('[role=switch][aria-label="E-ink mode"]').trigger("click")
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

    it("runs preview scripts by default and remembers when they are disabled", async () => {
        const wrapper = mount(SettingsView, {global: {stubs: {RouterLink: true, QuickSettings: true}}})
        const toggle = wrapper.get('[role="switch"][aria-label="Run scripts in HTML previews"]')
        expect(toggle.attributes('aria-checked')).toBe('true')
        await toggle.trigger('click')
        reloadSettings()
        expect(settings.runArtifactScripts).toBe(false)
        expect(readItem('jailbee.runArtifactScripts')).toBe('0')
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

    it("signs out from settings and disconnects the dashboard", async () => {
        const fetchMock = vi.fn(async (url: string) => url === '/api/session/notifications'
            ? new Response(JSON.stringify({browser_enabled: false, enabled_types: ['waiting'], toast_types: ['questions', 'waiting', 'action_failed', 'agent']})) : url === "/api/session"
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
            ? new Response(JSON.stringify({browser_enabled: false, enabled_types: ['waiting'], toast_types: ['questions', 'waiting', 'action_failed', 'agent']})) : url === "/api/session"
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
                if (url === '/api/session/notifications') return new Response(JSON.stringify({browser_enabled: false, enabled_types: ['waiting'], toast_types: ['questions', 'waiting', 'action_failed', 'agent']}))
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
