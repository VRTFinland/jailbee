import {computed, ref, watch} from "vue"
import {createAnswerDraftStore, createCompletionHistory, type DraftSession} from "../answerDrafts"
import {initialAnswers, parseQuestionSet, type Answer, type Question, type QuestionSet} from "../questions"

export interface AnswerSource {id: string; text: string}
export interface AnswerStep extends Question {sourceId: string; sourceIndex: number; older: boolean}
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
export function useAnswerSets(session: () => DraftSession, sources: () => AnswerSource[]) {
    const store = createAnswerDraftStore()
    const history = createCompletionHistory()
    const sets = ref<SessionAnswerSet[]>([])
    const dismissed = new Set<string>()
    const edited = new Set<string>()
    let current = session()
    let stateKey = ""
    const latestId = computed(() => sources().at(-1)?.id ?? null)
    const mergedSet = computed(() => ({questions: sets.value.flatMap(item => item.set.questions.map((question, index) => ({
        ...question, sourceId: item.id, sourceIndex: index, older: item.id !== latestId.value,
    }))).sort((a, b) => a.number - b.number)}))
    const sequence = computed<AnswerSequence | null>(() => mergedSet.value.questions.length ? {
        set: mergedSet.value,
        answers: mergedSet.value.questions.map(question => sets.value.find(item => item.id === question.sourceId)!.answers[question.sourceIndex]!),
        sourceIds: sets.value.map(item => item.id),
    } : null)
    const hasNewer = computed(() => sequence.value?.set.questions.some(question => question.older) ?? false)
    function save(item: SessionAnswerSet) {
        store.save({...current, messageId: item.id}, {sourceText: item.text, answers: item.answers})
    }
    watch(() => JSON.stringify([session().prefix, session().agent, session().session]), key => {
        current = {...session()}
        stateKey = key
        dismissed.clear()
        edited.clear()
        history.read(key).forEach(id => dismissed.add(id))
        sets.value = []
        for (const draft of store.list(current)) {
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
        const latest = sources().at(-1)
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
            if (updated.every((answer, index) => answer.value === item.answers[index]!.value && answer.note === item.answers[index]!.note)) continue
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
    }
    /** A send must not dismiss questions added to the same source while it waited. */
    function complete(sent: AnswerSequence) {
        const current = sequence.value
        if (!current) return
        const contents = (value: AnswerSequence, id: string) => JSON.stringify(value.set.questions.flatMap((question, index) =>
            question.sourceId === id ? [{number: question.number, title: question.title, body: question.body,
                options: question.options, recommendation: question.recommendation, answer: value.answers[index]}] : []))
        dismiss(sent.sourceIds.filter(id => contents(sent, id) === contents(current, id)))
    }
    return {sequence, hasNewer, updateAnswers, dismiss, complete}
}
