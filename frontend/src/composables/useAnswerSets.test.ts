import {effectScope, nextTick, ref} from "vue"
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest"
import {createAnswerDraftStore} from "../answerDrafts"
import {Dashboard, type SocketLike} from "../dashboard"
import {PROTOCOL_VERSION, type ClientMessage, type DraftKey, type DraftUpdate, type ServerMessage} from "../protocol"
import {hasUnsentWork} from "../reloadDrafts"
import type {SocketHandlers} from "../socket"
import {buildAnswerMessage} from "../questions"
import {useAnswerSets, type AnswerSource} from "./useAnswerSets"

const session = {prefix: "repo", agent: "claude", session: "session"}
const text = "❓ **Q12** - **Deploy**: Choose.\na) Canary\nb) All\n➡️ a: Safe"
const newer = "❓ **Q13** - **Owner**: Who?"
function setup(sources = ref<AnswerSource[]>([{id: "old", text}])) {
    const scope = effectScope()
    const state = scope.run(() => useAnswerSets(() => session, () => sources.value))!
    return {scope, state, sources}
}

beforeEach(() => localStorage.clear())
describe("session answer drafts", () => {
    it("keeps unsent questions and their drafts after partial completion and reload", () => {
        const source = {id: 'old', text: `${text}\n${newer}`}
        const first = setup(ref([source]))
        first.state.updateAnswers([{value: 'b', note: 'send'}, {value: 'Alice', note: 'later'}])
        const sequence = first.state.sequence.value!
        first.state.complete({
            ...sequence,
            set: {questions: [sequence.set.questions[0]!]},
            answers: [sequence.answers[0]!],
        })
        expect(first.state.sequence.value?.set.questions.map(question => question.number)).toEqual(['13'])
        expect(first.state.sequence.value?.answers).toEqual([{value: 'Alice', note: 'later'}])
        first.scope.stop()
        const reloaded = setup(ref<AnswerSource[]>([]))
        expect(reloaded.state.sequence.value?.set.questions.map(question => question.number)).toEqual(['13'])
        expect(reloaded.state.sequence.value?.answers).toEqual([{value: 'Alice', note: 'later'}])
        reloaded.state.complete(reloaded.state.sequence.value!)
        expect(reloaded.state.sequence.value).toBeNull()
        reloaded.scope.stop()
    })
    it('renumbers unsent labels after an earlier source is dismissed', async () => {
        const first = setup()
        first.sources.value.push({id: 'middle', text: newer})
        await nextTick()
        first.sources.value.push({id: 'latest', text: '❓ **Q14** - **Team**: Who?'})
        await nextTick()
        expect(first.state.sequence.value!.set.questions.find(q => q.sourceId === 'middle')!.sourceLabel).toBe('earlier message 2')
        first.state.dismiss(['old'])
        first.sources.value = first.sources.value.filter(source => source.id !== 'old')
        await nextTick()
        expect(first.state.sequence.value!.set.questions.find(q => q.sourceId === 'middle')!.sourceLabel).toBe('earlier message 1')
        first.scope.stop()
        const reloaded = setup(first.sources)
        expect(reloaded.state.sequence.value!.set.questions.find(q => q.sourceId === 'latest')!.sourceLabel).toBe('latest message')
        reloaded.scope.stop()
    })
    it('keeps unsent duplicate numbers qualified by source when building a partial send', async () => {
        const {state, sources, scope} = setup()
        sources.value.push({id: 'new', text})
        await nextTick()
        const sequence = state.sequence.value!
        expect(buildAnswerMessage(sequence.set, sequence.answers, [0])).toBe('Q12 (earlier message 1): a')
        state.complete({...sequence, set: {questions: [sequence.set.questions[0]!]}, answers: [sequence.answers[0]!]})
        expect(state.sequence.value?.set.questions.map(question => question.sourceId)).toEqual(['new'])
        expect(buildAnswerMessage(state.sequence.value!.set, state.sequence.value!.answers)).toBe('Q12 (latest message): a')
        scope.stop()
        const reloaded = setup(sources)
        expect(buildAnswerMessage(reloaded.state.sequence.value!.set, reloaded.state.sequence.value!.answers)).toBe('Q12 (latest message): a')
        reloaded.scope.stop()
    })
    it("attaches server-rendered HTML to restored questions", async () => {
        const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({questions: [{title_html: '<em>Deploy</em>', body_html: '<p>Choose.</p>', option_html: ['<code>Canary</code>', 'All']}]}), {status: 200}))
        const {state, scope} = setup()
        await vi.waitFor(() => expect(state.sequence.value?.set.questions[0]?.titleHtml).toBe('<em>Deploy</em>'))
        expect(state.sequence.value?.set.questions[0]?.options[0]?.html).toBe('<code>Canary</code>')
        scope.stop()
        fetchMock.mockRestore()
    })
    it("completes unchanged answers when delayed Markdown rendering finishes during delivery", async () => {
        let render!: (response: Response) => void
        const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(() => new Promise(resolve => { render = resolve }))
        const {state, scope} = setup()
        state.updateAnswers([{value: 'b', note: 'send these answers'}])
        const sent = JSON.parse(JSON.stringify(state.sequence.value!))
        await nextTick()
        render(new Response(JSON.stringify({questions: [{title_html: '<em>Deploy</em>', body_html: '<p>Choose.</p>', option_html: ['<code>Canary</code>', 'All']}]}), {status: 200}))
        await vi.waitFor(() => expect(state.sequence.value?.set.questions[0]?.options[0]?.html).toBe('<code>Canary</code>'))
        state.complete(sent)
        expect(state.sequence.value).toBeNull()
        expect(createAnswerDraftStore().list(session)).toEqual([])
        scope.stop()
        fetchMock.mockRestore()
    })

    it("reports source resolution on discard and an accepted answer send", async () => {
        const scope = effectScope()
        const sources = ref<AnswerSource[]>([{id: 'old', text}])
        const resolved = vi.fn()
        const state = scope.run(() => useAnswerSets(() => session, () => sources.value, resolved))!
        state.dismiss()
        expect(resolved).toHaveBeenCalledWith(session, ['old'])
        sources.value.push({id: 'new', text: newer})
        await nextTick()
        state.complete(state.sequence.value!)
        expect(resolved).toHaveBeenLastCalledWith(session, ['new'])
        scope.stop()
    })

    it("restores edited answers when transcript sources load after the draft", async () => {
        const transcript = [{id: 'prompt', text: 'Initial user prompt', kind: 'user' as const}, {id: 'old', text}]
        const first = setup(ref(transcript))
        first.state.updateAnswers([{value: 'b', note: 'keep after reload'}])
        first.scope.stop()
        const reloaded = setup(ref<AnswerSource[]>([]))
        reloaded.sources.value = transcript
        await nextTick()
        expect(reloaded.state.sequence.value?.answers).toEqual([{value: 'b', note: 'keep after reload'}])
        reloaded.scope.stop()
    })

    it("keeps question sets, edits and reload state after a user message", async () => {
        const {state, sources, scope} = setup()
        state.updateAnswers([{value: 'b', note: 'kept across a free message'}])
        sources.value.push({id: 'terminal-user', text: 'My own reply', kind: 'user'} as AnswerSource)
        sources.value.push({id: 'plain', text: 'Continuing without questions'})
        await nextTick()
        expect(state.sequence.value?.sourceIds).toEqual(['old'])
        expect(state.sequence.value?.answers).toEqual([{value: 'b', note: 'kept across a free message'}])
        expect(createAnswerDraftStore().list(session).map(draft => draft.messageId)).toEqual(['old'])
        scope.stop()
        const reloaded = setup(sources)
        expect(reloaded.state.sequence.value?.sourceIds).toEqual(['old'])
        reloaded.scope.stop()
    })

    it("keeps an unedited set answerable when the user writes and the agent asks a newer set", async () => {
        const {state, sources, scope} = setup()
        state.updateAnswers([{value: 'b', note: 'half answered'}])
        sources.value.push({id: 'user-1', text: 'free message', kind: 'user'} as AnswerSource)
        sources.value.push({id: 'new', text: newer})
        await nextTick()
        const questions = state.sequence.value!.set.questions
        expect(state.sequence.value?.sourceIds).toEqual(['old', 'new'])
        expect(questions.map(question => [question.number, question.older])).toEqual([['12', true], ['13', false]])
        expect(state.hasNewer.value).toBe(true)
        state.updateAnswers([{value: 'a', note: 'changed'}, {value: '', note: 'me'}])
        expect(state.sequence.value?.answers[0]).toEqual({value: 'a', note: 'changed'})
        scope.stop()
    })

    it("offers a never-offered set when a user message already follows it at load", () => {
        const {state, scope} = setup(ref<AnswerSource[]>([{id: "old", text}, {id: "user-1", text: "free message", kind: "user"} as AnswerSource]))
        expect(state.sequence.value).not.toBeNull()
        expect(state.sequence.value?.set.questions.map(question => question.number)).toEqual(["12"])
        expect(state.sequence.value?.sourceIds).toEqual(["old"])
        scope.stop()
    })

    it("keeps an untouched set after its message leaves the transcript", async () => {
        const {state, sources, scope} = setup()
        sources.value.push({id: 'user-1', text: 'free message', kind: 'user'} as AnswerSource)
        sources.value.push({id: 'new', text: newer})
        await nextTick()
        expect(state.sequence.value?.sourceIds).toEqual(['old', 'new'])
        expect(state.sequence.value?.set.questions.map(question => question.older)).toEqual([true, false])
        sources.value = sources.value.filter(source => source.id !== 'old')
        await nextTick()
        expect(state.sequence.value?.sourceIds).toEqual(['old', 'new'])
        scope.stop()
    })

    it("retires a set only by explicit dismissal", async () => {
        const {state, sources, scope} = setup()
        state.updateAnswers([{value: 'b', note: 'x'}])
        sources.value.push({id: 'user-1', text: 'free message', kind: 'user'} as AnswerSource)
        sources.value.push({id: 'new', text: newer})
        await nextTick()
        state.dismiss(['old'])
        expect(state.sequence.value?.sourceIds).toEqual(['new'])
        state.dismiss()
        expect(state.sequence.value).toBeNull()
        scope.stop()
    })

    it("does not parse a user's pasted questions as an assistant answer set", () => {
        const {state, scope} = setup(ref([{id: 'prompt', text, kind: 'user'} as AnswerSource]))
        expect(state.sequence.value).toBeNull()
        scope.stop()
    })

    it("restores an Other answer equal to the recommendation", () => {
        const sources = ref([{id: 'yes-source', text: '❓ **Q1** - **Confirm**: Proceed?\n➡️ Recommended'}])
        const first = setup(sources)
        first.state.updateAnswers([{value: 'yes', note: '', other: true}])
        first.scope.stop()
        const reloaded = setup(sources)
        expect(reloaded.state.sequence.value?.answers).toEqual([{value: 'yes', note: '', other: true}])
        reloaded.scope.stop()
    })
    it("merges edited drafts with the latest questions in appearance order and restores per-source answers", async () => {
        const first = setup()
        first.state.updateAnswers([{value: "b", note: "after review"}])
        first.sources.value.push({id: "new", text: newer + "\n❓ **Q2** - **Team**: Who?"})
        await nextTick()
        const merged = first.state.sequence.value!
        expect(merged.set.questions.map(q => [q.number, q.sourceId, q.sourceIndex, q.older])).toEqual([
            ["12", "old", 0, true], ["13", "new", 0, false], ["2", "new", 1, false],
        ])
        expect(first.state.hasNewer.value).toBe(true)
        first.state.updateAnswers([{value: "b", note: "after review"}, {value: "Platform", note: ""}, {value: "SRE", note: ""}])
        expect(buildAnswerMessage(first.state.sequence.value!.set, first.state.sequence.value!.answers)).toBe("Q12: b – after review\nQ13: Platform\nQ2: SRE")
        expect(createAnswerDraftStore().list(session).map(draft => [draft.messageId, draft.answers])).toEqual([
            ["old", [{value: "b", note: "after review"}]],
            ["new", [{value: "Platform", note: ""}, {value: "SRE", note: ""}]],
        ])
        first.scope.stop()
        const reloaded = setup(ref([{id: "new", text: newer + "\n❓ **Q2** - **Team**: Who?"}]))
        expect(reloaded.state.sequence.value?.answers).toEqual([{value: "b", note: "after review"}, {value: "Platform", note: ""}, {value: "SRE", note: ""}])
        reloaded.scope.stop()
    })

    it("orders reused numbers by source age even when draft writes reorder storage", async () => {
        const first = setup()
        first.state.updateAnswers([{value: "b", note: "old"}])
        first.sources.value.push({id: "new", text: text.replace("Deploy", "New deployment")})
        await nextTick()
        first.state.updateAnswers([{value: "b", note: "old"}, {value: "a", note: "new"}])
        // Updating the older draft last moves its storage key after the newer one.
        first.state.updateAnswers([{value: "b", note: "revised"}, {value: "a", note: "new"}])
        first.scope.stop()
        const reloaded = setup(ref([{id: "new", text: text.replace("Deploy", "New deployment") }]))
        const merged = reloaded.state.sequence.value!
        expect(merged.set.questions.map(q => q.sourceId)).toEqual(["old", "new"])
        expect(buildAnswerMessage(merged.set, merged.answers)).toBe("Q12 (earlier message 1): b – revised\nQ12 (latest message): a – new")
        reloaded.scope.stop()
    })

    it("keeps untouched middle questions and older edited answers, marked earlier", async () => {
        const {state, sources, scope} = setup()
        state.updateAnswers([{value: "b", note: "old edited"}])
        sources.value.push({id: "middle", text: newer})
        await nextTick()
        sources.value.push({id: "latest", text: "❓ **Q14** - **Team**: Who?"})
        await nextTick()
        expect(state.sequence.value?.sourceIds).toEqual(["old", "middle", "latest"])
        expect(state.sequence.value?.answers).toEqual([{value: "b", note: "old edited"}, {value: "", note: ""}, {value: "", note: ""}])
        expect(state.sequence.value?.set.questions.map(question => question.older)).toEqual([true, true, false])
        scope.stop()
    })

    it("does not persist an untouched newer source when an older merged answer changes", async () => {
        const {state, sources, scope} = setup()
        state.updateAnswers([{value: "b", note: "old"}])
        sources.value.push({id: "new", text: newer})
        await nextTick()
        state.updateAnswers([{value: "b", note: "revised old"}, {value: "", note: ""}])
        expect(createAnswerDraftStore().list(session).map(draft => draft.messageId).sort()).toEqual(["old"])
        sources.value.push({id: "latest", text: "❓ **Q14** - **Team**: Who?"})
        await nextTick()
        expect(state.sequence.value?.sourceIds).toEqual(["old", "new", "latest"])
        scope.stop()
    })

    it("retains edited answers when more text records complete the same API message", async () => {
        const {state, sources, scope} = setup()
        state.updateAnswers([{value: "b", note: "keep this"}])
        sources.value = [{id: "old", text: text + "\n\n" + newer}]
        await nextTick()
        expect(state.sequence.value?.answers).toEqual([{value: "b", note: "keep this"}, {value: "", note: ""}])
        expect(state.hasNewer.value).toBe(false)
        scope.stop()
        const reloaded = setup(sources)
        expect(reloaded.state.sequence.value?.answers[0]).toEqual({value: "b", note: "keep this"})
        reloaded.scope.stop()
    })

    it("preselects recommendations arriving in later records of an untouched message", async () => {
        const partial = "❓ **Q12** - **Deploy**: Choose.\na) Canary\nb) All"
        const {state, sources, scope} = setup(ref([{id: "old", text: partial}]))
        expect(state.sequence.value?.answers[0]?.value).toBe("")
        sources.value = [{id: "old", text: partial + "\n➡️ a: Safe"}]
        await nextTick()
        expect(state.sequence.value?.answers[0]?.value).toBe("a")
        expect(createAnswerDraftStore().list(session)[0]?.handled).toBeUndefined()
        scope.stop()
    })

    it("dismisses completed or discarded sets across reload without recreating them", async () => {
        const {state, sources, scope} = setup()
        state.dismiss()
        sources.value = [{id: "old", text}]
        await nextTick()
        expect(state.sequence.value).toBeNull()
        expect(createAnswerDraftStore().list(session)).toEqual([])
        scope.stop()
        const reloaded = setup()
        expect(reloaded.state.sequence.value).toBeNull()
        reloaded.sources.value.push({id: "new", text: newer})
        await nextTick()
        expect(reloaded.state.sequence.value?.sourceIds).toEqual(["new"])
        reloaded.scope.stop()
    })

    it("dismisses every merged source on completion or discard, including after reload", async () => {
        const {state, sources, scope} = setup()
        state.updateAnswers([{value: "b", note: "keep"}])
        sources.value.push({id: "new", text: newer})
        await nextTick()
        state.complete(state.sequence.value!)
        expect(state.sequence.value).toBeNull()
        expect(createAnswerDraftStore().list(session)).toEqual([])
        scope.stop()
        const reloaded = setup(sources)
        expect(reloaded.state.sequence.value).toBeNull()
        reloaded.scope.stop()
    })

    it("discards every merged source by default, including after reload", async () => {
        const {state, sources, scope} = setup()
        state.updateAnswers([{value: "b", note: "keep"}])
        sources.value.push({id: "new", text: newer})
        await nextTick()
        expect(state.sequence.value?.sourceIds).toEqual(["old", "new"])
        state.dismiss()
        expect(state.sequence.value).toBeNull()
        expect(createAnswerDraftStore().list(session)).toEqual([])
        scope.stop()
        const reloaded = setup(sources)
        expect(reloaded.state.sequence.value).toBeNull()
        reloaded.scope.stop()
    })

    it("remembers completion of untouched sent recommendations replaced during sending", async () => {
        const unsorted = text + "\n❓ **Q2** - **Owner**: Confirm owner.\n➡️ Recommended"
        const {state, sources, scope} = setup(ref([{id: "old", text: unsorted}]))
        const sent = state.sequence.value!
        sources.value.push({id: "new", text: newer})
        await nextTick()
        state.complete(sent)
        expect(state.sequence.value?.sourceIds).toEqual(["new"])
        sources.value = [{id: "old", text: unsorted}]
        await nextTick()
        expect(state.sequence.value?.sourceIds).toEqual(['new'])
        scope.stop()
    })

    it("dismisses sent sources but retains a new question message arriving during sending", async () => {
        const {state, sources, scope} = setup()
        state.updateAnswers([{value: "b", note: "sent"}])
        const sent = state.sequence.value!
        sources.value.push({id: "new", text: newer})
        await nextTick()
        state.complete(sent)
        expect(state.sequence.value?.sourceIds).toEqual(["new"])
        expect(createAnswerDraftStore().list(session).map(draft => draft.messageId)).toEqual([])
        scope.stop()
        const reloaded = setup(sources)
        expect(reloaded.state.sequence.value?.sourceIds).toEqual(["new"])
        reloaded.scope.stop()
    })

    it("retains a real option text change made while answers are sending", async () => {
        const {state, sources, scope} = setup()
        const sent = JSON.parse(JSON.stringify(state.sequence.value!))
        sources.value = [{id: 'old', text: text.replace('Canary', 'Staged rollout')}]
        await nextTick()
        state.complete(sent)
        expect(state.sequence.value?.set.questions[0]?.options[0]?.text).toBe('Staged rollout')
        scope.stop()
    })

    it("keeps questions appended to a source while its earlier answers are sending", async () => {
        const {state, sources, scope} = setup()
        state.updateAnswers([{value: "b", note: "sent"}])
        const sent = state.sequence.value!
        sources.value = [{id: "old", text: text + "\n\n" + newer}]
        await nextTick()
        state.complete(sent)
        expect(state.sequence.value?.set.questions.map(question => question.number)).toEqual(["13"])
        expect(state.sequence.value?.answers[0]).toEqual({value: "", note: ""})
        scope.stop()
    })

    it("validates restored source, answer lengths and option values before exposing panel answers", () => {
        const store = createAnswerDraftStore()
        store.save({...session, messageId: "old"}, {sourceText: text, answers: []})
        store.save({...session, messageId: "invalid"}, {sourceText: "not questions", answers: []})
        store.save({...session, messageId: "bad-choice"}, {sourceText: text, answers: [{value: "z", note: ""}]})
        const {state, scope} = setup()
        expect(state.sequence.value?.sourceIds).toEqual(["old"])
        expect(state.sequence.value?.answers).toEqual([{value: "a", note: ""}])
        scope.stop()
    })

    it("replaces a damaged draft source with authoritative transcript text", () => {
        createAnswerDraftStore().save({...session, messageId: "old"}, {
            sourceText: newer, answers: [{value: "corrupt source answer", note: ""}],
        })
        const {state, scope} = setup()
        expect(state.sequence.value?.set.questions[0]?.number).toBe("12")
        expect(state.sequence.value?.answers).toEqual([{value: "a", note: ""}])
        scope.stop()
    })

    it("isolates identical source ids across repositories, agents and sessions", async () => {
        const identity = ref({...session})
        const sources = ref([{id: "old", text}])
        const scope = effectScope()
        const state = scope.run(() => useAnswerSets(() => identity.value, () => sources.value))!
        state.updateAnswers([{value: "b", note: "first session"}])
        identity.value = {...session, prefix: "other", agent: "other-agent", session: "other-session"}
        await nextTick()
        expect(state.sequence.value?.answers).toEqual([{value: "a", note: ""}])
        state.dismiss()
        identity.value = {...session}
        await nextTick()
        expect(state.sequence.value?.answers).toEqual([{value: "b", note: "first session"}])
        scope.stop()
    })

    it("keeps current-session drafts and dismissed sets usable when storage is blocked", async () => {
        const get = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw Error("blocked") })
        const put = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw Error("blocked") })
        const remove = vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => { throw Error("blocked") })
        try {
            const {state, sources, scope} = setup()
            state.updateAnswers([{value: "b", note: "kept in memory"}])
            sources.value.push({id: "new", text: newer})
            await nextTick()
            expect(state.sequence.value?.answers[0]?.note).toBe("kept in memory")
            state.dismiss(["old"])
            sources.value = [...sources.value]
            await nextTick()
            expect(state.sequence.value?.sourceIds).toEqual(["new"])
            scope.stop()
        } finally { get.mockRestore(); put.mockRestore(); remove.mockRestore() }
    })

    it("restores untouched offered questions without marking recommendations handled", async () => {
        const {state, sources, scope} = setup()
        expect(state.sequence.value?.set.questions[0]?.handled).toBe(false)
        sources.value.push({id: "new", text: newer})
        await nextTick()
        expect(state.sequence.value?.sourceIds).toEqual(["old", "new"])
        expect(state.sequence.value?.set.questions.map(question => question.sourceId)).toEqual(["old", "new"])
        expect(state.hasNewer.value).toBe(true)
        scope.stop()
        const reloaded = setup(sources)
        expect(reloaded.state.sequence.value?.sourceIds).toEqual(["new"])
        expect(reloaded.state.sequence.value?.set.questions.map(question => question.handled)).toEqual([false])
        reloaded.sources.value.push({id: "plain", text: "Status update.\n➡️ a: Recommended"})
        await nextTick()
        expect(reloaded.state.sequence.value?.sourceIds).toEqual(["new"])
        expect(reloaded.state.hasNewer.value).toBe(false)
        reloaded.scope.stop()
    })

    it("never offers older non-drafted questions or marks a draft stale for a plain newer reply", async () => {
        const sources = ref([{id: "history", text}, {id: "old", text: newer}])
        const {state, scope} = setup(sources)
        expect(state.sequence.value?.sourceIds).toEqual(["old"])
        state.updateAnswers([{value: "Platform", note: ""}])
        sources.value.push({id: "plain", text: "No questions."})
        await nextTick()
        expect(state.sequence.value?.sourceIds).toEqual(["old"])
        expect(state.hasNewer.value).toBe(false)
        scope.stop()
    })
})

