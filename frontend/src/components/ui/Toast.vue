<script setup lang="ts">
import {onMounted, onUnmounted, watch} from 'vue'
import Button from './Button.vue'
import IconButton from './IconButton.vue'
import NotificationMark from './NotificationMark.vue'

/** `duration`: milliseconds an `expire` toast stays, Infinity until dismissed (default 10 s). */
const props = withDefaults(defineProps<{label: string; kind: 'running' | 'done' | 'failed' | 'question' | 'message' | 'info'; detail?: string; notification?: boolean; showOutput?: boolean; expire?: boolean; duration?: number}>(), {duration: 10_000})
const emit = defineEmits<{open: []; close: []}>()
let remaining = props.duration
let started = 0
let timer: ReturnType<typeof setTimeout> | undefined
let hovered = false
let focused = false
function pause() {
    if (timer !== undefined) {
        clearTimeout(timer)
        timer = undefined
        remaining = Math.max(0, remaining - (Date.now() - started))
    }
}
function resume() {
    if (!props.expire || remaining === Infinity || hovered || focused || timer !== undefined) return
    started = Date.now()
    timer = setTimeout(() => { timer = undefined; emit('close') }, remaining)
}
function enterHover(event: PointerEvent) { if (event.pointerType !== 'touch') { hovered = true; pause() } }
function leaveHover(event: PointerEvent) { if (event.pointerType !== 'touch') { hovered = false; resume() } }
function enterFocus() { focused = true; pause() }
function leaveFocus(event: FocusEvent) {
    if (event.currentTarget instanceof HTMLElement && event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget)) return
    focused = false
    resume()
}
onMounted(resume)
onUnmounted(pause)
watch(() => [props.kind, props.label, props.detail, props.duration], () => { pause(); remaining = props.duration; resume() })
</script>

<template>
    <div class="toast" :data-kind="kind" @pointerenter="enterHover" @pointerleave="leaveHover" @focusin="enterFocus" @focusout="leaveFocus">
        <NotificationMark v-if="kind !== 'info'" :kind="kind" />
        <div class="toast-text"><strong>{{ label }}</strong><span>{{ detail || (kind === 'running' ? 'Running…' : kind === 'done' ? 'Done' : kind === 'question' ? 'Waits for an answer' : kind === 'message' ? '' : 'Failed') }}</span></div>
        <Button v-if="kind !== 'info'" variant="text" @click="$emit('open')">{{ showOutput ? 'Show output' : kind === 'question' && !notification ? 'Answer' : 'Open' }}</Button>
        <IconButton icon="close" label="Close notification" @click="$emit('close')" />
    </div>
</template>

<style scoped>
.toast { display: flex; align-items: center; gap: var(--md-space-8); padding: var(--md-space-8); background: var(--md-surface-container-highest); color: var(--md-on-surface); border: var(--md-toast-border) solid var(--md-outline); border-radius: var(--md-shape-small); box-shadow: var(--md-elevation-level-2); }
.toast[data-kind="failed"] { background: var(--md-error-container); color: var(--md-on-error-container); }
.toast[data-kind="question"], .toast[data-kind="message"] { background: var(--md-primary-container); color: var(--md-on-primary-container); }
.toast-text { flex: 1; min-width: 0; }
.toast-text strong, .toast-text span { display: block; overflow: hidden; text-overflow: ellipsis; }
.toast-text strong { white-space: nowrap; }
.toast-text span { font-size: var(--md-type-label-small-size); }
[data-profile="eink"] .toast, [data-theme="eink"] .toast { background: var(--md-surface); color: var(--md-on-surface); box-shadow: none; border-width: var(--md-toast-running-border); }
[data-profile="eink"] .toast[data-kind="question"], [data-theme="eink"] .toast[data-kind="question"],
[data-profile="eink"] .toast[data-kind="message"], [data-theme="eink"] .toast[data-kind="message"] { border-width: var(--md-toast-question-border); }
[data-profile="eink"] .toast[data-kind="failed"], [data-theme="eink"] .toast[data-kind="failed"] { border-width: var(--md-toast-failed-border); border-style: double; }
</style>
