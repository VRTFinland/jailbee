<script setup lang="ts">
// Shared host history plot, over the 12 hours up to `now` (ms).
// `samples` null is still loading; the box keeps one size in every state.
import {computed, ref} from 'vue'
import type {HostHistorySample, HostLevel} from '../../protocol'

const props = defineProps<{samples: HostHistorySample[] | null; cpus: HostHistorySample[]; capacity?: HostHistorySample[]; metric?: 'memory' | 'swap' | 'pool' | 'root'; level: HostLevel; now: number; error?: string | null}>()
const isMemory = computed(() => props.capacity !== undefined)
const gib = (bytes: number) => `${(bytes / 2 ** 30).toFixed(1)} GiB`
const WINDOW_MS = 12 * 3600_000
// The state service stores one sample per interval; more than three intervals
// without one is a gap, not a flat line.
const SAMPLE_INTERVAL_MS = 30_000
const GAP_MS = 3 * SAMPLE_INTERVAL_MS
const parse = (samples: HostHistorySample[]) => samples.map(s => ({time: Date.parse(s.at), value: s.value})).filter(p => Number.isFinite(p.time) && Number.isFinite(p.value))
const end = computed(() => props.now)
// Only the window is drawn: the svg overflows visibly, so a sample past either edge would overhang.
const points = computed(() => parse(props.samples ?? []).filter(p => p.time >= end.value - WINDOW_MS && p.time <= end.value))
// The reference in effect within the window: the last change at or before its
// start (if any), then each change up to `now`.
const referencePoints = computed(() => {
    const start = end.value - WINDOW_MS
    const known = parse(props.capacity ?? props.cpus).filter(p => p.time <= end.value && p.value > 0)
    let first = 0
    known.forEach((p, i) => { if (p.time <= start) first = i })
    return known.slice(first)
})
const ceiling = computed(() => Math.max(1, ...referencePoints.value.map(p => p.value), ...points.value.map(p => p.value)))
const x = (time: number) => 100 - (end.value - time) / WINDOW_MS * 100
const y = (value: number) => 38 - value / ceiling.value * 36
// One path per run of samples between gaps. A lone sample (the first after
// install or after a gap) is a zero-length segment with round caps drawn as
// its own `.load-history-dot` path with a stroke three times the line's, so it
// reads as a dot of about 6 px; a bare moveto would draw nothing. The stroke is
// non-scaling, so the dot stays round under the stretched viewBox, and the
// dot shares the line's colour rules in every theme and in forced colours.
const lines = computed(() => {
    const runs: {x: number; y: number}[][] = []
    let previous: number | null = null
    for (const p of points.value) {
        if (previous === null || p.time - previous > GAP_MS) runs.push([])
        runs.at(-1)!.push({x: x(p.time), y: y(p.value)})
        previous = p.time
    }
    return runs.map(run => run.length === 1
        ? {d: `M${run[0]!.x},${run[0]!.y} L${run[0]!.x},${run[0]!.y}`, lone: true}
        : {d: run.map((p, i) => `${i ? 'L' : 'M'}${p.x},${p.y}`).join(' '), lone: false})
})
// Step from the first known reference (or the left edge) to `now`.
const clampX = (time: number) => Math.min(100, Math.max(0, x(time)))
const reference = computed(() => {
    const steps = referencePoints.value
    if (!steps.length) return ''
    let d = `M${clampX(steps[0]!.time)},${y(steps[0]!.value)}`
    for (let i = 1; i < steps.length; i++) {
        const at = clampX(steps[i]!.time)
        d += ` L${at},${y(steps[i - 1]!.value)} L${at},${y(steps[i]!.value)}`
    }
    return `${d} L100,${y(steps.at(-1)!.value)}`
})
const referenceLabelTop = computed(() => referencePoints.value.length ? `${y(referencePoints.value.at(-1)!.value) / 40 * 100}%` : null)
const clock = (time: number) => new Date(time).toLocaleTimeString(undefined, {hour: '2-digit', minute: '2-digit', hour12: false})
// Local full hours divisible by three, kept clear of the edges so a label never overhangs the popover.
const ticks = computed(() => {
    const out: {left: string; text: string}[] = []
    const hour = new Date(end.value - WINDOW_MS)
    hour.setMinutes(0, 0, 0)
    for (let time = hour.getTime() + 3600_000; time <= end.value; time += 3600_000) {
        const at = x(time)
        if (new Date(time).getHours() % 3 === 0 && at >= 6 && at <= 94) out.push({left: `${at}%`, text: clock(time)})
    }
    return out
})
const label = computed(() => {
    const lastReference = referencePoints.value.at(-1)?.value
    const peak = Math.max(...points.value.map(p => p.value))
    const range = `${clock(end.value - WINDOW_MS)} to ${clock(end.value)}`
    if (isMemory.value) return `Host ${{memory: 'memory', swap: 'swap', pool: 'pool', root: 'disk'}[props.metric ?? 'memory']} use, ${range}, peak ${gib(peak)}${lastReference === undefined ? '' : `, ${gib(lastReference)} total`}. Use arrow keys to read values.`
    return `Host load average, ${range}, peak ${peak.toFixed(2)}${lastReference === undefined ? '' : `, ${lastReference} CPUs`}. Use arrow keys to read values.`
})
// The inspected sample (pointer or keys) and its readout.
const active = ref<number | null>(null)
const inspected = computed(() => active.value === null ? null : points.value[active.value] ?? null)
const readout = computed(() => {
    const sample = inspected.value
    if (!sample) return ''
    const time = clock(sample.time)
    if (!isMemory.value) return `${sample.value.toFixed(2)} at ${time}`
    let capacity: number | undefined
    for (const point of referencePoints.value) {
        if (point.time > sample.time) break
        capacity = point.value
    }
    const share = capacity === undefined ? 'percentage unknown' : `${Math.round(sample.value / capacity * 100)}%`
    return `${gib(sample.value)} (${share}) at ${time}`
})
function inspect(event: PointerEvent) {
    const box = (event.currentTarget as SVGElement).getBoundingClientRect()
    if (!box.width || !points.value.length) return
    const time = end.value - (1 - (event.clientX - box.left) / box.width) * WINDOW_MS
    let nearest = 0
    points.value.forEach((p, i) => { if (Math.abs(p.time - time) < Math.abs(points.value[nearest]!.time - time)) nearest = i })
    active.value = nearest
}
function step(event: KeyboardEvent) {
    const last = points.value.length - 1
    const current = active.value ?? last
    const next = {ArrowLeft: current - 1, ArrowRight: current + 1, Home: 0, End: last}[event.key]
    if (next === undefined || last < 0) return
    event.preventDefault()
    active.value = Math.max(0, Math.min(last, next))
}
</script>
<template>
    <div class="load-history" :data-level="level" :aria-busy="samples === null ? 'true' : undefined">
        <p v-if="error" class="load-history-note">{{ error }}</p>
        <p v-else-if="samples !== null && !points.length" class="load-history-note">Collecting history…</p>
        <div v-else-if="samples === null" class="load-history-placeholder" />
        <template v-else>
            <div class="load-history-plot">
                <svg viewBox="0 0 100 40" preserveAspectRatio="none" role="img" tabindex="0" :aria-label="label" data-host-history-plot
                    @pointermove="inspect" @pointerleave="active = null" @focus="active = points.length - 1" @blur="active = null" @keydown="step">
                    <path v-for="(line, i) in lines" :key="i" :class="line.lone ? 'load-history-dot' : 'load-history-line'" :d="line.d" :stroke-linecap="line.lone ? 'round' : undefined" />
                    <path v-if="reference" class="load-history-cpus" :d="reference" />
                    <line v-if="inspected" class="load-history-cursor" :x1="x(inspected.time)" :x2="x(inspected.time)" y1="0" y2="40" />
                </svg>
                <span v-if="referenceLabelTop" class="load-history-cpus-label" aria-hidden="true" :style="{top: referenceLabelTop}">{{ isMemory ? ({memory: 'Total memory', swap: 'Total swap', pool: 'Total pool', root: 'Total disk'}[metric ?? 'memory']) : 'CPUs' }}</span>
                <output class="load-history-readout" aria-live="polite">{{ readout }}</output>
            </div>
            <div class="load-history-axis" aria-hidden="true"><span v-for="tick in ticks" :key="tick.text" :style="{left: tick.left}">{{ tick.text }}</span></div>
        </template>
    </div>
