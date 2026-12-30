<script setup lang="ts">
import {computed} from "vue"
import type {LoadLevel} from "../../../protocol"
import CardTarget from "../CardTarget.vue"
import Meter from "../Meter.vue"
import ResourceSparkline from "../ResourceSparkline.vue"
import {contextLabel, contextSize} from "../context"
import {coreSeries, resourceSeries} from "../resourceSeries"
import {exactAge} from "../status"
import {bytes, compactBytes, cores, exactContext, loadWords} from "./cardFormat"
import {sessionRoute} from "./cardSessions"
import {lines, useCard} from "./cardContext"

/** What the container uses: context, then processor and memory, each a meter with its limit. */
const {card, prefix, containerRoute, navigated} = useCard()
const resourceRoute = computed(() => ({...containerRoute.value as object, query: {section: "activity"}}))
/** The session the server read the context from; the browser never works it out from equal figures. */
const session = computed(() => card.value?.context_session == null ? undefined : card.value.sessions[card.value.context_session])
const contextRoute = computed(() => session.value?.identity === "unique" ? sessionRoute(prefix.value, session.value) : undefined)

const CACHE_MARKS = {cooling: "⧗", cold: "❆"} as const
const CONTEXT_LEVELS = {normal: "normal", warning: "warn", optimize: "warn", pressure: "crit"} as const
const LOAD_LEVELS: Record<LoadLevel, "normal" | "warn" | "crit"> = {ok: "normal", mid: "warn", hi: "crit"}
const freshTokens = computed(() => card.value?.fresh_tokens == null ? "" : `Fresh tokens ${card.value.fresh_tokens} in all sessions, cache reads excluded`)
const context = computed(() => {
    const value = card.value?.context
    if (!value) return {figure: card.value?.sessions.length === 0 ? "—" : "?", window: "", share: null, level: "normal" as const,
        label: card.value?.sessions.length === 0 ? "No session context" : "Context unknown", hint: lines(freshTokens.value)}
    const cache = session.value?.cache_state
    return {
        figure: contextSize(value.context_tokens), window: value.context_window === null ? "" : contextSize(value.context_window),
        share: value.context_window ? value.context_tokens / value.context_window : null, level: CONTEXT_LEVELS[value.context_urgency],
        label: contextLabel(value), mark: cache === "cooling" || cache === "cold" ? CACHE_MARKS[cache] : undefined, cache,
        hint: lines(exactContext(value) + (value.context_percent === null ? ", window unknown" : ` (${value.context_percent}%)`),
            cache && `Prompt cache ${cache}${session.value?.cache_age_seconds != null ? `, last model call ${exactAge(session.value.cache_age_seconds)} ago` : ""}`,
            freshTokens.value, contextRoute.value && "Open session"),
    }
})
const resources = computed(() => {
    const cpu = card.value?.cpu, memory = card.value?.memory, history = card.value?.history ?? []
    const used = cpu?.percent == null ? null : cpu.percent / 100, limit = cpu?.limit_cores || null
    const bytesUsed = memory?.used_bytes ?? null, bytesLimit = memory?.limit_bytes || null
    const level = (value: number | null, load: LoadLevel | undefined) => value === null || !load ? "normal" : LOAD_LEVELS[load]
    const words = (value: number | null, load: LoadLevel | undefined) => value === null || !load ? "" : `: ${loadWords(load)}`
    return [
        {metric: "cpu" as const, figure: used === null ? "?" : cores(used), limit: used !== null && limit ? cores(limit) : "",
            share: used !== null && limit ? used / limit : null, level: level(used, cpu?.load_level),
            label: `CPU ${used === null ? "unknown" : `${cores(used)}${limit ? ` of ${cores(limit)}` : ""} cores`}${words(used, cpu?.load_level)}`,
            hint: limit ? "" : "No known limit", series: coreSeries({history, percent: cpu?.percent, limitCores: limit})},
        {metric: "memory" as const, figure: bytesUsed === null ? "?" : compactBytes(bytesUsed), limit: "",
            share: bytesUsed !== null && bytesLimit ? bytesUsed / bytesLimit : null, level: level(bytesUsed, memory?.load_level),
            label: `Memory ${bytesUsed === null ? "unknown" : `${bytes(bytesUsed)}${bytesLimit ? ` of ${bytes(bytesLimit)}` : ""}`}${words(bytesUsed, memory?.load_level)}`,
            hint: bytesLimit ? "" : "No known limit", series: resourceSeries({metric: "memory", history, usedBytes: bytesUsed, limitBytes: bytesLimit})},
    ]
})
</script>

<template>
    <div role="group" aria-label="Usage">
        <CardTarget :to="contextRoute" :label="context.label" :hint="context.hint" :data-session-action="contextRoute ? 'context' : undefined" data-context-meter @activate="navigated()">
            <Meter icon="data-usage" :mark="context.mark" :data-cache="context.mark && context.cache" :share="context.share" :level="context.level">{{ context.figure }}<span v-if="context.window" class="limit">/</span>{{ context.window }}</Meter>
        </CardTarget>
        <div class="resources">
            <CardTarget v-for="reading in resources" :key="reading.metric" :to="resourceRoute" :label="reading.label" :hint="lines(reading.hint, 'Open resource history')" :data-resource-action="reading.metric" @activate="navigated()">
                <Meter :icon="reading.metric" :share="reading.share" :level="reading.level">{{ reading.figure }}<span v-if="reading.limit" class="cpu-limit"><span class="limit">/</span>{{ reading.limit }}</span></Meter>
                <template #preview>
                    <div class="history" :data-metric-popover="reading.metric"><ResourceSparkline v-bind="reading.series" /></div>
                </template>
            </CardTarget>
        </div>
    </div>
</template>

<style scoped>
.resources { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); grid-template-rows: minmax(0, 1fr); gap: var(--md-container-card-inset); min-width: 0; }
.limit { margin-inline: var(--md-container-card-column-inset); }
.history { width: 17rem; max-width: 100%; }
.history :deep(figure) { margin: 0; }
[data-cache="cooling"] :deep(.mark) { color: var(--md-cache-cooling); }
[data-cache="cold"] :deep(.mark) { color: var(--md-cache-cold); }
@container (max-width: 23rem) {
    .limit { margin-inline: 0; }
}
/* The fill still shows the share, and the name gives both figures. */
@container (max-width: 19rem) {
    .cpu-limit { display: none; }
}
/* On the inverted figure a mark takes the ink of the figure beside it. */
@scope ([data-theme="eink"]) to ([data-theme]) {
    [data-cache] :deep(.mark) { color: inherit; }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    [data-cache] :deep(.mark) { color: inherit; }
}
</style>
