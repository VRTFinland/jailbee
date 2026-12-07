<script setup lang="ts">
import {computed} from 'vue'
import type {QuotaRow} from '../../protocol'
import CompactQuota from './CompactQuota.vue'

const props = defineProps<{rows: (QuotaRow & {current?: boolean})[]; action?: boolean; now?: number; rowClass?: string}>()
const emit = defineEmits<{click: []}>()
const counts = computed(() => {
    const counts = new Map<string, number>()
    for (const row of props.rows) counts.set(row.agent, (counts.get(row.agent) ?? 0) + 1)
    return counts
})
</script>

<template>
    <div class="compact-quota-list" :data-accounts="[...counts.values()].some(count => count > 1) || undefined">
        <CompactQuota v-for="row in rows" :key="JSON.stringify([row.agent, row.account, row.group])"
            :class="rowClass" :row="row" :show-account="(counts.get(row.agent) ?? 0) > 1"
            :action="action" :now="now" @click="emit('click')" />
    </div>
</template>

<style scoped>
.compact-quota-list { display: grid; grid-template-columns: max-content 0 minmax(0, 1fr) minmax(0, 1fr); }
.compact-quota-list[data-accounts] { grid-template-columns: max-content minmax(0, .8fr) minmax(0, 1fr) minmax(0, 1fr); }
</style>
