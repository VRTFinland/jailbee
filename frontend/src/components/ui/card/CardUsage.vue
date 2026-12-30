<script setup lang="ts">
import {computed} from "vue"
import CardTarget from "../CardTarget.vue"
import Icon from "../Icon.vue"
import ResourceSparkline from "../ResourceSparkline.vue"
import {compactNumber, contextLabel, contextSize} from "../context"
import {resourceSeries} from "../resourceSeries"
import {bytes, exactContext, loadWords} from "./cardFormat"
import {contextSession, sessionRoute, tokenSession} from "./cardSessions"
import {useCard} from "./cardContext"

/** What the container spends: context and tokens, then processor and memory. */
const {card, prefix, containerRoute, navigated} = useCard()
const resourceRoute = computed(() => ({...containerRoute.value as object, query: {section: "activity"}}))
const contextRoute = computed(() => sessionRoute(prefix.value, contextSession(card.value)))
const tokensRoute = computed(() => sessionRoute(prefix.value, tokenSession(card.value)))
const contextFacts = computed(() => {
    const context = card.value?.context
    if (!context) return {label: card.value?.sessions.length === 0 ? "No session context" : "Context unknown"}
    return {label: contextLabel(context), hint: [exactContext(context), contextRoute.value && "Open session"].filter(Boolean).join("\n")}
})
const resourceReadings = computed(() => {
    const cpu = card.value?.cpu, memory = card.value?.memory, history = card.value?.history ?? []
    const cpuLoad = loadWords(cpu?.percent, cpu?.load_level), memoryLoad = loadWords(memory?.used_bytes, memory?.load_level)
    return [
        {metric: "cpu" as const, load: cpu?.load_level, figure: cpu?.percent == null ? "?" : `${Math.round(cpu.percent)}%`, word: cpuLoad.short,
            label: `CPU ${cpu?.percent == null ? "unknown" : `${cpu.percent}%`}: ${cpuLoad.long}`,
            series: resourceSeries({metric: "cpu", history, percent: cpu?.percent, limitCores: cpu?.limit_cores})},
        {metric: "memory" as const, load: memory?.load_level, figure: bytes(memory?.used_bytes), word: memoryLoad.short,
            label: `Memory ${bytes(memory?.used_bytes)}: ${memoryLoad.long}`,
            series: resourceSeries({metric: "memory", history, usedBytes: memory?.used_bytes, limitBytes: memory?.limit_bytes})},
    ]
})
</script>

<template>
    <div role="group" aria-label="Usage">
        <div class="cell usage">
            <CardTarget :to="contextRoute" :label="contextFacts.label" :hint="contextFacts.hint" :data-session-action="contextRoute ? 'context' : undefined" @activate="navigated()">
                <span v-if="card?.context" class="figure fixed-context context" :data-level="card.context.context_urgency">
                    <span>{{ contextSize(card.context.context_tokens) }}{{ card.context.context_percent === null ? '' : ` ${card.context.context_percent}%` }}</span>
                    <span v-if="card.context.context_urgency !== 'normal'">{{ card.context.context_label }}</span>
                </span>
                <span v-else>ctx {{ card?.sessions.length === 0 ? '—' : '?' }}</span>
            </CardTarget>
            <CardTarget v-if="card?.fresh_tokens != null" :to="tokensRoute" :label="`Fresh tokens ${card.fresh_tokens}`" :hint="tokensRoute && 'Open session'" :data-session-action="tokensRoute ? 'tokens' : undefined" @activate="navigated()">
                <span class="figure fixed-tokens"><span>{{ compactNumber(card.fresh_tokens) }}</span><span>tok</span></span>
            </CardTarget>
        </div>
        <div class="cell resources">
            <CardTarget v-for="reading in resourceReadings" :key="reading.metric" :to="resourceRoute" :label="reading.label" hint="Open resource history" :data-resource-action="reading.metric" @activate="navigated()">
                <span class="figure reading" :data-load="reading.load">
                    <span class="resource-figure"><Icon :name="reading.metric" size="extra-small" />{{ reading.figure }}</span>
                    <span v-if="card" class="load-word">{{ reading.word }}</span>
                </span>
                <template #preview>
                    <div class="history" :data-metric-popover="reading.metric"><ResourceSparkline v-bind="reading.series" /></div>
                </template>
            </CardTarget>
        </div>
    </div>
</template>

<style scoped>
.cell { display: grid; grid-template-rows: minmax(0, 1fr); gap: var(--md-container-card-inset); min-width: 0; white-space: nowrap; }
.usage { grid-template-columns: minmax(0, 1fr) minmax(0, 32%); }
.resources { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.figure { display: grid; align-content: center; width: 100%; min-width: 0; height: 100%; line-height: 1.15; }
.figure > span { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.resource-figure svg { vertical-align: middle; margin-inline-end: var(--md-container-card-inset); }
/* The active cell brings its own fill and text colour. */
.card-target:not([data-interactive]:is(:hover, :focus-visible)) > .reading[data-load] { background: var(--md-indicator-surface); }
.card-target:not([data-interactive]:is(:hover, :focus-visible)) > .reading[data-load="ok"] { color: var(--md-indicator-load-ok); }
.card-target:not([data-interactive]:is(:hover, :focus-visible)) > .reading[data-load="mid"] { color: var(--md-indicator-load-mid); }
.card-target:not([data-interactive]:is(:hover, :focus-visible)) > .reading[data-load="hi"] { color: var(--md-indicator-load-hi); }
.card-target:not([data-interactive]:is(:hover, :focus-visible)) > .context:not([data-level="normal"]) { background: var(--md-indicator-surface); }
.card-target:not([data-interactive]:is(:hover, :focus-visible)) > .context[data-level="warning"] { color: var(--md-indicator-caution); }
.card-target:not([data-interactive]:is(:hover, :focus-visible)) > .context[data-level="optimize"] { color: var(--md-indicator-load-mid); }
.card-target:not([data-interactive]:is(:hover, :focus-visible)) > .context[data-level="pressure"] { color: var(--md-indicator-load-hi); }
.history { width: 17rem; max-width: 100%; }
.history :deep(figure) { margin: 0; }
/* Colour alone never carries the load: e-ink shows its word too. */
.load-word { display: none; }
@scope ([data-theme="eink"]) to ([data-theme]) {
    .load-word { display: block; }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .load-word { display: block; }
}
</style>
