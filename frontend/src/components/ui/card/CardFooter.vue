<script setup lang="ts">
import {computed} from "vue"
import type {QuickKey} from "../../../protocol"
import CardTarget from "../CardTarget.vue"
import ChildSummary from "../ChildSummary.vue"
import CountBadge from "../CountBadge.vue"
import Icon from "../Icon.vue"
import PrBadge from "../PrBadge.vue"
import {prLink} from "../prLink"
import {FOOTER_SLOTS, narrowTitleSpan, titleSpan, type FooterSlot, type TitleSpan} from "./footerTitle"
import {lines, quickTarget, useCard} from "./cardContext"
import {unknownConflicts} from "./cardFormat"

/**
 * Facts that call for a look, each in a reserved place: an absent one leaves
 * its place empty. The widest run of empty places, when it is at least half
 * the footer, is offered to the `title` slot.
 */
const {row, card, quick, openQuick, containerRoute, navigated} = useCard()
defineSlots<{title?(props: {span: TitleSpan}): unknown}>()

const prUrl = computed(() => card.value?.pr ? prLink(card.value.pr) ?? undefined : undefined)
const warning = (kind: string) => card.value?.warnings?.find(entry => entry.kind === kind)?.label
/** Conflicts that are open now matter more than one a merge might bring. */
const conflict = computed(() => {
    const open = warning("unresolved"), predicted = warning("conflict")
    const unknown = card.value && unknownConflicts(card.value)
    if (open) return {kind: "unresolved", icon: "error" as const, label: open, hint: lines("Files in the container have conflicts to resolve", predicted, unknown)}
    if (predicted) return {kind: "predicted", icon: "warning" as const, label: predicted, hint: lines("Merging with the sync target would conflict. Nothing has been merged.", unknown)}
    return unknown ? {kind: "unknown", icon: "question" as const, label: unknown, hint: card.value?.git.target_missing ? "The container does not have the target's commit yet"
        : "The container's Git state could not be read, or has not been yet"} : null
})
const failure = computed(() => {
    const label = warning("failed_job")
    if (!label) return null
    const key: QuickKey = quick("job-log") ? "job-log" : "autostart-status"
    const job = row.value.job
    return {label, key, target: quickTarget(quick(key), key === "job-log" ? "Open the job's output" : "Open the autostart status"),
        facts: lines(job && [job.kind, job.phase].filter(Boolean).join(" · "), job && (job.error || "No error was recorded"))}
})
const children = computed(() => {
    const {orchestrator, child_count: total, active_child_count: active = 0, waiting_child_count: waiting = 0, error_child_count: errors = 0, unknown_child_count: unknown = 0} = row.value
    if (!orchestrator || !total) return null
    return {active, total, waiting: !waiting && unknown ? null : waiting, errors: !errors && unknown ? null : errors,
        label: `${active} of ${total} children active`,
        hint: lines(`${waiting || !unknown ? waiting : "Unknown"} waiting for you`, `${errors || !unknown ? errors : "Unknown"} with an error`,
            unknown > 0 && `${unknown} not readable`, ...Object.entries(row.value.child_states ?? {}).map(([state, count]) => `${count} ${state}`), "Open children")}
})
const section = (name: string) => ({...containerRoute.value as object, query: {section: name}})
/** Undefined before the first readings, null when the server cannot tell. */
const inbox = computed(() => card.value && card.value.inbox_unread !== 0 ? card.value.inbox_unread ?? null : undefined)
const outbox = computed(() => card.value && card.value.outbox_pending !== 0 ? card.value.outbox_pending ?? null : undefined)
const outboxTarget = computed(() => quickTarget(quick("outbox"), "Open the outbox"))
const inboxLabel = computed(() => inbox.value === null ? "Unread inbox messages unknown" : `${inbox.value} unread inbox ${inbox.value === 1 ? "message" : "messages"}`)
const outboxLabel = computed(() => outbox.value === null ? "Pending proposals unknown" : `${outbox.value} unpublished ${outbox.value === 1 ? "proposal" : "proposals"}`)

