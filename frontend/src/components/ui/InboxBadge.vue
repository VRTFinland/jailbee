<script setup lang="ts">
import Icon from './Icon.vue'
/** `fixed` fits a card's footer cell, whose own target names it. */
defineProps<{count: number; fixed?: boolean}>()
</script>
<template><span class="metric attention-item" :aria-label="fixed ? undefined : `${count} unread inbox messages`"><Icon name="mail" :size="fixed ? 'extra-small' : 'small'" />{{ fixed && count > 99 ? '99+' : count }}</span></template>
<style scoped>
.metric { display: inline-flex; align-items: center; gap: var(--md-space-4); }
</style>
