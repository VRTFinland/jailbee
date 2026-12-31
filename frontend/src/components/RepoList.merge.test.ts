import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils"
import {getByRole, queryByRole} from "@testing-library/dom"
import userEvent from "@testing-library/user-event"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory} from "vue-router"
import {createAppRouter} from "../router"
import {reloadSettings, updateSettings} from "../settings"
import type {ClientMessage, ContainerRow, FrontPageView} from "../protocol"
import {PROTOCOL_VERSION} from "../protocol"
import RepoList from "./RepoList.vue"
import {DASHBOARD, Dashboard, type SocketLike} from "../dashboard"
import type {SocketHandlers} from "../socket"

// Merge-target mode (#267): choosing Merge for marked containers picks targets
// in the list itself; the CLI's own "Merge X into Y?" is the only confirmation.

function row(name: string, state = "Running"): ContainerRow {
    const short = name.split("-")[1]!
    return {name, short_name: short, agent: null, state, phase: null, depth: 0, orchestrator: false, child_count: 0, child: null, cells: [short, state === "Running" ? "▶" : "■"]}
}
const view: FrontPageView = {
    seq: 1,
    gathered_at: "2026-12-15T12:00:00Z", stale: false, stale_reason: null,
    columns: [{name: "name", header: "NAME"}, {name: "state", header: "ST"}],
    repos: [{prefix: "alpha", containers: [row("alpha-1"), row("alpha-2", "Stopped"), row("alpha-3"), row("alpha-4")]}],
}

enableAutoUnmount(afterEach)

async function setup(layout: "list" | "cards" = "list", targets = ["alpha-3", "alpha-4"]) {
    updateSettings({containerFilter: "all"})
    let handlers!: SocketHandlers
    const send = vi.fn((_message: ClientMessage) => true)
    const dashboard = new Dashboard((h): SocketLike => { handlers = h; return {start() {}, stop() {}, send} })
    dashboard.state.connected = true
    dashboard.start()
    handlers.onMessage({type: "action_menus", v: PROTOCOL_VERSION, disabled: false})
    const wrapper = mount(RepoList, {attachTo: document.body, props: {view, layout, cursor: null},
        global: {plugins: [createAppRouter(createMemoryHistory())], provide: {[DASHBOARD]: dashboard}}})
    const rowOf = (name: string) => wrapper.get(`[data-container="${name}"]`)
    // Ctrl on a non-link area selects (a modifier click on a link stays native).
    await rowOf("alpha-1").trigger("click", {ctrlKey: true})
    const request = send.mock.calls.map(call => call[0]).filter(m => m.type === "get_bulk_actions").at(-1)!
    handlers.onMessage({type: "bulk_actions", v: PROTOCOL_VERSION, request_id: (request as {request_id: string}).request_id,
        actions: [{verb: "stop", label: "Stop", hotkey: "H"}, {verb: "merge", label: "Merge into…", hotkey: "m", targets}]})
    await flushPromises()
    const runs = () => send.mock.calls.map(call => call[0]).filter(m => m.type === "run_bulk_action")
    const merges = () => send.mock.calls.map(call => call[0]).filter(m => m.type === "run_merge")
    const user = userEvent.setup()
    async function chooseMerge() {
        await user.click(getByRole(document.body, "button", {name: "More"}))
        await user.click(getByRole(document.body, "menuitem", {name: /Merge into/}))
        await flushPromises()
    }
    return {wrapper, dashboard, send, handlers, runs, merges, rowOf, user, chooseMerge}
}

