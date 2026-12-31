<script setup lang="ts">
import {computed} from "vue"
import Icon from "./Icon.vue"
import {agentStatus, compactAge, sessionGlyph} from "./status"

/** A session's state as the pill draws it. */
export interface AgentReading {
    /** The wire agent state: waiting, busy, shell, idle, error:<kind>. */
    state: string
    /** Seconds the state has lasted; null when unknown. */
    age: number | null
    recentIdle?: boolean
    /** The model's short label, `?` when unknown (`modelLabel`). */
    model?: string
}

/**
 * A container's agents in one fixed area. One session shows its state's
 * symbol, at a place that never moves, after the state's age over the model;
 * only the model's label varies in width. Several show
 * their marks, most urgent first, with a count. None is a dim, empty pill.
 * Presentation only: the cell around it carries the words and the action.
 */
const props = defineProps<{
    /** Most urgent first. */
    sessions: readonly AgentReading[]
    /** The agents could not be read, which is not the same as none. */
    unknown?: boolean
    /** Draw even one session as a choice, as in the session reader. */
    choice?: boolean
    /** The states alone: no age, model or chevron, as in the minimized reader card. */
    brief?: boolean
}>()
const MARKS = 3
const marks = computed(() => props.sessions.map(session => ({...session, status: agentStatus(session.state)!.status})))
const only = computed(() => marks.value.length === 1 ? marks.value[0]! : undefined)
const count = computed(() => marks.value.length > MARKS ? `+${marks.value.length - MARKS}` : `${marks.value.length}`)
</script>

<template>
    <span class="agent-pill" aria-hidden="true">
        <template v-if="only">
            <Icon v-if="choice && !brief" name="expand" size="extra-small" />
            <span v-if="!brief" class="stack">
                <span class="age" data-pill-age>{{ only.age == null ? "?" : compactAge(only.age) }}</span>
                <span class="model" data-pill-model>{{ only.model ?? "?" }}</span>
            </span>
            <span class="ui-pill symbol ui-session-mark" :data-state="only.status" :data-recent="only.recentIdle && only.status === 'idle' || undefined">{{ sessionGlyph(only.status) }}</span>
        </template>
        <span v-else-if="marks.length" class="ui-pill several">
            <span v-for="(mark, index) in marks.slice(0, MARKS)" :key="index" class="ui-session-mark" :data-state="mark.status" :data-recent="mark.recentIdle && mark.status === 'idle' || undefined">{{ sessionGlyph(mark.status) }}</span>
            <span class="count" data-pill-count :data-total="marks.length"><span>{{ count }}</span></span>
            <Icon v-if="!brief" name="expand" size="extra-small" />
        </span>
        <span v-else class="ui-pill empty">{{ unknown ? "?" : "—" }}</span>
    </span>
</template>

<style src="./pill.css"></style>
<style scoped>
.agent-pill { display: flex; align-items: center; justify-content: flex-end; gap: var(--md-space-4); width: 100%; min-width: 0; font-family: var(--md-font-mono); font-variant-numeric: tabular-nums; }
.agent-pill > svg { flex: none; }
.stack { display: grid; justify-items: end; min-width: 0; text-align: right; }
.age { font-size: var(--md-container-card-state-age); font-weight: var(--md-type-emphasis-weight); line-height: 1.2; }
.model { min-width: 0; max-width: 100%; overflow: hidden; color: var(--md-on-surface-variant); font-size: var(--md-container-card-model); line-height: 1.25; text-overflow: ellipsis; white-space: nowrap; }
.symbol { justify-content: center; width: var(--md-pill-height); padding: 0; font-size: var(--md-type-label-large-size); }
/* Only what asks for someone is filled; ordinary work and idling stay quiet. */
.symbol[data-state="waiting"] { background: var(--md-primary-container); border-color: var(--md-agent-waiting); }
.symbol[data-state="error"] { background: var(--md-error-container); border-color: var(--md-agent-error); }
.several, .empty { justify-content: center; min-width: min(100%, var(--md-container-card-pill-min)); max-width: 100%; overflow: hidden; }
.several { gap: var(--md-space-4); padding-inline: var(--md-space-4); font-size: var(--md-type-label-medium-size); }
.several:has([data-state="waiting"]) { border-color: var(--md-agent-waiting); }
.several:has([data-state="error"]) { border-color: var(--md-agent-error); }
.count { font-weight: var(--md-type-label-medium-weight); }
.empty { border-style: dashed; background: transparent; color: var(--md-outline); }
/* What the cell cannot hold goes in this order, by the card's size alone, so
   that no reading moves another part: the further marks and the chevron, the
   model, the age. The cell's name and hint keep them all. */
@container (max-width: 20.25rem) {
    .ui-session-mark:not(.symbol) ~ .ui-session-mark, .count > span, .agent-pill svg { display: none; }
    .count::after { content: attr(data-total); }
}
@container (max-width: 14.5rem) {
    .agent-pill { gap: var(--md-container-card-inset); }
    .model { display: none; }
}
@container (max-width: 13rem) {
    .stack { display: none; }
    .several, .empty { width: 100%; min-width: 0; padding: 0; font-size: var(--md-container-card-count); }
    .several { gap: var(--md-container-card-inset); }
}
</style>
