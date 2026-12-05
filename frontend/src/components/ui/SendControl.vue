<script setup lang="ts">
import {computed, onMounted, onBeforeUnmount, ref, useId, watch} from 'vue'
import Button from './Button.vue'
import Dialog from './Dialog.vue'
import IconButton from './IconButton.vue'
import Spinner from './Spinner.vue'

const props = withDefaults(defineProps<{label: string; error?: string; description?: string; busy?: boolean; disabled?: boolean; iconOnly?: boolean; armed?: boolean}>(), {error: '', description: ''})
const emit = defineEmits<{click: []; retry: []}>()
const feedback = computed(() => props.busy ? props.description || props.label : props.error || props.description)
const explainable = computed(() => props.disabled && !!feedback.value)
const id = useId()
const root = ref<HTMLElement | null>(null)
const hovered = ref(false)
const focused = ref(false)
const pinned = ref(false)
defineExpose({showReason: () => { pinned.value = true }})
function explain(event: PointerEvent) {
    if (event.pointerType !== 'touch') return
    if (explainable.value) pinned.value = !pinned.value
    else if (props.armed && props.description) pinned.value = true
}
function dismiss(event: Event) {
    if (event instanceof KeyboardEvent && event.key !== 'Escape') return
    if (event.type === 'pointerdown' && root.value?.contains(event.target as Node)) return
    pinned.value = false
    hovered.value = false
    focused.value = false
}
onMounted(() => {
    document.addEventListener('pointerdown', dismiss)
    document.addEventListener('keydown', dismiss)
})
onBeforeUnmount(() => {
    document.removeEventListener('pointerdown', dismiss)
    document.removeEventListener('keydown', dismiss)
})
const dialogOpen = ref(false)
let touched = false
// A tap in the error state explains the error instead of resending: the user decides in the dialog.
function track(event: PointerEvent) { touched = event.pointerType === 'touch' }
function activate() {
    if (touched && props.error) { touched = false; dialogOpen.value = true; return }
    touched = false
    emit('click')
}
function retry() { dialogOpen.value = false; if (!props.disabled) emit('retry') }
watch(() => props.disabled, () => { dialogOpen.value = false; pinned.value = false })
watch(() => props.error, () => { dialogOpen.value = false })
watch(() => props.armed, armed => { pinned.value = !!armed && !!props.description })
</script>
<template>
    <span ref="root" class="send-control" :class="{armed: armed && !busy, unavailable: disabled && !!error && !busy, explainable}" :tabindex="explainable ? 0 : undefined" :role="explainable ? 'group' : undefined" :aria-label="explainable ? (busy ? label : `Unavailable: ${label}`) : undefined" :aria-describedby="explainable ? id : undefined" @mouseenter="hovered = true" @mouseleave="hovered = false" @focusin="focused = true" @focusout="focused = false; pinned = false" @pointerdown="track" @pointerup="explain" @keydown.esc="dismiss">
        <IconButton v-if="iconOnly" :icon="armed ? 'success' : 'page-up'" target="phone-row" :label="label" :busy="busy" inherit-spinner-color :variant="error && !busy ? 'error' : 'tonal'" :aria-busy="busy || undefined" :aria-describedby="feedback ? id : undefined" :disabled="disabled" :title="feedback ? undefined : label" @click="activate" />
        <Button v-else :variant="error && !busy ? 'error' : 'primary'" :aria-label="label" :aria-busy="busy || undefined" :aria-describedby="feedback ? id : undefined" :disabled="disabled" :title="feedback ? undefined : label" @click="activate"><Spinner v-if="busy" inherit-color /><span v-else>Send</span></Button>
        <span v-if="error && !busy" class="error-badge" aria-hidden="true">!</span>
        <span v-if="feedback" :id="id" class="send-error" :class="{'is-open': hovered || focused || pinned}" role="tooltip">{{ feedback }}</span>
        <Dialog v-model:open="dialogOpen" title="Send failed" :description="error" close-label="Close dialog">
            <template #actions="{close}">
                <Button variant="text" data-send-close @click="close()">Close</Button>
                <Button variant="primary" data-send-retry @click="retry()">Retry</Button>
            </template>
        </Dialog>
    </span>
</template>
<style scoped>
.send-control { position: relative; display: inline-flex; flex: none; }
.send-control.explainable :deep(button:disabled) { pointer-events: none; }
.send-control.unavailable :deep(button:disabled) { color: var(--md-on-error-container); }
[data-theme="eink"] .send-control.unavailable :deep(button:disabled),
[data-profile="eink"] .send-control.unavailable :deep(button:disabled) { color: var(--md-on-surface); background: var(--md-surface); }
.send-control.armed :deep(.icon-button:not(:disabled)) { border-radius: var(--md-shape-small); background: var(--md-primary); color: var(--md-on-primary); }
/* The busy button is the only send-state indicator, so e-ink keeps it drawn. */
.send-control :deep(.icon-button[aria-busy="true"]:disabled) { visibility: visible; }
/* The pending send stays visible on e-ink, in solid ink rather than the dimmed disabled colour. */
[data-theme="eink"] .send-control :deep(.icon-button[aria-busy="true"]:disabled),
[data-profile="eink"] .send-control :deep(.icon-button[aria-busy="true"]:disabled) { color: var(--md-on-surface); background: var(--md-surface); }
.error-badge { position: absolute; top: 0; right: 0; min-width: var(--md-space-16); text-align: center; border-radius: var(--md-shape-full); background: var(--md-error); color: var(--md-on-error); font-size: var(--md-type-label-small-size); pointer-events: none; }
.send-error { position: absolute; bottom: var(--md-target-min); right: 0; width: max-content; max-width: min(80vw, var(--md-layout-content-max)); padding: var(--md-space-8); background: var(--md-surface-container-high); color: var(--md-on-surface); border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-small); box-shadow: var(--md-elevation-level-2); visibility: hidden; z-index: var(--md-layer-popover); }
.send-error.is-open { visibility: visible; }
</style>
