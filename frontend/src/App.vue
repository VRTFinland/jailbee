<script setup lang="ts">
// Holds the dashboard socket open on every signed-in page (so a deep link or
// reload of any view is live), and closed on public pages such as login.
import {computed, nextTick, onBeforeUnmount, onMounted, provide, ref, shallowRef, watch} from "vue"
import {ANNOUNCEMENT} from './announcement'
import SettingsPanel from "./components/SettingsPanel.vue"
import CommandQuestions from "./components/CommandQuestions.vue"
import MountsDialog from "./components/MountsDialog.vue"
import ActionToasts from "./components/ActionToasts.vue"
import Button from "./components/ui/Button.vue"
import Dialog from "./components/ui/Dialog.vue"
import StaleNotice from "./components/ui/StaleNotice.vue"
import {fetchServerMode, getToken} from "./api"
import {useRoute, useRouter} from "vue-router"
import {useDashboard} from "./dashboard"
import {containerName, displayNotification} from './containerNames'
import {rememberResumePath, takeResumePath} from "./router"
import {routeViewKey} from './viewKey'
import {pastedImageParts} from './fileTypes'
import {attachmentDisplayName} from './attachments'
import {updateReady} from "./reloadDrafts"
import {rootZoom} from "./composables/rootZoom"
import {useComposerDock} from "./composables/composerDock"
import {provideContainerLayout} from "./composables/useContainerLayout"
import {settings} from "./settings"
import {createNotificationBadge} from "./notificationBadge"
import {BrowserNotifications, openedNotices, type OpenedItem} from './browserNotifications'
import {closePushNotifications, restorePush} from './pushNotifications'
import {attentionCount, dashboardNotificationRows} from './actionNotifications'
import {bindSessionLock, sessionLock} from './sessionLock'
import {useActivityReporter} from './composables/useActivityReporter'
import {createCardFocus, handleDashboardKey, openShortcutMenu} from './dashboardKeyboard'
import ReaderShortcuts from './components/ReaderShortcuts.vue'
import {attentionToasts} from './toastPolicy'
import type {UserNotification} from './protocol'

provide(ANNOUNCEMENT, shallowRef<{text: string} | null>(null))
const shortcutsOpen = ref(false)
provide('open-shortcuts', () => { shortcutsOpen.value = true })
const containerLayout = provideContainerLayout()
let moveCards: ReturnType<typeof createCardFocus>
function dashboardKey(event: KeyboardEvent) {
    if (route.meta.public) return
    handleDashboardKey(event, {
        menu: () => {
            const reader = route.name === 'session' || route.name === 'subagent'
            const scoped = reader || route.name === 'container' || route.name === 'container-files' || route.name === 'container-commit'
            const card = document.activeElement?.closest('[data-container]')
            const focusedMenu = card?.querySelector<HTMLButtonElement>('[data-row-menu]:not(:disabled)')
            const bulk = document.querySelector('[data-bulk-selection]')
            const contextual = scoped
                ? focusedMenu
                    ?? (reader ? document.querySelector<HTMLButtonElement>('[data-session-container-card] [data-row-menu]:not(:disabled)') : null)
                    ?? document.querySelector<HTMLButtonElement>('.title-bar [data-container-menu]:not(:disabled)')
                : !bulk ? focusedMenu : null
            openShortcutMenu(contextual ?? document.querySelector<HTMLElement>('.quick-trigger'))
        },
        help: () => { shortcutsOpen.value = true },
        // The front page and its repository scope move cards only in the cards layout; the list has its own keys.
        move: key => route.name === 'front' || route.name === 'repo' ? containerLayout.value === 'cards' && moveCards(key)
            : route.name === 'containers' && moveCards(key),
    })
}
onMounted(() => { moveCards = createCardFocus(document.body); window.addEventListener('keydown', dashboardKey, true) })
onBeforeUnmount(() => window.removeEventListener('keydown', dashboardKey, true))

