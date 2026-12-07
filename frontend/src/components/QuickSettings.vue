<script setup lang="ts">
import {computed, inject, nextTick, onBeforeUnmount, onMounted, provide, ref, useId, watch} from "vue"
import {useRoute, useRouter} from "vue-router"
import {useAgentSessionStart} from "../composables/useAgentSessionStart"
import {safeAreaBottom} from "../composables/readableBottom"
import {busyContainer, useDashboard} from "../dashboard"
import {containerName} from '../containerNames'
import {liveSessions, recentSessions, type LiveSession} from "../recentSessions"
import StatusChip from "./ui/StatusChip.vue"
import SessionTitle from "./ui/SessionTitle.vue"
import ContainerCard from './ui/ContainerCard.vue'
import ContextActionViews from './ContextActionViews.vue'
import {useContextActions} from '../composables/contextActions'
import {agentStatus} from "./ui/status"
import type {PromptRef} from "../protocol"
import Icon from "./ui/Icon.vue"
import {CONTENT_WIDTH_RANGE, INTERFACE_SCALES, effectiveTheme, settings, updateSettings, type Theme} from "../settings"
import IconButton from "./ui/IconButton.vue"
import Button from "./ui/Button.vue"
import MenuRow from "./ui/MenuRow.vue"
import Dialog from "./ui/Dialog.vue"
import AccountsView from './AccountsView.vue'
import {actionMenuEntries, flatMenuItems, menuRows} from "./ui/menuTree"
import MenuRowList from "./MenuRowList.vue"
import MenuButton from "./ui/MenuButton.vue"
import {activityParts, dashboardNotificationRows, notificationMenuRows, notificationSummary, questionsText, rowActions, sweepable, sweepPlan, type NotificationFilter, type NotificationRow} from "../actionNotifications"
import {notificationTarget} from '../browserNotifications'
import NotificationMark from "./ui/NotificationMark.vue"
import NotificationTime from "./ui/NotificationTime.vue"
import CompactQuota from './ui/CompactQuota.vue'
import {quotaForContext, quotaWarning, sessionQuotaAgent} from '../quota'

// One tap flips dark <-> light; "auto" is resolved to what is shown now. E-ink is chosen in Settings only.
const nextTheme = computed<Theme>(() => effectiveTheme(settings.theme) === "dark" ? "light" : "dark")
const showThemeToggle = computed(() => settings.displayProfile !== "eink" && settings.theme !== "eink")
const scaleIndex = computed(() => INTERFACE_SCALES.indexOf(settings.interfaceScale))
function stepScale(direction: -1 | 1) {
    const scale = INTERFACE_SCALES[scaleIndex.value + direction]
    if (scale !== undefined) updateSettings({interfaceScale: scale})
}
const accountsOpen = ref(false)

