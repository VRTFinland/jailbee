<script setup lang="ts">
// The notifications of the quick-settings menu (#239): the "Notifications" heading
// with Dismiss all stays put while the grouped rows (Needs you, Running, Recent) and
// the Archive disclosure scroll beneath it. Each row ends in Stop and its X whenever
// they apply, with its one other action as an icon button or several in a ⋮ menu;
// clicking the row performs its primary action. The rows are the same ones the menu
// button, the tab count and the toasts read.
import {computed, nextTick, ref, watch} from 'vue'
import {useRouter} from 'vue-router'
import {useDashboard} from '../dashboard'
import {useClock} from '../composables/useClock'
import Dialog from './ui/Dialog.vue'
import Button from './ui/Button.vue'
import IconButton from './ui/IconButton.vue'
import MenuRow from './ui/MenuRow.vue'
import ListRow from './ui/ListRow.vue'
import NotificationMark from './ui/NotificationMark.vue'
import NotificationTime from './ui/NotificationTime.vue'
import NotificationArchive from './NotificationArchive.vue'
import NotificationRowControls from './NotificationRowControls.vue'
import type {MenuItem} from './ui/Menu.vue'
import {dashboardNotificationRows, dismissAllPlan, notificationGroups, rowControls, rowDismissal, seenKey, sweepable, sweepPlan,
    type NotificationGroups, type NotificationKind, type NotificationRow, type RowAction} from '../actionNotifications'
import {notificationTarget} from '../browserNotifications'

const dashboard = useDashboard()
const router = useRouter()
const now = useClock()

const rows = computed(() => dashboard ? dashboardNotificationRows(dashboard.state) : [])
const groups = computed(() => notificationGroups(rows.value))
const GROUPS: {key: Exclude<keyof NotificationGroups, 'archive'>; label: string}[] = [
    {key: 'needs', label: 'Needs you'}, {key: 'running', label: 'Running'}, {key: 'recent', label: 'Recent'},
]
const shownGroups = computed(() => GROUPS.map(group => ({...group, rows: groups.value[group.key]})).filter(group => group.rows.length))
const archive = computed(() => groups.value.archive)
const archiveOpen = ref(false)
const plan = computed(() => dismissAllPlan(rows.value))
const open = computed(() => !!dashboard?.state.notificationMenuOpen)
watch(open, value => { if (!value) archiveOpen.value = false })

// What the open menu shows is read: the menu button's dot ignores it. A closed archive stays unread.
const shown = computed(() => [...groups.value.needs, ...groups.value.running, ...groups.value.recent, ...(archiveOpen.value ? archive.value : [])])
watch([shown, open], () => {
    if (!dashboard || !open.value) return
    const seen = new Set(dashboard.state.seenNotifications)
    const fresh = shown.value.map(seenKey).filter(key => !seen.has(key))
    if (fresh.length) dashboard.state.seenNotifications = [...seen, ...fresh]
}, {immediate: true})

const MARK_LABELS: Record<NotificationKind, string> = {running: 'running', question: 'question', waiting: 'waiting', failed: 'failed', done: 'finished', cancelled: 'cancelled', message: 'message'}
const ACTION_ITEMS: Record<RowAction, Pick<MenuItem, 'label' | 'icon'>> = {
    answer: {label: 'Answer', icon: 'chat'}, open: {label: 'Open', icon: 'open-in-new'}, log: {label: 'Show log', icon: 'article'},
}
const controlsOf = computed(() => new Map(rows.value.map(row => [row.key, rowControls(row)])))
const items = (row: NotificationRow): MenuItem[] => (controlsOf.value.get(row.key)?.actions ?? []).map(action => ({value: action, ...ACTION_ITEMS[action]}))
const primary = (row: NotificationRow) => controlsOf.value.get(row.key)?.primary
const primaryLabel = (row: NotificationRow) => { const action = primary(row); return action ? `${ACTION_ITEMS[action].label}: ${row.title}` : undefined }

