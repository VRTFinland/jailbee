// The footer's reserved places and the operation in the phase's place.
import {flushPromises, mount} from "@vue/test-utils"
import {afterEach, describe, expect, it, vi} from "vitest"
import {computed, defineComponent, h, ref} from "vue"
import type {CardLatestSession, ContainerCardData, ContainerRow, QuickAction} from "../../../protocol"
import {type ContainerOverrides} from "../../../test-builders"
import vocabulary from "../status-vocabulary.json"
import CardFooter from "./CardFooter.vue"
import {provideCard} from "./cardContext"
import {cardRow, mountCard, quickAction} from "./test-card"

type CardPr = NonNullable<ContainerCardData["pr"]>
type CardWarning = NonNullable<ContainerCardData["warnings"]>[number]
const WORDS = {unresolved: "Unresolved conflicts", conflict: "Merge conflict predicted", failed_job: "Failed job"}
const footer = (card: Awaited<ReturnType<typeof mountCard>>["card"]) => card.get('[role="group"][aria-label="Card indicators"]')
const icon = (cell: ReturnType<ReturnType<typeof footer>["get"]>) => cell.findComponent({name: "Icon"}).props("name")
const warnings = (...kinds: (keyof typeof WORDS)[]): CardWarning[] => kinds.map(kind => ({kind, label: WORDS[kind]}))

afterEach(() => { document.body.innerHTML = "" })

describe("Pull request", () => {
    const pr = (extra: Partial<CardPr> = {}): ContainerRow => cardRow({card: {pr: {number: 28491, state: "open", slug: "acme/widgets", ...extra}}})
    it.each([["open", "fork"], ["draft", "commit"], ["merged", "merge"], ["closed", "close"]] as const)("gives %s its own icon and links to GitHub", async (state, name) => {
        const {card} = await mountCard(pr({state}))
        const cell = card.get('a[aria-label^="Pull request"]')
        expect(cell.attributes("aria-label")).toBe(`Pull request 28491: ${state}`)
        expect(cell.attributes("href")).toBe("https://github.com/acme/widgets/pull/28491")
        expect(cell.text()).toBe("#28491")
        expect(icon(cell)).toBe(name)
    })
    it("tells an unknown state, still with its link", async () => {
        const {card} = await mountCard(pr({state: null}))
        expect(card.find('a[aria-label="Pull request 28491: state unknown"]').exists()).toBe(true)
        expect(icon(card.get('[aria-label^="Pull request"]'))).toBe("question")
    })
    it.each([null, undefined, "no slug", "a/b/c", "javascript:x/y"])("makes up no URL for the repository %s", async slug => {
        const {card} = await mountCard(pr({slug}))
        const cell = card.get('[aria-label^="Pull request"]')
        expect(cell.element.tagName).toBe("SPAN")
        expect(cell.attributes("href")).toBeUndefined()
        expect(cell.attributes("aria-description")).toContain("no link")
    })
})