const displayContainer = (name: string) => containerName(dashboard?.state.view, name, true)
const props = defineProps<{container?: string | null; context?: "containers" | "container" | "session" | null; session?: {agent: string; profile?: string | null; models: string[]; id: string} | null; followCount?: number}>()
const emit = defineEmits<{"jump-to-end": []}>()
const countLabel = computed(() => `${props.followCount} new ${props.followCount === 1 ? "message" : "messages"}`)
// The shared action queue supplies the trigger's dot/ring and summary rows.
const notifications = computed(() => dashboard ? dashboardNotificationRows(dashboard.state) : [])
const newestNotifications = computed(() => notificationMenuRows(notifications.value))
const sweepCount = computed(() => notifications.value.filter(sweepable).length)
const hasSweepable = computed(() => sweepCount.value > 0)
async function dismissAll() {
    if (!dashboard || dashboard.state.clearingFinished) return
    const plan = sweepPlan(notifications.value)
    if (plan.refusal) dashboard.state.actionNotice = null
    dashboard.clearFinished(plan.entryIds, plan.noticeKeys, plan.jobTargets)
    await nextTick()
    panel()?.querySelector<HTMLElement>('[data-action="all-notifications"]')?.focus()
}
const notificationState = computed(() => notificationSummary(notifications.value, new Set(dashboard?.state.seenNotifications ?? [])))
const notificationLabel = computed(() => [...activityParts(notificationState.value), ...(notificationState.value.questions ? [questionsText(notificationState.value.questions)] : [])].join(", "))
function openNotifications(filter: NotificationFilter) {
    if (!dashboard) return
    void close(false)
    dashboard.state.notificationFilter = filter
    dashboard.state.questionQueueOpen = true
}
function openNotification(row: NotificationRow) {
    if (!dashboard) return
    const action = rowActions(row).find(action => ['answer', 'open', 'log'].includes(action))
    const jobLog = row.job?.items.find(item => item.job_action === 'log')
    if (!action && !jobLog) { openNotifications('all'); return }
    void close(false)
    dashboard.state.questionQueueOpen = false
    if (jobLog) dashboard.runMenuItem(jobLog.id)
    else if (action === 'answer' && row.question) dashboard.openQuestion(row.question)
    else if (action === 'open' && row.notice) void router.push(notificationTarget(row.notice, dashboard.state.view))
    else if (action === 'log' && row.entry) {
        dashboard.state.expandedActions[row.entry.entry_id] = true
        dashboard.state.activeAction = row.entry.entry_id
    }
}
const stopping = ref<NotificationRow | null>(null)
function stopItem(row: NotificationRow) {
    return row.job?.items.find(item => item.job_action === 'cancel' && !item.disabled)
}
function canStop(row: NotificationRow) {
    return row.job ? row.kind === 'running' && !!stopItem(row) : rowActions(row).includes('stop')
}
function confirmStop() {
    const key = stopping.value?.key
    stopping.value = null
    const row = notifications.value.find(item => item.key === key)
    if (!row || !dashboard || !canStop(row)) return
    if (row.job) {
        const item = stopItem(row)
        if (item) dashboard.runMenuItem(item.id)
    } else if (row.entry && rowActions(row).includes('stop')) dashboard.stopAction(row.entry.entry_id)
}
const itemBadges = computed<Record<string, string>>(() => {
    const badges: Record<string, string> = {}
    const sessions = flatMenuItems(ownSessionItems.value).find(item => item.view === 'more-sessions')
    const waiting = live.value.filter(session => session.state === 'waiting').length
    if (sessions && waiting) badges[sessions.id] = `${waiting} waiting`
    return badges
})
const triggerLabel = computed(() => ['Quick settings', notificationLabel.value, quotaHigh.value ? 'Quota at or above 90%' : '', dashboard && props.container && busyContainer(dashboard.state, props.container) ? 'container working' : ''].filter(Boolean).join(', '))
const route = useRoute()
const router = useRouter()
const dashboard = useDashboard()
const compactActions = useContextActions()
provide('compact-context-actions', compactActions)
const containerRow = computed(() => dashboard?.state.view?.repos.flatMap(repo => repo.containers).find(row => row.name === props.container))
const quotaContainer = computed(() => props.context === 'container' || props.context === 'session' ? props.container ?? null : null)
const quotaAgent = computed(() => {
    if (props.context === 'session') return props.session ? sessionQuotaAgent(props.session.agent, props.session.profile) : null
    // Account membership is resolved on the host; runner descriptions are display text.
    return null
})
const quotaRepoContainers = computed(() => route.name === 'repo' && props.context === 'containers'
    ? dashboard?.state.view?.repos.find(repo => repo.prefix === String(route.params.prefix))?.containers.map(row => row.name) ?? [] : [])