const route = useRoute()
const router = useRouter()
// Keep the editor mounted when its originating card or list row disappears.
const mountsName = ref('')
const mountsOpen = ref(false)
provide('open-mounts', (name: string) => { mountsName.value = name; mountsOpen.value = true })
watch(() => route.path, () => { mountsOpen.value = false })
// File paths within one container share a reader and its stepping controls.
const viewKey = computed(() => routeViewKey(route))
const dashboard = useDashboard()
const destroyTargets = computed(() => (dashboard?.state.destroyConfirmation?.targets ?? [])
    .map(name => containerName(dashboard?.state.view, name)))
watch(() => route.path, () => dashboard?.finishDestroyConfirmation(false))
// Wait for the authoritative snapshot before consuming a push target.
watch(() => [route.query.commandQuestion, dashboard?.state.commandQuestionsSynced] as const, ([target, synced]) => {
    if (typeof target !== 'string' || !synced || !dashboard || route.meta.public) return
    const match = /^(0|[1-9]\d*):(0|[1-9]\d*)$/.exec(target)
    if (match) {
        const entryId = Number(match[1]), questionId = Number(match[2])
        if (Number.isSafeInteger(entryId) && Number.isSafeInteger(questionId)) {
            const question = dashboard.state.commandQuestions.find(q => q.entry_id === entryId && q.question_id === questionId)
            if (question) {
                dashboard.state.notificationMenuOpen = false
                dashboard.openQuestion(question)
            } else {
                dashboard.state.activeQuestion = null
            }
        }
    }
    const {commandQuestion: _commandQuestion, ...query} = route.query
    void router.replace({query, hash: route.hash})
}, {immediate: true})
const notificationBadge = createNotificationBadge()
const viewTitle = ref<{key: string; labels: string[]} | null>(null)
provide('view-title', (key: string, labels: string[]) => {
    if (key === viewKey.value && route.meta.public !== true) viewTitle.value = {key, labels}
})
watch(viewKey, () => { viewTitle.value = null }, {flush: 'sync'})
const pushActive = ref(false)
let pushEpoch = 0
watch(() => dashboard?.state.notificationSettings?.browser_enabled, async enabled => {
    const epoch = ++pushEpoch
    pushActive.value = false
    if (enabled) {
        try { const active = await restorePush(); if (epoch === pushEpoch) pushActive.value = active } catch { /* Native fallback remains available. */ }
    }
})
function publishVisibility() { dashboard?.notificationVisibility(!document.hidden) }
watch(() => dashboard?.state.connected, connected => { if (connected) publishVisibility() })
onMounted(() => document.addEventListener('visibilitychange', publishVisibility))
onBeforeUnmount(() => document.removeEventListener('visibilitychange', publishVisibility))
const browserNotifications = new BrowserNotifications(target => router.push(target), key => dashboard?.resolveNotification(key), name => containerName(dashboard?.state.view, name, true), () => dashboard?.state.view)
let notificationsPrimed = false
watch(() => [dashboard?.state.notificationsSynced, dashboard?.state.notifications, dashboard?.state.notificationSettings, pushActive.value] as const, ([synced, notices, prefs, active]) => {
    if (!synced) return
    if (!notificationsPrimed) {
        // What the first replay after page load holds is history, not news.
        browserNotifications.prime(notices ?? [])
        notificationsPrimed = true
    } else if (prefs) browserNotifications.update(notices ?? [], prefs, active)
}, {deep: true})
// Retain observed ids across reconnects, including notices suppressed at arrival.
watch(() => [route.name, route.params, dashboard?.notificationListOpen] as const, () => dashboard?.setToastRoute({name: route.name, params: {...route.params}}), {immediate: true, deep: true})
const toastHistory = new Map<string, UserNotification>()
let toastPrimed = false
watch(() => [dashboard?.state.notificationsSynced, dashboard?.state.notifications] as const, ([synced, notices]) => {
    if (!synced || !dashboard) return
    const current = notices ?? []
    if (toastPrimed) {
        for (const notice of attentionToasts([...toastHistory.values()], current, dashboard.notificationListOpen, route, dashboard.state.view)) {
            const display = displayNotification(notice, name => containerName(dashboard.state.view, name, true))
            dashboard.addNotificationToast(display, display.title)
        }
    }
    for (const notice of current) toastHistory.set(notice.key, notice)
    toastPrimed = true
}, {deep: true})
// Opening an item acknowledges its one-shot notices; a push click names its notice.
const pageVisible = ref(!document.hidden)
function trackVisibility() { pageVisible.value = !document.hidden }
onMounted(() => document.addEventListener('visibilitychange', trackVisibility))
onBeforeUnmount(() => document.removeEventListener('visibilitychange', trackVisibility))
const acknowledged = new Set<string>()
function openedItem(): OpenedItem | null {
    const param = (name: string) => String(route.params[name] ?? '')
    if (route.name === 'session') return {prefix: param('prefix'), agent: param('agent'), session: param('sessionId')}
    if (route.name === 'container') return {container: param('name')}
    return null
}
watch(() => [dashboard?.state.notificationsSynced, dashboard?.state.notifications, route.fullPath, pageVisible.value] as const, ([synced, notices]) => {
    if (!synced || !dashboard) return
    const key = route.query.notice
    if (typeof key === 'string') {
        dashboard.resolveNotification(key)
        const {notice: _notice, ...query} = route.query
        void router.replace({query, hash: route.hash})
    }
    const item = openedItem()
    if (!item || !pageVisible.value) return
    for (const notice of openedNotices(notices ?? [], item)) {
        // Once per notice: it stays unresolved here until the service answers.
        if (acknowledged.has(notice.key)) continue
        acknowledged.add(notice.key)
        dashboard.resolveNotification(notice.key)
    }
}, {deep: true, immediate: true})
const tabLabels = computed(() => {
    if (route.meta.public === true) return []
    const labels = viewTitle.value?.key === viewKey.value ? viewTitle.value.labels : []
    if (route.meta.fileDrawer !== true) return labels
    const {file, image, attachment} = route.query
    const transcript = route.name === 'session' || route.name === 'subagent'
    if (transcript && pastedImageParts(image)) return ['Pasted image', ...labels]
    if (transcript && typeof attachment === 'string' && attachment) return [attachmentDisplayName(attachment) ?? 'Attachment', ...labels]
    return typeof file === 'string' && file ? [file.split('/').filter(Boolean).at(-1) ?? '/', ...labels] : labels
})
// The tab counts what the notification list lists as waiting, from the same rows.
watch([() => dashboard ? attentionCount(dashboardNotificationRows(dashboard.state)) : 0, tabLabels],
    ([count, labels]) => notificationBadge.update(count, labels), {immediate: true})
