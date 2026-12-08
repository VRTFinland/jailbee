<script setup lang="ts">
import {useDashboard} from '../dashboard'
import {containerName} from '../containerNames'
import Dialog from './ui/Dialog.vue'
import MenuRow from './ui/MenuRow.vue'
import EgressPanel from './EgressPanel.vue'
import AccountsView from './AccountsView.vue'
import OrchestrationDialog from './OrchestrationDialog.vue'
import OutboxDialog from './OutboxDialog.vue'
import MountsDialog from './MountsDialog.vue'
import NewContainerDialog from './NewContainerDialog.vue'
import type {useContextActions} from '../composables/contextActions'
defineProps<{actions: ReturnType<typeof useContextActions>}>()
const dashboard = useDashboard()
</script>
<template>
    <NewContainerDialog v-if="actions.newContainer.value" :key="actions.newContainer.value" :prefix="actions.newContainer.value" @close="actions.newContainer.value = ''" />
    <Dialog :open="!!actions.egress.value" :title="`Egress for ${containerName(dashboard?.state.view, actions.egress.value).replace(/^repo:/, 'repository ')}`" close-label="Close egress" placement="drawer" @update:open="value => { if (!value) actions.egress.value = '' }">
        <EgressPanel v-if="actions.egress.value" :name="actions.egress.value" @launched="actions.egress.value = ''" />
    </Dialog>
    <OrchestrationDialog v-if="actions.orchestration.value" :open="!!actions.orchestration.value" :name="actions.orchestration.value" @update:open="value => { if (!value) actions.orchestration.value = '' }" />
    <OutboxDialog v-model:open="actions.outboxOpen.value" :name="actions.outbox.value" />
    <MountsDialog v-model:open="actions.mountsOpen.value" :name="actions.mounts.value" />
    <Dialog v-model:open="actions.accounts.value" title="Accounts" close-label="Close Accounts"><AccountsView v-if="actions.accounts.value" /></Dialog>
    <Dialog v-model:open="actions.help.value" title="Help" close-label="Close Help">
        <MenuRow action type="button" @click="actions.helpShortcuts">Keyboard shortcuts</MenuRow>
        <p><a href="https://jailbee.gisgro.io/docs/web-dashboard/" target="_blank" rel="noopener noreferrer">Web dashboard documentation</a></p>
    </Dialog>
</template>
