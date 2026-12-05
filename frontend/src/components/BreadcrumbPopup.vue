<script setup lang="ts">
import {computed, nextTick, provide, ref, watch} from "vue"
import {useRoute} from "vue-router"
import type {ActionMenuEntry, ContainerRow, MenuSection, RepoRow} from "../protocol"
import Dialog from "./ui/Dialog.vue"
import MenuRow from "./ui/MenuRow.vue"
import Icon from "./ui/Icon.vue"
import ContainerCard from "./ui/ContainerCard.vue"
import MenuRowList from "./MenuRowList.vue"
import SessionPill from "./ui/SessionPill.vue"
import SessionTitle from "./ui/SessionTitle.vue"
import ContextActionViews from "./ContextActionViews.vue"
import {sortSessions} from "./ui/status"
import {actionMenuEntries, flatMenuItems, menuRows, type MenuEntry, type MenuSubmenu} from "./ui/menuTree"
import {presentContextActions, useContextActions} from "../composables/contextActions"
import {useDashboard} from "../dashboard"

const props = withDefaults(defineProps<{
    label: string; level: 'global' | 'repository' | 'container' | 'session'
    repos: RepoRow[]; repo?: RepoRow; row?: ContainerRow
    session?: {agent: string; id: string; title?: string} | null
    items?: ActionMenuEntry[]; sections?: MenuSection[]
}>(), {items: () => [], sections: () => []})
const emit = defineEmits<{'session-action': [id: string]}>()
const open = defineModel<boolean>("open", {default: false})
const route = useRoute()
const actions = useContextActions()
const dashboard = useDashboard()
type PathEntry = MenuSubmenu & {repoPrefix?: string}
const path = ref<PathEntry[]>([])
const selectedRepo = computed(() => props.repos.find(repo => repo.prefix === path.value.at(-1)?.repoPrefix))
const repoContainers = computed(() => {
    const age = (container: ContainerRow) => Math.min(...(container.card?.sessions ?? []).flatMap(session => session.activity_age_seconds == null ? [] : [session.activity_age_seconds]))
    return [...(selectedRepo.value?.containers ?? [])].sort((a, b) => age(a) - age(b))
})
const newContainer = computed(() => flatMenuItems(dashboard?.state.repositoryMenus[selectedRepo.value?.prefix ?? ''] ?? []).find(item => item.label === 'New container…'))
const newContainerRows = computed(() => menuRows(actionMenuEntries(presentContextActions(newContainer.value ? [{...newContainer.value, section: ''}] : []), [])))
function selectNewContainer(id: string) {
    const item = newContainer.value
    if (!item || item.id !== id || item.disabled) return
    open.value = false
    actions.select(item)
}
provide('compact-context-actions', actions)
const siblings = computed(() => (props.repo?.containers ?? []).filter(container => container.name !== props.row?.name))
const sessions = computed(() => sortSessions(props.row?.card?.sessions ?? []).filter(s => s.session_id))
const entries = computed(() => actionMenuEntries(presentContextActions(props.items), props.sections))
const visibleRepos = computed(() => props.level === 'repository' ? props.repos.filter(r => r.prefix !== props.repo?.prefix) : props.repos)
const rows = computed(() => menuRows(path.value.at(-1)?.items ?? entries.value))
const childNames = computed(() => path.value.at(-1)?.childContainers)
const childCards = computed(() => (childNames.value ?? []).flatMap(name => {
    const repo = props.repos.find(repo => repo.containers.some(container => container.name === name))
    const child = repo?.containers.find(container => container.name === name)
    return child && repo ? [{row: child, prefix: repo.prefix}] : []
}))
const panel = ref<HTMLElement>()
watch(() => route?.fullPath, () => { open.value = false })
watch(open, value => { if (!value) { path.value = [] } })
watch(selectedRepo, async repo => {
    if (!repo && path.value.at(-1)?.repoPrefix) {
        path.value.pop()
        await nextTick()
        panel.value?.querySelector<HTMLElement>('a[href], button:not(:disabled)')?.focus()
    }
})
function navigate(event: KeyboardEvent) {
    if (event.ctrlKey || event.metaKey || event.altKey || (event.target as HTMLElement)?.closest('input, textarea, select, [contenteditable="true"]')) return
    const hotkey = Array.from(panel.value?.querySelectorAll<HTMLElement>('[data-hotkey]:not(:disabled):not([aria-disabled="true"])') ?? [])
        .find(row => row.dataset.hotkey === event.key && !row.closest('[hidden]'))
    if (hotkey) { event.preventDefault(); event.stopPropagation(); hotkey.click(); return }
    if (event.key === 'Escape' && (path.value.length || selectedRepo.value)) {
        event.preventDefault(); event.stopPropagation(); void back(); return
    }
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return
    const links = Array.from((event.currentTarget as HTMLElement).querySelectorAll<HTMLElement>("a[href], button:not(:disabled)"))
    if (!links.length) return
    const index = links.indexOf(document.activeElement as HTMLElement)
    const next = event.key === "Home" ? 0 : event.key === "End" ? links.length - 1
        : (index + (event.key === "ArrowDown" ? 1 : -1) + links.length) % links.length
    event.preventDefault()
    event.stopPropagation()
    links[next]?.focus()
}
function findSubmenu(entries: MenuEntry[], label: string): MenuSubmenu | undefined {
    for (const entry of entries) {
        if (entry.kind === 'submenu' && entry.label === label) return entry
        if (entry.kind === 'group') {
            const found = findSubmenu(entry.items, label)
            if (found) return found
        }
    }
}
async function enter(label: string) {
    const entry = findSubmenu(path.value.at(-1)?.items ?? entries.value, label)
    if (!entry) return
    path.value.push(entry)
    await nextTick()
    panel.value?.querySelector<HTMLElement>(entry.childContainers ? '[data-container] .list-row-link' : 'button:not([data-back])')?.focus()
}
async function enterRepo(repo: RepoRow) {
    path.value.push({kind: "submenu", label: repo.prefix, items: [], repoPrefix: repo.prefix})
    await nextTick()
    panel.value?.querySelector<HTMLElement>('a[href]')?.focus()
}
async function back() {
    const origin = path.value.pop()
    await nextTick()
    Array.from(panel.value?.querySelectorAll<HTMLElement>('[data-submenu]') ?? [])
        .find(row => row.dataset.submenu === origin?.label)?.focus()
}
function select(id: string) {
    const item = flatMenuItems(props.items).find(entry => entry.id === id)
    if (!item || item.disabled) return
    open.value = false
    if (props.level === 'session') emit('session-action', id)
    else actions.select(item, props.row?.name)
}
</script>