describe("answer sessions shared with other devices", () => {
    class FakeSocket implements SocketLike {
        sent: ClientMessage[] = []
        constructor(readonly handlers: SocketHandlers) {}
        start() {}
        stop() {}
        send(message: ClientMessage) { this.sent.push(message); return true }
        hello() {
            this.handlers.onConnectionChange?.(true)
            this.handlers.onMessage({type: "hello", v: PROTOCOL_VERSION, device_name: "boox"})
        }
        drop() { this.handlers.onConnectionChange?.(false) }
        deliver(message: ServerMessage) { this.handlers.onMessage(message) }
    }
    const draftKey = (messageId: string): DraftKey => ({prefix: "repo", agent: "claude", session_id: "session", message_id: messageId})
    const shared = (answers: {value: string; note: string; other?: boolean}[], open?: string) =>
        JSON.stringify({sourceText: text, answers, ...(open === undefined ? {} : {open})})

    function connected({connect = true} = {}) {
        vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})))
        let socket!: FakeSocket
        const dashboard = new Dashboard(handlers => (socket = new FakeSocket(handlers)))
        dashboard.start()
        if (connect) socket.hello()
        const sources = ref<AnswerSource[]>([{id: "old", text}])
        const scope = effectScope()
        const state = scope.run(() => useAnswerSets(() => session, () => sources.value, undefined, dashboard))!
        const updates = () => socket.sent.filter((m): m is DraftUpdate => m.type === "draft_update")
        const remote = (messageId: string, content: string, revision: number) =>
            socket.deliver({type: "draft", v: PROTOCOL_VERSION, key: draftKey(messageId), content, revision})
        const ack = (messageId: string, clientRevision: number, refused = false, revision = refused ? 0 : 100, stale = false) =>
            socket.deliver({type: "draft_ack", v: PROTOCOL_VERSION, key: draftKey(messageId), client_revision: clientRevision, refused, revision, stale})
        return {socket, dashboard, sources, scope, state, updates, remote, ack}
    }

    beforeEach(() => { vi.useFakeTimers() })
    afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals() })

    it("persists and shares a confirmed untouched recommendation", () => {
        const {state, updates, scope, sources} = connected()
        state.markHandled(0)
        vi.advanceTimersByTime(500)
        expect(JSON.parse(updates()[0]!.content).handled).toEqual(['12'])
        scope.stop()
        const reloaded = setup(sources)
        expect(reloaded.state.sequence.value!.set.questions[0]!.handled).toBe(true)
        reloaded.scope.stop()
    })

    it("keeps untouched offers out of both draft stores", () => {
        const {updates, sources, scope} = connected()
        sources.value[0]!.text += '\nMore streaming text'
        vi.advanceTimersByTime(500)
        expect(updates()).toEqual([])
        expect(createAnswerDraftStore().list(session)).toEqual([])
        scope.stop()
    })

    it("preserves a local edit through a stale acknowledgement of a remote untouched offer", () => {
        const {state, remote, updates, ack, scope} = connected()
        state.updateAnswers([{value: 'b', note: 'mine'}])
        const offer = shared([{value: 'a', note: ''}])
        remote('old', offer, 1)
        vi.advanceTimersByTime(500)
        ack('old', updates()[0]!.client_revision, true, 0, true)
        remote('old', offer, 1)
        expect(state.sequence.value?.answers).toEqual([{value: 'b', note: 'mine'}])
        scope.stop()
    })

    it("accepts an existing remote draft without sharing an untouched offer", () => {
        const {state, updates, remote, scope} = connected()
        remote('old', shared([{value: 'b', note: 'remote'}]), 4)
        expect(state.sequence.value?.answers[0]?.note).toBe('remote')
        vi.advanceTimersByTime(500)
        expect(updates()).toEqual([])
        scope.stop()
        localStorage.clear()
        const fresh = connected()
        vi.advanceTimersByTime(500)
        expect(fresh.updates()).toEqual([])
        fresh.scope.stop()
    })

    it("preserves a local edit when the stale winner offer arrives only after the ack", () => {
        const {state, remote, updates, ack, scope} = connected()
        state.updateAnswers([{value: 'b', note: 'mine'}])
        vi.advanceTimersByTime(500)
        ack('old', updates()[0]!.client_revision, true, 0, true)
        remote('old', shared([{value: 'a', note: ''}]), 1)
        expect(state.sequence.value?.answers).toEqual([{value: 'b', note: 'mine'}])
        scope.stop()
    })

    it("labels only open earlier sources uniquely despite remote ordinals and history", async () => {
        const {state, sources, remote, scope} = connected()
        state.dismiss(['old'])
        sources.value.push({id: 'history', text: newer}, {id: 'x', text})
        await nextTick()
        sources.value.push({id: 'y', text: newer})
        await nextTick()
        sources.value.push({id: 'z', text: '❓ **Q14** - **Team**: Who?'})
        await nextTick()
        remote('y', JSON.stringify({sourceText: newer, answers: [{value: '', note: ''}], sourceOrdinal: 1, handled: ['13']}), 3)
        const labels = state.sequence.value!.set.questions.filter(q => q.older).map(q => q.sourceLabel)
        expect(labels).toEqual(['earlier message 1', 'earlier message 2'])
        scope.stop()
    })

    it("ignores legacy ordinals from answered history", async () => {
        createAnswerDraftStore().save({...session, messageId: 'old'}, {sourceText: text, answers: [{value: 'b', note: ''}], sourceOrdinal: 31})
        const {state, sources, scope} = setup(ref([{id: 'history', text: newer}, {id: 'old', text}]))
        sources.value.push({id: 'new', text: newer})
        await nextTick()
        expect(state.sequence.value!.set.questions.find(q => q.sourceId === 'old')!.sourceLabel).toBe('earlier message 1')
        scope.stop()
    })

    it("preserves a locally sent label when an earlier remote source claims the same ordinal", async () => {
        const {state, sources, remote, scope, ack, updates} = connected()
        const oldText = `${text}\n${newer}`
        sources.value = [{id: 'old', text: oldText}]
        await nextTick()
        sources.value.push({id: 'latest', text: '❓ **Q14** - **Team**: Who?'})
        await nextTick()
        const sent = state.sequence.value!
        state.complete({...sent, set: {questions: [sent.set.questions[0]!]}, answers: [sent.answers[0]!]})
        vi.advanceTimersByTime(500)
        ack('old', updates().find(update => update.key.message_id === 'old')!.client_revision)
        remote('aaa', JSON.stringify({sourceOrder: 0, sentOrdinal: 1, sourceText: oldText, answers: [{value: 'a', note: ''}, {value: '', note: ''}], completed: ['12']}), 3)
        const labels = () => Object.fromEntries(state.sequence.value!.set.questions.filter(q => q.older).map(q => [q.sourceId, q.sourceLabel]))
        expect(labels()).toEqual({old: 'earlier message 1', aaa: 'earlier message 2'})
        scope.stop()
        const reloaded = setup(sources)
        expect(Object.fromEntries(reloaded.state.sequence.value!.set.questions.filter(q => q.older).map(q => [q.sourceId, q.sourceLabel]))).toEqual({old: 'earlier message 1', aaa: 'earlier message 2'})
        reloaded.scope.stop()
    })

    it("keeps a sent earlier label on an open source after partial completion and reload", async () => {
        const source = {id: 'old', text: `${text}\n${newer}`}
        const first = setup(ref([source]))
        first.state.markHandled(1)
        first.sources.value.push({id: 'new', text: '❓ **Q14** - **Team**: Who?'})
        await nextTick()
        const sent = first.state.sequence.value!
        first.state.complete({...sent, set: {questions: [sent.set.questions[0]!]}, answers: [sent.answers[0]!]})
        expect(first.state.sequence.value!.set.questions.find(q => q.sourceId === 'old')!.sourceLabel).toBe('earlier message 1')
        first.scope.stop()
        const reloaded = setup(first.sources)
        expect(reloaded.state.sequence.value!.set.questions.find(q => q.sourceId === 'old')!.sourceLabel).toBe('earlier message 1')
        reloaded.scope.stop()
    })

    it("keeps explicit partial completion while a remote offer arrives", async () => {
        const {state, sources, remote, updates, scope} = connected()
        const oldText = `${text}\n${newer}`
        sources.value = [{id: 'old', text: oldText}]
        await nextTick()
        sources.value.push({id: 'new', text: '❓ **Q14** - **Team**: Who?'})
        await nextTick()
        const sequence = state.sequence.value!
        state.complete({...sequence, set: {questions: [sequence.set.questions[0]!]}, answers: [sequence.answers[0]!]})
        remote('old', JSON.stringify({sourceText: oldText, answers: [{value: 'a', note: ''}, {value: '', note: ''}]}), 4)
        expect(state.sequence.value?.set.questions.map(q => q.number)).toEqual(['13', '14'])
        vi.advanceTimersByTime(500)
        const sent = updates().find(update => update.key.message_id === 'old')!
        expect(JSON.parse(sent.content).completed).toEqual(['12'])
        scope.stop()
    })

    it("restores the answers and the open question another device left", () => {
        const {state, remote, scope} = connected()
        remote("old", shared([{value: "b", note: "from the phone"}], "12"), 4)
        expect(state.sequence.value?.answers).toEqual([{value: "b", note: "from the phone"}])
        expect(state.openQuestion.value).toBe("old:12")
        // Kept locally too, as a copy the server already holds.
        expect(createAnswerDraftStore().load({...session, messageId: "old"})?.answers).toEqual([{value: "b", note: "from the phone"}])
        scope.stop()
    })

    it("round-trips a Q2.1 session with an Other answer between devices", async () => {
        const subText = "❓ **Q2** - **Deploy**: Choose.\na) Canary\nb) All\n\n❓ **Q2.1** - **Window**: When?\na) Now\nb) Tonight"
        const phone = connected()
        phone.state.dismiss(['old'])
        phone.sources.value = [{id: "sub", text: subText}]
        await nextTick()
        phone.state.updateAnswers([{value: "a", note: ""}, {value: "after lunch", note: "ask ops", other: true}])
        phone.state.setOpen("sub:2.1")
        vi.advanceTimersByTime(500)
        const content = phone.updates().at(-1)!.content
        expect(JSON.parse(content)).toMatchObject({answers: [{value: "a", note: ""}, {value: "after lunch", note: "ask ops", other: true}], open: "2.1"})
        phone.scope.stop()
        localStorage.clear()

        const desk = connected()
        desk.state.dismiss(['old'])
        desk.sources.value = []
        await nextTick()
        desk.remote("sub", content, 3)
        expect(desk.state.sequence.value?.set.questions.map(q => q.number)).toEqual(["2", "2.1"])
        expect(desk.state.sequence.value?.answers).toEqual([{value: "a", note: ""}, {value: "after lunch", note: "ask ops", other: true}])
        expect(desk.state.openQuestion.value).toBe("sub:2.1")
        desk.scope.stop()
    })

    it("restores a set of a message this device has not loaded yet", async () => {
        const {state, sources, remote, scope} = connected()
        state.dismiss(['old'])
        sources.value = []
        await nextTick()
        remote("elsewhere", JSON.stringify({sourceText: newer, answers: [{value: "me", note: ""}], open: "13"}), 2)
        expect(state.sequence.value?.set.questions.map(q => q.number)).toEqual(["13"])
        expect(state.sequence.value?.answers).toEqual([{value: "me", note: ""}])
        scope.stop()
    })

    it("ignores content that is not an answer session", () => {
        const {state, remote, scope} = connected()
        remote("old", JSON.stringify({sourceText: text, answers: [{value: 3}]}), 2)
        remote("old", "not json", 3)
        remote("old", shared([{value: "a", note: ""}, {value: "b", note: "one too many"}]), 4)
        expect(state.sequence.value?.answers).toEqual([{value: "a", note: ""}])
        remote("old", shared([{value: "z", note: "no such option"}]), 5)
        expect(state.sequence.value?.answers).toEqual([{value: "a", note: ""}])
        scope.stop()
    })

    it("sends edits after a pause and the open question with them", () => {
        const {state, updates, scope} = connected()
        state.updateAnswers([{value: "b", note: ""}])
        state.updateAnswers([{value: "b", note: "typed"}])
        expect(updates()).toEqual([])
        vi.advanceTimersByTime(500)
        expect(updates()).toHaveLength(1)
        expect(updates()[0]!.key).toEqual(draftKey("old"))
        expect(JSON.parse(updates()[0]!.content)).toMatchObject({sourceText: text, answers: [{value: "b", note: "typed"}]})
        state.setOpen("old:12")
        vi.advanceTimersByTime(500)
        expect(JSON.parse(updates()[1]!.content)).toMatchObject({answers: [{value: "b", note: "typed"}], open: "12"})
        expect(updates()[1]!.client_revision).toBeGreaterThan(updates()[0]!.client_revision)
        scope.stop()
    })

    it("keeps a newer local edit over another device's older answers until the server stores it", () => {
        const {state, updates, remote, ack, scope} = connected()
        state.updateAnswers([{value: "b", note: "mine"}])
        remote("old", shared([{value: "a", note: "theirs, older"}]), 3)
        expect(state.sequence.value?.answers).toEqual([{value: "b", note: "mine"}])
        vi.advanceTimersByTime(500)
        ack("old", updates()[0]!.client_revision)
        remote("old", shared([{value: "a", note: "theirs, newer"}]), 5)
        expect(state.sequence.value?.answers).toEqual([{value: "a", note: "theirs, newer"}])
        scope.stop()
    })

    it("submitting clears the session everywhere at once", () => {
        const {state, updates, scope} = connected()
        state.updateAnswers([{value: "b", note: ""}])
        state.complete(state.sequence.value!)
        const sent = updates()
        expect(sent.at(-1)).toMatchObject({key: draftKey("old"), content: ""})
        vi.advanceTimersByTime(500)
        expect(updates()).toHaveLength(sent.length)
        scope.stop()
    })

    it("a clear from another device ends the answer session here", () => {
        const {state, updates, remote, ack, scope} = connected()
        state.updateAnswers([{value: "b", note: "almost done"}])
        vi.advanceTimersByTime(500)
        ack("old", updates()[0]!.client_revision)
        remote("old", "", 9)
        expect(state.sequence.value).toBeNull()
        expect(createAnswerDraftStore().list(session)).toEqual([])
        scope.stop()
        // The clear is the completion marker: a reload does not bring the questions back.
        const reloaded = setup(ref<AnswerSource[]>([{id: "old", text}]))
        expect(reloaded.state.sequence.value).toBeNull()
        reloaded.scope.stop()
    })

    it("a draft the server dropped by retention does not end the answer session", () => {
        const {state, updates, remote, ack, scope} = connected()
        state.updateAnswers([{value: "b", note: "still thinking"}])
        vi.advanceTimersByTime(500)
        ack("old", updates()[0]!.client_revision)
        remote("old", "", 0)
        expect(state.sequence.value?.answers).toEqual([{value: "b", note: "still thinking"}])
        scope.stop()
        const reloaded = setup(ref<AnswerSource[]>([{id: "old", text}]))
        expect(reloaded.state.sequence.value?.answers).toEqual([{value: "b", note: "still thinking"}])
        reloaded.scope.stop()
    })

    it("stops waiting on a refused write: kept here as unsynced, and another device's answers apply again", () => {
        const {state, updates, remote, ack, scope} = connected()
        state.updateAnswers([{value: "b", note: "refused"}])
        vi.advanceTimersByTime(500)
        ack("old", updates()[0]!.client_revision, true)
        expect(createAnswerDraftStore().dirty({...session, messageId: "old"})).toBe(true)
        // Browser storage holds it, so a reload loses nothing.
        expect(hasUnsentWork.value).toBe(false)
        remote("old", shared([{value: "a", note: "theirs"}]), 6)
        expect(state.sequence.value?.answers).toEqual([{value: "a", note: "theirs"}])
        scope.stop()
    })

    it("answers a stale draft of a session finished here with a clear", () => {
        const {state, updates, remote, ack, scope} = connected()
        state.dismiss()
        ack("old", updates().at(-1)!.client_revision)
        const before = updates().length
        remote("old", shared([{value: "b", note: "late"}]), 7)
        expect(state.sequence.value).toBeNull()
        // Based on the stale draft it answers, or the server would refuse the clear as stale too.
        expect(updates().slice(before)).toMatchObject([{key: draftKey("old"), content: "", base_revision: 7}])
        scope.stop()
    })

    it("sends an edit made offline once connected, and counts it saved only when stored", () => {
        const {socket, state, updates, ack, scope} = connected({connect: false})
        state.updateAnswers([{value: "b", note: "offline"}])
        vi.advanceTimersByTime(500)
        expect(updates()).toEqual([])
        // Offline, browser storage holding it is enough for a reload.
        expect(hasUnsentWork.value).toBe(false)
        socket.hello()
        expect(updates()).toHaveLength(1)
        expect(hasUnsentWork.value).toBe(true)
        ack("old", updates()[0]!.client_revision)
        expect(hasUnsentWork.value).toBe(false)
        scope.stop()
    })

    it("does not resurrect an offline session submitted elsewhere: the stale resend yields to the server", () => {
        createAnswerDraftStore().save({...session, messageId: "old"}, {sourceText: text, answers: [{value: "b", note: "offline"}]}, true, 3)
        const {state, updates, remote, ack, scope} = connected()
        expect(updates().map(update => [update.key.message_id, update.base_revision])).toEqual([["old", 3]])
        ack("old", updates()[0]!.client_revision, true, 0, true)
        // Cleared elsewhere and since pruned: nothing stored any more.
        remote("old", "", 0)
        expect(state.sequence.value?.answers).toEqual([{value: "a", note: ""}])
        expect(createAnswerDraftStore().list(session)).toEqual([])
        expect(hasUnsentWork.value).toBe(false)
        vi.advanceTimersByTime(500)
        expect(updates()).toHaveLength(1)
        scope.stop()
    })

    it("bases an edit on the last session applied here, then on its own stored write", () => {
        const {state, updates, remote, ack, scope} = connected()
        remote("old", shared([{value: "a", note: "from the phone"}]), 4)
        state.updateAnswers([{value: "b", note: "mine"}])
        vi.advanceTimersByTime(500)
        expect(updates().at(-1)!.base_revision).toBe(4)
        ack("old", updates().at(-1)!.client_revision, false, 11)
        expect(createAnswerDraftStore().base({...session, messageId: "old"})).toBe(11)
        state.updateAnswers([{value: "b", note: "mine, again"}])
        vi.advanceTimersByTime(500)
        expect(updates().at(-1)!.base_revision).toBe(11)
        scope.stop()
    })

    it("keeps the revision of a stored earlier write with a newer unsent edit, for the resend after a reload", () => {
        const {state, updates, ack, scope} = connected()
        state.updateAnswers([{value: "b", note: "first"}])
        vi.advanceTimersByTime(500)
        state.updateAnswers([{value: "b", note: "first, then more"}])
        ack("old", updates()[0]!.client_revision, false, 12)
        const kept = {...session, messageId: "old"}
        expect([createAnswerDraftStore().dirty(kept), createAnswerDraftStore().base(kept)]).toEqual([true, 12])
        scope.stop()
    })

    it("does not advance the base on another device's session ignored while this tab's write is pending", () => {
        const {state, updates, remote, scope} = connected()
        remote("old", shared([{value: "a", note: "from the phone"}]), 4)
        state.updateAnswers([{value: "b", note: "mine"}])
        remote("old", shared([{value: "a", note: "from the laptop, meanwhile"}]), 9)
        vi.advanceTimersByTime(500)
        expect(state.sequence.value?.answers).toEqual([{value: "b", note: "mine"}])
        expect(updates().at(-1)!.base_revision).toBe(4)
        scope.stop()
    })

    it("drops a live edit the server refuses as stale: the stored session that follows replaces it", () => {
        const {state, updates, remote, ack, scope} = connected()
        state.updateAnswers([{value: "b", note: "mine, on an old base"}])
        vi.advanceTimersByTime(500)
        ack("old", updates().at(-1)!.client_revision, true, 0, true)
        remote("old", shared([{value: "a", note: "stored first"}]), 9)
        expect(hasUnsentWork.value).toBe(false)
        expect(state.sequence.value?.answers).toEqual([{value: "a", note: "stored first"}])
        scope.stop()
    })

    it("ends a stale session whose stored copy is a clear", () => {
        createAnswerDraftStore().save({...session, messageId: "old"}, {sourceText: text, answers: [{value: "b", note: "offline"}]}, true, 3)
        const {state, updates, remote, ack, scope} = connected()
        ack("old", updates()[0]!.client_revision, true, 0, true)
        remote("old", "", 8)
        expect(state.sequence.value).toBeNull()
        scope.stop()
    })

    it("sends a dirty kept draft when the session opens", () => {
        const first = connected({connect: false})
        first.state.updateAnswers([{value: "b", note: "before reload"}])
        first.scope.stop()
        const second = connected()
        expect(second.updates().map(update => JSON.parse(update.content).answers)).toEqual([[{value: "b", note: "before reload"}]])
        second.scope.stop()
    })
})