const settingsOpen = ref(false)
let settingsTrigger: HTMLElement | null = null
let scrollRestoration: ScrollRestoration | null = null
let restorationFrame: number | undefined
function keepReaderScroll() {
    if (restorationFrame !== undefined) cancelAnimationFrame(restorationFrame)
    restorationFrame = undefined
    scrollRestoration ??= history.scrollRestoration
    history.scrollRestoration = "manual"
}
function releaseReaderScroll() {
    restorationFrame = requestAnimationFrame(() => {
        if (scrollRestoration !== null) history.scrollRestoration = scrollRestoration
        scrollRestoration = null
        restorationFrame = undefined
    })
}

function showSettings(trigger: HTMLElement | null) {
    if (settingsOpen.value) return
    settingsTrigger = trigger
    keepReaderScroll()
    if (history.state?.jailbeeSettings !== route.fullPath) {
        history.pushState({...history.state, jailbeeSettings: route.fullPath}, "", location.href)
    }
    settingsOpen.value = true
}
provide("open-settings", showSettings)
function dismissSettings() {
    if (settingsOpen.value) history.back()
}
function onPopState() {
    const open = history.state?.jailbeeSettings === route.fullPath
    if (open === settingsOpen.value) return
    settingsOpen.value = open
    if (open) keepReaderScroll()
    else releaseReaderScroll()
    void nextTick(() => {
        if (!open) {
            const trigger = settingsTrigger?.isConnected ? settingsTrigger
                : document.querySelector<HTMLElement>('[aria-label="Quick settings"][aria-haspopup]')
            trigger?.focus({preventScroll: true})
        }
    })
}
function settingsFocus(event: Event) {
    event.preventDefault()
    const trigger = settingsTrigger?.isConnected ? settingsTrigger
        : document.querySelector<HTMLElement>('[aria-label="Quick settings"][aria-haspopup]')
    trigger?.focus({preventScroll: true})
}
watch(() => route.fullPath, () => {
    if (settingsOpen.value) {
        settingsOpen.value = false
        releaseReaderScroll()
        settingsTrigger = null
    }
})


