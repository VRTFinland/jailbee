<script setup lang="ts">
import {computed, provide, watch, onBeforeUnmount} from "vue"
import {useDashboard} from "../dashboard"
import {settings} from "../settings"
import StatusChip from "./ui/StatusChip.vue"
import Button from "./ui/Button.vue"
provide("titleBarIconStatus", computed(() => false))
const dashboard = useDashboard()
let timeout: ReturnType<typeof setTimeout> | undefined
watch(() => dashboard?.state.actionNotice, notice => {
    clearTimeout(timeout)
    if (notice) timeout = setTimeout(() => { if (dashboard) dashboard.state.actionNotice = null }, 5000)
})
onBeforeUnmount(() => clearTimeout(timeout))
const entries = computed(() => dashboard?.state.actionEntries ?? [])
const running = computed(() => entries.value.filter(entry => entry.state === 'running').length)
const attention = computed(() => entries.value.filter(entry => ['awaiting', 'failed', 'interrupted'].includes(entry.state)).length)
</script>
<template>
    <span v-if="dashboard && !dashboard.state.actionsDisabled" class="action-status">
        <Button aria-label="Open action queue" @click="dashboard.state.questionQueueOpen = true">
        <StatusChip :label="`${running} running · ${attention} need attention`" :aria-label="`Actions: ${running} running, ${attention} need attention`" :status="attention ? 'error' : 'running'" />
        </Button>
        <span v-if="dashboard.state.actionNotice && settings.displayProfile !== 'eink'" class="action-notice" role="status">{{ dashboard.state.actionNotice }}</span>
    </span>
</template>
<style scoped>
.action-status { display: inline-flex; align-items: center; gap: var(--md-space-8); }
.action-notice { position: fixed; bottom: var(--md-space-16); inset-inline: var(--md-space-16); padding: var(--md-space-12) var(--md-space-16); border-radius: var(--md-shape-medium); background: var(--md-primary-container); color: var(--md-on-primary-container); border: var(--md-hairline) solid var(--md-outline); z-index: var(--md-layer-raised); }
</style>
