<script setup lang="ts">
import {computed, useId} from 'vue'
import {useClock} from '../../composables/useClock'
import type {QuotaRow} from '../../protocol'

const props = defineProps<{row: QuotaRow & {current?: boolean}; action?: boolean; now?: number; showAccount?: boolean}>()
const emit = defineEmits<{click: []}>()
const now = useClock(() => props.now)
const descriptionId = useId()
const windows = computed(() => ['five_hour', 'seven_day'].map(name => ({
    name,
    short: name === 'five_hour' ? '5h' : '7d',
    value: props.row.windows.find(item => item.name === name && Date.parse(item.resets_at) > now.value),
})))
function level(percent: number) { return percent >= 90 ? 'crit' : percent >= 70 ? 'warn' : 'ok' }
function clamp(percent: number) { return Math.min(100, Math.max(0, percent)) }
</script>

<template>
    <component :is="action ? 'button' : 'div'" class="compact-quota" :data-current="row.current || undefined" :aria-current="row.current ? 'true' : undefined" :class="{'ui-state-layer': action, 'ui-focus-ring': action}" :type="action ? 'button' : undefined" :aria-label="action ? `Quota for ${row.agent} ${row.account}` : undefined" :aria-describedby="action ? descriptionId : undefined" @click="action && emit('click')">
        <span class="compact-agent">{{ row.agent }}</span>
        <span v-if="showAccount" class="compact-label" :title="row.account">{{ row.display_label ?? row.account }}</span>
        <span v-for="window in windows" :key="window.name" class="ui-load-track compact-window" :data-window="window.name"
            :data-level="window.value ? level(window.value.used_percentage) : undefined"
            :title="window.value ? `Resets ${new Date(window.value.resets_at).toLocaleString()}` : 'No reported window'"
            :role="window.value ? 'meter' : undefined" :aria-label="window.value ? `${row.agent} ${window.short === '5h' ? '5-hour' : '7-day'} quota` : undefined"
            :aria-valuemin="window.value ? 0 : undefined" :aria-valuemax="window.value ? 100 : undefined"
            :aria-valuenow="window.value ? clamp(window.value.used_percentage) : undefined"
            :aria-valuetext="window.value ? `${window.value.used_percentage}%${level(window.value.used_percentage) === 'crit' ? ' · High' : ''}` : undefined">
            <span v-if="window.value" class="ui-load-fill" aria-hidden="true" :style="{width: `${clamp(window.value.used_percentage)}%`}" />
            <span class="ui-load-figure compact-value">{{ window.short }} {{ window.value ? `${window.value.used_percentage}%${level(window.value.used_percentage) === 'crit' ? ' · High' : ''}` : '—' }}</span>
        </span>
        <span v-if="action" :id="descriptionId" hidden><template v-for="window in windows" :key="window.name"><template v-if="window.value">{{ window.short }} {{ window.value.used_percentage }}% used<template v-if="window.value.used_percentage >= 90">, high usage</template>. Resets {{ new Date(window.value.resets_at).toLocaleString() }}. </template></template><template v-if="!windows.some(window => window.value)">No reported windows. </template>Observed {{ new Date(row.observed_at).toLocaleString() }}.</span>
    </component>
</template>

<style src="./load-track.css"></style>
<style scoped>
.compact-quota { display: grid; grid-column: 1 / -1; grid-template-columns: subgrid; align-items: center; width: 100%; min-width: 0; padding: var(--md-space-8) var(--md-space-16); border: 0; background: transparent; color: var(--md-on-surface); text-align: left; font: inherit; font-size: var(--md-type-label-small-size); line-height: var(--md-type-label-small-line-height); }
.compact-quota[hidden] { display: none; }
button.compact-quota { min-height: var(--md-target-row); cursor: pointer; }
.compact-agent { grid-column: 1; padding-inline-end: var(--md-space-8); white-space: nowrap; }
.compact-label { grid-column: 2; margin-inline-end: var(--md-space-4); overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.compact-quota[data-current] { background: var(--md-primary-container); color: var(--md-on-primary-container); }
.compact-window[data-window="five_hour"] { grid-column: 3; }
.compact-window[data-window="seven_day"] { grid-column: 4; margin-inline-start: var(--md-space-4); }
.compact-window { min-width: 0; text-align: center; }
.compact-value { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
[data-profile="eink"] .compact-quota[data-current], [data-theme="eink"] .compact-quota[data-current] { outline: 1px solid var(--md-on-surface); font-weight: var(--md-type-emphasis-weight); }
</style>