const quotaRows = computed(() => quotaForContext(dashboard?.state.view?.quota ?? [], quotaContainer.value, quotaAgent.value, quotaRepoContainers.value))
const quotaClock = ref(Date.now())
let quotaTimer: ReturnType<typeof setTimeout> | undefined
const quotaHigh = computed(() => { quotaClock.value; return quotaWarning(dashboard?.state.view?.quota ?? [], quotaContainer.value, quotaAgent.value, quotaRepoContainers.value) })
watch([quotaRows, quotaClock], () => {
    clearTimeout(quotaTimer)
    const now = Date.now()
    const resets = quotaRows.value.filter(row => row.current).flatMap(row => row.windows)
        .filter(window => window.used_percentage >= 90)
        .map(window => Date.parse(window.resets_at)).filter(reset => reset > now)
    if (resets.length) {
        const delay = Math.min(Math.min(...resets) - now, 2147483647)
        quotaTimer = setTimeout(() => { quotaClock.value = Date.now() }, delay)
    }
}, {immediate: true})
function openAccounts() { void close(false); accountsOpen.value = true }
const {restart} = useAgentSessionStart(() => props.container || '')
const repositoryPrefix = computed(() => String(route.params.prefix ?? dashboard?.state.view?.repos.find(repo => repo.containers.some(row => row.name === props.container))?.prefix ?? ''))
const ownSessionItems = computed(() => dashboard?.state.ownSessionMenus?.[props.container || `repo:${repositoryPrefix.value}`] ?? [])
const selectableItems = computed(() => flatMenuItems(ownSessionItems.value))
const recentEntries = computed(() => recent.value.map(session => ({value: `recent:${session.prefix}:${session.agent}:${session.id}`, label: session.title})))
function decorateSessionEntries(entries: import('./ui/menuTree').MenuEntry[]): import('./ui/menuTree').MenuEntry[] {
    return entries.flatMap<import('./ui/menuTree').MenuEntry>(entry => {
        if (entry.kind === 'group' || entry.kind === 'submenu') {
            const children = decorateSessionEntries(entry.items)
            return [{...entry, items: children}]
        }
        const item = selectableItems.value.find(item => item.id === entry.value)
        if ((item?.view === 'close-session' || item?.view === 'restart-session' && item.context === 'session') && !closable.value) return []
        if (item?.view === 'jump-end') {
            return [{...entry, label: props.followCount ? `Jump to end, ${countLabel.value}` : 'Jump to end'}]
        }
        return [entry]
    })
}
const sessionEntries = computed(() => [
    ...decorateSessionEntries(actionMenuEntries(ownSessionItems.value, dashboard?.state.menuSections ?? [])),
    ...recentEntries.value,
])
const localAttrs = computed<Record<string, Record<string, string>>>(() => {
    const result: Record<string, Record<string, string>> = {}
    for (const item of selectableItems.value) {
        const attrs: Record<string, string> = {}
        const action = ({'more-sessions': 'sessions', 'close-session': 'close-session', jump: 'jump'} as Record<string, string>)[item.view ?? '']
        if (action) attrs['data-action'] = action
        result[item.id] = attrs
    }
    return result
})
const sessionMenu = ref(false)
const sessionRows = computed(() => menuRows(sessionEntries.value))
defineExpose({openContext})
async function openContext(value: string) {
    sessionMenu.value = true
    open.value = true
    await nextTick()
    selectContext(value)
}
function selectContext(value: string) {
    if (value.startsWith('recent:')) {
        const session = recent.value.find(session => value === `recent:${session.prefix}:${session.agent}:${session.id}`)
        if (session) openSession(session)
        else if (dashboard) dashboard.reportActionNotice('The session is unavailable; refresh and try again.')
        return
    }
    const item = selectableItems.value.find(item => item.id === value)
    if (!item || item.disabled) { if (dashboard) dashboard.reportActionNotice(item?.reason || 'This action is unavailable.'); return }
    if (item.view === 'more-sessions') { void setView('sessions'); return }
    if (item.view === 'jump') { showJump(); return }
    if (item.view === 'restart-session') {
        const target = closable.value
        if (!target) {
            if (dashboard) dashboard.reportActionNotice('The session is unavailable; refresh and try again.')
            return
        }
        void close(false)
        void restart({sessionId: target!.id})
        return
    }
    if (item.view === 'close-session') { closeNotice.value = null; void setView('close'); return }
    if (item.view === 'jump-end') { void close(); emit('jump-to-end'); return }
}
const live = computed(() => liveSessions(dashboard?.state.view ?? null))
const current = computed(() => route.params.prefix && route.params.agent && route.params.sessionId ? {prefix: String(route.params.prefix), agent: String(route.params.agent), id: String(route.params.sessionId)} : null)
const recent = computed(() => recentSessions(live.value, current.value))
const sessionTitles = computed(() => Object.fromEntries(recent.value.map(session => [`recent:${session.prefix}:${session.agent}:${session.id}`, session.title])))
const groups = computed(() => (["waiting", "busy", "idle"] as const).map(state => ({state, label: state === "busy" ? "Working" : state === "waiting" ? "Waiting" : "Idle", sessions: live.value.filter(s => s.state === state)})).filter(group => group.sessions.length))
function isCurrent(session: LiveSession) { return !!current.value && session.prefix === current.value.prefix && session.agent === current.value.agent && session.id === current.value.id }
function openSession(session: LiveSession) {
    void close(false)
    void router.push({name: "session", params: {prefix: session.prefix, agent: session.agent, sessionId: session.id}})
}
const statusMenu = inject<{register: (opener: ((origin: HTMLElement | null, header: string) => void) | null) => void} | null>('session-status-menu', null)
const statusHeader = ref('')
function openStatus(origin: HTMLElement | null, header: string) {
    openingOrigin = origin
    statusHeader.value = header
    sessionMenu.value = true
    view.value = 'submenu'
    open.value = true
}
const openSettings = inject<(trigger: HTMLElement | null) => void>("open-settings", () => {})
const jumpContext = inject<{prompts: () => PromptRef[]; select: (target: string) => void; register: (opener: ((origin: HTMLElement | null) => void) | null) => void} | null>("quick-jump", null)
// The open session, when it is live: only a live session has a window to close.
const closable = computed(() => {
    const key = current.value
    if (!key) return null
    const repo = dashboard?.state.view?.repos.find(repo => repo.prefix === key.prefix)
    const row = repo?.containers.find(row => row.card?.sessions.some(session => session.agent === key.agent && session.session_id === key.id))
    return row ? {container: row.name, id: key.id} : null
})
const closing = ref(false)
const closeNotice = ref<string | null>(null)
async function closeSession() {
    const target = closable.value
    if (!dashboard || !target || closing.value) return
    closing.value = true
    closeNotice.value = null
    const reply = await dashboard.closeAgentSession(target.container, target.id)
    closing.value = false
    if ("reason" in reply) closeNotice.value = reply.reason
    else void close()
}
type View = "main" | "jump" | "sessions" | "submenu" | "close"
const view = ref<View>("main")
const prompts = computed(() => view.value === "jump" ? jumpContext?.prompts() ?? [] : [])
let openingOrigin: HTMLElement | null = null
const RETURN_TO: Record<View, string> = {
    main: '[data-action="jump"]', jump: '[data-action="jump"]', sessions: '[data-action="sessions"]', submenu: "", close: '[data-action="close-session"]',
}
async function setView(next: View) {
    const returning = view.value
    const sessionReturn = next === 'main' && ['jump', 'sessions', 'close'].includes(returning) && props.context === 'session'
    if (sessionReturn && sessionMenu.value) next = 'submenu'
    view.value = next
    page.value = 0
    await nextTick()
    paginate()
    const origin = RETURN_TO[returning]
    const target = panel()?.querySelector<HTMLElement>(sessionReturn ? RETURN_TO[returning] : next !== "main" ? '[data-action="back"]' : origin)
    if ((next === "main" || sessionReturn) && target) {
        const originPage = pages.findIndex(rows => rows.includes(target))
        if (originPage >= 0) { page.value = originPage; showPage() }
    }
    target?.focus()
}
function selectJump(target: string) {
    void close()
    jumpContext?.select(target)
}
function openJumpView(origin: HTMLElement | null) {
    openingOrigin = origin
    view.value = "jump"
    open.value = true
}
function showJump() {
    void setView("jump")
}
function showSettings() {
    void close(false)
    openSettings(trigger.value)
}
const page = ref(0)
const pageCount = ref(1)
let pages: HTMLElement[][] = []

