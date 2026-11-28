<script setup lang="ts">
import {computed} from "vue"
import {useDashboard} from "../dashboard"
import ActionMenu from "./ui/ActionMenu.vue"
const props = defineProps<{name: string}>()
const dashboard = useDashboard()
const open = defineModel<boolean>("open", {default: false})
const items = computed(() => dashboard?.state.actionMenus[props.name] ?? [])
</script>
<template>
    <ActionMenu v-if="dashboard && !dashboard.state.actionsDisabled && items.length" v-model:open="open"
        :label="`Actions for ${name}`" :items="items" @select="dashboard.runMenuItem($event)" />
</template>
