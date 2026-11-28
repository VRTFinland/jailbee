<script setup lang="ts">
import {nextTick, onBeforeUnmount, ref, useId, watch} from "vue"
import {useOverlayScope} from "./overlayScope"
import IconButton from "./IconButton.vue"
import Icon from "./Icon.vue"

const props = defineProps<{anchor: HTMLElement | null; title: string; pinned?: boolean}>()
const open = defineModel<boolean>("open", {default: false})
const emit = defineEmits<{enter: [element: HTMLElement]; leave: []; ready: [element: HTMLElement]; focusLeave: [event: FocusEvent]; focusEnter: []; dismiss: []}>()
function dismiss() { open.value = false; emit('dismiss') }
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
    const width = panel.getBoundingClientRect().width
    const below = window.innerHeight - box.bottom - 20
    const above = box.top - 20
    const useAbove = above > below
    const available = Math.max(48, useAbove ? above : below)
    const height = Math.min(panel.scrollHeight + 2, available)
    const left = Math.max(16, Math.min(box.left, window.innerWidth - width - 16))
    const top = useAbove ? Math.max(16, box.top - height - 4) : box.bottom + 4
    position.value = {left: `${left}px`, top: `${top}px`, maxHeight: `${available}px`}
}
function outside(event: Event) {
    const target = event.target as Node
    if (!content.value?.contains(target) && !props.anchor?.contains(target)) open.value = false
}
function key(event: KeyboardEvent) {
    if (event.key === "Escape") { dismiss(); event.preventDefault() }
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
    window.removeEventListener("resize", place)
    window.removeEventListener("scroll", place, true)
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
    window.addEventListener("resize", place)
    window.addEventListener("scroll", place, true)
})
onBeforeUnmount(() => { disposed = true; detach() })
</script>

<template>
    <Teleport to="body" v-if="open">
        <section ref="content" v-bind="scope" class="details-popover" :style="position" role="dialog" :aria-labelledby="titleId" aria-modal="false"
            @pointerenter="enter" @pointerleave="emit('leave')" @focusin="emit('focusEnter')" @focusout="blur">
            <header><h3 :id="titleId">{{ title }}</h3><Icon v-if="pinned" name="pin" size="small" label="Pinned" /><IconButton icon="close" label="Close container details" @click="dismiss" /></header>
            <slot />
        </section>
    </Teleport>
</template>

<style scoped>
.details-popover { position: fixed; z-index: var(--md-layer-popover); width: min(var(--md-layout-details-width), calc(100vw - var(--md-space-32))); max-height: calc(100dvh - var(--md-space-32)); overflow: auto; padding: var(--md-space-16); border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-large); background: var(--md-surface-container); color: var(--md-on-surface); font-family: var(--md-font-body); font-size: var(--md-type-body-medium-size); line-height: var(--md-type-body-medium-line-height); }
header { display: flex; justify-content: space-between; align-items: center; gap: var(--md-space-8); }
h3 { margin: 0; overflow-wrap: anywhere; font-size: var(--md-type-title-medium-size); }
</style>
