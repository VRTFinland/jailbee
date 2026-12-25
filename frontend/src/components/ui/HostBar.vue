<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch} from 'vue'
import {useDashboard} from '../../dashboard'
import type {ContainerRow, HostHistory, HostHistoryError, HostHistorySample, HostSegment, HostStatus} from '../../protocol'
import ContainerCard from './ContainerCard.vue'
import LoadHistoryChart from './LoadHistoryChart.vue'
import Icon from './Icon.vue'
import type {IconName} from './material-symbols/paths'

// `history` answers a host history request; it defaults to the dashboard's, and the gallery seeds one.
type HistorySource = (metric: string, receive: (reply: HostHistory | HostHistoryError) => void, pool?: string) => () => void
const props = withDefaults(defineProps<{host: HostStatus; containers?: ContainerRow[]; history?: HistorySource}>(), {containers: () => [], history: undefined})
const topCpu = computed(() => props.containers.filter(row => row.state === 'Running' && row.card?.cpu.percent != null).slice().sort((a, b) => (b.card?.cpu.percent ?? -1) - (a.card?.cpu.percent ?? -1) || a.name.localeCompare(b.name)).slice(0, 5))
const topMemory = computed(() => props.containers.filter(row => row.state === 'Running' && row.card?.memory.used_bytes != null).slice().sort((a, b) => (b.card?.memory.used_bytes ?? -1) - (a.card?.memory.used_bytes ?? -1) || a.name.localeCompare(b.name)).slice(0, 5))
const hasHistoryPopover = ref(false)
const rankedRows = computed(() => openSegment.value?.kind === 'load' ? topCpu.value : topMemory.value)
const rankedMetric = computed(() => openSegment.value?.kind === 'load' ? 'cpu' : 'memory')
const rankedScale = computed(() => Math.max(rankedMetric.value === 'cpu' ? 100 : 1, ...rankedRows.value.map(row => rankedMetric.value === 'cpu' ? row.card?.cpu.percent ?? 0 : row.card?.memory.used_bytes ?? 0)))

const ICONS: Record<HostSegment['kind'], IconName> = {mem: 'memory', swap: 'swap-horiz', load: 'speed', pool: 'layers', root: 'hard-drive'}
const NAMES: Record<HostSegment['kind'], string> = {mem: 'Memory', swap: 'Swap', load: 'Load over CPU cores', pool: 'Pool', root: 'Disk'}
// What a warn or crit level means for each kind (memory and disks are classified by their free share).
const SHORTAGE: Record<HostSegment['kind'], string> = {mem: 'free memory', swap: 'free swap', load: '', pool: 'free space', root: 'free space'}

function levelText(seg: HostSegment): string {
    if (seg.level === 'ok') return 'ok'
    if (seg.kind === 'load') return seg.level === 'crit' ? 'very high load' : 'high load'
    return `${seg.level === 'crit' ? 'very low' : 'low'} ${SHORTAGE[seg.kind]}`
}

// The server's compact sizes ("14.0G/16.0G") spelled out with binary units,
// sharing the unit when both sides have it: "14.0 / 16.0 GiB".
const UNITS: Record<string, string> = {B: 'B', K: 'KiB', M: 'MiB', G: 'GiB', T: 'TiB', P: 'PiB'}
function sizes(text: string): string {
    const parts = text.split('/').map(part => /^([\d.]+)([BKMGTP])$/.exec(part.trim()))
    if (parts.length !== 2 || !parts[0] || !parts[1]) return text
    const [[, used, usedUnit], [, total, totalUnit]] = parts as RegExpExecArray[]
    return usedUnit === totalUnit
        ? `${used} / ${total} ${UNITS[totalUnit]}`
        : `${used} ${UNITS[usedUnit]} / ${total} ${UNITS[totalUnit]}`
}

// Metric name, its share, the full figure and the server-classified level,
// e.g. "Memory 88 % · 14.0 / 16.0 GiB · low free memory".
function tip(seg: HostSegment): string {
    const name = (seg.kind === 'pool' || seg.kind === 'root') && seg.label !== NAMES[seg.kind] ? `${NAMES[seg.kind]} ${seg.label}` : NAMES[seg.kind]
    const head = seg.fraction === null ? `${name} ${seg.text}` : `${name} ${Math.round(seg.fraction * 100)} % · ${sizes(seg.text)}`
    return `${head} · ${levelText(seg)}`
}

