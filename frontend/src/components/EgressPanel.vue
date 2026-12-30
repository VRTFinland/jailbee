<script setup lang="ts">
import {computed, onBeforeUnmount, ref, watch} from 'vue'
import {useDashboard} from '../dashboard'
import type {ActionMenuItem, EgressRow} from '../protocol'
import Button from './ui/Button.vue'
import ListRow from './ui/ListRow.vue'
import StaleNotice from './ui/StaleNotice.vue'
const props = defineProps<{name: string}>()
const emit = defineEmits<{launched: []}>()
const dashboard = useDashboard()
const rows = ref<EgressRow[]>([])
const add = ref<ActionMenuItem | null>(null)
const error = ref<string | null>(null)
const loading = ref(false)
let cancel = () => {}
const scope = computed(() => dashboard?.state.view?.repos.map(repo => `${repo.prefix}:${repo.containers.map(c => c.name).join(',')}`).join('|'))
function load() {
    cancel()
    rows.value = []
    add.value = null
    error.value = null
    loading.value = true
    cancel = dashboard?.actionView('egress', props.name, reply => {
        rows.value = reply.rows as EgressRow[]
        add.value = reply.add
        error.value = reply.error
        loading.value = false
    }) ?? (() => {})
}
function run(item: ActionMenuItem) {
    if (dashboard?.mutationsBlocked) return
    dashboard?.runMenuItem(item.id)
    emit('launched')
    // The shared action queue and command prompt own the mutation and its input.
}
watch([scope, () => props.name, () => dashboard?.state.connected, () => dashboard?.state.actionsDisabled,
    () => dashboard?.state.actionEntries.filter(entry => entry.finished && entry.target === props.name).map(entry => entry.entry_id).join('|')], () => {
    if (dashboard?.state.actionsDisabled) { cancel(); rows.value = []; add.value = null; error.value = 'Egress unavailable: commands disabled'; loading.value = false }
    else load()
}, {immediate: true})
onBeforeUnmount(() => cancel())
</script>
<template>
    <section aria-label="Scoped egress rules">
        <p>Repository rules are read-only. Container changes run through the shared action queue.</p>
        <p v-if="loading" role="status">Loading egress rules…</p>
        <p v-else-if="error" role="alert">{{ error }}</p>
        <p v-else-if="!rows.length">No egress rules in this scope.</p>
        <ul v-else>
                <ListRow v-for="(row, index) in rows" :key="index" :title="row.entry" :secondary="`${row.source === 'container' ? 'Container' : 'Repository · read-only'} · ${row.source}${row.redundant ? ' · redundant' : ''}`" wrap>
                    <template #trailing><Button v-if="row.remove" variant="text" :disabled="!!dashboard?.mutationsBlocked" :aria-label="`Remove ${row.entry}`" @click="run(row.remove)">Remove</Button></template>
                </ListRow>
        </ul>
        <Button v-if="add" variant="tonal" :disabled="!!dashboard?.mutationsBlocked" @click="run(add)">Add rule</Button>
        <Button variant="text" @click="load">Refresh rules</Button>
        <StaleNotice v-if="dashboard?.staleReason" role="status" :reason="dashboard.staleReason" />
    </section>
</template>
<style scoped>
ul { list-style: none; padding: 0; margin: var(--md-space-16) 0; }
p { overflow-wrap: anywhere; }
</style>
