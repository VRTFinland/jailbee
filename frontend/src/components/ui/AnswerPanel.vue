<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, onMounted, ref, watch} from "vue"
import Button from "./Button.vue"
import IconButton from "./IconButton.vue"
import Field from "./Field.vue"
import {buildAnswerMessage, initialAnswers} from "../../questions"
import type {Answer, Question} from "../../questions"
import type {AnswerStep} from "../../composables/useAnswerSets"

type PanelQuestion = Question & Partial<AnswerStep>
function stepLabel(item: PanelQuestion) {
    return `Question ${item.number}${item.sourceId ? `, ${item.sourceLabel ?? (item.older ? 'earlier message' : 'latest message')}` : ''}`
}

const props = withDefaults(defineProps<{set: {questions: PanelQuestion[]}; available: boolean; busy?: boolean; answers?: Answer[]; initialOpen?: boolean}>(), {initialOpen: false})
const emit = defineEmits<{send: [text: string]; show: [index: number]; discard: []; "update:answers": [value: Answer[]]}>()
const localAnswers = ref(initialAnswers(props.set))
const answers = computed(() => props.answers ?? localAnswers.value)
function updateAnswer(index: number, key: keyof Answer, value: string) {
    const updated = answers.value.map((answer, i) => i === index ? {...answer, [key]: value} : {...answer})
    localAnswers.value = updated
    emit("update:answers", updated)
}
const step = ref(0)
const confirmingDiscard = ref(false)
const open = ref(props.initialOpen)
const questionKey = (question: PanelQuestion) => `${question.sourceId ?? ''}:${question.number}`
watch(() => props.set.questions.map(questionKey), (keys, previous) => {
    const current = previous[step.value]
    const merging = keys.some(key => previous.includes(key))
    const retained = current === undefined && merging ? keys.length : keys.indexOf(current ?? '')
    const oldAnswers = localAnswers.value
    localAnswers.value = initialAnswers(props.set).map((answer, index) => oldAnswers[previous.indexOf(keys[index]!)] ?? answer)
    confirmingDiscard.value = false
    step.value = retained >= 0 ? retained : 0
    if (!merging) open.value = props.initialOpen
})
const question = computed(() => props.set.questions[step.value])
const noteOpen = ref(false)
const yesOnly = computed(() => !!question.value && !question.value.options.length && question.value.recommendation === 'yes')
const otherSelections = ref<Record<string, boolean>>({})
const isOther = computed(() => question.value ? (otherSelections.value[questionKey(question.value)] ?? answers.value[step.value]?.value !== 'yes') : false)
watch([step, () => props.set.questions], () => {
    noteOpen.value = !!answers.value[step.value]?.note || (yesOnly.value && isOther.value)
}, {immediate: true})
async function confirmDiscard() {
    confirmingDiscard.value = true
    await nextTick()
    content.value?.querySelector<HTMLElement>('[aria-label="Keep answers"]')?.focus()
}
async function toggleNote() {
    noteOpen.value = !noteOpen.value
    if (noteOpen.value) {
        await nextTick()
        content.value?.querySelector<HTMLInputElement>('input[type=text]')?.focus()
    }
}
async function chooseOther() {
    if (question.value) otherSelections.value[questionKey(question.value)] = true
    updateAnswer(step.value, 'value', '')
    noteOpen.value = true
    await nextTick()
    content.value?.querySelector<HTMLInputElement>('input[type=text]')?.focus()
}
const preview = computed(() => buildAnswerMessage(props.set, answers.value))
const root = ref<HTMLElement>()
const content = ref<HTMLElement>()
async function focusAnswer() {
    await nextTick()
    const target = content.value?.querySelector<HTMLElement>('input[type=radio]:checked:not(:disabled)') ?? content.value?.querySelector<HTMLElement>('input[type=radio]:not(:disabled), textarea:not(:disabled), button[aria-label="Send answers"]:not(:disabled)') ?? root.value
    target?.focus()
}
async function openAnswers() { open.value = true; await focusAnswer() }
defineExpose({openAnswers})
const page = ref(0)
const pages = ref(1)
const eink = ref(false)
function measurePages() {
    eink.value = root.value?.closest('[data-profile]')?.getAttribute('data-profile') === 'eink'
    const el = content.value
    if (!el || !eink.value || !el.clientHeight) { pages.value = 1; return }
    pages.value = Math.max(1, Math.ceil(el.scrollHeight / el.clientHeight))
    page.value = Math.min(page.value, pages.value - 1)
}
function turnPage(delta: number) {
    const el = content.value
    if (!el) return
    page.value = Math.max(0, Math.min(pages.value - 1, page.value + delta))
    // A discrete page jump only; wheel/touch scrolling stays disabled in e-ink.
    el.scrollTop = page.value * el.clientHeight
}
watch([step, open, () => props.set], () => {
    page.value = 0
    if (content.value) content.value.scrollTop = 0
    void nextTick(measurePages)
})
watch(preview, () => void nextTick(measurePages))
let resize: ResizeObserver | undefined
let mutation: MutationObserver | undefined
let profileObserver: MutationObserver | undefined
function syncPage() {
    const el = content.value
    if (!el || !eink.value || !el.clientHeight) return
    page.value = el.scrollTop + el.clientHeight >= el.scrollHeight - 1
        ? pages.value - 1 : Math.floor(el.scrollTop / el.clientHeight)
}
function answerKey(event: KeyboardEvent) {
    if (!open.value || event.defaultPrevented || event.isComposing || event.keyCode === 229 || event.ctrlKey || event.altKey || event.metaKey) return
    if (confirmingDiscard.value) {
        if (event.key === 'Escape') {
            event.preventDefault()
            confirmingDiscard.value = false
            void focusAnswer()
        }
        return
    }
    const target = event.target as HTMLElement
    const textField = target.matches('textarea, input:not([type=radio]), select, [contenteditable=true]')
    if (event.key === 'Escape') {
        event.preventDefault()
        if (textField && question.value && target.tagName !== 'TEXTAREA') void focusAnswer()
        else if (textField && question.value && (question.value.options.length || question.value.recommendation === 'yes')) void focusAnswer()
        else if (textField) root.value?.focus()
        else { open.value = false; void nextTick(() => root.value?.querySelector<HTMLElement>('[aria-label="Expand answers"]')?.focus()) }
        return
    }
    if (event.key === 'Enter') {
        if (target.closest('button') && target.getAttribute('aria-label') !== 'Send answers') return
        if (textField && event.shiftKey && target.tagName === 'TEXTAREA') return
        event.preventDefault()
        if (props.busy) return
        if (event.shiftKey) step.value = Math.max(0, step.value - 1)
        else if (question.value) step.value++
        else if (props.available && answers.value.every(answer => answer.value.trim())) emit('send', preview.value)
        void focusAnswer()
        return
    }
    if (textField || !question.value || props.busy || event.shiftKey) return
    const radios = Array.from(content.value?.querySelectorAll<HTMLInputElement>('input[type=radio]:not(:disabled)') ?? [])
    let radio: HTMLInputElement | undefined
    if (['ArrowUp', 'ArrowLeft', 'ArrowDown', 'ArrowRight'].includes(event.key)) {
        const index = radios.findIndex(item => item.checked)
        const delta = ['ArrowUp', 'ArrowLeft'].includes(event.key) ? -1 : 1
        radio = radios[(index + delta + radios.length) % radios.length]
    } else if (!(eink.value && ['n', 'm'].includes(event.key.toLowerCase()))) {
        const key = event.key.toLowerCase()
        radio = radios.find(item => item.value === key || (key === 'y' && item.value === 'yes'))
    }
    if (radio) { event.preventDefault(); if (radio.value === 'other' && yesOnly.value) void chooseOther(); else { if (yesOnly.value && question.value) otherSelections.value[questionKey(question.value)] = false; updateAnswer(step.value, 'value', radio.value); radio.focus() } }
}
function pageKey(event: KeyboardEvent) {
    if (!eink.value || !['PageUp', 'PageDown'].includes(event.key)) return
    event.preventDefault()
    event.stopPropagation()
    turnPage(event.key === 'PageDown' ? 1 : -1)
}
onMounted(() => {
    if (typeof ResizeObserver !== 'undefined') {
        resize = new ResizeObserver(measurePages)
        if (root.value) resize.observe(root.value)
    }
    if (typeof MutationObserver !== 'undefined' && root.value) {
        mutation = new MutationObserver(() => void nextTick(measurePages))
        mutation.observe(root.value, {childList: true, subtree: true})
        profileObserver = new MutationObserver(() => void nextTick(measurePages))
        for (let parent = root.value.parentElement; parent; parent = parent.parentElement) {
            profileObserver.observe(parent, {attributes: true, attributeFilter: ['data-profile']})
        }
    }
    measurePages()
})
onBeforeUnmount(() => { resize?.disconnect(); mutation?.disconnect(); profileObserver?.disconnect() })
</script>

