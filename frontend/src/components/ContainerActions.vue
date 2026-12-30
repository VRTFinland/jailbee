<script setup lang="ts">
import {computed, inject, provide} from "vue"
import {busyContainer, mergeContainerLabel, useDashboard} from "../dashboard"
import type {ContainerRow} from '../protocol'
import {containerName} from '../containerNames'
import ActionMenu from "./ui/ActionMenu.vue"
import {actionMenuEntries, flatMenuItems, type MenuSubmenu} from "./ui/menuTree"
import MenuEntries from './ui/MenuEntries.vue'
import {containerActions, presentContextActions, useContextActions} from '../composables/contextActions'
import ContextActionViews from './ContextActionViews.vue'
import ContainerCard from './ui/ContainerCard.vue'
const props = defineProps<{name: string; includeAncestors?: boolean; summary?: {row: ContainerRow; prefix: string}; pointer?: {x: number; y: number}; viewportAnchor?: boolean; hideProgress?: boolean; resetPosition?: () => void; cardSizeAction?: {item: import('./ui/menuTree').MenuItem; run: () => void}}>()
const resetItem = {value: 'local:reset-card-position', label: 'Reset card position', icon: 'refresh'} as const
const localAction = computed(() => props.resetPosition && {item: resetItem, run: props.resetPosition})
const dashboard = useDashboard()
const open = defineModel<boolean>("open", {default: false})
const mergeLabel = computed(() => dashboard && mergeContainerLabel(dashboard.state, props.name))
const items = computed(() => presentContextActions(containerActions(dashboard?.state.actionMenus[props.name] ?? [], props.includeAncestors)))
const ownActions = useContextActions()
const parentActions = inject<ReturnType<typeof useContextActions> | null>('compact-context-actions', null)
const actions = props.includeAncestors && parentActions ? parentActions : ownActions
provide('compact-context-actions', actions)
const emit = defineEmits<{select: []}>()
function children(names: string[] = []) {
    return names.flatMap(name => {
        const repo = dashboard?.state.view?.repos.find(repo => repo.containers.some(row => row.name === name))
        const row = repo?.containers.find(container => container.name === name)
        return row && repo ? [{row, prefix: repo.prefix}] : []
    })
}
function childEntry(row: ContainerRow): MenuSubmenu {
    return {kind: 'submenu', label: row.short_name, items: [], containerName: row.name}
}
const childItems = (name: string) => actionMenuEntries(presentContextActions(containerActions(dashboard?.state.actionMenus[name] ?? [], true)), dashboard?.state.menuSections ?? [])
function selectChild(name: string, id: string, close: () => void) {
    const item = flatMenuItems(containerActions(dashboard?.state.actionMenus[name] ?? [], true)).find(entry => entry.id === id)
    if (!item || item.disabled) return
    close()
    actions.select(item, name)
}
function select(id: string, childName?: string) {
    if (childName) { selectChild(childName, id, () => { open.value = false }); return }
    const item = flatMenuItems(items.value).find(entry => entry.id === id)
    if (item && !item.disabled) {
        actions.select(item, props.name)
        emit('select')
    }
}
</script>
<template>
    <ActionMenu v-if="dashboard && (items.length || cardSizeAction)" v-model:open="open"
        :label="[`Actions for ${containerName(dashboard?.state.view, name)}`, mergeLabel].filter(Boolean).join(', ')" :items="items" :container-items="childItems" :pointer="pointer" :viewport-anchor="viewportAnchor || !!summary" :running="!hideProgress && !!busyContainer(dashboard.state, name)" :sections="dashboard.state.menuSections" :local-action="localAction" :extra-local-action="cardSizeAction" @select="select">
        <template v-if="$slots.trigger" #trigger="triggerProps"><slot name="trigger" v-bind="triggerProps" /></template>
        <template #leading="{close}">
            <ContainerCard v-if="summary" class="ui-menu-summary-card" :row="summary.row" :prefix="summary.prefix" compact hide-actions @navigate="close" />
        </template>
        <template #children="{names, close, enter}">
            <ContainerCard v-for="child in children(names)" :key="child.row.name" :row="child.row" :prefix="child.prefix" breadcrumb @open="event => enter(childEntry(child.row), event.currentTarget as HTMLElement)" @navigate="close" />
        </template>
        <template #container="{childName, close, enter, scope}">
            <div v-for="child in children([childName])" :key="child.row.name" class="ui-menu-card-header"><ContainerCard :row="child.row" :prefix="child.prefix" include-ancestors @navigate="close" /></div>
            <MenuEntries :entries="childItems(childName)" :scope="scope" @select="id => selectChild(childName, id, close)" @enter="enter" />
        </template>
    </ActionMenu>
    <ContextActionViews v-if="actions === ownActions" :actions="ownActions" />
</template>
