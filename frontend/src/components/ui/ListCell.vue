<script setup lang="ts">
import {computed, ref} from 'vue'
import {useDashboard} from '../../dashboard'
import OutboxDialog from '../OutboxDialog.vue'
import OrchestrationDialog from '../OrchestrationDialog.vue'
import {RouterLink} from 'vue-router'
import type {ContainerRow} from '../../protocol'
import {contextLabel, contextPercent} from './context'
import MetricPopover from './MetricPopover.vue'
import StatusChip from './StatusChip.vue'
import StatusMenu from '../StatusMenu.vue'
import Icon from './Icon.vue'
import SyncBadge from './SyncBadge.vue'
import PrBadge from './PrBadge.vue'
import ChildCountPill from './ChildCountPill.vue'
import InboxBadge from './InboxBadge.vue'
import ExceptionLinks from './ExceptionLinks.vue'
import {containerStatus, sortSessions} from './status'
import SessionPillStrip from './SessionPillStrip.vue'

const props = defineProps<{column: string; text: string; row: ContainerRow; sectionLinks?: boolean; prefix?: string}>()
const emit = defineEmits<{section: [section: string, event: MouseEvent]}>()
const sectionColumns: Record<string, string> = {
    sync: 'git', wt: 'git', conflict: 'git', ahead_count: 'git', behind_count: 'git', host_ahead: 'git', host_behind: 'git',
    network: 'exceptions', loose_until: 'exceptions', mounts: 'mounts', inbox: 'attention',
}
const section = computed(() => props.sectionLinks ? sectionColumns[props.column] : undefined)
const sectionRoute = computed(() => ({name: 'container', params: {name: props.row.name}, query: {section: section.value}}))
const hasText = computed(() => !['', '-', '—'].includes(props.text.trim()))
const linkedException = computed(() => {
    const exceptions = card.value?.exceptions
    if (!exceptions) return false
    if (props.column === 'mounts') return exceptions.mounts.some(mount => mount.attached)
    if (props.column === 'loose_until') return exceptions.loose
    return props.column === 'network' && (exceptions.loose || exceptions.egress.length > 0)
})
const hasSection = computed(() => section.value && (linkedException.value || (
    props.column === 'inbox' ? !!card.value?.inbox_unread || hasText.value :
    props.column === 'conflict' ? mergeIssue.value : hasText.value
)))
const dashboard = useDashboard()
const outboxOpen = ref(false)
const orchestrationOpen = ref(false)
const card = computed(() => props.row.card)
const context = computed(() => props.column === 'context' ? card.value?.context : null)
const contextFill = computed(() => context.value ? contextPercent(context.value) : null)
const contextLoad = computed(() => context.value?.context_level === 'high' ? 'hi' : context.value?.context_level === 'warn' ? 'mid' : 'ok')
const sessions = computed(() => sortSessions(card.value?.sessions ?? []))
const state = computed(() => containerStatus(props.row))
const metric = computed(() => props.column === 'cpu' ? 'cpu' : ['mem_pct', 'mem', 'mem_used'].includes(props.column) ? 'memory' : null)
const load = computed(() => metric.value === 'cpu' ? card.value?.cpu.load_level : card.value?.memory.load_level)
const level = computed(() => load.value === 'hi' ? 'crit' : load.value === 'mid' ? 'warn' : 'ok')
const fill = computed(() => {
    if (!card.value || !metric.value) return null
    const {cpu, memory} = card.value
    const percent = metric.value === 'cpu'
        ? cpu.percent == null ? null : cpu.percent / (cpu.limit_cores || 1)
        : memory.used_bytes == null || !memory.limit_bytes ? null : memory.used_bytes / memory.limit_bytes * 100
    return percent == null ? null : `${Math.min(100, Math.max(0, percent))}%`
})
const diff = computed(() => props.text.match(/(\+\d+)\s+(-\d+)/))
const mergeIssue = computed(() => !['', '—', '-', 'clean', 'ok', '✓'].includes(props.text.trim().toLowerCase()))
const outbox = computed(() => props.text.trim().match(/^✉?\s*([1-9]\d*)$/)?.[1])
</script>

