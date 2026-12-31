<script setup lang="ts">
import {restoreShortcutMenuOrigin, shortcutMenuOrigin} from '../dashboardKeyboard'
import {computed, inject, nextTick, onBeforeUnmount, onMounted, ref, useId, watch} from "vue"
import {useRoute, useRouter} from "vue-router"
import {useAgentSessionStart} from "../composables/useAgentSessionStart"
import {safeAreaBottom} from "../composables/readableBottom"
import {closedFor} from "../blockedRuns"
import {busyContainer, useDashboard} from "../dashboard"
import {containerName} from '../containerNames'
import {liveSessions, recentSessions, type LiveSession} from "../recentSessions"
import RecentSessionRows from './RecentSessionRows.vue'
import type {PromptRef} from "../protocol"
import {INTERFACE_SCALES, effectiveTheme, settings, updateSettings, type Theme} from "../settings"
import IconButton from "./ui/IconButton.vue"
import Button from "./ui/Button.vue"
import MenuRow from "./ui/MenuRow.vue"
import Dialog from "./ui/Dialog.vue"
import AccountsView from './AccountsView.vue'
import {actionMenuEntries, flatMenuItems, menuRows} from "./ui/menuTree"
import MenuRowList from "./MenuRowList.vue"
import MenuButton from "./ui/MenuButton.vue"
import SubmenuLevels from "./ui/SubmenuLevels.vue"
import SubmenuBack from "./ui/SubmenuBack.vue"
import {useSubmenus} from "./ui/useSubmenus"
import {activityParts, dashboardNotificationRows, notificationSummary, questionsText} from "../actionNotifications"
import QuickNotifications from './QuickNotifications.vue'
import CompactQuotaList from './ui/CompactQuotaList.vue'
import {quotaForContext, quotaForSession, quotaWarning} from '../quota'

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
// The shared notification rows supply the trigger's dot and ring; the menu lists them (QuickNotifications).
const notifications = computed(() => dashboard ? dashboardNotificationRows(dashboard.state) : [])
const notificationState = computed(() => notificationSummary(notifications.value, new Set(dashboard?.state.seenNotifications ?? [])))
const notificationLabel = computed(() => [...activityParts(notificationState.value), ...(notificationState.value.questions ? [questionsText(notificationState.value.questions)] : [])].join(", "))
const triggerLabel = computed(() => ['Quick settings', notificationLabel.value, quotaHigh.value ? 'Quota at or above 90%' : '', dashboard && props.container && busyContainer(dashboard.state, props.container) ? 'container working' : ''].filter(Boolean).join(', '))
const route = useRoute()
const router = useRouter()
const dashboard = useDashboard()
const quotaRepoContainers = computed(() => route.name === 'repo' && props.context === 'containers'
    ? dashboard?.state.view?.repos.find(repo => repo.prefix === String(route.params.prefix))?.containers.map(row => row.name) ?? [] : [])