// Measure indivisible rows, not a fixed item count: font size and phone height
// both change how many touch targets fit on e-ink; normal menus scroll.
function paginate() {
    const element = panel()
    if (!element) return
    const rows = Array.from(element.querySelectorAll<HTMLElement>(".menu-row"))
    const viewport = window.visualViewport
    const bottom = viewport ? viewport.offsetTop + viewport.height : window.innerHeight
    const scale = parseFloat(getComputedStyle(document.documentElement).zoom) || 1
    const safeArea = safeAreaBottom()
    element.style.maxHeight = `${Math.max(1, (bottom - element.getBoundingClientRect().top - safeArea) / scale)}px`
    if (settings.displayProfile !== "eink") {
        rows.forEach(row => { row.hidden = false })
        pages = []
        page.value = 0
        pageCount.value = 1
        const controls = element.querySelector<HTMLElement>(".menu-pages")
        if (controls) controls.hidden = true
        return
    }
    rows.forEach(row => { row.hidden = false })
    const controls = element.querySelector<HTMLElement>(".menu-pages")
    if (controls) controls.hidden = false
    const styles = getComputedStyle(element)
    const inset = parseFloat(styles.paddingTop) + parseFloat(styles.paddingBottom)
        + parseFloat(styles.borderTopWidth) + parseFloat(styles.borderBottomWidth)
    const available = Math.max(1, bottom - element.getBoundingClientRect().top
        - safeArea - inset * scale - (controls?.getBoundingClientRect().height ?? 0))
    pages = [[]]
    let height = 0
    for (const row of rows) {
        const rowHeight = row.getBoundingClientRect().height
        if (height + rowHeight > available && pages[pages.length - 1].length) {
            pages.push([])
            height = 0
        }
        pages[pages.length - 1].push(row)
        height += rowHeight
    }
    pageCount.value = pages.length
    page.value = Math.min(page.value, pages.length - 1)
    if (controls) controls.hidden = pageCount.value <= 1
    showPage()
}
function showPage() {
    pages.forEach((rows, index) => rows.forEach(row => { row.hidden = index !== page.value }))
}
function turn(delta: number) {
    page.value = Math.max(0, Math.min(pageCount.value - 1, page.value + delta))
    showPage()
    panel()?.focus({preventScroll: true})
}
const menuRowsKey = computed(() => JSON.stringify([view.value === "main" ? [newestNotifications.value.length, quotaRows.value.length, hasSweepable.value] : 0, view.value === "submenu" ? sessionRows.value : []]))
const sessionRowsKey = computed(() => JSON.stringify((view.value === "sessions" ? groups.value.flatMap(group => group.sessions) : view.value === "submenu" ? recent.value : []).map(s => [s.prefix, s.agent, s.id, s.state, s.title])))
const promptRowsKey = computed(() => JSON.stringify(prompts.value.map(prompt => prompt.id)))
watch(() => [sessionRowsKey.value, promptRowsKey.value, menuRowsKey.value, props.followCount], () => {
    if (open.value) void nextTick(paginate)
}, {flush: "post"})
watch(() => [props.context, settings.bodyFontSize, settings.displayProfile, settings.interfaceScale], () => {
    page.value = 0
    void nextTick(paginate)
})
const open = ref(false)
const triggerButton = ref<InstanceType<typeof MenuButton> | null>(null)
const trigger = computed<HTMLButtonElement | null>(() => triggerButton.value?.$el ?? null)
const panelId = `quick-settings-${useId()}`
function panel() { return document.getElementById(panelId) }
let restoreOnClose = true
function returnFocus(event: Event) {
    event.preventDefault()
    const origin = openingOrigin ?? trigger.value
    if (restoreOnClose) requestAnimationFrame(() => { origin?.focus({preventScroll: true}) })
    openingOrigin = null
}
let cancelQuotaRefresh: (() => void) | undefined
watch(open, async value => {
    cancelQuotaRefresh?.(); cancelQuotaRefresh = undefined
    if (!value) { view.value = "main"; statusHeader.value = ''; sessionMenu.value = false; return }
    cancelQuotaRefresh = dashboard?.refreshQuota()
    restoreOnClose = true
    page.value = 0
    await nextTick()
    paginate()
    if (view.value === "jump") panel()?.querySelector<HTMLElement>('[data-action="back"]')?.focus()
})

