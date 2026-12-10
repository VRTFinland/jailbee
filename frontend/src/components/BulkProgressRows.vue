<script setup lang="ts">
import type {ActionEntry} from '../protocol'
import MenuRow from './ui/MenuRow.vue'

defineProps<{entries: ActionEntry[]; selected: number}>()
const emit = defineEmits<{select: [id: number]}>()
function status(entry: ActionEntry): string {
    if (entry.finished) return entry.error || entry.refused || entry.state !== 'done' ? 'Failed' : 'Done'
    return entry.started_at ? 'Running' : 'Queued'
}
</script>

<template>
    <div class="bulk-rows" aria-label="Bulk progress">
        <template v-for="entry in entries" :key="entry.entry_id">
            <MenuRow v-for="name in entry.batch_members" :key="name" action
                :selected="entry.entry_id === selected" @click="emit('select', entry.entry_id)">
                <span class="bulk-name">{{ name }}</span><span>{{ status(entry) }}</span>
            </MenuRow>
        </template>
    </div>
</template>

<style scoped>
.bulk-rows { display: grid; gap: var(--md-space-4); margin-bottom: var(--md-space-12); }
.bulk-name { flex: 1; min-width: 0; overflow-wrap: anywhere; }
</style>
