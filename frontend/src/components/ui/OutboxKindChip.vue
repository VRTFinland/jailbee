<script setup lang="ts">
defineProps<{kind: string}>()
</script>
<template><span class="outbox-kind" :data-kind="kind">{{ kind === 'issue' ? 'ISS' : kind.toUpperCase() }}</span></template>
<style scoped>
.outbox-kind { display: inline-flex; border-radius: var(--md-shape-full); padding: 0 var(--md-space-8); font-size: var(--md-type-label-small-size); background: var(--md-surface-container-highest); color: var(--md-on-surface); }
.outbox-kind[data-kind="pr"] { color: var(--md-indicator-pr); background: color-mix(in srgb, var(--md-indicator-pr) 18%, transparent); }
.outbox-kind[data-kind="issue"] { color: var(--md-agent-busy); background: color-mix(in srgb, var(--md-agent-busy) 18%, transparent); }
[data-theme="eink"] .outbox-kind, [data-profile="eink"] .outbox-kind { color: var(--md-on-surface); background: var(--md-surface); border: 1px solid currentColor; }
</style>