const popoverId = useId()
const isRanked = (seg: HostSegment) => seg.kind === 'load' || seg.kind === 'mem'
const hasHistory = (_seg: HostSegment) => true
const bar = ref<HTMLElement | null>(null)
const wrap = ref<HTMLElement | null>(null)
const tooltip = ref<HTMLElement | null>(null)
// The open tooltip and the roving tab stop follow a metric, not a position:
// a swap segment appearing or going must not move them to a neighbour.
const key = (seg: HostSegment) => `${seg.kind}:${seg.label}`
const openKey = ref<string | null>(null)
const focusKey = ref<string | null>(null)
const openSegment = computed(() => props.host.segments.find(seg => key(seg) === openKey.value) ?? null)
const tabStop = computed(() => props.host.segments.some(seg => key(seg) === focusKey.value) ? focusKey.value : props.host.segments[0] ? key(props.host.segments[0]) : null)
const left = ref(0)
const blockRoom = ref<number>()
const scrollPopover = ref(false)
watch(tooltip, (panel, _, onCleanup) => {
    scrollPopover.value = false
    if (!hasHistoryPopover.value || !panel || typeof ResizeObserver === 'undefined') return
    // Only make it a scroll container when the available height clips content.
    const observer = new ResizeObserver(() => { scrollPopover.value = panel.scrollHeight > panel.clientHeight })
    observer.observe(panel)
    onCleanup(() => observer.disconnect())
})
// A press focuses the segment before its click: that focus must not open the
// tooltip the click then toggles. A touch also fires an emulated mouseenter
// just before its click, which must not open what the same tap then closes.
const EMULATED_MOUSE_MS = 1000
let pressing = false
let lastPointer = ''
let lastTouch = 0

