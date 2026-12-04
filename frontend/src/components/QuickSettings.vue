<script setup lang="ts">
import {computed, inject, nextTick, onBeforeUnmount, onMounted, provide, ref, useId, watch} from "vue"
import {useRoute, useRouter, type RouteLocationRaw} from "vue-router"
import {CONTAINER_FILTERS as filters} from "../containerFilters"
import {useContainerViews} from "../composables/containerViews"
import {useAgentSessionStart} from "../composables/useAgentSessionStart"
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
import {sessionLock} from "../sessionLock"
import {CONTENT_WIDTH_RANGE, INTERFACE_SCALES, effectiveTheme, settings, updateSettings, type Theme} from "../settings"
import IconButton from "./ui/IconButton.vue"
import Button from "./ui/Button.vue"
import MenuRow from "./ui/MenuRow.vue"
import Dialog from "./ui/Dialog.vue"
import ReaderShortcuts from "./ReaderShortcuts.vue"
import AccountsView from './AccountsView.vue'
import type {MenuSection} from "../protocol"
import {actionMenuEntries, flatMenuItems, menuRows, type MenuSubmenu} from "./ui/menuTree"
import MenuRowList from "./MenuRowList.vue"
import EgressPanel from './EgressPanel.vue'
import OrchestrationDialog from './OrchestrationDialog.vue'
import OutboxDialog from './OutboxDialog.vue'
import MountsDialog from './MountsDialog.vue'
import MenuButton from "./ui/MenuButton.vue"
import {activityParts, dashboardNotificationRows, notificationSummary, questionsText, type NotificationFilter} from "../actionNotifications"
import NotificationMark, {type NotificationMarkKind} from "./ui/NotificationMark.vue"
import {cardStatus} from "./ui/status"
import QuotaRow from './ui/QuotaRow.vue'
import {quotaForContext, quotaWarning} from '../quota'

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

