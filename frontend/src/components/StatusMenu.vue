<script setup lang="ts">
// A container's status chip as the way into its lifecycle actions (#208): a
// click opens the Start / Restart / Stop / Destroy leaves of the same server
// menu the card's more button draws. With none (commands disabled, or the
// policy dropped them all) the chip is the plain, inert chip it always was,
// and an `optional` one (a plainly running card's) is not drawn at all.
import {computed, onBeforeUnmount, ref} from "vue"
import {useDashboard} from "../dashboard"
import {containerName} from '../containerNames'
import Menu from "./ui/Menu.vue"
import StatusChip from "./ui/StatusChip.vue"
import {lifecycleEntries} from "./ui/menuTree"
import type {Status} from "./ui/status"

const props = defineProps<{name: string; status: Status; iconOnly?: boolean; optional?: boolean}>()
const emit = defineEmits<{navigate: []}>()
const dashboard = useDashboard()
const entries = computed(() => lifecycleEntries(dashboard?.state.actionMenus[props.name] ?? []))
// Keep the plain chip mounted until a touch and its synthetic click have
// finished. Menu replies must not replace the target of an ongoing gesture.
const touching = ref(false)
let releaseTimer: ReturnType<typeof setTimeout> | undefined
let touchStarted = 0
function beginTouch(event: PointerEvent) {
    if (event.pointerType !== 'touch') return
    clearTimeout(releaseTimer)
    touching.value = true
    touchStarted = Date.now()
    event.preventDefault()
    const target = event.currentTarget as HTMLElement
    if (event.pointerId !== undefined) target.setPointerCapture?.(event.pointerId)
}
function endTouch(event: PointerEvent) {
    if (event.type === 'pointerup' && touching.value && Date.now() - touchStarted < 500) emit('navigate')
    clearTimeout(releaseTimer)
    releaseTimer = setTimeout(() => { touching.value = false }, 700)
}
function click() {
    if (!touching.value) emit('navigate')
}
function contextMenu(event: MouseEvent) {
    if (!touching.value) return
    event.preventDefault()
    event.stopPropagation()
}
onBeforeUnmount(() => clearTimeout(releaseTimer))
</script>

<template>
    <span v-if="dashboard && entries.length && !touching" class="status-menu" @click.stop @pointerdown.stop>
        <Menu :label="`Lifecycle of ${containerName(dashboard?.state.view, name)}`" :items="entries" @select="dashboard.runMenuItem($event)">
            <template #trigger>
                <StatusChip v-bind="status" action :icon-only="iconOnly" :aria-label="`${status.label ?? status.status}, lifecycle of ${containerName(dashboard?.state.view, name)}`" data-status-menu />
            </template>
        </Menu>
    </span>
    <StatusChip v-else-if="!optional" v-bind="status" :icon-only="iconOnly" data-status-gesture
        @click="click" @pointerdown="beginTouch" @pointerup="endTouch" @pointercancel="endTouch" @touchend.prevent @contextmenu="contextMenu" />
</template>

<style scoped>
.status-menu { display: inline-flex; min-width: 0; max-width: 100%; }
</style>
