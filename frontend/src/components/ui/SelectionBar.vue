<script setup lang="ts">
import {computed} from 'vue'
import Button from './Button.vue'
import Icon from './Icon.vue'
import IconButton from './IconButton.vue'
import Menu from './Menu.vue'
import type {MenuItem} from './menuTree'
const props = defineProps<{count: number; actions: {verb: string; label: string; danger?: boolean; hotkey?: string}[]; pending?: boolean}>()
defineEmits<{select: [verb: string]; close: []}>()
/** The bulk menu: the list's Enter opens it while containers are marked. */
const menuOpen = defineModel<boolean>('menuOpen', {default: false})
const primary = computed(() => ['start', 'restart', 'stop']
    .flatMap(verb => props.actions.filter(action => action.verb === verb)).slice(0, 2))
// The whole bulk menu, primary verbs included, as the terminal dashboard's
// "N selected" list: each verb with its letter, Destroy last.
const more = computed<MenuItem[]>(() => [...props.actions.filter(action => action.verb !== 'destroy'), ...props.actions.filter(action => action.verb === 'destroy')]
    .map(action => ({value: action.verb, label: action.label, ...(action.hotkey ? {hotkey: action.hotkey} : {}), variant: action.danger || action.verb === 'destroy' ? 'danger' : undefined})))
</script>

<template>
    <div class="selection-bar" role="toolbar" aria-label="Selected containers">
        <span role="status" :aria-label="`${count} selected`">{{ count }}<span class="count-label" aria-hidden="true"> selected</span></span>
        <div class="verbs">
            <Button v-for="action in primary" :key="action.verb" narrow variant="text" @click="$emit('select', action.verb)">{{ action.label }}</Button>
            <Menu v-if="more.length" v-model:open="menuOpen" label="More selected container actions" :items="more" @select="$emit('select', $event)">
                <template #trigger><Button narrow variant="text">More<Icon name="expand" size="small" /></Button></template>
            </Menu>
            <span v-if="!actions.length && !pending">No shared actions</span>
        </div>
        <IconButton icon="close" label="Close selection" @click="$emit('close')" />
    </div>
</template>

<style scoped>
.selection-bar { display: flex; align-items: center; gap: var(--md-space-8); padding: var(--md-space-8) var(--md-space-16); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-large); background: var(--md-primary-container); color: var(--md-on-primary-container); }
.selection-bar > [role="status"] { font-weight: var(--md-type-label-large-weight); white-space: nowrap; }
.verbs { display: flex; align-items: center; gap: var(--md-space-8); flex: 1; min-width: 0; white-space: nowrap; }
@media (width < 600px) {
    .selection-bar { gap: var(--md-space-4); padding-inline: var(--md-space-8); }
    .verbs { gap: var(--md-space-4); }
    .count-label { display: none; }
}
</style>
