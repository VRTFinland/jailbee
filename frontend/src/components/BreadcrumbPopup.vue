<script setup lang="ts">
import {computed, inject, provide, watch} from "vue"
import {SESSION_MENU_IO, useAgentSessionStart} from "../composables/useAgentSessionStart"
import {useRoute, useRouter} from "vue-router"
import type {ActionMenuEntry, ContainerRow, MenuSection, RepoRow} from "../protocol"
import Dialog from "./ui/Dialog.vue"
import MenuRow from "./ui/MenuRow.vue"
import MenuSubmenuRow from "./ui/MenuSubmenuRow.vue"
import SubmenuLevels from "./ui/SubmenuLevels.vue"
import SubmenuBack from "./ui/SubmenuBack.vue"
import {useSubmenus} from "./ui/useSubmenus"
import ContainerCard from "./ui/ContainerCard.vue"
import MenuRowList from "./MenuRowList.vue"
import SessionPill from "./ui/SessionPill.vue"
import SessionPillPlaceholder from "./ui/SessionPillPlaceholder.vue"
import SessionTitle from "./ui/SessionTitle.vue"
import RecentSessionRows from './RecentSessionRows.vue'
import {liveSessions, recentSessions, type LiveSession} from '../recentSessions'
import {containerName} from '../containerNames'
import ContextActionViews from "./ContextActionViews.vue"
import {sortSessions} from "./ui/status"
import {SESSIONS_UNKNOWN} from "./ui/card/cardSessions"
import {actionMenuEntries, currentItems, flatMenuItems, menuRows, type MenuEntry, type MenuSubmenu} from "./ui/menuTree"
import {containerActions, isNewContainerAction, presentContextActions, useContextActions} from "../composables/contextActions"
import {closedFor} from "../blockedRuns"
import {useDashboard} from "../dashboard"
import {menuContainers, menuSiblings} from "../menuOrder"
import {settings} from "../settings"

const props = withDefaults(defineProps<{
    label: string; level: 'global' | 'repository' | 'container' | 'session'
    repos: RepoRow[]; repo?: RepoRow; row?: ContainerRow
    session?: {agent: string; id: string; title?: string} | null
    items?: ActionMenuEntry[]; sections?: MenuSection[]
    /** The logo's Repositories list; by default only on the front page, where no repository crumb exists. */
    listRepositories?: boolean
}>(), {items: () => [], sections: () => [], listRepositories: undefined})
const emit = defineEmits<{'session-action': [id: string]}>()
const open = defineModel<boolean>("open", {default: false})
const route = useRoute()
const router = useRouter()
const actions = useContextActions()
const dashboard = useDashboard()
const newSession = computed(() => props.row?.new_session ?? null)
const menuIO = inject(SESSION_MENU_IO, null)
const closed = computed(() => closedFor(dashboard?.mutationsBlocked))
const {start: startSession, starting} = useAgentSessionStart(() => props.row?.name ?? '')
function openSession(agent: string | null = null) {
    if (menuIO) { menuIO.start(agent); return }
    open.value = false
    void startSession({agent})
}
type PathEntry = MenuSubmenu & {repoPrefix?: string; recentSessions?: boolean}
const navigation = useSubmenus<PathEntry>(open, {shortcut: hiddenAction})
const {path, enter, back, onKey, onEscape} = navigation
function repository(entry?: PathEntry) { return props.repos.find(repo => repo.prefix === entry?.repoPrefix) }
function newContainer(repo: RepoRow) {
    return flatMenuItems(dashboard?.state.repositoryMenus[repo.prefix] ?? []).find(isNewContainerAction)
}
function newContainerRows(repo: RepoRow) {
    const item = newContainer(repo)
    return menuRows(actionMenuEntries(presentContextActions(item ? [{...item, section: ''}] : []), []))
}
function selectNewContainer(repo: RepoRow, id: string) {
    const item = newContainer(repo)
    if (!item || item.id !== id || item.disabled) return
    open.value = false
    actions.select(item)
}
provide('compact-context-actions', actions)
const siblings = computed(() => props.repo ? menuSiblings(dashboard?.state.view, props.repo, props.row?.name, settings.menuOrder) : [])
const parent = computed(() => siblings.value.find(row => row.name === props.row?.child?.orchestrator))
const children = computed(() => props.row?.orchestrator ? siblings.value.filter(row => row.child?.orchestrator === props.row?.name) : [])
const otherContainers = computed(() => siblings.value.filter(row => row !== parent.value && !children.value.includes(row)))
const sessions = computed(() => sortSessions(props.row?.card?.sessions ?? []).filter(s => s.session_id))
const recent = computed(() => recentSessions(liveSessions(props), props.repo && props.session
    ? {prefix: props.repo.prefix, agent: props.session.agent, id: props.session.id} : null))
