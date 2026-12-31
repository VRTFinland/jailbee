// The Access column: optional mounts with their shortcuts, the network mode and extra egress.
import {flushPromises} from "@vue/test-utils"
import {getAllByRole, getByRole, queryByRole} from "@testing-library/dom"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import type {CardExceptions, CardMount, ContainerRow} from "../../../protocol"
import {PROTOCOL_VERSION} from "../../../protocol"
import {repoGroup, snapshotOf} from "../../../test-builders"
import samples from "../../../test-data/protocol-samples.json"

import {cardRow, mountCard, quickAction} from "./test-card"

const mount = (kind: string, extra: Partial<CardMount> = {}): CardMount => ({kind, letter: kind[0]!.toUpperCase(), attached: false, configured: true, level: "off", seconds_left: null, ...extra})
const on = (kind: string, seconds: number | null, level: CardMount["level"], extra: Partial<CardMount> = {}) => mount(kind, {attached: true, seconds_left: seconds, level, mode: "ro", ...extra})
const facts = (extra: Partial<CardExceptions> = {}): CardExceptions => ({loose: false, loose_seconds_left: null, egress: [], mounts: [], mounts_known: true, mounts_access: "live", egress_known: true, ...extra})
const row = (extra: Partial<CardExceptions> = {}, network: "strict" | "loose" | null = "strict") => cardRow({card: {exceptions: facts(extra), network}})
const recorded = (name: string) => (samples.front_pages.exceptions as {repos: {containers: ContainerRow[]}[]}).repos[0]!.containers.find(c => c.name === name)!
const failed = (entry_id: number, error: string) => ({entry_id, argv: [], target: "alpha-one", origin: "web" as const, state: "failed" as const, finished: true, status: 1, error})
const done = (entry_id: number) => ({entry_id, argv: [], target: "alpha-one", origin: "web" as const, state: "done" as const, finished: true, status: 0})

beforeEach(() => { vi.useRealTimers() })
afterEach(() => { vi.useRealTimers(); document.body.innerHTML = "" })

