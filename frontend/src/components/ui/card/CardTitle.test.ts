import {enableAutoUnmount, flushPromises, mount} from "@vue/test-utils"
import {computed, defineComponent, h, ref} from "vue"
import {createMemoryHistory} from "vue-router"
import {afterEach, describe, expect, it, vi} from "vitest"
import type {CardLatestSession, CardSession, ContainerRow} from "../../../protocol"
import {createAppRouter} from "../../../router"
import {container} from "../../../test-builders"
import {provideCard} from "./cardContext"
import CardTitle from "./CardTitle.vue"

enableAutoUnmount(afterEach)

const LATEST: CardLatestSession = {prefix: "alpha", agent: "claude", session_id: "s-new", title: "Restore checkout validation",
    title_is_fallback: false, title_is_generic: false, live: true, activity_age_seconds: 65}
const rowOf = (latest: Partial<CardLatestSession> | null, sessions: CardSession[] = []): ContainerRow =>
    container("alpha-one", "alpha", {card: {sessions, latest_session: latest && {...LATEST, ...latest}}})

function mountTitle(initial: ContainerRow) {
    const row = ref(initial), navigated = vi.fn()
    const wrapper = mount(defineComponent({setup() {
        provideCard(() => row.value, {
            prefix: computed(() => "alpha"), containerRoute: computed(() => "/"), workLabel: computed(() => ""),
            sessions: computed(() => row.value.card?.sessions ?? []), destination: computed(() => ({kind: "chooser", key: "chooser"})),
            chooserOpen: ref(false), agentPill: ref(), quick: () => undefined, openQuick: () => {}, navigated,
        })
        return () => h(CardTitle)
    }}), {global: {plugins: [createAppRouter(createMemoryHistory())]}, attachTo: document.body})
    return {wrapper, row, navigated, link: () => wrapper.find("[data-latest-session]")}
}

describe("CardTitle", () => {
    it("links the title to the session it names, whatever else is live", async () => {
        const other: CardSession = {agent: "codex", state: "waiting", activity_age_seconds: 900, session_id: "s-urgent", identity: "unique", title: "Urgent"}
        const {link, navigated} = mountTitle(rowOf({}, [other]))
        expect(link().text()).toBe("Restore checkout validation")
        expect(link().attributes("href")).toBe("/repos/alpha/sessions/claude/s-new")
        expect(link().attributes("data-ended")).toBeUndefined()
        await link().trigger("click")
        expect(navigated).toHaveBeenCalledOnce()
    })
    it("still opens an ended session's own transcript, and shows that it ended", () => {
        const {link} = mountTitle(rowOf({live: false, session_id: "s-old", agent: "codex"}))
        expect(link().attributes("href")).toBe("/repos/alpha/sessions/codex/s-old")
        expect(link().attributes("data-ended")).toBe("true")
        expect(link().attributes("aria-label")).toBe("Restore checkout validation")
        expect(link().attributes("aria-description")!.split("\n")).toEqual([
            "Latest session of this container · codex · ended", "Last activity 1m 5s ago", "Open the transcript"])
    })
    it("does not call a session ended while the agents are unreadable", () => {
        const {link} = mountTitle(rowOf({live: null}))
        expect(link().attributes("data-ended")).toBeUndefined()
        expect(link().attributes("aria-description")).toContain("live or ended: the agents could not be read")
    })
    it("does not take the server's word for ended when some agents could not be read", () => {
        const row = rowOf({live: false})
        const {link} = mountTitle({...row, card: {...row.card!, sessions_known: false}})
        expect(link().attributes("data-ended")).toBeUndefined()
        expect(link().attributes("aria-description")).toContain("live or ended: the agents could not be read")
    })
    it.each([["no latest session", null], ["a title that names no work", {title: "Claude session", title_is_generic: true}], ["how the session began", {title: "please look at this", title_is_fallback: true}], ["an empty title", {title: " "}]])(
        "stays empty for %s", (_, latest) => {
            const {link} = mountTitle(rowOf(latest))
            expect(link().exists()).toBe(false)
        })
    it("changes title and destination together, as another element", async () => {
        const {link, row} = mountTitle(rowOf({}))
        const before = link().element
        row.value = rowOf({title: "Restore checkout validation again", activity_age_seconds: 1})
        await flushPromises()
        expect(link().element).toBe(before)
        row.value = rowOf({session_id: "s-next", title: "Write the migration"})
        await flushPromises()
        expect(link().element).not.toBe(before)
        expect(link().text()).toBe("Write the migration")
        expect(link().attributes("href")).toBe("/repos/alpha/sessions/claude/s-next")
    })
})
