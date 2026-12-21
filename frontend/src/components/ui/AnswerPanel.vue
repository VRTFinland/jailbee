<script lang="ts">
// Counts panel instances across every app on the page (useId is per app).
let panelInstances = 0
</script>

<script setup lang="ts">
import {computed, inject, nextTick, onUnmounted, ref, watch} from "vue"
import {ANNOUNCEMENT} from '../../announcement'
import Button from "./Button.vue"
import SendControl from "./SendControl.vue"
import IconButton from "./IconButton.vue"
import Field from "./Field.vue"
import {focusUnlessCoarseText} from "./focus"
import {buildAnswerMessage, initialAnswers} from "../../questions"
import {usePhoneWidth} from "../../composables/usePhoneWidth"
import type {Answer, Question} from "../../questions"
import type {AnswerStep} from "../../composables/useAnswerSets"

type PanelQuestion = Question & Partial<AnswerStep>

// `openQuestion` (`sourceId:number`) is the open step shared with other devices.
const props = withDefaults(defineProps<{set: {questions: PanelQuestion[]}; available: boolean; displayedAvailable?: boolean; busy?: boolean; busyLabel?: string; error?: string; answers?: Answer[]; visible?: boolean; embedded?: boolean; openQuestion?: string | null; previewText?: string; partialWarning?: string; partialArmed?: boolean; sendDisabled?: boolean; sendDisabledReason?: string; attachments?: File[]}>(), {visible: true, openQuestion: null, displayedAvailable: undefined})
const emit = defineEmits<{send: [text: string]; blocked: []; disarm: []; show: [index: number]; choose: [index: number, value: string]; handled: [index: number]; discard: []; "write-message": []; "update:answers": [value: Answer[]]; "update:openQuestion": [key: string]}>()
const announcement = inject(ANNOUNCEMENT, null)
const armed = ref(false)
let armTimer: ReturnType<typeof setTimeout> | undefined
function disarm() {
    armed.value = false
    clearTimeout(armTimer)
    armTimer = undefined
}
onUnmounted(disarm)
watch([() => props.visible, () => props.available, () => props.busy], ([visible, available, busy]) => {
    if (!visible || !available || busy) disarm()
}, {flush: 'sync'})
const localAnswers = ref(initialAnswers(props.set))
const answers = computed(() => props.answers ?? localAnswers.value)
watch([() => JSON.stringify(answers.value), () => props.previewText, () => props.sendDisabled, () => props.attachments], disarm, {flush: 'sync'})
function choose(value: string) {
    updateAnswer(step.value, 'value', value, false)
    emit('choose', step.value, value)
    emit('handled', step.value)
}
function updateAnswer(index: number, key: 'value' | 'note', value: string, other?: boolean) {
    if (answers.value[index]?.[key] !== value || (other !== undefined && answers.value[index]?.other !== other)) disarm()
    const updated = answers.value.map((answer, i) => i === index ? {...answer, [key]: value, ...(other === undefined ? {} : {other})} : {...answer})
    localAnswers.value = updated
    emit("update:answers", updated)
}
const questionKey = (question: PanelQuestion) => `${question.sourceId ?? ''}:${question.number}`
const sharedStep = () => props.openQuestion === null ? -1 : props.set.questions.findIndex(question => questionKey(question) === props.openQuestion)
const step = ref(Math.max(0, sharedStep()))
// Keep the post-send destination until local navigation, hiding, or completion
// removes it. Shared drafts arriving during re-entry must not move this view.
let keepFirstOnReentry = false
watch(() => props.visible, visible => { if (!visible) keepFirstOnReentry = false })
const phone = usePhoneWidth()
// One radio group per panel instance: two panels on a page (the gallery, a
// second device view) must not uncheck each other's answers.
const radioGroup = `answer-${++panelInstances}`
const radioName = (question: Question) => `${radioGroup}-${question.number}`
const confirmingDiscard = ref(false)
// A getter returning a fresh array fires on every set rebuild (rendered Markdown
// arriving, for one); only a real change of questions may reset the step or a
// pending discard confirmation.
watch(() => props.set.questions.map(questionKey), (keys, previous) => {
    if (keys.length === previous.length && keys.every((key, index) => key === previous[index])) return
    const current = previous[step.value]
    const retained = keys.indexOf(current ?? '')
    const oldAnswers = localAnswers.value
    localAnswers.value = initialAnswers(props.set).map((answer, index) => oldAnswers[previous.indexOf(keys[index]!)] ?? answer)
    confirmingDiscard.value = false
    disarm()
    if (keepFirstOnReentry && retained >= 0) { step.value = retained; return }
    keepFirstOnReentry = false
    const shared = sharedStep()
    step.value = shared >= 0 ? shared : retained >= 0 ? retained : 0
})
// Another device opened a question: follow it, without placing the conversation (view-local).
watch(() => props.openQuestion, () => {
    if (keepFirstOnReentry) return
    const shared = sharedStep()
    if (shared >= 0 && shared !== step.value) { disarm(); step.value = shared }
})
const question = computed(() => props.set.questions[step.value])
const sourceSuffix = computed(() => {
    const current = question.value
    if (!current?.sourceLabel) return ""
    const duplicate = props.set.questions.filter(item => item.number === current.number).length > 1
    return current.older || duplicate ? ` · ${current.sourceLabel}` : ""
})
function selectStep(index: number, place = true) {
    keepFirstOnReentry = false
    const moved = index !== step.value
    if (moved) disarm()
    step.value = index
    if (moved && question.value) emit('update:openQuestion', questionKey(question.value))
    if (place && props.visible && question.value) emit('show', index)
}
const noteOpen = ref(false)
const yesOnly = computed(() => !!question.value && !question.value.options.length && question.value.recommendation === 'yes')
// "Other" ends every lettered and yes-only question: a text field whose text is the answer.
const isOther = computed(() => yesOnly.value ? (answers.value[step.value]?.other ?? (answers.value[step.value]?.value !== 'yes')) : answers.value[step.value]?.other === true)
const hasOptions = computed(() => !!question.value && (question.value.options.length > 0 || yesOnly.value))
const inline = computed(() => hasOptions.value)
const answered = (index: number) => !!answers.value[index]?.value.trim()
const answeredCount = computed(() => props.set.questions.filter((_, index) => answered(index)).length)
// Keyed by question identity, not the array: set rebuilds must not collapse an open note.
watch([step, () => props.set.questions.map(questionKey).join('\n')], () => {
    noteOpen.value = !!answers.value[step.value]?.note || isOther.value
}, {immediate: true})
async function confirmDiscard() {
    confirmingDiscard.value = true
    await nextTick()
    root.value?.querySelector<HTMLElement>('[aria-label="Keep answers"]')?.focus()
}
async function toggleNote() {
    noteOpen.value = !noteOpen.value
    if (noteOpen.value) {
        await nextTick()
        focusUnlessCoarseText(content.value?.querySelector<HTMLTextAreaElement>('textarea[data-answer-note]'))
    }
}
async function chooseOther() {
    updateAnswer(step.value, 'value', '', true)
    emit('choose', step.value, '')
    noteOpen.value = true
    await nextTick()
    focusUnlessCoarseText(content.value?.querySelector<HTMLTextAreaElement>('textarea[data-answer-note]'))
}
const preview = computed(() => buildAnswerMessage(props.set, answers.value))
const previewOpen = ref(false)
const previewRegion = ref<HTMLElement>()
async function togglePreview() {
    previewOpen.value = !previewOpen.value
    if (previewOpen.value) {
        await nextTick()
        previewRegion.value?.scrollIntoView?.({block: 'nearest'})
    }
}
const root = ref<HTMLElement>()
const content = ref<HTMLElement>()
async function focusAnswer() {
    await nextTick()
    const target = content.value?.querySelector<HTMLElement>('input[type=radio]:checked:not(:disabled)') ?? content.value?.querySelector<HTMLElement>('input[type=radio]:not(:disabled), textarea:not(:disabled)') ?? root.value
    focusUnlessCoarseText(target)
}
async function openAnswers() { selectStep(step.value); await focusAnswer() }
function chooseAt(index: number, value: string) {
    if (!props.visible || props.busy || !props.set.questions[index]?.options.some(option => option.letter === value)) return
    selectStep(index, false)
    choose(value)
}
function selectFirst() {
    selectStep(0, false)
    keepFirstOnReentry = true
}
const sendControl = ref<InstanceType<typeof SendControl> | null>(null)
defineExpose({openAnswers, focusAnswer, currentStep: () => step.value, chooseAt, selectFirst, showSendReason: () => sendControl.value?.showReason()})
const eink = computed(() => root.value?.closest('[data-profile]')?.getAttribute('data-profile') === 'eink')
const unanswered = computed(() => answers.value.findIndex(answer => !answer.value.trim()))
const lastStep = computed(() => step.value === props.set.questions.length - 1)
const nextReason = computed(() => props.busy ? 'Waiting for delivery' : !lastStep.value ? '' :
    !(props.displayedAvailable ?? props.available) ? 'Messaging is unavailable' : props.sendDisabledReason || (unanswered.value === step.value ? 'Answer this question first' : ''))
