<script setup lang="ts">
import {computed, inject} from "vue"
import {busyContainer, mergeContainerLabel, useDashboard} from "../dashboard"
import {containerName} from '../containerNames'
import ActionMenu from "./ui/ActionMenu.vue"
import {flatMenuItems} from "./ui/menuTree"
import {presentContextActions, useContextActions} from '../composables/contextActions'
import ContextActionViews from './ContextActionViews.vue'
import ContainerCard from './ui/ContainerCard.vue'
const props = defineProps<{name: string; includeAncestors?: boolean}>()
const dashboard = useDashboard()
const open = defineModel<boolean>("open", {default: false})
const mergeLabel = computed(() => dashboard && mergeContainerLabel(dashboard.state, props.name))
const items = computed(() => presentContextActions((props.includeAncestors ? dashboard?.state.actionMenus[props.name] : dashboard?.state.cardActionMenus?.[props.name] ?? dashboard?.state.actionMenus[props.name]) ?? []))
const ownActions = useContextActions()
const parentActions = inject<ReturnType<typeof useContextActions> | null>('compact-context-actions', null)
const actions = props.includeAncestors && parentActions ? parentActions : ownActions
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
        :label="[`Actions for ${containerName(dashboard?.state.view, name)}`, mergeLabel].filter(Boolean).join(', ')" :items="items" :running="!!busyContainer(dashboard.state, name)" :sections="dashboard.state.menuSections" @select="select">
        <template #children="{names, close}">
            <ContainerCard v-for="child in children(names)" :key="child.row.name" :row="child.row" :prefix="child.prefix" compact @navigate="close" />
        </template>
    </ActionMenu>
    <ContextActionViews v-if="actions === ownActions" :actions="ownActions" />
</template>
