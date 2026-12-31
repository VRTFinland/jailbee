<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, ref, useId, watch} from 'vue'
import {useDashboard} from '../dashboard'
import {useMediaQuery} from '../composables/usePhoneWidth'
import type {OutboxKey, OutboxView} from '../protocol'
import Dialog from './ui/Dialog.vue'
import Button from './ui/Button.vue'
import IconButton from './ui/IconButton.vue'
import Icon from './ui/Icon.vue'
import OutboxKindChip from './ui/OutboxKindChip.vue'
import StatusChip from './ui/StatusChip.vue'
import TabStrip from './ui/TabStrip.vue'
import StaleNotice from './ui/StaleNotice.vue'
import Skeleton from './ui/Skeleton.vue'
import Spinner from './ui/Spinner.vue'
import Menu from './ui/Menu.vue'
import NotificationTime from './ui/NotificationTime.vue'
import type {MenuItem} from './ui/menuTree'
const props = defineProps<{name: string; sample?: OutboxView; samplePreview?: boolean; now?: number}>()
const open = defineModel<boolean>('open', {default: false})
const dashboard = useDashboard()
const view = ref<OutboxView | null>(null)
const error = ref<string | null>(null)
const preview = ref(false)
const size = ref<'normal' | 'maximized' | 'minimized'>('normal')
const tree = ref<HTMLElement>()
const navigationCursor = ref<OutboxKey | null>(null)
const highlighted = ref<OutboxKey[]>([])
const treeId = useId()
const footer = ref<HTMLElement>()
const confirmation = computed(() => view.value?.publish_confirmation)
const publishModes: MenuItem[] = [
    {value: 'publish', label: 'Publish', icon: 'upload'},
    {value: 'draft', label: 'Publish as draft review', icon: 'edit', description: 'Only you see it until you submit it on GitHub'},
]
const draftableSelection = computed(() => {
    const marked = view.value?.rows.filter(row => row.role === 'proposal' && row.marked) ?? []
    return !!view.value?.abilities.publish && marked.length > 0 && marked.length === view.value.publish_count && marked.every(row => row.draftable)
})
const proposalCount = computed(() => {
    const count = confirmation.value?.count ?? 0
    return `${count} ${count === 1 ? 'proposal' : 'proposals'}`
})
const draftTitle = computed(() => {
    const plan = confirmation.value
    if (plan?.count === 1 && plan.breakdown.some(([kind, count]) => kind === 'review' && count === 1)) return 'Publish 1 review as a draft?'
    return `Publish ${proposalCount.value} in draft review mode?`
})
const breakdown = computed(() => confirmation.value?.breakdown.map(([kind, count]) => {
    const label = count === 1 ? kind : kind === 'reply' ? 'replies' : `${kind}s`
    return `${count} ${label}`
}).join(', '))
watch(() => !!confirmation.value, async (visible, wasVisible) => {
    await nextTick()
    if (!open.value) return
    if (visible) footer.value?.querySelector<HTMLButtonElement>('[data-publish-cancel]')?.focus()
    else if (wasVisible && document.activeElement === document.body) tree.value?.focus()
})
const activeKey = computed(() => navigationCursor.value ?? view.value?.cursor)
const activeRowId = computed(() => {
    const index = view.value?.rows.findIndex(row => sameKey(row.key, activeKey.value)) ?? -1
    return index >= 0 ? `${treeId}-row-${index}` : undefined
})
const current = computed(() => view.value?.rows.find(row => sameKey(row.key, view.value?.cursor)))
const previewTime = computed(() => {
    const row = current.value
    if (!row) return null
    if (row.sent) return row.sent.timestamp
    const key = row.key
    return row.created_at ?? view.value?.rows.find(candidate => candidate.role === 'proposal' && candidate.key?.[0] === key?.[0] && candidate.key?.[1] === key?.[1])?.created_at
})
const canPublishPreview = computed(() => !!view.value?.cursor && ['proposal', 'action', 'comment'].includes(current.value?.role ?? '') && !!(view.value.abilities.publish || view.value.abilities.create_pr))
const publishLabel = computed(() => {
    const count = view.value?.publish_count ?? 0
    return count ? `Publish ${count} ${count === 1 ? 'proposal' : 'proposals'}` : 'Publish proposal'
})
// The phone list view (the rule below hides one pane) must not publish a row the user never opened.
// Must match the `@media (max-width: 699px)` rule in this file's style block.
const OUTBOX_PHONE_QUERY = '(max-width: 699px)'
const phoneLayout = useMediaQuery(OUTBOX_PHONE_QUERY)
/** Nothing is published or dropped while the state is only the last known one. */
const blocked = computed(() => !!dashboard?.mutationsBlocked && !props.sample)
const publishDisabled = computed(() => {
    const v = view.value
    if (!v || v.busy || blocked.value) return true
    if (v.publish_count) return false
    if (v.marked_count) return true  // marks, but none of them a publishable proposal
    return !canPublishPreview.value || (phoneLayout.value && !preview.value)
})
const showPublishHint = computed(() => publishDisabled.value && !view.value?.busy && !blocked.value)
const orderedQuestionChoices = computed(() => {
    const choices = view.value?.question?.choices ?? []
    const cancel = choices.filter(([, value]) => value === 'cancel' || value === 'no')
    const actions = choices.filter(([, value]) => value !== 'cancel' && value !== 'no')
    const primary = actions.find(([, value]) => value === 'yes' || value === 'publish') ?? actions.at(-1)
    return [...cancel, ...actions.filter(choice => choice !== primary), ...(primary ? [primary] : [])]
        .map(choice => [...choice, choice === primary] as const)
})
const tabs = computed(() => [
    {value: 'outbox', label: 'Pending', count: view.value?.pending_count ?? 0},
    {value: 'sent', label: 'Sent', count: view.value?.sent_count ?? 0},
])
let id = ''
let cancel = () => {}
let timer: ReturnType<typeof setInterval> | undefined
let pending = false
/** The read in flight is the silent background one, with no user request joined to it. */
let pendingBackground = false
/** The error shown came from a background read: the next background success clears it. */
let backgroundError = false
const refreshing = ref(false)
/** Intents that publish or drop something, or lead there (`web/outbox.py` RUN_INTENTS), and the answers that do not. */
const RUN_INTENTS = new Set(['publish', 'delete', 'delete-this', 'answer'])
const DECLINED = new Set(['cancel', 'no'])
const queued: {intent: string; key: OutboxKey | null; value?: string}[] = []
function sameKey(a: OutboxKey | null | undefined, b: OutboxKey | null | undefined) { return !!a && !!b && JSON.stringify(a) === JSON.stringify(b) }
function intent(intent = 'state', key: OutboxKey | null = null, value?: string, background = false) {
    // Asked here because a queued request comes through here too.
    if (blocked.value && RUN_INTENTS.has(intent) && !(intent === 'answer' && DECLINED.has(value ?? ''))) {
        dashboard?.reportActionNotice(dashboard.runRefusal() ?? 'Nothing was sent.')
        return
    }
    if (props.sample) {
        if (intent === 'preview' && key && view.value) view.value = {...view.value, cursor: key}
        return
    }
    if (!dashboard) return
    if (pending) {
        if (intent !== 'state' && intent !== 'refresh') queued.push({intent, key, value})
        // A Refresh click joins the read in flight: its reply is the fresh state.
        else if (intent === 'refresh' && !background) { refreshing.value = true; pendingBackground = false }
        return
    }
    pending = true
    pendingBackground = background
    if (intent === 'refresh' && !background) refreshing.value = true
    const dialogId = id
    cancel = dashboard.actionView('outbox', props.name, reply => {
        if (dialogId !== id || !open.value) return
        pending = false
        refreshing.value = false
        // A silent read never replaces an error a user's own request produced.
        if (!pendingBackground || reply.error || backgroundError) {
            error.value = reply.error
            backgroundError = pendingBackground && !!reply.error
        }
        if (!reply.error) {
            const previousTab = view.value?.tab
            view.value = reply.editor as unknown as OutboxView
            if (previousTab && previousTab !== view.value.tab) {
                preview.value = false
                highlighted.value = intent !== 'tab' && previousTab === 'outbox' && view.value.tab === 'sent' ? (view.value.published_keys ?? []) : []
                navigationCursor.value = view.value.cursor
                void nextTick(() => tree.value?.focus())
            }
            if (!queued.length) navigationCursor.value = view.value.cursor
        } else if (!queued.length) navigationCursor.value = view.value?.cursor ?? null
        const next = queued.shift()
        if (next) dispatchQueued(next)
    }, {dialog_id: id, intent, key, value})
}
function dispatchQueued(next: {intent: string; key: OutboxKey | null; value?: string}) { intent(next.intent, next.key, next.value) }
function show(key: OutboxKey) { preview.value = true; intent('preview', key, 'on') }
async function back() { preview.value = false; await nextTick(); tree.value?.focus() }
function changeTab(tab: string) { if (view.value?.tab !== tab) { preview.value = false; highlighted.value = []; intent('tab') } }
function treeKey(event: KeyboardEvent) {
    if (!view.value || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
    const target = event.target as HTMLElement
    if (target.closest('input, a') || (target !== event.currentTarget && !target.closest('.outbox-row-main, .outbox-caret'))) return
    // Native caret activation must toggle, never mark or preview another row.
    if (target.closest('.outbox-caret') && (event.key === ' ' || event.key === 'Enter')) return
    const rows = view.value.rows.filter(row => row.key)
    const focusedId = target.closest('[role="treeitem"]')?.id
    const focusedKey = focusedId ? view.value.rows.find((_, index) => `${treeId}-row-${index}` === focusedId)?.key : null
    const index = rows.findIndex(row => sameKey(row.key, focusedKey ?? activeKey.value))
    const row = rows[index]
    if (!row?.key) return
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        const next = rows[Math.max(0, Math.min(rows.length - 1, index + (event.key === 'ArrowDown' ? 1 : -1)))]
        if (next?.key) { navigationCursor.value = next.key; intent('preview', next.key, 'on') }
    } else {
        let action: string
        if (event.key === 'ArrowRight' && row.has_children) action = 'expand'
        else if (event.key === 'ArrowLeft') action = 'collapse'
        else if (event.key === ' ' && row.markable) action = 'mark'
        else if (event.key === 'Enter') action = 'preview'
        else return
        navigationCursor.value = row.key
        if (action === 'preview') show(row.key)
        else intent(action, row.key)
    }
    event.preventDefault()
    event.stopPropagation()
    if (event.key.startsWith('Arrow')) tree.value?.focus()
}
function closeSession() {
    cancel(); pending = false; pendingBackground = false; backgroundError = false; refreshing.value = false; queued.length = 0; navigationCursor.value = null; highlighted.value = []
    if (id && !props.sample) dashboard?.actionView('outbox', props.name, () => {}, {dialog_id: id, intent: 'close'})
    id = ''
}
watch(() => view.value?.cursor, async (cursor, previous) => {
    if (!sameKey(cursor, previous)) {
        await nextTick()
        tree.value?.querySelector('[data-current="true"]')?.scrollIntoView?.({block: 'nearest'})
    }
})
watch(open, value => {
    if (timer) clearInterval(timer)
    closeSession()
    if (value) {
        error.value = null
        id = crypto.randomUUID(); view.value = props.sample ?? null; preview.value = props.samplePreview ?? false
        highlighted.value = props.sample?.published_keys ?? []
        if (props.sample) return
        intent('refresh')
        let ticks = 0
        timer = setInterval(() => {
            ticks++
            if (view.value?.busy || view.value?.question) intent('state')
            else if (ticks % 15 === 0) intent('refresh', null, undefined, true)
        }, 2000)
    }
}, {immediate: true})
onBeforeUnmount(() => { if (timer) clearInterval(timer); closeSession() })
</script>
<template>
    <Dialog v-model:open="open" v-model:size="size" :title="view ? `Outbox · ${view.repo} · ${view.container_count} containers` : 'Outbox'" placement="dialog" maximizable fixed :data-action-surface="`outbox:${id}`" close-label="Close Outbox">
        <template #leading><IconButton v-if="preview" class="outbox-back" icon="back" label="Back to list" @click="back" /></template>
        <template #title><span class="outbox-title">Outbox <span v-if="view" class="outbox-crumb">· {{ view.repo }} · {{ view.container_count }} {{ view.container_count === 1 ? 'container' : 'containers' }}</span></span><span v-if="preview" class="outbox-phone-title">{{ view?.structured_preview?.title || current?.title || 'Preview' }}</span></template>
        <template #controls><IconButton icon="refresh" label="Refresh Outbox" :busy="refreshing" :disabled="!!view?.busy || refreshing" :aria-busy="refreshing" @click="intent('refresh')" /></template>
        <p v-if="error" role="alert">{{ error }}</p>
        <div v-else-if="!view" class="outbox-loading" role="status" aria-label="Reading the Outbox"><Skeleton v-for="n in 3" :key="n" /><Skeleton variant="text" /></div>
        <template v-else>
            <TabStrip class="outbox-tabs" :class="{'outbox-preview-tabs': preview}" :model-value="view.tab" label="Outbox tabs" :tabs="tabs" @update:model-value="changeTab" />
            <p v-if="preview" class="outbox-phone-preview-label">Preview</p>
            <p v-if="view.busy && !confirmation" role="status">{{ view.busy }}</p>
            <div class="outbox-content" :data-preview="preview">
                <section ref="tree" class="outbox-tree ui-focus-ring" role="tree" aria-label="Outbox tree" :aria-activedescendant="activeRowId" tabindex="0" @keydown="treeKey">
                    <p v-if="!view.rows.length" class="outbox-empty">{{ view.tab === 'sent' ? 'No sent records yet.' : 'Nothing pending in this Outbox.' }}</p>
                    <ul role="none">
                        <li v-for="(row, index) in view.rows" :id="`${treeId}-row-${index}`" :key="row.key ? JSON.stringify(row.key) : `${row.role}-${index}`" class="outbox-row" :role="row.key ? 'treeitem' : 'none'" :aria-level="row.key ? row.depth + 1 : undefined" :aria-selected="row.key ? sameKey(row.key, activeKey) : undefined" :aria-expanded="row.has_children ? row.expanded : undefined" :data-role="row.role" :data-depth="row.depth" :data-current="sameKey(row.key, activeKey)" :data-published="highlighted.some(key => sameKey(key, row.key))">
                            <template v-if="row.sent">
                                <button v-if="row.key" class="outbox-row-main outbox-sent ui-focus-ring" @click="show(row.key)">
                                    <span class="outbox-line"><span v-if="row.sent.withdrawn" :title="row.sent.withdrawn" aria-label="Container destroyed or recreated">† </span><span v-if="row.sent.uncertain" aria-label="Uncertain">? </span><NotificationTime :at="row.sent.timestamp" :now="now" relative-days /> · {{ row.sent.publisher }} · {{ row.sent.kind }} · <span class="outbox-target">{{ row.sent.target }}</span></span>
                                    <span class="outbox-line outbox-secondary">{{ row.sent.summary }}</span>
                                </button>
                                <a v-if="row.url" class="outbox-published ui-focus-ring" :href="row.url" target="_blank" rel="noopener noreferrer" >{{ row.link_label || 'Open published link ↗' }}</a>
                            </template>
                            <template v-else-if="row.role === 'header'"><span class="outbox-group">{{ row.title }}</span><StatusChip v-if="row.state" status="unknown" plain>{{ row.state }}</StatusChip></template>
                            <template v-else>
                                <button v-if="row.has_children && row.key" class="outbox-caret ui-focus-ring" :aria-label="`${row.expanded ? 'Collapse' : 'Expand'} ${row.title}`" :aria-expanded="row.expanded" @click="intent('toggle', row.key)">{{ row.expanded ? '▾' : '▸' }}</button><span v-else></span>
                                <label v-if="row.markable && row.key" class="outbox-check"><input class="ui-focus-ring" type="checkbox" :checked="row.marked" :aria-label="`Mark ${row.title}`" @change="intent('mark', row.key)"></label><span v-else></span>
                                <button v-if="row.key" class="outbox-row-main ui-focus-ring" :aria-label="[row.kind, row.target, row.title].filter(Boolean).join(' · ')" @click="show(row.key)">
                                    <span class="outbox-line"><OutboxKindChip v-if="row.role === 'proposal' && ['pr', 'issue'].includes(row.kind)" :kind="row.kind" /> <span class="outbox-target">{{ row.target }}</span></span>
                                    <span class="outbox-line outbox-secondary"><span class="outbox-phone-state">{{ row.state_label || row.state }} · </span>{{ row.title }}<template v-if="row.role === 'proposal'"> · {{ row.action_count }} {{ row.action_count === 1 ? 'action' : 'actions' }} <NotificationTime :at="row.created_at" :now="now" relative-days /></template></span>
                                </button><span v-else class="outbox-line">{{ row.title }}</span>
                                <span class="outbox-state">{{ row.state_label || row.state }}</span><Icon class="outbox-phone-chevron" name="forward" size="small" />
                            </template>
                        </li>
                    </ul>
                </section>
                <section class="outbox-preview" aria-label="Outbox preview">
                    <NotificationTime :at="previewTime" :now="now" relative-days />
                    <template v-if="view.structured_preview && !view.raw">
                        <h3>{{ view.structured_preview.title }}</h3>
                        <p class="outbox-meta">{{ view.structured_preview.kind.toUpperCase() }} · <span class="outbox-target">{{ view.structured_preview.target }}</span> · {{ view.structured_preview.state }}</p>
                        <p class="outbox-meta">{{ view.structured_preview.proposal_id }} · from {{ view.structured_preview.source }} · {{ view.structured_preview.action_count }} actions · {{ view.structured_preview.comment_count }} comments</p>
                        <section v-for="(block, index) in view.structured_preview.blocks" :key="index" class="outbox-block">
                            <strong>{{ block.label }}</strong>
                            <p class="outbox-meta">{{ block.state }}<template v-if="block.receipt"> · {{ block.receipt }}</template></p>
                            <p v-if="block.title && block.title !== view.structured_preview.title">{{ block.title }}</p>
                            <div v-if="block.html" class="outbox-markdown" v-html="block.html"></div>
                            <article v-for="(comment, commentIndex) in block.comments" :key="commentIndex" class="outbox-comment"><header class="outbox-target">{{ comment.label }}</header><div class="outbox-markdown" v-html="comment.body"></div></article>
                        </section>
                        <section v-if="view.structured_preview.attachments?.length || view.structured_preview.uploads?.length" class="outbox-block outbox-attachments">
                            <strong>Attachments</strong>
                            <p v-for="attachment in view.structured_preview.attachments" :key="attachment.id" class="outbox-meta">{{ attachment.id }} · {{ attachment.name }} · {{ attachment.content_type }} · {{ attachment.size }} bytes · SHA256 {{ attachment.sha256 }} · used by {{ attachment.uses.join(', ') }}</p>
                            <p v-for="upload in view.structured_preview.uploads" :key="upload.blob" class="outbox-meta">Upload {{ upload.blob }} to {{ upload.host }}/{{ upload.repository_id }} · {{ upload.state }} · {{ upload.url ?? '-' }}</p>
                        </section>
                    </template>
                    <pre v-else>{{ view.preview.join('\n') }}</pre>
                </section>
            </div>
            <p v-for="line in view.status" :key="line" role="status">{{ line }}</p>
            <StaleNotice v-if="dashboard?.staleReason" role="status" :reason="dashboard.staleReason" />
        </template>
        <template #actions>
            <div v-if="view?.tab === 'outbox'" ref="footer" class="outbox-footer" :data-preview="preview">
                <template v-if="confirmation">
                    <div class="outbox-confirmation" role="status" aria-atomic="true">
                        <Spinner v-if="confirmation.phase === 'planning'" />
                        <span v-if="confirmation.phase === 'planning'">{{ view.busy || 'Checking with GitHub…' }}</span>
                        <span v-else><strong v-if="confirmation.draft">{{ draftTitle }}</strong>
                            <strong v-else>Publish {{ proposalCount }} to GitHub?</strong><template v-if="breakdown"> — {{ breakdown }}</template>
                            <template v-if="confirmation.held_back"> · {{ confirmation.held_back }} {{ confirmation.held_back === 1 ? 'action stays' : 'actions stay' }} in the outbox.</template>
                            <template v-if="confirmation.draft_fallback"> · Draft review unavailable; this will publish normally.</template></span>
                    </div>
                    <Button data-publish-cancel variant="text" @click="intent('cancel')">Cancel</Button>
                    <Button variant="primary" :disabled="blocked || confirmation.phase !== 'confirm'" @click="intent('answer', null, confirmation.answer ?? 'publish')">Publish</Button>
                    <details v-if="confirmation.lines.length" class="outbox-plan" :open="confirmation.lines.some(line => line.startsWith('⚠'))">
                        <summary>Publication plan</summary>
                        <div class="outbox-question"><p v-for="(line, index) in confirmation.lines" :key="index">{{ line }}</p></div>
                    </details>
                </template>
                <template v-else>
                <Button v-if="view.abilities.delete" class="outbox-list-delete" variant="danger" :disabled="blocked || !!view.busy" @click="intent('delete')">Delete</Button>
                <Button v-if="view.abilities.delete && preview" class="outbox-phone-delete" variant="danger" :disabled="blocked || !!view.busy || !view.cursor" @click="intent('delete-this', view.cursor)">Delete</Button>
                <Button class="outbox-manifest" variant="text" @click="intent('raw')">{{ view.raw ? 'Preview' : 'Manifest' }}</Button>
                <span v-if="view.publish_count || !view.abilities.publish && !view.abilities.create_pr" class="outbox-marked">{{ view.marked_count }} marked</span>
                <div v-if="view.abilities.publish || view.abilities.create_pr" class="outbox-list-publish">
                    <span v-if="showPublishHint" class="outbox-publish-hint">Mark proposals to publish</span>
                    <Button variant="primary" :split="draftableSelection ? 'start' : undefined" :disabled="publishDisabled" @click="intent('publish', view.publish_count ? null : view.cursor)">{{ publishLabel }}</Button>
                    <Menu v-if="draftableSelection" label="Publish options" :items="publishModes" @select="mode => intent('publish', null, mode)">
                        <template #trigger><Button variant="primary" split="end" narrow :disabled="blocked || !!view.busy" aria-label="More publish options" icon="expand" /></template>
                    </Menu>
                </div>
                </template>
            </div>
        </template>
    </Dialog>
    <Dialog :open="!!view?.question && open" :title="view?.question?.title ?? 'Outbox question'" @update:open="!$event && intent('cancel')">
        <div class="outbox-question"><p v-for="(line, index) in view?.question?.lines" :key="index">{{ line }}</p></div>
        <StaleNotice v-if="dashboard?.staleReason" role="status" :reason="dashboard.staleReason" />
        <template #actions><Button v-for="[label, value, primary] in orderedQuestionChoices" :key="value" :disabled="blocked && !DECLINED.has(value)" :variant="primary ? 'primary' : 'text'" @click="intent('answer', null, value)">{{ label }}</Button></template>
    </Dialog>