const quotaClock = ref(Date.now())
let quotaTimer: ReturnType<typeof setTimeout> | undefined
const quotaRows = computed(() => {
    const view = dashboard?.state.view
    if (props.context === 'session' && props.session) {
        return quotaForSession(view, String(route.params.prefix ?? ''), props.session.agent, props.session.id, quotaClock.value)
    }
    return quotaForContext(view?.quota ?? [], props.context === 'container' ? props.container ?? null : null, null, quotaRepoContainers.value)
})
const quotaHigh = computed(() => {
    quotaClock.value
    if (props.context === 'session') {
        return quotaRows.value.some(row => row.current && row.windows.some(window => window.used_percentage >= 90 && Date.parse(window.resets_at) > Date.now()))
    }
    return quotaWarning(dashboard?.state.view?.quota ?? [], props.context === 'container' ? props.container ?? null : null, null, quotaRepoContainers.value)
})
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
function decorateSessionEntries(entries: import('./ui/menuTree').MenuEntry[]): import('./ui/menuTree').MenuEntry[] {
    return entries.flatMap<import('./ui/menuTree').MenuEntry>(entry => {
        if (entry.kind === 'group' || entry.kind === 'submenu') {
            const children = decorateSessionEntries(entry.items)
            return [{...entry, items: children}]
        }
        const item = selectableItems.value.find(item => item.id === entry.value)
        if ((item?.view === 'close-session' || (item?.view === 'restart-session' || item?.view === 'restart-as') && item.context === 'session') && !closable.value) return []
        if (item?.view === 'jump-end') {
            return [{...entry, label: props.followCount ? `Jump to end, ${countLabel.value}` : 'Jump to end'}]
        }
        return [entry]
    })
}
const sessionEntries = computed(() => decorateSessionEntries(actionMenuEntries(ownSessionItems.value, dashboard?.state.menuSections ?? [])))
const localAttrs = computed<Record<string, Record<string, string>>>(() => {
    const result: Record<string, Record<string, string>> = {}
    for (const item of selectableItems.value) {
        const attrs: Record<string, string> = {}
        const action = ({'more-sessions': 'sessions', 'close-session': 'close-session', jump: 'jump'} as Record<string, string>)[item.view ?? '']
        if (action) attrs['data-action'] = action
        const view = action === 'sessions' ? 'sessions' : action === 'close-session' ? 'close' : action === 'jump' ? 'jump' : undefined
        if (view && !item.disabled) {
            attrs['data-submenu'] = view
            attrs['aria-expanded'] = String(path.value.some(level => level.value === view))
        }
        result[item.id] = attrs
    }
    return result
})
const sessionRows = computed(() => menuRows(sessionEntries.value))
const showSessionMenu = computed(() => props.context === 'session' && sessionRows.value.length > 0)
const sessionRootRows = menuRows([{kind: 'submenu', label: 'Session', icon: 'chat', items: []}])
defineExpose({openContext})
async function openContext(value: string) {
    if (rootView.value !== 'session') page.value = 0
    rootView.value = 'session'
    open.value = true
    await nextTick()
    const action = localAttrs.value[value]?.['data-submenu']
    const origin = action ? panel()?.querySelector<HTMLElement>(`[data-submenu="${action}"]`) : undefined
    selectContext(value, origin ?? undefined)
}
function selectContext(value: string, origin?: HTMLElement) {
    const item = selectableItems.value.find(item => item.id === value)
    if (!item || item.disabled) { if (dashboard) dashboard.reportActionNotice(item?.reason || 'This action is unavailable.'); return }
    if (item.view === 'more-sessions') { void enter('sessions', item.label, origin); return }
    if (item.view === 'jump') { void enter('jump', 'Jump to', origin); return }
    if (item.view === 'restart-session' || item.view === 'restart-as') {
        const target = closable.value
        if (!target) {
            if (dashboard) dashboard.reportActionNotice('The session is unavailable; refresh and try again.')
            return
        }
        void close(false)
        void restart({sessionId: target!.id, choose: item.view === 'restart-as'})
        return
    }
    if (item.view === 'close-session') { closeNotice.value = null; void enter('close', 'Close session', origin); return }
    if (item.view === 'jump-end') { void close(); emit('jump-to-end'); return }
}
const live = computed(() => liveSessions(dashboard?.state.view ?? null))
const current = computed(() => route.params.prefix && route.params.agent && route.params.sessionId ? {prefix: String(route.params.prefix), agent: String(route.params.agent), id: String(route.params.sessionId)} : null)
const recent = computed(() => recentSessions(live.value, current.value))
function openSession(session: LiveSession) {
    void close(false)
    void router.push({name: "session", params: {prefix: session.prefix, agent: session.agent, sessionId: session.id}})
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
type Subview = 'session' | 'jump' | 'sessions' | 'close'
const open = ref(false)
const rootView = ref<'main' | 'session'>('main')
const navigation = useSubmenus<Subview>(open, {
    prepareFocus(_depth, returning, row) {
        page.value = 0
        paginate()
        if (returning && row) {
            const originPage = pages.findIndex(rows => rows.includes(row))
            if (originPage >= 0) { page.value = originPage; showPage() }
        }
    },
    shortcut: menuShortcut,
})
const {path, enter, back, onKey, onEscape} = navigation
const view = computed(() => path.value.at(-1)?.value ?? rootView.value)
const prompts = computed(() => view.value === 'jump' ? jumpContext?.prompts() ?? [] : [])
let openingOrigin: HTMLElement | null = null
function selectJump(target: string) {
    void close()
    jumpContext?.select(target)
}
function openJumpView(origin: HTMLElement | null) {
    openingOrigin = origin
    navigation.reset()
    rootView.value = 'main'
    open.value = true
    void enter('jump', 'Jump to')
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
    const active = navigation.panel()
    if (!active) return
    const surface = active.classList.contains('ui-submenu-flyout') ? active : element
    const rows = Array.from(active.querySelectorAll<HTMLElement>('.menu-row'))
    const backRow = active.querySelector<HTMLElement>('[data-action="back"]')
    const controls = active.querySelector<HTMLElement>('.menu-pages')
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
        if (controls) controls.hidden = true
        return
    }
    rows.forEach(row => { row.hidden = false })
    if (controls) controls.hidden = false
    const styles = getComputedStyle(surface)
    const inset = ['paddingTop', 'paddingBottom', 'borderTopWidth', 'borderBottomWidth'] as const
    const surfaceInsets = inset.reduce((total, key) => total + (parseFloat(styles[key]) || 0), 0)
    const heightLimit = parseFloat(surface.style.maxHeight) * scale
    const available = Math.max(1, Math.min(heightLimit || Infinity, bottom - surface.getBoundingClientRect().top - safeArea)
        - surfaceInsets * scale - (controls?.getBoundingClientRect().height ?? 0) - (backRow?.getBoundingClientRect().height ?? 0))
    pages = [[]]
    let height = 0
    for (const row of rows) {
        if (row === backRow) continue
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
const menuRowsKey = computed(() => JSON.stringify(view.value === 'session' ? sessionRows.value : view.value === 'main' ? [notifications.value.map(row => row.key), quotaRows.value.length, showSessionMenu.value] : []))
const sessionRowsKey = computed(() => JSON.stringify(view.value === 'sessions' ? recent.value.map(s => [s.prefix, s.agent, s.id, s.state, s.title, displayContainer(s.container)]) : []))
const promptRowsKey = computed(() => JSON.stringify(prompts.value.map(prompt => prompt.id)))
watch(() => [sessionRowsKey.value, promptRowsKey.value, menuRowsKey.value, props.followCount], () => {
    if (open.value) void nextTick(paginate)
}, {flush: "post"})
watch(() => [props.context, settings.bodyFontSize, settings.displayProfile, settings.interfaceScale], () => {
    page.value = 0
    void nextTick(paginate)
})
const triggerButton = ref<InstanceType<typeof MenuButton> | null>(null)
const trigger = computed<HTMLButtonElement | null>(() => triggerButton.value?.$el ?? null)
const panelId = `quick-settings-${useId()}`
function panel() { return document.getElementById(panelId) }
let restoreOnClose = true
let shortcutOrigin: HTMLElement | undefined
let shortcutDismissed = false
function setOpen(value: boolean) {
    if (value) {
        shortcutOrigin = shortcutMenuOrigin(trigger.value)
        shortcutDismissed = false
    }
    open.value = value
}
function escape(event: KeyboardEvent) {
    onEscape(event)
    if (!event.defaultPrevented) shortcutDismissed = true
}
function returnFocus(event: Event) {
    event.preventDefault()
    const origin = openingOrigin ?? trigger.value
    const shortcut = shortcutOrigin
    shortcutOrigin = undefined
    openingOrigin = null
    if (!restoreOnClose) return
    if (shortcut && shortcutDismissed) {
        void nextTick(() => restoreShortcutMenuOrigin(shortcut, trigger.value))
    } else requestAnimationFrame(() => { origin?.focus({preventScroll: true}) })
}
let cancelQuotaRefresh: (() => void) | undefined
watch(open, async value => {
    cancelQuotaRefresh?.(); cancelQuotaRefresh = undefined
    if (!value) { rootView.value = 'main'; return }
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
// The menu at its notifications is the notification list (`Dashboard.notificationListOpen`):
// open at the main level with no submenu. Setting the flag elsewhere opens it there
// (the global Notifications action); clearing it closes it (a question, log or page took over).
const atNotifications = computed(() => open.value && rootView.value === 'main' && path.value.length === 0)
watch(atNotifications, value => { if (dashboard && dashboard.state.notificationMenuOpen !== value) dashboard.state.notificationMenuOpen = value }, {immediate: true})
watch(() => dashboard?.state.notificationMenuOpen, async value => {
    if (value === atNotifications.value) return
    if (!value) { if (open.value) void close(false); return }
    openingOrigin = null
    navigation.reset()
    rootView.value = 'main'
    open.value = true
    await nextTick()
    await nextTick()
    showNotifications()
})
/** Bring the notifications into view (their page on e-ink) and focus their first control. */
function showNotifications() {
    const group = panel()?.querySelector<HTMLElement>('[data-notifications]')
    if (!group) return
    const heading = group.querySelector<HTMLElement>('.notification-heading')
    const index = pages.findIndex(rows => rows.some(row => heading && row.contains(heading)))
    if (index >= 0 && index !== page.value) { page.value = index; showPage() }
    group.scrollIntoView?.({block: 'nearest'})
    const first = group.querySelector<HTMLElement>('.notification-heading button:not(:disabled), .notification-row .list-row-link, .notification-row button:not(:disabled), button.disclosure')
    ;(first ?? heading)?.focus({preventScroll: true})
}
function menuShortcut(event: KeyboardEvent) {
    if (settings.displayProfile === "eink" && ["PageDown", "PageUp", "n", "m"].includes(event.key)) {
        turn(["PageDown", "m"].includes(event.key) ? 1 : -1)
        return true
    }
    return false
}
onMounted(() => {
    jumpContext?.register(openJumpView)
    window.addEventListener("resize", paginate)
})
onBeforeUnmount(() => {
    cancelQuotaRefresh?.()
    clearTimeout(quotaTimer)
    jumpContext?.register(null)
    window.removeEventListener("resize", paginate)
})
</script>

<template>
    <div class="quick-settings">
        <Dialog :open="open" @update:open="setOpen" title="Quick settings" placement="popover" preserve-scroll hide-header
            :id="panelId" class="quick-panel ui-submenus" aria-label="Quick settings" :data-command-surface="atNotifications || undefined" @close-auto-focus="returnFocus" @positioned="paginate" @keydown.capture="onKey" @escape-key-down="escape">
        <template #trigger><MenuButton ref="triggerButton" :label="triggerLabel" class="quick-trigger" title="Context menu (Ctrl+K / Cmd+K)" :severity="notificationState.severity || (quotaHigh ? 'attention' : undefined)" :running="notifications.some(row => row.kind === 'running')"
            variant="text" aria-haspopup="dialog" :aria-expanded="open" /></template>

            <SubmenuLevels :label="(rootView === 'session' ? 'Session' : 'Quick settings')" :navigation="navigation" v-slot="{entry, title, replace, active}">
            <SubmenuBack v-if="replace" :title="title" class="menu-row" data-action="back" @click="back" />
            <template v-if="!entry && rootView === 'main'">
            <div role="group" aria-label="Display shortcuts" class="menu-row display-controls" :data-theme-shortcut="showThemeToggle || undefined">
                <div class="display-shortcuts">
                    <IconButton v-if="showThemeToggle" icon="theme-toggle" :label="`Theme: ${settings.theme}. Switch to ${nextTheme}`" @click="updateSettings({theme: nextTheme})" />
                    <IconButton icon="remove" :label="`Interface scale: ${settings.interfaceScale}%. Decrease scale`" :disabled="scaleIndex === 0" @click="stepScale(-1)" />
                    <IconButton icon="add" :label="`Interface scale: ${settings.interfaceScale}%. Increase scale`" :disabled="scaleIndex === INTERFACE_SCALES.length - 1" @click="stepScale(1)" />
                    <IconButton v-if="context === 'session'" class="compact-shortcut" icon="density-small" label="Compact transcript"
                        :variant="settings.compactTranscript ? 'tonal' : 'text'" :aria-pressed="settings.compactTranscript"
                        @click="updateSettings({compactTranscript: !settings.compactTranscript})" />
                    <IconButton icon="settings" label="Settings" title="Settings · F2" @click="showSettings" />
                </div>
                <div v-if="context === 'session'" class="compact-fallback">
                    <MenuRow action icon="density-small" :selected="settings.compactTranscript"
                        @click="updateSettings({compactTranscript: !settings.compactTranscript})">Compact transcript</MenuRow>
                </div>
            </div>
            <div v-if="quotaRows.length" role="group" aria-label="Quota" class="quick-quota"><CompactQuotaList :rows="quotaRows" row-class="menu-row" action @click="openAccounts" /></div>
            <MenuRowList v-if="showSessionMenu" :rows="sessionRootRows" :expanded="path[0]?.label" @open="(item, origin) => enter('session', item.label, origin)" />
            <QuickNotifications />
            </template>
            <template v-else-if="entry === 'jump'">
                <MenuRow action type="button" class="menu-row" icon="start" @click="selectJump('start')">Start</MenuRow>
                <MenuRow action type="button" class="menu-row" icon="chat" @click="selectJump('latest')">Latest answer</MenuRow>
                <MenuRow action type="button" class="menu-row" icon="end" @click="selectJump('end')">End</MenuRow>
                <MenuRow v-for="prompt in prompts" :key="prompt.id" action type="button" class="menu-row prompt-row" :title="prompt.text" @click="selectJump(`entry:${prompt.id}`)"><span>{{ prompt.text }}</span></MenuRow>
            </template>
            <template v-else-if="entry === 'close'">
                <p class="menu-row">Close this session? Its agent ends; the transcript stays readable.</p>
                <p v-if="closeNotice" class="menu-row" role="alert">{{ closeNotice }}</p>
                <div class="menu-row"><Button variant="danger" data-action="confirm-close-session" :disabled="closing || !closable" v-bind="closedFor(dashboard?.mutationsBlocked)" @click="closeSession">Close session</Button></div>
            </template>
            <template v-else-if="!entry || entry === 'session'">
                <MenuRowList :rows="sessionRows" :item-attrs="localAttrs" @select="selectContext" />
            </template>
            <template v-else-if="entry === 'sessions'">
                <RecentSessionRows :sessions="recent" :container-label="displayContainer" @select="openSession" />
            </template>
            <nav v-if="active" class="menu-pages" hidden aria-label="Settings pages">
                <IconButton label="Previous settings page" :disabled="page === 0" @click="turn(-1)" icon="page-up" />
                <span role="status">{{ page + 1 }} / {{ pageCount }}</span>
                <IconButton label="Next settings page" :disabled="page === pageCount - 1" @click="turn(1)" icon="page-down" />
            </nav>
            </SubmenuLevels>
        </Dialog>
        <Dialog v-model:open="accountsOpen" title="Accounts" close-label="Close Accounts" aria-label="Accounts">
            <AccountsView v-if="accountsOpen" />
        </Dialog>
    </div>
</template>

<style src="./ui/clamp-secondary.css"></style>
<style>
/* The main level pins the shortcuts, quota and notification heading; only the
   notification list scrolls. The panel is portalled, so this is not scoped. */
.quick-panel > .ui-submenu-root:has(> [data-notifications]) { display: flex; flex-direction: column; overflow: hidden; }
.quick-panel > .ui-submenu-root:has(> [data-notifications]) > :not([data-notifications]) { flex: none; }
</style>
<style scoped>
.session-divider { border-top: 1px solid var(--md-outline-variant); }
.quick-settings { position: relative; flex: none; z-index: var(--md-layer-sticky); margin-left: auto; }
.menu-row[hidden], .menu-pages[hidden] { display: none; }
.display-controls { container: display-controls / inline-size; }
.display-shortcuts { display: flex; align-items: center; justify-content: space-around; gap: var(--md-space-4); min-height: var(--md-target-row); }
.compact-fallback { display: none; }
/* Four or five 44px targets, with 4px gaps. Measured inside the scaled popup. */
@container display-controls (width < 236px) {
    .display-controls[data-theme-shortcut] .compact-shortcut { display: none; }
    .display-controls[data-theme-shortcut] .compact-fallback { display: block; }
}
@container display-controls (width < 188px) {
    .compact-shortcut { display: none; }
    .compact-fallback { display: block; }
}
.prompt-row > span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.menu-pages { display: flex; align-items: center; justify-content: space-between; padding-top: var(--md-space-8); }
</style>
