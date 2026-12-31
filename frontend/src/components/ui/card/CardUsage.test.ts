// The Usage column: context, processor and memory as meters.
import {flushPromises} from "@vue/test-utils"
import {afterEach, describe, expect, it, vi} from "vitest"
import type {CardSession, ContainerCardData} from "../../../protocol"
import {CONTEXT_SAMPLES} from "../context-samples"
import {cardRow, mountCard} from "./test-card"

const GiB = 1024 ** 3
const session = (id: string, extra: Partial<CardSession> = {}): CardSession => ({agent: "claude", state: "busy", activity_age_seconds: 1, session_id: id, identity: "unique", ...extra})
const row = (card: Partial<ContainerCardData>) => cardRow({card})
type Card = Awaited<ReturnType<typeof mountCard>>["card"]
const context = (card: Card) => card.get("[data-context-meter]")
const meter = (card: Card, metric: string) => card.get(`[data-resource-action="${metric}"]`)
const fill = (cell: ReturnType<Card["get"]>) => cell.find(".ui-load-fill").exists() ? cell.get(".ui-load-fill").attributes("style") : null

afterEach(() => { vi.useRealTimers(); document.body.innerHTML = "" })

describe("Context meter", () => {
    it.each([
        ["normal", "124k/200k", "normal", "width: 62%;"], ["warning", "143k/200k", "warn", "width: 71.5%;"],
        ["optimize", "300k/1M", "warn", "width: 30%;"], ["pressure", "900k/1M", "crit", "width: 90%;"],
        ["optimizeNoWindow", "320k", "warn", null],
    ] as const)("shows a %s context against its window", async (name, text, level, width) => {
        const {card} = await mountCard(row({context: CONTEXT_SAMPLES[name], context_session: 0, sessions: [session("s1")]}))
        expect(context(card).text()).toBe(text)
        expect(context(card).get(".meter").attributes("data-level")).toBe(level)
        expect(fill(context(card))).toBe(width)
    })
    it("explains the reading, its reason, the cache and the tokens of all sessions", async () => {
        const {card} = await mountCard(row({context: CONTEXT_SAMPLES.warning, context_session: 1, fresh_tokens: 81200,
            sessions: [session("s1"), session("s2", {cache_state: "cooling", cache_age_seconds: 1500})]}))
        expect(context(card).attributes("aria-label")).toBe("Context 143k, 71 percent, Warn: reached the 70% warning limit")
        expect(context(card).attributes("aria-description")).toBe(
            "143000 / 200000 tokens (71%)\nPrompt cache cooling, last model call 25m 0s ago\nFresh tokens 81200 in all sessions, cache reads excluded\nOpen session")
    })
    it("opens the session the server attributed the context to, not one with an equal figure", async () => {
        const {card, router} = await mountCard(row({context: CONTEXT_SAMPLES.normal, context_session: 1,
            sessions: [session("s1", {context: CONTEXT_SAMPLES.normal}), session("s2")]}))
        await context(card).trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.fullPath).toBe("/repos/alpha/sessions/claude/s2")
        expect(card.emitted("navigate")).toHaveLength(1)
    })
    it.each([
        ["no attributed session", {context_session: null, sessions: [session("s1", {context: CONTEXT_SAMPLES.normal})]}],
        ["an ambiguous session", {context_session: 0, sessions: [session("s1", {identity: "ambiguous" as never})]}],
    ])("links nowhere with %s", async (_, extra) => {
        const {card} = await mountCard(row({context: CONTEXT_SAMPLES.normal, ...extra}))
        expect(context(card).element.tagName).toBe("SPAN")
        expect(context(card).attributes("data-session-action")).toBeUndefined()
    })
    it.each([["cooling", "⧗"], ["cold", "❆"]] as const)("puts the %s cache in the icon's place", async (state, mark) => {
        const {card} = await mountCard(row({context: CONTEXT_SAMPLES.normal, context_session: 0, sessions: [session("s1", {cache_state: state})]}))
        expect(context(card).text()).toBe(`${mark}124k/200k`)
        expect(context(card).find("svg").exists()).toBe(false)
    })
    it("tells no session from an unknown reading", async () => {
        const none = await mountCard(row({context: null, sessions: []}))
        expect([context(none.card).text(), context(none.card).attributes("aria-label")]).toEqual(["—", "No session context"])
        const unknown = await mountCard(row({context: null, sessions: [session("s1")]}))
        expect([context(unknown.card).text(), context(unknown.card).attributes("aria-label")]).toEqual(["?", "Context unknown"])
        expect(fill(context(unknown.card))).toBeNull()
    })
    it("has no token or timeline figure of its own", async () => {
        const {card} = await mountCard(row({context: CONTEXT_SAMPLES.normal, fresh_tokens: 81200, sessions: [session("s1")]}))
        expect(card.text()).not.toContain("81")
        expect(card.find('[aria-label^="Agent timeline"], [aria-label^="Fresh tokens"]').exists()).toBe(false)
    })
})

