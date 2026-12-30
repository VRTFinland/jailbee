<script setup lang="ts">
import {ref, watch} from 'vue'
import {useDashboard} from '../dashboard'
import {containerName} from '../containerNames'
import {useMountActions} from '../composables/useMountActions'
import MountRows from './MountRows.vue'
import Dialog from './ui/Dialog.vue'

const props = defineProps<{name: string}>()
const open = defineModel<boolean>('open', {default: false})
const dashboard = useDashboard()
const mounts = useMountActions(() => props.name, open)
// Read on open: the name outlives a container that disappears meanwhile.
const displayName = ref('')
watch([open, () => props.name], ([visible]) => { if (visible) displayName.value = containerName(dashboard?.state.view, props.name) }, {immediate: true})
</script>
<template>
    <Dialog v-model:open="open" :title="`Mounts — ${displayName}`" placement="drawer" close-label="Close Mounts">
        <MountRows :mounts="mounts" />
    </Dialog>
</template>