describe("RepoList merge-target mode", () => {
    beforeEach(() => reloadSettings())

    it("dims the rows the merge cannot take and picks targets by click", async () => {
        const {merges, rowOf, chooseMerge} = await setup()
        await chooseMerge()
        expect(merges()).toEqual([])
        expect(getByRole(document.body, "toolbar", {name: "Merge targets"})).toBeTruthy()
        // A source and a stopped row cannot take the merge; the eligible ones can.
        expect(rowOf("alpha-1").attributes("aria-disabled")).toBe("true")
        expect(rowOf("alpha-2").attributes("aria-disabled")).toBe("true")
        expect(rowOf("alpha-3").attributes("aria-disabled")).toBeUndefined()
        await rowOf("alpha-4").trigger("click")
        await rowOf("alpha-2").trigger("click")
        expect(rowOf("alpha-4").classes()).toContain("selected")
        expect(rowOf("alpha-2").classes()).not.toContain("selected")
        expect(rowOf("alpha-1").classes()).not.toContain("selected")
        await rowOf("alpha-4").trigger("click")
        expect(rowOf("alpha-4").classes()).not.toContain("selected")
    })

    it("does not remember a click on a dimmed row once it becomes eligible", async () => {
        const {dashboard, rowOf, chooseMerge} = await setup()
        await chooseMerge()
        await rowOf("alpha-2").trigger("click")
        dashboard.state.bulkActions = [{verb: "merge", label: "Merge into…", hotkey: "m", targets: ["alpha-2", "alpha-3"]}]
        await flushPromises()
        expect(rowOf("alpha-2").attributes("aria-disabled")).toBeUndefined()
        expect(rowOf("alpha-2").classes()).not.toContain("selected")
    })

    it("submits the picked targets with Enter and leaves the mode", async () => {
        const {merges, rowOf, user, chooseMerge} = await setup()
        await chooseMerge()
        await rowOf("alpha-4").trigger("click")
        await rowOf("alpha-3").trigger("click")
        await user.keyboard("{Enter}")
        await flushPromises()
        expect(merges()).toEqual([expect.objectContaining({sources: ["alpha-1"], targets: ["alpha-3", "alpha-4"]})])
        expect(queryByRole(document.body, "toolbar", {name: "Merge targets"})).toBeNull()
        expect(queryByRole(document.body, "dialog")).toBeNull()
    })

    it("toggles the cursor row with Space and submits it from the selection bar's button", async () => {
        const {wrapper, merges, user, chooseMerge} = await setup()
        await chooseMerge()
        await wrapper.setProps({cursor: "alpha-3"})
        await user.keyboard(" ")
        await flushPromises()
        expect(wrapper.get('[data-container="alpha-3"]').classes()).toContain("selected")
        await user.click(getByRole(document.body, "button", {name: "Merge"}))
        await flushPromises()
        expect(merges()).toEqual([expect.objectContaining({sources: ["alpha-1"], targets: ["alpha-3"]})])
    })

    it("submits the cursor row when nothing is picked, and never an ineligible one", async () => {
        const {wrapper, merges, user, chooseMerge} = await setup()
        await chooseMerge()
        await wrapper.setProps({cursor: "alpha-2"})
        await user.keyboard("{Enter}")
        await flushPromises()
        expect(merges()).toEqual([])
        expect(getByRole(document.body, "toolbar", {name: "Merge targets"})).toBeTruthy()
        await wrapper.setProps({cursor: "alpha-4"})
        await user.keyboard("{Enter}")
        await flushPromises()
        expect(merges()).toEqual([expect.objectContaining({targets: ["alpha-4"]})])
    })

    it("restores the parked selection on Escape without merging", async () => {
        const {merges, rowOf, user, chooseMerge} = await setup()
        await chooseMerge()
        await rowOf("alpha-3").trigger("click")
        await user.keyboard("{Escape}")
        await flushPromises()
        expect(merges()).toEqual([])
        expect(queryByRole(document.body, "toolbar", {name: "Merge targets"})).toBeNull()
        expect(getByRole(document.body, "toolbar", {name: "Selected containers"})).toBeTruthy()
        expect(rowOf("alpha-1").classes()).toContain("selected")
        expect(rowOf("alpha-3").classes()).not.toContain("selected")
        expect(rowOf("alpha-3").attributes("aria-disabled")).toBeUndefined()
    })

    it("enters the mode from the bulk letter too", async () => {
        const {user} = await setup()
        await user.keyboard("m")
        await flushPromises()
        expect(getByRole(document.body, "toolbar", {name: "Merge targets"})).toBeTruthy()
    })

    it("ignores bulk letters and Merge while the changed marks' actions are pending", async () => {
        const {send, handlers, dashboard, runs, rowOf, user, chooseMerge} = await setup()
        await rowOf("alpha-3").trigger("click", {ctrlKey: true})
        await flushPromises()
        await user.keyboard("H")
        await user.keyboard("m")
        await flushPromises()
        expect(send.mock.calls.map(call => call[0]).filter(m => m.type === "run_bulk_action")).toEqual([])
        expect(queryByRole(document.body, "toolbar", {name: "Merge targets"})).toBeNull()
        // The bulk menu still lists the previous marks' Merge; choosing it waits too.
        await chooseMerge()
        expect(queryByRole(document.body, "toolbar", {name: "Merge targets"})).toBeNull()
        // The selection bar's primary button (Stop) waits as well.
        expect(dashboard.state.bulkActionsPending).toBe(true)
        await user.click(getByRole(document.body, "button", {name: "Stop"}))
        expect(runs()).toEqual([])
        // Positive control: once the reply for the new marks arrives, the same click runs.
        const request = send.mock.calls.map(call => call[0]).filter(m => m.type === "get_bulk_actions").at(-1) as {request_id: string}
        handlers.onMessage({type: "bulk_actions", v: PROTOCOL_VERSION, request_id: request.request_id,
            actions: [{verb: "stop", label: "Stop", hotkey: "H"}, {verb: "merge", label: "Merge into…", hotkey: "m", targets: ["alpha-4"]}]})
        await flushPromises()
        expect(dashboard.state.bulkActionsPending).toBe(false)
        await user.click(getByRole(document.body, "button", {name: "Stop"}))
        expect(runs()).toEqual([expect.objectContaining({verb: "stop", targets: ["alpha-1", "alpha-3"]})])
        await user.keyboard("m")
        await flushPromises()
        expect(getByRole(document.body, "toolbar", {name: "Merge targets"})).toBeTruthy()
    })

    it("does not enter the mode when the merge has no target, and says why", async () => {
        const {dashboard, chooseMerge} = await setup("list", [])
        await chooseMerge()
        expect(queryByRole(document.body, "toolbar", {name: "Merge targets"})).toBeNull()
        expect(dashboard.state.actionNotice).toMatch(/no running clone-mode container/i)
    })

    it("drops a picked target that stops being eligible", async () => {
        const {wrapper, dashboard, merges, rowOf, user, chooseMerge} = await setup()
        await chooseMerge()
        await rowOf("alpha-3").trigger("click")
        await rowOf("alpha-4").trigger("click")
        // A later reply for the same selection no longer offers alpha-4.
        dashboard.state.bulkActions = [{verb: "merge", label: "Merge into…", hotkey: "m", targets: ["alpha-3"]}]
        await flushPromises()
        expect(rowOf("alpha-4").attributes("aria-disabled")).toBe("true")
        expect(rowOf("alpha-4").classes()).not.toContain("selected")
        await user.keyboard("{Enter}")
        await flushPromises()
        expect(merges()).toEqual([expect.objectContaining({targets: ["alpha-3"]})])
        expect(wrapper.exists()).toBe(true)
    })

    it("ends the mode when its sources vanish", async () => {
        const {wrapper, chooseMerge} = await setup()
        await chooseMerge()
        vi.useFakeTimers()
        try {
            await wrapper.setProps({view: {...view, seq: 2, repos: [{prefix: "alpha", containers: view.repos[0]!.containers.slice(1)}]}})
            await vi.advanceTimersByTimeAsync(10_500)
            await flushPromises()
            expect(queryByRole(document.body, "toolbar", {name: "Merge targets"})).toBeNull()
        } finally { vi.useRealTimers() }
    })

    it("toggles the focused card's pick with Space in the cards layout", async () => {
        const {merges, rowOf, user, chooseMerge} = await setup("cards")
        await chooseMerge()
        const card = rowOf("alpha-3").element as HTMLElement
        card.tabIndex = 0
        card.focus()
        await user.keyboard(" ")
        await flushPromises()
        expect(rowOf("alpha-3").classes()).toContain("selected")
        await user.keyboard(" ")
        await flushPromises()
        expect(rowOf("alpha-3").classes()).not.toContain("selected")
        await user.keyboard(" ")
        await user.click(getByRole(document.body, "button", {name: "Merge"}))
        await flushPromises()
        expect(merges()).toEqual([expect.objectContaining({sources: ["alpha-1"], targets: ["alpha-3"]})])
    })

    it("dims and picks cards in the cards layout", async () => {
        const {merges, rowOf, user, chooseMerge} = await setup("cards")
        await chooseMerge()
        expect(rowOf("alpha-2").attributes("aria-disabled")).toBe("true")
        expect(rowOf("alpha-3").attributes("aria-disabled")).toBeUndefined()
        await rowOf("alpha-2").trigger("click")
        await rowOf("alpha-3").trigger("click")
        await user.click(getByRole(document.body, "button", {name: "Merge"}))
        await flushPromises()
        expect(merges()).toEqual([expect.objectContaining({sources: ["alpha-1"], targets: ["alpha-3"]})])
    })

    it.each(["list", "cards"] as const)("leaves Enter and Space to a focused selection-bar button in the %s layout", async layout => {
        const {wrapper, rowOf, user} = await setup(layout)
        await wrapper.setProps({cursor: "alpha-3"})
        const close = getByRole(document.body, "button", {name: "Close selection"})
        close.focus()
        for (const key of [" ", "Enter"]) {
            const event = new KeyboardEvent("keydown", {key, bubbles: true, cancelable: true})
            close.dispatchEvent(event)
            await flushPromises()
            expect(event.defaultPrevented).toBe(false)
        }
        expect(rowOf("alpha-3").classes()).not.toContain("selected")
        expect(rowOf("alpha-1").classes()).toContain("selected")
        expect(queryByRole(document.body, "menu")).toBeNull()
        // Positive control: a letter still reaches the list from the bar.
        await user.keyboard("m")
        await flushPromises()
        expect(getByRole(document.body, "toolbar", {name: "Merge targets"})).toBeTruthy()
    })

    it.each(["list", "cards"] as const)("does not submit the merge from Enter on Cancel merge in the %s layout", async layout => {
        const {wrapper, merges, chooseMerge} = await setup(layout)
        await chooseMerge()
        await wrapper.setProps({cursor: "alpha-3"})
        const cancel = getByRole(document.body, "button", {name: "Cancel merge"})
        cancel.focus()
        const event = new KeyboardEvent("keydown", {key: "Enter", bubbles: true, cancelable: true})
        cancel.dispatchEvent(event)
        await flushPromises()
        expect(event.defaultPrevented).toBe(false)
        expect(merges()).toEqual([])
        expect(getByRole(document.body, "toolbar", {name: "Merge targets"})).toBeTruthy()
    })

    it("moves list arrows on from the focused row, not the cursor row", async () => {
        const {wrapper, rowOf, user} = await setup("list")
        await wrapper.setProps({cursor: "alpha-4"})
        const inner = rowOf("alpha-1").element.querySelector<HTMLElement>("a[href], button")!
        expect(inner).toBeTruthy()
        inner.focus()
        await user.keyboard("{ArrowDown}")
        expect(wrapper.emitted("cursor")!.at(-1)).toEqual(["alpha-2"])
    })
})

