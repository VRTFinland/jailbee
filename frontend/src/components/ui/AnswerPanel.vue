<script setup lang="ts">
import {computed, nextTick, ref, watch} from "vue"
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

const props = withDefaults(defineProps<{set: {questions: PanelQuestion[]}; available: boolean; busy?: boolean; answers?: Answer[]; initialOpen?: boolean; visible?: boolean}>(), {initialOpen: false, visible: true})
const emit = defineEmits<{send: [text: string]; show: [index: number]; discard: []; "write-message": []; "update:answers": [value: Answer[]]}>()
const localAnswers = ref(initialAnswers(props.set))
const answers = computed(() => props.answers ?? localAnswers.value)
function updateAnswer(index: number, key: 'value' | 'note', value: string, other?: boolean) {
    const updated = answers.value.map((answer, i) => i === index ? {...answer, [key]: value, ...(other === undefined ? {} : {other})} : {...answer})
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
    const retained = keys.indexOf(current ?? '')
    const oldAnswers = localAnswers.value
    localAnswers.value = initialAnswers(props.set).map((answer, index) => oldAnswers[previous.indexOf(keys[index]!)] ?? answer)
    confirmingDiscard.value = false
    step.value = retained >= 0 ? retained : 0
    if (!merging) open.value = props.initialOpen
})
const question = computed(() => props.set.questions[step.value])
function selectStep(index: number) {
    step.value = index
    if (open.value && props.visible && question.value) emit('show', index)
}
const noteOpen = ref(false)
const yesOnly = computed(() => !!question.value && !question.value.options.length && question.value.recommendation === 'yes')
const isOther = computed(() => answers.value[step.value]?.other ?? (answers.value[step.value]?.value !== 'yes'))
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
    updateAnswer(step.value, 'value', '', true)
    noteOpen.value = true
    await nextTick()
    content.value?.querySelector<HTMLInputElement>('input[type=text]')?.focus()
}
const preview = computed(() => buildAnswerMessage(props.set, answers.value))
const root = ref<HTMLElement>()
const content = ref<HTMLElement>()
async function focusAnswer() {
    await nextTick()
    const target = content.value?.querySelector<HTMLElement>('input[type=radio]:checked:not(:disabled)') ?? content.value?.querySelector<HTMLElement>('input[type=radio]:not(:disabled), textarea:not(:disabled)') ?? root.value
    target?.focus()
}
async function openAnswers() { open.value = true; selectStep(step.value); await focusAnswer() }
defineExpose({openAnswers})
const eink = computed(() => root.value?.closest('[data-profile]')?.getAttribute('data-profile') === 'eink')
const unanswered = computed(() => answers.value.findIndex(answer => !answer.value.trim()))
const lastStep = computed(() => step.value === props.set.questions.length - 1)
const nextReason = computed(() => props.busy ? 'Waiting for delivery' : !lastStep.value ? '' :
    !props.available ? 'Messaging is unavailable' : unanswered.value === step.value ? 'Answer this question first' : '')
const nextLabel = computed(() => nextReason.value ? `Next (Enter): ${nextReason.value}` : 'Next (Enter)')
function next() {
    if (nextReason.value) return
    if (!lastStep.value) selectStep(step.value + 1)
    else if (unanswered.value >= 0) selectStep(unanswered.value)
    else emit('send', preview.value)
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
        if (target.closest('button')) return
        if (textField && event.shiftKey && target.tagName === 'TEXTAREA') return
        event.preventDefault()
        if (props.busy) return
        if (event.shiftKey) selectStep(Math.max(0, step.value - 1))
        else next()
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
    if (radio) { event.preventDefault(); if (radio.value === 'other' && yesOnly.value) void chooseOther(); else { updateAnswer(step.value, 'value', radio.value, yesOnly.value ? false : undefined); radio.focus() } }
}
</script>

