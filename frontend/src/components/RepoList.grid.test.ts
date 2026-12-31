import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils"
import {getByRole, queryByRole} from "@testing-library/dom"
import userEvent from "@testing-library/user-event"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory} from "vue-router"
import {HOLD_RELEASE_MS} from "../composables/useOrderHold"
import {DASHBOARD, Dashboard, type SocketLike} from "../dashboard"
import type {CardSession, ClientMessage, ContainerRow, FrontPageView, RepoRow} from "../protocol"
import {PROTOCOL_VERSION} from "../protocol"
import {createAppRouter} from "../router"
import {reloadSettings, updateSettings} from "../settings"
import type {SocketHandlers} from "../socket"
import {actionMenus, container, menuItem, repoGroup, snapshotOf} from "../test-builders"
import RepoList from "./RepoList.vue"

// The card grid as one keyboard widget, and the order it holds while in use.

// Hooks after a test run last first: the wrapper goes before its page is cleared.
afterEach(() => { document.body.innerHTML = "" })
enableAutoUnmount(afterEach)
beforeEach(() => { reloadSettings(); updateSettings({containerFilter: "all"}) })
afterEach(() => { vi.useRealTimers() })

const session = (id: string): CardSession => ({agent: "claude", state: "busy", activity_age_seconds: 5, session_id: id, identity: "unique"})
const withSessions = (name: string, ...ids: string[]) => container(name, "alpha", {card: {sessions: ids.map(session)}})

async function setup(...repos: RepoRow[]) {
    let handlers!: SocketHandlers
    const send = vi.fn((_message: ClientMessage) => true)
    const dashboard = new Dashboard((h): SocketLike => { handlers = h; return {start() {}, stop() {}, send} })
    dashboard.start()
    const names = repos.flatMap(repo => repo.containers.map(row => row.name))
    handlers.onMessage(actionMenus(Object.fromEntries(names.map(name => [name, [menuItem(`${name}-shell`, "Open shell")]]))))
    const router = createAppRouter(createMemoryHistory())
    const push = vi.spyOn(router, "push").mockResolvedValue(undefined)
    const wrapper = mount(RepoList, {attachTo: document.body, props: {view: snapshotOf(repos).view as FrontPageView, layout: "cards" as const, cursor: null},
        global: {plugins: [router], provide: {[DASHBOARD]: dashboard}}})
    await flushPromises()
    const card = (name: string) => document.querySelector<HTMLElement>(`[data-container="${name}"]`)!
    const order = () => [...document.querySelectorAll<HTMLElement>("[data-container]")].map(element => element.dataset.container)
    const update = async (...next: RepoRow[]) => { await wrapper.setProps({view: snapshotOf(next).view as FrontPageView}); await flushPromises() }
    return {wrapper, dashboard, handlers, send, push, card, order, update, user: userEvent.setup()}
}
const alpha = (...rows: ContainerRow[]) => repoGroup("alpha", ...rows)
const boxes = (...names: string[]) => names.map(name => container(name))
const tabStops = () => [...document.querySelectorAll<HTMLElement>("[data-list-keys] :is(a[href], button, [tabindex])")].filter(element => element.tabIndex >= 0)
const focused = () => document.activeElement as HTMLElement