describe("Optional mounts", () => {
    const letters = (card: Awaited<ReturnType<typeof mountCard>>["card"]) => card.findAll("[data-mount]").map(cell => cell.text())

    it("draws the server's letters in its order, each with its time left, and none for those that are off", async () => {
        const value = recorded("work-mounts")
        const {card} = await mountCard({...value, card: {...value.card!, exceptions: {...value.card!.exceptions!, mounts: value.card!.exceptions!.mounts.slice(0, 4)}}})
        expect(letters(card)).toEqual(["D42m", "S", "N5m", "K2h"])
        expect(card.findAll(".mount-letter").map(letter => letter.attributes("data-level"))).toEqual(["hour", "off", "short", "hours"])
        expect(card.find("[data-mount-rest]").exists()).toBe(false)
    })
    it("uses the letters the server sends, never ones derived from the kind", async () => {
        const {card} = await mountCard(row({mounts: [mount("docs", {letter: "x"}), mount("data", {letter: "d"})]}))
        expect(letters(card)).toEqual(["x", "d"])
    })
    it("keeps the first three letters fixed and counts the rest, attached ones apart", async () => {
        const kinds = ["aws", "bin", "cfg", "dat", "env", "foo", "gem", "hub", "ivy"]
        const {card, gather} = await mountCard(row({mounts: kinds.map(kind => mount(kind))}))
        expect(letters(card)).toEqual(["A", "B", "C"])
        expect(card.get("[data-mount-rest]").text()).toBe("+6")
        await gather(row({mounts: kinds.map(kind => ["foo", "ivy"].includes(kind) ? on(kind, 60, "short") : mount(kind))}))
        expect(letters(card)).toEqual(["A", "B", "C"])
        expect(card.get("[data-mount-rest]").text()).toBe("+62 on")
        const cell = card.get("[data-mounts]")
        expect(cell.attributes("aria-label")).toBe("2 of 9 optional mounts attached")
        expect(cell.attributes("aria-description")!.split("\n")).toHaveLength(9)
        expect(cell.attributes("aria-description")).toContain("I · ivy — attached, read-only, 1 min left")
    })
    it.each([[59, "59s"], [60, "1m"], [3599, "59m"], [3600, "1h"], [86399, "23h"], [86400, "1d"], [0, "0m"], [null, "∞"]] as const)("shortens %s seconds left to %s", async (seconds, text) => {
        const {card} = await mountCard(row({mounts: [on("docs", seconds, "short")]}))
        expect(letters(card)).toEqual([`D${text}`])
    })
    it.each([
        ["a known empty configuration", facts(), "—", "No optional mounts"],
        ["a state that was not read", facts({mounts_known: false}), "?", "Optional mounts unknown"],
        ["missing readings", undefined, "?", "Optional mounts unknown"],
    ])("tells %s", async (_, exceptions, text, label) => {
        const {card} = await mountCard(cardRow({card: {exceptions}}))
        expect(card.get("[data-mounts]").text()).toBe(text)
        expect(card.get("[data-mounts]").attributes("aria-label")).toBe(label)
        expect(card.get("[data-mounts]").findComponent({name: "Icon"}).props("name")).toBe("folder")
    })
    it("claims neither on nor off for known kinds whose state was not read", async () => {
        const {card} = await mountCard(row({mounts_known: false, mounts: [mount("docs")]}))
        expect(letters(card)).toEqual(["D?"])
        expect(card.get(".mount-letter").attributes("data-level")).toBe("unknown")
        expect(card.get("[data-mounts]").attributes("aria-description")).toBe("D · docs — state unknown")
    })
    it("words the access mode, an unconfigured kind, an unknown expiry and a stopped container's mounts", async () => {
        const describe = async (extra: Partial<CardExceptions>) => (await mountCard(row(extra))).card.get("[data-mounts]").attributes("aria-description")
        expect(await describe({mounts: [on("docs", 120, "short", {mode: "rw"})]})).toBe("D · docs — attached, read-write, 2 min left")
        expect(await describe({mounts: [on("docs", null, "unbounded", {mode: null, configured: false})]})).toBe("D · docs — attached, access mode unknown, no expiry, not in the repository configuration")
        expect(await describe({mounts: [on("docs", null, "unbounded", {expiry_known: false, configured: null})]})).toBe("D · docs — attached, read-only, time left unknown, repository configuration unreadable")
        expect(await describe({mounts_access: "configured", mounts: [on("docs", null, "unbounded")]})).toBe("D · docs — attached, when the container runs, read-only, no expiry")
    })
    it("shows an unknown expiry as unknown, not as endless", async () => {
        const {card} = await mountCard(row({mounts: [on("docs", null, "unbounded", {expiry_known: false})]}))
        expect(letters(card)).toEqual(["D?"])
        expect(card.get(".mount-letter").attributes("data-level")).toBe("unknown")
    })
})

