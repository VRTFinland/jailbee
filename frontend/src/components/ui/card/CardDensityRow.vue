<script setup lang="ts">
import {computed} from "vue"
import type {ContainerRow} from "../../../protocol"
import StatusChip from "../StatusChip.vue"
import {containerStatus} from "../status"
import {bytes} from "./cardFormat"

/** A container in a resource ranking: its status, name and one metric. */
const props = defineProps<{row: ContainerRow; metric?: "cpu" | "memory"; scale?: number}>()
defineEmits<{navigate: []}>()
const reading = computed(() => {
    const cpu = props.row.card?.cpu, memory = props.row.card?.memory
    return props.metric === "memory"
        ? {value: memory?.used_bytes, figure: bytes(memory?.used_bytes), scale: props.scale ?? memory?.limit_bytes, level: memory?.load_level}
        : {value: cpu?.percent, figure: cpu?.percent == null ? "?" : `${Math.round(cpu.percent)}%`, scale: props.scale ?? (cpu?.limit_cores || 1) * 100, level: cpu?.load_level}
})
const width = computed(() => reading.value.value == null || !reading.value.scale || reading.value.scale <= 0 ? null
    : `${Math.min(100, Math.max(0, 100 * reading.value.value / reading.value.scale))}%`)
</script>

<template>
    <div class="density-row" data-row-density :data-container="row.name">
        <router-link :to="{name: 'container', params: {name: row.name}}" class="density-link ui-focus-ring" @click="$emit('navigate')">
            <StatusChip v-bind="containerStatus(row)" icon-only />
            <span class="density-name" :title="row.name">{{ row.short_name }}</span>
            <span class="density-value">{{ reading.figure }}</span>
            <span v-if="width !== null" class="density-bar ui-load-track" :data-level="reading.level === 'hi' ? 'crit' : reading.level === 'mid' ? 'warn' : 'ok'" aria-hidden="true"><span class="ui-load-fill" :style="{width}" /></span>
        </router-link>
    </div>
</template>

<style src="../load-track.css"></style>
<style src="../state-layer.css"></style>
<style scoped>
.density-link { display: flex; align-items: center; gap: var(--md-space-8); min-height: var(--md-target-min); padding: 0 var(--md-space-8); color: var(--md-on-surface); text-decoration: none; }
.density-link:hover { background: var(--md-surface-container-highest); }
.density-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.density-value { font-family: var(--md-font-mono); }
.density-bar { width: var(--md-target-min); flex: none; }
</style>
