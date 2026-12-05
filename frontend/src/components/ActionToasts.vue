<script setup lang="ts">
import {watch} from 'vue'
import {useDashboard} from '../dashboard'
import Toast from './ui/Toast.vue'
import {menuFeedback, menuFeedbackLabel} from '../menuFeedback'
import {useRouter} from 'vue-router'
import {defaultNotificationSettings, notificationTarget} from '../browserNotifications'
const dashboard = useDashboard()
const router = useRouter()
function allowedFeedback() {
    return (dashboard?.state.notificationSettings ?? defaultNotificationSettings()).toast_types.includes(menuFeedbackLabel.value === 'Action update' ? 'action_succeeded' : 'action_failed')
}
watch(menuFeedback, value => {
    if (value && !allowedFeedback()) menuFeedback.value = ''
}, {immediate: true, flush: 'sync'})
watch(() => dashboard?.state.notificationSettings?.toast_types, () => {
    if (menuFeedback.value && !allowedFeedback()) menuFeedback.value = ''
}, {deep: true, flush: 'sync'})
function open(entryId: number) {
    const notice = dashboard?.state.toasts.find(toast => toast.entryId === entryId)?.notice
    if (!notice) return dashboard?.openToast(entryId)
    dashboard?.dismissToast(entryId)
    void router.push(notificationTarget(notice, dashboard?.state.view))
}
</script>

<template>
    <div class="toast-stack" role="status" aria-live="polite" aria-label="Action feedback">
        <Toast v-if="menuFeedback && (dashboard?.state.notificationSettings ?? defaultNotificationSettings()).toast_types.includes(menuFeedbackLabel === 'Action update' ? 'action_succeeded' : 'action_failed')" expire kind="info" :label="menuFeedbackLabel" :detail="menuFeedback" @close="menuFeedback = ''" />
        <Toast v-for="toast in dashboard?.state.toasts" :key="toast.entryId" expire :label="toast.label" :kind="toast.kind" :detail="toast.notice?.body ?? undefined" :notification="!!toast.notice"
            @open="open(toast.entryId)" @close="dashboard?.dismissToast(toast.entryId)" />
    </div>
</template>

<style scoped>
.toast-stack { position: fixed; z-index: var(--md-layer-sticky); right: var(--md-space-16); bottom: calc(max(var(--dock-bottom), var(--safe-area-bottom)) + var(--md-space-16)); width: min(var(--md-toast-width), calc(100% - var(--md-space-32))); display: flex; flex-direction: column; gap: var(--md-space-8); }
@media (max-width: 37.5rem) { .toast-stack { left: var(--md-space-8); right: var(--md-space-8); width: auto; } }
</style>