</template>
<style scoped>
.load-history { box-sizing: border-box; display: flex; flex-direction: column; height: calc(var(--md-chart-height) + var(--md-type-body-small-line-height) + 2 * var(--md-space-8)); padding: var(--md-space-8); }
.load-history[aria-busy="true"] { background: var(--md-surface-container-high); background-clip: content-box; }
.load-history-placeholder { flex: 1 1 auto; }
.load-history-note { display: flex; align-items: center; justify-content: center; height: 100%; margin: 0; font-size: var(--md-type-body-small-size); color: var(--md-on-surface-variant); }
.load-history-plot { position: relative; flex: 1 1 auto; min-height: 0; }
svg { display: block; width: 100%; height: 100%; overflow: visible; color: var(--md-on-surface); cursor: crosshair; }
svg:focus-visible { outline: var(--md-focus-ring-width) solid var(--md-primary); outline-offset: var(--md-focus-ring-offset); }
path, line { fill: none; stroke: currentColor; stroke-width: var(--md-chart-stroke); vector-effect: non-scaling-stroke; }
.load-history-line, .load-history-dot { stroke: var(--md-indicator-load-ok); }
.load-history-dot { stroke-width: calc(3 * var(--md-chart-stroke)); }
.load-history[data-level="warn"] :is(.load-history-line, .load-history-dot) { stroke: var(--md-indicator-load-mid); }
.load-history[data-level="crit"] :is(.load-history-line, .load-history-dot) { stroke: var(--md-indicator-load-hi); }
.load-history-cpus { stroke: var(--md-outline); stroke-dasharray: 4 3; }
.load-history-cursor { stroke: var(--md-outline); }
.load-history-cpus-label, .load-history-readout, .load-history-axis { font-size: var(--md-type-body-small-size); line-height: var(--md-type-body-small-line-height); color: var(--md-on-surface-variant); }
.load-history-readout { position: absolute; top: 0; right: 0; padding-inline: var(--md-space-4); background: var(--md-surface-container); color: var(--md-on-surface); font-variant-numeric: tabular-nums; }
/* Keep the live region in the accessibility tree before its first update. */
.load-history-readout:empty { clip-path: inset(50%); }
.load-history-axis { position: relative; flex: none; height: var(--md-type-body-small-line-height); }
.load-history-axis span { position: absolute; transform: translateX(-50%); white-space: nowrap; font-variant-numeric: tabular-nums; }
.load-history-cpus-label { position: absolute; left: 0; padding-inline-end: var(--md-space-4); background: var(--md-surface-container); }
/* E-ink: ink on paper, no greys or tints; the dash alone tells the CPUs line apart. Nothing here animates.
   The loading frame is an in-flow bordered box: an outline or a positioned frame on the busy box changes
   how Chromium rasterises the whole page's text on a phone (see the gallery references).
   The e-ink theme and the e-ink display profile (a dark theme on an e-ink page) both paint in --md-on-surface:
   the profile alone blacks out the load indicators, which would vanish on a dark surface. */