const recentItem = computed(() => props.level === 'session' ? flatMenuItems(props.items).find(item => item.view === 'more-sessions' && !item.disabled) : undefined)
const sessionItemAttrs = computed((): Record<string, Record<string, string>> => recentItem.value ? {
    [recentItem.value.id]: {'data-submenu': 'recent-sessions', 'aria-expanded': String(!!path.value[0]?.value.recentSessions)},
} : {})
function openRecent(session: LiveSession) {
    open.value = false
    void router.push({name: 'session', params: {prefix: session.prefix, agent: session.agent, sessionId: session.id}})
}
const displayContainer = (name: string) => containerName(props, name, true)
const entries = computed(() => actionMenuEntries(presentContextActions(props.items), props.sections))
const listsRepos = computed(() => props.level === 'repository' || (props.level === 'global' && (props.listRepositories ?? route?.name === 'front')))
// The repository menu keeps its action tree, section headings included, behind one submenu row.
const rootEntries = computed<MenuEntry[]>(() => props.level !== 'repository' ? entries.value
    : entries.value.length ? [{kind: 'submenu', label: 'Actions', items: entries.value}] : [])
const rootRows = computed(() => menuRows(rootEntries.value))
const containerItems = (name: string) => actionMenuEntries(presentContextActions(containerActions(dashboard?.state.actionMenus[name] ?? [], true)), dashboard?.state.menuSections ?? [])
watch(() => route?.fullPath, () => { open.value = false })
watch(() => repository(path.value.at(-1)?.value), repo => {
    if (!repo && path.value.at(-1)?.value.repoPrefix) void back()
})
function hiddenAction(event: KeyboardEvent) {
    // Actions behind the card's menu or the Actions submenu keep their hotkeys at the root.
    const hidden = !path.value.length && (props.level === 'container' || props.level === 'repository')
        ? flatMenuItems(props.items).find(item => item.hotkey === event.key && !item.disabled) : undefined
    if (!hidden) return false
    select(hidden.id)
    return true
}
function enterRepo(repo: RepoRow, origin: HTMLElement) {
    void enter({kind: 'submenu', label: repo.prefix, items: [], repoPrefix: repo.prefix}, repo.prefix, origin)
}
function enterContainer(row: ContainerRow, event: MouseEvent) {
    void enter({kind: 'submenu', label: row.short_name, items: [], containerName: row.name}, row.short_name, event.currentTarget as HTMLElement)
}
function selectContainer(entry: PathEntry, id: string) {
    const item = flatMenuItems(containerActions(dashboard?.state.actionMenus[entry.containerName!] ?? [], true)).find(item => item.id === id)
    if (!item || item.disabled) return
    open.value = false
    actions.select(item, entry.containerName)
}
function select(id: string, depth = 0, origin?: HTMLElement) {
    const container = path.value.slice(0, depth).reverse().find(level => level.value.containerName)?.value
    if (container) { selectContainer(container, id); return }
    const item = flatMenuItems(props.items).find(entry => entry.id === id)
    if (!item || item.disabled) return
    if (item === recentItem.value) {
        void enter({kind: 'submenu', label: item.label, items: [], recentSessions: true}, item.label, origin)
        return
    }
    open.value = false
    if (props.level === 'session') emit('session-action', id)
    else actions.select(item, props.row?.name)
}
</script>

