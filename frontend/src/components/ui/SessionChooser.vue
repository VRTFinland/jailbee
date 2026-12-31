<script lang="ts">
/** A session by identity alone: whether it is live is for the chooser to tell. */
export interface CurrentSession {agent: string; session_id: string; title?: string | null}
</script>

<script setup lang="ts">
import {computed, ref, watch} from "vue"
import {useRoute, type RouteLocationRaw} from "vue-router"
import type {CardSession} from "../../protocol"
import Dialog from "./Dialog.vue"
import Icon from "./Icon.vue"
import ListRow from "./ListRow.vue"
import SessionPill from "./SessionPill.vue"
import SessionPillPlaceholder from "./SessionPillPlaceholder.vue"
import {MORE_SESSIONS, sessionKeys, sessionRefusal, sessionRoute} from "./card/cardSessions"
import {modelLabel} from "./card/sessionModel"
import {agentStatus} from "./status"

/**
 * Every session of one container, whatever its state. The rows hold their
 * places while the chooser is open: a session that ends stays as an ended row
 * that opens its own transcript, and a new one comes last.
 */
const props = defineProps<{
    /** Most urgent first. */
    sessions: readonly CardSession[]
    /** Some live agents could not be read, so others may be missing from `sessions`. */
    incomplete?: boolean
    /** The container's short name. */
    name: string
    prefix?: string
    /** The session being read, which keeps its row when it is no longer among the live ones. */
    current?: CurrentSession
    /** The element the chooser opens from and returns focus to. */
    anchor?: HTMLElement
    /** Where focus returns instead, when a shortcut opened the chooser. */
    origin?: HTMLElement
}>()
const emit = defineEmits<{navigate: []}>()
const open = defineModel<boolean>("open", {default: false})

/** The key of the session being read: with an id there is one of it. */
const currentKey = computed(() => props.current && sessionKeys([current(props.current)])[0]!)
function current({agent, session_id, title}: CurrentSession): CardSession {
    return {agent, session_id, title, state: "idle", activity_age_seconds: null, identity: "unique"}
}

interface Row {key: string; session: CardSession; live: boolean}
const rows = ref<Row[]>([])
watch([open, () => props.sessions, currentKey], ([shown], [wasShown]) => {
    if (!shown) return
    const keys = sessionKeys(props.sessions)
    const live = new Map(keys.map((key, index) => [key, props.sessions[index]!]))
    const held = wasShown ? rows.value : []
    rows.value = [
        // A session without an id cannot be followed, so it leaves with its reading.
        ...held.flatMap(row => live.has(row.key) ? [{key: row.key, session: live.get(row.key)!, live: true}]
            : row.session.session_id ? [{...row, live: false}] : []),
        ...keys.filter(key => !held.some(row => row.key === key)).map(key => ({key, session: live.get(key)!, live: true})),
    ]
    if (props.current && !rows.value.some(row => row.key === currentKey.value))
        rows.value.push({key: currentKey.value!, session: current(props.current), live: false})
}, {immediate: true})
const entries = computed(() => rows.value.map(({key, session, live}) => {
    const refusal = sessionRefusal(props.prefix, session)
    const current = key === currentKey.value
    const model = modelLabel(session)
    return {key, session, live, current, to: sessionRoute(props.prefix, session), title: session.title || `${session.agent} session`,
        facts: [session.agent, live ? agentStatus(session.state)!.label : props.incomplete ? "live or ended" : "ended", model !== "?" && model, current && "Current", refusal].filter(Boolean).join(" · ")}
}))
const liveCount = computed(() => rows.value.filter(row => row.live).length)
const history = computed<RouteLocationRaw | undefined>(() => props.prefix ? {name: "repo-sessions", params: {prefix: props.prefix}} : undefined)

const route = useRoute()
watch(() => route?.fullPath, () => { open.value = false })
/** The router claims a plain click on a link; a modified one opens elsewhere and leaves the chooser open. */
function followed(event: MouseEvent) {
    if (!event.defaultPrevented) return
    open.value = false
    emit("navigate")
}
</script>

<template>
    <Dialog v-model:open="open" :title="`${name} · ${liveCount} live`" placement="popover" :popover-anchor="anchor" :return-focus="origin" close-label="Close sessions">
        <p v-if="incomplete" class="incomplete">{{ MORE_SESSIONS }}.</p>
        <ul class="sessions">
            <ListRow v-for="entry in entries" :key="entry.key" compact pill-leading :to="entry.to" :title="entry.title" :secondary="entry.facts" :selected="entry.current" :ended="!entry.live && !incomplete" @click="followed">
                <template #leading>
                    <SessionPill v-if="entry.live" :state="entry.session.state" :age="entry.session.state_age_seconds" :recent-idle="entry.session.recent_idle" :agent="entry.session.agent" :cache="entry.session.cache_state" :cache-age="entry.session.cache_age_seconds" />
                    <SessionPillPlaceholder v-else />
                </template>
                <template v-if="entry.current" #trailing><Icon name="check" size="small" /></template>
            </ListRow>
            <ListRow v-if="history" compact pill-leading :to="history" title="Session history" @click="followed">
                <template #leading><Icon name="history" size="small" /></template>
            </ListRow>
        </ul>
    </Dialog>
</template>

<style scoped>
.incomplete { margin: var(--md-space-8) 0 0; color: var(--md-on-surface-variant); font-size: var(--md-type-label-small-size); }
.sessions { display: grid; gap: var(--md-space-4); margin: var(--md-space-8) 0 0; padding: 0; list-style: none; }
</style>
