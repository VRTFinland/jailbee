<script setup lang="ts">
import Spinner from './Spinner.vue'
import Button from './Button.vue'
defineProps<{label: string; waiting?: boolean}>()
defineEmits<{cancel: []}>()
</script>

<template>
    <div class="preparing" role="status"><Spinner /><span>Preparing {{ label }}…</span><span v-if="waiting" class="waiting">Still waiting for the server…</span><Button @click="$emit('cancel')">Cancel</Button></div>
</template>

<style scoped>
.preparing { display: flex; flex-direction: column; align-items: center; gap: var(--md-space-16); padding: var(--md-space-32); color: var(--md-on-surface-variant); }
.waiting { font-size: var(--md-type-body-small-size); line-height: var(--md-type-body-small-line-height); }
</style>