@scope ([data-theme="eink"]) to ([data-theme]) {
    .load-history[aria-busy="true"] { background: none; }
    .load-history-placeholder { margin: calc(-1 * var(--md-load-history-frame)); border: var(--md-load-history-frame) dashed var(--md-on-surface); }
    .load-history-line, .load-history-dot, .load-history[data-level] :is(.load-history-line, .load-history-dot), .load-history-cpus, .load-history-cursor { stroke: var(--md-on-surface); }
    .load-history-note, .load-history-cpus-label, .load-history-axis { color: var(--md-on-surface); }
    .load-history-readout { background: var(--md-surface); outline: 1px solid var(--md-on-surface); }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .load-history[aria-busy="true"] { background: none; }
    .load-history-placeholder { margin: calc(-1 * var(--md-load-history-frame)); border: var(--md-load-history-frame) dashed var(--md-on-surface); }
    .load-history-line, .load-history-dot, .load-history[data-level] :is(.load-history-line, .load-history-dot), .load-history-cpus, .load-history-cursor { stroke: var(--md-on-surface); }
    .load-history-note, .load-history-cpus-label, .load-history-axis { color: var(--md-on-surface); }
    .load-history-readout { background: var(--md-surface); outline: 1px solid var(--md-on-surface); }
}
@media (forced-colors: active) {
    .load-history[aria-busy="true"] { background: Canvas; color: CanvasText; }
    .load-history-placeholder { margin: calc(-1 * var(--md-load-history-frame)); border: var(--md-load-history-frame) dashed currentColor; }
    svg { forced-color-adjust: none; }
    .load-history-line, .load-history-dot, .load-history[data-level] :is(.load-history-line, .load-history-dot), .load-history-cpus { stroke: CanvasText; }
    .load-history-cursor { stroke: Highlight; }
    .load-history-note, .load-history-cpus-label, .load-history-axis { color: CanvasText; }
    .load-history-cpus-label { background: Canvas; }
    .load-history-readout { background: Canvas; color: CanvasText; outline: 1px solid currentColor; }
}
</style>