describe("Conflicts and failures", () => {
    it.each([
        [["conflict"], "predicted", "warning", "Merge conflict predicted"],
        [["unresolved"], "unresolved", "error", "Unresolved conflicts"],
        [["conflict", "unresolved"], "unresolved", "error", "Unresolved conflicts"],
    ] as const)("shows %s as %s", async (kinds, kind, name, label) => {
        const {card} = await mountCard(cardRow({card: {warnings: warnings(...kinds)}}))
        const cell = card.get("[data-conflict]")
        expect([cell.attributes("data-conflict"), icon(cell), cell.attributes("aria-label")]).toEqual([kind, name, label])
        expect(card.findAll("[data-conflict]")).toHaveLength(1)
        expect(cell.attributes("aria-description")).toBeTruthy()
    })
    it.each(vocabulary.warning_kinds)("has a place for the server's %s warning", async kind => {
        const {card} = await mountCard(cardRow({card: {warnings: [{kind, label: `Label of ${kind}`} as CardWarning]}}))
        expect(footer(card).find(`[aria-label="Label of ${kind}"]`).exists()).toBe(true)
    })
    it("shows no conflict that is not known", async () => {
        const {card} = await mountCard(cardRow({card: {warnings: []}}))
        expect(card.find("[data-conflict]").exists()).toBe(false)
    })
    it("marks conflicts that could not be read as unknown, quietly and in their own place", async () => {
        const {card, gather} = await mountCard(cardRow({card: {conflicts_known: false}}))
        const cell = card.get("[data-conflict]")
        expect([cell.attributes("data-conflict"), icon(cell), cell.attributes("aria-label")]).toEqual(["unknown", "question", "Merge conflicts unknown"])
        expect(cell.attributes("aria-description")).not.toContain("target's commit")
        expect(cell.element.parentElement!.classList).toContain("slot-conflict")
        await gather(cardRow({card: {conflicts_known: false, git: {ahead: 1, behind: null, target_missing: true}}}))
        expect(card.get("[data-conflict]").attributes("aria-description")).toContain("does not have the target's commit")
        await gather(cardRow())
        expect(card.find("[data-conflict]").exists()).toBe(false)
    })
    it.each([["conflict", "predicted", /Whether there are open conflicts could not be read/], ["unresolved", "unresolved", /Whether a merge would conflict could not be read/]] as const)(
        "keeps a known %s warning and says what else was not read", async (kind, shown, words) => {
            const {card, gather} = await mountCard(cardRow({card: {warnings: warnings(kind), conflicts_known: false}}))
            const cell = () => card.get("[data-conflict]")
            expect([cell().attributes("data-conflict"), cell().attributes("aria-label")]).toEqual([shown, WORDS[kind]])
            expect(cell().attributes("aria-description")).toMatch(words)
            await gather(cardRow({card: {warnings: warnings(kind)}}))
            expect(cell().attributes("aria-description")).not.toMatch(words)
        })
    const failed = cardRow({job: {label: "failed", failed: true, kind: "create", phase: "cloning", error: "No space left"}, card: {warnings: warnings("conflict", "failed_job")}})
    it("gives a failed job its own target with the error, leading to its output", async () => {
        const {card, requests, router} = await mountCard(failed, {quick: [quickAction("job-log", {output: true})]})
        const cell = card.get("[data-failed-job]")
        expect([cell.attributes("aria-label"), icon(cell)]).toEqual(["Failed job", "failure"])
        expect(cell.attributes("aria-description")).toBe("create · cloning\nNo space left\nOpen the job's output")
        expect(icon(card.get("[data-conflict]"))).toBe("warning")
        await cell.trigger("click")
        await flushPromises()
        expect(requests()).toEqual(["id-job-log"])
        expect(router.currentRoute.value.path).toBe("/")
    })
    it("opens the autostart status when the job left no log", async () => {
        const {card, requests} = await mountCard(failed, {quick: [quickAction("autostart-status", {output: true})]})
        await card.get("[data-failed-job]").trigger("click")
        expect(requests()).toEqual(["id-autostart-status"])
    })
    it("refuses a disabled log with its reason", async () => {
        const {card, requests} = await mountCard(failed, {quick: [quickAction("job-log", {disabled: true, reason: "Logs are not allowed remotely"})]})
        expect(card.get("[data-failed-job]").attributes("aria-description")).toContain("Logs are not allowed remotely")
        await card.get("[data-failed-job]").trigger("click")
        expect(requests()).toEqual([])
    })
})

