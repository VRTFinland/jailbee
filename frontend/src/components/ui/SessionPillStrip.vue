<script setup lang="ts">
import {computed} from 'vue'
import {useRouter} from 'vue-router'
import CardTarget from './CardTarget.vue'
import Menu, {type MenuItem} from './Menu.vue'
import SessionPill from './SessionPill.vue'
import {sessionRoute, type CardSession} from './card/cardSessions'
import {sessionLabel, sessionsTooltip} from './pillFit'

/** A card's sessions, most urgent first: `shown` of them, and a picker for the rest. */
const props = defineProps<{sessions: CardSession[]; prefix?: string; name: string; shown: number}>()
const emit = defineEmits<{navigate: []}>()
const router = useRouter()
const folded = computed(() => Math.max(0, props.sessions.length - props.shown))
const route = (session: CardSession) => sessionRoute(props.prefix, session)
const items = computed<MenuItem[]>(() => props.sessions.flatMap((session, index) => index >= props.shown ? [{value: String(index), label: sessionLabel(session), ...(route(session) ? {} : {disabled: true})}] : []))
function open(value: string) {
    const session = props.sessions[Number(value)]
    const target = session && route(session)
    if (target) { void router.push(target); emit('navigate') }
}
</script>

<template>
    <span class="session-strip">
        <CardTarget v-for="(session, index) in sessions" :key="session.session_id ?? index" class="pill-target session-target" :to="route(session)" :label="sessionLabel(session)" :hint="route(session) && 'Open session'"
            :data-folded="index >= shown || undefined" :aria-hidden="index >= shown || undefined" @activate="emit('navigate')">
            <SessionPill :state="session.state" :age="session.activity_age_seconds" :recent-idle="session.recent_idle" :agent="session.agent" :cache="session.cache_state" :cache-age="session.cache_age_seconds" :title="undefined" />
        </CardTarget>
        <Menu v-if="sessions.length > 1" class="pill-more-menu" :data-folded="!folded || undefined" :label="`More sessions in ${name}`" :items="items" @select="open">
            <template #trigger><CardTarget action class="pill-target" data-pill-more :label="`More sessions in ${name}`" :hint="sessionsTooltip(sessions)"><span class="ui-pill">+{{ folded }}</span></CardTarget></template>
        </Menu>
    </span>
</template>
<style src="./pill.css"></style>
<style scoped>
.session-strip { position: relative; display: flex; gap: var(--md-space-4); }
/* A folded pill (or an unused chip) stays in the DOM, out of flow, so it can still be measured. */
.session-strip :deep([data-folded]) { position: absolute; visibility: hidden; pointer-events: none; }
.pill-target { flex: none; width: auto; justify-content: center; }
.pill-more-menu { display: flex; }
@media (pointer: coarse) {
    .pill-target { min-width: var(--md-target-min); }
}
</style>
