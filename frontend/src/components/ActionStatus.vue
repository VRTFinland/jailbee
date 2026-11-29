<script setup lang="ts">
import {computed, provide, watch, onBeforeUnmount} from "vue"
import {useDashboard} from "../dashboard"
import {settings} from "../settings"
import IconButton from "./ui/IconButton.vue"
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
const questions = computed(() => dashboard?.state.commandQuestions ?? [])
// A pending question whose entry has not arrived yet still needs attention.
const attention = computed(() => entries.value.filter(entry => ['awaiting', 'failed', 'interrupted'].includes(entry.state)).length
    + questions.value.filter(question => !entries.value.some(entry => entry.entry_id === question.entry_id && entry.state === 'awaiting')).length)
// An empty queue takes no title-bar room: Quick settings > Notifications still opens it.
const visible = computed(() => !!dashboard && !dashboard.state.actionsDisabled && (entries.value.length > 0 || questions.value.length > 0))
const tone = computed(() => attention.value ? {icon: 'error', variant: 'error'} as const
    : running.value ? {icon: 'running', variant: 'tonal'} as const : {icon: 'success', variant: 'text'} as const)
const count = computed(() => attention.value || running.value)
const summary = computed(() => `Actions: ${running.value} running, ${attention.value} need attention`)
</script>
<template>
    <span v-if="visible" class="action-status">
        <IconButton :icon="tone.icon" :variant="tone.variant" label="Open action queue" @click="dashboard!.state.questionQueueOpen = true" />
        <span class="badge" role="img" :aria-label="summary" :data-hidden="count ? undefined : true">{{ count || '' }}</span>
    </span>
    <span v-if="dashboard && !dashboard.state.actionsDisabled && dashboard.state.actionNotice && settings.displayProfile !== 'eink'" class="action-notice" role="status">{{ dashboard.state.actionNotice }}</span>
</template>
<style scoped>
.action-status { position: relative; display: inline-flex; flex: none; }
.badge { position: absolute; top: 0; right: 0; min-width: var(--md-space-16); padding-inline: var(--md-space-4); box-sizing: border-box; text-align: center; border-radius: var(--md-shape-full); background: var(--md-primary); color: var(--md-on-primary); font-size: var(--md-type-label-small-size); pointer-events: none; }
.badge[data-hidden] { width: 0; min-width: 0; padding: 0; overflow: hidden; }
.action-notice { position: fixed; bottom: var(--md-space-16); inset-inline: var(--md-space-16); padding: var(--md-space-12) var(--md-space-16); border-radius: var(--md-shape-medium); background: var(--md-primary-container); color: var(--md-on-primary-container); border: var(--md-hairline) solid var(--md-outline); z-index: var(--md-layer-raised); }
</style>
