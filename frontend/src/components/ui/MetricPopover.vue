<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, ref, useId, watch} from "vue"
import type {HistorySample} from "../../protocol"
import ResourceSparkline from "./ResourceSparkline.vue"

/**
 * One metric's history from the same samples as the container view.
 * Standalone figures preview on hover, focus or long-press. A card's
 * navigation target previews only with Shift, without intercepting clicks.
 */
defineOptions({inheritAttrs: false})
const props = defineProps<{metric: "cpu" | "memory"; history: HistorySample[]; percent?: number | null; usedBytes?: number | null; limitBytes?: number | null; limitCores?: number | null; shiftPreview?: boolean}>()
const emit = defineEmits<{preview: []}>()
const HOVER_DELAY = 250
const PRESS_DELAY = 500
const open = ref(false)
const trigger = ref<HTMLElement | null>(null)
const popover = ref<HTMLElement | null>(null)
const position = ref({top: 0, left: 0})
const id = useId()
let timer: ReturnType<typeof setTimeout> | undefined
let pressing = false
const mib = (value: number | null | undefined) => value == null ? null : value / 1048576
const spec = computed(() => props.metric === "cpu"
    ? {label: "CPU", unit: "%", value: props.percent ?? null, limit: props.limitCores == null ? null : props.limitCores * 100,
        samples: props.history.map(s => ({at: s.at, value: s.cpu_percent}))}
    : {label: "MEM", unit: "MiB", value: mib(props.usedBytes), limit: mib(props.limitBytes),
        samples: props.history.map(s => ({at: s.at, value: mib(s.memory_bytes)}))})
/** Gap below the figure and minimum distance to the viewport edge, in CSS px (the --md-space-4 and --md-space-8 steps). */
const GAP = 4
const EDGE = 8
async function show() {
    clearTimeout(timer)
    const box = trigger.value?.getBoundingClientRect()
    if (box) position.value = {top: box.bottom + GAP, left: Math.max(EDGE, box.left)}
    open.value = true
    await nextTick()
    // Clamp with the popover's own rendered width, so the CSS width stays the only source.
    const width = popover.value?.offsetWidth ?? 0
    if (box) position.value = {...position.value, left: Math.max(EDGE, Math.min(box.left, window.innerWidth - width - EDGE))}
}
/** Keyboard focus shows the popover. A pointer press (mouse, pen or a touch tap) focuses too but must not: the popover would swallow the click, and touch opens it by long-press only. */
let mousePress = false
function focused() {
    if (mousePress) return
    show()
}
function keep() { clearTimeout(timer) }
let hoverPreview = false
function hide() { clearTimeout(timer); mousePress = false; hoverPreview = false; open.value = false }
function later(action: () => void, delay: number) { clearTimeout(timer); timer = setTimeout(action, delay) }
function preview(fromHover: boolean) {
    hoverPreview = fromHover
    emit('preview')
    void show()
}
function hoverKeydown(event: KeyboardEvent) {
    if (event.key === 'Shift' && !event.repeat) {
        // A preview under the pointer takes precedence over a different focused metric.
        event.stopPropagation()
        preview(true)
    } else if (event.key === 'Escape' && hoverPreview) {
        event.preventDefault()
        event.stopPropagation()
        hide()
    }
}
function hoverKeyup(event: KeyboardEvent) {
    if (event.key === 'Shift' && hoverPreview) hide()
}
function endHover() {
    window.removeEventListener('keydown', hoverKeydown, true)
    window.removeEventListener('keyup', hoverKeyup)
    window.removeEventListener('blur', endHover)
    if (hoverPreview) hide()
    hoverPreview = false
}
function enter(event: PointerEvent) {
    if (!props.shiftPreview) {
        if (event.pointerType !== 'touch') later(show, HOVER_DELAY)
        return
    }
    if (event.pointerType !== 'mouse') return
    window.addEventListener('keydown', hoverKeydown, true)
    window.addEventListener('keyup', hoverKeyup)
    window.addEventListener('blur', endHover)
    if (event.shiftKey) preview(true)
}
function leave(event: PointerEvent) {
    if (props.shiftPreview) endHover()
    else if (event.pointerType !== 'touch') later(hide, HOVER_DELAY)
}
/**
 * The click a browser synthesises when the finger lifts after a long-press that opened the popover.
 * It would reach the row's click handling (details panel, which closes the popover), so one
 * document-level capture listener, installed when the press opens the popover, swallows it.
 */