describe("RepoList while the state is only the last known one", () => {
    beforeEach(() => reloadSettings())
    const stale = {...view, seq: 2, stale: true, stale_reason: "waiting for the state service"}

    it("keeps the marks and picks, closes the bar and refuses the merge until the state is current", async () => {
        const {merges, rowOf, chooseMerge, handlers, dashboard} = await setup()
        const page = async (next: FrontPageView) => { handlers.onMessage({type: "front_page", v: PROTOCOL_VERSION, view: next}); await flushPromises() }
        await page(view)
        await chooseMerge()
        await rowOf("alpha-4").trigger("click")
        await page(stale)
        const merge = () => getByRole<HTMLButtonElement>(document.body, "button", {name: "Merge"})
        expect(merge().disabled).toBe(true)
        document.body.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true, cancelable: true}))
        await flushPromises()
        expect(dashboard.state.actionNotice).toContain("waiting for the state service")
        expect(rowOf("alpha-4").classes()).toContain("selected")
        await page({...view, seq: 3})
        expect(merges()).toEqual([])
        merge().click()
        await flushPromises()
        expect(merges()).toMatchObject([{sources: ["alpha-1"], targets: ["alpha-4"]}])
    })

    it("answers bulk and row letters with the reason and runs nothing", async () => {
        const {runs, handlers, dashboard, wrapper, send} = await setup("cards")
        handlers.onMessage({type: "action_menus", v: PROTOCOL_VERSION, disabled: false,
            containers: {"alpha-1": [{id: "stop-1", label: "Stop", section: "", danger: false, hotkey: "H"},
                {id: "fetch-1", label: "Fetch", section: "Git", danger: false, hotkey: "f"}]}})
        handlers.onMessage({type: "front_page", v: PROTOCOL_VERSION, view: stale})
        await flushPromises()
        expect(getByRole<HTMLButtonElement>(document.body, "button", {name: "Stop"}).disabled).toBe(true)
        const press = async (key: string) => { document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", {key, bubbles: true, cancelable: true})); await flushPromises() }
        await press("H")
        expect(dashboard.state.actionNotice).toContain("Nothing was sent")
        await press("Escape")
        dashboard.state.actionNotice = null
        wrapper.get<HTMLElement>('[data-container="alpha-1"]').element.focus()
        await press("H")
        expect(dashboard.state.actionNotice).toContain("Nothing was sent")
        // A letter that belongs to a submenu does nothing on a row, stale or not.
        dashboard.state.actionNotice = null
        await press("f")
        expect(dashboard.state.actionNotice).toBeNull()
        expect(runs()).toEqual([])
        expect(send.mock.calls.filter(([message]) => message.type === "run_menu_item")).toEqual([])
    })
})