async function close(restoreFocus = true) {
    restoreOnClose = restoreFocus
    open.value = false
    if (restoreFocus) {
        await nextTick()
        ;(openingOrigin ?? trigger.value)?.focus({preventScroll: true})
    }
}
watch(() => route.path, () => { if (open.value) void close(false) })
const openBreadcrumb = inject<(level: string) => boolean>("open-breadcrumb", () => false)
function onKey(event: KeyboardEvent) {
    if (!open.value || (event.target as HTMLElement)?.closest('input, textarea, select, [contenteditable="true"]')) return
    const level = ({"1": "global", "2": "repository", "3": "container", "4": "session"} as Record<string, string>)[event.key]
    if (level && !event.ctrlKey && !event.altKey && !event.metaKey && !event.shiftKey && openBreadcrumb(level)) {
        event.preventDefault(); event.stopImmediatePropagation(); void close(false); return
    }
    if (event.key === 'Escape' && statusHeader.value && view.value === 'submenu') { event.preventDefault(); event.stopImmediatePropagation(); void close(); return }
    const rows = Array.from(panel()?.querySelectorAll<HTMLElement>('.menu-row, .notification-heading button, .display-shortcuts button, .compact-context .list-row-link, .compact-context button') ?? []).filter(row => !row.closest('[hidden]') && row.matches('button:not(:disabled), a[href]'))
    const hotkey = rows.find(row => row.getAttribute('aria-disabled') !== 'true' && row.dataset.hotkey === event.key)
    if (hotkey && !event.ctrlKey && !event.metaKey && !event.altKey) { event.preventDefault(); event.stopImmediatePropagation(); hotkey.click(); return }
    if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
        const index = rows.indexOf(document.activeElement as HTMLElement)
        const next = event.key === 'Home' ? 0 : event.key === 'End' ? rows.length - 1 : (index + (event.key === 'ArrowDown' ? 1 : -1) + rows.length) % rows.length
        if (rows[next]) { event.preventDefault(); event.stopImmediatePropagation(); rows[next].focus() }
        return
    }
    if (event.key === "Escape" && view.value !== "main") {
        event.preventDefault()
        event.stopImmediatePropagation()
        void setView("main")
        return
    }
    if (settings.displayProfile === "eink" && ["PageDown", "PageUp", "n", "m"].includes(event.key)) {
        event.preventDefault()
        event.stopImmediatePropagation()
        turn(["PageDown", "m"].includes(event.key) ? 1 : -1)
    }

}
onMounted(() => {
    jumpContext?.register(openJumpView)
    statusMenu?.register(openStatus)
    window.addEventListener("keydown", onKey, true)
    window.addEventListener("resize", paginate)
})
onBeforeUnmount(() => {
    cancelQuotaRefresh?.()
    clearTimeout(quotaTimer)
    jumpContext?.register(null)
    statusMenu?.register(null)
    window.removeEventListener("keydown", onKey, true)
    window.removeEventListener("resize", paginate)
})
</script>

