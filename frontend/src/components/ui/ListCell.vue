<script setup lang="ts">
import {computed} from 'vue'
import type {ContainerRow} from '../../protocol'
import MetricPopover from './MetricPopover.vue'
import StatusChip from './StatusChip.vue'
import Icon from './Icon.vue'
import {agentStatus, compactAge, containerStatus, sortSessions} from './status'

const props = defineProps<{column: string; text: string; row: ContainerRow}>()
const card = computed(() => props.row.card)
const session = computed(() => sortSessions(card.value?.sessions ?? [])[0])
const agent = computed(() => agentStatus(session.value?.state ?? props.row.agent))
const resource = computed(() => props.column === 'cpu' ? card.value?.cpu.percent : card.value?.memory.used_bytes != null && card.value.memory.limit_bytes ? card.value.memory.used_bytes / card.value.memory.limit_bytes * 100 : null)
const width = computed(() => `${Math.min(100, Math.max(0, props.column === 'cpu' && card.value?.cpu.limit_cores ? (resource.value ?? 0) / card.value.cpu.limit_cores : resource.value ?? 0))}%`)
const diff = computed(() => props.text.match(/([+]\d+)\s+(-\d+)/))
const prUrl = computed(() => card.value?.pr?.slug ? `https://github.com/${card.value.pr.slug}/pull/${card.value.pr.number}` : null)
</script>

<template>
    <MetricPopover v-if="card && (column === 'cpu' || column === 'mem_pct' || column === 'mem' || column === 'mem_used')" :metric="column === 'cpu' ? 'cpu' : 'memory'" :history="card.history ?? []" :percent="card.cpu.percent" :limit-cores="card.cpu.limit_cores" :used-bytes="card.memory.used_bytes" :limit-bytes="card.memory.limit_bytes">
        <span class="resource" :data-load="column === 'cpu' ? card.cpu.load_level : card.memory.load_level"><span class="bar" data-resource-bar aria-hidden="true"><span :style="{width}" /></span>{{ text }}</span>
    </MetricPopover>
    <StatusChip v-else-if="(column === 'agent' || column === 'agent_compact') && agent" v-bind="agent">{{ session?.state ?? row.agent }}<template v-if="session?.activity_age_seconds != null"> {{ compactAge(session.activity_age_seconds) }}</template></StatusChip>
    <StatusChip v-else-if="column === 'state'" v-bind="containerStatus(row)" />
    <span v-else-if="column === 'conflict' && text.trim() && !['—', '-', 'clean', 'ok', '✓'].includes(text.trim().toLowerCase())" class="badge conflict">{{ text }}</span>
    <span v-else-if="column === 'conflict'"></span>
    <component :is="prUrl ? 'a' : 'span'" v-else-if="column === 'pr' && card?.pr" class="badge pr" :href="prUrl ?? undefined" :target="prUrl ? '_blank' : undefined" :rel="prUrl ? 'noopener noreferrer' : undefined" @click.stop><Icon name="merge" size="small" />#{{ card.pr.number }}</component>
    <span v-else-if="column === 'outbox' && text.trim() && !['—', '-', '0'].includes(text.trim())" class="badge"><Icon name="mail" size="small" />{{ text.replace('✉', '').trim() }}</span>
    <span v-else-if="column === 'wt' && diff"><span class="added" data-additions>{{ diff[1] }}</span> <span class="removed" data-deletions>{{ diff[2] }}</span></span>
    <span v-else-if="column === 'children' && row.child_count" class="badge">{{ row.active_child_count ?? 0 }}/{{ row.child_count }}</span>
    <span v-else-if="column === 'ahead_count' || column === 'behind_count'" :class="column === 'ahead_count' ? 'added' : 'removed'">{{ text }}</span>
    <template v-else>{{ text }}</template>
</template>

<style scoped>
.resource, .badge { display: inline-flex; align-items: center; gap: var(--md-space-4); }
.bar { display: inline-block; width: var(--md-space-32); height: var(--md-space-4); background: var(--md-surface-container-highest); }
.bar span { display: block; height: 100%; background: var(--md-indicator-load-ok); }
.resource[data-load="mid"] .bar span { background: var(--md-indicator-load-mid); }
.resource[data-load="hi"] .bar span { background: var(--md-indicator-load-hi); }
.badge { padding: 0 var(--md-space-4); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-full); }
.conflict, .removed { color: var(--md-indicator-load-hi); }
.added { color: var(--md-indicator-git-ahead); }
.pr { color: var(--md-indicator-pr); text-decoration: none; }
</style>
