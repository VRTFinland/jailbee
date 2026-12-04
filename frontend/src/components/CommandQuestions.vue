<script setup lang="ts">
import {onMounted, onBeforeUnmount, watch} from 'vue'
import {useDashboard} from '../dashboard'
import Dialog from './ui/Dialog.vue'
import ActionQueue from './ActionQueue.vue'
import ActionAnnouncer from './ActionAnnouncer.vue'
import CommandQuestion from './ui/CommandQuestion.vue'
import Spinner from './ui/Spinner.vue'
import Button from './ui/Button.vue'
const dashboard = useDashboard()
let observer: MutationObserver | undefined
let lastAttention = ''
function attention(event?: Event) {
    const target = event?.target instanceof Element ? event.target : null
    // Input within this action's own surface keeps follow-up attention.
    if (target?.closest('[data-command-surface]')) return
    const surfaces = document.querySelectorAll<HTMLElement>('[role="dialog"]:not([data-command-surface]), [role="menu"]')
    const top = surfaces.item(surfaces.length - 1)
    const state = {interacted: !!event && event.type !== 'visibilitychange', suspended: document.hidden,
        on_top: true, top_surface: top?.closest<HTMLElement>('[data-action-surface]')?.dataset.actionSurface ?? (top ? 'other' : 'dashboard'),
        overlay: top ? 'other' as const : dashboard?.state.questionQueueOpen ? 'queue' as const : 'none' as const}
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
        <ActionQueue />
        <ActionAnnouncer />
        <Dialog :open="!!dashboard.state.preparingAction || (!!dashboard.state.activeQuestion && dashboard.state.activeQuestion.entry_id !== dashboard.state.activeAction)" title="Command question" aria-label="Command question" data-command-surface close-label="Later question"
            @update:open="open => { if (!open) { if (dashboard?.state.preparingAction) dashboard.cancelPreparing(); else dashboard?.answerQuestion('later') } }">
            <div v-if="dashboard.state.preparingAction" class="preparing" role="status"><Spinner /><span>Preparing {{ dashboard.state.preparingAction.label }}…</span><Button @click="dashboard.cancelPreparing()">Cancel</Button></div>
            <CommandQuestion v-else-if="dashboard.state.activeQuestion" :key="`${dashboard.state.activeQuestion.entry_id}/${dashboard.state.activeQuestion.question_id}`"
                :prompt="dashboard.state.activeQuestion.prompt" :can-answer="dashboard.state.activeQuestion.can_answer" :reason="dashboard.state.activeQuestion.reason"
                :pending="dashboard.state.questionSending" @answer="value => dashboard?.answerQuestion('answer', value)" @cancel="dashboard.answerQuestion('cancel')" @later="dashboard.answerQuestion('later')" />
        </Dialog>
    </template>
</template>

<style scoped>
.preparing { display: flex; flex-direction: column; align-items: center; gap: var(--md-space-16); padding: var(--md-space-32); color: var(--md-on-surface-variant); }
</style>
