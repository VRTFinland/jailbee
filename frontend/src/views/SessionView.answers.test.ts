// The reader's answer panel over transcripts the real server rendered
// (`answers` in test-data/protocol-samples.json, from `tests/web_samples.py`).
import {flushPromises} from "@vue/test-utils"
import {getByRole, queryAllByRole, queryByRole} from "@testing-library/dom"
import userEvent from "@testing-library/user-event"
import {beforeEach, describe, expect, it, vi} from "vitest"
import type {RenderedEntry, TranscriptView} from "../protocol"
import {CHAT_AVAILABLE} from "../test-builders"
import samples from "../test-data/protocol-samples.json"
import {fetchRouter, mountApp, type MountedApp} from "../test-harness"

type Scenario = keyof typeof samples.answers

beforeEach(() => {
    // jsdom has no layout; the reader scrolls a highlighted question into view.
    Element.prototype.scrollIntoView = vi.fn()
})

interface Answers extends MountedApp {
    view: TranscriptView
    /** Message bodies the composer posted. */
    posts: string[]
    panel(): HTMLElement
    /** Appends entries over the followed session's live socket. */
    append(entries: RenderedEntry[]): Promise<void>
}

async function openAnswers(scenario: Scenario, storage: Record<string, string> = {}, result: {code: string; message: string} | Promise<{code: string; message: string}> = {code: "delivered", message: "Delivered"}, entries?: RenderedEntry[]): Promise<Answers> {
    // The server reports a live session the composer can deliver to.
    const view = {...samples.answers[scenario], ...(entries ? {entries} : {}), chat: CHAT_AVAILABLE} as TranscriptView
    const path = `/repos/work/sessions/claude/${view.session_id}`
    const posts: string[] = []
    const fetch = fetchRouter({
        [`/api${path}?meta=hidden`]: view,
        [`/api${path}/summary`]: {session_id: view.session_id, agent: "claude", title: view.title, last_activity: null, models: [], container: "work-1", live: true},
        [`/api${path}/messages`]: (_url: string, init?: RequestInit) => {
            posts.push((JSON.parse(String(init!.body)) as {text: string}).text)
            return result
        },
    })
    const app = await mountApp(path, {fetch, storage: {"jailbee.composerExpanded": "1", ...storage}})
    const key = {prefix: "work", agent: "claude", session_id: view.session_id, subagent_id: null}
    return {
        ...app, view, posts,
        panel: () => getByRole(document.body, "complementary", {name: "Answer questions"}),
        async append(entries) {
            await app.server.deliver({type: "append", key, entries, offset: view.offset + 1})
        },
    }
}

const user = () => userEvent.setup()
const shownQuestion = (panel: HTMLElement) => panel.querySelector(".question-title")?.getAttribute("aria-label")

async function selectQuestion(panel: HTMLElement, number: number) {
    for (let step = 0; step < 10; step++) {
        const current = Number(shownQuestion(panel)?.match(/Show Q(\d+) in conversation/)?.[1])
        if (current === number) return
        await user().click(getByRole(panel, "button", {name: current < number ? "Next (Enter)" : "Previous (Shift+Enter)"}))
    }
    throw new Error(`Q${number} not reached`)
}

