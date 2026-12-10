<script setup lang="ts">
import type {ActionEntry} from '../protocol'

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
            <button v-for="name in entry.batch_members" :key="name" type="button" class="bulk-row"
                :aria-pressed="entry.entry_id === selected" @click="emit('select', entry.entry_id)">
                <span>{{ name }}</span><span>{{ status(entry) }}</span>
            </button>
        </template>
    </div>
</template>

<style scoped>
.bulk-rows { display: grid; gap: .25rem; margin-bottom: .75rem; }
.bulk-row { display: flex; justify-content: space-between; gap: 1rem; text-align: left; padding: .5rem .75rem; color: var(--md-on-surface); background: transparent; border: 1px solid var(--md-outline-variant); border-radius: .375rem; cursor: pointer; }
.bulk-row[aria-pressed="true"] { background: var(--md-surface-container-high); }
</style>
