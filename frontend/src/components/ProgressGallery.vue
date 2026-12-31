<script setup lang="ts">
import {provide} from 'vue'
import {DASHBOARD, Dashboard} from '../dashboard'
import type {ActionEntry, CommandPrompt} from '../protocol'
import ActionLogDialog from './ActionLogDialog.vue'
import Button from './ui/Button.vue'
const props = defineProps<{entry: ActionEntry; label: string; entries?: ActionEntry[]; prompt?: CommandPrompt}>()
const dashboard = new Dashboard(() => ({start() {}, stop() {}, send() {}}))
dashboard.state.actionsDisabled = false
dashboard.state.connected = true
dashboard.state.actionEntries = props.entries ?? [props.entry]
provide(DASHBOARD, dashboard)
function open() {
    if (props.prompt) dashboard.openQuestion({entry_id: props.entry.entry_id, question_id: props.prompt.id, prompt: props.prompt, can_answer: true, reason: null, show_now: true})
    dashboard.state.expandedActions[props.entry.entry_id] = true
    dashboard.state.activeAction = props.entry.entry_id
}
</script>
<template>
    <Button variant="tonal" @click="open">{{ label }}</Button>
    <ActionLogDialog />
</template>
