<script setup lang="ts">
import Spinner from './Spinner.vue'
defineProps<{label: string; compact?: boolean}>()
</script>

<template>
    <span class="busy-pill" :class="{compact}" role="status" :title="compact ? label : undefined"><Spinner v-if="!compact" />{{ label }}</span>
</template>

<style scoped>
.busy-pill { display: inline-flex; align-items: center; gap: var(--md-space-4); padding: var(--md-space-4) var(--md-space-8); border-radius: var(--md-shape-full); background: var(--md-primary-container); color: var(--md-on-primary-container); font-family: var(--md-font-mono); font-size: var(--md-type-label-small-size); line-height: var(--md-type-label-small-line-height); white-space: nowrap; }
.busy-pill.compact { display: block; min-width: 0; padding: 0; background: transparent; color: var(--md-on-surface-variant); overflow: hidden; text-overflow: ellipsis; }
</style>
