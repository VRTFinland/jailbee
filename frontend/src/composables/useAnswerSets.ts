import {computed, onScopeDispose, reactive, ref, watch} from "vue"
import {apiFetch} from "../api"
import {trackUnsentWork} from "../reloadDrafts"
import {createAnswerDraftStore, createCompletionHistory, isQuestionNumber, parseDraft, type AnswerDraft, type DraftSession} from "../answerDrafts"
import type {Dashboard} from "../dashboard"
import {createDraftSync} from "./draftSync"
import {initialAnswers, parseQuestionSet, type Answer, type Question, type QuestionSet} from "../questions"

export interface AnswerSource {id: string; text: string; kind?: 'assistant' | 'user'}
export interface AnswerStep extends Question {sourceId: string; sourceIndex: number; older: boolean; sourceLabel: string; handled: boolean}
export interface AnswerSequence {set: {questions: AnswerStep[]}; answers: Answer[]; sourceIds: string[]}
export interface SessionAnswerSet extends AnswerSource {set: QuestionSet; answers: Answer[]; completed?: string[]; handled?: string[]; reused?: string[]}

function validAnswers(set: QuestionSet, answers: Answer[]): boolean {
    return answers.length === set.questions.length && answers.every((answer, index) => {
        const question = set.questions[index]!
        return answer.value === "" || answer.other === true || !question.options.length ||
            question.options.some(option => option.letter === answer.value) ||
            (question.recommendation === "yes" && answer.value === "yes")
    })
}

/** Answer edits pause this long before they go to the server. */
export const ANSWER_SEND_DELAY_MS = 500

/** `sourceId:number` of a question in the merged sequence: what the open step is shared as. */
export function openKey(sourceId: string, number: string): string {
    return `${sourceId}:${number}`
}

function parseOpenKey(key: string): {sourceId: string; number: string} | null {
    const at = key.lastIndexOf(":")
    const number = key.slice(at + 1)
    return at > 0 && isQuestionNumber(number) ? {sourceId: key.slice(0, at), number} : null
}

/**
 * The answer sessions of an agent session's question sets. Draft lifetime is
 * independent of the displayed transcript (including e-ink pending entries).
 *
 * With a dashboard, each set's session (answers and the open question) is
 * shared with the user's other devices as a draft keyed by the set's message
 * id: edits go out after a pause, a submit or discard as an immediate clear,
 * and another device's write replaces this tab's unless this tab holds an edit
 * the server has not settled. Every write names the stored revision it is
 * based on (the last session received here, or this tab's own last stored
 * write; kept with the browser copy), and the server decides a race: the first
 * write stored wins, and a write based on an older revision is refused as
 * stale, its session dropped here and the stored copy that follows received
 * instead. So an offline copy never overwrites a newer session nor resurrects
 * one submitted elsewhere. A clear from anywhere is the completion marker; the
 * server holding nothing (revision 0: dropped by retention) is not. Browser
 * storage keeps the offline copy, sent on connect, and the copy of a write the
 * server refused.
 */