describe("Mount shortcuts", () => {
    const view = {type: "action_view", v: PROTOCOL_VERSION, add: null, error: null}
    const action = (verb: string, kind: string) => ({id: `${verb}-${kind}`, label: `${verb} ${kind}`, section: "", danger: false})
    const mountRow = (kind: string, extra: object = {}) => ({kind, description: `${kind} files`, path: `~/${kind}`, on: false, category: "optional", mode: null,
        mount: action("mount", kind), mount_reason: null, unmount: action("unmount", kind), unmount_reason: null, ...extra})
    const popover = () => getByRole(document.body, "dialog", {name: "Mount shortcuts for one"})
    const toggle = (kind: string) => getByRole<HTMLButtonElement>(popover(), "switch", {name: `Mount ${kind}`})
    async function opened(value = row({mounts: [mount("docs"), mount("aws")]}), rows: object[] = [mountRow("docs"), mountRow("aws"), mountRow("cache", {category: "permanent", mount: null, unmount: null, mode: "rw"})]) {
        const kit = await mountCard(value, {quick: [quickAction("mounts", {view: "mounts"})]})
        await kit.card.get("[data-mounts]").trigger("click")
        await flushPromises()
        const request = kit.sent.find(message => message.type === "get_action_view") as {request_id: string}
        kit.receive({...view, request_id: request.request_id, rows})
        await flushPromises()
        return kit
    }

    it("opens on the first click without changing anything or opening the card", async () => {
        const {card, router, requests} = await opened()
        expect(requests()).toEqual([])
        expect(router.currentRoute.value.path).toBe("/")
        expect(card.emitted("navigate")).toBeUndefined()
        expect(getAllByRole(popover(), "switch").map(control => control.getAttribute("aria-label"))).toEqual(["Mount docs", "Mount aws"])
    })
    it("asks the server for nothing until it is opened", async () => {
        const {sent} = await mountCard(row({mounts: [mount("docs")]}), {quick: [quickAction("mounts", {view: "mounts"})]})
        expect(sent.filter(message => message.type === "get_action_view")).toEqual([])
    })
    it("sends the server's own action and reports success only once a gather shows it", async () => {
        const {card, sent, receive, gather, requests, dashboard} = await opened()
        toggle("docs").click()
        await flushPromises()
        expect(requests()).toEqual(["mount-docs"])
        expect(queryByRole(popover(), "img", {name: "Updating docs"})).not.toBeNull()
        expect(card.get('[data-mount="docs"] .mount-letter').attributes("data-level")).toBe("off")
        const request = sent.find(message => message.type === "run_menu_item") as {request_id: string}
        receive({type: "action_started", v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: 4})
        dashboard.state.actionEntries = [done(4)]
        await flushPromises()
        expect(queryByRole(popover(), "img", {name: "Updating docs"})).not.toBeNull()
        await gather(row({mounts: [on("docs", 3600, "hours"), mount("aws")]}))
        expect(queryByRole(popover(), "img", {name: "Updating docs"})).toBeNull()
        expect(card.get('[data-mount="docs"]').text()).toBe("D1h")
    })
    it("shows a failure beside its mount and leaves the reading alone", async () => {
        const {card, sent, receive, dashboard} = await opened()
        toggle("docs").click()
        const request = sent.find(message => message.type === "run_menu_item") as {request_id: string}
        receive({type: "action_started", v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: 4})
        dashboard.state.actionEntries = [failed(4, "Mounting was revoked")]
        await flushPromises()
        expect(getByRole(popover(), "alert").textContent).toBe("Mounting was revoked")
        expect(toggle("docs").getAttribute("aria-checked")).toBe("false")
        expect(card.get('[data-mount="docs"] .mount-letter').attributes("data-level")).toBe("off")
    })
    it("extends an attached mount and waits for its new time limit", async () => {
        const {sent, receive, gather, requests, dashboard} = await opened(row({mounts: [on("docs", 120, "short"), mount("aws")]}))
        getByRole(popover(), "button", {name: "Extend docs"}).click()
        await flushPromises()
        expect(requests()).toEqual(["mount-docs"])
        const request = sent.find(message => message.type === "run_menu_item") as {request_id: string}
        receive({type: "action_started", v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: 4})
        dashboard.state.actionEntries = [done(4)]
        await gather(row({mounts: [on("docs", 118, "short"), mount("aws")]}))
        expect(queryByRole(popover(), "img", {name: "Updating docs"})).not.toBeNull()
        await gather(row({mounts: [on("docs", 3600, "hours"), mount("aws")]}))
        expect(queryByRole(popover(), "img", {name: "Updating docs"})).toBeNull()
    })
    it("takes an extension to about the old time limit for confirmed by a reading taken after the command", async () => {
        const value = row({mounts: [on("docs", 3600, "hours"), mount("aws")]})
        const {sent, receive, gather, dashboard} = await opened(value)
        getByRole(popover(), "button", {name: "Extend docs"}).click()
        await flushPromises()
        const request = sent.find(message => message.type === "run_menu_item") as {request_id: string}
        receive({type: "action_started", v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: 4})
        const pending = () => queryByRole(popover(), "img", {name: "Updating docs"}) !== null
        await gather(value, "2026-12-31T10:00:02Z")
        expect(pending()).toBe(true)
        dashboard.state.actionEntries = [{...done(4), timestamp: "2026-12-31T10:00:03Z"}]
        await flushPromises()
        expect(pending()).toBe(true)
        // Stamped after the command, but possibly begun before it ended.
        await gather(value, "2026-12-31T10:00:05Z")
        expect(pending()).toBe(true)
        await gather(value, "2026-12-31T10:00:06Z")
        expect(pending()).toBe(false)
        expect(queryByRole(popover(), "alert")).toBeNull()
    })
    it("says why a mount cannot be attached and offers no switch that would try", async () => {
        const {requests} = await opened(undefined, [mountRow("docs", {mount: null, mount_reason: "Mounting this kind is disabled by remote policy"}), mountRow("aws")])
        expect(popover().textContent).toContain("Mounting this kind is disabled by remote policy")
        expect(toggle("docs").disabled).toBe(true)
        toggle("docs").click()
        expect(requests()).toEqual([])
    })
    it("leads to the full details", async () => {
        const {openMounts} = await opened()
        getByRole(popover(), "button", {name: "All mount details"}).click()
        await flushPromises()
        expect(openMounts).toHaveBeenCalledExactlyOnceWith("alpha-one")
        expect(queryByRole(document.body, "dialog", {name: "Mount shortcuts for one"})).toBeNull()
    })
    it.each([["attach", "switch", "Mount aws"], ["extend", "button", "Extend docs"], ["detach", "switch", "Mount docs"]] as const)("does not %s in a container that has just stopped", async (_, role, name) => {
        const mounts = [on("docs", 3600, "hours"), mount("aws")]
        const {requests, dashboard} = await opened(row({mounts}))
        const control = getByRole<HTMLButtonElement>(popover(), role, {name})
        // The control is still drawn when the click arrives.
        dashboard.state.view = snapshotOf([repoGroup("alpha", {...row({mounts}), state: "Stopped"})]).view
        control.click()
        await flushPromises()
        expect(requests()).toEqual([])
        expect(popover().textContent).toContain("Container is not running.")
    })
    it("says why the full details closed to it, and stays on the card", async () => {
        const {card, openMounts, dashboard} = await opened()
        const details = getByRole(popover(), "button", {name: "All mount details"})
        dashboard.state.cardActions = {"alpha-one": [quickAction("mounts", {view: "mounts", disabled: true, reason: "Not allowed here"})]}
        details.click()
        await flushPromises()
        expect(openMounts).not.toHaveBeenCalled()
        expect(card.emitted("navigate")).toBeUndefined()
        expect(dashboard.state.actionNotice).toBe("Not allowed here")
    })
    it("closes the shortcuts when the server withdraws them", async () => {
        const {dashboard} = await opened()
        dashboard.state.cardActions = {}
        await flushPromises()
        expect(queryByRole(document.body, "dialog")).toBeNull()
    })
    it("stays inspectable but refuses to open when the server disables it", async () => {
        const {card, sent} = await mountCard(row({mounts: [mount("docs")]}), {quick: [quickAction("mounts", {view: "mounts", disabled: true, reason: "Not allowed here"})]})
        const cell = card.get("[data-mounts]")
        expect(cell.attributes("aria-disabled")).toBe("true")
        expect(cell.attributes("aria-description")).toContain("Not allowed here")
        await cell.trigger("click")
        await flushPromises()
        expect(document.body.querySelector('[role="dialog"]')).toBeNull()
        expect(sent.filter(message => message.type === "get_action_view")).toEqual([])
    })
    it("leaves the click to the card where the server offers no mounts", async () => {
        const {card, router} = await mountCard(row({mounts: [mount("docs")]}))
        await card.get("[data-mounts]").trigger("click")
        await flushPromises()
        expect(document.body.querySelector('[role="dialog"]')).toBeNull()
        expect(router.currentRoute.value.path).toBe("/containers/alpha-one")
    })
})

