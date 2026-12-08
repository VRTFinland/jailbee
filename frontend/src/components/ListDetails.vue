<script setup lang="ts">
import {computed} from 'vue'
import type {ContainerDetailsView, ContainerRow} from '../protocol'
import {mergeLiveDetails} from './containerDetailsLive'
import Button from './ui/Button.vue'
import ContainerDetails from './ui/ContainerDetails.vue'
import StatusChip from './ui/StatusChip.vue'
import {containerStatus} from './ui/status'

const props = defineProps<{name: string | null; row?: ContainerRow; details: ContainerDetailsView | null; error: string}>()
const shownDetails = computed(() => mergeLiveDetails(props.details, props.row?.card))
const emit = defineEmits<{open: [name: string]}>()
</script>

<template>
    <template v-if="name">
        <h2>{{ row?.short_name ?? name }}</h2>
        <div class="controls">
            <StatusChip v-if="row" v-bind="containerStatus(row)" />
            <a v-if="row?.card?.pr?.slug" :href="`https://github.com/${row.card.pr.slug}/pull/${row.card.pr.number}`" target="_blank" rel="noopener noreferrer">PR #{{ row.card.pr.number }}</a>
            <Button variant="text" @click="emit('open', name)">Open container</Button>
        </div>
        <p v-if="row?.child">Orchestrator: {{ row.child.orchestrator_short_name || row.child.orchestrator || 'unknown' }} · {{ row.child.state }}<template v-if="row.child.runner"> · Runner: {{ row.child.runner }}</template></p>
        <p v-if="row?.orchestrator">Children: {{ row.child_count }}</p>
        <p v-if="row?.card?.git.ref_label">Git {{ row.card.git.ref_label }}</p>
        <ContainerDetails v-if="shownDetails" :details="shownDetails" />
        <p v-else role="status">{{ error || 'Loading details…' }}</p>
    </template>
    <p v-else>Select a container to see its details.</p>
</template>

<style scoped>
.controls { display: flex; flex-wrap: wrap; align-items: center; gap: var(--md-space-8); }
h2 { font-size: var(--md-type-title-medium-size); overflow-wrap: anywhere; }
</style>
