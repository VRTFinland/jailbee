<script setup lang="ts">
import {computed, reactive, ref, watch} from 'vue'
import {settings} from '../settings'
import {useDashboard} from '../dashboard'
import Dialog from './ui/Dialog.vue'
import Button from './ui/Button.vue'
import QueueEntry from './ui/QueueEntry.vue'
import BulkProgressRows from './BulkProgressRows.vue'
import CommandQuestion from './ui/CommandQuestion.vue'
import Spinner from './ui/Spinner.vue'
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
const active = computed(() => entries.value.find(e => e.entry_id === dashboard?.state.activeAction))
const pending = computed(() => dashboard?.state.pendingProgress)
const batchEntries = computed(() => active.value?.batch_id == null ? [] : entries.value.filter(entry => entry.batch_id === active.value?.batch_id))
const batchFinished = computed(() => batchEntries.value.length ? batchEntries.value.every(entry => entry.finished) : !!active.value?.finished)
const selectedMember = ref<string | null>(null)
watch(() => active.value?.entry_id, () => {
    selectedMember.value = active.value?.member_progress ? null : active.value?.batch_members?.[0] ?? null
}, {immediate: true, flush: 'sync'})
function selectBatchEntry(id: number, member: string | null) {
    if (!dashboard) return
    dashboard.state.activeAction = id
    selectedMember.value = member
    dashboard.state.expandedActions[id] = true
}
const title = computed(() => {
    const entry = active.value
    if (!entry) return pending.value ? `${pending.value.label} ${pending.value.target}`.trim() : 'Command question'
    const titleEntry = batchEntries.value[0] ?? entry
    const targets = new Set([titleEntry.target, ...(titleEntry.batch_members ?? [])])
    const label = dashboard?.actionLabel(titleEntry.entry_id) ?? titleEntry.argv.filter(arg => !targets.has(arg) && !arg.startsWith('-')).slice(0, 2).join(' ')
    if (batchEntries.value.length) return `${label} · ${batchEntries.value.reduce((n, member) => n + (member.batch_members?.length || 1), 0)} containers`
    const target = containerName(dashboard?.state.view, entry.target, true)
    return label.includes(target) ? label : `${label} ${target}`.trim()
})
const displayActive = computed(() => {
    const entry = active.value
    if (!entry) return undefined
    const name = containerName(dashboard?.state.view, entry.target, true)
    return {...entry, target: name, argv: entry.argv.map(arg => arg === entry.target ? name : arg), output: displayedOutput.value}
})
const inlineQuestion = computed(() => dashboard?.state.activeQuestion ?? null)
// Keep the displayed retained output separate from live state, including while
// the drawer is closed. Reopening is not an implicit e-ink refresh.
const rendered = reactive<Record<number, string>>({})
const renderedMembers = reactive<Record<number, Record<string, string>>>({})
const liveOutput = computed(() => {
    const entry = active.value
    if (!entry) return ''
    if (selectedMember.value !== null && entry.member_progress) return entry.member_progress[selectedMember.value]?.output ?? ''
    return entry.output ?? ''
})
const displayedOutput = computed(() => {
    const entry = active.value
    if (!entry) return ''
    if (selectedMember.value !== null && entry.member_progress) return renderedMembers[entry.entry_id]?.[selectedMember.value] ?? ''
    return rendered[entry.entry_id] ?? ''
})
function refreshOutput() {
    const entry = active.value
    if (!entry) return
    if (selectedMember.value !== null && entry.member_progress) {
        ;(renderedMembers[entry.entry_id] ??= {})[selectedMember.value] = liveOutput.value
    } else rendered[entry.entry_id] = liveOutput.value
}
watch([entries, () => settings.displayProfile], () => {
    for (const entry of entries.value) {
        if (settings.displayProfile !== 'eink' || !(entry.entry_id in rendered)) rendered[entry.entry_id] = entry.output ?? ''
        const members = renderedMembers[entry.entry_id] ??= {}
        for (const [name, progress] of Object.entries(entry.member_progress ?? {})) {
            if (settings.displayProfile !== 'eink' || !(name in members)) members[name] = progress.output
        }
    }
    const ids = new Set(entries.value.map(e => e.entry_id))
    for (const id of Object.keys(rendered)) if (!ids.has(Number(id))) { delete rendered[Number(id)]; delete renderedMembers[Number(id)] }
}, {deep: true, immediate: true})
</script>
<template>
    <Dialog v-if="dashboard && !dashboard.state.actionsDisabled" :open="!!(active || inlineQuestion || pending)" :title="title" data-command-surface fixed maximizable v-model:size="logSize" :hide-maximize="!!pending && !active" :aria-label="title" :close-label="inlineQuestion ? 'Later question' : 'Close action output'"
        @update:open="open => { if (!open) dashboard?.backgroundAction() }">
        <QueueEntry v-if="active" :fill="!inlineQuestion" progress :asking="!!inlineQuestion" :entry="displayActive!" :origin-label="dashboard.actionOrigin(active)" v-model:expanded="dashboard.state.expandedActions[active.entry_id]"
            :new-output="settings.displayProfile === 'eink' && displayedOutput !== liveOutput" @refresh="refreshOutput">
            <template #before-output>
                <BulkProgressRows v-if="batchEntries.length && !inlineQuestion" :entries="batchEntries" :selected="active.entry_id" :selected-member="selectedMember" :label="name => containerName(dashboard?.state.view, name, true)" @select="selectBatchEntry" />
            </template>
        </QueueEntry>
        <CommandQuestion v-if="inlineQuestion" :key="`${inlineQuestion.entry_id}/${inlineQuestion.question_id}`" class="progress-question" :data-keys-guarded="dashboard.state.questionKeysGuarded || undefined" :prompt="inlineQuestion.prompt" :can-answer="inlineQuestion.can_answer" :reason="inlineQuestion.reason" :pending="dashboard.state.questionSending"
            @answer="value => dashboard?.answerQuestion('answer', value)" @cancel="dashboard.answerQuestion('cancel')" @later="dashboard.backgroundAction()" />
        <div v-else-if="!active || (!active.finished && !displayedOutput)" class="progress-waiting" role="status">
            <Spinner />{{ pending?.waiting ? 'Still waiting for the server…' : active ? 'Waiting for output…' : 'Waiting for command to start…' }}
        </div>
        <template v-if="!inlineQuestion" #actions><Button :variant="batchFinished ? 'primary' : 'text'" @click="dashboard.backgroundAction()">{{ batchFinished ? 'Close' : 'Continue in background' }}</Button></template>
    </Dialog>
</template>
<style scoped>
.progress-waiting { display: flex; align-items: center; gap: var(--md-space-8); color: var(--md-on-surface-variant); }
.progress-question { flex: 1 1 auto; min-height: 0; overflow: auto; align-content: start; margin-top: var(--md-space-12); }
</style>
