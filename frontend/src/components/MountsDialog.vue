<script setup lang="ts">
import {onBeforeUnmount, ref, watch} from 'vue'
import {useDashboard} from '../dashboard'
import type {ActionMenuItem} from '../protocol'
import Dialog from './ui/Dialog.vue'
import ListRow from './ui/ListRow.vue'
import Switch from './ui/Switch.vue'
import Spinner from './ui/Spinner.vue'
import Button from './ui/Button.vue'
const props = defineProps<{name: string}>()
const open = defineModel<boolean>('open', {default: false})
const dashboard = useDashboard()
type MountRow = {kind: string; description: string; path: string; on: boolean; reason: string | null; action: ActionMenuItem | null}
const rows = ref<MountRow[]>([])
const error = ref<string | null>(null)
const busy = ref<string | null>(null)
let cancel = () => {}
function load() {
    cancel()
    cancel = dashboard?.actionView('mounts', props.name, reply => {
        rows.value = reply.rows as unknown as MountRow[]
        error.value = reply.error
    }) ?? (() => {})
}
let entryId: number | null = null
let generation = 0
function finish() {
    if (entryId === null) return
    const entry = dashboard?.state.actionEntries.find(item => item.entry_id === entryId)
    if (!entry?.finished) return
    entryId = null
    busy.value = null
    if (open.value) load()
}
async function toggle(row: MountRow) {
    if (!row.action || busy.value || !dashboard) return
    busy.value = row.kind
    const current = generation
    const reply = await dashboard.runMenuItemTracked(row.action.id)
    if (current !== generation) return
    if ('reason' in reply) { busy.value = null; error.value = reply.reason; return }
    entryId = reply.entryId
    finish()
}
watch(() => open.value ? dashboard?.state.actionEntries.map(entry => [entry.entry_id, entry.finished]) : null, finish, {deep: true})
watch(() => open.value ? JSON.stringify(dashboard?.state.view?.repos.flatMap(repo => repo.containers)
    .find(container => container.name === props.name)?.card?.exceptions?.mounts.map(mount => [mount.kind, mount.attached, mount.configured])) : undefined,
    (value, previous) => { if (open.value && previous !== undefined && value !== previous) load() })
watch(open, value => { generation++; entryId = null; if (value) { rows.value = []; busy.value = null; load() } else cancel() })
onBeforeUnmount(() => cancel())
</script>
<template>
    <Dialog v-model:open="open" :title="`Mounts — ${name}`" placement="drawer" close-label="Close Mounts">
        <p v-if="error" role="alert">{{ error }}</p>
        <ul v-else>
            <ListRow v-for="row in rows" :key="row.kind" :title="row.kind" :secondary="[row.description, row.path, row.reason].filter(Boolean).join(' · ')" wrap>
                <template #trailing>
                    <Spinner v-if="busy === row.kind" :label="`Updating ${row.kind}`" />
                    <Switch :model-value="row.on" :label="`Mount ${row.kind}`" :disabled="!!row.reason || !!busy" @update:model-value="toggle(row)" />
                </template>
            </ListRow>
        </ul>
        <Button variant="text" @click="load">Refresh mounts</Button>
    </Dialog>
</template>
<style scoped>
ul { list-style: none; padding: 0; margin: 0; }
</style>
