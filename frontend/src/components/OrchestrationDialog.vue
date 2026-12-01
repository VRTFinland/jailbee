<script setup lang="ts">
// The container menu's "Orchestration…": the grant editor in a side drawer.
import Dialog from './ui/Dialog.vue'
import OrchestrationPanel from './OrchestrationPanel.vue'
defineProps<{name: string}>()
const open = defineModel<boolean>('open', {default: false})
</script>
<template>
    <Dialog v-model:open="open" :title="`Orchestration for ${name}`" :aria-label="`Orchestration for ${name}`" close-label="Close orchestration" placement="drawer">
        <OrchestrationPanel v-if="open" :name="name" />
    </Dialog>
</template>
