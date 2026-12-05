<script setup lang="ts">
import {computed, nextTick, reactive, ref, watch} from 'vue'
import {useRouter} from 'vue-router'
import {settings} from '../settings'
import {useDashboard} from '../dashboard'
import {useClock} from '../composables/useClock'
import Dialog from './ui/Dialog.vue'
import NotificationArchive from './NotificationArchive.vue'
import Button from './ui/Button.vue'
import NotificationRowControls from './NotificationRowControls.vue'
import type {MenuItem} from './ui/Menu.vue'
import {actionMenuEntries} from './ui/menuTree'
import NotificationMark from './ui/NotificationMark.vue'
import NotificationTime from './ui/NotificationTime.vue'
import ListRow from './ui/ListRow.vue'
import FilterChips from './ui/FilterChips.vue'
import {archiveNotification, dashboardNotificationRows, filterRows, notificationSummary, menuActions, dismissable, seenKey, sweepable, sweepPlan, type NotificationFilter, type RowAction, type NotificationKind, type NotificationRow} from '../actionNotifications'
import QueueEntry from './ui/QueueEntry.vue'
import {containerName} from '../containerNames'
import CommandQuestion from './ui/CommandQuestion.vue'
import {notificationTarget} from '../browserNotifications'
import type {UserNotification} from '../protocol'
const dashboard = useDashboard()
const router = useRouter()
const now = useClock()
const logSize = ref<'normal' | 'maximized' | 'minimized'>('normal')
try {
    if (localStorage.getItem('jailbee.actionLogSize') === 'maximized') logSize.value = 'maximized'
} catch { /* Storage is optional. */ }
watch(logSize, size => {
    try { localStorage.setItem('jailbee.actionLogSize', size) } catch { /* Storage is optional. */ }
})
const entries = computed(() => (dashboard?.state.actionEntries ?? []).filter(e => !dashboard?.state.pendingDismiss.includes(`entry:${e.entry_id}`)))
// The notification sheet: one row per queue entry, question or unresolved
// notice, filtered by chip; a row's action answers its question, opens its log
// in the output dialog below (expanded, with Dismiss) or opens a notice's item.
// The same rows drive the menu button and the tab count.
const rows = computed(() => dashboard ? dashboardNotificationRows(dashboard.state) : [])
const archiveOpen = ref(false)
const archive = computed(() => rows.value.filter(archiveNotification))
const live = computed(() => filterRows(rows.value.filter(row => !archiveNotification(row)), dashboard?.state.notificationFilter ?? 'all'))
const showArchive = computed(() => (dashboard?.state.notificationFilter ?? 'all') === 'all' && archive.value.length > 0)
const groups = computed(() => [{archive: false, rows: live.value}, ...(showArchive.value ? [{archive: true, rows: archive.value}] : [])])
const shown = computed(() => [...live.value, ...(showArchive.value && archiveOpen.value ? archive.value : [])])
watch(() => dashboard?.state.questionQueueOpen, open => { if (!open) archiveOpen.value = false })
const chips = computed<{value: NotificationFilter; label: string; count?: number}[]>(() => {
    const summary = notificationSummary(rows.value)
    return [{value: 'all', label: 'All'}, {value: 'running', label: 'Running', count: summary.running},
        {value: 'questions', label: 'Questions', count: summary.questions}, {value: 'failed', label: 'Failed', count: summary.failed}]
})
const MARK_LABELS: Record<NotificationKind, string> = {running: 'running', question: 'question', waiting: 'waiting', failed: 'failed', done: 'finished', cancelled: 'cancelled', message: 'message'}
// What the open sheet shows is read: the menu button's dot ignores it. Rows
// the filter hides stay unread.
watch([shown, () => dashboard?.state.questionQueueOpen], () => {
    if (!dashboard?.state.questionQueueOpen) return
    const seen = new Set(dashboard.state.seenNotifications)
    const fresh = shown.value.map(seenKey).filter(key => !seen.has(key))
    if (fresh.length) dashboard.state.seenNotifications = [...seen, ...fresh]
}, {immediate: true})
// Opened from the menu, the sheet has no trigger of its own: closing it
// returns focus to the menu (⋮) button unless another surface took it.
watch(() => dashboard?.state.questionQueueOpen, async (open, wasOpen) => {
    if (open || !wasOpen) return
    await new Promise(resolve => setTimeout(resolve, 0))
    await nextTick()
    const focused = document.activeElement
    if (focused && focused !== document.body && focused.isConnected) return
    if (document.querySelector('[role="dialog"], [role="menu"]')) return
    document.querySelector<HTMLElement>('button.quick-trigger')?.focus({preventScroll: true})
})
function showLog(entry_id: number) {
    if (!dashboard) return
    dashboard.state.expandedActions[entry_id] = true
    dashboard.state.activeAction = entry_id
    dashboard.state.questionQueueOpen = false
}
function openNotice(notice: UserNotification) {
    if (!dashboard) return
    dashboard.state.questionQueueOpen = false
    void router.push(notificationTarget(notice, dashboard.state.view))
}
function dismissActive(entry_id: number) {
    if (!dashboard) return
    dashboard.state.activeAction = null
    dashboard.dismissActions(entry_id)
}
function dismiss(entry_id: number | undefined, notice?: UserNotification) {
    if (!dashboard) return
    if (notice) dashboard.resolveNotification(notice.key)
    else if (entry_id === undefined) dashboard.state.actionNotice = null
    else dashboard.dismissActions(entry_id)
}
const ACTION_ITEMS: Record<Exclude<RowAction, 'dismiss'>, Pick<MenuItem, 'label' | 'icon'>> = {
    answer: {label: 'Answer', icon: 'chat'}, log: {label: 'Show log', icon: 'article'}, open: {label: 'Open', icon: 'open-in-new'},
    stop: {label: 'Stop', icon: 'stopped'},
}
const menuItems = (row: NotificationRow): MenuItem[] => row.job ? actionMenuEntries(row.job.items) as MenuItem[]
    : menuActions(row).map(action => ({value: action, ...ACTION_ITEMS[action], ...(action === 'stop' ? {variant: 'danger' as const} : {})}))
