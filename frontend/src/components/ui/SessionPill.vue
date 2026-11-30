<script setup lang="ts">
// One agent session as the terminal dashboard draws it (#200): its state's
// glyph in the state's hue, then its age. The state word is only in the
// tooltip and accessible name, so a row of pills stays narrow. The glyph shape
// alone tells the states apart, which is what e-ink (all black) relies on.
// Every pill has the same height whatever its `marker` slot holds (a cache
// marker, say), so a row of pills never looks ragged. A cooling or cold
// prompt cache (`cache`) draws its own marker there: ⧗ amber, ❄ dim blue.
import {computed} from "vue"
import {sessionLabel} from "./pillFit"
import {agentStatus, compactAge, sessionGlyph} from "./status"

const props = defineProps<{
    /** The wire agent state: waiting, busy, shell, idle, error:<kind>. */
    state: string
    /** Seconds since the session's last activity; null when unknown. */
    age?: number | null
    /** Idle with a recent real event: drawn bright instead of dim. */
    recentIdle?: boolean
    /** The agent's name, leading the tooltip. */
    agent?: string
    /** The session's prompt-cache state: cooling ⧗ and cold ❄ are marked, warm is not. */
    cache?: "warm" | "cooling" | "cold" | null
    /** Seconds since the last real model call, for the tooltip. */
    cacheAge?: number | null
}>()
const CACHE_MARKERS = {cooling: "⧗", cold: "❄"} as const
const cacheMarker = computed(() => props.cache === "cooling" || props.cache === "cold" ? CACHE_MARKERS[props.cache] : null)

const status = computed(() => agentStatus(props.state)!)
const ageText = computed(() => props.age == null ? null : compactAge(props.age))
const label = computed(() => sessionLabel({agent: props.agent, state: props.state, activity_age_seconds: props.age ?? null, cache_state: props.cache, cache_age_seconds: props.cacheAge}))
</script>

<template>
    <span class="session-pill" role="img" :aria-label="label" :title="label" :data-state="status.status"
        :data-recent="recentIdle && status.status === 'idle' || undefined"
        ><span class="session-pill-glyph" aria-hidden="true">{{ sessionGlyph(status.status) }}</span
        ><span v-if="ageText" class="session-pill-age">{{ ageText }}</span
        ><span v-if="$slots.marker" class="session-pill-marker"><slot name="marker" /></span
        ><span v-else-if="cacheMarker" class="session-pill-marker" :data-cache="cache" aria-hidden="true">{{ cacheMarker }}</span></span>
</template>

<style scoped>
.session-pill {
    display: inline-flex;
    flex: none;
    align-items: center;
    gap: var(--md-space-4);
    box-sizing: border-box;
    height: var(--md-pill-height);
    padding: 0 var(--md-space-8);
    border: 1px solid var(--md-hairline);
    border-radius: var(--md-shape-full);
    background: var(--md-surface-container-low);
    color: var(--md-on-surface-variant);
    font-family: var(--md-font-mono);
    font-size: var(--md-type-label-small-size);
    line-height: var(--md-type-label-small-line-height);
    white-space: nowrap;
}
/* Glyph and marker boxes share one size so no content changes the pill's height. */
.session-pill-glyph, .session-pill-marker {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: var(--md-icon-extra-small);
    height: var(--md-type-label-small-line-height);
    overflow: hidden;
}
.session-pill-glyph { font-size: var(--md-type-label-medium-size); }
.session-pill-marker[data-cache="cooling"] { color: var(--md-cache-cooling); }
.session-pill-marker[data-cache="cold"] { color: var(--md-cache-cold); }
.session-pill[data-state="waiting"] { border-color: var(--md-agent-waiting); }
.session-pill[data-state="waiting"] .session-pill-glyph { color: var(--md-agent-waiting); }
.session-pill[data-state="busy"] .session-pill-glyph { color: var(--md-agent-busy); }
.session-pill[data-state="shell"] .session-pill-glyph { color: var(--md-agent-shell); }
.session-pill[data-state="idle"] .session-pill-glyph { color: var(--md-agent-idle); }
.session-pill[data-state="idle"][data-recent] { color: var(--md-on-surface); }
.session-pill[data-state="idle"][data-recent] .session-pill-glyph { color: var(--md-on-surface); }
.session-pill[data-state="error"] { border-color: var(--md-agent-error); }
.session-pill[data-state="error"] .session-pill-glyph { color: var(--md-agent-error); }
</style>
