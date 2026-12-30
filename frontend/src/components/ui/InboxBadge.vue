<script setup lang="ts">
import Icon from './Icon.vue'
defineProps<{count: number; fixed?: boolean}>()
</script>
<template><span class="metric attention-item" :title="fixed ? `${count} unread inbox messages` : undefined" :aria-label="`${count} unread inbox messages`"><Icon name="mail" :size="fixed ? 'extra-small' : 'small'" />{{ fixed && count > 99 ? '99+' : count }}</span></template>
<style scoped>
.metric { display: inline-flex; align-items: center; gap: var(--md-space-4); }
</style>
