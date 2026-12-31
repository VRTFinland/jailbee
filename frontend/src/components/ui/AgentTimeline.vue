<script setup lang="ts">
import {computed, ref} from 'vue'
const props = defineProps<{samples: {at: string; agent_state?: string | null}[]}>()
const inspected = ref<{at: string; agent_state?: string | null} | null>(null)
function select(index: number | null) { inspected.value = index === null ? null : points.value[index] ?? null }
const labels: Record<string, string> = {busy: 'Working', waiting: 'Waiting', error: 'Error', shell: 'Shell', idle: 'Idle'}
const dashes: Record<string, string> = {busy: 'none', waiting: '8 3', idle: '2 4', shell: '5 3 1 3', error: '1 2'}
const label = (state?: string | null) => state ? labels[state] ?? state : 'No session'
const points = computed(() => props.samples.map(s => ({...s, time: Date.parse(s.at)})))
const start = computed(() => points.value[0]?.time ?? 0)
const end = computed(() => points.value.at(-1)?.time ?? start.value)
const x = (time: number) => end.value === start.value ? 50 : (time - start.value) / (end.value - start.value) * 100
const segments = computed(() => points.value.flatMap((point, index) => {
    const next = points.value[index + 1]
    if (!point.agent_state || !next || !Number.isFinite(point.time) || !Number.isFinite(next.time) || next.time - point.time > 60000 || next.time <= point.time) return []
    return [{x: x(point.time), width: x(next.time) - x(point.time), state: point.agent_state}]
}))
const summary = computed(() => [...new Set(props.samples.map(s => label(s.agent_state)))].join(', ') || 'No history')
function inspect(event: PointerEvent) {
    if (!points.value.length) return
    const box = (event.currentTarget as SVGElement).getBoundingClientRect()
    const time = start.value + (event.clientX - box.left) / box.width * (end.value - start.value)
    select(points.value.reduce((best, p, i) => Math.abs(p.time - time) < Math.abs(points.value[best].time - time) ? i : best, 0))
}
function step(event: KeyboardEvent) {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
    event.preventDefault()
    const index = inspected.value ? points.value.findIndex(point => point.at === inspected.value?.at) : -1
    if (points.value.length) select(Math.max(0, Math.min(points.value.length - 1, Math.max(0, index) + (event.key === 'ArrowRight' ? 1 : -1))))
}
</script>
<template>
    <figure @click.stop>
        <figcaption>Agent timeline</figcaption>
        <svg viewBox="0 0 100 4" preserveAspectRatio="none" tabindex="0" role="img" :aria-label="`Agent timeline: ${summary}. Use arrow keys to inspect.`" @pointermove="inspect" @pointerleave="select(null)" @focus="select(samples.length ? 0 : null)" @keydown="step">
            <rect v-for="(segment, i) in segments" :key="i" :x="segment.x" y="0" :width="segment.width" height="4" :data-state="segment.state" />
            <line v-for="(segment, i) in segments" :key="`ink-${i}`" :x1="segment.x" :x2="segment.x + segment.width" y1="2" y2="2" :stroke-dasharray="dashes[segment.state] ?? '1 2'" />
        </svg>
        <output v-if="inspected" aria-live="polite">{{ inspected.at }}: {{ label(inspected.agent_state) }}</output>
        <p class="legend">States: {{ summary }}</p>
        <details><summary>Agent timeline samples</summary><table><caption>Agent timeline history</caption><thead><tr><th>Time</th><th>State</th></tr></thead><tbody><tr v-for="(sample, i) in samples" :key="i"><td>{{ sample.at }}</td><td>{{ label(sample.agent_state) }}</td></tr></tbody></table></details>
    </figure>
</template>
<style scoped>
figure { margin: var(--md-space-12) 0; min-width: 0; }
svg { display: block; width: 100%; height: var(--md-target-min); padding-block: var(--md-space-16); box-sizing: border-box; }
/* The session pills' hues (SessionPill), so a strip reads like the pills above it. */
rect { fill: var(--md-agent-idle); }
rect[data-state="waiting"] { fill: var(--md-agent-waiting); }
rect[data-state="busy"] { fill: var(--md-agent-busy); }
rect[data-state="shell"] { fill: var(--md-agent-shell); }
rect[data-state="error"] { fill: var(--md-agent-error); }
line { display: none; stroke: var(--md-on-surface); stroke-width: 4; vector-effect: non-scaling-stroke; }
@scope ([data-theme="eink"]) to ([data-theme]) {
    rect { display: none; }
    line { display: inline; }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    rect { display: none; }
    line { display: inline; }
}
figcaption, output, details, .legend { font-size: var(--md-type-body-small-size); }
summary { cursor: pointer; }
table { width: 100%; text-align: left; }
td { overflow-wrap: anywhere; }
</style>
