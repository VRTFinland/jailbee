<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch} from "vue"
import type {HistorySample} from "../../protocol"
import ResourceSparkline from "./ResourceSparkline.vue"

/**
 * A card figure that opens a small popover with that one metric's history
 * (hover, keyboard focus, long-press). The history is the card's own, the
 * same samples the container view charts; nothing is fetched.
 */
const props = defineProps<{metric: "cpu" | "memory"; history: HistorySample[]; percent?: number | null; usedBytes?: number | null; limitBytes?: number | null; limitCores?: number | null; parentTrigger?: boolean}>()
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
function hide() { clearTimeout(timer); mousePress = false; open.value = false }
function later(action: () => void, delay: number) { clearTimeout(timer); timer = setTimeout(action, delay) }
function enter(event: PointerEvent) { if (event.pointerType !== "touch") later(show, HOVER_DELAY) }
function leave(event: PointerEvent) { if (event.pointerType !== "touch") later(hide, HOVER_DELAY) }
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
    mousePress = true
    if (event.pointerType !== "touch") return
    pressing = true
    later(longPress, PRESS_DELAY)
}
function up() { mousePress = false; if (pressing) { pressing = false; if (!open.value) clearTimeout(timer) } }
function keydown(event: KeyboardEvent) { if (event.key === "Escape" && open.value) { event.stopPropagation(); hide() } }
function outside(event: PointerEvent) { if (!trigger.value?.contains(event.target as Node) && !(event.target as HTMLElement).closest?.("[data-metric-popover]")) hide() }
function watchOutside() { document.addEventListener("pointerdown", outside, true) }
function unwatchOutside() { document.removeEventListener("pointerdown", outside, true) }
watch(open, value => value ? watchOutside() : unwatchOutside())
onMounted(() => {
    if (!props.parentTrigger) return
    trigger.value?.parentElement?.addEventListener('focus', focused)
    trigger.value?.parentElement?.addEventListener('blur', hide)
    trigger.value?.parentElement?.addEventListener('keydown', keydown)
})
onBeforeUnmount(() => {
    trigger.value?.parentElement?.removeEventListener('focus', focused)
    trigger.value?.parentElement?.removeEventListener('blur', hide)
    trigger.value?.parentElement?.removeEventListener('keydown', keydown)
    clearTimeout(timer); unwatchOutside(); stopSwallowing()
})
</script>
<template>
    <span ref="trigger" class="metric-trigger" :class="{'ui-focus-ring': !parentTrigger}" data-metric-trigger :tabindex="parentTrigger ? undefined : 0" :aria-describedby="!parentTrigger && open ? id : undefined"
        @focus="!parentTrigger && focused()" @blur="!parentTrigger && hide()" @keydown="!parentTrigger && keydown($event)" @pointerenter="enter" @pointerleave="leave" @pointerdown="down" @pointerup="up" @pointercancel="up" @contextmenu="pressing && $event.preventDefault()"
        ><slot /></span>
    <Teleport to="body">
        <div v-if="open" :id="id" ref="popover" class="metric-popover" :data-metric-popover="metric" role="tooltip" :style="{top: `${position.top}px`, left: `${position.left}px`}"
            @pointerenter="keep" @pointerleave="leave"><ResourceSparkline :label="spec.label" :unit="spec.unit" :value="spec.value" :limit="spec.limit" :samples="spec.samples" /></div>
    </Teleport>
</template>
<style scoped>
.metric-trigger { display: inline-flex; align-items: center; gap: var(--md-space-4); border-radius: var(--md-shape-extra-small); touch-action: manipulation; -webkit-touch-callout: none; user-select: none; }
.metric-popover { position: fixed; z-index: var(--md-layer-popover); width: 17rem; max-width: calc(100vw - var(--md-space-16)); padding: var(--md-space-8) var(--md-space-12); box-sizing: border-box;
    background: var(--md-surface-container); color: var(--md-on-surface); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-small); font-family: var(--md-font-mono); }
.metric-popover :deep(figure) { margin: 0; }
</style>