<template>
    <aside ref="root" class="answer-panel" aria-label="Answer questions" tabindex="-1" @keydown="pageKey($event); answerKey($event)">
        <header class="panel-header">
            <span class="question-title" :title="question ? `Q${question.number} · ${question.title} — ${question.body}` : 'Summary'">{{ question ? `Q${question.number} · ${question.title} — ${question.body}` : 'Summary' }}</span>
            <nav class="steps" aria-label="Answer steps">
                <button v-for="(item, index) in set.questions" :key="`${item.sourceId ?? ''}:${item.number}`" type="button" :aria-label="stepLabel(item)" :title="stepLabel(item)" :aria-current="step === index ? 'step' : undefined" @click="step = index"><span class="dot" aria-hidden="true" /><span v-if="item.sourceId" class="step-source">Q{{ item.number }}<template v-if="item.older"> · Older</template></span></button>
                <button type="button" aria-label="Summary" :aria-current="step === set.questions.length ? 'step' : undefined" @click="step = set.questions.length"><span class="dot" aria-hidden="true" /></button>
            </nav>
            <IconButton :icon="open ? 'collapse-content' : 'expand-content'" :label="open ? 'Fold answers' : 'Expand answers'" :aria-expanded="open" @click="open ? open = false : openAnswers()" />
        </header>
        <div v-if="open" ref="content" class="panel-content" @scroll="syncPage" @focusin="nextTick(syncPage)">
            <slot name="sets" />
            <template v-if="question">
                <fieldset v-if="question.options.length || question.recommendation === 'yes'">
                    <legend>Answer</legend>
                    <label v-if="question.recommendation === 'yes'" class="option"><input :checked="!isOther" type="radio" value="yes" :disabled="busy" :name="`answer-${question.number}`" @change="otherSelections[questionKey(question)] = false; updateAnswer(step, 'value', 'yes')"> <span>Yes <strong>(recommended)</strong></span></label>
                    <label v-if="yesOnly" class="option"><input :checked="isOther" type="radio" value="other" :disabled="busy" :name="`answer-${question.number}`" @change="chooseOther"> <span>Other</span></label>
                    <label v-for="option in question.options" :key="option.letter" class="option">
                        <input :checked="answers[step].value === option.letter" type="radio" :value="option.letter" :disabled="busy" :name="`answer-${question.number}`" @change="updateAnswer(step, 'value', option.letter)">
                        <span>{{ option.letter }}) {{ option.text }} <strong v-if="question.recommendation === option.letter">Recommendation</strong></span>
                    </label>
                </fieldset>
                <Field v-if="!question.options.length && !yesOnly" :model-value="answers[step].value" label="Answer" multiline placeholder="Enter for next step; Shift+Enter for a new line" enterkeyhint="next" :disabled="busy" @update:model-value="updateAnswer(step, 'value', $event)" />
                <Field v-if="noteOpen" :model-value="yesOnly && isOther ? answers[step].value : answers[step].note" :label="yesOnly && isOther ? 'Other answer' : 'Optional note'" :disabled="busy" @update:model-value="updateAnswer(step, yesOnly && isOther ? 'value' : 'note', $event)" />
            </template>
            <template v-else>
                <h2>Summary</h2>
                <button v-for="(item, index) in set.questions" :key="questionKey(item)" type="button" class="summary-row" @click="step = index">
                    Q{{ item.number }}: {{ answers[index].value || 'Unanswered' }}<template v-if="answers[index].value.trim() && item.recommendation"> — {{ answers[index].value === item.recommendation ? 'Recommendation' : 'Changed' }}</template>
                </button>
                <h3>Message preview</h3><pre>{{ preview }}</pre>
            </template>
            <footer>
                <template v-if="confirmingDiscard">
                    <Button variant="text" aria-label="Keep answers" @click="confirmingDiscard = false">Keep answers</Button>
                    <Button variant="danger" aria-label="Confirm discard answers" :disabled="busy" @click="confirmingDiscard = false; emit('discard')">Confirm discard answers</Button>
                </template>
                <IconButton v-else icon="close" label="Discard answers" :disabled="busy" @click="confirmDiscard()" />
                <template v-if="!confirmingDiscard">
                    <IconButton v-if="question" icon="edit-square" label="Optional note" :aria-pressed="noteOpen" :variant="(answers[step].note || (yesOnly && isOther && answers[step].value)) ? 'tonal' : 'text'" @click="toggleNote()" />
                    <IconButton v-if="question" icon="jump" label="Show in conversation" @click="emit('show', step)" />
                    <IconButton icon="back" label="Previous (Shift+Enter)" :disabled="step === 0 || busy" @click="step--; focusAnswer()" />
                    <IconButton v-if="question" icon="forward" variant="tonal" label="Next (Enter)" :disabled="busy" @click="step++; focusAnswer()" />
                    <Button v-else variant="primary" aria-label="Send answers" :disabled="!available || busy || answers.some(answer => !answer.value.trim())" @click="emit('send', preview)">Send</Button>
                </template>
            </footer>
        </div>
        <nav v-if="open && eink && pages > 1" class="answer-pages" aria-label="Answer pages">
            <Button variant="text" aria-label="Previous answer page" :disabled="page === 0" @click="turnPage(-1)">Previous</Button>
            <span>{{ page + 1 }} / {{ pages }}</span>
            <Button variant="text" aria-label="Next answer page" :disabled="page >= pages - 1" @click="turnPage(1)">Next</Button>
        </nav>
    </aside>