/** Leaving for a question, a log or another page closes the menu. */
function leave() { if (dashboard) dashboard.state.notificationMenuOpen = false }
function run(row: NotificationRow, action: string) {
    if (!dashboard) return
    if (row.job) {
        // A job row's items are its container menu's own: run through the same request, so its
        // confirmation and the remote policy are the menu's.
        const log = row.job.items.find(item => item.job_action === 'log' && !item.disabled)
        if (action === 'log' && log) { leave(); dashboard.runMenuItem(log.id) }
        return
    }
    if (action === 'answer' && row.question) { leave(); dashboard.openQuestion(row.question) }
    else if (action === 'open' && row.notice) { leave(); void router.push(notificationTarget(row.notice, dashboard.state.view)) }
    else if (action === 'log' && row.entry) {
        leave()
        dashboard.state.expandedActions[row.entry.entry_id] = true
        dashboard.state.activeAction = row.entry.entry_id
    }
}
function dismiss(row: NotificationRow) {
    if (!dashboard) return
    const dismissal = rowDismissal(row)
    if (dismissal?.kind === 'notice') dashboard.dismissNotification(dismissal.key)
    else if (dismissal?.kind === 'entry') dashboard.dismissActions(dismissal.entryId)
    else if (dismissal?.kind === 'refusal') dashboard.state.actionNotice = null
    else if (dismissal?.kind === 'job') dashboard.runMenuItem(dismissal.itemId)
}

// Stop interrupts a running command (SIGINT) or cancels a job, so it asks first; nothing is sent until confirmed.
const stopping = ref<{key: string; title: string} | null>(null)
function confirmStop() {
    const key = stopping.value?.key
    stopping.value = null
    const row = rows.value.find(item => item.key === key)
    if (!row || !dashboard || !rowControls(row).stop) return
    const cancel = row.job?.items.find(item => item.job_action === 'cancel' && !item.disabled)
    if (cancel) dashboard.runMenuItem(cancel.id)
    else if (row.entry) dashboard.stopAction(row.entry.entry_id)
}

const heading = ref<HTMLElement | null>(null)
/** After a bulk dismissal focus rests on the heading: the control that had it may go away. */
async function keepFocus() {
    await nextTick()
    heading.value?.focus({preventScroll: true})
}
function dismissAll() {
    if (!dashboard || dashboard.state.clearingFinished) return
    const {noticeKeys, entryIds, jobTargets, refusal} = plan.value
    for (const key of noticeKeys) dashboard.dismissNotification(key)
    if (refusal) dashboard.state.actionNotice = null
    if (entryIds.length || jobTargets.length) dashboard.clearFinished(entryIds, [], jobTargets)
    void keepFocus()
}
function clearArchive() {
    if (!dashboard) return
    const swept = sweepPlan(archive.value)
    // The existing batch hides rows optimistically and retains refusal details.
    dashboard.clearFinished(swept.entryIds, swept.noticeKeys, swept.jobTargets)
    void keepFocus()
}
</script>

