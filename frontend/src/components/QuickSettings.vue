<script setup lang="ts">
import {computed, inject, nextTick, onBeforeUnmount, onMounted, ref, useId, watch} from "vue"
import {useRoute, useRouter, type RouteLocationRaw} from "vue-router"
import {CONTAINER_FILTERS as filters} from "../containerFilters"
import {useContainerViews} from "../composables/containerViews"
import {useDashboard} from "../dashboard"
import {liveSessions, recentSessions, type LiveSession} from "../recentSessions"
import StatusChip from "./ui/StatusChip.vue"
import {agentStatus} from "./ui/status"
import type {RenderedEntry} from "../protocol"
import Icon from "./ui/Icon.vue"
import {INTERFACE_SCALES, PALETTES, PALETTE_LABELS, settings, updateSettings, type Theme} from "../settings"
import IconButton from "./ui/IconButton.vue"
import MenuRow from "./ui/MenuRow.vue"
import Dialog from "./ui/Dialog.vue"
import ReaderShortcuts from "./ReaderShortcuts.vue"
import AccountsView from './AccountsView.vue'
import type {ActionMenuItem} from "../protocol"
import {menuIcon} from "./ui/menuTree"
import EgressPanel from './EgressPanel.vue'

const nextTheme = computed<Theme>(() => settings.theme === 'auto' ? 'light' : settings.theme === 'light' ? 'dark' : 'auto')
const nextPalette = computed(() => PALETTES[(PALETTES.indexOf(settings.palette) + 1) % PALETTES.length]!)
const scaleIndex = computed(() => INTERFACE_SCALES.indexOf(settings.interfaceScale))
function stepScale(direction: -1 | 1) {
    const scale = INTERFACE_SCALES[scaleIndex.value + direction]
    if (scale !== undefined) updateSettings({interfaceScale: scale})
}
const actionView = ref<'accounts' | 'help' | null>(null)
const shortcutsOpen = ref(false)
function globalAction(item: ActionMenuItem) {
    void close(false)
    if (item.view === 'notifications' && dashboard) dashboard.state.questionQueueOpen = true
    else if (item.view === 'accounts' || item.view === 'help') actionView.value = item.view
    else dashboard?.runMenuItem(item.id)
}

