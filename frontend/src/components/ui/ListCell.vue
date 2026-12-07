<script setup lang="ts">
import {computed} from 'vue'
import type {ContainerRow, SyncTargetKind} from '../../protocol'
import MetricPopover from './MetricPopover.vue'
import StatusChip from './StatusChip.vue'
import Icon from './Icon.vue'
import type {IconName} from './material-symbols/paths'
import {agentStatus, compactAge, containerStatus, sortSessions} from './status'

const props = defineProps<{column: string; text: string; row: ContainerRow}>()
const card = computed(() => props.row.card)
const session = computed(() => sortSessions(card.value?.sessions ?? [])[0])
const agent = computed(() => agentStatus(session.value?.state ?? props.row.agent))
const age = computed(() => session.value?.state_age_seconds ?? session.value?.activity_age_seconds)
const state = computed(() => containerStatus(props.row))
const metric = computed(() => props.column === 'cpu' ? 'cpu' : ['mem_pct', 'mem', 'mem_used'].includes(props.column) ? 'memory' : null)
const fill = computed(() => {
    if (!card.value || !metric.value) return null
    const {cpu, memory} = card.value
    const percent = metric.value === 'cpu'
        ? cpu.percent == null ? null : cpu.percent / (cpu.limit_cores || 1)
        : memory.used_bytes == null || !memory.limit_bytes ? null : memory.used_bytes / memory.limit_bytes * 100
    return percent == null ? null : `${Math.min(100, Math.max(0, percent))}%`
})
const sync = computed(() => props.column === 'sync' && card.value?.git.target ? card.value.git : null)
const syncIcons: Record<SyncTargetKind, IconName> = {host: 'call-split', orchestrator: 'hub', pr: 'merge'}
const syncLabel = computed(() => {
    const git = sync.value
    if (!git) return undefined
    return `Git${git.ref_label ? ` ${git.ref_label}` : ''}: ahead ${git.ahead ?? 'unavailable'}, behind ${git.behind ?? 'unavailable'}${git.diff ? `, diff ${git.diff}` : ''}`
})
const diff = computed(() => (sync.value?.diff ?? props.text).match(/(\+\d+)\s+(-\d+)/))
const mergeIssue = computed(() => !['', '—', '-', 'clean', 'ok', '✓'].includes(props.text.trim().toLowerCase()))
const prUrl = computed(() => card.value?.pr?.slug ? `https://github.com/${card.value.pr.slug}/pull/${card.value.pr.number}` : null)
const outbox = computed(() => props.text.trim().match(/^✉?\s*([1-9]\d*)$/)?.[1])
const childSummary = computed(() => [
    `${props.row.active_child_count ?? 0} active`,
    ...Object.entries(props.row.child_states ?? {}).map(([kind, count]) => `${count} ${kind}`),
].join(' · '))
</script>