</template>

<style scoped>
.answer-panel { display: flex; flex-direction: column; background: var(--md-surface-container-low); color: var(--md-on-surface); border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-medium); overflow: hidden; min-height: 0; }
.panel-header, footer, .steps { display: flex; align-items: center; gap: var(--md-space-8); }
.panel-header { flex: none; padding: var(--md-space-8); }
.panel-header > strong { margin-right: auto; }
.question-title { flex: 1; min-width: var(--md-space-32); overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.steps { flex: 0 1 auto; min-width: var(--md-target-min); max-width: calc(var(--md-target-min) * 3); overflow-x: auto; gap: 0; }
.steps button { flex: none; }
.steps button:has(.step-source) { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: var(--md-space-4); }
.step-source { white-space: nowrap; font-size: var(--md-type-label-small-size); }
.steps button { min-width: var(--md-target-min); min-height: var(--md-target-min); padding: var(--md-space-4); }
.option input { accent-color: var(--md-primary); }
.option strong { display: inline-block; padding: 0 var(--md-space-8); border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-small); font-size: var(--md-type-label-small-size); }
.option span { overflow-wrap: anywhere; }
[data-profile="eink"] .answer-panel { border-color: var(--md-on-surface); }
.panel-content { overflow: auto; padding: var(--md-space-16); max-height: var(--md-layout-answer-max); min-height: 0; }
[data-profile="eink"] .panel-content { overflow: hidden; }
.answer-pages { flex: none; display: flex; justify-content: space-between; align-items: center; padding: var(--md-space-4); }
.steps button, .summary-row { min-height: var(--md-target-min); color: var(--md-on-surface); background: var(--md-surface-container-high); border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-small); padding: var(--md-space-8); cursor: pointer; }
.steps button { border: 0; background: transparent; }
.dot { display: block; width: var(--md-space-8); height: var(--md-space-8); border-radius: var(--md-shape-full); background: var(--md-outline); }
.steps [aria-current] .dot { background: var(--md-primary); outline: 1px solid var(--md-primary); outline-offset: var(--md-space-4); }
.option, .summary-row { display: flex; width: 100%; gap: var(--md-space-8); padding: var(--md-space-12); margin-bottom: var(--md-space-8); min-height: var(--md-target-row); border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-small); }
fieldset { border: 0; padding: 0; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; font-family: var(--md-font-mono); }
footer { justify-content: space-between; margin-top: var(--md-space-16); }
</style>
