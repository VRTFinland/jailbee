<script setup lang="ts">
import {computed, inject, nextTick, onBeforeUnmount, onMounted, provide, reactive, ref, watch} from "vue"
import QuickSettings from "./QuickSettings.vue"
import Icon from "./ui/Icon.vue"
import HostBar from "./ui/HostBar.vue"
import ContainerActions from "./ContainerActions.vue"
import ContainerActionTrigger from "./ui/ContainerActionTrigger.vue"
import BreadcrumbPopup from "./BreadcrumbPopup.vue"
import {useDashboard} from "../dashboard"
import {containerName} from "../containerNames"
import logo from "../assets/jailbee-mark.png"
import {useRoute, type RouteLocationRaw} from "vue-router"
import {containerActions} from "../composables/contextActions"
import {menuRepositories} from "../menuOrder"
import {settings} from "../settings"
import type {ActionMenuEntry, ContainerRow, RepoRow} from '../protocol'

const props = defineProps<{container?: string | null; cardConstrained?: boolean; title: string; fallbackTitle?: boolean; crumbs?: {label: string; to: RouteLocationRaw | null}[]; context?: "containers" | "container" | "session" | null; session?: {agent: string; profile?: string | null; models: string[]; id: string} | null; followCount?: number}>()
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
const publishTitle = inject<(key: string, labels: string[]) => void>('view-title', () => {})
// Capture the mounted view's identity so delayed updates cannot rename a newer page.
const titleKey = route?.name === 'container-files' ? `container-files:${route.params.name}` : route?.path ?? ''
watch(() => [props.title, dashboard?.state.view, ...(props.crumbs ?? []).map(crumb => crumb.label)] as const, () => {
    const parents = [...(props.crumbs ?? [])].reverse()
        .filter(crumb => crumb.to && typeof crumb.to === 'object' && 'name' in crumb.to && ['repo', 'container', 'session'].includes(String(crumb.to.name)))
        .map(crumb => typeof crumb.to === 'object' && crumb.to && 'name' in crumb.to && crumb.to.name === 'container'
            ? containerName(dashboard?.state.view, crumb.label) : crumb.label)
        .filter(label => label !== 'Loading…' && label !== props.title)
    publishTitle(titleKey, [props.title === 'Loading…' ? '' : props.title, ...parents])
}, {immediate: true})
const quickSettings = ref<{openContext(id: string): void} | null>(null)
const home = computed(() => props.title === "JailBee")
const repos = computed(() => dashboard?.state.view?.repos ?? [])
const activeRepo = computed(() => repos.value.find(repo => repo.prefix === route?.params.prefix || repo.containers.some(row => row.name === props.container || row.name === route?.params.name)))
const containerSummary = computed(() => {
    const repo = repos.value.find(repo => repo.containers.some(row => row.name === props.container))
    const row = repo?.containers.find(row => row.name === props.container)
    return repo && row ? {row, prefix: repo.prefix} : null
})
const recentRepos = computed(() => menuRepositories(dashboard?.state.view, settings.menuOrder))
// Opening a repository, container or session view is use: it moves up the recent-use menu order.
const visited = computed(() => {
    if (route?.name === 'repo') return {prefix: String(route.params.prefix), container: null}
    if (route?.name === 'container') return activeRepo.value ? {prefix: activeRepo.value.prefix, container: String(route.params.name)} : null
    if (route?.name === 'session') return {prefix: String(route.params.prefix), container: props.container ?? null}
    return null
})
watch(() => visited.value && `${visited.value.prefix}\n${visited.value.container ?? ''}`, key => {
    if (key && visited.value) dashboard?.visit?.(visited.value.prefix, visited.value.container)
}, {immediate: true})
interface PopupContext {level: 'repository' | 'container' | 'session'; repo: RepoRow; row?: ContainerRow; items: ActionMenuEntry[]; session?: {agent: string; id: string; title?: string}}
type Level = 'repository' | 'container' | 'session'
function routeLevel(to: RouteLocationRaw | null): Level | null {
    if (!to) return 'container'
    if (typeof to !== 'object' || !('name' in to)) return null
    return ({repo: 'repository', container: 'container', session: 'session'} as Record<string, Level>)[String(to.name)] ?? null
}
const iconFor = (level: Level) => ({repository: 'folder', container: 'deployed-code', session: 'chat'} as const)[level]
const trail = computed(() => (props.crumbs ?? []).filter(crumb => crumb.label !== "JailBee").map(crumb => {
    const popup = crumbData(crumb)
    return {...crumb, level: routeLevel(crumb.to), label: popup?.level === 'container' ? popup.row?.short_name ?? crumb.label : crumb.label, popup}
}))
const currentLevel = computed<Level | null>(() => {
    if (route?.name === 'subagent') return null
    return currentPopup.value?.level ?? (props.context === 'container' || props.context === 'session' ? props.context : route?.name === 'repo' ? 'repository' : null)
})
function crumbData(crumb: {label: string; to: RouteLocationRaw | null}): PopupContext | null {
    if (!crumb.to || typeof crumb.to !== "object" || !("name" in crumb.to)) return null
    const params = crumb.to.params
    if (crumb.to.name === 'repo') {
        const repo = repos.value.find(repo => repo.prefix === params?.prefix)
        return repo ? {level: 'repository', repo, items: dashboard?.state.ownRepositoryMenus?.[repo.prefix] ?? []} : null
    }
    if (crumb.to.name === 'container') {
        const repo = repos.value.find(repo => repo.containers.some(row => row.name === params?.name))
        const row = repo?.containers.find(row => row.name === params?.name)
        return repo && row ? {level: 'container', repo, row, items: containerActions(dashboard?.state.actionMenus?.[row.name] ?? [])} : null
    }
    if (crumb.to.name === 'session') {
        const repo = repos.value.find(repo => repo.prefix === params?.prefix)
        const row = repo?.containers.find(row => row.name === props.container)
        if (!repo) return null
        const session = {agent: String(params?.agent), id: String(params?.sessionId), title: crumb.label}
        const live = row?.card?.sessions.some(s => s.agent === session.agent && s.session_id === session.id)
        const items = dashboard?.state.ownSessionMenus?.[row?.name ?? `repo:${repo.prefix}`] ?? []
        // Session liveness is browser-local availability, not tree placement.
        return {level: 'session', repo, row, session, items: live ? items : items.filter(item => 'items' in item || !['close-session', 'restart-session', 'restart-as'].includes(item.view ?? ''))}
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
    if (level !== 'global' && ![...trail.value.map(crumb => crumb.popup), currentPopup.value].some(popup => popup?.level === level)) return false
    void nextTick(() => { popupOpen[level] = true })
    return true
})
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
watch(() => [props.title, props.crumbs], () => nextTick(() => {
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
    <header ref="bar" class="title-bar">
        <div class="title-row">
        <nav aria-label="Breadcrumb" class="breadcrumbs">
            <span class="logo-wrap"><BreadcrumbPopup v-model:open="popupOpen.global" label="JailBee" level="global" :repos="recentRepos" :repo="activeRepo" :items="dashboard?.state.globalActions" :sections="dashboard?.state.menuSections">
                <button type="button" class="logo ui-focus-ring" title="JailBee" aria-label="JailBee"><img :src="logo" alt="" width="28" height="28" draggable="false"><span class="visually-hidden">JailBee</span></button>
            </BreadcrumbPopup></span>
            <h1 v-if="home" class="visually-hidden">{{ title }}</h1>
            <template v-else>
                <span class="separator" aria-hidden="true"><Icon name="forward" size="extra-small" /></span>
                <template v-for="(crumb, index) in trail" :key="index">
                    <span v-if="crumb.popup?.repo" class="crumb-dialog" :data-level="crumb.level"><BreadcrumbPopup v-model:open="popupOpen[crumb.popup.level]" :label="crumb.label" v-bind="crumb.popup" :repos="recentRepos" :sections="dashboard?.state.menuSections" @session-action="sessionAction">
                        <button type="button" class="crumb-trigger ui-focus-ring" :title="crumb.label" :aria-label="crumb.label"><Icon v-if="crumb.level" :name="iconFor(crumb.level)" size="small" /><span class="crumb-label">{{ crumb.label }}</span></button>
                    </BreadcrumbPopup></span>
                    <router-link v-else-if="crumb.to" :to="crumb.to" :title="crumb.label" :aria-label="crumb.label" :data-level="crumb.level"><Icon v-if="crumb.level" :name="iconFor(crumb.level)" size="small" /><span class="crumb-label">{{ crumb.label }}</span></router-link><span v-else class="crumb-placeholder" data-level="container"><Icon name="deployed-code" size="small" /><span class="crumb-label">{{ crumb.label }}</span></span><span class="separator" aria-hidden="true"><Icon name="forward" size="extra-small" /></span>
                </template>
                <h1 v-if="currentPopup" :class="{'fallback-title': fallbackTitle}" :data-level="currentLevel" :title="titleTooltip" :aria-label="title" aria-current="page"><BreadcrumbPopup v-model:open="popupOpen[currentPopup.level]" :label="title" v-bind="currentPopup" :repos="recentRepos" :sections="dashboard?.state.menuSections" @session-action="sessionAction">
                    <button type="button" class="crumb-trigger ui-focus-ring" :title="titleTooltip" :aria-label="title"><Icon v-if="currentLevel" :name="iconFor(currentLevel)" size="small" /><span class="crumb-label">{{ title }}</span></button>
                </BreadcrumbPopup></h1>
                <h1 v-else :class="{'fallback-title': fallbackTitle}" :data-level="currentLevel" :title="titleTooltip" :aria-label="title" aria-current="page"><Icon v-if="currentLevel" :name="iconFor(currentLevel)" size="small" /><span class="crumb-label">{{ title }}</span></h1>
            </template>
        </nav>
        <slot />
        <template v-if="(context === 'session' || context === 'container' || container) && (context !== 'session' || !settings.sessionContainerCard || cardConstrained)">
            <ContainerActions v-if="containerSummary && container && (context !== 'session' || dashboard?.state.connected) && dashboard?.state.actionMenus?.[container]?.length" :key="container" :name="container" :summary="containerSummary">
                <template #trigger><ContainerActionTrigger data-container-menu :label="`Container actions for ${containerSummary.row.short_name}`" /></template>
            </ContainerActions>
            <ContainerActionTrigger v-else label="Container actions" disabled />
        </template>
        <QuickSettings ref="quickSettings" class="title-menu" :context="context" :session="session" :container="container" :follow-count="followCount" @jump-to-end="emit('jump-to-end')" />
        </div>
        <HostBar v-if="host" :host="host" :containers="repos.flatMap(repo => repo.containers)" class="title-host" />
    </header>
</template>

<style scoped>
.title-bar { position: sticky; top: var(--app-banner-height, 0); z-index: var(--md-layer-sticky); display: flex; flex-direction: column; box-sizing: border-box; height: var(--title-bar-height); background: var(--md-surface-container); border-bottom: 1px solid var(--md-outline-variant); min-width: 0; }
.title-row { display: flex; align-items: center; flex: none; box-sizing: border-box; height: var(--title-row-height); padding-inline: var(--md-space-12) var(--md-space-4); min-width: 0; }
.title-host { flex: none; }
.breadcrumbs { container-type: inline-size; display: flex; align-items: center; flex: 1; min-width: 0; overflow: hidden; }
.breadcrumbs :is(a, .crumb-placeholder) { display: flex; align-items: center; height: var(--title-row-height); overflow: hidden; white-space: nowrap; color: var(--md-on-surface-variant); font-size: var(--md-type-body-medium-size); text-decoration: none; }
/* The logo keeps its target size, but gives way before the labels' minimum
   budgets push the trail past the bar (large reader type on a phone). */
.logo-wrap { flex: 0 1 var(--md-icon-large); min-width: var(--md-icon-small); }
.logo { display: flex; align-items: center; justify-content: center; width: 100%; height: var(--title-row-height); border: 0; padding: 0; background: transparent; cursor: pointer; }
h1.fallback-title { color: var(--md-on-surface-variant); }
h1 .crumb-trigger { color: inherit; }
.logo img { display: block; width: min(100%, var(--md-logo-size)); height: auto; aspect-ratio: 1; object-fit: contain; }
/* The mark is a grey-and-amber illustration; e-ink shows it in greyscale. */
[data-theme="eink"] .logo img,
[data-profile="eink"] .logo img { filter: grayscale(1) contrast(1.4); }
.visually-hidden { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
.breadcrumbs a:not(.logo), .crumb-dialog, h1 { flex: 1 1 0; max-width: max-content; min-width: 3ch; }
.crumb-trigger { display: flex; align-items: center; width: 100%; height: var(--title-row-height); min-width: 0; border: 0; padding: 0; background: transparent; color: var(--md-on-surface-variant); font: inherit; cursor: pointer; }
.crumb-trigger span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
[data-level] svg { flex: none; }
[data-level] .crumb-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
[data-level] .crumb-trigger, a[data-level], .crumb-placeholder, h1[data-level] { gap: var(--md-space-4); }
h1[data-level]:not(:has(.crumb-trigger)) { display: flex; align-items: center; }
.breadcrumbs a:focus-visible { outline: var(--md-focus-ring-width) solid var(--md-primary); outline-offset: calc(-1 * var(--md-focus-ring-offset)); }
.breadcrumbs a span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.separator { display: inline-flex; align-items: center; flex: none; padding: 0 var(--md-space-4); color: var(--md-on-surface-variant); }
h1 { font-size: var(--md-type-body-medium-size); line-height: var(--md-type-body-medium-line-height); font-weight: var(--md-type-emphasis-weight); margin: 0; min-width: 3ch; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
/* Use the space left by the title bar's actions, including on wider phones. */
@container (max-width: 26rem) {
    .separator { padding-inline: 0; flex: 0 1 var(--md-space-8); min-width: 0; overflow: hidden; }
    .separator :deep(svg) { max-width: 100%; }
    .logo-wrap + .separator { display: none; }
    [data-level="repository"] .crumb-label, [data-level="session"] .crumb-label { display: none; }
    /* Container crumbs keep the shared flex basis so text crumbs (such as
       the subagent title) also get room. Only the container label wraps. */
    .breadcrumbs :is([data-level="container"].crumb-placeholder, a[data-level="container"], [data-level="container"] .crumb-trigger) { gap: 0; }
    .breadcrumbs [data-level="container"] .crumb-label {
        display: -webkit-box;
        -webkit-box-orient: vertical;
        -webkit-line-clamp: 2;
        white-space: normal;
        overflow-wrap: anywhere;
        line-height: min(var(--md-type-label-medium-line-height), calc(var(--title-row-height) / 2));
    }
    .breadcrumbs a:not(.logo), .crumb-dialog, h1 { min-width: 1rem; }
    /* Spend spare width on the text title, without making it a fixed target. */
    h1:not([data-level]) { flex-basis: var(--md-space-24); }
    .breadcrumbs :is(a, .crumb-dialog, h1):is([data-level="repository"], [data-level="session"]) {
        min-width: var(--md-target-min);
        justify-content: center;
    }
    :is([data-level="repository"], [data-level="session"]) .crumb-trigger { justify-content: center; }
}
</style>