export function useAnswerSets(session: () => DraftSession, sources: () => AnswerSource[], resolved?: (session: DraftSession, sources: string[]) => void, dashboard: Dashboard | null = null) {
    const store = createAnswerDraftStore()
    const history = createCompletionHistory()
    const sets = ref<SessionAnswerSet[]>([])
    const dismissed = new Set<string>()
    const edited = reactive(new Set<string>())
    const offered = new Set<string>()
    const pendingOffers = new Map<string, number>()
    const staleAwaiting = new Set<string>()
    const sourceOrder = new Map<string, number>()
    const sourceOrdinals = new Map<string, number>()
    function reserveOrdinal(id: string, requested: number): number {
        const existing = sourceOrdinals.get(id)
        if (existing !== undefined) return existing
        const used = new Set(sourceOrdinals.values())
        let ordinal = requested
        if (used.has(ordinal)) {
            ordinal = 1
            while (used.has(ordinal)) ordinal++
        }
        sourceOrdinals.set(id, ordinal)
        return ordinal
    }
    /** The open question as `sourceId:number`, as last chosen here or on another device. */
    const openQuestion = ref<string | null>(null)
    /** Message ids whose kept copy browser storage refused. */
    const unstored = reactive(new Set<string>())
    const sync = createDraftSync(dashboard, ANSWER_SEND_DELAY_MS, id => {
        const item = sets.value.find(set => set.id === id)
        return {
            key: {prefix: current.prefix, agent: current.agent, session_id: current.session, message_id: id},
            content: item && edited.has(id) ? JSON.stringify(draftOf(item)) : "",
        }
    })
    // A reload loses nothing once the server holds the answers or, offline (or
    // refused by the server), browser storage does. A clear still on its way is
    // no loss: the completion history here answers the stale copy with another clear.
    trackUnsentWork(computed(() => sets.value.some(item => edited.has(item.id) &&
        (dashboard?.state.connected && !sync.refused.has(item.id) ? sync.pending.has(item.id) : unstored.has(item.id)))))
    function rememberSource(id: string) {
        if (!sourceOrder.has(id)) sourceOrder.set(id, Math.max(-1, ...sourceOrder.values()) + 1)
    }
    let current = session()
    let stateKey = ""
    const latestSource = computed(() => {
        for (const source of [...sources()].reverse()) {
            // A user message neither ends nor hides a set: only dismissal, an answer or a newer set does.
            if (source.kind === 'user') continue
            if (parseQuestionSet(source.text)) return source
        }
        return undefined
    })
    const latestId = computed(() => latestSource.value?.id ?? null)
    const mergedSet = computed(() => {
        const ordered = [...sets.value].sort((a, b) => (sourceOrder.get(a.id) ?? 0) - (sourceOrder.get(b.id) ?? 0) || a.id.localeCompare(b.id))
        const open = ordered.filter(item => item.set.questions.some(question => !item.completed?.includes(question.number)))
        const used = new Set<number>()
        const labels = new Map<string, number>()
        for (const item of open) {
            const pinned = sourceOrdinals.get(item.id)
            if (pinned !== undefined && !used.has(pinned)) { labels.set(item.id, pinned); used.add(pinned) }
        }
        for (const item of open) {
            if (labels.has(item.id)) continue
            let ordinal = 1
            while (used.has(ordinal)) ordinal++
            labels.set(item.id, ordinal)
            used.add(ordinal)
        }
        const questions = ordered.flatMap(item => item.set.questions.flatMap((question, index) => item.completed?.includes(question.number) ? [] : [{
            ...question, sourceId: item.id, sourceIndex: index, older: item.id !== latestId.value, handled: item.handled?.includes(question.number) ?? false, reused: item.reused?.includes(question.number) ?? false,
            sourceLabel: item.id === latestId.value ? "latest message" : `earlier message ${labels.get(item.id) ?? 1}`,
        }]))
        const followups = new Map<number, typeof questions>()
        const moved = new Set<number>()
        questions.forEach((question, index) => {
            const [major, minor] = question.number.split('.')
            if (!minor) return
            const parents = questions.flatMap((parent, i) => parent.number === major ? [i] : [])
            const sameSource = parents.filter(i => questions[i]!.sourceId === question.sourceId)
            const candidates = sameSource.length ? sameSource : parents
            const parent = candidates.filter(i => i < index).at(-1) ?? candidates.find(i => i > index)
            if (parent === undefined) return
            followups.set(parent, [...(followups.get(parent) ?? []), question])
            moved.add(index)
        })
        return {questions: questions.flatMap((question, index) => moved.has(index) ? [] : [question, ...(followups.get(index) ?? [])])}
    })
    const sequence = computed<AnswerSequence | null>(() => mergedSet.value.questions.length ? {
        set: mergedSet.value,
        answers: mergedSet.value.questions.map(question => sets.value.find(item => item.id === question.sourceId)!.answers[question.sourceIndex]!),
        sourceIds: sets.value.map(item => item.id),
    } : null)
    const hasNewer = computed(() => sequence.value?.set.questions.some(question => question.older) ?? false)
    let renderGeneration = 0
    watch(() => JSON.stringify(sets.value.map(item => ({id: item.id, questions: item.set.questions.map(q => ({title: q.title, body: q.body, options: q.options.map(o => o.text)}))}))), async serialized => {
        const generation = ++renderGeneration
        const batches = JSON.parse(serialized) as {id: string; questions: {title: string; body: string; options: string[]}[]}[]
        const questions = batches.flatMap(batch => batch.questions)
        if (!questions.length) return
        try {
            const result = await apiFetch<{questions: {title_html: string; body_html: string; option_html: string[]}[]}>("/api/questions/render", {method: "POST", body: JSON.stringify({questions})})
            if (generation !== renderGeneration) return
            let index = 0
            for (const batch of batches) {
                const item = sets.value.find(candidate => candidate.id === batch.id)
                for (const [questionIndex] of batch.questions.entries()) {
                    const html = result.questions[index++]
                    const question = item?.set.questions[questionIndex]
                    if (!question || !html) continue
                    question.titleHtml = html.title_html
                    question.bodyHtml = html.body_html
                    question.options.forEach((option, i) => { option.html = html.option_html[i] })
                }
            }
        } catch {
            // Plain text remains available if rendering is temporarily unavailable.
        }
    }, {immediate: true})
    function draftOf(item: SessionAnswerSet): AnswerDraft {
        const open = openQuestion.value === null ? null : parseOpenKey(openQuestion.value)
        return {sourceOrder: sourceOrder.get(item.id), sentOrdinal: sourceOrdinals.get(item.id), sourceText: item.text, answers: item.answers, ...(item.handled?.length ? {handled: item.handled} : {}), ...(item.reused?.length ? {reused: item.reused} : {}), ...(item.completed?.length ? {completed: item.completed} : {}), ...(open?.sourceId === item.id ? {open: open.number} : {})}
    }
    function keep(id: string, draft: AnswerDraft, dirty: boolean) {
        if (store.save({...current, messageId: id}, draft, dirty, sync.base(id))) unstored.delete(id)
        else unstored.add(id)
    }
    function save(item: SessionAnswerSet) {
        keep(item.id, draftOf(item), dashboard !== null)
        sync.changed(item.id)
    }
    /** Forget `id`'s draft here and, at once, everywhere. */
    function drop(id: string) {
        edited.delete(id)
        offered.delete(id)
        unstored.delete(id)
        store.discard({...current, messageId: id})
        sync.changed(id, true)
    }
    /** Another device stored `id`'s session first: this tab's copy is dropped, and the stored
     * copy that follows the stale ack is received as any other (none, at revision 0, leaves the set fresh). */
    function discardStale(id: string) {
        edited.delete(id)
        offered.delete(id)
        sourceOrdinals.delete(id)
        unstored.delete(id)
        store.discard({...current, messageId: id})
        const item = sets.value.find(set => set.id === id)
        if (item) { item.answers = initialAnswers(item.set); item.handled = []; item.completed = [] }
        if (id === latestId.value) return
        sets.value = sets.value.filter(set => set.id !== id)
        const open = openQuestion.value === null ? null : parseOpenKey(openQuestion.value)
        if (open?.sourceId === id) openQuestion.value = null
    }
    function receive(id: string, content: string, revision: number) {
        // This tab's write is (or is about to be) on its way; the server decides between the two,
        // so the base stays where it was and a stale ack brings the winner back here.
        if (sync.pending.has(id) && !offered.has(id)) {
            const draft = parseDraft(content)
            const set = draft && parseQuestionSet(draft.sourceText)
            if (draft && set && !draft.handled?.length && !draft.completed?.length && draft.open === undefined &&
                JSON.stringify(draft.answers) === JSON.stringify(initialAnswers(set))) pendingOffers.set(id, revision)
            else pendingOffers.delete(id)
            return
        }
        if (staleAwaiting.delete(id)) {
            const draft = parseDraft(content)
            const set = draft && parseQuestionSet(draft.sourceText)
            const item = sets.value.find(candidate => candidate.id === id)
            if (draft && set && item && !draft.handled?.length && !draft.completed?.length && draft.open === undefined &&
                JSON.stringify(draft.answers) === JSON.stringify(initialAnswers(set))) {
                sync.seen(id, revision)
                save(item)
                return
            }
            discardStale(id)
        }
        // Nothing stored any more (dropped by retention): no completion, keep what is here.
        if (revision === 0) return
        if (!content) {
            if (offered.has(id)) { sync.cancel(id); offered.delete(id) }
            // Submitted or discarded on another device: the shared completion marker.
            if (dismissed.has(id) && !sets.value.some(set => set.id === id)) return
            sync.seen(id, revision)
            edited.delete(id)
            unstored.delete(id)
            store.discard({...current, messageId: id})
            markDone([id])
            return
        }
        const draft = parseDraft(content)
        const set = draft && parseQuestionSet(draft.sourceText)
        if (!draft || !set || !validAnswers(set, draft.answers) || [...draft.completed ?? [], ...draft.handled ?? []].some(number => !set.questions.some(question => question.number === number))) return
        if (dismissed.has(id)) {
            // Finished here: the stale session is cleared everywhere, on the revision it replaces.
            sync.seen(id, revision)
            sync.changed(id, true)
            return
        }
        const live = sources().find(source => source.id === id)
        if (live && live.text !== draft.sourceText) return
        if (offered.has(id)) { sync.cancel(id); offered.delete(id) }
        if (draft.sourceOrder !== undefined && !sourceOrder.has(id)) sourceOrder.set(id, draft.sourceOrder)
        rememberSource(id)
        if (draft.sentOrdinal !== undefined) draft.sentOrdinal = reserveOrdinal(id, draft.sentOrdinal)
        const item = sets.value.find(candidate => candidate.id === id)
        if (item) { item.answers = draft.answers; item.completed = draft.completed; item.handled = draft.handled; item.reused = draft.reused }
        else sets.value.push({id, text: draft.sourceText, set, answers: draft.answers, completed: draft.completed, handled: draft.handled, reused: draft.reused})
        edited.add(id)
        if (draft.open !== undefined) openQuestion.value = openKey(id, draft.open)
        sync.seen(id, revision)
        keep(id, draft, false)
    }
    let unwatch: () => void = () => {}
    function watchShared() {
        unwatch()
        unwatch = () => {}
        if (dashboard === null) return
        unwatch = dashboard.watchSessionDrafts({prefix: current.prefix, agent: current.agent, session_id: current.session}, {
            onDraft: (id, content, revision) => receive(id, content, revision),
            onAck(id, clientRevision, refused, stale, revision) {
                const settled = sync.settle(id, clientRevision, refused, stale, revision)
                const item = sets.value.find(set => set.id === id)
                if (!settled) {
                    // An earlier write stored under a newer edit: its revision is the base a resend after a reload needs.
                    if (!refused && !stale && revision > 0 && item && edited.has(id)) keep(id, draftOf(item), true)
                    return
                }
                if (stale) {
                    const offerRevision = pendingOffers.get(id)
                    pendingOffers.delete(id)
                    if (offerRevision !== undefined && item) {
                        sync.seen(id, offerRevision)
                        save(item)
                        return
                    }
                    staleAwaiting.add(id)
                    return
                }
                pendingOffers.delete(id)
                // A refused write stays only in browser storage, still marked unsynced.
                if (refused) return
                if (item && edited.has(id)) keep(id, draftOf(item), false)
            },
        })
    }
    onScopeDispose(() => {
        sync.flush()
        unwatch()
    })
    watch(() => JSON.stringify([session().prefix, session().agent, session().session]), key => {
        sync.flush()
        current = {...session()}
        stateKey = key
        dismissed.clear()
        edited.clear()
        offered.clear()
        pendingOffers.clear()
        staleAwaiting.clear()
        sync.clear()
        unstored.clear()
        openQuestion.value = null
        history.read(key).forEach(id => dismissed.add(id))
        sets.value = []
        sourceOrder.clear()
        sourceOrdinals.clear()
        const drafts = store.list(current)
        for (const draft of drafts) {
            if (draft.sourceOrder !== undefined) sourceOrder.set(draft.messageId, draft.sourceOrder)
        }
        // Legacy drafts have no stored age; transcript order wins where available.
        for (const draft of drafts.filter(draft => !sources().some(source => source.id === draft.messageId))) rememberSource(draft.messageId)
        sources().forEach(source => rememberSource(source.id))
        for (const draft of drafts) {
            const set = parseQuestionSet(draft.sourceText)
            if (!set || !validAnswers(set, draft.answers) || [...draft.completed ?? [], ...draft.handled ?? []].some(number => !set.questions.some(question => question.number === number)) || dismissed.has(draft.messageId)) {
                store.discard({...current, messageId: draft.messageId})
                continue
            }
            if (draft.sentOrdinal !== undefined) {
                const ordinal = reserveOrdinal(draft.messageId, draft.sentOrdinal)
                if (ordinal !== draft.sentOrdinal) {
                    draft.sentOrdinal = ordinal
                    store.save({...current, messageId: draft.messageId}, draft, store.dirty({...current, messageId: draft.messageId}), store.base({...current, messageId: draft.messageId}))
                }
            }
            sets.value.push({id: draft.messageId, text: draft.sourceText, set, answers: draft.answers, completed: draft.completed, handled: draft.handled, reused: draft.reused})
            edited.add(draft.messageId)
            if (draft.open !== undefined) openQuestion.value = openKey(draft.messageId, draft.open)
            // An edit the server never stored (offline, or cut off by a reload) goes out now,
            // conditional on the server draft it was based on.
            sync.seen(draft.messageId, store.base({...current, messageId: draft.messageId}))
            if (store.dirty({...current, messageId: draft.messageId})) sync.changed(draft.messageId, true)
        }
        watchShared()
    }, {immediate: true, flush: "sync"})
    watch([() => sources().map(source => ({...source})), () => JSON.stringify(session())], () => {
        sources().forEach(source => rememberSource(source.id))
        // The live source is authoritative if a damaged draft claims its id.
        for (const item of [...sets.value]) {
            const source = sources().find(source => source.id === item.id)
            if (source && source.text !== item.text) {
                // One API message can append text records while its answers are edited.
                const extended = source.text.startsWith(item.text) ? parseQuestionSet(source.text) : null
                if (extended) {
                    const answers = initialAnswers(extended)
                    for (const [index, question] of extended.questions.entries()) {
                        const previous = item.set.questions.findIndex(old => old.number === question.number)
                        const answer = item.answers[previous]
                        if (item.handled?.includes(question.number) && answer && validAnswers({questions: [question]}, [answer])) answers[index] = {...answer}
                    }
                    item.text = source.text
                    item.set = extended
                    item.answers = answers
                    if (edited.has(item.id)) save(item)
                } else if (!source.text.startsWith(item.text)) {
                    if (edited.has(item.id)) drop(item.id)
                    sets.value = sets.value.filter(set => set.id !== item.id)
                }
            }
        }
        const latest = latestSource.value
        // Every offered set stays until it is dismissed or answered.
        if (latest && !dismissed.has(latest.id) && !sets.value.some(set => set.id === latest.id)) {
            const set = parseQuestionSet(latest.text)
            if (set) {
                const item = {...latest, set, answers: initialAnswers(set)}
                sets.value.push(item)
                offered.add(item.id)
            }
        }
    }, {immediate: true})
    function updateAnswers(answers: Answer[]) {
        const merged = sequence.value
        if (!merged || !validAnswers(merged.set, answers)) return
        for (const item of sets.value) {
            const updated = [...item.answers]
            merged.set.questions.forEach((question, index) => {
                if (question.sourceId === item.id) {
                    const answer = answers[index]!
                    const previous = item.answers[question.sourceIndex]!
                    if (answer.value !== previous.value || answer.note !== previous.note || answer.other !== previous.other) item.handled = [...new Set([...(item.handled ?? []), question.number])]
                    updated[question.sourceIndex] = {...answer}
                }
            })
            // Do not mark untouched questions handled when another source changes.
            if (updated.every((answer, index) => answer.value === item.answers[index]!.value && answer.note === item.answers[index]!.note && answer.other === item.answers[index]!.other)) continue
            item.answers = updated
            offered.delete(item.id)
            edited.add(item.id)
            save(item)
        }
    }
    function markHandled(index: number) {
        const question = sequence.value?.set.questions[index]
        const item = sets.value.find(candidate => candidate.id === question?.sourceId)
        if (!question || !item || item.handled?.includes(question.number)) return
        item.handled = [...(item.handled ?? []), question.number]
        offered.delete(item.id)
        edited.add(item.id)
        save(item)
    }
    /** Record `ids` as finished here: the completion history, and off the panel. */
    function markDone(ids: string[]) {
        for (const id of ids) { dismissed.add(id); sourceOrdinals.delete(id) }
        const retained = history.write(stateKey, [...dismissed])
        dismissed.clear()
        retained.forEach(id => dismissed.add(id))
        sets.value = sets.value.filter(set => !ids.includes(set.id))
        const open = openQuestion.value === null ? null : parseOpenKey(openQuestion.value)
        if (open && ids.includes(open.sourceId)) openQuestion.value = null
    }
    /** Used for both deliberate discard and a send accepted by the shared gate: cleared everywhere. */
    function dismiss(ids: string[] = sequence.value?.sourceIds ?? []) {
        for (const id of ids) drop(id)
        markDone(ids)
        if (ids.length) resolved?.({...current}, ids)
    }
    /** The open question (`openKey`) changed here: it goes with its set's shared session. */
    function setOpen(key: string) {
        const open = parseOpenKey(key)
        if (!open || openQuestion.value === key) return
        const previous = openQuestion.value === null ? null : parseOpenKey(openQuestion.value)
        openQuestion.value = key
        for (const item of sets.value) {
            if (item.id !== open.sourceId && item.id !== previous?.sourceId) continue
            offered.delete(item.id)
            edited.add(item.id)
            save(item)
        }
    }
    const contents = (set: QuestionSet, answers?: Answer[]) => JSON.stringify(set.questions.map((question, index) =>
        ({number: question.number, title: question.title, body: question.body,
            options: question.options.map(({letter, text}) => ({letter, text})), recommendation: question.recommendation, answer: answers?.[index]})))
    function snapshotForSend(built: AnswerSequence): AnswerSequence {
        const current = sequence.value
        return {...built, answers: built.answers.map((answer, index) => {
            const question = built.set.questions[index]!
            if (!current?.sourceIds.includes(question.sourceId)) return {...answer}
            const currentIndex = current.set.questions.findIndex(q => q.sourceId === question.sourceId && q.number === question.number)
            if (currentIndex < 0 || contents({questions: [question]}) !== contents({questions: [current.set.questions[currentIndex]!]})) return {...answer}
            return {...(current.answers[currentIndex] ?? answer)}
        })}
    }
    /** A send must not dismiss questions added to the same source while it waited. */
    function complete(sent: AnswerSequence) {
        const current = sequence.value
        if (!current) return
        const finished: string[] = []
        for (const question of sent.set.questions) {
            const match = /^earlier message (\d+)$/.exec(question.sourceLabel)
            if (match) reserveOrdinal(question.sourceId, Number(match[1]))
        }
        for (const item of sets.value) {
            for (const question of item.set.questions) {
                if (sets.value.some(other => other.id !== item.id && other.set.questions.some(q => q.number === question.number))) {
                    item.reused = [...new Set([...(item.reused ?? []), question.number])]
                }
            }
        }
        for (const item of sets.value) {
            for (const [index, question] of sent.set.questions.entries()) {
                if (question.sourceId !== item.id) continue
                const currentIndex = current.set.questions.findIndex(q => q.sourceId === item.id && q.number === question.number)
                if (currentIndex < 0) continue
                if (contents({questions: [question]}, [sent.answers[index]!]) !== contents({questions: [current.set.questions[currentIndex]!]}, [current.answers[currentIndex]!])) continue
                item.completed = [...new Set([...(item.completed ?? []), question.number])]
            }
            if (item.completed?.length === item.set.questions.length) finished.push(item.id)
        }
        dismiss(finished)
        for (const item of sets.value) {
            if (!item.completed?.length && !item.reused?.length && !edited.has(item.id)) continue
            offered.delete(item.id)
            edited.add(item.id)
            save(item)
        }
    }
    return {sequence, hasNewer, updateAnswers, markHandled, dismiss, snapshotForSend, complete, openQuestion, setOpen}
}
