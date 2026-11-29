<script setup lang="ts">
import {computed, reactive, watch} from 'vue'
import {settings} from '../settings'
import {useDashboard} from '../dashboard'
import Dialog from './ui/Dialog.vue'
import Button from './ui/Button.vue'
import IconButton from './ui/IconButton.vue'
import Icon from './ui/Icon.vue'
import ListRow from './ui/ListRow.vue'
import FilterChips from './ui/FilterChips.vue'
import type {IconName} from './ui/material-symbols/paths'
import {filterRows, notificationRows, notificationSummary, type NotificationFilter, type NotificationKind} from '../actionNotifications'
import QueueEntry from './ui/QueueEntry.vue'
import CommandQuestion from './ui/CommandQuestion.vue'
const dashboard = useDashboard()
const entries = computed(() => dashboard?.state.actionEntries ?? [])
const questions = computed(() => dashboard?.state.commandQuestions ?? [])
// The notification sheet: one row per queue entry or question, filtered by
// chip; a row's action answers its question or opens its log in the output
// dialog below (expanded, with Dismiss).
const rows = computed(() => notificationRows(entries.value, questions.value, dashboard?.state.actionNotice ?? null))
const shown = computed(() => filterRows(rows.value, dashboard?.state.notificationFilter ?? 'all'))
const chips = computed<{value: NotificationFilter; label: string; count?: number}[]>(() => {
    const summary = notificationSummary(rows.value)
    return [{value: 'all', label: 'All'}, {value: 'running', label: 'Running', count: summary.running},
        {value: 'questions', label: 'Questions', count: summary.questions}, {value: 'failed', label: 'Failed', count: summary.failed}]
})
const MARKS: Record<Exclude<NotificationKind, 'running'>, {icon: IconName; label: string}> = {
    question: {icon: 'help', label: 'question'}, failed: {icon: 'error', label: 'failed'}, done: {icon: 'success', label: 'finished'},
}
function showLog(entry_id: number) {
    if (!dashboard) return
    dashboard.state.expandedActions[entry_id] = true
    dashboard.state.activeAction = entry_id
    dashboard.state.questionQueueOpen = false
}
function clearFinished() {
    if (!dashboard) return
    dashboard.state.actionNotice = null
    dashboard.dismissActions()
}
const active = computed(() => entries.value.find(e => e.entry_id === dashboard?.state.activeAction))
const inlineQuestion = computed(() => dashboard?.state.activeQuestion?.entry_id === active.value?.entry_id ? dashboard?.state.activeQuestion : null)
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
    <Dialog v-if="dashboard && !dashboard.state.actionsDisabled" v-model:open="dashboard.state.questionQueueOpen" title="Notifications" placement="drawer" aria-label="Notifications" close-label="Close notifications" data-command-surface>
        <div class="notification-tools">
            <FilterChips v-model="dashboard.state.notificationFilter" label="Filter notifications" :options="chips" />
            <IconButton icon="delete-sweep" label="Clear finished" :disabled="!rows.some(row => row.entry?.finished || row.key === 'refusal')" @click="clearFinished" />
        </div>
        <ul v-if="shown.length" class="notification-rows">
            <ListRow v-for="row in shown" :key="row.key" class="notification-row" :title="row.title" :secondary="row.detail" :data-kind="row.kind">
                <template #leading><span v-if="row.kind === 'running'" class="notification-spinner" role="img" aria-label="running" /><Icon v-else :name="MARKS[row.kind].icon" size="small" role="img" :aria-label="MARKS[row.kind].label" :class="`notification-mark-${row.kind}`" /></template>
                <template #trailing>
                    <Button v-if="row.question" variant="text" :aria-label="`Answer pending question: ${row.question.prompt.question}`" @click="dashboard.openQuestion(row.question)">Answer</Button>
                    <Button v-if="row.entry && (row.question ? row.entry.output : row.entry.output || !row.entry.finished || row.kind === 'failed')" variant="text" :aria-label="`Log for ${row.entry.argv.join(' ')}`" @click="showLog(row.entry.entry_id)">Log</Button>
                    <Button v-else-if="row.entry?.finished && !row.question" variant="text" :aria-label="`Dismiss ${row.title}`" @click="dashboard.dismissActions(row.entry.entry_id)">Dismiss</Button>
                    <Button v-if="row.key === 'refusal'" variant="text" :aria-label="`Dismiss ${row.title}`" @click="dashboard.state.actionNotice = null">Dismiss</Button>
                </template>
            </ListRow>
        </ul>
        <p v-else class="notification-empty">{{ rows.length ? 'Nothing here.' : 'No notifications.' }}</p>
    </Dialog>
    <Dialog v-if="dashboard && !dashboard.state.actionsDisabled" :open="!!active && (!dashboard.state.activeQuestion || !!inlineQuestion)" :title="active?.argv.join(' ') ?? 'Action output'" aria-label="Action output" data-command-surface close-label="Close action output"
        @update:open="open => { if (!open) dashboard?.backgroundAction() }">
        <QueueEntry v-if="active" :entry="{...active, output: rendered[active.entry_id]}" :origin-label="dashboard.actionOrigin(active)" v-model:expanded="dashboard.state.expandedActions[active.entry_id]"
            :new-output="settings.displayProfile === 'eink' && rendered[active.entry_id] !== (active.output ?? '')" @refresh="rendered[active.entry_id] = active.output ?? ''" @dismiss="dashboard.dismissActions(active.entry_id)">
            <CommandQuestion v-if="inlineQuestion" :key="`${inlineQuestion.entry_id}/${inlineQuestion.question_id}`" :prompt="inlineQuestion.prompt" :can-answer="inlineQuestion.can_answer" :reason="inlineQuestion.reason" :pending="dashboard.state.questionSending"
                @answer="value => dashboard?.answerQuestion('answer', value)" @cancel="dashboard.answerQuestion('cancel')" @later="dashboard.backgroundAction()" />
        </QueueEntry>
        <template #actions><Button @click="dashboard.backgroundAction()">Continue in background</Button></template>
    </Dialog>
</template>
<style scoped>
.notification-tools { display: flex; align-items: center; justify-content: space-between; gap: var(--md-space-8); }
.notification-rows { margin: var(--md-space-12) 0 0; padding: 0; list-style: none; }
.notification-mark-question { color: var(--md-primary); }
.notification-mark-failed { color: var(--md-error); }
.notification-mark-done { color: var(--md-indicator-load-ok); }
.notification-spinner { display: block; box-sizing: border-box; width: var(--md-icon-small); height: var(--md-icon-small); border: var(--md-focus-ring-width) solid var(--md-outline-variant); border-top-color: var(--md-primary); border-radius: var(--md-shape-full); animation: notification-spin calc(var(--md-motion-duration) * 7) linear infinite; }
@keyframes notification-spin { to { transform: rotate(1turn); } }
[data-profile="eink"] .notification-spinner { border-style: dashed; border-color: var(--md-on-surface); }
.notification-empty { color: var(--md-on-surface-variant); }
</style>
