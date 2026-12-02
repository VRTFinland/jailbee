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
function toggle(row: MountRow) {
    if (!row.action || busy.value) return
    busy.value = row.kind
    dashboard?.runMenuItem(row.action.id)
}
watch([() => dashboard?.state.actionEntries, () => dashboard?.state.actionNotice, () => dashboard?.state.view?.seq], () => {
    if (!open.value) return
    if (!dashboard?.state.actionEntries.some(entry => entry.target === props.name && !entry.finished)) busy.value = null
    load()
}, {deep: true})
watch(open, value => { if (value) { rows.value = []; busy.value = null; load() } else cancel() })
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
