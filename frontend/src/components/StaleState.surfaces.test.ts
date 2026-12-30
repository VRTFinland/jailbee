// Every surface that draws or changes a container while its state is only the
// last known one: same places, same order, closed changes with the one reason.
import {flushPromises, mount} from "@vue/test-utils"
import {createMemoryHistory} from "vue-router"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import type {Component} from "vue"
import {DASHBOARD, NOT_CONNECTED} from "../dashboard"
import type {ActionMenuItem} from "../protocol"
import {PROTOCOL_VERSION} from "../protocol"
import {createAppRouter} from "../router"
import {container, repoGroup, snapshotOf} from "../test-builders"
import ActionToasts from "./ActionToasts.vue"
import EgressPanel from "./EgressPanel.vue"
import MountsDialog from "./MountsDialog.vue"
import NewContainerDialog from "./NewContainerDialog.vue"
import OrchestrationPanel from "./OrchestrationPanel.vue"
import {cardRow, mountCard, quickAction, testDashboard} from "./ui/card/test-card"

const LOST = "waiting for the state service"
const CURRENT = "Changes are disabled"
const row = () => container("alpha-one", "alpha", {card: {exceptions: {egress: [], loose: false, loose_seconds_left: null, egress_known: true, loose_expiry_known: true, mounts_known: true, mounts_access: "live",
    mounts: [{kind: "docs", attached: false, mode: null, seconds_left: null, expiry_known: true, configured: false} as never]}}})
const page = (stale?: string, seq = 1) => snapshotOf([repoGroup("alpha", row())], {seq, stale})
const item = (id: string): ActionMenuItem => ({id, label: id, section: "", danger: false})

const mounted: {unmount(): void}[] = []
beforeEach(() => { localStorage.clear(); document.body.innerHTML = "" })
afterEach(() => { mounted.splice(0).forEach(wrapper => wrapper.unmount()); vi.unstubAllGlobals() })

async function show(component: Component, props: Record<string, unknown>) {
    const server = testDashboard()
    server.receive(page())
    server.receive({type: "action_menus", v: PROTOCOL_VERSION, disabled: false})
    const router = createAppRouter(createMemoryHistory())
    await router.push("/")
    const wrapper = mount(component, {props, attachTo: document.body, global: {plugins: [router], provide: {[DASHBOARD as symbol]: server.dashboard}}})
    mounted.push(wrapper)
    await flushPromises()
    /** Answers the last view request of the surface. */
    const answer = async (reply: object) => {
        const request = server.sent.filter(message => message.type === "get_action_view").at(-1) as {request_id: string}
        server.receive({type: "action_view", v: PROTOCOL_VERSION, request_id: request.request_id, rows: [], add: null, error: null, ...reply})
        await flushPromises()
    }
    const stale = async (reason?: string, seq = 2) => { server.receive(page(reason, seq)); await flushPromises() }
    const control = (name: string) => [...document.body.querySelectorAll<HTMLButtonElement>("button")]
        .find(button => (button.getAttribute("aria-label") ?? button.textContent!.trim()) === name)!
    return {...server, wrapper, answer, stale, control}
}

describe("the notice of last known values", () => {
    it("says why, stays while the state is not current, and announces nothing new for advancing ages", async () => {
        const {stale, connection, wrapper} = await show(ActionToasts, {})
        const notices = () => wrapper.findAll("[data-stale-notice]")
        expect(notices()).toHaveLength(0)
        await stale(LOST)
        expect(notices()).toHaveLength(1)
        const text = notices()[0]!.text()
        expect(text).toContain("Showing the last known values")
        expect(text).toContain(LOST)
        expect(wrapper.get("[aria-live]").element.contains(notices()[0]!.element)).toBe(true)
        const before = notices()[0]!.element
        await stale(LOST, 3)
        expect(notices()[0]!.element).toBe(before)
        expect(notices()[0]!.text()).toBe(text)
        connection(false)
        await flushPromises()
        expect(notices()[0]!.text()).toContain("Disconnected")
        connection(true)
        await flushPromises()
        expect(notices()).toHaveLength(1)
        await stale(undefined, 4)
        expect(notices()).toHaveLength(0)
    })

    it("is absent while there is nothing on screen to be out of date", async () => {
        const server = testDashboard()
        server.connection(false)
        const wrapper = mount(ActionToasts, {global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD as symbol]: server.dashboard}}})
        mounted.push(wrapper)
        expect(wrapper.find("[data-stale-notice]").exists()).toBe(false)
    })
})

