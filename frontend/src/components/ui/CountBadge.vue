<script setup lang="ts">
import Icon from "./Icon.vue"
import type {IconName} from "./material-symbols/paths"
import {capped} from "./card/cardFormat"

/** An icon with a short count for a card's footer cell, whose own target names it. Null is unknown. */
defineProps<{icon: IconName; count: number | null}>()
</script>

<template><span class="count" :data-unknown="count === null || undefined" :data-zero="count === 0 || undefined" aria-hidden="true"><Icon :name="icon" size="extra-small" />{{ count === null ? "?" : capped(count) }}</span></template>

<style scoped>
.count { display: inline-flex; align-items: center; gap: var(--md-container-card-inset); white-space: nowrap; color: var(--md-agent-waiting); }
.count[data-zero] { color: inherit; }
.count[data-unknown] { color: var(--md-on-surface-variant); }
</style>
