<script setup lang="ts">
import {onBeforeUnmount, ref, useId} from 'vue'
import Button from './Button.vue'
import IconButton from './IconButton.vue'

withDefaults(defineProps<{label: string; error?: string; description?: string; busy?: boolean; disabled?: boolean; iconOnly?: boolean}>(), {error: '', description: ''})
const emit = defineEmits<{click: []}>()
const id = useId()
const open = ref(false)
let timer: ReturnType<typeof setTimeout> | undefined
let longPressed = false
function cancelPress() { clearTimeout(timer) }
function beginPress(event: PointerEvent, error: string) {
    longPressed = false
    if (event.pointerType !== 'touch' || !error) return
    cancelPress()
    timer = setTimeout(() => { open.value = true; longPressed = true }, 500)
}
function activate() {
    if (longPressed) { longPressed = false; return }
    emit('click')
}
onBeforeUnmount(cancelPress)
</script>
<template>
    <span class="send-control" @mouseenter="open = true" @mouseleave="open = false" @focusin="open = true" @focusout="open = false" @pointerdown="beginPress($event, error)" @pointerup="cancelPress" @pointercancel="cancelPress" @pointermove="cancelPress">
        <IconButton v-if="iconOnly" icon="page-up" target="phone-row" :label="label" :variant="error ? 'error' : 'tonal'" :aria-busy="busy || undefined" :aria-describedby="error || description ? id : undefined" :disabled="disabled" @click="activate" />
        <Button v-else :variant="error ? 'error' : 'primary'" :aria-label="label" :title="label" :aria-busy="busy || undefined" :aria-describedby="error || description ? id : undefined" :disabled="disabled" @click="activate">Send</Button>
        <span v-if="error" class="error-badge" aria-hidden="true">!</span>
        <span v-if="error || description" :id="id" class="send-error" :class="{'is-open': open}" role="tooltip">{{ error || description }}</span>
    </span>
</template>
<style scoped>
.send-control { position: relative; display: inline-flex; flex: none; }
/* The busy button is the only send-state indicator, so e-ink keeps it drawn. */
.send-control :deep(.icon-button[aria-busy="true"]:disabled) { visibility: visible; }
.error-badge { position: absolute; top: 0; right: 0; min-width: var(--md-space-16); text-align: center; border-radius: var(--md-shape-full); background: var(--md-error); color: var(--md-on-error); font-size: var(--md-type-label-small-size); pointer-events: none; }
.send-error { position: absolute; bottom: var(--md-target-min); right: 0; width: max-content; max-width: min(80vw, var(--md-layout-content-max)); padding: var(--md-space-8); background: var(--md-surface-container-high); color: var(--md-on-surface); border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-small); box-shadow: var(--md-elevation-level-2); visibility: hidden; z-index: var(--md-layer-popover); }
.send-error.is-open, .send-control:hover .send-error, .send-control:focus-within .send-error { visibility: visible; }
</style>