describe("a card of last known values", () => {
    it("keeps its readings and parts, marks its boundary and closes its runs with the reason", async () => {
        const stop = quickAction("net-strict", {label: "Strict"})
        const {card, dashboard, receive} = await mountCard(cardRow(), {quick: [stop, quickAction("outbox", {view: "outbox"})]})
        mounted.push(card)
        const shape = () => [...card.element.querySelectorAll("[data-part], [data-card-target], button, a")].map(element => element.tagName + (element.getAttribute("data-part") ?? ""))
        const parts = shape(), text = card.text()
        expect(card.classes()).not.toContain("stale")
        receive(snapshotOf([repoGroup("alpha", cardRow())], {seq: 2, stale: LOST}))
        await flushPromises()
        expect(card.classes()).toContain("stale")
        expect(shape()).toEqual(parts)
        expect(card.text()).toBe(text)
        expect(dashboard.state.cardActions["alpha-one"]!.map(action => [action.quick, action.disabled ?? false])).toEqual([["net-strict", true], ["outbox", false]])
        receive(snapshotOf([repoGroup("alpha", cardRow())], {seq: 3}))
        await flushPromises()
        expect(card.classes()).not.toContain("stale")
    })

    it("ends a held press and an open menu when it comes to stand for another container", async () => {
        vi.useFakeTimers()
        try {
            const {card} = await mountCard(cardRow(), {props: {selectionEnabled: true}})
            mounted.push(card)
            const press = () => card.element.dispatchEvent(new PointerEvent("pointerdown", {bubbles: true, button: 0, pointerType: "touch"}))
            press()
            await card.setProps({row: container("alpha-two")})
            vi.advanceTimersByTime(1000)
            expect(card.emitted("select")).toBeUndefined()
            press()
            vi.advanceTimersByTime(1000)
            expect(card.emitted("select")).toHaveLength(1)
        } finally { vi.useRealTimers() }
    })
})

describe("the dialogs that change something", () => {
    it("closes egress changes and keeps the rules readable", async () => {
        const surface = await show(EgressPanel, {name: "alpha-one"})
        await surface.answer({add: item("add"), rows: [{entry: "extra.example", source: "container", redundant: false, remove: item("remove")}]})
        await surface.stale(LOST)
        expect(surface.control("Remove extra.example").disabled).toBe(true)
        expect(surface.control("Add rule").disabled).toBe(true)
        expect(surface.wrapper.text()).toContain("extra.example")
        expect(surface.wrapper.text()).toContain(CURRENT)
        await surface.stale(undefined, 3)
        expect(surface.control("Remove extra.example").disabled).toBe(false)
        expect(surface.wrapper.text()).not.toContain(CURRENT)
    })

    it("closes mount changes and keeps the mounts readable", async () => {
        const surface = await show(MountsDialog, {name: "alpha-one", open: true})
        await surface.answer({rows: [{kind: "docs", category: "optional", description: "Docs", path: "/docs", mount: item("mount"), unmount: null, mount_reason: null, unmount_reason: null}]})
        const toggle = () => document.body.querySelector<HTMLButtonElement>('[role="switch"]')!
        expect(toggle().disabled).toBe(false)
        await surface.stale(LOST)
        expect(toggle().disabled).toBe(true)
        expect(document.body.textContent).toContain("/docs")
        expect(document.body.textContent).toContain(LOST)
        await surface.stale(undefined, 3)
        expect(toggle().disabled).toBe(false)
    })

    it("closes orchestration changes", async () => {
        const surface = await show(OrchestrationPanel, {name: "alpha-one"})
        await surface.answer({editor: {editable: true, granted: false, detail: [], profiles: [], adopt: [], release: [], display_name: "one"}})
        await surface.stale(LOST)
        await surface.answer({editor: {editable: true, granted: false, detail: [], profiles: [], adopt: [], release: [], display_name: "one"}})
        expect(surface.control("Grant with defaults").disabled).toBe(true)
        expect(surface.wrapper.text()).toContain(CURRENT)
        await surface.stale(undefined, 3)
        await surface.answer({editor: {editable: true, granted: false, detail: [], profiles: [], adopt: [], release: [], display_name: "one"}})
        expect(surface.control("Grant with defaults").disabled).toBe(false)
    })

    it("creates no container, and keeps what was typed", async () => {
        const fetch = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify({default_branch: "dev", branches: ["dev"]}), {status: 200}))
        vi.stubGlobal("fetch", fetch)
        const surface = await show(NewContainerDialog, {prefix: "alpha"})
        const branch = document.body.querySelector<HTMLInputElement>("input")!
        branch.value = "topic"
        branch.dispatchEvent(new Event("input", {bubbles: true}))
        await flushPromises()
        expect(surface.control("Create").disabled).toBe(false)
        surface.connection(false)
        await flushPromises()
        expect(surface.control("Create").disabled).toBe(true)
        expect(document.body.textContent).toContain("Disconnected")
        document.body.querySelector("form")!.dispatchEvent(new Event("submit", {bubbles: true, cancelable: true}))
        await flushPromises()
        expect(fetch.mock.calls.filter(([, init]) => init?.method === "POST")).toEqual([])
        expect(branch.value).toBe("topic")
        expect(surface.dashboard.mutationsBlocked).toBe(NOT_CONNECTED)
    })
})
