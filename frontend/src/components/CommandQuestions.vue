<script setup lang="ts">
import {onMounted, onBeforeUnmount, watch} from 'vue'
import {useDashboard} from '../dashboard'
import Dialog from './ui/Dialog.vue'
import Button from './ui/Button.vue'
import CommandQuestion from './ui/CommandQuestion.vue'
const dashboard = useDashboard()
let observer: MutationObserver | undefined
let lastAttention = ''
function attention(event?: Event) {
    const target = event?.target instanceof Element ? event.target : null
    // Input within this action's own surface keeps follow-up attention.
    if (target?.closest('[data-command-surface]')) return
    const state = {interacted: !!event && event.type !== 'visibilitychange', suspended: document.hidden,
        on_top: true, overlay: document.querySelector('[role="dialog"]:not([data-command-surface]), [role="menu"]') ? 'other' as const : dashboard?.state.questionQueueOpen ? 'queue' as const : 'none' as const}
    const key = JSON.stringify(state)
    if (state.interacted || key !== lastAttention) dashboard?.questionAttention(state)
    lastAttention = key
}
onMounted(() => {
    document.addEventListener('pointerdown', attention, true)
    document.addEventListener('keydown', attention, true)
    document.addEventListener('input', attention, true)
    document.addEventListener('visibilitychange', attention)
    observer = new MutationObserver(() => attention())
    observer.observe(document.body, {childList: true, subtree: true})
    attention()
})
onBeforeUnmount(() => {
    observer?.disconnect()
    document.removeEventListener('pointerdown', attention, true)
    document.removeEventListener('keydown', attention, true)
    document.removeEventListener('input', attention, true)
    document.removeEventListener('visibilitychange', attention)
})
watch(() => dashboard?.state.activeQuestion, () => {
    if (dashboard?.state.activeQuestion) dashboard.state.questionQueueOpen = false
})
</script>
<template>
    <template v-if="dashboard && !dashboard.state.actionsDisabled">
        <Dialog v-model:open="dashboard.state.questionQueueOpen" title="Pending questions" placement="drawer" aria-label="Pending command questions" data-command-surface>
            <Button v-for="question in dashboard.state.commandQuestions" :key="`${question.entry_id}/${question.question_id}`"
                :aria-label="`Answer pending question: ${question.prompt.question}`" @click="dashboard.openQuestion(question)">{{ question.prompt.question }}</Button>
            <p v-if="!dashboard.state.commandQuestions.length">No pending questions.</p>
        </Dialog>
        <Dialog :open="!!dashboard.state.activeQuestion" title="Command question" aria-label="Command question" data-command-surface close-label="Later question"
            @update:open="open => { if (!open) dashboard?.answerQuestion('later') }">
            <CommandQuestion v-if="dashboard.state.activeQuestion" :key="`${dashboard.state.activeQuestion.entry_id}/${dashboard.state.activeQuestion.question_id}`"
                :prompt="dashboard.state.activeQuestion.prompt" :can-answer="dashboard.state.activeQuestion.can_answer" :reason="dashboard.state.activeQuestion.reason"
                :pending="dashboard.state.questionSending" @answer="value => dashboard?.answerQuestion('answer', value)" @cancel="dashboard.answerQuestion('cancel')" @later="dashboard.answerQuestion('later')" />
        </Dialog>
    </template>
</template>
