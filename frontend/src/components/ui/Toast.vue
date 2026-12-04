<script setup lang="ts">
import Button from './Button.vue'
import IconButton from './IconButton.vue'
import NotificationMark from './NotificationMark.vue'

defineProps<{label: string; kind: 'running' | 'done' | 'failed' | 'question' | 'info'; detail?: string; notification?: boolean}>()
defineEmits<{open: []; close: []}>()
</script>

<template>
    <div class="toast" :data-kind="kind">
        <NotificationMark v-if="kind !== 'info'" :kind="kind" />
        <div class="toast-text"><strong>{{ label }}</strong><span>{{ detail || (kind === 'running' ? 'Running…' : kind === 'done' ? 'Done' : kind === 'question' ? 'Waits for an answer' : 'Failed') }}</span></div>
        <Button v-if="kind !== 'info'" variant="text" @click="$emit('open')">{{ kind === 'question' && !notification ? 'Answer' : 'Open' }}</Button>
        <IconButton icon="close" label="Close notification" @click="$emit('close')" />
    </div>
</template>

<style scoped>
.toast { display: flex; align-items: center; gap: var(--md-space-8); padding: var(--md-space-8); background: var(--md-surface-container-highest); color: var(--md-on-surface); border: var(--md-toast-border) solid var(--md-outline); border-radius: var(--md-shape-small); box-shadow: var(--md-elevation-level-2); }
.toast[data-kind="failed"] { background: var(--md-error-container); color: var(--md-on-error-container); }
.toast[data-kind="question"] { background: var(--md-primary-container); color: var(--md-on-primary-container); }
.toast-text { flex: 1; min-width: 0; }
.toast-text strong, .toast-text span { display: block; overflow: hidden; text-overflow: ellipsis; }
.toast-text strong { white-space: nowrap; }
.toast-text span { font-size: var(--md-type-label-small-size); }
[data-profile="eink"] .toast, [data-theme="eink"] .toast { background: var(--md-surface); color: var(--md-on-surface); box-shadow: none; border-width: var(--md-toast-running-border); }
[data-profile="eink"] .toast[data-kind="question"], [data-theme="eink"] .toast[data-kind="question"] { border-width: var(--md-toast-question-border); }
[data-profile="eink"] .toast[data-kind="failed"], [data-theme="eink"] .toast[data-kind="failed"] { border-width: var(--md-toast-failed-border); border-style: double; }
</style>