const unbindSessionLock = bindSessionLock(sessionLock, dashboard, router)
useActivityReporter(sessionLock)
// The server tells every open socket of the session when it locks or unlocks, so
// each tab of the browser follows the others; this tab's own 423 or unlock
// reaches the same store.
dashboard?.onLockChange((locked) => {
    if (locked) sessionLock.markLocked()
    else void sessionLock.refresh().catch(() => undefined)
})
dashboard?.onUnauthorized(() => {
    takeResumePath()
    sessionLock.reset()
    void router.push({name: "login"})
})
dashboard?.onSetupMode(() => {
    rememberResumePath(route)
    void router.replace({name: "setup"})
})

watch(
    // The lock screen is public but keeps the socket: it is how another tab's
    // unlock arrives (the server sends nothing else while locked).
    () => (route.matched.length === 0 ? null : route.name === "locked" ? "locked" : route.meta.public === true ? "public" : "app"),
    (page) => {
        if (page === null || dashboard === null) return
        if (page === "public") {
            dashboard.stop()
            browserNotifications.dispose()
            notificationsPrimed = false
            acknowledged.clear()
        } else {
            if (page === "locked") {
                // What a locked screen showed must not stay on screen; what
                // the unlocked replay holds is then history again.
                browserNotifications.dispose()
                void closePushNotifications()
                notificationsPrimed = false
            }
            dashboard.hold(page === "locked")
            dashboard.start()
        }
    },
    {immediate: true},
)

// Side panels reach the page bottom, or end above the composer where one shows:
// they read the composer's height from this variable.
const viewRoot = ref<HTMLElement | null>(null)
const composerDock = useComposerDock(() => viewRoot.value)
watch(composerDock, (px) => document.documentElement.style.setProperty("--dock-bottom", `${px}px`), {immediate: true})

// Views with their own sticky header stick below the banner via this variable.
const banner = ref<HTMLElement | null>(null)
let bannerObserver: ResizeObserver | null = null
function publishBannerHeight() {
    const root = document.documentElement.style
    if (banner.value === null) root.removeProperty("--app-banner-height")
    else root.setProperty("--app-banner-height", `${banner.value.getBoundingClientRect().height / rootZoom()}px`)
}
watch(banner, (el) => {
    bannerObserver?.disconnect()
    bannerObserver = null
    publishBannerHeight()
    if (el !== null && typeof ResizeObserver !== "undefined") {
        bannerObserver = new ResizeObserver(publishBannerHeight)
        bannerObserver.observe(el)
    }
}, {flush: "post"})
// A scale change resizes the banner without a CSS-pixel resize to observe.
watch(() => settings.interfaceScale, () => { void nextTick(publishBannerHeight) })

function reload() {
    location.reload()
}