<template>
    <aside ref="root" class="answer-panel" aria-label="Answer questions" tabindex="-1" @keydown="answerKey($event)">
        <header class="panel-header">
            <span class="question-title" :title="question ? `Q${question.number} · ${question.title} — ${question.body}` : ''">{{ question ? `Q${question.number} · ${question.title} — ${question.body}` : '' }}</span>
            <nav class="steps" aria-label="Answer steps">
                <button v-for="(item, index) in set.questions" :key="`${item.sourceId ?? ''}:${item.number}`" type="button" :aria-label="stepLabel(item)" :title="stepLabel(item)" :aria-current="step === index ? 'step' : undefined" @click="selectStep(index)"><span class="dot" aria-hidden="true" /><span v-if="item.sourceId" class="step-source">Q{{ item.number }}<template v-if="item.older"> · Older</template></span></button>
            </nav>
            <IconButton target="phone-row" icon="edit-square" label="Write message" @click="emit('write-message')" />
            <slot name="header" />
            <IconButton target="phone-row" :icon="open ? 'collapse-content' : 'expand-content'" :label="open ? 'Fold answers' : 'Expand answers'" :aria-expanded="open" @click="open ? open = false : openAnswers()" />
        </header>
        <div v-if="open" ref="content" class="panel-content">
            <slot name="sets" />
            <template v-if="question">
                <fieldset v-if="question.options.length || question.recommendation === 'yes'">
                    <legend>Answer</legend>
                    <label v-if="question.recommendation === 'yes'" class="option"><input :checked="!isOther" type="radio" value="yes" :disabled="busy" :name="`answer-${question.number}`" @change="updateAnswer(step, 'value', 'yes', false)"> <span>Yes <strong>(recommended)</strong></span></label>
                    <label v-if="yesOnly" class="option"><input :checked="isOther" type="radio" value="other" :disabled="busy" :name="`answer-${question.number}`" @change="chooseOther"> <span>Other</span></label>
                    <label v-for="option in question.options" :key="option.letter" class="option">
                        <input :checked="answers[step].value === option.letter" type="radio" :value="option.letter" :disabled="busy" :name="`answer-${question.number}`" @change="updateAnswer(step, 'value', option.letter)">
                        <span>{{ option.letter }}) {{ option.text }} <strong v-if="question.recommendation === option.letter">Recommendation</strong></span>
                    </label>
                </fieldset>
                <Field v-if="!question.options.length && !yesOnly" :model-value="answers[step].value" label="Answer" multiline placeholder="Enter for next step; Shift+Enter for a new line" enterkeyhint="next" :disabled="busy" @update:model-value="updateAnswer(step, 'value', $event)" />
                <Field v-if="noteOpen" :model-value="yesOnly && isOther ? answers[step].value : answers[step].note" :label="yesOnly && isOther ? 'Other answer' : 'Optional note'" :disabled="busy" @update:model-value="updateAnswer(step, yesOnly && isOther ? 'value' : 'note', $event)" />
            </template>
            <footer>
                <template v-if="confirmingDiscard">
                    <Button variant="text" aria-label="Keep answers" @click="confirmingDiscard = false">Keep answers</Button>
                    <Button variant="danger" aria-label="Confirm discard answers" :disabled="busy" @click="confirmingDiscard = false; emit('discard')">Confirm discard answers</Button>
                </template>
                <IconButton target="phone-row" v-else icon="close" label="Discard answers" :disabled="busy" @click="confirmDiscard()" />
                <template v-if="!confirmingDiscard">
                    <IconButton target="phone-row" v-if="question" icon="chat" label="Optional note" :aria-pressed="noteOpen" :variant="(answers[step].note || (yesOnly && isOther && answers[step].value)) ? 'tonal' : 'text'" @click="toggleNote()" />
                    <IconButton target="phone-row" v-if="question" icon="jump" label="Show in conversation" @click="emit('show', step)" />
                    <IconButton target="phone-row" icon="back" label="Previous (Shift+Enter)" :disabled="step === 0 || busy" @click="selectStep(step - 1); focusAnswer()" />
                    <IconButton target="phone-row" v-if="question" icon="forward" variant="tonal" :label="nextLabel" :disabled="!!nextReason" @click="next(); focusAnswer()" />
                </template>
            </footer>
        </div>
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
.steps button { min-height: var(--md-target-min); color: var(--md-on-surface); background: var(--md-surface-container-high); border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-small); padding: var(--md-space-8); cursor: pointer; }
.steps button { border: 0; background: transparent; }
.dot { display: block; width: var(--md-space-8); height: var(--md-space-8); border-radius: var(--md-shape-full); background: var(--md-outline); }
.steps [aria-current] .dot { background: var(--md-primary); outline: 1px solid var(--md-primary); outline-offset: var(--md-space-4); }
.option { display: flex; width: 100%; gap: var(--md-space-8); padding: var(--md-space-12); margin-bottom: var(--md-space-8); min-height: var(--md-target-row); border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-small); }
fieldset { border: 0; padding: 0; }
footer { justify-content: space-between; margin-top: var(--md-space-16); }
@media (width < 600px) {
    .panel-header { padding-inline: var(--md-space-4); gap: var(--md-space-4); }
    .panel-content { padding-inline: var(--md-space-4); }
    footer { gap: var(--md-space-4); }
    .steps { min-width: var(--md-target-row); max-width: calc(var(--md-target-row) * 3); }
    .steps button { min-width: var(--md-target-row); min-height: var(--md-target-row); }
}
</style>
