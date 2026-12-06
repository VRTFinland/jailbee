<script setup lang="ts">
import Spinner from './Spinner.vue'
defineProps<{label: string}>()
</script>

<template>
    <span class="busy-pill" role="status"><Spinner />{{ label }}</span>
</template>

<style scoped>
.busy-pill { display: inline-flex; align-items: center; gap: var(--md-space-4); padding: var(--md-space-4) var(--md-space-8); border-radius: var(--md-shape-full); background: var(--md-primary-container); color: var(--md-on-primary-container); font-family: var(--md-font-mono); font-size: var(--md-type-label-small-size); line-height: var(--md-type-label-small-line-height); white-space: nowrap; }
</style>
