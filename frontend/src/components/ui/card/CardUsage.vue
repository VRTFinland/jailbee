<script setup lang="ts">
import {computed} from "vue"
import {useRouter, type RouteLocationRaw} from "vue-router"
import Icon from "../Icon.vue"
import MetricPopover from "../MetricPopover.vue"
import {compactNumber, contextLabel, contextSize, contextUrgencyText} from "../context"
import {bytes, exactContext, loadWords} from "./cardFormat"
import {contextSession, sessionRoute, tokenSession} from "./cardSessions"
import {useCard} from "./cardContext"

/** What the container spends: context and tokens, then processor and memory. */
const {card, prefix, containerRoute, navigated, tip} = useCard()
const tipTrigger = tip.trigger
const router = useRouter()
const resourceRoute = computed(() => ({...containerRoute.value as object, query: {section: "activity"}}))
const contextRoute = computed(() => sessionRoute(prefix.value, contextSession(card.value)))
const tokensRoute = computed(() => sessionRoute(prefix.value, tokenSession(card.value)))
const resourceReadings = computed(() => {
    const cpu = card.value?.cpu, memory = card.value?.memory
    const cpuLoad = loadWords(cpu?.percent, cpu?.load_level), memoryLoad = loadWords(memory?.used_bytes, memory?.load_level)
    return [
        {metric: "cpu" as const, load: cpu?.load_level, percent: cpu?.percent, limitCores: cpu?.limit_cores,
            figure: cpu?.percent == null ? "?" : `${Math.round(cpu.percent)}%`, word: cpuLoad.short,
            label: `CPU ${cpu?.percent == null ? "unknown" : `${cpu.percent}%`}: ${cpuLoad.long}`},
        {metric: "memory" as const, load: memory?.load_level, usedBytes: memory?.used_bytes, limitBytes: memory?.limit_bytes,
            figure: bytes(memory?.used_bytes), word: memoryLoad.short, label: `Memory ${bytes(memory?.used_bytes)}: ${memoryLoad.long}`},
    ]
})
function showContextTip(event: Event) {
    const context = card.value?.context
    if (!context) return
    tip.show(event, [contextRoute.value && "Open session", context.context_urgency !== "normal" && contextUrgencyText(context), exactContext(context)].filter(Boolean).join(" · "))
}
function showResourceTip(event: MouseEvent | FocusEvent) {
    if (!(event instanceof MouseEvent && event.shiftKey)) tip.show(event, "Open resource history")
}
function open(route: RouteLocationRaw) {
    void router.push(route)
    navigated()
}
</script>