describe("Processor and memory meters", () => {
    it("counts processor cores, not the top-style percentage", async () => {
        const {card} = await mountCard(row({cpu: {percent: 135, limit_cores: 2, load_level: "mid"}, memory: {used_bytes: 3.2 * GiB, limit_bytes: 8 * GiB, load_level: "ok"}}))
        expect(meter(card, "cpu").text()).toBe("1.35/2")
        expect(meter(card, "cpu").attributes("aria-label")).toBe("CPU 1.35 of 2 cores: moderate load")
        expect(meter(card, "cpu").get(".meter").attributes("data-level")).toBe("warn")
        expect(fill(meter(card, "cpu"))).toBe("width: 67.5%;")
        expect(meter(card, "memory").text()).toBe("3.2G")
        expect(meter(card, "memory").attributes("aria-label")).toBe("Memory 3.2 GiB of 8 GiB: normal load")
        expect(meter(card, "memory").get(".meter").attributes("data-level")).toBe("normal")
        expect(fill(meter(card, "memory"))).toBe("width: 40%;")
    })
    it.each([[0, "0"], [0.4, "<0.01"], [5, "0.05"], [100, "1"], [1240, "12.4"], [12800, "128"]])("shows %s percent as %s cores", async (percent, text) => {
        const {card} = await mountCard(row({cpu: {percent, limit_cores: null, load_level: "ok"}}))
        expect(meter(card, "cpu").text()).toBe(text)
    })
    it.each([null, 0])("keeps the reading but draws no share with a limit of %s", async limit => {
        const {card} = await mountCard(row({cpu: {percent: 42, limit_cores: limit, load_level: "ok"}, memory: {used_bytes: 0, limit_bytes: limit, load_level: "ok"}}))
        expect(meter(card, "cpu").text()).toBe("0.42")
        expect(meter(card, "memory").text()).toBe("0K")
        expect([fill(meter(card, "cpu")), fill(meter(card, "memory"))]).toEqual([null, null])
        expect(meter(card, "cpu").attributes("aria-description")).toBe("No known limit\nOpen resource history")
    })
    it("shows a known zero as an empty share", async () => {
        const {card} = await mountCard(row({cpu: {percent: 0, limit_cores: 2, load_level: "ok"}}))
        expect(meter(card, "cpu").text()).toBe("0/2")
        expect(fill(meter(card, "cpu"))).toBe("width: 0%;")
    })
    it("invents nothing for missing readings", async () => {
        const {card} = await mountCard(row({cpu: {percent: null, limit_cores: 2, load_level: "ok"}, memory: {used_bytes: null, limit_bytes: GiB, load_level: "ok"}}))
        expect([meter(card, "cpu").text(), meter(card, "memory").text()]).toEqual(["?", "?"])
        expect([meter(card, "cpu").attributes("aria-label"), meter(card, "memory").attributes("aria-label")]).toEqual(["CPU unknown", "Memory unknown"])
        expect([fill(meter(card, "cpu")), fill(meter(card, "memory"))]).toEqual([null, null])
    })
    it("previews the recent history in cores, with a gap where nothing was read", async () => {
        vi.useFakeTimers()
        const at = (second: number) => `2026-12-01T10:0${second}:00Z`
        const {card} = await mountCard(row({cpu: {percent: 150, limit_cores: 2, load_level: "ok"}, history: [
            {at: at(0), cpu_percent: 50, memory_bytes: 1}, {at: at(1), cpu_percent: 60, memory_bytes: 1}, {at: at(2), cpu_percent: null, memory_bytes: null},
            {at: at(3), cpu_percent: 140, memory_bytes: 1}, {at: at(4), cpu_percent: 150, memory_bytes: 1}]}))
        await vi.advanceTimersByTimeAsync(1)
        await meter(card, "cpu").trigger("pointerenter", {pointerType: "mouse"})
        await vi.advanceTimersByTimeAsync(649)
        expect(document.querySelector("[data-metric-popover]")).toBeNull()
        await vi.advanceTimersByTimeAsync(1)
        const preview = document.querySelector('[data-metric-popover="cpu"]')!
        expect(preview.textContent).toMatch(/1\.5.*cores/)
        const segments = [...preview.querySelectorAll("path, polyline")].map(line => line.getAttribute("d") ?? line.getAttribute("points") ?? "")
        expect(segments.join(" ").match(/M/g)?.length ?? segments.length).toBeGreaterThan(1)
    })
    it("opens the resource history", async () => {
        const {card, router} = await mountCard(row({}))
        await meter(card, "memory").trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.fullPath).toBe("/containers/alpha-one?section=activity")
    })
    it("subscribes to nothing per card", async () => {
        const {sent} = await mountCard(row({}))
        expect(sent.map(message => message.type)).not.toContain("get_container_details")
    })
})
