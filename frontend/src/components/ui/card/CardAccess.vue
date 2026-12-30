<script setup lang="ts">
import {computed, ref} from "vue"
import CardTarget from "../CardTarget.vue"
import Dialog from "../Dialog.vue"
import ExceptionLinks from "../ExceptionLinks.vue"
import Icon from "../Icon.vue"
import {compactNumber} from "../context"
import {compactLeft, exceptionSummary, hasExceptions, looseLabel} from "../exceptions"
import {useCard, type CardPart} from "./cardContext"

/** What the container can reach: mounts and other exceptions, then its network. */
const {row, card, partAvailable, openPart} = useCard()
/** The baseline deviations, only when there is one (#200). */
const exceptions = computed(() => hasExceptions(card.value?.exceptions) ? card.value!.exceptions! : null)
/** The exception icon's count and the words that name it. */
const exceptionInfo = computed(() => {
    if (!exceptions.value) return null
    const {count, parts} = exceptionSummary(exceptions.value)
    return {count, label: `${count} ${count === 1 ? "exception" : "exceptions"}: ${parts.join("; ")}`}
})
const network = computed(() => {
    const facts = card.value?.exceptions
    if (facts?.loose || card.value?.network === "loose") return {icon: "globe" as const, label: "Loose network", hint: facts?.loose ? looseLabel(facts) : "Time left unknown",
        figure: !facts?.loose ? "?" : facts.loose_seconds_left === null ? "∞" : compactLeft(facts.loose_seconds_left)}
    return card.value?.network === "strict" ? {icon: "lock" as const, label: "Strict network", figure: ""} : {label: "Network mode unknown", figure: "?"}
})
const egress = computed(() => card.value?.exceptions?.egress ?? [])
const exceptionsOpen = ref(false)
function openFromPopover(part: CardPart) {
    exceptionsOpen.value = false
    openPart(part)
}
</script>

<template>
    <div role="group" aria-label="Access">
        <div class="cell">
            <Dialog v-if="exceptions && exceptionInfo" v-model:open="exceptionsOpen" title="Exceptions" placement="popover" close-label="Close exceptions">
                <template #trigger>
                    <CardTarget action :label="exceptionInfo.label" hint="Show exceptions" class="figure exceptions-trigger" data-exceptions><Icon name="lock-open" size="small" />{{ exceptionInfo.count }}</CardTarget>
                </template>
                <div class="exceptions"><ExceptionLinks :exceptions="exceptions" :name="row.name" card-parts :mounts-action="partAvailable('mounts')" :egress-action="partAvailable('egress')" @part-action="openFromPopover" /></div>
            </Dialog>
            <CardTarget v-else class="figure" :label="card?.exceptions ? 'No mount exceptions' : 'Mount exceptions unknown'"><Icon name="folder" size="extra-small" />{{ card?.exceptions ? '—' : '?' }}</CardTarget>
        </div>
        <div class="cell network">
            <CardTarget class="figure" :label="network.label" :hint="network.hint"><Icon v-if="network.icon" :name="network.icon" size="extra-small" />{{ network.figure }}</CardTarget>
            <CardTarget v-if="egress.length" class="figure" :label="`${egress.length} extra egress ${egress.length === 1 ? 'entry' : 'entries'}`" :hint="egress.join('\n')"><Icon name="shield" size="extra-small" />+{{ compactNumber(egress.length) }}</CardTarget>
        </div>
    </div>
</template>

<style scoped>
.cell { display: grid; grid-template-rows: minmax(0, 1fr); min-width: 0; }
.network { grid-template-columns: 1.2fr 1fr; }
/* The popover's anchor passes the whole cell on to its trigger. */
.cell > :deep(span:has(> [data-exceptions])) { display: grid; min-width: 0; }
.figure { gap: var(--md-space-4); }
.figure > svg { flex: none; }
/* The exception popover: compact links into the container details, each with its tooltip. */
.exceptions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--md-space-4) var(--md-space-12); font-family: var(--md-font-mono); color: var(--md-on-surface-variant); font-variant-numeric: tabular-nums; }
.exceptions-trigger:not(:hover, :focus-visible) { background: var(--md-indicator-surface); color: var(--md-indicator-network); }
</style>
