<script setup lang="ts">
import {onMounted, onBeforeUnmount, watch} from 'vue'
import {useDashboard} from '../dashboard'
import ActionLogDialog from './ActionLogDialog.vue'
import ActionAnnouncer from './ActionAnnouncer.vue'
const dashboard = useDashboard()
let observer: MutationObserver | undefined
let lastAttention = ''
function attention(event?: Event) {
    const target = event?.target instanceof Element ? event.target : null
    // Input within this action's own surface keeps follow-up attention.
    if (target?.closest('[data-command-surface]')) return
    const surfaces = document.querySelectorAll<HTMLElement>('[role="dialog"]:not([data-command-surface]), [role="menu"]')
    const top = surfaces.item(surfaces.length - 1)
    const state = {suspended: document.hidden,
        on_top: true, top_surface: top?.closest<HTMLElement>('[data-action-surface]')?.dataset.actionSurface ?? (top ? 'other' : 'dashboard'),
        overlay: top ? 'other' as const : dashboard?.notificationListOpen ? 'queue' as const : 'none' as const}
    const interacted = !!event && event.type !== 'visibilitychange'
    // Always report input; deduplicate only surface state. The server assumes
    // selection closes the overlay, so a surface that stays open is reported
    // again only on the next input or state change.
    const key = JSON.stringify(state)
    if (interacted || key !== lastAttention) dashboard?.questionAttention({...state, interacted})
    lastAttention = key
}
onMounted(() => {
    document.addEventListener('pointerdown', attention, true)
    document.addEventListener('keydown', attention, true)
    document.addEventListener('input', attention, true)
    document.addEventListener('visibilitychange', attention)
    observer = new MutationObserver(() => attention())
    observer.observe(document.body, {childList: true, subtree: true})
    attention()
})
onBeforeUnmount(() => {
    observer?.disconnect()
    document.removeEventListener('pointerdown', attention, true)
    document.removeEventListener('keydown', attention, true)
    document.removeEventListener('input', attention, true)
    document.removeEventListener('visibilitychange', attention)
})
watch(() => dashboard?.state.activeQuestion, () => {
    if (dashboard?.state.activeQuestion) dashboard.state.notificationMenuOpen = false
})
</script>
<template>
    <template v-if="dashboard && !dashboard.state.actionsDisabled">
        <ActionLogDialog />
        <ActionAnnouncer />
    </template>
</template>