</template>
<style scoped>
.outbox-loading { display: grid; gap: var(--md-space-8); padding: var(--md-space-16); }
.outbox-title { display: block; font-size: var(--md-type-title-medium-size); overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.outbox-crumb { color: var(--md-on-surface-variant); font-weight: var(--md-type-body-medium-weight); }
.outbox-content { display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 3fr); flex: 1; min-height: 0; overflow: hidden; }
.outbox-tree { border-right: 1px solid var(--md-outline-variant); }
.outbox-tree, .outbox-preview { min-width: 0; overflow: auto; }
.outbox-preview { padding: var(--md-space-16); background: var(--md-surface); }
.outbox-preview h3 { margin: 0 0 var(--md-space-4); font-size: var(--md-type-title-small-size); }
ul { list-style: none; padding: 0; margin: 0; }
.outbox-row { display: grid; grid-template-columns: var(--md-target-min) var(--md-target-min) minmax(0, 1fr) auto; align-items: center; gap: var(--md-space-4); padding: var(--md-space-4) var(--md-space-8); min-height: var(--md-target-min); }
.outbox-row[data-role="header"] { display: flex; padding: var(--md-space-12) var(--md-space-8) var(--md-space-4); font-weight: var(--md-type-emphasis-weight); color: var(--md-on-surface-variant); }
.outbox-row[data-depth="1"] { padding-left: var(--md-space-32); }
.outbox-row[data-depth="2"] { padding-left: calc(var(--md-space-32) + var(--md-space-24)); }
.outbox-row[data-current="true"] { background: color-mix(in srgb, var(--md-primary) 12%, transparent); }
.outbox-caret, .outbox-row-main { border: 0; background: transparent; color: inherit; font: inherit; cursor: pointer; }
.outbox-caret, .outbox-check, .outbox-published { min-width: var(--md-target-min); min-height: var(--md-target-min); display: inline-flex; align-items: center; justify-content: center; }
.outbox-check input { accent-color: var(--md-primary); cursor: pointer; }
.outbox-row-main { min-width: 0; min-height: var(--md-target-min); text-align: left; padding: 0; }
.outbox-sent { grid-column: 1 / 4; }
.outbox-row[data-published="true"] { border-left: var(--md-space-4) solid var(--md-primary); }
.outbox-row[data-published="true"] .outbox-published { border: 1px solid var(--md-primary); border-radius: var(--md-shape-small); }
.outbox-published { color: var(--md-primary); padding: 0 var(--md-space-8); text-decoration: none; }
.outbox-line { display: block; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.outbox-target, time { font-family: var(--md-font-mono); }
.outbox-secondary, .outbox-meta { color: var(--md-on-surface-variant); font-size: var(--md-type-body-small-size); }
.outbox-state { color: var(--md-on-surface-variant); font-size: var(--md-type-label-small-size); white-space: nowrap; }
.outbox-meta { margin: 0 0 var(--md-space-12); }
.outbox-block { border-left: 2px solid var(--md-outline-variant); padding-left: var(--md-space-12); margin: var(--md-space-16) 0; }
.outbox-comment { border: 1px solid var(--md-outline-variant); border-radius: var(--md-shape-small); padding: var(--md-space-8) var(--md-space-12); margin: var(--md-space-8) 0; background: var(--md-surface-container-low); }
.outbox-comment header { font-size: var(--md-type-label-medium-size); }
.outbox-markdown { overflow-wrap: anywhere; }
.outbox-markdown :deep(pre) { overflow: auto; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; font-family: var(--md-font-mono); font-size: var(--font-size-code, var(--md-type-body-medium-size)); }
.outbox-footer { display: flex; align-items: center; flex-wrap: wrap; gap: var(--md-space-8); width: 100%; }
.outbox-confirmation { display: flex; align-items: center; gap: var(--md-space-8); flex: 1 1 auto; }
.outbox-plan { flex-basis: 100%; }
.outbox-plan .outbox-question { max-height: min(var(--md-layout-answer-max), 20dvh); }
.outbox-list-publish { display: inline-flex; margin-left: auto; }
.outbox-publish-hint { align-self: center; margin-right: var(--md-space-8); color: var(--md-on-surface-variant); font-size: var(--md-type-label-medium-size); }
.outbox-marked { color: var(--md-on-surface-variant); font-size: var(--md-type-label-medium-size); }
.outbox-back, .outbox-phone-delete, .outbox-phone-title, .outbox-phone-preview-label, .outbox-phone-chevron, .outbox-phone-state { display: none; }
.outbox-question { max-height: var(--md-layout-answer-max); overflow: auto; }
.outbox-empty { padding: var(--md-space-16); color: var(--md-on-surface-variant); }
[data-theme="eink"] .outbox-row[data-current="true"], [data-profile="eink"] .outbox-row[data-current="true"] { background: var(--md-surface); outline: 2px solid var(--md-on-surface); outline-offset: -2px; }
[data-theme="eink"] .outbox-check input, [data-profile="eink"] .outbox-check input { accent-color: var(--md-on-surface); }
@media (max-width: 699px) {
    .outbox-confirmation { flex-basis: 100%; }
    .outbox-confirmation + button { margin-left: auto; }
    .outbox-content { grid-template-columns: minmax(0, 1fr); }
    .outbox-tree { border-right: 0; }
    .outbox-back, .outbox-phone-title, .outbox-phone-preview-label { display: block; }
    .outbox-phone-title { font-size: var(--md-type-title-small-size); overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
    .outbox-phone-state { display: inline; }
    .outbox-marked, .outbox-manifest { display: none; }
    .outbox-list-publish { margin-left: auto; }
    .outbox-back { display: inline-flex; }
    .outbox-phone-chevron { display: block; grid-column: 4; grid-row: 1; }
    .outbox-state { display: none; }
    .outbox-footer[data-preview="true"] .outbox-phone-delete { display: inline-flex; }
    .outbox-footer[data-preview="true"] .outbox-list-delete { display: none; }
    .outbox-footer[data-preview="true"] .outbox-manifest { display: inline-flex; }
    .outbox-footer[data-preview="true"] .outbox-marked { display: none; }
    .outbox-preview-tabs, .outbox-title:has(+ .outbox-phone-title) { display: none; }
    .outbox-content:not([data-preview="true"]) .outbox-preview, .outbox-content[data-preview="true"] .outbox-tree { display: none; }
}
</style>