const blockedNext = computed(() => !!nextReason.value && !(lastStep.value && props.partialWarning && nextReason.value === 'Answer this question first'))
const nextLabel = computed(() => {
    if (props.busy && lastStep.value) return `Send answers: ${props.busyLabel || 'Sending…'}`
    const label = armed.value ? 'Press Enter again to send' : lastStep.value ? 'Send (Enter)' : 'Next (Enter)'
    return nextReason.value && !props.error ? `${label}: ${nextReason.value}` : label
})
function next(confirmed = false) {
    if (lastStep.value && !props.available) { emit('blocked'); return }
    if (lastStep.value && props.sendDisabled) return
    if (blockedNext.value) return
    emit('handled', step.value)
    if (!lastStep.value) selectStep(step.value + 1)
    else if (props.partialWarning) emit('send', preview.value)
    else if (unanswered.value >= 0) selectStep(unanswered.value)
    else if (!armed.value && !confirmed) {
        armed.value = true
        if (announcement) announcement.value = {text: 'Press Enter again to send'}
        armTimer = setTimeout(disarm, 5000)
    } else {
        disarm()
        emit('send', preview.value)
    }
}
function answerKey(event: KeyboardEvent) {
    if (event.defaultPrevented || event.isComposing || event.keyCode === 229 || event.ctrlKey || event.altKey || event.metaKey) return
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
        if (armed.value || props.partialArmed) { disarm(); emit('disarm'); return }
        emit('disarm')
        if (textField && question.value && (target.tagName !== 'TEXTAREA' || target.hasAttribute('data-answer-note'))) void focusAnswer()
        else if (textField && question.value && (question.value.options.length || question.value.recommendation === 'yes')) void focusAnswer()
        else if (textField) root.value?.focus()
        else root.value?.querySelector<HTMLElement>('[aria-label="Hide composer"]')?.click()
        return
    }
    if (event.key === 'Enter') {
        if (textField && event.shiftKey && target.tagName === 'TEXTAREA') return
        if (event.repeat) { event.preventDefault(); return }
        if (target.closest('button')) return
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
    if (radio) { event.preventDefault(); if (radio.value === 'other') void chooseOther(); else { choose(radio.value); radio.focus() } }
}
</script>