function segmentElement(k: string): HTMLElement | null {
    return bar.value?.querySelector<HTMLElement>(`[data-key="${CSS.escape(k)}"]`) ?? null
}
function fitPopover() {
    const panel = tooltip.value
    if (!hasHistoryPopover.value || !panel) return
    blockRoom.value = Math.max(0, window.innerHeight - Math.max(0, panel.getBoundingClientRect().top))
}
async function place() {
    await nextTick()
    if (!openKey.value) return
    fitPopover()
    const width = tooltip.value?.offsetWidth ?? 0
    const room = bar.value?.clientWidth ?? 0
    left.value = Math.max(0, Math.min(segmentElement(openKey.value)?.offsetLeft ?? 0, room - width))
}
// Each ranked popover fetches its own metric on open. Without a source
// (isolated tests) there is no chart.
const dashboard = useDashboard()
const historySource = computed<HistorySource | null>(() => props.history ?? (dashboard ? dashboard.hostHistory.bind(dashboard) : null))
const chart = ref<{samples: HostHistorySample[] | null; cpus: HostHistorySample[]; capacity: HostHistorySample[]; error: string | null; now: number} | null>(null)
let cancelHistory = () => {}
// A source that cannot cancel may still answer an earlier request.
let historyRequest: object | null = null
function fetchHistory(metric: 'load1' | 'memory' | 'swap' | 'pool' | 'root', pool?: string) {
    dropHistory()
    const source = historySource.value
    if (!source) return
    const request = {}
    historyRequest = request
    chart.value = {samples: null, cpus: [], capacity: [], error: null, now: Date.now()}
    cancelHistory = source(metric, reply => {
        if (historyRequest !== request || (reply.type === 'host_history' && reply.metric !== metric)) return
        // The chart ends at the host's clock, not the browser's.
        const hostNow = reply.type === 'host_history' ? Date.parse(reply.now) : NaN
        chart.value = reply.type === 'host_history'
            ? {samples: reply.samples, cpus: reply.cpus, capacity: reply.capacity_bytes ?? [], error: null, now: Number.isFinite(hostNow) ? hostNow : Date.now()}
            : {samples: [], cpus: [], capacity: [], error: `${{memory: 'Memory', swap: 'Swap', load1: 'Load', pool: 'Pool', root: 'Disk'}[metric]} history unavailable`, now: Date.now()}
    }, pool)
}
function dropHistory() { historyRequest = null; cancelHistory(); cancelHistory = () => {}; chart.value = null }
function show(seg: HostSegment, ranked = false) {
    const alreadyOpen = hasHistoryPopover.value && openKey.value === key(seg)
    hasHistoryPopover.value = ranked
    openKey.value = key(seg)
    if (ranked && !alreadyOpen) fetchHistory(seg.kind === 'load' ? 'load1' : seg.kind === 'mem' ? 'memory' : seg.kind, seg.kind === 'pool' ? seg.pool ?? undefined : undefined)
    else if (!ranked) dropHistory()
    void place()
}
function hide() { hasHistoryPopover.value = false; openKey.value = null; dropHistory() }
// The metric it named is gone: close; otherwise follow the segment to its new place.
watch(() => props.host.segments.map(key).join('|'), () => {
    if (openKey.value && !openSegment.value) hide()
    else void place()
})
function onPointerdown(event: PointerEvent) {
    pressing = true
    lastPointer = event.pointerType || 'mouse'
    if (lastPointer !== 'mouse') lastTouch = Date.now()
}
function onMouseenter(seg: HostSegment) {
    if (Date.now() - lastTouch < EMULATED_MOUSE_MS || hasHistoryPopover.value) return
    show(seg)
}
function onFocus(seg: HostSegment) {
    focusKey.value = key(seg)
    const pressed = pressing
    pressing = false
    if (!pressed && !hasHistoryPopover.value) show(seg)
}
function onClick(seg: HostSegment) {
    pressing = false
    if (hasHistory(seg)) {
        if (hasHistoryPopover.value && openKey.value === key(seg)) hide()
        else show(seg, true)
    } else if (lastPointer !== 'mouse') {
        if (openKey.value === key(seg)) hide()
        else show(seg)
    }
}
function onBlur(seg: HostSegment, event: FocusEvent) {
    if (hasHistoryPopover.value && wrap.value?.contains(event.relatedTarget as Node | null)) return
    if (openKey.value === key(seg)) hide()
}
function onMouseleave(seg: HostSegment) {
    if (!hasHistoryPopover.value && openKey.value === key(seg) && document.activeElement !== segmentElement(key(seg))) hide()
}
// One tab stop for the row; arrows, Home and End move between segments.
function onKeydown(event: KeyboardEvent, index: number) {
    const current = props.host.segments[index]
    if (current && hasHistory(current) && (event.key === 'Enter' || event.key === ' ')) {
        event.preventDefault()
        if (hasHistoryPopover.value && openKey.value === key(current)) hide()
        else show(current, true)
        return
    }
    const last = props.host.segments.length - 1
    const target = {ArrowRight: Math.min(last, index + 1), ArrowLeft: Math.max(0, index - 1), Home: 0, End: last}[event.key]
    if (target === undefined) return
    event.preventDefault()
    const seg = props.host.segments[target]
    if (seg) segmentElement(key(seg))?.focus()
}
function onEscape(event: KeyboardEvent) {
    if (openKey.value === null) return
    event.stopPropagation()
    const restore = tooltip.value?.contains(document.activeElement) ? segmentElement(openKey.value) : null
    if (restore) {
        pressing = true
        restore.focus()
        pressing = false
    }
    hide()
}
// A tap elsewhere closes a tapped tooltip (touch moves no focus on a plain tap).
function onDocumentPointerdown(event: PointerEvent) {
    if (openKey.value !== null && !wrap.value?.contains(event.target as Node)) hide()
}
function onResize() { void place() }
onMounted(() => {
    document.addEventListener('pointerdown', onDocumentPointerdown)
    window.addEventListener('resize', onResize)
    window.addEventListener('scroll', fitPopover, {passive: true})
})
onBeforeUnmount(() => {
    document.removeEventListener('pointerdown', onDocumentPointerdown)
    window.removeEventListener('resize', onResize)
    window.removeEventListener('scroll', fitPopover)
    dropHistory()
})
</script>
<template>
    <div ref="wrap" class="host-bar-wrap">
        <ul ref="bar" class="host-bar" aria-label="Host status" @keydown.esc="onEscape">
            <li v-for="(seg, index) in props.host.segments" :key="key(seg)" class="host-item" :class="{'host-item-load': seg.kind === 'load'}">
            <div :data-key="key(seg)"
                class="host-segment" :class="{'ui-state-layer': hasHistory(seg)}" :data-kind="seg.kind" :data-level="seg.level" :tabindex="key(seg) === tabStop ? 0 : -1"
                :aria-label="tip(seg)" :role="hasHistory(seg) ? 'button' : undefined"
                :aria-expanded="hasHistory(seg) ? hasHistoryPopover && key(seg) === openKey : undefined" :aria-controls="hasHistory(seg) && hasHistoryPopover && key(seg) === openKey ? popoverId : undefined"
                @pointerdown="onPointerdown" @mouseenter="onMouseenter(seg)" @mouseleave="onMouseleave(seg)"
                @focus="onFocus(seg)" @blur="onBlur(seg, $event)" @click="onClick(seg)" @keydown="onKeydown($event, index)"
            >
                <span v-if="seg.fraction !== null" class="host-fill" aria-hidden="true" :style="{width: `${Math.round(seg.fraction * 100)}%`}" />
                <Icon :name="ICONS[seg.kind]" size="extra-small" class="host-icon" />
                <span class="host-full" aria-hidden="true">{{ seg.text }}</span>
                <span class="host-short" aria-hidden="true">{{ seg.short }}</span>
            </div>
            </li>
        </ul>
        <div v-if="hasHistoryPopover && openSegment" :id="popoverId" ref="tooltip" class="host-popover" :class="{'host-popover-scroll': scrollPopover}" role="region" :aria-label="tip(openSegment)" :style="{left: `${left}px`, maxBlockSize: blockRoom === undefined ? undefined : `${blockRoom}px`}" @focusout="!wrap?.contains($event.relatedTarget as Node | null) && hide()" @keydown.esc="onEscape">
            <LoadHistoryChart v-if="chart" :key="openSegment.kind" :samples="chart.samples" :cpus="chart.cpus" :capacity="openSegment.kind !== 'load' ? chart.capacity : undefined" :metric="openSegment.kind === 'mem' || openSegment.kind === 'load' ? 'memory' : openSegment.kind" :level="openSegment.level" :now="chart.now" :error="chart.error" />
            <div v-if="isRanked(openSegment)" class="host-summary">{{ tip(openSegment) }}</div>
            <ContainerCard v-for="row in isRanked(openSegment) ? rankedRows : []" :key="row.name" :row="row" density="row" :metric="rankedMetric" :metric-scale="rankedScale" @navigate="hide" />
        </div>
        <div v-else-if="openSegment" ref="tooltip" class="host-tooltip" role="tooltip" aria-hidden="true" :style="{left: `${left}px`}">{{ tip(openSegment) }}</div>
    </div>