describe("answer sets from real assistant records", () => {
    it("keeps appearance order except for follow-ups of pending parents", async () => {
        const sample = samples.answers.one_question.entries.find(entry => entry.kind === 'assistant')!
        const entry = (id: string, text: string) => ({...sample, id: `${id}:0`, message_id: id, text, html: `<p>${text}</p>`}) as RenderedEntry
        const question = (number: string) => `❓ **Q${number}** - **Question ${number}**: Choose.\na) Yes\nb) No`
        const entries = [entry('first', question('3')), entry('second', question('2.1')), entry('fourth', question('4')), entry('third', question('2'))]
        const {panel, posts, append} = await openAnswers('one_question', {}, undefined, entries.slice(0, 1))
        await append([entries[1]!])
        await append([entries[2]!])
        await append([entries[3]!])
        const order = () => [...getByRole(panel(), 'group', {name: 'Questions'}).querySelectorAll('button')].map(button => button.getAttribute('aria-label'))
        expect(order()).toEqual(['Q3 unanswered', 'Q2.1 unanswered', 'Q4 unanswered', 'Q2 unanswered'])
        await user().click(getByRole(panel(), 'button', {name: 'Q3 unanswered'}))
        expect(shownQuestion(panel())).toContain('earlier message 1')
        await user().click(getByRole(panel(), 'button', {name: 'Q2 unanswered'}))
        await user().click(getByRole(panel(), 'radio', {name: 'a) Yes'}))
        await user().click(getByRole(panel(), 'button', {name: 'Write message'}))
        await user().type(getByRole(document.body, 'textbox', {name: 'Message agent'}), 'Answer parent')
        await user().click(getByRole(document.body, 'button', {name: 'Send message'}))
        await flushPromises()
        expect(posts).toEqual(['Q2: a\n\nAnswer parent'])
        await user().click(getByRole(document.body, 'button', {name: 'Back to questions (3)'}))
        expect(order()).toEqual(['Q3 unanswered', 'Q2.1 unanswered', 'Q4 unanswered'])
        await user().click(getByRole(panel(), 'button', {name: 'Q2.1 unanswered'}))
        expect(shownQuestion(panel())).toContain('earlier message 2')
    })

    it('assigns each follow-up to one matching parent when numbers are reused', async () => {
        const sample = samples.answers.one_question.entries.find(entry => entry.kind === 'assistant')!
        const entry = (id: string, text: string) => ({...sample, id: `${id}:0`, message_id: id, text, html: `<p>${text}</p>`}) as RenderedEntry
        const q = (number: string) => `❓ **Q${number}** - **Question ${number}**: Choose.\na) Yes\nb) No`
        const entries = [entry('one', q('2')), entry('two', q('2')), entry('middle', q('3')), entry('follow', q('2.1'))]
        const {panel, append} = await openAnswers('one_question', {}, undefined, entries.slice(0, 1))
        await append([entries[1]!])
        await append([entries[2]!])
        await append([entries[3]!])
        const labels = [...getByRole(panel(), 'group', {name: 'Questions'}).querySelectorAll('button')].map(button => button.getAttribute('aria-label'))
        expect(labels).toEqual(['Q2 unanswered', 'Q2 unanswered', 'Q2.1 unanswered', 'Q3 unanswered'])
    })

    it('does not attach a follow-up to a parent from a later message', async () => {
        const sample = samples.answers.one_question.entries.find(entry => entry.kind === 'assistant')!
        const entry = (id: string, text: string) => ({...sample, id: `${id}:0`, message_id: id, text, html: `<p>${text}</p>`}) as RenderedEntry
        const q = (number: string) => `❓ **Q${number}** - **Question ${number}**: Choose.\na) Yes\nb) No`
        const {panel, append, posts} = await openAnswers('one_question', {}, undefined, [entry('one', `${q('2')}\n${q('2.1')}\n${q('3')}`)])
        await user().click(getByRole(panel(), 'button', {name: 'Q2 unanswered'}))
        await user().click(getByRole(panel(), 'radio', {name: 'a) Yes'}))
        await user().click(getByRole(panel(), 'button', {name: 'Write message'}))
        await user().type(getByRole(document.body, 'textbox', {name: 'Message agent'}), 'Answer parent')
        await user().click(getByRole(document.body, 'button', {name: 'Send message'}))
        await flushPromises()
        expect(posts).toEqual(['Q2: a\n\nAnswer parent'])
        await append([{kind: 'user', id: 'echo:0', timestamp: null, html: '', text: posts[0]!, meta: false, label: null, expandable: false}])
        await append([entry('two', q('2'))])
        const labels = [...getByRole(panel(), 'group', {name: 'Questions'}).querySelectorAll('button')].map(button => button.getAttribute('aria-label'))
        expect(labels).toEqual(['Q2.1 unanswered', 'Q3 unanswered', 'Q2 unanswered'])
    })

    it("forms one set from the records of one API message, with no newer-message notice on a tool record", async () => {
        const {panel, append} = await openAnswers("shared_message")
        expect(shownQuestion(panel())).toContain("Show Q21 in conversation")
        // Q21's options span two text records of the message.
        getByRole(panel(), "radio", {name: "b) Direct"})
        await user().click(getByRole(panel(), "button", {name: "Optional note"}))
        await user().type(getByRole(panel(), "textbox", {name: "Optional note"}), "edited draft")
        await selectQuestion(panel(), 22)
        expect(shownQuestion(panel())).toContain("Show Q22 in conversation")

        const known = new Set(samples.answers.shared_message.entries.map(entry => entry.id))
        const added = samples.answers.shared_message_tool.entries.filter(entry => !known.has(entry.id)) as RenderedEntry[]
        expect(added.map(entry => entry.kind)).toEqual(["tool_call"])
        await append(added)
        expect(queryAllByRole(document.body, "button", {name: "Bash true"})).toHaveLength(1)
        expect(panel().textContent).not.toContain("A newer message arrived")
        expect(queryByRole(panel(), "combobox", {name: "Question set"})).toBeNull()
        expect(shownQuestion(panel())).toContain("Show Q22 in conversation")
    })

    it.each(["no_questions_latest", "malformed_latest"] as const)("keeps the turn's earlier questions when the latest message (%s) has no parseable set", async scenario => {
        // Only a typed prompt ends a turn's questions; an answer without a
        // well-formed set leaves the earlier set of the same turn open.
        const {panel} = await openAnswers(scenario)
        expect(shownQuestion(panel())).toMatch(/^Show Q12 in conversation/)
        await user().click(getByRole(panel(), "button", {name: "Q1 unanswered"}))
        expect(shownQuestion(panel())).toContain("Show Q1 in conversation")
        expect(panel().textContent).not.toContain("Q99")
    })

    it("highlights each question across the content blocks of its record", async () => {
        const {panel} = await openAnswers("content_blocks")
        const highlights = () => [...document.querySelectorAll<HTMLElement>(".question-highlight")]
        await user().click(getByRole(panel(), "button", {name: "Show Q40 in conversation"}))
        expect(highlights()[0]!.textContent).toContain("First question?")
        expect(highlights()[0]!.closest(".entry")!.id).toBe("entry-entry-2:0")
        expect(highlights().at(-1)!.textContent).toContain("Safer choice")
        await selectQuestion(panel(), 41)
        await user().click(getByRole(panel(), "button", {name: "Show Q41 in conversation"}))
        expect(highlights()[0]!.textContent).toContain("Second question?")
        expect(highlights()[0]!.closest(".entry")!.id).toBe("entry-entry-2:2")
    })
})