describe("Children", () => {
    const family = (extra: ContainerOverrides = {}) => cardRow({orchestrator: true, child_count: 7, active_child_count: 3, ...extra})
    const cell = async (row: ContainerRow) => (await mountCard(row)).card.get("[data-children]")
    it("counts active of all, then the waiting and the failed", async () => {
        const target = await cell(family({waiting_child_count: 1, error_child_count: 2, child_states: {working: 3, done: 4}}))
        expect(target.text()).toBe("⎈ 3/7◆1✖2")
        expect(target.attributes("aria-label")).toBe("3 of 7 children active")
        expect(target.attributes("aria-description")).toBe("1 waiting for you\n2 with an error\n3 working\n4 done\nOpen children")
    })
    it("leaves out known zeroes but not unknown ones", async () => {
        expect((await cell(family())).text()).toBe("⎈ 3/7")
        const unknown = await cell(family({unknown_child_count: 2}))
        expect(unknown.text()).toBe("⎈ 3/7◆?✖?")
        expect(unknown.attributes("aria-description")).toContain("Unknown waiting for you\nUnknown with an error\n2 not readable")
    })
    it("shortens large counts and keeps the exact ones in the name", async () => {
        const target = await cell(family({child_count: 164, active_child_count: 120, waiting_child_count: 100}))
        expect(target.text()).toBe("⎈ 99+/99+◆99+")
        expect(target.attributes("aria-label")).toBe("120 of 164 children active")
    })
    it("opens this container's own children", async () => {
        const {card, router} = await mountCard(family())
        await card.get("[data-children]").trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.fullPath).toBe("/containers/alpha-one?section=children")
    })
    it("is absent on a child and on a container without children", async () => {
        const child = await mountCard(cardRow({child: {orchestrator: "alpha-orch", orchestrator_short_name: "orch", state: "working", runner: null}}))
        expect(child.card.find("[data-children]").exists()).toBe(false)
        const alone = await mountCard(family({child_count: 0, active_child_count: 0}))
        expect(alone.card.find("[data-children]").exists()).toBe(false)
    })
})

describe("Inbox and outbox", () => {
    it.each([[1, "1", "1 unread inbox message"], [99, "99", "99 unread inbox messages"], [100, "99+", "100 unread inbox messages"]])("shows %s unread as %s", async (count, text, label) => {
        const {card} = await mountCard(cardRow({card: {inbox_unread: count}}))
        expect([card.get("[data-inbox]").text(), card.get("[data-inbox]").attributes("aria-label")]).toEqual([text, label])
    })
    it("tells unavailable counts from known zeroes, which leave the places empty", async () => {
        const unknown = await mountCard(cardRow({card: {inbox_unread: null, outbox_pending: null}}))
        expect([unknown.card.get("[data-inbox]").text(), unknown.card.get("[data-outbox]").text()]).toEqual(["?", "?"])
        const zero = await mountCard(cardRow({card: {inbox_unread: 0, outbox_pending: 0}}))
        expect(zero.card.find("[data-inbox], [data-outbox]").exists()).toBe(false)
    })
    it("opens each one's own place", async () => {
        const {card, router} = await mountCard(cardRow({card: {inbox_unread: 2, outbox_pending: 120}}), {quick: [quickAction("outbox", {view: "outbox"})]})
        expect(card.get("[data-outbox]").text()).toBe("99+")
        expect(card.get("[data-outbox]").attributes("aria-label")).toBe("120 unpublished proposals")
        await card.get("[data-outbox]").trigger("click")
        await flushPromises()
        expect(document.body.querySelector('[role="dialog"]')?.textContent).toContain("Outbox")
        expect(router.currentRoute.value.path).toBe("/")
        await card.get("[data-inbox]").trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.fullPath).toBe("/containers/alpha-one?section=attention")
    })
})

