<script setup lang="ts">
import {ref} from 'vue'
import type {OutboxKey, OutboxView} from '../protocol'
import OutboxDialog from './OutboxDialog.vue'
import Button from './ui/Button.vue'

type Row = OutboxView['rows'][number]
const key = (id: string, action: number | null = null, comment: number | null = null): OutboxKey => ['sample-dev', id, action, comment]
function row(id: string, title: string, options: Partial<Row> = {}): Row {
    return {key: key(id), text: title, role: 'proposal', kind: 'pr', title, target: 'example/project#42', state: 'pending', action_count: 1, has_children: false, depth: 1, marked: false, markable: true, expanded: false, ...options}
}
const reviewKey = key('review-42')
const pending: OutboxView = {
    title: 'Outbox', repo: 'example/project', container_count: 2, pending_count: 4, sent_count: 2, marked_count: 1, publish_count: 1,
    rows: [
        row('container', 'sample-dev', {role: 'container', kind: '', target: '', depth: 0, markable: false, has_children: true, expanded: true}),
        row('review-42', 'Review dashboard changes', {state_label: 'Partial', state: 'partial', action_count: 2, comment_count: 1, marked: true, has_children: true, expanded: true}),
        row('review-42', 'Review', {key: key('review-42', 0), role: 'action', kind: '', target: '', depth: 2, markable: false, has_children: true, expanded: true}),
        row('review-42', 'Review comment', {key: key('review-42', 0, 0), role: 'comment', kind: '', target: '', depth: 3, markable: false}),
        row('issue-12', 'Improve keyboard navigation', {kind: 'issue', target: 'example/project#12'}),
        row('failed-13', 'Update release notes', {kind: 'issue', target: 'example/project#13', state: 'failed', state_label: 'Failed'}),
    ],
    cursor: reviewKey, preview: ['Review dashboard changes', 'Attachments are checked before publication.'], raw: false, tab: 'outbox', busy: null, status: [],
    abilities: {delete: true, publish: true, create_pr: false}, question: null,
    structured_preview: {title: 'Review dashboard changes', kind: 'PR', target: 'example/project#42', proposal_id: 'review-42', source: 'sample-dev', action_count: 2, comment_count: 1, state: 'Partial', blocks: [
        {kind: 'review', label: 'Review', title: 'Changes requested', html: '<p>The layout looks good. Please check keyboard focus before merging.</p>', comments: [{label: 'Review comment', body: '<p>Keep focus visible when the dialog opens.</p>'}]},
        {kind: 'comment', label: 'Comment', title: '', html: '<p>Thanks for the update.</p>', comments: []},
    ]},
}
const sent: OutboxView = {...pending, tab: 'sent', cursor: key('sent-1'), marked_count: 0, publish_count: 0, structured_preview: null, rows: [
    row('sent-1', 'Published review', {sent: {timestamp: '2026-11-27T12:00:00Z', publisher: 'sample-dev', kind: 'PR', target: 'example/project#42', summary: 'Published review', withdrawn: 'Container destroyed or recreated', uncertain: false}}),
    row('sent-2', 'Uncertain issue comment', {sent: {timestamp: '2026-11-27T11:30:00Z', publisher: 'sample-old', kind: 'Issue', target: 'example/project#12', summary: 'Uncertain issue comment', withdrawn: null, uncertain: true}}),
]}
const open = ref(false)
const sample = ref<OutboxView>(pending)
const samplePreview = ref(false)
function show(state: 'pending' | 'sent' | 'preview') {
    sample.value = state === 'sent' ? sent : pending
    samplePreview.value = state === 'preview'
    open.value = true
}
</script>

<template>
    <div class="outbox-gallery">
        <Button v-for="state in (['pending', 'sent', 'preview'] as const)" :key="state" variant="tonal" @click="show(state)">Open Outbox {{ state }}</Button>
        <OutboxDialog v-model:open="open" name="sample" :sample="sample" :sample-preview="samplePreview" />
    </div>
</template>

<style scoped>
.outbox-gallery { display: flex; flex-wrap: wrap; gap: var(--md-space-8); }
</style>
