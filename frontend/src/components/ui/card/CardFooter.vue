<script setup lang="ts">
import {computed} from "vue"
import CardTarget from "../CardTarget.vue"
import ChildCountPill from "../ChildCountPill.vue"
import Icon from "../Icon.vue"
import InboxBadge from "../InboxBadge.vue"
import PrBadge from "../PrBadge.vue"
import {prLink} from "../prLink"
import {useCard} from "./cardContext"

/** Facts that call for a look, each in a reserved place: an absent one leaves its place empty. */
const {row, card, navigated} = useCard()
const warnings = computed(() => {
    const label = (kind: string) => card.value?.warnings?.find(warning => warning.kind === kind)?.label
    return {conflict: label("conflict"), failed_job: label("failed_job")}
})
const prUrl = computed(() => card.value?.pr ? prLink(card.value.pr) ?? undefined : undefined)
const children = computed(() => ({
    label: `${row.value.active_child_count ?? 0} of ${row.value.child_count} children active`,
    hint: Object.entries(row.value.child_states ?? {}).map(([state, count]) => `${count} ${state}`).join("\n") || undefined,
}))
</script>

<template>
    <div role="group" aria-label="Card indicators">
        <span class="slot slot-pr"><CardTarget v-if="card?.pr" :href="prUrl" :target="prUrl && '_blank'" :rel="prUrl && 'noopener noreferrer'" :label="`Pull request ${card.pr.number}: ${card.pr.state ?? 'state unknown'}`" :hint="prUrl && 'Open on GitHub'" @activate="navigated()"><PrBadge :pr="card.pr" plain /></CardTarget></span>
        <span class="slot slot-conflict"><CardTarget v-if="warnings.conflict" class="center" :label="warnings.conflict"><Icon name="warning" size="small" /></CardTarget></span>
        <span class="slot slot-failure"><CardTarget v-if="warnings.failed_job" class="center" :label="warnings.failed_job"><Icon name="error" size="small" /></CardTarget></span>
        <span class="slot slot-children"><CardTarget v-if="row.orchestrator && row.child_count" class="center" :label="children.label" :hint="children.hint"><ChildCountPill :row="row" :title="undefined" aria-hidden="true" /></CardTarget></span>
        <span class="slot slot-inbox"><CardTarget v-if="card?.inbox_unread" class="center" :label="`${card.inbox_unread} unread inbox ${card.inbox_unread === 1 ? 'message' : 'messages'}`"><InboxBadge :count="card.inbox_unread" fixed aria-hidden="true" /></CardTarget></span>
        <!-- There is no outbox destination on the current card. Keep its slot empty. -->
        <span class="slot slot-outbox" aria-hidden="true"></span>
    </div>
</template>

<style scoped>
.slot { display: grid; min-width: 0; }
.center { justify-content: center; }
.slot-pr { grid-area: pr; }
.slot-conflict { grid-area: conflict; color: var(--md-indicator-load-mid); }
.slot-failure { grid-area: failure; color: var(--md-error); }
.slot-children { grid-area: children; }
.slot-children :deep([data-child-count]) { width: 3.5rem; max-inline-size: 100%; justify-content: center; padding-inline: 0; }
.slot-inbox { grid-area: inbox; }
.slot-outbox { grid-area: outbox; }
@container (max-width: calc(14rem - 22px)) {
    .slot-children .center { justify-content: start; }
}
@scope ([data-profile="eink"]) to ([data-profile]) {
    .slot-conflict { color: inherit; }
}
</style>