<template>
    <div v-if="dashboard" role="group" aria-label="Notifications" class="quick-notifications" data-notifications>
        <div ref="heading" class="menu-row notification-heading" tabindex="-1">
            <MenuRow heading>Notifications</MenuRow>
            <span v-if="dashboard.state.clearingFinished" role="status" class="notification-status">Clearing…</span>
            <IconButton v-if="plan.count" icon="delete-sweep" :label="`Dismiss all (${plan.count})`" :disabled="dashboard.state.clearingFinished" @click="dismissAll" />
        </div>
        <div class="notification-scroll">
            <section v-for="group in shownGroups" :key="group.key" :aria-label="group.label" class="notification-group">
                <MenuRow heading :heading-semantics="false" class="menu-row notification-subheading">{{ group.label }} ({{ group.rows.length }})</MenuRow>
                <ul class="notification-rows">
                    <ListRow v-for="row in group.rows" :key="row.key" class="notification-row menu-row" compact clamp-secondary :title="row.title" :secondary="row.detail" :data-kind="row.kind"
                        :action="!!primary(row)" :link-label="primaryLabel(row)" @activate="run(row, primary(row)!)">
                        <template #leading><NotificationMark :kind="row.kind === 'message' || row.kind === 'cancelled' ? 'done' : row.kind" :label="MARK_LABELS[row.kind]" /></template>
                        <template #trailing>
                            <NotificationTime :at="row.notice?.created_at ?? row.entry?.timestamp" :now="now" />
                            <NotificationRowControls :title="row.title" :items="items(row)" :stop="controlsOf.get(row.key)?.stop" :dismissable="!!controlsOf.get(row.key)?.dismiss"
                                @select="value => run(row, value)" @stop="stopping = {key: row.key, title: row.title}" @dismiss="dismiss(row)" />
                        </template>
                    </ListRow>
                </ul>
            </section>
            <NotificationArchive v-if="archive.length" v-model:open="archiveOpen" class="menu-row" :count="archive.length" :busy="dashboard.state.clearingFinished"
                :clear-disabled="!archive.some(sweepable)" @clear="clearArchive">
                <ul class="notification-rows">
                    <ListRow v-for="row in archive" :key="row.key" class="notification-row" compact clamp-secondary :title="row.title" :secondary="row.detail" :data-kind="row.kind"
                        :action="!!primary(row)" :link-label="primaryLabel(row)" @activate="run(row, primary(row)!)">
                        <template #leading><NotificationMark :kind="row.kind === 'message' || row.kind === 'cancelled' ? 'done' : row.kind" :label="MARK_LABELS[row.kind]" /></template>
                        <template #trailing>
                            <NotificationTime :at="row.notice?.created_at ?? row.entry?.timestamp" :now="now" />
                            <NotificationRowControls :title="row.title" :items="items(row)" :stop="controlsOf.get(row.key)?.stop" :dismissable="!!controlsOf.get(row.key)?.dismiss"
                                @select="value => run(row, value)" @stop="stopping = {key: row.key, title: row.title}" @dismiss="dismiss(row)" />
                        </template>
                    </ListRow>
                </ul>
            </NotificationArchive>
            <p v-if="!rows.length" class="menu-row notification-empty">No notifications.</p>
        </div>
    </div>
    <Dialog v-if="dashboard" :open="stopping !== null" title="Stop this command?" :description="stopping?.title" aria-label="Confirm stop" close-label="Close confirmation"
        @update:open="value => { if (!value) stopping = null }">
        <p>Stopping interrupts <strong>{{ stopping?.title }}</strong> while it runs.</p>
        <template #actions>
            <Button variant="text" data-action="cancel-stop" @click="stopping = null">Keep running</Button>
            <Button variant="danger" data-action="confirm-stop" @click="confirmStop">Stop</Button>
        </template>
    </Dialog>
</template>

<style scoped>
/* Pinned heading, scrolling list: the menu around it is a flex column that bounds this group. */
.quick-notifications { display: flex; flex-direction: column; min-height: 0; flex: 0 1 auto; border-top: 1px solid var(--md-outline-variant); }
.notification-heading { display: flex; align-items: center; gap: var(--md-space-8); flex: none; }
.notification-heading:focus { outline: none; }
.notification-heading > :first-child { flex: 1; min-width: 0; }
.notification-status { color: var(--md-on-surface-variant); font-size: var(--md-type-body-small-size); }
.notification-scroll { min-height: 0; flex: 0 1 auto; overflow-y: auto; overscroll-behavior: contain; }
.notification-subheading { padding-block: var(--md-space-4) 0; }
.notification-rows { margin: 0; padding: 0; list-style: none; }
.menu-row[hidden] { display: none; }
.notification-empty { display: flex; align-items: center; min-height: var(--md-target-row); margin: 0; padding: 0 var(--md-space-8); color: var(--md-on-surface-variant); }
</style>
