<script setup lang="ts">
import {useDashboard} from '../dashboard'
import StaleNotice from './ui/StaleNotice.vue'
import Toast from './ui/Toast.vue'
import {menuFeedback, menuFeedbackLabel} from '../menuFeedback'
import {useRouter} from 'vue-router'
import {notificationTarget} from '../browserNotifications'
import {settings, toastDurationMs} from '../settings'
const dashboard = useDashboard()
const router = useRouter()
function open(entryId: number) {
    const notice = dashboard?.state.toasts.find(toast => toast.entryId === entryId)?.notice
    if (!notice) return dashboard?.openToast(entryId)
    dashboard?.dismissToast(entryId)
    void router.push(notificationTarget(notice, dashboard?.state.view))
}
</script>

<template>
    <div class="toast-stack" role="status" aria-live="polite" aria-label="Action feedback">
        <Toast v-if="menuFeedback" expire :duration="toastDurationMs(settings.toastDuration)" kind="info" :label="menuFeedbackLabel" :detail="menuFeedback" @close="menuFeedback = ''" />
        <Toast v-for="toast in dashboard?.state.toasts" :key="toast.entryId" expire :duration="toastDurationMs(settings.toastDuration)" :label="toast.label" :kind="toast.kind" :detail="toast.detail ?? toast.notice?.body ?? undefined" :notification="!!toast.notice" :show-output="toast.showOutput"
            @open="open(toast.entryId)" @close="dashboard?.dismissToast(toast.entryId)" />
        <!-- Last, so that it holds its place while toasts come and go; over the page, so that nothing on it moves. -->
        <StaleNotice v-if="dashboard?.staleReason" class="stale" :reason="dashboard.staleReason" />
    </div>
</template>

<style scoped>
/* It has nothing to press: what lies under it stays usable. */
.stale { pointer-events: none; box-shadow: var(--md-elevation-level-2); }
[data-profile="eink"] .stale, [data-theme="eink"] .stale { box-shadow: none; }
.toast-stack { position: fixed; z-index: var(--md-layer-sticky); right: var(--md-space-16); bottom: calc(max(var(--dock-bottom), var(--safe-area-bottom)) + var(--md-space-16)); width: min(var(--md-toast-width), calc(100% - var(--md-space-32))); display: flex; flex-direction: column; gap: var(--md-space-8); }
@media (max-width: 37.5rem) { .toast-stack { left: var(--md-space-8); right: var(--md-space-8); width: auto; } }
</style>
