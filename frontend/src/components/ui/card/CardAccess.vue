<script setup lang="ts">
import {computed, ref} from "vue"
import Dialog from "../Dialog.vue"
import ExceptionLinks from "../ExceptionLinks.vue"
import Icon from "../Icon.vue"
import {compactNumber} from "../context"
import {compactLeft, exceptionSummary, hasExceptions, looseLabel} from "../exceptions"
import {useCard, type CardPart} from "./cardContext"

/** What the container can reach: mounts and other exceptions, then its network. */
const {row, card, partAvailable, openPart, tip} = useCard()
const tipTrigger = tip.trigger
/** The baseline deviations, only when there is one (#200). */
const exceptions = computed(() => hasExceptions(card.value?.exceptions) ? card.value!.exceptions! : null)
/** The exception icon's count and the words its tooltip and label use. */
const exceptionInfo = computed(() => {
    if (!exceptions.value) return null
    const {count, parts} = exceptionSummary(exceptions.value)
    const words = parts.join("; ")
    return {count, label: `${count} ${count === 1 ? "exception" : "exceptions"}: ${words}`, tip: words.charAt(0).toUpperCase() + words.slice(1)}
})
const networkMode = computed(() => card.value?.exceptions?.loose ? "loose" : card.value?.network)
const egressCount = computed(() => card.value?.exceptions?.egress.length ?? 0)
const exceptionsOpen = ref(false)
function openFromPopover(part: CardPart) {
    exceptionsOpen.value = false
    tip.hide()
    openPart(part)
}
</script>

<template>
    <div role="group" aria-label="Access">
        <div class="fixed-cell">
            <Dialog v-if="exceptions && exceptionInfo" v-model:open="exceptionsOpen" title="Exceptions" placement="popover" close-label="Close exceptions">
                <template #trigger>
                    <button type="button" class="fixed-access exceptions-trigger part ui-state-layer ui-focus-ring" data-exceptions :aria-label="exceptionInfo.label" :title="exceptionInfo.tip" :aria-describedby="tipTrigger?.dataset.exceptions !== undefined ? tip.id : undefined" @mouseenter="tip.show($event, 'Show exceptions')" @mouseleave="tip.hide" @focus="tip.show($event, 'Show exceptions')" @blur="tip.hide" @click="tip.hide">
                        <Icon name="lock-open" size="small" />{{ exceptionInfo.count }}
                    </button>
                </template>
                <div class="exceptions"><ExceptionLinks :exceptions="exceptions" :name="row.name" card-parts :mounts-action="partAvailable('mounts')" :egress-action="partAvailable('egress')" @part-action="openFromPopover" /></div>
            </Dialog>
            <span v-else class="fixed-access" :title="card?.exceptions ? 'No mount exceptions' : 'Mount exceptions unknown'">
                <Icon name="folder" size="extra-small" />{{ card?.exceptions ? '—' : '?' }}
            </span>
        </div>
        <div class="fixed-cell fixed-network">
            <span class="fixed-access" :title="networkMode === 'strict' ? 'Strict network' : networkMode === 'loose' ? `Loose network${exceptions ? `, ${looseLabel(exceptions)}` : ''}` : 'Network mode unknown'">
                <Icon v-if="networkMode" :name="networkMode === 'loose' ? 'globe' : 'lock'" size="extra-small" />
                <template v-if="networkMode === 'loose'">{{ exceptions ? exceptions.loose_seconds_left === null ? '∞' : compactLeft(exceptions.loose_seconds_left) : '?' }}</template>
                <template v-else-if="!networkMode">?</template>
            </span>
            <span v-if="egressCount" class="fixed-access" :title="`Extra egress entries: ${card?.exceptions?.egress.join(', ')}`"><Icon name="shield" size="extra-small" />+{{ compactNumber(egressCount) }}</span>
        </div>
    </div>
</template>

<style src="../state-layer.css"></style>
<style src="./region.css"></style>
<style scoped>
.fixed-cell :deep([data-exceptions]) { width: 100%; }
.fixed-cell :deep(span:has(> [data-exceptions])) { display: flex; flex: 1; min-width: 0; height: 100%; }
.fixed-access { display: inline-flex; align-items: center; gap: var(--md-space-4); min-width: 0; height: 100%; }
.fixed-access > svg { flex: none; }
.fixed-network { display: grid; grid-template-columns: 1.2fr 1fr; }
/* The exception popover: compact links into the container details, each with its tooltip. */
.exceptions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--md-space-4) var(--md-space-12); font-family: var(--md-font-mono); color: var(--md-on-surface-variant); font-variant-numeric: tabular-nums; }
.exceptions-trigger { background: var(--md-indicator-surface); color: var(--md-indicator-network); }
</style>
