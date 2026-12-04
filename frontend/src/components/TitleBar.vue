<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, onMounted, provide, reactive, ref, watch} from "vue"
import QuickSettings from "./QuickSettings.vue"
import Icon from "./ui/Icon.vue"
import HostBar from "./ui/HostBar.vue"
import BreadcrumbPopup from "./BreadcrumbPopup.vue"
import {useDashboard} from "../dashboard"
import {settings} from "../settings"
import logo from "../assets/jailbee-mark.png"
import {useRoute, type RouteLocationRaw} from "vue-router"
import type {ActionMenuEntry, ContainerRow, RepoRow} from '../protocol'

const props = defineProps<{container?: string | null; title: string; crumbs?: {label: string; to: RouteLocationRaw}[]; context?: "containers" | "container" | "session" | null; session?: {agent: string; profile?: string | null; models: string[]; id: string} | null; followCount?: number; followAttention?: boolean; canJumpToEnd?: boolean}>()
const emit = defineEmits<{"readable-top": [bottom: number]; "jump-to-end": []}>()
// The host status comes from the shared dashboard state, so every view shows it.
const dashboard = useDashboard()
watch(() => props.container, name => dashboard?.setMenuContext?.(name ?? null), {flush: 'post'})
onMounted(() => dashboard?.setMenuContext?.(props.container ?? null))
const host = computed(() => dashboard?.state.view?.host ?? null)
const bar = ref<HTMLElement | null>(null)
// Without host data the header has no host row: the root attribute collapses the row's height token.
watch(host, value => { document.documentElement.toggleAttribute("data-no-host", !value) }, {immediate: true})
const route = useRoute()
const quickSettings = ref<{openContext(id: string): void} | null>(null)
const home = computed(() => props.title === "JailBee")
const repos = computed(() => dashboard?.state.view?.repos ?? [])
const activeRepo = computed(() => repos.value.find(repo => repo.prefix === route?.params.prefix || repo.containers.some(row => row.name === props.container || row.name === route?.params.name)))
// Activity order is a server-owned projection of the scoped shared snapshot.
const recentRepos = computed(() => (dashboard?.state.view?.repository_activity_order ?? repos.value.map(repo => repo.prefix))
    .flatMap(prefix => repos.value.find(repo => repo.prefix === prefix) ?? []))
interface PopupContext {level: 'repository' | 'container' | 'session'; repo: RepoRow; row?: ContainerRow; items: ActionMenuEntry[]; session?: {agent: string; id: string; title?: string}}
const trail = computed(() => (props.crumbs ?? []).filter(crumb => crumb.label !== "JailBee").map(crumb => {
    const popup = crumbData(crumb)
    return {...crumb, label: popup?.level === 'container' ? popup.row?.short_name ?? crumb.label : crumb.label, popup}
}))
function crumbData(crumb: {label: string; to: RouteLocationRaw}): PopupContext | null {
    if (typeof crumb.to !== "object" || !("name" in crumb.to)) return null
    const params = crumb.to.params
    if (crumb.to.name === 'repo') {
        const repo = repos.value.find(repo => repo.prefix === params?.prefix)
        return repo ? {level: 'repository', repo, items: dashboard?.state.ownRepositoryMenus?.[repo.prefix] ?? []} : null
    }
    if (crumb.to.name === 'container') {
        const repo = repos.value.find(repo => repo.containers.some(row => row.name === params?.name))
        const row = repo?.containers.find(row => row.name === params?.name)
        return repo && row ? {level: 'container', repo, row, items: dashboard?.state.cardActionMenus?.[row.name] ?? []} : null
    }
    if (crumb.to.name === 'session') {
        const repo = repos.value.find(repo => repo.prefix === params?.prefix)
        const row = repo?.containers.find(row => row.name === props.container)
        if (!repo) return null
        const session = {agent: String(params?.agent), id: String(params?.sessionId), title: crumb.label}
        const live = row?.card?.sessions.some(s => s.agent === session.agent && s.session_id === session.id)
        const items = dashboard?.state.ownSessionMenus?.[row?.name ?? `repo:${repo.prefix}`] ?? []
        // Session liveness is browser-local availability, not tree placement.
        return {level: 'session', repo, row, session, items: live ? items : items.filter(item => 'items' in item || !['close-session', 'restart-session'].includes(item.view ?? ''))}
    }
    return null
}
const currentPopup = computed(() => {
    if (route?.name === 'repo') return crumbData({label: props.title, to: {name: 'repo', params: route.params}})
    if (props.context === 'container' && props.container) return crumbData({label: props.title, to: {name: 'container', params: {name: props.container}}})
    if (props.context === 'session' && props.session && route?.name === 'session') return crumbData({label: props.title, to: {name: 'session', params: route.params}})
    return null
})
const popupOpen = reactive<Record<string, boolean>>({})
provide('open-breadcrumb', (level: string) => {
    if (!settings.showTitleBar || (level !== 'global' && ![...trail.value.map(crumb => crumb.popup), currentPopup.value].some(popup => popup?.level === level))) return false
    void nextTick(() => { popupOpen[level] = true })
    return true
})
const shortcut = (level: string) => ({global: '1', repository: '2', container: '3', session: '4'} as Record<string, string>)[level]
const titleTooltip = computed(() => props.session ? `${props.title}\nAgent: ${props.session.agent}\nModels: ${props.session.models.join(', ')}\nSession ID: ${props.session.id}` : props.title)
function sessionAction(id: string) { quickSettings.value?.openContext(id) }
let observer: ResizeObserver | null = null
defineExpose({element: () => bar.value})
function publishReadableTop() {
    const boundary = bar.value ?? document.querySelector<HTMLElement>(".outdated")
    emit("readable-top", Math.max(0, boundary?.getBoundingClientRect().bottom ?? 0))
}

