<script setup lang="ts">
import {computed} from 'vue'
import type {ContainerDetailsView, ContainerRow} from '../protocol'
import {mergeLiveDetails} from './containerDetailsLive'
import Button from './ui/Button.vue'
import ContainerDetails from './ui/ContainerDetails.vue'
import ContainerCard from './ui/ContainerCard.vue'

const props = defineProps<{name: string | null; row?: ContainerRow; prefix?: string; details: ContainerDetailsView | null; error: string}>()
const shownDetails = computed(() => mergeLiveDetails(props.details, props.row?.card))
const emit = defineEmits<{open: [name: string]}>()
</script>

<template>
    <template v-if="name">
        <ContainerCard v-if="row" class="details-card" :row="row" :prefix="prefix" compact />
        <Button variant="text" @click="emit('open', name)">Open container</Button>
        <ContainerDetails v-if="shownDetails" :details="shownDetails" />
        <p v-else role="status">{{ error || 'Loading details…' }}</p>
    </template>
    <p v-else>Select a container to see its details.</p>
</template>

<style scoped>
.details-card { width: min(100%, var(--md-layout-card-max)); }
</style>

