<script setup lang="ts">
import {capped} from "./card/cardFormat"

/** An orchestrator's children for a card's footer cell: active of all, then the waiting and the failed, each with its session glyph. */
defineProps<{active: number; total: number
    /** Null: not every child could be read, so a count of none is not known. */
    waiting: number | null; errors: number | null}>()
</script>

<template>
    <span class="children" data-child-count aria-hidden="true"><span>⎈ {{ capped(active) }}/{{ capped(total) }}</span><span v-if="waiting !== 0" class="waiting">◆{{ waiting === null ? "?" : capped(waiting) }}</span><span v-if="errors !== 0" class="error">✖{{ errors === null ? "?" : capped(errors) }}</span></span>
</template>

<style scoped>
.children { display: inline-flex; flex-wrap: wrap; justify-content: center; align-items: center; line-height: 1; column-gap: var(--md-container-card-column-inset); white-space: nowrap; }
.waiting { color: var(--md-agent-waiting); font-weight: var(--md-type-emphasis-weight); }
.error { color: var(--md-error); font-weight: var(--md-type-emphasis-weight); }
</style>