<template>
    <div class="quick-settings">
        <ContextActionViews :actions="compactActions" />
        <Dialog v-model:open="open" title="Quick settings" placement="popover" preserve-scroll hide-header
            :id="panelId" class="quick-panel" aria-label="Quick settings" @close-auto-focus="returnFocus" @positioned="paginate">
        <template #trigger><MenuButton ref="triggerButton" :label="triggerLabel" class="quick-trigger" title="Context menu (Ctrl+K / Cmd+K)" :severity="notificationState.severity || (quotaHigh ? 'attention' : undefined)" :running="newestNotifications.some(row => row.kind === 'running')"
            variant="text" aria-haspopup="dialog" :aria-expanded="open" /></template>

            <template v-if="view === 'main'">
            <div role="group" aria-label="Display shortcuts" class="menu-row display-shortcuts">
                <IconButton v-if="showThemeToggle" icon="theme-toggle" :label="`Theme: ${settings.theme}. Switch to ${nextTheme}`" @click="updateSettings({theme: nextTheme})" />
                <IconButton icon="remove" :label="`Interface scale: ${settings.interfaceScale}%. Decrease scale`" :disabled="scaleIndex === 0" @click="stepScale(-1)" />
                <IconButton icon="add" :label="`Interface scale: ${settings.interfaceScale}%. Increase scale`" :disabled="scaleIndex === INTERFACE_SCALES.length - 1" @click="stepScale(1)" />
                <IconButton icon="settings" label="Settings" title="Settings · F2" @click="showSettings" />
            </div>
            <label class="menu-row content-width">
                <span>Content width: {{ settings.contentWidth === 'full' ? 'Full width' : `${settings.contentWidth} characters` }}</span>
                <input type="range" aria-label="Content width" :min="CONTENT_WIDTH_RANGE.min" :max="CONTENT_WIDTH_RANGE.max" :step="CONTENT_WIDTH_RANGE.step"
                    :value="settings.contentWidth === 'full' ? CONTENT_WIDTH_RANGE.max : settings.contentWidth"
                    @input="updateSettings({contentWidth: Number(($event.target as HTMLInputElement).value) === CONTENT_WIDTH_RANGE.max ? 'full' : Number(($event.target as HTMLInputElement).value)})" />
            </label>
            <ul v-if="(context === 'session' || context === 'container') && containerRow" class="compact-context menu-row session-divider"><ContainerCard :row="containerRow" :prefix="repositoryPrefix" compact @navigate="close(false)" /></ul>
            <div role="group" aria-label="Notifications" class="session-divider">
                <div class="menu-row notification-heading">
                    <MenuRow heading>Notifications</MenuRow>
                    <IconButton v-if="hasSweepable" icon="delete-sweep" :label="`Dismiss all (${sweepCount})`" :disabled="dashboard?.state.clearingFinished" @click="dismissAll" />
                </div>
                <div v-for="row in newestNotifications" :key="row.key" class="menu-row summary-row">
                    <MenuRow action type="button" class="summary-main" :aria-label="row.question ? `Answer: ${row.title}` : undefined" @click="openNotification(row)">
                        <NotificationMark :kind="row.kind === 'message' || row.kind === 'cancelled' ? 'done' : row.kind" />
                        <span class="summary-text"><span>{{ row.title }}</span><small class="ui-clamp-secondary" :title="row.detail">{{ row.detail }}</small></span>
                        <span v-if="row.question">Answer</span>
                        <NotificationTime :at="row.notice?.created_at ?? row.entry?.timestamp" />
                    </MenuRow>
                    <IconButton v-if="canStop(row)" icon="stopped" :label="`Stop: ${row.title}`" @click="stopping = row" />
                </div>
                <MenuRow action class="menu-row" data-action="all-notifications" @click="openNotifications('all')">All notifications ({{ notifications.length }}) →</MenuRow>
            </div>
            <div v-if="quotaRows.length" role="group" aria-label="Quota" class="session-divider">
                <MenuRow heading class="menu-row">Quota</MenuRow>
                <CompactQuota v-for="row in quotaRows" :key="`${row.agent}:${row.account}:${row.group}`" class="menu-row" :row="row" action @click="openAccounts" />
            </div>
            </template>
            <template v-else-if="view === 'jump'">
                <MenuRow action type="button" class="menu-row" data-action="back" @click="setView('main')"><Icon name="back" /> Jump to</MenuRow>
                <MenuRow action type="button" class="menu-row" icon="start" @click="selectJump('start')">Start</MenuRow>
                <MenuRow action type="button" class="menu-row" icon="chat" @click="selectJump('latest')">Latest answer</MenuRow>
                <MenuRow action type="button" class="menu-row" icon="end" @click="selectJump('end')">End</MenuRow>
                <MenuRow v-for="prompt in prompts" :key="prompt.id" action type="button" class="menu-row prompt-row" :title="prompt.text" @click="selectJump(`entry:${prompt.id}`)"><span>{{ prompt.text }}</span></MenuRow>
            </template>
            <template v-else-if="view === 'close'">
                <MenuRow action type="button" class="menu-row" data-action="back" aria-label="Back to session menu" @click="setView('main')"><Icon name="back" /> Close session</MenuRow>
                <p class="menu-row">Close this session? Its agent ends; the transcript stays readable.</p>
                <p v-if="closeNotice" class="menu-row" role="alert">{{ closeNotice }}</p>
                <div class="menu-row"><Button variant="danger" data-action="confirm-close-session" :disabled="closing || !closable" @click="closeSession">Close session</Button></div>
            </template>
            <template v-else-if="view === 'submenu'">
                <MenuRow v-if="!statusHeader" action type="button" class="menu-row" data-action="back" @click="setView('main')"><Icon name="back" /> Session</MenuRow>
                <MenuRow v-else class="menu-row" heading>{{ statusHeader }}</MenuRow>
                <MenuRowList :rows="sessionRows" :item-attrs="localAttrs" :item-badges="itemBadges" :session-titles="sessionTitles" @select="selectContext" />
            </template>
            <template v-else>
                <MenuRow action type="button" class="menu-row" data-action="back" @click="setView('main')"><Icon name="back" /> More sessions</MenuRow>
                <template v-for="group in groups" :key="group.state">
                    <MenuRow class="menu-row" heading>{{ group.label }}</MenuRow>
                    <MenuRow v-for="session in group.sessions" :key="`${session.prefix}:${session.agent}:${session.id}`" action type="button" class="menu-row session-row" :current="isCurrent(session)" @click="openSession(session)">
                        <StatusChip v-bind="agentStatus(session.state)!" icon-only aria-hidden="true" /><span><SessionTitle :title="session.title" /> <small>{{ displayContainer(session.container) }} · {{ agentStatus(session.state)?.label }}</small></span>
                    </MenuRow>
                </template>
            </template>
            <nav class="menu-pages" hidden aria-label="Settings pages">
                <IconButton label="Previous settings page" :disabled="page === 0" @click="turn(-1)" icon="page-up" />
                <span role="status">{{ page + 1 }} / {{ pageCount }}</span>
                <IconButton label="Next settings page" :disabled="page === pageCount - 1" @click="turn(1)" icon="page-down" />
            </nav>
        </Dialog>
        <Dialog :open="stopping !== null" title="Stop this command?" :description="stopping?.title" aria-label="Confirm stop" close-label="Close confirmation" @update:open="value => { if (!value) stopping = null }">
            <p>Stopping interrupts <strong>{{ stopping?.title }}</strong> while it runs.</p>
            <template #actions>
                <Button variant="text" @click="stopping = null">Keep running</Button>
                <Button variant="danger" @click="confirmStop">Stop</Button>
            </template>
        </Dialog>
        <Dialog v-model:open="accountsOpen" title="Accounts" close-label="Close Accounts" aria-label="Accounts">
            <AccountsView v-if="accountsOpen" />
        </Dialog>
    </div>