describe("answering", () => {
    it('includes a remotely handled recommendation in a message-side send', async () => {
        const {server, view, panel, posts} = await openAnswers('long_question')
        const source = view.entries.find(entry => entry.kind === 'assistant' && entry.id === 'entry-2:0')!
        await server.deliver({
            type: 'draft',
            key: {prefix: 'work', agent: 'claude', session_id: view.session_id, message_id: source.message_id ?? source.id},
            content: JSON.stringify({sourceText: source.kind === 'assistant' ? source.text : '', answers: [{value: 'a', note: ''}], handled: ['50']}),
            revision: 1,
        })
        await user().click(getByRole(panel(), 'button', {name: 'Write message'}))
        await user().type(getByRole(document.body, 'textbox', {name: 'Message agent'}), 'Context')
        await user().click(getByRole(document.body, 'button', {name: 'Send message'}))
        await flushPromises()
        expect(posts).toEqual(['Q50: a\n\nContext'])
    })
    it('qualifies the second send when two messages reuse a question number', async () => {
        const {panel, append, posts} = await openAnswers('long_question')
        const incoming = samples.answers.long_question.entries.find(entry => entry.kind === 'assistant' && entry.id === 'entry-2:0')!
        await append([{...incoming, id: 'entry-20:0', message_id: 'entry-20'} as RenderedEntry])
        await user().click(getByRole(panel(), 'radio', {name: /a\)/}))
        await user().click(getByRole(panel(), 'button', {name: 'Write message'}))
        await user().type(getByRole(document.body, 'textbox', {name: 'Message agent'}), 'First')
        await user().click(getByRole(document.body, 'button', {name: 'Send message'}))
        await flushPromises()
        expect(posts[0]).toBe('Q50 (earlier message 1): a\n\nFirst')
        await append([{kind: 'user', id: 'entry-21:0', timestamp: null, html: '', text: posts[0], meta: false, label: null, expandable: false}])
        await user().click(getByRole(document.body, 'button', {name: 'Back to questions (1)'}))
        await user().click(getByRole(panel(), 'radio', {name: /a\)/}))
        await user().click(getByRole(panel(), 'button', {name: 'Write message'}))
        await user().type(getByRole(document.body, 'textbox', {name: 'Message agent'}), 'Second')
        await user().click(getByRole(document.body, 'button', {name: 'Send message'}))
        await flushPromises()
        expect(posts[1]).toBe('Q50 (latest message): a\n\nSecond')
    })
    it('sends an explicitly selected recommendation after new questions arrive, leaving them open', async () => {
        const {panel, append, posts} = await openAnswers('long_question')
        await user().click(getByRole(panel(), 'radio', {name: /a\)/}))
        await user().click(getByRole(panel(), 'button', {name: 'Write message'}))
        await user().type(getByRole(document.body, 'textbox', {name: 'Message agent'}), 'Context')
        const incoming = samples.answers.one_question.entries.find(entry => entry.kind === 'assistant' && entry.id === 'entry-2:0')!
        await append([{...incoming, id: 'entry-20:0', message_id: 'entry-20'} as RenderedEntry])
        await user().click(getByRole(document.body, 'button', {name: 'Send message'}))
        await flushPromises()
        expect(posts).toEqual(['Q50: a\n\nContext'])
        await append([{kind: 'user', id: 'echo:0', timestamp: null, html: '', text: posts[0]!, meta: false, label: null, expandable: false}])
        await user().click(getByRole(document.body, 'button', {name: 'Back to questions (1)'}))
        expect(shownQuestion(panel())).toContain('Show Q1 in conversation')
    })
    it("sends a long e-ink question's recommendation with its note", async () => {
        const {panel, posts} = await openAnswers("long_question", {"jailbee.displayProfile": "eink", "jailbee.theme": "eink"})
        expect(panel().querySelector(".question-title")!.getAttribute("title")).toBe("Q50 - Long question")
        await user().click(getByRole(panel(), "button", {name: "Optional note"}))
        await user().type(getByRole(panel(), "textbox", {name: "Optional note"}), "An exact note.")
        await user().click(getByRole(panel(), "button", {name: "Send (Enter)"}))
        await user().click(getByRole(panel(), "button", {name: "Press Enter again to send"}))
        await flushPromises()
        expect(posts).toEqual(["Q50: a – An exact note."])
        expect(queryByRole(document.body, "complementary", {name: "Answer questions"})).toBeNull()
    })

    it("delivers one combined message and clears both drafts", async () => {
        const {panel, posts} = await openAnswers("long_question")
        await user().click(getByRole(panel(), "button", {name: "Write message"}))
        await user().click(getByRole(document.body, 'button', {name: 'Back to questions (1)'}))
        await user().click(getByRole(panel(), 'radio', {name: /a\)/}))
        await user().click(getByRole(panel(), 'button', {name: 'Write message'}))
        await user().type(getByRole(document.body, "textbox", {name: "Message agent"}), "Context")
        await user().click(getByRole(document.body, "button", {name: "Send message"}))
        await flushPromises()
        expect(posts).toEqual(["Q50: a\n\nContext"])
        expect(queryByRole(document.body, "complementary", {name: "Answer questions"})).toBeNull()
        expect((getByRole(document.body, "textbox", {name: "Message agent"}) as HTMLTextAreaElement).value).toBe("")
    })

    it("retains both drafts when a combined send fails", async () => {
        const {panel, posts} = await openAnswers("long_question", {}, {code: "refused", message: "Unavailable"})
        await user().click(getByRole(panel(), "radio", {name: /b\)/}))
        await user().click(getByRole(panel(), "button", {name: "Optional note"}))
        await user().type(getByRole(panel(), "textbox", {name: "Optional note"}), "Edited note")
        await user().click(getByRole(panel(), "button", {name: "Write message"}))
        await user().type(getByRole(document.body, "textbox", {name: "Message agent"}), "Context")
        await user().click(getByRole(document.body, "button", {name: "Send message"}))
        await flushPromises()
        expect(posts).toEqual(["Q50: b – Edited note\n\nContext"])
        expect((getByRole(document.body, "textbox", {name: "Message agent"}) as HTMLTextAreaElement).value).toBe("Context")
        await user().click(getByRole(document.body, "button", {name: "Back to questions (1)"}))
        expect((getByRole(panel(), "radio", {name: /b\)/}) as HTMLInputElement).checked).toBe(true)
        expect((getByRole(panel(), "textbox", {name: "Optional note"}) as HTMLTextAreaElement).value).toBe("Edited note")
    })

    it("opens deferred questions after a combined message-mode delivery", async () => {
        let resolve!: (value: {code: string; message: string}) => void
        const pending = new Promise<{code: string; message: string}>(done => { resolve = done })
        const {panel, append, posts} = await openAnswers('long_question', {}, pending)
        await user().click(getByRole(panel(), 'button', {name: 'Optional note'}))
        await user().type(getByRole(panel(), 'textbox', {name: 'Optional note'}), 'Reviewed')
        await user().click(getByRole(panel(), 'button', {name: 'Write message'}))
        await user().type(getByRole(document.body, 'textbox', {name: 'Message agent'}), 'Context')
        await user().click(getByRole(document.body, 'button', {name: 'Send message'}))
        expect(posts).toEqual(['Q50: a – Reviewed\n\nContext'])
        const incoming = samples.answers.one_question.entries.find(entry => entry.kind === 'assistant' && entry.id === 'entry-2:0')!
        await append([{...incoming, id: 'entry-20:0', message_id: 'entry-20'} as RenderedEntry])
        resolve({code: 'delivered', message: 'Delivered'})
        await flushPromises()
        await append([{kind: 'user', id: 'echo:0', timestamp: null, html: '', text: posts[0]!, meta: false, label: null, expandable: false}])
        expect(shownQuestion(panel())).toContain('Show Q1 in conversation')
    })

    it('focuses a surviving answer once its transcript echo enables the panel', async () => {
        let resolve!: (value: {code: string; message: string}) => void
        const pending = new Promise<{code: string; message: string}>(done => { resolve = done })
        const {panel, append} = await openAnswers('long_question', {}, pending)
        await user().click(getByRole(panel(), 'button', {name: 'Send (Enter)'}))
        await user().click(getByRole(panel(), 'button', {name: 'Press Enter again to send'}))
        const incoming = samples.answers.one_question.entries.find(entry => entry.kind === 'assistant' && entry.id === 'entry-2:0')!
        await append([{...incoming, id: 'entry-20:0', message_id: 'entry-20'} as RenderedEntry])
        resolve({code: 'delivered', message: 'Delivered'})
        await flushPromises()
        const answer = getByRole(panel(), 'radio', {name: 'a) Canary'}) as HTMLInputElement
        expect(answer.disabled).toBe(true)
        await append([{kind: 'user', id: 'entry-21:0', timestamp: null, html: '', text: 'Q50: a', meta: false, label: null, expandable: false}])
        await vi.waitFor(() => {
            expect(answer.disabled).toBe(false)
            expect(document.activeElement).toBe(answer)
        })
    })

    it("keeps new questions visible when a pending answer delivery completes", async () => {
        let resolve!: (value: {code: string; message: string}) => void
        const pending = new Promise<{code: string; message: string}>(done => { resolve = done })
        const {panel, append, posts} = await openAnswers("long_question", {}, pending)
        await user().click(getByRole(panel(), "button", {name: "Write message"}))
        await user().type(getByRole(document.body, "textbox", {name: "Message agent"}), "Context")
        await user().click(getByRole(document.body, "button", {name: "Back to questions (1)"}))
        await user().click(getByRole(panel(), "button", {name: "Send (Enter)"}))
        await user().click(getByRole(panel(), "button", {name: "Press Enter again to send"}))
        expect(posts).toEqual(["Q50: a\n\nContext"])
        const incoming = samples.answers.one_question.entries.find(entry => entry.kind === 'assistant' && entry.id === 'entry-2:0')!
        await append([{...incoming, id: 'entry-20:0', message_id: 'entry-20'} as RenderedEntry])
        resolve({code: 'delivered', message: 'Delivered'})
        await flushPromises()
        expect(panel()).toBeTruthy()
        expect(shownQuestion(panel())).toContain('Show Q1 in conversation')
    })

    it("cannot send an unanswered question, and Shift+Enter keeps focus in the answers", async () => {
        const {wrapper, posts} = await openAnswers("one_question")
        await user().click(getByRole(document.body, "button", {name: "Hide composer"}))
        const keys = user()
        await keys.keyboard(".")
        await flushPromises()
        expect(getByRole(document.body, "complementary", {name: "Answer questions"})).toBeTruthy()
        await keys.keyboard("{Enter}")
        await flushPromises()
        expect(queryByRole(document.body, "textbox", {name: "Message agent"})).toBeNull()
        await keys.keyboard("{Shift>}{Enter}{/Shift}")
        expect(document.activeElement).toBe(getByRole(document.body, "radio", {name: "a) Canary"}))
        expect(posts).toEqual([])
        expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    })
})

