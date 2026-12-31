<script setup lang="ts">
import {computed} from "vue"
import {compactNumber} from "./context"
import {changedLines} from "./card/cardFormat"

/** Added and removed lines under a short key. Large counts are shortened, never their signs. */
const props = withDefaults(defineProps<{
    /** What is compared, in one or two letters: Δ, WT. */
    sign: string
    /** "+12 -3" or "clean"; null is unknown. */
    diff: string | null | undefined
    /** False: there is nothing to compare. */
    applicable?: boolean}>(), {applicable: undefined})
const counts = computed(() => props.applicable === false ? null : changedLines(props.diff))
const figures = computed(() => counts.value && {added: `+${compactNumber(counts.value.added)}`, removed: `−${compactNumber(counts.value.removed)}`})
/** Both figures no longer fit one line of a card cell. */
const long = computed(() => !!figures.value && figures.value.added.length + figures.value.removed.length > 7)
</script>

<template>
    <span class="change" :class="{long}">
        <span class="sign">{{ sign }}</span>
        <template v-if="figures"><span class="added" :data-zero="!counts!.added || undefined">{{ figures.added }}</span><span class="removed" :data-zero="!counts!.removed || undefined">{{ figures.removed }}</span></template>
        <span v-else class="none">{{ applicable === false ? "—" : "?" }}</span>
    </span>
</template>

<style scoped>
.change { display: grid; grid-template-areas: "sign sign" "added removed"; justify-content: center; align-content: center; justify-items: center; column-gap: var(--md-container-card-inset); line-height: 1.1; white-space: nowrap; }
.sign { grid-area: sign; color: var(--md-on-surface-variant); }
.none { grid-column: 1 / -1; }
.added { grid-area: added; background: var(--md-indicator-surface); color: var(--md-indicator-positive); }
.removed { grid-area: removed; background: var(--md-indicator-surface); color: var(--md-indicator-negative); }
[data-zero] { background: none; color: var(--md-outline); }
.long { grid-template-areas: "sign added" "sign removed"; align-items: center; }
.long .added, .long .removed { justify-self: end; }
@container (max-width: 19rem) {
    .change, .long { grid-template-areas: "sign" "added" "removed"; line-height: 1; }
    .change > .added, .change > .removed { justify-self: center; }
    .none { grid-column: 1; }
}
</style>
