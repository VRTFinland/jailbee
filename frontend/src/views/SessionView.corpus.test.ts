// Walk the recorded corpus of genuine Claude Code sessions in the reader.
//
// `test-data/claude-corpus.json` is what the real server answers for the
// corpus (`tests/fixtures/transcripts/claude-corpus`, repository `toy`):
// `tests/web_samples.py` records it and `tests/test_web_samples.py` keeps it
// current. Content assertions use only the markers the recorder's prompts
// guarantee (its `corpus.json` manifest); everything else a model wrote may
// change with the next recording.
import {flushPromises, type VueWrapper} from "@vue/test-utils"
import {describe, expect, it} from "vitest"
import corpus from "../test-data/claude-corpus.json"
import {fetchRouter, mountApp, type MountedApp} from "../test-harness"
import {updateSettings} from "../settings"

interface Subagent {agent_id: string; description: string}
interface Session {session_id: string; name: string; prompts: string[]; shapes: string[]; markers: string[]; subagents: Subagent[]}

const REPO = "toy"
const SESSIONS: Session[] = corpus.manifest.sessions
const marker = (prompt: string) => prompt.split(":", 1)[0]!
const named = (shape: string) => SESSIONS.filter(session => session.shapes.includes(shape)).map(session => [session.name, session] as const)

async function openFromList(session: Session): Promise<MountedApp> {
    const app = await mountApp(`/repos/${REPO}`, {
        fetch: fetchRouter(corpus.responses as Record<string, unknown>),
        storage: {"jailbee.liveSessionsOnly": "0"},
    })
    const first = marker(session.prompts[0]!)
    const link = app.wrapper.findAll(".session a").find(a => a.text().includes(first))
    expect(link, `no session row for ${first}`).toBeDefined()
    await link!.trigger("click")
    await flushPromises()
    expect(app.wrapper.get("h1").text()).toContain(first)
    expect(app.wrapper.text()).not.toContain("Loading…")
    return app
}

/** Unfold each tool call, checking it starts folded and opens to its input and result. */
async function expandEveryToolCall(wrapper: VueWrapper) {
    const calls = wrapper.findAll(".tool-call")
    expect(calls.length).toBeGreaterThan(0)
    for (const call of calls) {
        const summary = call.get(".tool-summary")
        expect(summary.attributes("aria-expanded")).toBe("false")
        expect(call.find(".tool-body").exists()).toBe(false)
        await summary.trigger("click")
        await flushPromises()
        expect(summary.attributes("aria-expanded")).toBe("true")
        expect(call.get(".tool-body .tool-input").text()).not.toBe("")
        expect(call.find(".tool-body .tool-result").exists()).toBe(true)
    }
}

const transcript = (wrapper: VueWrapper) => wrapper.get("article.transcript")

describe("the recorded corpus in the reader", () => {
    it("records every walk's shapes", () => {
        // An empty case list would skip a walk instead of failing it.
        for (const shape of ["tool_call", "tool_error", "long_output", "subagent", "thinking", "compaction", "interrupted"]) {
            expect(named(shape), shape).not.toHaveLength(0)
        }
    })

    it.each(SESSIONS.map(session => [session.name, session] as const))("%s opens with only its typed prompts as prompts", async (_name, session) => {
        const {wrapper} = await openFromList(session)
        // A slash command, a compaction summary or an interruption notice is context, not a prompt.
        const typed = session.prompts.filter(prompt => !prompt.startsWith("/")).map(marker)
        const prompts = wrapper.findAll(".entry.user:not(.meta)")
        expect(prompts.map(prompt => prompt.text().match(/CORPUS-[A-Z-]+/)?.[0])).toEqual(typed)
    })

    it.each(named("tool_call"))("%s folds tool calls and expands them to their results", async (_name, session) => {
        const {wrapper} = await openFromList(session)
        expect(wrapper.find(".tool-body").exists()).toBe(false)
        await expandEveryToolCall(wrapper)
        for (const text of session.markers) expect(transcript(wrapper).text()).toContain(text)
        if (session.shapes.includes("tool_error")) {
            expect(wrapper.find(".tool-summary[data-error]").exists()).toBe(true)
            expect(wrapper.find(".tool-result.error").exists()).toBe(true)
        }
        if (session.shapes.includes("long_output")) expect(wrapper.findAll(".tool-result .truncated")).toHaveLength(1)
        const first = wrapper.get(".tool-summary")
        await first.trigger("click")
        expect(first.attributes("aria-expanded")).toBe("false")
        expect(wrapper.get(".tool-call").find(".tool-body").exists()).toBe(false)
    })

    it.each(SESSIONS.flatMap(session => session.subagents.map(subagent => [subagent.agent_id, session, subagent] as const)))(
        "subagent %s opens from its link and returns through the breadcrumb", async (_id, session, subagent) => {
            const {wrapper, router} = await openFromList(session)
            const link = () => wrapper.findAll(".transcript a").find(a => a.text() === `Subagent: ${subagent.description}`)
            await link()!.trigger("click")
            await flushPromises()
            expect(router.currentRoute.value.fullPath).toBe(`/repos/${REPO}/sessions/claude/${session.session_id}/subagents/${subagent.agent_id}`)
            expect(wrapper.text()).not.toContain("Loading…")
            expect(transcript(wrapper).find(".entry.assistant").exists()).toBe(true)
            await expandEveryToolCall(wrapper)
            // The subagent's task is to read a toy file, so it holds that file's marker.
            const toy = session.markers.filter(text => text.startsWith("TOY-MARKER-"))
            expect(toy).not.toHaveLength(0)
            for (const text of toy) expect(transcript(wrapper).text()).toContain(text)

            await wrapper.findAll('nav[aria-label="Breadcrumb"] a').at(-1)!.trigger("click")
            await flushPromises()
            expect(wrapper.get("h1").text()).toContain(marker(session.prompts[0]!))
            expect(link()).toBeDefined()
        })

    it.each(named("thinking"))("%s shows thinking only with the setting on", async (_name, session) => {
        const {wrapper} = await openFromList(session)
        expect(transcript(wrapper).find(".entry.assistant").exists()).toBe(true)
        expect(wrapper.findAll(".entry.thinking")).toHaveLength(0)
        updateSettings({showThinking: true})
        await flushPromises()
        expect(wrapper.findAll(".entry.thinking").length).toBeGreaterThan(0)
        updateSettings({showThinking: false})
        await flushPromises()
        expect(wrapper.findAll(".entry.thinking")).toHaveLength(0)
    })

    const NOTICES: Record<string, string> = {compaction: "This session is being continued", interrupted: "Request interrupted"}
    it.each(SESSIONS.filter(s => s.shapes.some(shape => shape in NOTICES)).map(s => [s.name, s] as const))(
        "%s shows its compaction and interruption notices by the Agent context setting", async (_name, session) => {
            const shapes = Object.keys(NOTICES).filter(shape => session.shapes.includes(shape))
            const {wrapper} = await openFromList(session)
            expect(transcript(wrapper).find(".entry.user").exists()).toBe(true)
            for (const shape of shapes) {
                // An interruption keeps its label line in every mode, like a slash command.
                if (shape === "interrupted") expect(transcript(wrapper).text()).toContain(NOTICES[shape])
                else expect(transcript(wrapper).text()).not.toContain(NOTICES[shape])
            }
            updateSettings({agentContext: "shown"})
            await flushPromises()
            const meta = transcript(wrapper).findAll(".entry.user.meta").map(entry => entry.text())
            for (const shape of shapes) expect(meta.some(text => text.includes(NOTICES[shape]!)), shape).toBe(true)
        })
})
