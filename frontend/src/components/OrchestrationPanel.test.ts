import {flushPromises, mount} from "@vue/test-utils"
import {afterEach, describe, expect, it} from "vitest"
import {DASHBOARD, Dashboard} from "../dashboard"
import {PROTOCOL_VERSION, type ActionView, type ClientMessage, type OrchestrationEditor} from "../protocol"
import type {SocketHandlers} from "../socket"
import samples from "../test-data/protocol-samples.json"
import OrchestrationPanel from "./OrchestrationPanel.vue"

// The real server's editor for an orchestrator (`tests/web_samples.py`).
const GRANTED = (samples.orchestration_editor as unknown as ActionView).editor as OrchestrationEditor
const UNGRANTED: OrchestrationEditor = {...GRANTED, granted: false, grant: null, detail: [], save_profile: false, revoke: false, adopt: [], release: []}

let unmount = () => {}
afterEach(() => unmount())

async function mountPanel() {
    let handlers!: SocketHandlers
    const sent: ClientMessage[] = []
    const dashboard = new Dashboard(h => { handlers = h; return {start() {}, stop() {}, send(m) { sent.push(m) }} })
    dashboard.start()
    handlers.onConnectionChange?.(true)
    handlers.onMessage({type: "action_menus", v: PROTOCOL_VERSION, disabled: false})
    const wrapper = mount(OrchestrationPanel, {props: {name: "alpha-orch"}, global: {provide: {[DASHBOARD]: dashboard}}})
    unmount = () => wrapper.unmount()
    await flushPromises()
    const views = () => sent.filter(m => m.type === "get_action_view")
    const edits = () => sent.filter((m): m is Extract<ClientMessage, {type: "edit_orchestration"}> => m.type === "edit_orchestration")
    async function answer(editor: OrchestrationEditor | null, error: string | null = null) {
        const request = views().at(-1)!
        expect(request).toMatchObject({view: "orchestration", name: "alpha-orch"})
        handlers.onMessage({type: "action_view", v: PROTOCOL_VERSION, request_id: request.request_id, rows: [], add: null, error, editor})
        await flushPromises()
    }
    async function deliver(message: Parameters<SocketHandlers["onMessage"]>[0]) {
        handlers.onMessage(message)
        await flushPromises()
    }
    return {wrapper, sent, views, edits, answer, deliver, dashboard}
}

function switchFor(wrapper: ReturnType<typeof mount>, label: string) {
    return wrapper.get(`[role="switch"][aria-label="${label}"]`)
}
function button(wrapper: ReturnType<typeof mount>, text: string) {
    const found = wrapper.findAll("button").find(b => b.text().trim() === text)
    if (!found) throw new Error(`no button ${text}`)
    return found
}

