<script setup lang="ts">
import {computed} from 'vue'
import {RouterLink} from 'vue-router'
import type {ContainerCardData, ContainerRow, DisplayMode} from '../../protocol'
import {contextLabel, contextSize} from './context'
import MetricPopover from './MetricPopover.vue'
import StatusChip from './StatusChip.vue'
import Spinner from './Spinner.vue'
import Icon from './Icon.vue'
import SyncBadge from './SyncBadge.vue'
import PrBadge from './PrBadge.vue'
import ChildCountPill from './ChildCountPill.vue'
import InboxBadge from './InboxBadge.vue'
import ExceptionLinks from './ExceptionLinks.vue'
import {agentStatus, containerStatus, sortSessions} from './status'
import {sessionLabel} from './sessionLabel'
import {MORE_SESSIONS, SESSIONS_UNKNOWN} from './card/cardSessions'

function dotLabel(session: ContainerCardData['sessions'][number]) {
    const usage = session.context
    const amount = !usage ? 'unknown' : usage.context_percent !== null ? `${usage.context_percent}%` : `${contextSize(usage.context_tokens)} tokens`
    const urgency = usage && usage.context_urgency !== 'normal' ? ` ${usage.context_label}` : ''
    return [sessionLabel(session), session.model ?? 'Model unknown', `Context ${amount}${urgency}`, `Cache ${session.cache_state ?? 'unknown'}`, session.latest_task, unread.value && MORE_SESSIONS].filter(Boolean).join(' · ')
}
function dotRoute(session: ContainerCardData['sessions'][number]) {
    return props.prefix && session.session_id ? {name: 'session', params: {prefix: props.prefix, agent: session.agent, sessionId: session.session_id}} : null
}

const props = defineProps<{column: string; text: string; row: ContainerRow; sectionLinks?: boolean; exceptionDisplayOnly?: boolean; prefix?: string; shortcuts?: boolean; busyLabel?: string | null; displayMode?: DisplayMode}>()
const emit = defineEmits<{section: [section: string, event: MouseEvent]; shortcut: [kind: 'outbox' | 'orchestration']}>()
const sectionColumns: Record<string, string> = {
    sync: 'git', wt: 'git', conflict: 'git', ahead_count: 'git', behind_count: 'git', host_ahead: 'git', host_behind: 'git',
    network: 'exceptions', loose_until: 'exceptions', mounts: 'mounts', inbox: 'attention',
}
const section = computed(() => props.sectionLinks ? sectionColumns[props.column] : undefined)
const sectionRoute = computed(() => ({name: 'container', params: {name: props.row.name}, query: {section: section.value}}))
const hasText = computed(() => !['', '-', '—'].includes(props.text.trim()))
const exceptionKind = computed(() => {
    switch (props.column) {
        case 'network': return 'network'
        case 'mounts': return 'mounts'
        case 'loose_until': return 'loose'
    }
})
const hasSection = computed(() => section.value && !exceptionKind.value && (
    props.column === 'inbox' ? !!card.value?.inbox_unread || hasText.value :
    props.column === 'conflict' ? mergeIssue.value : hasText.value
))
const card = computed(() => props.row.card)
const context = computed(() => props.column === 'context' ? card.value?.context : null)
const contextFill = computed(() => context.value?.context_percent ?? null)
const unread = computed(() => card.value?.sessions_known === false)
const sessions = computed(() => sortSessions(card.value?.sessions ?? []))
const state = computed(() => containerStatus(props.row))
const busy = computed(() => props.row.create_phase ? `Creating · ${props.row.create_phase}` : props.busyLabel)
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
const mergeIssue = computed(() => !['', '—', '-', '?', 'clean', 'ok', '✓'].includes(props.text.trim().toLowerCase()))
const outbox = computed(() => props.text.trim().match(/^✉?\s*([1-9]\d*)$/)?.[1])
</script>