onMounted(() => {
    publishReadableTop()
    if (typeof ResizeObserver !== "undefined") {
        observer = new ResizeObserver(publishReadableTop)
        if (bar.value) observer.observe(bar.value)
    }
    window.addEventListener("scroll", publishReadableTop, {passive: true})
    window.addEventListener("resize", publishReadableTop)
    window.addEventListener("orientationchange", publishReadableTop)
})
watch(() => [props.title, props.crumbs, settings.showTitleBar], () => nextTick(() => {
    if (bar.value) observer?.observe(bar.value)
    publishReadableTop()
}), {deep: true})
onBeforeUnmount(() => {
    document.documentElement.removeAttribute("data-no-host")
    observer?.disconnect()
    window.removeEventListener("scroll", publishReadableTop)
    window.removeEventListener("resize", publishReadableTop)
    window.removeEventListener("orientationchange", publishReadableTop)
})
</script>

<template>
    <header v-if="settings.showTitleBar" ref="bar" class="title-bar">
        <div class="title-row">
        <nav aria-label="Breadcrumb" class="breadcrumbs">
            <span class="logo-wrap"><BreadcrumbPopup v-model:open="popupOpen.global" label="JailBee" level="global" :repos="recentRepos" :repo="activeRepo" :items="dashboard?.state.globalActions" :sections="dashboard?.state.menuSections">
                <button type="button" class="logo ui-focus-ring" title="JailBee (Ctrl+K, 1)" aria-label="JailBee"><img :src="logo" alt="" width="28" height="28" draggable="false"><span class="visually-hidden">JailBee</span></button>
            </BreadcrumbPopup></span>
            <h1 v-if="home" class="visually-hidden">{{ title }}</h1>
            <template v-else>
                <span class="separator" aria-hidden="true"><Icon name="forward" size="extra-small" /></span>
                <template v-for="(crumb, index) in trail" :key="index">
                    <span v-if="crumb.popup?.repo" class="crumb-dialog"><BreadcrumbPopup v-model:open="popupOpen[crumb.popup.level]" :label="crumb.label" v-bind="crumb.popup" :repos="recentRepos" :sections="dashboard?.state.menuSections" @session-action="sessionAction">
                        <button type="button" class="crumb-trigger ui-focus-ring" :title="`${crumb.label} (Ctrl+K, ${shortcut(crumb.popup.level)})`" :aria-label="crumb.label"><span>{{ crumb.label }}</span></button>
                    </BreadcrumbPopup></span>
                    <router-link v-else :to="crumb.to" :title="crumb.label" :aria-label="crumb.label"><span>{{ crumb.label }}</span></router-link><span class="separator" aria-hidden="true"><Icon name="forward" size="extra-small" /></span>
                </template>
                <h1 v-if="currentPopup" :title="titleTooltip" :aria-label="title" aria-current="page"><BreadcrumbPopup v-model:open="popupOpen[currentPopup.level]" :label="title" v-bind="currentPopup" :repos="recentRepos" :sections="dashboard?.state.menuSections" @session-action="sessionAction">
                    <button type="button" class="crumb-trigger ui-focus-ring" :title="`${titleTooltip}\nCtrl+K, ${shortcut(currentPopup.level)}`" :aria-label="title"><span>{{ title }}</span></button>
                </BreadcrumbPopup></h1>
                <h1 v-else :title="titleTooltip" :aria-label="title" aria-current="page">{{ title }}</h1>
            </template>
        </nav>
        <slot :icon-only-status="context === 'session'" />
        <QuickSettings ref="quickSettings" class="title-menu" :context="context" :session="session" :container="container" :follow-count="followCount" :can-jump-to-end="canJumpToEnd" @jump-to-end="emit('jump-to-end')" />
        </div>
        <HostBar v-if="host" :host="host" class="title-host" />
    </header>
    <div v-else-if="host" ref="bar" class="host-only"><HostBar :host="host" class="title-host" /></div>
    <QuickSettings v-if="!settings.showTitleBar" :context="context" :session="session" :container="container" :parent="crumbs?.at(-1)" :follow-count="followCount" :follow-attention="followAttention" :can-jump-to-end="canJumpToEnd" @jump-to-end="emit('jump-to-end')" />
