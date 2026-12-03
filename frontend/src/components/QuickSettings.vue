<script setup lang="ts">
import {computed, inject, nextTick, onBeforeUnmount, onMounted, ref, useId, watch} from "vue"
import {useRoute, useRouter, type RouteLocationRaw} from "vue-router"
import {CONTAINER_FILTERS as filters} from "../containerFilters"
import {useContainerViews} from "../composables/containerViews"
import {useDashboard} from "../dashboard"
import {liveSessions, recentSessions, type LiveSession} from "../recentSessions"
import StatusChip from "./ui/StatusChip.vue"
import {agentStatus} from "./ui/status"
import type {PromptRef} from "../protocol"
import Icon from "./ui/Icon.vue"
import {sessionLock} from "../sessionLock"
import {CONTENT_WIDTH_RANGE, INTERFACE_SCALES, effectiveTheme, settings, updateSettings, type Theme} from "../settings"
import IconButton from "./ui/IconButton.vue"
import Button from "./ui/Button.vue"
import MenuRow from "./ui/MenuRow.vue"
import Dialog from "./ui/Dialog.vue"
import ReaderShortcuts from "./ReaderShortcuts.vue"
import AccountsView from './AccountsView.vue'
import type {ActionMenuItem, MenuSection} from "../protocol"
import {actionMenuEntries, flatMenuItems, menuRows, type MenuEntry, type MenuSubmenu} from "./ui/menuTree"
import type {IconName} from "./ui/material-symbols/paths"
import MenuRowList from "./MenuRowList.vue"
import EgressPanel from './EgressPanel.vue'
import OrchestrationDialog from './OrchestrationDialog.vue'
import OutboxDialog from './OutboxDialog.vue'
import MountsDialog from './MountsDialog.vue'
import MenuButton from "./ui/MenuButton.vue"
import {activityParts, dashboardNotificationRows, notificationSummary, questionsText, type NotificationFilter} from "../actionNotifications"
import NotificationMark, {type NotificationMarkKind} from "./ui/NotificationMark.vue"
import {cardStatus} from "./ui/status"

// One tap flips dark <-> light; "auto" is resolved to what is shown now. E-ink is chosen in Settings only.
const nextTheme = computed<Theme>(() => effectiveTheme(settings.theme) === "dark" ? "light" : "dark")
const showThemeToggle = computed(() => settings.displayProfile !== "eink" && settings.theme !== "eink")
const scaleIndex = computed(() => INTERFACE_SCALES.indexOf(settings.interfaceScale))
function stepScale(direction: -1 | 1) {
    const scale = INTERFACE_SCALES[scaleIndex.value + direction]
    if (scale !== undefined) updateSettings({interfaceScale: scale})
}
const actionView = ref<'accounts' | 'help' | null>(null)
const shortcutsOpen = ref(false)
function globalAction(id: string) {
    const item = globalItems.value.find(entry => entry.id === id)
    if (!item) return
    void close(false)
    if (item.view === 'notifications') openNotifications('all')
    else if (item.view === 'accounts' || item.view === 'help') actionView.value = item.view
    else dashboard?.runMenuItem(item.id)
}

