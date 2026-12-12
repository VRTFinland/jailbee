<script setup lang="ts">
import {computed} from 'vue'
import type {LiveSession} from '../recentSessions'
import {agentStatus} from './ui/status'
import MenuRow from './ui/MenuRow.vue'
import SessionTitle from './ui/SessionTitle.vue'

const props = defineProps<{sessions: LiveSession[]; containerLabel: (name: string) => string}>()
const emit = defineEmits<{select: [session: LiveSession]}>()
const rows = computed(() => props.sessions.map(session => ({session, status: agentStatus(session.state)!})))
</script>

<template>
    <MenuRow v-for="{session, status} in rows" :key="`${session.prefix}:${session.agent}:${session.id}`" action class="menu-row session-row" @click="emit('select', session)">
        <span class="session-dot" :data-activity="status.status" role="img" :aria-label="status.label" :title="status.label" />
        <span class="ui-menu-label"><SessionTitle :title="session.title" /><small>{{ containerLabel(session.container) }}</small></span>
    </MenuRow>
</template>

<style src="./ui/session-dot.css"></style>
<style scoped>
.session-row[hidden] { display: none; }
.session-row { gap: var(--md-space-8); }
.session-row small { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--md-on-surface-variant); }
.session-dot { flex: none; }
.session-dot[data-activity="shell"] { border-color: var(--md-agent-shell); border-style: dashed; }
.session-dot[data-activity="unknown"] { border-radius: var(--md-shape-none); }
</style>
