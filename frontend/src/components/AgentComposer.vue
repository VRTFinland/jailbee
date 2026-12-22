<script setup lang="ts">
import {computed, inject, nextTick, onBeforeUnmount, ref, watch} from "vue"
import {ANNOUNCEMENT} from "../announcement"
import SendControl from "./ui/SendControl.vue"
import {readItem, writeItem} from "../storage"
import AnswerPanel from "./ui/AnswerPanel.vue"
import {buildAnswerMessage, initialAnswers} from "../questions"
import type {Answer, Question} from "../questions"
import type {AnswerStep} from "../composables/useAnswerSets"
import Field from "./ui/Field.vue"
import Button from "./ui/Button.vue"
import IconButton from "./ui/IconButton.vue"
import {focusUnlessCoarseText} from "./ui/focus"

const props = withDefaults(defineProps<{available: boolean, hasNotice?: boolean, modelControl?: (text: string) => boolean, checking?: boolean, reason?: string, error?: string, sending?: boolean, awaiting?: boolean, status?: string, initialExpanded?: boolean, uploadsEnabled?: boolean, attachments?: File[], maxFiles?: number, maxFileBytes?: number, maxRequestBytes?: number, set?: {questions: (Question & Partial<AnswerStep>)[]} | null, answers?: Answer[], newer?: boolean, answerKey?: string, openQuestion?: string | null}>(), {initialExpanded: undefined, openQuestion: null})
const errorCleared = ref(false)
const sendError = computed(() => errorCleared.value || props.sending || props.awaiting ? '' : props.error || '')
const busyLabel = computed(() => props.awaiting ? 'Waiting for transcript' : 'Sending…')
const displayedAvailable = ref(props.checking ? true : props.available)
const displayedReason = ref('')
let availabilityTimer: ReturnType<typeof setTimeout> | undefined
watch([() => props.available, () => props.checking, () => props.reason], ([available, checking, reason]) => {
    clearTimeout(availabilityTimer)
    const update = () => {
        displayedAvailable.value = available
        displayedReason.value = available ? '' : reason || 'Messaging is unavailable'
    }
    if (checking) availabilityTimer = setTimeout(update, 1000)
    else update()
}, {immediate: true})
onBeforeUnmount(() => clearTimeout(availabilityTimer))
const unavailableReason = computed(() => displayedReason.value)
const announcement = inject(ANNOUNCEMENT, null)
const sendControl = ref<InstanceType<typeof SendControl> | null>(null)
function blockedSend() {
    clearTimeout(availabilityTimer)
    displayedAvailable.value = false
    displayedReason.value = props.reason || 'Messaging is unavailable'
    if (announcement) announcement.value = {text: displayedReason.value}
    void nextTick(() => { sendControl.value?.showReason(); answerPanel.value?.showSendReason() })
}
const copyStatus = ref('')
async function copyDraft() {
    try {
        await navigator.clipboard.writeText(text.value)
        copyStatus.value = 'Copied'
    } catch {
        // Clipboard access is refused on plain-http origins: select the text for a manual copy.
        const field = root.value?.querySelector('textarea')
        field?.focus()
        field?.select()
        copyStatus.value = 'Copy failed. The message is selected: press Ctrl+C to copy it.'
    }
}
watch(() => props.error, () => { errorCleared.value = false })
watch(() => props.sending, value => { if (value) errorCleared.value = true })
const localAnswers = ref<Answer[]>(props.set ? initialAnswers(props.set) : [])
const currentAnswers = computed(() => props.answers ?? localAnswers.value)
const excluded = ref(false)
const answeredCount = computed(() => props.set?.questions.filter((_, i) => !!currentAnswers.value[i]?.value.trim()).length ?? 0)
const openedAnswers = ref(false)
const locallyHandled = ref(new Set<string>())
const questionKey = (question: Question & Partial<AnswerStep>) => `${question.sourceId ?? ''}:${question.number}`
function markHandled(index: number) {
    const question = props.set?.questions[index]
    if (!question) return
    locallyHandled.value = new Set([...locallyHandled.value, questionKey(question)])
    emit('handled', index)
}
const selectedAnswers = computed(() => props.set?.questions.flatMap((question, index) => {
    const answer = currentAnswers.value[index]
    const changed = answer && (answer.value !== (question.recommendation ?? '') || !!answer.note || !!answer.other)
    return answer?.value.trim() && (mode.value === 'answer' || (question.handled ?? locallyHandled.value.has(questionKey(question))) || changed) ? [index] : []
}) ?? [])
const included = computed(() => !!props.set && !excluded.value && selectedAnswers.value.length > 0)
const outgoing = computed(() => [included.value && props.set ? buildAnswerMessage(props.set, currentAnswers.value, selectedAnswers.value) : '', text.value].filter(Boolean).join('\n\n'))
function editAnswers(value: Answer[]) {
    value.forEach((answer, index) => {
        const previous = currentAnswers.value[index]
        if (previous && (answer.value !== previous.value || answer.note !== previous.note || answer.other !== previous.other)) markHandled(index)
    })
    localAnswers.value = value
    errorCleared.value = true
    emit('update:answers', value)
}
const emit = defineEmits<{send: [text: string]; "send-answers": [text: string]; "build-answers": [indices: number[]]; handled: [index: number]; "update:answers": [value: Answer[]]; "update:attachments": [value: File[]]; show: [index: number]; choose: [index: number, value: string]; "answer-visible": [index: number]; discard: []; "update:openQuestion": [key: string]}>()
const text = defineModel<string>("draft", {default: ""})
watch(text, () => { errorCleared.value = true; copyStatus.value = '' })
const saved = readItem("jailbee.composerExpanded")
const expanded = ref(props.initialExpanded ?? (saved === null ? window.innerWidth >= 900 : saved === "1"))
const root = ref<HTMLElement | null>(null)
const fileInput = ref<HTMLInputElement | null>(null)
const files = computed(() => props.uploadsEnabled ? props.attachments ?? [] : [])
const previews = ref<string[]>([])
watch(files, (current) => {
    previews.value.forEach(url => { if (url) URL.revokeObjectURL(url) })
    previews.value = current.map(file => /^(image\/(png|jpeg|gif|webp))$/.test(file.type) && typeof URL.createObjectURL === 'function' ? URL.createObjectURL(file) : '')
}, {immediate: true})
onBeforeUnmount(() => previews.value.forEach(url => { if (url) URL.revokeObjectURL(url) }))
const requestBaseSize = ref(0)
const validatingRequest = ref(false)
let validationGeneration = 0
watch([files, () => props.maxRequestBytes], async ([current, limit]) => {
    const generation = ++validationGeneration
    if (!current.length || limit === undefined) { requestBaseSize.value = 0; validatingRequest.value = false; return }
    validatingRequest.value = true
    const form = new FormData()
    form.append('text', '')
    current.forEach(file => form.append('files', file))
    const size = (await new Request('http://localhost/', {method: 'POST', body: form}).blob()).size
    if (generation === validationGeneration) { requestBaseSize.value = size; validatingRequest.value = false }
}, {immediate: true})
const textBytes = computed(() => new TextEncoder().encode(outgoing.value.replace(/\r\n|\r|\n/g, '\r\n')).length)
const requestTooLarge = computed(() => files.value.length > 0 && props.maxRequestBytes !== undefined && requestBaseSize.value + textBytes.value > props.maxRequestBytes)
const errors = computed(() => {
    let total = textBytes.value
    return files.value.map((file, index) => {
        total += file.size
        if (props.maxFileBytes !== undefined && file.size > props.maxFileBytes) return 'File exceeds upload size limit'
        if (props.maxFiles !== undefined && index >= props.maxFiles) return 'Too many files'
        if ((props.maxRequestBytes !== undefined && total > props.maxRequestBytes) || (requestTooLarge.value && index === files.value.length - 1)) return 'Files and message exceed request size limit'
        return ''
    })
})
const attachmentReason = computed(() => validatingRequest.value ? 'Checking attachment size' : errors.value.find(Boolean) || (requestTooLarge.value ? 'Files and message exceed request size limit' : ''))
function addFiles(incoming: File[]) {
    if (mode.value === 'message' && props.uploadsEnabled && props.available && !props.sending && !props.awaiting && incoming.length) emit('update:attachments', [...files.value, ...incoming])
}
function chooseFile(event: Event) {
    const input = event.target as HTMLInputElement
    addFiles(Array.from(input.files ?? []))
    input.value = ''
}
function paste(event: ClipboardEvent) {
    const images = Array.from(event.clipboardData?.items ?? []).filter(item => item.kind === 'file' && item.type.startsWith('image/')).map(item => item.getAsFile()).filter((file): file is File => !!file)
    addFiles(images)
}
function drop(event: DragEvent) {
    if (event.dataTransfer?.files.length) event.preventDefault()
    if (!props.uploadsEnabled) return
    addFiles(Array.from(event.dataTransfer?.files ?? []))
}
const mode = ref<'answer' | 'message'>(props.set ? 'answer' : 'message')
const partialArmed = ref(false)
let partialTimer: ReturnType<typeof setTimeout> | undefined
function disarmPartial() { partialArmed.value = false; clearTimeout(partialTimer) }
onBeforeUnmount(disarmPartial)
watch([text, () => JSON.stringify(currentAnswers.value), files, () => JSON.stringify(props.set?.questions), excluded, () => props.answerKey, expanded, mode, () => props.available, displayedAvailable, () => props.sending, () => props.awaiting], disarmPartial, {flush: 'sync'})
watch(() => props.answerKey, () => {
    resetAnswerReentry()
    excluded.value = false
    locallyHandled.value = new Set()
    localAnswers.value = props.set ? initialAnswers(props.set) : []
})
watch(() => props.set?.questions.map(q => `${q.sourceId ?? ''}:${q.number}`) ?? [], (keys, previous) => {
    if (!props.set) return
    const old = localAnswers.value
    localAnswers.value = initialAnswers(props.set).map((answer, i) => old[previous.indexOf(keys[i]!)] ?? answer)
})
const composing = ref(false)
function hasMessageDraft() {
    return !!text.value || composing.value || !!root.value?.querySelector<HTMLTextAreaElement>('.composer-controls textarea')?.value
}
function safeToFocusAnswers() {
    const active = document.activeElement
    if (document.querySelector('[aria-modal="true"], dialog[open]')) return false
    if (!active || active === document.body) return true
    if (!(active instanceof HTMLElement) || !root.value?.contains(active)) return false
    if (active === root.value.querySelector('.composer-controls textarea')) return !hasMessageDraft()
    return !active.isContentEditable && !active.closest('input:not([type="radio"]):not([type="checkbox"]), textarea, select, [contenteditable]:not([contenteditable="false"]), [role="dialog"], dialog')
}
const unseenQuestions = ref(false)
let deliveredSources: Set<string> | null = null
let returnToFirst = false
function resetAnswerReentry() {
    deliveredSources = null
    returnToFirst = false
}
function freeMessageDelivered(sources: string[]) {
    deliveredSources = new Set(sources)
    if (props.set?.questions.some(question => question.sourceId && !deliveredSources!.has(question.sourceId))) {
        returnToFirst = true
        showIncomingAnswers()
    }
}
function showIncomingAnswers() {
    // Streaming into an already visible answer panel must not interrupt its text entry.
    if (mode.value === 'answer' && expanded.value) { unseenQuestions.value = false; return }
    if (props.sending || props.awaiting || (mode.value === 'message' && hasMessageDraft()) || !safeToFocusAnswers()) { unseenQuestions.value = true; return }
    excluded.value = false
    unseenQuestions.value = !expanded.value
    mode.value = 'answer'
    if (returnToFirst) {
        resetAnswerReentry()
        void nextTick(async () => { await nextTick(); answerPanel.value?.selectFirst() })
    }
}
watch(() => props.set?.questions.map(questionKey) ?? [], (current, previous) => {
    const oldSources = new Set(previous.map(key => key.slice(0, key.lastIndexOf(':'))))
    const incoming = current.some(key => !oldSources.has(key.slice(0, key.lastIndexOf(':'))))
    if (incoming) {
        if (deliveredSources && current.some(key => !deliveredSources!.has(key.slice(0, key.lastIndexOf(':'))))) returnToFirst = true
        openedAnswers.value = false
        showIncomingAnswers()
    }
})
watch(() => props.awaiting, (awaiting, wasAwaiting) => {
    if (wasAwaiting && !awaiting && unseenQuestions.value && props.set && !hasMessageDraft()) showIncomingAnswers()
}, {flush: 'post'})
function openDeferredAnswers() {
    if (!text.value && unseenQuestions.value && props.set) showIncomingAnswers()
}
watch(() => props.set?.questions.find(q => q.sourceId && !q.older)?.sourceId, (id, old) => { if (id && id !== old) showIncomingAnswers() })
watch(() => props.answerKey, () => { if (props.set) showIncomingAnswers() })
watch(() => props.set, (set, old) => { if (set && !old) { localAnswers.value = initialAnswers(set); showIncomingAnswers() } if (!set) { mode.value = 'message'; excluded.value = false; unseenQuestions.value = false } })
const answerPanel = ref<InstanceType<typeof AnswerPanel> | null>(null)
function visibleQuestion(): number | null {
    return expanded.value && mode.value === 'answer' && props.set && answerPanel.value ? answerPanel.value.currentStep() : null
}
watch(() => [expanded.value, mode.value, props.answerKey, props.set?.questions.find(q => q.sourceId && !q.older)?.sourceId, answerPanel.value] as const, () => {
    const index = visibleQuestion()
    if (index !== null) emit('answer-visible', index)
}, {flush: 'post'})
watch([expanded, mode, () => props.answerKey, answerPanel, () => props.set?.questions.find(q => q.sourceId && !q.older)?.sourceId, () => props.sending || props.awaiting], async ([expandedNow, modeNow, , panel]) => {
    if (!expandedNow || modeNow !== 'answer' || !panel || props.sending || props.awaiting || !safeToFocusAnswers()) return
    await panel.focusAnswer()
}, {flush: 'post', immediate: true})
// The field is disabled only while a send is in flight (it stays editable while
// chat is unavailable, keeping the draft). A field opened while disabled cannot
// take focus, and a focused field loses it when disabled; take it once enabled,
// but only while focus is still nowhere (the opener unmounted or the field
// itself was disabled) or on the control that opened it.
let focusWhenEnabled = false
let opener: Element | null = null
function focusField() {
    const field = root.value?.querySelector<HTMLTextAreaElement>('.composer-controls textarea')
    focusWhenEnabled = !!field?.disabled
    opener = focusWhenEnabled ? document.activeElement : null
    focusUnlessCoarseText(field)
}
watch(() => !props.sending, async enabled => {
    // Runs before the DOM update, while a focused field still holds focus.
    if (!enabled && document.activeElement === root.value?.querySelector('.composer-controls textarea')) {
        focusWhenEnabled = true
        opener = null
    }
    if (!enabled || !focusWhenEnabled) return
    focusWhenEnabled = false
    await nextTick()
    const active = document.activeElement
    const untouched = !active || active === document.body || (opener !== null && active === opener)
    opener = null
    if (expanded.value && mode.value === 'message' && untouched) focusField()
})
async function focusMessage() {
    mode.value = 'message'
    if (!expanded.value) await toggle(true)
    await nextTick()
    focusField()
}
async function focusMessageAfterDelivery() {
    const active = document.activeElement
    if (document.querySelector('[role="dialog"], dialog[open]')) return
    if (active && active !== document.body && !root.value?.contains(active)) return
    await focusMessage()
}
async function openAnswers() {
    resetAnswerReentry()
    openedAnswers.value = true
    unseenQuestions.value = false
    excluded.value = false
    mode.value = 'answer'
    if (!expanded.value) await toggle(true)
    await nextTick()
    await answerPanel.value?.openAnswers()
}
async function focusAnswersAfterDelivery() {
    if (expanded.value && mode.value === 'answer' && safeToFocusAnswers()) await answerPanel.value?.focusAnswer()
}
function resetExclusion() { excluded.value = false }
function chooseTranscriptOption(index: number, value: string) {
    if (visibleQuestion() !== null) answerPanel.value?.chooseAt(index, value)
}
defineExpose({focusMessage, focusMessageAfterDelivery, focusAnswersAfterDelivery, openAnswers, openDeferredAnswers, resetExclusion, visibleQuestion, chooseTranscriptOption, freeMessageDelivered})
async function toggle(value: boolean) {
    expanded.value = value
    writeItem("jailbee.composerExpanded", value ? "1" : "0")
    await nextTick()
    if (value && mode.value === 'answer') { openedAnswers.value = true; unseenQuestions.value = false; await answerPanel.value?.openAnswers() }
    else if (value) focusField()
    else {
        focusWhenEnabled = false
        opener = null
        focusUnlessCoarseText(root.value?.querySelector<HTMLElement>('.floating-button button'))
    }
}
function panelTab(event: KeyboardEvent) {
    if (event.defaultPrevented || event.key !== 'Tab' || event.ctrlKey || event.altKey || event.metaKey || event.isComposing) return
    const panel = root.value?.querySelector<HTMLElement>('.answer-panel')
    const controls = Array.from(panel?.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), textarea:not(:disabled), select:not(:disabled), [tabindex]:not([tabindex="-1"])') ?? []).filter(el => el.getClientRects().length > 0)
    const boundary = event.shiftKey ? controls[0] : controls.at(-1)
    if (event.target !== boundary) return
    event.preventDefault()
    void focusMessage()
}
const partialWarning = computed(() => mode.value === 'answer' && included.value && props.set && answeredCount.value < props.set.questions.length ? `${answeredCount.value} of ${props.set.questions.length} answered — press again to send` : '')
const modelControlAvailable = computed(() => mode.value === 'message' && !included.value && !props.attachments?.length && !!props.modelControl?.(text.value))
function send() {
    if (!props.available && !modelControlAvailable.value) { blockedSend(); return }
    if (props.sending || props.awaiting || validatingRequest.value || errors.value.some(Boolean) || requestTooLarge.value || (!outgoing.value.trim() && !files.value.length)) return
    const confirmation = partialWarning.value || (mode.value === 'message' && included.value && !text.value.trim() ? 'Press Enter again to send' : '')
    if (confirmation && !partialArmed.value) { partialArmed.value = true; partialTimer = setTimeout(disarmPartial, 5000); if (announcement) announcement.value = {text: confirmation}; return }
    disarmPartial()
    if (included.value) { emit('build-answers', selectedAnswers.value); emit('send-answers', outgoing.value) }
    else emit('send', outgoing.value)
}
function keydown(event: KeyboardEvent) {
    if (event.isComposing || event.keyCode === 229) return
    if (event.key === 'Tab' && !event.ctrlKey && !event.altKey && !event.metaKey && props.set) {
        event.preventDefault()
        excluded.value = false
        openedAnswers.value = true
        unseenQuestions.value = false
        mode.value = 'answer'
        void nextTick(() => answerPanel.value?.focusAnswer())
        return
    }
    if (event.key === "Escape") {
        event.preventDefault()
        disarmPartial()
        root.value?.querySelector<HTMLButtonElement>('.composer-controls [aria-label="Hide composer"]')?.focus()
        return
    }
    if (event.key !== "Enter" || event.shiftKey) return
    event.preventDefault()
    if (!event.repeat) send()
}
</script>

