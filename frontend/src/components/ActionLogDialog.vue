<script setup lang="ts">
import {computed, reactive, ref, watch} from 'vue'
import {settings} from '../settings'
import {useDashboard} from '../dashboard'
import Dialog from './ui/Dialog.vue'
import Button from './ui/Button.vue'
import QueueEntry from './ui/QueueEntry.vue'
import BulkProgressRows from './BulkProgressRows.vue'
import CommandQuestion from './ui/CommandQuestion.vue'
import {dashboardNotificationRows} from '../actionNotifications'
import {containerName} from '../containerNames'
const dashboard = useDashboard()
const logSize = ref<'normal' | 'maximized' | 'minimized'>('normal')
try {
    if (localStorage.getItem('jailbee.actionLogSize') === 'maximized') logSize.value = 'maximized'
} catch { /* Storage is optional. */ }
watch(logSize, size => {
    try { localStorage.setItem('jailbee.actionLogSize', size) } catch { /* Storage is optional. */ }
})
const entries = computed(() => (dashboard?.state.actionEntries ?? []).filter(e => !dashboard?.state.pendingDismiss.includes(`entry:${e.entry_id}`)))
function dismissActive(entry_id: number) {
    if (!dashboard) return
    dashboard.state.activeAction = null
    // The menu row's X: an unread finished entry is archived, only an acknowledged one is deleted.
    const row = dashboardNotificationRows(dashboard.state).find(r => r.key === `entry:${entry_id}`)
    if (row) dashboard.dismissRow(row)
}
const active = computed(() => entries.value.find(e => e.entry_id === dashboard?.state.activeAction))
const pending = computed(() => dashboard?.state.pendingProgress)
const batchEntries = computed(() => active.value?.batch_id == null ? [] : entries.value.filter(entry => entry.batch_id === active.value?.batch_id))
const batchFinished = computed(() => batchEntries.value.length ? batchEntries.value.every(entry => entry.finished) : !!active.value?.finished)
function selectBatchEntry(id: number) {
    if (!dashboard) return
    dashboard.state.activeAction = id
    dashboard.state.expandedActions[id] = true
}
const title = computed(() => {
    const entry = active.value
    if (!entry) return pending.value ? `${pending.value.label} ${pending.value.target}`.trim() : 'Command question'
    const label = dashboard?.actionLabel(entry.entry_id) ?? entry.argv.filter(arg => arg !== entry.target).slice(0, 2).join(' ')
    const target = containerName(dashboard?.state.view, entry.target, true)
    return label.includes(target) ? label : `${label} ${target}`.trim()
})
const displayActive = computed(() => {
    const entry = active.value
    if (!entry) return undefined
    const name = containerName(dashboard?.state.view, entry.target, true)
    return {...entry, target: name, argv: entry.argv.map(arg => arg === entry.target ? name : arg), output: rendered[entry.entry_id]}
})
const inlineQuestion = computed(() => dashboard?.state.activeQuestion ?? null)
// Keep the displayed retained output separate from live state, including while
// the drawer is closed. Reopening is not an implicit e-ink refresh.
const rendered = reactive<Record<number, string>>({})
watch([entries, () => settings.displayProfile], () => {
    for (const entry of entries.value) {
        if (settings.displayProfile !== 'eink' || !(entry.entry_id in rendered)) rendered[entry.entry_id] = entry.output ?? ''
    }
    const ids = new Set(entries.value.map(e => e.entry_id))
    for (const id of Object.keys(rendered)) if (!ids.has(Number(id))) delete rendered[Number(id)]
}, {deep: true, immediate: true})
</script>
<template>
    <Dialog v-if="dashboard && !dashboard.state.actionsDisabled" :open="!!(active || inlineQuestion || pending)" :title="title" data-command-surface fixed maximizable v-model:size="logSize" :aria-label="title" :close-label="inlineQuestion ? 'Later question' : 'Close action output'"
        @update:open="open => { if (!open) dashboard?.backgroundAction() }">
        <BulkProgressRows v-if="active && batchEntries.length" :entries="batchEntries" :selected="active.entry_id" @select="selectBatchEntry" />
        <QueueEntry v-if="active" fill progress :asking="!!inlineQuestion" :entry="displayActive!" :origin-label="dashboard.actionOrigin(active)" v-model:expanded="dashboard.state.expandedActions[active.entry_id]"
            :new-output="settings.displayProfile === 'eink' && rendered[active.entry_id] !== (active.output ?? '')" @refresh="rendered[active.entry_id] = active.output ?? ''" @dismiss="dismissActive(active.entry_id)">
        </QueueEntry>
        <CommandQuestion v-if="inlineQuestion" :key="`${inlineQuestion.entry_id}/${inlineQuestion.question_id}`" :prompt="inlineQuestion.prompt" :can-answer="inlineQuestion.can_answer" :reason="inlineQuestion.reason" :pending="dashboard.state.questionSending"
            @answer="value => dashboard?.answerQuestion('answer', value)" @cancel="dashboard.answerQuestion('cancel')" @later="dashboard.backgroundAction()" />
        <p v-else-if="pending && !active" role="status">{{ pending.waiting ? 'Still waiting for the server…' : 'Waiting for command to start…' }}</p>
        <template v-if="!inlineQuestion" #actions><Button :variant="batchFinished ? 'primary' : 'text'" @click="dashboard.backgroundAction()">{{ batchFinished ? 'Close' : 'Continue in background' }}</Button></template>
    </Dialog>
</template>
