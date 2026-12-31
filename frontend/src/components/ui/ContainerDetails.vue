<script setup lang="ts">
import type {ContainerDetailsView} from "../../protocol"
import ResourceSparkline from "./ResourceSparkline.vue"
import AgentTimeline from "./AgentTimeline.vue"
import ContextMeter from "./ContextMeter.vue"
import PrBadge from "./PrBadge.vue"
import {compactNumber} from "./context"
import {agentStatus, exactAge} from "./status"
import {tokenRates} from "./tokenRate"
import {computed} from "vue"
import {looseLabel, mountLabel} from "./exceptions"
import {unknownConflicts} from "./card/cardFormat"
import {MORE_SESSIONS, SESSIONS_UNKNOWN} from "./card/cardSessions"
const props = defineProps<{details: ContainerDetailsView; fields?: string[] | null; part?: 'attention' | 'details'}>()
const attention = computed(() => (shows('inbox') && (props.details.card.inbox_unread ?? 0) > 0) || (shows('warnings') && !!props.details.card.warnings?.length) || (shows('network') && props.details.card.network === 'loose'))
/** Each section is addressable (`data-section`, and an id per container), so a
 * container view can scroll to one. */
function sectionId(section: string) { return `container-${props.details.name}-${section}` }
function shows(name: string) { return props.fields == null || props.fields.includes(name) }
function age(seconds: number | null) { return seconds === null ? 'unknown age' : seconds < 60 ? `${Math.floor(seconds)}s` : seconds < 3600 ? `${Math.floor(seconds / 60)}m` : `${Math.floor(seconds / 3600)}h` }
const mib = (value: number | null) => value === null ? null : value / 1048576
const conflicts = computed(() => shows('warnings') ? unknownConflicts(props.details.card) : null)
const rates = computed(() => tokenRates(props.details.history))
</script>
<template>
    <div class="container-details">
        <template v-if="part !== 'attention'">
        <section v-if="shows('agent') || shows('context')" :id="sectionId('sessions')" data-section="sessions">
            <h4>Agent sessions</h4>
            <p v-if="details.card.sessions_known === false">{{ details.card.sessions.length ? MORE_SESSIONS : SESSIONS_UNKNOWN }}</p>
            <p v-else-if="!details.card.sessions.length">No live sessions</p>
            <ul v-if="details.card.sessions.length"><li v-for="(session, i) in details.card.sessions" :key="session.session_id ?? i">
                <strong>{{ session.agent }}</strong> · {{ agentStatus(session.state)?.label ?? session.state }} · {{ age(session.activity_age_seconds) }}
                <p v-if="session.cache_state" class="cache" :data-cache="session.cache_state"><span v-if="session.cache_state !== 'warm'" aria-hidden="true">{{ session.cache_state === 'cooling' ? '⧗' : '❆' }}</span> prompt cache {{ session.cache_state }}<template v-if="session.cache_age_seconds != null">, last model call {{ exactAge(session.cache_age_seconds) }} ago</template><template v-if="session.model"> · {{ session.model }}</template></p>
                <p v-if="shows('agent')">{{ session.latest_task ?? 'Latest task unavailable' }}</p>
                <template v-if="shows('context')"><ContextMeter v-if="session.context" :context="session.context" /><p v-else>Context usage unknown</p></template>
            </li></ul>
        </section>
        <section v-if="shows('cpu') || shows('memory') || shows('agent_timeline') || (shows('tokens') && details.card.fresh_tokens != null)" :id="sectionId('activity')" data-section="activity" class="resources">
        <ResourceSparkline v-if="shows('cpu')" label="CPU" unit="%" :value="details.card.cpu.percent" :limit="details.card.cpu.limit_cores === null ? null : details.card.cpu.limit_cores * 100"
            :samples="details.history.map(s => ({at: s.at, value: s.cpu_percent}))" />
        <ResourceSparkline v-if="shows('memory')" label="MEM" unit="MiB" :value="mib(details.card.memory.used_bytes)" :limit="mib(details.card.memory.limit_bytes)"
            :samples="details.history.map(s => ({at: s.at, value: mib(s.memory_bytes)}))" />
        <AgentTimeline v-if="shows('agent_timeline')" :samples="details.history" />
        <ResourceSparkline v-if="shows('tokens') && details.card.fresh_tokens != null" label="Token rate" unit="tok/s" :value="rates.at(-1)?.value ?? null" :limit="null" :samples="rates" hide-limit />
        </section>
        <section v-if="shows('tokens') && details.card.fresh_tokens != null" :id="sectionId('tokens')" data-section="tokens">
            <p :aria-label="`Fresh tokens ${details.card.fresh_tokens}, cache-read tokens ${details.card.cache_read_tokens ?? 'unknown'}`">Tokens: {{ compactNumber(details.card.fresh_tokens) }} fresh · {{ details.card.cache_read_tokens == null ? 'unknown' : compactNumber(details.card.cache_read_tokens) }} cache read</p>
        </section>
        <section v-if="shows('git') || shows('pr') || conflicts" :id="sectionId('git')" data-section="git">
            <p v-if="shows('git')">Git: ahead {{ details.card.git.ahead ?? 'unknown' }}, behind {{ details.card.git.behind ?? 'unknown' }}</p>
            <p v-if="conflicts">{{ conflicts }}</p>
            <template v-if="shows('pr')">
                <p v-if="details.card.pr">PR <PrBadge :pr="details.card.pr" /> · {{ details.card.pr.state ?? 'unknown state' }}</p>
                <p v-else>No pull request</p>
            </template>
        </section>
        <section v-if="details.card.exceptions" :id="sectionId('exceptions')" data-section="exceptions" class="exceptions">
            <h4>Exceptions</h4>
            <div :id="sectionId('mounts')" data-section="mounts">
                <p v-if="!details.card.exceptions.mounts.length">Mounts: none</p>
                <template v-else><p>Mounts:</p><ul><li v-for="mount in details.card.exceptions.mounts" :key="mount.kind" :data-level="mount.level"><span class="mount-letter">{{ mount.letter }}</span> {{ mountLabel(mount, details.card.exceptions) }}</li></ul></template>
            </div>
            <p v-if="!details.card.exceptions.egress.length">Extra egress: none</p>
            <div v-else data-egress><p>Extra egress:</p><ul><li v-for="entry in details.card.exceptions.egress" :key="entry">{{ entry }}</li></ul></div>
        </section>
        <section v-if="shows('metadata')" :id="sectionId('metadata')" data-section="metadata">
            <p>Container name: {{ details.name }}</p>
            <p>Mode: {{ details.mode }}</p>
            <p>Uptime: {{ age(details.uptime_seconds) }} · Base image: {{ details.base_image ?? 'unknown' }}</p>
        </section>
        </template>
        <section v-if="part !== 'details' && attention" :id="sectionId('attention')" data-section="attention" role="region" aria-label="Needs attention">
            <p v-if="shows('inbox') && (details.card.inbox_unread ?? 0) > 0">Inbox: {{ details.card.inbox_unread ?? 'unknown' }} unread</p>
            <template v-if="shows('warnings')"><p v-for="warning in details.card.warnings" :key="warning.kind">{{ warning.label }}</p></template>
            <p v-if="shows('network') && details.card.network === 'loose'">Network: {{ details.card.network }}<template v-if="details.card.exceptions?.loose">, {{ looseLabel(details.card.exceptions) }}</template></p>
        </section>
    </div>
</template>
<style scoped>
[data-section] { scroll-margin-top: calc(var(--title-bar-height) + var(--app-banner-height, 0px) + var(--md-space-8)); }
.resources { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, calc(var(--md-target-row) * 3)), 1fr)); gap: var(--md-space-8); }
.resources > * { min-width: 0; }
h4 { margin: var(--md-space-8) 0; font-size: var(--md-type-title-small-size); }
p { margin: var(--md-space-8) 0; overflow-wrap: anywhere; }
[data-section="attention"] {
    padding: var(--md-space-8) var(--md-space-12);
    margin-bottom: var(--md-space-8);
    border: 1px solid var(--md-primary);
    border-radius: var(--md-shape-medium);
    background: var(--md-primary-container);
    color: var(--md-on-primary-container);
}
.cache { color: var(--md-on-surface-variant); }
.cache[data-cache="cooling"] > span { color: var(--md-cache-cooling); }
.cache[data-cache="cold"] > span { color: var(--md-cache-cold); }
.exceptions .mount-letter { font-family: var(--md-font-mono); font-weight: var(--md-type-emphasis-weight); }
.exceptions [data-level="off"] .mount-letter { font-weight: normal; }
ul { margin: 0; padding-left: var(--md-space-16); }
</style>