describe("OrchestrationPanel", () => {
    it("shows every terminal editor row from the server's editor", async () => {
        const {wrapper, answer} = await mountPanel()
        await answer(GRANTED)
        for (const label of ["Allow import", "Allow refresh", "Allow restart", "Allow stop", "Allow destroy", "Children may be loose",
            "Grant mount aws", "Grant mount gcp", "Publish issue comment", "Publish PRs", "Publish PR reviews", "Project acme/3 set"]) {
            expect(wrapper.find(`[role="switch"][aria-label="${label}"]`).exists(), label).toBe(true)
        }
        expect(switchFor(wrapper, "Allow import").attributes("aria-checked")).toBe("true")
        expect(switchFor(wrapper, "Allow stop").attributes("aria-checked")).toBe("false")
        // add is implied by set: shown on, not changeable
        expect(switchFor(wrapper, "Project acme/3 add").attributes("aria-checked")).toBe("true")
        expect(switchFor(wrapper, "Project acme/3 add").attributes("disabled")).toBeDefined()
        const text = wrapper.text()
        for (const label of ["Children limit", "Egress for children", "Default runner", "Foreign issue rights", "Publish actions per hour",
            "Save as profile", "Adopt container", "Release child", "Revoke…", "Re-apply profile 'worker'"]) {
            expect(text, label).toContain(label)
        }
        expect(text).toContain("orchestrator · children 0/4")
    })

    it("sends the wanted value of a switch and runs one change at a time", async () => {
        const {wrapper, answer, edits, deliver, views} = await mountPanel()
        await answer(GRANTED)
        await switchFor(wrapper, "Allow stop").trigger("click")
        expect(edits()).toHaveLength(1)
        expect(edits()[0]).toMatchObject({name: "alpha-orch", edit: {kind: "operation", name: "stop", on: true}})
        // while it runs, nothing else can be changed
        expect(switchFor(wrapper, "Allow destroy").attributes("disabled")).toBeDefined()
        await switchFor(wrapper, "Allow destroy").trigger("click")
        expect(edits()).toHaveLength(1)
        await deliver({type: "action_started", v: PROTOCOL_VERSION, request_id: edits()[0].request_id, entry_id: 41})
        expect(wrapper.text()).toContain("Allow stop: running…")
        const before = views().length
        await deliver({type: "action_state", v: PROTOCOL_VERSION, entries: [{entry_id: 41, argv: ["orchestrate", "grant", "--allow", "stop", "--", "alpha-orch"], target: "alpha-orch", origin: "this", state: "done", finished: true, status: 0}]})
        // finished: the editor is read again and the switches come back
        expect(views().length).toBeGreaterThan(before)
        await answer(GRANTED)
        expect(switchFor(wrapper, "Allow destroy").attributes("disabled")).toBeUndefined()
        expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    })

    it("shows a refusal or a failed run in the editor", async () => {
        const {wrapper, answer, edits, deliver, dashboard} = await mountPanel()
        await answer(GRANTED)
        await switchFor(wrapper, "Children may be loose").trigger("click")
        expect(edits()[0].edit).toEqual({kind: "loose", on: true})
        await deliver({type: "action_rejected", v: PROTOCOL_VERSION, request_id: edits()[0].request_id, reason: "Loose for children is beyond what this session may grant"})
        expect(wrapper.get('[role="alert"]').text()).toContain("beyond what this session may grant")
        expect(dashboard.state.actionNotice).toBeNull()
        await switchFor(wrapper, "Grant mount gcp").trigger("click")
        expect(edits()[1].edit).toEqual({kind: "mount", name: "gcp", on: true})
        await deliver({type: "action_started", v: PROTOCOL_VERSION, request_id: edits()[1].request_id, entry_id: 42})
        await deliver({type: "action_state", v: PROTOCOL_VERSION, entries: [{entry_id: 42, argv: [], target: "alpha-orch", origin: "this", state: "failed", finished: true, status: 1, error: "mount `gcp` is beyond"}]})
        expect(wrapper.get('[role="alert"]').text()).toContain("mount `gcp` is beyond")
    })

    it("grants from an ungranted container and turns into the editor in place", async () => {
        const {wrapper, answer, edits, deliver} = await mountPanel()
        await answer(UNGRANTED)
        expect(wrapper.text()).not.toContain("Children limit")
        await button(wrapper, "Grant profile 'worker'").trigger("click")
        expect(edits()[0].edit).toEqual({kind: "grant", name: "worker"})
        await deliver({type: "action_started", v: PROTOCOL_VERSION, request_id: edits()[0].request_id, entry_id: 43})
        await deliver({type: "action_state", v: PROTOCOL_VERSION, entries: [{entry_id: 43, argv: [], target: "alpha-orch", origin: "this", state: "done", finished: true, status: 0}]})
        await answer(GRANTED)
        expect(wrapper.text()).toContain("Children limit")
    })

    it("sends typed values and checks them first", async () => {
        const {wrapper, answer, edits} = await mountPanel()
        await answer(GRANTED)
        const limit = wrapper.findAll("form").find(f => f.text().includes("Children limit"))!
        await limit.get("input").setValue("65")
        expect(limit.get("button").attributes("disabled")).toBeDefined()
        await limit.get("input").setValue("8")
        await limit.trigger("submit")
        expect(edits().at(-1)!.edit).toEqual({kind: "limit", value: 8})
        const egress = wrapper.findAll("form").find(f => f.text().includes("Egress for children"))!
        await egress.get("input").setValue("a.example, b.example")
        await egress.trigger("submit")
        // one change at a time: the second waits for the first
        expect(edits()).toHaveLength(1)
    })

    it("asks before a revoke and before replacing a saved profile", async () => {
        const {wrapper, answer, edits, deliver} = await mountPanel()
        await answer(GRANTED)
        await button(wrapper, "Revoke…").trigger("click")
        expect(edits()).toHaveLength(0)
        await button(wrapper, "No").trigger("click")
        expect(edits()).toHaveLength(0)
        await button(wrapper, "Revoke…").trigger("click")
        await button(wrapper, "Yes, revoke").trigger("click")
        expect(edits()[0].edit).toEqual({kind: "revoke"})
        await deliver({type: "action_rejected", v: PROTOCOL_VERSION, request_id: edits()[0].request_id, reason: "no"})
        const save = wrapper.findAll("form").find(f => f.text().includes("Save as profile"))!
        await save.get("input").setValue("worker")
        await save.trigger("submit")
        expect(edits()).toHaveLength(1)
        expect(save.get("button").text()).toBe("Replace 'worker'")
        await save.trigger("submit")
        expect(edits()[1].edit).toEqual({kind: "save_profile", name: "worker", force: true})
    })

    it("shows the server's refusal of the editor itself", async () => {
        const {wrapper, answer} = await mountPanel()
        await answer(null, "Orchestration is not available for this container")
        expect(wrapper.get('[role="alert"]').text()).toBe("Orchestration is not available for this container")
    })
})
