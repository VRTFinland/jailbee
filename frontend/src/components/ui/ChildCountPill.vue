<script setup lang="ts">
import {computed} from 'vue'
import type {ContainerRow} from '../../protocol'
const props = defineProps<{row: ContainerRow}>()
const breakdown = computed(() => [`${props.row.active_child_count ?? 0} active`, ...Object.entries(props.row.child_states ?? {}).map(([state, count]) => `${count} ${state}`)].join(' · '))
</script>
<template><span class="ui-pill" data-child-count :title="breakdown" :aria-label="breakdown">⎈ {{ row.active_child_count ?? 0 }}/{{ row.child_count }}</span></template>
<style src="./pill.css"></style>
