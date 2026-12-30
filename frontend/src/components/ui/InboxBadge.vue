<script setup lang="ts">
import Icon from './Icon.vue'
defineProps<{count: number}>()
</script>
<template><span class="metric attention-item" :aria-label="`${count} unread inbox messages`"><Icon name="mail" size="small" />{{ count }}</span></template>
<style scoped>
.metric { display: inline-flex; align-items: center; gap: var(--md-space-4); }
</style>
