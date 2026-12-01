import {h, nextTick, reactive} from "vue"
import {config} from "@vue/test-utils"
config.global.stubs.DialogPortal = {template: "<slot />"}
import {flushPromises, mount} from "@vue/test-utils"
import {afterEach, describe, expect, it} from "vitest"
import {createMemoryHistory, createRouter} from "vue-router"
import TitleBar from "./TitleBar.vue"
import {DASHBOARD, type Dashboard} from "../dashboard"
import samples from "../test-data/protocol-samples.json"
import type {HostStatus} from "../protocol"
import {reloadSettings, settings, updateSettings} from "../settings"
import {getByRole} from "@testing-library/dom"
import userEvent from "@testing-library/user-event"

const mounted: {unmount(): void}[] = []
afterEach(() => { for (const wrapper of mounted.splice(0)) wrapper.unmount() })

async function titleBar() {
    const router = createRouter({history: createMemoryHistory(), routes: [
        {path: "/", component: {template: "<div />"}},
        {path: "/repo", component: {template: "<div />"}},
        {path: "/parent", component: {template: "<div />"}},
    ]})
    await router.push("/")
    const wrapper = mount(TitleBar, {props: {
        title: "Subagent",
        crumbs: [{label: "JailBee", to: "/"}, {label: "Repository", to: "/repo"}, {label: "Parent session", to: "/parent"}],
    }, global: {plugins: [router]}})
    mounted.push(wrapper)
    return {wrapper, router}
}

describe("TitleBar host row", () => {
    const host = samples.front_pages.host_bar.host as HostStatus
    const provide = (value: HostStatus | null) => ({[DASHBOARD as symbol]: {state: {view: {host: value}}} as unknown as Dashboard})
    it("renders the shared host status inside the header, below the breadcrumbs", () => {
        reloadSettings()
        const wrapper = mount(TitleBar, {props: {title: "Settings"}, global: {stubs: {QuickSettings: true, RouterLink: true}, provide: provide(host)}})
        mounted.push(wrapper)
        expect(wrapper.get("header.title-bar .host-bar").findAll(".host-segment")).toHaveLength(5)
    })
    it("renders no host bar before the host status is known", () => {
        reloadSettings()
        const wrapper = mount(TitleBar, {props: {title: "Settings"}, global: {stubs: {QuickSettings: true, RouterLink: true}, provide: provide(null)}})
        mounted.push(wrapper)
        expect(wrapper.find(".host-bar").exists()).toBe(false)
        expect(wrapper.find("header.title-bar").exists()).toBe(true)
    })
})

describe("TitleBar host row with the title bar off, and without host data", () => {
    const host = samples.front_pages.host_bar.host as HostStatus
    const provide = (value: HostStatus | null) => ({[DASHBOARD as symbol]: {state: {view: {host: value}}} as unknown as Dashboard})
    afterEach(() => { updateSettings({showTitleBar: true}) })
    it("keeps the host row when the title bar is off", () => {
        reloadSettings()
        updateSettings({showTitleBar: false})
        const wrapper = mount(TitleBar, {props: {title: "Settings"}, global: {stubs: {QuickSettings: true, RouterLink: true}, provide: provide(host)}})
        mounted.push(wrapper)
        expect(wrapper.find("header.title-bar").exists()).toBe(false)
        expect(wrapper.get(".host-only .host-bar").findAll(".host-segment")).toHaveLength(5)
        expect(wrapper.findComponent({name: "QuickSettings"}).exists()).toBe(true)
    })
    it("renders no strip with the title bar off and no host data", () => {
        reloadSettings()
        updateSettings({showTitleBar: false})
        const wrapper = mount(TitleBar, {props: {title: "Settings"}, global: {stubs: {QuickSettings: true, RouterLink: true}, provide: provide(null)}})
        mounted.push(wrapper)
        expect(wrapper.find(".host-only").exists()).toBe(false)
    })
    it("collapses the host row's height token while there is no host data and restores it with data", async () => {
        reloadSettings()
        const view = reactive({host: null as HostStatus | null})
        const wrapper = mount(TitleBar, {props: {title: "Settings"}, global: {stubs: {QuickSettings: true, RouterLink: true}, provide: {[DASHBOARD as symbol]: {state: {view}} as unknown as Dashboard}}})
        mounted.push(wrapper)
        expect(document.documentElement.hasAttribute("data-no-host")).toBe(true)
        view.host = host
        await nextTick()
        expect(document.documentElement.hasAttribute("data-no-host")).toBe(false)
        wrapper.unmount()
        mounted.pop()
    })
})

