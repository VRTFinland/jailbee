<script setup lang="ts">
import {computed, ref} from 'vue'
const props = defineProps<{samples: {at: string; agent_state?: string | null}[]; compact?: boolean}>()
const active = ref<number | null>(null)
const labels: Record<string, string> = {busy: 'Working', waiting: 'Waiting', error: 'Error', shell: 'Shell', idle: 'Idle'}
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
    const box = (event.currentTarget as SVGElement).getBoundingClientRect()
    const time = start.value + (event.clientX - box.left) / box.width * (end.value - start.value)
    active.value = points.value.reduce((best, p, i) => Math.abs(p.time - time) < Math.abs(points.value[best].time - time) ? i : best, 0)
}
function step(event: KeyboardEvent) {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
    event.preventDefault()
    active.value = Math.max(0, Math.min(points.value.length - 1, (active.value ?? 0) + (event.key === 'ArrowRight' ? 1 : -1)))
}
</script>
<template>
    <figure :class="{compact}">
        <figcaption v-if="!compact">Agent timeline</figcaption>
        <svg viewBox="0 0 100 4" preserveAspectRatio="none" tabindex="0" role="img" :aria-label="`Agent timeline: ${summary}. Use arrow keys to inspect.`" @pointermove="inspect" @pointerleave="active = null" @focus="active = samples.length ? 0 : null" @keydown="step">
            <rect v-for="(segment, i) in segments" :key="i" :x="segment.x" y="0" :width="segment.width" height="4" :data-state="segment.state" />
        </svg>
        <output v-if="active !== null && samples[active]" aria-live="polite">{{ samples[active].at }}: {{ label(samples[active].agent_state) }}</output>
        <details><summary>Agent timeline samples</summary><table><caption>Agent timeline history</caption><thead><tr><th>Time</th><th>State</th></tr></thead><tbody><tr v-for="(sample, i) in samples" :key="i"><td>{{ sample.at }}</td><td>{{ label(sample.agent_state) }}</td></tr></tbody></table></details>
    </figure>
</template>
<style scoped>
figure { margin: var(--md-space-12) 0; min-width: 0; }
svg { display: block; width: 100%; height: var(--md-space-12); }
rect { fill: var(--md-on-surface-variant); }
rect[data-state="waiting"] { fill: var(--md-primary); }
rect[data-state="busy"] { fill: var(--md-phase-job); }
rect[data-state="error"] { fill: var(--md-error); }
figcaption, output, details { font-size: var(--md-type-body-small-size); }
summary { cursor: pointer; }
table { width: 100%; text-align: left; }
td { overflow-wrap: anywhere; }
.compact { width: 100%; margin: 0; }
.compact svg { height: var(--md-space-4); }
</style>