describe("Network mode", () => {
    const choices = [quickAction("net-strict", {label: "Strict"}), quickAction("net-loose-15m", {label: "Loose for 15 min"}), quickAction("net-loose-1h", {label: "Loose for 1 h"}),
        quickAction("net-loose-never", {label: "Loose without expiry", disabled: true, reason: "Indefinite access is not allowed remotely"}), quickAction("egress", {label: "Egress", view: "egress"})]
    const icon = (card: Awaited<ReturnType<typeof mountCard>>["card"]) => card.get("[data-network]").findComponent({name: "Icon"}).props("name")

    it("shows a lock alone when strict", async () => {
        const {card} = await mountCard(row())
        expect(card.get("[data-network]").text()).toBe("")
        expect(icon(card)).toBe("lock")
        expect(card.get("[data-network]").attributes("aria-label")).toBe("Strict network")
        expect(card.find("[data-egress]").exists()).toBe(false)
    })
    it.each([[2520, true, "42m", "42 min left"], [null, true, "∞", "no expiry"], [null, false, "?", "time left unknown"]])("shows a globe with the time left (%s, known %s)", async (seconds, known, text, words) => {
        const {card} = await mountCard(row({loose: true, loose_seconds_left: seconds, loose_expiry_known: known}, "loose"))
        expect(card.get("[data-network]").text()).toBe(text)
        expect(icon(card)).toBe("globe")
        expect(card.get("[data-network]").attributes("aria-description")).toBe(words)
    })
    it("never takes an unknown mode for strict", async () => {
        const {card} = await mountCard(row({}, null))
        expect(card.get("[data-network]").text()).toBe("?")
        expect(card.get("[data-network]").attributes("aria-label")).toBe("Network mode unknown")
        expect(card.get("[data-network]").find("svg").exists()).toBe(false)
    })
    it("opens its choices without widening access, with a refusal's reason", async () => {
        const {card, requests, router} = await mountCard(row(), {quick: choices})
        await card.get("[data-network]").trigger("click")
        await flushPromises()
        expect(requests()).toEqual([])
        expect(router.currentRoute.value.path).toBe("/")
        const items = getAllByRole(document.body, "menuitem")
        expect(items.map(item => item.textContent)).toEqual(["Strict", "Loose for 15 min", "Loose for 1 h", "Loose without expiryIndefinite access is not allowed remotely", "Egress settings"])
        expect(items[3]!.getAttribute("aria-disabled")).toBe("true")
        items[3]!.click()
        await flushPromises()
        expect(requests()).toEqual([])
    })
    it("keeps the old mode until a gather shows the new one, and says what failed", async () => {
        const {card, requests, sent, receive, dashboard, gather} = await mountCard(row(), {quick: choices})
        const pick = async (name: string) => {
            await card.get("[data-network]").trigger("click")
            await flushPromises()
            getByRole(document.body, "menuitem", {name}).click()
            await flushPromises()
            const request = sent.filter(message => message.type === "run_menu_item").at(-1) as {request_id: string}
            receive({type: "action_started", v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: requests().length})
        }
        await pick("Loose for 15 min")
        expect(requests()).toEqual(["id-net-loose-15m"])
        expect(card.get("[data-network]").attributes("aria-label")).toBe("Strict network")
        expect(card.get("[data-network]").attributes("aria-description")).toContain("Changing to: Loose for 15 min")
        dashboard.state.actionEntries = [failed(1, "The grant has expired")]
        await flushPromises()
        expect(card.get("[data-network]").attributes("aria-description")).toContain("Last change failed: The grant has expired")
        await card.get("[data-network]").trigger("click")
        await flushPromises()
        expect(getByRole(document.body, "alert").textContent).toBe("The grant has expired")
        document.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true}))
        await flushPromises()

        await pick("Loose for 1 h")
        dashboard.state.actionEntries = [done(2)]
        await flushPromises()
        expect(card.get("[data-network]").attributes("aria-description")).toContain("Changing to")
        await gather(row({loose: true, loose_seconds_left: 3600}, "loose"))
        expect(card.get("[data-network]").text()).toBe("1h")
        expect(card.get("[data-network]").attributes("aria-description")).toBe("1h left\nOpen network choices")
    })
    describe("renewed while already loose", () => {
        const loose = (seconds: number) => row({loose: true, loose_seconds_left: seconds}, "loose")
        const BEFORE = "2026-12-31T09:59:59Z", FINISHED = "2026-12-31T10:00:00Z", AFTER = "2026-12-31T10:00:02Z", NEXT = "2026-12-31T10:00:03Z"
        const FAILED = "Last change failed", RUNNING = "Changing to"
        const mounted: {unmount(): void}[] = []
        afterEach(() => { mounted.splice(0).forEach(card => card.unmount()) })
        async function renew(name: string, left = 3600) {
            vi.useFakeTimers()
            const kit = await mountCard(loose(left), {quick: choices})
            mounted.push(kit.card)
            await kit.card.get("[data-network]").trigger("click")
            await flushPromises()
            getByRole(document.body, "menuitem", {name}).click()
            await flushPromises()
            const request = kit.sent.filter(message => message.type === "run_menu_item").at(-1) as {request_id: string}
            kit.receive({type: "action_started", v: PROTOCOL_VERSION, request_id: request.request_id, entry_id: 1})
            const finish = async (entry: object = done(1)) => { kit.dashboard.state.actionEntries = [{...entry, timestamp: FINISHED} as never]; await flushPromises() }
            return {...kit, finish, hint: () => kit.card.get("[data-network]").attributes("aria-description")}
        }
        it("waits for a deadline that has moved, not for the loose mode it already had", async () => {
            const {finish, gather, hint} = await renew("Loose for 15 min", 120)
            await finish()
            await gather(loose(118), AFTER)
            expect(hint()).toContain(RUNNING)
            await gather(loose(900), AFTER)
            expect(hint()).toBe("15 min left\nOpen network choices")
            await vi.advanceTimersByTimeAsync(15_000)
            expect(hint()).not.toContain(FAILED)
        })
        it("counts a deadline that is about the old one as renewed once a reading taken after the command shows it", async () => {
            const {finish, gather, hint} = await renew("Loose for 1 h")
            await vi.advanceTimersByTimeAsync(4000)
            await finish()
            await gather(loose(3597), BEFORE)
            expect(hint()).toContain(RUNNING)
            // Stamped after the command, but possibly begun before it ended.
            await gather(loose(3597), AFTER)
            expect(hint()).toContain(RUNNING)
            await gather(loose(3597), NEXT)
            expect(hint()).toBe("59 min left\nOpen network choices")
            await vi.advanceTimersByTimeAsync(15_000)
            expect(hint()).not.toContain(FAILED)
        })
        it("does not take a deadline for renewed that is not the one asked for", async () => {
            const {finish, gather, hint} = await renew("Loose for 1 h", 1800)
            await finish()
            await gather(loose(1798), AFTER)
            await gather(loose(1797), NEXT)
            expect(hint()).toContain(RUNNING)
            await vi.advanceTimersByTimeAsync(15_000)
            expect(hint()).toContain(`${FAILED}: The change was not confirmed`)
        })
        it("does not take an old reading or a failed command for a renewal", async () => {
            const old = await renew("Loose for 1 h")
            await old.finish()
            await old.gather(loose(3600), BEFORE)
            await vi.advanceTimersByTimeAsync(15_000)
            expect(old.hint()).toContain(FAILED)
            const refused = await renew("Loose for 1 h")
            await refused.finish(failed(1, "The grant has expired"))
            await refused.gather(loose(3600), AFTER)
            await refused.gather(loose(3600), NEXT)
            expect(refused.hint()).toContain(`${FAILED}: The grant has expired`)
        })
    })
    it("leaves an egress choice to the egress settings", async () => {
        const {card, requests} = await mountCard(row(), {quick: choices})
        await card.get("[data-network]").trigger("click")
        await flushPromises()
        getByRole(document.body, "menuitem", {name: "Egress settings"}).click()
        await flushPromises()
        expect(requests()).toEqual([])
        expect(getByRole(document.body, "dialog").textContent).toContain("Egress")
    })
})

