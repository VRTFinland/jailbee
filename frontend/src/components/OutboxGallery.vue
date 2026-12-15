<script setup lang="ts">
import {ref} from 'vue'
import type {OutboxKey, OutboxView} from '../protocol'
import OutboxDialog from './OutboxDialog.vue'
import Button from './ui/Button.vue'

type Row = OutboxView['rows'][number]
const key = (id: string, action: number | null = null, comment: number | null = null): OutboxKey => ['sample-dev', id, action, comment]
function row(id: string, title: string, options: Partial<Row> = {}): Row {
    return {key: key(id), text: title, role: 'proposal', kind: 'pr', title, target: 'example/project#42', state: 'pending', action_count: 1, has_children: false, depth: 0, marked: false, markable: true, expanded: false, ...options}
}
const reviewKey = key('review-42')
const pending: OutboxView = {
    title: 'Outbox', repo: 'example/project', container_count: 2, pending_count: 4, sent_count: 2, marked_count: 1, publish_count: 1,
    rows: [
        row('container', 'sample-dev', {key: null, role: 'header', kind: '', target: '', state: 'running', depth: 0, markable: false}),
        row('review-42', 'Review dashboard changes', {created_at: '2026-11-27T12:00:00Z', state_label: 'applied 1/2', state: 'partial', action_count: 2, comment_count: 1, marked: true, draftable: true, has_children: true, expanded: true}),
        row('review-42', 'review · 1 comment', {key: key('review-42', 0), role: 'action', kind: 'review', target: '42', depth: 1, marked: true, has_children: true, expanded: true}),
        row('review-42', 'Keep focus visible', {key: key('review-42', 0, 0), role: 'comment', kind: 'comment', target: 'frontend/src/components/ui/Dialog.vue:42', depth: 2, marked: true}),
        row('issue-12', 'Improve keyboard navigation', {kind: 'issue', target: 'example/project#12'}),
        row('failed-13', 'Update release notes', {kind: 'issue', target: 'example/project#13', state: 'failed'}),
        row('uncertain-14', 'Check publication outcome', {kind: 'issue', target: 'example/project#14', state: 'uncertain'}),
    ],
    cursor: reviewKey, preview: ['Review dashboard changes', 'Attachments are checked before publication.'], raw: false, tab: 'outbox', busy: null, status: [],
    abilities: {delete: true, publish: true, create_pr: false}, question: null,
    structured_preview: {title: 'Review dashboard changes', kind: 'PR', target: 'example/project#42', proposal_id: 'review-42', source: 'sample-dev', action_count: 2, comment_count: 1, state: 'Partial', blocks: [
        {kind: 'review', label: 'Review', title: 'Changes requested', html: '<p>The layout looks good. Please check keyboard focus before merging.</p>', comments: [{label: 'frontend/src/components/ui/Dialog.vue:42', body: '<p>Keep focus visible when the dialog opens.</p>'}], state: 'sent', receipt: 'review 4711'},
        {kind: 'comment', label: 'Comment', title: '', html: '<p>Thanks for the update.</p>', comments: [], state: 'pending', receipt: null},
    ], attachments: [{id: 'focus-ring', name: 'focus-ring.png', content_type: 'image/png', size: 2048, sha256: '9f2c4e', uses: ['action 1 comment 0 line 42']}], uploads: []},
}
const sent: OutboxView = {...pending, tab: 'sent', cursor: key('sent-1'), published_keys: [key('sent-1')], marked_count: 0, publish_count: 0, structured_preview: null, rows: [
    row('sent-1', 'Published review', {role: 'sent', markable: false, url: 'https://github.com/example/project/pull/42', link_label: 'Review on PR #42 ↗', sent: {timestamp: '2026-11-27T12:00:00Z', publisher: 'user', kind: 'review/review', target: 'example/project#42', summary: 'Published review', withdrawn: 'Container destroyed or recreated', uncertain: false}}),
    row('sent-2', 'Uncertain issue comment', {role: 'sent', markable: false, sent: {timestamp: '2026-11-27T11:30:00Z', publisher: 'orchestrator', kind: 'issue/comment', target: 'example/project#12', summary: 'Uncertain issue comment', withdrawn: null, uncertain: true}}),
]}
const planning: OutboxView = {...pending, publish_confirmation: {phase: 'planning', count: 3, breakdown: [], lines: []}}
const confirm: OutboxView = {...pending, publish_confirmation: {phase: 'confirm', count: 3, breakdown: [['review', 1], ['new issue', 2]], lines: ['Review and issue publication plan']}}
const samples = {pending, sent, preview: pending, planning, confirm}
const open = ref(false)
const sample = ref<OutboxView>(pending)
const samplePreview = ref(false)
function show(state: keyof typeof samples) {
    sample.value = samples[state]
    samplePreview.value = state === 'preview'
    open.value = true
}
</script>

<template>
    <div class="outbox-gallery">
        <Button v-for="(_, state) in samples" :key="state" variant="tonal" @click="show(state)">Open Outbox {{ state }}</Button>
        <OutboxDialog v-model:open="open" name="sample" :sample="sample" :sample-preview="samplePreview" :now="1796313600000" />
    </div>
</template>

<style scoped>
.outbox-gallery { display: flex; flex-wrap: wrap; gap: var(--md-space-8); }
</style>
