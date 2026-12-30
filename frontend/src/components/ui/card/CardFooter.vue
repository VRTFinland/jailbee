<script setup lang="ts">
import {computed} from "vue"
import ChildCountPill from "../ChildCountPill.vue"
import Icon from "../Icon.vue"
import InboxBadge from "../InboxBadge.vue"
import PrBadge from "../PrBadge.vue"
import {useCard} from "./cardContext"

/** Facts that call for a look, each in a reserved place: an absent one leaves its place empty. */
const {row, card, navigated} = useCard()
const warnings = computed(() => {
    const label = (kind: string) => card.value?.warnings?.find(warning => warning.kind === kind)?.label
    return {conflict: label("conflict"), failed_job: label("failed_job")}
})
</script>

<template>
    <div role="group" aria-label="Card indicators" data-slot="attention">
        <span class="fixed-indicator fixed-pr"><PrBadge v-if="card?.pr" :pr="card.pr" @navigate="navigated()" /></span>
        <span class="fixed-indicator fixed-conflict-slot"><Icon v-if="warnings.conflict" class="fixed-conflict" name="warning" size="small" :label="warnings.conflict" :title="warnings.conflict" /></span>
        <span class="fixed-indicator fixed-failure-slot"><Icon v-if="warnings.failed_job" class="fixed-failure" name="error" size="small" :label="warnings.failed_job" :title="warnings.failed_job" /></span>
        <span class="fixed-indicator fixed-children"><ChildCountPill v-if="row.orchestrator && row.child_count" :row="row" /></span>
        <span class="fixed-indicator fixed-inbox"><InboxBadge v-if="card?.inbox_unread" :count="card.inbox_unread" fixed /></span>
        <!-- There is no outbox destination on the current card. Keep its slot empty. -->
        <span class="fixed-outbox" aria-hidden="true"></span>
    </div>
</template>

<style scoped>
.fixed-pr { grid-area: pr; }
.fixed-conflict-slot { grid-area: conflict; }
.fixed-failure-slot { grid-area: failure; }
.fixed-children { grid-area: children; }
.fixed-children :deep([data-child-count]) { width: 3.5rem; max-inline-size: 100%; justify-content: center; padding-inline: 0; }
.fixed-inbox { grid-area: inbox; }
.fixed-outbox { grid-area: outbox; min-width: 0; }
.fixed-indicator { display: flex; align-items: center; justify-content: center; min-width: 0; }
.fixed-indicator:first-child { justify-content: start; }
.fixed-indicator :deep(a) { display: inline-flex; align-items: center; height: 100%; }
@container (max-width: calc(14rem - 22px)) {
    .fixed-children { justify-content: start; }
}
.fixed-conflict { color: var(--md-indicator-load-mid); }
@scope ([data-profile="eink"]) to ([data-profile]) {
    .fixed-conflict { color: inherit; }
}
.fixed-failure { color: var(--md-error); }
</style>