const SWALLOW_MS = 700
let swallowTimer: ReturnType<typeof setTimeout> | undefined
function swallowClick(event: MouseEvent) { event.preventDefault(); event.stopImmediatePropagation(); stopSwallowing() }
function stopSwallowing() { clearTimeout(swallowTimer); document.removeEventListener("click", swallowClick, true) }
function swallowNextClick() {
    stopSwallowing()
    document.addEventListener("click", swallowClick, true)
    swallowTimer = setTimeout(stopSwallowing, SWALLOW_MS)
}
function longPress() { show(); swallowNextClick() }
function down(event: PointerEvent) {
    if (props.shiftPreview) { hide(); return }
    mousePress = true
    if (event.pointerType !== "touch") return
    pressing = true
    later(longPress, PRESS_DELAY)
}
function up() { mousePress = false; if (pressing) { pressing = false; if (!open.value) clearTimeout(timer) } }
function keydown(event: KeyboardEvent) {
    if (props.shiftPreview && event.key === 'Shift' && !event.repeat) {
        event.stopPropagation()
        preview(false)
    } else if (event.key === 'Escape' && open.value) {
        event.preventDefault()
        event.stopPropagation()
        hide()
    }
}
function outside(event: PointerEvent) { if (!trigger.value?.contains(event.target as Node) && !(event.target as HTMLElement).closest?.("[data-metric-popover]")) hide() }
function watchOutside() { document.addEventListener("pointerdown", outside, true) }
function unwatchOutside() { document.removeEventListener("pointerdown", outside, true) }
watch(open, value => value ? watchOutside() : unwatchOutside())
onBeforeUnmount(() => {
    endHover(); clearTimeout(timer); unwatchOutside(); stopSwallowing()
})
</script>
<template>
    <span ref="trigger" v-bind="$attrs" :class="{'metric-trigger ui-focus-ring': !shiftPreview}" data-metric-trigger tabindex="0" :aria-describedby="open ? id : undefined"
        @focus="!shiftPreview && focused()" @blur="hide()" @keydown="keydown" @pointerenter="enter" @pointerleave="leave" @pointerdown="down" @pointerup="up" @pointercancel="up" @contextmenu="pressing && $event.preventDefault()"
        >
        <slot />
        <Teleport to="body">
            <div v-if="open" :id="id" ref="popover" class="metric-popover" :class="{'shift-preview': shiftPreview}" :data-metric-popover="metric" role="tooltip" :style="{top: `${position.top}px`, left: `${position.left}px`}"
                @pointerenter="keep" @pointerleave="leave"><ResourceSparkline :label="spec.label" :unit="spec.unit" :value="spec.value" :limit="spec.limit" :samples="spec.samples" /></div>
        </Teleport>
    </span>
</template>
<style scoped>
.metric-trigger { display: inline-flex; align-items: center; gap: var(--md-space-4); border-radius: var(--md-shape-extra-small); touch-action: manipulation; -webkit-touch-callout: none; user-select: none; }
.metric-popover { position: fixed; z-index: var(--md-layer-popover); width: 17rem; max-width: calc(100vw - var(--md-space-16)); padding: var(--md-space-8) var(--md-space-12); box-sizing: border-box;
    background: var(--md-surface-container); color: var(--md-on-surface); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-small); font-family: var(--md-font-mono); }
.metric-popover.shift-preview { pointer-events: none; }
.metric-popover :deep(figure) { margin: 0; }
</style>