const props = defineProps<{container?: string | null; context?: "containers" | "container" | "session" | null; session?: {agent: string; models: string[]; id: string} | null; parent?: {label: string; to: RouteLocationRaw}; followCount?: number; followAttention?: boolean; canJumpToEnd?: boolean}>()
const emit = defineEmits<{"jump-to-end": []}>()
const countLabel = computed(() => `${props.followCount} new ${props.followCount === 1 ? "message" : "messages"}`)
// The shared action queue as notifications: the trigger's dot and ring, the
// summary rows that start the menu, and the Notifications row's count.
const notifications = computed(() => dashboard ? dashboardNotificationRows(dashboard.state) : [])
const notificationState = computed(() => notificationSummary(notifications.value, new Set(dashboard?.state.seenNotifications ?? [])))
// Containers whose agent waits for the user (the former front-page banner);
// the read view's More sessions row already counts waiting sessions.
const waitingContainers = computed(() => props.context === "session" ? [] : (dashboard?.state.view?.repos ?? []).flatMap(repo => repo.containers.filter(row => cardStatus(row).status === "waiting").map(row => row.name)))
type SummaryRow = {key: string; title: string; detail: string; mark: NotificationMarkKind} & ({filter: NotificationFilter} | {container: string})
const summaryRows = computed(() => {
    const rows: SummaryRow[] = []
    const state = notificationState.value
    const activity = activityParts(state)
    if (activity.length) {
        rows.push({key: "activity", filter: "all", title: activity.join(" · "), mark: state.running ? "running" : state.failed ? "failed" : state.waiting ? "waiting" : "done",
            detail: notifications.value.filter(row => row.kind !== "question").map(row => row.title).join(" · ")})
    }
    const question = notifications.value.find(row => row.kind === "question")
    if (question) rows.push({key: "questions", filter: "questions", title: questionsText(state.questions), mark: "question", detail: question.target ? `${question.target} · ${question.title}` : question.title})
    const waiting = waitingContainers.value
    if (waiting.length) rows.push({key: "waiting", container: waiting[0]!, mark: "waiting", detail: waiting.join(" · "),
        title: `${waiting.length} ${waiting.length === 1 ? "agent" : "agents"} waiting for you`})
    return rows
})
function openSummary(row: SummaryRow) {
    if ("filter" in row) openNotifications(row.filter)
    else {
        void close(false)
        void router.push({name: "container", params: {name: row.container}})
    }
}
const notificationLabel = computed(() => [...activityParts(notificationState.value), ...(notificationState.value.questions ? [questionsText(notificationState.value.questions)] : [])].join(", "))
function openNotifications(filter: NotificationFilter) {
    if (!dashboard) return
    void close(false)
    dashboard.state.notificationFilter = filter
    dashboard.state.questionQueueOpen = true
}
const notificationsItem = computed(() => globalItems.value.find(item => item.view === "notifications")?.id)
const itemBadges = computed<Record<string, string>>(() => notificationsItem.value && notificationState.value.unread ? {[notificationsItem.value]: String(notificationState.value.unread)} : {})
const baseTriggerLabel = computed(() => props.followCount ? `Quick settings, ${countLabel.value}` : props.canJumpToEnd && props.followAttention ? "Quick settings, following paused" : "Quick settings")
const triggerLabel = computed(() => notificationLabel.value ? `${baseTriggerLabel.value}, ${notificationLabel.value}` : baseTriggerLabel.value)
const jumpEndLabel = computed(() => props.followCount ? `Jump to end, ${countLabel.value}` : "Jump to end")
const route = useRoute()
const router = useRouter()
const dashboard = useDashboard()
const containerItems = computed(() => props.container ? dashboard?.state.actionMenus[props.container] ?? [] : [])
const mountsOpen = ref(false)
const outboxOpen = ref(false)
const egressOpen = ref(false)
const orchestrationOpen = ref(false)
const {openView} = useContainerViews()
// View items (Files, Sessions) open even when commands are disabled; the
// server then sends nothing else for a container.
function containerAction(id: string) {
    const item = flatMenuItems(containerItems.value).find(entry => entry.id === id)
    if (!dashboard || !item || item.disabled) return
    void close(false)
    if (item.view === 'mounts') mountsOpen.value = true
    else if (item.view === 'outbox') outboxOpen.value = true
    else if (item.view === 'egress') egressOpen.value = true
    else if (item.view === 'orchestration') orchestrationOpen.value = true
    else if (!openView(props.container!, item) && !dashboard.state.actionsDisabled) dashboard.runMenuItem(item.id)
}
// The System group (Stop all, Resume) belongs to the front page only.
const globalItems = computed(() => dashboard && !dashboard.state.actionsDisabled ? (dashboard.state.globalActions ?? []).filter(item => props.context === "containers" || item.section !== SYSTEM_SECTION.path) : [])
// "System" and "Settings" are the global menu's server sections that hold
// local rows too; described here as well so those rows keep their groups
// before the first menus message (or when commands are disabled).
const SYSTEM_SECTION: MenuSection = {path: "System", label: "System", icon: "stop-all", kind: "group"}
const SETTINGS_SECTION: MenuSection = {path: "Settings", label: "", icon: "settings", kind: "group"}
const sections = computed(() => {
    const known = dashboard?.state.menuSections ?? []
    return [...known, ...[SYSTEM_SECTION, SETTINGS_SECTION].filter(local => !known.some(section => section.path === local.path))]
})
// Panel rows that are not server items: their values cannot collide with the
// server's opaque ids (URL-safe tokens never contain ":").
const LOCAL_FILTER = "local:filter"
const LOCAL_SETTINGS = "local:settings"
const LOCAL_SHORTCUTS = "local:shortcuts"
const LOCAL_LOCK = "local:lock"
const currentFilter = computed(() => filters.find(filter => filter.value === settings.containerFilter) ?? filters[0])
const localIcons = computed<Record<string, IconName>>(() => ({[LOCAL_FILTER]: currentFilter.value.icon, [LOCAL_SETTINGS]: "settings", [LOCAL_SHORTCUTS]: "keyboard", [LOCAL_LOCK]: "lock"}))
function withLocalIcons(entries: MenuEntry[]): MenuEntry[] {
    return entries.map(entry => entry.kind === "group" || entry.kind === "submenu" ? {...entry, items: withLocalIcons(entry.items)}
        : Object.hasOwn(localIcons.value, entry.value) ? {...entry, icon: localIcons.value[entry.value]} : entry)
}
// The dashboard's global menu: System (the filter, then the server's
// all-container actions), the views, then the settings group with Settings and
// Keyboard shortcuts placed before Help.
// Lock now (#206) only while this session has a lock: the store's word, not a guess.
const hasLock = computed(() => sessionLock.state.available && (sessionLock.state.status?.state ?? "none") !== "none")
const dashboardRows = computed(() => {
    const local = (id: string, label: string, section: string): ActionMenuItem => ({id, label, section, danger: false})
    const items = [...globalItems.value]
    const help = items.findIndex(item => item.view === "help")
    items.splice(help < 0 ? items.length : help, 0, local(LOCAL_SETTINGS, "Settings", SETTINGS_SECTION.path),
        ...(hasLock.value ? [local(LOCAL_LOCK, "Lock now", SETTINGS_SECTION.path)] : []),
        local(LOCAL_SHORTCUTS, "Keyboard shortcuts", SETTINGS_SECTION.path))
    if (props.context === "containers") items.unshift(local(LOCAL_FILTER, `Show: ${currentFilter.value.label}`, SYSTEM_SECTION.path))
    return menuRows(withLocalIcons(actionMenuEntries(items, sections.value)))
})
const localAttrs = {[LOCAL_FILTER]: {"data-action": "filter"}, [LOCAL_SETTINGS]: {class: "settings-action"}}
function selectMain(value: string) {
    if (value === LOCAL_FILTER) void setView("filter")
    else if (value === LOCAL_SETTINGS) showSettings()
    else if (value === LOCAL_SHORTCUTS) showShortcuts()
    else if (value === LOCAL_LOCK) lockNow()
    else globalAction(value)
}
function selectFilter(value: typeof filters[number]["value"]) {
    updateSettings({containerFilter: value})
    void setView("main")
}
// The read view's Container › and Actions › submenus drill in place; `path`
// names the nested submenus entered below the root.
const submenu = ref<{root: "container" | "global"; path: string[]}>({root: "container", path: []})
const submenuRoot = computed(() => submenu.value.root === "container"
    ? {label: "Container", entries: actionMenuEntries(containerItems.value, sections.value)}
    : {label: "Actions", entries: actionMenuEntries(globalItems.value, sections.value)})