<template>
    <Dialog v-model:open="open" :title="label" placement="popover" hide-header class="ui-submenus" @keydown.capture="onKey" @escape-key-down="onEscape">
        <template #trigger><slot /></template>
        <template #default="{close}">
            <SubmenuLevels :label="label" :navigation="navigation" v-slot="{entry, level: depth, title, replace}">
                <SubmenuBack v-if="replace" :title="title" @click="back" />
                <template v-if="entry?.repoPrefix">
                    <template v-for="selectedRepo in [repository(entry)]" :key="entry.repoPrefix">
                        <template v-if="selectedRepo">
                            <MenuRow :to="{name: 'repo', params: {prefix: selectedRepo.prefix}}" @click="close">Open repository view</MenuRow>
                            <ContainerCard v-for="container in menuContainers(dashboard?.state.view, selectedRepo, settings.menuOrder)" :key="container.name" :row="container" :prefix="selectedRepo.prefix" breadcrumb :expanded="path[depth]?.value.containerName === container.name" :current="row?.name === container.name" @open="event => enterContainer(container, event)" @navigate="close" />
                            <MenuRowList :rows="newContainerRows(selectedRepo)" @select="id => selectNewContainer(selectedRepo!, id)" />
                        </template>
                    </template>
                </template>
                <template v-else-if="entry?.childContainers">
                    <template v-for="name in entry.childContainers" :key="name">
                        <template v-for="childRepo in repos.filter(repo => repo.containers.some(container => container.name === name))" :key="childRepo.prefix">
                            <ContainerCard v-for="child in childRepo.containers.filter(container => container.name === name)" :key="child.name" :row="child" :prefix="childRepo.prefix" breadcrumb :expanded="path[depth]?.value.containerName === child.name" :current="row?.name === child.name" @open="event => enterContainer(child, event)" @navigate="close" />
                        </template>
                    </template>
                </template>
                <template v-else-if="entry?.containerName">
                    <template v-for="cardRepo in repos.filter(repo => repo.containers.some(container => container.name === entry.containerName))" :key="cardRepo.prefix">
                        <div v-for="card in cardRepo.containers.filter(container => container.name === entry.containerName)" :key="card.name" class="ui-menu-card-header"><ContainerCard :row="card" :prefix="cardRepo.prefix" include-ancestors @navigate="close" /></div>
                    </template>
                    <MenuRowList :rows="menuRows(containerItems(entry.containerName))" :expanded="path[depth]?.label" @select="id => selectContainer(entry, id)" @open="(child, origin) => enter({...child, containerName: undefined}, child.label, origin)" />
                </template>
                <RecentSessionRows v-else-if="entry?.recentSessions" :sessions="recent" :container-label="displayContainer" @select="openRecent" />
                <MenuRowList v-else-if="entry" :rows="menuRows(currentItems(path.slice(0, depth).map(opened => opened.value), rootEntries, containerItems))" :expanded="path[depth]?.label" @select="id => select(id, depth)" @open="(entry, origin) => enter(entry, entry.label, origin)" />
                <template v-else>
                    <MenuRow v-if="level === 'global'" :to="{name: 'front'}" icon="home" :current="route.name === 'front'" @click="close">Dashboard</MenuRow>
                    <MenuRow v-if="level === 'repository' && repo" :to="{name: 'repo', params: {prefix: repo.prefix}}" @click="close">Open repository view</MenuRow>
                    <MenuRow v-if="level === 'container' && row" :to="{name: 'container', params: {name: row.name}}" @click="close">Open container view</MenuRow>
                    <ContainerCard v-if="level === 'container' && row" :row="row" :prefix="repo?.prefix" breadcrumb :expanded="path[depth]?.value.containerName === row.name" :current="true" @open="event => enterContainer(row!, event)" @navigate="close" />
                    <MenuRowList v-if="level !== 'container'" :rows="rootRows" :leading-divider="level === 'global'" :expanded="path[0]?.label" :item-attrs="sessionItemAttrs" @select="(id, origin) => select(id, 0, origin)" @open="(entry, origin) => enter(entry, entry.label, origin)" />
                    <template v-if="listsRepos">
                        <MenuRow heading section-start>Repositories</MenuRow>
                        <MenuSubmenuRow v-for="sibling in repos" :key="sibling.prefix" :label="sibling.prefix" icon="folder"
                            :current="repo?.prefix === sibling.prefix" :expanded="path[0]?.value.repoPrefix === sibling.prefix" @open="origin => enterRepo(sibling, origin)" />
                        <MenuRow v-if="!repos.length">No repositories</MenuRow>
                    </template>
                    <template v-else-if="level === 'container'">
                        <MenuRow v-if="parent" heading section-start>Orchestrator</MenuRow>
                        <ContainerCard v-if="parent" :row="parent" :prefix="repo?.prefix" breadcrumb :expanded="path[depth]?.value.containerName === parent.name" @open="event => enterContainer(parent!, event)" @navigate="close" />
                        <MenuRow v-if="children.length" heading section-start>Child containers</MenuRow>
                        <ContainerCard v-for="child in children" :key="child.name" :row="child" :prefix="repo?.prefix" breadcrumb :expanded="path[depth]?.value.containerName === child.name" @open="event => enterContainer(child, event)" @navigate="close" />
                        <MenuRow v-if="otherContainers.length" heading section-start>Other containers</MenuRow>
                        <ContainerCard v-for="sibling in otherContainers" :key="sibling.name"
                            :row="sibling" :prefix="repo?.prefix" breadcrumb :expanded="path[depth]?.value.containerName === sibling.name" @open="event => enterContainer(sibling, event)" @navigate="close" />
                    </template>
                    <template v-else-if="level === 'session'">
                        <template v-if="newSession">
                            <MenuRow action icon="add" :disabled="starting" v-bind="closed" @click="openSession()">{{ newSession.effective ? `New session (${newSession.effective})` : 'New session' }}</MenuRow>
                            <MenuRow v-for="agent in newSession.agents" :key="agent" action icon="add" :disabled="starting" v-bind="closed" @click="openSession(agent)">New session with {{ agent }}</MenuRow>
                        </template>
                        <MenuRow v-for="s in sessions" :key="`${s.agent}/${s.session_id}`"
                            :to="{name: 'session', params: {prefix: repo?.prefix, agent: s.agent, sessionId: s.session_id}}"
                            :current="session?.agent === s.agent && session?.id === s.session_id" @click="close">
                            <SessionTitle :title="s.title ?? s.agent" />
                            <SessionPill :state="s.state" :age="s.activity_age_seconds" :agent="s.agent" :recent-idle="s.recent_idle" />
                        </MenuRow>
                        <MenuRow v-if="session && !sessions.some(s => s.agent === session?.agent && s.session_id === session?.id)"
                            :to="{name: 'session', params: {prefix: repo?.prefix, agent: session.agent, sessionId: session.id}}" current @click="close"><SessionTitle :title="session.title || label" /><SessionPillPlaceholder /></MenuRow>
                        <MenuRow v-else-if="!sessions.length">{{ row?.card?.sessions_known === false ? SESSIONS_UNKNOWN : 'No live sessions' }}</MenuRow>
                    </template>
                </template>
            </SubmenuLevels>
        </template>
    </Dialog>
    <ContextActionViews :actions="actions" />
</template>
