<script setup lang="ts">
import {onBeforeUnmount, ref, watch} from 'vue'
import {useDashboard} from '../dashboard'
import type {OutboxKey, OutboxView} from '../protocol'
import Dialog from './ui/Dialog.vue'
import Button from './ui/Button.vue'
import ListRow from './ui/ListRow.vue'
import IconButton from './ui/IconButton.vue'
import Spinner from './ui/Spinner.vue'
const props = defineProps<{name: string}>()
const open = defineModel<boolean>('open', {default: false})
const dashboard = useDashboard()
const view = ref<OutboxView | null>(null)
const error = ref<string | null>(null)
const preview = ref(false)
const size = ref<'normal' | 'maximized' | 'minimized'>('normal')
let id = ''
let cancel = () => {}
let timer: ReturnType<typeof setInterval> | undefined
let pending = false
const queued: {intent: string; key: OutboxKey | null; value?: string}[] = []
function intent(intent = 'state', key: OutboxKey | null = null, value?: string) {
    if (!dashboard) return
    if (pending) {
        if (intent !== 'state' && intent !== 'refresh') queued.push({intent, key, value})
        return
    }
    pending = true
    cancel = dashboard.actionView('outbox', props.name, reply => {
        pending = false
        error.value = reply.error
        if (!reply.error) view.value = reply.editor as unknown as OutboxView
        const next = queued.shift()
        if (next) dispatchQueued(next)
    }, {dialog_id: id, intent, key, value})
}
function dispatchQueued(next: {intent: string; key: OutboxKey | null; value?: string}) { intent(next.intent, next.key, next.value) }
function show(key: OutboxKey) { preview.value = true; intent('preview', key, 'on') }
watch(open, value => {
    if (timer) clearInterval(timer)
    cancel(); pending = false; queued.length = 0
    if (value) {
        id = crypto.randomUUID(); view.value = null; preview.value = false
        intent('refresh')
        let ticks = 0
        timer = setInterval(() => {
            ticks++
            if (view.value?.busy || view.value?.question) intent('state')
            else if (ticks % 15 === 0) intent('refresh')
        }, 2000)
    } else if (id) intent('close')
})
onBeforeUnmount(() => { if (timer) clearInterval(timer); cancel(); if (id) dashboard?.actionView('outbox', props.name, () => {}, {dialog_id: id, intent: 'close'}) })
</script>
<template>
    <Dialog v-model:open="open" v-model:size="size" :title="`Outbox — ${name}`" placement="sheet" maximizable fixed :data-action-surface="`outbox:${id}`" close-label="Close Outbox">
        <p v-if="error" role="alert">{{ error }}</p>
        <p v-else-if="!view" role="status">Reading the Outbox…</p>
        <template v-else>
            <div class="outbox-tabs">
                <Button :variant="view.tab === 'outbox' ? 'tonal' : 'text'" @click="view.tab !== 'outbox' && intent('tab')">Pending</Button>
                <Button :variant="view.tab === 'sent' ? 'tonal' : 'text'" @click="view.tab !== 'sent' && intent('tab')">Sent</Button>
                <Spinner v-if="view.busy" :label="view.busy" />
                <Button variant="text" :disabled="!!view.busy" @click="intent('refresh')">Refresh</Button>
            </div>
            <p v-if="view.busy" role="status">{{ view.busy }}</p>
            <div class="outbox-content" :data-preview="preview">
                <section class="outbox-tree" aria-label="Outbox tree">
                    <p v-if="!view.rows.length">Nothing in this Outbox.</p>
                    <ul>
                        <ListRow v-for="(row, index) in view.rows" :key="JSON.stringify(row.key) ?? index" :title="row.text" :action="!!row.key" :link-label="row.text" :data-depth="row.depth" :data-current="JSON.stringify(row.key) === JSON.stringify(view.cursor)" wrap @activate="row.key && show(row.key)">
                            <template #trailing>
                                <IconButton v-if="row.key && ['proposal', 'action'].includes(row.role)" :icon="row.expanded ? 'collapse-content' : 'expand'" :label="`${row.expanded ? 'Collapse' : 'Expand'} ${row.text}`" @click="intent('toggle', row.key)" />
                                <Button v-if="row.markable && row.key" variant="text" :aria-pressed="row.marked" :aria-label="`Mark ${row.text}`" @click="intent('mark', row.key)">{{ row.marked ? 'Marked' : 'Mark' }}</Button>
                                <a v-if="row.url" :href="row.url" target="_blank" rel="noopener noreferrer">Open published URL</a>
                            </template>
                        </ListRow>
                    </ul>
                </section>
                <section class="outbox-preview" aria-label="Outbox preview">
                    <Button class="outbox-back" variant="text" @click="preview = false">Back to list</Button>
                    <div v-if="view.preview_html" class="prose" v-html="view.preview_html" />
                    <pre v-else>{{ view.preview.join('\n') }}</pre>
                </section>
            </div>
            <p v-for="line in view.status" :key="line" role="status">{{ line }}</p>
        </template>
        <template #actions>
            <template v-if="view?.tab === 'outbox'">
                <Button variant="text" @click="intent('raw')">{{ view.raw ? 'Preview' : 'Manifest' }}</Button>
                <Button v-if="view.abilities.delete" variant="danger" :disabled="!!view.busy" @click="intent('delete')">Delete</Button>
                <Button v-if="view.abilities.publish || view.abilities.create_pr" variant="primary" :disabled="!!view.busy" @click="intent('publish')">Publish</Button>
            </template>
        </template>
    </Dialog>
    <Dialog :open="!!view?.question && open" :title="view?.question?.title ?? 'Outbox question'" @update:open="!$event && intent('cancel')">
        <div class="outbox-question"><p v-for="(line, index) in view?.question?.lines" :key="index">{{ line }}</p></div>
        <template #actions><Button v-for="[label, value] in view?.question?.choices" :key="value" :variant="value === 'cancel' || value === 'no' ? 'text' : 'primary'" @click="intent('answer', null, value)">{{ label }}</Button></template>
    </Dialog>
</template>
<style scoped>
.outbox-tabs { display: flex; align-items: center; gap: var(--md-space-8); }
.outbox-content { display: grid; grid-template-columns: 1fr 1fr; gap: var(--md-space-16); min-height: 0; overflow: auto; }
.outbox-tree, .outbox-preview { min-width: 0; overflow: auto; }
ul { list-style: none; padding: 0; margin: 0; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; font-family: var(--md-font-mono); font-size: var(--code-font-size, var(--md-type-body-medium-size)); }
.outbox-back { display: none; }
.outbox-question { max-height: var(--md-layout-answer-max); overflow: auto; }
@media (max-width: 699px) {
    .outbox-content { grid-template-columns: 1fr; }
    .outbox-back { display: inline-flex; }
    .outbox-content:not([data-preview="true"]) .outbox-preview, .outbox-content[data-preview="true"] .outbox-tree { display: none; }
}
</style>