<template>
    <RouterLink v-if="hasSection" v-slot="{href, navigate}" custom :to="sectionRoute">
        <a class="section-cell ui-focus-ring" :href="href"
            :aria-label="column === 'conflict' ? text : undefined" :title="column === 'conflict' ? text : undefined" @click="emit('section', section!, $event); navigate($event)">
            <ListCell :column="column" :text="text" :row="row" />
        </a>
    </RouterLink>
    <span v-else-if="exceptionKind && card?.exceptions" class="section-cell">
        <ExceptionLinks :exceptions="card.exceptions" :name="row.name" :kind="exceptionKind"
            :section="section" :fallback="text" :display-only="exceptionDisplayOnly" @navigate="section && emit('section', section, $event)" />
    </span>
    <MetricPopover v-else-if="card && metric" :metric="metric" :history="card.history ?? []" :percent="card.cpu.percent" :limit-cores="card.cpu.limit_cores" :used-bytes="card.memory.used_bytes" :limit-bytes="card.memory.limit_bytes">
        <span class="resource" :data-load="load" :role="displayMode === 'bar' && fill !== null ? 'img' : undefined"
            :aria-label="displayMode === 'bar' && fill !== null ? text : undefined">
            <span v-if="fill !== null && displayMode !== 'number'" class="bar ui-load-track" :data-level="level" data-resource-bar aria-hidden="true"><span class="ui-load-fill" :style="{width: fill}" /></span><template v-if="fill === null || displayMode !== 'bar'">{{ text }}</template>
        </span>
    </MetricPopover>
    <span v-else-if="context" class="resource context" :data-level="context.context_urgency" role="img" :aria-label="contextLabel(context)" :title="contextLabel(context)">
        <span v-if="contextFill !== null && displayMode !== 'number'" class="bar ui-load-track" data-resource-bar :data-level="context.context_urgency" aria-hidden="true"><span class="ui-load-fill" :style="{width: `${Math.min(100, contextFill)}%`}" /></span>
        <!-- The server's text already ends in the urgency's word; a bar alone keeps that word. -->
        <template v-if="contextFill === null || displayMode !== 'bar'">{{ text }}</template>
        <template v-else-if="context.context_urgency !== 'normal'">{{ context.context_label }}</template>
    </span>
    <template v-else-if="column === 'agent' || column === 'agent_compact'">
        <span v-if="sessions.length" class="session-dots">
            <component :is="dotRoute(session) ? RouterLink : 'span'" v-for="(session, index) in sessions" :key="session.session_id ?? index"
                :to="dotRoute(session) ?? undefined" :role="dotRoute(session) ? undefined : 'img'" class="session-dot-target ui-focus-ring" :aria-label="dotLabel(session)" :title="dotLabel(session)" @click.stop>
                <span class="session-dot" :data-activity="agentStatus(session.state)?.status" :data-cold="session.cache_state === 'cold' || undefined" aria-hidden="true" />
            </component>
        </span>
        <router-link v-else :to="{name: 'container', params: {name: row.name}}" :aria-label="unread ? SESSIONS_UNKNOWN : undefined" :title="unread ? SESSIONS_UNKNOWN : undefined" @click.stop>{{ unread ? '?' : text || '—' }}</router-link>
    </template>
    <template v-else-if="column === 'state'">
        <Spinner v-if="busy" :label="busy" :title="busy" />
        <slot v-else name="state" :status="state"><StatusChip v-bind="state" icon-only /></slot>
    </template>
    <span v-else-if="column === 'doing'" class="process" :title="text">{{ text }}</span>
    <template v-else-if="column === 'conflict'">
        <span v-if="mergeIssue" class="conflict" data-merge-warning role="img" :aria-label="text" :title="text"><Icon name="warning" size="small" /></span>
        <span v-else-if="text.trim() === '?'" class="muted" role="img" aria-label="Merge conflicts unknown" title="Merge conflicts unknown">?</span>
    </template>
    <span v-else-if="column === 'context' && unread" class="muted" role="img" aria-label="Context unknown" title="Context unknown">?</span>
    <PrBadge v-else-if="column === 'pr' && card?.pr" :pr="card.pr" />
    <template v-else-if="column === 'outbox' && outbox"><button v-if="shortcuts" type="button" class="badge shortcut ui-focus-ring" :aria-label="`${outbox} pending outbox ${outbox === '1' ? 'action' : 'actions'}`" @click.stop="emit('shortcut', 'outbox')"><Icon name="mail" size="small" />{{ outbox }}</button><span v-else class="badge" role="img" :aria-label="`${outbox} pending outbox ${outbox === '1' ? 'action' : 'actions'}`"><Icon name="mail" size="small" />{{ outbox }}</span></template>
    <SyncBadge v-else-if="column === 'sync' && card" :git="card.git" />
    <span v-else-if="column === 'wt' && diff" class="diff"><span class="added" data-additions>{{ diff[1] }}</span> <span class="removed" data-deletions>{{ diff[2] }}</span></span>
    <span v-else-if="column === 'wt' && text.trim() === 'clean'" class="muted" title="Clean worktree" aria-label="Clean worktree">✓</span>
    <template v-else-if="column === 'children' && row.child_count"><button v-if="shortcuts && row.orchestrator" type="button" class="shortcut ui-focus-ring" :aria-label="`Orchestration for ${row.short_name}: ${row.active_child_count ?? 0} active, ${row.child_count} total`" @click.stop="emit('shortcut', 'orchestration')"><ChildCountPill :row="row" /></button><ChildCountPill v-else :row="row" /></template>
    <InboxBadge v-else-if="column === 'inbox' && card?.inbox_unread" :count="card.inbox_unread" />
    <template v-else-if="column === 'ahead_count' || column === 'behind_count'">
        <span v-if="hasText" :class="column === 'ahead_count' ? 'ahead' : 'behind'">{{ /^\d+$/.test(text.trim()) ? (column === 'ahead_count' ? '↑' : '↓') : '' }}{{ text.trim() === '↓•' ? '↓?' : text }}</span>
    </template>
    <template v-else>{{ text }}</template>