const props = defineProps<{container?: string | null; context?: "containers" | "session" | null; session?: {agent: string; models: string[]; id: string} | null; parent?: {label: string; to: RouteLocationRaw}; followCount?: number; followAttention?: boolean; canJumpToEnd?: boolean}>()
const emit = defineEmits<{"jump-to-end": []}>()
const countLabel = computed(() => `${props.followCount} new ${props.followCount === 1 ? "message" : "messages"}`)
const triggerLabel = computed(() => props.followCount ? `Quick settings, ${countLabel.value}` : props.canJumpToEnd && props.followAttention ? "Quick settings, following paused" : "Quick settings")
const jumpEndLabel = computed(() => props.followCount ? `Jump to end, ${countLabel.value}` : "Jump to end")
const route = useRoute()
const router = useRouter()
const dashboard = useDashboard()
const containerItems = computed(() => props.container ? dashboard?.state.actionMenus[props.container] ?? [] : [])
const egressOpen = ref(false)
const {openView} = useContainerViews()
function containerAction(item: ActionMenuItem) {
    if (!dashboard || dashboard.state.actionsDisabled || !containerItems.value.includes(item) || item.disabled) return
    void close(false)
    if (item.view === 'egress') egressOpen.value = true
    else if (!openView(props.container!, item)) dashboard?.runMenuItem(item.id)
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
const jumpContext = inject<{entries: () => RenderedEntry[]; select: (target: string) => void; register: (opener: ((origin: HTMLElement | null) => void) | null) => void} | null>("quick-jump", null)
const view = ref<"main" | "jump" | "sessions" | "container-actions">("main")
const prompts = computed(() => (view.value === "jump" ? jumpContext?.entries() ?? [] : []).filter(e => e.kind === "user" && !e.meta).map(e => {
    const node = document.createElement("template")
    node.innerHTML = e.kind === "user" ? e.html : ""
    return {id: e.id, text: (node.content.textContent ?? "").replace(/\s+/g, " ").trim() || (e.kind === "user" && e.image ? "Image" : "(empty prompt)")}
}))
let openingOrigin: HTMLElement | null = null
async function setView(next: "main" | "jump" | "sessions" | "container-actions") {
    const returning = view.value
    view.value = next
    page.value = 0
    await nextTick()
    paginate()
    const target = panel()?.querySelector<HTMLElement>(next !== "main" ? '[data-action="back"]' : returning === "sessions" ? '[data-action="sessions"]' : returning === "container-actions" ? '[data-action="container-actions"]' : '[data-action="jump"]')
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
const sessionRowsKey = computed(() => JSON.stringify((view.value === "sessions" ? groups.value.flatMap(group => group.sessions) : view.value === "main" ? recent.value : []).map(s => [s.prefix, s.agent, s.id, s.state])))
const promptRowsKey = computed(() => JSON.stringify(prompts.value.map(prompt => prompt.id)))
watch(() => [sessionRowsKey.value, promptRowsKey.value, props.canJumpToEnd, props.followCount, props.followAttention, settings.showTitleBar], () => {
    if (open.value) void nextTick(paginate)
}, {flush: "post"})
watch(() => [props.context, settings.bodyFontSize, settings.displayProfile, settings.interfaceScale], () => {
    page.value = 0
    void nextTick(paginate)
})
const open = ref(false)
const triggerButton = ref<InstanceType<typeof IconButton> | null>(null)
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
        <template #trigger><IconButton ref="triggerButton" icon="menu" :label="triggerLabel" class="quick-trigger"
            :variant="settings.showTitleBar ? 'text' : 'tonal'" aria-haspopup="dialog" :aria-expanded="open" /></template>

            <template v-if="view === 'main'">
            <div role="group" aria-label="Display shortcuts" class="menu-row display-shortcuts">
                <IconButton icon="theme-toggle" :label="`Theme: ${settings.theme}. Switch to ${nextTheme}`" @click="updateSettings({theme: nextTheme})" />
                <IconButton icon="palette-toggle" :label="`Palette: ${PALETTE_LABELS[settings.palette]}. Switch to ${PALETTE_LABELS[nextPalette]}`" @click="updateSettings({palette: nextPalette})" />
                <IconButton icon="remove" :label="`Interface scale: ${settings.interfaceScale}%. Decrease scale`" :disabled="scaleIndex === 0" @click="stepScale(-1)" />
                <IconButton icon="add" :label="`Interface scale: ${settings.interfaceScale}%. Increase scale`" :disabled="scaleIndex === INTERFACE_SCALES.length - 1" @click="stepScale(1)" />
            </div>
            <template v-if="context">
                <div v-if="context === 'containers'" role="group" aria-label="Container filter">
                    <MenuRow action v-for="filter in filters" :key="filter.value" type="button" class="menu-row" :icon="filter.icon" :selected="settings.containerFilter === filter.value"
                        :aria-label="filter.label" :title="filter.label" :aria-pressed="settings.containerFilter === filter.value"
                        @click="updateSettings({containerFilter: filter.value})">{{ filter.label }}</MenuRow>
                </div>
                <template v-else>
                    <MenuRow v-for="session in recent" :key="`${session.prefix}:${session.agent}:${session.id}`" action type="button" class="menu-row session-row" @click="openSession(session)">
                        <StatusChip v-bind="agentStatus(session.state)!" icon-only aria-hidden="true" /><span><span>{{ session.title }}</span> <small>{{ session.container }} · {{ agentStatus(session.state)?.label }}</small></span>
                    </MenuRow>
                    <MenuRow action type="button" class="menu-row" icon="chat" data-action="sessions" @click="setView('sessions')">More sessions <span v-if="waiting" class="waiting-badge">{{ waiting }} waiting</span></MenuRow>
                    <MenuRow v-if="!settings.showTitleBar && canJumpToEnd" action type="button" class="menu-row" icon="end" :aria-label="jumpEndLabel" @click="close(); emit('jump-to-end')">{{ jumpEndLabel }}</MenuRow>
                    <MenuRow action type="button" class="menu-row" icon="jump" data-action="jump" @click="showJump">Jump to…</MenuRow>
                    <MenuRow v-if="dashboard && !dashboard.state.actionsDisabled && containerItems.length" action type="button" class="menu-row" icon="deployed-code" data-action="container-actions" @click="setView('container-actions')">Container actions</MenuRow>
                </template>
            </template>
            <div v-if="dashboard && !dashboard.state.actionsDisabled" role="group" aria-label="Actions">
                <MenuRow class="menu-row" section-start>Actions</MenuRow>
                <MenuRow v-for="item in dashboard.state.globalActions" :key="item.id" action type="button" class="menu-row" :icon="menuIcon(item.icon)" @click="globalAction(item)">{{ item.label }}</MenuRow>
            </div>
            <MenuRow action type="button" class="menu-row" icon="keyboard" @click="showShortcuts">Keyboard shortcuts</MenuRow>
            <MenuRow action type="button" class="menu-row settings-action" icon="settings" @click="showSettings">Settings</MenuRow>
            </template>
            <template v-else-if="view === 'jump'">
                <MenuRow action type="button" class="menu-row" data-action="back" @click="setView('main')"><Icon name="back" /> Jump to</MenuRow>
                <MenuRow action type="button" class="menu-row" icon="start" @click="selectJump('start')">Start</MenuRow>
                <MenuRow action type="button" class="menu-row" icon="chat" @click="selectJump('latest')">Latest answer</MenuRow>
                <MenuRow action type="button" class="menu-row" icon="end" @click="selectJump('end')">End</MenuRow>
                <MenuRow v-for="prompt in prompts" :key="prompt.id" action type="button" class="menu-row prompt-row" :title="prompt.text" @click="selectJump(`entry:${prompt.id}`)"><span>{{ prompt.text }}</span></MenuRow>
            </template>
            <template v-else-if="view === 'container-actions'">
                <MenuRow action type="button" class="menu-row" data-action="back" @click="setView('main')"><Icon name="back" /> Container actions</MenuRow>
                <MenuRow v-for="item in containerItems" :key="item.id" action type="button" class="menu-row" :icon="menuIcon(item.icon)" :disabled="item.disabled" @click="containerAction(item)">{{ item.label }}</MenuRow>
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
.display-shortcuts { display: flex; align-items: center; justify-content: space-around; gap: var(--md-space-4); min-height: var(--md-target-row); }
.session-row { gap: var(--md-space-8); }
.session-row > span:last-child { min-width: 0; flex: 1; }
.session-row > span:last-child > span, .session-row small { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.waiting-badge { margin-left: auto; padding: var(--md-space-4) var(--md-space-8); border: 1px solid var(--md-hairline); border-radius: var(--md-shape-full); background: var(--md-primary-container); color: var(--md-on-primary-container); font-size: var(--md-type-label-small-size); white-space: nowrap; }
.prompt-row > span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.menu-pages { display: flex; align-items: center; justify-content: space-between; padding-top: var(--md-space-8); }
</style>
