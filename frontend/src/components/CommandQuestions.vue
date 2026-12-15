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
    // Input within this action's own surface changes no surface.
    if (target?.closest('[data-command-surface]')) return
    const surfaces = document.querySelectorAll<HTMLElement>('[role="dialog"]:not([data-command-surface]), [role="menu"]')
    const top = surfaces.item(surfaces.length - 1)
    const state = {suspended: document.hidden,
        on_top: true, top_surface: top?.closest<HTMLElement>('[data-action-surface]')?.dataset.actionSurface ?? (top ? 'other' : 'dashboard'),
        overlay: top ? 'other' as const : dashboard?.notificationListOpen ? 'queue' as const : 'none' as const}
    const input = !!event && event.type !== 'visibilitychange'
    // Report the surface state on every input, otherwise only when it changes.
    // The server assumes selection closes the overlay, so a surface that stays
    // open is reported again only on the next input or state change.
    const key = JSON.stringify(state)
    if (input || key !== lastAttention) dashboard?.questionAttention(state)
    lastAttention = key
}
// A question that opened by itself ignores key presses for a moment (see
// `QUESTION_KEY_GUARD_MS`): a keystroke meant for the table must not answer it.
// Android virtual keyboards deliver text as `beforeinput`/`input`, so that is cancelled too.
// Window capture runs before the dialog's own Escape handling and the form.
function guardKeys(event: Event) {
    if (!dashboard?.state.questionKeysGuarded || !dashboard.state.activeQuestion) return
    event.preventDefault()
    event.stopImmediatePropagation()
}
onMounted(() => {
    for (const type of ['keydown', 'keypress', 'keyup', 'beforeinput'] as const) window.addEventListener(type, guardKeys, true)
    document.addEventListener('pointerdown', attention, true)
    document.addEventListener('keydown', attention, true)
    document.addEventListener('input', attention, true)
    document.addEventListener('visibilitychange', attention)
    observer = new MutationObserver(() => attention())
    observer.observe(document.body, {childList: true, subtree: true})
    attention()
})
onBeforeUnmount(() => {
    for (const type of ['keydown', 'keypress', 'keyup', 'beforeinput'] as const) window.removeEventListener(type, guardKeys, true)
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

