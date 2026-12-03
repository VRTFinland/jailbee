<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, ref} from 'vue'
import type {QuotaRow} from '../../protocol'

const props = defineProps<{row: QuotaRow; action?: boolean; now?: number}>()
const emit = defineEmits<{click: []}>()
const clock = ref(Date.now())
const now = computed(() => props.now ?? clock.value)
let timer: ReturnType<typeof setInterval> | undefined
onMounted(() => { if (props.now === undefined) timer = setInterval(() => { clock.value = Date.now() }, 1000) })
onBeforeUnmount(() => clearInterval(timer))
const windows = computed(() => ['five_hour', 'seven_day'].map(name => {
    const window = props.row.windows.find(item => item.name === name && Date.parse(item.resets_at) > now.value)
    return {name, label: name === 'five_hour' ? '5-hour' : 'Weekly', window}
}))
const age = computed(() => {
    const seconds = Math.max(0, Math.floor((now.value - Date.parse(props.row.observed_at)) / 1000))
    if (!Number.isFinite(seconds)) return 'Observation time unknown'
    if (seconds < 60) return 'Observed just now'
    if (seconds < 3600) return `Observed ${Math.floor(seconds / 60)}m ago`
    if (seconds < 86400) return `Observed ${Math.floor(seconds / 3600)}h ago`
    return `Observed ${Math.floor(seconds / 86400)}d ago`
})
</script>

<template>
    <component :is="action ? 'button' : 'div'" class="quota-row" :class="{'ui-state-layer': action, 'ui-focus-ring': action}" :type="action ? 'button' : undefined" :aria-label="action ? `Quota for ${row.agent} ${row.account}` : undefined" @click="action && emit('click')">
        <span class="quota-heading"><strong>{{ row.account }}</strong><span>{{ row.agent }}<template v-if="row.group"> · {{ row.group }}</template></span></span>
        <span v-for="item in windows" :key="item.name" class="quota-window" :title="item.window ? `Resets ${new Date(item.window.resets_at).toLocaleString()}` : 'Unknown'">
            <span>{{ item.label }}</span><span class="quota-track" aria-hidden="true"><span v-if="item.window" class="quota-fill" :class="{high: item.window.used_percentage >= 90}" :style="{width: `${Math.min(100, Math.max(0, item.window.used_percentage))}%`}" /></span><span>{{ item.window ? `${item.window.used_percentage}%` : 'Unknown' }}</span>
        </span>
        <small>{{ age }}</small>
    </component>
</template>

<style scoped>
.quota-row { display: flex; flex-direction: column; gap: var(--md-space-4); width: 100%; min-width: 0; padding: var(--md-space-8) var(--md-space-16); border: 0; background: transparent; color: var(--md-on-surface); text-align: left; font: inherit; }
button.quota-row { cursor: pointer; min-height: var(--md-target-row); }
.quota-heading { display: flex; justify-content: space-between; gap: var(--md-space-8); overflow-wrap: anywhere; }
.quota-heading span, small { color: var(--md-on-surface-variant); font-size: var(--md-type-label-small-size); line-height: var(--md-type-label-small-line-height); }
.quota-window { display: flex; align-items: center; gap: var(--md-space-8); font-size: var(--md-type-label-small-size); line-height: var(--md-type-label-small-line-height); }
.quota-track { flex: 1; height: var(--md-space-4); background: var(--md-surface-container-highest); }
.quota-fill { display: block; height: 100%; background: var(--md-indicator-load-ok); }
.quota-fill.high { background: var(--md-indicator-load-hi); }
[data-profile="eink"] .quota-track, [data-theme="eink"] .quota-track { background: var(--md-indicator-surface); outline: 1px solid var(--md-indicator-load-ok); }
</style>
