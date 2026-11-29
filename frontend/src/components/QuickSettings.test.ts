import {config} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {flushPromises, mount} from "@vue/test-utils"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory, createRouter} from "vue-router"
import {getByRole} from "@testing-library/dom"
import {reloadSettings, settings} from "../settings"
import QuickSettings from "./QuickSettings.vue"
import {DASHBOARD, Dashboard} from "../dashboard"
import IconButton from "./ui/IconButton.vue"
import {ICON_PATHS} from "./ui/material-symbols/paths"


const mounted: {unmount(): void}[] = []
beforeEach(() => reloadSettings())
afterEach(() => { for (const wrapper of mounted.splice(0)) wrapper.unmount() })

async function menu(context: "containers" | "session" | null = null) {
    const router = createRouter({history: createMemoryHistory(), routes: [
        {path: "/", component: {template: "<div />"}},
        {path: "/settings", name: "settings", component: {template: "<div />"}},
    ]})
    await router.push("/")
    const wrapper = mount(QuickSettings, {props: {context}, attachTo: document.body, global: {plugins: [router]}})
    mounted.push(wrapper)
    await wrapper.get('button[aria-label="Quick settings"]').trigger("click")
    await flushPromises()
    return wrapper
}

describe("Quick settings", () => {
    it("offers the attributed container's server actions and runs their opaque id", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.actionsDisabled = false
        dashboard.state.actionMenus = {box: [{id: 'opaque-stop', label: 'Stop', section: 'Lifecycle', danger: true}]}
        const run = vi.spyOn(dashboard, 'runMenuItem')
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
        await router.push('/')
        const wrapper = mount(QuickSettings, {props: {context: 'session', container: 'box'}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await wrapper.get('[aria-label="Quick settings"]').trigger('click')
        await wrapper.findAll('button').find(button => button.text() === 'Container actions')!.trigger('click')
        await wrapper.findAll('button').find(button => button.text() === 'Stop')!.trigger('click')
        expect(run).toHaveBeenCalledWith('opaque-stop')
    })
    it("opens container view items instead of running them, and keeps a disabled one inert", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.actionsDisabled = false
        dashboard.state.fileRoots = [{name: 'box', path: '/home/dev/box', state: 'Running'}]
        const items = (filesDisabled: boolean) => [
            {id: 'files', label: 'Files', section: 'Open', danger: false, view: 'files' as const, ...(filesDisabled ? {disabled: true} : {})},
            {id: 'sessions', label: 'Sessions', section: 'Open', danger: false, view: 'sessions' as const},
        ]
        dashboard.state.actionMenus = {box: items(true)}
        const run = vi.spyOn(dashboard, 'runMenuItem')
        const stub = {template: '<div />'}
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: '/', component: stub},
            {path: '/containers/:name', name: 'container', component: stub},
            {path: '/containers/:name/files/:path(.*)*', name: 'container-files', component: stub},
        ]})
        await router.push('/')
        const wrapper = mount(QuickSettings, {props: {context: 'session', container: 'box'}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        const open = async () => {
            await wrapper.get('[aria-label="Quick settings"]').trigger('click')
            await wrapper.findAll('button').find(button => button.text() === 'Container actions')!.trigger('click')
        }
        const button = (label: string) => wrapper.findAll('button').find(b => b.text() === label)!
        await open()
        expect(button('Files').attributes('disabled')).toBeDefined()
        dashboard.state.actionMenus = {box: items(false)}
        await flushPromises()
        await button('Files').trigger('click')
        await flushPromises()
        expect(router.currentRoute.value.name).toBe('container-files')
        expect(router.currentRoute.value.params).toEqual({name: 'box', path: ['home', 'dev', 'box']})
        await open()
        await button('Sessions').trigger('click')
        await flushPromises()
        expect(router.currentRoute.value.name).toBe('container')
        expect(run).not.toHaveBeenCalled()
    })
    it("draws an icon on every global, container and fixed row, and none for an unknown key", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.actionsDisabled = false
        dashboard.state.globalActions = [
            {id: 'stop-all', label: 'Stop all…', section: '', danger: true, icon: 'stop-all'},
            {id: 'odd', label: 'Odd', section: '', danger: false, icon: 'no-such-key'},
        ]
        dashboard.state.actionMenus = {box: [{id: 'opaque-restart', label: 'Restart', section: 'Lifecycle', danger: false, icon: 'restart'}]}
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
        await router.push('/')
        const wrapper = mount(QuickSettings, {props: {context: 'session', container: 'box'}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await wrapper.get('[aria-label="Quick settings"]').trigger('click')
        const button = (label: string) => wrapper.findAll('button').find(b => b.text() === label)!
        const icon = (label: string) => button(label).find('svg path').exists() ? button(label).get('svg path').attributes('d') : undefined
        expect(icon('Stop all…')).toBe(ICON_PATHS.stopped)
        expect(icon('Odd')).toBeUndefined()
        expect(icon('Keyboard shortcuts')).toBe(ICON_PATHS.keyboard)
        expect(icon('Settings')).toBe(ICON_PATHS.settings)
        expect(icon('Jump to…')).toBe(ICON_PATHS.jump)
        expect(icon('More sessions')).toBe(ICON_PATHS.chat)
        expect(icon('Container actions')).toBe(ICON_PATHS['deployed-code'])
        await button('Container actions').trigger('click')
        expect(icon('Restart')).toBe(ICON_PATHS.restart)
    })
    it.each([[true, 'box'], [false, null]] as const)("hides container actions when disabled or unattributed", async (disabled, container) => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.actionsDisabled = disabled
        dashboard.state.actionMenus = {box: [{id: 'stop', label: 'Stop', section: 'Lifecycle', danger: true}]}
        const router = createRouter({history: createMemoryHistory(), routes: [{path: '/', component: {template: '<div />'}}]})
        await router.push('/')
        const wrapper = mount(QuickSettings, {props: {context: 'session', container}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await wrapper.get('[aria-label="Quick settings"]').trigger('click')
        expect(wrapper.text()).not.toContain('Container actions')
    })

    it("keeps only daily actions in the session menu", async () => {
        const wrapper = await menu("session")
        expect(wrapper.text()).toContain("Keyboard shortcuts")
        expect(wrapper.text()).toContain("Settings")
        for (const label of ["Body:", "Code:", "Theme:", "Follow new messages", "Show thinking", "Agent context", "Log out"]) {
            expect(wrapper.text()).not.toContain(label)
        }
    })

    it.each([true, false])("keeps filters and removes device and parent rows with title bar %s", async (showTitleBar) => {
        settings.showTitleBar = showTitleBar
        const wrapper = await menu("containers")
        await wrapper.setProps({parent: {label: "work", to: "/"}, session: {agent: "codex", models: [], id: "123"}} as never)
        expect(wrapper.text()).not.toContain("Back to work")
        expect(wrapper.text()).not.toContain("Session")
        expect(wrapper.find('[aria-label="This device"]').exists()).toBe(false)
        await wrapper.get('[aria-label="Active"]').trigger("click")
        expect(settings.containerFilter).toBe("active")
        expect(wrapper.text()).toMatch(/Keyboard shortcutsSettings/)
    })

    it("shows live sessions and groups all sessions by state", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = {seq: 1, gathered_at: "", columns: [], repos: [{prefix: "repo", containers: [{name: "box", state: "Running", phase: null, card: {sessions: [
            {agent: "claude", state: "idle", session_id: "one", latest_task: "First task", activity_age_seconds: 4},
            {agent: "claude", state: "waiting", session_id: "two", latest_task: "Needs answer", activity_age_seconds: 2},
        ]}} as never]}]}
        const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", component: {template: "<div />"}}]})
        await router.push("/")
        const wrapper = mount(QuickSettings, {props: {context: "session"}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        expect(wrapper.text()).toContain("Needs answer")
        expect(wrapper.text()).toContain("1 waiting")
        await wrapper.findAll("button").find(button => button.text().includes("More sessions"))!.trigger("click")
        expect(wrapper.text().indexOf("Needs answer")).toBeLessThan(wrapper.text().indexOf("First task"))
    })

    it("marks the current session and navigates to another session", async () => {
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        dashboard.state.view = {seq: 1, gathered_at: "", columns: [], repos: [{prefix: "repo", containers: [{name: "box", state: "Running", phase: null, card: {sessions: [
            {agent: "claude", state: "waiting", session_id: "one", latest_task: "Current task", activity_age_seconds: 4},
            {agent: "claude", state: "idle", session_id: "two", latest_task: "Other task", activity_age_seconds: 2},
        ]}} as never]}]}
        const router = createRouter({history: createMemoryHistory(), routes: [{path: "/:prefix/:agent/:sessionId", name: "session", component: {template: "<div />"}}]})
        await router.push("/repo/claude/one")
        const wrapper = mount(QuickSettings, {props: {context: "session"}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        await wrapper.get('[data-action="sessions"]').trigger("click")
        const current = wrapper.findAll("button").find(button => button.text().includes("Current task"))!
        expect(current.attributes("aria-current")).toBe("true")
        expect(current.attributes("aria-pressed")).toBeUndefined()
        expect(current.attributes("data-state")).toBe("checked")
        expect(wrapper.get('[role="heading"]').text()).toBe("Waiting")
        expect(current.get('[role="img"]').attributes("aria-hidden")).toBe("true")
        expect(getByRole(wrapper.element, 'button', {name: 'Current task box · waiting for you'})).toBe(current.element)
        await wrapper.findAll("button").find(button => button.text().includes("Other task"))!.trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.path).toBe("/repo/claude/two")
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    })

    it("keeps focus without remeasuring unchanged sessions on dashboard updates", async () => {
        settings.displayProfile = "eink"
        const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
        const snapshot = () => ({seq: 1, gathered_at: "", columns: [], repos: [{prefix: "repo", containers: [{name: "box", state: "Running", phase: null, card: {sessions: [{agent: "claude", state: "idle", session_id: "one", latest_task: "Task", activity_age_seconds: 4}]}} as never]}]})
        dashboard.state.view = snapshot()
        const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", component: {template: "<div />"}}]})
        await router.push("/")
        const wrapper = mount(QuickSettings, {props: {context: "session"}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
        mounted.push(wrapper)
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        await wrapper.get('[data-action="sessions"]').trigger("click")
        await flushPromises()
        const row = wrapper.findAll("button").find(button => button.text().includes("Task"))!.element as HTMLElement
        row.focus()
        const measure = vi.spyOn(row, "getBoundingClientRect")
        dashboard.state.view = snapshot()
        await flushPromises()
        expect(document.activeElement).toBe(row)
        expect(measure).not.toHaveBeenCalled()
        measure.mockRestore()
    })

    it("reads prompt HTML only while the Jump submenu is open", async () => {
        const entries = vi.fn(() => [{kind: "user", id: "one", html: "<b>Hello</b>", meta: false}])
        const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", component: {template: "<div />"}}]})
        await router.push("/")
        const wrapper = mount(QuickSettings, {props: {context: "session"}, attachTo: document.body, global: {plugins: [router], provide: {"quick-jump": {entries, select() {}, register() {}}}}})
        mounted.push(wrapper)
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        await flushPromises()
        expect(entries).not.toHaveBeenCalled()
        await wrapper.get('[data-action="jump"]').trigger("click")
        expect(wrapper.text()).toContain("Hello")
    })

    it("opens Jump to in place and returns focus to its row", async () => {
        const wrapper = await menu("session")
        const jump = wrapper.get('[data-action="jump"]')
        await jump.trigger("click")
        expect(wrapper.text()).toContain("Latest answer")
        expect(wrapper.text()).not.toContain("Keyboard shortcuts")
        await wrapper.get('[role="dialog"]').trigger("keydown", {key: "Escape"})
        await flushPromises()
        expect(wrapper.text()).toContain("Keyboard shortcuts")
        expect(document.activeElement).toBe(wrapper.get('[data-action="jump"]').element)
        await wrapper.get('[data-action="jump"]').trigger("click")
        await wrapper.get('[role="dialog"]').trigger("keydown", {key: "Escape"})
        await wrapper.get('[role="dialog"]').trigger("keydown", {key: "Escape"})
        await flushPromises()
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        expect(wrapper.text()).toContain("Keyboard shortcuts")
        expect(wrapper.text()).not.toContain("Latest answer")
    })

    it("offers jump to end only when the title bar is hidden", async () => {
        const wrapper = await menu("session")
        await wrapper.setProps({canJumpToEnd: true, followCount: 2})
        expect(wrapper.find('[aria-label="Jump to end, 2 new messages"]').exists()).toBe(false)
        settings.showTitleBar = false
        await flushPromises()
        await wrapper.get('[aria-label="Jump to end, 2 new messages"]').trigger("click")
        expect(wrapper.emitted("jump-to-end")).toHaveLength(1)
    })

    it("pages rows only on e-ink", async () => {
        vi.stubGlobal("innerHeight", 180)
        const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
            return {top: this.classList.contains("quick-panel") ? 50 : 0, height: 50} as DOMRect
        })
        try {
            const wrapper = await menu("containers")
            expect(wrapper.get('[aria-label="Settings pages"]').attributes("hidden")).toBeDefined()
            settings.displayProfile = "eink"
            await flushPromises()
            expect(wrapper.get('[aria-label="Settings pages"]').text()).toContain("1 / ")
            await wrapper.get('[role="dialog"]').trigger("keydown", {key: "PageDown"})
            expect(wrapper.get('[aria-label="Settings pages"]').text()).toContain("2 / ")
            await wrapper.get('[role="dialog"]').trigger("keydown", {key: "PageUp"})
            expect(wrapper.get('[aria-label="Settings pages"]').text()).toContain("1 / ")
        } finally {
            geometry.mockRestore()
            vi.unstubAllGlobals()
        }
    })

    it("repaginates when menu rows appear while open on e-ink", async () => {
        vi.stubGlobal("innerHeight", 180)
        const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
            return {top: this.classList.contains("quick-panel") ? 50 : 0, height: 50} as DOMRect
        })
        try {
            settings.displayProfile = "eink"
            settings.showTitleBar = false
            const wrapper = await menu("session")
            await wrapper.setProps({canJumpToEnd: true})
            await flushPromises()
            expect((wrapper.get('[aria-label="Jump to end"]').element as HTMLElement).hidden).toBe(true)
        } finally { geometry.mockRestore(); vi.unstubAllGlobals() }
    })

    it("repaginates live session changes in More sessions on e-ink", async () => {
        vi.stubGlobal("innerHeight", 180)
        const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
            return {top: this.classList.contains("quick-panel") ? 50 : 0, height: 50} as DOMRect
        })
        try {
            settings.displayProfile = "eink"
            const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
            const sessions = [{agent: "claude", state: "idle", session_id: "one", latest_task: "First", activity_age_seconds: 4}]
            dashboard.state.view = {seq: 1, gathered_at: "", columns: [], repos: [{prefix: "repo", containers: [{name: "box", state: "Running", phase: null, card: {sessions}} as never]}]}
            const router = createRouter({history: createMemoryHistory(), routes: [{path: "/", component: {template: "<div />"}}]})
            await router.push("/")
            const wrapper = mount(QuickSettings, {props: {context: "session"}, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
            mounted.push(wrapper)
            await wrapper.get('[aria-label="Quick settings"]').trigger("click")
            await wrapper.get('[data-action="sessions"]').trigger("click")
            dashboard.state.view.repos[0]!.containers[0]!.card!.sessions!.push({agent: "claude", state: "waiting", session_id: "two", latest_task: "Second", activity_age_seconds: 1} as never)
            await flushPromises()
            const second = wrapper.findAll('.session-row').find(row => row.text().includes("Second"))!
            expect((second.element as HTMLElement).hidden).toBe(true)
        } finally { geometry.mockRestore(); vi.unstubAllGlobals() }
    })

    it("returns to the visible origin page from a submenu on e-ink", async () => {
        vi.stubGlobal("innerHeight", 180)
        const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
            return {top: this.classList.contains("quick-panel") ? 50 : 0, height: 50} as DOMRect
        })
        try {
            settings.displayProfile = "eink"
            const wrapper = await menu("session")
            await wrapper.get('[role="dialog"]').trigger("keydown", {key: "PageDown"})
            await wrapper.get('[data-action="jump"]').trigger("click")
            await wrapper.get('[data-action="back"]').trigger("click")
            await flushPromises()
            const jump = wrapper.get('[data-action="jump"]').element as HTMLElement
            expect(jump.hidden).toBe(false)
            expect(document.activeElement).toBe(jump)
        } finally { geometry.mockRestore(); vi.unstubAllGlobals() }
    })

    it("does not restore trigger focus on navigation", async () => {
        const wrapper = await menu()
        const icon = wrapper.get('button[aria-label="Quick settings"]')
        await wrapper.get('.settings-action').trigger('click')
        await flushPromises()
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
        expect(document.activeElement).not.toBe(icon.element)
    })

    it("does not restore trigger focus on a route change", async () => {
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: "/", component: {template: "<div />"}},
            {path: "/other", component: {template: "<div />"}},
            {path: "/settings", name: "settings", component: {template: "<div />"}},
        ]})
        await router.push("/")
        const wrapper = mount(QuickSettings, {attachTo: document.body, global: {plugins: [router]}})
        mounted.push(wrapper)
        const icon = wrapper.get('button[aria-label="Quick settings"]')
        await icon.trigger("click")
        await flushPromises()
        await router.push("/other")
        await flushPromises()
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
        expect(document.activeElement).not.toBe(icon.element)
    })

    it("passes the real trigger to Settings even when the component click has no DOM currentTarget", async () => {
        const openSettings = vi.fn()
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: "/", component: {template: "<div />"}},
        ]})
        await router.push("/")
        const wrapper = mount(QuickSettings, {attachTo: document.body,
            global: {plugins: [router], provide: {"open-settings": openSettings}}})
        mounted.push(wrapper)
        wrapper.getComponent(IconButton).vm.$emit("click", new MouseEvent("click"))
        await flushPromises()
        await wrapper.get('.settings-action').trigger("click")
        expect(openSettings).toHaveBeenCalledWith(wrapper.get('button[aria-label="Quick settings"]').element)
    })

    it("opens from the icon, closes by icon, Escape and backdrop, and restores focus", async () => {
        const wrapper = await menu()
        const icon = wrapper.get('button[aria-label="Quick settings"]')
        expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
        await icon.trigger("click")
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
        expect(document.activeElement).toBe(icon.element)
        await icon.trigger("click")
        await wrapper.get('[role="dialog"]').trigger("keydown", {key: "Escape"})
        expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
        expect(document.activeElement).toBe(icon.element)
        await icon.trigger("click")
        await vi.waitFor(async () => {
            await wrapper.get(".ui-dialog-scrim").trigger("pointerdown", {button: 0})
            await flushPromises()
            expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
        })
        expect(document.activeElement).toBe(icon.element)
    })
})