</template>

<style src="./load-track.css"></style>
<style src="./session-dot.css"></style>
<style scoped>
.session-dots { display: inline-flex; align-items: center; gap: var(--md-space-4); }
.session-dot-target { display: inline-flex; align-items: center; justify-content: center; padding: var(--md-space-4); border-radius: var(--md-shape-full); }
@media (pointer: coarse) {
    a.session-dot-target { min-inline-size: var(--md-target-min); min-block-size: var(--md-target-min); box-sizing: border-box; }
}
.session-dot[data-cold]::after { content: ''; position: absolute; right: 0; top: 0; width: var(--md-space-4); height: var(--md-space-4); border-radius: var(--md-shape-full); background: var(--md-cache-cold); outline: 1px solid var(--md-surface); }
.resource, .badge, .sync { display: inline-flex; align-items: center; gap: var(--md-space-4); }
.bar { width: var(--md-space-32); height: var(--md-space-4); }
.resource[data-load="ok"] { color: var(--md-indicator-load-ok); }
.resource[data-load="mid"] { color: var(--md-indicator-load-mid); }
.resource[data-load="hi"] { color: var(--md-indicator-load-hi); }
.context[data-level="normal"] { color: var(--md-on-surface-variant); }
.context[data-level="warning"] { color: var(--md-indicator-caution); }
.context[data-level="optimize"] { color: var(--md-indicator-load-mid); }
.context[data-level="pressure"] { color: var(--md-indicator-load-hi); }
.shortcut { min-inline-size: var(--md-target-min); min-block-size: var(--md-target-min); justify-content: center; border: 0; padding: 0; background: transparent; color: inherit; font: inherit; cursor: pointer; }
.badge { padding: 0 var(--md-space-4); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-full); }
.section-cell { display: inline-flex; align-items: center; gap: var(--md-space-4); }
a.section-cell { color: inherit; text-decoration: none; }
a.section-cell:hover { text-decoration: underline; }
.process { display: block; overflow: hidden; max-width: calc(var(--md-target-row) * 3); text-overflow: ellipsis; }
.conflict { display: inline-flex; }
.conflict, .removed { color: var(--md-indicator-negative); }
.added { color: var(--md-indicator-positive); }
.ahead { color: var(--md-indicator-git-ahead); }
.behind { color: var(--md-indicator-git-behind); }
.pr { color: var(--md-indicator-pr); text-decoration: none; }
.pr:hover { text-decoration: underline; }
.ahead, .behind, .added, .removed, .pr, .conflict, .resource { background: var(--md-indicator-surface); }
.muted { color: var(--md-on-surface-variant); }
/* The light e-ink backing needs black ink, whatever the theme's neutral. */
@scope ([data-profile="eink"]) to ([data-profile]) {
    .context[data-level="normal"] { color: var(--md-indicator-load-ok); }
}
</style>