describe("TitleBar breadcrumbs", () => {
    it("shows a named icon-only status in the session title bar", async () => {
        const {default: StatusChip} = await import("./ui/StatusChip.vue")
        const wrapper = mount(TitleBar, {props: {title: "Session", context: "session"},
            slots: {default: ({iconOnlyStatus}: {iconOnlyStatus: boolean}) => h(StatusChip, {status: "waiting", iconOnly: iconOnlyStatus})},
            global: {stubs: {QuickSettings: true, RouterLink: true}}})
        mounted.push(wrapper)
        const status = wrapper.get('[role="img"][aria-label="waiting for you"]')
        expect(status.attributes("title")).toBe("waiting for you")
        expect(status.text()).toBe("")
    })
    it("indicates paused following even without unseen messages", async () => {
        reloadSettings()
        updateSettings({showTitleBar: false})
        const {wrapper} = await titleBar()
        await wrapper.setProps({context: "session", followCount: 0, followAttention: false, canJumpToEnd: true})
        expect(wrapper.find('[aria-label="Quick settings, following paused"]').exists()).toBe(false)
        await wrapper.setProps({followAttention: true})
        expect(wrapper.find('[aria-label="Quick settings, following paused"]').exists()).toBe(true)
        expect(wrapper.get('[aria-label="Quick settings, following paused"]').attributes("aria-expanded")).toBe("false")
        updateSettings({showTitleBar: true})
    })
    it("exposes unseen messages and jump to end in hidden title settings", async () => {
        reloadSettings()
        updateSettings({showTitleBar: false})
        const {wrapper} = await titleBar()
        await wrapper.setProps({context: "session", followCount: 2, followAttention: true, canJumpToEnd: true})
        const trigger = wrapper.get('button[aria-label="Quick settings, 2 new messages"]')
        expect(wrapper.text()).toContain("2")
        await trigger.trigger("click")
        await wrapper.get('button[aria-label="Jump to end, 2 new messages"]').trigger("click")
        expect(wrapper.emitted("jump-to-end")).toHaveLength(1)
        updateSettings({showTitleBar: true})
    })
    it("shows an icon and current filter only in the front-page slot and persists a menu choice", async () => {
        reloadSettings()
        updateSettings({containerFilter: "active"})
        const {wrapper} = await titleBar()
        expect(wrapper.find('[aria-label="Container filter: Active"]').exists()).toBe(false)
        await wrapper.setProps({context: "containers"})
        // Container pages also use this context; only the front page supplies the slot.
        expect(wrapper.find('[aria-label="Container filter: Active"]').exists()).toBe(false)
        wrapper.unmount()
        const {default: ContainerFilter} = await import("./ContainerFilter.vue")
        const front = mount(TitleBar, {props: {title: "JailBee", context: "containers"},
            slots: {default: ContainerFilter}, attachTo: document.body,
            global: {plugins: [createRouter({history: createMemoryHistory(), routes: [{path: "/", component: {template: "<div />"}}]})]}})
        mounted.push(front)
        const user = userEvent.setup()
        const trigger = getByRole(front.element, "button", {name: "Container filter: Active"})
        expect(trigger.textContent?.trim()).toBe("")
        expect(trigger.querySelector('svg[aria-hidden="true"]')).not.toBeNull()
        await user.click(trigger)
        await user.click(getByRole(document.body, "menuitem", {name: "Running"}))
        expect(settings.containerFilter).toBe("running")
        expect(localStorage.getItem("jailbee.containerFilter")).toBe("running")
        expect(getByRole(front.element, "button", {name: "Container filter: Running"})).toBeTruthy()
    })
    it("uses bundled decorative vectors for the menu and breadcrumb separators", async () => {
        const {wrapper} = await titleBar()
        expect(wrapper.get('[aria-label="Quick settings"]').find('svg[aria-hidden="true"]').exists()).toBe(true)
        expect(wrapper.get('nav[aria-label="Breadcrumb"]').findAll('svg[aria-hidden="true"]')).toHaveLength(3)
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        expect(wrapper.get('[role="dialog"]').attributes("aria-label")).toBe("Quick settings")
    })

    it("renders only one heading and one link per ancestor, including after title updates", async () => {
        const {wrapper} = await titleBar()
        expect(wrapper.findAll("h1").map(heading => heading.text())).toEqual(["Subagent"])
        expect(wrapper.findAll("a").map(link => link.text())).toEqual(["JailBee", "Repository", "Parent session"])
        const logo = wrapper.get("a.logo")
        expect(logo.attributes("aria-label")).toBe("JailBee")
        expect(logo.get("img").attributes("src")).toMatch(/jailbee-mark.*\.png$|^data:image\/png/)
        await wrapper.setProps({title: "Updated subagent"})
        expect(wrapper.findAll("h1").map(heading => heading.text())).toEqual(["Updated subagent"])
    })
    it("keeps the lean menu when the bar is hidden", async () => {
        reloadSettings()
        updateSettings({showTitleBar: false})
        const {wrapper} = await titleBar()
        expect(wrapper.find("header").exists()).toBe(false)
        await wrapper.get('[aria-label="Quick settings"]').trigger("click")
        expect(wrapper.get('[role="dialog"]').text()).toContain("Settings")
        expect(wrapper.find("a").exists()).toBe(false)
        updateSettings({showTitleBar: true})
    })
    it("links each named ancestor to its route and updates the current title", async () => {
        const {wrapper, router} = await titleBar()
        const links = wrapper.get('nav[aria-label="Breadcrumb"]').findAll("a")
        expect(links.map(link => link.attributes("aria-label"))).toEqual(["JailBee", "Repository", "Parent session"])
        await links[2]!.trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.path).toBe("/parent")
        await wrapper.setProps({title: "Updated subagent", crumbs: [{label: "Another parent", to: "/repo"}]})
        expect(wrapper.get("nav h1").text()).toBe("Updated subagent")
        expect(wrapper.get("nav a:not(.logo)").attributes("aria-label")).toBe("Another parent")
        await wrapper.get("nav a:not(.logo)").trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.path).toBe("/repo")
    })

    it("keeps equally named ancestors distinct when the path changes", async () => {
        const {wrapper} = await titleBar()
        const crumb = (to: string) => ({label: "Same title", to})
        await wrapper.setProps({crumbs: [crumb("/"), crumb("/repo"), crumb("/parent")]})
        await wrapper.setProps({crumbs: [crumb("/parent"), crumb("/repo"), crumb("/"), {label: "New ancestor", to: "/repo"}]})
        await wrapper.setProps({crumbs: [crumb("/repo"), {label: "New ancestor", to: "/parent"}, crumb("/")]})
        expect(wrapper.findAll("nav a:not(.logo)").map(link => [link.text(), link.attributes("href")])).toEqual([
            ["Same title", "/repo"], ["New ancestor", "/parent"], ["Same title", "/"],
        ])
    })

    it("keeps session details on the current title without making them breadcrumb levels", async () => {
        const {wrapper} = await titleBar()
        await wrapper.setProps({session: {agent: "codex", models: ["model-a", "model-b"], id: "session-123"}})
        expect(wrapper.get("nav h1").attributes("title")).toBe("Subagent\nAgent: codex\nModels: model-a, model-b\nSession ID: session-123")
        await wrapper.setProps({crumbs: []})
        expect(wrapper.findAll("nav a:not(.logo)")).toHaveLength(0)
        expect(wrapper.get("nav h1").text()).toBe("Subagent")
    })
})
