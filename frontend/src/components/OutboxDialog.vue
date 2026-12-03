<script setup lang="ts">
import {onBeforeUnmount, ref, watch} from 'vue'
import {useDashboard} from '../dashboard'
import type {OutboxKey, OutboxView} from '../protocol'
import Dialog from './ui/Dialog.vue'
import Button from './ui/Button.vue'
import OutboxKindChip from './ui/OutboxKindChip.vue'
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
                        <li v-for="(row, index) in view.rows" :key="JSON.stringify(row.key) ?? index" class="outbox-row" :data-depth="row.depth" :data-current="!!row.key && JSON.stringify(row.key) === JSON.stringify(view.cursor)">
                            <template v-if="row.sent">
                                <button v-if="row.key" class="outbox-row-main outbox-sent" @click="show(row.key)">
                                    <span><time :datetime="row.sent.timestamp">{{ row.sent.timestamp }}</time> · {{ row.sent.publisher }} · {{ row.sent.kind }} · <span class="outbox-target">{{ row.sent.target }}</span> <span v-if="row.sent.withdrawn" :title="row.sent.withdrawn" aria-label="Container destroyed or recreated">†</span><span v-if="row.sent.uncertain" aria-label="Uncertain">?</span></span>
                                    <span class="outbox-line">{{ row.sent.summary }}</span>
                                </button>
                                <a v-if="row.url" :href="row.url" target="_blank" rel="noopener noreferrer" aria-label="Open published URL">↗</a>
                            </template>
                            <template v-else>
                            <button v-if="row.has_children && row.key" class="outbox-caret" :aria-label="`${row.expanded ? 'Collapse' : 'Expand'} ${row.title}`" :aria-expanded="row.expanded" @click="intent('toggle', row.key)">{{ row.expanded ? '▾' : '▸' }}</button><span v-else></span>
                            <input v-if="row.markable && row.key" type="checkbox" :checked="row.marked" :aria-label="`Mark ${row.title}`" @change="intent('mark', row.key)"><span v-else></span>
                            <button v-if="row.key" class="outbox-row-main" @click="show(row.key)"><span class="outbox-line"><OutboxKindChip v-if="row.role === 'proposal' && ['pr', 'issue'].includes(row.kind)" :kind="row.kind" /> <span class="outbox-target">{{ row.target }}</span></span><span class="outbox-line">{{ row.title }}</span></button><span v-else class="outbox-line">{{ row.title }}</span>
                            <span class="outbox-state">{{ row.state }}</span>
                            </template>
                        </li>
                    </ul>
                </section>
                <section class="outbox-preview" aria-label="Outbox preview">
                    <Button class="outbox-back" variant="text" @click="preview = false">Back to list</Button>
                    <template v-if="view.structured_preview && !view.raw">
                        <h2>{{ view.structured_preview.title }}</h2>
                        <p>{{ view.structured_preview.kind }} · {{ view.structured_preview.target }} · {{ view.structured_preview.state }}</p>
                        <p>{{ view.structured_preview.proposal_id }} · from {{ view.structured_preview.source }} · {{ view.structured_preview.action_count }} actions · {{ view.structured_preview.comment_count }} comments</p>
                        <section v-for="(block, index) in view.structured_preview.blocks" :key="index">
                            <strong>{{ block.label }}</strong>
                            <p v-if="block.title && block.title !== view.structured_preview.title">{{ block.title }}</p>
                            <div v-if="block.html" v-html="block.html"></div>
                            <article v-for="(comment, commentIndex) in block.comments" :key="commentIndex" class="outbox-comment">
                                <strong>{{ comment.label }}</strong>
                                <div v-html="comment.body"></div>
                            </article>
                        </section>
                        <details><summary>Full details and attachment safety information</summary><pre>{{ view.preview.join('\n') }}</pre></details>
                    </template>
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
.outbox-row { display: grid; grid-template-columns: var(--md-space-24) var(--md-space-24) minmax(0, 1fr) auto; align-items: center; gap: var(--md-space-4); padding: var(--md-space-4) var(--md-space-8); min-height: var(--md-target-min); }
.outbox-row[data-depth="1"] { padding-left: var(--md-space-32); }
.outbox-row[data-depth="2"] { padding-left: calc(var(--md-space-32) + var(--md-space-24)); }
.outbox-row[data-current="true"] { background: var(--md-primary-container); color: var(--md-on-primary-container); }
.outbox-caret, .outbox-row-main { border: 0; background: transparent; color: inherit; font: inherit; cursor: pointer; }
.outbox-row-main { min-width: 0; text-align: left; padding: 0; }
.outbox-sent { grid-column: 1 / 4; }
.outbox-line { display: block; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.outbox-target { font-family: var(--md-font-mono); }
.outbox-state { color: var(--md-on-surface-variant); font-size: var(--md-type-label-small-size); }

pre { white-space: pre-wrap; overflow-wrap: anywhere; font-family: var(--md-font-mono); font-size: var(--code-font-size, var(--md-type-body-medium-size)); }
.outbox-comment { border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-small); padding: var(--md-space-12); margin: var(--md-space-8) 0; }
.outbox-back { display: none; }
.outbox-question { max-height: var(--md-layout-answer-max); overflow: auto; }
@media (max-width: 699px) {
    .outbox-content { grid-template-columns: 1fr; }
    .outbox-back { display: inline-flex; }
    .outbox-content:not([data-preview="true"]) .outbox-preview, .outbox-content[data-preview="true"] .outbox-tree { display: none; }
}
</style>