const submenuLevel = computed(() => {
    let level = submenuRoot.value
    for (const label of submenu.value.path) {
        const next = level.entries.flatMap(function find(entry): MenuSubmenu[] {
            return entry.kind === "submenu" ? (entry.label === label ? [entry] : []) : entry.kind === "group" ? entry.items.flatMap(find) : []
        })[0]
        if (!next) break
        level = {label: next.label, entries: next.items}
    }
    return {label: level.label, rows: menuRows(level.entries)}
})
function selectSubmenu(value: string) {
    if (submenu.value.root === "container") containerAction(value)
    else globalAction(value)
}
function openSubmenu(root: "container" | "global") {
    submenu.value = {root, path: []}
    void setView("submenu")
}
async function enterSubmenu(label: string) {
    submenu.value.path.push(label)
    await refreshView('[data-action="back"]')
}
async function leaveSubmenu() {
    const label = submenu.value.path.pop()
    if (label === undefined) return setView("main")
    await refreshView(`[data-submenu="${CSS.escape(label)}"]`)
}
async function refreshView(selector: string) {
    page.value = 0
    await nextTick()
    paginate()
    panel()?.querySelector<HTMLElement>(selector)?.focus()
}
const live = computed(() => liveSessions(dashboard?.state.view ?? null))
const current = computed(() => route.params.prefix && route.params.agent && route.params.sessionId ? {prefix: String(route.params.prefix), agent: String(route.params.agent), id: String(route.params.sessionId)} : null)
const recent = computed(() => recentSessions(live.value, current.value))
const waiting = computed(() => live.value.filter(s => s.state === "waiting").length)
const groups = computed(() => (["waiting", "busy", "idle"] as const).map(state => ({state, label: state === "busy" ? "Working" : state === "waiting" ? "Waiting" : "Idle", sessions: live.value.filter(s => s.state === state)})).filter(group => group.sessions.length))
function isCurrent(session: LiveSession) { return !!current.value && session.prefix === current.value.prefix && session.agent === current.value.agent && session.id === current.value.id }
function openSession(session: LiveSession) {
    void close(false)
    void router.push({name: "session", params: {prefix: session.prefix, agent: session.agent, sessionId: session.id}})
}
const openSettings = inject<(trigger: HTMLElement | null) => void>("open-settings", () => {})
const jumpContext = inject<{prompts: () => PromptRef[]; select: (target: string) => void; register: (opener: ((origin: HTMLElement | null) => void) | null) => void} | null>("quick-jump", null)
// The open session, when it is live: only a live session has a window to close.
const closable = computed(() => current.value ? live.value.find(s => isCurrent(s)) ?? null : null)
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
type View = "main" | "jump" | "sessions" | "filter" | "submenu" | "close"
const view = ref<View>("main")
const prompts = computed(() => view.value === "jump" ? jumpContext?.prompts() ?? [] : [])
let openingOrigin: HTMLElement | null = null
const RETURN_TO: Record<View, string> = {
    main: '[data-action="jump"]', jump: '[data-action="jump"]', sessions: '[data-action="sessions"]', filter: '[data-action="filter"]', submenu: "", close: '[data-action="close-session"]',
}
async function setView(next: View) {
    const returning = view.value
    view.value = next
    page.value = 0
    await nextTick()
    paginate()
    const origin = returning === "submenu" ? `[data-action="${submenu.value.root === "container" ? "container-actions" : "global-actions"}"]` : RETURN_TO[returning]
    const target = panel()?.querySelector<HTMLElement>(next !== "main" ? '[data-action="back"]' : origin)
    if (next === "main" && target) {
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
const openShortcuts = inject<(origin: HTMLElement | null) => void>("open-shortcuts", () => {})
function showShortcuts() {
    void close(false)
    openShortcuts(trigger.value)
}
// The same path as Settings' Lock now: the store flips to locked and the app's
// lock binding routes to /locked. A failure leaves the dashboard as it was.
function lockNow() {
    void close(false)
    void sessionLock.lockNow()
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
    const guard = document.querySelector(".bottom-guard")?.getBoundingClientRect().height ?? 32
    const viewport = window.visualViewport
    const bottom = viewport ? viewport.offsetTop + viewport.height : window.innerHeight
    const scale = parseFloat(getComputedStyle(document.documentElement).zoom) || 1
    element.style.maxHeight = `${Math.max(1, (bottom - element.getBoundingClientRect().top - guard) / scale)}px`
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
        - guard - inset * scale - (controls?.getBoundingClientRect().height ?? 0))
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
const menuRowsKey = computed(() => JSON.stringify([view.value === "main" ? dashboardRows.value.length + summaryRows.value.length : 0, view.value === "submenu" ? submenuLevel.value.rows.length : 0, containerItems.value.length, globalItems.value.length]))
const sessionRowsKey = computed(() => JSON.stringify((view.value === "sessions" ? groups.value.flatMap(group => group.sessions) : view.value === "main" ? recent.value : []).map(s => [s.prefix, s.agent, s.id, s.state])))
const promptRowsKey = computed(() => JSON.stringify(prompts.value.map(prompt => prompt.id)))
watch(() => [sessionRowsKey.value, promptRowsKey.value, menuRowsKey.value, props.canJumpToEnd, props.followCount, props.followAttention, settings.showTitleBar], () => {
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
    if (restoreOnClose) (openingOrigin ?? trigger.value)?.focus({preventScroll: true})
    openingOrigin = null
}
watch(open, async value => {
    if (!value) { view.value = "main"; return }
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
function onKey(event: KeyboardEvent) {
    if (!open.value) return
    if (event.key === "Escape" && view.value !== "main") {
        event.preventDefault()
        event.stopImmediatePropagation()
        void (view.value === "submenu" ? leaveSubmenu() : setView("main"))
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
    window.addEventListener("keydown", onKey, true)
    window.addEventListener("resize", paginate)
})
onBeforeUnmount(() => {
    jumpContext?.register(null)
    window.removeEventListener("keydown", onKey, true)
    window.removeEventListener("resize", paginate)
})
</script>

<template>
    <div class="quick-settings">
        <Dialog v-model:open="open" title="Quick settings" placement="popover" preserve-scroll hide-header
            :id="panelId" class="quick-panel" aria-label="Quick settings" @close-auto-focus="returnFocus" @positioned="paginate">
        <template #trigger><MenuButton ref="triggerButton" :label="triggerLabel" class="quick-trigger" :severity="notificationState.severity" :running="notificationState.running > 0"
            :variant="settings.showTitleBar ? 'text' : 'tonal'" aria-haspopup="dialog" :aria-expanded="open" /></template>

            <template v-if="view === 'main'">
            <div v-if="context === 'container' && containerItems.length" role="group" aria-label="Page context" class="context-start">
                <MenuRow action type="button" class="menu-row submenu-row" icon="deployed-code" data-action="container-actions" @click="openSubmenu('container')"><span class="submenu-label">Container</span><Icon name="forward" size="small" /></MenuRow>
            </div>
            <div v-if="summaryRows.length" role="group" aria-label="Notifications summary">
                <MenuRow v-for="row in summaryRows" :key="row.key" action type="button" class="menu-row summary-row" :data-summary="row.key" @click="openSummary(row)">
                    <NotificationMark :kind="row.mark" />
                    <span class="summary-text"><span>{{ row.title }}</span><small>{{ row.detail }}</small></span><Icon name="forward" size="small" />
                </MenuRow>
            </div>
            <div role="group" aria-label="Display shortcuts" class="menu-row display-shortcuts">
                <IconButton v-if="showThemeToggle" icon="theme-toggle" :label="`Theme: ${settings.theme}. Switch to ${nextTheme}`" @click="updateSettings({theme: nextTheme})" />
                <IconButton icon="remove" :label="`Interface scale: ${settings.interfaceScale}%. Decrease scale`" :disabled="scaleIndex === 0" @click="stepScale(-1)" />
                <IconButton icon="add" :label="`Interface scale: ${settings.interfaceScale}%. Increase scale`" :disabled="scaleIndex === INTERFACE_SCALES.length - 1" @click="stepScale(1)" />
            </div>
            <label v-if="context === 'session'" class="menu-row content-width">
                <span>Content width: {{ settings.contentWidth === 'full' ? 'Full width' : `${settings.contentWidth} characters` }}</span>
                <input type="range" aria-label="Content width" :min="CONTENT_WIDTH_RANGE.min" :max="CONTENT_WIDTH_RANGE.max" :step="CONTENT_WIDTH_RANGE.step"
                    :value="settings.contentWidth === 'full' ? CONTENT_WIDTH_RANGE.max : settings.contentWidth"
                    @input="updateSettings({contentWidth: Number(($event.target as HTMLInputElement).value) === CONTENT_WIDTH_RANGE.max ? 'full' : Number(($event.target as HTMLInputElement).value)})" />
            </label>
            <template v-if="context === 'session'">
                <div role="group" aria-label="Sessions">
                    <MenuRow v-for="(session, index) in recent" :key="`${session.prefix}:${session.agent}:${session.id}`" action type="button" class="menu-row session-row" :section-start="index === 0" @click="openSession(session)">
                        <StatusChip v-bind="agentStatus(session.state)!" icon-only aria-hidden="true" /><span><span>{{ session.title }}</span> <small>{{ session.container }} · {{ agentStatus(session.state)?.label }}</small></span>
                    </MenuRow>
                    <MenuRow action type="button" class="menu-row" icon="chat" data-action="sessions" :section-start="!recent.length" @click="setView('sessions')">More sessions <span v-if="waiting" class="waiting-badge">{{ waiting }} waiting</span></MenuRow>
                    <MenuRow v-if="!settings.showTitleBar && canJumpToEnd" action type="button" class="menu-row" icon="end" :aria-label="jumpEndLabel" @click="close(); emit('jump-to-end')">{{ jumpEndLabel }}</MenuRow>
                    <MenuRow action type="button" class="menu-row" icon="jump" data-action="jump" @click="showJump">Jump to…</MenuRow>
                    <MenuRow v-if="closable && dashboard && !dashboard.state.actionsDisabled" action type="button" class="menu-row" icon="close" data-action="close-session" @click="closeNotice = null; setView('close')">Close session…</MenuRow>
                </div>
                <MenuRow v-if="containerItems.length" action type="button" class="menu-row submenu-row" icon="deployed-code" data-action="container-actions" section-start @click="openSubmenu('container')"><span class="submenu-label">Container</span><Icon name="forward" size="small" /></MenuRow>
                <MenuRow v-if="globalItems.length" action type="button" class="menu-row submenu-row" icon="menu" data-action="global-actions" :section-start="!containerItems.length" @click="openSubmenu('global')"><span class="submenu-label">Actions</span><Icon name="forward" size="small" /></MenuRow>
                <MenuRow action type="button" class="menu-row settings-action" icon="settings" section-start @click="showSettings">Settings</MenuRow>
                <MenuRow v-if="hasLock" action type="button" class="menu-row" icon="lock" data-action="lock-now" @click="lockNow">Lock now</MenuRow>
                <MenuRow action type="button" class="menu-row" icon="keyboard" @click="showShortcuts">Keyboard shortcuts</MenuRow>
            </template>
            <MenuRowList v-else :rows="dashboardRows" leading-divider :item-attrs="localAttrs" :item-badges="itemBadges" @select="selectMain" />
            </template>
            <template v-else-if="view === 'jump'">
                <MenuRow action type="button" class="menu-row" data-action="back" @click="setView('main')"><Icon name="back" /> Jump to</MenuRow>
                <MenuRow action type="button" class="menu-row" icon="start" @click="selectJump('start')">Start</MenuRow>
                <MenuRow action type="button" class="menu-row" icon="chat" @click="selectJump('latest')">Latest answer</MenuRow>
                <MenuRow action type="button" class="menu-row" icon="end" @click="selectJump('end')">End</MenuRow>
                <MenuRow v-for="prompt in prompts" :key="prompt.id" action type="button" class="menu-row prompt-row" :title="prompt.text" @click="selectJump(`entry:${prompt.id}`)"><span>{{ prompt.text }}</span></MenuRow>
            </template>
            <template v-else-if="view === 'close'">
                <MenuRow action type="button" class="menu-row" data-action="back" @click="setView('main')"><Icon name="back" /> Close session</MenuRow>
                <p class="menu-row">Close this session? Its agent ends; the transcript stays readable.</p>
                <p v-if="closeNotice" class="menu-row" role="alert">{{ closeNotice }}</p>
                <div class="menu-row"><Button variant="danger" data-action="confirm-close-session" :disabled="closing || !closable" @click="closeSession">Close session</Button></div>
            </template>
            <template v-else-if="view === 'submenu'">
                <MenuRow action type="button" class="menu-row" data-action="back" @click="leaveSubmenu"><Icon name="back" /> {{ submenuLevel.label }}</MenuRow>
                <MenuRowList :rows="submenuLevel.rows" @select="selectSubmenu" @open="enterSubmenu" />
            </template>
            <template v-else-if="view === 'filter'">
                <MenuRow action type="button" class="menu-row" data-action="back" @click="setView('main')"><Icon name="back" /> Show</MenuRow>
                <div role="group" aria-label="Container filter">
                    <MenuRow action v-for="filter in filters" :key="filter.value" type="button" class="menu-row" :icon="filter.icon" :selected="settings.containerFilter === filter.value"
                        :aria-label="filter.label" :title="filter.label" :aria-pressed="settings.containerFilter === filter.value"
                        @click="selectFilter(filter.value)">{{ filter.label }}</MenuRow>
                </div>
            </template>
            <template v-else>
                <MenuRow action type="button" class="menu-row" data-action="back" @click="setView('main')"><Icon name="back" /> More sessions</MenuRow>
                <template v-for="group in groups" :key="group.state">
                    <MenuRow class="menu-row" role="heading" aria-level="2">{{ group.label }}</MenuRow>
                    <MenuRow v-for="session in group.sessions" :key="`${session.prefix}:${session.agent}:${session.id}`" action type="button" class="menu-row session-row" :current="isCurrent(session)" @click="openSession(session)">
                        <StatusChip v-bind="agentStatus(session.state)!" icon-only aria-hidden="true" /><span><span>{{ session.title }}</span> <small>{{ session.container }} · {{ agentStatus(session.state)?.label }}</small></span>
                    </MenuRow>
                </template>
            </template>
            <nav class="menu-pages" hidden aria-label="Settings pages">
                <IconButton label="Previous settings page" :disabled="page === 0" @click="turn(-1)" icon="page-up" />
                <span role="status">{{ page + 1 }} / {{ pageCount }}</span>
                <IconButton label="Next settings page" :disabled="page === pageCount - 1" @click="turn(1)" icon="page-down" />
            </nav>
        </Dialog>
        <Dialog :open="actionView !== null" :title="actionView === 'accounts' ? 'Accounts' : 'Help'" :close-label="actionView === 'accounts' ? 'Close Accounts' : 'Close Help'" :aria-label="actionView === 'accounts' ? 'Accounts' : 'Help'" @update:open="value => { if (!value) actionView = null }">
            <AccountsView v-if="actionView === 'accounts'" />
            <template v-else>
                <MenuRow action type="button" @click="actionView = null; shortcutsOpen = true">Keyboard shortcuts</MenuRow>
                <p><a href="https://jailbee.gisgro.io/docs/web-dashboard/" target="_blank" rel="noopener noreferrer">Web dashboard documentation</a></p>
            </template>
        </Dialog>
        <Dialog v-if="container" v-model:open="egressOpen" :title="`Egress for ${container}`" :aria-label="`Egress for ${container}`" close-label="Close egress" placement="drawer">
            <EgressPanel v-if="egressOpen" :name="container" @launched="egressOpen = false" />
        </Dialog>
        <MountsDialog v-if="container" v-model:open="mountsOpen" :name="container" />
        <OutboxDialog v-if="container" v-model:open="outboxOpen" :name="container" />
        <OrchestrationDialog v-if="container" v-model:open="orchestrationOpen" :name="container" />
        <ReaderShortcuts v-model:open="shortcutsOpen" />
        <span v-if="!settings.showTitleBar && canJumpToEnd && (followCount || followAttention)" class="follow-count" :class="{attention: followAttention}" aria-hidden="true">{{ followCount || "" }}</span>
    </div>
</template>

<style scoped>
.quick-settings { position: relative; flex: none; z-index: var(--md-layer-sticky); margin-left: auto; }
.quick-settings:not(.title-menu) { position: fixed; top: calc(var(--app-banner-height, 0) + var(--quick-trigger-top)); right: var(--md-space-12); }
.follow-count { position: absolute; top: 0; right: 0; pointer-events: none; min-width: var(--md-space-16); text-align: center; border-radius: var(--md-shape-full); background: var(--md-surface-container-highest); color: var(--md-on-surface); font-size: var(--md-type-label-small-size); }
.follow-count.attention { min-height: var(--md-space-16); border: 1px solid var(--md-on-surface); background: var(--md-primary); color: var(--md-on-primary); }
.menu-row[hidden], .menu-pages[hidden] { display: none; }
.context-start { border-bottom: 1px solid var(--md-outline-variant); }
.content-width { display: flex; align-items: center; justify-content: space-around; gap: var(--md-space-4); min-height: var(--md-target-row); }
.display-shortcuts { display: flex; align-items: center; justify-content: space-around; gap: var(--md-space-4); min-height: var(--md-target-row); }
.session-row { gap: var(--md-space-8); }
.session-row > span:last-child { min-width: 0; flex: 1; }
.session-row > span:last-child > span, .session-row small { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.waiting-badge { margin-left: auto; padding: var(--md-space-4) var(--md-space-8); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-full); background: var(--md-primary-container); color: var(--md-on-primary-container); font-size: var(--md-type-label-small-size); white-space: nowrap; }
.submenu-label { flex: 1; min-width: 0; }
.summary-row { gap: var(--md-space-12); }
.summary-text { flex: 1; min-width: 0; }
.summary-text > span, .summary-text small { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.summary-text small { color: var(--md-on-surface-variant); font-size: var(--md-type-body-small-size); }
.prompt-row > span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.menu-pages { display: flex; align-items: center; justify-content: space-between; padding-top: var(--md-space-8); }
</style>
