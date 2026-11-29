<script setup lang="ts">
import {computed, ref} from "vue"
import {useRouter} from "vue-router"
import Dialog from './ui/Dialog.vue'
import EgressPanel from './EgressPanel.vue'
import {useDashboard} from "../dashboard"
import ActionMenu from "./ui/ActionMenu.vue"
const props = defineProps<{name: string}>()
const dashboard = useDashboard()
const open = defineModel<boolean>("open", {default: false})
const items = computed(() => dashboard?.state.actionMenus[props.name] ?? [])
const egressOpen = ref(false)
const router = useRouter()
// View items open a browser page and run no command.
function openFiles() {
    const root = dashboard?.state.fileRoots?.find(entry => entry.name === props.name)
    if (!root?.path) return
    void router.push({name: "container-files", params: {name: props.name, path: root.path.split("/").filter(Boolean)}})
}
function select(id: string) {
    const view = items.value.find(item => item.id === id)?.view
    if (view === 'egress') egressOpen.value = true
    else if (view === 'files') openFiles()
    else if (view === 'sessions') void router.push({name: "container", params: {name: props.name}})
    else dashboard?.runMenuItem(id)
}
</script>
<template>
    <ActionMenu v-if="dashboard && items.length" v-model:open="open"
        :label="`Actions for ${name}`" :items="items" :sections="dashboard.state.menuSections" @select="select" />
    <Dialog v-model:open="egressOpen" :title="`Egress for ${name}`" :aria-label="`Egress for ${name}`" close-label="Close egress" placement="drawer">
        <EgressPanel v-if="egressOpen" :name="name" @launched="egressOpen = false" />
    </Dialog>
</template>