// A signed-in page learns of setup mode from its socket (the setup server
// closes /api/ws with CLOSE_SETUP_MODE). The login page has no socket, so it
// polls while visible: an already-open login tab or PWA follows the temporary
// setup server too. The setup view polls as well, to leave once setup ends.
// checkMode runs only on those two pages (timer, `online` and visibility
// alike), so a plain server restart under a signed-in page adds no failed
// requests beyond the socket's own retries.
let checkingMode = false
let modeTimer: ReturnType<typeof setInterval> | undefined
async function checkMode() {
    if (route.name !== "login" && route.name !== "setup") return
    if (checkingMode || document.hidden) return
    checkingMode = true
    try {
        const mode = await fetchServerMode()
        if (mode === "setup" && route.name !== "setup") {
            await router.replace({name: "setup"})
        } else if (mode === "dashboard" && route.name === "setup") {
            // A stored token is still valid unless the socket says otherwise
            // (4001); sessions outlive a server restart.
            if (getToken()) await router.replace(takeResumePath())
            else {
                takeResumePath()
                await router.replace({name: "login"})
            }
        }
    } finally {
        checkingMode = false
    }
}
onMounted(() => {
    window.addEventListener("popstate", onPopState)
    modeTimer = setInterval(() => {
        void checkMode()
    }, 2_000)
    window.addEventListener("online", checkMode)
    document.addEventListener("visibilitychange", checkMode)
})
onBeforeUnmount(() => {
    if (restorationFrame !== undefined) cancelAnimationFrame(restorationFrame)
    if (scrollRestoration !== null) history.scrollRestoration = scrollRestoration
    window.removeEventListener("popstate", onPopState)
    clearInterval(modeTimer)
    window.removeEventListener("online", checkMode)
    document.removeEventListener("visibilitychange", checkMode)
    dashboard?.stop()
    unbindSessionLock()
    notificationBadge.dispose()
    browserNotifications.dispose()
    bannerObserver?.disconnect()
    document.documentElement.style.removeProperty("--app-banner-height")
})
</script>

<template>
    <aside v-if="dashboard?.state.outdated" ref="banner" class="outdated">
        <p role="alert">This page is out of date; reload.</p>
        <Button variant="tonal" @click="reload">Reload</Button>
    </aside>
    <aside v-else-if="updateReady" ref="banner" class="outdated" role="status">
        A new version is ready; it will load when your draft is sent or cleared.
    </aside>
    <!-- Route-specific documents must reload and release their live follow on navigation. -->
    <div ref="viewRoot" :inert="settingsOpen || undefined"><router-view :key="viewKey" /></div>
    <ActionToasts v-if="route.meta.public !== true" />
    <ReaderShortcuts v-model:open="shortcutsOpen" />
    <CommandQuestions v-if="route.meta.public !== true" />
    <MountsDialog v-if="route.meta.public !== true" v-model:open="mountsOpen" :name="mountsName" />
    <Dialog v-if="route.meta.public !== true" :open="destroyTargets.length > 0"
        :title="destroyTargets.length === 1 ? `Destroy ${destroyTargets[0]}?` : `Destroy ${destroyTargets.length} containers?`"
        description="This deletes the selected containers and their uncommitted work, and stops any creation still in progress."
        close-label="Cancel destroy" @update:open="open => { if (!open) dashboard?.finishDestroyConfirmation(false) }">
        <p v-if="destroyTargets.length > 1">{{ destroyTargets.join(', ') }}</p>
        <StaleNotice v-if="dashboard?.staleReason" role="status" :reason="dashboard.staleReason" />
        <template #actions>
            <Button variant="text" @click="dashboard?.finishDestroyConfirmation(false)">Cancel</Button>
            <Button variant="danger" :disabled="!!dashboard?.mutationsBlocked" @click="dashboard?.finishDestroyConfirmation(true)">Destroy</Button>
        </template>
    </Dialog>
    <Dialog :open="settingsOpen" title="Settings" placement="drawer" close-label="Close settings" preserve-scroll
        aria-label="Settings" @update:open="value => { if (!value) dismissSettings() }"
        @close-auto-focus="settingsFocus">
        <SettingsPanel in-drawer />
    </Dialog>
</template>

<style scoped>
.outdated {
    position: sticky;
    top: 0;
    z-index: var(--md-layer-sticky);
    display: flex;
    align-items: center;
    gap: var(--md-space-16);
    padding: var(--md-space-16);
    background: var(--md-primary-container);
    color: var(--md-on-primary-container);
    border-bottom: 2px solid var(--md-outline);
}
.outdated p { margin: 0; }
</style>