<template>
    <div ref="root" class="composer" :class="{collapsed: !expanded, 'with-notice': hasNotice, answering: expanded && mode === 'answer' && !!set}" @keydown="panelTab" @paste="paste" @dragover="$event.preventDefault()" @drop="drop">
        <div class="composer-strip"><slot name="strip" /></div>
        <div v-if="hasNotice" class="composer-input composer-notice"><slot name="notice" /></div>
        <div class="composer-input composer-body">
            <AnswerPanel ref="answerPanel" embedded v-if="set" v-show="expanded && mode === 'answer'" :visible="expanded && mode === 'answer'" :key="answerKey" :set="set" :answers="currentAnswers" :preview-text="outgoing" :partial-warning="partialWarning" :partial-armed="partialArmed" :send-disabled="validatingRequest || errors.some(Boolean) || requestTooLarge" :send-disabled-reason="attachmentReason" :attachments="files" :open-question="openQuestion" :available="available" :displayed-available="displayedAvailable" :busy="sending || awaiting" :busy-label="busyLabel" :error="unavailableReason || sendError"
                @handled="markHandled" @blocked="blockedSend" @disarm="disarmPartial" @update:answers="editAnswers" @update:open-question="emit('update:openQuestion', $event)" @send="send" @write-message="focusMessage()" @show="emit('show', $event)" @choose="(index, value) => emit('choose', index, value)" @discard="emit('discard')">
                <template #header><IconButton icon="collapse-content" target="phone-row" label="Hide composer" @click="toggle(false)" /></template>
            </AnswerPanel>
            <div v-for="(file, index) in expanded && mode === 'message' ? files : []" :key="index" class="attachment-chip">
                <img v-if="previews[index]" :src="previews[index]" alt="" class="attachment-preview" />
                <span>{{ file.name }} ({{ file.size }} bytes) <span v-if="errors[index]" class="ui-field-error" role="alert">{{ errors[index] }}</span></span>
                <IconButton icon="close" :label="`Remove ${file.name}`" @click="emit('update:attachments', files.filter((_, i) => i !== index))" />
            </div>
            <div v-if="expanded && mode === 'message' && included" class="attachment-chip">
                <span>+ answers to {{ selectedAnswers.length }} {{ selectedAnswers.length === 1 ? 'question' : 'questions' }}<template v-if="set && set.questions.length > selectedAnswers.length"> · {{ set.questions.length - selectedAnswers.length }} left open</template></span>
                <IconButton icon="close" label="Remove answers from message" @click="excluded = true" />
            </div>
            <div v-if="expanded && mode === 'message' && set && !included" class="attachment-chip">
                <Button variant="text" @click="openAnswers()">+ add answers to {{ set.questions.length }} {{ set.questions.length === 1 ? 'question' : 'questions' }}</Button>
            </div>
            <div v-if="expanded && mode === 'message'" class="composer-controls">
                <input v-if="uploadsEnabled" ref="fileInput" type="file" multiple hidden @change="chooseFile" />
                <Field class="message-field" v-model="text" label="Message agent" hide-label multiline auto-grow enterkeyhint="send" placeholder="Message agent"
                    :disabled="sending" :readonly="awaiting" @keydown="keydown" @compositionstart="composing = true" @compositionend="composing = false" />
                <IconButton v-if="!available" class="copy-draft" icon="content-copy" target="phone-row" label="Copy message" :disabled="!text" @click="copyDraft" />
                <span v-if="!available && copyStatus" class="copy-status ui-notice" role="status">{{ copyStatus }}</span>
                <IconButton v-if="uploadsEnabled" icon="add" target="phone-row" label="Attach file" :disabled="!available || sending || awaiting" @click="fileInput?.click()" />
                <div v-if="set" class="question-button"><IconButton icon="question" target="phone-row" :variant="unseenQuestions ? 'attention' : 'tonal'" :label="`Back to questions (${set.questions.length})`" @click="openAnswers()" /><span class="badge" aria-hidden="true">{{ set.questions.length }}</span></div>
                <IconButton icon="collapse-content" target="phone-row" label="Hide composer" @click="toggle(false)" />
                <SendControl ref="sendControl" icon-only :label="sending || awaiting ? `Send message: ${busyLabel}` : 'Send message'" :description="sending || awaiting ? busyLabel : partialArmed ? partialWarning || 'Press Enter again to send' : ''" :armed="partialArmed" :error="modelControlAvailable ? '' : unavailableReason || sendError" :busy="sending || awaiting"
                    :disabled="(!displayedAvailable && !modelControlAvailable) || sending || awaiting || validatingRequest || errors.some(Boolean) || requestTooLarge || (!outgoing.trim() && !files.length)" @click="send" @retry="send" />
            </div>
            <div v-if="!expanded" class="floating-button">
                <IconButton icon="edit-square" variant="tonal" target="row" :label="set?.questions.length ? `Message agent, ${set.questions.length} pending ${set.questions.length === 1 ? 'question' : 'questions'}` : 'Message agent'" @click="toggle(true)" />
                <span v-if="set?.questions.length" class="badge" aria-hidden="true">{{ set.questions.length }}</span>
            </div>
        </div>
    </div>
