<script setup lang="ts">
// The host load history above the load popover's top five (#271): a plain
// SVG line over the last 12 hours. `samples` null is still loading; the box
// keeps one size in every state, so the popover never resizes.
import {computed} from 'vue'
import type {HostHistorySample} from '../../protocol'

const props = defineProps<{samples: HostHistorySample[] | null; cpus: HostHistorySample[]; error?: string | null}>()
const WINDOW_MS = 12 * 3600_000
const points = computed(() => (props.samples ?? []).map(s => ({time: Date.parse(s.at), value: s.value})).filter(p => Number.isFinite(p.time) && Number.isFinite(p.value)))
const end = computed(() => points.value.at(-1)?.time ?? 0)
const ceiling = computed(() => Math.max(1, props.cpus.at(-1)?.value ?? 0, ...points.value.map(p => p.value)))
const x = (time: number) => 100 - (end.value - time) / WINDOW_MS * 100
const y = (value: number) => 38 - value / ceiling.value * 36
const path = computed(() => points.value.map((p, i) => `${i ? 'L' : 'M'}${x(p.time)},${y(p.value)}`).join(' '))
const label = computed(() => `Host load over the last 12 hours, ${points.value.length} samples`)
</script>
<template>
    <div class="load-history" :aria-busy="samples === null ? 'true' : undefined">
        <p v-if="error" class="load-history-note">{{ error }}</p>
        <p v-else-if="samples !== null && !points.length" class="load-history-note">Collecting history…</p>
        <svg v-else-if="samples !== null" viewBox="0 0 100 40" preserveAspectRatio="none" role="img" :aria-label="label">
            <path :d="path" />
        </svg>
    </div>
</template>
<style scoped>
.load-history { box-sizing: border-box; height: calc(var(--md-chart-height) + 2 * var(--md-space-8)); padding: var(--md-space-8); }
.load-history[aria-busy="true"] { background: var(--md-surface-container-high); background-clip: content-box; }
.load-history-note { display: flex; align-items: center; justify-content: center; height: 100%; margin: 0; font-size: var(--md-type-body-small-size); color: var(--md-on-surface-variant); }
svg { display: block; width: 100%; height: 100%; overflow: visible; color: var(--md-on-surface); }
path { fill: none; stroke: currentColor; stroke-width: var(--md-chart-stroke); vector-effect: non-scaling-stroke; }
</style>
