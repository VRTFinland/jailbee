<script setup lang="ts">
import Button from './Button.vue'
import IconButton from './IconButton.vue'
defineProps<{count: number; actions: {verb: string; label: string; danger?: boolean}[]; pending?: boolean}>()
defineEmits<{select: [verb: string]; close: []}>()
</script>

<template>
    <div class="selection-bar" role="toolbar" aria-label="Selected containers">
        <span role="status">{{ count }} selected</span>
        <div class="verbs"><Button v-for="action in actions" :key="action.verb" :variant="action.danger ? 'danger' : 'text'" @click="$emit('select', action.verb)">{{ action.label }}</Button><span v-if="!actions.length && !pending">No shared actions</span></div>
        <IconButton icon="close" label="Close selection" @click="$emit('close')" />
    </div>
</template>

<style scoped>
.selection-bar { display: flex; align-items: center; flex-wrap: wrap; gap: var(--md-space-8); padding: var(--md-space-8) var(--md-space-16); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-large); background: var(--md-primary-container); color: var(--md-on-primary-container); }
.selection-bar > [role="status"] { font-weight: var(--md-type-label-large-weight); }
.verbs { display: flex; align-items: center; flex-wrap: wrap; gap: var(--md-space-4); flex: 1; }
</style>