const displayContainer = (name: string) => containerName(dashboard?.state.view, name, true)
const props = defineProps<{container?: string | null; context?: "containers" | "container" | "session" | null; session?: {agent: string; profile?: string | null; models: string[]; id: string} | null; parent?: {label: string; to: RouteLocationRaw}; followCount?: number; followAttention?: boolean; canJumpToEnd?: boolean}>()
const emit = defineEmits<{"jump-to-end": []}>()
const countLabel = computed(() => `${props.followCount} new ${props.followCount === 1 ? "message" : "messages"}`)
// The shared action queue supplies the trigger's dot/ring and summary rows.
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
    if (question) rows.push({key: "questions", filter: "questions", title: questionsText(state.questions), mark: "question", detail: question.target ? `${displayContainer(question.target)} · ${question.title}` : question.title})
    const waiting = waitingContainers.value
    if (waiting.length) rows.push({key: "waiting", container: waiting[0]!, mark: "waiting", detail: waiting.map(displayContainer).join(" · "),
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
const itemBadges = computed<Record<string, string>>(() => {
    const badges: Record<string, string> = {}
    const sessions = flatMenuItems(contextItems.value).find(item => item.view === 'more-sessions')
    const waiting = live.value.filter(session => session.state === 'waiting').length
    if (sessions && waiting) badges[sessions.id] = `${waiting} waiting`
    return badges
})
const baseTriggerLabel = computed(() => props.followCount ? `Quick settings, ${countLabel.value}` : props.canJumpToEnd && props.followAttention ? "Quick settings, following paused" : "Quick settings")
const triggerLabel = computed(() => [baseTriggerLabel.value, notificationLabel.value, quotaHigh.value ? 'Quota at or above 90%' : '', dashboard && props.container && busyContainer(dashboard.state, props.container) ? 'container working' : ''].filter(Boolean).join(', '))
const route = useRoute()
const router = useRouter()
const dashboard = useDashboard()
const compactActions = useContextActions()
provide('compact-context-actions', compactActions)
const containerItems = computed(() => props.container ? dashboard?.state.actionMenus[props.container] ?? [] : [])
const containerRow = computed(() => dashboard?.state.view?.repos.flatMap(repo => repo.containers).find(row => row.name === props.container))
const quotaContainer = computed(() => props.context === 'container' || props.context === 'session' ? props.container ?? null : null)
const quotaAgent = computed(() => {
    if (props.context === 'session') return props.session?.profile ? 'codex' : props.session?.agent ?? null
    // Account membership is resolved on the host; runner descriptions are display text.
    return null
})
const quotaRows = computed(() => {
    if ((props.context === 'container' || props.context === 'session') && !quotaContainer.value) return []
    const repoContainers = props.context === 'containers' && (route.name === 'repo' || route.name === 'repo-sessions')
        ? dashboard?.state.view?.repos.find(repo => repo.prefix === route.params.prefix)?.containers.map(row => row.name) ?? []
        : undefined
    return quotaForContext(dashboard?.state.view?.quota ?? [], quotaContainer.value, quotaAgent.value, repoContainers)
})
const quotaClock = ref(Date.now())
let quotaTimer: ReturnType<typeof setTimeout> | undefined
const quotaHigh = computed(() => { quotaClock.value; return quotaWarning(dashboard?.state.view?.quota ?? [], quotaContainer.value, quotaAgent.value) })
watch([quotaRows, quotaClock], () => {
    clearTimeout(quotaTimer)
    const now = Date.now()
    const resets = quotaContainer.value ? quotaRows.value.flatMap(row => row.windows)
        .filter(window => window.used_percentage >= 90)
        .map(window => Date.parse(window.resets_at)).filter(reset => reset > now) : []
    if (resets.length) {
        const delay = Math.min(Math.min(...resets) - now, 2147483647)
        quotaTimer = setTimeout(() => { quotaClock.value = Date.now() }, delay)
    }
}, {immediate: true})
function openAccounts() { void close(false); actionView.value = 'accounts' }
const mountsOpen = ref(false)
const mountsTarget = ref('')
const outboxOpen = ref(false)
// A container name or a bare repository prefix (the repository Outbox).
const outboxTarget = ref('')
const egressOpen = ref(false)
const egressTarget = ref('')
const orchestrationOpen = ref(false)
const {openView} = useContainerViews()
const {restart} = useAgentSessionStart(() => props.container || '')
// View items (Files, Sessions) open even when commands are disabled; the
// server then sends nothing else for a container.
function containerAction(id: string) {
    const item = flatMenuItems(contextItems.value).find(entry => entry.id === id)
    if (!dashboard || !item) return
    void close(false)
    if (item.view === 'mounts') { mountsTarget.value = item.target || props.container!; mountsOpen.value = true }
    else if (item.view === 'outbox') { outboxTarget.value = (item.target || props.container!).replace(/^repo:/, ''); outboxOpen.value = true }
    else if (item.view === 'egress') egressOpen.value = true
    else if (item.view === 'orchestration') orchestrationOpen.value = true
    else if (!openView(props.container!, item)) {
        if (dashboard.state.actionsDisabled) dashboard.reportActionNotice('Actions are unavailable.')
        else dashboard.runMenuItem(item.id)
    }
}
// The System group (Stop all, Resume) belongs to the front page only.
const globalItems = computed(() => flatMenuItems(dashboard?.state.globalActions ?? []))
const repositoryPrefix = computed(() => String(route.params.prefix ?? dashboard?.state.view?.repos.find(repo => repo.containers.some(row => row.name === props.container))?.prefix ?? ''))
const contextItems = computed(() => props.context === 'session'
    ? dashboard?.state.sessionMenus?.[props.container || `repo:${repositoryPrefix.value}`] ?? []
    : props.context === 'container' ? containerItems.value
    : route.name === 'repo' ? dashboard?.state.repositoryMenus[repositoryPrefix.value] ?? []
    : dashboard?.state.globalActions ?? [])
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
const currentFilter = computed(() => filters.find(filter => filter.value === settings.containerFilter) ?? filters[0])
// Lock now (#206) only while this session has a lock: the store's word, not a guess.
const hasLock = computed(() => sessionLock.state.available && (sessionLock.state.status?.state ?? "none") !== "none")
const ownSessionItems = computed(() => dashboard?.state.ownSessionMenus?.[props.container || `repo:${repositoryPrefix.value}`] ?? [])
const selectableItems = computed(() => flatMenuItems([...ownSessionItems.value, ...contextItems.value]))
const recentEntries = computed(() => recent.value.map(session => ({value: `recent:${session.prefix}:${session.agent}:${session.id}`, label: session.title})))
function decorateSessionEntries(entries: import('./ui/menuTree').MenuEntry[]): import('./ui/menuTree').MenuEntry[] {
    return entries.flatMap<import('./ui/menuTree').MenuEntry>(entry => {
        if (entry.kind === 'group' || entry.kind === 'submenu') {
            const children = decorateSessionEntries(entry.items)
            return [{...entry, items: entry.kind === 'submenu' && entry.label === 'Session' ? [...children, ...recentEntries.value] : children}]
        }
        const item = selectableItems.value.find(item => item.id === entry.value)
        if (item?.view === 'lock' && !hasLock.value) return []
        if ((item?.view === 'close-session' || item?.view === 'restart-session' && item.context === 'session') && !closable.value) return []
        if (item?.view === 'jump-end') {
            return [{...entry, label: props.followCount ? `Jump to end, ${countLabel.value}` : 'Jump to end'}]
        }
        return [entry]
    })
}
const contextEntries = computed(() => decorateSessionEntries(actionMenuEntries(contextItems.value, sections.value)))
const sessionEntries = computed(() => [
    ...decorateSessionEntries(actionMenuEntries(ownSessionItems.value, sections.value)),
    ...recentEntries.value,
])
const dashboardRows = computed(() => menuRows(contextEntries.value))
const sessionQuickRows = computed(() => props.context === 'session' ? dashboardRows.value.filter(row => row.kind === 'quick') : [])
const remainingRows = computed(() => props.context === 'session' ? dashboardRows.value.filter(row => row.kind !== 'quick') : dashboardRows.value)
const localAttrs = computed<Record<string, Record<string, string>>>(() => {
    const result: Record<string, Record<string, string>> = {}
    for (const item of selectableItems.value) {
        const attrs: Record<string, string> = {}
        if (item.view === 'settings') attrs.class = 'settings-action'
        const action = ({'more-sessions': 'sessions', 'close-session': 'close-session', jump: 'jump', lock: 'lock-now'} as Record<string, string>)[item.view ?? '']
        if (action) attrs['data-action'] = action
        result[item.id] = attrs
    }
    return result
})
function selectFilter(value: typeof filters[number]["value"]) {
    updateSettings({containerFilter: value})
    void setView("main")
}
// The read view's Container › and Actions › submenus drill in place; `path`
// names the nested submenus entered below the root.
const submenu = ref<{root: "container" | "global"; path: string[]}>({root: "container", path: []})
const submenuRoot = computed(() => ({label: 'Context', entries: contextEntries.value}))
const sessionMenu = ref(false)
const submenuLevel = computed(() => {
    if (sessionMenu.value) return {label: 'Session', rows: menuRows(sessionEntries.value)}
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
defineExpose({selectContext, openContext})
async function openContext(value: string) {
    sessionMenu.value = true
    open.value = true
    await nextTick()
    selectContext(value)
}
function selectSubmenu(value: string) { selectContext(value) }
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
        if (item.context !== 'container' && !target) {
            if (dashboard) dashboard.reportActionNotice('The session is unavailable; refresh and try again.')
            return
        }
        void close(false)
        void restart(item.context === 'container' ? {menuId: item.id} : {sessionId: target!.id})
        return
    }
    if (item.view === 'close-session') { closeNotice.value = null; void setView('close'); return }
    if (item.view === 'jump-end') { void close(); emit('jump-to-end'); return }
    if (item.view === 'settings') { showSettings(); return }
    if (item.view === 'shortcuts') { showShortcuts(); return }
    if (item.view === 'lock') { if (hasLock.value) lockNow(); return }
    if (item.view === 'session-history') { void close(false); void router.push({name: 'repo-sessions', params: {prefix: item.target?.replace(/^repo:/, '') || repositoryPrefix.value}}); return }
    if (item.view === 'egress') { egressTarget.value = item.target || props.container || ''; void close(false); egressOpen.value = true; return }
    if (item.view === 'outbox') { outboxTarget.value = (item.target || props.container || '').replace(/^repo:/, ''); void close(false); outboxOpen.value = true; return }
    if (item.view === 'mounts') { mountsTarget.value = item.target || props.container || ''; void close(false); mountsOpen.value = true; return }
    if (item.context === 'global') { globalAction(value); return }
    if (item.context === 'repository') { void close(false); dashboard?.runMenuItem(value); return }
    containerAction(value)
}
async function enterSubmenu(label: string) {
    submenu.value.path.push(label)
    await refreshView('[data-action="back"]')
}
async function leaveSubmenu() {
    const label = submenu.value.path.pop()
    if (!submenu.value.path.length) {
        await setView('main')
        const origin = panel()?.querySelector<HTMLElement>(`[data-submenu="${CSS.escape(label ?? '')}"]`)
        const originPage = pages.findIndex(rows => origin && rows.includes(origin))
        if (originPage >= 0) { page.value = originPage; showPage() }
        origin?.focus()
        return
    }
    await refreshView(`[data-submenu="${CSS.escape(label ?? '')}"]`)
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
    submenu.value = {root: 'container', path: []}
    view.value = 'submenu'
    open.value = true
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
    const sessionReturn = next === 'main' && ['jump', 'sessions', 'close'].includes(returning) && props.context === 'session'
    if (sessionReturn) { next = 'submenu'; submenu.value.path = ['Session'] }
    view.value = next
    page.value = 0
    await nextTick()
    paginate()
    const origin = returning === "submenu" ? `[data-action="${submenu.value.root === "container" ? "container-actions" : "global-actions"}"]` : RETURN_TO[returning]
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
    const rows = Array.from(element.querySelectorAll<HTMLElement>(".menu-row, .ui-menu-quick-actions"))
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
const menuRowsKey = computed(() => JSON.stringify([view.value === "main" ? dashboardRows.value.length + summaryRows.value.length + quotaRows.value.length : 0, view.value === "submenu" ? submenuLevel.value.rows.length : 0, containerItems.value.length, globalItems.value.length]))
const sessionRowsKey = computed(() => JSON.stringify((view.value === "sessions" ? groups.value.flatMap(group => group.sessions) : ['main', 'submenu'].includes(view.value) ? recent.value : []).map(s => [s.prefix, s.agent, s.id, s.state, s.title])))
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
    const origin = openingOrigin ?? trigger.value
    if (restoreOnClose) requestAnimationFrame(() => { origin?.focus({preventScroll: true}) })
    openingOrigin = null
}
watch(open, async value => {
    if (!value) { view.value = "main"; statusHeader.value = ''; sessionMenu.value = false; submenu.value.path = []; return }
    dashboard?.refreshQuota()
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
    if (event.key === 'Escape' && statusHeader.value) { event.preventDefault(); event.stopImmediatePropagation(); void close(); return }
    const rows = Array.from(panel()?.querySelectorAll<HTMLElement>('.menu-row, .ui-menu-quick-chip') ?? []).filter(row => !row.closest('[hidden]') && row.matches('button:not(:disabled), a[href]'))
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
    statusMenu?.register(openStatus)
    window.addEventListener("keydown", onKey, true)
    window.addEventListener("resize", paginate)
})
onBeforeUnmount(() => {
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
        <template #trigger><MenuButton ref="triggerButton" :label="triggerLabel" class="quick-trigger" title="Context menu (Ctrl+K / Cmd+K)" :severity="notificationState.severity || (quotaHigh ? 'attention' : undefined)" :running="notificationState.running > 0 || !!(dashboard && container && busyContainer(dashboard.state, container))"
            :variant="settings.showTitleBar ? 'text' : 'tonal'" aria-haspopup="dialog" :aria-expanded="open" /></template>

            <template v-if="view === 'main'">
            <div v-if="context === 'container' && containerItems.length" role="group" aria-label="Page context" class="context-start">
                <MenuRowList :rows="[]" />
            </div>
            <MenuRowList v-if="sessionQuickRows.length" :rows="sessionQuickRows" :item-badges="itemBadges" @select="selectContext" />
            <div v-if="context !== 'session' && quotaRows.length" role="group" aria-label="Quota">
                <QuotaRow v-for="row in quotaRows" :key="`${row.agent}:${row.account}:${row.group}`" class="menu-row" :row="row" action @click="openAccounts" />
            </div>
            <div v-if="context !== 'session' && summaryRows.length" role="group" aria-label="Notifications summary">
                <MenuRow v-for="row in summaryRows" :key="row.key" action type="button" class="menu-row summary-row" :data-summary="row.key" @click="openSummary(row)">
                    <NotificationMark :kind="row.mark" />
                    <span class="summary-text"><span>{{ row.title }}</span><small class="ui-clamp-secondary" :title="row.detail">{{ row.detail }}</small></span><Icon name="forward" size="small" />
                </MenuRow>
            </div>
            <div role="group" aria-label="Display shortcuts" class="menu-row display-shortcuts" :class="{'session-divider': context === 'session' && sessionQuickRows.length}">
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
            <div v-if="context === 'session' && quotaRows.length" role="group" aria-label="Quota">
                <QuotaRow v-for="row in quotaRows" :key="`${row.agent}:${row.account}:${row.group}`" class="menu-row" :row="row" action @click="openAccounts" />
            </div>
            <MenuRow v-if="context === 'containers'" action class="menu-row" icon="filter" data-action="filter" @click="setView('filter')">Show: {{ currentFilter.label }}</MenuRow>
            <ul v-if="context === 'session' && containerRow" class="compact-context menu-row session-divider"><ContainerCard :row="containerRow" :prefix="repositoryPrefix" compact @navigate="close(false)" /></ul>
            <div v-if="context === 'session' && summaryRows.length" role="group" aria-label="Notifications summary" class="session-divider">
                <MenuRow v-for="row in summaryRows" :key="row.key" action type="button" class="menu-row summary-row" :data-summary="row.key" @click="openSummary(row)">
                    <NotificationMark :kind="row.mark" />
                    <span class="summary-text"><span>{{ row.title }}</span><small class="ui-clamp-secondary" :title="row.detail">{{ row.detail }}</small></span><Icon name="forward" size="small" />
                </MenuRow>
            </div>
            <MenuRowList :rows="remainingRows" leading-divider :item-attrs="localAttrs" :item-badges="itemBadges" @select="selectContext" @open="label => { submenu = {root: 'container', path: [label]}; setView('submenu') }" />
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
                <MenuRow v-if="!statusHeader" action type="button" class="menu-row" data-action="back" @click="leaveSubmenu"><Icon name="back" /> {{ submenuLevel.label }}</MenuRow>
                <MenuRow v-else class="menu-row" heading>{{ statusHeader }}</MenuRow>
                <MenuRowList :rows="submenuLevel.rows" :item-attrs="localAttrs" :item-badges="itemBadges" :session-titles="sessionTitles" @select="selectSubmenu" @open="enterSubmenu" />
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
        <Dialog :open="actionView !== null" :title="actionView === 'accounts' ? 'Accounts' : 'Help'" :close-label="actionView === 'accounts' ? 'Close Accounts' : 'Close Help'" :aria-label="actionView === 'accounts' ? 'Accounts' : 'Help'" @update:open="value => { if (!value) actionView = null }">
            <AccountsView v-if="actionView === 'accounts'" />
            <template v-else>
                <MenuRow action type="button" @click="actionView = null; shortcutsOpen = true">Keyboard shortcuts</MenuRow>
                <p><a href="https://jailbee.gisgro.io/docs/web-dashboard/" target="_blank" rel="noopener noreferrer">Web dashboard documentation</a></p>
            </template>
        </Dialog>
        <Dialog v-model:open="egressOpen" :title="`Egress for ${egressTarget}`" :aria-label="`Egress for ${egressTarget}`" close-label="Close egress" placement="drawer">
            <EgressPanel v-if="egressOpen" :name="egressTarget" @launched="egressOpen = false" />
        </Dialog>
        <MountsDialog v-model:open="mountsOpen" :name="mountsTarget" />
        <OutboxDialog v-model:open="outboxOpen" :name="outboxTarget" />
        <OrchestrationDialog v-if="container" v-model:open="orchestrationOpen" :name="container" />
        <ReaderShortcuts v-model:open="shortcutsOpen" />
        <span v-if="!settings.showTitleBar && canJumpToEnd && (followCount || followAttention)" class="follow-count" :class="{attention: followAttention}" aria-hidden="true">{{ followCount || "" }}</span>
    </div>
</template>

<style src="./ui/clamp-secondary.css"></style>
<style scoped>
.compact-context { list-style: none; padding: 0; margin: var(--md-space-8) 0; }
.session-divider { border-top: 1px solid var(--md-outline-variant); }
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
.session-row small { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.waiting-badge { margin-left: auto; padding: var(--md-space-4) var(--md-space-8); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-full); background: var(--md-primary-container); color: var(--md-on-primary-container); font-size: var(--md-type-label-small-size); white-space: nowrap; }
.submenu-label { flex: 1; min-width: 0; }
.summary-row { gap: var(--md-space-12); }
.summary-text { flex: 1; min-width: 0; }
.summary-text > span { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.summary-text small { color: var(--md-on-surface-variant); font-size: var(--md-type-body-small-size); }
.prompt-row > span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.menu-pages { display: flex; align-items: center; justify-content: space-between; padding-top: var(--md-space-8); }
</style>
