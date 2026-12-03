<script setup lang="ts">
// The container menu's "Orchestration…": the grant editor in a side drawer.
import {useDashboard} from '../dashboard'
import {containerName} from '../containerNames'
import Dialog from './ui/Dialog.vue'
import OrchestrationPanel from './OrchestrationPanel.vue'
defineProps<{name: string}>()
const open = defineModel<boolean>('open', {default: false})
const dashboard = useDashboard()
</script>
<template>
    <Dialog v-model:open="open" :title="`Orchestration for ${containerName(dashboard?.state.view, name)}`" :aria-label="`Orchestration for ${containerName(dashboard?.state.view, name)}`" close-label="Close orchestration" placement="drawer">
        <OrchestrationPanel v-if="open" :name="name" />
    </Dialog>
</template>