</template>

<style scoped>
/* One bottom panel for the composer and the answer panel: the same colour and edge, flush with the screen's bottom (only the safe-area inset stays below). */
.composer { --pad-start: max(var(--md-space-16), env(safe-area-inset-left)); --pad-end: max(var(--md-space-16), env(safe-area-inset-right)); background: var(--md-panel-bg); border-top: 1px solid var(--md-outline-variant); padding: 0 0 calc(var(--md-space-8) + var(--safe-area-bottom)); }
.composer-strip { margin-bottom: var(--md-space-4); }
/* Collapsed, the strip stays: it overlays the bottom edge as its own thin panel, and the composer itself still takes no height. */
.composer.collapsed .composer-strip { position: absolute; left: 0; right: 0; bottom: var(--safe-area-bottom); margin: 0; background: var(--md-panel-bg); border-top: 1px solid var(--md-outline-variant); }
.composer.collapsed { height: 0; padding: 0; background: transparent; border-top: 0; }
.collapsed .composer-body { position: absolute; right: max(var(--md-space-16), env(safe-area-inset-right)); bottom: calc(var(--md-load-row-height) + var(--safe-area-bottom)); width: auto; padding: 0; }
.composer-notice { overflow-wrap: anywhere; }
.composer.collapsed.with-notice { height: auto; padding-bottom: var(--safe-area-bottom); background: var(--md-panel-bg); border-top: 1px solid var(--md-outline-variant); }
.composer.collapsed.with-notice .composer-strip { position: static; border: 0; }
.composer.collapsed.with-notice .composer-body { top: 0; bottom: auto; transform: translateY(-100%); }
.floating-button, .question-button { position: relative; flex: none; }
.badge { position: absolute; top: 0; right: 0; min-width: var(--md-space-24); text-align: center; border-radius: var(--md-shape-full); border: 1px solid var(--md-on-primary); background: var(--md-primary); color: var(--md-on-primary); font-size: var(--md-type-label-small-size); pointer-events: none; }
.composer-input { box-sizing: border-box; width: min(100%, var(--reader-width, var(--md-layout-content-max))); min-width: 0; margin-left: calc((var(--md-layout-full) - min(var(--md-layout-full), var(--reader-width, var(--md-layout-content-max)))) * var(--content-position, var(--md-layout-center))); padding-inline: var(--pad-start) var(--pad-end); }
.attachment-chip { display: flex; align-items: center; gap: var(--md-space-8); padding: 0 var(--md-space-8); background: var(--md-surface-container); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-small); overflow-wrap: anywhere; }
[data-theme="eink"] .attachment-chip { background: transparent; }
.attachment-preview { width: var(--md-target-min); height: var(--md-target-min); object-fit: contain; }
.composer-controls { display: flex; align-items: end; gap: var(--md-space-8); }
.composer-controls > .message-field { flex: 1; min-width: 0; }
@media (width < 600px) {
    .composer { --pad-start: max(var(--md-space-4), env(safe-area-inset-left)); --pad-end: max(var(--md-space-4), env(safe-area-inset-right)); }
    .composer-controls { gap: var(--md-space-4); }
}
</style>