</template>

<style src="./ui/clamp-secondary.css"></style>
<style scoped>
.compact-context { list-style: none; padding: 0; margin: var(--md-space-8) 0; }
.session-divider { border-top: 1px solid var(--md-outline-variant); }
.quick-settings { position: relative; flex: none; z-index: var(--md-layer-sticky); margin-left: auto; }
.menu-row[hidden], .menu-pages[hidden] { display: none; }
.content-width { display: flex; align-items: center; justify-content: space-around; gap: var(--md-space-4); min-height: var(--md-target-row); }
.display-shortcuts { display: flex; align-items: center; justify-content: space-around; gap: var(--md-space-4); min-height: var(--md-target-row); }
.notification-heading { display: flex; align-items: center; justify-content: space-between; }
.session-row { gap: var(--md-space-8); }
.session-row > span:last-child { min-width: 0; flex: 1; }
.session-row small { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.summary-row { display: flex; align-items: center; }
.summary-main { flex: 1; min-width: 0; gap: var(--md-space-12); }
.summary-text { flex: 1; min-width: 0; }
.summary-text > span { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.summary-text small { color: var(--md-on-surface-variant); font-size: var(--md-type-body-small-size); }
.prompt-row > span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.menu-pages { display: flex; align-items: center; justify-content: space-between; padding-top: var(--md-space-8); }
</style>