<template>
    <aside ref="root" class="answer-panel" :class="{embedded}" aria-label="Answer questions" tabindex="-1" @keydown="answerKey($event)">
        <header class="panel-header">
            <button v-if="question" type="button" class="question-title ui-focus-ring" :aria-label="`Show Q${question.number} in conversation${sourceSuffix}`" :title="`Q${question.number}${sourceSuffix} - ${question.title}`" @click="emit('show', step)">Q{{ question.number }} - <strong>{{ question.title }}</strong></button>
            <span v-if="question" class="progress" role="img" :aria-label="`Question ${step + 1} of ${set.questions.length}, ${answeredCount} answered`">· {{ step + 1 }}/{{ set.questions.length }}</span>
            <div v-if="question && !phone && set.questions.length > 1" class="dots" role="group" aria-label="Questions">
                <button v-for="(item, index) in set.questions" :key="questionKey(item)" type="button" class="dot ui-focus-ring" :class="{answered: answered(index), current: index === step}" :aria-label="`Q${item.number}${answered(index) ? ' answered' : ' unanswered'}`" :aria-current="index === step ? 'step' : undefined" :title="`Q${item.number} · ${item.title}`" @click="selectStep(index)"><span /></button>
            </div>
            <IconButton target="phone-row" icon="edit-square" label="Write message" @click="emit('write-message')" />
            <slot name="header" />
        </header>
        <div ref="content" class="panel-content">
            <slot name="sets" />
            <template v-if="question">
                <fieldset v-if="hasOptions" :class="{inline}" aria-label="Answer">
                    <label v-if="question.recommendation === 'yes'" class="option"><input :checked="answers[step].value === 'yes' && !isOther" type="radio" value="yes" :disabled="busy" :name="radioName(question)" @click="choose('yes')" @change="choose('yes')"> <span class="recommended">yes</span></label>
                    <label v-for="option in question.options" :key="option.letter" class="option">
                        <input :checked="answers[step].value === option.letter" type="radio" :value="option.letter" :aria-label="`${option.letter}) ${option.text}${question.recommendation === option.letter ? ' Recommendation' : ''}`" :disabled="busy" :name="radioName(question)" @click="choose(option.letter)" @change="choose(option.letter)">
                        <span :class="{recommended: question.recommendation === option.letter}">{{ option.letter }}</span>
                    </label>
                    <label class="option"><input :checked="isOther" type="radio" value="other" :disabled="busy" :name="radioName(question)" @change="chooseOther"> <span>Other</span></label>
                </fieldset>
                <Field v-if="!question.options.length && !yesOnly" :model-value="answers[step].value" label="Answer" hide-label multiline placeholder="Type your answer…" enterkeyhint="next" :disabled="busy" @update:model-value="updateAnswer(step, 'value', $event)" />
                <Field v-if="noteOpen" multiline auto-grow data-answer-note :model-value="isOther ? answers[step].value : answers[step].note" :label="isOther ? 'Other answer' : 'Optional note'" :placeholder="isOther && question.options.length ? 'Free text; a lone letter counts as that option' : undefined" :disabled="busy" @update:model-value="updateAnswer(step, isOther ? 'value' : 'note', $event)" />
            </template>
            <div v-if="previewOpen" ref="previewRegion" class="send-preview" role="region" aria-label="Outgoing message preview">
                <div class="preview-title">Outgoing message preview</div>
                <pre>{{ previewText ?? preview }}</pre>
                <ul v-if="attachments?.length" aria-label="Attachments"><li v-for="(file, index) in attachments" :key="index">{{ file.name }} ({{ file.size }} bytes)</li></ul>
            </div>
        </div>
            <footer>
                <template v-if="confirmingDiscard">
                    <Button variant="text" aria-label="Keep answers" @click="confirmingDiscard = false">Keep answers</Button>
                    <Button variant="danger" aria-label="Confirm discard answers" :disabled="busy" @click="confirmingDiscard = false; emit('discard')">Confirm discard answers</Button>
                </template>
                <template v-else>
                    <div class="footer-group" role="group" aria-label="Answer actions">
                        <IconButton icon="visibility" label="Preview message" :aria-pressed="previewOpen" :variant="previewOpen ? 'tonal' : 'text'" @click="togglePreview" />
                        <IconButton v-if="question" icon="chat" label="Optional note" :aria-pressed="noteOpen" :variant="(answers[step].note || (isOther && answers[step].value)) ? 'tonal' : 'text'" @click="toggleNote()" />
                        <IconButton icon="delete" variant="danger" label="Discard answers" :disabled="busy" @click="confirmDiscard()" />
                    </div>
                    <div class="footer-group" role="group" aria-label="Question navigation">
                        <IconButton icon="back" label="Previous (Shift+Enter)" :disabled="step === 0 || busy" @click="selectStep(step - 1); focusAnswer()" />
                        <SendControl ref="sendControl" v-if="question && lastStep" icon-only :armed="armed || partialArmed" :label="partialArmed ? partialWarning! : nextLabel" :description="busy ? busyLabel || 'Sending…' : sendDisabledReason || (partialArmed ? partialWarning : '')" :error="error" :busy="busy" :disabled="sendDisabled || blockedNext" @click="next()" @retry="next(true)" />
                        <IconButton v-else-if="question" icon="forward" variant="tonal" :label="nextLabel" :disabled="!!nextReason" @click="next(); focusAnswer()" />
                    </div>
                </template>
            </footer>
    </aside>
