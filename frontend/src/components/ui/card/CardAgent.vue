<script setup lang="ts">
import {computed} from "vue"
import AgentPill from "../AgentPill.vue"
import CardTarget from "../CardTarget.vue"
import {exactAge} from "../status"
import {sessionRefusal, stateLabel, type CardSession} from "./cardSessions"
import {modelEvidence, modelLabel} from "./sessionModel"
import {useCard} from "./cardContext"

/** The container's agents: one target that leads where the card's surface leads. */
defineProps<{reader?: boolean}>()
const {row, card, prefix, sessions, destination, chooserOpen, agentPill, navigated} = useCard()
const readings = computed(() => sessions.value.map(session => ({state: session.state, age: session.state_age_seconds ?? null, recentIdle: session.recent_idle, model: modelLabel(session)})))
const evidence = (session: CardSession) => [
    !session.title_is_generic && session.title,
    session.state_age_seconds != null && `In this state for ${exactAge(session.state_age_seconds)}`,
    session.activity_age_seconds != null && `Last activity ${exactAge(session.activity_age_seconds)} ago`,
    (session.cache_state === "cooling" || session.cache_state === "cold")
        && `Prompt cache ${session.cache_state}${session.cache_age_seconds == null ? "" : `, last model call ${exactAge(session.cache_age_seconds)} ago`}`,
    ...modelEvidence(session),
]
const facts = computed(() => {
    const [first] = sessions.value
    if (!first) return {label: card.value ? "No live session" : "Sessions unknown"}
    if (sessions.value.length > 1) return {label: `${sessions.value.length} live sessions of ${row.value.short_name}`,
        hint: [...sessions.value.map(stateLabel), "Choose a session"].join("\n")}
    return {label: stateLabel(first), hint: [...evidence(first),
        sessionRefusal(prefix.value, first) ?? (destination.value.kind === "session" ? "Open the transcript" : "Choose a session")].filter(Boolean).join("\n")}
})
function setPill(target: unknown) { agentPill.value = (target as {$el?: HTMLElement} | null)?.$el }
</script>

<template>
    <!-- Another destination is another element, so a press that began on this one cannot follow it. -->
    <CardTarget v-if="sessions.length" :ref="setPill" :key="destination.key" class="agent" data-agent-pill :label="facts.label" :hint="facts.hint"
        :to="destination.to" :action="destination.kind === 'chooser'" :aria-haspopup="destination.kind === 'chooser' ? 'dialog' : undefined" :aria-expanded="destination.kind === 'chooser' ? chooserOpen : undefined"
        @activate="destination.kind === 'chooser' ? chooserOpen = true : navigated()">
        <AgentPill :sessions="readings" :choice="reader" />
    </CardTarget>
    <CardTarget v-else :ref="setPill" key="none" class="agent" data-agent-pill :label="facts.label"><AgentPill :sessions="[]" :unknown="!card" /></CardTarget>
</template>

<style scoped>
.agent { padding-inline: var(--md-container-card-inset); }
</style>