<template>
    <RouterLink v-if="hasSection && !linkedException" v-slot="{href, navigate}" custom :to="sectionRoute">
        <a class="section-cell ui-focus-ring" :href="href" @click="emit('section', section!, $event); navigate($event)">
            <ListCell :column="column" :text="text" :row="row" />
        </a>
    </RouterLink>
    <span v-else-if="linkedException && section && card?.exceptions" class="section-cell">
        <ExceptionLinks :exceptions="card.exceptions" :name="row.name"
            :kind="column === 'network' ? 'network' : column === 'mounts' ? 'mounts' : 'loose'"
            :section="section" @navigate="emit('section', section!, $event)" />
    </span>
    <MetricPopover v-else-if="card && metric" :metric="metric" :history="card.history ?? []" :percent="card.cpu.percent" :limit-cores="card.cpu.limit_cores" :used-bytes="card.memory.used_bytes" :limit-bytes="card.memory.limit_bytes">
        <span class="resource" :data-load="load">
            <span v-if="fill !== null" class="bar ui-load-track" :data-level="level" data-resource-bar aria-hidden="true"><span class="ui-load-fill" :style="{width: fill}" /></span>{{ text }}
        </span>
    </MetricPopover>
    <span v-else-if="context" class="resource" :data-load="contextLoad" role="img" :aria-label="contextLabel(context)" :title="contextLabel(context)">
        <span v-if="contextFill !== null" class="bar ui-load-track" :data-level="contextLoad === 'hi' ? 'crit' : contextLoad === 'mid' ? 'warn' : 'ok'" aria-hidden="true"><span class="ui-load-fill" :style="{width: `${Math.min(100, contextFill)}%`}" /></span>
        {{ text }}<template v-if="contextLoad !== 'ok'"> {{ contextLoad === 'hi' ? 'High' : 'Warn' }}</template>
    </span>
    <template v-else-if="column === 'agent' || column === 'agent_compact'">
        <SessionPillStrip v-if="sessions.length" :sessions="sessions" :prefix="prefix" :name="row.short_name" dense />
        <router-link v-else :to="{name: 'container', params: {name: row.name}}" @click.stop>{{ text || '—' }}</router-link>
    </template>
    <template v-else-if="column === 'state'"><StatusMenu v-if="dashboard && !dashboard.state.actionsDisabled" :name="row.name" :status="state" :icon-only="state.status === 'running'" /><StatusChip v-else v-bind="state" :icon-only="state.status === 'running'" /></template>
    <span v-else-if="column === 'doing'" class="process" :title="text">{{ text }}</span>
    <template v-else-if="column === 'conflict'">
        <span v-if="mergeIssue" class="badge conflict" data-merge-warning><Icon name="warning" size="small" />{{ text }}</span>
    </template>
    <PrBadge v-else-if="column === 'pr' && card?.pr" :pr="card.pr" />
    <template v-else-if="column === 'outbox' && outbox"><button v-if="dashboard" type="button" class="badge shortcut ui-focus-ring" :aria-label="`${outbox} pending outbox ${outbox === '1' ? 'action' : 'actions'}`" @click.stop="outboxOpen = true"><Icon name="mail" size="small" />{{ outbox }}</button><span v-else class="badge" role="img" :aria-label="`${outbox} pending outbox ${outbox === '1' ? 'action' : 'actions'}`"><Icon name="mail" size="small" />{{ outbox }}</span><OutboxDialog v-if="dashboard" v-model:open="outboxOpen" :name="row.name" /></template>
    <SyncBadge v-else-if="column === 'sync' && card" :git="card.git" />
    <span v-else-if="column === 'wt' && diff" class="diff"><span class="added" data-additions>{{ diff[1] }}</span> <span class="removed" data-deletions>{{ diff[2] }}</span></span>
    <span v-else-if="column === 'wt' && text.trim() === 'clean'" class="muted" title="Clean worktree" aria-label="Clean worktree">✓</span>
    <template v-else-if="column === 'children' && row.child_count"><button v-if="dashboard && row.orchestrator" type="button" class="shortcut ui-focus-ring" :aria-label="`Orchestration for ${row.short_name}`" @click.stop="orchestrationOpen = true"><ChildCountPill :row="row" /></button><ChildCountPill v-else :row="row" /><OrchestrationDialog v-if="dashboard && orchestrationOpen" v-model:open="orchestrationOpen" :name="row.name" /></template>
    <InboxBadge v-else-if="column === 'inbox' && card?.inbox_unread" :count="card.inbox_unread" />
    <ExceptionLinks v-else-if="column === 'network' && card?.exceptions" :exceptions="card.exceptions" :name="row.name" kind="egress" />
    <ExceptionLinks v-else-if="column === 'loose_until' && card?.exceptions" :exceptions="card.exceptions" :name="row.name" kind="loose" />
    <ExceptionLinks v-else-if="column === 'mounts' && card?.exceptions" :exceptions="card.exceptions" :name="row.name" kind="mounts" />
    <template v-else-if="column === 'ahead_count' || column === 'behind_count'">
        <span v-if="hasText" :class="column === 'ahead_count' ? 'ahead' : 'behind'">{{ /^\d+$/.test(text.trim()) ? (column === 'ahead_count' ? '↑' : '↓') : '' }}{{ text.trim() === '↓•' ? '↓?' : text }}</span>
    </template>
    <template v-else>{{ text }}</template>
</template>

<style src="./load-track.css"></style>
<style scoped>
.resource, .badge, .sync { display: inline-flex; align-items: center; gap: var(--md-space-4); }
.bar { width: var(--md-space-32); height: var(--md-space-4); }
.resource[data-load="ok"] { color: var(--md-indicator-load-ok); }
.resource[data-load="mid"] { color: var(--md-indicator-load-mid); }
.resource[data-load="hi"] { color: var(--md-indicator-load-hi); }
.shortcut { min-inline-size: var(--md-target-min); min-block-size: var(--md-target-min); justify-content: center; border: 0; padding: 0; background: transparent; color: inherit; font: inherit; cursor: pointer; }
.badge { padding: 0 var(--md-space-4); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-full); }
.section-cell { display: inline-flex; align-items: center; gap: var(--md-space-4); }
a.section-cell { color: inherit; text-decoration: none; }
a.section-cell:hover { text-decoration: underline; }
.process { display: block; overflow: hidden; max-width: calc(var(--md-target-row) * 3); text-overflow: ellipsis; }
.conflict, .removed { color: var(--md-indicator-negative); }
.added { color: var(--md-indicator-positive); }
.ahead { color: var(--md-indicator-git-ahead); }
.behind { color: var(--md-indicator-git-behind); }
.pr { color: var(--md-indicator-pr); text-decoration: none; }
.pr:hover { text-decoration: underline; }
.ahead, .behind, .added, .removed, .pr, .conflict, .resource { background: var(--md-indicator-surface); }
.muted { color: var(--md-on-surface-variant); }
</style>
