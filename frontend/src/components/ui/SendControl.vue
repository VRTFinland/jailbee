<script setup lang="ts">
import {ref, useId, watch} from 'vue'
import Button from './Button.vue'
import Dialog from './Dialog.vue'
import IconButton from './IconButton.vue'

const props = withDefaults(defineProps<{label: string; error?: string; description?: string; busy?: boolean; disabled?: boolean; iconOnly?: boolean; armed?: boolean}>(), {error: '', description: ''})
const emit = defineEmits<{click: []}>()
const id = useId()
const open = ref(false)
const dialogOpen = ref(false)
let touched = false
// A tap in the error state explains the error instead of resending: the user decides in the dialog.
function track(event: PointerEvent) { touched = event.pointerType === 'touch' }
function activate() {
    if (touched && props.error) { touched = false; dialogOpen.value = true; return }
    touched = false
    emit('click')
}
function retry() { dialogOpen.value = false; emit('click') }
watch(() => props.error, error => { if (!error) dialogOpen.value = false })
</script>
<template>
    <span class="send-control" :class="{armed}" @mouseenter="open = true" @mouseleave="open = false" @focusin="open = true" @focusout="open = false" @pointerdown="track">
        <IconButton v-if="iconOnly" :icon="armed ? 'success' : 'page-up'" target="phone-row" :label="label" :variant="error ? 'error' : 'tonal'" :aria-busy="busy || undefined" :aria-describedby="error || description ? id : undefined" :disabled="disabled" @click="activate" />
        <Button v-else :variant="error ? 'error' : 'primary'" :aria-label="label" :title="label" :aria-busy="busy || undefined" :aria-describedby="error || description ? id : undefined" :disabled="disabled" @click="activate">Send</Button>
        <span v-if="error" class="error-badge" aria-hidden="true">!</span>
        <span v-if="error || description" :id="id" class="send-error" :class="{'is-open': open}" role="tooltip">{{ error || description }}</span>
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
.send-control.armed :deep(.icon-button:not(:disabled)) { border-radius: var(--md-shape-small); background: var(--md-primary); color: var(--md-on-primary); }
/* The busy button is the only send-state indicator, so e-ink keeps it drawn. */
.send-control :deep(.icon-button[aria-busy="true"]:disabled) { visibility: visible; }
/* The pending send stays visible on e-ink, in solid ink rather than the dimmed disabled colour. */
[data-theme="eink"] .send-control :deep(.icon-button[aria-busy="true"]:disabled),
[data-profile="eink"] .send-control :deep(.icon-button[aria-busy="true"]:disabled) { color: var(--md-on-surface); }
.error-badge { position: absolute; top: 0; right: 0; min-width: var(--md-space-16); text-align: center; border-radius: var(--md-shape-full); background: var(--md-error); color: var(--md-on-error); font-size: var(--md-type-label-small-size); pointer-events: none; }
.send-error { position: absolute; bottom: var(--md-target-min); right: 0; width: max-content; max-width: min(80vw, var(--md-layout-content-max)); padding: var(--md-space-8); background: var(--md-surface-container-high); color: var(--md-on-surface); border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-small); box-shadow: var(--md-elevation-level-2); visibility: hidden; z-index: var(--md-layer-popover); }
.send-error.is-open, .send-control:hover .send-error, .send-control:focus-within .send-error { visibility: visible; }
</style>
