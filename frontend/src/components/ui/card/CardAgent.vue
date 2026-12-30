<script setup lang="ts">
import {computed} from "vue"
import AgentPill from "../AgentPill.vue"
import CardTarget from "../CardTarget.vue"
import {sessionRefusal, stateLabel} from "./cardSessions"
import {useCard} from "./cardContext"

/** The container's agents: one target that leads where the card's surface leads. */
defineProps<{reader?: boolean}>()
const {row, card, prefix, sessions, destination, chooserOpen, agentPill, navigated} = useCard()
const readings = computed(() => sessions.value.map(session => ({state: session.state, age: session.state_age_seconds ?? null, recentIdle: session.recent_idle})))
const facts = computed(() => {
    const [first] = sessions.value
    if (!first) return {label: card.value ? "No live session" : "Sessions unknown"}
    if (sessions.value.length > 1) return {label: `${sessions.value.length} live sessions of ${row.value.short_name}`,
        hint: [...sessions.value.map(stateLabel), "Choose a session"].join("\n")}
    return {label: stateLabel(first), hint: sessionRefusal(prefix.value, first) ?? (destination.value.kind === "session" ? "Open session" : "Choose a session")}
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