const primaryAction = (row: NotificationRow): 'answer' | 'open' | undefined => row.question ? 'answer'
    : row.notice?.session && row.notice.agent && row.notice.prefix ? 'open' : undefined
function primaryLabel(row: NotificationRow): string | undefined {
    const action = primaryAction(row)
    return action ? `${ACTION_ITEMS[action].label}: ${row.title}` : undefined
}
function runAction(row: NotificationRow, action: string) {
    if (!dashboard) return
    // A job row's items are its container menu's own: run through the same request, so its
    // confirmation and the remote policy are the menu's.
    if (row.job) {
        dashboard.runMenuItem(action)
        return
    }
    if (action === 'answer' && row.question) dashboard.openQuestion(row.question)
    else if (action === 'log' && row.entry) showLog(row.entry.entry_id)
    else if (action === 'open' && row.notice) openNotice(row.notice)
    else if (action === 'stop' && row.entry) stopping.value = {entry_id: row.entry.entry_id, title: row.title}
}
// Stop interrupts a running command (SIGINT), so it asks first; nothing is sent until confirmed.
const stopping = ref<{entry_id: number; title: string} | null>(null)
function confirmStop() {
    const target = stopping.value
    stopping.value = null
    if (target) dashboard?.stopAction(target.entry_id)
}
async function clearArchive() {
    if (!dashboard) return
    const dialog = document.activeElement?.closest('[role="dialog"]')
    const plan = sweepPlan(archive.value)
    // The existing batch hides rows optimistically and retains refusal details.
    dashboard.clearFinished(plan.entryIds, plan.noticeKeys, plan.jobTargets)
    await nextTick()
    const heading = dialog?.querySelector<HTMLElement>('.ui-dialog-title')
    if (heading) {
        heading.tabIndex = -1
        heading.focus()
    }
}
const active = computed(() => entries.value.find(e => e.entry_id === dashboard?.state.activeAction))
const displayActive = computed(() => {
    const entry = active.value
    if (!entry) return undefined
    const name = containerName(dashboard?.state.view, entry.target, true)
    return {...entry, target: name, argv: entry.argv.map(arg => arg === entry.target ? name : arg), output: rendered[entry.entry_id]}
})
const inlineQuestion = computed(() => dashboard?.state.activeQuestion?.entry_id === active.value?.entry_id ? dashboard?.state.activeQuestion : null)
// Keep the displayed retained output separate from live state, including while
// the drawer is closed. Reopening is not an implicit e-ink refresh.
const rendered = reactive<Record<number, string>>({})
watch([entries, () => settings.displayProfile], () => {
    for (const entry of entries.value) {
        if (settings.displayProfile !== 'eink' || !(entry.entry_id in rendered)) rendered[entry.entry_id] = entry.output ?? ''
    }
    const ids = new Set(entries.value.map(e => e.entry_id))
    for (const id of Object.keys(rendered)) if (!ids.has(Number(id))) delete rendered[Number(id)]
}, {deep: true, immediate: true})
</script>
<template>
    <Dialog v-if="dashboard" v-model:open="dashboard.state.questionQueueOpen" title="Notifications" placement="drawer" aria-label="Notifications" close-label="Close notifications" data-command-surface>
        <div class="notification-tools">
            <FilterChips v-model="dashboard.state.notificationFilter" label="Filter notifications" :options="chips" />
            <span v-if="dashboard.state.clearingFinished" role="status">Clearing…</span>
        </div>
        <component v-for="group in groups" :is="group.archive ? NotificationArchive : 'section'" :key="String(group.archive)"
            v-bind="group.archive ? {count: archive.length, open: archiveOpen, busy: dashboard.state.clearingFinished, clearDisabled: !archive.some(sweepable)} : {}"
            @update:open="archiveOpen = $event" @clear="clearArchive">
        <ul v-if="group.rows.length" class="notification-rows">
            <ListRow v-for="row in group.rows" :key="row.key" class="notification-row" compact clamp-secondary :title="row.title" :secondary="row.detail" :data-kind="row.kind"
                :action="!!primaryAction(row)" :link-label="primaryLabel(row)" @activate="runAction(row, primaryAction(row)!)">
                <template #leading><NotificationMark :kind="row.kind === 'message' ? 'done' : row.kind" :label="MARK_LABELS[row.kind]" /></template>
                <template #trailing>
                    <NotificationTime :at="row.notice?.created_at ?? row.entry?.timestamp" :now="now" />
                    <NotificationRowControls :title="row.title" :items="menuItems(row)" :dismissable="dismissable(row)"
                        @select="value => runAction(row, value)" @dismiss="dismiss(row.entry?.entry_id, row.notice)" />
                </template>
            </ListRow>
        </ul>
        </component>
        <p v-if="!live.length && !showArchive" class="notification-empty">{{ rows.length ? 'Nothing here.' : 'No notifications.' }}</p>
    </Dialog>
    <Dialog v-if="dashboard" :open="stopping !== null" title="Stop this command?" :description="stopping?.title" aria-label="Confirm stop" close-label="Close confirmation"
        @update:open="open => { if (!open) stopping = null }">
        <p>Stopping interrupts <strong>{{ stopping?.title }}</strong> while it runs.</p>
        <template #actions>
            <Button variant="text" data-action="cancel-stop" @click="stopping = null">Keep running</Button>
            <Button variant="danger" data-action="confirm-stop" @click="confirmStop">Stop</Button>
        </template>
    </Dialog>
    <Dialog v-if="dashboard && !dashboard.state.actionsDisabled" :open="!!active && (!dashboard.state.activeQuestion || !!inlineQuestion)" :title="active?.argv.join(' ') ?? 'Action output'" aria-label="Action output" data-command-surface fixed maximizable v-model:size="logSize" close-label="Close action output"
        @update:open="open => { if (!open) dashboard?.backgroundAction() }">
        <QueueEntry v-if="active" fill :entry="displayActive!":origin-label="dashboard.actionOrigin(active)" v-model:expanded="dashboard.state.expandedActions[active.entry_id]"
            :new-output="settings.displayProfile === 'eink' && rendered[active.entry_id] !== (active.output ?? '')" @refresh="rendered[active.entry_id] = active.output ?? ''" @dismiss="dismissActive(active.entry_id)">
            <CommandQuestion v-if="inlineQuestion" :key="`${inlineQuestion.entry_id}/${inlineQuestion.question_id}`" :prompt="inlineQuestion.prompt" :can-answer="inlineQuestion.can_answer" :reason="inlineQuestion.reason" :pending="dashboard.state.questionSending"
                @answer="value => dashboard?.answerQuestion('answer', value)" @cancel="dashboard.answerQuestion('cancel')" @later="dashboard.backgroundAction()" />
        </QueueEntry>
        <template #actions><Button @click="dashboard.backgroundAction()">{{ active?.finished ? 'Close' : 'Continue in background' }}</Button></template>
    </Dialog>
</template>
<style scoped>
.notification-tools { display: flex; align-items: center; justify-content: space-between; gap: var(--md-space-8); }
.notification-rows { margin: var(--md-space-12) 0 0; padding: 0; list-style: none; }
.notification-empty { color: var(--md-on-surface-variant); }
</style>
