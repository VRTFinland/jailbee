<script setup lang="ts">
// A docked details pane on the right of a table or under it. It owns the
// separator (pointer drag and keyboard resize), the collapse button and the
// clamp to [min, max]; the caller owns the persisted size and the content.
import {computed, onBeforeUnmount, ref, watch} from "vue"
import {rootZoom} from "../composables/rootZoom"
import IconButton from "./ui/IconButton.vue"

const props = withDefaults(defineProps<{
    side: "right" | "bottom"
    /** The chosen size in CSS pixels: width on the right, height at the bottom. */
    size: number
    min: number
    max: number
    id: string
    label: string
    collapseLabel?: string
}>(), {collapseLabel: "Collapse details"})
const emit = defineEmits<{
    /** A finished resize: drag release or a resize key, already clamped. */
    resize: [size: number]
    collapse: []
}>()

const KEY_STEP = 16
const pane = ref<HTMLElement>()
/** The scrolling body: kept across a side change, so its scroll position is too. */
const element = ref<HTMLElement>()
const draft = ref<number | null>(null)
const clamp = (value: number) => Math.round(Math.max(props.min, Math.min(props.max, value)))
const shown = computed(() => clamp(draft.value ?? props.size))
const horizontal = computed(() => props.side === "right")
const paneStyle = computed(() => horizontal.value ? {width: `${shown.value}px`} : {height: `${shown.value}px`})

let stopResize: (() => void) | undefined
onBeforeUnmount(() => stopResize?.())
watch(() => props.side, () => stopResize?.())

function startResize(event: PointerEvent) {
    if (event.button !== 0) return
    stopResize?.()
    const axis = (e: PointerEvent) => horizontal.value ? e.clientX : e.clientY
    const start = axis(event)
    const rect = pane.value?.getBoundingClientRect()
    const measured = rect ? (horizontal.value ? rect.width : rect.height) : 0
    const zoom = rootZoom()
    const initial = measured ? measured / zoom : props.size
    // The separator is on the table-facing edge: moving it away from the pane grows the pane.
    const proposed = (e: PointerEvent) => clamp(initial + (start - axis(e)) / zoom)
    const move = (e: PointerEvent) => {
        if (e.pointerId === event.pointerId) draft.value = proposed(e)
    }
    const release = (e: PointerEvent) => {
        if (e.pointerId !== event.pointerId) return
        const moved = draft.value !== null
        const size = proposed(e)
        stopResize?.()
        if (moved) emit("resize", size)
    }
    const cancel = (e: PointerEvent) => {
        if (e.pointerId === event.pointerId) stopResize?.()
    }
    stopResize = () => {
        draft.value = null
        window.removeEventListener("pointermove", move)
        window.removeEventListener("pointerup", release)
        window.removeEventListener("pointercancel", cancel)
        stopResize = undefined
    }
    window.addEventListener("pointermove", move)
    window.addEventListener("pointerup", release)
    window.addEventListener("pointercancel", cancel)
}

function resizeKey(event: KeyboardEvent) {
    if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing) return
    const [grow, shrink] = horizontal.value ? ["ArrowLeft", "ArrowRight"] : ["ArrowUp", "ArrowDown"]
    const sizes: Record<string, number> = {
        [grow]: shown.value + KEY_STEP, [shrink]: shown.value - KEY_STEP,
        Home: props.min, End: props.max,
    }
    if (!Object.hasOwn(sizes, event.key)) return
    event.preventDefault()
    stopResize?.()
    emit("resize", clamp(sizes[event.key]))
}

defineExpose({element})
</script>

<template>
    <aside :id="id" ref="pane" class="details-pane" :class="side" :aria-label="label" :style="paneStyle">
        <div class="resize ui-focus-ring" role="separator" tabindex="0" :aria-orientation="horizontal ? 'vertical' : 'horizontal'"
            :aria-label="`Resize ${label.toLowerCase()}`" :aria-controls="id" :aria-valuemin="min"
            :aria-valuemax="max" :aria-valuenow="shown" :aria-valuetext="`${shown} pixels`"
            @pointerdown.prevent="startResize" @keydown="resizeKey" />
        <div ref="element" class="pane-body">
            <IconButton class="pane-toggle" icon="collapse-content" :label="collapseLabel" @click="emit('collapse')" />
            <slot />
        </div>
    </aside>
</template>

<style scoped>
/* The separator sits outside the scrolling body, so it stays on the edge while details scroll. */
.details-pane { position: relative; flex: none; min-height: 0; display: flex; flex-direction: column; border: 1px solid var(--md-outline); background: var(--md-surface-container-low); }
.pane-body { flex: 1 1 auto; min-height: 0; overflow-y: auto; padding: var(--md-space-16); }
.details-pane.right { margin-inline-start: var(--pane-gap, var(--md-space-16)); }
.details-pane.bottom { margin-block-start: var(--pane-gap, var(--md-space-16)); }
.resize { position: absolute; z-index: var(--md-layer-raised); touch-action: none; }
.right > .resize { inset: 0 auto 0 0; width: var(--md-space-8); cursor: col-resize; }
.bottom > .resize { inset: 0 0 auto; height: var(--md-space-8); cursor: row-resize; }
.pane-toggle { float: right; }
</style>
