<script setup lang="ts">
import {inject, nextTick, ref, watch} from 'vue'
import {ANNOUNCEMENT} from '../announcement'
import {useDashboard} from '../dashboard'
import {endedActions} from '../actionNotifications'
import type {ActionEntry} from '../protocol'
// The polite live region for action outcomes (refused, finished, failed): the
// menu button's dot and the notification list show them, this says them.
const dashboard = useDashboard()
const message = ref('')
const announcement = inject(ANNOUNCEMENT, null)
watch(() => announcement?.value, value => { if (value) void announce(value.text) })
async function announce(text: string) {
    // Clearing first (one render) lets a repeated message be announced again.
    message.value = ''
    await nextTick()
    message.value = text
}
// Copies: entries are updated in place, so the previous value must be a snapshot.
watch(() => (dashboard?.state.actionEntries ?? []).map(entry => ({...entry})), (after: ActionEntry[], before: ActionEntry[]) => {
    const ended = endedActions(before, after)
    if (ended.length) void announce(ended.join('. '))
})
watch(() => dashboard?.state.actionNotice, notice => {
    if (notice) void announce(`Action refused: ${notice}`)
})
</script>
<template>
    <span class="action-announcer" role="status" aria-live="polite">{{ message }}</span>
</template>
<style scoped>
.action-announcer { position: fixed; inset: 0 auto auto 0; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
</style>
