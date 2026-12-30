<script setup lang="ts">
import {computed} from "vue"
import CardTarget from "../CardTarget.vue"
import {agentStatus, exactAge} from "../status"
import {useCard} from "./cardContext"

/**
 * What the container was last used for: the title of its most recently active
 * session, live or ended, leading to that very transcript. The server binds
 * title and identity together and sends nothing it cannot vouch for; a title
 * that names no work is left out too.
 */
const {card, sessions, navigated} = useCard()
const latest = computed(() => {
    const session = card.value?.latest_session
    return session && session.title.trim() && !session.title_is_generic ? session : undefined
})
const facts = computed(() => {
    const session = latest.value
    if (!session) return undefined
    const live = sessions.value.find(own => own.agent === session.agent && own.session_id === session.session_id)
    const state = session.live === false ? "ended" : session.live ? live ? agentStatus(live.state)!.label : "live" : "live or ended: the agents could not be read"
    return {
        // Another session is another element, so a press on this title cannot open that one.
        key: JSON.stringify([session.prefix, session.agent, session.session_id]),
        to: {name: "session", params: {prefix: session.prefix, agent: session.agent, sessionId: session.session_id}},
        hint: [`Latest session of this container · ${session.agent} · ${state}`,
            session.title_is_fallback && "The agent gave no title: this is how the session began",
            `Last activity ${exactAge(session.activity_age_seconds)} ago`, "Open the transcript"].filter(Boolean).join("\n"),
    }
})
</script>

<template>
    <CardTarget v-if="latest && facts" :key="facts.key" class="latest" :to="facts.to" :label="latest.title" :hint="facts.hint"
        data-latest-session :data-ended="latest.live === false || undefined" @activate="navigated()"><span class="title">{{ latest.title }}</span></CardTarget>
</template>

<style scoped>
.latest { padding-inline: var(--md-container-card-inset); color: var(--md-on-surface); font-size: var(--md-container-card-state-age); }
.latest[data-ended] { color: var(--md-on-surface-variant); font-style: italic; }
.title { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