describe("Extra egress", () => {
    it("counts the entries on their own target, names them and opens their settings", async () => {
        const {card, router, requests} = await mountCard(row({egress: ["pypi.org", "registry.npmjs.org"]}), {quick: [quickAction("egress", {view: "egress"})]})
        const cell = card.get("[data-egress]")
        expect(cell.text()).toBe("+2")
        expect(cell.attributes("aria-label")).toBe("2 extra egress entries")
        expect(cell.attributes("aria-description")).toBe("pypi.org\nregistry.npmjs.org\nOpen egress settings")
        await cell.trigger("click")
        await flushPromises()
        expect(getByRole(document.body, "dialog").textContent).toContain("Egress")
        expect(router.currentRoute.value.path).toBe("/")
        expect(requests()).toEqual([])
    })
    it("shows entries that were not read as unknown", async () => {
        const {card} = await mountCard(row({egress_known: false}))
        expect(card.get("[data-egress]").text()).toBe("?")
        expect(card.get("[data-egress]").attributes("aria-label")).toBe("Extra egress unknown")
    })
    it("keeps the network target's cell when entries appear", async () => {
        const {card, gather} = await mountCard(row())
        const network = card.get("[data-network]").element
        await gather(row({egress: ["pypi.org"]}))
        expect(card.get("[data-network]").element).toBe(network)
        expect(network.nextElementSibling).toBe(card.get("[data-egress]").element)
    })
})

