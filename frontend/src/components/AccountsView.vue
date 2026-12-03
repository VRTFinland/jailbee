<script setup lang="ts">
import {computed, onBeforeUnmount, ref, watch} from 'vue'
import {useDashboard} from '../dashboard'
import type {AccountRow} from '../protocol'
import Button from './ui/Button.vue'
import ListRow from './ui/ListRow.vue'
import QuotaRow from './ui/QuotaRow.vue'
const dashboard = useDashboard()
const rows = ref<AccountRow[]>([])
const error = ref<string | null>(null)
const loading = ref(false)
let cancel = () => {}
let cancelQuota = () => {}
const scope = computed(() => dashboard?.state.view?.repos.map(repo => `${repo.prefix}:${repo.containers.map(c => c.name).join(',')}`).join('|'))
function load() {
    cancelQuota()
    cancelQuota = dashboard?.refreshQuota() ?? (() => {})
    cancel()
    rows.value = []
    error.value = null
    loading.value = true
    cancel = dashboard?.actionView('accounts', undefined, reply => {
        rows.value = reply.rows as AccountRow[]
        error.value = reply.error
        loading.value = false
    }) ?? (() => {})
}
watch([scope, () => dashboard?.state.connected, () => dashboard?.state.actionsDisabled], () => {
    if (dashboard?.state.actionsDisabled) { cancel(); rows.value = []; error.value = 'Accounts unavailable: commands disabled'; loading.value = false }
    else load()
}, {immediate: true})
onBeforeUnmount(() => { cancel(); cancelQuota() })
</script>
<template>
    <section aria-label="Account overview">
        <p>Read-only logins and credential groups in the visible repositories. Manage logins on the host.</p>
        <section v-if="dashboard?.state.view?.quota?.length" aria-label="Account quotas">
            <QuotaRow v-for="quota in dashboard.state.view.quota" :key="`${quota.agent}:${quota.account}:${quota.group}`" :row="quota" />
        </section>
        <p v-if="loading" role="status">Loading accounts…</p>
        <p v-else-if="error" role="alert">{{ error }}</p>
        <p v-else-if="!rows.length">No accounts in this repository scope.</p>
        <ul v-else>
                <ListRow v-for="(row, index) in rows" :key="index" :title="row.account || 'No login'" :secondary="`${row.agent} · ${row.state} · Group: ${row.group || 'None'}`" wrap>
                    <p>Repositories: {{ row.repos.join(', ') || 'None' }}</p>
                    <p>Containers: {{ row.containers.join(', ') || 'None' }}</p>
                    <p v-if="!row.quota.length">Quota state unknown: no current quota or rate-limit error observed.</p>
                    <p v-for="(quota, q) in row.quota" :key="q">{{ quota.container }}: {{ quota.kind }} — {{ quota.detail }}<template v-if="quota.resets_at"> · Resets {{ quota.resets_at }}</template></p>
                </ListRow>
        </ul>
        <Button variant="text" @click="load">Refresh accounts</Button>
    </section>
</template>
<style scoped>
ul { list-style: none; padding: 0; margin: var(--md-space-16) 0; }
p { overflow-wrap: anywhere; }
</style>
