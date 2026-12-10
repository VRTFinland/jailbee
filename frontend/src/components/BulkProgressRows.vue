<script setup lang="ts">
import type {ActionEntry} from '../protocol'
import MenuRow from './ui/MenuRow.vue'

defineProps<{entries: ActionEntry[]; selected: number; selectedMember: string | null; label?: (name: string) => string}>()
const emit = defineEmits<{select: [id: number, member: string | null]}>()
function status(entry: ActionEntry, name: string): string {
    const member = entry.member_progress?.[name]
    if (member) return member.state === 'queued' && entry.finished ? 'Not run' : member.state[0]!.toUpperCase() + member.state.slice(1)
    if (entry.finished) return entry.error || entry.refused || entry.state !== 'done' ? 'Failed' : 'Done'
    return entry.started_at ? 'Running' : 'Queued'
}
</script>

<template>
    <div class="bulk-rows" aria-label="Bulk progress">
        <template v-for="entry in entries" :key="entry.entry_id">
            <MenuRow v-if="entry.member_progress" action :selected="entry.entry_id === selected && selectedMember === null" @click="emit('select', entry.entry_id, null)">All output</MenuRow>
            <MenuRow v-for="name in entry.batch_members" :key="name" action
                :selected="entry.entry_id === selected && selectedMember === name" @click="emit('select', entry.entry_id, name)">
                <span class="bulk-name">{{ label?.(name) ?? name }}</span><span>{{ status(entry, name) }}</span>
            </MenuRow>
        </template>
    </div>
</template>

<style scoped>
.bulk-rows { display: grid; gap: var(--md-space-4); margin-bottom: var(--md-space-12); }
.bulk-name { flex: 1; min-width: 0; overflow-wrap: anywhere; }
</style>
