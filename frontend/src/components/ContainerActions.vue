<script setup lang="ts">
import {computed, ref} from "vue"
import {useContainerViews} from "../composables/containerViews"
import Dialog from './ui/Dialog.vue'
import EgressPanel from './EgressPanel.vue'
import OrchestrationDialog from './OrchestrationDialog.vue'
import OutboxDialog from './OutboxDialog.vue'
import MountsDialog from './MountsDialog.vue'
import {useDashboard} from "../dashboard"
import ActionMenu from "./ui/ActionMenu.vue"
import {flatMenuItems} from "./ui/menuTree"
const props = defineProps<{name: string}>()
const dashboard = useDashboard()
const open = defineModel<boolean>("open", {default: false})
const items = computed(() => dashboard?.state.actionMenus[props.name] ?? [])
const mountsOpen = ref(false)
const outboxOpen = ref(false)
const egressOpen = ref(false)
const orchestrationOpen = ref(false)
const {openView} = useContainerViews()
function select(id: string) {
    const item = flatMenuItems(items.value).find(entry => entry.id === id)
    if (item?.view === 'mounts') mountsOpen.value = true
    else if (item?.view === 'outbox') outboxOpen.value = true
    else if (item?.view === 'egress') egressOpen.value = true
    else if (item?.view === 'orchestration') orchestrationOpen.value = true
    else if (!item || !openView(props.name, item)) dashboard?.runMenuItem(id)
}
</script>
<template>
    <ActionMenu v-if="dashboard && items.length" v-model:open="open"
        :label="`Actions for ${name}`" :items="items" :sections="dashboard.state.menuSections" @select="select" />
    <Dialog v-model:open="egressOpen" :title="`Egress for ${name}`" :aria-label="`Egress for ${name}`" close-label="Close egress" placement="drawer">
        <EgressPanel v-if="egressOpen" :name="name" @launched="egressOpen = false" />
    </Dialog>
    <MountsDialog v-model:open="mountsOpen" :name="name" />
    <OutboxDialog v-model:open="outboxOpen" :name="name" />
    <OrchestrationDialog v-model:open="orchestrationOpen" :name="name" />
</template>
