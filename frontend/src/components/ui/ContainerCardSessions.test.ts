import {flushPromises, mount} from "@vue/test-utils"
import {getByRole, queryByRole, within} from "@testing-library/dom"
import {afterEach, describe, expect, it, vi} from "vitest"
import {createMemoryHistory, createRouter} from "vue-router"
import type {CardSession, ContainerRow} from "../../protocol"
import {container} from "../../test-builders"
import ContainerCard from "./ContainerCard.vue"

function session(id: string | null, state: string, minutes: number, more: Partial<CardSession> = {}): CardSession {
    return {agent: "claude", state, activity_age_seconds: 5, state_age_seconds: 60 * minutes, session_id: id,
        identity: id ? "unique" : "missing", title: `Task ${id ?? "unnamed"}`, title_is_fallback: false, title_is_generic: false, ...more}
}
const rowOf = (...sessions: CardSession[]): ContainerRow => container("alpha", "work", {short_name: "alpha", card: {sessions}})
const WAITING = session("wait", "waiting", 14)
const BUSY = session("busy", "busy", 2)
const IDLE = session("idle", "idle", 30, {agent: "codex"})

async function mountCard(row: ContainerRow, props: Record<string, unknown> = {}, at = "/") {
    const stub = {template: "<div />"}
    const router = createRouter({history: createMemoryHistory(), routes: [
        {path: "/", name: "front", component: stub},
        {path: "/containers/:name", name: "container", component: stub},
        {path: "/repos/:prefix/sessions", name: "repo-sessions", component: stub},
        {path: "/repos/:prefix/sessions/:agent/:sessionId", name: "session", component: stub},
    ]})
    await router.push(at)
    const card = mount(ContainerCard, {props: {row, prefix: "work", ...props}, attachTo: document.body, global: {plugins: [router]}})
    await flushPromises()
    return {card, router, path: () => router.currentRoute.value.fullPath}
}
type Mounted = Awaited<ReturnType<typeof mountCard>>
const surface = ({card}: Mounted) => card.get("[data-card-surface]")
const pill = ({card}: Mounted) => card.get("[data-agent-pill]")
const chooser = () => queryByRole(document.body, "dialog", {name: /^alpha · /})
const rows = () => within(chooser()!).getAllByRole("listitem")
    .map(item => [...item.querySelectorAll(".list-row-leading > :not(.session-pill-placeholder), .list-row-title, .list-row-secondary")].map(part => part.textContent!.trim()).join(" ").trim())
const press = {pointerId: 1, pointerType: "mouse", button: 0, isPrimary: true}
afterEach(() => { vi.restoreAllMocks(); document.body.innerHTML = "" })

const TARGETS = [["surface", surface], ["pill", pill]] as const