describe("a new build", () => {
    it("waits for an answer draft and reloads once it is discarded", async () => {
        const reload = vi.fn()
        vi.stubGlobal("location", {...location, reload})
        const build = document.createElement("meta")
        build.name = "jailbee-build"
        build.content = "current-build"
        document.head.append(build)
        try {
            const {panel, server} = await openAnswers("questions")
            await user().click(getByRole(panel(), "button", {name: "Q1 unanswered"}))
            await user().type(getByRole(panel(), "textbox", {name: "Answer"}), "unsent answer")
            // The server restarted with another build.
            await server.deliver({type: "hello", device_name: "boox", build_id: "different-build"})
            expect(document.body.textContent).toContain("A new version is ready")
            expect(reload).not.toHaveBeenCalled()
            expect((getByRole(panel(), "textbox", {name: "Answer"}) as HTMLTextAreaElement).value).toBe("unsent answer")
            await user().clear(getByRole(panel(), "textbox", {name: "Answer"}))
            expect(reload).not.toHaveBeenCalled()
            // Clearing the answer via the deliberate discard action ends the draft.
            await user().click(getByRole(panel(), "button", {name: "Discard answers"}))
            await user().click(getByRole(panel(), "button", {name: "Confirm discard answers"}))
            await flushPromises()
            expect(reload).toHaveBeenCalledTimes(1)
        } finally {
            build.remove()
        }
    })
})
