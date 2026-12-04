<script setup lang="ts">
import {computed, nextTick, provide, ref, watch} from "vue"
import {useRoute} from "vue-router"
import type {ActionMenuEntry, ContainerRow, MenuSection, RepoRow} from "../protocol"
import Dialog from "./ui/Dialog.vue"
import MenuRow from "./ui/MenuRow.vue"
import ContainerCard from "./ui/ContainerCard.vue"
import MenuRowList from "./MenuRowList.vue"
import SessionPill from "./ui/SessionPill.vue"
import ContextActionViews from "./ContextActionViews.vue"
import {sortSessions} from "./ui/status"
import {actionMenuEntries, flatMenuItems, menuRows, type MenuEntry, type MenuSubmenu} from "./ui/menuTree"
import {presentContextActions, useContextActions} from "../composables/contextActions"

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
provide('compact-context-actions', actions)
const siblings = computed(() => (props.repo?.containers ?? []).filter(container => container.name !== props.row?.name))
const sessions = computed(() => sortSessions(props.row?.card?.sessions ?? []).filter(s => s.session_id))
const entries = computed(() => actionMenuEntries(presentContextActions(props.items), props.sections))
const path = ref<MenuSubmenu[]>([])
const moreRepos = ref(false)
const recentRepos = computed(() => {
    const first = props.repos.slice(0, 3)
    if (props.repo && !first.some(r => r.prefix === props.repo?.prefix)) {
        const current = props.repos.find(r => r.prefix === props.repo?.prefix)
        if (current) first.splice(2, 1, current)
    }
    return first
})
const remainingRepos = computed(() => props.repos.filter(r => !recentRepos.value.some(recent => recent.prefix === r.prefix)))
const rows = computed(() => menuRows(path.value.at(-1)?.items ?? entries.value))
const panel = ref<HTMLElement>()
watch(() => route?.fullPath, () => { open.value = false })
watch(open, value => { if (!value) { path.value = []; moreRepos.value = false } })
function navigate(event: KeyboardEvent) {
    if (event.ctrlKey || event.metaKey || event.altKey || (event.target as HTMLElement)?.closest('input, textarea, select, [contenteditable="true"]')) return
    const hotkey = Array.from(panel.value?.querySelectorAll<HTMLElement>('[data-hotkey]:not(:disabled):not([aria-disabled="true"])') ?? [])
        .find(row => row.dataset.hotkey === event.key && !row.closest('[hidden]'))
    if (hotkey) { event.preventDefault(); event.stopPropagation(); hotkey.click(); return }
    if (event.key === 'Escape' && moreRepos.value) { event.preventDefault(); event.stopPropagation(); moreRepos.value = false; return }
    if (event.key === 'Escape' && path.value.length) {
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
    panel.value?.querySelector<HTMLElement>('button:not([data-back])')?.focus()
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
                <MenuRow v-if="moreRepos" action data-back icon="back" @click="moreRepos = false">Back</MenuRow>
                <MenuRow v-if="!path.length && level === 'global'" :to="{name: 'front'}" icon="home" :current="route.name === 'front'" @click="close">Dashboard</MenuRow>
                <MenuRow v-if="!moreRepos && !path.length && level === 'repository' && repo" :to="{name: 'repo', params: {prefix: repo.prefix}}" @click="close">Open repository view</MenuRow>
                <MenuRow v-if="!moreRepos && !path.length && level === 'container' && row" :to="{name: 'container', params: {name: row.name}}" @click="close">Open container view</MenuRow>
                <ContainerCard v-if="!path.length && level === 'container' && row" :row="row" :prefix="repo?.prefix" compact @navigate="close" />
                <MenuRow v-if="path.length" action data-back icon="back" @click="back">Back</MenuRow>
                <MenuRowList v-if="!moreRepos" :rows="rows" :leading-divider="!path.length && (level === 'container' || level === 'repository')" @select="select" @open="enter" />
                <template v-if="!path.length">
                    <template v-if="level === 'global' || level === 'repository'">
                        <MenuRow v-if="!moreRepos" heading section-start>Repositories</MenuRow>
                        <MenuRow v-for="sibling in level === 'global' ? repos : moreRepos ? remainingRepos : recentRepos" :key="sibling.prefix"
                            :to="{name: 'repo', params: {prefix: sibling.prefix}}" icon="folder"
                            :current="repo?.prefix === sibling.prefix" @click="close">{{ sibling.prefix }}</MenuRow>
                        <MenuRow v-if="level === 'repository' && !moreRepos && remainingRepos.length" action @click="moreRepos = true">More ▸</MenuRow>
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
                            <span class="session-name">{{ s.latest_task || s.agent }}</span>
                            <SessionPill :state="s.state" :age="s.activity_age_seconds" :agent="s.agent" :recent-idle="s.recent_idle" />
                        </MenuRow>
                        <MenuRow v-if="session && !sessions.some(s => s.agent === session?.agent && s.session_id === session?.id)"
                            :to="{name: 'session', params: {prefix: repo?.prefix, agent: session.agent, sessionId: session.id}}" current @click="close">{{ session.title || label }}</MenuRow>
                        <MenuRow v-else-if="!sessions.length">No live sessions</MenuRow>
                    </template>
                </template>
            </div>
        </template>
    </Dialog>
    <ContextActionViews :actions="actions" />
</template>

<style scoped>
.session-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