<template>
    <Dialog v-model:open="open" :title="label" placement="popover" hide-header @keydown.capture="navigate">
        <template #trigger><slot /></template>
        <template #default="{close}">
            <div ref="panel">
                <MenuRow v-if="!path.length && !selectedRepo && level === 'global'" :to="{name: 'front'}" icon="home" :current="route.name === 'front'" @click="close">Dashboard</MenuRow>
                <MenuRow v-if="!path.length && !selectedRepo && level === 'repository' && repo" :to="{name: 'repo', params: {prefix: repo.prefix}}" @click="close">Open repository view</MenuRow>
                <MenuRow v-if="!path.length && !selectedRepo && level === 'container' && row" :to="{name: 'container', params: {name: row.name}}" @click="close">Open container view</MenuRow>
                <ContainerCard v-if="!path.length && !selectedRepo && level === 'container' && row" :row="row" :prefix="repo?.prefix" compact @navigate="close" />
                <MenuRow v-if="path.length || selectedRepo" action data-back icon="back" @click="back">Back</MenuRow>
                <template v-if="selectedRepo">
                    <MenuRow :to="{name: 'repo', params: {prefix: selectedRepo.prefix}}" @click="close">Open repository view</MenuRow>
                    <ContainerCard v-for="container in repoContainers" :key="container.name" :row="container" :prefix="selectedRepo.prefix" compact @navigate="close" />
                    <MenuRowList :rows="newContainerRows" @select="selectNewContainer" />
                </template>
                <ContainerCard v-for="child in childCards" :key="child.row.name" :row="child.row" :prefix="child.prefix" compact @navigate="close" />
                <MenuRowList v-if="!selectedRepo && !childNames && (path.length || (level !== 'global' && level !== 'repository'))" :rows="rows" :leading-divider="!path.length && !selectedRepo && level === 'container'" @select="select" @open="enter" />
                <MenuRowList v-if="!path.length && !selectedRepo && (level === 'global' || level === 'repository')" :rows="rows" :leading-divider="true" @select="select" @open="enter" />
                <template v-if="!path.length && !selectedRepo">
                    <template v-if="level === 'global' || level === 'repository'">
                        <MenuRow v-if="level === 'global' || visibleRepos.length" heading section-start>Repositories</MenuRow>
                        <MenuRow v-for="sibling in visibleRepos" :key="sibling.prefix"
                            :data-submenu="sibling.prefix" action icon="folder"
                            :current="repo?.prefix === sibling.prefix" @click="enterRepo(sibling)"><span class="ui-menu-label">{{ sibling.prefix }}</span><span class="ui-menu-key" /><span class="ui-menu-chevron"><Icon name="forward" size="small" /></span></MenuRow>
                        <MenuRow v-if="!repos.length">No repositories</MenuRow>
                    </template>
                    <template v-else-if="level === 'container'">
                        <MenuRow v-if="siblings.length" heading section-start>Other containers</MenuRow>
                        <ContainerCard v-for="sibling in siblings" :key="sibling.name"
                            :row="sibling" :prefix="repo?.prefix" compact @navigate="close" />
                    </template>
                    <template v-else>
                        <MenuRow v-for="s in sessions" :key="`${s.agent}/${s.session_id}`"
                            :to="{name: 'session', params: {prefix: repo?.prefix, agent: s.agent, sessionId: s.session_id}}"
                            :current="session?.agent === s.agent && session?.id === s.session_id" @click="close">
                            <SessionTitle :title="s.latest_task || s.agent" />
                            <SessionPill :state="s.state" :age="s.activity_age_seconds" :agent="s.agent" :recent-idle="s.recent_idle" />
                        </MenuRow>
                        <MenuRow v-if="session && !sessions.some(s => s.agent === session?.agent && s.session_id === session?.id)"
                            :to="{name: 'session', params: {prefix: repo?.prefix, agent: session.agent, sessionId: session.id}}" current @click="close"><SessionTitle :title="session.title || label" /></MenuRow>
                        <MenuRow v-else-if="!sessions.length">No live sessions</MenuRow>
                    </template>
                </template>
            </div>
        </template>
    </Dialog>
    <ContextActionViews :actions="actions" />
</template>