describe("Opening agent sessions from the card", () => {
    it.each(TARGETS)("opens the only live session's transcript from the %s, a real link", async (_name, target) => {
        const mounted = await mountCard(rowOf(BUSY))
        expect(target(mounted).attributes("href")).toBe("/repos/work/sessions/claude/busy")
        await target(mounted).trigger("click")
        await flushPromises()
        expect(mounted.path()).toBe("/repos/work/sessions/claude/busy")
        expect(mounted.card.emitted("navigate")).toHaveLength(1)
        expect(chooser()).toBeNull()
        mounted.card.unmount()
    })

    it("draws a dim empty pill without a live session, and opens the container", async () => {
        const mounted = await mountCard(rowOf())
        expect(pill(mounted).attributes("aria-label")).toBe("No live session")
        expect(pill(mounted).text()).toBe("—")
        expect(surface(mounted).attributes("href")).toBe("/containers/alpha")
        await pill(mounted).trigger("click")
        await flushPromises()
        expect(mounted.path()).toBe("/containers/alpha")
        mounted.card.unmount()
    })

    it("tells unreadable sessions from none", async () => {
        const mounted = await mountCard({...rowOf(), card: undefined})
        expect(pill(mounted).attributes("aria-label")).toBe("Sessions unknown")
        expect(pill(mounted).text()).toBe("?")
        mounted.card.unmount()
    })

    describe("a click on a figure that only explains itself", () => {
        /** What the card's own link gets of a click on the context figure. */
        async function clicked(type: "click" | "auxclick", init: MouseEventInit, props = {}, change?: ContainerRow) {
            const {card} = await mountCard(rowOf(BUSY), {selectionEnabled: true, ...props})
            const got: [string, number, boolean][] = []
            const watch = (event: Event) => {
                if (event.target !== card.get("[data-card-surface]").element) return
                const {type, button, ctrlKey} = event as MouseEvent
                got.push([type, button, ctrlKey])
                event.preventDefault()
            }
            document.body.addEventListener("click", watch)
            document.body.addEventListener("auxclick", watch)
            const figure = card.get("span[data-context-meter]").element
            figure.dispatchEvent(new MouseEvent("pointerdown", {bubbles: true, button: init.button}))
            if (change) await card.setProps({row: change})
            const event = new MouseEvent(type, {bubbles: true, cancelable: true, detail: 1, ...init})
            figure.dispatchEvent(event)
            await flushPromises()
            document.body.removeEventListener("click", watch)
            document.body.removeEventListener("auxclick", watch)
            const selected = card.emitted("select")
            card.unmount()
            return {got, selected}
        }
        it("is the card's own, also in a new tab", async () => {
            expect(await clicked("click", {ctrlKey: true})).toEqual({got: [["click", 0, true]], selected: undefined})
            expect(await clicked("auxclick", {button: 1})).toEqual({got: [["click", 1, false]], selected: undefined})
            expect((await clicked("auxclick", {button: 2})).got).toEqual([])
        })
        it("opens no chooser for a middle click", async () => {
            const mounted = await mountCard(rowOf(BUSY, WAITING))
            const figure = mounted.card.get("span[data-context-meter]")
            for (const [type, button, open] of [["auxclick", 1, false], ["click", 0, true]] as const) {
                await figure.trigger("pointerdown", {button})
                await figure.trigger(type, {button, detail: 1})
                await flushPromises()
                expect(!!chooser()).toBe(open)
            }
            mounted.card.unmount()
        })
        it("marks the card once while cards are being marked, and opens nothing", async () => {
            const marking = await clicked("click", {ctrlKey: true}, {selecting: true})
            expect(marking.got).toEqual([])
            expect(marking.selected).toEqual([[{shiftKey: false, ctrlKey: true}]])
            expect(await clicked("auxclick", {button: 1}, {selecting: true})).toEqual({got: [], selected: undefined})
        })
        it("opens nothing when the session changed under the press", async () => {
            for (const [type, button] of [["click", 0], ["auxclick", 1]] as const)
                expect((await clicked(type, {button}, {}, rowOf(IDLE))).got).toEqual([])
        })
    })

    // The server sends the sessions it could read, so an unreadable agent leaves an empty list.
    const unread = (...sessions: CardSession[]): ContainerRow => container("alpha", "work", {short_name: "alpha", card: {sessions, sessions_known: false}})

    it("does not call unread agents none, and still opens the container", async () => {
        const mounted = await mountCard(unread())
        expect(pill(mounted).attributes("aria-label")).toBe("Sessions unknown")
        expect(pill(mounted).text()).toBe("?")
        expect(pill(mounted).attributes("aria-description")).toContain("agents could not be read")
        expect(mounted.card.get("[data-context-meter]").attributes("aria-label")).toBe("Context unknown")
        expect(mounted.card.get("[data-context-meter]").text()).toBe("?")
        expect(surface(mounted).attributes("href")).toBe("/containers/alpha")
        mounted.card.unmount()
    })

    it("shows the sessions it could read and says that others may be missing", async () => {
        for (const sessions of [[BUSY], [BUSY, WAITING]]) {
            const mounted = await mountCard(unread(...sessions))
            expect(pill(mounted).findAll("[data-state]")).toHaveLength(sessions.length)
            expect(pill(mounted).attributes("aria-description")).toContain("there may be more sessions")
            await mounted.card.setProps({row: rowOf(...sessions)})
            expect(pill(mounted).attributes("aria-description")).not.toContain("there may be more sessions")
            mounted.card.unmount()
        }
    })

    it("does not call a session ended in the chooser when it could not be read, and says what is missing", async () => {
        const mounted = await mountCard(rowOf(BUSY, WAITING))
        await surface(mounted).trigger("click")
        await flushPromises()
        expect(chooser()!.textContent).not.toContain("could not be read")
        await mounted.card.setProps({row: unread(WAITING)})
        await flushPromises()
        expect(rows()).toEqual(["◆14m Task wait claude · waiting for you", "Task busy claude · live or ended", "Session history"])
        expect(chooser()!.textContent).toContain("Some agents could not be read, so there may be more sessions")
        await mounted.card.setProps({row: rowOf(WAITING)})
        await flushPromises()
        expect(rows()[1]).toBe("Task busy claude · ended")
        mounted.card.unmount()
    })

    it("says so in the menu row too", async () => {
        const words = async (row: ContainerRow) => {
            const {card} = await mountCard(row, {breadcrumb: true})
            const found = [card.get(".row-words").text(), card.get(".row-status").text()]
            card.unmount()
            return found
        }
        expect((await words(rowOf()))[0]).toBe("running")
        const [none, shown] = await words(unread())
        expect(none).toBe("running; Sessions unknown")
        expect(shown).toMatch(/\?$/)
        expect((await words(unread(BUSY)))[0]).toContain("there may be more sessions")
    })

    it.each(TARGETS)("opens one chooser of every session from the %s", async (_name, target) => {
        const mounted = await mountCard(rowOf(IDLE, BUSY, WAITING))
        expect(target(mounted).element.tagName).toBe("BUTTON")
        await target(mounted).trigger("click")
        await flushPromises()
        expect(mounted.path()).toBe("/")
        expect(mounted.card.emitted("navigate")).toBeUndefined()
        expect(document.querySelectorAll('[role="dialog"]')).toHaveLength(1)
        // Most urgent first over all agents, whatever order the server lists them in.
        expect(rows()).toEqual([
            "◆14m Task wait claude · waiting for you", "●2m Task busy claude · working",
            "○30m Task idle codex · idle", "Session history"])
        const link = within(chooser()!).getByRole("link", {name: /^Task idle/})
        expect(link.getAttribute("href")).toBe("/repos/work/sessions/codex/idle")
        link.click()
        await flushPromises()
        expect(mounted.path()).toBe("/repos/work/sessions/codex/idle")
        expect(mounted.card.emitted("navigate")).toHaveLength(1)
        expect(chooser()).toBeNull()
        mounted.card.unmount()
    })

    it("marks sessions by one urgency order, and counts the ones beyond three", async () => {
        const mounted = await mountCard(rowOf(IDLE, session("e", "error:quota", 1, {agent: "codex"}), BUSY, WAITING, session("i2", "idle", 1)))
        expect(pill(mounted).findAll("[data-state]").map(mark => mark.text())).toEqual(["✖", "◆", "●"])
        expect(pill(mounted).get("[data-pill-count]").text()).toBe("+2")
        expect(pill(mounted).attributes("aria-label")).toBe("5 live sessions of alpha")
        expect(pill(mounted).attributes("aria-haspopup")).toBe("dialog")
        await mounted.card.setProps({row: rowOf(BUSY, WAITING)})
        expect(pill(mounted).get("[data-pill-count]").text()).toBe("2")
        mounted.card.unmount()
    })

    it("offers the session history and returns focus when dismissed", async () => {
        const mounted = await mountCard(rowOf(BUSY, WAITING))
        await surface(mounted).trigger("click")
        await flushPromises()
        expect(within(chooser()!).getByRole("link", {name: "Session history"}).getAttribute("href")).toBe("/repos/work/sessions")
        getByRole(document.body, "button", {name: "Close sessions"}).click()
        await flushPromises()
        expect(chooser()).toBeNull()
        expect(document.activeElement).toBe(pill(mounted).element)
        mounted.card.unmount()
    })

    it.each([
        ["missing", session(null, "busy", 2), "The agent has not reported this session's id"],
        ["ambiguous", session("dup", "busy", 2, {identity: "ambiguous"}), "This session is live in several containers"],
        ["unstated", {...session("old", "busy", 2), identity: undefined}, "The agent has not reported this session's id"],
    ] as const)("never navigates for a %s identity, and says why", async (_name, only, reason) => {
        for (const [, target] of TARGETS) {
            const mounted = await mountCard(rowOf(only))
            expect(target(mounted).attributes("href")).toBeUndefined()
            expect(pill(mounted).attributes("aria-description")).toContain(reason)
            await target(mounted).trigger("click")
            await flushPromises()
            expect(mounted.path()).toBe("/")
            expect(rows()[0]).toContain(reason)
            expect(within(chooser()!).getAllByRole("link").map(link => link.textContent!.trim())).toEqual(["Session history"])
            mounted.card.unmount()
        }
    })

    it("does not guess a repository", async () => {
        const mounted = await mountCard(rowOf(BUSY), {prefix: undefined})
        expect(surface(mounted).attributes("href")).toBeUndefined()
        expect(pill(mounted).attributes("aria-description")).toContain("repository is unknown")
        mounted.card.unmount()
    })

    it.each(TARGETS)("opens the chooser in the reader even for one session, from the %s, marking the current one", async (_name, target) => {
        const mounted = await mountCard(rowOf(BUSY), {reader: true}, "/repos/work/sessions/claude/busy")
        await target(mounted).trigger("click")
        await flushPromises()
        expect(rows()).toEqual(["●2m Task busy claude · working · Current", "Session history"])
        expect(within(chooser()!).getByRole("link", {name: /^Task busy/}).getAttribute("aria-current")).toBe("true")
        mounted.card.unmount()
    })

    it("marks as current only the same agent's session of the same repository", async () => {
        const mounted = await mountCard(rowOf(BUSY, {...BUSY, agent: "codex"}), {reader: true}, "/repos/work/sessions/codex/busy")
        await surface(mounted).trigger("click")
        await flushPromises()
        expect(rows().filter(text => text.includes("Current"))).toEqual(["●2m Task busy codex · working · Current"])
        mounted.card.unmount()
    })

    it("lists the session being read as ended when it is no longer live, once, in the reader alone", async () => {
        const at = "/repos/work/sessions/claude/gone"
        const mounted = await mountCard(rowOf(BUSY), {reader: true, sessionTitle: "Finished work"}, at)
        await surface(mounted).trigger("click")
        await flushPromises()
        expect(rows()).toEqual(["●2m Task busy claude · working", "Finished work claude · ended · Current", "Session history"])
        expect(chooser()!.getAttribute("aria-label") ?? chooser()!.textContent).toContain("1 live")
        const own = within(chooser()!).getByRole("link", {name: /^Finished work/})
        expect([own.getAttribute("aria-current"), own.getAttribute("href")]).toEqual(["true", at])
        // Resumed, it takes its live reading in the same row.
        await mounted.card.setProps({row: rowOf(session("gone", "waiting", 1), BUSY)})
        expect(rows()).toEqual(["●2m Task busy claude · working", "◆1m Task gone claude · waiting for you · Current", "Session history"])
        mounted.card.unmount()

        const plain = await mountCard(rowOf(BUSY, WAITING), {}, at)
        await surface(plain).trigger("click")
        await flushPromises()
        expect(rows().filter(text => /ended|Current/.test(text))).toEqual([])
        plain.card.unmount()
    })

    it("keeps the container behind its name in every mode", async () => {
        for (const reader of [false, true]) {
            const mounted = await mountCard(rowOf(BUSY, WAITING), {reader})
            expect(mounted.card.get("[data-card-name]").attributes("href")).toBe("/containers/alpha")
            mounted.card.unmount()
        }
    })

    it("only selects from the surface and the pill in selection mode", async () => {
        for (const row of [rowOf(), rowOf(BUSY), rowOf(BUSY, WAITING)]) {
            const mounted = await mountCard(row, {selectionEnabled: true, selecting: true})
            await surface(mounted).trigger("click")
            await pill(mounted).trigger("click")
            await flushPromises()
            expect(mounted.card.emitted("select")).toHaveLength(2)
            expect(mounted.path()).toBe("/")
            expect(chooser()).toBeNull()
            mounted.card.unmount()
        }
    })

    it("leads a part without an action to the same place as the surface", async () => {
        const one = await mountCard(rowOf(BUSY))
        await one.card.get('[aria-label="Strict network"]').trigger("click")
        await flushPromises()
        expect(one.path()).toBe("/repos/work/sessions/claude/busy")
        one.card.unmount()
        const many = await mountCard(rowOf(BUSY, WAITING))
        await many.card.get('[aria-label="Strict network"]').trigger("click")
        await flushPromises()
        expect(chooser()).not.toBeNull()
        many.card.unmount()
    })

    it.each([
        ["another session", rowOf(BUSY), rowOf(WAITING)],
        ["a chooser", rowOf(BUSY), rowOf(BUSY, WAITING)],
        ["the container", rowOf(BUSY), rowOf()],
        ["a session instead of a chooser", rowOf(BUSY, WAITING), rowOf(BUSY)],
    ])("does not let a pending click turn into %s", async (_name, before, after) => {
        for (const part of ["surface", "pill", "cell"]) {
            const mounted = await mountCard(before)
            const find = () => part === "surface" ? surface(mounted) : part === "pill" ? pill(mounted) : mounted.card.get('[aria-label="Strict network"]')
            await find().trigger("pointerdown", press)
            await mounted.card.setProps({row: after})
            await find().trigger("pointerup", press)
            await find().trigger("click", {detail: 1})
            await flushPromises()
            expect(mounted.path()).toBe("/")
            expect(chooser()).toBeNull()
            // The next, deliberate click acts on what the card shows now.
            await find().trigger("pointerdown", press)
            await find().trigger("click", {detail: 1})
            await flushPromises()
            expect(mounted.path() !== "/" || chooser() !== null).toBe(true)
            mounted.card.unmount()
            await flushPromises()
        }
    })

    it("keeps an open chooser's rows in place while sessions end, change and appear", async () => {
        const mounted = await mountCard(rowOf(BUSY, IDLE))
        await pill(mounted).trigger("click")
        await flushPromises()
        await mounted.card.setProps({row: rowOf(WAITING, {...IDLE, state: "waiting", state_age_seconds: 0})})
        expect(rows()).toEqual([
            "Task busy claude · ended", "◆0s Task idle codex · waiting for you", "◆14m Task wait claude · waiting for you", "Session history"])
        // The ended row still names, and opens, its own transcript.
        expect(within(chooser()!).getByRole("link", {name: /^Task busy/}).getAttribute("href")).toBe("/repos/work/sessions/claude/busy")
        expect(getByRole(chooser()!, "heading").textContent).toBe("alpha · 2 live")
        await mounted.card.setProps({row: rowOf()})
        expect(rows()).toHaveLength(4)
        mounted.card.unmount()
    })
})

