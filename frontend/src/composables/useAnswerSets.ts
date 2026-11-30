import {computed, reactive, ref, watch} from "vue"
import {apiFetch} from "../api"
import {trackUnsentWork} from "../reloadDrafts"
import {createAnswerDraftStore, createCompletionHistory, type DraftSession} from "../answerDrafts"
import {compareNumbers, initialAnswers, parseQuestionSet, type Answer, type Question, type QuestionSet} from "../questions"

export interface AnswerSource {id: string; text: string; kind?: 'assistant' | 'user'}
export interface AnswerStep extends Question {sourceId: string; sourceIndex: number; older: boolean; sourceLabel: string}
export interface AnswerSequence {set: {questions: AnswerStep[]}; answers: Answer[]; sourceIds: string[]}
export interface SessionAnswerSet extends AnswerSource {set: QuestionSet; answers: Answer[]}

function validAnswers(set: QuestionSet, answers: Answer[]): boolean {
    return answers.length === set.questions.length && answers.every((answer, index) => {
        const question = set.questions[index]!
        return answer.value === "" || !question.options.length ||
            question.options.some(option => option.letter === answer.value) ||
            (question.recommendation === "yes" && answer.value === "yes")
    })
}

/** Draft lifetime is independent of the displayed transcript (including e-ink pending entries). */
export function useAnswerSets(session: () => DraftSession, sources: () => AnswerSource[], resolved?: (session: DraftSession, sources: string[]) => void) {
    const store = createAnswerDraftStore()
    const history = createCompletionHistory()
    const sets = ref<SessionAnswerSet[]>([])
    const dismissed = new Set<string>()
    const edited = reactive(new Set<string>())
    const sourceOrder = new Map<string, number>()
    trackUnsentWork(computed(() => sets.value.some(item => edited.has(item.id))))
    function rememberSource(id: string) {
        if (!sourceOrder.has(id)) sourceOrder.set(id, Math.max(-1, ...sourceOrder.values()) + 1)
    }
    let current = session()
    let stateKey = ""
    const latestSource = computed(() => {
        for (const source of [...sources()].reverse()) {
            if (source.kind === 'user') return undefined
            if (parseQuestionSet(source.text)) return source
        }
        return undefined
    })
    const latestId = computed(() => latestSource.value?.id ?? null)
    const mergedSet = computed(() => {
        const ordered = [...sets.value].sort((a, b) => (sourceOrder.get(a.id) ?? 0) - (sourceOrder.get(b.id) ?? 0) || a.id.localeCompare(b.id))
        return {questions: ordered.flatMap((item, sourceIndex) => item.set.questions.map((question, index) => ({
            ...question, sourceId: item.id, sourceIndex: index, older: item.id !== latestId.value,
            sourceLabel: item.id === latestId.value ? "latest message" : `earlier message ${sourceIndex + 1}`,
        }))).sort((a, b) => compareNumbers(a.number, b.number))}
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
    function save(item: SessionAnswerSet) {
        store.save({...current, messageId: item.id}, {sourceOrder: sourceOrder.get(item.id), sourceText: item.text, answers: item.answers})
    }
    watch(() => JSON.stringify([session().prefix, session().agent, session().session]), key => {
        current = {...session()}
        stateKey = key
        dismissed.clear()
        edited.clear()
        history.read(key).forEach(id => dismissed.add(id))
        sets.value = []
        sourceOrder.clear()
        const drafts = store.list(current)
        for (const draft of drafts) if (draft.sourceOrder !== undefined) sourceOrder.set(draft.messageId, draft.sourceOrder)
        // Legacy drafts have no stored age; transcript order wins where available.
        for (const draft of drafts.filter(draft => !sources().some(source => source.id === draft.messageId))) rememberSource(draft.messageId)
        sources().forEach(source => rememberSource(source.id))
        for (const draft of drafts) {
            const set = parseQuestionSet(draft.sourceText)
            if (!set || !validAnswers(set, draft.answers) || dismissed.has(draft.messageId)) {
                store.discard({...current, messageId: draft.messageId})
                continue
            }
            sets.value.push({id: draft.messageId, text: draft.sourceText, set, answers: draft.answers})
            edited.add(draft.messageId)
        }
    }, {immediate: true, flush: "sync"})
    watch([() => sources().map(source => ({...source})), () => JSON.stringify(session())], () => {
        sources().forEach(source => rememberSource(source.id))
        const lastUser = [...sources()].reverse().find(source => source.kind === 'user')
        if (lastUser) {
            // Stored draft order describes source age, not late-loaded transcript turns.
            const beforeUser = sources().slice(0, sources().findIndex(source => source.id === lastUser.id))
            const superseded = new Set(beforeUser.filter(source => source.kind !== 'user' && parseQuestionSet(source.text)).map(source => source.id))
            if ([...superseded].some(id => !dismissed.has(id))) dismiss([...superseded])
        }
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
                        if (edited.has(item.id) && answer && validAnswers({questions: [question]}, [answer])) answers[index] = {...answer}
                    }
                    item.text = source.text
                    item.set = extended
                    item.answers = answers
                    if (edited.has(item.id)) save(item)
                } else if (!source.text.startsWith(item.text)) {
                    store.discard({...current, messageId: item.id})
                    edited.delete(item.id)
                    sets.value = sets.value.filter(set => set.id !== item.id)
                }
            }
        }
        const latest = latestSource.value
        sets.value = sets.value.filter(item => edited.has(item.id) || item.id === latest?.id)
        if (latest && !dismissed.has(latest.id) && !sets.value.some(set => set.id === latest.id)) {
            const set = parseQuestionSet(latest.text)
            if (set) {
                const item = {...latest, set, answers: initialAnswers(set)}
                sets.value.push(item)
            }
        }
    }, {immediate: true})
    function updateAnswers(answers: Answer[]) {
        const merged = sequence.value
        if (!merged || !validAnswers(merged.set, answers)) return
        for (const item of sets.value) {
            const updated = [...item.answers]
            merged.set.questions.forEach((question, index) => {
                if (question.sourceId === item.id) updated[question.sourceIndex] = {...answers[index]!}
            })
            // Editing one step must not turn untouched newer sources into drafts.
            if (updated.every((answer, index) => answer.value === item.answers[index]!.value && answer.note === item.answers[index]!.note && answer.other === item.answers[index]!.other)) continue
            item.answers = updated
            edited.add(item.id)
            save(item)
        }
    }
    /** Used for both deliberate discard and a send accepted by the shared gate. */
    function dismiss(ids: string[] = sequence.value?.sourceIds ?? []) {
        for (const id of ids) {
            dismissed.add(id)
            edited.delete(id)
            store.discard({...current, messageId: id})
        }
        const retained = history.write(stateKey, [...dismissed])
        dismissed.clear()
        retained.forEach(id => dismissed.add(id))
        sets.value = sets.value.filter(set => !ids.includes(set.id))
        if (ids.length) resolved?.({...current}, ids)
    }
    const contents = (set: QuestionSet, answers?: Answer[]) => JSON.stringify(set.questions.map((question, index) =>
        ({number: question.number, title: question.title, body: question.body,
            options: question.options.map(({letter, text}) => ({letter, text})), recommendation: question.recommendation, answer: answers?.[index]})).sort((a, b) => compareNumbers(a.number, b.number)))
    const sourceContents = (value: AnswerSequence, id: string, includeAnswers = true) => {
        const indices = value.set.questions.flatMap((question, index) => question.sourceId === id ? [index] : [])
        return contents({questions: indices.map(index => value.set.questions[index]!)}, includeAnswers ? indices.map(index => value.answers[index]!) : undefined)
    }
    function snapshotForSend(built: AnswerSequence): AnswerSequence {
        const current = sequence.value
        return {...built, answers: built.answers.map((answer, index) => {
            const question = built.set.questions[index]!
            if (!current?.sourceIds.includes(question.sourceId) || sourceContents(built, question.sourceId, false) !== sourceContents(current, question.sourceId, false)) return {...answer}
            const currentIndex = current.set.questions.findIndex(q => q.sourceId === question.sourceId && q.sourceIndex === question.sourceIndex)
            return {...(current.answers[currentIndex] ?? answer)}
        })}
    }
    /** A send must not dismiss questions added to the same source while it waited. */
    function complete(sent: AnswerSequence) {
        const current = sequence.value
        dismiss(sent.sourceIds.filter(id => {
            if (current?.sourceIds.includes(id)) return sourceContents(sent, id) === sourceContents(current, id)
            // Untouched recommendations can leave the sequence while their send waits.
            const live = sources().find(source => source.id === id)
            const set = live ? parseQuestionSet(live.text) : null
            return !live || !!set && sourceContents(sent, id) === contents(set, initialAnswers(set))
        }))
    }
    return {sequence, hasNewer, updateAnswers, dismiss, snapshotForSend, complete}
}