describe("card grid focus", () => {
    it("is one tab stop whose controls follow only the focused card", async () => {
        const {card, user} = await setup(alpha(withSessions("alpha-1", "a"), withSessions("alpha-2", "b", "c")), repoGroup("beta", container("beta-1", "beta")))
        await flushPromises()
        const after = document.createElement("button")
        document.body.append(after)
        expect(tabStops()).toEqual([card("alpha-1")])

        await user.tab()
        expect(focused()).toBe(card("alpha-1"))
        await user.keyboard("j")
        expect(focused()).toBe(card("alpha-2"))
        await flushPromises()
        const own = tabStops()
        expect(own.length).toBeGreaterThan(5)
        expect(own.every(element => card("alpha-2").contains(element))).toBe(true)

        await user.tab()
        expect(card("alpha-2").contains(focused()) && focused() !== card("alpha-2")).toBe(true)
        await user.tab({shift: true})
        expect(focused()).toBe(card("alpha-2"))
        await user.tab()
        await user.tab()
        await user.keyboard("{Escape}")
        expect(focused()).toBe(card("alpha-2"))
        own.at(-1)!.focus()
        await user.tab()
        expect(focused()).toBe(after)
        await flushPromises()
        // The grid keeps its place for the way back, on the card and not on its last control.
        expect(tabStops()).toEqual([card("alpha-2")])
        await user.tab({shift: true})
        expect(focused()).toBe(card("alpha-2"))
    })

    it("reaches a heading's controls only from the heading", async () => {
        const {user} = await setup(alpha(...boxes("alpha-1")))
        const heading = document.querySelector<HTMLElement>("[data-repo-heading]")!
        await user.tab()
        await user.keyboard("k")
        expect(focused()).toBe(heading)
        await user.tab()
        expect(focused().getAttribute("aria-label")).toBe("Collapse repository alpha")
        await user.keyboard("{Escape}")
        expect(focused()).toBe(heading)
        await user.keyboard("{Escape}")
        expect(focused()).toBe(document.body)
    })

    it("falls back to the first card when the remembered one is filtered away, without moving focus there", async () => {
        const {card, update} = await setup(alpha(...boxes("alpha-1", "alpha-2")))
        card("alpha-2").focus()
        await flushPromises()
        await update(alpha(...boxes("alpha-1")))
        expect(focused()).toBe(document.body)
        expect(tabStops()).toEqual([card("alpha-1")])
    })

    it("keeps focus on the same container when joining a family draws its card anew", async () => {
        const {card, update} = await setup(alpha(...boxes("alpha-1", "alpha-2")))
        const before = card("alpha-2")
        before.focus()
        const child = {...container("alpha-3"), depth: 1, child: {orchestrator: "alpha-2", orchestrator_short_name: "2", state: "working", blocked_on: [], stale: false, warnings: []}} as unknown as ContainerRow
        await update(alpha(container("alpha-1"), {...container("alpha-2"), orchestrator: true, child_count: 1}, child))
        expect(card("alpha-2")).not.toBe(before)
        expect(focused()).toBe(card("alpha-2"))
    })

    it("goes to the card when a control with focus makes way for another, as the phase does for work", async () => {
        const {card, dashboard, handlers, user} = await setup(alpha(...boxes("alpha-1", "alpha-2")))
        dashboard.state.connected = true
        handlers.onMessage(actionMenus({"alpha-2": [{label: "Lifecycle", items: [menuItem("restart", "Restart", {target: "alpha-2"})]} as never]}))
        await flushPromises()
        const phase = () => card("alpha-2").querySelector<HTMLElement>("[data-phase-target]")!
        const trigger = phase()
        trigger.focus()
        await user.keyboard("{Enter}")
        await user.keyboard("{Enter}")
        await vi.waitFor(() => expect(phase().hasAttribute("data-operation")).toBe(true))
        expect(trigger.isConnected).toBe(false)
        expect(focused()).toBe(card("alpha-2"))
        // And back, when the work is done while its place has focus.
        phase().focus()
        dashboard.state.pendingActions = []
        await flushPromises()
        expect(phase().hasAttribute("data-operation")).toBe(false)
        expect(focused()).toBe(card("alpha-2"))
    })

    it("leaves focus alone that had moved on before the control left", async () => {
        const {card, dashboard, handlers} = await setup(alpha(...boxes("alpha-1", "alpha-2")))
        handlers.onMessage(actionMenus({"alpha-2": [{label: "Lifecycle", items: [menuItem("restart", "Restart")]} as never]}))
        await flushPromises()
        const phase = () => card("alpha-2").querySelector<HTMLElement>("[data-phase-target]")!
        const outside = document.createElement("button")
        document.body.append(outside)
        for (const leave of [() => outside.focus(), () => phase().blur()]) {
            phase().focus()
            leave()
            const left = focused()
            await flushPromises()
            dashboard.state.pendingActions = [{requestId: "r", entryId: null, label: "Restart", target: "alpha-2"} as never]
            await flushPromises()
            expect(phase().hasAttribute("data-operation")).toBe(true)
            expect(focused()).toBe(left)
            dashboard.state.pendingActions = []
            await flushPromises()
        }
    })
})

