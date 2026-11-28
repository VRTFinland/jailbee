<script setup lang="ts">
import {nextTick, onBeforeUnmount, ref, useId, watch} from "vue"
import {useOverlayScope} from "./overlayScope"
import {viewportBounds, viewportListeners} from "./viewportPlacement"
import IconButton from "./IconButton.vue"
import Icon from "./Icon.vue"

const props = defineProps<{anchor: HTMLElement | null; title: string; pinned?: boolean; maximized?: boolean}>()
const open = defineModel<boolean>("open", {default: false})
const emit = defineEmits<{enter: [element: HTMLElement]; leave: []; ready: [element: HTMLElement]; focusLeave: [event: FocusEvent]; focusEnter: []; dismiss: []; maximize: []; restore: []}>()
function dismiss() { if (props.maximized) emit('restore'); else { open.value = false; emit('dismiss') } }
const content = ref<HTMLElement>()
const scopeAnchor = ref<HTMLElement>()
const scope = useOverlayScope(scopeAnchor, open)
const titleId = useId()
const position = ref<Record<string, string>>({})
let disposed = false
let resize: ResizeObserver | undefined
function place() {
    const box = (props.anchor?.closest('li') ?? props.anchor)?.getBoundingClientRect()
    const panel = content.value
    if (!box || !panel) return
    const v = viewportBounds()
    const margin = 16 * v.scale
    const gap = 4 * v.scale
    const width = Math.min(panel.getBoundingClientRect().width, v.right - v.left - 2 * margin)
    const below = v.bottom - margin - box.bottom - gap
    const above = box.top - v.top - margin - gap
    const useAbove = above > below
    const available = Math.max(0, useAbove ? above : below)
    const height = Math.min((panel.scrollHeight + 2) * v.scale, available)
    const left = Math.max(v.left + margin, Math.min(box.left, v.right - width - margin))
    const top = Math.max(v.top + margin, useAbove ? box.top - height - gap : box.bottom + gap)
    position.value = {left: `${left / v.scale}px`, top: `${top / v.scale}px`,
        maxWidth: `${width / v.scale}px`, maxHeight: `${available / v.scale}px`}
}
function outside(event: Event) {
    const target = event.target as Node
    if (!props.maximized && !content.value?.contains(target) && !props.anchor?.contains(target)) open.value = false
}
function key(event: KeyboardEvent) {
    if (event.key === "Escape") { if (props.maximized) emit('restore'); else dismiss(); event.preventDefault() }
    if (event.key === "Tab" && !event.shiftKey && document.activeElement === props.anchor) {
        content.value?.querySelector<HTMLElement>('button, a, [tabindex="0"]')?.focus()
        event.preventDefault()
    }
}
function enter() { if (content.value) emit('enter', content.value) }
function blur(event: FocusEvent) { emit('focusLeave', event) }
function detach() {
    resize?.disconnect()
    resize = undefined
    document.removeEventListener("pointerdown", outside)
    document.removeEventListener("keydown", key)
    viewportListeners(place, false)
}
watch(open, async value => {
    scopeAnchor.value = props.anchor ?? undefined
    detach()
    if (!value) return
    await nextTick()
    if (!open.value || disposed) return
    place()
    if (content.value) emit('ready', content.value)
    if (content.value && typeof ResizeObserver !== 'undefined') {
        resize = new ResizeObserver(place)
        resize.observe(content.value)
    }
    document.addEventListener("pointerdown", outside)
    document.addEventListener("keydown", key)
    viewportListeners(place, true)
}, {immediate: true})
watch(() => props.maximized, async value => {
    if (!value && open.value) { await nextTick(); place() }
})
onBeforeUnmount(() => { disposed = true; detach() })
</script>

<template>
    <Teleport to="body" v-if="open">
        <section ref="content" v-bind="scope" class="details-popover" :class="{maximized}" :style="maximized ? undefined : position" role="dialog" :aria-labelledby="titleId" aria-modal="false"
            @pointerenter="enter" @pointerleave="emit('leave')" @focusin="emit('focusEnter')" @focusout="blur">
            <header><h3 :id="titleId">{{ title }}</h3><Icon v-if="pinned" name="pin" size="small" label="Pinned" /><IconButton :icon="maximized ? 'collapse-content' : 'expand-content'" :label="maximized ? 'Restore container details' : 'Maximize container details'" @click="maximized ? emit('restore') : emit('maximize')" /><IconButton icon="close" label="Close container details" @click="dismiss" /></header>
            <slot />
        </section>
    </Teleport>
</template>

<style scoped>
.details-popover { position: fixed; z-index: var(--md-layer-popover); width: min(var(--md-layout-details-width), calc(100vw - var(--md-space-32))); max-height: calc(100dvh - var(--md-space-32)); overflow: auto; padding: var(--md-space-16); border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-large); background: var(--md-surface-container); color: var(--md-on-surface); font-family: var(--md-font-body); font-size: var(--md-type-body-medium-size); line-height: var(--md-type-body-medium-line-height); }
.details-popover.maximized { inset: 0; width: 100%; height: 100dvh; max-width: none; max-height: none; border-radius: 0; }
header { display: flex; justify-content: space-between; align-items: center; gap: var(--md-space-8); }
h3 { margin: 0; overflow-wrap: anywhere; font-size: var(--md-type-title-medium-size); }
</style>