<template>
    <MetricPopover v-if="card && metric" :metric="metric" :history="card.history ?? []" :percent="card.cpu.percent" :limit-cores="card.cpu.limit_cores" :used-bytes="card.memory.used_bytes" :limit-bytes="card.memory.limit_bytes">
        <span class="resource" :data-load="metric === 'cpu' ? card.cpu.load_level : card.memory.load_level">
            <span v-if="fill !== null" class="bar" data-resource-bar aria-hidden="true"><span :style="{width: fill}" /></span>{{ text }}
        </span>
    </MetricPopover>
    <StatusChip v-else-if="(column === 'agent' || column === 'agent_compact') && agent" v-bind="agent"
        :label="`${session?.state ?? row.agent}${age == null ? '' : ` ${compactAge(age)}`}`" />
    <StatusChip v-else-if="column === 'state'" v-bind="state" :icon-only="state.status === 'running'" />
    <span v-else-if="column === 'doing'" class="process" :title="text">{{ text }}</span>
    <template v-else-if="column === 'conflict'">
        <span v-if="mergeIssue" class="badge conflict" data-merge-warning><Icon name="warning" size="small" />{{ text }}</span>
    </template>
    <component :is="prUrl ? 'a' : 'span'" v-else-if="column === 'pr' && card?.pr" class="badge pr"
        :href="prUrl ?? undefined" :target="prUrl ? '_blank' : undefined" :rel="prUrl ? 'noopener noreferrer' : undefined"
        :aria-label="`Pull request ${card.pr.number}: ${card.pr.state ?? 'unknown state'}`" @click.stop>
        <Icon name="merge" size="small" />#{{ card.pr.number }}
    </component>
    <span v-else-if="column === 'outbox' && outbox" class="badge" role="img" :aria-label="`${outbox} pending outbox ${outbox === '1' ? 'action' : 'actions'}`"><Icon name="mail" size="small" />{{ outbox }}</span>
    <span v-else-if="column === 'sync' && sync" class="sync" :title="syncLabel">
        <Icon v-if="sync.target" :name="syncIcons[sync.target]" size="small" />
        <span v-if="sync.ahead !== 0" class="ahead">↑{{ sync.ahead ?? '•' }}</span>
        <span v-if="sync.behind !== 0" class="behind">↓{{ sync.behind ?? '•' }}</span>
        <span v-if="diff" class="diff"><span class="added" data-additions>{{ diff[1] }}</span> <span class="removed" data-deletions>{{ diff[2] }}</span></span>
        <span v-else-if="sync.diff" class="muted">{{ sync.diff }}</span>
    </span>
    <span v-else-if="column === 'wt' && diff" class="diff"><span class="added" data-additions>{{ diff[1] }}</span> <span class="removed" data-deletions>{{ diff[2] }}</span></span>
    <span v-else-if="column === 'wt' && text.trim() === 'clean'" class="muted" title="Clean worktree" aria-label="Clean worktree">✓</span>
    <span v-else-if="column === 'children' && row.child_count" class="badge" :title="childSummary">{{ row.active_child_count ?? 0 }}/{{ row.child_count }}</span>
    <template v-else-if="column === 'ahead_count' || column === 'behind_count'">
        <span v-if="text.trim() !== '0'" :class="column === 'ahead_count' ? 'ahead' : 'behind'">{{ /^\d+$/.test(text.trim()) ? (column === 'ahead_count' ? '↑' : '↓') : '' }}{{ text }}</span>
    </template>
    <template v-else>{{ text }}</template>
</template>

<style scoped>
.resource, .badge, .sync { display: inline-flex; align-items: center; gap: var(--md-space-4); }
.bar { display: inline-block; width: var(--md-space-32); height: var(--md-space-4); background: var(--md-surface-container-highest); }
.resource[data-load="ok"] { color: var(--md-indicator-load-ok); }
.resource[data-load="mid"] { color: var(--md-indicator-load-mid); }
.resource[data-load="hi"] { color: var(--md-indicator-load-hi); }
.bar, .bar span { border-radius: var(--md-shape-extra-small); }
.bar span { display: block; height: 100%; background: var(--md-indicator-load-ok); }
.resource[data-load="mid"] .bar span { background: var(--md-indicator-load-mid); }
.resource[data-load="hi"] .bar span { background: var(--md-indicator-load-hi); }
.badge { padding: 0 var(--md-space-4); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-full); }
.process { display: block; overflow: hidden; max-width: calc(var(--md-target-row) * 3); text-overflow: ellipsis; }
.conflict, .removed { color: var(--md-indicator-load-hi); }
.added { color: var(--md-indicator-load-ok); }
.ahead { color: var(--md-indicator-git-ahead); }
.behind { color: var(--md-indicator-git-behind); }
.pr { color: var(--md-indicator-pr); text-decoration: none; }
.pr:hover { text-decoration: underline; }
.ahead, .behind, .added, .removed, .pr, .conflict, .resource { background: var(--md-indicator-surface); }
.muted { color: var(--md-on-surface-variant); }
</style>
