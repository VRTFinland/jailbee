<script setup lang="ts">
import {computed} from "vue"
import {useDashboard} from "../dashboard"
import ActionMenu from "./ui/ActionMenu.vue"
import {flatMenuItems} from "./ui/menuTree"
import {presentContextActions, useContextActions} from '../composables/contextActions'
import ContextActionViews from './ContextActionViews.vue'
const props = defineProps<{name: string; includeAncestors?: boolean}>()
const dashboard = useDashboard()
const open = defineModel<boolean>("open", {default: false})
const items = computed(() => presentContextActions((props.includeAncestors ? dashboard?.state.actionMenus[props.name] : dashboard?.state.cardActionMenus?.[props.name] ?? dashboard?.state.actionMenus[props.name]) ?? []))
const actions = useContextActions()
function select(id: string) {
    const item = flatMenuItems(items.value).find(entry => entry.id === id)
    if (item) actions.select(item, props.name)
}
</script>
<template>
    <ActionMenu v-if="dashboard && items.length" v-model:open="open"
        :label="`Actions for ${name}`" :items="items" :sections="dashboard.state.menuSections" @select="select" />
    <ContextActionViews :actions="actions" />
</template>
