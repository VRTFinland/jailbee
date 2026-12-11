<script setup lang="ts">
import {computed, inject, provide} from "vue"
import {busyContainer, mergeContainerLabel, useDashboard} from "../dashboard"
import type {ContainerRow} from '../protocol'
import {containerName} from '../containerNames'
import ActionMenu from "./ui/ActionMenu.vue"
import {flatMenuItems} from "./ui/menuTree"
import {containerActions, presentContextActions, useContextActions} from '../composables/contextActions'
import ContextActionViews from './ContextActionViews.vue'
import ContainerCard from './ui/ContainerCard.vue'
const props = defineProps<{name: string; includeAncestors?: boolean; summary?: {row: ContainerRow; prefix: string}; pointer?: {x: number; y: number}}>()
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
function select(id: string) {
    const item = flatMenuItems(items.value).find(entry => entry.id === id)
    if (item && !item.disabled) {
        actions.select(item, props.name)
        emit('select')
    }
}
</script>
<template>
    <ActionMenu v-if="dashboard && items.length" v-model:open="open"
        :label="[`Actions for ${containerName(dashboard?.state.view, name)}`, mergeLabel].filter(Boolean).join(', ')" :items="items" :pointer="pointer" :viewport-anchor="!!summary" :running="!!busyContainer(dashboard.state, name)" :sections="dashboard.state.menuSections" @select="select">
        <template v-if="$slots.trigger" #trigger="triggerProps"><slot name="trigger" v-bind="triggerProps" /></template>
        <template #leading="{close}">
            <ContainerCard v-if="summary" :row="summary.row" :prefix="summary.prefix" compact hide-actions @navigate="close" />
        </template>
        <template #children="{names, close}">
            <ContainerCard v-for="child in children(names)" :key="child.row.name" :row="child.row" :prefix="child.prefix" compact @navigate="close" />
        </template>
    </ActionMenu>
    <ContextActionViews v-if="actions === ownActions" :actions="ownActions" />
</template>