/** What fills each place. A place missing here cannot be drawn. */
const filled = computed<Record<FooterSlot, boolean>>(() => ({
    pr: !!card.value?.pr, conflict: !!conflict.value, failure: !!failure.value, children: !!children.value,
    inbox: inbox.value !== undefined, outbox: outbox.value !== undefined,
}))
const occupied = computed(() => new Set(FOOTER_SLOTS.map(slot => slot.name).filter(name => filled.value[name])))
const title = computed(() => titleSpan(occupied.value))
const narrowTitle = computed(() => narrowTitleSpan(occupied.value))
const area = (span: TitleSpan | null) => span ? `${span.first}-start / ${span.first}-start / ${span.last}-end / ${span.last}-end` : undefined
</script>

<template>
    <div role="group" aria-label="Card indicators">
        <span v-for="slot in FOOTER_SLOTS" :key="slot.name" class="slot" :class="`slot-${slot.name}`" :style="{gridArea: slot.name}">
            <template v-if="!filled[slot.name]" />
            <CardTarget v-else-if="slot.name === 'pr'" class="center" :href="prUrl" :target="prUrl && '_blank'" :rel="prUrl && 'noopener noreferrer'" :label="`Pull request ${card!.pr!.number}: ${card!.pr!.state ?? 'state unknown'}`" :hint="prUrl ? 'Open on GitHub' : 'Its repository is not known, so there is no link'" @activate="navigated()"><PrBadge :pr="card!.pr!" plain /></CardTarget>
            <CardTarget v-else-if="slot.name === 'conflict'" class="center" :label="conflict!.label" :hint="conflict!.hint" :data-conflict="conflict!.kind"><Icon :name="conflict!.icon" size="small" /></CardTarget>
            <CardTarget v-else-if="slot.name === 'failure'" class="center" :label="failure!.label" v-bind="failure!.target" :hint="lines(failure!.facts, failure!.target.hint)" reading data-failed-job @activate="openQuick(failure!.key)"><Icon name="failure" size="small" /></CardTarget>
            <CardTarget v-else-if="slot.name === 'children'" class="center" :to="section('children')" :label="children!.label" :hint="children!.hint" data-children @activate="navigated()"><ChildSummary :active="children!.active" :total="children!.total" :waiting="children!.waiting" :errors="children!.errors" /></CardTarget>
            <CardTarget v-else-if="slot.name === 'inbox'" class="center" :to="inbox ? section('attention') : undefined" :label="inboxLabel" :hint="inbox ? 'Open what needs attention' : undefined" data-inbox @activate="navigated()"><CountBadge icon="mail" :count="inbox!" /></CardTarget>
            <CardTarget v-else-if="slot.name === 'outbox'" class="center" :label="outboxLabel" v-bind="outboxTarget" reading data-outbox @activate="openQuick('outbox')"><CountBadge icon="outbox" :count="outbox!" /></CardTarget>
        </span>
        <span v-if="title" class="slot free" :style="{'--wide': area(title), '--narrow': area(narrowTitle)}" :data-narrow="!!narrowTitle" data-footer-title><slot name="title" :span="title" /></span>
    </div>
</template>

<style scoped>
.slot { display: grid; grid-template-rows: minmax(0, 1fr); min-width: 0; min-height: 0; }
.center { justify-content: center; }
.free { grid-area: var(--wide); font-size: var(--md-container-card-label); }
@container (max-width: calc(14rem - 22px)) {
    .free { grid-area: var(--narrow); }
    .free[data-narrow="false"] { display: none; }
}
[data-conflict="unknown"] > svg { color: var(--md-on-surface-variant); }
[data-conflict="predicted"] > svg { background: var(--md-indicator-surface); color: var(--md-indicator-load-mid); }
[data-conflict="unresolved"] > svg, [data-failed-job] > svg { color: var(--md-error); }
</style>