</template>

<style scoped>
.answer-panel { display: flex; flex-direction: column; background: var(--md-surface-container-high); color: var(--md-on-surface); border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-medium); overflow: hidden; min-height: 0; max-height: var(--md-layout-answer-max); }
.answer-panel.embedded { border: 0; border-radius: 0; background: transparent; }
.panel-header, footer { display: flex; align-items: center; gap: var(--md-space-8); }
.panel-header { flex: none; padding: var(--md-space-8); }
.panel-header > strong { margin-right: auto; }
.question-title { font: inherit; color: var(--md-on-surface); background: transparent; border: 0; cursor: pointer; text-align: left; min-height: var(--md-target-min); flex: 1; min-width: var(--md-space-32); overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.question-title:hover, .question-title:focus-visible { text-decoration: underline; }
.option { position: relative; display: grid; place-items: center; min-width: var(--md-target-min); min-height: var(--md-target-min); cursor: pointer; }
.option input { position: absolute; opacity: 0; }
.option span { display: grid; place-items: center; min-width: var(--md-space-32); min-height: var(--md-space-32); padding-inline: var(--md-space-8); border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-full); }
.option input:checked + span { background: var(--md-primary-container); color: var(--md-on-primary-container); }
.option input:focus + span { outline: var(--md-focus-ring-width) solid var(--md-primary); outline-offset: var(--md-focus-ring-offset); }
.option .recommended { border: var(--md-focus-ring-width) dashed var(--md-primary); }
.option:has(input:disabled) { cursor: default; }
.option input:disabled + span { opacity: var(--md-disabled-content-opacity); }
/* Selection stays inverted on paper; disabled chips keep ink instead of fading. */
[data-theme="eink"] .option input:checked + span,
[data-profile="eink"] .option input:checked + span { background: var(--md-indicator-load-ok); color: var(--md-indicator-surface); }
[data-theme="eink"] .option .recommended,
[data-profile="eink"] .option .recommended { border-color: currentColor; }
[data-theme="eink"] .option input:disabled + span,
[data-profile="eink"] .option input:disabled + span { opacity: 1; text-decoration: line-through; }
.question-title :deep(code) { overflow-wrap: anywhere; }
.progress { flex: none; color: var(--md-on-surface-variant); font-size: var(--md-type-label-small-size); font-variant-numeric: tabular-nums; }
.dots { display: flex; flex: none; max-width: 50%; overflow-x: auto; }
.dot { display: grid; place-items: center; width: var(--md-target-min); height: var(--md-target-min); flex: none; padding: 0; background: transparent; border: 0; cursor: pointer; }
.dot > span { width: var(--md-space-12); height: var(--md-space-12); box-sizing: border-box; border-radius: var(--md-shape-full); border: 2px solid var(--md-outline); }
.dot.answered > span { background: var(--md-primary); border-color: var(--md-primary); }
.dot.current > span { outline: 2px solid var(--md-primary); outline-offset: 2px; }
[data-profile="eink"] .dot > span { border-color: var(--md-on-surface); }
[data-profile="eink"] .dot.answered > span { background: var(--md-on-surface); }
fieldset.inline { display: flex; flex-wrap: wrap; gap: var(--md-space-8); margin: 0; min-width: 0; }
fieldset.inline .option { width: auto; margin-bottom: 0; }
[data-profile="eink"] .answer-panel { border-color: var(--md-on-surface); }
.panel-content { overflow: auto; padding: var(--md-space-4) var(--md-space-8); min-height: 0; }
.send-preview { border-top: 1px solid var(--md-hairline); padding-top: var(--md-space-8); }
.preview-title { color: var(--md-on-surface-variant); font-size: var(--md-type-label-small-size); line-height: var(--md-type-label-small-line-height); font-weight: var(--md-type-label-small-weight); }
.send-preview pre { white-space: pre-wrap; overflow-wrap: anywhere; font: inherit; }
fieldset { border: 0; padding: 0; }
footer { flex: none; justify-content: space-between; padding: var(--md-space-8) var(--md-space-16); }
.footer-group { display: flex; align-items: center; }
@media (width < 600px) {
    .panel-header { padding-inline: var(--md-space-4); gap: var(--md-space-4); }
    .question-title { min-height: var(--md-target-row); }
    .panel-content { padding-inline: var(--md-space-4); }
    footer { gap: var(--md-space-4); padding-inline: var(--md-space-4); }
}
</style>
