<script setup lang="ts">
import {computed, nextTick, ref, watch} from 'vue'
import type {ActionEntry} from '../../protocol'
import Button from './Button.vue'
import CommandOutput from './CommandOutput.vue'
import StatusChip, {type StatusName} from './StatusChip.vue'
import {isPinnedToBottom} from './pinToBottom'
const props = defineProps<{entry: ActionEntry; originLabel: string; question?: string; newOutput?: boolean; fill?: boolean; progress?: boolean; asking?: boolean}>()
const emit = defineEmits<{dismiss: []; answer: []; refresh: []}>()
const expanded = defineModel<boolean>('expanded', {default: false})
const output = ref<InstanceType<typeof CommandOutput>>()
const command = computed(() => props.progress ? `$ ${props.entry.display_command ?? ['jb', ...props.entry.argv].join(' ')}` : props.entry.argv.join(' '))
const text = computed(() => props.entry.output ?? '')
const status = computed<StatusName | 'unknown'>(() => ({running: 'running', awaiting: 'waiting', done: 'idle', failed: 'failed', interrupted: 'error', cancelled: 'unknown'} as const)[props.entry.state] ?? 'unknown')
// Output follows its newest line while the reader is at the bottom; scrolling up pauses
// that until they scroll back down (or collapse and expand it again).
let pinned = true
function followOutput() {
    const element = output.value?.$el as HTMLElement | undefined
    if (expanded.value && element && pinned) element.scrollTop = element.scrollHeight
}
function trackPin() {
    const element = output.value?.$el as HTMLElement | undefined
    if (expanded.value && element) pinned = isPinnedToBottom(element)
}
watch(expanded, () => { pinned = true })
watch([text, expanded], async () => {
    await nextTick()
    followOutput()
}, {immediate: true})
watch(output, (component, _previous, onCleanup) => {
    const element = component?.$el as HTMLElement | undefined
    if (!element) return
    element.addEventListener('scroll', trackPin, {passive: true})
    onCleanup(() => element.removeEventListener('scroll', trackPin))
    if (typeof ResizeObserver === 'undefined') return
    // Dialog placement and viewport changes can resize output after its first render.
    const observer = new ResizeObserver(followOutput)
    observer.observe(element)
    onCleanup(() => observer.disconnect())
}, {flush: 'post'})
</script>
<template>
    <article class="ui-queue-entry" :class="{'ui-queue-fill': fill && expanded, 'ui-queue-progress': progress}" :aria-label="command">
        <header><strong>{{ command }}</strong><StatusChip v-if="!progress" :status="status" :label="entry.state === 'awaiting' || question ? 'Waiting for answer' : entry.state" /></header>
        <slot name="before-output" />
        <p v-if="!progress" class="ui-queue-meta">{{ entry.target }} · From {{ originLabel }}</p>
        <p v-if="entry.error || entry.refused" class="ui-queue-error">{{ entry.error || entry.refused }}</p>
        <CommandOutput v-if="text && !asking" ref="output" :progress="progress" :text="text" :diff="entry.argv[0] === 'git' && entry.argv[1] === 'diff'" :collapsed="!expanded" :aria-label="`Output for ${command}`" :tabindex="expanded ? 0 : undefined" />
        <slot />
        <div class="ui-queue-controls">
            <Button v-if="question" variant="tonal" :aria-label="`Answer pending question: ${question}`" @click="emit('answer')">Answer</Button>
            <Button v-if="text && !progress" variant="text" :aria-label="`${expanded ? 'Collapse' : 'Show'} output for ${command}`" :aria-expanded="expanded" @click="expanded = !expanded">{{ expanded ? 'Collapse output' : 'Show output' }}</Button>
            <Button v-if="newOutput && !asking" variant="tonal" @click="emit('refresh')">New output - update</Button>
            <Button v-if="entry.finished && !progress" variant="text" :aria-label="`Dismiss ${command}`" @click="emit('dismiss')">Dismiss</Button>
        </div>
    </article>
</template>
<style scoped>
.ui-queue-entry { padding: var(--md-space-16); border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-medium); background: var(--md-surface-container-low); color: var(--md-on-surface); min-width: 0; }
header { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--md-space-8); }
strong { font-family: var(--md-font-mono); font-size: var(--md-type-body-medium-size); overflow-wrap: anywhere; }
.ui-queue-meta { color: var(--md-on-surface-variant); font-size: var(--md-type-body-small-size); margin: var(--md-space-8) 0; overflow-wrap: anywhere; }
.ui-queue-error { color: var(--md-error); overflow-wrap: anywhere; }
.ui-queue-controls { display: flex; flex-wrap: wrap; gap: var(--md-space-4); }
/* In a fixed-height dialog the output takes whatever height the rest of the entry leaves. */
.ui-queue-progress { padding: 0; border: 0; background: transparent; }
.ui-queue-fill { display: flex; flex-direction: column; flex: 1 1 auto; min-height: 0; overflow: auto; }
.ui-queue-fill > * { flex: none; }
.ui-queue-fill > :deep(.ui-command-output) { flex: 1 1 auto; min-height: 6rem; max-height: none; margin: var(--md-space-8) 0; }
</style>
