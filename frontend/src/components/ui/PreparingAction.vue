<script setup lang="ts">
import Spinner from './Spinner.vue'
import Button from './Button.vue'
defineProps<{label: string}>()
defineEmits<{cancel: []}>()
</script>

<template>
    <div class="preparing" role="status"><Spinner /><span>Preparing {{ label }}…</span><Button @click="$emit('cancel')">Cancel</Button></div>
</template>

<style scoped>
.preparing { display: flex; flex-direction: column; align-items: center; gap: var(--md-space-16); padding: var(--md-space-32); color: var(--md-on-surface-variant); }
</style>
