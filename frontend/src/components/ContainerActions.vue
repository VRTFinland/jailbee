<script setup lang="ts">
import {computed, ref} from "vue"
import Dialog from './ui/Dialog.vue'
import EgressPanel from './EgressPanel.vue'
import {useDashboard} from "../dashboard"
import ActionMenu from "./ui/ActionMenu.vue"
const props = defineProps<{name: string}>()
const dashboard = useDashboard()
const open = defineModel<boolean>("open", {default: false})
const items = computed(() => dashboard?.state.actionMenus[props.name] ?? [])
const egressOpen = ref(false)
function select(id: string) {
    if (items.value.find(item => item.id === id)?.view === 'egress') egressOpen.value = true
    else dashboard?.runMenuItem(id)
}
</script>
<template>
    <ActionMenu v-if="dashboard && !dashboard.state.actionsDisabled && items.length" v-model:open="open"
        :label="`Actions for ${name}`" :items="items" :sections="dashboard.state.menuSections" @select="select" />
    <Dialog v-model:open="egressOpen" :title="`Egress for ${name}`" :aria-label="`Egress for ${name}`" close-label="Close egress" placement="drawer">
        <EgressPanel v-if="egressOpen" :name="name" @launched="egressOpen = false" />
    </Dialog>
</template>