describe("Reserved places", () => {
    it("keeps every place, whatever fills it", async () => {
        const places = (card: Awaited<ReturnType<typeof mountCard>>["card"]) => footer(card).findAll(".slot:not(.free)").map(slot => slot.element)
        const {card, gather} = await mountCard(cardRow())
        const before = places(card)
        expect(before).toHaveLength(6)
        expect(footer(card).text()).toBe("")
        await gather(cardRow({orchestrator: true, child_count: 64, active_child_count: 64, card: {pr: {number: 1, state: "open"}, inbox_unread: 200, outbox_pending: 200, warnings: warnings("conflict", "failed_job")}}))
        expect(places(card)).toEqual(before)
        expect(before.map(slot => slot.textContent)).toEqual(["#1", "", "", "⎈ 64/64", "99+", "99+"])
        expect(card.find("[data-footer-title]").exists()).toBe(false)
    })
    it("offers the free span to the title slot", () => {
        const title = vi.fn((props: {span: {first: string}}) => h("i", props.span.first))
        const row = cardRow({card: {pr: {number: 1, state: "open"}}})
        const Host = defineComponent(() => {
            provideCard(() => row, {prefix: computed(() => "alpha"), containerRoute: computed(() => "/"), workLabel: computed(() => ""),
                sessions: computed(() => []), destination: computed(() => ({kind: "chooser" as const, key: "chooser"})), chooserOpen: ref(false), agentPill: ref(), quick: (): QuickAction | undefined => undefined, openQuick() {}, navigated() {}})
            return () => h(CardFooter, null, {title})
        })
        const wrapper = mount(Host)
        expect(wrapper.get("[data-footer-title]").text()).toBe("conflict")
        expect(title).toHaveBeenLastCalledWith(expect.objectContaining({span: {first: "conflict", last: "outbox", share: 80}}))
    })
})

describe("The latest session's title", () => {
    const latest: CardLatestSession = {prefix: "alpha", agent: "claude", session_id: "s-new", title: "Restore checkout validation",
        title_is_fallback: false, title_is_generic: false, live: false, activity_age_seconds: 65}
    const occupants = {pr: {pr: {number: 7, state: "open"}}, conflict: {warnings: warnings("conflict")}, failure: {warnings: warnings("failed_job")},
        inbox: {inbox_unread: 2}, outbox: {outbox_pending: 3}} as const
    const rowWith = (session: Partial<CardLatestSession> | null, ...names: (keyof typeof occupants | "children")[]) => cardRow({
        ...names.includes("children") ? {orchestrator: true, child_count: 2, active_child_count: 1} : {},
        card: {...Object.assign({}, ...names.map(name => name === "children" ? {} : occupants[name])), latest_session: session && {...latest, ...session}}})
    type Card = Awaited<ReturnType<typeof mountCard>>["card"]
    const title = (card: Card) => card.find("[data-latest-session]")

    it.each([
        [[], "pr-start / pr-start / outbox-end / outbox-end"],
        [["pr", "inbox"], "conflict-start / conflict-start / children-end / children-end"],
        [["pr", "failure"], "children-start / children-start / outbox-end / outbox-end"],
    ] as const)("takes the free half beside %j", async (names, area) => {
        const {card} = await mountCard(rowWith({}, ...names))
        expect(title(card).text()).toBe("Restore checkout validation")
        expect((card.get("[data-footer-title]").element as HTMLElement).style.getPropertyValue("--wide")).toBe(area)
    })
    it.each([
        ["under half in one run", ["failure", "outbox"]],
        ["over half, but in pieces", ["children"]],
        ["over half, but in smaller pieces", ["conflict", "inbox"]],
    ] as const)("stays out when the free places are %s", async (_, names) => {
        const {card} = await mountCard(rowWith({}, ...names))
        expect(title(card).exists()).toBe(false)
    })
    it.each([["no session", null], ["only its opening prompt", {title: "please look", title_is_fallback: true}], ["only a generic name", {title: "Claude session", title_is_generic: true}]])(
        "leaves the span empty with %s", async (_, session) => {
            const {card} = await mountCard(rowWith(session))
            expect(footer(card).text()).toBe("")
            expect(footer(card).findAll("a, button, [tabindex]")).toHaveLength(0)
        })
    it("counts the unknown conflict mark as an occupant", async () => {
        const row = rowWith({})
        const {card} = await mountCard({...row, card: {...row.card!, conflicts_known: false}})
        expect(title(card).text()).toBe("Restore checkout validation")
        expect((card.get("[data-footer-title]").element as HTMLElement).style.getPropertyValue("--wide")).toBe("failure-start / failure-start / outbox-end / outbox-end")
    })
    it("opens the exact ended transcript, not the card's own destination", async () => {
        const {card, router} = await mountCard(rowWith({agent: "codex", session_id: "s-old"}))
        expect(title(card).attributes("data-ended")).toBe("true")
        await title(card).trigger("click")
        await flushPromises()
        expect(router.currentRoute.value.fullPath).toBe("/repos/alpha/sessions/codex/s-old")
        expect(card.emitted("navigate")).toHaveLength(1)
    })
    it("gives way to a new occupant and comes back, and no other place moves", async () => {
        const {card, gather} = await mountCard(rowWith({}, "pr"))
        const places = () => footer(card).findAll(".slot:not(.free)").map(slot => slot.element)
        const before = places(), pr = card.get('[aria-label^="Pull request"]').element
        await gather(rowWith({}, "pr", "children"))
        expect(title(card).exists()).toBe(false)
        await gather(rowWith({session_id: "s-next", title: "Write the migration", live: true}, "pr", "conflict"))
        expect(title(card).text()).toBe("Write the migration")
        expect(title(card).attributes("href")).toBe("/repos/alpha/sessions/claude/s-next")
        expect(title(card).attributes("data-ended")).toBeUndefined()
        expect(places()).toEqual(before)
        expect(card.get('[aria-label^="Pull request"]').element).toBe(pr)
    })
})