</template>

<style scoped>
/* With the title bar off the host row stays as a thin sticky strip; the floating quick-settings trigger keeps its corner. */
.host-only { position: sticky; top: var(--app-banner-height, 0); z-index: var(--md-layer-sticky); box-sizing: border-box; background: var(--md-surface-container); border-bottom: 1px solid var(--md-outline-variant); padding-inline-end: calc(var(--quick-trigger-size) + var(--md-space-8)); }
.title-bar { position: sticky; top: var(--app-banner-height, 0); z-index: var(--md-layer-sticky); display: flex; flex-direction: column; box-sizing: border-box; height: var(--title-bar-height); background: var(--md-surface-container); border-bottom: 1px solid var(--md-outline-variant); min-width: 0; }
.title-row { display: flex; align-items: center; flex: none; box-sizing: border-box; height: var(--title-row-height); padding-inline: var(--md-space-12) var(--md-space-4); min-width: 0; }
.title-host { flex: none; }
.breadcrumbs { container-type: inline-size; display: flex; align-items: center; flex: 1; min-width: 0; overflow: hidden; }
.breadcrumbs a { display: flex; align-items: center; height: var(--title-row-height); overflow: hidden; white-space: nowrap; color: var(--md-on-surface-variant); font-size: var(--md-type-body-medium-size); text-decoration: none; }
/* The logo keeps its target size, but gives way before the labels' minimum
   budgets push the trail past the bar (large reader type on a phone). */
.logo-wrap { flex: 0 1 var(--md-icon-large); min-width: var(--md-icon-small); }
.logo { display: flex; align-items: center; justify-content: center; width: 100%; height: var(--title-row-height); border: 0; padding: 0; background: transparent; cursor: pointer; }
h1 .crumb-trigger { color: inherit; }
.logo img { display: block; width: min(100%, var(--md-logo-size)); height: auto; aspect-ratio: 1; object-fit: contain; }
/* The mark is a grey-and-amber illustration; e-ink shows it in greyscale. */
[data-theme="eink"] .logo img,
[data-profile="eink"] .logo img { filter: grayscale(1) contrast(1.4); }
.visually-hidden { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
.breadcrumbs a:not(.logo), .crumb-dialog, h1 { flex: 1 1 0; max-width: max-content; min-width: 3ch; }
.crumb-trigger { display: flex; align-items: center; width: 100%; height: var(--title-row-height); min-width: 0; border: 0; padding: 0; background: transparent; color: var(--md-on-surface-variant); font: inherit; cursor: pointer; }
.crumb-trigger span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.breadcrumbs a:focus-visible { outline: var(--md-focus-ring-width) solid var(--md-primary); outline-offset: calc(-1 * var(--md-focus-ring-offset)); }
.breadcrumbs a span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.separator { display: inline-flex; align-items: center; flex: none; padding: 0 var(--md-space-4); color: var(--md-on-surface-variant); }
h1 { font-size: var(--md-type-body-medium-size); line-height: var(--md-type-body-medium-line-height); font-weight: var(--md-type-emphasis-weight); margin: 0; min-width: 3ch; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
/* At enlarged reader type sizes, separators must not consume the label budgets. */
@container (max-width: 22rem) {
    .separator { padding-inline: 0; }
    .breadcrumbs a:not(.logo), .crumb-dialog, h1 { min-width: 1rem; }
}
</style>
