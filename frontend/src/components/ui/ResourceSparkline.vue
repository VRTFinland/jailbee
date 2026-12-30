<script setup lang="ts">
import {computed, inject, onBeforeUnmount, onMounted, ref} from "vue"
import {IN_TOOLTIP} from "./overlayScope"
const props = defineProps<{label: string; samples: {at: string; value: number | null}[]; value: number | null; limit: number | null; unit: string; compact?: boolean; hideLimit?: boolean; /** Fraction digits of a value; 1 unless given. */ decimals?: number}>()
const inTooltip = inject(IN_TOOLTIP, false)
const active = ref<number | null>(null)
const inspected = ref<{at: string; value: number | null; time: number} | null>(null)
function select(index: number | null) { active.value = index; inspected.value = index === null ? null : points.value[index] ?? null }
const detailsOpen = ref(false)
const figure = ref<HTMLElement | null>(null)
const chart = ref<SVGElement | null>(null)
function dismissOutside(event: PointerEvent) {
    if (props.compact && detailsOpen.value && !figure.value?.contains(event.target as Node)) detailsOpen.value = false
}
function dismissEscape(event: KeyboardEvent) {
    if (!props.compact || !detailsOpen.value || event.key !== 'Escape') return
    event.preventDefault()
    event.stopPropagation()
    detailsOpen.value = false
    chart.value?.focus()
}
onMounted(() => { document.addEventListener('pointerdown', dismissOutside); document.addEventListener('keydown', dismissEscape, true) })
onBeforeUnmount(() => { document.removeEventListener('pointerdown', dismissOutside); document.removeEventListener('keydown', dismissEscape, true) })
const points = computed(() => props.samples.map(s => ({...s, time: Date.parse(s.at)})))
const start = computed(() => points.value[0]?.time ?? 0)
const end = computed(() => points.value.at(-1)?.time ?? start.value)
const ceiling = computed(() => Math.max(props.limit ?? 0, props.unit === 'cores' ? 0.1 : 1, ...points.value.map(s => s.value ?? 0)))
const x = (time: number) => end.value === start.value ? 50 : (time - start.value) / (end.value - start.value) * 100
const y = (value: number) => 38 - value / ceiling.value * 36
const segments = computed(() => {
    const paths: string[] = []
    let path = ""
    let previous: number | null = null
    for (const p of points.value) {
        if (p.value === null || !Number.isFinite(p.time)) { if (path) paths.push(path); path = ""; previous = null; continue }
        if (previous !== null && p.time - previous > 60_000) { if (path) paths.push(path); path = "" }
        path += `${path ? ' L' : 'M'}${x(p.time)},${y(p.value)}`
        previous = p.time
    }
    if (path) paths.push(path)
    return paths
})
const chosen = computed(() => inspected.value)
const marker = computed(() => active.value === null ? points.value.at(-1) : chosen.value)
function inspect(event: PointerEvent) {
    const box = (event.currentTarget as SVGElement).getBoundingClientRect()
    const time = start.value + (event.clientX - box.left) / box.width * (end.value - start.value)
    let index = 0
    for (let i = 1; i < points.value.length; i++) if (Math.abs(points.value[i].time - time) < Math.abs(points.value[index].time - time)) index = i
    select(points.value.length ? index : null)
}
function step(event: KeyboardEvent) {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
    event.preventDefault()
    const index = inspected.value ? points.value.findIndex(point => point.at === inspected.value?.at) : -1
    select(points.value.length ? Math.max(0, Math.min(points.value.length - 1, (index < 0 ? 0 : index) + (event.key === 'ArrowRight' ? 1 : -1))) : null)
}
function format(value: number | null) { return value === null ? 'unknown' : `${Number(value.toFixed(props.decimals ?? 1))} ${props.unit}` }
</script>
<template>
    <figure ref="figure" :class="{compact}" @click.stop>
        <figcaption v-if="!compact">{{ label }}: {{ format(value) }}<template v-if="!hideLimit"> · limit {{ limit === null ? 'host / not set' : format(limit) }}</template></figcaption>
        <svg ref="chart" viewBox="0 0 100 40" preserveAspectRatio="none" :tabindex="inTooltip ? undefined : 0" :role="compact ? 'button' : 'img'" :aria-expanded="compact ? detailsOpen : undefined" :aria-label="`${label} history, ${samples.length} samples. Use arrow keys to inspect.${compact ? ' Press Enter to show samples.' : ''}`"
            @pointermove="inspect" @pointerleave="select(null)" @focus="select(points.length ? 0 : null)" @keydown="step" @click.stop="compact && (detailsOpen = !detailsOpen)" @keydown.enter.prevent="compact && (detailsOpen = !detailsOpen)" @keydown.space.prevent="compact && (detailsOpen = !detailsOpen)">
            <path v-for="(path, i) in segments" :key="i" :d="path" />
            <line v-if="chosen" :x1="x(chosen.time)" :x2="x(chosen.time)" y1="0" y2="40" />
            <circle v-if="marker && marker.value !== null && Number.isFinite(marker.time)" :cx="x(marker.time)" :cy="y(marker.value)" r="0.8" />
        </svg>
        <output v-if="chosen" aria-live="polite">{{ chosen.at }}: {{ format(chosen.value) }}</output>
        <p v-if="!samples.length">No history yet</p>
        <details v-if="!compact" @toggle="detailsOpen = ($event.target as HTMLDetailsElement).open"><summary :tabindex="inTooltip ? -1 : undefined">{{ label }} samples</summary><table v-if="detailsOpen"><caption>{{ label }} history</caption><thead><tr><th>Time</th><th>{{ label }}</th></tr></thead><tbody><tr v-for="(sample, i) in samples" :key="i"><td>{{ sample.at }}</td><td>{{ format(sample.value) }}</td></tr></tbody></table></details>
        <div v-else-if="detailsOpen" class="sample-table"><table><caption>{{ label }} history</caption><thead><tr><th>Time</th><th>{{ label }}</th></tr></thead><tbody><tr v-for="(sample, i) in samples" :key="i"><td>{{ sample.at }}</td><td>{{ format(sample.value) }}</td></tr></tbody></table></div>
    </figure>
</template>
<style scoped>
figure { margin: var(--md-space-12) 0; }
figure.compact { margin: 0; width: var(--md-target-row); flex: none; }
.compact svg { height: var(--md-target-min); padding-block: var(--md-space-8); box-sizing: border-box; color: inherit; cursor: pointer; }
.compact { position: relative; }
.compact output, .compact .sample-table { position: absolute; z-index: var(--md-layer-raised); background: var(--md-surface-container); color: var(--md-on-surface); }
.compact .sample-table { position: fixed; inset: var(--md-space-16); width: auto; max-height: var(--md-layout-details-width); overflow: auto; }
svg { display: block; width: 100%; height: var(--md-chart-height); overflow: visible; color: var(--md-on-surface); }
path, line { fill: none; stroke: currentColor; stroke-width: var(--md-chart-stroke); vector-effect: non-scaling-stroke; }
line { stroke: var(--md-outline); }
circle { fill: currentColor; }
figcaption, output, details { font-size: var(--md-type-body-small-size); }
summary { cursor: pointer; }
table { width: 100%; text-align: left; }
td { overflow-wrap: anywhere; }
</style>
