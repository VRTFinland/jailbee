<script setup lang="ts">
import {computed, onBeforeUnmount, ref, watch, watchEffect} from 'vue'
import {useDashboard} from '../dashboard'
import {containerName} from '../containerNames'
import type {MountRow} from '../protocol'
import Dialog from './ui/Dialog.vue'
import ListRow from './ui/ListRow.vue'
import Switch from './ui/Switch.vue'
import Spinner from './ui/Spinner.vue'
import {timeLeft} from './ui/exceptions'

const props = defineProps<{name: string}>()
const open = defineModel<boolean>('open', {default: false})
const dashboard = useDashboard()
const rows = ref<MountRow[]>([])
const error = ref<string | null>(null)
const displayName = ref('')
const container = computed(() => dashboard?.state.view?.repos.flatMap(repo => repo.containers)
    .find(row => row.name === props.name))
const mounts = computed(() => new Map(container.value?.card?.exceptions?.mounts.map(mount => [mount.kind, mount])))
const notice = computed(() => {
    if (!container.value) return dashboard?.state.view ? 'Container is no longer available.' : 'Waiting for container state.'
    if (container.value.state !== 'Running') return 'Container is not running.'
    return null
})
const liveRows = computed(() => rows.value.map(row => {
    const live = mounts.value.get(row.kind)
    const action = !live ? null : live.attached ? row.unmount : row.mount
    const reason = !live ? 'Mount state unavailable' : live.attached ? row.unmount_reason : row.mount_reason
    const expiry = live?.attached ? (live.seconds_left === null ? 'No expiry' : timeLeft(live.seconds_left)) : null
    return {kind: row.kind, attached: live?.attached ?? false, action,
        secondary: [row.description, row.path, expiry, reason].filter(Boolean).join(' · ')}
}))

let cancel = () => {}
function load() {
    displayName.value = containerName(dashboard?.state.view, props.name)
    cancel()
    rows.value = []
    error.value = null
    cancel = dashboard?.actionView('mounts', props.name, reply => {
        rows.value = reply.rows as MountRow[]
        error.value = reply.error
    }) ?? (() => {})
}

// Track independently by kind. Action success alone doesn't confirm attachment.
const CONFIRMATION_GRACE_MS = 10_000 // Allow the state service's eight-second fast gather window.
type PendingMount = {target: boolean; entryId: number | null; timer?: ReturnType<typeof setTimeout>}
const pending = ref(new Map<string, PendingMount>())
const failures = ref(new Map<string, string>())
const confirmed = new Map<string, number>()

function settle(kind: string, reason?: string) {
    clearTimeout(pending.value.get(kind)?.timer)
    pending.value.delete(kind)
    if (reason) failures.value.set(kind, reason)
}
function clearPending() {
    for (const kind of pending.value.keys()) settle(kind)
    failures.value.clear()
    confirmed.clear()
}

watchEffect(() => {
    if (dashboard?.state.view && notice.value) {
        clearPending()
        return
    }
    for (const [kind, entryId] of confirmed) {
        const entry = dashboard?.state.actionEntries.find(item => item.entry_id === entryId)
        if (entry?.finished) {
            if (entry.error || entry.refused || entry.state !== 'done' || entry.status)
                failures.value.set(kind, entry.error || entry.refused || entry.output?.trim() || 'Mount action failed.')
            confirmed.delete(kind)
        }
    }
    for (const [kind, request] of pending.value) {
        if (request.entryId === null) continue
        const entry = dashboard?.state.actionEntries.find(item => item.entry_id === request.entryId)
        if (entry?.finished && (entry.error || entry.refused || entry.state !== 'done' || entry.status)) {
            settle(kind, entry.error || entry.refused || entry.output?.trim() || 'Mount action failed.')
        } else if (mounts.value.get(kind)?.attached === request.target) {
            if (!entry?.finished) confirmed.set(kind, request.entryId)
            settle(kind)
        } else if (entry?.finished && request.timer === undefined) {
            request.timer = setTimeout(() => settle(kind, 'Mount change was not confirmed. Showing current state.'), CONFIRMATION_GRACE_MS)
        }
    }
})

async function toggle(row: typeof liveRows.value[number], target: boolean) {
    if (!dashboard || !row.action || notice.value || pending.value.has(row.kind)) return
    failures.value.delete(row.kind)
    confirmed.delete(row.kind)
    pending.value.set(row.kind, {target, entryId: null})
    const request = pending.value.get(row.kind)!
    const reply = await dashboard.runMenuItemTracked(row.action.id, {label: row.action.label, target: props.name})
    if (pending.value.get(row.kind) !== request) return
    if ('reason' in reply) {
        settle(row.kind, reply.reason)
    } else request.entryId = reply.entryId
}

watch(() => props.name, clearPending)
watch([open, () => props.name, () => dashboard?.state.connected], ([visible]) => {
    if (visible) load()
    else cancel()
}, {immediate: true})
onBeforeUnmount(() => { cancel(); clearPending() })
</script>
<template>
    <Dialog v-model:open="open" :title="`Mounts — ${displayName}`" placement="drawer" close-label="Close Mounts">
        <p v-if="notice" role="status">{{ notice }}</p>
        <p v-else-if="error" role="alert">{{ error }}</p>
        <ul v-else>
            <ListRow v-for="row in liveRows" :key="row.kind" :title="row.kind" :secondary="row.secondary" wrap>
                <p v-if="failures.has(row.kind)" class="ui-field-error" role="alert">{{ failures.get(row.kind) }}</p>
                <template #trailing>
                    <Spinner v-if="pending.has(row.kind)" :label="`Updating ${row.kind}`" />
                    <Switch :model-value="pending.get(row.kind)?.target ?? row.attached" :label="`Mount ${row.kind}`"
                        :disabled="!row.action || pending.has(row.kind)" @update:model-value="toggle(row, $event)" />
                </template>
            </ListRow>
        </ul>
    </Dialog>
</template>
<style scoped>
ul { list-style: none; padding: 0; margin: 0; }
</style>
