<script setup lang="ts">
import {useDashboard} from '../dashboard'
import Toast from './ui/Toast.vue'
const dashboard = useDashboard()
</script>

<template>
    <div v-if="dashboard?.state.toasts.length" class="toast-stack" aria-label="Action feedback">
        <Toast v-for="toast in dashboard.state.toasts" :key="toast.entryId" :label="toast.label" :kind="toast.kind"
            @open="dashboard.openToast(toast.entryId)" @close="dashboard.dismissToast(toast.entryId)" />
    </div>
</template>

<style scoped>
.toast-stack { position: fixed; z-index: var(--md-layer-sticky); right: var(--md-space-16); bottom: calc(var(--dock-bottom) + var(--md-space-16)); width: min(var(--md-toast-width), calc(100% - var(--md-space-32))); display: flex; flex-direction: column; gap: var(--md-space-8); }
@media (max-width: 37.5rem) { .toast-stack { left: var(--md-space-8); right: var(--md-space-8); width: auto; } }
</style>