<template>
    <div role="group" aria-label="Usage">
        <div class="fixed-cell fixed-usage">
            <component :is="contextRoute ? 'button' : 'span'" :type="contextRoute ? 'button' : undefined" class="fixed-reading" :class="contextRoute ? 'part ui-state-layer ui-focus-ring' : ''" :data-session-action="contextRoute ? 'context' : undefined"
                :title="card?.context ? `${contextLabel(card.context)} · ${exactContext(card.context)}` : card?.sessions.length === 0 ? 'No session context' : 'Context unknown'"
                :aria-label="card?.context ? contextLabel(card.context) : undefined" :aria-describedby="tipTrigger?.dataset.sessionAction === 'context' ? tip.id : undefined"
                @click.stop="contextRoute && open(contextRoute!)" @mouseenter="showContextTip($event)" @mouseleave="tip.hide" @focus="showContextTip($event)" @blur="tip.hide">
                <span v-if="card?.context" class="metric context fixed-context" :data-level="card.context.context_urgency">
                    <span>{{ contextSize(card.context.context_tokens) }}{{ card.context.context_percent === null ? '' : ` ${card.context.context_percent}%` }}</span>
                    <span v-if="card.context.context_urgency !== 'normal'">{{ card.context.context_label }}</span>
                </span>
                <span v-else>ctx {{ card?.sessions.length === 0 ? '—' : '?' }}</span>
            </component>
            <component :is="tokensRoute ? 'button' : 'span'" v-if="card?.fresh_tokens != null" :type="tokensRoute ? 'button' : undefined" class="fixed-tokens" :class="tokensRoute ? 'part ui-state-layer ui-focus-ring' : ''" :data-session-action="tokensRoute ? 'tokens' : undefined" :title="`Fresh tokens ${card.fresh_tokens}`" :aria-label="`Fresh tokens ${card.fresh_tokens}`" :aria-describedby="tipTrigger?.dataset.sessionAction === 'tokens' ? tip.id : undefined" @click.stop="tokensRoute && open(tokensRoute!)" @mouseenter="tokensRoute && tip.show($event, 'Open session')" @mouseleave="tip.hide" @focus="tokensRoute && tip.show($event, 'Open session')" @blur="tip.hide"><span>{{ compactNumber(card.fresh_tokens) }}</span><span>tok</span></component>
        </div>
        <div class="fixed-cell fixed-resources">
            <template v-for="reading in resourceReadings" :key="reading.metric">
                <MetricPopover v-if="card" shift-preview :metric="reading.metric" :history="card.history ?? []" :percent="reading.percent" :limit-cores="reading.limitCores" :used-bytes="reading.usedBytes" :limit-bytes="reading.limitBytes"
                    class="metric fixed-reading part ui-state-layer ui-focus-ring" role="link" :data-resource-action="reading.metric" :data-load="reading.load" :aria-label="`${reading.label}. Open resource history`"
                    @click.stop="open(resourceRoute)" @keydown.enter.stop.prevent="open(resourceRoute)" @mouseenter="showResourceTip" @mouseleave="tip.hide" @focus="showResourceTip" @blur="tip.hide" @preview="tip.hide">
                    <span class="fixed-resource-figure"><Icon :name="reading.metric" size="extra-small" />{{ reading.figure }}</span>
                    <span class="load-word">{{ reading.word }}</span>
                </MetricPopover>
                <span v-else class="fixed-reading" :title="reading.label"><span class="fixed-resource-figure"><Icon :name="reading.metric" size="extra-small" />?</span></span>
            </template>
        </div>
    </div>
</template>

<style src="../state-layer.css"></style>
<style src="./region.css"></style>
<style scoped>
.fixed-usage, .fixed-resources { display: grid; grid-template-rows: minmax(0, 1fr); gap: var(--md-container-card-inset); }
.fixed-usage { grid-template-columns: minmax(0, 1fr) minmax(0, 32%); }
.fixed-resources { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.fixed-reading { display: flex; align-items: center; gap: var(--md-space-4); min-width: 0; width: 100%; height: 100%; white-space: nowrap; }
.fixed-resource-figure { display: block; min-width: 0; max-width: 100%; overflow: hidden; text-overflow: ellipsis; }
.fixed-resource-figure svg { vertical-align: middle; margin-inline-end: var(--md-container-card-inset); }
.fixed-resources .fixed-reading { flex-direction: column; justify-content: center; align-items: flex-start; gap: 0; line-height: 1.15; }
.fixed-reading[data-load] { background: var(--md-indicator-surface); }
.fixed-reading[data-load="ok"] { color: var(--md-indicator-load-ok); }
.fixed-reading[data-load="mid"] { color: var(--md-indicator-load-mid); }
.fixed-reading[data-load="hi"] { color: var(--md-indicator-load-hi); }
.fixed-context, .fixed-tokens { display: grid; align-content: center; gap: 0; width: 100%; min-width: 0; height: 100%; line-height: 1.15; white-space: nowrap; }
.fixed-context > span, .fixed-tokens > span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.context[data-level]:not([data-level="normal"]) { background: var(--md-indicator-surface); }
.context[data-level="warning"] { color: var(--md-indicator-caution); }
.context[data-level="optimize"] { color: var(--md-indicator-load-mid); }
.context[data-level="pressure"] { color: var(--md-indicator-load-hi); }
/* Colour alone never carries the load: e-ink shows its word too. */
.load-word { display: none; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
@scope ([data-theme="eink"]) to ([data-theme]) {
    .load-word { display: inline-block; }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .load-word { display: inline-block; }
}
</style>
