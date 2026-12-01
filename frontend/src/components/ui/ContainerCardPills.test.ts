import {flushPromises, mount} from "@vue/test-utils"
import {afterEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory, createRouter} from "vue-router"
import {getAllByRole, getByRole} from "@testing-library/dom"
import {createAppRouter} from "../../router"
import type {ContainerRow} from "../../protocol"
import ContainerCard from "./ContainerCard.vue"
import {PHONE_QUERY} from "./pillFit"

const states = ["waiting", "busy", "shell", "idle"]
function rowOf(count: number): ContainerRow {
    return {
        name: "alpha", agent: "waiting", state: "Running", phase: null, cells: ["alpha"], depth: 0, orchestrator: false, child_count: 0, child: null,
        card: {sessions: states.slice(0, count).map((state, i) => ({agent: `a${i}`, state, activity_age_seconds: 60 * (i + 1)})),
            cpu: {percent: null, limit_cores: null, load_level: "ok"}, memory: {used_bytes: null, limit_bytes: null, load_level: "ok"}, git: {ahead: null, behind: null}},
    }
}

// jsdom has no layout: give the measured elements the widths the fit reads.
function layout(rowWidth: number, pill = 60) {
    const width = function (this: HTMLElement) {
        if (this.classList.contains("list-row")) return rowWidth
        if (this.classList.contains("session-pill")) return pill
        if (this.hasAttribute("data-pill-more")) return 30
        return 32 // the actions menu
    }
    vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockImplementation(width)
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(width)
    const real = window.getComputedStyle
    vi.spyOn(window, "getComputedStyle").mockImplementation(el => {
        const style = real(el)
        return new Proxy(style, {get: (target, key) => key === "paddingLeft" || key === "paddingRight" ? "16px" : key === "columnGap" ? "4px" : Reflect.get(target, key)})
    })
}
async function mountCard(count: number, rowWidth: number, pill = 60) {
    layout(rowWidth, pill)
    const card = mount(ContainerCard, {props: {row: rowOf(count)}, attachTo: document.body, global: {plugins: [createAppRouter(createMemoryHistory())]}})
    await flushPromises()
    return card
}
const shown = (card: ReturnType<typeof mount>) => card.findAll(".session-pill:not([data-folded])").length
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); document.body.innerHTML = "" })

describe("ContainerCard pill overflow", () => {
    it("shows every pill when they fit half the row, and no usable +N", async () => {
        const card = await mountCard(2, 600)
        expect(shown(card)).toBe(2)
        expect(card.get("[data-pill-more]").attributes("data-folded")).toBeDefined()
    })

    it("folds the least urgent pills into +N on a 300px card, keeping the most urgent", async () => {
        // inner 300-32 = 268, budget 134-32-4 = 98: one pill (60) + chip (30) + gap fits, two do not.
        const card = await mountCard(4, 300)
        expect(shown(card)).toBe(1)
        expect(card.get(".session-pill:not([data-folded])").attributes("data-state")).toBe("waiting")
        const more = card.get("[data-pill-more]")
        expect(more.attributes("data-folded")).toBeUndefined()
        expect(more.text()).toBe("+3")
        expect(more.element.tagName).toBe("BUTTON")
    })

    it("folds only what does not fit on a wide card", async () => {
        // inner 568, budget 284-36 = 248: three pills (188) + chip (34) = 222 fit, four (252) do not.
        const card = await mountCard(4, 600)
        expect(shown(card)).toBe(3)
        expect(card.get("[data-pill-more]").text()).toBe("+1")
    })

    it("shows exactly the most urgent pill and +N below 300px, however much room", async () => {
        const card = await mountCard(3, 299, 20) // all three would fit the budget
        expect(shown(card)).toBe(1)
        expect(card.get("[data-pill-more]").text()).toBe("+2")
    })

    it("shows exactly the most urgent pill and +N on a phone, even on a card wider than 300px", async () => {
        vi.stubGlobal("matchMedia", (query: string) => ({matches: query === PHONE_QUERY, media: query}))
        const card = await mountCard(3, 358, 20) // a 390px phone's card; all three would fit
        expect(shown(card)).toBe(1)
        expect(card.get("[data-pill-more]").text()).toBe("+2")
    })

    it("keeps every fitting pill off a phone on the same card width", async () => {
        vi.stubGlobal("matchMedia", (query: string) => ({matches: false, media: query}))
        const card = await mountCard(3, 358, 20)
        expect(shown(card)).toBe(3)
    })

    it("lists every session in the +N tooltip", async () => {
        const card = await mountCard(4, 300)
        expect(card.get("[data-pill-more]").attributes("title")).toBe(
            "a0: waiting for you, 1m\na1: working, 2m\na2: shell, 3m\na3: idle, 4m")
    })

    it("emits more with the chip when it is activated", async () => {
        const card = await mountCard(4, 300)
        await card.get("[data-pill-more]").trigger("click")
        const emitted = card.emitted("more")
        expect(emitted).toHaveLength(1)
        expect((emitted![0][0] as HTMLElement).hasAttribute("data-pill-more")).toBe(true)
    })

    it("has no layout (no width): shows every pill", async () => {
        const card = mount(ContainerCard, {props: {row: rowOf(4)}, attachTo: document.body, global: {plugins: [createAppRouter(createMemoryHistory())]}})
        await flushPromises()
        expect(shown(card)).toBe(4)
    })

    it("opens a picker of the folded sessions from +N; choosing one opens it", async () => {
        layout(300)
        const stub = {template: "<div />"}
        const router = createRouter({history: createMemoryHistory(), routes: [
            {path: "/", name: "front", component: stub},
            {path: "/repos/:prefix/sessions/:agent/:sessionId", name: "session", component: stub},
        ]})
        await router.push("/")
        const value = rowOf(4)
        value.card!.sessions = value.card!.sessions.map((session, i) => ({...session, session_id: i === 3 ? null : `s${i}`}))
        const card = mount(ContainerCard, {props: {row: value, prefix: "work"}, attachTo: document.body, global: {plugins: [router]}})
        await flushPromises()
        vi.mocked(window.getComputedStyle).mockRestore() // the menu's own layout code needs the real one
        await card.get("[data-pill-more]").trigger("click")
        await flushPromises()
        const menu = getByRole(document.body, "menu", {name: "More sessions in alpha"})
        const items = getAllByRole(menu, "menuitem")
        // The waiting pill stays on the card; the picker holds the other three, most urgent first.
        expect(items.map(item => item.textContent?.trim())).toEqual(["a1: working, 2m", "a2: shell, 3m", "a3: idle, 4m"])
        expect(items[2]!.getAttribute("aria-disabled")).toBe("true")
        items[1]!.click()
        await flushPromises()
        expect(router.currentRoute.value.name).toBe("session")
        expect(router.currentRoute.value.params).toEqual({prefix: "work", agent: "a2", sessionId: "s2"})
        card.unmount()
    })
})
