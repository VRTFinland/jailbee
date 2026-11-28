<script setup lang="ts">
import {computed, reactive, watch} from 'vue'
import {settings} from '../settings'
import {useDashboard} from '../dashboard'
import Dialog from './ui/Dialog.vue'
import Button from './ui/Button.vue'
import QueueEntry from './ui/QueueEntry.vue'
const dashboard = useDashboard()
const entries = computed(() => dashboard?.state.actionEntries ?? [])
const questions = computed(() => dashboard?.state.commandQuestions ?? [])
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
    <Dialog v-if="dashboard && !dashboard.state.actionsDisabled" v-model:open="dashboard.state.questionQueueOpen" title="Actions" placement="drawer" aria-label="Action queue" close-label="Close action queue" data-command-surface>
        <Button variant="text" :disabled="!entries.some(e => e.finished)" @click="dashboard.dismissActions()">Clear finished</Button>
        <div class="queue-entries">
            <QueueEntry v-for="entry in entries" :key="entry.entry_id" :entry="{...entry, output: rendered[entry.entry_id]}" :origin-label="dashboard.actionOrigin(entry)"
                :new-output="settings.displayProfile === 'eink' && rendered[entry.entry_id] !== (entry.output ?? '')" @refresh="rendered[entry.entry_id] = entry.output ?? ''"
                :question="questions.find(q => q.entry_id === entry.entry_id)?.prompt.question"
                @dismiss="dashboard.dismissActions(entry.entry_id)" @answer="dashboard.openQuestion(questions.find(q => q.entry_id === entry.entry_id)!)" />
            <Button v-for="question in questions.filter(q => !entries.some(e => e.entry_id === q.entry_id))" :key="question.entry_id"
                :aria-label="`Answer pending question: ${question.prompt.question}`" @click="dashboard.openQuestion(question)">{{ question.prompt.question }}</Button>
            <p v-if="!entries.length && !questions.length">No actions yet.</p>
        </div>
    </Dialog>
</template>
<style scoped>
.queue-entries { display: grid; gap: var(--md-space-12); margin-top: var(--md-space-12); }
</style>