describe("card grid shortcuts", () => {
    it("opens the session, the chooser or the container with Shift+Enter and the menu with Enter", async () => {
        const {card, push, user} = await setup(alpha(withSessions("alpha-1", "a"), withSessions("alpha-2", "b", "c"), container("alpha-3")))
        card("alpha-1").focus()
        await user.keyboard("{Shift>}{Enter}{/Shift}")
        expect(push).toHaveBeenLastCalledWith({name: "session", params: {prefix: "alpha", agent: "claude", sessionId: "a"}})
        expect(queryByRole(document.body, "menu")).toBeNull()
        card("alpha-3").focus()
        await user.keyboard("{Shift>}{Enter}{/Shift}")
        expect(push).toHaveBeenLastCalledWith({name: "container", params: {name: "alpha-3"}})
        push.mockClear()

        card("alpha-2").focus()
        await user.keyboard("{Shift>}{Enter}{/Shift}")
        expect(getByRole(document.body, "dialog", {name: "2 · 2 live"})).toBeTruthy()
        await user.keyboard("{Escape}")
        await vi.waitFor(() => expect(focused()).toBe(card("alpha-2")))
        await user.keyboard("{Enter}")
        await vi.waitFor(() => expect(getByRole(document.body, "menu", {name: "Actions for alpha-2"})).toBeTruthy())
        expect(push).not.toHaveBeenCalled()
    })

    it("marks with Space, opens the bulk menu with Enter and cancels with Escape after the menu", async () => {
        const {card, push, user, dashboard, wrapper} = await setup(alpha(withSessions("alpha-1", "a"), withSessions("alpha-2", "b")))
        card("alpha-1").focus()
        await user.keyboard(" ")
        await user.keyboard("j")
        await user.keyboard(" ")
        expect(wrapper.findAll(".card.selected")).toHaveLength(2)
        dashboard.state.bulkActions = [{verb: "stop", label: "Stop"}] as typeof dashboard.state.bulkActions
        dashboard.state.bulkActionsPending = false
        await flushPromises()
        for (const enter of ["{Shift>}{Enter}{/Shift}", "{Enter}"]) {
            await user.keyboard(enter)
            await vi.waitFor(() => expect(getByRole(document.body, "menu", {name: "More selected container actions"})).toBeTruthy())
            await user.keyboard("{Escape}")
            await vi.waitFor(() => expect(queryByRole(document.body, "menu")).toBeNull())
            card("alpha-2").focus()
        }
        expect(wrapper.findAll(".card.selected")).toHaveLength(2)
        // From a control inside a card the first Escape returns to the card.
        card("alpha-2").querySelector<HTMLElement>("[data-row-menu]")!.focus()
        await user.keyboard("{Escape}")
        expect(focused()).toBe(card("alpha-2"))
        expect(wrapper.findAll(".card.selected")).toHaveLength(2)
        await user.keyboard("{Escape}")
        expect(wrapper.findAll(".card.selected")).toHaveLength(0)
        expect(focused()).toBe(card("alpha-2"))
        expect(push).not.toHaveBeenCalled()
    })

    it("leaves its keys to a text field and to a control outside the grid", async () => {
        const {card, user, wrapper} = await setup(alpha(...boxes("alpha-1")))
        const field = document.createElement("input"), button = document.createElement("button")
        document.body.append(field, button)
        card("alpha-1").focus()
        await user.keyboard(" ")
        field.focus()
        await user.keyboard("j {Escape}")
        expect(field.value).toBe("j ")
        expect(focused()).toBe(field)
        expect(wrapper.findAll(".card.selected")).toHaveLength(1)
        button.focus()
        await user.keyboard(" ")
        expect(wrapper.findAll(".card.selected")).toHaveLength(1)
        expect(focused()).toBe(button)
    })

    it.each([["the surface", "[data-card-surface]"], ["the agents", "[data-agent-pill]"], ["the name", "[data-card-name]"], ["the menu", "[data-row-menu]"]])(
        "only marks on a click on %s while selecting, whatever the modifiers", async (_name, part) => {
            const {card, push, user, wrapper} = await setup(alpha(withSessions("alpha-1", "a"), withSessions("alpha-2", "b", "c"), container("alpha-3")))
            card("alpha-1").focus()
            await user.keyboard(" ")
            const marked = () => wrapper.findAll(".card.selected").map(element => element.attributes("data-container"))
            for (const name of ["alpha-2", "alpha-3"]) {
                await user.click(card(name).querySelector(part)!)
                expect(marked()).toContain(name)
                await user.keyboard("{Control>}")
                await user.click(card(name).querySelector(part)!)
                await user.keyboard("{/Control}")
                expect(marked()).not.toContain(name)
            }
            await user.click(card("alpha-1").querySelector(part)!)
            await user.click(card("alpha-1").querySelector(part)!)
            // A press leaves focus on the card, never in the control it met.
            expect(focused().closest("[data-container]") === null || focused() === card("alpha-1")).toBe(true)
            await user.keyboard("{Shift>}")
            await user.click(card("alpha-3").querySelector(part)!)
            await user.keyboard("{/Shift}")
            expect(marked()).toEqual(["alpha-1", "alpha-2", "alpha-3"])
            const middle = new MouseEvent("auxclick", {button: 1, bubbles: true, cancelable: true})
            card("alpha-1").querySelector(part)!.dispatchEvent(middle)
            expect(middle.defaultPrevented).toBe(true)
            expect(push).not.toHaveBeenCalled()
            expect(queryByRole(document.body, "menu")).toBeNull()
            expect(queryByRole(document.body, "dialog")).toBeNull()
        })

    it("leaves modified and middle clicks on a link to the browser outside selection", async () => {
        const {card, push, wrapper} = await setup(alpha(withSessions("alpha-1", "a")))
        const link = card("alpha-1").querySelector<HTMLElement>("a[data-card-surface]")!
        const middle = new MouseEvent("auxclick", {button: 1, bubbles: true, cancelable: true})
        link.dispatchEvent(middle)
        expect(middle.defaultPrevented).toBe(false)
        const modified = new MouseEvent("click", {ctrlKey: true, bubbles: true, cancelable: true})
        link.dispatchEvent(modified)
        expect(modified.defaultPrevented).toBe(false)
        expect(push).not.toHaveBeenCalled()
        expect(wrapper.findAll(".card.selected")).toHaveLength(0)
    })

    it.each(["[data-card-surface]", "[data-card-name]", "[data-row-menu]"])("does not act on a click on %s whose press began on a card that has left", async part => {
        const {card, push, update} = await setup(alpha(withSessions("alpha-1", "a"), withSessions("alpha-2", "b")))
        card("alpha-1").querySelector("[data-card-surface]")!.dispatchEvent(new MouseEvent("pointerdown", {bubbles: true, button: 0}))
        await update(alpha(withSessions("alpha-2", "b")))
        const click = new MouseEvent("click", {bubbles: true, cancelable: true, detail: 1})
        card("alpha-2").querySelector(part)!.dispatchEvent(click)
        await flushPromises()
        expect(click.defaultPrevented).toBe(true)
        expect(push).not.toHaveBeenCalled()
        expect(queryByRole(document.body, "menu")).toBeNull()
    })
})

