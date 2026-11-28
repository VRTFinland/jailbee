<script setup lang="ts">
import {computed, nextTick, ref, watch} from 'vue'
import type {ActionEntry} from '../../protocol'
import Button from './Button.vue'
import StatusChip, {type StatusName} from './StatusChip.vue'
const props = defineProps<{entry: ActionEntry; originLabel: string; question?: string; newOutput?: boolean}>()
const emit = defineEmits<{dismiss: []; answer: []; refresh: []}>()
const expanded = defineModel<boolean>('expanded', {default: false})
const output = ref<HTMLElement>()
const command = computed(() => props.entry.argv.join(' '))
const text = computed(() => props.entry.output ?? '')
const tail = computed(() => text.value.trimEnd().split('\n').slice(-3).join('\n'))
const status = computed<StatusName | 'unknown'>(() => ({running: 'running', awaiting: 'waiting', done: 'idle', failed: 'failed', interrupted: 'error'} as const)[props.entry.state] ?? 'unknown')
watch([text, expanded], async () => {
    if (!expanded.value) return
    await nextTick()
    if (output.value) output.value.scrollTop = output.value.scrollHeight
})
</script>
<template>
    <article class="ui-queue-entry" :aria-label="command">
        <header><strong>{{ command }}</strong><StatusChip :status="status" :label="question ? 'Needs answer' : entry.state" /></header>
        <p class="ui-queue-meta">{{ entry.target }} · From {{ originLabel }}</p>
        <p v-if="entry.error || entry.refused" class="ui-queue-error">{{ entry.error || entry.refused }}</p>
        <pre v-if="text" ref="output" :aria-label="`Output for ${command}`" :tabindex="expanded ? 0 : undefined">{{ expanded ? text : tail }}</pre>
        <div class="ui-queue-controls">
            <Button v-if="question" variant="tonal" :aria-label="`Answer pending question: ${question}`" @click="emit('answer')">Answer</Button>
            <Button v-if="text" variant="text" :aria-label="`${expanded ? 'Collapse' : 'Show'} output for ${command}`" :aria-expanded="expanded" @click="expanded = !expanded">{{ expanded ? 'Collapse output' : 'Show output' }}</Button>
            <Button v-if="newOutput" variant="tonal" @click="emit('refresh')">New output - update</Button>
            <Button v-if="entry.finished" variant="text" :aria-label="`Dismiss ${command}`" @click="emit('dismiss')">Dismiss</Button>
        </div>
    </article>
</template>
<style scoped>
.ui-queue-entry { padding: var(--md-space-16); border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-medium); background: var(--md-surface-container-low); color: var(--md-on-surface); min-width: 0; }
header { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--md-space-8); }
strong { font-family: var(--md-font-mono); font-size: var(--md-type-body-medium-size); overflow-wrap: anywhere; }
.ui-queue-meta { color: var(--md-on-surface-variant); font-size: var(--md-type-body-small-size); margin: var(--md-space-8) 0; overflow-wrap: anywhere; }
.ui-queue-error { color: var(--md-error); overflow-wrap: anywhere; }
pre { font-family: var(--md-font-mono); font-size: var(--md-type-body-small-size); line-height: var(--md-type-body-small-line-height); white-space: pre-wrap; overflow-wrap: anywhere; max-height: 40dvh; overflow: auto; background: var(--md-surface-container); padding: var(--md-space-8); border-radius: var(--md-shape-small); }
.ui-queue-controls { display: flex; flex-wrap: wrap; gap: var(--md-space-4); }
</style>
