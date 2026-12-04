<script setup lang="ts">
import {watch} from 'vue'
import {useDashboard} from '../dashboard'
import Toast from './ui/Toast.vue'
import {menuFeedback, showUnavailable} from '../menuFeedback'
import {useRouter} from 'vue-router'
import {notificationTarget} from '../browserNotifications'
const dashboard = useDashboard()
const router = useRouter()
watch(() => dashboard?.state.actionNotice, notice => { if (notice) showUnavailable(notice) })
function open(entryId: number) {
    const notice = dashboard?.state.toasts.find(toast => toast.entryId === entryId)?.notice
    if (!notice) return dashboard?.openToast(entryId)
    dashboard?.dismissToast(entryId)
    void router.push(notificationTarget(notice, dashboard?.state.view))
}
</script>

<template>
    <div class="toast-stack" role="status" aria-live="polite" aria-label="Action feedback">
        <Toast v-if="menuFeedback" kind="info" label="Unavailable action" :detail="menuFeedback" @close="menuFeedback = ''" />
        <Toast v-for="toast in dashboard?.state.toasts" :key="toast.entryId" :label="toast.label" :kind="toast.kind" :detail="toast.notice?.body ?? undefined" :notification="!!toast.notice"
            @open="open(toast.entryId)" @close="dashboard?.dismissToast(toast.entryId)" />
    </div>
</template>

<style scoped>
.toast-stack { position: fixed; z-index: var(--md-layer-sticky); right: var(--md-space-16); bottom: calc(var(--dock-bottom) + var(--md-space-16)); width: min(var(--md-toast-width), calc(100% - var(--md-space-32))); display: flex; flex-direction: column; gap: var(--md-space-8); }
@media (max-width: 37.5rem) { .toast-stack { left: var(--md-space-8); right: var(--md-space-8); width: auto; } }
</style>