describe("card order hold", () => {
    const over = (element: Element, relatedTarget: Element | null = null) => element.dispatchEvent(new MouseEvent("pointerover", {bubbles: true, relatedTarget}))
    const out = (element: Element, relatedTarget: Element | null = null) => element.dispatchEvent(new MouseEvent("pointerout", {bubbles: true, relatedTarget}))
    const stopped = (name: string) => container(name, "alpha", {state: "Stopped"})
    async function release() { await vi.advanceTimersByTimeAsync(HOLD_RELEASE_MS + 50); await flushPromises() }

    it("holds the order under the pointer, keeps readings live and applies only the latest order", async () => {
        vi.useFakeTimers()
        const {card, order, update} = await setup(alpha(...boxes("alpha-1", "alpha-2", "alpha-3")))
        over(card("alpha-1"))
        await update(alpha(container("alpha-2"), container("alpha-3"), stopped("alpha-1")))
        expect(order()).toEqual(["alpha-1", "alpha-2", "alpha-3"])
        expect(card("alpha-1").dataset.state).toBe("Stopped")
        await update(alpha(container("alpha-1"), container("alpha-3"), stopped("alpha-2")))
        await release()
        expect(order()).toEqual(["alpha-1", "alpha-2", "alpha-3"])
        // From card to card is one hold, however long the gap between them takes within reason.
        out(card("alpha-1"))
        await vi.advanceTimersByTimeAsync(HOLD_RELEASE_MS - 50)
        over(card("alpha-3"))
        await release()
        expect(order()).toEqual(["alpha-1", "alpha-2", "alpha-3"])
        out(card("alpha-3"))
        await release()
        expect(order()).toEqual(["alpha-1", "alpha-3", "alpha-2"])
    })

    it("lasts until the last of several reasons ends", async () => {
        vi.useFakeTimers()
        const {card, order, update} = await setup(alpha(...boxes("alpha-1", "alpha-2")))
        await flushPromises()
        const menu = card("alpha-1").querySelector<HTMLElement>("[data-row-menu]")!
        // Vue drops an event as old as its listener.
        await vi.advanceTimersByTimeAsync(10)
        over(card("alpha-1"))
        menu.focus()
        menu.click()
        await flushPromises()
        expect(menu.getAttribute("aria-expanded")).toBe("true")
        await update(alpha(container("alpha-2"), stopped("alpha-1")))
        out(card("alpha-1"))
        await release()
        expect(order()).toEqual(["alpha-1", "alpha-2"])
        document.querySelector('[role="menu"]')!.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true, cancelable: true}))
        await release()
        expect(menu.getAttribute("aria-expanded")).toBe("false")
        // The menu gave focus back to its button, which is inside the grid.
        expect(focused()).toBe(menu)
        expect(order()).toEqual(["alpha-1", "alpha-2"])
        menu.blur()
        await release()
        expect(order()).toEqual(["alpha-2", "alpha-1"])
    })

    it("counts focus only while the browser shows it, not what a mouse click left behind", async () => {
        vi.useFakeTimers()
        const {card, order, update} = await setup(alpha(...boxes("alpha-1", "alpha-2")))
        const menu = card("alpha-1").querySelector<HTMLElement>("[data-row-menu]")!
        // jsdom shows every focus; which one a real browser shows is tested in tests_e2e.
        let shown = false
        const matches = menu.matches.bind(menu)
        Object.defineProperty(menu, "matches", {value: (selector: string) => selector === ":focus-visible" ? shown : matches(selector)})
        menu.focus()
        await update(alpha(container("alpha-2"), stopped("alpha-1")))
        expect(order()).toEqual(["alpha-2", "alpha-1"])
        menu.blur()
        shown = true
        menu.focus()
        await update(alpha(container("alpha-1"), stopped("alpha-2")))
        await release()
        expect(order()).toEqual(["alpha-2", "alpha-1"])
    })

    it("holds the repositories' order and a chosen sort too", async () => {
        vi.useFakeTimers()
        const beta = repoGroup("beta", container("beta-1", "beta"))
        const {card, order, update, handlers} = await setup(alpha(...boxes("alpha-1", "alpha-2")), beta)
        card("alpha-1").focus()
        handlers.onMessage({type: "view_settings", v: PROTOCOL_VERSION, columns: [], fields: [], sort_field: "name", sort_desc: true} as unknown as Parameters<SocketHandlers["onMessage"]>[0])
        await update(beta, alpha(...boxes("alpha-2", "alpha-1")))
        expect(order()).toEqual(["alpha-1", "alpha-2", "beta-1"])
        card("alpha-1").blur()
        await release()
        expect(order()).toEqual(["beta-1", "alpha-2", "alpha-1"])
    })

    it("never holds membership or a chosen filter, and adds new rows without moving the held ones", async () => {
        const {card, order, update} = await setup(alpha(container("alpha-1"), stopped("alpha-2"), container("alpha-3")))
        card("alpha-3").focus()
        await update(alpha(container("alpha-4"), container("alpha-3"), stopped("alpha-2")))
        expect(order()).toEqual(["alpha-3", "alpha-2", "alpha-4"])
        expect(focused()).toBe(card("alpha-3"))
        updateSettings({containerFilter: "running"})
        await flushPromises()
        expect(order()).toEqual(["alpha-3", "alpha-4"])
    })

    it("ends with the removed card that caused it and passes nothing on", async () => {
        vi.useFakeTimers()
        const {card, order, update} = await setup(alpha(...boxes("alpha-1", "alpha-2", "alpha-3")))
        over(card("alpha-1"))
        card("alpha-1").focus()
        await update(alpha(container("alpha-3"), stopped("alpha-2")))
        expect(order()).toEqual(["alpha-2", "alpha-3"])
        expect(focused()).toBe(document.body)
        await release()
        expect(order()).toEqual(["alpha-3", "alpha-2"])
    })
})