</template>
<style src="./state-layer.css"></style>
<style scoped>
/* One compact row of chips sharing the full width: a translucent level fill
   behind a centred monospace figure, the kind's icon at the left edge. */
.host-bar-wrap { position: relative; }
.host-bar { display: flex; gap: var(--host-chip-gap); box-sizing: border-box; margin: 0; padding: var(--md-load-chip-inset) var(--host-chip-gap); height: var(--host-row-height); list-style: none; }
.host-item { display: flex; flex: 1 1 calc(var(--md-space-4) + var(--host-figure-start)); min-width: 0; }
.host-item-load { flex-grow: 0.7; }
.host-segment { position: relative; display: flex; flex: 1 1 0; align-items: center; justify-content: center; min-width: 0; padding: 0 var(--md-space-4) 0 var(--host-figure-start); overflow: hidden; white-space: nowrap; border-radius: var(--host-chip-radius); background: var(--md-surface-container-highest); color: var(--md-on-surface); font: 500 var(--host-figure-size) / 1 var(--md-font-mono); cursor: default; }
.host-segment[role="button"] { cursor: pointer; }
.host-segment:focus-visible { outline: var(--md-focus-ring-width) solid var(--md-primary); outline-offset: calc(-1 * var(--md-focus-ring-width)); }
.host-fill { position: absolute; inset: 0 auto 0 0; background: color-mix(in srgb, var(--md-indicator-load-ok) var(--md-load-ok-mix), transparent); }
.host-segment[data-level="warn"] .host-fill { background: color-mix(in srgb, var(--md-indicator-load-mid) var(--md-load-warn-mix), transparent); }
.host-segment[data-level="crit"] .host-fill { background: color-mix(in srgb, var(--md-indicator-load-hi) var(--md-load-crit-mix), transparent); }
.host-full, .host-short { position: relative; }
.host-icon.host-icon { position: absolute; left: var(--host-icon-start); top: 0; bottom: 0; width: var(--host-icon-size); height: var(--host-icon-size); margin-block: auto; opacity: 0.85; }
.host-short { display: none; }
.host-popover { position: absolute; top: var(--host-row-height); z-index: var(--md-layer-popover); min-width: min(100%, var(--md-layout-details-width)); max-width: 100%; background: var(--md-surface-container); color: var(--md-on-surface); border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-extra-small); box-shadow: var(--md-elevation-level-2); }
.host-popover-scroll { overflow-y: auto; overscroll-behavior-y: contain; }
.host-summary { padding: var(--md-space-8); font-size: var(--md-type-label-medium-size); }
.host-tooltip { position: absolute; top: calc(var(--host-row-height) + var(--md-space-4)); z-index: var(--md-layer-popover); padding: var(--host-tooltip-pad-block) var(--md-space-8); border-radius: var(--host-tooltip-radius); background: var(--md-on-surface); color: var(--md-surface); box-shadow: var(--md-elevation-level-2); font-size: var(--md-type-label-medium-size); line-height: 1.35; width: max-content; max-width: 100%; box-sizing: border-box; pointer-events: none; }
/* Difference blending inverts the figure exactly at the solid fill edge. */
@scope ([data-theme="eink"]) to ([data-theme]) {
    .host-segment { background: var(--md-indicator-surface); outline: 1px solid var(--md-indicator-load-ok); outline-offset: -1px; }
    .host-fill, .host-segment[data-level] .host-fill { background: var(--md-indicator-load-ok); }
    .host-segment[data-level="crit"] .host-full, .host-segment[data-level="crit"] .host-short { text-decoration: underline; }
    .host-full, .host-short { color: var(--md-indicator-surface); mix-blend-mode: difference; }
    .host-icon.host-icon { color: var(--md-indicator-surface); mix-blend-mode: difference; opacity: 1; }
    .host-tooltip { background: var(--md-surface); color: var(--md-on-surface); border: 1px solid var(--md-on-surface); box-shadow: none; }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .host-segment { background: var(--md-indicator-surface); outline: 1px solid var(--md-indicator-load-ok); outline-offset: -1px; }
    .host-fill, .host-segment[data-level] .host-fill { background: var(--md-indicator-load-ok); }
    .host-segment[data-level="crit"] .host-full, .host-segment[data-level="crit"] .host-short { text-decoration: underline; }
    .host-full, .host-short { color: var(--md-indicator-surface); mix-blend-mode: difference; }
    .host-icon.host-icon { color: var(--md-indicator-surface); mix-blend-mode: difference; opacity: 1; }
    .host-tooltip { background: var(--md-surface); color: var(--md-on-surface); border: 1px solid var(--md-on-surface); box-shadow: none; }
}
/* A phone shows short figures only, the chips a little tighter. */
@media (width < 600px) {
    .host-item { flex-basis: calc(var(--host-icon-start-compact) + var(--host-figure-start-compact)); }
    .host-segment { padding: 0 var(--host-icon-start-compact) 0 var(--host-figure-start-compact); font-size: var(--host-figure-size-compact); }
    .host-icon.host-icon { left: var(--host-icon-start-compact); }
    .host-full { display: none; }
    .host-short { display: inline; }
}
</style>
