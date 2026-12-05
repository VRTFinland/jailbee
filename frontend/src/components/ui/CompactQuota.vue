<script setup lang="ts">
import {computed, useId} from 'vue'
import {useClock} from '../../composables/useClock'
import type {QuotaRow} from '../../protocol'

const props = defineProps<{row: QuotaRow; action?: boolean; now?: number}>()
const emit = defineEmits<{click: []}>()
const now = useClock(() => props.now)
const descriptionId = useId()
const windows = computed(() => ['five_hour', 'seven_day'].flatMap(name => {
    const window = props.row.windows.find(item => item.name === name && Date.parse(item.resets_at) > now.value)
    return window ? [{...window, short: name === 'five_hour' ? '5h' : '7d', label: name === 'five_hour' ? '5-hour' : '7-day'}] : []
}))
</script>

<template>
    <component :is="action ? 'button' : 'div'" class="compact-quota" :data-current="row.current || undefined" :class="{'ui-state-layer': action, 'ui-focus-ring': action}" :type="action ? 'button' : undefined" :aria-label="action ? `Quota for ${row.agent} ${row.account}` : undefined" :aria-describedby="action ? descriptionId : undefined" @click="action && emit('click')">
        <span class="compact-agent">{{ row.agent }}</span><span class="compact-label" :title="row.account">{{ row.display_label ?? row.account }}</span>
        <span v-for="window in windows" :key="window.name" class="compact-window" :data-window="window.name" :title="`Resets ${new Date(window.resets_at).toLocaleString()}`">
            <span class="compact-track" role="meter" :aria-label="`${window.label} quota`" aria-valuemin="0" aria-valuemax="100" :aria-valuenow="window.used_percentage" :aria-valuetext="`${window.used_percentage}% used${window.used_percentage >= 90 ? ', high usage' : ''}. Resets ${new Date(window.resets_at).toLocaleString()}`">
                <span class="compact-fill" :data-high="window.used_percentage >= 90 || undefined" :style="{width: `${Math.min(100, Math.max(0, window.used_percentage))}%`}" />
            </span>
            <span class="compact-value">{{ window.short }} {{ window.used_percentage }}%<template v-if="window.used_percentage >= 90"> · High</template></span>
        </span>
        <span v-if="!windows.length" class="compact-age">No reported windows</span>
        
        <span v-if="action" :id="descriptionId" hidden><template v-for="window in windows" :key="window.name">{{ window.short }} {{ window.used_percentage }}% used<template v-if="window.used_percentage >= 90">, high usage</template>. Resets {{ new Date(window.resets_at).toLocaleString() }}. </template><template v-if="!windows.length">No reported windows. </template>Observed {{ new Date(row.observed_at).toLocaleString() }}.</span>
    </component>
</template>

<style scoped>
.compact-quota { display: grid; grid-template-columns: auto minmax(0, 1fr) minmax(0, 1fr) auto; align-items: center; gap: var(--md-space-4) var(--md-space-8); width: 100%; min-width: 0; padding: var(--md-space-8) var(--md-space-16); border: 0; background: transparent; color: var(--md-on-surface); text-align: left; font: inherit; font-size: var(--md-type-label-small-size); line-height: var(--md-type-label-small-line-height); }
button.compact-quota { min-height: var(--md-target-row); cursor: pointer; }
.compact-heading { display: contents; }
.compact-agent { white-space: nowrap; }
.compact-label { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.compact-quota[data-current] { background: var(--md-primary-container); color: var(--md-on-primary-container); }
.compact-window[data-window="five_hour"] { grid-column: 3; }
.compact-window[data-window="seven_day"] { grid-column: 4; }
.compact-window { display: flex; align-items: center; gap: var(--md-space-8); min-width: 0; }
.compact-track { flex: 1; min-width: var(--md-space-16); height: var(--md-space-4); background: var(--md-surface-container-highest); border-radius: var(--md-shape-extra-small); overflow: hidden; }
.compact-fill { display: block; height: 100%; background: var(--md-indicator-load-ok); }
.compact-fill[data-high] { background: var(--md-indicator-load-hi); }
.compact-value { font-variant-numeric: tabular-nums; white-space: nowrap; }
.compact-age { color: var(--md-on-surface-variant); }
[data-profile="eink"] .compact-track, [data-theme="eink"] .compact-track { background: var(--md-indicator-surface); outline: 1px solid var(--md-indicator-load-ok); }
@media (forced-colors: active) { .compact-track { outline: 1px solid currentColor; } .compact-fill { background: currentColor; } }
</style>
