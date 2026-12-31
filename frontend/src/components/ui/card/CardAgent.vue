<script setup lang="ts">
import {computed} from "vue"
import AgentPill from "../AgentPill.vue"
import CardTarget from "../CardTarget.vue"
import {exactAge} from "../status"
import {cacheSentence} from "../sessionLabel"
import {agentReading, MORE_SESSIONS, sessionRefusal, SESSIONS_UNKNOWN, sessionsKnown, stateLabel, type CardSession} from "./cardSessions"
import {modelEvidence} from "./sessionModel"
import {useCard} from "./cardContext"

/** The container's agents: one target that leads where the card's surface leads. */
defineProps<{reader?: boolean}>()
const {row, card, prefix, sessions, destination, chooserOpen, agentPill, navigated} = useCard()
const readings = computed(() => sessions.value.map(agentReading))
const ACTIVITY_LENGTH = 160
/** The start of the latest activity text on one line: evidence, not a transcript. */
function latestActivity({latest_task: task}: CardSession) {
    const text = Array.from(task?.replace(/\s+/g, " ").trim() ?? "")
    return text.length > 0 && `Latest activity: ${text.length > ACTIVITY_LENGTH ? `${text.slice(0, ACTIVITY_LENGTH - 1).join("").trimEnd()}…` : text.join("")}`
}
const evidence = (session: CardSession) => [
    !session.title_is_generic && session.title,
    session.state_age_seconds != null && `In this state for ${exactAge(session.state_age_seconds)}`,
    session.activity_age_seconds != null && `Last activity ${exactAge(session.activity_age_seconds)} ago`,
    latestActivity(session),
    cacheSentence(session),
    ...modelEvidence(session),
]
const known = computed(() => sessionsKnown(card.value))
const facts = computed(() => {
    const [first] = sessions.value
    if (!first) return known.value ? {label: "No live session"} : {label: SESSIONS_UNKNOWN, hint: card.value && "The agents could not be read"}
    const more = !known.value && MORE_SESSIONS
    if (sessions.value.length > 1) return {label: `${sessions.value.length} live sessions of ${row.value.short_name}`,
        hint: [...sessions.value.map(stateLabel), more, "Choose a session"].filter(Boolean).join("\n")}
    return {label: stateLabel(first), hint: [...evidence(first), more,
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
    <CardTarget v-else :ref="setPill" key="none" class="agent" data-agent-pill :label="facts.label" :hint="facts.hint"><AgentPill :sessions="[]" :unknown="!known" /></CardTarget>
</template>

<style scoped>
.agent { padding-inline: var(--md-container-card-inset); }
@container (max-width: 14.5rem) { .agent { padding-inline: 0; } }
</style>
