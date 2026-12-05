<script setup lang="ts">
import {computed} from "vue"

const props = defineProps<{trigger?: string | null; preTokens?: number | null; postTokens?: number | null}>()
const tokens = (value: number) => value >= 1000 ? `${Number((value / 1000).toFixed(1))}k` : String(value)
const label = computed(() => {
    const parts = ['Context compacted']
    if (props.trigger) parts.push(props.trigger)
    const before = props.preTokens, after = props.postTokens
    if (before != null && after != null) parts.push(`${tokens(before)} → ${tokens(after)} tokens`)
    else if (before != null) parts.push(`${tokens(before)} tokens before`)
    else if (after != null) parts.push(`${tokens(after)} tokens after`)
    return parts.join(' · ')
})
</script>

<template>
    <div class="compaction-divider" role="separator" :aria-label="label"><span>{{ label }}</span></div>
</template>

<style scoped>
.compaction-divider { display: flex; align-items: center; gap: var(--md-space-12); color: var(--md-on-surface-variant); font-size: var(--md-type-label-medium-size); }
.compaction-divider::before, .compaction-divider::after { content: ""; flex: 1; border-top: 1px solid var(--md-outline-variant); }
.compaction-divider span { text-align: center; }
</style>
