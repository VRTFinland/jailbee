<script setup lang="ts">
import {computed, onMounted, onBeforeUnmount, ref, watch} from 'vue'
import {useDashboard} from '../dashboard'
import Dialog from './ui/Dialog.vue'
import ActionLogDialog from './ActionLogDialog.vue'
import ActionAnnouncer from './ActionAnnouncer.vue'
import CommandQuestion from './ui/CommandQuestion.vue'
import PreparingAction from './ui/PreparingAction.vue'
const dashboard = useDashboard()
const questionKey = computed(() => {
    const question = dashboard?.state.activeQuestion
    return question && `${question.entry_id}/${question.question_id}`
})
const size = ref<'normal' | 'maximized' | 'minimized'>('normal')
watch(questionKey, () => { size.value = 'normal' })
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
        overlay: top ? 'other' as const : dashboard?.notificationListOpen ? 'queue' as const : 'none' as const}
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
    if (dashboard?.state.activeQuestion) dashboard.state.notificationMenuOpen = false
})
</script>
<template>
    <template v-if="dashboard && !dashboard.state.actionsDisabled">
        <ActionLogDialog />
        <ActionAnnouncer />
        <Dialog :open="!!dashboard.state.preparingAction || (!!dashboard.state.activeQuestion && dashboard.state.activeQuestion.entry_id !== dashboard.state.activeAction)" title="Command question" aria-label="Command question" data-command-surface :close-label="dashboard.state.preparingAction ? 'Cancel' : 'Later question'"
            :maximizable="!dashboard.state.preparingAction && !!questionKey" v-model:size="size"
            @update:open="open => { if (!open) { if (dashboard?.state.preparingAction) dashboard.cancelPreparing(); else dashboard?.answerQuestion('later') } }">
            <PreparingAction v-if="dashboard.state.preparingAction" :label="dashboard.state.preparingAction.label" :waiting="!!dashboard.state.preparingAction.waiting" @cancel="dashboard.cancelPreparing()" />
            <CommandQuestion v-else-if="dashboard.state.activeQuestion" :key="questionKey ?? undefined"
                :prompt="dashboard.state.activeQuestion.prompt" :can-answer="dashboard.state.activeQuestion.can_answer" :reason="dashboard.state.activeQuestion.reason"
                :pending="dashboard.state.questionSending" @answer="value => dashboard?.answerQuestion('answer', value)" @cancel="dashboard.answerQuestion('cancel')" @later="dashboard.answerQuestion('later')" />
        </Dialog>
    </template>
</template>