describe("Operation in the phase's place", () => {
    const working = cardRow({phase: "job", job: {label: "stop", failed: false, kind: "stop", phase: "waiting"}})
    const place = (card: Awaited<ReturnType<typeof mountCard>>["card"]) => card.get("[data-phase-target]")
    it("shows a named spinner that opens the live log, and gives the lifecycle back afterwards", async () => {
        const {card, gather, requests, dashboard} = await mountCard(working, {quick: [quickAction("job-log", {output: true})]})
        expect(place(card).attributes("aria-label")).toBe("Stop · waiting")
        expect(place(card).attributes("aria-description")).toBe("Operation: Stop\nPhase: waiting\nOpen the live output")
        expect(place(card).find(".spinner").exists()).toBe(true)
        await place(card).trigger("click")
        expect(requests()).toEqual(["id-job-log"])
        dashboard.state.actionMenus = {"alpha-one": [{label: "Lifecycle", icon: "lifecycle", items: [{id: "stop", label: "Stop", section: "", danger: false, icon: "stop"}]}]}
        dashboard.state.pendingActions = []
        await gather(cardRow())
        expect(card.find("[data-operation]").exists()).toBe(false)
        expect(card.find('[aria-label="running, lifecycle of one"]').exists()).toBe(true)
    })
    it("shows the phase's progress in the same place", async () => {
        const {card, gather} = await mountCard(working)
        const slot = place(card).element.parentElement
        await gather(cardRow({phase: "job", job: {label: "stop", failed: false, kind: "stop", phase: "removing"}}))
        expect(place(card).attributes("aria-label")).toBe("Stop · removing")
        expect(place(card).element.parentElement).toBe(slot)
    })
    it("refuses a disabled log with its reason", async () => {
        const {card, requests} = await mountCard(working, {quick: [quickAction("job-log", {disabled: true, reason: "Logs are not allowed remotely"})]})
        expect(place(card).attributes("aria-description")).toContain("Logs are not allowed remotely")
        await place(card).trigger("click")
        expect(requests()).toEqual([])
    })
    it("opens a dashboard command's live output", async () => {
        const {card, dashboard} = await mountCard(cardRow())
        dashboard.state.actionEntries = [{entry_id: 9, argv: ["restart", "alpha-one"], target: "alpha-one", origin: "web", state: "running", finished: false}]
        await flushPromises()
        await place(card).trigger("click")
        expect(dashboard.state.activeAction).toBe(9)
    })
    it("leaves a failed job to its own target", async () => {
        const {card} = await mountCard(cardRow({phase: "failed", job: {label: "failed", failed: true}, card: {warnings: warnings("failed_job")}}))
        expect(card.find("[data-operation]").exists()).toBe(false)
        expect(card.find("[data-failed-job]").exists()).toBe(true)
    })
})