describe("The agent pill's model and activity", () => {
    const route = {source: "route" as const, route: "sol-high", profile: null, builtin: true}
    const working = session("busy", "busy", 2, {model: "jb.route.sol-high", route})

    it("stacks the state's age over the model's short label, before the state's symbol", async () => {
        const mounted = await mountCard(rowOf(working))
        expect(pill(mounted).get("[data-pill-age]").text()).toBe("2m")
        expect(pill(mounted).get("[data-pill-model]").text()).toBe("sol-h")
        expect(pill(mounted).text().replace(/\s/g, "")).toBe("2msol-h●")
        // The whole pill is one target: the model is no switcher of its own.
        expect(pill(mounted).findAll("a, button, [tabindex]")).toHaveLength(0)
        mounted.card.unmount()
    })
    it("shows ? for an unknown model and an unknown age", async () => {
        const mounted = await mountCard(rowOf({...BUSY, state_age_seconds: null}))
        expect(pill(mounted).get("[data-pill-age]").text()).toBe("?")
        expect(pill(mounted).get("[data-pill-model]").text()).toBe("?")
        mounted.card.unmount()
    })
    it("inspects to the title, durations, full model evidence and the action", async () => {
        const mounted = await mountCard(rowOf({...working, activity_age_seconds: 12, state_age_seconds: 130, cache_state: "cooling", cache_age_seconds: 250}))
        expect(pill(mounted).attributes("aria-label")).toBe("claude: working, 2m")
        expect(pill(mounted).attributes("aria-description")!.split("\n")).toEqual([
            "Task busy", "In this state for 2m 10s", "Last activity 12s ago", "Prompt cache cooling, last model call 4m 10s ago",
            "Last observed model: jb.route.sol-high", "Route named by that model: sol-high", "Open the transcript"])
        mounted.card.unmount()
    })
    it("adds the latest activity as bounded text on one line", async () => {
        const mounted = await mountCard(rowOf({...BUSY, latest_task: "Run the\n  <b>targeted</b> tests"}))
        const line = () => pill(mounted).attributes("aria-description")!.split("\n").filter(text => text.startsWith("Latest activity: "))
        expect(line()).toEqual(["Latest activity: Run the <b>targeted</b> tests"])
        await mounted.card.setProps({row: rowOf({...BUSY, latest_task: "x".repeat(5000)})})
        expect(line()).toEqual([`Latest activity: ${"x".repeat(159)}…`])
        await mounted.card.setProps({row: rowOf({...BUSY, latest_task: "  "})})
        expect(line()).toEqual([])
        mounted.card.unmount()
    })
    it("leaves unknown activity and a title that names no work out", async () => {
        const mounted = await mountCard(rowOf({...BUSY, title: "Claude session", title_is_generic: true, activity_age_seconds: null, state_age_seconds: null}))
        expect(pill(mounted).attributes("aria-description")!.split("\n")).toEqual(["Model not reported", "Open the transcript"])
        mounted.card.unmount()
    })
    it("names each session's model in the chooser when it is known", async () => {
        const mounted = await mountCard(rowOf(working, WAITING))
        await pill(mounted).trigger("click")
        await flushPromises()
        expect(rows()).toEqual(["◆14m Task wait claude · waiting for you", "●2m Task busy claude · working · sol-h", "Session history"])
        mounted.card.unmount()
    })
})
